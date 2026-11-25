# -*- coding: utf-8 -*-
"""test_onboarding_approval.py — 入职核查与审批分级用例（2026-11-25）。

锁住两条口径：
  1 入职要素七项齐全才算「已入职」；汇报线终点是人类（A0 的 reports_to=老田）也是有效；
  2 审批分级：L3 人定夺 / L2 参谋长线 / L1 部门主官 —— 「该马超审批的才该马超审批」。
"""
from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import audit_onboarding as O  # noqa: E402
import grade_approvals as G  # noqa: E402


# ---------------- 入职要素 ----------------
def test_elements_are_seven():
    assert len(O.ELEMENTS) == 7
    ids = [e[0] for e in O.ELEMENTS]
    assert ids == ["E1", "E2", "E3", "E4", "E5", "E6", "E7"]


def test_workspace_and_cap_found_for_ai1():
    """AI1 的工作区与能力卡在 legion_agents/zhuge（别名目录），不能判缺。"""
    ok_ws, d = O.has_workspace("AI1", "ai1")
    assert ok_ws and d is not None and d.name == "zhuge"
    ok_cap, p = O.has_cap("AI1", "ai1")
    assert ok_cap and p is not None and "zhuge" in str(p).lower()


def test_reports_to_human_is_valid():
    """A0 的 reports_to 是「老田」（人类），这条汇报线必须算有效，否则参谋长没有上级。"""
    org = G.load_org()
    a0 = None
    for dep in org["departments"]:
        for pr in dep.get("agent_profiles") or []:
            if pr.get("agent_id") == "A0":
                a0 = pr
    assert a0 is not None and a0.get("reports_to") == "老田"


def test_script_carrier_seat_has_env_false():
    """HOUFENG_PREOPEN 是脚本型载体：没有 .env 但必须有 carrier_name。"""
    m = O.B.resume_meta("HOUFENG_PREOPEN")
    assert m.get("carrier_name"), m
    assert not O.B._env_ready(O.B._resolve_profile("HOUFENG_PREOPEN", m.get("profile") or ""))


# ---------------- 审批分级 ----------------
def _ctx():
    org = G.load_org()
    return G.build_matrix(org)


def test_head_of_intel_is_machao():
    """情报部主官必须是 INTEL0 马超 —— 该马超审批的才到马超。"""
    seats, heads = _ctx()
    assert heads.get("情报部") == "INTEL0"


def test_head_of_command_line_is_a0():
    """直属参谋长线主官 = A0（不是 OPT1 枣祗）。"""
    seats, heads = _ctx()
    assert heads.get("直属参谋长线") == "A0"


def test_intra_department_goes_to_head():
    seats, heads = _ctx()
    lv, who, why = G.grade("补全实体消歧判据", "quant", seats, heads, "KGMAP1")
    assert (lv, who) == ("L1", "INTEL0"), (lv, who, why)
    assert "情报部" in why[0]


def test_cross_department_goes_to_a0():
    seats, heads = _ctx()
    lv, who, why = G.grade("跨部门协同：研发与情报联调图谱", "quant", seats, heads, "KGMAP1")
    assert lv == "L2" and who == "A0"


def test_org_change_is_l3():
    seats, heads = _ctx()
    lv, who, _ = G.grade("改 org.json 编制，新增 3 席", "", seats, heads, "AI1")
    assert (lv, who) == ("L3", "老田")


def test_money_and_delete_are_l3():
    seats, heads = _ctx()
    for desc in ("paper_book 实盘下单接口", "rm -rf 清理目录", "轮换 API 密钥"):
        lv, who, _ = G.grade(desc, "quant", seats, heads, "TR1")
        assert (lv, who) == ("L3", "老田"), desc


def test_owner_outside_roster_goes_to_a0():
    """owner 是会话身份（DSH-Lead）时没有部门主官可批，必须归参谋长线而不是假装 L1。"""
    seats, heads = _ctx()
    lv, who, why = G.grade("常规缺陷修复", "quant", seats, heads, "DSH-Lead")
    assert lv == "L2" and who == "A0"
    assert "不在编制" in why[0]


def test_rules_are_declared_for_audit():
    assert len(G.L3_RULES) >= 5 and len(G.L2_RULES) >= 3
    names = [n for n, _ in G.L3_RULES]
    assert "资金/交易" in names and "改编制" in names
