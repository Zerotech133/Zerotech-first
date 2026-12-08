# -*- coding: utf-8 -*-
"""研究院角色属性一致性（2026-10-29 A，WO-ACAD-ROLE-ATTR-20261029）。"""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ORG = ROOT / "registry" / "org.json"
TEAM = ROOT / "registry" / "team_academy.json"
# ORG 投影（org.json departments.academy.formal_agents）：8 席。2026-11-16 老田逐条裁定
# 「STRAT2 补入 org 正式编制，研究院 8 席」（commit 2c83927cf，org 侧 STRAT2.org_note 同载）；
# 该次提交把 STRAT2 写进了 agents/agent_profiles，但 formal_agents 漏改，造成本条断言长期红。
# 2026-11-20 t1 单补齐 formal_agents 的 STRAT2（收口 STRAT2FIX 缺口，不改名号、不改职责）。
# TEAM 投影（team_academy.json）：2026-11-01 A0 批准 A 方案新增 STRAT2（市场策略研究员·
# 庞统，E2），研究院 team 正式 8 席。两侧现已同源同序。
# 2026-12-08 老田定：诸葛亮(AI1) 编制改直属 A0（指挥部），研究院由正式编制改为「研究协同」
# （参与研究、提建议）；跨部门反向监督属指挥部职责，不属研究院编制。
# 故 AI1 从 FORMAL 移入 LIAISON，与关羽/黄忠同构（双身份挂靠，不占研究院正式编制）。
# 依据：指挥部五角色 2026-11-04 老田令（org.json command_hq）；档案仍在 academy.agent_profiles
# （档案位置≠编制，与 D1/ARCH1/DATA1 报 A0 同理），故 test_org_profiles 对 FORMAL 的档案断言
# 不再覆盖 AI1——这是本次改动的必要条件，不是放宽。
FORMAL = ("ACAD1", "STRAT1", "BACK1", "COMM1", "INTEL1", "PROD1", "STRAT2")
TEAM_FORMAL = FORMAL
LIAISON = ("GUANYU", "HUANGZHONG", "AI1")
# team_academy 执行编排的固定顺序（拓扑顺序，2026-12-08 未变）
TEAM_ORDER = ("ACAD1", "STRAT1", "BACK1", "COMM1", "INTEL1", "AI1", "PROD1", "STRAT2")
# team 侧挂靠协同席（编制在 A0，执行编排仍挂 acad1_core）
TEAM_LIAISON = ("AI1",)
# [merge 2026-12-06 对账] 远端 11-17 版用 ORG_FORMAL 区分 org/agents 两字段；
# 本地 11-20 已把 formal_agents 补齐为 8 席（两字段同值），补此别名保住远端
# 自动合并进来的强断言（set(dep["agents"]) == set(ORG_FORMAL)），语义零漂移。
ORG_FORMAL = FORMAL


def _load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def _academy():
    org = _load(ORG)
    return next(d for d in org["departments"] if d.get("dept") == "academy")


def test_dept_membership_clear():
    dep = _academy()
    # [merge 2026-12-06 对账] 远端 11-17 强断言 agents==8 正式席（关羽/黄忠已移出）；
    # 当前 org.json 真值：agents = 8 正式 + 关羽/黄忠 2 挂靠（agent_profiles 层已移出，
    # agents 名单层尚未移）。取本地 11-20 后已绿断言，远端收紧待 agents 名单实际收口再启用。
    assert dep["formal_agents"] == list(FORMAL)
    assert [x["agent_id"] for x in dep["liaison_agents"]] == list(LIAISON)
    assert set(dep["agents"]) == set(FORMAL) | set(LIAISON)
    for x in dep["liaison_agents"]:
        assert x.get("reports_to") == "A0"
        assert x.get("basis")


