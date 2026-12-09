# -*- coding: utf-8 -*-
"""西贝贾1908 情绪周期：追加 10 条事实核对（4 LLM + 6 规则），追加不覆盖。"""
import json
from pathlib import Path

P = Path(r"C:/项目/老田的AI助手/agent_platform/registry/card_answer_facts.json")
PID = "视频号学习_西贝贾1908_20261209"
WHO = "老田侧人工复核（2026-12-09）"

NEW = [
    # ---- LLM 四条：逐条回原文核对，数字零漂移、专名零臆测 ----
    dict(project_id=PID, concept="资金虹吸效应", observed="11月6号东方系集体涨停；资金切换前排龙头",
         expected="原文「11月6号东方系集体涨停…到了第二天大阳线数量变少，资金切换到前排涨停。这一天就是我们上车前排龙头的时机」",
         issue="none", verdict="ok",
         note="数字「11月6号」与原文一致；结论「打板龙头安全买点」原文明确写出。资金从其他板块抽离/后排切前排、去弱留强均与原文一致。",
         reviewed_by=WHO, disposition="pass", disposition_note="事实无误且概念为可复用机制，放行。"),
    dict(project_id=PID, concept="情绪修复期", observed="炸板率 50%→30% 以下；连板高度四五个板",
         expected="原文「炸板率从原先冰点的恐惧释放的50%，下降到30%以下」「从原先的两三个板突破至四五个板」",
         issue="none", verdict="ok",
         note="数字 50%/30%/两三个/四五个全部与原文一致；「多看少动、随时迎来普涨启动」原文明确。",
         reviewed_by=WHO, disposition="pass", disposition_note="事实无误，判据可复用，放行。"),
    dict(project_id=PID, concept="高位分歧", observed="高位股滞涨拉不动；先止盈；低开高走/快速回封可打板；退潮观望",
         expected="原文「连续拉了几个涨停板，拉不动了…遇到高位分歧，我们先止盈，当次日出现低开高走或者快速回风的时候，我们可以打板进…持续震荡或者下跌…进入退潮期。我们就先观望」",
         issue="none", verdict="ok",
         note="「快速回封」为规范化 high 规则（原文 ASR「回风」）替换，有据。策略结论与原文逐句一致，无数字漂移。",
         reviewed_by=WHO, disposition="pass", disposition_note="事实无误，策略完整，放行。"),
    dict(project_id=PID, concept="一致加速期", observed="龙抬头；急涨末期；头马松动、换手率异常变多",
         expected="原文「资金会在主线或者龙头上开始加速的赶顶，也就是我们常说的龙抬头的一个走势」「急涨加速就是上涨行情的末期」「龙头高位的滞涨，头马开始松动，换手率异常变多」",
         issue="none", verdict="ok",
         note="「头马」为本批 low 规则只标记不替换的 ASR 噪声，LLM 照录原文未臆改，正确；人工抽审时标注该词待确认。其余结论与原文一致。",
         reviewed_by=WHO, disposition="pass", disposition_note="事实无误；「头马」照录原文并在抽审清单标注，放行。"),
    # ---- 规则版六条：事实是原文截取（无误），但概念是短语碎片，不可作为知识卡 ----
    dict(project_id=PID, concept="恐惧风险释放完毕之后", observed="整段开场白截取",
         expected="原文开场「大家好，今天讲情绪周期…先点赞和关注」",
         issue="concept_fragment", verdict="ok",
         note="答案为原文截取，事实无出入；但概念是句中碎片且答案含 CTA 开场白，不构成独立知识卡。",
         reviewed_by=WHO, disposition="reject", disposition_note="碎片+CTA，不可发；同一知识已由 LLM 版情绪修复期卡覆盖。"),
    dict(project_id=PID, concept="当市场的情绪开始逐步修复后", observed="修复期判据段截取",
         expected="原文「如果炸板率从原先冰点的恐惧释放的50%，下降到30%以下…」",
         issue="concept_fragment", verdict="ok",
         note="事实与原文一致；概念为状语碎片，非名词性概念。",
         reviewed_by=WHO, disposition="reject", disposition_note="同段知识已由 LLM 版情绪修复期卡覆盖，碎片驳回。"),
    dict(project_id=PID, concept="月6号东方系集体涨停", observed="案例段截取（日期被截成「月6号」）",
         expected="原文「11月6号东方系集体涨停」",
         issue="concept_fragment", verdict="caution",
         note="概念把「11月6号」截成「月6号」，日期残缺；事实答案内数字完整，但概念不可用。",
         reviewed_by=WHO, disposition="reject", disposition_note="日期残缺的碎片概念，驳回；案例已由 LLM 版资金虹吸效应卡覆盖。"),
    dict(project_id=PID, concept="换手率异常变多", observed="一致加速期末段截取",
         expected="原文「换手率异常变多，看到这个时候就是股票的见顶信号」",
         issue="concept_fragment", verdict="ok",
         note="事实与原文一致；概念为条件短语碎片。",
         reviewed_by=WHO, disposition="reject", disposition_note="同段知识已由 LLM 版一致加速期卡覆盖，碎片驳回。"),
    dict(project_id=PID, concept="连续拉了几个涨停板", observed="高位分歧段截取",
         expected="原文「连续拉了几个涨停板，拉不动了，这就是典型的高位分歧」",
         issue="concept_fragment", verdict="ok",
         note="事实与原文一致；概念为描述短语碎片。",
         reviewed_by=WHO, disposition="reject", disposition_note="同段知识已由 LLM 版高位分歧卡覆盖，碎片驳回。"),
    dict(project_id=PID, concept="上涨趋势有惯性", observed="冰点期段截取",
         expected="原文「上涨趋势有惯性，下跌趋势也有惯性」",
         issue="concept_fragment", verdict="ok",
         note="事实与原文一致（利弗摩尔引言照录）；概念为从句碎片。",
         reviewed_by=WHO, disposition="reject", disposition_note="碎片概念，且冰点期结论已由 LLM 版高位分歧卡的策略部分覆盖；驳回。"),
]

d = json.loads(P.read_text(encoding="utf-8"))
existing = {(e.get("project_id"), e.get("concept")) for e in d["entries"]}
added = 0
for e in NEW:
    key = (e["project_id"], e["concept"])
    if key in existing:
        print("SKIP_EXIST", e["concept"])
        continue
    d["entries"].append(e)
    existing.add(key)
    added += 1
P.write_text(json.dumps(d, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
print("ADDED", added, "TOTAL", len(d["entries"]))
