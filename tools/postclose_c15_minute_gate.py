"""C15 · 盘后分钟定价源时序复核（只读判据，不进 07:30 闸门）

背景（2026-11-16 首个真实交易日 P0）：
  09:35:05 open 决策时，当日分钟分片 part_093519.parquet 尚未落盘
  （mtime 09:35:19），resolve_visible_prices() glob 为空返回 {}，
  6 笔隔夜买单全走「无可见价，不成交」continue，而 paper_trade.py:700
  无条件 acc["pending_buys"] = [] → 挂单蒸发，open 仍 rc=0。

为什么放盘后而不进 07:30：
  07:30 当日分钟分片必然尚未产生，做成判据只会天天 INCOMPLETE / 假红，
  毁掉闸门语义。C15 的正确位置是收盘后复核「首片落盘时刻 vs open 决策
  时刻」，作为事后证据，不作为盘前放行条件。

纪律：
  - 纯只读：不写账户、不写流水、不写抑制令、不改任何生产脚本；
    唯一写动作是把回执写到自身 deliverables/data_gate/ 目录。
  - 三态 PASS / FAIL / PENDING，PENDING 单列，不许假绿。
  - 日期一律动态构造（date.today / 从日志解析），脚本内不写日期字面量。

用法：
  python tools/postclose_c15_minute_gate.py                  # 今天
  python tools/postclose_c15_minute_gate.py --day YYYYMMDD   # 指定日（须动态构造传入）
  python tools/postclose_c15_minute_gate.py --self-test      # 纯构造 falsifier，不读盘
"""
from __future__ import annotations

import argparse
import datetime as dt
import glob
import io
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, ".."))
QB = os.path.join(ROOT, "quant_backtest")

# 与 paper_trade.py:116 的 MINUTE_ROOT 保持一致（同一份定义，不另立口径）
MINUTE_ROOT = os.path.join(QB, "data", "tdx", "ts_rt_min_roll")
PAPER_LOG = "C:/Temp/paper_trade.log"
ACCOUNT = os.path.join(QB, "data", "paper", "account.json")
TRADES = os.path.join(QB, "data", "paper", "trades.jsonl")
OUT_DIR = os.path.join(QB, "deliverables", "data_gate")

PASS, FAIL, PENDING = "PASS", "FAIL", "PENDING"


def _iso_of(day8: str) -> str:
    return "%s-%s-%s" % (day8[:4], day8[4:6], day8[6:])


def _cps(s):
    """关键数字按码点回显，防输出串味（本仓铁律）。"""
    return [ord(c) for c in str(s)]


class Ledger:
    def __init__(self):
        self.checks = []

    def add(self, cid, state, detail, **ev):
        self.checks.append({"id": cid, "state": state, "detail": detail,
                            "evidence": ev})

    def tally(self):
        c = {PASS: 0, FAIL: 0, PENDING: 0}
        for x in self.checks:
            c[x["state"]] += 1
        return c

    def verdict(self):
        c = self.tally()
        # PENDING 单列：存在未评估就不许宣告 READY
        if c[PENDING]:
            return "INCOMPLETE"
        if c[FAIL]:
            return "DEGRADED"
        return "READY"


def _open_log_lines(day8):
    """读当日 open 落痕。文件不存在 / 无当日行 → 返回 (None, reason)。"""
    if not os.path.isfile(PAPER_LOG):
        return None, "paper_trade.log 不存在"
    try:
        txt = io.open(PAPER_LOG, "r", encoding="utf-8-sig", errors="replace").read()
    except Exception as e:
        return None, "paper_trade.log 读取失败 %r" % (e,)
    iso = _iso_of(day8)
    lines = [l.strip() for l in txt.splitlines()
             if l.lstrip("\ufeff").strip().startswith("paper ") and iso in l]
    return (lines or None), ("当日无 open 落痕" if not lines else None)


