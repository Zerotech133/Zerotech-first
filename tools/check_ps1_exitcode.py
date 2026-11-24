#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""check_ps1_exitcode.py — 静态检查 .ps1 里「退出码采集会失效」的写法。

背景（2026-11-24 green-audit-1124 / t4）
--------------------------------------
本机有 12 个计划任务脚本连续数周记录 `rc=`（空）却一直是绿灯。根因不是业务失败，而是
采集写法本身拿不到退出码。本轮实测（PowerShell 5.1.26100.9818，python 3.11.9）：

    & $py -X utf8 $s 1> $o 2> $e      → 返回耗时 ~10ms（python 实际睡了 1.0s 也没等）
                                        $LASTEXITCODE = $null，$o/$e = 0 字节   ✗危险
    & $py -X utf8 $s *> $o            → 同上                                    ✗危险
    & $py -X utf8 $s 1>> $f 2>> $f    → 同上                                    ✗危险
    & cmd /c exit 5 1> $o 2> $e       → 正常拿到 5（cmd 会被等待）              —— 但 python 不会
    & $py ...  2>&1 | Out-Null        → 耗时 1239ms，$LASTEXITCODE = 7           ✓安全（管道强制等待）
    & $py ... 2>&1 | Out-File $log    → 耗时 1105ms，rc=7，文件 9 字节           ✓安全
    Start-Process ... -Wait -PassThru → $proc.ExitCode 恒为 Int32               ✓安全

一句话：**只有「下游有管道消费输出」或 Start-Process -Wait，PowerShell 5.1 才会等
python.exe 结束**；裸调用、变量捕获、`1>`/`2>`/`*>`/`>>` 文件重定向、`2>$null`、`> $null`
都会立刻返回，于是 $LASTEXITCODE 为空，或者残留上一条命令的值（更坏：有值但是错的）。

本检查器实现的是**与 Lead 校准一致的闸门判据**（危险 = 文件重定向 + $LASTEXITCODE），
故意不把 `2>$null` / 无管道的裸调用 纳入默认闸门 —— 那两类在本机同样失效，但存量面太大，
作为 `--strict` 的 FYI 单独报告，由人决定是否治理。

判据（calibrated，默认）
-----------------------
一条**语句**（含反引号续行）里同时满足：
  1) 出现调用运算符 `& <命令>`；
  2) 出现把某个流重定向到**文件**的写法：`1>` `2>` `*>` `1>>` `2>>` `*>>`，
     且目标不是 `$null`，也不是 `&1` / `&2`（那是流合并，不是文件）；
  3) 该语句结束行之后 5 行内（含语句自身）出现 `$LASTEXITCODE`。
满足即报。

为什么不能用 grep
-----------------
注释里写着同样文字的脚本会被误报（2026-11-24 实测：daily_ops.ps1 唯一「命中」是注释）。
所以本文件先做**逐行词法掩码**（把注释、单/双引号字符串内容、here-string 内容、块注释
替换为空格，保留长度与行号），再只在掩码文本上匹配；报错时回显原始行文本。

用法
----
    python tools/check_ps1_exitcode.py                    # 扫 git 仓根下所有 *.ps1
    python tools/check_ps1_exitcode.py --staged            # 只扫本次暂存的 *.ps1（pre-commit 用）
    python tools/check_ps1_exitcode.py --all --strict      # 全量 + 附加 FYI 类
    python tools/check_ps1_exitcode.py --root C:\\项目 --json out.json
    python tools/check_ps1_exitcode.py some/dir            # 指定目录/文件

退出码：0 = 干净；1 = 有命中（calibrated）；2 = 用法/内部错误。
`--strict` 的 FYI 不影响退出码，只有 `--strict=block` 才计入。

作者：guard（green-audit-1124 / t4）；口径校准：Lead 三次迭代 + 本文件实测矩阵。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import stat
import subprocess
import sys

# ---------------------------------------------------------------- 判据（与 Lead 校准一致）

