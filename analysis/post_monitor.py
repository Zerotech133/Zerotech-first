# -*- coding: utf-8 -*-
"""盘后批量监控运行 + 飞书告警推送（K-STOCK-ANALYSIS-MONSCHED-20261104 / D-20261129-008）。

职责（批量监控运营化）：
  15:40 批（close_review_daily 等盘后链路，见 tools/scheduled/close_review_task.ps1）之后，
  自动跑 MON 引擎（analysis.monitor）一次真实监控，并把「新增告警 / 运行失败」
  推送到飞书（老田个人单聊）。干净日（无新增告警、运行成功）不打扰。

设计判据（循仓内既有判例，不另开通路）：
- 运行：`monitor.run_monitor(pool="watchlist")` 真实运行——告警 INSERT OR IGNORE
  去重落 monitor.db，run 台账由引擎写；本模块不重复评估、不改引擎。
- 新增明细：运行前只读预存已有 dedupe_key 集合（语义与 monitor._existing_dedupe_keys
  对齐），从结果 items 中切出新增项；库不存在视为全新增（与引擎 dry-run 同口径）。
- 推送：走 8097 中台 /api/send 唯一通路（news_collector.feishu_client.send_msg，
  K-PUSH-003 判例：hub 拒绝/不可达 fail-closed，绝不回落直发）；
  kind=monitor:eod；含 high 新增或运行失败时 critical=True（静默窗口豁免，风险提示不可吞）。
- 回执：<ANALYSIS_WORK>/monitor/eod/<date>.json（同日覆盖，供门户/审计读）
  + eod_history.jsonl（append，跨日留痕）——「推送没发出去」与「今天没新增」必须可区分。
- 退出码（给计划任务/launcher 看）：
    0 = 监控成功（无论是否推送）
    2 = 监控成功但飞书推送失败（fail-visible：告警在、送达没保证 = 故障）
    3 = 监控运行本身失败
- 离线可测：run_monitor_fn / send_fn 可注入（同 intraday_watch 测试打桩口径），
  路径走 ANALYSIS_WORK 环境变量派生（monitor 模块原生支持）。

用法：
    "C:\\Program Files\\Python311\\python.exe" -X utf8 -m analysis.post_monitor
    python -X utf8 -m analysis.post_monitor --dry-run     # 监控真实运行，不发送飞书
    python -X utf8 -m analysis.post_monitor --as-of 2026-11-27 --top 5
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import sqlite3
import sys
import time

log = logging.getLogger("analysis.post_monitor")

KIND = "monitor:eod"                      # 8097 流水 kind（未注册 kind 原样透传，见 push_admin_server）
PORTAL_MONITOR_URL = "http://127.0.0.1:8734/sa/monitor"   # 入口唯一 8734（K-STOCK-113）
DISCLAIMER = "研究提示，不构成投资建议。"
DEFAULT_TOP_N = 10                        # 飞书消息内单列的新增告警上限
DETAIL_CHARS = 160                        # 每条告警 detail 截断长度
SEV_ORDER = ("high", "medium", "low")


# ============================ 接收人解析（循 batch.py 判例） ============================

def _receivers_path():
    from . import config
    return os.path.join(config.MAIN_ROOT, "quant_backtest", "receivers.json")


def resolve_personal_open_id(env="ANALYSIS_MONITOR_OPEN_ID"):
    """飞书接收人：环境变量优先，否则 quant_backtest/receivers.json 按名字
    （个人/老田/personal）取 open_id。解析不到返回 None（fail-visible，不猜）。"""
    override = os.environ.get(env, "").strip()
    if override:
        return override
    try:
        with open(_receivers_path(), encoding="utf-8") as f:
            data = json.load(f)
        for item in (data if isinstance(data, list) else data.get("receivers") or []):
            name = str(item.get("name") or item.get("alias") or "")
            if name in ("个人", "老田", "personal"):
                val = item.get("open_id") or item.get("id")
                if val:
                    return str(val)
    except Exception as e:
        log.warning("receivers.json 解析失败: %s", e)
    return None


# ============================ 新增告警识别 ============================

def existing_dedupe_keys():
    """只读预存 monitor_alerts 已有 dedupe_key 集合。

    库不存在 -> 空集（后续按全新增处理，与引擎 dry-run 口径一致）；
    读取失败 -> None（调用方必须 fail-visible：宁可多推一条，不可漏推）。
    """
    from . import monitor
    db_path = monitor._db_path()
    if not db_path or not os.path.exists(db_path):
        return set()
    try:
        connection = sqlite3.connect(db_path, timeout=10)
        try:
            rows = connection.execute(
                "SELECT dedupe_key FROM monitor_alerts").fetchall()
            return {r[0] for r in rows if r[0]}
        finally:
            connection.close()
    except sqlite3.Error as e:
        log.error("预存已有告警失败: %s", e)
        return None


def select_new_items(items, pre_keys):
    """从结果 items 中切出新增告警（pre_keys=None 时全部视为新增，fail-visible）。"""
    if not items:
        return []
    if pre_keys is None:
        return list(items)
    return [a for a in items if a.get("dedupe_key") not in pre_keys]


# ============================ 消息构造 ============================

def _fmt_alert(idx, alert):
    severity = str(alert.get("severity") or "?")
    title = str(alert.get("title") or "").strip()
    detail = str(alert.get("detail") or "").strip().replace("\n", " ")
    if len(detail) > DETAIL_CHARS:
        detail = detail[:DETAIL_CHARS] + "…"
    rule = str(alert.get("rule") or "")
    code = str(alert.get("code") or "")
    trade_date = str(alert.get("trade_date") or "")
    head = "%d. [%s] %s · %s%s" % (
        idx, severity, code, title, ("（%s）" % trade_date) if trade_date else "")
    lines = [head]
    if detail:
        lines.append("   " + detail)
    if rule and rule not in (title or ""):
        lines.append("   规则: %s" % rule)
    return "\n".join(lines)


def build_message(run_result, new_items, date=None, top_n=None, error_note=None):
    """构造飞书文本消息。run_result 为 monitor.run_monitor 返回结构。

    error_note 非空时（运行失败场景）改为失败告警口径。
    """
    top_n = DEFAULT_TOP_N if top_n is None else int(top_n)
    date = date or time.strftime("%Y-%m-%d")
    pool = run_result.get("pool") or "watchlist"
    lines = []
    if error_note:
        lines.append("⚠️ 盘后批量监控 · 运行失败 · %s" % date)
    else:
        lines.append("📦 盘后批量监控 · %s（池: %s）" % (date, pool))
    scanned = run_result.get("scanned")
    if isinstance(scanned, int):
        lines.append("扫描 %d 只 | 告警 %s 条 | 新增 %d 条（high %s / medium %s / low %s）" % (
            scanned, run_result.get("alerts"), len(new_items),
            run_result.get("by_severity", {}).get("high", 0),
            run_result.get("by_severity", {}).get("medium", 0),
            run_result.get("by_severity", {}).get("low", 0)))
    if new_items:
        ordered = sorted(new_items, key=lambda a: (
            SEV_ORDER.index(a.get("severity")) if a.get("severity") in SEV_ORDER else 9,
            str(a.get("code") or "")))
        shown = ordered[:top_n]
        lines.append("")
        lines.append("新增告警：")
        for i, alert in enumerate(shown, 1):
            lines.append(_fmt_alert(i, alert))
        extra = len(ordered) - len(shown)
        if extra > 0:
            lines.append("…另 %d 条，见门户" % extra)
    if error_note:
        lines.append("")
        lines.append("错误: %s" % str(error_note)[:200])
        lines.append("处置: 查 launcher 日志与 monitor 引擎（见回执）")
    lines.append("")
    lines.append(DISCLAIMER)
    lines.append("明细: %s" % PORTAL_MONITOR_URL)
    return "\n".join(lines)


# ============================ 推送（8097 唯一通路） ============================

def push_alert(text, receive_id=None, critical=False, dry_run=False):
    """发一条飞书文本（kind=monitor:eod）。返回 {ok, why, message_id?, dry_run?}。

    dry_run=True 只打印不发送；真实发送经 news_collector.feishu_client（内部过 8097 闸，
    hub 拒绝/不可达返回失败，不回落直发——K-PUSH-003/012 判例）。
    """
    if dry_run:
        return {"ok": True, "dry_run": True, "text": text}
    if not receive_id:
        return {"ok": False, "why": "no receiver open_id（receivers.json 缺失或未配置个人）"}
    try:
        from news_collector import feishu_client
    except Exception as e:
        return {"ok": False, "why": "feishu_client import 失败: %s" % e}
    try:
        ok, why = feishu_client.send_msg(
            text, "text", receive_id=receive_id, receive_id_type="open_id",
            kind=KIND, critical=critical)
        return {"ok": bool(ok), "why": str(why)[:200]}
    except Exception as e:
        return {"ok": False, "why": "%s: %s" % (type(e).__name__, e)[:200]}


# ============================ 主流程 ============================

def _eod_dir(out_dir=None):
    if out_dir:
        return out_dir
    # 与引擎同根：ANALYSIS_WORK（env 优先，测试可重定向）-> analysis_work；
    # 未设 env 时回落 analysis.config.WORK（生产默认 C:\\项目\\analysis_work）。
    env = os.environ.get("ANALYSIS_WORK")
    if env:
        return os.path.join(env, "monitor", "eod")
    from . import config
    return os.path.join(config.WORK, "monitor", "eod")


def run_post_monitor(pool="watchlist", as_of=None, top_n=DEFAULT_TOP_N,
                     push=True, dry_run=False, out_dir=None,
                     run_monitor_fn=None, send_fn=None):
    """批后监控主流程。返回 (receipt, rc)。任何异常都被捕获进 receipt（fail-visible）。"""
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    date = (as_of or "")[:10] or time.strftime("%Y-%m-%d")
    receipt = {"ts": now, "date": date, "pool": pool, "as_of": as_of,
               "ok": False, "run": None, "new_items": [], "push": None, "rc": 3}
    if run_monitor_fn is None:
        from . import monitor
        run_monitor_fn = monitor.run_monitor

    # 1) 运行前预存已有告警（识别新增；读取失败 fail-visible 全算新增）
    pre_keys = existing_dedupe_keys()

    # 2) 真实运行 MON 引擎（去重落库由引擎负责）
    try:
        run_result = run_monitor_fn(pool=pool, as_of=as_of or None)
    except Exception as e:  # 引擎约定 fail-visible 不抛，双保险
        run_result = {"ok": False, "error": "%s: %s" % (type(e).__name__, e)}
    receipt["run"] = {k: run_result.get(k) for k in
                      ("ok", "run_id", "pool", "as_of", "scanned", "alerts",
                       "new_alerts", "by_severity", "error")}
    run_result = dict(run_result)

    # 3) 新增明细
    try:
        items = run_result.get("items") or []
    except Exception:
        items = []
    new_items = select_new_items(items, pre_keys)
    receipt["new_items"] = [
        {k: a.get(k) for k in ("code", "rule", "severity", "title", "trade_date")}
        for a in new_items[:50]
    ]

    # 4) 决定推送
    push_needed = bool(new_items) or not run_result.get("ok")
    if not push:
        receipt["push"] = {"skipped": "no-push-flag"}
    elif dry_run:
        message = build_message(run_result, new_items, date=date, top_n=top_n,
                                error_note=None if run_result.get("ok") else
                                str(run_result.get("error") or "unknown"))
        receipt["push"] = {"dry_run": True, "dry_run_needed": push_needed, "text": message}
    else:
        critical = (any(str(a.get("severity")) == "high" for a in new_items)
                    or not run_result.get("ok"))
        message = build_message(run_result, new_items, date=date, top_n=top_n,
                                error_note=None if run_result.get("ok") else
                                str(run_result.get("error") or "unknown"))
        if not push_needed:
            receipt["push"] = {"skipped": "clean day（无新增告警且运行成功）"}
        else:
            receive_id = resolve_personal_open_id()
            send_result = send_fn(message, receive_id, critical) if send_fn else \
                push_alert(message, receive_id=receive_id, critical=critical)
            receipt["push"] = dict(send_result, receive_id=receive_id or None)

    # 5) 退出码与 ok
    if not run_result.get("ok"):
        receipt["rc"] = 3
    elif push and not dry_run and push_needed and receipt["push"] and not receipt["push"].get("ok"):
        receipt["rc"] = 2
    else:
        receipt["rc"] = 0
    receipt["ok"] = receipt["rc"] == 0

    # 6) 回执落盘（monitor/eod/；失败不反噬 rc——但必须留下「没写」的痕迹）
    try:
        eod = _eod_dir(out_dir)
        os.makedirs(eod, exist_ok=True)
        with open(os.path.join(eod, "%s.json" % date), "w", encoding="utf-8") as f:
            json.dump(receipt, f, ensure_ascii=False, indent=1)
        with open(os.path.join(eod, "eod_history.jsonl"), "a", encoding="utf-8") as f:
            f.write(json.dumps({"ts": now, "date": date, "rc": receipt["rc"],
                                "push": receipt["push"].get("ok") if receipt["push"] else None},
                               ensure_ascii=False) + "\n")
    except Exception as e:
        receipt["receipt_write"] = "failed: %s" % e
        log.error("回执落盘失败: %s", e)
    return receipt, receipt["rc"]


# ============================ CLI ============================

def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m analysis.post_monitor",
                                 description="盘后批量监控运行 + 飞书告警推送（15:40 批后）")
    ap.add_argument("--pool", default="watchlist", help="股票池名（默认 watchlist）")
    ap.add_argument("--as-of", default=None, help="评估基准日 YYYY-MM-DD（默认今天）")
    ap.add_argument("--top", type=int, default=DEFAULT_TOP_N, help="飞书单列新增告警上限")
    ap.add_argument("--no-push", action="store_true", help="只跑监控与落回执，完全不发送飞书")
    ap.add_argument("--dry-run", action="store_true",
                    help="监控真实运行（落库），飞书只构造不发送")
    a = ap.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="[%(asctime)s] %(levelname)s %(message)s",
                        datefmt="%m-%d %H:%M:%S")
    receipt, rc = run_post_monitor(pool=a.pool, as_of=a.as_of, top_n=a.top,
                                   push=not a.no_push, dry_run=a.dry_run)
    print(json.dumps(receipt, ensure_ascii=False, default=str))
    return rc


if __name__ == "__main__":
    sys.exit(main())
