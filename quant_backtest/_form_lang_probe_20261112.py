# -*- coding: utf-8 -*-
"""形态语言原型：把「笔序 + 中枢 + 位置」翻译成缠论结构话术。

起因：2026-11-11 老田发 ST美克(600337) 5分钟缠论画线图，指出
「缠论不是讲的因子，讲的是形态」——图上的语言是：
    黄色数字 = 笔端点价（3.65 / 3.36 / 3.57 / 3.36 / 3.50 ...）
    黄折线   = 笔（端点首尾相接，方向交替）
    白/绿框  = 中枢（上下沿 = ZG/ZD）
    紫/黄水平线 = 笔端点价位参考
本原型验证：chanlun_bi.analyze() 的 bis/pivots 能否直接产出同一套语言。
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.stdout.reconfigure(encoding="utf-8")
import pandas as pd  # noqa: E402
from chanlun_bi import analyze  # noqa: E402

ASH = os.path.join(HERE, "data", "ashare")


def load_bars(code, upto, n=250):
    fp = os.path.join(ASH, code.replace(".", "_") + ".parquet")
    if not os.path.exists(fp):
        return []
    df = pd.read_parquet(fp)
    df["trade_date"] = df["trade_date"].astype(str)
    df = df[df["trade_date"] <= str(upto)].tail(n)
    bars = []
    for r in df.itertuples():
        bars.append({"dt": str(r.trade_date), "o": float(r.open),
                     "h": float(r.high), "l": float(r.low),
                     "c": float(r.close), "v": float(getattr(r, "vol", 0) or 0)})
    return bars


def form_text(bars, price=None, zg_hint=None, zd_hint=None):
    """→ 形态语言 dict。"""
    if not bars:
        return {"ok": False, "why": "无K线"}
    a = analyze(bars, [b["c"] for b in bars])
    bis, pivots = a["bis"], a["pivots"]
    if not bis:
        return {"ok": False, "why": "无笔"}
    tail = bis[-6:]
    chain = [round(tail[0]["s_price"], 2)] + [round(b["e_price"], 2) for b in tail]
    cur = float(price) if price else bars[-1]["c"]
    # 选中枢：优先 zg/zd 双匹配，否则取最近一个
    pv = None
    if zg_hint and zd_hint:
        for p in pivots:
            if abs(p["zg"] - float(zg_hint)) / float(zg_hint) < 0.02 and \
               abs(p["zd"] - float(zd_hint)) / float(zd_hint) < 0.02:
                pv = p
                break
    if pv is None and pivots:
        pv = pivots[-1]
    out = {"ok": True, "chain": chain, "cur": cur,
           "n_bi": len(bis), "n_pivot": len(pivots)}
    if pv:
        w = (pv["zg"] / pv["zd"] - 1) * 100
        pos = (cur / pv["zg"] - 1) * 100
        idx = pivots.index(pv) + 1
        above = sum(1 for b in bis if b["s_dt"] >= pv["e_dt"] and b["dir"] == 1)
        out.update({"zg": round(pv["zg"], 2), "zd": round(pv["zd"], 2),
                    "width": round(w, 1), "pos": round(pos, 1),
                    "pivot_idx": idx, "pivot_n_bi": pv["n_bi"],
                    "pivot_s": str(pv["s_dt"]), "pivot_e": str(pv["e_dt"]),
                    "bi_after": above})
    return out


def humanize(f):
    """→ 一句缠论形态话术。"""
    if not f.get("ok"):
        return "结构不足：" + str(f.get("why"))
    s = "笔序 " + "→".join("%.2f" % x for x in f["chain"])
    if "zg" in f:
        s += "；第%d个中枢[%.2f, %.2f]（宽%.1f%%，%d笔）" % (
            f["pivot_idx"], f["zd"], f["zg"], f["width"], f["pivot_n_bi"])
        p = f["pos"]
        if p < -3:
            s += "，现价%.2f在沿下方%.1f%%（回到中枢内）" % (f["cur"], -p)
        elif p <= 1:
            s += "，现价%.2f贴沿（+%.1f%%）" % (f["cur"], p)
        elif p <= 3:
            s += "，现价%.2f沿上小幅悬空（+%.1f%%）" % (f["cur"], p)
        elif p <= 8:
            s += "，现价%.2f离沿%.1f%%（追高风险）" % (f["cur"], p)
        else:
            s += "，现价%.2f高位悬空%.1f%%（非贴沿买点）" % (f["cur"], p)
    return s


if __name__ == "__main__":
    # 样本1：图里那只 —— ST美克 600337（图是5分钟，我们只有日线，结构语言同构）
    code = sys.argv[1] if len(sys.argv) > 1 else "600337.SH"
    upto = sys.argv[2] if len(sys.argv) > 2 else "20261111"
    bars = load_bars(code, upto)
    print("=" * 78)
    print("样本 %s  截至 %s  %d 根日线" % (code, upto, len(bars)))
    print("-" * 78)
    f = form_text(bars)
    print(humanize(f))
    print("原始:", json.dumps(f, ensure_ascii=False))
    # 再抽一条真实三买事件做对照
    print("=" * 78)
    sig = os.path.join(HERE, "data", "sig_events",
                       "sig_events_market_v3_20251111_20261111.json")
    ev = [e for e in json.load(open(sig, encoding="utf-8"))["events"]
          if e.get("type") == "3买" and e.get("score")]
    ev.sort(key=lambda e: -e["score"])
    for e in ev[:3]:
        b = load_bars(e["stock"], e["day"])
        g = form_text(b, e["price"], e["zg"], e["zd"])
        print("[%s %s score=%s 三买]" % (e["stock"], e["day"], e["score"]))
        print("  ", humanize(g))
