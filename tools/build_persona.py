# -*- coding: utf-8 -*-
"""分身数据层（《分身数据契约 v1》§1–§4）：账本折叠 + 投影。**纯读，绝不写账本。**

对外三个函数：

- ``load_cognitions(path=None)`` → ``{cid: 认知记录}``，把 append-only 事件流里
  created / verified / deprecated / edited 四类事件折叠成「此刻的状态」。
- ``load_usage(month=None, path=None)`` → 本月分身调用统计；文件不存在返回全 0。
- ``build_persona()`` → 契约 §4 的完整投影（version / updated_at / tally /
  dimensions / usage）。

为什么不直接读最后一行：账本是事件流，同一个 cid 会有 created → verified →
edited → deprecated 多条，只有按文件顺序折叠才能得到当前状态与历史。

几条契约没写死、这里定死并留痕的口径：

1. ``version`` = 账本里**不同** ``verified`` 事件数 + 1。同一 cid 在不同时间被
   两次验证算两条事件（契约原话「每次新增一条 verified 就升一版」）；完全重复的
   行（同 cid 同 at，通常是重放写坏）只算一条，否则重放会把版本号刷上去。
2. ``deprecated`` 是终态：之后再到账本里的 verified 事件**不复活**该认知（契约
   §5 对「deprecated 的 cid 再 verify」返回 409，落盘的脏数据按同一口径处理），
   但事件仍保留在记录的 ``events`` 里可追溯。
3. 维度内 ``verified`` 占比：≥0.6 → ``forming``；<0.3 → ``needs_attention``；
   其余 → ``unverified``。维度为空（total=0）判 ``unverified``（待验证）而不是
   ``needs_attention`` —— 0/0 不该报「需要关注」，那会把「还没开始」说成「有
   问题」。
4. ``headline`` 一律从账本派生、不编：取该维度最近一次 verified 认知的 claim；
   没有 verified 就取最新一条 draft 的 claim；一条都没有才给固定提示文案。
5. 未知 ``dim`` 不静默丢弃：正常路径永远只有四个维度，只有当账本里真的出现
   （手工改坏/别的工具写坏）不认识的 dim 时，才多出一个「未分类」维度把数据
   露在界面上，宁可多一张卡也不吞数据。

用法：

    python -X utf8 tools/build_persona.py            # 打印投影摘要
    python -X utf8 tools/build_persona.py --json      # 打印完整投影 JSON
"""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timedelta, timezone

__all__ = [
    "DIM_LABELS",
    "DIM_ORDER",
    "MAX_CLAIM",
    "COGNITIONS",
    "USAGE",
    "load_cognitions",
    "load_usage",
    "load_history",
    "build_persona",
    "now_iso",
]

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
#: 账本目录。默认就是契约里的 ``work/persona``；``ZHUGE_PERSONA_DIR`` 只是给
#: 测试/演练留的旁路（设了就用它），免得测写接口时把真账本和种子数据弄脏。
PERSONA_DIR = os.environ.get("ZHUGE_PERSONA_DIR") or os.path.join(REPO, "work", "persona")
COGNITIONS = os.path.join(PERSONA_DIR, "cognitions.jsonl")
USAGE = os.path.join(PERSONA_DIR, "usage.jsonl")

TZ = timezone(timedelta(hours=8))

#: 契约 §2 四个维度（顺序即界面四张卡片的顺序）
DIM_ORDER = ("fact", "action", "deliver", "verify")
DIM_LABELS = {
    "fact": "看事实",
    "action": "看动作",
    "deliver": "看交付",
    "verify": "看验证",
}
OTHER_DIM = "other"
OTHER_LABEL = "未分类"

STATUSES = ("draft", "verified", "deprecated")
EVIDENCE_KINDS = ("dialog", "dispatch", "code")

#: 契约 §2：claim 一句话，不超过 100 字
MAX_CLAIM = 100

#: 展示排序：已验证在前，草稿次之，已废弃沉底
_STATUS_RANK = {"verified": 0, "draft": 1, "deprecated": 2}


def now_iso():
    """当前时间，ISO8601 带时区（+08:00），与契约里的 ``at`` 同形。"""
    return datetime.now(TZ).isoformat(timespec="seconds")


