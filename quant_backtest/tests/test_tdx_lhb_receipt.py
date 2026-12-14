# -*- coding: utf-8 -*-
"""t147：龙虎榜 ts_top_list 采集逐条来源回执（离线，monkeypatch _get，不打网络）。

验收：
1. 成功响应页产生回执：received_at 带时区偏移、endpoint、请求参数（canonical）、
   响应 JSON canonical sha256、rows/total；失败/不完整/空页不得标成功回执。
2. 回执按 (ts_code, trade_date, reason) 连到行；同一响应多行 → 同一 receipt_id；
   `_fetched_at` 原样保留（不补时区、不改写）。
3. 历史行不被倒填 received_at/first_seen（旧分片一字不动、旧行无回执）。
4. 既有 tdx_sync 测试全绿、全程 mock。
"""
import glob
import hashlib
import json
import os
import sys
from datetime import datetime, timezone

import pandas as pd
import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
QB = os.path.dirname(HERE)
if QB not in sys.path:
    sys.path.insert(0, QB)

import tdx_sync as T  # noqa: E402

COLS = ["ts_code", "trade_date", "reason", "_fetched_at"]
FENCED = "2026-09-24 17:00:32"          # 源 _fetched_at 原文（无时区）


def _reply(rows, total, cols=None):
    return {"rows": rows, "columns": list(cols or COLS), "total": total}


def _setup(monkeypatch, tmp_path):
    monkeypatch.setattr(T, "OUT", str(tmp_path))
    monkeypatch.setattr(T, "MANIFEST", str(tmp_path / "_manifest.json"))
    monkeypatch.setattr(T.time, "sleep", lambda *_a, **_k: None)


def _canon_sha(reply):
    return hashlib.sha256(
        json.dumps(reply, sort_keys=True, ensure_ascii=False, allow_nan=False).encode("utf-8")
    ).hexdigest()


def _run(monkeypatch, tmp_path, replies, meta_rows=3, state=None):
    """跑一次 sync_parquet_table（full 或给定 state），replies 按调用顺序返回。"""
    _setup(monkeypatch, tmp_path)
    calls = []

    def fake_get(path, params=None, timeout=60):
        calls.append({"path": path, "params": dict(params or {})})
        if calls.__len__() <= len(replies):
            r = replies[len(calls) - 1]
            if isinstance(r, Exception):
                raise r
            return r
        return {"rows": [], "columns": COLS, "total": 0}

    monkeypatch.setattr(T, "_get", fake_get)
    m = {"ts_top_list": state} if state else {}
    meta = {"rows": meta_rows}
    T.sync_parquet_table("ts_top_list", meta, m)
    return calls, m


def _parts(tmp_path):
    return sorted(glob.glob(os.path.join(str(tmp_path), "ts_top_list", "part_*.parquet")))


