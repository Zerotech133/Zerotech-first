#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""机会性备份同步：LAN 直连时才把本地备份推到 5 号机（10.8.0.5 / 192.168.5.220）。

设计理由
--------
5 号机是**临时接交换机**的（用户 2026-11-25 明确：平时不接，需要时才接）。
两条链路差 500 倍：
  · 走 WireGuard 隧道 1 Mbps  → 14 GB 要 1.4 天
  · 走交换机   485 Mbps       → 14 GB 要 4 分钟
所以本脚本的核心是**先判断走哪条路**，隧道时立即退出，绝不尝试传输。

用法
----
    python ops/sync_backup_to_m5.py              # 同步（LAN 不通就秒退）
    python ops/sync_backup_to_m5.py --dry-run    # 只报告要传什么，不传
    python ops/sync_backup_to_m5.py --prune 7    # 同步后远端只保留最近 7 份
    python ops/sync_backup_to_m5.py --force      # 跳过 LAN 检测（隧道下也试，极慢，仅调试）

凭据
----
从 %USERPROFILE%\\.m5_sync.json 读，格式：
    {"host": "192.168.5.220", "user": "admin-1", "password": "***",
     "remote_root": "/backup/datahub", "lan_max_ms": 10}
文件不存在时脚本只做检测、不传输，并打印模板。

退出码
------
    0 = 已同步或无需同步
    1 = LAN 不通（秒退，这是正常的）
    2 = 配置缺失或连接失败
    3 = 传输中有文件失败
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
LOCAL_BACKUPS = REPO / 'backups'
CONF = Path(os.environ.get('USERPROFILE', '.')) / '.m5_sync.json'
LOG = Path(os.environ.get('TEMP', '.')) / 'm5_sync.log'

# 本地备份目录名：2026-11-25_0745
DATE_DIR = re.compile(r'^\d{4}-\d{2}-\d{2}_\d{4}$')

CONF_TEMPLATE = {
    "host": "192.168.5.220",
    "user": "admin-1",
    "password": "REPLACE_ME",
    "remote_root": "/backup/datahub",
    "lan_max_ms": 10,
}


def log(msg: str, to_file: bool = True) -> None:
    line = '[%s] %s' % (datetime.now().strftime('%Y-%m-%d %H:%M:%S'), msg)
    print(line)
    if to_file:
        try:
            with LOG.open('a', encoding='utf-8') as f:
                f.write(line + '\n')
        except OSError:
            pass


def load_conf() -> dict | None:
    if not CONF.exists():
        log('配置文件不存在: %s' % CONF)
        log('模板（填好后保存为该路径）:')
        print(json.dumps(CONF_TEMPLATE, ensure_ascii=False, indent=2))
        return None
    try:
        c = json.loads(CONF.read_text(encoding='utf-8'))
    except Exception as e:  # noqa: BLE001
        log('配置读取失败: %s' % e)
        return None
    if c.get('password') in (None, '', 'REPLACE_ME'):
        log('配置里的 password 还是占位符，不传输。文件: %s' % CONF)
        return None
    return c


def ping_avg_ms(host: str, count: int = 4) -> float | None:
    """返回平均 RTT（毫秒）；完全不通返回 None。"""
    try:
        r = subprocess.run(
            ['ping', '-n', str(count), '-w', '2000', host],
            capture_output=True, text=True, encoding='gbk', errors='replace',
            stdin=subprocess.DEVNULL, timeout=30)
    except subprocess.TimeoutExpired:
        return None
    # 中英文 Windows 都要能解析
    m = re.findall(r'(?:time|时间)[=<]\s*(\d+)\s*ms', r.stdout or '', re.I)
    if not m:
        return None
    vals = [int(x) for x in m]
    return sum(vals) / len(vals) if vals else None


def check_lan(c: dict) -> tuple[bool, str]:
    """真 LAN 的判据是**延迟**，不是「通不通」。

    隧道下 ping 也能通（84-136 ms），所以只看连通性会误判。
    """
    host = c['host']
    avg = ping_avg_ms(host)
    if avg is None:
        return False, 'ping 不通（未接交换机，或 5 号机不在线）'
    limit = float(c.get('lan_max_ms', 10))
    if avg <= limit:
        return True, 'LAN 直连，平均 %.2f ms（阈值 %g ms）' % (avg, limit)
    return False, '走隧道，平均 %.0f ms > %g ms —— 1 Mbps，跳过' % (avg, limit)


