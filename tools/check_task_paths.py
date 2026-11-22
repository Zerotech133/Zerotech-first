# -*- coding: utf-8 -*-
"""目录迁移后检查清单（通用）：一次性找出所有受影响的 Windows 计划任务。

背景（2026-11-20 T82 实测）：仓库从 `C:\\aios` 迁到 `C:\\项目\\老田的AI助手` 后，
`C:\\aios` 只用 junction 顶着，**344 个非 Microsoft 任务里有 217 个（63%）的动作路径
仍是 `C:\\aios\\...`** —— 它们现在能跑，是因为 junction 还活着；哪天 junction 被删，
这 217 个任务会同时静默失效。这个脚本就是用来在迁移前后各跑一次的工具。

用法
  python tools/check_task_paths.py                       # 默认：C:\\aios → C:\\项目
  python tools/check_task_paths.py --junction-root C:\\aios --search-root C:\\项目
  python tools/check_task_paths.py --csv out.csv --json out.json --quiet
退出码
  0 = 没有"不存在"的路径；1 = 有坏路径（可直接接进 CI / 迁移流程做门禁）
"""
from __future__ import annotations

import argparse
import csv
import difflib
import json
import os
import re
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path

PATH_RE = re.compile(r'([A-Za-z]:\\[^\s"]+\.(?:ps1|py|exe|vbs|cmd|bat))', re.I)
SYSTEM_EXES = {"powershell.exe", "pwsh.exe", "cmd.exe", "wscript.exe", "cscript.exe",
               "python.exe", "pythonw.exe", "mshta.exe", "schtasks.exe"}
PRUNE = {".git", "node_modules", "__pycache__", ".venvs", "venv", ".venv", ".worktrees",
         "site-packages", ".mypy_cache", ".pytest_cache", "dist", "build"}

PS = r"""
$ErrorActionPreference='SilentlyContinue'
$out = @()
foreach ($t in Get-ScheduledTask) {
  if ($t.TaskPath -like '\Microsoft\*') { continue }
  $i = Get-ScheduledTaskInfo -TaskName $t.TaskName -TaskPath $t.TaskPath
  $acts = @()
  foreach ($a in $t.Actions) { $acts += [pscustomobject]@{ exec=[string]$a.Execute; args=[string]$a.Arguments; wd=[string]$a.WorkingDirectory } }
  $out += [pscustomobject]@{
    name=[string]$t.TaskName; path=[string]$t.TaskPath; state=[string]$t.State
    lastRun=if($i.LastRunTime){$i.LastRunTime.ToString('yyyy-MM-ddTHH:mm:ss')}else{''}
    lastResult=$i.LastTaskResult
    nextRun=if($i.NextRunTime){$i.NextRunTime.ToString('yyyy-MM-ddTHH:mm:ss')}else{''}
    actions=$acts
  }
}
# PS 5.1 控制台是 ANSI/GBK，中文路径 pipe 给 Python 会乱码 → 写 UTF-8 文件
$out | ConvertTo-Json -Depth 6 -Compress | Out-File -FilePath $env:CTP_OUT -Encoding UTF8
"""


def load_tasks():
    fd, path = tempfile.mkstemp(suffix=".json")
    os.close(fd)
    env = dict(os.environ)
    env["CTP_OUT"] = path
    r = subprocess.run(["powershell", "-NoProfile", "-Command", PS],
                       capture_output=True, text=True, encoding="utf-8",
                       errors="replace", env=env)
    try:
        with open(path, encoding="utf-8-sig") as f:
            data = json.load(f)
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass
    if not data:
        raise SystemExit("PowerShell 未返回任务：%s" % (r.stderr or "")[:300])
    return data if isinstance(data, list) else [data]


def build_index(root):
    idx = {}
    stack = [root]
    while stack:
        cur = stack.pop()
        try:
            with os.scandir(cur) as it:
                for e in it:
                    try:
                        if e.is_dir(follow_symlinks=False):
                            if e.name.lower() in PRUNE:
                                continue
                            stack.append(e.path)
                        elif e.is_file(follow_symlinks=False):
                            idx.setdefault(e.name.lower(), []).append(e.path)
                    except OSError:
                        pass
        except OSError:
            pass
    return idx


def reparse_chain(path):
    p = Path(path)
    cur = Path(p.anchor)
    for part in p.parts[1:]:
        cur = cur / part
        try:
            st = cur.lstat()
        except OSError:
            return None
        if getattr(st, "st_file_attributes", 0) & 0x400:
            try:
                return [str(cur), os.readlink(str(cur))]
            except OSError:
                return [str(cur), "?"]
    return None