# ── 1) 成功页 → 回执字段齐全、成功凭证正确 ─────────────────────────────
def test_success_page_writes_receipt_with_required_fields(monkeypatch, tmp_path):
    rows = [
        ["920873.BJ", "20260923", "当日价格振幅达到30%的前5只证券", FENCED],
        ["920427.BJ", "20260923", "当日换手率达到20%的前5只证券", FENCED],
        ["920298.BJ", "20260923", "当日换手率达到20%的前5只证券", FENCED],
    ]
    reply = _reply(rows, total=3)
    calls, _ = _run(monkeypatch, tmp_path, [reply], meta_rows=3)

    recs = T.read_lhb_receipts("ts_top_list")
    assert len(recs) == 1, recs
    rec = recs[0]
    assert rec["schema"] == T.RECEIPT_SCHEMA
    assert rec["table"] == "ts_top_list"
    assert rec["source_provider"] == T.RECEIPT_PROVIDER
    assert rec["source_endpoint"] == "/api/data/table/ts_top_list"
    assert rec["source_request_parameters"] == json.dumps(
        {"limit": T.PAGE, "offset": 0}, sort_keys=True, ensure_ascii=False, allow_nan=False)
    assert rec["source_response_json_sha256"] == _canon_sha(reply)
    assert rec["rows"] == 3 and rec["rows_kept"] == 3 and rec["total"] == 3
    assert rec["page_offset"] == 0
    # received_at 必须带时区偏移（UTC ISO），且不是源 _fetched_at 的猜测时区
    dt = datetime.fromisoformat(rec["received_at"])
    assert dt.tzinfo is not None and dt.utcoffset() == timezone.utc.utcoffset(dt)
    assert "+00:00" in rec["received_at"] or rec["received_at"].endswith("Z")
    assert rec["received_at"] != FENCED
    # 逐行映射：row_keys = 本次请求里的三行
    assert rec["row_keys"] == sorted([r[:3] for r in rows]) or len(rec["row_keys"]) == 3
    assert [list(r[:3]) for r in rows][0] in rec["row_keys"]
    # 同一次请求的多行 → 同一 receipt_id
    for k in rec["row_keys"]:
        hits = T.find_lhb_receipts("ts_top_list", k[0], k[1], k[2])
        assert [h["receipt_id"] for h in hits] == [rec["receipt_id"]]
    # 请求参数确实带上了 limit/offset
    assert calls[0]["params"] == {"limit": T.PAGE, "offset": 0}

    # 落盘行：原 _fetched_at 字面保留、不补时区；不新增任何列
    df = pd.read_parquet(_parts(tmp_path)[0])
    assert list(df.columns) == COLS
    assert set(df["_fetched_at"]) == {FENCED}
    assert all("+08:00" not in str(v) for v in df["_fetched_at"])


# ── 2) 多页：每页一条回执、各行追到各自请求；同码同日不同 reason 均保留 ──
def test_multipage_receipts_and_multiple_reasons_kept(monkeypatch, tmp_path):
    p1 = [["920873.BJ", "20260923", "理由A", FENCED],
          ["920873.BJ", "20260923", "理由B", FENCED]]
    p2 = [["920427.BJ", "20260923", "理由C", FENCED],
          ["920298.BJ", "20260923", "理由D", FENCED]]
    _run(monkeypatch, tmp_path,
         [_reply(p1, total=4), _reply(p2, total=4)], meta_rows=4)
    recs = T.read_lhb_receipts("ts_top_list")
    assert len(recs) == 2
    ids = {r["receipt_id"] for r in recs}
    assert len(ids) == 2, "两页必须两条不同回执"
    assert [r["page_offset"] for r in recs] == [0, 2]
    assert [r["source_request_parameters"] for r in recs] == [
        json.dumps({"limit": T.PAGE, "offset": 0}, sort_keys=True, ensure_ascii=False),
        json.dumps({"limit": T.PAGE, "offset": 2}, sort_keys=True, ensure_ascii=False)]
    assert recs[0]["row_keys"] == [["920873.BJ", "20260923", "理由A"],
                                   ["920873.BJ", "20260923", "理由B"]]
    # 同码同日不同 reason 均保留（不被去重吃掉）
    df = pd.read_parquet(_parts(tmp_path)[0])
    assert len(df) == 4
    sub = df[(df["ts_code"] == "920873.BJ") & (df["trade_date"] == "20260923")]
    assert set(sub["reason"]) == {"理由A", "理由B"}
    # 每行都能经连接键找到正确回执
    assert T.find_lhb_receipts("ts_top_list", "920873.BJ", "20260923", "理由A")[0]["receipt_id"] == recs[0]["receipt_id"]
    assert T.find_lhb_receipts("ts_top_list", "920427.BJ", "20260923", "理由C")[0]["receipt_id"] == recs[1]["receipt_id"]


# ── 3) 失败/不完整/空页不得标成功回执 ─────────────────────────────────
def test_empty_page_writes_no_receipt(monkeypatch, tmp_path):
    _run(monkeypatch, tmp_path, [_reply([], total=0), _reply([], total=0)], meta_rows=0)
    assert T.read_lhb_receipts("ts_top_list") == []