# `& cmd` / `&$py` / `; & $x` / `{ & $x`，但不匹配 `2>&1`（`&` 前是 `>`）也不匹配 `&&`
CALL_RE = re.compile(r"(?:^|[\s;(])&\s*\S")

# 重定向到文件；排除 `$null`（丢弃）与 `&1`/`&2`（流合并）
REDIR_TO_FILE_RE = re.compile(
    r"(?:^|\s)(?:1>>|2>>|\*>>|1>|2>|\*>)\s*(?!\$null\b|&[12]\b)(\S+)"
)

LASTEXIT_RE = re.compile(r"\$LASTEXITCODE", re.IGNORECASE)

# --strict 专用（不进口径闸门）
REDIR_TO_NULL_RE = re.compile(r"(?:^|\s)(?:1>>|2>>|\*>>|1>|2>|\*>)\s*\$null\b", re.IGNORECASE)
PIPE_RE = re.compile(r"\|")

# 扫描排除：路径里任一段命中即整棵剪掉
EXCLUDE_DIRS = {".git", ".worktrees", "_archive", "node_modules", "__pycache__", ".venv", "venv"}
# 文件名命中即跳过（备份件不参与闸门）
EXCLUDE_NAME_RE = re.compile(r"(?:^|[-_.])bak(?:[-_.]|$)", re.IGNORECASE)

RC_WINDOW = 5          # 语句结束行之后再看 5 行
MAX_CONTINUATION = 10  # 反引号续行最多拼 10 行，防跑飞
MAX_REPORT = 200       # 控制台最多逐条打印多少命中


# ---------------------------------------------------------------- 词法掩码

def mask_lines(lines):
    """逐行做**双层**掩码，行数与行长不变：

    - code 层：注释、单/双引号字符串内容、here-string 内容全部抹成空格 —— 用于判
      `& <命令>` 与文件重定向，避免「字符串/注释里写着 `& py 1> f`」被误报。
    - rc 层：只抹注释与**单引号**字符串（含 `@'...'@`），保留**双引号**字符串内容 ——
      因为 `"rc=$LASTEXITCODE"` 是真实插值读取，抹掉就会漏报
      （2026-11-24 实测：ops/run_hq_daily.ps1 第 25 行就是这样，首版掩码漏了它）。

    返回 (code_lines, rc_lines)。
    """
    code, rc = [], []
    state = "code"  # code | bcomment | hsq | hdq
    for raw in lines:
        c, r, state = _mask_line(raw, state)
        code.append(c)
        rc.append(r)
    return code, rc


def _mask_line(raw, state):
    n = len(raw)
    buf_code = [" "] * n
    buf_rc = [" "] * n
    i = 0

    if state == "bcomment":
        idx = raw.find("#>")
        if idx < 0:
            return "".join(buf_code), "".join(buf_rc), "bcomment"
        i = idx + 2
        state = "code"
    elif state in ("hsq", "hdq"):
        term = "'@" if state == "hsq" else '"@'
        stripped = raw.lstrip()
        if stripped.startswith(term):
            i = len(raw) - len(stripped) + 2
            state = "code"
        else:
            if state == "hdq":  # 双引号 here-string 会插值 → rc 层保留内容
                for k in range(n):
                    buf_rc[k] = raw[k]
            return "".join(buf_code), "".join(buf_rc), state

    while i < n:
        ch = raw[i]

        if ch == "`":  # 转义：吃掉下一个字符（不参与结构判定），但保留反引号本身
            buf_code[i] = buf_rc[i] = ch  # 行尾反引号是续行标记，mask 后必须还在
            if i + 1 < n:
                i += 2
            else:
                i += 1
            continue

        if ch == "<" and i + 1 < n and raw[i + 1] == "#":
            idx = raw.find("#>", i + 2)
            if idx < 0:
                return "".join(buf_code), "".join(buf_rc), "bcomment"
            i = idx + 2
            continue

        if ch == "#":
            # 注释起点：行首，或前一字符是空白/分隔符；`C:\a#b.log` 里的 # 不算注释
            if i == 0 or raw[i - 1] in " \t;(){}|,":
                break
            buf_code[i] = ch
            buf_rc[i] = ch
            i += 1
            continue

        if ch == "@" and i + 1 < n and raw[i + 1] in "'\"" and raw[i + 2:].strip() == "":
            # here-string 起始（`@"` / `@'` 必须是本行最后两个非空白字符）
            buf_code[i] = "@"
            buf_rc[i] = "@"
            return "".join(buf_code), "".join(buf_rc), ("hsq" if raw[i + 1] == "'" else "hdq")

        if ch == "'":
            j = i + 1
            while j < n:
                if raw[j] == "'":
                    if j + 1 < n and raw[j + 1] == "'":
                        j += 2
                        continue
                    break
                j += 1
            buf_code[i] = buf_rc[i] = "'"
            if j < n:
                buf_code[j] = buf_rc[j] = "'"
                i = j + 1
            else:
                i = j
            continue

        if ch == '"':
            j = i + 1
            while j < n:
                if raw[j] == "`":
                    j += 2
                    continue
                if raw[j] == '"':
                    if j + 1 < n and raw[j + 1] == '"':
                        j += 2
                        continue
                    break
                j += 1
            buf_code[i] = buf_rc[i] = '"'
            for k in range(i + 1, min(j, n)):
                buf_rc[k] = raw[k]  # 双引号串内容会插值 → rc 层保留
            if j < n:
                buf_code[j] = buf_rc[j] = '"'
                i = j + 1
            else:
                i = j
            continue

        buf_code[i] = ch
        buf_rc[i] = ch
        i += 1

    return "".join(buf_code), "".join(buf_rc), "code"


