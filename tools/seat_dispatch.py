# -*- coding: utf-8 -*-
"""席位派单（2026-11-26）：封装 kanban 的两个已知坑。

坑 1：**两个 kanban 库**。gateway 用 `~/.hermes/kanban.db`，而 CLI 在不设
      HERMES_HOME 时写 `%LOCALAPPDATA%\\hermes\\kanban.db` —— 写进去的任务
      dispatcher 永远看不到，任务会永远停在 ready。
      本脚本强制 `HERMES_HOME=C:\\Users\\<u>\\.hermes`。

坑 2：**hermes CLI 的 stdout 是空的**（rc 可信、输出不可信）。
      所以创建/查询都不解析 CLI 输出，直接读 kanban.db。

用法：
  python -X utf8 tools\\seat_dispatch.py doctor
  python -X utf8 tools\\seat_dispatch.py list [--status ready]
  python -X utf8 tools\\seat_dispatch.py create --title "..." --assignee dev1 \\
         --body-file C:\\path\\body.md --workspace "dir:C:\\项目\\老田的AI助手" [--max-runtime 300]
  python -X utf8 tools\\seat_dispatch.py wait <task_id> [--timeout 600]
  python -X utf8 tools\\seat_dispatch.py show <task_id>

退出码：wait 在任务 done 时 0，失败/超时 1。
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import pathlib
import subprocess
import sys
import time
from pathlib import Path

HOME = Path(os.path.expanduser('~'))
HERMES_HOME = HOME / '.hermes'
DB = HERMES_HOME / 'kanban.db'
APP_DB = Path(os.environ.get('LOCALAPPDATA', '')) / 'hermes' / 'kanban.db'
CLI = Path(os.environ.get('LOCALAPPDATA', '')) / 'hermes' / 'bin' / 'hermes.exe'


def _env():
    e = dict(os.environ)
    e['HERMES_HOME'] = str(HERMES_HOME)      # 关键：不加这行 CLI 会写到另一个库
    e.pop('HERMES_APP_HOME', None)
    return e


def _db(path=None):
    p = Path(path or DB)
    if not p.is_file():
        raise SystemExit('kanban.db 不存在: %s' % p)
    con = sqlite3.connect('file:%s?mode=ro' % p.as_posix(), uri=True)
    con.row_factory = sqlite3.Row
    return con


def cmd_doctor(args):
    print('HERMES_HOME   =', HERMES_HOME, '(存在)' if HERMES_HOME.is_dir() else '(缺失)')
    print('gateway 用的库 =', DB, DB.stat().st_size if DB.is_file() else '缺失')
    print('CLI 默认的库   =', APP_DB, APP_DB.stat().st_size if APP_DB.is_file() else '缺失')
    print('hermes.exe    =', CLI, '(存在)' if CLI.is_file() else '(缺失)')
    for label, p in (('gateway 库', DB), ('CLI 库', APP_DB)):
        if not p.is_file():
            continue
        con = _db(p)
        st = dict(con.execute('SELECT status,COUNT(*) FROM tasks GROUP BY status').fetchall())
        print('  %-10s %s' % (label, st))
        con.close()
    # gateway 进程
    try:
        out = subprocess.run(['powershell', '-NoProfile', '-Command',
                              "(Get-CimInstance Win32_Process -Filter \"Name='python.exe'\" | "
                              "Where-Object { $_.CommandLine -like '*gateway run*' } | "
                              "Measure-Object).Count"],
                             capture_output=True, text=True, timeout=60).stdout.strip()
        print('  gateway 进程数 =', out or '?')
    except Exception:  # noqa: BLE001
        pass
    return 0


def cmd_list(args):
    con = _db()
    q = 'SELECT id,title,status,assignee,workspace_kind,created_at FROM tasks'
    params = ()
    if args.status:
        q += ' WHERE status=?'
        params = (args.status,)
    q += ' ORDER BY rowid DESC LIMIT ?'
    rows = list(con.execute(q, params + (args.limit,)))
    print('%-14s %-10s %-8s %-8s %s' % ('id', 'status', 'assignee', 'ws', 'title'))
    print('-' * 96)
    for r in rows:
        print('%-14s %-10s %-8s %-8s %s' % (r['id'], r['status'], r['assignee'] or '-',
                                            r['workspace_kind'] or '-', str(r['title'])[:44]))
    print('-' * 96)
    print('共 %d 条（库：%s）' % (len(rows), DB))
    con.close()
    return 0


# 派前自查脚本（skill: seat-attribution-and-handoff）
# 存在才跑：没有这个 skill 的机器上不该因为缺文件而挡住派单
BODY_CHECKER = (pathlib.Path.home() / "AppData" / "Roaming" / "dsh-desktop"
                / "harness" / "skills" / "seat-attribution-and-handoff"
                / "scripts" / "check_dispatch_body.py")


def cmd_create(args):
    if not CLI.is_file():
        print('找不到 hermes.exe: %s' % CLI)
        return 2
    # ── 派前自查（2026-11-27）──
    # body 在 running 后改不了，派下去再发现不合规只能杀 2 次 worker 重派。
    # 所以在 create 之前就挡。
    if (args.body_file and not getattr(args, "skip_body_check", False)
            and BODY_CHECKER.is_file()):
        ccmd = [sys.executable, "-X", "utf8", str(BODY_CHECKER), args.body_file]
        owner = getattr(args, "owner", "") or ""
        if owner and args.assignee:
            ccmd += ["--owner", owner, "--executor", args.assignee]
        cp = subprocess.run(ccmd, capture_output=True, text=True,
                            encoding="utf-8", errors="replace",
                            stdin=subprocess.DEVNULL, timeout=120)
        if cp.returncode != 0:
            print("✗ 派前自查未通过，拒绝创建（--skip-body-check 可绕过）：")
            for ln in (cp.stdout or "").splitlines():
                print("  " + ln)
            return 3
        print("✓ 派前自查通过")

    cmd = [str(CLI), 'kanban', 'create', args.title]
    if args.assignee:
        cmd += ['--assignee', args.assignee]
    if args.workspace:
        cmd += ['--workspace', args.workspace]
    if args.body_file:
        cmd += ['--body-file', args.body_file]
    if args.body:
        cmd += ['--body', args.body]
    if args.max_runtime:
        cmd += ['--max-runtime', str(args.max_runtime)]
    if args.idempotency_key:
        cmd += ['--idempotency-key', args.idempotency_key]
    # CLI 无输出，用库里的「最新一条」确认
    before = _max_rowid()
    p = subprocess.run(cmd, capture_output=True, env=_env(), timeout=120,
                       stdin=subprocess.DEVNULL)
    if p.returncode != 0:
        print('create 失败 rc=%d' % p.returncode)
        print((p.stdout or b'').decode('utf-8', 'replace')[:400])
        print((p.stderr or b'').decode('utf-8', 'replace')[:400])
        return p.returncode
    after = _max_rowid()
    if after > before:
        con = _db()
        r = con.execute('SELECT id,title,status,assignee FROM tasks WHERE rowid=?',
                        (after,)).fetchone()
        con.close()
        print('已创建: %s  status=%s  assignee=%s' % (r['id'], r['status'], r['assignee']))
        print('  title: %s' % r['title'])
        print('  库   : %s' % DB)
        print('  接下来 dispatcher 会在 60 秒内派发；用 wait 子命令跟踪。')
        return 0
    print('create rc=0 但库里没出现新任务（可能幂等命中）')
    return 0


def _max_rowid():
    con = _db()
    v = con.execute('SELECT COALESCE(MAX(rowid),0) FROM tasks').fetchone()[0]
    con.close()
    return v


def cmd_show(args):
    con = _db()
    r = con.execute('SELECT * FROM tasks WHERE id=?', (args.task_id,)).fetchone()
    if not r:
        print('任务不存在:', args.task_id)
        return 2
    for k in ('id', 'title', 'status', 'assignee', 'workspace_kind', 'workspace_path',
              'created_at', 'started_at', 'completed_at', 'consecutive_failures',
              'last_failure_error'):
        if k in r.keys():
            print('  %-22s %s' % (k, r[k]))
    run = con.execute('SELECT * FROM task_runs WHERE task_id=? ORDER BY rowid DESC LIMIT 1',
                      (args.task_id,)).fetchone()
    if run:
        print('\n  --- 最近一次 run ---')
        for k in ('id', 'profile', 'status', 'outcome', 'worker_pid', 'started_at', 'ended_at',
                  'summary', 'error'):
            if k in run.keys():
                v = run[k]
                print('  %-22s %s' % (k, str(v)[:300] if v is not None else 'None'))
        md = run['metadata'] if 'metadata' in run.keys() else None
        if md:
            try:
                print('  %-22s %s' % ('metadata', json.dumps(json.loads(md), ensure_ascii=False)[:600]))
            except Exception:  # noqa: BLE001
                print('  %-22s %s' % ('metadata', str(md)[:600]))
    con.close()
    return 0


def cmd_wait(args):
    deadline = time.time() + args.timeout
    last = None
    while time.time() < deadline:
        con = _db()
        r = con.execute('SELECT status,consecutive_failures FROM tasks WHERE id=?',
                        (args.task_id,)).fetchone()
        run = con.execute('SELECT status,outcome,summary FROM task_runs WHERE task_id=? '
                          'ORDER BY rowid DESC LIMIT 1', (args.task_id,)).fetchone()
        con.close()
        if not r:
            print('任务不存在:', args.task_id)
            return 2
        cur = (r['status'], run['outcome'] if run else None)
        if cur != last:
            print('[%s] status=%s outcome=%s'
                  % (time.strftime('%H:%M:%S'), cur[0], cur[1] or '-'))
            last = cur
        if r['status'] in ('done', 'archived'):
            if run and run['summary']:
                print('\nsummary: %s' % str(run['summary'])[:500])
            return 0
        if r['status'] in ('blocked',) or (r['consecutive_failures'] or 0) > 0:
            print('\n任务失败或被阻塞（consecutive_failures=%s）' % r['consecutive_failures'])
            return 1
        time.sleep(5)
    print('\n等待超时（%ds）' % args.timeout)
    return 1


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description='席位派单（自动设 HERMES_HOME，绕开双库陷阱）')
    sub = ap.add_subparsers(dest='cmd', required=True)

    sub.add_parser('doctor', help='检查环境（库位置/进程）')
    p = sub.add_parser('list', help='列任务')
    p.add_argument('--status', default='')
    p.add_argument('--limit', type=int, default=20)

    p = sub.add_parser('create', help='建任务')
    p.add_argument('--title', required=True)
    p.add_argument('--assignee', default='')
    p.add_argument('--workspace', default='')
    p.add_argument('--body-file', default='')
    p.add_argument('--body', default='')
    p.add_argument('--max-runtime', type=int, default=300)
    p.add_argument('--idempotency-key', default='')
    p.add_argument('--owner', default='',
                   help='职责方中文名（如 郑玄）；与 --assignee 不同时会要求 body 写交接说明')
    p.add_argument('--skip-body-check', action='store_true',
                   help='跳过派前自查（body 由模板生成且已人工确认时用）')

    p = sub.add_parser('show', help='看任务详情与最近一次 run')
    p.add_argument('task_id')

    p = sub.add_parser('wait', help='等任务结束')
    p.add_argument('task_id')
    p.add_argument('--timeout', type=int, default=600)

    args = ap.parse_args(argv)
    return {'doctor': cmd_doctor, 'list': cmd_list, 'create': cmd_create,
            'show': cmd_show, 'wait': cmd_wait}[args.cmd](args)


if __name__ == '__main__':
    raise SystemExit(main())
