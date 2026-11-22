# -*- coding: utf-8 -*-
"""从 teacher_pool_1500 提取 K线量能/择时择势/建仓管理 方法候选。
只读：输入已同步的 jsonl，输出分类清单，不改任何源数据。
"""
import json
import re
from pathlib import Path

P = Path(r"C:/项目/知识库/95_KG/_remote_sync_10.8.0.4_20261121/teacher_pool_1500.jsonl")
OUT = Path(r"C:/项目/知识库/95_KG/_remote_sync_10.8.0.4_20261121/factor_method_candidates_20261121.jsonl")

# 三类关键词（宽口径，宁可多捞，后面人工/规则再筛）
CATS = {
    "kline_volume": ["量能", "放量", "缩量", "K线", "k线", "成交量", "地量", "天量", "量价", "换手", "委比", "内盘", "外盘", "资金流", "主力资金"],
    "timing_trend": ["择时", "择势", "金叉", "死叉", "背驰", "买卖点", "中枢", "突破", "回踩", "支撑", "压力", "趋势", "多头", "空头", "级别", "反转", "启动"],
    "position_risk": ["建仓", "仓位", "止损", "止盈", "加仓", "减仓", "满仓", "空仓", "风控", "分批", "成本", "盈亏比", "轻仓", "重仓"],
}


def hit(text, words):
    return [w for w in words if w in text]


rows = []
for line in open(P, encoding="utf-8"):
    d = json.loads(line)
    text = d.get("text") or ""
    cats = {}
    for c, words in CATS.items():
        h = hit(text, words)
        if h:
            cats[c] = h
    if cats:
        rows.append({
            "vid": d.get("vid"),
            "account": d.get("account"),
            "date": d.get("date"),
            "title": d.get("title"),
            "cats": cats,
            "text": text,
        })

with OUT.open("w", encoding="utf-8") as f:
    for r in rows:
        f.write(json.dumps(r, ensure_ascii=False) + "\n")

# 统计
from collections import Counter
cc = Counter()
both = 0
for r in rows:
    for c in r["cats"]:
        cc[c] += 1
    if len(r["cats"]) >= 2:
        both += 1
print("总文案", sum(1 for _ in open(P, encoding="utf-8")), "命中方法候选", len(rows))
print("分类命中", dict(cc), "跨≥2类", both)
print("产物", OUT.name)
