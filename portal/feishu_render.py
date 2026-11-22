# -*- coding: utf-8 -*-
"""飞书统一输出协议（2026-11-22）。

问题：46 个 bot、20+ 业务域、5 个出口函数（send_msg / send_text / send_card /
send_markdown / send_msg_tracked）、3 种 msg_type —— 每个 bot 输出形式都不一样。

本模块定义**统一外壳**，所有输出都过 render()：
  ┌─────────────────────────────────────┐
  │ [域图标] 标题（≤30 字）              │  ← header，按 severity 着色
  │ 一句话摘要（≤80 字）                 │  ← 5 秒读完
  ├─────────────────────────────────────┤
  │ 详情区（键值对 / 表格 / 自由 MD）    │  ← 要深挖的点这里
  ├─────────────────────────────────────┤
  │ [下拉: 该 bot 支持的命令] [执行]     │  ← 命令面板（C 方案）
  └─────────────────────────────────────┘

设计原则：
  - 纯函数、无 IO、closed on failure（异常一律降级为纯文本卡，不阻断发送）
  - 与 card_templates.py 不冲突：那个负责 header 差异化，这个负责整卡结构
  - 命令清单是**白名单**：只有注册过的 domain 才有下拉，防止瞎填命令
"""

import json

__all__ = [
    "COMMANDS",
    "SEVERITY_COLORS",
    "render",
    "render_plain",
    "build_command_panel",
    "register_commands",
    "commands_for",
]

# ── severity → header 颜色 ────────────────────────────────────
SEVERITY_COLORS = {
    "critical": "red",
    "warning": "orange",
    "normal": "blue",
    "info": "grey",
    "success": "green",
}

# ── 命令注册表：domain → 该域支持的命令（白名单） ──────────────
# 每条：{"label": 显示名（≤8 字）, "value": 回传值, "hint": 可选说明}
COMMANDS = {
    # 股票/盯盘类
    "stock_alert": [
        {"label": "看详情", "value": "detail"},
        {"label": "加自选", "value": "watchlist_add"},
        {"label": "静默4h", "value": "mute_4h"},
    ],
    "watch:realtime": [
        {"label": "看详情", "value": "detail"},
        {"label": "停该信号", "value": "mute_signal"},
        {"label": "静默4h", "value": "mute_4h"},
    ],
    # 日报/简报类
    "daily:report": [
        {"label": "看全文", "value": "detail"},
        {"label": "延后1h", "value": "snooze_1h"},
        {"label": "今天别发", "value": "mute_today"},
    ],
    "daily:hermes_report": [
        {"label": "看全文", "value": "detail"},
        {"label": "重发", "value": "resend"},
    ],
    "daily:zhuge_brief": [
        {"label": "看全文", "value": "detail"},
        {"label": "延后1h", "value": "snooze_1h"},
    ],
    # 审批/工单类
    "approval": [
        {"label": "批准", "value": "approve"},
        {"label": "驳回", "value": "reject"},
        {"label": "看详情", "value": "detail"},
    ],
    # 告警类
    "ops:health_notify": [
        {"label": "看详情", "value": "detail"},
        {"label": "已处理", "value": "ack"},
        {"label": "静默1h", "value": "mute_1h"},
    ],
    "watch:alert": [
        {"label": "看详情", "value": "detail"},
        {"label": "已处理", "value": "ack"},
    ],
    # 催办类
    "comm_patrol": [
        {"label": "看工单", "value": "detail"},
        {"label": "催一次", "value": "nudge"},
        {"label": "今天别催", "value": "mute_today"},
    ],
    "comm_digest": [
        {"label": "看工单", "value": "detail"},
        {"label": "催一次", "value": "nudge"},
    ],
}

# 通用兜底命令（domain 未注册时用）
DEFAULT_COMMANDS = [
    {"label": "看详情", "value": "detail"},
    {"label": "忽略", "value": "ignore"},
]


def register_commands(domain, cmds):
    """运行时注册一个域的命令清单（白名单扩展口）。"""
    if not domain or not isinstance(cmds, list):
        return False
    COMMANDS[str(domain)] = cmds
    return True


def commands_for(domain):
    """取某域的命令列表；未注册返回通用兜底。"""
    return COMMANDS.get(str(domain or "")) or list(DEFAULT_COMMANDS)


# ── 内部构造 ──────────────────────────────────────────────────

def _truncate(s, n):
    s = str(s or "")
    return s if len(s) <= n else s[: n - 1] + "…"


