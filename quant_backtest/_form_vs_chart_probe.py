# -*- coding: utf-8 -*-
"""探针：账本「依据」文字（250 根结构）与小图（60 根结构）是不是同一个中枢？

若两套窗口画出的最后一个中枢不同，页面上就会出现「文字说中枢③[23.5-31.5]，
图里画的是另一个框」——图文互相矛盾。这不是美观问题，是可解释性问题。
"""
import json

import ledger_form as LF

ASH = "data/ashare"
SIG = "data/sig_events/sig_events_market_v3_20251111_20261111.json"

j = json.load(open(SIG, encoding="utf-8"))
ev = [e for e in j["events"] if e["type"] == "3买"]
# 取最近 40 条，覆盖面足够
sample = ev[-40:]

n = 0
bad = 0
for e in sample:
    bars = LF.bars_of("%s/%s.parquet" % (ASH, e["stock"].replace(".", "_")))
    if not bars:
        continue
    fm = LF.form_of(bars, e["day"], e.get("price"), e.get("zg"), e.get("zd"),
                    e.get("dt"))
    ch = LF.chart_of(bars, e["day"], nd=60)
    if not fm.get("ok") or not ch or not ch["p"]:
        continue
    n += 1
    # 250 窗口的最后一个中枢 vs 60 窗口的最后一个中枢
    z250 = (fm.get("zg"), fm.get("zd"))
    z60 = (ch["p"][-1][2], ch["p"][-1][3])
    same = (z250[0] is not None
            and abs(z250[0] - z60[0]) < 0.02 and abs(z250[1] - z60[1]) < 0.02)
    if not same:
        bad += 1
        if bad <= 6:
            print("%s %s  文字中枢 %s/%s   图上中枢 %s/%s  ← 不一致"
                  % (e["stock"], e["day"], z250[0], z250[1], z60[0], z60[1]))

print("\n样本 %d 条，图文中枢不一致 %d 条（%.0f%%）"
      % (n, bad, 100.0 * bad / n if n else 0))
