# -*- coding: utf-8 -*-
"""W41 死信自动补达（2026-10-26）：退避 + 次数封顶 + 独立补达流水。

设计：
  · 数据源：dead_letter.list_dead_letters（原行 + redeliveries 数组）；
  · 仅对**带 payload 的死信**自动补达（旧死信无 payload → 标注 legacy_no_payload，
    人工处理，不猜内容）；
  · 退避：第 1/2/3 次补达间隔 60s / 300s / 1800s；最多 3 次；
  · 每次尝试写独立补达行（dead_letter.mark_redelivered），不冒充原发送成功；
  · 状态落 work/redeliver_state.json（attempts/last_ts）。

T77（2026-11-20）+ D-20261127-001 接线：pending() 前置跑 redeliver_policy
三道闸（黑名单 / selftest 白名单 / 按 (target,payload) 跨 dead_id 次数上限）。
旧 CAP 按 dead_id 计，而死目标每次直发失败都会**新产生一条 dead_id**，
"每条死信 3 次"拦不住"同一目标无限重投"（2026-11-27 实测 61 条打向
ou_50a95455c7dffec1090ade400886d0d4 全失败）。run_once() 里对 ready 项
先 note_attempt（发送前计账，T92）+ 跨上限 alert_once，发送后 mark_result 回填。
被闸拦下的项写一条 skip 流水（log_skips=True 时，push_flow 行加可选 reason
键，8 个基字段结构不动——40 个消费方契约）。闸故障一律 fail-safe 退化为旧行为。
"""

from __future__ import annotations

import json
import os
import time

import dead_letter
import redeliver_policy as policy  # T77 三道闸（与 dead_letter 同目录同导入态）
import logging

HERE = os.path.dirname(os.path.abspath(__file__))
WORK = os.path.join(HERE, "work")
STATE = os.path.join(WORK, "redeliver_state.json")
BACKOFFS = [60, 300, 1800]
CAP = 3


def _state():
    try:
        with open(STATE, encoding="utf-8") as f:
            return json.load(f) or {}
    except (OSError, ValueError):
        return {}


def _save_state(st):
    try:
        os.makedirs(WORK, exist_ok=True)
        with open(STATE, "w", encoding="utf-8") as f:
            json.dump(st, f, ensure_ascii=False, indent=1)
    except OSError as exc:
        logging.getLogger(__name__).warning("silent-except %s: %s", "portal/redeliver.py", exc)


def _parse_ts(ts):
    try:
        from datetime import datetime

        return datetime.fromisoformat(str(ts)).timestamp()
    except (TypeError, ValueError):
        return 0.0


def pending(now=None):
    """→ 待补达列表（reason=ready/legacy_no_payload/exhausted/backoff +
    T77 三道闸：blacklist/selftest_target/max_retry）。

    2026-10-26 风暴修复：
      · 只处理原始死信（跳过 kind=dead_letter_redelivery 的补达失败回填行）；
      · 尝试次数取「账本补达行」与「state attempts」的较大值（防 list 截断丢计数）；
      · 单次最多扫 500 行。
    D-20261127-001：T77 三道闸前置（见模块 docstring）。
    """
    now = time.time() if now is None else now
    st = _state()
    out = []
    for r in dead_letter.list_dead_letters(500):
        dead_id = r.get("dead_id")
        if not dead_id:
            continue
        kind = str(r.get("kind") or "")
        if kind.startswith("dead_letter_redelivery"):
            continue
        reds = r.get("redeliveries") or []
        # 2026-12-01 阚泽：known_gap 永久跳过。
        # 背景：A0 裁定 D-20261130-001「不做 Agent 端点，OpenAPI 直发正式化」后，
        # _agent_webhook 从未配置，因此 why 含 "getaddrinfo failed" 的死信
        # （尝试连一个不存在的域名）永远不可能成功。原 pending() 只跳过
        # dead_letter_redelivery 与 redelivered_at，导致这 365 条被
        # feishu_bot_ws 的 _dispatch_patrol 每 5 分钟重投一轮、每轮最多 500 条，
        # 表现为「飞书一直在发消息、大量失败」。
        # 标记方式：dead_letters 记录里 known_gap=true（由清理脚本写入，
        # known_gap_reason 记裁定依据）。只跳过，不删除，证据保留可查。
        if r.get("known_gap"):
            continue
        if r.get("redelivered_at"):
            continue
        if any(x.get("ok") for x in reds):
            continue
        state_attempts = 0
        try:
            state_attempts = int((st.get(dead_id) or {}).get("attempts") or 0)
        except (TypeError, ValueError):
            state_attempts = 0
        attempts = max(len(reds), state_attempts)
        payload = r.get("payload")
        base = {
            "dead_id": dead_id,
            "kind": r.get("kind"),
            "channel": r.get("channel"),
            "target": r.get("target"),
            "why": r.get("why"),
            "attempts": attempts,
            "payload": payload,
        }
        # T77 三道闸前置（D-20261127-001）：blacklist / selftest_target /
        # max_retry（按 (target,payload) 跨 dead_id 累计——旧 per-dead_id
        # CAP 拦不住死目标不断新产生的 dead_id）。fail-safe：闸异常退化为
        # 旧行为，绝不阻断巡线。
        try:
            _g = policy.gate(base)
        except Exception:  # noqa: BLE001
            _g = None
        if _g:
            out.append(dict(base, reason=_g))
            continue
        if attempts >= CAP:
            out.append(dict(base, reason="exhausted"))
            continue
        if not payload:
            out.append(dict(base, reason="legacy_no_payload"))
            continue
        last = _parse_ts(reds[-1].get("ts")) if reds else _parse_ts(r.get("ts"))
        wait = BACKOFFS[min(attempts, len(BACKOFFS) - 1)]
        if now - last < wait:
            out.append(dict(base, reason="backoff", next_in=int(wait - (now - last))))
            continue
        out.append(dict(base, reason="ready"))
    return out