# ---------------------------------------------------------------- 单文件分析

def read_text(path):
    with open(path, "rb") as f:
        data = f.read()
    for enc in ("utf-8-sig", "utf-8", "gbk"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", "replace")


def analyse_text(text, relpath="<memory>", strict=False):
    """返回 [{'line', 'text', 'targets', 'rc_line', 'kind'}]。"""
    raw_lines = text.splitlines()
    code_lines, rc_lines = mask_lines(raw_lines)
    hits = []
    n = len(code_lines)
    i = 0
    while i < n:
        m = code_lines[i]
        if not CALL_RE.search(m):
            i += 1
            continue

        # 逻辑语句：反引号续行拼接
        end = i
        while (end < n and code_lines[end].rstrip().endswith("`")
               and end + 1 < n and end - i < MAX_CONTINUATION):
            end += 1

        stmt = " ".join(code_lines[i:end + 1])
        redir = REDIR_TO_FILE_RE.search(stmt)
        window_end = min(end + RC_WINDOW, n - 1)
        rc_line = None
        for k in range(i, window_end + 1):
            if LASTEXIT_RE.search(rc_lines[k]):  # 双引号串里的插值也算真实读取
                rc_line = k
                break

        if redir and rc_line is not None:
            targets = [t.strip("'\"") for t in REDIR_TO_FILE_RE.findall(stmt)]
            hits.append({
                "file": relpath,
                "line": i + 1,
                "text": raw_lines[i].strip(),
                "targets": targets,
                "rc_line": rc_line + 1,
                "kind": "file-redirect",
            })
        elif strict:
            pitfall = None
            if REDIR_TO_NULL_RE.search(stmt) and rc_line is not None:
                pitfall = "redirect-null"
            elif rc_line is not None and not PIPE_RE.search(stmt) and _refs_python(stmt):
                pitfall = "pipeless-python"
            if pitfall:
                hits.append({
                    "file": relpath,
                    "line": i + 1,
                    "text": raw_lines[i].strip(),
                    "targets": [],
                    "rc_line": rc_line + 1,
                    "kind": pitfall,
                })
        i = end + 1
    return hits


def _refs_python(stmt):
    """语句里被调的进程是否像 python/pythonw/py（用于 strict 的 FYI 类）。"""
    tok = CALL_RE.split(stmt, maxsplit=1)
    tail = tok[-1].strip() if tok else ""
    return bool(re.search(r"(?:^|[\\/'\"])(?:python[\d.]*w?|py)(?:\.exe)?\b", tail, re.IGNORECASE))


# ---------------------------------------------------------------- 文件发现

def _is_reparse(path):
    r"""Junction / symlink 判定（Windows reparse point）。

    2026-11-24 实测：`C:\项目\老田的AI助手\zerobound-kg` 是指向 `C:\项目\zerobound-kg` 的
    Junction，两边 sha256 相同。默认不穿 reparse point：否则同一个文件被数两遍，更糟的是
    环形 Junction 会让 os.walk 无限递归、pre-commit 直接挂死。
    """
    try:
        st = os.stat(path, follow_symlinks=False)
    except OSError:
        return True
    if os.path.islink(path):
        return True
    attrs = getattr(st, "st_file_attributes", 0)
    return bool(attrs & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400))


