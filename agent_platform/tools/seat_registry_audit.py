#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""席位册对账检查器（只读）。

用途
----
同一个席位被登记在多个册子里（org.json / team_data_plan_v2 / daily_work /
team_data / carrier_bindings / learning_projects），而 `claude_agents.json` 是
「主册」（每个席位可被 Agent 运行体真正加载的人设注册表）。历史上出现过
「6 个册子里都有登记、主册里却没有」的漂移（数据智能部 DATA2–DATA5 + FACTOR1），
本脚本把这件事变成一个可执行的断言：退出码非 0 就算失败，可直接接 CI / gate。

三张表
------
① 各册席位集合与数量（含指挥部 5 席单列一行）
② 只在某册出现、不在主册的席位（按部门分组）
③ 同一席位在不同册里的 name / dept / carrier 冲突

计数口径（2026-11-19 C5-A 起）
------------------------------
* `org.json` 的 `departments[].agents` **和** `command_hq.members` / `command_hq.positions`
  都算「组织在册」；指挥部不是部门，故不参与部门归属争夺，只在席位本身没有部门时挂
  `command_hq`（如 ZHAOYUN）。
* 指挥部成员若不在主册，**单列**在「指挥部 5 席」区块里逐人标注「在主册/不在主册」，
  并从表②的部门缺口里剔除——他们属编制内，缺主册是与部门缺口不同类的一件事，
  但同样要补，故另给计数 `command_hq.missing_from_primary_count`，不隐藏。
* 因此「缺主册总数 = missing_from_primary_count + command_hq.missing_from_primary_count」。

退出码
------
0 = 一致（无缺口、无冲突）
1 = 有缺口或有冲突
2 = 文件缺失（无法判定）

用法
----
    python seat_registry_audit.py                     # 人类可读报告
    python seat_registry_audit.py --json              # 机器可读，接门禁
    python seat_registry_audit.py --json --exit-zero  # 只报告不拦

