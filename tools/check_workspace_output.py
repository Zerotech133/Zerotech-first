#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""判一张 kanban 卡「有没有产出」——给「止损」这类动作一个可机检的锚点。

## 为什么需要这个

2026-11-28 实测：AI1 在 21:28 对两张卡下了「工作区零落盘」的止损判断，
而实际 `deliverables/` 里有 9004 B 和 6725 B 的产出，`git status` 也能看到
两个 `??` 文件。判断是凭历史印象做的（「同形态 6 张全部跑满时限无产出」），
那个印象来自 11-27 模型坏掉那批，已经过期。

结果：两张实质完成 75%-80% 的卡被误杀，summary 里还留着未替换的 `%s`。

## 判据（三条全满足才允许判「零落盘」）

1. `find <workspace> -newer <task.started_at> -type f` → 空
2. `git status --porcelain -- <workspace>` → 空
3. 任务 body 里声明的输出文件路径 → 都不存在

**只要任一条有内容，就不许说「零落盘」**，改用「有产出但未完成」。

## 用法

    python tools/check_workspace_output.py --task-id t_aabb4611
    python tools/check_workspace_output.py --task-id t_aabb4611 --json

退出码：0 = 有产出 / 1 = 零落盘 / 2 = 参数或环境错
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import sqlite3
import subprocess
import sys
from pathlib import Path

KANBAN_DB = Path(os.environ.get("HERMES_HOME", r"C:\Users\t\.hermes")) / "kanban.db"

# 扫 workspace 时要跳过的目录（这些不是「产出」）
SKIP_DIRS = {
    ".git", "node_modules", "__pycache__", ".venvs", ".venv", "venv",
    ".worktrees", "site-packages", ".pytest_cache", ".mypy_cache",
    "data",  # 数据仓本身巨大，不算「这一轮产出」
}

MAX_FILES = 200  # 证据里最多列这么多文件


def _ts(v) -> float | None:
    if not v:
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _fmt(t: float | None) -> str:
    if not t:
        return "-"
    return datetime.datetime.fromtimestamp(t).strftime("%m-%d %H:%M:%S")


def load_task(task_id: str) -> dict:
    if not KANBAN_DB.is_file():
        raise SystemExit("kanban.db 不存在：%s" % KANBAN_DB)
    con = sqlite3.connect("file:%s?mode=ro" % KANBAN_DB.as_posix(), uri=True)
    con.row_factory = sqlite3.Row
    r = con.execute(
        """SELECT id,title,body,assignee,status,workspace_kind,workspace_path,
                  started_at,completed_at,worker_pid
           FROM tasks WHERE id=?""", (task_id,)
    ).fetchone()
    con.close()
    if not r:
        raise SystemExit("任务不存在：%s" % task_id)
    return dict(r)


def resolve_workspace(task: dict) -> Path | None:
    """workspace_path 可能为空（scratch），也可能带 dir: 前缀。"""
    wp = (task.get("workspace_path") or "").strip()
    if wp.startswith("dir:"):
        wp = wp[4:]
    if not wp:
        return None
    p = Path(wp)
    return p if p.is_dir() else None


def declared_outputs(body: str) -> list[str]:
    """从 body 里抽「声明的输出文件路径」。

    只认这几种明确写法（避免把正文里随便出现的路径都算进来）：
      · `deliverables/xxx.md`
      · 输出文件：`xxx`
      · 产物路径：`xxx`
      · 产出 `<path>`
    """
    pats = [
        r"`([^`\n]+\.(?:md|json|csv|parquet|txt|log|yaml|yml))`",
        r"(?:输出文件|产物路径|产出文件|交付物)\s*[:：]\s*`?([^\s`，。；、]+)`?",
        r"(?:写到|落盘到|保存到)\s*`?([^\s`，。；、]+)`?",
    ]
    out: list[str] = []
    for pat in pats:
        for m in re.finditer(pat, body or ""):
            v = m.group(1).strip()
            if not v or v.startswith(("http://", "https://")):
                continue
            if v not in out:
                out.append(v)
    return out


def is_shared_repo(ws: Path, git_items: list[str]) -> tuple[bool, str]:
    """判 workspace 是「任务专属目录」还是「共享大仓」。

    共享大仓的特征：① 有 .git ② git status 条目数 > 50（别人也在改）。
    2026-11-28 实测：本仓常驻几十到上百项他人未跟踪文件 + 891 条 status，
    这种 workspace 下「有新文件」「git status 非空」永远成立，等于没判据。
    """
    has_git = (ws / ".git").exists()
    if not has_git:
        return False, "非 git 目录 → 按专属目录处理"
    n = len(git_items)
    if n > 50:
        return True, "共享大仓（%d 条 git 改动，含他人未提交）→ ① ② 失效，只用 ③" % n
    return False, "git 仓但改动仅 %d 条 → 按专属目录处理" % n


def scan_new_files(ws: Path, since: float) -> list[str]:
    """判据 1：workspace 下比 started_at 新的文件。"""
    hits: list[str] = []
    for root, dirs, files in os.walk(ws):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for f in files:
            p = Path(root) / f
            try:
                if p.stat().st_mtime > since:
                    hits.append(str(p.relative_to(ws)).replace("\\", "/"))
                    if len(hits) >= MAX_FILES:
                        return hits
            except OSError:
                continue
    return hits