def iter_ps1(roots, follow_junctions=False):
    for root in roots:
        if os.path.isfile(root):
            if root.lower().endswith(".ps1") and not EXCLUDE_NAME_RE.search(os.path.basename(root)):
                yield root
            continue
        for dirpath, dirnames, filenames in os.walk(root):
            keep = []
            for d in dirnames:
                if d.lower() in EXCLUDE_DIRS:
                    continue
                if EXCLUDE_NAME_RE.search(d):  # `sub.bak-20261124-green/` 这类备份目录整棵剪掉
                    continue
                if not follow_junctions and _is_reparse(os.path.join(dirpath, d)):
                    continue
                keep.append(d)
            dirnames[:] = keep
            for name in filenames:
                if not name.lower().endswith(".ps1"):
                    continue
                if EXCLUDE_NAME_RE.search(name):
                    continue
                yield os.path.join(dirpath, name)


def git_root(start=None):
    try:
        r = subprocess.run(["git", "-C", start or os.getcwd(), "rev-parse", "--show-toplevel"],
                           capture_output=True, text=True, stdin=subprocess.DEVNULL)
        if r.returncode == 0:
            return r.stdout.strip()
    except OSError:
        pass
    return None


def staged_ps1(root):
    """本次暂存的 *.ps1（相对 root 的绝对路径）；无 git 或无暂存时返回 []。"""
    try:
        r = subprocess.run(
            ["git", "-C", root, "diff", "--cached", "--name-only", "--diff-filter=ACMR", "-z"],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            stdin=subprocess.DEVNULL)
    except OSError:
        return []
    if r.returncode != 0:
        return []
    paths = []
    for rel in (r.stdout or "").split("\0"):
        rel = rel.strip()
        if not rel or not rel.lower().endswith(".ps1"):
            continue
        base = os.path.basename(rel)
        if EXCLUDE_NAME_RE.search(base):
            continue
        if any(part.lower() in EXCLUDE_DIRS for part in rel.replace("\\", "/").split("/")):
            continue
        paths.append(os.path.join(root, rel))
    return paths


# ---------------------------------------------------------------- 输出

FIX_HINT = """\
修法（2026-11-24 实测有效，改 12 次的同一形态）：
    改前：& $exe -X utf8 $script @args 1> $out 2> $err
          $rc = $LASTEXITCODE
    改后：$proc = Start-Process -FilePath $exe `
              -ArgumentList @('-X','utf8',$script) + $args `
              -NoNewWindow -Wait -PassThru `
              -RedirectStandardOutput $out -RedirectStandardError $err
          $rc = $proc.ExitCode
  要点：Start-Process -Wait 会真的等进程结束，$proc.ExitCode 恒为 Int32；
        写文件也照旧，但这次 out/err 里有内容、rc 有数字。
  另一条同样有效的写法（管道强制等待）：& $exe ... 2>&1 | Out-File $log -Encoding utf8
"""


