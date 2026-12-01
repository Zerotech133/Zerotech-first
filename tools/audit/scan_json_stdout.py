#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""扫描 tools/ 下「有 --json 开关」的工具，找会被打到 stdout 的诊断输出。

背景（2026-12-01，一天内踩了两次）：
  · t39 dispatch_task.py 的 `[warn] 工单含修改动词…` 打到 stdout → `--json` 输出变成
    「warn 行 + JSON」→ 下游 json.loads 失败 → 含修改动词的卡静默不建，rc 还是 0；
  · t40 reconcile_dispatch_ledgers.py 的 log() 把「对账完成…」打到 stdout → `--json` 下
    追加在 JSON 之后 → json.loads 报 Extra data。
  这是模式不是巧合：工具里有 --json，但诊断输出没有相应分流。

本脚本**只读**，不改任何文件。分类口径：
  SAFE_STDERR   : print(..., file=sys.stderr)     —— 天然安全
  SAFE_ELSE     : 位于 `if <json>:` 的 orelse 分支（只在非 json 路径执行）
  SAFE_JSON     : 位于 `if <json>:` 的 body 分支（就是 JSON 本身）
  RISK          : 顶层或普通流程里无条件执行，且打 stdout
  UNKNOWN       : 在函数/条件里，静态判断不了调用方是否在 json 路径上

用法：
  python -X utf8 tools/audit/scan_json_stdout.py                 # 文本摘要
  python -X utf8 tools/audit/scan_json_stdout.py --json          # 机检 JSON
  python -X utf8 tools/audit/scan_json_stdout.py --markdown      # 直接产出 md 片段
