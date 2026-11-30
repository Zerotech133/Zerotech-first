#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把「提交前守卫」装进 .git/hooks/pre-commit。

当前装两块：
  worktree  —— 共享主 worktree 直提守卫（2026-11-06）
  eol       —— 行尾一致性守卫（2026-11-08）

设计约束：
  1. 绝不能覆盖已有的 pre-commit。本仓库已有一个凭据扫描 hook（warn-only），
     所以这里只做「插入标记块」，原有内容一字不动。
  2. 幂等。重复执行只更新块内容，不会叠加多份。
  3. 守卫逻辑内联进 hook，不依赖当前工作区里是否存在 tools/git-hooks/*.sh
     ——否则切到老分支时守卫会静默失效。

用法：
  python tools/git-hooks/install_guard.py             # 安装 / 更新
  python tools/git-hooks/install_guard.py --status    # 看状态
  python tools/git-hooks/install_guard.py --uninstall # 卸载（只删标记块）
  python tools/git-hooks/install_guard.py --enforce   # worktree 块切到全局拦截
  python tools/git-hooks/install_guard.py --audit     # worktree 块切回只看不拦
  python tools/git-hooks/install_guard.py --mode scoped --scoped-paths "tools/,agent_platform/"
                                                     # 第三档：按路径前缀分级 enforce
                                                     #（前缀表为空 = 等同 audit，不拦任何东西）
"""
import argparse
import io
import os
import subprocess
import sys
import time

SRC_WT = 'tools/git-hooks/pre-commit-worktree-guard.sh'
SRC_EOL = 'tools/git-hooks/pre-commit-eol-guard.sh'
SRC_ID = 'tools/git-hooks/pre-commit-id-guard.sh'
SRC_ENTRY = 'tools/git-hooks/pre-commit-entry-guard.sh'

# 每块一对标记。标记必须互不为前缀，否则剥离时会互相误伤：
#   '# <<< [WB-GUARD]'        与  '# <<< [WB-EOL-GUARD]'   → 前者不是后者的前缀，安全。
BLOCKS = (
    {
        'key': 'worktree',
        'begin': '# >>> [WB-GUARD] 共享主 worktree 直提守卫',
        'end': '# <<< [WB-GUARD]',
        'src': SRC_WT,
        'show_mode': True,
        'desc': '判定：主 worktree 的 git-dir == git-common-dir；链接 worktree 两者不同。',
    },
    {
        'key': 'eol',
        'begin': '# >>> [WB-EOL-GUARD] 行尾一致性守卫',
        'end': '# <<< [WB-EOL-GUARD]',
        'src': SRC_EOL,
        'show_mode': False,
        'desc': '判定：git ls-files --eol 的 w/ 字段 vs .gitattributes 的 eol 声明。',
    },
    {
        'key': 'idguard',
        'begin': '# >>> [WB-ID-GUARD] id 稳定性守卫',
        'end': '# <<< [WB-ID-GUARD]',
        'src': SRC_ID,
        'show_mode': False,
        'desc': '判定：暂存 .py 是否含裸 hash()（tokenize 精确判定，排除 hashlib/注释/字符串/属性调用）。默认 audit 只告警，WB_ID_GUARD_ENFORCE=1 才阻断。',
    },
    {
        'key': 'entryguard',
        'begin': '# >>> [WB-ENTRY-GUARD] 主入口批量删除守卫',
        'end': '# <<< [WB-ENTRY-GUARD]',
        'src': SRC_ENTRY,
        'show_mode': False,
        'desc': '判定：暂存删除数超过 ENTRY_BULK_DELETE_MAX（默认 100）或命中敏感路径时阻断；data/ 删除超过 50 只告警。2026-11-19 加，起因是主仓 3056 个 data 删除卡在暂存区。',
    },
)


def repo_paths():
    top = subprocess.run(['git', 'rev-parse', '--show-toplevel'],
                         capture_output=True, text=True).stdout.strip()
    common = subprocess.run(['git', 'rev-parse', '--git-common-dir'],
                            capture_output=True, text=True).stdout.strip()
    if not os.path.isabs(common):
        common = os.path.join(top, common)
    return os.path.abspath(top), os.path.abspath(common)


def read(p):
    with io.open(p, 'r', encoding='utf-8', newline='') as f:
        return f.read()


def write(p, s):
    with io.open(p, 'w', encoding='utf-8', newline='') as f:
        f.write(s)


def strip_named_block(text, begin, end):
    """剔除指定的一对标记块（含两侧标记行）。"""
    if begin not in text:
        return text, False
    out, skip = [], False
    for ln in text.split('\n'):
        if ln.startswith(begin):
            skip = True
            continue
        if skip and ln.startswith(end):
            skip = False
            continue
        if not skip:
            out.append(ln)
    return '\n'.join(out), True


def build_block(src_body, blk, mode):
    """把守卫正文包进子 shell，exit 只影响子 shell，再由外层转成 hook 的退出码。"""
    # 兜底归一化：本机 core.autocrlf=true，工作区里的 .sh 可能带 CRLF；
    # 一旦 CRLF 被写进 hook，sh 解析会报 "\r: command not found"。
    src_body = src_body.replace('\r\n', '\n').replace('\r', '\n')
    body = src_body.replace('#!/bin/sh\n', '', 1)
    if blk['show_mode']:
        head = blk['begin'] + '（模式 %s · 安装/卸载：python tools/git-hooks/install_guard.py）' % mode
    else:
        head = blk['begin'] + '（安装/卸载：python tools/git-hooks/install_guard.py）'
    return '\n'.join([
        head,
        '# 由 install_guard.py 自动生成，手改会在下次安装时被覆盖。',
        '# ' + blk['desc'],
        '(',
        body.rstrip('\n'),
        ')',
        '_wb_rc=$?',
        '[ $_wb_rc -eq 0 ] || exit $_wb_rc',
        blk['end'],
        '',
    ])


def collapse_blank(text):
    """折叠连续空行并去掉尾部空行 —— 让「重复安装」产出逐字节相同的结果。

    2026-11-30 t35：原来 strip 掉旧块后会在原位置留下空行，再插入新块，
    重装两次 hook 就多出几行空白（幂等性只是语义上的，字节层面不成立）。
    """
    out = []
    for ln in text.split('\n'):
        if ln.strip() == '' and (not out or out[-1].strip() == ''):
            continue
        out.append(ln)
    return '\n'.join(out).rstrip('\n')


def insert_block(hook_text, block):
    """插到 shebang 之后、其余内容之前（守卫要先于凭据扫描，省一次全量扫描）。"""
    lines = hook_text.split('\n')
    if lines and lines[0].startswith('#!'):
        return lines[0] + '\n' + block + '\n'.join(lines[1:])
    return block + hook_text


def guard_mode(common):
    """当前 worktree 守卫档位：enforce > scoped > audit（与钩子里的解析顺序一致）。"""
    if os.path.exists(os.path.join(common, 'WB_GUARD_ENFORCE')):
        return 'enforce'
    if os.path.exists(os.path.join(common, 'WB_GUARD_SCOPED')):
        return 'scoped'
    return 'audit'


def hook_target(common):
    """真正要装的 pre-commit 目标路径（+ 说明）。

    本仓 2026-11-23 起 `pre-commit` 是个 **wrapper**：按序调 r1-guard /
    deliverables-dual-guard / plan-registry-guard / ps1-exitcode-guard /
    pre-commit-test-guard，最后才 `sh pre-commit.base`；WB-GUARD 等块历史上装在
    `pre-commit.base` 里。
    2026-11-30 t35 实测踩到：直接往 wrapper 里插块，会把 22KB 内联块塞进 wrapper、
    与 base 里的同名块重复。所以这里先探测 wrapper 结构，命中就改投 base。
    """
    hooks = os.path.join(common, 'hooks')
    wrapper = os.path.join(hooks, 'pre-commit')
    base = os.path.join(hooks, 'pre-commit.base')
    if os.path.exists(wrapper) and os.path.exists(base):
        try:
            t = read(wrapper)
        except Exception:  # noqa: BLE001
            t = ''
        if 'pre-commit.base' in t:
            return base, 'wrapper 结构（pre-commit → pre-commit.base），闸门块装在 base'
    return wrapper, ''


def read_scoped_paths(common):
    """读 WB_GUARD_SCOPED_PATHS（去注释/空行）；文件不存在返回 []。"""
    p = os.path.join(common, 'WB_GUARD_SCOPED_PATHS')
    if not os.path.exists(p):
        return []
    out = []
    for raw in io.open(p, 'r', encoding='utf-8', errors='replace').read().split('\n'):
        s = raw.split('#', 1)[0].strip()
        if s:
            out.append(s)
    return out


def write_scoped_paths(common, paths):
    """幂等写前缀表：同样的入参重复调用，文件字节一致。"""
    p = os.path.join(common, 'WB_GUARD_SCOPED_PATHS')
    lines = ['# [wb-guard] scoped 模式的受管路径前缀：一行一个，命中即阻断；'
             '# 开头为注释，空行忽略。为空 = scoped 等同 audit（不拦任何东西）。',
             '# 由 python tools/git-hooks/install_guard.py --mode scoped --scoped-paths "..." 写入。']
    for x in paths:
        x = x.strip()
        if x:
            lines.append(x)
    write(p, '\n'.join(lines) + '\n')
    return p


def status(top, common):
    hook, hook_note = hook_target(common)
    if hook_note:
        print('安装目标          : %s（%s）' % (os.path.relpath(hook, common), hook_note))
    if not os.path.exists(hook):
        print('pre-commit        : 不存在（目标 %s）' % hook)
    else:
        t = read(hook)
        print('pre-commit        : 存在（%d 字节）' % len(t.encode('utf-8')))
        for blk in BLOCKS:
            has = blk['begin'] in t
            mark = '已安装' if has else '未安装'
            extra = ''
            if has:
                first = [ln for ln in t.split('\n') if ln.startswith(blk['begin'])]
                extra = '  ' + (first[0][:90] if first else '')
            print('  %-8s块      : %s%s' % (blk['key'], mark, extra))
        # 原有逻辑是否还在
        print('原有内容          : %s' % ('保留' if '凭据' in t or 'scan_secrets' in t else '未检测到凭据扫描'))
    for flag, desc in (('WB_GUARD_ENFORCE', 'enforce（拒绝）'), ('WB_ALLOW_MAIN_COMMIT', '全局豁免')):
        p = os.path.join(common, flag)
        print('%-17s : %s' % (flag, ('存在 → ' + desc) if os.path.exists(p) else '不存在'))
    gm = guard_mode(common)
    print('%-17s : %s' % ('worktree 档位', gm))
    if gm == 'scoped':
        paths = read_scoped_paths(common)
        print('%-17s : %d 个前缀%s' % ('受管前缀', len(paths),
                                       ('（空 = 等同 audit）' if not paths else '')))
        for x in paths:
            print('  %s' % x)
    log = os.path.join(common, 'wb-main-wt-commits.log')
    if os.path.exists(log):
        n = sum(1 for _ in io.open(log, 'r', encoding='utf-8', errors='replace'))
        print('留痕日志          : %d 条' % n)
        lines = io.open(log, 'r', encoding='utf-8', errors='replace').read().strip().split('\n')
        for ln in lines[-3:]:
            print('  %s' % ln[:110])
    else:
        print('留痕日志          : 无')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--status', action='store_true')
    ap.add_argument('--uninstall', action='store_true')
    ap.add_argument('--enforce', action='store_true', help='建 WB_GUARD_ENFORCE 标记，切到全局拦截')
    ap.add_argument('--audit', action='store_true', help='删标记，切回只看不拦')
    ap.add_argument('--mode', choices=['audit', 'enforce', 'scoped'], default=None,
                    help='一次设定 worktree 档位：audit / enforce / scoped（scoped=按路径前缀分级）')
    ap.add_argument('--scoped-paths', default=None,
                    help='scoped 模式的受管前缀，逗号分隔（如 "tools/,agent_platform/"）；'
                         '传空串=清空（scoped 等同 audit）。只在 --mode scoped 下生效')
    a = ap.parse_args()

    top, common = repo_paths()
    hooks = os.path.join(common, 'hooks')
    hook, hook_note = hook_target(common)
    if hook_note:
        print('[install] %s' % hook_note)

    # --mode 是 --enforce/--audit 的超集；三者都显式给了就以 --mode 为准
    if a.mode in ('enforce', 'audit') or a.enforce or a.audit:
        want = a.mode or ('enforce' if a.enforce else 'audit')
        flag_enforce = os.path.join(common, 'WB_GUARD_ENFORCE')
        flag_scoped = os.path.join(common, 'WB_GUARD_SCOPED')
        if want == 'enforce':
            open(flag_enforce, 'w').close()
            if os.path.exists(flag_scoped):
                os.remove(flag_scoped)
            print('已切到 enforce：主工作区提交将被拒绝')
            print('（豁免：WB_ALLOW_MAIN_WT=1 git commit ...）')
        else:
            for f in (flag_enforce, flag_scoped):
                if os.path.exists(f):
                    os.remove(f)
            print('已切回 audit：只留痕、不阻断')
        status(top, common)
        return

    if a.mode == 'scoped':
        want_paths = None
        if a.scoped_paths is not None:
            want_paths = [x.strip() for x in a.scoped_paths.split(',') if x.strip()]
        flag_enforce = os.path.join(common, 'WB_GUARD_ENFORCE')
        if os.path.exists(flag_enforce):
            os.remove(flag_enforce)
            print('已移除 WB_GUARD_ENFORCE（enforce 优先于 scoped，不清掉就切不过去）')
        open(os.path.join(common, 'WB_GUARD_SCOPED'), 'w').close()
        if want_paths is not None:
            p = write_scoped_paths(common, want_paths)
            print('已写受管前缀 %d 个 → %s' % (len(want_paths), p))
        else:
            cur = read_scoped_paths(common)
            print('未指定 --scoped-paths，保留现有前缀 %d 个' % len(cur))
        print('已切到 scoped：命中受管前缀的暂存文件会被阻断，其余放行')
        print('（前缀为空 = 等同 audit；豁免：WB_ALLOW_MAIN_WT=1 git commit ...）')
        # 继续往下走「安装/更新」：把块头注释同步成 scoped，幂等
        status(top, common)
        print('')

    if a.status:
        status(top, common)
        return

    if a.uninstall:
        if not os.path.exists(hook):
            print('pre-commit 不存在，无需卸载')
            return
        t = read(hook)
        new, removed = t, []
        for blk in BLOCKS:
            new, had = strip_named_block(new, blk['begin'], blk['end'])
            if had:
                removed.append(blk['key'])
        if not removed:
            print('未发现守卫块，未做改动')
            return
        write(hook, new)
        os.chmod(hook, 0o755)
        print('已卸载守卫块 %s（原有内容保留，%d → %d 字节）' % (
            ','.join(removed), len(t.encode('utf-8')), len(new.encode('utf-8'))))
        status(top, common)
        return

    # 安装 / 更新
    bodies = {}
    for blk in BLOCKS:
        src = os.path.join(top, blk['src'])
        if not os.path.exists(src):
            raise SystemExit('缺少守卫源文件：%s' % src)
        bodies[blk['key']] = read(src)

    flag_mode = guard_mode(common)
    block = '\n'.join(build_block(bodies[b['key']], b, flag_mode) for b in BLOCKS)

    if not os.path.exists(hooks):
        os.makedirs(hooks)
    if os.path.exists(hook):
        old = read(hook)
        new, had_any = old, False
        for blk in BLOCKS:
            new, had = strip_named_block(new, blk['begin'], blk['end'])
            had_any = had_any or had
        if not had_any and len(old.encode('utf-8')) > 0:
            bak = hook + '.bak-' + time.strftime('%Y%m%d-%H%M%S')
            write(bak, old)
            print('已备份原 pre-commit → %s' % os.path.basename(bak))
        new = insert_block(collapse_blank(new), block)
        action = '更新' if had_any else '插入'
    else:
        new = '#!/bin/sh\n' + block
        action = '新建'

    new = collapse_blank(new) + '\n'

    write(hook, new)
    os.chmod(hook, 0o755)
    print('%s守卫块（%d 字节，worktree 模式 %s）' % (action, len(new.encode('utf-8')), flag_mode))
    status(top, common)


if __name__ == '__main__':
    try:
        sys.stdout.reconfigure(encoding='utf-8')
    except Exception:
        pass
    main()