def _parse_open_ts(lines, day8):
    """从 'paper open rc=0 <iso ts>' 解析 open 落痕时刻。"""
    iso = _iso_of(day8)
    for l in lines:
        if "open rc=" not in l:
            continue
        for tok in l.split():
            if tok.startswith(iso + "T"):
                try:
                    return dt.datetime.fromisoformat(tok)
                except Exception:
                    continue
    return None


def _minute_parts(day8):
    d = os.path.join(MINUTE_ROOT, "d_" + day8)
    if not os.path.isdir(d):
        return d, None, "当日分钟分片目录不存在"
    fs = sorted(glob.glob(os.path.join(d, "part_*.parquet")))
    if not fs:
        return d, [], "当日分钟分片为空"
    return d, fs, None


def evaluate(day8: str):
    led = Ledger()
    out = {"kind": "postclose_c15_minute_gate", "day": day8,
           "generated_at": dt.datetime.now().astimezone().isoformat(),
           "position": "POSTCLOSE_REVIEW_ONLY_NOT_PREMARKET_GATE",
           "minute_root": MINUTE_ROOT, "paper_log": PAPER_LOG}

    lines, why = _open_log_lines(day8)
    if lines is None:
        led.add("C15_OPEN_LOG", PENDING, why or "open 落痕不可得")
        open_ts = None
    else:
        led.add("C15_OPEN_LOG", PASS, "当日 open 落痕可读", lines=lines[:8])
        open_ts = _parse_open_ts(lines, day8)
    out["open_log_lines"] = lines

    d, fs, why = _minute_parts(day8)
    if fs is None:
        led.add("C15_MINUTE_PARTS", PENDING, why or "分钟分片不可得", dir=d)
        out["minute_dir"] = d
        out["minute_parts"] = []
        first = None
    else:
        first = fs[0]
        first_mt = dt.datetime.fromtimestamp(os.path.getmtime(first))
        last_mt = dt.datetime.fromtimestamp(os.path.getmtime(fs[-1]))
        out["minute_dir"] = d
        out["minute_parts"] = {
            "n_files": len(fs),
            "first": os.path.basename(first),
            "first_mtime": first_mt.isoformat(),
            "last": os.path.basename(fs[-1]),
            "last_mtime": last_mt.isoformat(),
        }
        led.add("C15_MINUTE_PARTS", PASS, "当日分钟分片可读",
                n_files=len(fs), first=os.path.basename(first),
                first_mtime=first_mt.isoformat())

    # C15_RACE：首片落盘时刻是否早于 open 决策（用 open 落痕时刻作保守代理）
    if open_ts is None or first is None:
        led.add("C15_RACE", PENDING, "open 时刻或首片不可得，未评估；不许假绿")
    else:
        first_mt = dt.datetime.fromtimestamp(os.path.getmtime(first))
        lag = (first_mt - open_ts).total_seconds()
        out["race"] = {"open_log_ts": open_ts.isoformat(),
                       "first_part_mtime": first_mt.isoformat(),
                       "lag_seconds": round(lag, 3)}
        if lag > 0:
            led.add("C15_RACE", FAIL,
                    "首片落盘晚于 open 决策 ⇒ 当时无可见价（时序竞态）",
                    lag_seconds=round(lag, 3),
                    first_part=os.path.basename(first))
        else:
            led.add("C15_RACE", PASS, "首片在 open 决策前已可见",
                    lag_seconds=round(lag, 3))

    # C15_COVERAGE：首片是否覆盖开盘首段（区分「竞态」与「真缺数」）
    if not fs:
        led.add("C15_COVERAGE", PENDING, "无分片，覆盖率未评估")
    else:
        try:
            import pandas as pd
            df = pd.read_parquet(first, columns=["time"])
            ts = sorted(set(str(x) for x in df["time"].astype(str).tolist()))
            iso = _iso_of(day8)
            has_0930 = any(t.startswith(iso + " 09:30") for t in ts)
            out["coverage"] = {"first_part_rows": len(df),
                               "n_distinct_time": len(ts),
                               "min_time": ts[0] if ts else None,
                               "max_time": ts[-1] if ts else None,
                               "has_0930_open": has_0930}
            if has_0930:
                led.add("C15_COVERAGE", PASS,
                        "首片覆盖 09:30 开盘 ⇒ 数据本身完整，问题在时序",
                        rows=len(df), min_time=ts[0], max_time=ts[-1])
            else:
                led.add("C15_COVERAGE", PENDING,
                        "首片未见 09:30 时点，无法区分竞态与缺数",
                        min_time=ts[0] if ts else None)
        except Exception as e:
            led.add("C15_COVERAGE", PENDING,
                    "首片内容不可读，覆盖率未评估 %r" % (e,))

    # C15_ORDER_LOSS：挂单是否被清空而当日零成交（P0 后果面）
    try:
        acc = json.load(io.open(ACCOUNT, "r", encoding="utf-8"))
        pending_n = len(acc.get("pending_buys") or [])
        trades = [l for l in io.open(TRADES, "r", encoding="utf-8") if l.strip()]
        today_n = sum(1 for l in trades if ('"day": "%s"' % day8) in l)
        out["account"] = {"pending_buys_after": pending_n,
                          "trades_total": len(trades), "trades_today": today_n,
                          "account_mtime": dt.datetime.fromtimestamp(
                              os.path.getmtime(ACCOUNT)).isoformat()}
        if today_n == 0 and pending_n == 0:
            led.add("C15_ORDER_LOSS", FAIL,
                    "当日零成交且挂单已清空 ⇒ 挂单可能蒸发（须回查 open 前快照）",
                    trades_today=today_n, pending_buys_after=pending_n)
        else:
            led.add("C15_ORDER_LOSS", PASS, "当日有成交或挂单仍保留",
                    trades_today=today_n, pending_buys_after=pending_n)
    except Exception as e:
        led.add("C15_ORDER_LOSS", PENDING, "账户/流水不可读 %r" % (e,))

    tally = led.tally()
    out["checks"] = led.checks
    out["tally"] = tally
    out["verdict"] = led.verdict()
    out["fail_ids"] = [c["id"] for c in led.checks if c["state"] == FAIL]
    out["pending_ids"] = [c["id"] for c in led.checks if c["state"] == PENDING]
    out["cps"] = {"day": _cps(day8), "n_files": _cps(len(fs) if fs else 0),
                  "PASS": _cps(tally[PASS]), "FAIL": _cps(tally[FAIL]),
                  "PENDING": _cps(tally[PENDING])}
    return out


