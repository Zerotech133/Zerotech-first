# -*- coding: utf-8 -*-
"""refresh_index_stat.py — 刷新 .git/index 里的过期 stat，清掉"status 报脏、diff 报空"的假 M。

背景（2026-11-21 实测）
    仓库同时开着 core.autocrlf=true 与 .gitattributes 的 `text eol=lf`。文件被工具按 CRLF
    重写后（整树 EOL 归一化、编辑器另存、脚本拼装），工作区字节变了、索引里记的 stat（size）
    还是旧的，于是：
        · git status  走快路径只比 stat → 报 ` M`（全仓曾一次出现 3016 条）
        · git diff    走内容比较，归一化后两侧等价 → 输出为空
        · git add 这些路径 → 暂存区仍为空（内容与 HEAD blob 逐字节相同）
    结果：`git status` 被 93% 噪声淹没，任何"看 status 判脏/判谁改了什么"的脚本都会误判。

判据（本工具只认这个）
    worktree-M 集合 − git diff 真内容差异集合 = 假 M 集合；
    对假 M 抽样用 `git hash-object --path=<p>`（走 clean filter，等价于 git add 会写入的内容）
    与 `git rev-parse HEAD:<p>` 比对，必须全部相等才动手。

安全设计
    · 默认 dry-run；--apply 才写；
    · 写前备份 .git/index 到 .git/index.bak-statclean-<ts>；
    · 只 `git add` 假 M 那批路径（无内容变更，git diff --cached 必须保持为空）；
    · 后置断言：真内容差异集合前后完全一致，否则报错并提示用备份回滚；
    · 不碰未跟踪文件、不产生提交、不修改任何工作区文件。

用法
    python tools/refresh_index_stat.py                 # dry-run（只统计 + 抽样验证）
    python tools/refresh_index_stat.py --apply         # 实际刷新索引 stat
    python tools/refresh_index_stat.py --apply --repo D:\\other\\repo
    python tools/refresh_index_stat.py --sample 60     # 抽样条数（默认 30）

回滚
    Copy-Item .git/index.bak-statclean-<ts> .git/index -Force
"""
from __future__ import annotations

import argparse
import os
import random
import shutil
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_REPO = os.path.dirname(HERE)


def _git(repo: str, *args: str):
    # stdin=DEVNULL：pytest 捕获期继承已关闭的 stdin 句柄会触发 WinError 6（跨项目已知坑）
    return subprocess.run(["git", "-C", repo, *args], capture_output=True,
                          stdin=subprocess.DEVNULL)


def _status_modified(repo: str) -> list[str]:
    """worktree-M 路径（NUL 分隔，避开引号/转义与中文路径问题）。"""
    items = _git(repo, "status", "--porcelain", "-z").stdout.split(b"\0")
    out: list[str] = []
    i = 0
    while i < len(items):
        e = items[i]
        i += 1
        if not e:
            continue
        code = e[:2].decode("utf-8", "replace")
        path = e[3:].decode("utf-8", "surrogateescape")
        if code[0] in "RC":          # 重命名/复制：紧跟一条原路径
            i += 1
        if code == " M":
            out.append(path)
    return out


def _real_diff(repo: str) -> set[str]:
    raw = _git(repo, "diff", "--name-only", "-z").stdout
    return {p for p in raw.decode("utf-8", "surrogateescape").split("\0") if p}


def _head_hash(repo: str, path: str):
    r = _git(repo, "rev-parse", "HEAD:" + path)
    return r.stdout.decode().strip() if r.returncode == 0 else None


def _worktree_hash(repo: str, path: str):
    full = os.path.join(repo, path)
    if not os.path.isfile(full):
        return None
    r = _git(repo, "hash-object", "--path=" + path, full)
    return r.stdout.decode().strip() if r.returncode == 0 else None


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="刷新 git 索引 stat，清掉假 M（内容零变更）")
    ap.add_argument("--repo", default=DEFAULT_REPO)
    ap.add_argument("--apply", action="store_true", help="落盘（默认 dry-run）")
    ap.add_argument("--sample", type=int, default=30, help="抽样验证条数，默认 30")
    args = ap.parse_args(argv)

    repo = os.path.abspath(args.repo)
    if not os.path.isdir(os.path.join(repo, ".git")):
        print("[statclean] 不是 git 仓：%s" % repo)
        return 1

    mod = _status_modified(repo)
    real = _real_diff(repo)
    fake = sorted(p for p in mod if p not in real)
    print("[statclean] repo=%s" % repo)
    print("[statclean] worktree-M=%d | 真内容差异=%d | 假 M=%d" % (len(mod), len(real), len(fake)))
    if not fake:
        print("[statclean] 无需刷新")
        return 0

    rng = random.Random(20261121)
    sample = rng.sample(fake, min(args.sample, len(fake)))
    bad = [p for p in sample if _head_hash(repo, p) != _worktree_hash(repo, p)]
    print("[statclean] 抽样 %d 条，与 HEAD 不等价 %d 条" % (len(sample), len(bad)))
    for p in bad[:5]:
        print("       ", p)
    if bad:
        print("[statclean] 抽样发现真实内容差异 → 中止（不动索引）")
        return 1

    if not args.apply:
        print("[statclean] DRY-RUN：未写盘（加 --apply 刷新索引 stat）")
        return 0

    idx = os.path.join(repo, ".git", "index")
    bak = idx + ".bak-statclean-" + time.strftime("%Y%m%d-%H%M%S")
    shutil.copy2(idx, bak)
    print("[statclean] 索引备份：%s" % bak)

    listf = os.path.join(tempfile.gettempdir(),
                         "statclean_%s.txt" % time.strftime("%Y%m%d-%H%M%S"))
    with open(listf, "wb") as f:
        f.write(b"\0".join(p.encode("utf-8", "surrogateescape") for p in fake) + b"\0")
    r = _git(repo, "add", "--pathspec-from-file=" + listf, "--pathspec-file-nul")
    if r.returncode != 0:
        msg = r.stderr.decode("utf-8", "replace").strip()
        if "ignored by one of your .gitignore files" in msg:
            skipped = [ln.strip() for ln in msg.splitlines()[1:]
                       if ln.strip() and not ln.startswith(("hint:", "The following"))]
            print("[statclean] 跳过 %d 条被 .gitignore 命中的路径（不算失败）：%s"
                  % (len(skipped), skipped[:5]))
        else:
            print("[statclean] git add 失败 rc=%d：%s"
                  % (r.returncode, msg.splitlines()[0] if msg else ""))
            print("[statclean] 可用备份回滚索引：%s" % bak)
            return 1

    cached = [p for p in _git(repo, "diff", "--cached", "--name-only", "-z").stdout
              .decode("utf-8", "surrogateescape").split("\0") if p]
    if cached:
        print("[statclean] 意外进暂存 %d 条 → reset 并中止" % len(cached))
        subprocess.run(["git", "-C", repo, "reset", "-q", "--"] + cached, check=False)
        return 1

    real_after = _real_diff(repo)
    same = real_after == real
    print("[statclean] 真差异前后一致=%s（%d → %d）" % (same, len(real), len(real_after)))
    print("[statclean] worktree-M 现在 = %d" % len(_status_modified(repo)))
    if not same:
        print("[statclean] 真差异集合变化 → 请用备份回滚索引：%s" % bak)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
