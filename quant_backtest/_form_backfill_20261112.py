# -*- coding: utf-8 -*-
"""一次性补算：给已落盘的 sig_events 补 form / chart 字段（2026-11-12）

背景：market_scan 自本日起出信号时自带形态，但已存在的产物（20251111_20261111）
没有这两个字段。重扫一次要 230s 且会触发影子采集副作用，故单独补算一次。

补算逻辑**刻意复刻 market_scan 的代码路径**（chanlun_signal.analyze 拿整份结构
→ chanlun_form.form_from_struct 复用 → chart_from_struct 同一份 st），因此补出来
的值 = 未来重扫会得到的值，不是另写一套近似。

校验（缺一不可）：
  1. 信号字段逐条不变（stock/type/day/dt/price/zg/zd/score/bei*）；
  2. 与账本回落路径 form_at() 逐位一致（否则说明两条路径算法不同，账本会因
     读的是哪份产物而给出不同话术）；
  3. 结构图与形态指向同一中枢（这正是本次要修的 56% 图文矛盾）。
"""
import json
import os
import shutil
import time

import chanlun_form as CF
import ledger_form as LF
from chanlun_signal import analyze as chan_analyze
from market_scan import FORM_TYPES, WARMUP

ASH = "data/ashare"
SIG = "data/sig_events/sig_events_market_v3_20251111_20261111.json"
KEY = ("stock", "type", "day", "dt", "price", "zg", "zd", "score",
       "bei", "bei2", "bei24", "tbe24", "mbei")


def bars_int(code):
    """与 market_scan 同口径：dt 为 int、日期升序。"""
    import pandas as pd

    fp = os.path.join(ASH, code.replace(".", "_") + ".parquet")
    if not os.path.exists(fp):
        return []
    b = pd.read_parquet(fp).sort_values("trade_date").reset_index(drop=True)
    return [{"dt": int(t), "o": float(o), "h": float(h), "l": float(l),
             "c": float(c)}
            for t, o, h, l, c in zip(b["trade_date"], b["open"], b["high"],
                                     b["low"], b["close"])]


def main():
    # 源文件：优先用原样备份（本脚本可能因算法微调重跑，不能拿已补过的文件当源）
    src = SIG + ".bak-20261112"
    if not os.path.exists(src):
        src = SIG
    j = json.load(open(src, encoding="utf-8"))
    ev = j["events"]
    before = [tuple(e.get(k) for k in KEY) for e in ev]
    print("事件 %d 条，其中 %s 需补形态" % (len(ev), "/".join(FORM_TYPES)))

    t0 = time.time()
    by_stock = {}
    for e in ev:
        if e.get("type") in FORM_TYPES:
            by_stock.setdefault(e["stock"], []).append(e)

    n_ok = n_skip = 0
    mismatch = []
    for si, (code, items) in enumerate(sorted(by_stock.items())):
        bars = bars_int(code)
        if not bars:
            n_skip += len(items)
            continue
        d2i = {b["dt"]: k for k, b in enumerate(bars)}
        for e in items:
            i = d2i.get(int(e["day"]))
            if i is None:
                n_skip += 1
                continue
            seg = bars[: i + 1][-WARMUP:]
            st = chan_analyze(seg) or {}
            cur = float(seg[-1]["c"])
            fm = CF.form_from_struct(st, cur, nbars=len(seg))
            fm.update(CF.scan_meta(e["day"], e.get("price"), e.get("dt"), cur))
            e["form"] = fm
            e["chart"] = CF.chart_from_struct(st, seg, CF.CHART_ND)
            n_ok += 1

            # 校验 2：与账本回落路径（自算结构）逐位对比
            alt = CF.form_at(LF.bars_of(os.path.join(
                ASH, code.replace(".", "_") + ".parquet")),
                e["day"], e.get("price"), e.get("zg"), e.get("zd"), e.get("dt"))
            if {k: v for k, v in alt.items() if k != "why"} != {k: v for k, v in fm.items() if k != "why"}:
                mismatch.append((code, e["day"]))
            # 校验 3：图最后一个框 == 文字中枢（且必须有框）
            ch = e["chart"]
            if fm.get("zg"):
                if not ch or not ch["p"]:
                    mismatch.append((code, e["day"], "图上没有中枢框"))
                elif abs(ch["p"][-1][2] - fm["zg"]) > 0.02 or \
                        abs(ch["p"][-1][3] - fm["zd"]) > 0.02:
                    mismatch.append((code, e["day"], "图文中枢不一致"))
        if (si + 1) % 100 == 0:
            print("  %d/%d 只（%.0fs）" % (si + 1, len(by_stock),
                                         time.time() - t0), flush=True)

    after = [tuple(e.get(k) for k in KEY) for e in ev]
    assert before == after, "信号字段被改动了！"
    print("补算 %d 条，跳过 %d 条，信号字段逐条不变 ✓" % (n_ok, n_skip))
    print("不一致 %d 条%s" % (len(mismatch), ("：" + str(mismatch[:5]))
                            if mismatch else "（两条路径逐位一致）"))

    bak = SIG + ".bak-20261112"
    if not os.path.exists(bak):
        shutil.copy(SIG, bak)
    json.dump(j, open(SIG, "w", encoding="utf-8"), ensure_ascii=False)
    print("已写回 %s（%.1f MB），原样备份 %s"
          % (SIG, os.path.getsize(SIG) / 1e6, bak))


if __name__ == "__main__":
    main()