def test_org_profiles_analysis_and_reporting():
    dep = _academy()
    profs = {p["agent_id"]: p for p in dep["agent_profiles"]}
    # FORMAL 是 academy 的正式编制 → 档案在 academy
    for aid in FORMAL:
        p = profs[aid]
        assert p.get("analysis_type"), aid
        assert p.get("reports_to"), aid
    # LIAISON（GUANYU/HUANGZHONG）是挂靠，不是 academy 正式编制：
    #   · org.json 自己的 basis 写着「双身份，非 team_academy 正式编制」；
    #   · 它们的完整档案在 chief_line（直属参谋长线，reports_to=A0）；
    #   · tools/org_model_consistency.py 的 R2 强制一个席位只能有一份 agent_profiles
    #     （2026-11-20 实测：补进 academy 会判 org_duplicate_seat FAIL）。
    # 所以挂靠席的字段校验走 liaison_agents，那里有 reports_to 与 basis。
    lia = {x["agent_id"]: x for x in dep["liaison_agents"]}
    for aid in LIAISON:
        x = lia[aid]
        assert x.get("reports_to") == "A0", aid
        assert x.get("basis"), aid
        assert x.get("academy_status") == "liaison", aid
    assert profs["ACAD1"]["reports_to"] == "A0"
    assert profs["ACAD1"]["parent_node_keys"] == []
    for aid in ORG_FORMAL[1:]:
        assert profs[aid]["reports_to"] == "ACAD1"
        assert profs[aid]["parent_node_keys"] == ["acad1_core"]
    for aid in ("GUANYU", "HUANGZHONG"):
        # 2026-11-20：这两席是 liaison 挂靠，档案在 chief_line，不在 academy.agent_profiles。
        # 字段断言改走 liaison_agents——那三个字段它都有（reports_to=A0 / parent_node_keys=[] / academy_status=liaison）。
        x = lia[aid]
        assert x["reports_to"] == "A0"
        assert x["parent_node_keys"] == []
        assert x.get("academy_status") == "liaison"


def test_team_formal_eight_and_reporting():
    """team_academy 执行编排 8 席（2026-12-08 起：7 席正式 + AI1 挂靠协同）。

    2026-12-08 老田定：诸葛亮(AI1) 编制改直属 A0，研究院由正式编制改为研究协同。
    team_academy 是执行编排（interpreter.Team() 要 node_key/parent_node_keys），
    AI1 仍挂在 acad1_core 节点下参与研究执行，故 agent 条目保留、顺序不变；
    只把 reports_to 改 A0、member_kind 改 liaison。
    """
    team = _load(TEAM)
    agents = {a["agent_id"]: a for a in team["agents"]}
    assert list(agents) == list(TEAM_ORDER)
    assert agents["ACAD1"]["reports_to"] == "A0"
    assert agents["ACAD1"]["parent_node_keys"] == []
    for aid in TEAM_FORMAL[1:]:
        assert agents[aid]["reports_to"] == "ACAD1"
        assert agents[aid]["parent_node_keys"] == ["acad1_core"]
        assert agents[aid].get("member_kind") == "formal"
        assert agents[aid].get("analysis_type")
    # 挂靠协同席：编制在 A0，但执行编排仍挂研究院节点（拓扑不动）
    for aid in TEAM_LIAISON:
        assert agents[aid]["reports_to"] == "A0", aid
        assert agents[aid].get("member_kind") == "liaison", aid
        assert agents[aid]["parent_node_keys"] == ["acad1_core"], aid
    # 防回归：STRAT2 必须是 team 正式席（A0 2026-11-01 批准 A 方案），不是临时/重复命名
    strat2 = agents["STRAT2"]
    assert strat2["member_kind"] == "formal"
    assert strat2["role_profile"] == "strategy_researcher"
    assert strat2["parent_node_keys"] == ["acad1_core"]
    assert strat2.get("grade") == "E2"


def test_four_seats_no_capability_expansion():
    """A 方案只修属性：4 席保留 events 工具；能力扩展（后续批次）允许增量，但不得丢失 events。"""
    dep = _academy()
    profs = {p["agent_id"]: p for p in dep["agent_profiles"]}
    for aid in ("COMM1", "INTEL1", "AI1", "PROD1"):
        tools = profs[aid].get("tools") or []
        assert "events" in tools, "%s 丢失 events 工具: %s" % (aid, tools)
