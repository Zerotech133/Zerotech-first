# -*- coding: utf-8 -*-
"""tushare 全量同步完整性核验（anns_d 死循环修复后首次全量跑批用）。

核验项：
  1. anns_d 日文件数 vs trade_cal 开放交易日数（本次修复的重点）
  2. 全表文件数快照（对照 2026-09-27 基线，异常缺失即报）
  3. anns_d 抽检 5 个文件：可读、行数>0、字段完整
  4. 幂等：可重复执行，只读不写

用法：
  python verify_tushare_sync.py          # anns_d 未跑完时会给 WARNING 不 FAIL
"""
import glob
import os
import random
import sys

import pandas as pd
import pyarrow.parquet as pq

HERE = os.path.dirname(os.path.abspath(__file__))
# 2026-11-19 T50：原来这里硬编码 HERE/data/tushare —— 该目录从来不存在（数据根在
# quant_backtest/data），于是 trade_open_days() 永远返回 None、检查 1 永远「缺失，跳过」，
# 检查 2/3 也全部对着空目录报 MISSING/无文件。改用仓内既有的单一数据指针 kg_paths
# （与 tushare_sync.py 同一入口），不另造路径解析。
if HERE not in sys.path:
    sys.path.insert(0, HERE)
# 2026-11-20 T93: quant_backtest 副本从 zerobound-kg/factor_proto 找 kg_paths
_KG_FP = os.path.join(os.path.dirname(HERE), 'zerobound-kg')
if os.path.isdir(_KG_FP) and _KG_FP not in sys.path:
    sys.path.insert(0, _KG_FP)
import kg_paths  # noqa: E402  单一数据根指针（env > config/data_root.json）
OUT = os.path.join(kg_paths.get_data_root(), "tushare")

# 同步基线（下限判据：实际文件数必须 >= 基线，少了就说明有文件丢了）
#
# 2026-11-19 T51：原基线定于 2026-09-27，早已被实际水位甩开（stk_mins 11,570 vs 实际
# 34,298），而断言是「不少于基线」→ 恒 PASS，等于第五种静默失效。本次按实测抬到有约束力
# 的水位，且**不直接等于当前值**（否则掉一个文件就红，变成噪声源）。
#
# 波动怎么定的（2026-11-19 实测，非拍脑袋）：
#   * 逐码表（bak_basic / cb_daily）：1 个文件 = 1 个标的，文件数就是宇宙规模；
#     正常波动只来自退市/到期，故给 1% 容忍（向下取整）。
#   * 码×月分片表（etf_mins / idx_mins / stk_mins / sw_mins）：1 个文件 = 1 个(代码,月)
#     切片；按文件名实测「一个月的切片量」，容忍 = min(一个月切片量, 当前值 5%)，
#     即「允许少一个月，但不允许少得比 5% 更多」。
#
# ┌──────────┬────────┬────────────────────────────┬────────┬────────┐
# │ 表       │ 当前值 │ 结构（实测）               │ 容忍   │ 新基线 │
# ├──────────┼────────┼────────────────────────────┼────────┼────────┤
# │ bak_basic│  5,569 │ 逐码 5,569 码              │ 1%  =55│  5,514 │
# │ cb_daily │  1,171 │ 逐码 1,171 码              │ 1%  =11│  1,160 │
# │ etf_mins │    780 │ 20 码 × 39 月（月增 20）   │min(20,39)=20│  760 │
# │ idx_mins │  2,030 │ 10 码 × 203 月（月增 10）  │min(10,101)=10│2,020│
# │ stk_mins │ 34,298 │ 5,063 码 × 15 月（滚动窗口）│min(5036,1715)=1715│32,584│
# │ sw_mins  │  2,201 │ 31 码 × 71 月（月增 31）   │min(31,110)=31│2,170│
# └──────────┴────────┴────────────────────────────┴────────┴────────┘
#
# 已知边界（写清，别当万能）：
#   1) 文件数下限只能发现「文件少了」，发现不了「停止新增」——同步只是不再长，计数仍 PASS。
#      停滞由检查 1（anns_d 覆盖率）+ data_health 新鲜度负责。
#   2) stk_mins 是**滚动窗口**（实测跨度恰好 202509..202611 = 15 个月，而 idx_mins 累计到
#      201001、sw_mins 累计到 202101），文件数 ≈ 码数 × 保留月数；**若改保留窗口策略**
#      （如 15→12 个月），文件数会真实下降，届时必须同步下调本基线，否则会误红。
#      更稳的替代约束是按「码数覆盖率」判（5,063 码），留作后续工单。
# 2026-11-20 T59：口径从「文件总数」改为「**非空片数**」（num_rows > 0）。
#   文件数只数非空片；空壳由 quarantine_empty_parquet.py 隔离，不代表缺失。
#   T58 把 77,378 个空壳移进 _quarantine_empty/ 之后，按总数算会把「清理正确」误判成「文件丢了」：
#   idx_mins 2,030→1,677、cb_daily 1,171→1,110。改为只数非空片后，口径与「有效数据」对齐。
#   容忍度算法不变（仍是 T51 的：逐码表 1%；码×月表 min(一个月切片量, 当前值 5%)），
#   只是「当前值」换成非空片数，故 idx_mins / cb_daily / stk_mins / sw_mins 四条基线随之下调。
#   ┌──────────┬──────────────┬────────────┬────────┬────────┐
#   │ 表       │ 非空片(实测) │ 结构容忍   │ 原基线 │ 新基线 │
#   ├──────────┼──────────────┼────────────┼────────┼────────┤
#   │ bak_basic│   5,569      │ 1%=55      │  5,514 │  5,514 │（未变）
#   │ cb_daily │   1,110      │ 1%=11      │  1,160 │  1,099 │
#   │ etf_mins │     780      │ min(20,39) │    760 │    760 │（未变）
#   │ idx_mins │   1,677      │ min(10,83) │  2,020 │  1,667 │
#   │ stk_mins │  34,182      │ 5%=1,709   │ 32,584 │ 32,473 │
#   │ sw_mins  │   2,157      │ min(31,107)│  2,170 │  2,126 │
#   └──────────┴──────────────┴────────────┴────────┴────────┘
BASELINE = {
    "bak_basic": 5514, "cb_daily": 1099, "etf_mins": 760,
    "idx_mins": 1667, "stk_mins": 32473, "sw_mins": 2126,
}