def test_missing_total_writes_no_receipt(monkeypatch, tmp_path):
    bad = {"rows": [["920873.BJ", "20260923", "x", FENCED]], "columns": COLS}   # 无 total
    _run(monkeypatch, tmp_path, [bad, _reply([], 0), _reply([], 0)], meta_rows=0)
    assert T.read_lhb_receipts("ts_top_list") == []


def test_total_not_int_writes_no_receipt(monkeypatch, tmp_path):
    bad = _reply([["920873.BJ", "20260923", "x", FENCED]], total=1.5)   # 非整数 total
    _run(monkeypatch, tmp_path, [bad, _reply([], 0), _reply([], 0)], meta_rows=0)
    assert T.read_lhb_receipts("ts_top_list") == []


def test_ragged_row_writes_no_receipt(monkeypatch, tmp_path):
    bad = _reply([["920873.BJ", "20260923"]], total=1)        # 行长度 != 列数
    _run(monkeypatch, tmp_path, [bad, _reply([], 0), _reply([], 0)], meta_rows=0)
    assert T.read_lhb_receipts("ts_top_list") == []


def test_failed_request_writes_no_receipt(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)

    def boom(path, params=None, timeout=60):
        raise RuntimeError("GET failed: HTTP 502")

    monkeypatch.setattr(T, "_get", boom)
    with pytest.raises(RuntimeError):
        T.sync_parquet_table("ts_top_list", {"rows": 0}, {})
    assert T.read_lhb_receipts("ts_top_list") == []


# ── 4) 历史行不被倒填：旧分片一字不动、旧行无回执 ─────────────────────
def test_history_rows_are_not_backfilled(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    d = tmp_path / "ts_top_list"
    d.mkdir(parents=True)
    old = pd.DataFrame({
        "ts_code": ["000001.SZ"], "trade_date": ["20260923"],
        "reason": ["旧行"], "_fetched_at": [FENCED]})
    old_path = d / "part_0000.parquet"
    old.to_parquet(old_path, index=False)
    h0 = hashlib.sha256(old_path.read_bytes()).hexdigest()
    mt0 = os.stat(old_path).st_mtime_ns

    state = {"offset": 0, "part": 1, "rows": 1, "done": True}
    reply = _reply([
        ["000001.SZ", "20260923", "旧行", FENCED],       # 旧行（应被增量过滤掉）
        ["600000.SH", "20260924", "新行", FENCED],       # 新行（保留）
    ], total=2)
    calls = []

    def fake_get(path, params=None, timeout=60):
        calls.append({"path": path, "params": dict(params or {})})
        if len(calls) == 1:
            return reply
        return {"rows": [], "columns": COLS, "total": 0}

    monkeypatch.setattr(T, "_get", fake_get)
    m = {"ts_top_list": state}
    T.sync_parquet_table("ts_top_list", {"rows": 100}, m)

    # 旧分片不变（字节 + mtime）；旧行没有回执
    assert hashlib.sha256(old_path.read_bytes()).hexdigest() == h0
    assert os.stat(old_path).st_mtime_ns == mt0
    assert T.find_lhb_receipts("ts_top_list", "000001.SZ", "20260923", "旧行") == []
    # 只有新行进回执；新行可追到本次请求
    recs = T.read_lhb_receipts("ts_top_list")
    assert len(recs) == 1
    assert recs[0]["row_keys"] == [["600000.SH", "20260924", "新行"]]
    assert recs[0]["rows"] == 2 and recs[0]["rows_kept"] == 1
    assert "start_date" in json.loads(recs[0]["source_request_parameters"])
    assert len(_parts(tmp_path)) == 2
    new_df = pd.read_parquet(_parts(tmp_path)[1])
    assert list(new_df["ts_code"]) == ["600000.SH"]
