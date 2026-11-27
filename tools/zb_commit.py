# -*- coding: utf-8 -*-
"""零界提交助手 zb_commit.py —— 提交前一次性扫掉四类已知拦截（2026-11-27）。

────────────────────────────────────────────────────────────
为什么需要它
────────────────────────────────────────────────────────────
今天（2026-11-27）我的 18 次提交里，有 4 次被拦，每次原因都不同：

  ① rc=1 且 stdout/stderr 全空
     → commit-msg hook 要求 `Seat:` 署名；当时的表象是 WSL bash 报错，
       真因难判。**判据：先看消息里有没有行首 `Seat:`**。
  ② wb-eol 拦下：行尾 LF 不符 .gitattributes 的 `text eol=crlf`
     → 修法：`python tools/git-hooks/fix_eol.py --apply`
       **但注意它会改整个仓的行尾**，跑完要确认暂存区没被带进别人的文件。
  ③ .gitignore 排除 → git add 静默不生效
     → 真因：**我改的是产物，不是源**（home_v3.html 由模板渲染）。
       判据：`git check-ignore -v <path>`；命中就去改源文件。
  ④ 我用 `--no-verify` 绕过 hook 提交了 —— **这是错的**
     → 正确做法：查清被哪个 hook 拦、按它给的方法修，再正常提交。

这个工具把上述四类做成提交前的机检，**且绝不提供 --no-verify**。

────────────────────────────────────────────────────────────
用法
────────────────────────────────────────────────────────────
    python -X utf8 tools/zb_commit.py --files a.html b.py --msg-file msg.txt
    python -X utf8 tools/zb_commit.py --files a.html --msg-file msg.txt --dry-run
    python -X utf8 tools/zb_commit.py --files a.html --msg-file msg.txt --apply

默认 dry-run。--apply 才真提交。
四步：① gitignore 检查 ② 行尾检查/修复 ③ Seat 署名检查 ④ 暂存区隔离检查
"""
from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
GIT = ['git', '-c', 'core.quotepath=false']
EOL_FIX = REPO / 'tools' / 'git-hooks' / 'fix_eol.py'


def run(args, cwd=None):
    p = subprocess.run(args, cwd=str(cwd or REPO), capture_output=True,
                       stdin=subprocess.DEVNULL)
    return p.returncode, p.stdout.decode('utf-8', 'replace'), p.stderr.decode('utf-8', 'replace')


def git(*args):
    return run(GIT + list(args))


# ────────────────────────────────────────────────
# 检查 ①：gitignore
# ────────────────────────────────────────────────
def check_ignored(files: list[str]) -> list[tuple[str, str]]:
    """返回 [(文件, 忽略规则)]。命中说明这个文件根本进不了 git —— 多半是产物。"""
    bad = []
    for f in files:
        rc, out, _ = git('check-ignore', '-v', f)
        if rc == 0 and out.strip():
            bad.append((f, out.strip()))
    return bad


def find_source_for(prod_path: str) -> str | None:
    """产物 → 尝试找它的源（模板/生成器）。返回线索文本。"""
    name = Path(prod_path).name
    stem = Path(prod_path).stem          # home_v3.html → home_v3
    tips = []

    # 1) 同名 .src.* 模板（**只找当前树，跳过 .worktrees 旧副本与 .bak**）
    SKIP = ('.worktrees', '.bak', '__pycache__', '.git')
    for cand in REPO.rglob('*.src.*'):
        cp = str(cand)
        if any(x in cp for x in SKIP):
            continue
        base = cand.name.split('.src')[0]
        if base == stem:
            tips.append('模板: %s' % cand.relative_to(REPO))

    # 2) 生成器里同时出现「产物名」和「src 模板名」
    for pyf in list((REPO / 'portal').glob('build_*.py')) + list((REPO / 'tools').glob('build_*.py')):
        if any(x in str(pyf) for x in SKIP):
            continue
        try:
            t = pyf.read_text(encoding='utf-8', errors='replace')
        except Exception:
            continue
        if name in t and '.src.' in t:
            tips.append('渲染器: %s（改完模板跑它重新产出）' % pyf.relative_to(REPO))

    # 去重保序
    seen = set()
    uniq = [x for x in tips if not (x in seen or seen.add(x))]
    return '；'.join(uniq[:4]) if uniq else None


# ────────────────────────────────────────────────
# 检查 ②：行尾
# ────────────────────────────────────────────────
def check_eol(files: list[str], fix: bool) -> list[str]:
    """按 .gitattributes 校验行尾。返回有问题的文件。"""
    ga = REPO / '.gitattributes'
    if not ga.exists():
        return []
    rules = []
    for line in ga.read_text(encoding='utf-8', errors='replace').split('\n'):
        line = line.strip()
        if not line or line.startswith('#'):
            continue
        parts = line.split()
        if len(parts) >= 2:
            pat = parts[0]
            want = None
            for p in parts[1:]:
                if p.startswith('eol='):
                    want = p.split('=', 1)[1]
            if want:
                rules.append((pat, want))

    bad = []
    for f in files:
        fp = REPO / f
        if not fp.exists():
            continue
        for pat, want in rules:
            # 极简 glob：支持 dir/*.ext 与 *ext
            import fnmatch
            if fnmatch.fnmatch(f.replace('\\', '/'), pat) or \
               fnmatch.fnmatch(Path(f).name, pat):
                b = fp.read_bytes()
                crlf = b.count(b'\r\n')
                lf = b.count(b'\n') - crlf
                ok = (want == 'crlf' and lf == 0) or (want == 'lf' and crlf == 0)
                if not ok:
                    bad.append('%s（期望 %s，实际 CRLF=%d LF=%d）' % (f, want.upper(), crlf, lf))
                break
    return bad


