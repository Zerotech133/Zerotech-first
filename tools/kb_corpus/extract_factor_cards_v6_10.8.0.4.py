# -*- coding: utf-8 -*-
"""从 v6 训练卡里提取可计算因子候选（方法/规则类，命中三类主题）。
只读源数据，输出 factor_cards_from_v6_20261121.jsonl + 统计。
"""
import json
from pathlib import Path
from collections import Counter

P = Path(r"C:/项目/知识库/95_KG/_remote_sync_10.8.0.4_20261121/card_sft_train_v6.jsonl")
OUT = Path(r"C:/项目/知识库/95_KG/_remote_sync_10.8.0.4_20261121/factor_cards_from_v6_20261121.jsonl")

THEMES = {
    "K线量能": ["量能", "放量", "缩量", "成交量", "量价", "换手", "地量", "天量", "主力资金", "资金流", "K线", "k线"],
    "择时择势": ["择时", "择势", "金叉", "死叉", "背驰", "买卖点", "中枢", "突破", "回踩", "支撑", "压力", "趋势", "级别", "多周期", "反转", "均线"],
    "建仓管理": ["建仓", "仓位", "止损", "止盈", "加仓", "减仓", "满仓", "空仓", "分批", "盈亏比", "风控", "成本"],
}


def theme_of(text):
    hits = {}
    for t, words in THEMES.items():
        h = [w for w in words if w in text]
        if h:
            hits[t] = h
    return hits


cards = []
for line in open(P, encoding="utf-8"):
    r = json.loads(line)
    meta = r.get("meta") or {}
    try:
        cs = json.loads(r["messages"][-1]["content"])
    except Exception:
        continue
    if not isinstance(cs, list):
        continue
    for c in cs:
        if not isinstance(c, dict):
            continue
        if c.get("card_type") not in ("方法", "规则"):
            continue
        text = (c.get("claim") or "") + " " + (c.get("condition") or "") + " " + (c.get("action") or "")
        th = theme_of(text)
        if not th:
            continue
        cards.append({
            "concept": c.get("concept"),
            "claim": c.get("claim"),
            "card_type": c.get("card_type"),
            "conditions": c.get("conditions"),
            "action": c.get("action"),
            "evidence": c.get("evidence"),
            "confidence": c.get("confidence"),
            "themes": th,
            "account": meta.get("blogger") or meta.get("account"),
            "date": meta.get("published_at") or meta.get("date"),
        })

with OUT.open("w", encoding="utf-8") as f:
    for c in cards:
        f.write(json.dumps(c, ensure_ascii=False) + "\n")

tc = Counter()
ct = Counter()
for c in cards:
    for t in c["themes"]:
        tc[t] += 1
    ct[c["card_type"]] += 1
print("因子候选卡", len(cards))
print("主题分布", dict(tc))
print("类型分布", dict(ct))
print("产物", OUT.name)