设计约束
--------
* 只读：本脚本不写任何文件，不修改任何登记。
* 零第三方依赖：只解析 JSON（这 7 个册子都是 JSON）。
* 不做「猜测式」字段推断：某册没有的字段就记为空，不拿别的册子补。
"""

from __future__ import annotations

import argparse
import io
import json
import os
import sys

# ---------------------------------------------------------------- 常量

PRIMARY_BOOK = "claude_agents"

# 6 个业务册 + 1 个主册。顺序即报告顺序。
BOOK_FILES = [
    ("org", "org.json"),
    ("team_data_plan_v2", "team_data_plan_v2.json"),
    ("daily_work", "daily_work.json"),
    ("team_data", "team_data.json"),
    ("carrier_bindings", "carrier_bindings.json"),
    ("learning_projects", "learning_projects.json"),
    (PRIMARY_BOOK, "claude_agents.json"),
]

DEFAULT_REGISTRY_DIR = r"C:\项目\老田的AI助手\agent_platform\registry"

FIELDS = ("name", "dept", "carrier")

# 指挥部不是 departments[] 里的一个部门，而是 org.json 的 command_hq 段；
# 成员同样属于「编制内」。2026-11-19 C5-A 起纳入对账，否则 ZHAOYUN 会被误报成「不在 org」。
COMMAND_HQ_DEPT = "command_hq"
COMMAND_HQ_LABEL = "指挥部"

EXIT_OK = 0
EXIT_GAP = 1
EXIT_MISSING = 2


class BookMissing(Exception):
    def __init__(self, book, path):
        super().__init__("%s 缺失：%s" % (book, path))
        self.book = book
        self.path = path


# ---------------------------------------------------------------- 载入

def load_book(path):
    if not os.path.isfile(path):
        raise BookMissing(os.path.basename(path), path)
    with io.open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def _seat(seats, aid):
    """取/建一条席位记录。字段缺省为 None，extra 用于留证据。"""
    rec = seats.get(aid)
    if rec is None:
        rec = {"name": None, "dept": None, "carrier": None, "extra": {}}
        seats[aid] = rec
    return rec


def _first(*vals):
    for v in vals:
        if isinstance(v, str) and v.strip():
            return v.strip()
        if v not in (None, "", [], {}):
            return v
    return None


# ---------------------------------------------------------------- 各册抽取
# 每个抽取器返回 {agent_id: {name, dept, carrier, extra}}
# 原则：只读本册真实存在的字段，绝不跨册补齐。

def extract_org(data):
    seats = {}
    for dept in data.get("departments") or []:
        code = dept.get("dept")
        is_project = str(code or "").startswith("proj_")
        profiles = dept.get("agent_profiles") or []
        by_id = {}
        for p in profiles:
            aid = p.get("agent_id") or p.get("id")
            if aid:
                by_id[aid] = p
        ids = list(by_id.keys()) or [a for a in (dept.get("agents") or []) if a]
        for aid in ids:
            rec = _seat(seats, aid)
            prof = by_id.get(aid) or {}
            rec["name"] = _first(rec["name"], prof.get("cn_name"), prof.get("name"))
            # 职能部门优先；proj_* 是跨职能项目部门，只记进 extra，不抢主部门
            if not is_project and rec["dept"] is None:
                rec["dept"] = code
            rec["extra"].setdefault("org_depts", [])
            if code and code not in rec["extra"]["org_depts"]:
                rec["extra"]["org_depts"].append(code)
            if prof.get("grade"):
                rec["extra"]["org_grade"] = prof.get("grade")
            if prof.get("status"):
                rec["extra"]["org_status"] = prof.get("status")

    # 指挥部（command_hq）：成员 + positions 都算「编制内」。
    # 只在席位尚无部门时挂 command_hq，避免覆盖 departments 里的真实部门（如 GUANYU=chief_line）。
    hq = data.get("command_hq") or {}
    members = [m for m in (hq.get("members") or []) if m]
    positions = hq.get("positions") or {}
    for aid in members:
        rec = _seat(seats, aid)
        rec["extra"]["command_hq"] = True
        role = positions.get(aid)
        if role:
            rec["extra"]["command_hq_role"] = role
        if rec["dept"] is None:
            rec["dept"] = COMMAND_HQ_DEPT
    for aid, role in positions.items():
        if aid in members:
            continue
        rec = _seat(seats, aid)
        rec["extra"]["command_hq"] = True
        if role:
            rec["extra"]["command_hq_role"] = role
        if rec["dept"] is None:
            rec["dept"] = COMMAND_HQ_DEPT
    return seats


def extract_team_data_plan_v2(data):
    seats = {}
    dept = data.get("dept")
    for p in data.get("positions") or []:
        aid = p.get("agent_id")
        if not aid:
            continue
        rec = _seat(seats, aid)
        rec["name"] = _first(rec["name"], p.get("cn_name"), p.get("name"))
        rec["dept"] = _first(rec["dept"], dept)
        rec["extra"]["status"] = p.get("status")
        rec["extra"]["reports_to"] = p.get("reports_to")
        rec["extra"]["rank"] = p.get("rank")
    return seats


def extract_daily_work(data):
    seats = {}
    for it in data.get("items") or []:
        aid = it.get("agent")
        if not aid:
            continue
        rec = _seat(seats, aid)
        rec["dept"] = _first(rec["dept"], it.get("dept"))
        rec["extra"]["daily_items"] = int(rec["extra"].get("daily_items", 0)) + 1
    return seats


def extract_team_data(data):
    seats = {}
    dept = data.get("dept")
    for a in data.get("agents") or []:
        aid = a.get("agent_id")
        if not aid:
            continue
        rec = _seat(seats, aid)
        rec["name"] = _first(rec["name"], a.get("cn_name"), a.get("name"))
        rec["dept"] = _first(rec["dept"], dept)
        if a.get("grade"):
            rec["extra"]["team_data_grade"] = a.get("grade")
        if a.get("role_profile"):
            rec["extra"]["role_profile"] = a.get("role_profile")
    return seats


def extract_carrier_bindings(data):
    seats = {}
    for s in data.get("seats") or []:
        aid = s.get("agent_id")
        if not aid:
            continue
        rec = _seat(seats, aid)
        rec["name"] = _first(rec["name"], s.get("cn_name"))
        carrier = s.get("carrier") or {}
        # carrier 只在本册有：取 profile 名（可能为 None），状态进 extra
        name = carrier.get("name")
        if isinstance(name, str) and name.strip():
            rec["carrier"] = name.strip()
        rec["extra"]["carrier_status"] = carrier.get("status")
        rec["extra"]["carrier_type"] = carrier.get("type")
        rec["extra"]["in_org"] = bool(s.get("in_org"))
        if s.get("kind"):
            rec["extra"]["kind"] = s.get("kind")
        if s.get("grade"):
            rec["extra"]["carrier_grade"] = s.get("grade")
    return seats


def extract_learning_projects(data):
    seats = {}
    dept = "data"  # 该册只有数据智能部一个项目域
    owner = data.get("process_owner") or {}
    if owner.get("agent_id"):
        rec = _seat(seats, owner["agent_id"])
        rec["name"] = _first(rec["name"], owner.get("cn"))
        rec["dept"] = _first(rec["dept"], dept)
        rec["extra"]["role"] = "process_owner"
    for aid, label in (data.get("executors") or {}).items():
        rec = _seat(seats, aid)
        # 形如 "刘巴·清洗/ETL"：取 · 之前为人名
        cn = str(label or "").split("·")[0].strip() or None
        rec["name"] = _first(rec["name"], cn)
        rec["dept"] = _first(rec["dept"], dept)
        rec["extra"]["role"] = "executor"
        rec["extra"]["executor_label"] = label
    return seats


def extract_claude_agents(data):
    """主册：键即席位 id。description 里带人设摘要，但**不做人名解析**——
    它的格式不统一（"田丰·E3·参谋长…" vs "DATA1·E2·数据智能部：…"），
    硬解析会造假冲突。人名冲突只拿「有独立 cn_name 字段」的册子比。
    """
    seats = {}
    for aid, prof in data.items():
        if not isinstance(prof, dict):
            continue
        rec = _seat(seats, aid)
        rec["extra"]["description"] = str(prof.get("description") or "")[:120]
        if prof.get("model"):
            rec["extra"]["model"] = prof.get("model")
        if prof.get("llm_binding"):
            rec["extra"]["llm_binding"] = prof.get("llm_binding")
    return seats


EXTRACTORS = {
    "org": extract_org,
    "team_data_plan_v2": extract_team_data_plan_v2,
    "daily_work": extract_daily_work,
    "team_data": extract_team_data,
    "carrier_bindings": extract_carrier_bindings,
    "learning_projects": extract_learning_projects,
    PRIMARY_BOOK: extract_claude_agents,
}


# ---------------------------------------------------------------- 对账

def dept_labels(org_data):
    """dept code → 中文部门名（只用非 proj_* 的职能部门；指挥部单独补一条）。"""
    labels = {COMMAND_HQ_DEPT: COMMAND_HQ_LABEL}
    for dept in (org_data or {}).get("departments") or []:
        code = dept.get("dept")
        name = dept.get("name")
        if code and name and not str(code).startswith("proj_"):
            labels.setdefault(code, name)
    return labels


def build_report(registry_dir):
    books = {}
    missing = []
    raw = {}
    for name, filename in BOOK_FILES:
        path = os.path.join(registry_dir, filename)
        try:
            data = load_book(path)
        except BookMissing as exc:
            missing.append({"book": exc.book, "path": exc.path})
            continue
        raw[name] = data
        books[name] = EXTRACTORS[name](data)

    labels = dept_labels(raw.get("org"))

    # ---- ① 各册席位集合与数量
    book_counts = []
    for name, filename in BOOK_FILES:
        seats = books.get(name)
        book_counts.append({
            "book": name,
            "file": filename,
            "present": seats is not None,
            "count": len(seats) if seats is not None else 0,
        })

    # ---- 全席位并集（不含主册，主册只是比对基准）
    union = {}
    for name, _ in BOOK_FILES:
        if name == PRIMARY_BOOK or name not in books:
            continue
        for aid in books[name]:
            union.setdefault(aid, set()).add(name)

    primary = books.get(PRIMARY_BOOK) if PRIMARY_BOOK in books else None
    primary_ids = set(primary) if primary is not None else set()

    def resolve_dept(aid):
        # 优先级：org 职能部门 → 岗位合同/部门册 → 日常任务 → 学习项目
        for src in ("org", "team_data_plan_v2", "team_data", "daily_work", "learning_projects"):
            rec = (books.get(src) or {}).get(aid)
            if rec and rec.get("dept"):
                return rec["dept"]
        return None

    def collect(aid, field, skip=()):
        """某席位某字段在各册的取值 {book: value}（跳过空值与指定册）。"""
        out = {}
        for name, _ in BOOK_FILES:
            if name in skip:
                continue
            rec = (books.get(name) or {}).get(aid)
            if not rec:
                continue
            val = rec.get(field)
            if val not in (None, "", [], {}):
                out[name] = val
        return out

    # ---- ② 不在主册的席位，按部门分组（指挥部成员单列，不计入「缺口」口径）
    gaps = {}
    gap_rows = []
    hq_gap_rows = []
    if primary is not None:
        for aid in sorted(union):
            if aid in primary_ids:
                continue
            dept = resolve_dept(aid)
            plan = (books.get("team_data_plan_v2") or {}).get(aid) or {}
            org_rec = (books.get("org") or {}).get(aid) or {}
            is_hq = bool(org_rec.get("extra", {}).get("command_hq"))
            row = {
                "agent_id": aid,
                "dept": dept,
                "dept_name": labels.get(dept) or (dept or "(未归部门)"),
                "books": sorted(union[aid]),
                # 岗位合同里的编制状态：planned_* 表示编制未定版，补录前要先确认编制成立
                "plan_status": plan.get("extra", {}).get("status"),
                "in_org": bool(org_rec),
                "in_command_hq": is_hq,
                "command_hq_role": org_rec.get("extra", {}).get("command_hq_role"),
                "has_carrier": bool(((books.get("carrier_bindings") or {}).get(aid) or {})
                                    .get("extra", {}).get("carrier_status") not in (None, "missing")),
            }
            if is_hq:
                # 指挥部成员属编制内；他们缺主册另立一栏统计，不混进「部门缺口」
                hq_gap_rows.append(row)
                continue
            gap_rows.append(row)
            gaps.setdefault(dept, []).append(aid)

    # ---- 主册里有、但 6 册一本都没有的席位（反向缺口）
    orphans_in_primary = sorted(primary_ids - set(union)) if primary is not None else []

    # ---- ③ name / dept / carrier 冲突
    conflicts = []
    all_ids = set(union) | primary_ids
    for aid in sorted(all_ids):
        for field in FIELDS:
            # 主册没有独立 cn_name / dept / carrier 字段，不参与该字段比对
            vals = collect(aid, field, skip=(PRIMARY_BOOK,))
            distinct = {str(v) for v in vals.values()}
            if len(distinct) > 1:
                conflicts.append({
                    "agent_id": aid,
                    "field": field,
                    "values": {bk: vals[bk] for bk in sorted(vals)},
                })

    # ---- 指挥部（command_hq）：单列一行，不计入缺口口径的「未归部门」
    hq_raw = (raw.get("org") or {}).get("command_hq") or {}
    hq_members = [m for m in (hq_raw.get("members") or []) if m]
    command_hq = {
        "members": hq_members,
        "positions": hq_raw.get("positions") or {},
        "count": len(hq_members),
        "in_primary": [m for m in hq_members if m in primary_ids],
        "not_in_primary": [m for m in hq_members if m not in primary_ids],
        # 指挥部成员缺主册的明细（与「部门缺口」分开计数，但同样要补）
        "gap_rows": hq_gap_rows,
    }
    command_hq["missing_from_primary_count"] = len(hq_gap_rows)

    ok = not missing and not gap_rows and not conflicts
    exit_code = EXIT_MISSING if missing else (EXIT_OK if ok else EXIT_GAP)

    return {
        "registry_dir": registry_dir,
        "primary_book": PRIMARY_BOOK,
        "books": book_counts,
        "dept_labels": dict(sorted(labels.items(), key=lambda kv: str(kv[0]))),
        "primary_count": len(primary_ids),
        "union_count": len(union),
        "missing_from_primary_count": len(gap_rows),
        "missing_from_primary_by_dept": {
            (labels.get(k) or k or "(未归部门)"): {
                "dept": k,
                "count": len(v),
                "agents": v,
            } for k, v in sorted(gaps.items(), key=lambda kv: str(kv[0]))
        },
        "missing_from_primary": gap_rows,
        "in_primary_not_in_any_book": orphans_in_primary,
        "command_hq": command_hq,
        "conflicts": conflicts,
        "result": "ok" if ok else ("missing_files" if missing else "gaps"),
        "exit_code": exit_code,
        "missing_files": missing,
    }


# ---------------------------------------------------------------- 渲染

def render_text(rep):
    L = []
    L.append("席位册对账（只读）  registry=%s" % rep["registry_dir"])
    L.append("主册 = %s.json；比对册 = 其余 6 册" % rep["primary_book"])
    L.append("")
    L.append("【表①】各册席位集合与数量")
    L.append("  %-20s %-28s %s" % ("册", "文件", "席位数"))
    for b in rep["books"]:
        flag = "" if b["present"] else "  <缺失>"
        L.append("  %-20s %-28s %d%s" % (b["book"], b["file"], b["count"], flag))
    L.append("  主册席位数=%d；6 册并集席位数=%d" % (rep["primary_count"], rep["union_count"]))
    hq = rep.get("command_hq") or {}
    if hq.get("members"):
        L.append("  指挥部 %d 席（command_hq，计入编制内；缺主册单列，不计入下方部门缺口）："
                 % hq["count"])
        for m in hq["members"]:
            role = (hq.get("positions") or {}).get(m) or ""
            flag = "在主册" if m in (hq.get("in_primary") or []) else "**不在主册**"
            L.append("    - %-12s %-18s %s" % (m, role, flag))
    L.append("")

    L.append("【表②】不在主册的席位（按部门分组）  合计 %d 席"
             % rep["missing_from_primary_count"])
    if not rep["missing_from_primary_by_dept"]:
        L.append("  （无缺口）")
    for label, blk in rep["missing_from_primary_by_dept"].items():
        L.append("  %s（dept=%s）  %d 席" % (label, blk["dept"], blk["count"]))
        for row in rep["missing_from_primary"]:
            if row["dept"] != blk["dept"]:
                continue
            tags = []
            if row.get("plan_status"):
                tags.append("status=%s" % row["plan_status"])
            tags.append("org=%s" % ("有" if row.get("in_org") else "无"))
            tags.append("载体=%s" % ("有" if row.get("has_carrier") else "无"))
            L.append("    - %-18s 在册：%-58s [%s]"
                     % (row["agent_id"], ", ".join(row["books"]), "; ".join(tags)))
    if rep["in_primary_not_in_any_book"]:
        L.append("  反向缺口（主册有、6 册皆无）：%s"
                 % ", ".join(rep["in_primary_not_in_any_book"]))
    hq = rep.get("command_hq") or {}
    if hq.get("gap_rows"):
        L.append("  另：指挥部成员缺主册 %d 席（编制内，与部门缺口分开计）：%s"
                 % (hq["missing_from_primary_count"],
                    ", ".join(r["agent_id"] for r in hq["gap_rows"])))
    L.append("")

    L.append("【表③】同一席位跨册字段冲突（name / dept / carrier）  合计 %d 处"
             % len(rep["conflicts"]))
    if not rep["conflicts"]:
        L.append("  （无冲突）")
    for c in rep["conflicts"]:
        L.append("  - %s.%s：" % (c["agent_id"], c["field"]))
        for bk, val in c["values"].items():
            L.append("      %-20s %r" % (bk, val))
    L.append("")

    if rep["missing_files"]:
        L.append("【缺失文件】")
        for m in rep["missing_files"]:
            L.append("  - %s" % m["path"])
        L.append("")

    L.append("结论：%s（exit=%d）" % (rep["result"], rep["exit_code"]))
    return "\n".join(L)


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="席位册对账检查器（只读；0=一致 1=有缺口 2=文件缺失）")
    ap.add_argument("--registry-dir", default=DEFAULT_REGISTRY_DIR,
                    help="registry 目录（默认 %(default)s）")
    ap.add_argument("--json", action="store_true", help="输出 JSON（接门禁用）")
    ap.add_argument("--exit-zero", action="store_true",
                    help="只看报告不改退出码（默认按规范返回 0/1/2）")
    args = ap.parse_args(argv)

    # Windows 控制台默认 cp936，中文报告会被截断；显式切 UTF-8。
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    rep = build_report(args.registry_dir)

    if args.json:
        print(json.dumps(rep, ensure_ascii=False, indent=2))
    else:
        print(render_text(rep))

    return 0 if args.exit_zero else rep["exit_code"]


if __name__ == "__main__":
    sys.exit(main())
