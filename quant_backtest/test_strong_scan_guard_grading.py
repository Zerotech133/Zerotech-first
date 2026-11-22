# -*- coding: utf-8 -*-
"""用例：板块锚 2026-10-22 + 个股锚 2026-11-20 时，守卫降级放行、仍能出名单。

对应 2026-11-22 用户批准的分级改造：
  · block_stale（板块陈旧）→ 降级放行，stale_reason 落产出
  · stock_stale（个股落后）→ 仍拦截

运行：
  python -X utf8 test_strong_scan_guard_grading.py
  # 或 pytest
"""
import sys
from pathlib import Path

QB = Path(r"C:\项目\老田的AI助手\quant_backtest")
if str(QB) not in sys.path:
    sys.path.insert(0, str(QB))

BLOCK_STALE_DATE = "2026-10-22"   # 板块锚（上游残缺，真实值）
STOCK_FRESH_DATE = "2026-11-20"   # 个股锚（真实值）


# ────────────────────────────────────────────────────────────
# 替身：把 linkage / chanlun_data 换成可控的假模块
# ────────────────────────────────────────────────────────────
def _install_fakes(blk_date, stock_date, cn_count=6000):
    """往 sys.modules 里塞假 linkage / chanlun_data，返回恢复函数。"""
    import types

    saved = {}
    for name in ("linkage", "chanlun_data"):
        saved[name] = sys.modules.get(name)

    fake_linkage = types.ModuleType("linkage")

    def block_bars(code, period, limit=3):
        if blk_date is None:
            return []
        return [{"dt": blk_date + " 00:00:00", "close": 100.0}]

    fake_linkage.block_bars = block_bars
    fake_linkage.sector_defs = lambda: {}

    fake_cd = types.ModuleType("chanlun_data")

    def load_kline(code, period, limit=3):
        if stock_date is None:
            return {"ok": False, "error": "no data"}
        return {
            "ok": True,
            "source": "zhice_db",
            "bars": [{"dt": stock_date + " 00:00:00", "close": 10.0}],
        }

    fake_cd.load_kline = load_kline
    fake_cd._db_query = lambda sql, params=None: [[cn_count]]

    sys.modules["linkage"] = fake_linkage
    sys.modules["chanlun_data"] = fake_cd

    def restore():
        for name, mod in saved.items():
            if mod is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = mod

    return restore


def _load_scan():
    """加载 strong_scan 模块（避开 argparse 的 __main__ 副作用）。"""
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "_strong_scan_under_test", str(QB / "strong_scan.py")
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def main():
    failures = []

    def check(name, cond, detail=""):
        status = "PASS" if cond else "FAIL"
        print("  [%s] %-46s %s" % (status, name, detail))
        if not cond:
            failures.append(name)

    print("=== 用例 1：板块 10-22 + 个股 11-20（用户要证的场景）===")
    restore = _install_fakes(BLOCK_STALE_DATE, STOCK_FRESH_DATE)
    try:
        m = _load_scan()
        ok, msg, basis, sev = m.freshness_guard()
        print("     返回: ok=%r severity=%r basis=%r" % (ok, sev, basis))
        print("     msg=%s" % msg)
        check("severity 判为 block_stale（板块陈旧）", sev == "block_stale", sev)
        check("ok=False（守卫确实发现了差异）", ok is False, ok)
        check("basis 取板块锚 2026-10-22", basis == BLOCK_STALE_DATE, basis)
        check("msg 里标明「板块陈旧，降级放行」", "板块陈旧，降级放行" in msg)
        check("msg 里同时带出两侧日期",
              STOCK_FRESH_DATE in msg and BLOCK_STALE_DATE in msg)
    finally:
        restore()

    print()
    print("=== 用例 2：反向——个股 10-22 + 板块 11-20（个股 T-1，必须拦截）===")
    restore = _install_fakes("2026-11-20", "2026-10-22")
    try:
        m = _load_scan()
        ok, msg, basis, sev = m.freshness_guard()
        print("     返回: ok=%r severity=%r" % (ok, sev))
        check("severity 判为 stock_stale（个股落后）", sev == "stock_stale", sev)
        check("ok=False（仍拦截）", ok is False, ok)
        check("msg 里标明「个股 T-1，拦截」", "个股 T-1，拦截" in msg)
    finally:
        restore()

    print()
    print("=== 用例 3：两侧同日且全量达标 → ok ===")
    restore = _install_fakes(STOCK_FRESH_DATE, STOCK_FRESH_DATE, cn_count=6000)
    try:
        m = _load_scan()
        ok, msg, basis, sev = m.freshness_guard()
        check("severity == 'ok'", sev == "ok", sev)
        check("ok is True", ok is True, ok)
    finally:
        restore()

    print()
    print("=== 用例 4：两侧同日但 CN 全量不足 → stock_stale（仍拦截）===")
    restore = _install_fakes(STOCK_FRESH_DATE, STOCK_FRESH_DATE, cn_count=100)
    try:
        m = _load_scan()
        ok, msg, basis, sev = m.freshness_guard()
        check("severity == 'stock_stale'", sev == "stock_stale", sev)
        check("ok is False", ok is False, ok)
        check("msg 提到计数不足", "计数" in msg)
    finally:
        restore()

    print()
    print("=== 用例 5：板块锚完全无 K 线 → block_stale（降级）===")
    restore = _install_fakes(None, STOCK_FRESH_DATE)
    try:
        m = _load_scan()
        ok, msg, basis, sev = m.freshness_guard()
        check("severity == 'block_stale'", sev == "block_stale", sev)
        check("basis is None", basis is None, basis)
    finally:
        restore()

    print()
    print("=" * 60)
    if failures:
        print("FAILED %d 项: %s" % (len(failures), failures))
        return 1
    print("ALL PASS（5 组 / 16 条断言）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