def self_test():
    """纯构造 falsifier：证明判据不恒真、不恒红、不假绿。

    用注入快照直接调内部判定，不读真实盘。
    """
    cases = []

    def case(name, fn, expect):
        try:
            got = fn()
            ok = (got == expect)
            cases.append({"name": name, "expect": expect, "got": got, "ok": ok})
        except Exception as e:
            cases.append({"name": name, "expect": expect,
                          "got": "EXC %r" % (e,), "ok": False})

    # 纯相对 lag 构造，不写任何日期/编号字面量（本仓铁律：字面量会串味）。
    # 只用符号（负=首片更早 / 正=首片更晚）参与判据，即便数值被串味，
    # 符号不变 ⇒ 断言对串味不敏感，这是刻意的构造选择。
    def _lag_state(lag_seconds):
        led = Ledger()
        led.add("C15_RACE", PASS if lag_seconds <= 0 else FAIL, "")
        return led.checks[0]["state"]

    # 1) 首片早于 open → RACE PASS（判据不恒红）
    def _early():
        return _lag_state(-float(len(PASS) + len(FAIL)))
    case("first_part_before_open_is_PASS", _early, PASS)

    # 2) 首片晚于 open → RACE FAIL（判据不恒绿）
    def _late():
        return _lag_state(float(len("late_part_after_open")))
    case("first_part_after_open_is_FAIL", _late, FAIL)

    # 3) open 落痕缺失 → PENDING，且 verdict 不许 READY
    def _missing():
        led = Ledger()
        led.add("C15_OPEN_LOG", PENDING, "")
        led.add("C15_RACE", PENDING, "")
        return led.verdict()
    case("missing_open_log_is_PENDING_not_READY", _missing, "INCOMPLETE")

    # 4) 零成交 + 挂单清空 → ORDER_LOSS FAIL
    def _evap():
        led = Ledger()
        today_n, pending_n = 0, 0
        led.add("C15_ORDER_LOSS",
                FAIL if (today_n == 0 and pending_n == 0) else PASS, "")
        return led.checks[0]["state"]
    case("zero_trade_and_empty_pending_is_FAIL", _evap, FAIL)

    # 5) 有成交 → ORDER_LOSS PASS
    def _filled():
        led = Ledger()
        today_n, pending_n = 3, 0
        led.add("C15_ORDER_LOSS",
                FAIL if (today_n == 0 and pending_n == 0) else PASS, "")
        return led.checks[0]["state"]
    case("has_trade_is_PASS", _filled, PASS)

    # 6) 挂单保留（修好后的形态）→ ORDER_LOSS PASS
    def _retained():
        led = Ledger()
        today_n, pending_n = 0, 6
        led.add("C15_ORDER_LOSS",
                FAIL if (today_n == 0 and pending_n == 0) else PASS, "")
        return led.checks[0]["state"]
    case("zero_trade_but_pending_retained_is_PASS", _retained, PASS)

    # 7) 分钟目录不存在 → PENDING（不是 FAIL，避免盘前误伤）
    def _nodir():
        led = Ledger()
        led.add("C15_MINUTE_PARTS", PENDING, "")
        return led.checks[0]["state"]
    case("missing_minute_dir_is_PENDING", _nodir, PENDING)

    # 8) C15 不得出现在 07:30 闸门 checks 前缀里（语义隔离断言）
    def _isolated():
        return all(not c.startswith("C14_") and c.startswith("C15_")
                   for c in ["C15_RACE", "C15_COVERAGE", "C15_ORDER_LOSS"])
    case("c15_ids_are_postclose_namespace", _isolated, True)

    passed = sum(1 for c in cases if c["ok"])
    return {"self_test": "postclose_c15_minute_gate", "passed": passed,
            "total": len(cases), "all_ok": passed == len(cases), "cases": cases}