def scan_git_status(ws: Path) -> tuple[list[str], str]:
    """判据 2：git status --porcelain -- <ws>。返回 (条目, 说明)。"""
    try:
        r = subprocess.run(
            ["git", "-c", "core.quotepath=false", "status", "--porcelain", "--", str(ws)],
            cwd=str(ws if (ws / ".git").is_dir() else ws.parent),
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            stdin=subprocess.DEVNULL, timeout=60,
        )
    except Exception as e:  # noqa: BLE001
        return [], "git 调用失败：%s" % str(e)[:80]
    if r.returncode != 0:
        return [], "git rc=%d（可能不是 git 仓）：%s" % (r.returncode, (r.stderr or "")[:80])
    items = [l for l in (r.stdout or "").splitlines() if l.strip()]
    return items, "ok"


def scan_declared(ws: Path, decls: list[str]) -> list[str]:
    """判据 3：body 里声明的输出路径，哪些真实存在。"""
    found: list[str] = []
    for d in decls:
        d = d.replace("\\", "/")
        cands = [ws / d]
        # 也试 workspace 的父目录（很多任务写 ../deliverables/）
        if ws.parent:
            cands.append(ws.parent / d)
        for c in cands:
            try:
                if c.is_file():
                    found.append(str(c).replace("\\", "/"))
                    break
            except OSError:
                continue
    return found


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="判一张 kanban 卡有没有产出")
    ap.add_argument("--task-id", required=True)
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)

    task = load_task(a.task_id)
    started = _ts(task.get("started_at"))
    ws = resolve_workspace(task)

    res = {
        "task_id": a.task_id,
        "title": (task.get("title") or "")[:60],
        "status": task.get("status"),
        "assignee": task.get("assignee"),
        "workspace": str(ws) if ws else None,
        "started_at": _fmt(started),
        "has_output": False,
        "verdict": "",
        "criteria": {},
    }

    if ws is None:
        res["verdict"] = "无法判定：workspace 路径为空或不存在（scratch 模式）"
        res["criteria"]["0_workspace"] = {"ok": False, "why": "no workspace"}
        if a.json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            print("[UNKNOWN] %s  %s" % (a.task_id, res["verdict"]))
        return 2

    if not started:
        # 没 started_at 就用「现在往前 24 小时」
        started = datetime.datetime.now().timestamp() - 86400
        res["started_at"] += "（无 started_at，改用 24h 前）"

    # 判据 2 先跑（它的结果决定 ① ② 是否可信）
    git_items, git_note = scan_git_status(ws)
    shared, shared_why = is_shared_repo(ws, git_items)
    res["workspace_kind"] = "shared" if shared else "dedicated"
    res["workspace_why"] = shared_why

    # 判据 1
    new_files = scan_new_files(ws, started)
    res["criteria"]["1_new_files"] = {
        "ok": bool(new_files) and not shared,   # 共享仓下不算数
        "count": len(new_files),
        "samples": new_files[:8],
        "note": "共享仓下失效（噪音）" if shared else "",
    }

    # 判据 2
    res["criteria"]["2_git_status"] = {
        "ok": bool(git_items) and not shared,   # 共享仓下不算数
        "count": len(git_items),
        "samples": git_items[:8],
        "note": (shared_why if shared else git_note),
    }

    # 判据 3（共享仓下唯一可信的判据）
    decls = declared_outputs(task.get("body") or "")
    decl_found = scan_declared(ws, decls)
    res["criteria"]["3_declared"] = {"ok": bool(decl_found), "declared": decls[:8],
                                     "found": decl_found[:8]}

    any_ok = any(c.get("ok") for c in res["criteria"].values())
    res["has_output"] = any_ok
    if any_ok:
        which = [k for k, v in res["criteria"].items() if v.get("ok")]
        res["verdict"] = "有产出（命中 %s）—— 不许判「零落盘」，最多判「有产出但未完成」" % ", ".join(which)
    else:
        res["verdict"] = "零落盘（三条判据全空）—— 可判空转"

    if a.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        print("=" * 84)
        print("%s  %s" % (a.task_id, res["title"]))
        print("=" * 84)
        print("  状态     : %s / %s" % (res["status"], res["assignee"]))
        print("  workspace: %s  [%s]" % (res["workspace"], res.get("workspace_kind", "?")))
        print("    %s" % res.get("workspace_why", ""))
        print("  started  : %s" % res["started_at"])
        print()
        c1 = res["criteria"]["1_new_files"]
        print("  ① 新文件     : %s  共 %d 个" % ("有" if c1["ok"] else "无", c1["count"]))
        for s in c1["samples"][:5]:
            print("       %s" % s)
        c2 = res["criteria"]["2_git_status"]
        print("  ② git status : %s  共 %d 条  (%s)" % ("有" if c2["ok"] else "无", c2["count"], c2["note"]))
        for s in c2["samples"][:5]:
            print("       %s" % s)
        c3 = res["criteria"]["3_declared"]
        print("  ③ 声明产出   : %s  声明 %d 个 / 命中 %d 个"
              % ("有" if c3["ok"] else "无", len(c3["declared"]), len(c3["found"])))
        for d in c3["declared"][:5]:
            print("       声明: %s" % d)
        for f in c3["found"][:5]:
            print("       命中: %s" % f)
        print()
        print("  判定: %s" % res["verdict"])
        print()

    return 0 if res["has_output"] else 1


if __name__ == "__main__":
    sys.exit(main())
