# -*- coding: utf-8 -*-
"""M1 议题接线：问题条目 → 争议议题包（蓝图 §8.3 M1，CMP-171）。

输入（问题条目 JSON，字段兼容中英双名）：
    {id, 来源/ source, 证据/ evidence(path+line), severity,
     归属席位/ owner_seat, 建议动作/ suggested_action, 状态/ status}

放行条件（plan §4.2 逐字）：
    severity≥黄 且 含争议字段；绿级或不含争议一律拒收。

输出（议题包 JSON）：
    topic / evidence[] / red_position / blue_position / scoring_schema
    scoring_schema 口径对齐 d1_debate_quality.SCHEMA（单一真源 import，不抄常数）。

边界：本模块产物是议题输入不是执行指令：not_a_verdict=true，
多空结论不直接触发交易/上线；终裁权归 D1 主席终裁 / 议会厅否决权 / 人。
"""

from debate_pipeline._paths import ensure_platform_on_path

ensure_platform_on_path()

from d1_debate_quality import SCHEMA as SCORING_SCHEMA  # noqa: E402
from d1_debate_quality import WEIGHTS as SCORING_WEIGHTS  # noqa: E402

TOPIC_PACK_SCHEMA = "debate_topic_pack/v1"

# severity 序：绿(0) < 黄(1) < 橙(2) < 红(3)；"≥黄" = rank ≥ MIN_SEVERITY
SEVERITY_RANK = {
    "绿": 0, "green": 0, "蓝": 0, "blue": 0, "info": 0, "low": 0,
    "黄": 1, "yellow": 1, "warn": 1, "warning": 1, "medium": 1, "mid": 1,
    "橙": 2, "orange": 2, "high": 2,
    "红": 3, "red": 3, "critical": 3, "crit": 3, "severe": 3,
}
MIN_SEVERITY_RANK = 1

# 争议字段识别：布尔 True 或非空文本都算含争议（键名兼容中英）
_CONTESTED_BOOL_KEYS = ("contested", "is_contested", "disputed", "争议", "有争议")
_CONTESTED_TEXT_KEYS = (
    "controversy", "contested_point", "dispute", "disputed_point",
    "争议点", "争议描述", "争议内容", "争议字段",
)

# 问题条目字段名兼容表：标准名 → 可能出现的别名
_FIELD_ALIASES = {
    "id": ("id", "entry_id", "issue_id", "编号"),
    "source": ("source", "来源", "来源席位"),
    "evidence": ("evidence", "证据", "evidence_refs"),
    "severity": ("severity", "级别", "严重度", "severity_level"),
    "owner_seat": ("owner_seat", "归属席位", "seat", "负责人席位"),
    "suggested_action": ("suggested_action", "建议动作", "建议", "action"),
    "status": ("status", "状态"),
}


def _field(entry, name):
    """按别名表取字段值（首个非空者胜）。"""
    for key in _FIELD_ALIASES[name]:
        value = entry.get(key)
        if value not in (None, ""):
            return value
    return None


def severity_rank(entry):
    """归一 severity → 0~3；未知等级返回 None（fail-closed，不放行）。"""
    raw = _field(entry, "severity")
    if raw is None:
        return None
    return SEVERITY_RANK.get(str(raw).strip().lower())


def is_contested(entry):
    """争议字段判定：布尔真 或 非空争议文本。"""
    for key in _CONTESTED_BOOL_KEYS:
        value = entry.get(key)
        if isinstance(value, bool) and value:
            return True
        if isinstance(value, str) and value.strip():
            return True
    for key in _CONTESTED_TEXT_KEYS:
        value = entry.get(key)
        if isinstance(value, str) and value.strip():
            return True
        if isinstance(value, (list, tuple)) and value:
            return True
    return False


def _normalize_evidence(raw):
    """证据归一为 [{path, line, note}]；字符串支持 "path:line" 形态。"""
    if raw is None:
        return []
    items = raw if isinstance(raw, (list, tuple)) else [raw]
    out = []
    for item in items:
        if isinstance(item, dict):
            rec = {
                "path": str(item.get("path") or item.get("file") or item.get("文件") or ""),
                "line": item.get("line") if item.get("line") is not None
                else item.get("行"),
                "note": str(item.get("note") or item.get("摘要") or ""),
            }
        else:
            text = str(item).strip()
            path, line, note = text, None, ""
            if ":" in text and text.rsplit(":", 1)[1].isdigit():
                path, line = text.rsplit(":", 1)
                line = int(line)
            rec = {"path": path, "line": line, "note": note}
        if rec["path"]:
            out.append(rec)
    return out


def _topic_text(entry_id, source, evidence, action):
    first = evidence[0]["path"] if evidence else "（无路径）"
    where = "%s:%s" % (first, evidence[0]["line"]) if evidence and evidence[0]["line"] else first
    return "%s 条目 %s 在 %s 提出的《%s》是否成立" % (
        source or "未知来源", entry_id, where, action or "原建议动作")


def generate_topic_pack(entry):
    """问题条目 → 议题包。

    返回 {"ok": bool, "reason": str, "pack": dict|None}；
    拒收 reason ∈ severity_below_threshold / no_contested_field / missing_id /
    bad_entry / unknown_severity。
    """
    if not isinstance(entry, dict):
        return {"ok": False, "reason": "bad_entry", "pack": None}
    entry_id = _field(entry, "id")
    if not entry_id:
        return {"ok": False, "reason": "missing_id", "pack": None}

    rank = severity_rank(entry)
    if rank is None:
        return {"ok": False, "reason": "unknown_severity", "pack": None}
    if rank < MIN_SEVERITY_RANK:
        return {"ok": False, "reason": "severity_below_threshold", "pack": None}

    if not is_contested(entry):
        return {"ok": False, "reason": "no_contested_field", "pack": None}

    source = _field(entry, "source") or "未知来源"
    owner_seat = _field(entry, "owner_seat") or "未登记席位"
    action = _field(entry, "suggested_action") or "原建议动作"
    status = _field(entry, "status") or ""
    evidence = _normalize_evidence(_field(entry, "evidence"))
    contested_text = ""
    for key in _CONTESTED_TEXT_KEYS + _CONTESTED_BOOL_KEYS:
        value = entry.get(key)
        if isinstance(value, str) and value.strip():
            contested_text = value.strip()
            break

    pack = {
        "schema": TOPIC_PACK_SCHEMA,
        "topic_id": "TP-%s" % entry_id,
        "source_entry_id": entry_id,
        "topic": _topic_text(entry_id, source, evidence, action),
        "source_entry": {
            "id": entry_id,
            "source": source,
            "severity": _field(entry, "severity"),
            "owner_seat": owner_seat,
            "suggested_action": action,
            "status": status,
        },
        "evidence": evidence,
        "red_position": {
            "seat": "adversarial-review",
            "role": "red",
            "stance": "challenge",
            "brief": "质询%s的《%s》：请给出完整证据链与可证伪判据%s"
                     % (owner_seat, action,
                        "；争议点：%s" % contested_text if contested_text else ""),
        },
        "blue_position": {
            "seat": owner_seat,
            "role": "blue",
            "stance": "defend",
            "brief": "就《%s》陈述依据并逐条回应质询" % action,
        },
        "scoring_schema": SCORING_SCHEMA,
        "scoring_weights": dict(SCORING_WEIGHTS),
        "not_a_verdict": True,
        "advisory": True,
        "replaces_d1": False,
    }
    return {"ok": True, "reason": "generated", "pack": pack}
