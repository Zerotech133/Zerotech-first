# -*- coding: utf-8 -*-
"""人工分型覆盖表（schema ``unit_class_override.v2``）：读取与匹配的唯一真相源。

为什么需要它
------------
中文交易视频讲方法论几乎都用口语句式（「我们要求…」「至少要大于8%」「我们定义是…」），
规则里的 METH 正则（定义/规则/标准/口诀）看不见它们；同时长文本天然 TIME 词更多
→ 规则文件头「已知缺陷」第 4 条已登记「系统性偏 T」。

**实测口径（全库 1378 条视频号视频）**：此类「METH<3 但口语方法论信号≥3」仅 3 条（0.2%），
不构成系统性词表失效 —— 所以**不动规则基线**（v1/v2/v2.1 判定逻辑一字不改），
个案走本覆盖表：可审、可回滚、留痕，不污染归因锚点。

两种作用域
----------
  scope="video" → 匹配 (project_id, video_key)，覆盖该视频**全部**单元
                  （对应 units_v2 的视频级分型语义：一个视频一个 class）
  scope="unit"  → 匹配 (project_id, video_key, unit_id)，只覆盖指定单元
                  （对应 unit_classify 的单元级语义：这一段本身能不能抽出知识）

职责边界
--------
本模块是**纯数据层**：只回答「该 unit 要不要被人工裁决覆盖成什么」，
不含任何 M/T/U 判定逻辑。规则判定仍归 units_v2 / unit_classify 各自负责，
两者都只在这里取「覆盖意见」，避免同一张表的格式与匹配语义在两处漂移。

失败姿态
--------
表不存在 → 静默退回规则判定（首次接入，表还没建属正常状态）；
表存在但损坏 / 条目缺 reason / reviewed_by → **拒载该条并显式告警**，
绝不因为表的问题中断流水线。
"""
from __future__ import annotations

import json
from pathlib import Path

SCHEMA_VERSION = "unit_class_override.v2"
DEFAULT_PATH = Path(
    r"C:\项目\老田的AI助手\agent_platform\registry\unit_class_overrides.json"
)
VALID_CLASSES = ("M", "T", "U")
VALID_SCOPES = ("video", "unit")


def _empty_table() -> dict:
    return {"video": {}, "unit": {}}


def load_overrides(path: Path | None = None) -> tuple[dict, list[str]]:
    """加载覆盖表 → (table, 拒绝原因列表)。

    table 结构：``{"video": {(pid, vk): item}, "unit": {(pid, vk, uid): item}}``
    拒载原因逐条返回，由调用方决定告警还是静默。
    """
    p = Path(path) if path else DEFAULT_PATH
    if not p.exists():
        return _empty_table(), []
    try:
        doc = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return _empty_table(), [f"覆盖表不可读: {p} ({type(exc).__name__})"]

    table = _empty_table()
    rejected: list[str] = []
    for item in doc.get("overrides") or []:
        if not isinstance(item, dict):
            rejected.append("条目不是对象，已跳过")
            continue
        pid = str(item.get("project_id") or "").strip()
        vk = str(item.get("video_key") or "").strip()
        cls = str(item.get("unit_class") or "").strip().upper()
        scope = str(item.get("scope") or "video").strip().lower()
        reason = str(item.get("reason") or "").strip()
        reviewer = str(item.get("reviewed_by") or "").strip()

        if not pid or not vk:
            rejected.append("缺 project_id 或 video_key")
            continue
        if cls not in VALID_CLASSES:
            rejected.append(f"{pid}/{vk}: unit_class 非法 {cls!r}")
            continue
        if scope not in VALID_SCOPES:
            rejected.append(f"{pid}/{vk}: scope 非法 {scope!r}（可选 {VALID_SCOPES}）")
            continue
        if not reason or not reviewer:
            rejected.append(f"{pid}/{vk}: 缺 reason 或 reviewed_by（无据覆盖拒载）")
            continue

        if scope == "unit":
            uid = str(item.get("unit_id") or "").strip()
            if not uid:
                rejected.append(f"{pid}/{vk}: scope=unit 但缺 unit_id")
                continue
            table["unit"][(pid, vk, uid)] = item
        else:
            table["video"][(pid, vk)] = item
    return table, rejected


def lookup(rec: dict, table: dict | None) -> dict | None:
    """按 unit 精确匹配优先、video 匹配兜底，返回覆盖项（无则 None）。

    rec 只需含 project_id / video_key / unit_id 三个键。
    unit 级覆盖优先于 video 级覆盖 —— 更细的裁决压过更粗的裁决。
    """
    if not table:
        return None
    pid = str(rec.get("project_id") or "")
    vk = str(rec.get("video_key") or "")
    uid = str(rec.get("unit_id") or "")
    if uid:
        hit = table.get("unit", {}).get((pid, vk, uid))
        if hit is not None:
            return hit
    return table.get("video", {}).get((pid, vk))


def override_ref(item: dict) -> str:
    """生成可追溯引用串，写进记录里，让「为什么这条被改判」在数据层就能查。"""
    pid = str(item.get("project_id") or "")
    vk = str(item.get("video_key") or "")
    scope = str(item.get("scope") or "video")
    uid = str(item.get("unit_id") or "")
    tail = uid if scope == "unit" else vk
    return f"{DEFAULT_PATH.name}#{scope}:{pid}/{tail}"