def _cid_num(cid):
    """``C-0007`` → 7；认不出返回 0。仅用于排序与递增。"""
    try:
        head, _, tail = str(cid).partition("-")
        if head.upper() == "C" and tail.isdigit():
            return int(tail)
    except (TypeError, ValueError):
        pass
    return 0


def _read_jsonl(path):
    """逐行读 JSONL，返回 (对象列表, 行数, 坏行数)。坏行跳过不抛。"""
    rows = []
    total = 0
    bad = 0
    try:
        fh = open(path, "r", encoding="utf-8")
    except OSError:
        return rows, total, bad
    with fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            total += 1
            try:
                obj = json.loads(line)
            except ValueError:
                bad += 1
                continue
            if isinstance(obj, dict):
                rows.append(obj)
            else:
                bad += 1
    return rows, total, bad


def _new_record(cid):
    return {
        "cid": cid,
        "dim": "",
        "claim": "",
        "evidence": [],
        "status": "draft",
        "risk": "",
        # 2026-11-28：来源维度。user=他的原话（evidence 里有 dialog）；
        # agent=从代码改动反推的工程原则（evidence 只有 code）。
        # 混在一起会让分身把 AI 的习惯冒充成他的判断。
        "source": "user",
        "applies_when": "",  # 2026-11-28：适用条件（状态+争议点）
        "created_at": "",
        "updated_at": "",
        "verified_at": "",
        "verified_by": "",
        "deprecated_at": "",
        "deprecated_why": "",
        "edit_count": 0,
        "events": [],
    }


def load_cognitions(path=None, with_meta=False):
    """把账本事件流折叠成 ``{cid: 认知记录}``。

    - 默认只返回 dict（契约/调用方要的形状）。
    - ``with_meta=True`` 时返回 ``(recs, meta)``，meta 里带 ``verified_events``
      （**不同** verified 事件数，version 用它）、``lines``、``bad_lines``、
      ``revived_ignored``、``duplicate_verified``。

    折叠规则：按文件顺序逐条应用；``edited`` 只改 claim（空 claim 忽略）；
    ``deprecated`` 是终态，之后的 ``verified`` 只计数不改状态。
    """
    path = path or COGNITIONS
    rows, lines, bad = _read_jsonl(path)
    recs = {}
    seen_verified = set()
    verified_events = 0
    dup_verified = 0
    revived_ignored = []

    for obj in rows:
        ev = str(obj.get("ev") or "").strip()
        cid = str(obj.get("cid") or "").strip()
        at = str(obj.get("at") or "").strip()
        if not cid or not ev:
            bad += 1
            continue
        rec = recs.get(cid)
        if rec is None:
            rec = recs[cid] = _new_record(cid)

        if ev == "created":
            dim = str(obj.get("dim") or "").strip()
            rec["dim"] = dim
            rec["claim"] = str(obj.get("claim") or "").strip()
            raw_ev = obj.get("evidence")
            rec["evidence"] = list(raw_ev) if isinstance(raw_ev, list) else []
            status = str(obj.get("status") or "").strip()
            # 未知 status 归一成 draft，保证 tally 三项之和 == total
            rec["status"] = status if status in STATUSES else "draft"
            rec["risk"] = str(obj.get("risk") or "").strip()
            _src = str(obj.get("source") or "").strip().lower()
            rec["source"] = _src if _src in ("user", "agent") else "user"
            rec["applies_when"] = str(obj.get("applies_when") or "").strip()
            rec["created_at"] = at or rec["created_at"]
            rec["updated_at"] = at or rec["updated_at"]
        elif ev == "verified":
            # 「不同 verified 事件」：同 cid 同 at 视为重放，只算一条
            key = (cid, at or "#%d" % len(rec["events"]))
            if key in seen_verified:
                dup_verified += 1
            else:
                seen_verified.add(key)
                verified_events += 1
            if rec["status"] == "deprecated":
                revived_ignored.append(cid)
            else:
                rec["status"] = "verified"
                rec["verified_at"] = at or rec["verified_at"]
                rec["verified_by"] = str(obj.get("by") or "").strip()
                rec["updated_at"] = at or rec["updated_at"]
        elif ev == "deprecated":
            rec["status"] = "deprecated"
            rec["deprecated_at"] = at or rec["deprecated_at"]
            rec["deprecated_why"] = str(obj.get("why") or "").strip()
            rec["updated_at"] = at or rec["updated_at"]
        elif ev == "edited":
            _aw = str(obj.get("applies_when") or "").strip()
            if _aw:
                rec["applies_when"] = _aw
                rec["edit_count"] += 1
            claim = str(obj.get("claim") or "").strip()
            if claim:
                rec["claim"] = claim
                rec["edit_count"] += 1
                rec["updated_at"] = at or rec["updated_at"]
            # 2026-11-28：edit 也能改来源（把 code-only 的认知标成 agent）
            _src = str(obj.get("source") or "").strip().lower()
            if _src in ("user", "agent"):
                rec["source"] = _src
                rec["edit_count"] += 1
                rec["updated_at"] = at or rec["updated_at"]
        else:
            bad += 1
            continue
        rec["events"].append({"ev": ev, "at": at})

    meta = {
        "path": path,
        "lines": lines,
        "bad_lines": bad,
        "verified_events": verified_events,
        "duplicate_verified": dup_verified,
        "revived_ignored": revived_ignored,
    }
    if with_meta:
        return recs, meta
    return recs


