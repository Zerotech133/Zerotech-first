#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Hermes 本地补丁层：把 patches/*.patch 幂等地应用/检查/回滚到运行中的 checkout。

设计要点
--------
* **只认标记串，不认行号**：补丁是否已应用由"目标文件里有没有那句 logger.info(...)"判断，
  行号漂移不影响；上游重构才需要人工 rebase。
* **三态 + 一异常**：applied / appliable / drift / missing-target —— `drift` 绝不强推。
* **只碰运行中的 checkout**（默认 `~/.hermes/hermes-agent`）；installs 下的副本不动，避免
  "哪份在跑"更难判断。
* 默认 **dry-run**（`--status`），写盘必须显式 `--apply` / `--revert`。

用法
----
    python -X utf8 tools/apply_hermes_patches.py                 # 等同 --status
    python -X utf8 tools/apply_hermes_patches.py --apply
    python -X utf8 tools/apply_hermes_patches.py --revert --only hermes-feishu-drop-info.patch
    python -X utf8 tools/apply_hermes_patches.py --status --json
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import tempfile
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PATCH_DIR = ROOT / "patches"
DEFAULT_CHECKOUT = Path.home() / ".hermes" / "hermes-agent"

# 补丁清单：文件名 → (目标相对路径, 判"已应用"的标记串)
PATCHES = {
    "hermes-feishu-drop-info.patch": (
        "plugins/platforms/feishu/adapter.py",
        "DROP inbound event: reason=%s chat=%s msg=%s",
    ),
}


def _git(checkout: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git"] + list(args), cwd=str(checkout), capture_output=True,
                          stdin=subprocess.DEVNULL)


def _lf_patch(patch_path: Path) -> Path:
    """返回可直接 `git apply` 的补丁路径。

    入库补丁曾被写成 CRLF（Windows 上 `Out-File` 的默认行为），`git apply` 会因此
    在干净 checkout 上报 "patch does not apply"——**看起来像上游漂移，实际是行尾问题**。
    这里自动把 CRLF 补丁转成 LF 临时副本，避免同类问题再次伪装成 drift。
    """
    if not patch_path.is_file():
        return patch_path
    raw = patch_path.read_bytes()
    if b"\r\n" not in raw:
        return patch_path
    tmp = Path(tempfile.gettempdir()) / ("hermes-patch-lf-" + patch_path.name)
    tmp.write_bytes(raw.replace(b"\r\n", b"\n"))
    return tmp


def state_of(checkout: Path, patch_name: str) -> dict:
    target_rel, marker = PATCHES[patch_name]
    target = checkout / target_rel
    patch_path = PATCH_DIR / patch_name
    rec = {"patch": patch_name, "target": target_rel, "patch_exists": patch_path.is_file()}
    if not target.is_file():
        rec["state"] = "missing-target"
        rec["detail"] = "目标文件不存在：%s" % target
        return rec
    text = target.read_text(encoding="utf-8", errors="replace")
    if marker in text:
        rec["state"] = "applied"
        rec["detail"] = "已含标记串"
        return rec
    if not rec["patch_exists"]:
        rec["state"] = "drift"
        rec["detail"] = "补丁文件缺失"
        return rec
    patch_eol = "crlf" if b"\r\n" in patch_path.read_bytes() else "lf"
    rec["patch_eol"] = patch_eol
    chk = _git(checkout, "apply", "--check", str(_lf_patch(patch_path)))
    if chk.returncode == 0:
        rec["state"] = "appliable"
        rec["detail"] = "git apply --check 通过"
    else:
        rec["state"] = "drift"
        rec["detail"] = (chk.stderr or chk.stdout).decode("utf-8", "replace").strip()[:300]
    return rec


def _dirty(checkout: Path, target_rel: str) -> bool:
    out = _git(checkout, "status", "--porcelain", "--", target_rel).stdout.decode("utf-8", "replace")
    return bool(out.strip())


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Hermes 本地补丁层（幂等）")
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--status", action="store_true", help="只检查（默认）")
    g.add_argument("--apply", action="store_true", help="应用未应用的补丁")
    g.add_argument("--revert", action="store_true", help="回滚已应用的补丁")
    ap.add_argument("--only", default="", help="只处理指定补丁文件名")
    ap.add_argument("--checkout", default=str(DEFAULT_CHECKOUT), help="hermes-agent checkout 路径")
    ap.add_argument("--json", action="store_true", help="JSON 输出")
    args = ap.parse_args(argv)

    checkout = Path(args.checkout).expanduser()
    if not (checkout / ".git").exists():
        print("ERROR: %s 不是 git checkout（找不到 .git）" % checkout, file=sys.stderr)
        return 2

    names = [args.only] if args.only else sorted(PATCHES)
    unknown = [n for n in names if n not in PATCHES]
    if unknown:
        print("ERROR: 未登记的补丁：%s" % unknown, file=sys.stderr)
        return 2

    results, rc = [], 0
    for name in names:
        rec = state_of(checkout, name)
        if args.apply:
            if rec["state"] == "applied":
                rec["action"] = "skip（已应用）"
            elif rec["state"] == "appliable":
                # 先备份目标文件，便于人工回退
                target = checkout / PATCHES[name][0]
                bak = target.with_suffix(target.suffix + ".bak-apply-hermes-patches")
                if not bak.exists():
                    bak.write_bytes(target.read_bytes())
                r = _git(checkout, "apply", str(_lf_patch(PATCH_DIR / name)))
                after = state_of(checkout, name)
                rec["action"] = "applied" if after["state"] == "applied" else "apply-failed"
                rec["detail"] = (r.stderr or b"").decode("utf-8", "replace")[:300] or after["detail"]
                if rec["action"] != "applied":
                    rc = 1
            else:
                rec["action"] = "refused（%s）" % rec["state"]
                rc = 1
        elif args.revert:
            if rec["state"] != "applied":
                rec["action"] = "skip（未应用）"
            else:
                r = _git(checkout, "apply", "-R", str(_lf_patch(PATCH_DIR / name)))
                after = state_of(checkout, name)
                rec["action"] = "reverted" if after["state"] != "applied" else "revert-failed"
                rec["detail"] = (r.stderr or b"").decode("utf-8", "replace")[:300] or rec["detail"]
                if rec["action"] != "reverted":
                    rc = 1
        rec["target_dirty"] = _dirty(checkout, PATCHES[name][0])
        results.append(rec)

    if args.json:
        print(json.dumps({"checkout": str(checkout), "results": results}, ensure_ascii=False, indent=1))
    else:
        print("checkout: %s" % checkout)
        for rec in results:
            line = "  %-34s %-15s %s" % (rec["patch"], rec["state"], rec.get("action", ""))
            print(line)
            if rec["state"] != "applied" or rec.get("action"):
                print("      %s" % (rec.get("detail") or "")[:220])
                if rec.get("target_dirty"):
                    print("      ⚠ 目标文件当前是 dirty 状态（可能是未提交的手工改动）")
        todo = [r for r in results if r["state"] == "appliable"]
        drift = [r for r in results if r["state"] in ("drift", "missing-target")]
        if todo:
            print("\n%d 个补丁可应用：python -X utf8 tools/apply_hermes_patches.py --apply" % len(todo))
        if drift:
            print("\n⚠ %d 个补丁处于 drift/missing-target：**不要强推**，先看上游是否已自带同等改动：" % len(drift))
            print("   git -C %s log --oneline -S \"DROP inbound event\" | head" % checkout)
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
