# -*- coding: utf-8 -*-
"""缠论双口径消费链 falsifier · 只读审计（2026-11-15）

回答唯一问题：**已废弃的 A 口径 signals（chanlun_bi.find_signals，前视幻觉）
到底会不会流进权威信号链 / 回测链 / 生产扫描链？**

方法：不修改任何生产模块，只在运行时 monkeypatch 注入「毒丸信号」，
用构造输入实证数据的流向。四组判据，任一与预期相反即证明风险成立。

  F1  A 口径自身确实产出 signals（证明 SIGNALS_DEPRECATED 只是标记，无运行时闸门）
  F2  给 A 口径注入毒丸 → chanlun_signal.analyze 的输出里【不该】有毒丸
      （证明权威层覆盖了 st["signals"]；若有毒丸 = 覆盖失效，P0）
  F3  给 B 口径注入毒丸 → chanlun_signal.analyze 的输出里【该】有毒丸
      （证明权威层 signals 确实来自 chanlun_signal.find_signals）
  F4  给 B 口径注入毒丸 → chanlun_backtest.analyze 的 events 里【该】有毒丸
      （证明回测层消费的是 B 口径；同时确认它不读 A 口径）

另做静态 AST 扫描：全仓 .py 里所有 `from chanlun_bi/chanlun_signal import analyze`
的绑定归属，以及 binding 所在模块是否读取 `["signals"]`。

输出：JSON 落盘（本机 stdout 有数字串味，结论一律按文件字节复核）。
"""
from __future__ import annotations

import ast
import json
import math
import os
import random
import sys

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

OUT = os.path.join(os.environ.get("TMP", "C:/Temp"), "chanlun_dual_caliber_falsifier.json")
POISON_A = "__POISON_A_DEPRECATED__"
POISON_B = "__POISON_B_AUTHORITATIVE__"


