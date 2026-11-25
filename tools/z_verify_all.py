# -*- coding: utf-8 -*-
"""所有护栏矩阵合成一条命令（2026-11-25）。

跑法：
  python -X utf8 tools\\z_verify_all.py           # 三条矩阵全跑 + 汇总
  python -X utf8 tools\\z_verify_all.py --quiet   # 只打汇总
  python -X utf8 tools\\z_verify_all.py --json

退出码：0 = 全部矩阵通过；1 = 有矩阵不通过（某道卡漏了）。
与 z_audit_all.py 的分工：
  z_audit_all   管「数据对不对」（投影/账本/质量/整改）
  z_verify_all  管「护栏还在不在」（派单/代批/结案的拒绝能力）
"""
from __future__ import annotations

import argparse
import contextlib
import importlib
import io
import json
import re
import sys
from pathlib import Path

TOOLS = Path(__file__).resolve().parent
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

# (显示名, 模块名, 是否需要 8099 台面)
MATRICES = [
    ("派单闭环", "verify_dispatch", True),
    ("代批护栏", "z_verify_proxy", False),
    ("结案/答复", "z_verify_close", False),
]


def _parse_counts(out: str):
    """从矩阵输出里取 (情形数, 通过数)。两种格式：
       「共 7 种情形，7 通过」/「19/19 通过」
    """
    m = re.search(r"共\s*(\d+)\s*种情形[，,]\s*(\d+)\s*通过", out)
    if m:
        return int(m.group(1)), int(m.group(2))
    m = re.search(r"(\d+)\s*/\s*(\d+)\s*通过", out)
    if m:
        return int(m.group(2)), int(m.group(1))
    return None, None


def _console_alive() -> bool:
    import urllib.request
    try:
        urllib.request.urlopen("http://127.0.0.1:8099/api/health", timeout=3).read()
        return True
    except Exception:  # noqa: BLE001
        return False


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="所有护栏矩阵一次跑完")
    ap.add_argument("--quiet", action="store_true")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    alive = _console_alive()
    results = []
    for label, modname, needs_console in MATRICES:
        if needs_console and not alive:
            results.append({"matrix": label, "total": None, "passed": None, "rc": 3,
                            "note": "需 8099 台面，但没探到服务", "out": ""})
            continue
        try:
            mod = importlib.import_module(modname)
        except Exception as exc:  # noqa: BLE001
            results.append({"matrix": label, "total": None, "passed": None, "rc": 3,
                            "note": "导入失败：%s" % str(exc)[:80], "out": ""})
            continue
        buf = io.StringIO()
        try:
            with contextlib.redirect_stdout(buf):
                rc = mod.main([])
        except SystemExit as exc:       # 子脚本可能用 SystemExit 返回
            rc = int(exc.code or 0)
        except Exception as exc:        # noqa: BLE001
            rc = 3
            buf.write("异常：%s: %s" % (type(exc).__name__, str(exc)[:120]))
        out = buf.getvalue()
        total, passed = _parse_counts(out)
        results.append({"matrix": label, "total": total, "passed": passed,
                        "rc": int(rc or 0), "note": "", "out": out})
        if not args.quiet and not args.json:
            print(out.rstrip())
            print()

    bad = [r for r in results if r["rc"] != 0]
    if args.json:
        print(json.dumps({"results": [{k: v for k, v in r.items() if k != "out"}
                                     for r in results],
                          "failed": len(bad)}, ensure_ascii=False, indent=1))
        return 0 if not bad else 1

    print('=' * 74)
    print('护栏矩阵汇总%s' % ('' if alive else '　（8099 未探到，依赖台面的矩阵被跳过）'))
    print('=' * 74)
    print('%-14s %-8s %-8s %-6s %s' % ('矩阵', '情形', '通过', 'rc', '判定'))
    print('-' * 74)
    tot = pas = 0
    for r in results:
        t = r["total"] if r["total"] is not None else "-"
        pss = r["passed"] if r["passed"] is not None else "-"
        if isinstance(t, int):
            tot += t
        if isinstance(pss, int):
            pas += pss
        print('%-14s %-8s %-8s %-6s %s%s' % (
            r["matrix"], t, pss, r["rc"],
            'PASS' if r["rc"] == 0 else '**FAIL**',
            ('　' + r["note"]) if r["note"] else ''))
    print('-' * 74)
    print('合计 %d 情形，%d 通过　→　%s' % (tot, pas, '全部护栏在位' if not bad else '有护栏失守'))
    return 0 if not bad else 1


if __name__ == "__main__":
    raise SystemExit(main())