"""
from __future__ import annotations

import argparse
import ast
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
EXCLUDE_PARTS = {"tests", "__pycache__", ".venv", "node_modules"}


def iter_files(root: Path):
    for p in sorted(root.rglob("*.py")):
        if EXCLUDE_PARTS & set(p.parts):
            continue
        yield p


def has_json_switch(text: str) -> bool:
    return ('add_argument("--json"' in text or "add_argument('--json'" in text
            or '"--json" in' in text or "'--json' in" in text)


def _is_stdout_print(node: ast.Call) -> bool:
    """print(...) 且没有 file= 或 file=sys.stdout。"""
    for kw in node.keywords:
        if kw.arg == "file":
            v = kw.value
            if isinstance(v, ast.Attribute) and v.attr == "stdout":
                return True
            return False        # 其它目标（stderr / 任意变量）都不算 stdout
    return True


def _json_if_test(node: ast.If) -> bool:
    seg = ast.get_source_segment("", node.test) if False else None  # 占位，实际用 ast.dump
    dump = ast.dump(node.test)
    return "'json'" in dump or '"json"' in dump or "json" in dump


def _mentions_json_dumps(node) -> bool:
    """print 的实参里是否出现 json.dumps(...)：那这一行本身就是 JSON 输出。"""
    for sub in ast.walk(node):
        if isinstance(sub, ast.Call):
            f = sub.func
            if isinstance(f, ast.Attribute) and f.attr == "dumps":
                return True
            if isinstance(f, ast.Name) and f.id == "dumps":
                return True
    return False


def classify(tree: ast.AST, src_lines: list):
    """返回 [(lineno, snippet, verdict, why)]"""
    parents = {}
    for node in ast.walk(tree):
        for child in ast.iter_child_nodes(node):
            parents[child] = node

    out = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        fn = node.func
        if not (isinstance(fn, ast.Name) and fn.id == "print"):
            continue
        if not _is_stdout_print(node):
            out.append((node.lineno, _snip(src_lines, node), "SAFE_STDERR", "print(..., file=<非 stdout>)"))
            continue

        # 0) 参数里就是 json.dumps(...)（含 `json.dumps(x) if args.json else ...` 三元）→ 本身就是 JSON
        if _mentions_json_dumps(node):
            out.append((node.lineno, _snip(src_lines, node), "SAFE_JSON", "print 的实参即 json.dumps(...)"))
            continue

        # 往上找最近的 json 条件分支
        verdict, why = None, ""
        cur = parents.get(node)
        in_func = False
        while cur is not None:
            if isinstance(cur, (ast.FunctionDef, ast.AsyncFunctionDef)):
                in_func = True
            if isinstance(cur, ast.If) and "json" in ast.dump(cur.test):
                branch = "body" if _is_in(node, cur.body) else ("orelse" if _is_in(node, cur.orelse) else "?")
                if branch == "orelse":
                    verdict, why = "SAFE_ELSE", "位于 `if <json>:` 的 else 分支（非 json 路径）"
                elif branch == "body":
                    verdict, why = "SAFE_JSON", "位于 `if <json>:` 的 body（就是 JSON 输出）"
                else:
                    verdict, why = "UNKNOWN", "在 json 条件里但分支不明"
                break
            cur = parents.get(cur)

        if verdict:
            out.append((node.lineno, _snip(src_lines, node), verdict, why))
            continue
        if in_func:
            out.append((node.lineno, _snip(src_lines, node), "UNKNOWN",
                        "在函数体内、且无 json 条件包围：调用方是否走 json 路径无法静态判定"))
        else:
            out.append((node.lineno, _snip(src_lines, node), "RISK",
                        "模块顶层/普通流程无条件执行，且打 stdout"))
    return out


def _is_in(node, stmts) -> bool:
    for s in stmts:
        for sub in ast.walk(s):
            if sub is node:
                return True
    return False


def _snip(lines, node) -> str:
    try:
        seg = ast.get_source_segment("\n".join(lines), node) or ""
    except Exception:  # noqa: BLE001
        seg = ""
    seg = " ".join(seg.split())
    return seg[:80]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--markdown", action="store_true")
    ap.add_argument("--root", default=str(REPO / "tools"))
    a = ap.parse_args(argv)

    files = list(iter_files(Path(a.root)))
    with_json, items = [], []
    for p in files:
        try:
            text = p.read_text(encoding="utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            continue
        if not has_json_switch(text):
            continue
        with_json.append(p)
        try:
            tree = ast.parse(text)
        except SyntaxError as e:
            items.append({"file": p.as_posix(), "line": 0, "snippet": "<语法错误>",
                          "verdict": "UNKNOWN", "why": "AST 解析失败：%s" % e})
            continue
        lines = text.splitlines()
        for lineno, snip, verdict, why in classify(tree, lines):
            items.append({"file": p.as_posix(), "line": lineno, "snippet": snip,
                          "verdict": verdict, "why": why})

    risk = [i for i in items if i["verdict"] == "RISK"]
    unknown = [i for i in items if i["verdict"] == "UNKNOWN"]
    if a.json:
        print(json.dumps({"total_files": len(files), "with_json": len(with_json),
                          "risk_files": len({i["file"] for i in risk}),
                          "counts": {k: sum(1 for i in items if i["verdict"] == k)
                                     for k in ("RISK", "UNKNOWN", "SAFE_ELSE", "SAFE_JSON", "SAFE_STDERR")},
                          "items": items}, ensure_ascii=False, indent=1))
        return 0

    print("总 .py 文件：%d｜有 --json 开关：%d｜含 RISK 的文件：%d"
          % (len(files), len(with_json), len({i["file"] for i in risk})))
    print("分类计数：", {k: sum(1 for i in items if i["verdict"] == k)
                     for k in ("RISK", "UNKNOWN", "SAFE_ELSE", "SAFE_JSON", "SAFE_STDERR")})
    for tag in ("RISK", "UNKNOWN"):
        print("\n== %s ==" % tag)
        for i in items:
            if i["verdict"] == tag:
                print("  %s:%d | %s | %s" % (i["file"], i["line"], i["snippet"], i["why"]))
    return 0


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass
    raise SystemExit(main())
