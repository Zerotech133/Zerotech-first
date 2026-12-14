# -*- coding: utf-8 -*-
"""t131：reproducible → 结果层 tradable 准入标记（四条判据）。"""
import json
import os
import sys

import pytest

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "quant_backtest"))
sys.path.insert(0, os.path.join(REPO, "portal"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from general_bt import contracts as C          # noqa: E402
from general_bt import get_result, run_general_job  # noqa: E402
from test_general_bt import _payload, make_snapshot, jobdir  # noqa: E402,F401


def test_legal_snapshot_is_tradable(tmp_path, jobdir):
    """判据 1：declared == actual → tradable=true，tradable_reason 缺省（None）。"""
    snap = make_snapshot(str(tmp_path / "snap"), n=40)
    st, body = run_general_job(_payload(snap))
    assert st == 200 and body.get("ok"), body
    res = get_result(body["job"])[1]["result"]
    assert res["tradable"] is True
    assert res.get("tradable_reason") is None
    assert res["snapshot"]["reproducible"] is True


def test_missing_manifest_sha_is_not_tradable(tmp_path, jobdir):
    """判据 2：清单缺 sha256（sha_mismatch is None）→ 200，但 tradable=false + 原因。"""
    snap = make_snapshot(str(tmp_path / "snap"), n=40)
    fp = os.path.join(str(snap), "snapshot_manifest.json")
    man = json.load(open(fp, encoding="utf-8"))
    man.pop("sha256", None)          # 清单不再声明哈希
    json.dump(man, open(fp, "w", encoding="utf-8"))

    st, body = run_general_job(_payload(snap))
    assert st == 200 and body.get("ok"), body          # 研究/回测仍要能跑
    res = get_result(body["job"])[1]["result"]
    assert res["tradable"] is False
    assert res["tradable_reason"] == "snapshot_not_reproducible"
    assert res["snapshot"]["sha_mismatch"] is None
    assert res["snapshot"]["reproducible"] is False


def test_sha_mismatch_still_400(tmp_path, jobdir):
    """判据 3：sha_mismatch is True → 仍 400（行为不变，不进入结果层）。"""
    snap = make_snapshot(str(tmp_path / "snap"), n=40)
    fp = os.path.join(str(snap), "snapshot_manifest.json")
    man = json.load(open(fp, encoding="utf-8"))
    man["sha256"] = "0" * 64
    json.dump(man, open(fp, "w", encoding="utf-8"))

    st, body = run_general_job(_payload(snap))
    assert st == 400, body
    assert "snapshot_manifest_sha_mismatch" in json.dumps(body, ensure_ascii=False)
    assert "job" not in body, "被拒的请求不得留下 job"


def test_tradability_single_source():
    """补充：规则只在 contracts 里算（runner 不重算），边界值可直测。"""
    assert C.tradability({"reproducible": True}) == (True, None)
    assert C.tradability({"reproducible": False}) == (False, "snapshot_not_reproducible")
    assert C.tradability({}) == (False, "snapshot_not_reproducible")
    assert C.tradability(None) == (False, "snapshot_not_reproducible")
