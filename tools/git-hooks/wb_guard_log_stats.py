#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""wb-guard 留痕日志的只读统计：按顶层目录前缀聚合，决定先给哪些前缀上 scoped enforce。

输入：$GIT_COMMON/wb-main-wt-commits.log（wb-guard 每次提交前写一行）
  行格式（2026-11-30 起）：
    时间 \t branch=<b> \t files=<N> \t scope=<audit|allowed|blocked|mixed|exempt> \t [EXEMPT:<原因> ]<采样文件 空格分隔>
  兼容旧行（无 scope 字段）：时间 \t branch= \t files= \t <采样>

口径（必须说清，否则数字会被误读）：
  · 日志只记 **最多 4 个** 采样文件名，不是整次提交的文件全集 ⇒
    「提交次数」= 采样里出现过该前缀的提交行数（真实提交数的下界）；
    「文件数」= 该前缀下出现过的**不同**采样文件名个数（同样只是下界）。
  · 时间取该前缀最近一次出现的行时间。

用法：
  python tools/git-hooks/wb_guard_log_stats.py                 # top 10
  python tools/git-hooks/wb_guard_log_stats.py --top 30 --json
  python tools/git-hooks/wb_guard_log_stats.py --since 2026-11-23
只读：不写任何文件、不改任何标记。
"""
import argparse
import io
import json
import os
import subprocess
import sys
from collections import defaultdict


def common_dir():
    out = subprocess.run(['git', 'rev-parse', '--git-common-dir'],
                         capture_output=True, text=True).stdout.strip()
    top = subprocess.run(['git', 'rev-parse', '--show-toplevel'],
                         capture_output=True, text=True).stdout.strip()
    if not out:
        return None
    if not os.path.isabs(out):
        out = os.path.join(top, out)
    return os.path.abspath(out)


def parse_line(line):
    """→ (时间, branch, files, scope, 文件名列表)。解析不出时间就返回 None。"""
    parts = line.rstrip('\n').split('\t')
    if not parts or len(parts) < 2:
        return None
    stamp = parts[0].strip()
    if len(stamp) < 10 or stamp[4] != '-':
        return None
    branch = files = scope = ''
    sample_parts = []
    for p in parts[1:]:
        if p.startswith('branch='):
            branch = p[len('branch='):]
        elif p.startswith('files='):
            files = p[len('files='):]
        elif p.startswith('scope='):
            scope = p[len('scope='):]
        else:
            sample_parts.append(p)
    sample = ' '.join(sample_parts)
    # 采样里的文件名：含 / 或以常见后缀结尾；剔掉 EXEMPT:xxx 之类标记
    names = []
    for tok in sample.replace('EXEMPT:', ' ').split():
        if tok.startswith(('WB_ALLOW', 'EXEMPT', '#')):
            continue
        if '/' in tok or '.' in tok:
            names.append(tok.strip('"'))
    return stamp, branch, files, scope, names


def top_prefix(name):
    """顶层目录前缀：tools/x.py → tools/；README.md → （根）。"""
    n = name.replace('\\', '/').lstrip('./')
    if '/' in n:
        return n.split('/', 1)[0] + '/'
    return '（根目录文件）'


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--log', default='')
    ap.add_argument('--top', type=int, default=10)
    ap.add_argument('--since', default='', help='YYYY-MM-DD，只统计该日起')
    ap.add_argument('--json', action='store_true')
    a = ap.parse_args()

    log = a.log or os.path.join(common_dir() or '.', 'wb-main-wt-commits.log')
    if not os.path.exists(log):
        print('找不到留痕日志：%s' % log)
        return 2

    commits = defaultdict(int)
    files = defaultdict(set)
    last = {}
    total_lines = 0
    total_named = 0
    for line in io.open(log, 'r', encoding='utf-8', errors='replace'):
        total_lines += 1
        rec = parse_line(line)
        if not rec:
            continue
        stamp, _branch, _files, _scope, names = rec
        if a.since and stamp[:10] < a.since:
            continue
        total_named += 1
        seen = set()
        for nm in names:
            p = top_prefix(nm)
            files[p].add(nm)
            seen.add(p)
        for p in seen:
            commits[p] += 1
            if p not in last or stamp > last[p]:
                last[p] = stamp

    rows = [{'prefix': p, 'commits': commits[p], 'files': len(files[p]), 'last': last.get(p, '')}
            for p in commits]
    rows.sort(key=lambda r: (-r['commits'], -r['files'], r['prefix']))

    if a.json:
        print(json.dumps({'log': log, 'lines': total_lines, 'parsed': total_named,
                          'rows': rows[:a.top]}, ensure_ascii=False, indent=1))
        return 0

    print('日志：%s' % log)
    print('总行数 %d，可解析 %d（每条只记最多 4 个采样文件名，故下列均为下界）'
          % (total_lines, total_named))
    print('')
    print('%-24s %8s %8s  %s' % ('顶级前缀', '提交次数', '文件数', '最近一次'))
    print('-' * 70)
    for r in rows[:a.top]:
        print('%-24s %8d %8d  %s' % (r['prefix'], r['commits'], r['files'], r['last']))
    return 0


if __name__ == '__main__':
    try:
        sys.stdout.reconfigure(encoding='utf-8')
    except Exception:
        pass
    sys.exit(main())