def local_dirs() -> list[Path]:
    if not LOCAL_BACKUPS.is_dir():
        return []
    return sorted([p for p in LOCAL_BACKUPS.iterdir()
                   if p.is_dir() and DATE_DIR.match(p.name)], key=lambda p: p.name, reverse=True)


def dir_size(p: Path) -> tuple[int, int]:
    n = t = 0
    for f in p.rglob('*'):
        try:
            if f.is_file():
                n += 1
                t += f.stat().st_size
        except OSError:
            pass
    return n, t


def local_manifest(d: Path) -> dict[str, int]:
    """相对路径 -> 字节数。"""
    out: dict[str, int] = {}
    for f in d.rglob('*'):
        try:
            if f.is_file():
                out[f.relative_to(d).as_posix()] = f.stat().st_size
        except OSError:
            pass
    return out


def remote_manifest(sftp, rdir: str) -> dict[str, int] | None:
    """递归列出远端子树的 相对路径 -> 字节数；目录不存在返回 None。"""
    import stat as _stat
    acc: dict[str, int] = {}

    def walk(path: str, prefix: str) -> bool:
        try:
            entries = sftp.listdir_attr(path)
        except IOError:
            return False
        for e in entries:
            rp = prefix + e.filename
            if _stat.S_ISDIR(e.st_mode):
                if not walk(path + '/' + e.filename, rp + '/'):
                    return False
            else:
                acc[rp] = e.st_size
        return True

    return acc if walk(rdir, '') else None


def remote_is_complete(sftp, rdir: str, local_dir: Path) -> tuple[bool, str]:
    """远端目录是否与本地逐个文件一致。

    只比目录名会踩坑：半途中断的传输会留下一个不完整的目录，
    之后每次都被当成「已同步」而跳过（2026-11-25 实测：datahub/2026-11-24_0745
    只有 9.3 GB / 3 个文件，而本地是 14.34 GB / 11 个文件）。
    """
    rm = remote_manifest(sftp, rdir)
    if rm is None:
        return False, '目录不存在'
    lm = local_manifest(local_dir)
    if lm == rm:
        return True, '完整 (%d 文件)' % len(lm)
    missing = sorted(set(lm) - set(rm))
    diff = sorted(k for k in (set(lm) & set(rm)) if lm[k] != rm[k])
    if missing:
        return False, '缺 %d 个文件' % len(missing)
    if diff:
        return False, '%d 个文件大小不符' % len(diff)
    return False, '远端多出 %d 个文件' % len(set(rm) - set(lm))


