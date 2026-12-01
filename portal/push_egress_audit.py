# -*- coding: utf-8 -*-
"""推送出口审计 v2（四通道版，2026-12-01 全量重审）。

v1（2026-10-26）只扫飞书；本版扩展为四通道（飞书/企微/钉钉/Telegram），
并新增 per-hit 真发送判定与活跃度证据标注，供老田/阚泽复核。

扫描对象：
  hub      经 8097 闸门（feishu_client.send_msg / send_feishu / push_card 等）
  direct   直连各通道开放平台 API（绕过统一出口）
  cli      lark-cli 子进程兜底（走飞书，账本可追溯）
  sdk      lark_oapi / python-telegram-bot 等 SDK 直调
  token    仅取 token（不是发送）

四通道正则：
  feishu   open.feishu.cn / im/v1/messages / bot/v2/hook / lark-cli
  wecom    qyapi.weixin.qq.com
  dingtalk oapi.dingtalk.com
  telegram api.telegram.org

每个 direct/sdk 命中带 classify：
  is_send   True=真实发送（排除常量/取 token/被动回复/卡片 PATCH/读取）
  reason    判定依据
  evidence  活跃度证据（进程/计划任务/日志，至少两样；来自人工核实的点表
            portal/work/egress_classify_20261201.json，无点表项走启发式）

输出：portal/work/egress_audit_20261201.json（hits + summary + channels + diff）
用法：python push_egress_audit.py --out work/egress_audit_20261201.json [--json]
"""

from __future__ import annotations

import argparse
import json
import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
OUT = os.path.join(HERE, "work", "egress_audit.json")
OLD = os.path.join(HERE, "work", "egress_audit.json")  # 10-27 旧审计（对比基准）
CLASSIFY = os.path.join(HERE, "work", "egress_classify_20261201.json")
SKIP_DIRS = {
    "site-packages",
    "venv",
    "node_modules",
    ".git",
    "__pycache__",
    ".worktrees",
    "outputs",
    "backups",
    "_archive",
    "dist",
    "build",
    "projects-archive",
    ".pytest_cache",
}
SCAN_ROOTS = [
    "portal",
    "news_collector",
    "quant_backtest",
    "jev-eval",
    "tools",
    "CowAgent",
    "k_stock",
    "analysis",
    "agent_platform",
]
# (kind, channel, regex)
PATTERNS = [
    ("hub", "feishu", re.compile(
        r"\b(send_msg|send_msg_tracked|send_card|push_card|push_card_multi|send_text|send_content_to)\s*\(")),
    ("direct", "feishu", re.compile(r"open\.feishu\.cn")),
    ("direct", "feishu", re.compile(r"im/v1/messages")),
    ("direct", "wecom", re.compile(r"qyapi\.weixin\.qq\.com")),
    ("direct", "dingtalk", re.compile(r"oapi\.dingtalk\.com")),
    ("direct", "telegram", re.compile(r"api\.telegram\.org")),
    ("cli", "feishu", re.compile(r"lark-cli")),
    ("sdk", "feishu", re.compile(r"\.im\.v1\.message\.(create|reply|send)")),
]
# 统一出口实现 / 审计脚本自身：全仓直连只允许出现在这些文件（与 egress-guard 白名单同源）
EXEMPT_FILES = {
    "news_collector/feishu_client.py",
    "news_collector/send_feishu.py",
    "news_collector/send_wecom.py",
    "portal/push_egress_audit.py",
    "portal/feishu_target_audit.py",
    "portal/feishu_target_recollect.py",
    "jev-eval/lark_card_handler.py",
    "tools/zb_notify.py",
    "tools/hooks/egress_guard.py",
}


def scan(root=None):
    hits = []
    for base in SCAN_ROOTS:
        d = os.path.join(root or ROOT, base)
        if not os.path.isdir(d):
            continue
        for dirpath, dirnames, filenames in os.walk(d):
            dirnames[:] = [x for x in dirnames if x not in SKIP_DIRS]
            for fn in filenames:
                if not fn.endswith(".py") or fn in {"feishu_client.py", "send_feishu.py",
                                                    "push_admin_server.py", "push_egress_audit.py"}:
                    continue
                if fn.startswith("test_"):
                    continue
                fp = os.path.join(dirpath, fn)
                try:
                    if os.path.getsize(fp) > 2_000_000:
                        continue
                    with open(fp, encoding="utf-8", errors="replace") as f:
                        lines = f.readlines()
                except OSError:
                    continue
                for i, line in enumerate(lines, 1):
                    if line.lstrip().startswith("#"):
                        continue
                    for kind, channel, rx in PATTERNS:
                        if rx.search(line):
                            hits.append({
                                "file": os.path.relpath(fp, root or ROOT).replace("\\", "/"),
                                "line": i,
                                "kind": kind,
                                "channel": channel,
                                "code": line.strip()[:130],
                            })
                            break
    return hits


def _load_classify():
    """人工核实的 (file, line) -> {is_send, reason, evidence} 点表。"""
    try:
        with open(CLASSIFY, encoding="utf-8") as f:
            raw = json.load(f)
    except (OSError, ValueError):
        return {}
    out = {}
    for k, v in (raw or {}).items():
        fp, ln = k.rsplit(":", 1)
        out[(fp.replace("\\", "/"), int(ln))] = v
    return out


