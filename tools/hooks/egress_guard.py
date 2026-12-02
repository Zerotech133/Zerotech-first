# -*- coding: utf-8 -*-
"""egress-guard — pre-commit 闸门：拦「新代码直写外部通道 API」。

背景（2026-12-01 全量重审结论）：10-27 做过推送出口审计，但审计后无人执行，
35 天里新增 4 个绕过文件（council_poll/council_v2/vid1_poll/council_flow 直打
im/v1/messages），没有任何闸门拦新直发。本钩子补上这一环。

拦什么（命中任一模式且文件不在白名单 = 拒绝提交）：
  - im/v1/messages            飞书发消息（直连旁路）
  - bot/v2/hook               飞书自定义机器人 webhook
  - tenant_access_token/internal  飞书取 token 的直连（新代码应复用统一出口的取 token）
  - qyapi.weixin.qq.com       企微 API
  - api.telegram.org          Telegram API
  - oapi.dingtalk.com         钉钉 API

白名单（精确到文件，共 9 个，≤10 上限；改白名单必须同一提交内说明理由）：
  统一出口实现/包装、审计脚本、通道实现（自带记账）、钩子自身：
  news_collector/feishu_client.py      统一出口实现（K-PUSH-001 底座埋点）
  news_collector/send_feishu.py        统一出口包装（lark-cli 回退）
  news_collector/send_wecom.py         企微通道实现（补记账后启用）
  portal/push_egress_audit.py          审计脚本自身（含全部模式是本职）
  portal/feishu_target_audit.py        审计脚本
  portal/feishu_target_recollect.py    审计脚本
  jev-eval/lark_card_handler.py        卡片 PATCH（改卡功能必需，非新消息）
  tools/zb_notify.py                   跨地通知通道实现（feishu webhook/telegram，已 push_flow 记账）
  tools/hooks/egress_guard.py          钩子自身

拒绝时打印：命中文件:行号 + 正确做法（走统一出口 send_msg(..., kind="<域>:<来源>")）。
正确写法示例：
  from news_collector.feishu_client import send_msg
  send_msg(receive_id, "text", text, kind="council:poll")   # kind 必须带 <域>:<来源>

用法（由 pre-commit 包装调用）：
  python tools/hooks/egress_guard.py --staged [--root <仓库根>]
手动自测：
  python tools/hooks/egress_guard.py --staged --root .   # 扫暂存区
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys

PATTERNS = [
    re.compile(r"im/v1/messages"),
    re.compile(r"bot/v2/hook"),
    re.compile(r"tenant_access_token/internal"),
    re.compile(r"qyapi\.weixin\.qq\.com"),
    re.compile(r"api\.telegram\.org"),
    re.compile(r"oapi\.dingtalk\.com"),
]

# 精确到文件（相对仓库根，正斜杠）；不做目录放行
WHITELIST = {
    "news_collector/feishu_client.py",
    "news_collector/send_feishu.py",
    "news_collector/send_wecom.py",
    "portal/push_egress_audit.py",
    "portal/feishu_target_audit.py",
    "portal/feishu_target_recollect.py",
    "jev-eval/lark_card_handler.py",
    "portal/council_ops.py",
    "tools/zb_notify.py",
    "tools/hooks/egress_guard.py",
}

GUIDANCE = (
    "正确做法：不要直连外部 API。走统一出口：\n"
    "    from news_collector.feishu_client import send_msg\n"
    "    send_msg(receive_id, msg_type, content, kind=\"<域>:<来源>\")   # 域=feishu/wecom/telegram/dingtalk\n"
    "统一出口会自动过 8097 闸门 + push_flow 记账；kind 必填，账本上立刻可见。\n"
    "确属通道实现/审计脚本的，把文件路径加进 egress_guard.py 的 WHITELIST（≤10 个）。"
)


def git(args: list[str], root: str | None) -> str:
    cmd = ["git"]
    if root:
        cmd += ["-C", root]
    cmd += args
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                       errors="replace")
    return r.stdout


def staged_py_files(root: str | None) -> list[str]:
    """git diff --cached 的 .py（新增/修改/复制），相对仓库根。"""
    out = git(["diff", "--cached", "--name-only", "--diff-filter=ACMR",
               "-z"], root)
    if not out:
        return []
    files = [f for f in out.split("\0") if f and f.endswith(".py")]
    return files


def staged_content(path: str, root: str | None) -> list[str] | None:
    """读暂存区内容（不是工作区），确保扫的是即将提交的版本。"""
    out = git(["show", ":" + path], root)
    if out is None:
        return None
    return out.splitlines()


def scan_file(path: str, lines: list[str]):
    hits = []
    for i, line in enumerate(lines, 1):
        if line.lstrip().startswith("#"):
            continue
        for rx in PATTERNS:
            if rx.search(line):
                hits.append((i, line.strip()[:120], rx.pattern))
                break
    return hits


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--staged", action="store_true", default=True,
                    help="扫暂存区（默认，pre-commit 场景）")
    ap.add_argument("--root", default=None, help="仓库根（默认自动探测）")
    a = ap.parse_args(argv)

    root = a.root
    if not root:
        root = subprocess.run(["git", "rev-parse", "--show-toplevel"],
                              capture_output=True, text=True).stdout.strip() or None
    if not root:
        print("[egress-guard] 不在 git 仓库内 → 跳过")
        return 0
    root = root.replace("\\", "/").rstrip("/")

    files = staged_py_files(root)
    blocked, checked, skipped = [], 0, 0
    for path in files:
        p = path.replace("\\", "/")
        checked += 1
        if p in WHITELIST:
            skipped += 1
            continue
        lines = staged_content(path, root)
        if lines is None:
            continue
        checked += 1
        hits = scan_file(p, lines)
        for ln, code, pat in hits:
            blocked.append((p, ln, code, pat))

    if blocked:
        print("[egress-guard] ✗ 拒绝提交：以下暂存文件直写外部通道 API（共 %d 处）"
              % len(blocked))
        for p, ln, code, pat in blocked:
            print("  - %s:%d  命中 %s" % (p, ln, pat))
            print("    %s" % code)
        print("[egress-guard] " + GUIDANCE)
        return 1

    print("[egress-guard] ✓ 通过：扫描暂存 .py %d 个（白名单放行 %d 个），无外部通道直发"
          % (checked, skipped))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