def _month_of(row, fallback):
    """一条 usage 属于哪个月：优先 month 字段，其次 at 前 7 位，兜底当前月。"""
    m = str(row.get("month") or "").strip()
    if len(m) == 7 and m[4] == "-":
        return m
    at = str(row.get("at") or "").strip()
    if len(at) >= 7 and at[4] == "-":
        return at[:7]
    return fallback


def load_usage(month=None, path=None):
    """本月分身调用统计。``work/persona/usage.jsonl`` 不存在 → 全 0。

    文件形状契约没定死，这里宽容两种：①每行一个调用事件
    （``{"at": "...", "outcome": "adopted|rejected|pending"}``，字段名也认
    ``result`` / ``status``）；②整文件是一个汇总 dict
    （``{"month": "2026-11", "calls": 3, ...}``）。认不出的行只计入 calls。
    """
    month = month or now_iso()[:7]
    out = {"month": month, "calls": 0, "adopted": 0, "rejected": 0, "pending": 0}
    path = path or USAGE
    if not os.path.isfile(path):
        return out
    rows, lines, _bad = _read_jsonl(path)
    if not rows:
        # 整文件当单个 JSON 汇总对象再试一次
        try:
            with open(path, "r", encoding="utf-8") as fh:
                blob = json.load(fh)
        except (OSError, ValueError):
            return out
        if isinstance(blob, dict):
            m = _month_of(blob, month)
            if m != month:
                out["month"] = month
                return out
            for key in ("calls", "adopted", "rejected", "pending"):
                try:
                    out[key] = int(blob.get(key) or 0)
                except (TypeError, ValueError):
                    out[key] = 0
            return out
        return out
    for row in rows:
        if _month_of(row, month) != month:
            continue
        out["calls"] += 1
        outcome = str(row.get("outcome") or row.get("result") or row.get("status") or "").strip()
        if outcome in ("adopted", "rejected", "pending"):
            out[outcome] += 1
        else:
            # 没写结论的调用算「未判定」，保证 adopted+rejected+pending == calls
            out["pending"] += 1
    return out


def load_history(path=None):
    """版本时间轴：每个去重后的 verified 事件 = 一个版本节点。

    2026-11-28 三期：截图那个产品用 v0001→v0004 展示"认知在长"，
    我们已能算 version，但前端缺时间轴数据，这里一次给全。
    首节点固定 v0001（尚无 verified 时），之后每验证一条加一个节点。
    """
    rows, _n, _bad = _read_jsonl(path or COGNITIONS)  # 返回 (rows, 行数, 坏行数)
    rows.sort(key=lambda r: str(r.get("at") or ""))
    seen, nodes = set(), []
    total = verified = 0
    for r in rows:
        if r.get("ev") == "created":
            total += 1
        elif r.get("ev") == "verified":
            key = (r.get("cid"), r.get("at"))
            if key in seen:
                continue
            seen.add(key)
            verified += 1
            nodes.append({
                "version": "v%04d" % len(seen),
                "at": r.get("at"),
                "cid": r.get("cid"),
                "verified": verified,
                "total": total,
            })
    # 首节点：只在"还没有任何验证"时用 v0001 占位；一旦有验证，
    # 第一个节点就是 v0001（verified=1），不能出现两个 v0001。
    if not nodes:
        return [{"version": "v0001", "at": "", "cid": "", "verified": 0, "total": total}]
    out = [{"version": "v0000", "at": nodes[0]["at"], "cid": "", "verified": 0,
            "total": nodes[0]["total"] - 0}]
    return nodes


