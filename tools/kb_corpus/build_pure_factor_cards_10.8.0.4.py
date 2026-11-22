# -*- coding: utf-8 -*-
"""固化纯化+可计算因子档，供方案与后续回测消费。只读中间档，输出两个最终档。"""
import json
from pathlib import Path
from collections import Counter

BASE = Path(r"C:/项目/知识库/95_KG/_remote_sync_10.8.0.4_20261121")
IN = BASE / "factor_cards_from_v6_20261121.jsonl"
PURE = BASE / "factor_cards_pure_20261121.jsonl"
CALC = BASE / "factor_cards_computable_20261121.jsonl"

CORE = ['止损','止盈','建仓','仓位','加仓','减仓','金叉','死叉','背驰','中枢','均线','成交量','量能','换手','K线','k线','买点','卖点','突破','回踩','支撑位','压力位','多头','空头','资金流','主力','涨停','跌停','盈亏比','分批','空仓','满仓','筹码','盘口','板块','个股','股价']
OTHER = ['液冷','散热','芯片','服务器','GPU','光模块','封装','制程','晶圆','操作系统','数据库','模型','训练','算力中心','机架','机柜']
CALCW = ['大于','小于','超过','低于','上穿','下穿','突破','回踩','%','倍','日均','均线','连续','比例','阈值','放量','缩量']

rows = [json.loads(l) for l in open(IN, encoding="utf-8")]
pure, calc = [], []
for r in rows:
    txt = (r.get("claim") or "") + " " + (r.get("conditions") or "") + " " + (r.get("action") or "")
    if any(w in txt for w in CORE) and not any(w in txt for w in OTHER):
        r2 = dict(r)
        r2["purity"] = "pure_trading"
        pure.append(r2)
        if any(w in txt for w in CALCW):
            r3 = dict(r2)
            r3["computable"] = True
            # 粗判因子族
            fam = []
            if any(w in txt for w in ['成交量','量能','换手','放量','缩量','资金流','主力','筹码']):
                fam.append("量能")
            if any(w in txt for w in ['金叉','死叉','均线','突破','回踩','支撑','压力','中枢','背驰','趋势','多周期']):
                fam.append("择时")
            if any(w in txt for w in ['止损','止盈','仓位','建仓','加仓','减仓','分批','盈亏比','风控']):
                fam.append("仓位风控")
            r3["factor_family"] = fam or ["其他"]
            calc.append(r3)

for path, data in [(PURE, pure), (CALC, calc)]:
    with path.open("w", encoding="utf-8") as f:
        for r in data:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")

famc = Counter()
for r in calc:
    for x in r["factor_family"]:
        famc[x] += 1
print("纯交易域", len(pure), "可计算", len(calc))
print("因子族分布(可多标签)", dict(famc))
print("产物", PURE.name, CALC.name)