def find_suspect(missing, idx):
    name = os.path.basename(missing).lower()
    if name in idx:
        c = sorted(idx[name], key=len)
        return c[0], "同名文件（%d 处）" % len(c)
    stem = os.path.splitext(name)[0]
    pool = [k for k in idx if stem[:6] in k or
            difflib.SequenceMatcher(None, stem, os.path.splitext(k)[0]).ratio() > 0.75]
    if pool:
        best = difflib.get_close_matches(stem, pool, n=1, cutoff=0.7)
        if best:
            c = sorted(idx[best[0]], key=len)
            return c[0], "近似名 %s（相似度 %.2f）" % (
                best[0], difflib.SequenceMatcher(
                    None, stem, os.path.splitext(best[0])[0]).ratio())
    return None, "找不到同名或近似文件"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="计划任务动作路径审计（目录迁移后检查）")
    ap.add_argument("--junction-root", default="C:\\aios",
                    help="旧的（junction）根路径，命中即标记为'迁移会断'")
    ap.add_argument("--search-root", default="C:\\项目",
                    help="找疑似替代文件时搜索的根目录")
    ap.add_argument("--csv", default="")
    ap.add_argument("--json", default="")
    ap.add_argument("--quiet", action="store_true")
    ap.add_argument("--no-index", action="store_true",
                    help="跳过文件索引（只判存在性，不找疑似目标，快）")
    args = ap.parse_args(argv)

    def say(*a):
        if not args.quiet:
            print(*a, flush=True)

    tasks = load_tasks()
    say("非 Microsoft 任务 = %d 个" % len(tasks))
    idx = {} if args.no_index else build_index(args.search_root)
    if idx:
        say("文件索引 = %d basename / %d 路径" %
            (len(idx), sum(len(v) for v in idx.values())))

    jr = args.junction_root.rstrip("\\").lower() + "\\"
    rows = []
    for t in tasks:
        paths = []
        for a in t.get("actions") or []:
            blob = " ".join(str(a.get(k) or "") for k in ("exec", "args", "wd"))
            for m in PATH_RE.finditer(blob):
                p = m.group(1).replace("/", "\\")
                if os.path.basename(p).lower() in SYSTEM_EXES:
                    continue
                if p not in paths:
                    paths.append(p)
        per = []
        for p in paths:
            exists = os.path.exists(p)
            junc = reparse_chain(p)
            via = p.lower().startswith(jr)
            item = {"path": p, "exists": exists, "via_junction_root": via,
                    "reparse": junc}
            if exists:
                item["status"] = "OK_VIA_JUNCTION" if (via or junc) else "OK"
            else:
                cand, how = find_suspect(p, idx) if idx else (None, "未搜索")
                item["status"] = "MISSING_FIXABLE" if cand else "MISSING_MANUAL"
                item["suspect"], item["match"] = cand, how
            per.append(item)
        st = {i["status"] for i in per}
        verdict = ("NO_FILE_PATH" if not per else
                   "BROKEN_MANUAL" if "MISSING_MANUAL" in st else
                   "BROKEN_FIXABLE" if "MISSING_FIXABLE" in st else
                   "OK_JUNCTION_BORROWED" if "OK_VIA_JUNCTION" in st else "OK")
        rows.append({"task": t["name"], "taskPath": t.get("path") or "\\",
                     "state": t.get("state"), "lastResult": t.get("lastResult"),
                     "lastRun": t.get("lastRun") or "", "nextRun": t.get("nextRun") or "",
                     "nPaths": len(per), "verdict": verdict, "per_path": per,
                     "paths": [i["path"] for i in per]})

    vc = Counter(r["verdict"] for r in rows)
    pc = Counter(i["status"] for r in rows for i in r["per_path"])
    say("\n=== 任务分类 ===")
    for k, v in vc.most_common():
        say("  %-24s %d" % (k, v))
    say("\n=== 路径分类（%d 条引用）===" % sum(pc.values()))
    for k, v in pc.most_common():
        say("  %-20s %d" % (k, v))
    junc_tasks = {r["task"] for r in rows
                  if any(i["status"] == "OK_VIA_JUNCTION" for i in r["per_path"])}
    say("\n依赖 %s 的任务 = %d 个（删掉这条 junction 就一起断）"
        % (args.junction_root, len(junc_tasks)))
    bad = [(r["task"], i) for r in rows for i in r["per_path"] if not i["exists"]]
    say("不存在的路径 = %d 条（涉及 %d 个任务）" % (len(bad), len({t for t, _ in bad})))
    for t, i in bad:
        say("  %-30s %-56s %s" % (t[:30], i["path"][-56:],
                                  ("→ " + (i.get("suspect") or "")) if i.get("suspect")
                                  else "→ （找不到）"))

    if args.csv:
        cols = ["task", "taskPath", "state", "lastResult", "lastRun", "nextRun",
                "nPaths", "verdict", "paths", "missing_paths", "suspects"]
        with open(args.csv, "w", encoding="utf-8-sig", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=cols)
            w.writeheader()
            for r in rows:
                w.writerow({
                    "task": r["task"], "taskPath": r["taskPath"], "state": r["state"],
                    "lastResult": r["lastResult"], "lastRun": r["lastRun"],
                    "nextRun": r["nextRun"], "nPaths": r["nPaths"],
                    "verdict": r["verdict"], "paths": " | ".join(r["paths"]),
                    "missing_paths": " | ".join(i["path"] for i in r["per_path"] if not i["exists"]),
                    "suspects": " | ".join("%s → %s" % (i["path"], i.get("suspect") or "无")
                                           for i in r["per_path"] if not i["exists"]),
                })
        say("\nCSV → %s" % args.csv)
    if args.json:
        Path(args.json).write_text(json.dumps(rows, ensure_ascii=False, indent=1),
                                   encoding="utf-8")
        say("JSON → %s" % args.json)
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main())