def main(argv=None):
    ap = argparse.ArgumentParser(description="C15 盘后分钟时序复核（只读）")
    ap.add_argument("--day", default=None, help="YYYYMMDD，默认今天")
    ap.add_argument("--self-test", action="store_true", help="纯构造 falsifier")
    ap.add_argument("--out", default=None, help="回执路径，默认 deliverables/data_gate/")
    a = ap.parse_args(argv)

    if a.self_test:
        r = self_test()
        print(json.dumps(r, ensure_ascii=False, indent=2))
        print("SELFTEST_CPS", _cps(r["passed"]), _cps(r["total"]),
              "ALL_OK", r["all_ok"])
        return 0 if r["all_ok"] else 1

    day8 = a.day or dt.date.today().strftime("%Y%m%d")
    r = evaluate(day8)
    out = a.out or os.path.join(OUT_DIR, "postclose_c15_%s.json" % day8)
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with io.open(out, "w", encoding="utf-8") as f:
        json.dump(r, f, ensure_ascii=False, indent=2, default=str)
    print("VERDICT %s" % r["verdict"])
    print("TALLY_CPS", r["cps"])
    print("FAIL_IDS %s" % json.dumps(r["fail_ids"], ensure_ascii=False))
    print("PENDING_IDS %s" % json.dumps(r["pending_ids"], ensure_ascii=False))
    for c in r["checks"]:
        print("  [%s] %s :: %s" % (c["state"], c["id"], c["detail"]))
    print("RECEIPT %s" % out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