def _dim_state(items):
    """契约 §4：verified 占比 ≥0.6 → forming；<0.3 → needs_attention；其余 unverified。"""
    total = len(items)
    if total == 0:
        return "unverified"
    verified = sum(1 for r in items if r["status"] == "verified")
    ratio = float(verified) / float(total)
    if ratio >= 0.6:
        return "forming"
    if ratio < 0.3:
        return "needs_attention"
    return "unverified"


def _headline(items):
    """维度标题句：从账本派生（最近一条 verified 的 claim），不编造。"""
    if not items:
        return "该维度还没有认知，先加一条。"
    verified = [r for r in items if r["status"] == "verified"]
    draft = [r for r in items if r["status"] == "draft"]
    pool = verified or draft or list(items)
    best = max(
        pool,
        key=lambda r: (
            r.get("verified_at") or r.get("updated_at") or "",
            _cid_num(r["cid"]),
        ),
    )
    return best["claim"] or "该维度还没有可读的认知表述。"


def _public(rec):
    """契约 §4 里 cognitions 数组的元素形状（只有这五个键，不多不少）。"""
    return {
        "source": rec.get("source") or "user",
        "applies_when": rec.get("applies_when") or "",
        "cid": rec["cid"],
        "claim": rec["claim"],
        "status": rec["status"],
        "risk": rec["risk"],
        "evidence": rec["evidence"],
    }


def build_persona(path=None, usage_path=None, month=None):
    """契约 §4 的完整投影。纯读：不创建目录、不写账本、不改 usage。"""
    recs, meta = load_cognitions(path, with_meta=True)
    all_recs = list(recs.values())

    tally = {"total": len(all_recs), "verified": 0, "draft": 0, "deprecated": 0}
    for rec in all_recs:
        if rec["status"] in tally:
            tally[rec["status"]] += 1

    dims = list(DIM_ORDER)
    extra = any(rec["dim"] not in DIM_ORDER for rec in all_recs)
    if extra:
        # 只有账本里真有不认识的 dim 才多一张「未分类」卡，不吞数据
        dims.append(OTHER_DIM)

    dimensions = []
    for dim in dims:
        if dim == OTHER_DIM:
            items = [r for r in all_recs if r["dim"] not in DIM_ORDER]
            label = OTHER_LABEL
        else:
            items = [r for r in all_recs if r["dim"] == dim]
            label = DIM_LABELS.get(dim, dim)
        items.sort(key=lambda r: (_STATUS_RANK.get(r["status"], 9), _cid_num(r["cid"])))
        dimensions.append({
            "dim": dim,
            "label": label,
            "state": _dim_state(items),
            "headline": _headline(items),
            "cognitions": [_public(r) for r in items],
        })

    stamps = [rec["updated_at"] or rec["created_at"] for rec in all_recs]
    stamps = [s for s in stamps if s]
    updated_at = max(stamps) if stamps else now_iso()

    return {
        "ok": True,
        "version": "v%04d" % (meta["verified_events"] + 1),
        "updated_at": updated_at,
        "tally": tally,
        "dimensions": dimensions,
        "usage": load_usage(month=month, path=usage_path),
        # 2026-11-28 三期：版本时间轴（v0001 → 当前），前端画演进用
        "history": load_history(path=path),
    }


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    proj = build_persona()
    if "--json" in argv:
        print(json.dumps(proj, ensure_ascii=False, indent=2))
        return 0
    print("分身账本：%s" % (COGNITIONS,))
    print("版本：%s    认知截止：%s" % (proj["version"], proj["updated_at"]))
    t = proj["tally"]
    print("认知：共 %d（已验证 %d / 待验证 %d / 已废弃 %d）"
          % (t["total"], t["verified"], t["draft"], t["deprecated"]))
    for d in proj["dimensions"]:
        print("  [%-9s] %-4s %2d 条  %s"
              % (d["label"], d["state"], len(d["cognitions"]), d["headline"][:40]))
    u = proj["usage"]
    print("本月（%s）调用 %d，采纳 %d，推翻 %d，未判定 %d"
          % (u["month"], u["calls"], u["adopted"], u["rejected"], u["pending"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
