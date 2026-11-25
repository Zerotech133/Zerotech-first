# -*- coding: utf-8 -*-
"""build_department_duty.py — 「部门 → 应接什么活」映射 + 空转席位派单建议（2026-11-25）。

两件事一份产物：
  1. duty map：每个部门的历史任务分布（project/状态）、席位能力汇总、该部门该接的活类型；
  2. --suggest：对「有载体、零在办任务」的空转席位，给出「这席能接什么活」的建议清单。

纪律：
- **只读**：读 org.json / resume / 派生能力卡 / tasks.json，只写 `work/p1/` 下的映射与建议。
- **不派单**：本工具只产建议，落不落单由人（老田）拍板 —— 对应 (b) 选项。
- 活类型是**规则映射**（部门名 + 席位 skills），不调模型，可复跑、可审计。

用法：
  python -X utf8 tools/build_department_duty.py              # 出映射 + 建议
  python -X utf8 tools/build_department_duty.py --json       # 机器读
  python -X utf8 tools/build_department_duty.py --md         # 人读报告
"""
from __future__ import annotations

import argparse
import collections
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
TOOLS = REPO / "tools"
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

AP = REPO / "agent_platform"
ORG = AP / "registry" / "org.json"
HR = AP / "hr"
LEGION = REPO / "legion_agents"
TASKS = REPO / ".worktrees" / "tasks.json"
OUT_DIR = REPO / "work" / "p1"
BEIJING = timezone(__import__("datetime").timedelta(hours=8))

import build_console_data as B  # noqa: E402

# 部门 → 该接的活（规则映射；改这里就是改派单口径，必须留痕）
DEPT_DUTY = {
    "研发部": ["代码实现", "缺陷修复", "接口开发", "前端页面", "测试补齐", "重构与迁移"],
    "量化交易部": ["策略研究", "回测验证", "信号生成", "交易执行核对", "风控阈值"],
    "数据智能部": ["数据采集", "数据清洗", "因子计算", "数据契约与口径", "覆盖率补全"],
    "情报部": ["情报采集", "实体识别", "图谱补全", "事件研判", "线索溯源"],
    "研究院": ["研究方法论", "评测体系", "能力抽象", "评审与判例", "研发方向建议"],
    "质量工程部": ["测试设计", "回归验证", "安全审计", "质量门禁", "缺陷归因"],
    "产品管理部": ["需求梳理", "PRD 与验收判据", "路线图", "交互与视觉设计", "竞品研究"],
    "运行体部": ["计划任务巡检", "服务看护", "JEV 判定", "退出码审计", "运维处置"],
    "风控部": ["风险敞口检查", "规则合规校验", "异常交易识别", "阈值校准"],
    "通信与客户服务部": ["通知投递", "飞书卡片", "客户问答", "话术与 SLA", "投诉闭环"],
    "合规法务部": ["合规审查", "留痕与授权核对", "协议文本", "风险提示"],
    "市场部": ["市场研究", "内容生产", "渠道运营", "素材审核"],
    "直属参谋长线": ["跨部门协调", "验收与结案", "决策记录", "督办与催办", "编制与人事"],
    "数据智能部·因子": ["因子挖掘", "因子验证", "去重与显著性"],
}

DUTY_BY_KEYWORD = [
    (("研发", "DEV", "ARCH", "OPS", "DOC"), "研发部"),
    (("量化", "策略", "交易"), "量化交易部"),
    (("数据", "因子", "FACTOR"), "数据智能部"),
    (("情报", "图谱", "线索", "INTEL"), "情报部"),
    (("研究", "方法论", "ACAD"), "研究院"),
    (("质量", "QA", "SEC"), "质量工程部"),
    (("产品", "设计", "DSGN", "PM"), "产品管理部"),
    (("运行", "JEV", "WATCH", "LARK"), "运行体部"),
    (("风控", "R1", "R2", "R3"), "风控部"),
    (("通信", "客户", "LUSU", "DENGZHI"), "通信与客户服务部"),
    (("合规", "法务", "LEG"), "合规法务部"),
    (("市场", "MKT"), "市场部"),
    (("参谋长", "指挥部", "A0", "GUANYU", "ZHAOYUN", "HUANGZHONG"), "直属参谋长线"),
]


