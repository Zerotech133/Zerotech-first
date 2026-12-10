# -*- coding: utf-8 -*-
"""N7 单测（2026-12-10 饿死审计裁决）：dead_letter 账本层 FIFO/归档/重写原语。

只测 dead_letter.py 机械件（账本层）；pending() 接线与压缩触发策略在
redeliver 侧，待接线后补 redeliver 侧用例。场景全部在 tmp_path 里跑，
不碰生产死信账、不发任何真实消息。
"""
import json
import os
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import dead_letter  # noqa: E402


@pytest.fixture()
def env(monkeypatch, tmp_path):
    """把主账与归档账指到 tmp_path。"""
    monkeypatch.setattr(dead_letter, "DEAD_PATH", str(tmp_path / "dead.jsonl"))
    monkeypatch.setattr(dead_letter, "ARCHIVE_PATH", str(tmp_path / "archive.jsonl"))
    return tmp_path


def _register(**kw):
    kw.setdefault("kind", "hub")
    kw.setdefault("channel", "openapi")
    kw.setdefault("target", "ou_x")
    kw.setdefault("why", "err timeout")
    kw.setdefault("payload", "p")
    return dead_letter.register(**kw)


def _read_jsonl(path):
    p = str(path)
    if not os.path.exists(p):
        return []
    with open(p, "rb") as fh:
        raw = fh.read()
    assert b"\r\n" not in raw, "JSONL 必须保持 LF 行尾（write_bytes 铁律）"
    return [json.loads(x) for x in raw.decode("utf-8").splitlines() if x.strip()]


# ── ① FIFO 扫描：only_pending + newest_first ─────────────────
def test_only_pending_skips_resolved_rows(env):
    """任一补达行 ok=True 或 redelivered_at 已置 → 已解决，不进 pending 窗；
    只失败过的补达行仍是 pending（attempts 在 redeliver 侧计）。"""
    d_ok = _register()
    dead_letter.mark_redelivered(d_ok, True, message_id="m1")
    d_fail = _register()
    dead_letter.mark_redelivered(d_fail, False, why="err timeout")
    # 直接造一条带旧字段 redelivered_at 的历史行（不经 register——register
    # 必落一行 redelivered_at=None 的未解决行，会同 dead_id 污染断言）
    d_legacy = "legacy-row-id"
    row = {
        "ts": "2026-12-01T00:00:00",
        "dead_id": d_legacy,
        "kind": "hub",
        "channel": "openapi",
        "target": "ou_x",
        "why": "err",
        "evidence": "dead_letter",
        "redelivered_at": "2026-12-02T00:00:00",
        "redelivery_message_id": "m0",
        "payload": "p",
    }
    dead_letter._append(row)

    pend = dead_letter.list_dead_letters(limit=500, only_pending=True)
    ids = {r["dead_id"] for r in pend}
    assert d_ok not in ids, "已成功补达的行必须被 only_pending 剔除"
    assert d_legacy not in ids, "redelivered_at 旧字段的行视为已解决"
    assert d_fail in ids, "只有失败补达行的死信仍是 pending"


def test_fifo_oldest_first_and_window(env):
    """newest_first=False 按文件序（最老在前）；only_pending 窗口截取的是
    **最老的 pending 行**，不是最新——这是饿死修复的语义核心。"""
    ids_new_to_old = []
    for i in range(6):
        # 手工造行控制时间顺序（register 的 ts 都是当下，分不出新旧）
        did = "did-%d" % i
        dead_letter._append({
            "ts": "2026-12-%02dT00:00:00" % (1 + i),
            "dead_id": did,
            "kind": "hub",
            "channel": "openapi",
            "target": "ou_x",
            "why": "err",
            "evidence": "dead_letter",
            "redelivered_at": None,
            "redelivery_message_id": None,
            "payload": "p",
        })
        ids_new_to_old.append(did)
    oldest_three = set(ids_new_to_old[:3])

    fifo = dead_letter.list_dead_letters(limit=3, only_pending=True,
                                         newest_first=False)
    assert {r["dead_id"] for r in fifo} == oldest_three, \
        "窗口必须截最老的 pending 行（FIFO），而非最新"

    newest = dead_letter.list_dead_letters(limit=3, only_pending=True)
    assert {r["dead_id"] for r in newest} == set(ids_new_to_old[-3:]), \
        "默认 newest_first=True 行为不变（最新在前）"


def test_only_pending_never_hides_ready_behind_resolved(env):
    """饿死修复的直译判据：前面排满已解决行时，老 pending 行仍必须可见。"""
    # 500 条已解决行排在文件头部，1 条 pending 排在文件尾部
    resolved = []
    for i in range(500):
        resolved.append({
            "ts": "2026-12-01T00:00:00",
            "dead_id": "ok-%d" % i,
            "kind": "hub",
            "channel": "openapi",
            "target": "ou_x",
            "why": "err",
            "evidence": "dead_letter",
            "redelivered_at": None,
            "redelivery_message_id": None,
            "payload": "p",
        })
    with open(dead_letter.DEAD_PATH, "wb") as fh:
        for r in resolved:
            fh.write((json.dumps(r) + "\n").encode("utf-8"))
    d_pending = _register()
    # 给第一条已解决行挂 ok 补达行
    dead_letter.mark_redelivered("ok-0", True, message_id="m")

    pend = dead_letter.list_dead_letters(limit=500, only_pending=True,
                                         newest_first=False)
    ids = {r["dead_id"] for r in pend}
    assert d_pending in ids, "pending 行不能被已解决行挤出窗口（旧实现必挂）"
    assert "ok-0" not in ids


