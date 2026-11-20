# -*- coding: utf-8 -*-
"""飞书入站日账采集器的回归用例（2026-11-21 t20）。

守四件事：
1. 证据不可用（有 seen、无 DROP 行）时，`unexplained` 必须是 **None**、status=unknown、
   verdict 含"未知"——**绝不能是 0**（否则"补丁丢了"会被读成"一切正常"）；
2. 有差额时 unexplain 必须 >0 且触发 `unexplained_gap` alert（差额不伪装成 0）；
3. 日志出现上游旧格式（`dropping inbound event:`，DEBUG 无 msg）→ `parse_rate` alert；
4. 同日重算幂等：同一份数据跑两次 → 同一个 `content_hash`，`history.jsonl` 保持 1 行。
"""
import datetime as dt
import importlib.util
import json
import sys
from pathlib import Path

import pytest

TOOLS = Path(__file__).resolve().parents[1]


def _load():
    spec = importlib.util.spec_from_file_location("feishu_inbound_ledger",
                                                  TOOLS / "feishu_inbound_ledger.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["feishu_inbound_ledger"] = mod
    spec.loader.exec_module(mod)
    return mod


L = _load()
TODAY = dt.date.today()


def _profile(root: Path, name: str, seen_ids: list[str], log_lines: list[str] | None = None) -> Path:
    p = root / name
    (p / "logs").mkdir(parents=True, exist_ok=True)
    now = dt.datetime.now().timestamp()
    json.dump({"message_ids": {mid: now + i for i, mid in enumerate(seen_ids)}},
              open(p / "feishu_seen_message_ids.json", "w", encoding="utf-8"))
    if log_lines:
        (p / "logs" / "gateway.log").write_text("\n".join(log_lines) + "\n", encoding="utf-8")
    return p


def _drop_line(msg: str, reason: str = "dm_policy_rejected", chat: str = "oc_x") -> str:
    return ("%s 10:00:00,000 INFO x.adapter: [Feishu] DROP inbound event: reason=%s chat=%s msg=%s a=b"
            % (TODAY.isoformat(), reason, chat, msg))


def test_evidence_unavailable_yields_unknown_not_zero(tmp_path):
    root = tmp_path / "profiles"
    _profile(root, "ai1", ["om_a", "om_b"])          # 只有 seen，没有任何日志
    rec = L.collect(TODAY, None, profiles_home=root)
    p = rec["profiles"]["ai1"]
    assert p["seen"] == 2 and p["dropped"] == 0
    assert p["unexplained"] is None                  # ← 关键：不是 0
    assert p["evidence_available"] is False
    assert p["status"] == "unknown"
    assert rec["ratios"]["unexplained_over_seen"] is None
    assert rec["verdict"].startswith("unknown")      # 文案：unknown（证据源不可用）
    assert any(c["id"] == "drop_line_missing" and c["level"] == "alert" for c in rec["checks"])


def test_unexplained_gap_is_alert_not_zero(tmp_path):
    root = tmp_path / "profiles"
    _profile(root, "ai1", ["om_a", "om_b"], [_drop_line("om_a")])
    rec = L.collect(TODAY, None, profiles_home=root)
    p = rec["profiles"]["ai1"]
    assert p["unexplained"] == 1                     # 2 seen - 1 dropped - 0 processed
    assert any(c["id"] == "unexplained_gap" and c["level"] == "alert" for c in rec["checks"])
    assert rec["verdict"] == "alert"


def test_legacy_debug_format_detected_as_alert(tmp_path):
    """上游旧格式（补丁丢失的特征）：DEBUG 且不含 msg。"""
    root = tmp_path / "profiles"
    _profile(root, "ai1", ["om_a"],
             ["%s 10:00:00,000 DEBUG x.adapter: [Feishu] dropping inbound event: dm_policy_rejected"
              % TODAY.isoformat()])
    rec = L.collect(TODAY, None, profiles_home=root)
    ids = {c["id"]: c["level"] for c in rec["checks"]}
    assert ids.get("parse_rate") == "alert"
    assert any("apply_hermes_patches" in c["detail"] for c in rec["checks"])


def test_same_day_rerun_is_idempotent(tmp_path):
    root = tmp_path / "profiles"
    _profile(root, "ai1", ["om_a", "om_b"], [_drop_line("om_a"), _drop_line("om_b")])
    out = tmp_path / "ledger"
    r1 = L.collect(TODAY, None, profiles_home=root)
    w1 = L.write_ledger(r1, out, out / "history.jsonl")
    r2 = L.collect(TODAY, None, profiles_home=root)
    w2 = L.write_ledger(r2, out, out / "history.jsonl")

    assert r1["content_hash"] == r2["content_hash"], "同一天同一份数据两次采集的 hash 必须一致"
    assert w1["history_rows"] == 1 and w2["history_rows"] == 1, "history 不得因重算产生新行"
    assert w2["replaced"] is True and w2["runs"] == 2 and w2["idempotent"] is True
    lines = (out / "history.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    rec = json.loads(lines[0])
    assert rec["date"] == TODAY.isoformat() and rec["runs"] == 2 and rec["idempotent"] is True
    # 命名纪律：last_generated_at 是最新一次，first_generated_at 保留首次；generated_at 为同值别名
    assert rec["last_generated_at"] == rec["generated_at"]
    assert rec["first_generated_at"] <= rec["last_generated_at"]
    daily = json.loads((out / ("%s.json" % TODAY)).read_text(encoding="utf-8"))
    assert daily["total"] == r2["total"]
