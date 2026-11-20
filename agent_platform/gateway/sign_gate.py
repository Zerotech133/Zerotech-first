# -*- coding: utf-8 -*-
"""gateway/sign_gate.py —— 运行时签字闸判定模块（SIGN-GATE-ORDER-v1 G1）。

职责（纯函数，零 IO 副作用）：
  classify(seat, action) -> GateDecision
      依据 org.json 签字权口径（L0/L1/L2 + premise_overturn_triggers），
      对「席位 × 动作」给出闸判定：
        allow            —— L0/L1 常规，放行（dry-log 仍记日志）
        needs_approval   —— L2 级动作：须 approvals.db 凭据（enforce 模式无凭据拒）
        premise_overturn —— 黑天鹅级（战争/金融危机/油价巨震/系统崩盘类
                            「推翻既有前提」）：须人类会签（老田批），最高档
  verify(approval_id) 由 serve 侧在 enforce 模式查 approvals.db（本模块只给判定）。

口径来源（commit a0db93417，SIGN-REFORM-ORDER-v1）：
  - L2_requires_human：真实资金/实盘、对外客户消息、不可逆删除真实数据、
    密钥凭据、上线发布（正式 GO）、编制与预算变更；
  - premise_overturn_triggers：战争、金融危机、油价巨震、系统崩盘等
    「推翻既有前提/外部宏观黑天鹅」——仅此类才触发人类会签。

纪律：本模块不读文件、不联网、不写状态；判定表与 org.json 文本解耦
（关键词表内置，org.json 变更时由测试守护同步）。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

# ---------------------------------------------------------------- 常量
GATE_SCHEMA = "sign-gate/v1"

# 生效模式（SIGN-GATE-ORDER-v1 A0 实点：先 dry-log 3 天）
MODE_DRY_LOG = "dry_log"   # 只记日志，零阻断（本令生效模式）
MODE_ENFORCE = "enforce"   # needs_approval 无凭据 → 拒；切此模式须另句令

# 拦截范围（A0 2026-11-18 实点：仅 INTEL0；A0 2026-11-21 00:09「批」：扩四马席）
# 各席 L2 面（第二层分层签字）：马良=新增采集源上线/马谡=归因结论正式发布/
# 马钧=KG 写面（与 W2 同族）/马岱=情绪产品 schema 变更。
# 注：L2 关键词口径不变（L2_KEYWORDS 通用），各席专属面由关键词+席位组合命中。
GATED_SEATS = frozenset({"INTEL0", "OSINT1", "ANALYST1", "MAJUN1", "MADAI1", "VID1"})

# 审批凭据库（与 intel_wiring/approvals 同源）
APPROVALS_DB_PATH = Path(__file__).resolve().parents[1] / "data" / "approvals" / "approvals.db"

# L2 关键词表（org.json L2_requires_human 口径）
L2_KEYWORDS = (
    ("真实资金",), ("实盘",), ("对外客户消息",), ("对外发布",),
    ("不可逆删除",), ("密钥",), ("凭据",), ("上线发布",), ("正式 GO",),
    ("编制与预算",), ("预算变更",), ("push",), ("外发",),
)

# 四马席专属 L2 面（A0 2026-11-21 批：第二层分层签字）——席位×关键词组合命中
# 语义：该席位做这类动作=其职能面的 L2 级变更，须走凭据闸。
SEAT_L2_FACES = {
    "OSINT1": (
        ("新增采集源", "上线"), ("采集源", "上线"), ("新源", "入库"),
        ("COLLECT_REGISTER", "新增"),
    ),
    "ANALYST1": (
        ("归因结论", "发布"), ("正式成品", "出"), ("S0", "准出"),
        ("conclusion_signature", "签"),
    ),
    "MAJUN1": (
        ("KG", "写入"), ("图谱", "写面"), ("neo4j", "merge"),
        ("AnalysisFinding", "回填"),
    ),
    "MADAI1": (
        ("情绪产品", "schema"), ("SENT", "变更"), ("数据产品", "上线"),
    ),
    "VID1": (
        ("视频源", "上线"), ("采集账号", "新增"), ("ASR", "切换"),
        ("远端", "删除"), ("产线", "停"), ("YouTube", "启用"),
    ),
}

# 黑天鹅级（premise_overturn_triggers 口径）
PREMISE_KEYWORDS = (
    ("战争",), ("金融危机",), ("油价巨震",), ("系统崩盘",),
    ("推翻既有前提",), ("宏观黑天鹅",),
)


@dataclass
class GateDecision:
    """闸判定结果。"""

    seat: str
    action: str
    verdict: str            # allow / needs_approval / premise_overturn
    reason: str
    mode: str = MODE_DRY_LOG
    keywords_hit: list = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "schema": GATE_SCHEMA,
            "seat": self.seat,
            "action": self.action,
            "verdict": self.verdict,
            "reason": self.reason,
            "mode": self.mode,
            "keywords_hit": list(self.keywords_hit),
        }


def _hit(text: str, table) -> list:
    text_l = text.lower()
    out = []
    for group in table:
        if all(k.lower() in text_l for k in group):
            out.append("/".join(group))
    return out


def classify(seat: str, action: str, mode: str = MODE_DRY_LOG) -> GateDecision:
    """判定「席位 × 动作」的闸结果。纯函数。

    - 席位不在 GATED_SEATS → 一律 allow（不在拦截范围，仅记日志供审计）；
    - premise_overturn 优先于 L2（黑天鹅是 L2 的超集顶档）；
    - L2 命中 → needs_approval；其余 → allow。
    """
    seat = str(seat or "").strip()
    action = str(action or "").strip()
    if seat not in GATED_SEATS:
        return GateDecision(
            seat=seat, action=action, verdict="allow",
            reason="seat_not_gated", mode=mode)
    premise = _hit(action, PREMISE_KEYWORDS)
    if premise:
        return GateDecision(
            seat=seat, action=action, verdict="premise_overturn",
            reason="premise_overturn_triggers_hit",
            mode=mode, keywords_hit=premise)
    l2 = _hit(action, L2_KEYWORDS)
    if not l2:
        # 四马席专属面（A0 2026-11-21 批）：通用词未中但席位面命中→同样 needs_approval
        face = SEAT_L2_FACES.get(seat)
        if face:
            l2 = _hit(action, face)
    if l2:
        return GateDecision(
            seat=seat, action=action, verdict="needs_approval",
            reason="L2_requires_human_hit",
            mode=mode, keywords_hit=l2)
    return GateDecision(
        seat=seat, action=action, verdict="allow",
        reason="routine_L0_L1", mode=mode)


def gate_block(decision: GateDecision, has_approval: bool) -> bool:
    """enforce 模式下是否阻断。dry_log 恒 False（零阻断，A0 实点）。"""
    if decision.mode == MODE_DRY_LOG:
        return False
    if decision.verdict == "allow":
        return False
    if decision.verdict == "premise_overturn":
        return not has_approval   # 黑天鹅级同样走人类批（老田签名凭据）
    if decision.verdict == "needs_approval":
        return not has_approval
    return False


__all__ = [
    "GateDecision", "classify", "gate_block",
    "MODE_DRY_LOG", "MODE_ENFORCE", "GATED_SEATS",
    "GATE_SCHEMA", "L2_KEYWORDS", "PREMISE_KEYWORDS",
]