# ── ② 归档 / 重写 / 计数原语 ─────────────────────────────────
def test_append_archive_and_rewrite_main_lf_only(env):
    d1, d2, d3 = _register(), _register(), _register()
    rows_before = dead_letter.list_dead_letters(limit=500, newest_first=False)
    assert len(rows_before) == 3
    n = dead_letter.append_archive(rows_before[:2])
    assert n == 2
    archived = _read_jsonl(env / "archive.jsonl")
    assert len(archived) == 2

    keep = rows_before[2:]
    assert dead_letter.rewrite_main(keep) is True
    after = _read_jsonl(dead_letter.DEAD_PATH)
    assert len(after) == len(keep)
    assert [r["dead_id"] for r in after] == [r["dead_id"] for r in keep]
    assert keep[0]["dead_id"] == d3


def test_rewrite_main_empty_and_missing_file(env):
    """空账重写合法（清空语义）；主账缺失时 list/count 走合法空态。"""
    assert dead_letter.list_dead_letters() == []
    assert dead_letter.count_main_rows() == -1
    assert dead_letter.rewrite_main([]) is True
    assert dead_letter.count_main_rows() == 0


def test_count_main_rows_counts_all_lines(env):
    _register()
    dead_letter.mark_redelivered(_register(), True)
    assert dead_letter.count_main_rows() == 3  # 2 原始 + 1 补达


def test_default_list_call_unchanged(env):
    """展示面契约回归：默认参数（limit=50, newest_first=True）含已解决行、
    最新在前、挂 redeliveries 数组——与 N7 之前行为逐条一致。"""
    d = _register()
    dead_letter.mark_redelivered(d, True, message_id="m1")
    rows = dead_letter.list_dead_letters(limit=50)
    assert len(rows) == 1
    assert rows[0]["dead_id"] == d
    assert rows[0]["redeliveries"][0]["ok"] is True


# ── ③ compact_main / rotate_main：行级手术与轮转 ─────────────
def test_compact_main_moves_original_and_its_redeliveries(env):
    d1 = _register()
    d2 = _register()
    dead_letter.mark_redelivered(d1, False, why="err")
    n_gone, n_kept = dead_letter.compact_main({d1})
    assert (n_gone, n_kept) == (2, 1), "原行与其补达行整体搬走，活跃行保留"
    main_ids = {r["dead_id"] for r in
                dead_letter.list_dead_letters(10 ** 9, newest_first=False)}
    assert main_ids == {d2}
    arch = [json.loads(x) for x in
            open(dead_letter.ARCHIVE_PATH, "rb").read().decode("utf-8").splitlines()
            if x.strip()]
    assert {r.get("dead_id") for r in arch if r.get("dead_id")} == {d1}
    assert any(r.get("redelivery_of") == d1 for r in arch)


def test_rotate_main_threshold_and_orphan_redelivery_follows(env, monkeypatch):
    """超阈值轮转：切点取原始行边界；切点后残留的补达行若引用已归档
    原始行 → 跟随入归档（不产生孤儿补达行）。"""
    monkeypatch.setattr(dead_letter, "MAIN_ROTATE_LINES", 5)
    monkeypatch.setattr(dead_letter, "ROTATE_KEEP_ORIGINALS", 2)
    ids = []
    for i in range(6):
        ids.append(_register())  # o1..o6（文件序最老在前）
    dead_letter.mark_redelivered(ids[1], True, message_id="m")  # r(o2) 落文件尾

    n = dead_letter.rotate_main()
    # 总行数 7 > 5；保留最新 2 条原始行（o5,o6）→ 切点在 o5；
    # r(o2) 引用已归档的 o2 → 跟随入归档
    assert n == 5
    main = dead_letter.list_dead_letters(10 ** 9, newest_first=False)
    assert [r["dead_id"] for r in main] == ids[4:6], "主账只留最新 2 条原始行"
    arch = [json.loads(x) for x in
            open(dead_letter.ARCHIVE_PATH, "rb").read().decode("utf-8").splitlines()
            if x.strip()]
    arch_orig = {r.get("dead_id") for r in arch if r.get("dead_id")}
    assert set(ids[:4]) <= arch_orig
    assert any(r.get("redelivery_of") == ids[1] for r in arch), \
        "孤儿补达行跟随其原始行入归档"


def test_rotate_main_noop_below_threshold(env):
    for _ in range(3):
        _register()
    assert dead_letter.rotate_main() == 0, "未达阈值不动账本"