def main() -> int:
    ap = argparse.ArgumentParser(description='机会性备份同步到 5 号机')
    ap.add_argument('--dry-run', action='store_true')
    ap.add_argument('--prune', type=int, default=0,
                    help='同步后远端只保留最近 N 份（0=不删）')
    ap.add_argument('--force', action='store_true', help='跳过 LAN 检测（隧道下极慢）')
    a = ap.parse_args()

    log('=== 开始 ===')
    c = load_conf()
    if not c:
        return 2

    if not a.force:
        ok, why = check_lan(c)
        log('链路检测: ' + why)
        if not ok:
            log('=== 跳过（这是正常行为，接上交换机后再跑）===')
            return 1
    else:
        log('链路检测: 已用 --force 跳过')

    # 延迟这里才 import，避免没装 paramiko 时连检测都跑不了
    try:
        import paramiko
    except ImportError:
        log('缺 paramiko：pip install paramiko')
        return 2

    srcs = local_dirs()
    if not srcs:
        log('本地 backups/ 下没有 YYYY-MM-DD_HHMM 目录')
        return 0

    log('本地候选 %d 份: %s' % (len(srcs), ', '.join(p.name for p in srcs)))

    cli = paramiko.SSHClient()
    cli.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    try:
        cli.connect(c['host'], 22, c['user'], c['password'], timeout=15,
                    allow_agent=False, look_for_keys=False)
    except Exception as e:  # noqa: BLE001
        log('SSH 连接失败: %s: %s' % (type(e).__name__, str(e)[:120]))
        return 2
    sftp = cli.open_sftp()

    root = c.get('remote_root', '/backup/datahub')
    try:
        sftp.stat(root)
    except IOError:
        log('远端目录不存在: %s' % root)
        sftp.close()
        cli.close()
        return 2

    # 远端已有的 —— 只算 YYYY-MM-DD_HHMM 形式的目录
    # （datahub/ 下还有 full / daily / reports 三个结构目录，不能当备份算）
    try:
        remote_names = {e.filename for e in sftp.listdir_attr(root)
                        if (e.st_mode & 0o040000) and DATE_DIR.match(e.filename)}
    except IOError as e:
        log('读远端目录失败: %s' % e)
        sftp.close()
        cli.close()
        return 2
    log('远端已有 %d 份: %s' % (len(remote_names), ', '.join(sorted(remote_names)) or '(空)'))

    # 逐个判断：不存在 → 传；存在但不完整 → 补传（已传文件会跳过）
    todo = []
    for p in srcs:
        if p.name not in remote_names:
            todo.append(p)
            continue
        complete, why = remote_is_complete(sftp, '%s/%s' % (root, p.name), p)
        if not complete:
            log('  %s 远端不完整（%s），补传' % (p.name, why))
            todo.append(p)

    if not todo:
        log('无需同步（本地 4 份远端都完整）')
    else:
        log('待传 %d 份: %s' % (len(todo), ', '.join(p.name for p in todo)))

    if a.dry_run:
        for p in todo:
            n, t = dir_size(p)
            log('  [dry-run] %-20s %3d 文件  %.2f GB' % (p.name, n, t / 1024 ** 3))
        sftp.close()
        cli.close()
        return 0

    failed = 0
    t_all = time.time()
    for d in todo:
        files = sorted([p for p in d.rglob('*') if p.is_file()], key=lambda p: -p.stat().st_size)
        n_bytes = sum(p.stat().st_size for p in files)
        log('--- %s: %d 文件 %.2f GB ---' % (d.name, len(files), n_bytes / 1024 ** 3))
        rdir = '%s/%s' % (root, d.name)
        try:
            sftp.mkdir(rdir)
        except IOError:
            pass      # 已存在
        t0 = time.time()
        done_bytes = 0
        for p in files:
            rel = p.relative_to(d).as_posix()
            rpath = '%s/%s' % (rdir, rel)
            # 确保远端子目录存在
            parent = os.path.dirname(rpath)
            parts = parent.replace(root, '').strip('/').split('/')
            cur = root
            for seg in parts:
                if not seg:
                    continue
                cur = cur + '/' + seg
                try:
                    sftp.stat(cur)
                except IOError:
                    try:
                        sftp.mkdir(cur)
                    except IOError:
                        pass
            # 已存在且大小相同 → 跳过（可续传）
            try:
                if sftp.stat(rpath).st_size == p.stat().st_size:
                    log('    skip %-40s (已存在)' % rel)
                    done_bytes += p.stat().st_size
                    continue
            except IOError:
                pass
            try:
                sftp.put(str(p), rpath)
                done_bytes += p.stat().st_size
            except Exception as e:  # noqa: BLE001
                log('    FAIL %-40s %s' % (rel, str(e)[:80]))
                failed += 1
        dt = time.time() - t0
        log('  完成 %.1fs  %.1f MB/s' % (dt, done_bytes / dt / 1024 ** 2 if dt > 0 else 0))

    log('总耗时 %.1f 分钟，失败 %d 个文件' % ((time.time() - t_all) / 60, failed))

    # 保留策略
    if a.prune > 0:
        try:
            entries = sorted([e.filename for e in sftp.listdir_attr(root)
                              if (e.st_mode & 0o040000) and DATE_DIR.match(e.filename)],
                             reverse=True)
            drop = entries[a.prune:]
            if drop:
                log('--- 保留最近 %d 份，删除 %d 份: %s ---' % (a.prune, len(drop), ', '.join(drop)))
                for name in drop:
                    _, o, _ = cli.exec_command('rm -rf %s/%s' % (root, name), timeout=120)
                    o.read()
                log('  已删除')
            else:
                log('保留策略: 远端 %d 份 ≤ %d，无需删除' % (len(entries), a.prune))
        except Exception as e:  # noqa: BLE001
            log('保留策略执行失败: %s' % str(e)[:120])

    sftp.close()
    cli.close()
    log('=== 结束 ===')
    return 3 if failed else 0


if __name__ == '__main__':
    raise SystemExit(main())