def render_text(report, show_hits=MAX_REPORT):
    lines = []
    shown = 0
    for h in report["hits"]:
        shown += 1
        if shown > show_hits:
            break
        lines.append("%s:%d: %s" % (h["file"], h["line"], h["text"]))
        if h["targets"]:
            lines.append("    → 重定向目标: %s ；$LASTEXITCODE 在第 %d 行" % (" / ".join(h["targets"]), h["rc_line"]))
        else:
            lines.append("    → [%s] $LASTEXITCODE 在第 %d 行" % (h["kind"], h["rc_line"]))
    if len(report["hits"]) > show_hits:
        lines.append("... 另有 %d 处未逐条列出（用 --json 取全量）" % (len(report["hits"]) - show_hits))
    return "\n".join(lines)


# ---------------------------------------------------------------- main

def main(argv=None):
    ap = argparse.ArgumentParser(description="扫 .ps1 里会失效的退出码采集写法（文件重定向 + $LASTEXITCODE）")
    ap.add_argument("paths", nargs="*", help="要扫描的文件/目录；默认用 --root")
    ap.add_argument("--root", default=None, help="扫描根（默认取 git 仓根，取不到用当前目录）")
    ap.add_argument("--staged", action="store_true", help="只检查本次暂存的 *.ps1（pre-commit 用）")
    ap.add_argument("--all", action="store_true", help="扫全量（默认行为，保留此开关便于阅读）")
    ap.add_argument("--strict", nargs="?", const="fyi", default=None, choices=["fyi", "block"],
                    help="附加 $null 重定向 / 无管道裸调 python 的检查；fyi 不影响退出码，block 计入")
    ap.add_argument("--json", default=None, help="把结果写到这个 JSON 文件（- 表示 stdout）")
    ap.add_argument("--follow-junctions", action="store_true",
                    help="穿透 Junction/符号链接（默认不穿：避免同一文件数两遍、避免环形链接挂死）")
    ap.add_argument("--quiet", action="store_true", help="只打印汇总")
    args = ap.parse_args(argv)

    root = args.root or git_root() or os.getcwd()
    root = os.path.abspath(root)

    if args.staged:
        files = staged_ps1(root)
        mode = "staged"
    else:
        roots = [os.path.abspath(p) for p in args.paths] if args.paths else [root]
        files = sorted(set(iter_ps1(roots, follow_junctions=args.follow_junctions)))
        mode = "all"

    strict_block = (args.strict == "block")
    hits, errors = [], []
    for path in files:
        rel = os.path.relpath(path, root) if os.path.isabs(path) and path.startswith(root) else path
        try:
            text = read_text(path)
        except OSError as e:
            errors.append("%s: %s" % (rel, e))
            continue
        for h in analyse_text(text, rel.replace("\\", "/"), strict=bool(args.strict)):
            if h["kind"] != "file-redirect" and not strict_block:
                h["severity"] = "fyi"
            hits.append(h)

    blocking = [h for h in hits if h.get("severity") != "fyi"]
    report = {
        "mode": mode,
        "root": root,
        "scanned": len(files),
        "hit_count": len(blocking),
        "fyi_count": len(hits) - len(blocking),
        "hit_files": sorted({h["file"] for h in blocking}),
        "hits": hits,
        "errors": errors,
    }

    if args.json:
        blob = json.dumps(report, ensure_ascii=False, indent=2)
        if args.json == "-":
            sys.stdout.write(blob + "\n")
        else:
            with open(args.json, "w", encoding="utf-8") as f:
                f.write(blob + "\n")

    if not args.quiet and blocking:
        print(render_text(report))
        print()
    if report["fyi_count"]:
        print("[ps1-exitcode-guard] 另有 %d 处 --strict FYI（$null 重定向 / 无管道裸调 python，本机实测同样拿不到 rc）"
              % report["fyi_count"])
    if errors:
        for e in errors:
            print("[ps1-exitcode-guard] 读取失败: %s" % e, file=sys.stderr)

    print("[ps1-exitcode-guard] mode=%s 扫描 %d 个 .ps1，命中 %d 处 / %d 个文件%s"
          % (mode, report["scanned"], report["hit_count"], len(report["hit_files"]),
             ("，FYI %d 处" % report["fyi_count"]) if report["fyi_count"] else ""))

    if blocking:
        print()
        print(FIX_HINT, end="")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