def dept_duty(dept: str) -> list:
    if dept in DEPT_DUTY:
        return DEPT_DUTY[dept]
    for keys, target in DUTY_BY_KEYWORD:
        if any(k in dept for k in keys):
            return DEPT_DUTY.get(target, [])
    return []


def load_org():
    try:
        return json.loads(ORG.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"departments": []}


def seat_dept_map(org):
    out = {}
    for dep in (org.get("departments") or []):
        dept = str(dep.get("cn_name") or dep.get("name") or dep.get("dept_id") or "")
        for pr in (dep.get("agent_profiles") or []):
            aid = str(pr.get("agent_id") or "").strip()
            if aid:
                out[aid] = {"dept": dept, "cn": str(pr.get("cn_name") or ""),
                            "grade": str(pr.get("grade") or "")}
    return out


def seat_caps(aid):
    """读派生/curated 能力卡，返回能力名列表。"""
    for d in (LEGION / aid, LEGION / aid.lower(), LEGION / aid.upper()):
        p = d / "workspace" / "skills" / "CAPABILITIES.json"
        if p.is_file():
            try:
                d0 = json.loads(p.read_text(encoding="utf-8"))
                return [c.get("name") for c in (d0.get("capabilities") or [])][:10]
            except (OSError, ValueError):
                return []
    return []


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="部门职责映射 + 空转席位派单建议（只读）")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--md", action="store_true")
    args = ap.parse_args(argv)

    org = load_org()
    s2d = seat_dept_map(org)
    tasks = B.load_tasks()
    landing = B._build_all_seats_live(tasks)
    rows = landing["rows"]

    # ---- 部门任务分布 ----
    by_dept = {}
    for tid, v in tasks.items():
        if not isinstance(v, dict):
            continue
        owner = str(v.get("seat_owner") or v.get("owner") or "").strip()
        dept = (s2d.get(owner) or {}).get("dept") or "（未归属部门）"
        d = by_dept.setdefault(dept, {"dept": dept, "tasks": 0, "doing": 0, "done": 0,
                                      "aborted": 0, "projects": collections.Counter(),
                                      "samples": []})
        d["tasks"] += 1
        st = v.get("status")
        if st in ("doing", "review", "blocked"):
            d["doing"] += 1
        elif st == "done":
            d["done"] += 1
        elif st == "aborted":
            d["aborted"] += 1
        if v.get("project"):
            d["projects"][str(v["project"])] += 1
        if len(d["samples"]) < 3 and v.get("desc"):
            d["samples"].append(str(v["desc"])[:90])

    depts = []
    for dept, d in by_dept.items():
        seats = [r for r in rows if r["dept"] == dept]
        skills = []
        for r in seats:
            skills.extend(seat_caps(r["agent_id"]))
        depts.append({
            "dept": dept,
            "seats": len(seats),
            "running": sum(1 for r in seats if r["landing"] == "running"),
            "idle": sum(1 for r in seats if r["landing"] == "idle"),
            "tasks": d["tasks"], "doing": d["doing"], "done": d["done"], "aborted": d["aborted"],
            "projects": dict(d["projects"].most_common(5)),
            "seat_skills": list(dict.fromkeys(skills))[:15],
            "samples": d["samples"],
            "duty": dept_duty(dept),
        })
    depts.sort(key=lambda x: (-x["tasks"], -x["seats"]))

    # ---- 空转席位派单建议（(b)：只出清单，不派单）----
    suggestions = []
    for r in rows:
        if r["landing"] != "idle":
            continue
        duty = dept_duty(r["dept"])
        caps = seat_caps(r["agent_id"])
        legacy = [c for c in caps if c and not c.startswith("role:")]
        suggestions.append({
            "agent_id": r["agent_id"], "cn": r["cn"], "dept": r["dept"],
            "grade": r["grade"], "carrier": r["carrier"], "profile": r["profile"],
            "past_tasks": r["tasks"],
            "declared_caps": legacy[:6],
            "can_take": legacy[:4] if legacy else duty[:3],
            "dept_duty": duty,
            "why": "有载体（%s）、零在办任务" % r["carrier"],
        })
    suggestions.sort(key=lambda x: (x["dept"], -len(x["declared_caps"]), x["agent_id"]))

    payload = {
        "generated_at": datetime.now(BEIJING).isoformat(timespec="seconds"),
        "source": "org.json + hr/resume + legion CAPABILITIES + .worktrees/tasks.json（只读）",
        "departments": depts,
        "idle_suggestions": suggestions,
        "tally": {
            "departments": len(depts),
            "idle_seats": len(suggestions),
            "with_declared_caps": sum(1 for s in suggestions if s["declared_caps"]),
            "without_caps": sum(1 for s in suggestions if not s["declared_caps"]),
        },
        "note": "本文件只产建议：不派单、不改账本。派单须人确认（对应老田 2026-11-25 选项 b）。",
    }

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    js = OUT_DIR / "department_duty.json"
    js.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")

    md_lines = ["# 部门职责映射与空转席位派单建议", "",
                "- 生成：%s" % payload["generated_at"],
                "- 口径：只读 org.json / resume / 能力卡 / tasks.json；**只出建议，不派单**", "",
                "## 一、部门 → 该接的活", "",
                "| 部门 | 席位 | 在跑 | 空转 | 历史任务 | 在办 | 主要 project | 该接的活 |",
                "|---|---|---|---|---|---|---|---|"]
    for d in depts:
        md_lines.append("| %s | %d | %d | %d | %d | %d | %s | %s |" % (
            d["dept"], d["seats"], d["running"], d["idle"], d["tasks"], d["doing"],
            "、".join(list(d["projects"].keys())[:3]) or "—",
            "、".join(d["duty"][:4]) or "—"))
    md_lines += ["", "## 二、空转席位建议（%d 席，等人确认）" % len(suggestions), "",
                 "| 席位 | 中文名 | 部门 | 载体 | 历史任务 | 可接的活 |", "|---|---|---|---|---|---|"]
    for s in suggestions:
        md_lines.append("| %s | %s | %s | %s | %d | %s |" % (
            s["agent_id"], s["cn"] or "-", s["dept"], s["carrier"], s["past_tasks"],
            "、".join(s["can_take"]) or "（无声明能力，按部门职责）"))
    md_lines += ["", "> 这些只是**建议**：要派谁、派什么，由人决定后再落 task。"]
    md = OUT_DIR / "department_duty.md"
    md.write_text("\n".join(md_lines), encoding="utf-8")

    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=1))
        return 0
    print("部门 %d 个 ｜ 空转席位 %d（有声明能力 %d / 无 %d）" % (
        payload["tally"]["departments"], payload["tally"]["idle_seats"],
        payload["tally"]["with_declared_caps"], payload["tally"]["without_caps"]))
    print("\n部门 → 该接的活：")
    for d in depts:
        print("  %-14s 席位%-3d 在跑%-2d 空转%-3d 任务%-4d duty=%s" % (
            d["dept"], d["seats"], d["running"], d["idle"], d["tasks"],
            "、".join(d["duty"][:3]) or "—"))
    print("\n空转席位建议（前 12）：")
    for s in suggestions[:12]:
        print("  %-16s %-8s %-10s 可接=%s" % (
            s["agent_id"], s["cn"] or "-", s["dept"],
            "、".join(s["can_take"]) or "（无）"))
    print("\n产物：%s / %s" % (js.relative_to(REPO), md.relative_to(REPO)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
