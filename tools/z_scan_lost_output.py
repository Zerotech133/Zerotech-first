# -*- coding: utf-8 -*-
"""计划任务脚本「静默丢输出」写法普查（2026-11-25）。

为什么要有这个：2026-11-25 发现两个计划任务的日志静默停摆 10–11 天，
任务却天天 rc=0。根因不是脚本逻辑，而是**日志写法**在无控制台环境下失效。
同一类写法若在别的脚本里出现，就是下一颗同样的雷。

三种写法（经对照实验区分，不是理论推测）：
  D1  $x = & <exe> ...          → 赋值到变量再 $x | Out-File
      **真风险**：无控制台时输出全丢（实测 OUT_COUNT=0），日志不写
  D2  $x = & <exe> ...          → 赋值后用于逻辑判断或写日志
      有风险：同 D1 的输出路径，但要看具体用法
  D3  & <exe> ... | Out-File    → 直接管道
      **实测不是风险**：流式写入正常（探针 200 B）

用法：
  python -X utf8 tools\\z_scan_lost_output.py                  # 全量普查
  python -X utf8 tools\\z_scan_lost_output.py --roots C:\\aios\\ops
  python -X utf8 tools\\z_scan_lost_output.py --json

退出码：0 = 没有「危险 × 日志停摆」的实际故障；1 = 有。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

DEFAULT_ROOTS = [r'C:\aios\ops', r'C:\aios\tools']
STALE_DAYS = 1.5          # 日志停摆超过这个天数才算「实际故障」

LOG_ASSIGN = re.compile(r"\$log\w*\s*=\s*'([^']+)'")
CALL_ASSIGN = re.compile(r'^\s*\$(\w+)\s*=\s*&\s*(.+)$')
PIPE_LINE = re.compile(r'^\s*&\s*\S+.*\|\s*(Out-File|Add-Content|Tee-Object)')


def scheduled_tasks() -> dict:
    """{ps1 路径小写: [任务名, ...]} —— 用于区分「计划任务」与「手动工具」。"""
    ps = ("$out = @(); Get-ScheduledTask | ForEach-Object { "
          "$n = $_.TaskName; $_.Actions | ForEach-Object { "
          "if ($_.Arguments) { $out += ($n + '|' + $_.Arguments) } } }; "
          "$out -join \"`n\"")
    try:
        p = subprocess.run(['powershell.exe', '-NoProfile', '-Command', ps],
                           capture_output=True, timeout=120,
                           stdin=subprocess.DEVNULL)
        text = p.stdout.decode('utf-8', 'replace')
    except (OSError, subprocess.SubprocessError):
        return {}
    m = {}
    for line in text.splitlines():
        if '|' not in line:
            continue
        name, args = line.split('|', 1)
        for hit in re.findall(r'([A-Za-z]:\\[^"]+?\.ps1)', args):
            m.setdefault(hit.lower(), []).append(name.strip())
    return m


def scan(p: Path):
    try:
        text = p.read_text(encoding='utf-8-sig', errors='replace')
    except OSError:
        return None
    lines = text.splitlines()
    logs, assigns, dangers = [], [], []
    for line in lines:
        m = LOG_ASSIGN.search(line)
        if m:
            logs.append(m.group(1))
    for i, line in enumerate(lines, 1):
        m = CALL_ASSIGN.match(line)
        if not m:
            if PIPE_LINE.match(line):
                dangers.append({'line': i, 'kind': 'D3', 'var': '', 'why': '直接管道'})
            continue
        var, rhs = m.group(1), m.group(2)
        if not re.search(r'\.exe|python|powershell', rhs, re.I):
            continue
        rest = lines[i:]
        if any(re.search(r'\$%s\s*\|\s*(Out-File|Add-Content|Tee-Object)' % var, l) for l in rest):
            dangers.append({'line': i, 'kind': 'D1', 'var': var,
                            'why': '$%s 赋值后管道进 Out-File' % var})
        elif any(re.search(r'\$%s\b' % var, l) for l in rest):
            dangers.append({'line': i, 'kind': 'D2', 'var': var,
                            'why': '$%s 赋值后用于逻辑/日志' % var})
    return {'file': str(p), 'logs': logs, 'dangers': dangers}


def log_ages(paths):
    out = []
    for lp in paths:
        try:
            st = os.stat(lp)
            out.append({'path': lp, 'days': round((time.time() - st.st_mtime) / 86400.0, 1),
                        'size': st.st_size})
        except OSError:
            out.append({'path': lp, 'days': None, 'size': 0})
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="丢输出写法普查（D1 真风险 / D3 非风险）")
    ap.add_argument("--roots", nargs='*', default=DEFAULT_ROOTS)
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    files = []
    for r in args.roots:
        p = Path(r)
        if p.is_dir():
            files.extend(sorted(p.rglob('*.ps1')))
    tasks = scheduled_tasks()

    rows = []
    for f in files:
        info = scan(f)
        if not info or not info['dangers']:
            continue
        info['tasks'] = tasks.get(str(f).lower(), [])
        info['logs_age'] = log_ages(info['logs'])
        kinds = sorted({d['kind'] for d in info['dangers']})
        # 实际故障 = D1（真风险）+ 日志停摆超阈值；D3 实测非风险不算
        stale = [x for x in info['logs_age'] if x['days'] is not None and x['days'] > STALE_DAYS]
        info['real_fault'] = ('D1' in kinds) and bool(stale)
        info['kinds'] = kinds
        rows.append(info)

    fault = [r for r in rows if r['real_fault']]
    if args.json:
        print(json.dumps({'scanned': len(files), 'risky': len(rows),
                          'real_faults': len(fault),
                          'rows': [{k: r[k] for k in ('file', 'kinds', 'tasks', 'logs_age',
                                                      'real_fault')} for r in rows]},
                         ensure_ascii=False, indent=1))
        return 0 if not fault else 1

    print('扫描 %d 个 ps1（%s）' % (len(files), ' / '.join(args.roots)))
    by_kind = {}
    for r in rows:
        for k in r['kinds']:
            by_kind[k] = by_kind.get(k, 0) + 1
    print('风险写法分布：' + '  '.join('%s=%d' % (k, v) for k, v in sorted(by_kind.items())))
    print('\n%-42s %-6s %-10s %-8s %s' % ('脚本', '写法', '计划任务', '日志停摆', '判定'))
    print('-' * 104)
    for r in rows:
        st = ','.join('%s%.1fd' % (os.path.basename(x['path'])[:18], x['days'])
                      for x in r['logs_age'] if x['days'] is not None) or '-'
        print('%-42s %-6s %-10s %-8s %s' % (
            Path(r['file']).name, ','.join(r['kinds']),
            ('是' if r['tasks'] else '否(手动)'), st,
            '**实际故障**' if r['real_fault'] else ('理论风险(D3实测非风险)' if r['kinds'] == ['D3'] else '风险未触发')))
    print('-' * 104)
    print('实际故障 %d 个（判据：D1 真风险 + 日志停摆 > %.1f 天）' % (len(fault), STALE_DAYS))
    return 0 if not fault else 1


if __name__ == '__main__':
    raise SystemExit(main())