def make_bars(n=360, seed=42):
    """构造确定性合成 K 线：交替单调涨跌段（三角波），保证分型/笔/中枢成立。

    每段 seg 根单调、段末为明确极值；BI_MIN_GAP=4 要求处理后索引差 >=4，
    故 seg 取 9。dt 用整数序号（不写任何日期字面量，规避本机数字串味）。
    首版用正弦+小噪声，实测两套口径 signals 均为 0 ——  falsifier 失去真实
    信号对照，故改为分段三角波（本函数由 falsifier 自检项 F0 守护）。
    """
    rnd = random.Random(seed)
    seg = 9
    pts = []
    p = 20.0
    for k in range(n // seg + 3):
        pts.append(p)
        p += (3.0 if k % 2 == 0 else -2.4)  # 净上漂，避免长期横盘吞噬分型
    bars = []
    for i in range(n):
        k = i // seg
        t = (i % seg) / float(seg)
        a, b = pts[k], pts[k + 1]
        px = a + (b - a) * t + rnd.uniform(-0.10, 0.10)
        hi = px + abs(rnd.uniform(0.15, 0.40))
        lo = px - abs(rnd.uniform(0.15, 0.40))
        op = px + rnd.uniform(-0.10, 0.10)
        bars.append({"dt": i + 1, "o": round(op, 4), "h": round(hi, 4),
                     "l": round(lo, 4), "c": round(px, 4)})
    return bars


def sig_has(sigs, tag):
    return any(tag in json.dumps(s, ensure_ascii=False, default=str) for s in (sigs or []))


def main():
    bars = make_bars()
    import chanlun_bi
    import chanlun_signal
    import chanlun_backtest

    res = {"bars": len(bars), "checks": {}, "static": {}}

    # ---- 基线：两套口径各自能产出什么 ----
    orig_a = chanlun_bi.find_signals
    orig_b = chanlun_signal.find_signals
    st_a = chanlun_bi.analyze(bars, [b["c"] for b in bars])
    st_b = chanlun_signal.analyze(bars)
    res["baseline"] = {
        "a_signals_n": len(st_a.get("signals") or []),
        "b_signals_n": len(st_b.get("signals") or []),
        "a_keys": sorted((st_a.get("signals") or [{}])[0].keys()) if st_a.get("signals") else [],
        "b_keys": sorted((st_b.get("signals") or [{}])[0].keys()) if st_b.get("signals") else [],
        "a_has_signals_key": "signals" in st_a,
        "b_has_signals_key": "signals" in st_b,
        "deprecated_flag": getattr(chanlun_bi, "SIGNALS_DEPRECATED", None),
        "bi_struct_n": len(st_b.get("bis") or []),
        "pivot_n": len(st_b.get("pivots") or []),
        "segment_n": len(st_b.get("segments") or []),
    }
    # F0：falsifier 自检——构造输入必须真的产出信号，否则整组实证无意义
    res["checks"]["F0_fixture_has_real_signals"] = {
        "expect": True,
        "actual": bool(st_a.get("signals")) and bool(st_b.get("signals")),
        "verdict": ("FIXTURE_OK" if (st_a.get("signals") and st_b.get("signals"))
                    else "FIXTURE_EMPTY__RESULTS_NOT_TRUSTWORTHY"),
    }

    # ---- F1：A 口径注入毒丸，自身能否产出 ----
    def poison_a(bis, pivots, macd=None):
        base = list(orig_a(bis, pivots, macd) or [])
        base.append({"d": bars[-1]["dt"], "p": bars[-1]["c"],
                     "t": POISON_A, "sub": POISON_A})
        return base

    chanlun_bi.find_signals = poison_a
    try:
        got = chanlun_bi.analyze(bars, [b["c"] for b in bars])
        res["checks"]["F1_A_caliber_emits_poison"] = {
            "expect": True, "actual": sig_has(got.get("signals"), POISON_A),
            "n": len(got.get("signals") or [])}
    finally:
        chanlun_bi.find_signals = orig_a

    # ---- F2：A 口径毒丸能否穿透到 chanlun_signal.analyze ----
    chanlun_bi.find_signals = poison_a
    try:
        got = chanlun_signal.analyze(bars)
        leaked = sig_has(got.get("signals"), POISON_A)
        res["checks"]["F2_A_poison_NOT_in_authoritative"] = {
            "expect": False, "actual": leaked,
            "verdict": "OVERRIDE_OK" if not leaked else "P0_LEAK",
            "n": len(got.get("signals") or [])}
    finally:
        chanlun_bi.find_signals = orig_a

    # ---- F3：B 口径毒丸应出现在 chanlun_signal.analyze ----
    def poison_b(bis, segments, pivots):
        base = list(orig_b(bis, segments, pivots) or [])
        base.append({"type": POISON_B, "dt": bars[-1]["dt"],
                     "price": bars[-1]["c"], "note": POISON_B})
        return base

    chanlun_signal.find_signals = poison_b
    try:
        got = chanlun_signal.analyze(bars)
        seen = sig_has(got.get("signals"), POISON_B)
        res["checks"]["F3_B_poison_in_authoritative"] = {
            "expect": True, "actual": seen,
            "verdict": "B_IS_SOURCE" if seen else "UNEXPECTED_SOURCE"}
    finally:
        chanlun_signal.find_signals = orig_b

    # ---- F4：B 口径毒丸应出现在回测层 events ----
    chanlun_signal.find_signals = poison_b
    try:
        st = chanlun_backtest.analyze(bars)
        ev = st.get("events") or []
        seen = sig_has(ev, POISON_B)
        # run_backtest 只认 .endswith("买") 之类，毒丸 type 可能不进 events，
        # 因此同时查 st["signals"] 与 events 两处，避免把「类型不识别」误判成「不消费」。
        res["checks"]["F4_B_poison_in_backtest_layer"] = {
            "expect": True, "actual": seen,
            "st_signals_has_poison": sig_has(st.get("signals"), POISON_B),
            "events_n": len(ev),
            "verdict": ("BACKTEST_CONSUMES_B" if seen else
                        "BACKTEST_B_IN_ST_ONLY__CHECK_EVENT_FILTER")}
    finally:
        chanlun_signal.find_signals = orig_b

    # ---- F5：单点防线检查 ----
    # 「覆盖」只在 chanlun_signal.analyze 里发生一次；若该赋值被重构掉，
    # A 口径会立刻回流。同时检查 SIGNALS_DEPRECATED 标记有没有被任何代码读取。
    p_sig = os.path.join(HERE, "chanlun_signal.py")
    with open(p_sig, "r", encoding="utf-8", errors="replace") as f:
        sig_src = f.read()
    sig_tree = ast.parse(sig_src)
    override_lines = []
    for node in ast.walk(sig_tree):
        if isinstance(node, ast.Assign):
            for t in node.targets:
                if (isinstance(t, ast.Subscript) and isinstance(t.value, ast.Name)
                        and t.value.id == "st"):
                    sl = t.slice
                    key = None
                    if isinstance(sl, ast.Constant):
                        key = sl.value
                    elif isinstance(sl, ast.Index) and isinstance(sl.value, ast.Constant):
                        key = sl.value.value
                    if key == "signals":
                        override_lines.append(node.lineno)
    res["checks"]["F5_single_override_line"] = {
        "expect": True, "actual": len(override_lines) == 1,
        "override_lines": override_lines,
        "verdict": ("SINGLE_POINT_DEFENSE" if len(override_lines) == 1
                    else "MULTI_OR_MISSING_OVERRIDE__RECHECK"),
    }

    # ---- F6：废弃标记是否有任何代码消费（闸门 or 仅常量） ----
    # 首版用「子串匹配整行文本」，把注释/字符串/本脚本自身全算成读取 → 假红灯。
    # 正解：AST 找 Name(ctx=Load) 且 id == SIGNALS_DEPRECATED，才是真·变量读取。
    flag_refs = []
    flag_loads = []
    for root, dirs, files in os.walk(HERE):
        dirs[:] = [d for d in dirs if d not in (".git", "__pycache__", "archive")]
        for fn in files:
            if not fn.endswith(".py"):
                continue
            p = os.path.join(root, fn)
            rel = os.path.relpath(p, HERE).replace("\\", "/")
            try:
                with open(p, "r", encoding="utf-8", errors="replace") as f:
                    src = f.read()
                tree = ast.parse(src)
            except Exception:
                continue
            for i, line in enumerate(src.splitlines(), 1):
                if "SIGNALS_DEPRECATED" in line:
                    flag_refs.append({"file": rel, "line": i,
                                      "text": line.strip()[:160], "kind": "textual"})
            for node in ast.walk(tree):
                if (isinstance(node, ast.Name) and node.id == "SIGNALS_DEPRECATED"
                        and isinstance(node.ctx, ast.Load)):
                    flag_loads.append({"file": rel, "line": node.lineno, "kind": "Name.Load"})
    res["static"]["deprecated_flag_refs"] = flag_refs
    res["static"]["deprecated_flag_loads"] = flag_loads
    res["checks"]["F6_deprecated_flag_is_dead_constant"] = {
        "expect": True,
        "actual": len(flag_loads) == 0,
        "textual_ref_count": len(flag_refs),
        "runtime_load_count": len(flag_loads),
        "verdict": ("NO_RUNTIME_GATE" if not flag_loads else "FLAG_IS_READ__RECHECK"),
    }

    # ---- F7：逐日截断重放，量化两套口径的「在线可见性」 ----
    # 对全窗每条信号 (dt, type)，从 dt+1 起逐根补 bar 重放，找最早能在线
    # 看到它的 lag；全窗可见但 20 根内始终不可见 = 事后重构幻觉（前视）。
    # 只用合成 bars，不依赖生产数据，可复跑。
    def replay(a_or_b, full_st=None):
        # full_st 允许外部传入「含幽灵的全窗结果」，供 F8 负向对照复用同一套
        # 重放逻辑——否则 F8 只验了注入器，F7 仍是恒真判据。
        full = full_st if full_st is not None else (
            chanlun_bi.analyze(bars, [b["c"] for b in bars]) if a_or_b == "A"
            else chanlun_signal.analyze(bars))
        keyf = (lambda s: (s["d"], s["t"])) if a_or_b == "A" else (lambda s: (s["dt"], s["type"]))
        full_keys = [keyf(s) for s in (full.get("signals") or [])]
        dt_to_i = {b["dt"]: i for i, b in enumerate(bars)}
        out = []
        for key in full_keys:
            sig_dt = key[0]
            i0 = dt_to_i.get(sig_dt)
            if i0 is None:
                out.append({"key": list(key), "lag": None, "why": "dt_not_in_bars"})
                continue
            lag = None
            for m in range(1, 21):
                j = i0 + 1 + m
                if j > len(bars):
                    break
                sub = bars[:j]
                st = (chanlun_bi.analyze(sub, [b["c"] for b in sub]) if a_or_b == "A"
                      else chanlun_signal.analyze(sub))
                if any(keyf(s) == key for s in (st.get("signals") or [])):
                    lag = m
                    break
            out.append({"key": list(key), "lag": lag,
                        "why": "visible" if lag is not None else "never_visible_20bars"})
        return out

    rep_a, rep_b = replay("A"), replay("B")
    def summarize(rep):
        n = len(rep)
        never = sum(1 for r in rep if r["lag"] is None)
        lags = [r["lag"] for r in rep if r["lag"] is not None]
        return {"n": n, "never_visible": never,
                "lag_min": min(lags) if lags else None,
                "lag_max": max(lags) if lags else None,
                "lag_med": sorted(lags)[len(lags) // 2] if lags else None}
    res["checks"]["F7_replay_online_visibility"] = {
        "expect": True,
        "actual": (summarize(rep_a)["never_visible"] == 0
                   and summarize(rep_b)["never_visible"] == 0),
        "A": summarize(rep_a), "B": summarize(rep_b),
        "A_detail": rep_a, "B_detail": rep_b,
        "note": "构造数据上的相对对照；A 口径前视的权威结论见 chanlun_conformance.py 阶段三（100只/20只实盘样本）",
    }

    # ---- F8：重放器的负向对照（防止 F7 变成恒真判据） ----
    # 首版注入器用 `len(bis) > 30` 判断「是否全窗」，但截断窗口的 bis 也 >30，
    # 幽灵被一起注入 → 假红灯。正解：幽灵只手工放进「外部传入的全窗结果」，
    # 重放阶段一律用原始函数（不含幽灵），并复用 F7 同一个 replay 函数。
    ghost_dt = bars[-1]["dt"]
    full_ghost = chanlun_bi.analyze(bars, [b["c"] for b in bars])
    full_ghost = dict(full_ghost)
    full_ghost["signals"] = list(full_ghost.get("signals") or []) + [
        {"d": ghost_dt, "p": bars[-1]["c"], "t": "__GHOST__", "sub": "__GHOST__"}]
    ghost_in_full = any(s["t"] == "__GHOST__" for s in full_ghost["signals"])
    rep_ghost = replay("A", full_st=full_ghost)
    ghost_rows = [r for r in rep_ghost if r["key"][1] == "__GHOST__"]
    ghost_never = bool(ghost_rows) and all(r["lag"] is None for r in ghost_rows)
    res["checks"]["F8_replay_detects_ghost"] = {
        "expect": True,
        "actual": ghost_in_full and ghost_never,
        "ghost_in_full": ghost_in_full,
        "ghost_rows": ghost_rows,
        "replay_A_with_ghost_never_visible": summarize(rep_ghost)["never_visible"],
        "verdict": ("REPLAYER_SOUND" if ghost_in_full and ghost_never
                    else "REPLAYER_BROKEN__F7_UNTRUSTWORTHY"),
    }

    # ---- 静态 AST：全仓 import 绑定归属 ----
    binds = []
    for root, dirs, files in os.walk(HERE):
        dirs[:] = [d for d in dirs if d not in (".git", "__pycache__", "archive")]
        for fn in files:
            if not fn.endswith(".py"):
                continue
            p = os.path.join(root, fn)
            try:
                with open(p, "r", encoding="utf-8", errors="replace") as f:
                    src = f.read()
                tree = ast.parse(src)
            except Exception:
                continue
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom) and node.module in ("chanlun_bi", "chanlun_signal"):
                    for a in node.names:
                        if a.name in ("analyze", "find_signals"):
                            binds.append({
                                "file": os.path.relpath(p, HERE).replace("\\", "/"),
                                "line": node.lineno,
                                "module": node.module,
                                "name": a.name,
                                "asname": a.asname,
                                "reads_signals": ('["signals"]' in src
                                                  or "['signals']" in src
                                                  or '.get("signals"' in src),
                            })
    res["static"]["bindings"] = sorted(binds, key=lambda x: (x["file"], x["line"]))
    res["static"]["a_caliber_bindings"] = [b for b in binds if b["module"] == "chanlun_bi"]
    res["static"]["b_caliber_bindings"] = [b for b in binds if b["module"] == "chanlun_signal"]

    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, indent=2, default=str)
    print("WROTE " + OUT)
    # 只打印布尔/字符串，数字一律落文件按字节复核
    for k, v in res["checks"].items():
        print("CHECK %s expect=%s actual=%s verdict=%s" %
              (k, v.get("expect"), v.get("actual"), v.get("verdict", "")))


if __name__ == "__main__":
    main()
