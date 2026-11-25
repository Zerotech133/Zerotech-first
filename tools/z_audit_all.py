# -*- coding: utf-8 -*-
"""一条命令跑完「对账 → 质量 → 整改」三段（2026-11-25）。

用法：
  python -X utf8 tools\\z_audit_all.py            # 三段全跑 + 汇总
  python -X utf8 tools\\z_audit_all.py --quiet    # 只打汇总

退出码：
  0 = 对账无不一致（投影没偏）
  1 = 对账出现不一致（投影与账本打架，属代码 bug，必须先修）
脏数据（空字段/无实质答复/重复建议/口径虚高）**不判失败**——它们是待整改项，
数量进汇总；整改稿单独生成。
"""
from __future__ import annotations

import argparse
import importlib
import sys
from pathlib import Path

TOOLS = Path(__file__).resolve().parent
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

REPO = TOOLS.parent


def hr(title):
    print('\n' + '=' * 78)
    print(title)
    print('=' * 78)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="对账 + 质量 + 整改 三段一次跑完")
    ap.add_argument("--quiet", action="store_true", help="只打汇总块")
    args = ap.parse_args(argv)

    C = importlib.import_module("z_audit_data_consistency")
    Q = importlib.import_module("z_audit_ledger_quality")
    R = importlib.import_module("z_reply_fix_draft")

    if args.quiet:
        import contextlib
        import io as _io
        sink = contextlib.redirect_stdout(_io.StringIO())
        with sink:
            bad = C.main()
            qs = Q.main()
            R.main()
    else:
        hr("1/3 对账：台面投影 vs 源账本")
        bad = C.main()
        hr("2/3 质量：账本自身脏不脏")
        qs = Q.main()
        hr("3/3 整改：把无实质答复变成可派发的催办稿")
        R.main()

    # ---------- 汇总 ----------
    aq = (qs or {}).get("answer_quality") or {}
    weak = (aq.get("乱码/解码失败", 0) + aq.get("过短", 0) + aq.get("模板套话", 0))
    dirty = ((qs or {}).get("done_desc_empty", 0) + (qs or {}).get("done_no_worktree", 0)
             + (qs or {}).get("done_owner_empty", 0) + (qs or {}).get("aborted_short", 0)
             + (qs or {}).get("aborted_same_day", 0) + weak)

    print('\n' + '-' * 78)
    print('总结')
    print('-' * 78)
    print('[1] 对账   不一致 %d 项  → %s' % (bad, 'PASS' if bad == 0 else 'FAIL（投影与账本打架）'))
    print('[2] 质量   脏点 %d 处（不阻断，属待整改）' % dirty)
    print('           任务 %s 条：desc 空 %d / 无 worktree %d / owner 空 %d；'
          'aborted 短 %d / 当天废 %d' % (
              (qs or {}).get('tasks_total', 0), (qs or {}).get('done_desc_empty', 0),
              (qs or {}).get('done_no_worktree', 0), (qs or {}).get('done_owner_empty', 0),
              (qs or {}).get('aborted_short', 0), (qs or {}).get('aborted_same_day', 0)))
    print('           答复 %d 条：有实质 %d / 无实质 %d（乱码%d+过短%d+套话%d）' % (
        (qs or {}).get('answers_total', 0), aq.get('有实质内容', 0), weak,
        aq.get('乱码/解码失败', 0), aq.get('过短', 0), aq.get('模板套话', 0)))
    print('           建议 %d 条 → 归并 %d 件（重复 %d 组）' % (
        (qs or {}).get('signals_raw', 0), (qs or {}).get('signals_merged', 0),
        (qs or {}).get('signal_dup_groups', 0)))
    print('           空转 %d 席 → 未接单 %d + 已完结 %d（虚报 %d 席）' % (
        (qs or {}).get('idle_old', 0), (qs or {}).get('idle_new', 0),
        (qs or {}).get('finished', 0),
        (qs or {}).get('idle_old', 0) - (qs or {}).get('idle_new', 0)))
    drafts = sorted((REPO / 'work' / 'p1' / 'reply_fix').glob('*.md')) if (
        REPO / 'work' / 'p1' / 'reply_fix').is_dir() else []
    print('[3] 整改   催办稿 %d 份%s' % (
        len(drafts), ('：' + drafts[-1].name) if drafts else '（无）'))
    print('-' * 78)
    print('总判定：%s（rc=%d）' % ('PASS' if bad == 0 else 'FAIL', 0 if bad == 0 else 1))
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