def _header(domain, title, severity):
    color = SEVERITY_COLORS.get(str(severity or "normal"), "blue")
    return {
        "template": color,
        "title": {
            "tag": "plain_text",
            "content": _truncate("[%s] %s" % (domain or "通知", title or ""), 60),
        },
    }


def _div_md(text):
    return {"tag": "div", "text": {"tag": "lark_md", "content": str(text or "")}}


def build_command_panel(domain, trace_id=None, cmds=None):
    """命令选择面板（C 方案）：下拉列出该 bot 真支持的 3~5 个命令 + 执行按钮。

    回传格式：card.action.trigger 的 action.value 会是
      {"cmd": "<value>", "trace": "<trace_id>", "domain": "<domain>"}
    由 card 回调侧据此分发。
    """
    opts = cmds if cmds is not None else commands_for(domain)
    if not opts:
        return None
    options = []
    for c in opts[:8]:  # 最多 8 个，防卡片过长
        label = str(c.get("label") or c.get("value") or "")
        value = json.dumps(
            {"cmd": str(c.get("value") or ""), "trace": str(trace_id or ""),
             "domain": str(domain or "")},
            ensure_ascii=False,
        )
        options.append({
            "text": {"tag": "plain_text", "content": _truncate(label, 12)},
            "value": value,
        })
    return {
        "tag": "action",
        "actions": [
            {
                "tag": "select_static",
                "placeholder": {"tag": "plain_text", "content": "选择命令…"},
                "options": options,
                "type": "default",
            },
            {
                "tag": "button",
                "text": {"tag": "plain_text", "content": "执行"},
                "type": "primary",
                "value": json.dumps(
                    {"cmd": "__selected__", "trace": str(trace_id or ""),
                     "domain": str(domain or "")},
                    ensure_ascii=False,
                ),
            },
        ],
    }


def _detail_elements(detail):
    """详情区：支持 str（Markdown）/ list（键值对）/ dict（键值对）。"""
    if not detail:
        return []
    if isinstance(detail, str):
        return [_div_md(detail)]
    if isinstance(detail, dict):
        lines = ["**%s**：%s" % (k, v) for k, v in detail.items()]
        return [_div_md("\n".join(lines))]
    if isinstance(detail, list):
        out = []
        for item in detail[:20]:
            if isinstance(item, dict):
                out.append(_div_md(
                    " · ".join("%s=%s" % (k, v) for k, v in item.items())
                ))
            else:
                out.append(_div_md(str(item)))
        return out
    return [_div_md(str(detail))]


# ── 对外主函数 ────────────────────────────────────────────────

def render(domain, title, summary, detail=None, severity="normal",
           trace_id=None, commands=None, show_panel=True):
    """统一渲染成飞书 interactive 卡片 dict。

    参数：
      domain   业务域（决定 header 前缀 + 命令白名单）
      title    标题（≤30 字内最佳）
      summary  一句话摘要（≤80 字最佳）
      detail   str / dict / list，进详情区
      severity critical / warning / normal / info / success
      trace_id 全链路追踪号（命令回传时带上，便于溯源）
      commands 覆盖默认命令列表（None=用 domain 白名单）
      show_panel 是否显示命令面板（纯播报类可关）

    返回：可 JSON 序列化的卡片 dict。
    """
    try:
        elements = [_div_md(summary or "")]
        det = _detail_elements(detail)
        if det:
            elements.append({"tag": "hr"})
            elements.extend(det)
        if show_panel:
            panel = build_command_panel(domain, trace_id, commands)
            if panel:
                elements.append({"tag": "hr"})
                elements.append(panel)
        return {
            "config": {"wide_screen_mode": True},
            "header": _header(domain, title, severity),
            "elements": elements,
        }
    except Exception:  # closed on failure：降级成纯文本卡
        return render_plain(domain, title, summary, severity)


def render_plain(domain, title, summary, severity="normal"):
    """最小可用卡片（异常兜底 / 纯播报用，不带面板）。"""
    try:
        return {
            "config": {"wide_screen_mode": True},
            "header": _header(domain, title, severity),
            "elements": [_div_md(summary or "")],
        }
    except Exception:
        return {
            "config": {"wide_screen_mode": True},
            "header": {"template": "grey",
                       "title": {"tag": "plain_text", "content": str(title or "通知")}},
            "elements": [{"tag": "div", "text": {"tag": "plain_text",
                                                 "content": str(summary or "")}}],
        }
