# -*- coding: utf-8 -*-
"""反向验证：故意破坏每道卡，确认对应矩阵会红（2026-11-25）。

矩阵最大的风险是「永远绿」——断言写松了，改坏也发现不了。
本脚本对三条矩阵各做一次「破坏 → 必须红 → 恢复 → 必须绿」：

  代批护栏  ← 把 PROXY_MARK 改成永不匹配的字符串
  派单闭环  ← 把 grade_approvals.grade 改成「谁都批得了」
  结案/答复 ← 把账本 fixture 里唯一那张 open 卡改成 answered

跑法：
  python -X utf8 tools\\z_verify_negative.py          # rc=0 表示三条都能抓到失守
  python -X utf8 tools\\z_verify_negative.py --json
"""
from __future__ import annotations

import argparse
import contextlib
import importlib
import io
import json
import sys
from pathlib import Path

TOOLS = Path(__file__).resolve().parent
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))


def _run_quiet(mod, argv=None):
    """调用矩阵 main，吞掉它的输出，返回 (rc, 输出文本)。"""
    buf = io.StringIO()
    try:
        with contextlib.redirect_stdout(buf):
            rc = mod.main(argv or [])
    except SystemExit as exc:
        rc = int(exc.code or 0)
    except Exception as exc:  # noqa: BLE001
        rc = 99
        buf.write("异常：%s: %s" % (type(exc).__name__, str(exc)[:120]))
    return int(rc or 0), buf.getvalue()


def _fails(out):
    return [l.strip() for l in out.splitlines() if 'FAIL' in l]


RESULTS = []


def record(name, rc_ok, rc_bad, rc_restored, out_bad):
    ok = (rc_ok == 0) and (rc_bad != 0) and (rc_restored == 0)
    RESULTS.append({"matrix": name, "ok_rc": rc_ok, "broken_rc": rc_bad,
                    "restored_rc": rc_restored,
                    "fail_lines": _fails(out_bad)[:3], "pass": ok})


# ---------------- ① 代批护栏 ----------------
def check_proxy():
    V = importlib.import_module('z_verify_proxy')
    D = importlib.import_module('dispatch_task')
    rc_ok, _ = _run_quiet(V)
    orig = D.PROXY_MARK
    try:
        D.PROXY_MARK = '永远不会出现在任何单里的标记'
        rc_bad, out_bad = _run_quiet(V)
    finally:
        D.PROXY_MARK = orig
    rc_res, _ = _run_quiet(V)
    record('代批护栏', rc_ok, rc_bad, rc_res, out_bad)


# ---------------- ② 派单闭环 ----------------
def check_dispatch():
    V = importlib.import_module('verify_dispatch')
    G = importlib.import_module('grade_approvals')
    rc_ok, _ = _run_quiet(V)
    orig = G.grade

    def loose_grade(*a, **kw):
        # 破坏：谁都批得了 → 越权断言（V2）与分级断言（V1）应同时失守
        return 'L1', 'ANYONE', ['被反向验证破坏：任何人都能批']
    try:
        G.grade = loose_grade
        rc_bad, out_bad = _run_quiet(V)
    finally:
        G.grade = orig
    rc_res, _ = _run_quiet(V)
    record('派单闭环', rc_ok, rc_bad, rc_res, out_bad)


# ---------------- ③ 结案/答复 ----------------
def check_close():
    V = importlib.import_module('z_verify_close')
    rc_ok, _ = _run_quiet(V)
    orig = V.make_ledger

    def broken_ledger():
        # 破坏：把唯一那张 open 卡也标成 answered → R4「open 卡拒绝」变成可结案
        p = orig()
        rows = []
        for line in p.read_text(encoding='utf-8').splitlines():
            if not line.strip():
                continue
            ev = json.loads(line)
            rows.append(ev)
            if ev.get('event') == 'created' and ev.get('card_id') == 'C-OPEN':
                rows.append({"event": "answered", "card_id": "C-OPEN",
                             "at": "2026-11-25T09:30:00+08:00", "by": "DEV1",
                             "note": "伪造答复（反向验证用）", "verdict": "respond"})
        p.write_text('\n'.join(json.dumps(r, ensure_ascii=False) for r in rows) + '\n',
                     encoding='utf-8')
        return p
    try:
        V.make_ledger = broken_ledger
        rc_bad, out_bad = _run_quiet(V)
    finally:
        V.make_ledger = orig
    rc_res, _ = _run_quiet(V)
    record('结案/答复', rc_ok, rc_bad, rc_res, out_bad)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="反向验证：破坏→必须红→恢复→必须绿")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    RESULTS.clear()
    for fn in (check_proxy, check_dispatch, check_close):
        try:
            fn()
        except Exception as exc:  # noqa: BLE001
            RESULTS.append({"matrix": fn.__name__, "ok_rc": None, "broken_rc": None,
                            "restored_rc": None,
                            "fail_lines": ["异常：%s: %s" % (type(exc).__name__, str(exc)[:100])],
                            "pass": False})

    # 收尾自证（2026-11-25）：破坏验证跑完后，正常态矩阵必须仍然全绿。
    # 这是「互不干扰」的机检——只靠 finally 复原不足以证明没有残留副作用。
    try:
        ZA = importlib.import_module('z_verify_all')
        rc_after, out_after = _run_quiet(ZA, ['--quiet'])
        tail = [l for l in out_after.splitlines() if '合计' in l]
        RESULTS.append({"matrix": '收尾·正常态仍全绿', "ok_rc": '-', "broken_rc": '-',
                        "restored_rc": rc_after,
                        "fail_lines": tail[:1] or ['（未解析到合计行）'],
                        "pass": rc_after == 0})
    except Exception as exc:  # noqa: BLE001
        RESULTS.append({"matrix": '收尾·正常态仍全绿', "ok_rc": '-', "broken_rc": '-',
                        "restored_rc": None,
                        "fail_lines": ['异常：%s: %s' % (type(exc).__name__, str(exc)[:100])],
                        "pass": False})

    bad = [r for r in RESULTS if not r["pass"]]
    if args.json:
        print(json.dumps({"results": RESULTS, "failed": len(bad)}, ensure_ascii=False, indent=1))
        return 0 if not bad else 1

    print('%-12s %-8s %-8s %-8s %s' % ('矩阵', '正常', '破坏后', '恢复后', '判定'))
    print('-' * 88)
    for r in RESULTS:
        closing = r["matrix"].startswith('收尾')
        if closing:
            mark = 'PASS（破坏后无残留）' if r["pass"] else '**FAIL（有残留副作用）**'
        else:
            mark = 'PASS（能抓到失守）' if r["pass"] else '**FAIL（抓不到/自己不稳）**'
        print('%-12s %-8s %-8s %-8s %s' % (
            r["matrix"], r["ok_rc"], r["broken_rc"], r["restored_rc"], mark))
        for line in r["fail_lines"]:
            print('       ↳ %s' % line[:100])
    print('-' * 88)
    n_neg = sum(1 for r in RESULTS if not r["matrix"].startswith('收尾'))
    print('共 %d 条矩阵各证一次会红；收尾自证：%s' % (
        n_neg, '破坏后正常态仍全绿（无残留）' if not bad else '**有残留，需排查**'))
    return 0 if not bad else 1


if __name__ == "__main__":
    raise SystemExit(main())
