# -*- coding: utf-8 -*-
"""合并抽审清单：把「规则抽取」与「LLM 重抽」两路的候选合成一张给人看的清单。

为什么需要
----------
视频号 ASR 转写文本的口语碎片会让**规则抽取**（card_reextract）选出「就这个热点它爆发
涨停潮的时候」这类非概念短语，预审（card_precheck_generic）只能把它们当碎片驳回；
而 **LLM 重抽**（card_llm_extract）能抽出「涨停板数量分级」「龙头首板换手率」这类真概念，
却又会被预审的两条机械规则误杀：

  · ``concept_no_domain_term``      —— DOMAIN 词表是泛交易词表，缺「封单/身位/换手率/
    题材级别/涨停潮」等题材板块术语，本批 5 张真卡全部死在这条上；
  · ``concept_answer_mismatch``     —— 用 ``concept[:4] in answer`` 做**连续子串**判定，
    「身位优势」「换手率要求」这类复合概念在答案里被自然语序拆开，同样被误杀。

本工具**不改任何预审规则**（例行流水线的判定行为保持不变），只做三件事：
  1. 合并两路候选，按 concept 归并（LLM 优先，规则版作为「同概念的机器抽取版」并列留档）；
  2. 逐条附上**机器预审判定与 issue**，让人能一眼看出「机器为什么驳回」；
  3. 逐条附上**人工核对的答案事实差异**（来自 registry/card_answer_facts.json），
     标出 LLM 对 ASR 噪声做推测、实体合并等风险点，供人工放行前逐条确认。

关于「自动专名检测」
--------------------
本工具早期版本用「答案里有、原文没有的中文 n-gram」自动找专名风险，实测**噪声不可用**：
「确认资金」「安全热点」「识别资金」这类普通动宾组合全部命中，16 张卡里 13 张被误判 high。
因此改为**半自动**：自动检测只做候选召回（保留在 JSON 里供排查），
**风险结论一律由人工核对写入 registry/card_answer_facts.json**，本工具只做透传与展示。
这符合本仓库纪律：不把未验证的自动判定当成生产结论。

CLI:
  python tools/kb_corpus/card_review_merge.py --pid <项目> --write
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
R = REPO / "research/reports"
KB = Path(r"C:\项目\知识库")
DELIV = REPO / "deliverables"
PLATFORM_DELIV = Path(r"C:\项目\deliverables")
FACTS_REG = REPO / "agent_platform/registry/card_answer_facts.json"
DATE = datetime.now().strftime("%Y%m%d")

CJK = re.compile(r"[一-鿿]{2,}")
# 常见词/虚词：命中这些的 n-gram 不算「疑似专名」，否则噪声爆炸
STOP_CHARS = set("的了和与或在是有也都就而及对从被把让给到上下中个这那什么怎么如何为"
                 "可以能够需要应该我们你们他们它们自己之其而且但是所以因为如果那么这样"
                 "时候一下一些不没有就是还也很更最会要想说做让使成为对于关于通过然后"
                 "以及或者并且等等之类一个两个以上以下左右前后里面外面之间当中之后之前"
                 "确认认可反馈辨别关键资金热点安全一般通常这样那样它他她的了着过")


def _norm(s: str) -> str:
    return re.sub(r"[^\w一-鿿]", "", str(s or "")).lower()


def load_facts(pid: str) -> dict:
    """读人工核对登记表 → {concept: entry}。表不存在返回空 dict（不是错误）。"""
    if not FACTS_REG.exists():
        return {}
    try:
        doc = json.loads(FACTS_REG.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    out = {}
    for e in doc.get("entries") or []:
        if str(e.get("project_id") or "") != pid:
            continue
        c = _norm(e.get("concept"))
        if c:
            out[c] = e
    return out


def suspect_proper_nouns(answer: str, claim: str) -> list[str]:
    """找出「答案里有、原文没有」的 2-4 字中文片段 —— LLM 对 ASR 噪声的推测候选。

    做法：对答案滑窗取 2-4 字中文 n-gram，剔除原文已包含的、剔除含停用字的，
    再剔除是其它 n-gram 子串的（只留最长且不成片段的）。返回按出现序去重的列表。
    """
    a = CJK.findall(answer or "")
    a = "".join(a)
    c = _norm(claim)
    cands = set()
    for n in (4, 3, 2):
        for i in range(len(a) - n + 1):
            g = a[i:i + n]
            if any(ch in STOP_CHARS for ch in g):
                continue
            if g in c:
                continue
            cands.add(g)
    # 去掉被更长候选包含的短片段
    out = []
    for g in sorted(cands, key=len, reverse=True):
        if any(g in k for k in out):
            continue
        out.append(g)
    return out[:6]


def _load(path: Path) -> list[dict]:
    doc = json.loads(path.read_text(encoding="utf-8"))
    return doc.get("candidates") or doc.get("cards") or []


def _latest(pattern: str) -> Path | None:
    hits = sorted(R.glob(pattern), key=lambda p: p.stat().st_mtime, reverse=True)
    return hits[0] if hits else None


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pid", required=True, help="项目 id")
    ap.add_argument("--rule-candidates", default=None, help="规则抽取候选（缺省自动取最新）")
    ap.add_argument("--llm-candidates", default=None, help="LLM 重抽候选（缺省自动取最新）")
    ap.add_argument("--rule-proposals", default=None, help="规则版预审 proposals")
    ap.add_argument("--llm-proposals", default=None, help="LLM 版预审 proposals")
    ap.add_argument("--top", type=int, default=50)
    ap.add_argument("--write", action="store_true")
    args = ap.parse_args(argv)
    pid = args.pid

    rule_p = Path(args.rule_candidates) if args.rule_candidates else \
        _latest(f"card_candidates_{pid}_v2_*.json")
    llm_p = Path(args.llm_candidates) if args.llm_candidates else \
        _latest(f"card_candidates_{pid}_llm_*.json")
    if rule_p is None and llm_p is None:
        print(f"[ERR] 没有候选文件（pid={pid}）", file=sys.stderr)
        return 2

    # ---- 机器预审判定（按 card_id 索引）----
    # 两路候选沿用同一批 card_id（LLM 卡继承被驳回候选的 id），所以**必须分路索引**：
    # 用一张合并的 verdicts 会让 LLM 卡匹配到规则版的判定 —— 实测踩过：
    # 「涨停板数量分级」在 LLM 版预审里是 pass，却被显示成 reject。
    def _verdicts(prop_p: Path | None) -> dict[str, dict]:
        out: dict[str, dict] = {}
        if prop_p is None:
            return out
        doc = json.loads(prop_p.read_text(encoding="utf-8"))
        for c in doc.get("cards") or []:
            cid = str(c.get("card_id"))
            bx = (c.get("review") or {}).get("checkboxes") or {}
            act = ("pass" if bx.get("pass") else
                   "reject" if bx.get("reject") else
                   "revise" if bx.get("revise") else "pending_review")
            out[cid] = {"action": act,
                        "issues": [x for x in str((c.get("review") or {}).get("notes") or "").split(";") if x],
                        "prop": prop_p.name}
        return out

    rule_prop_p = Path(args.rule_proposals) if args.rule_proposals else \
        _latest(f"card_proposals_{pid}_routine_*.json")
    llm_prop_p = Path(args.llm_proposals) if args.llm_proposals else \
        _latest(f"card_proposals_{pid}_llm_*.json")
    verdicts = {"rule": _verdicts(rule_prop_p), "llm": _verdicts(llm_prop_p)}

    # ---- units：拿 claim 原文用于专名核对 ----
    units: dict[str, dict] = {}
    up = KB / "30_知识单元" / f"{pid}_units_draft.jsonl"
    if up.exists():
        for line in up.read_text(encoding="utf-8").splitlines():
            if line.strip():
                u = json.loads(line)
                units[str(u.get("unit_id"))] = u

    # ---- 合并两路 ----
    merged: dict[str, dict] = {}
    for tag, p in (("llm", llm_p), ("rule", rule_p)):
        if p is None:
            continue
        for c in _load(p):
            key = _norm(c.get("concept"))
            if not key:
                continue
            cid = str(c.get("card_id"))
            v = verdicts.get(tag, {}).get(cid, {})
            rec = merged.get(key)
            if rec is None:
                rec = {"concept": c.get("concept"), "q": c.get("q"), "a": c.get("a"),
                       "source": c.get("source"), "evidence": c.get("evidence"),
                       "unit_id": c.get("unit_id"), "card_id": cid, "origin": tag,
                       "machine_action": v.get("action", "?"),
                       "machine_issues": v.get("issues", []),
                       "prop": v.get("prop", "")}
                merged[key] = rec
            elif tag == "llm" and rec.get("origin") != "llm":
                # LLM 版优先（概念更准），但保留机器抽取版作为留档
                rec["machine_rule_variant"] = rec.get("concept")
                rec["concept"] = c.get("concept")
                rec["q"] = c.get("q")
                rec["a"] = c.get("a")
                rec["origin"] = "llm"
                rec["card_id"] = cid
                rec["machine_action"] = v.get("action", rec.get("machine_action"))
                rec["machine_issues"] = v.get("issues", rec.get("machine_issues"))
                rec["prop"] = v.get("prop", rec.get("prop"))

    cards = list(merged.values())
    # ---- 人工核对结论透传（风险判定只认登记表，不认自动检测）----
    facts = load_facts(pid)
    for c in cards:
        f = facts.get(_norm(c.get("concept")))
        c["auto_ngram_candidates"] = suspect_proper_nouns(c.get("a") or "", "")  # 仅供排查
        if f:
            c["fact_check"] = {
                "observed": f.get("observed"), "expected": f.get("expected"),
                "issue": f.get("issue"), "verdict": f.get("verdict"),
                "disposition": f.get("disposition"),
                "disposition_note": f.get("disposition_note"),
                "note": f.get("note"), "reviewed_by": f.get("reviewed_by"),
            }
            c["risk_level"] = {"block": "high", "caution": "medium", "ok": "low"}.get(
                str(f.get("verdict")), "medium")
        else:
            c["fact_check"] = None
            c["risk_level"] = "unknown"

    # ---- 排序：先 block，再 caution，再 ok，未核对排最后 ----
    order = {"high": 0, "medium": 1, "low": 2, "unknown": 3}
    cards.sort(key=lambda c: (order.get(c["risk_level"], 3), c["concept"]))
    total = len(cards)
    m_pass = sum(1 for c in cards if c.get("machine_action") == "pass")
    m_rej = sum(1 for c in cards if c.get("machine_action") == "reject")
    high = sum(1 for c in cards if c["risk_level"] == "high")
    caution = sum(1 for c in cards if c["risk_level"] == "medium")
    checked = sum(1 for c in cards if c["fact_check"])
    unknown = total - checked
    disp = {"pass": 0, "revise": 0, "reject": 0}
    for c in cards:
        d = (c.get("fact_check") or {}).get("disposition")
        if d in disp:
            disp[d] += 1

    L = [f"# {pid} · 视频号学习卡 合并抽审清单", "",
         f"> 生成：{datetime.now().astimezone().isoformat(timespec='seconds')}｜"
         f"候选 {total}：机器通过 {m_pass} / 机器驳回 {m_rej}｜"
         f"人工核对 {checked} / {total}｜"
         f"**处置：放行 {disp['pass']} / 需改 {disp['revise']} / 驳回 {disp['reject']}**"
         f"（未核对 {unknown}）", "",
         "本清单合并两路候选：**规则抽取**（card_reextract）与 **LLM 重抽**（card_llm_extract）。"
         "机器预审判定照原样列出，未改任何预审规则；"
         "「人工核对」栏是逐条回原文核过的事实差异，**发布前必须处理标记为「必须改」的卡**。", "",
         "## 一、口径说明", "",
         "| 列 | 含义 |", "|---|---|",
         "| 机器判定 | card_precheck_generic 的 pass/reject/revise，原样透传 |",
         "| 机器理由 | 预审 issue 列表 |",
         "| 来源 | `llm` = LLM 重抽；`rule` = 规则抽取 |",
         "| 事实核对 | registry/card_answer_facts.json 里的人工核实结论（答案与原文是否一致） |",
         "| 处置 | 人工处置建议：`pass` 放行 / `revise` 改后放行 / `reject` 驳回 |",
         "",
         "> 事实核对与处置**正交**：机器驳回不等于内容有错（规则词表缺本域术语、子串判定），"
         "事实无误也不等于该发（概念是口语碎片）。", "",
         "## 二、抽审清单", ""]

    for i, c in enumerate(cards[:args.top], 1):
        issue = ", ".join(c.get("machine_issues") or []) or "-"
        fc = c.get("fact_check")
        if fc:
            verdict = {"block": "**必须改**", "caution": "**需确认**", "ok": "无差异"}.get(
                str(fc.get("verdict")), fc.get("verdict"))
            fact_line = (f"观察到「{fc.get('observed')}」；原文是「{fc.get('expected')}」"
                         f"（{fc.get('issue')}）→ {verdict}。{fc.get('note') or ''}")
        else:
            fact_line = "**尚未人工核对** —— 放行前必须回原文逐句比对"
        d = (fc or {}).get("disposition")
        dlabel = {"pass": "✅ 放行", "revise": "🔧 改后放行", "reject": "❌ 驳回"}.get(d, "待定")
        L.append(f"### {i}. {c['concept']}　`{c['origin']}`　处置：{dlabel}")
        L.append(f"- **问**：{c.get('q')}")
        L.append(f"- **答**：{c.get('a')}")
        L.append(f"- **来源**：{c.get('source')}　| 证据：{c.get('evidence')}")
        L.append(f"- **机器判定**：{c.get('machine_action')}　| 机器理由：{issue}")
        L.append(f"- **事实核对**：{fact_line}")
        if fc and fc.get("disposition_note"):
            L.append(f"- **处置理由**：{fc['disposition_note']}")
        L.append(f"- **勾选**：☐ 通过　☐ 修改　☐ 驳回")
        L.append("")

    L += ["## 三、机器判定与人工处置对照", "",
          "| 概念 | 来源 | 机器判定 | 机器理由 | 事实核对 | 人工处置 |", "|---|---|---|---|---|---|"]
    for c in cards:
        issue = ", ".join(c.get("machine_issues") or []) or "-"
        fc = c.get("fact_check")
        v = {"block": "必须改", "caution": "需确认", "ok": "无差异"}.get(
            str((fc or {}).get("verdict")), "未核对")
        d = {"pass": "✅ 放行", "revise": "🔧 改后放行", "reject": "❌ 驳回"}.get(
            (fc or {}).get("disposition"), "待定")
        L.append(f"| {c['concept']} | {c['origin']} | {c.get('machine_action')} | {issue} | {v} | {d} |")

    L += ["", "---", "",
          "1. 预审为**机器规则**，不等于语义正确；本清单已附逐条人工核实要点。",
          "2. 勾选「通过」后走 `learning_release.py`（发布门强制）才合并入库。",
          "3. 视频号内容为学习资料，不构成投资建议。"]

    md = "\n".join(L) + "\n"
    payload = {"schema_version": "card_review_merge.v1", "pid": pid,
               "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
               "machine": {"pass": m_pass, "reject": m_rej, "total": total},
               "cards": cards}

    if args.write:
        R.mkdir(parents=True, exist_ok=True)
        (R / f"card_review_merged_{pid}_{DATE}.json").write_text(
            json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
        (R / f"card_review_merged_{pid}_{DATE}.md").write_text(md, encoding="utf-8")
        # 双写：C:\项目\deliverables 是唯一主本，仓内 deliverables/ 是归档副本
        # —— 两边**同名同内容**（含日期前缀），否则双写闸门放行但归档契约不成立。
        plat_name = f"{datetime.now():%Y-%m-%d}_{pid}_视频号学习卡抽审清单.md"
        DELIV.mkdir(exist_ok=True)
        (DELIV / plat_name).write_text(md, encoding="utf-8")
        PLATFORM_DELIV.mkdir(exist_ok=True)
        (PLATFORM_DELIV / plat_name).write_text(md, encoding="utf-8")
        print(f"written: card_review_merged_{pid}_{DATE}.md")
        print(f"deliverable: {PLATFORM_DELIV / plat_name}")
        print(f"archive    : {DELIV / plat_name}")
    else:
        print(md)
    return 0


if __name__ == "__main__":
    sys.exit(main())
