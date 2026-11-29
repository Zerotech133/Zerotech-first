# -*- coding: utf-8 -*-
"""安装/卸载 pre-commit 测试闸门（2026-11-29 诸葛亮）。

为什么需要它：`.git/hooks/` **不入库**，换机器或重新 clone 就丢。
所以把安装动作写成脚本，和仓库里已有的 `install_guard.py` 同一约定。

它做三件事（幂等）：
  1. 把 `tools/git-hooks/pre-commit-test-guard.sh` 拷到 `.git/hooks/`；
  2. 在 `.git/hooks/pre-commit` 里插入一段带标记的调用块（插在 `pre-commit.base` 之前）；
  3. 改动前备份为 `pre-commit.bak-<时间戳>-testgate`。

用法：
    python -X utf8 tools/git-hooks/install_test_gate.py            # 安装/更新
    python -X utf8 tools/git-hooks/install_test_gate.py --check    # 只看状态
    python -X utf8 tools/git-hooks/install_test_gate.py --uninstall

退出码：0 成功/已是最新；1 失败（找不到源文件、写不进）。
"""
from __future__ import annotations

import argparse
import os
import shutil
import sys
import time

BEGIN = "# >>> test-gate (2026-11-29 诸葛亮) >>>"
END = "# <<< test-gate <<<"

SRC_REL = os.path.join("tools", "git-hooks", "pre-commit-test-guard.sh")
HOOK_REL = os.path.join(".git", "hooks", "pre-commit-test-guard.sh")
WRAP_REL = os.path.join(".git", "hooks", "pre-commit")

BLOCK_BODY = """\
# 只跑与本次暂存文件相关的测试（有匹配才跑，通常 1-3 个文件 <2s）
if [ -f "$_hookdir/pre-commit-test-guard.sh" ]; then
    sh "$_hookdir/pre-commit-test-guard.sh" || exit $?
fi
"""


def repo_root(start=None):
    d = os.path.abspath(start or os.getcwd())
    while True:
        if os.path.isdir(os.path.join(d, ".git")):
            return d
        parent = os.path.dirname(d)
        if parent == d:
            raise SystemExit("[install-test-gate] 找不到 git 仓库（从 %s 向上无 .git）"
                             % start)
        d = parent


# 2026-11-29：第一版安装是手工插入的（没有标记行）。安装器必须能认出它、
# 否则重装会变成两次调用（实测 wrapper 里 test-guard 出现 4 次）。
LEGACY_COMMENT = "# 2026-11-29 诸葛亮：只跑与本次暂存文件相关的测试"
LEGACY_CALL = '    sh "$_hookdir/pre-commit-test-guard.sh" || exit $?'


def strip_block(text):
    """去掉已有的 test-gate 块：带标记的 + 历史无标记的（4 行）。

    并把连续空行折叠成一行 —— 否则每次重装都会多留一个空行，
    `new_text != wrap_text` 恒真，安装器永远报「已插入」而不幂等。
    """
    out, skipping = [], False
    for line in text.splitlines(keepends=True):
        s = line.strip()
        if s == BEGIN:
            skipping = True
            continue
        if s == END:
            skipping = False
            continue
        if skipping:
            continue
        out.append(line)

    # 去掉历史无标记块：注释行 + if [ -f ... ] + 调用 + fi
    cleaned, i = [], 0
    while i < len(out):
        ln = out[i]
        if (ln.strip().startswith(LEGACY_COMMENT)
                and i + 3 < len(out)
                and 'if [ -f "$_hookdir/pre-commit-test-guard.sh" ]' in out[i + 1]
                and out[i + 2].rstrip() == LEGACY_CALL.rstrip()
                and out[i + 3].strip() == "fi"):
            i += 4
            continue
        cleaned.append(ln)
        i += 1

    text2 = "".join(cleaned)
    # 折叠 3+ 连续空行为 1 个空行（CRLF 与 LF 都处理）
    text2 = text2.replace("\r\n\r\n\r\n", "\r\n\r\n")
    while "\r\n\r\n\r\n" in text2:
        text2 = text2.replace("\r\n\r\n\r\n", "\r\n\r\n")
    text2 = text2.replace("\n\n\n", "\n\n")
    while "\n\n\n" in text2:
        text2 = text2.replace("\n\n\n", "\n\n")
    return text2