def _heuristic(hit, exempt):
    """逐行启发式判定；人工点表覆盖它。"""
    code = hit["code"]
    if "tenant_access_token" in code:
        return False, "取 token（auth/v3/tenant_access_token），非发送"
    if "open.feishu.cn/app" in code or "feishu.cn/app" in code:
        return False, "app 授权/落地页 URL（引导授权），非消息发送"
    if re.match(r"^[A-Z][A-Z0-9_]*\s*=\s*[\"']https?://", code):
        return False, "字符串常量定义（非发送点）"
    if ".im.v1.message.reply" in code or "message.reply(" in code:
        return False, "被动回复 message.reply()，非主动发送"
    if "/im/v1/messages/{" in code and "reply" not in code:
        return False, "按 message_id 的 GET/更新（读卡/改卡），非新消息"
    if "PATCH" in code:
        return False, "卡片 PATCH 更新（改卡非新消息，功能必需）"
    if hit["channel"] == "feishu" and "im/v1/messages" in code:
        if "requests.get(" in code or code.startswith("r = requests.get("):
            return False, "GET 拉取消息历史（读取，非发送）"
        if exempt:
            return False, "统一出口/审计脚本内实现"
        return True, "POST /im/v1/messages 真实发送（直连旁路）"
    if exempt:
        return False, "统一出口/审计脚本内实现"
    return True, "直连通道 API（真实发送路径）"


def build(root=None):
    hits = scan(root)
    classify = _load_classify()
    for h in hits:
        f, ln = h["file"], h["line"]
        key = (f, ln)
        exempt = f in EXEMPT_FILES
        h["exempt"] = exempt
        if key in classify:
            h["is_send"] = bool(classify[key].get("is_send"))
            h["reason"] = classify[key].get("reason", "")
            h["evidence"] = classify[key].get("evidence", [])
        else:
            is_send, reason = _heuristic(h, exempt)
            h["is_send"] = is_send
            h["reason"] = reason
            h["evidence"] = []
    return hits


def diff_table(hits, old_hits):
    """与 10-27 旧审计的差异：新增 / 修复 / 仍在。

    旧审计只扫飞书（kind=hub/cli/direct/sdk）；旧 direct/sdk 中
    常量/取 token/PATCH/被动回复 都不是绕过。对比口径 = 真实发送点。
    """
    old_sends = set()
    for h in old_hits:
        if (h.get("kind") in ("direct", "sdk") and h.get("is_send", False)
                and not h.get("exempt")):
            old_sends.add(h["file"].replace("\\", "/"))
    new_sends = {}
    for h in hits:
        if h.get("kind") in ("direct", "sdk") and h.get("is_send", False) and not h.get("exempt"):
            new_sends.setdefault(h["file"].replace("\\", "/"), []).append(h["line"])
    new_files = set(new_sends)
    added = sorted(f for f in new_files if f not in old_sends)
    still = sorted(f for f in new_files if f in old_sends)
    fixed = sorted(f for f in old_sends if f not in new_files)
    return {
        "新增": [{"file": f, "lines": new_sends[f]} for f in added],
        "修复": [{"file": f} for f in fixed],
        "仍在": [{"file": f, "lines": new_sends[f]} for f in still],
        "note": "按文件粒度对比（10-27 旧审计 vs 2026-12-01 新审计）；旧审计未覆盖 wecom/dingtalk/telegram/CowAgent 通道，故其命中全部归入「新增」。",
    }


def summarize(hits):
    by_kind = {}
    by_channel = {}
    for h in hits:
        by_kind.setdefault(h["kind"], []).append(h)
        by_channel.setdefault(h["channel"], []).append(h)
    direct_sdk = [h for h in hits if h["kind"] in ("direct", "sdk")]
    real_sends = [h for h in direct_sdk if h.get("is_send") and not h.get("exempt")]
    bypass_files = sorted({h["file"] for h in real_sends})
    return {
        "total": len(hits),
        "by_kind": {k: len(v) for k, v in by_kind.items()},
        "channels": {k: len(v) for k, v in by_channel.items()},
        "direct_sdk_n": len(direct_sdk),
        "real_send_n": len(real_sends),
        "real_send_files": bypass_files,
        "hub_sites": len(by_kind.get("hub") or []),
        "cli_sites": len(by_kind.get("cli") or []),
        "note": "hub=经 8097 闸门（账本可追溯）；direct=直连平台 API（旁路）；cli=lark-cli 兜底；sdk=SDK 直调；is_send=True 且非 exempt 才算绕过",
    }


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--out", default=None, help="输出路径（默认 portal/work/egress_audit.json）")
    a = ap.parse_args(argv)
    hits = build()
    s = summarize(hits)
    out = a.out or OUT
    os.makedirs(os.path.dirname(out), exist_ok=True)
    old_hits = []
    try:
        old = json.load(open(OLD, encoding="utf-8"))
        old_hits = old.get("hits", [])
        for h in old_hits:
            h["file"] = h["file"].replace("\\", "/")
            h.setdefault("channel", "feishu")  # 旧审计仅扫飞书
            if h.get("kind") in ("direct", "sdk"):
                h["is_send"], _ = _heuristic(h, bool(h.get("exempt")))
    except (OSError, ValueError):
        old_hits = []
    doc = {
        "audit_at": "2026-12-01",
        "hits": hits,
        "summary": s,
        "diff_vs_1027": diff_table(hits, old_hits),
    }
    json.dump(doc, open(out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    if a.json:
        print(json.dumps(s, ensure_ascii=False, indent=1))
    else:
        print("推送出口审计（四通道）：调用点 %d 处 · hub %d / direct %d / cli %d / sdk %d"
              % (s["total"], s["by_kind"].get("hub", 0), s["by_kind"].get("direct", 0),
                 s["by_kind"].get("cli", 0), s["by_kind"].get("sdk", 0)))
        print("四通道计数：%s" % json.dumps(s["channels"], ensure_ascii=False))
        print("真实发送旁路 %d 处（%d 文件）：%s" % (s["real_send_n"], len(s["real_send_files"]),
                                              ", ".join(s["real_send_files"])))
        print("结果：", out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
