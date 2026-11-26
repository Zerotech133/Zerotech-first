# -*- coding: utf-8 -*-
"""从 2 号机同步 kb.db 到本机（只读拉取，不写 2 号机）

用法：
  python -X utf8 tools/kb_api/pull_kb.py            # 增量判断后拉取
  python -X utf8 tools/kb_api/pull_kb.py --force    # 强制重拉

判据：比较远端 mtime/size 与本地，不同才拉。拉完校验 SQLite 完整性。
"""
from __future__ import annotations

import argparse
import os
import sqlite3
import sys
import time
from pathlib import Path

HOST = os.environ.get('KB_SSH_HOST', '10.8.0.2')
USER = os.environ.get('KB_SSH_USER', 'admin')
PWD = os.environ.get('KB_SSH_PWD', '123456')
REMOTE = os.environ.get('KB_REMOTE_DB', r'D:\zeroq\data\kb\kb.db')
LOCAL = Path(os.environ.get('KB_DB', r'C:\项目\老田的AI助手\data\kb\kb.db'))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument('--force', action='store_true', help='跳过 mtime 比较，强制重拉')
    ap.add_argument('--no-verify', action='store_true', help='跳过 SQLite 完整性校验')
    args = ap.parse_args()

    try:
        import paramiko
    except ImportError:
        print('✗ 需要 paramiko: pip install paramiko')
        return 2

    LOCAL.parent.mkdir(parents=True, exist_ok=True)

    cli = paramiko.SSHClient()
    cli.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    try:
        cli.connect(HOST, port=22, username=USER, password=PWD, timeout=20,
                    allow_agent=False, look_for_keys=False)
    except Exception as e:  # noqa: BLE001
        print('✗ SSH 连接失败 %s@%s: %s' % (USER, HOST, e))
        return 3

    sftp = cli.open_sftp()
    try:
        st = sftp.stat(REMOTE)
        r_size, r_mtime = st.st_size, int(st.st_mtime)
        print('远端: %s  %.1f MB  mtime=%s' % (
            REMOTE, r_size / 1e6, time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(r_mtime))))

        if LOCAL.exists() and not args.force:
            l_size = LOCAL.stat().st_size
            l_mtime = int(LOCAL.stat().st_mtime)
            # 注：本地 mtime 是拉取时刻，不比它；只比大小。大小相同视为一致。
            if l_size == r_size:
                print('本地已一致（%.1f MB），跳过。--force 可强制重拉' % (l_size / 1e6))
                return 0
            print('本地 %.1f MB != 远端 %.1f MB，重新拉取' % (l_size / 1e6, r_size / 1e6))

        tmp = LOCAL.with_suffix('.db.part')
        if tmp.exists():
            tmp.unlink()
        print('拉取中…')
        t0 = time.time()
        sftp.get(REMOTE, str(tmp))
        el = time.time() - t0
        print('  完成 %.1f MB / %.0fs (%.1f MB/s)' % (
            tmp.stat().st_size / 1e6, el, tmp.stat().st_size / 1e6 / max(el, 1)))
        os.replace(tmp, LOCAL)
        print('已就位: %s' % LOCAL)
    finally:
        sftp.close()
        cli.close()

    if not args.no_verify:
        print('校验 SQLite…')
        try:
            c = sqlite3.connect('file:%s?mode=ro' % LOCAL.as_posix(), uri=True)
            n1 = c.execute('select count(*) from kb_concept').fetchone()[0]
            n2 = c.execute('select count(*) from kb_statement').fetchone()[0]
            c.close()
            print('  OK  概念 %d / 陈述 %d' % (n1, n2))
            if n1 == 0:
                print('  ✗ 概念数为 0，数据可能损坏')
                return 4
        except Exception as e:  # noqa: BLE001
            print('  ✗ 校验失败: %s' % e)
            return 5
    return 0


if __name__ == '__main__':
    sys.exit(main())
