# -*- coding: utf-8 -*-
"""ts_limit_step（涨停阶梯/连板晋级表）采集工位 —— tools/ 惯例：无状态、只管「怎么拿到」。

职责边界（老田裁定，硬）：本脚本只采集与落盘；「拿到了说明什么」（题材档位、
龙头漏斗）归 JEV 使用方（work/jev_chain_impl/jev_leader_funnel.py，只读不联网）。

## 数据源事实（2026-12-09 实测，P1 批件）

- 表结构：ts_code / name / trade_date / nums（nums=连板数）。
- **该表只收连板≥2 的晋级票，首板不在表内**——首板清单由漏斗用日线自算补齐。
- 日期过滤**有效**（ts_stk_mins 的坑 2 在此表不存在，实测 2026-12-08 → 13 行）。
- 存量同步正常（实测最新 20261208，与采集机日历同步）。
- 总量极小（全表 7,144 行 / 128 个交易日），逐日拉取单请求即可，无分页压力。

## 落盘

`<quant>/data/tushare/limit_step/d_YYYYMMDD.parquet`，与 daily/stk_mins 同目录
惯例（d_ 前缀按日分文件）。重复跑覆盖同日文件，幂等。

## 用法

    python ts_limit_step_fetch.py                # 近 10 个本地交易日
    python ts_limit_step_fetch.py --days 40
    python ts_limit_step_fetch.py --all          # 全量历史（按远端日期范围）
    python ts_limit_step_fetch.py --days 40 --dry

交易日历：直接用本地 daily 目录的 d_*.parquet 文件名（无需联网拿日历；
本地日线已同步到 2026-12-08，见 datamart）。本地没有的交易日不会去拉。

fail-visible：任一交易日请求失败 → 打印错误并 exit 1，绝不静默少日。
"""
from __future__ import annotations

import argparse
import os
import sys
import time

import pandas as pd

OUT_SUBDIR = os.path.join("data", "tushare", "limit_step")
COLS = ["ts_code", "name", "trade_date", "nums"]


def _local_trade_days(quant_root: str) -> list[str]:
    """本地日线文件名 = 交易日历（倒序，新→旧）。"""
    d = os.path.join(quant_root, "data", "tushare", "daily")
    if not os.path.isdir(d):
        raise RuntimeError("本地日线目录不存在: %s" % d)
    days = [fn[2:10] for fn in os.listdir(d)
            if fn.startswith("d_") and fn.endswith(".parquet")]
    return sorted(days, reverse=True)


def _fetch_page(c, offset: int, limit: int = 5000) -> tuple[list, int]:
    """分页拉原始行（远端按 trade_date 降序，最新在前）。"""
    j = c.table("ts_limit_step", limit=limit, offset=offset)
    cols = j.get("columns") or []
    if cols != COLS:
        # 列名/顺序漂移 = 上游变更，宁可停也不能错位落盘
        raise RuntimeError("ts_limit_step 列漂移: 期望 %s 实得 %s" % (COLS, cols))
    return j.get("rows") or [], int(j.get("total") or 0)


def _fetch_all_pages(c) -> pd.DataFrame:
    """全量分页拉取（2026-12-09 实测全表仅 7,144 行，2 页）。

    判例：不要用「本地日历逐日拉」做全量——本地日线日历从 1991 年起有
    8,568 个交易日，而远端该表只有 2026-06-03 起的数据，逐日拉会烧穿
    预算并落一堆垃圾空文件。全量 = 分页拉表再本地按日分组落盘。
    """
    rows, total = _fetch_page(c, 0)
    got = list(rows)
    while len(got) < total:
        more, total2 = _fetch_page(c, len(got))
        if not more:
            break                    # 远端不再给行：截断并如实报数
        got.extend(more)
        if total2 != total:
            total = total2           # 采集窗口内 total 可能增长，跟随即可
    if not got:
        raise RuntimeError("ts_limit_step 全量拉取 0 行")
    df = pd.DataFrame(got, columns=COLS)
    df["trade_date"] = df["trade_date"].astype(str).str[:8]
    df["nums"] = pd.to_numeric(df["nums"], errors="coerce")
    return df