def trade_open_days():
    """开放交易日（与 tushare_sync.py anns_d 窗口一致：20190101 起）。"""
    ps = sorted(glob.glob(os.path.join(OUT, "trade_cal", "part_*.parquet")))
    if not ps:
        return None
    cal = pd.concat([pd.read_parquet(p) for p in ps])
    days = sorted(cal[cal["is_open"] == 1]["cal_date"].astype(str).tolist())
    today = pd.Timestamp.now().strftime("%Y%m%d")
    return [d for d in days if d >= "20190101" and d <= today]


def test_anns_coverage():
    print("=== 1. anns_d 覆盖率 vs 交易日历 ===")
    days = trade_open_days()
    if days is None:
        print("  trade_cal 缺失，跳过")
        return None
    have = set(os.path.basename(p)[2:-8]
               for p in glob.glob(os.path.join(OUT, "anns_d", "d_*.parquet")))
    missing = [d for d in days if d not in have]
    extra = sorted(have - set(days))
    print("  开放交易日: %d, 已落盘: %d, 缺失: %d, 多余: %d"
          % (len(days), len(have), len(missing), len(extra)))
    if missing:
        print("  缺失样例: %s ... %s" % (missing[:3], missing[-3:]))
    ok = (len(missing) == 0 and not extra)
    print("  结果: %s" % ("PASS" if ok else
                          "WARN(未跑完)" if len(have) < len(days) else "FAIL"))
    return ok if len(have) >= len(days) else None


def nonempty_count(tbl):
    """数「有效片」：num_rows > 0 的 parquet 个数；返回 (有效片数, 读不到 footer 的文件数)。

    为什么不数文件总数（2026-11-20 T59）：空壳片（num_rows==0）已由
    factor_proto/tools/quarantine_empty_parquet.py 移入 _quarantine_empty/<日期>/，
    它们的消失是**清理动作**，不是数据缺失；按总数算会把清理误判成退化。
    读不到 footer 的文件**不当作空壳**（计为有效）但要报出来，绝不静默吞掉。
    """
    valid = 0
    unreadable = 0
    for p in glob.glob(os.path.join(OUT, tbl, "*.parquet")):
        try:
            rows = pq.ParquetFile(p).metadata.num_rows
        except Exception:
            unreadable += 1
            valid += 1
            continue
        if rows > 0:
            valid += 1
    return valid, unreadable


def test_baseline_counts():
    print("\n=== 2. 基线表非空片数（空壳已隔离，不计入）===")
    ok = True
    for tbl, expect in BASELINE.items():
        n, unreadable = nonempty_count(tbl)
        # 逐码表允许增量（新增标的），不少于基线即正常
        good = n >= expect
        extra = ("  [warn] %d 个文件读不到 footer（按有效计）" % unreadable) if unreadable else ""
        print("  %-12s 非空 %6d (基线 %d) %s%s"
              % (tbl, n, expect, "OK" if good else "MISSING", extra))
        ok = ok and good
    print("  结果: %s" % ("PASS" if ok else "FAIL"))
    return ok


def test_anns_sample():
    print("\n=== 3. anns_d 抽检（5 文件）===")
    ps = glob.glob(os.path.join(OUT, "anns_d", "d_*.parquet"))
    if not ps:
        print("  无文件可抽检")
        return False
    random.seed(1)
    ok = True
    for p in random.sample(ps, min(5, len(ps))):
        try:
            df = pd.read_parquet(p)
            if len(df) == 0:
                print("  EMPTY: %s" % os.path.basename(p))
                ok = False
            elif "ann_date" not in df.columns:
                print("  NO ann_date col: %s cols=%s"
                      % (os.path.basename(p), list(df.columns)[:6]))
                ok = False
            else:
                print("  %-22s %6d rows" % (os.path.basename(p), len(df)))
        except Exception as e:
            print("  UNREADABLE: %s (%s)" % (os.path.basename(p), str(e)[:60]))
            ok = False
    print("  结果: %s" % ("PASS" if ok else "FAIL"))
    return ok


def main():
    results = [
        ("anns_d 覆盖率", test_anns_coverage()),
        ("基线表文件数", test_baseline_counts()),
        ("anns_d 抽检", test_anns_sample()),
    ]
    print("\n" + "=" * 50)
    passed = sum(1 for _, r in results if r is True)
    warned = sum(1 for _, r in results if r is None)
    for name, r in results:
        tag = "PASS" if r is True else "WARN" if r is None else "FAIL"
        print("  [%s] %s" % (tag, name))
    print("  %d/%d PASS, %d WARN" % (passed, len(results), warned))
    return 0 if warned == 0 and passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