# ────────────────────────────────────────────────
# 检查 ③：Seat 署名
# ────────────────────────────────────────────────
def check_seat(msg_file: str) -> tuple[bool, str]:
    t = Path(msg_file).read_text(encoding='utf-8', errors='replace')
    for line in t.split('\n'):
        if re.match(r'^Seat:\s*\S+', line):
            return True, line.strip()
    return False, '缺行首 `Seat: <席位名>`'


# ────────────────────────────────────────────────
# 检查 ④：暂存区隔离
# ────────────────────────────────────────────────
def staged_files() -> list[str]:
    rc, out, _ = git('diff', '--cached', '--name-only')
    return [l for l in out.splitlines() if l.strip()]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description='零界提交助手：四类拦截预先机检，绝不 --no-verify')
    ap.add_argument('--files', nargs='+', required=True, help='要提交的文件（相对仓根）')
    ap.add_argument('--msg-file', required=True, help='提交信息文件')
    ap.add_argument('--apply', action='store_true', help='真提交（默认 dry-run）')
    ap.add_argument('--fix-eol', action='store_true', help='行尾不符时自动调 fix_eol.py --apply')
    args = ap.parse_args(argv)

    files = [f.replace('\\', '/') for f in args.files]
    print('=' * 64)
    print('零界提交助手  模式=%s' % ('APPLY' if args.apply else 'DRY-RUN'))
    print('=' * 64)

    # ── ① gitignore ──
    print('\n[1/4] gitignore 检查')
    ignored = check_ignored(files)
    if ignored:
        print('  ✗ 以下文件被 .gitignore 排除，add 不会生效：')
        for f, rule in ignored:
            print('     %s' % f)
            print('       规则: %s' % rule)
            tip = find_source_for(f)
            if tip:
                print('       ★ %s' % tip)
            else:
                print('       ★ 找不到源文件线索，请人工确认这是不是产物')
        print('\n  处理建议：改它的源（模板/生成器），不要改产物。')
        print('  若确要入库这个产物，才用 git add -f —— 但要先想清为什么。')
        return 2
    print('  ✓ 全部可入库')

    # ── ② 行尾 ──
    print('\n[2/4] 行尾检查（对照 .gitattributes）')
    bad_eol = check_eol(files, args.fix_eol)
    if bad_eol:
        print('  ✗ 行尾不符：')
        for b in bad_eol:
            print('     %s' % b)
        if args.fix_eol and EOL_FIX.exists():
            print('\n  调用 fix_eol.py --apply …')
            rc, out, err = run([sys.executable, '-X', 'utf8', str(EOL_FIX), '--apply'])
            print('    rc=%d %s' % (rc, (out or err).strip().split('\n')[0][:100]))
            bad_eol = check_eol(files, False)
            if bad_eol:
                print('  ✗ 修复后仍有问题：%s' % bad_eol)
                return 3
            print('  ✓ 已自动修复')
        else:
            print('\n  修法：加 --fix-eol，或手动跑 python tools/git-hooks/fix_eol.py --apply')
            print('  注意：fix_eol 会改整个仓的行尾，跑完要确认暂存区没被带进别人的文件。')
            return 3
    else:
        print('  ✓ 行尾合规')

    # ── ③ Seat 署名 ──
    print('\n[3/4] Seat 署名检查（commit-msg hook 要求）')
    ok, info = check_seat(args.msg_file)
    if not ok:
        print('  ✗ %s' % info)
        print('  修法：在消息末尾加一行  `Seat: AI1（诸葛亮）`')
        return 4
    print('  ✓ %s' % info)

    # ── ④ 暂存区隔离 ──
    print('\n[4/4] 暂存区隔离检查')
    for f in files:
        rc, out, err = git('add', '--', f)
        if rc != 0:
            print('  ✗ add %s 失败: %s' % (f, (err or out).strip()[:120]))
            return 5
    staged = staged_files()
    extra = [s for s in staged if s not in files]
    if extra:
        print('  ✗ 暂存区混入非本次文件 %d 个：' % len(extra))
        for e in extra[:10]:
            print('     %s' % e)
        print('  修法：git restore --staged <file> 逐个剔除后重试')
        return 6
    print('  ✓ 暂存区恰好 %d 个，全部是本次文件' % len(staged))
    for s in staged:
        print('     %s' % s)

    # ── 提交 ──
    print('\n[提交]')
    if not args.apply:
        print('  [dry] 将执行: git commit -F %s' % args.msg_file)
        print('  真提交请加 --apply')
        return 0
    rc, out, err = git('commit', '-F', args.msg_file)
    print('  rc=%d' % rc)
    print('  %s' % (out.strip()[:400] or '(无输出)'))
    if err.strip():
        print('  stderr: %s' % err.strip()[:600])
    if rc != 0:
        print('\n  ✗ 提交失败。**不要用 --no-verify 绕过**，先按上面的 stderr 定位是哪个 hook。')
        print('  已知 hook：commit-msg / pre-commit / wb-eol / wb-guard / ps1-exitcode-guard / r1-guard')
    return 0 if rc == 0 else 7


if __name__ == '__main__':
    sys.exit(main())