_GATE_REASONS = ("blacklist", "selftest_target", "max_retry")

# 同 (dead_id, reason) 只写一次 skip 流水（patrol 300s 重扫不刷屏）
_skip_logged = set()


def _log_skip_flow(item):
    """闸拦截写一条 skip 流水：kind 后缀沿用 push_admin_server._flow_gate_deny
    的 deny 惯例；reason 走 push_flow.record 的可选键（8 个基字段结构不动，
    40 个消费方契约——D-20261127-001）。fail-safe：写失败只丢观测，不阻断。"""
    key = (str(item.get("dead_id") or ""), str(item.get("reason") or ""))
    if key in _skip_logged:
        return
    _skip_logged.add(key)
    try:
        import sys as _sys

        root = os.path.dirname(HERE)
        if root not in _sys.path:
            _sys.path.insert(0, root)
        import push_flow

        push_flow.record(
            "dead_letter_redelivery|skip:%s" % str(item.get("reason") or "?")[:60],
            "redeliver-gate",
            item.get("target"),
            1,
            False,
            reason=str(item.get("reason") or "")[:80],
        )
    except Exception:  # noqa: BLE001
        pass


def run_once(sender, now=None, log_skips=False):
    """执行一轮补达。sender(payload, item) → (ok, message_id, why)。

    返回 {"tried":n,"ok":n,"fail":n,"skipped":{reason:n}}。
    """
    st = _state()
    # 风暴断路器：10 分钟内累计尝试 >100 次 → 本轮熔断并留痕
    now_ts = time.time() if now is None else now
    gw = st.get("_global") or {}
    try:
        win = float(gw.get("window_start") or 0)
        n = int(gw.get("n") or 0)
    except (TypeError, ValueError):
        win, n = 0.0, 0
    if now_ts - win > 600:
        win, n = now_ts, 0
    if n >= 100:
        return {
            "tried": 0,
            "ok": 0,
            "fail": 0,
            "skipped": {"storm_breaker": 1},
            "tripped": True,
            "window_n": n,
        }
    res = {"tried": 0, "ok": 0, "fail": 0, "skipped": {}}
    for item in pending(now):
        if item["reason"] != "ready":
            res["skipped"][item["reason"]] = res["skipped"].get(item["reason"], 0) + 1
            if log_skips and item["reason"] in _GATE_REASONS:
                _log_skip_flow(item)
            continue
        res["tried"] += 1
        # T77：按 (target,payload) 跨 dead_id 累计尝试（闸在 pending 前置，
        # 这里发送前计账、跨上限告警一次、发送后回填；全程 fail-safe，
        # 闸故障不得影响补达主链）
        try:
            _n, _crossed = policy.note_attempt(
                item.get("target"), item.get("payload")
            )
            if _crossed:
                try:
                    policy.alert_once(item.get("target"), item.get("payload"), _n)
                except Exception:  # noqa: BLE001
                    pass
        except Exception:  # noqa: BLE001
            pass
        try:
            ok, mid, why = sender(item.get("payload"), item)
        except Exception as e:  # noqa: BLE001
            ok, mid, why = False, None, "%s: %s" % (type(e).__name__, str(e)[:100])
        try:
            policy.mark_result(item.get("target"), item.get("payload"), bool(ok))
        except Exception:  # noqa: BLE001
            pass
        dead_letter.mark_redelivered(item["dead_id"], bool(ok), mid, why or "")
        st.setdefault(item["dead_id"], {}).update(
            {"attempts": item["attempts"] + 1, "last_ts": time.time(), "ok": bool(ok)}
        )
        if ok:
            res["ok"] += 1
        else:
            res["fail"] += 1
    st["_global"] = {"window_start": win, "n": n + res["tried"], "ts": time.time()}
    _save_state(st)
    return res


def default_sender(payload, item):
    """默认补达发送器：payload 文本 → 原目标（chat_id/open_id/union_id）。

    经 feishu_client.send_msg_tracked（默认 via_hub=True，fail-closed）；
    critical=True 表示补达不应被静默窗吞。返回 (ok, message_id, why)。
    """
    try:
        import sys as _sys

        root = os.path.dirname(HERE)
        nc = os.path.join(root, "news_collector")
        if nc not in _sys.path:
            _sys.path.insert(0, nc)
        from feishu_client import send_msg_tracked

        target = str(item.get("target") or "")
        if not target:
            return False, None, "无目标"
        if target.startswith("oc_"):
            rid = "chat_id"
        elif target.startswith("on_"):
            rid = "union_id"
        else:
            rid = "open_id"
        text = (
            payload
            if isinstance(payload, str)
            else json.dumps(payload, ensure_ascii=False)
        )
        ok, why, mid = send_msg_tracked(
            str(text)[:4000],
            "text",
            target,
            receive_id_type=rid,
            kind="dead_letter_redelivery",
            critical=True,
        )
        return bool(ok), mid, str(why or "")
    except Exception as e:  # noqa: BLE001
        return False, None, "%s: %s" % (type(e).__name__, str(e)[:100])


def summary():
    items = pending()
    by = {}
    for it in items:
        by[it["reason"]] = by.get(it["reason"], 0) + 1
    return {"pending": len(items), "by_reason": by, "cap": CAP, "backoffs": BACKOFFS}