def insert_block(text):
    """插到 `pre-commit.base` 调用之前；找不到锚点就追加到结尾前。"""
    nl = "\r\n" if "\r\n" in text else "\n"
    block = nl.join([BEGIN] + BLOCK_BODY.rstrip("\n").split("\n") + [END]) + nl + nl
    anchor = 'if [ -f "$_hookdir/pre-commit.base" ]; then'
    if anchor in text:
        return text.replace(anchor, block + anchor, 1)
    # 没有 base 就在最后 exit 0 之前插
    tail = "exit 0"
    idx = text.rfind(tail)
    if idx < 0:
        return text + nl + block
    return text[:idx] + block + text[idx:]


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true", help="只报告状态，不改动")
    ap.add_argument("--uninstall", action="store_true", help="移除闸门与调用块")
    a = ap.parse_args(argv)

    root = repo_root()
    src = os.path.join(root, SRC_REL)
    hook = os.path.join(root, HOOK_REL)
    wrap = os.path.join(root, WRAP_REL)

    print("[install-test-gate] 仓库：%s" % root)

    if not os.path.isfile(src):
        print("  ★ 找不到源文件 %s" % SRC_REL)
        return 1
    if not os.path.isfile(wrap):
        print("  ★ 找不到 %s（本仓应有 pre-commit wrapper）" % WRAP_REL)
        return 1

    wrap_text = open(wrap, encoding="utf-8", newline="").read()
    installed = BEGIN in wrap_text and os.path.isfile(hook)

    if a.check:
        print("  源文件        : %s (%d B)" % (SRC_REL, os.path.getsize(src)))
        print("  钩子脚本      : %s" % ("已安装 (%d B)" % os.path.getsize(hook)
                                        if os.path.isfile(hook) else "未安装"))
        print("  wrapper 调用块: %s" % ("已插入" if BEGIN in wrap_text else "未插入"))
        print("  状态          : %s" % ("已启用" if installed else "未启用"))
        return 0

    if a.uninstall:
        # 删调用块
        new = strip_block(wrap_text)
        if new != wrap_text:
            bak = wrap + ".bak-%s-untestgate" % time.strftime("%Y%m%d-%H%M%S")
            shutil.copy2(wrap, bak)
            open(wrap, "w", encoding="utf-8", newline="").write(new)
            print("  已移除 wrapper 调用块（备份 %s）" % os.path.basename(bak))
        # 删钩子脚本
        if os.path.isfile(hook):
            os.remove(hook)
            print("  已删除 %s" % HOOK_REL)
        print("  状态：已卸载")
        return 0

    # 安装
    shutil.copy2(src, hook)
    print("  已拷贝 %s → %s (%d B)" % (SRC_REL, HOOK_REL, os.path.getsize(hook)))

    cleaned = strip_block(wrap_text)
    new_text = insert_block(cleaned)
    if new_text != wrap_text:
        bak = wrap + ".bak-%s-testgate" % time.strftime("%Y%m%d-%H%M%S")
        shutil.copy2(wrap, bak)
        open(wrap, "w", encoding="utf-8", newline="").write(new_text)
        print("  已插入调用块（备份 %s）" % os.path.basename(bak))
    else:
        print("  调用块已是最新，未改动")

    # 自检
    after = open(wrap, encoding="utf-8", newline="").read()
    ok = BEGIN in after and END in after and os.path.isfile(hook)
    print("  自检：%s" % ("通过（块在、钩子在）" if ok else "★ 失败"))
    print("  逃生开关：TEST_GATE=0 git commit -m \"reason\"")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