def _fetch_day(c, day8: str) -> pd.DataFrame | None:
    """单日拉取（日期过滤实测有效，2026-12-09）。请求异常抛出（fail-visible）。"""
    j = c.table("ts_limit_step",
                start_date="%s-%s-%s" % (day8[:4], day8[4:6], day8[6:]),
                end_date="%s-%s-%s" % (day8[:4], day8[4:6], day8[6:]),
                limit=3000)
    cols = j.get("columns") or []
    if cols != COLS:
        raise RuntimeError("ts_limit_step 列漂移: 期望 %s 实得 %s" % (COLS, cols))
    rows = j.get("rows") or []
    total = j.get("total")
    if isinstance(total, int) and total > len(rows):
        # 理论上一日晋级票不会超过 3000；真发生说明过滤语义又变了（坑）
        raise RuntimeError("ts_limit_step %s total=%s > 拉取行数 %d，"
                           "分页语义与预期不符" % (day8, total, len(rows)))
    df = pd.DataFrame(rows, columns=cols)
    df["trade_date"] = df["trade_date"].astype(str).str[:8]
    df = df[df["trade_date"] == day8]        # 本地再筛一道，不信远端过滤
    return df


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--days", type=int, default=10, help="近 N 个本地交易日")
    ap.add_argument("--all", action="store_true", help="拉本地日历内全部交易日")
    ap.add_argument("--quant", default=os.environ.get(
        "QUANT_ROOT", r"C:\aios\quant_backtest"), help="quant 根目录")
    ap.add_argument("--dry", action="store_true", help="只打印将拉哪些日")
    args = ap.parse_args()

    days = _local_trade_days(args.quant)
    outdir = os.path.join(args.quant, OUT_SUBDIR)

    # 2026-12-12（t14）：--dry 原来是"解析了但从不判断"的假 dry-run —— 全文件 dry 只出现在
    # docstring 与 add_argument，main() 里没有一处读它，所以 --dry 会真拉真落盘
    # （"演练即写生产"）。真 dry 必须在**建目录 / 建客户端 / 发请求**之前返回：
    # 不 makedirs、不 import xtcloud_client、不构造 XtCloud、不写任何 parquet。
    if args.dry:
        if args.all:
            print("将拉取 全量: 分页拉整表（每页 5000 行），按远端 trade_date 分组落盘")
            print("  预计行数上限: 单日 ≤3000 行（_fetch_day limit）；实测全表 7,144 行 /"
                  " 128 个交易日（模块 docstring 事实）→ 预计 ≤128 个 d_YYYYMMDD.parquet")
            print("  目标目录: %s" % outdir)
        else:
            todo = list(reversed(days[:max(1, args.days)]))
            if not todo:
                print("ERROR: 本地日线日历为空（%s 下没有 d_*.parquet），无可拉取交易日"
                      % os.path.join(args.quant, "data", "tushare", "daily"))
                print("--dry：未建目录、未请求远端、未写任何文件。")
                return 1
            print("将拉取 %d 个交易日: %s .. %s" % (len(todo), todo[0], todo[-1]))
            print("  预计行数上限: %d 行（单日 _fetch_day limit=3000 × %d 日；"
                  "历史单日均值约 56 行 = 7,144 / 128）" % (3000 * len(todo), len(todo)))
            print("  目标目录: %s （将写 %d 个 d_YYYYMMDD.parquet）" % (outdir, len(todo)))
        print("--dry：未建目录、未请求远端、未写任何文件。")
        return 0

    os.makedirs(outdir, exist_ok=True)

    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from xtcloud_client import XtCloud      # noqa: E402  依赖仓库内路径
    c = XtCloud(timeout=15)
    budget = float(os.environ.get("JLS_STEP_BUDGET", "120"))
    t0 = time.time()

    if args.all:
        # 全量：分页拉整表，本地按 trade_date 分组落盘（见 _fetch_all_pages 判例）
        df = _fetch_all_pages(c)
        days_out = sorted(df["trade_date"].unique())
        for day8 in days_out:
            path = os.path.join(outdir, "d_%s.parquet" % day8)
            df[df["trade_date"] == day8].to_parquet(path, index=False)
        print("全量落盘 %d 个交易日 (%s .. %s)，共 %d 行，用时 %.1fs"
              % (len(days_out), days_out[0], days_out[-1], len(df),
                 time.time() - t0))
        return 0

    todo = list(reversed(days[:max(1, args.days)]))   # 旧→新，日志可读
    print("将拉取 %d 个交易日: %s .. %s" % (len(todo), todo[0], todo[-1]))
    ok = miss = 0
    for day8 in todo:
        if time.time() - t0 > budget:
            print("ERROR: 超预算 %.0fs，止于 %s（fail-visible，未完成 %d 日）"
                  % (budget, day8, len(todo) - todo.index(day8)))
            return 1
        try:
            df = _fetch_day(c, day8)
        except Exception as exc:            # noqa: BLE001
            print("ERROR: %s 拉取失败: %s" % (day8, exc))
            return 1                        # fail-visible：失败即停，不静默续跑
        path = os.path.join(outdir, "d_%s.parquet" % day8)
        df.to_parquet(path, index=False)
        if df.empty:
            miss += 1
            print("%s: 0 行（远端该日无晋级记录，落空文件占位）" % day8)
        else:
            ok += 1
            print("%s: %d 行 (最高 %d 板)" % (day8, len(df), int(df["nums"].max())))
    print("完成: %d 日有数据 / %d 日空，用时 %.1fs" % (ok, miss, time.time() - t0))
    return 0


if __name__ == "__main__":
    sys.exit(main())
