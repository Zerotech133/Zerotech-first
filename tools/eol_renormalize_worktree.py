# -*- coding: utf-8 -*-
"""eol_renormalize_worktree.py — 把工作区里"仅 EOL 不同"的文件按 blob（LF）重写，为 autocrlf=false 收口。

为什么需要这一步
    .gitattributes 声明 `text eol=lf`，但历史工具把大量文件写成了 CRLF；现在之所以
    `git status` 看着干净，是因为 core.autocrlf=true 在比较时做了归一化。
    一旦把 core.autocrlf 设为 false，这些 CRLF 工作区会立刻变成 3000+ 条"真改动"。
    所以正确顺序是：先把**仅 EOL 不同**的文件按 blob 重写（等价 LF），再关归一化。

安全边界
    · 只处理 "worktree 与 blob 逐字节不同、但去掉 CR 后完全相同" 的文件（EOL-only 漂移）；
    · 真实内容差异（git diff 里的那批）一律跳过，绝不 checkout；
    · 默认 dry-run；--apply 才写；写的是 blob 字节（LF），语义零变化；
    · 用 `git cat-file --batch` 单进程取 blob，避免 N 次子进程。

回滚
    把 core.autocrlf 改回原值后，对同一份清单再 `git checkout --` 一次即可恢复 CRLF 版本。
    清单落在 %TEMP%\\eol_renorm_list.txt（NUL 分隔）。
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_REPO = os.path.dirname(HERE)


def git(repo, *args, data=None):
    # 传 data 时 stdin 走管道；否则显式 DEVNULL——pytest 捕获期继承失效句柄会 WinError 6
    kwargs = {"input": data} if data is not None else {"stdin": subprocess.DEVNULL}
    return subprocess.run(["git", "-C", repo, *args], capture_output=True, **kwargs)


def tracked_files(repo: str) -> list[str]:
    raw = git(repo, "ls-files", "-z").stdout
    return [p for p in raw.decode("utf-8", "surrogateescape").split("\0") if p]


def real_diff(repo: str) -> set[str]:
    raw = git(repo, "diff", "--name-only", "-z").stdout
    return {p for p in raw.decode("utf-8", "surrogateescape").split("\0") if p}


def blob_map(repo: str, paths: list[str]) -> dict[str, bytes]:
    """一次 cat-file --batch 取全部 blob 内容。"""
    if not paths:
        return {}
    payload = ("\n".join("HEAD:" + p for p in paths) + "\n").encode("utf-8", "surrogateescape")
    out = git(repo, "cat-file", "--batch", data=payload).stdout
    blobs: dict[str, bytes] = {}
    i = 0
    order = paths
    idx = 0
    while idx < len(order):
        nl = out.find(b"\n", i)
        if nl < 0:
            break
        header = out[i:nl]
        i = nl + 1
        parts = header.split(b" ")
        if len(parts) >= 3 and parts[1] == b"blob":
            size = int(parts[2])
            blobs[order[idx]] = out[i:i + size]
            i += size + 1
        idx += 1
    return blobs


def forced_crlf(repo: str, paths: list[str]) -> set[str]:
    """返回 .gitattributes 声明 eol=crlf 的路径集合（这些不能按 blob 直写，必须走 filters）。"""
    if not paths:
        return set()
    payload = b"\0".join(p.encode("utf-8", "surrogateescape") for p in paths) + b"\0"
    out = git(repo, "check-attr", "--stdin", "-z", "eol", data=payload).stdout
    parts = out.split(b"\0")
    forced = set()
    for i in range(0, len(parts) - 2, 3):
        path = parts[i].decode("utf-8", "surrogateescape")
        value = parts[i + 2].decode("utf-8", "replace").strip()
        if value == "crlf":
            forced.add(path)
    return forced


def smudged(repo: str, path: str) -> bytes | None:
    """用 git 自己的 filter（含 .gitattributes 的 eol=crlf）生成工作区应有字节。"""
    r = git(repo, "cat-file", "--filters", "--path=" + path, "HEAD:" + path)
    return r.stdout if r.returncode == 0 else None


def classify(repo: str):
    files = tracked_files(repo)
    real = real_diff(repo)
    blobs = blob_map(repo, files)
    eol_only, real_diff_bytes, missing = [], [], []
    for p in files:
        full = os.path.join(repo, p)
        if not os.path.isfile(full):
            missing.append(p)
            continue
        blob = blobs.get(p)
        if blob is None:
            missing.append(p)
            continue
        try:
            wt = open(full, "rb").read()
        except OSError:
            missing.append(p)
            continue
        if wt == blob:
            continue
        if wt.replace(b"\r\n", b"\n") == blob.replace(b"\r\n", b"\n"):
            eol_only.append(p)
        else:
            real_diff_bytes.append(p)
    return files, real, eol_only, real_diff_bytes, missing


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="按 blob 重写仅 EOL 漂移的工作区文件")
    ap.add_argument("--repo", default=DEFAULT_REPO)
    ap.add_argument("--apply", action="store_true", help="落盘（默认 dry-run）")
    args = ap.parse_args(argv)
    repo = os.path.abspath(args.repo)

    files, real, eol_only, real_bytes, missing = classify(repo)
    print("[eol] repo=%s" % repo)
    print("[eol] 已跟踪文件=%d | git diff 真差异=%d | 字节级真差异=%d | 仅 EOL 漂移=%d | 缺失=%d"
          % (len(files), len(real), len(real_bytes), len(eol_only), len(missing)))
    overlap = sorted(set(eol_only) & real)
    print("[eol] 仅-EOL 集合 与 git diff 集合 交集=%d（必须为 0，否则跳过这些文件）"
          % len(overlap))
    for p in eol_only[:5]:
        full = os.path.join(repo, p)
        n = open(full, "rb").read().count(b"\r\n")
        print("       %-60s 工作区 CRLF=%d 行" % (p, n))

    listf = os.path.join(tempfile.gettempdir(), "eol_renorm_list.txt")
    safe = [p for p in eol_only if p not in real]
    # eol=crlf 例外：这些文件工作区本就该是 CRLF，按 blob 直写会写错（实测把 nginx.conf 写成 LF，
    # 导致结构校验 2 个用例红）。例外单独走 git filters 生成，绝不并入 safe。
    forced = forced_crlf(repo, safe)
    safe = [p for p in safe if p not in forced]
    print("[eol] eol=crlf 例外=%d（走 filters，不按 blob 直写）| 按 blob 重写=%d"
          % (len(forced), len(safe)))
    for p in sorted(forced)[:5]:
        print("       例外: %s" % p)
    with open(listf, "wb") as f:
        f.write(b"\0".join(p.encode("utf-8", "surrogateescape") for p in safe) + b"\0")
    print("[eol] 待重写清单: %s（%d 条）" % (listf, len(safe)))

    if not args.apply:
        print("[eol] DRY-RUN：未写盘")
        return 0

    # 直接写 blob 字节（LF），不走 git checkout：checkout 的 pathspec 在含非 ASCII 文件名时
    # 会因 pathspec 编码不匹配而整体失败（实测 2026-11-21：中文名文件 did not match）。
    blobs = blob_map(repo, safe)
    written, failed, mismatched = 0, [], []
    for p in safe:
        blob = blobs.get(p)
        if blob is None:
            failed.append(p)
            continue
        full = os.path.join(repo, p)
        try:
            with open(full, "wb") as f:
                f.write(blob)
            written += 1
        except OSError as e:
            failed.append("%s (%s)" % (p, e))
    for p in safe:
        blob = blobs.get(p)
        if blob is None:
            continue
        try:
            if open(os.path.join(repo, p), "rb").read() != blob:
                mismatched.append(p)
        except OSError:
            mismatched.append(p)

    # 例外文件：按 filters 生成（CRLF 保持 CRLF），同样回读校验
    fixed = 0
    for p in sorted(forced):
        want = smudged(repo, p)
        if want is None:
            failed.append("%s (filters 生成失败)" % p)
            continue
        full = os.path.join(repo, p)
        try:
            if open(full, "rb").read() != want:
                mode = os.stat(full).st_mode
                os.chmod(full, 0o666)
                with open(full, "wb") as f:
                    f.write(want)
                os.chmod(full, mode)
            fixed += 1
            if open(full, "rb").read() != want:
                mismatched.append(p)
        except OSError as e:
            failed.append("%s (%s)" % (p, e))

    print("[eol] 已重写 %d 个文件；例外按 filters 校正 %d 个；失败 %d；回读不一致 %d"
          % (written, fixed, len(failed), len(mismatched)))

    # 写完必须刷索引 stat：否则 git status 仍按过期 stat 报 M（实测 --refresh 无效、git add 有效）。
    # 这些路径内容与 blob 等价，add 不会产生暂存差异；若有差异说明误改了真内容 → reset 并报错。
    allf = os.path.join(tempfile.gettempdir(), "eol_renorm_all.txt")
    with open(allf, "wb") as f:
        f.write(b"\0".join(p.encode("utf-8", "surrogateescape")
                           for p in (safe + sorted(forced))) + b"\0")
    git(repo, "add", "--pathspec-from-file=" + allf, "--pathspec-file-nul")
    staged = [p for p in git(repo, "diff", "--cached", "--name-only", "-z").stdout
              .decode("utf-8", "surrogateescape").split("\0") if p]
    print("[eol] 索引 stat 刷新后意外进暂存: %d" % len(staged))
    if staged:
        subprocess.run(["git", "-C", repo, "reset", "-q", "--"] + staged,
                       check=False, stdin=subprocess.DEVNULL)
        failed.append("暂存区意外变更（已 reset）：%s" % staged[:3])
    for p in failed[:5]:
        print("       失败:", p)
    for p in mismatched[:5]:
        print("       不一致:", p)
    return 0 if not failed and not mismatched else 1


if __name__ == "__main__":
    sys.exit(main())
