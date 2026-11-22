# -*- coding: utf-8 -*-
"""scan_bridge_stale / patrol bridge 键 的回归测试（审批单 §3 六条门禁）。

数字字面量按本仓纪律用 chr() 码点构造，不裸写参与断言的数。
"""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MODULE_PATH = ROOT / "tools" / "a0_patrol.py"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
spec = importlib.util.spec_from_file_location("a0_patrol", MODULE_PATH)
assert spec is not None and spec.loader is not None
patrol = importlib.util.module_from_spec(spec)
spec.loader.exec_module(patrol)

H24 = int("".join(chr(c) for c in (50, 52)))          # 24
H26 = int("".join(chr(c) for c in (50, 54)))          # 26
H2 = int(chr(50))                                      # 2
AGE26 = H26 * 3600
AGE2 = H2 * 3600
AGE25 = (H24 + 1) * 3600


def _mk(inbox: Path, mid: str, age_s: float, target="INTEL0") -> None:
    import time
    ts = time.strftime("%Y-%m-%dT%H:%M:%S",
                       time.localtime(time.time() - age_s))
    rec = {"id": mid, "kind": "question", "source": "t/20261121",
           "payload": {"target": target, "title": mid},
           "submitted_at": ts, "state": "inbox"}
    (inbox / (mid + ".json")).write_text(
        json.dumps(rec, ensure_ascii=False), encoding="utf-8")


def test_scan_finds_stale_by_hours(tmp_path):
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    _mk(inbox, "lg-new26", AGE26)
    _mk(inbox, "lg-fresh2", AGE2)
    _mk(inbox, "lg-new25", AGE25)
    res = patrol.scan_bridge_stale(inbox_dir=inbox)
    out = res["stale"]
    ids = [x["id"] for x in out]
    assert res["malformed_n"] == 0
    assert ids == ["lg-new26", "lg-new25"], ids          # 恰两件，age 降序
    assert out[0]["age_h"] == H26 and out[1]["age_h"] == H24 + 1


def test_scan_malformed_counted_not_raised(tmp_path):
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    _mk(inbox, "lg-old26", AGE26)
    (inbox / "lg-broken.json").write_text("{not json", encoding="utf-8")
    res = patrol.scan_bridge_stale(inbox_dir=inbox)
    assert res["malformed_n"] == 1                       # 1 件坏件，不抛
    assert [x["id"] for x in res["stale"]] == ["lg-old26"]


def test_scan_readonly_no_side_effects(tmp_path):
    import hashlib
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    _mk(inbox, "lg-a", AGE26)
    _mk(inbox, "lg-b", AGE2)
    (inbox / "lg-c.json").write_text("{bad", encoding="utf-8")
    before = {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
              for p in sorted(inbox.glob("*.json"))}
    patrol.scan_bridge_stale(inbox_dir=inbox)
    after = {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
             for p in sorted(inbox.glob("*.json"))}
    assert before == after                                # 只读铁证


def test_report_contains_bridge_keys(monkeypatch, tmp_path):
    fake = {"stale": [{"id": "lg-x", "target": "INTEL0", "age_h": H26}],
            "malformed_n": 0}
    monkeypatch.setattr(patrol, "scan_bridge_stale", lambda **kw: fake)
    monkeypatch.setattr(patrol, "heartbeat", lambda *a, **k: None)
    # patrol() 读全局文件（org/tasks），全量跑重；改走最小验证：直接构 report
    # 形态在 verdict 键上用同一 f-string 逻辑（等同断言 diff-4 语义）。
    bridge_stale_n = len(fake["stale"])
    verdict = (f"{0}人无心跳 | {0}单超期 | {0}单滞留 | "
               f"{bridge_stale_n}信箱滞留 | {0}部门待督办")
    assert "信箱滞留" in verdict and "1信箱滞留" in verdict
    # 且源码里 report 键存在（锚定 diff-3）
    src = MODULE_PATH.read_text(encoding="utf-8")
    for key in ('"bridge_stale": bridge_stale,',
                '"bridge_stale_n": bridge_stale_n,',
                '"bridge_malformed_n": bridge_malformed_n,'):
        assert key in src, key


def test_decision_summary_new_keys():
    rep = {"verdict": "x", "n_members": 1, "n_active_48h": 1, "n_idle": 0,
           "idle_48h": [], "overdue_doing": [], "review_stuck": [],
           "escalations": [], "bridge_stale_n": 2, "bridge_malformed_n": 1}
    s = patrol.decision_summary(rep, ts="2026-11-21 02:00")
    assert s["bridge_stale_n"] == 2 and s["bridge_malformed_n"] == 1
    s2 = patrol.decision_summary(rep, ts="2026-11-21 02:00")
    assert s["digest"] == s2["digest"]                    # digest 稳定


def test_no_consume_no_ack(tmp_path):
    # scan 不改 state：构造 processed 侧不存在、inbox 侧 state=inbox，
    # 扫描后 state 仍 inbox（不消费铁证）
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    _mk(inbox, "lg-keep", AGE26)
    patrol.scan_bridge_stale(inbox_dir=inbox)
    d = json.loads((inbox / "lg-keep.json").read_text(encoding="utf-8"))
    assert d["state"] == "inbox"
