# -*- coding: utf-8 -*-
"""T77（2026-11-20）：死信补达的三道闸。

背景（实测，见 deliverables/2026-11-20_T77_push_flow重投闸门_执行说明.md）
  · push_flow.jsonl 里 6,547/23,685（27.6%）是 kind=dead_letter_redelivery，成功率仅 3.0%；
  · 其中 5,587 条（85.3%）打在 `ou_deadpayload_selftest_w41` —— 一个**永不会成功**的
    selftest open_id，全部来自 2026-10-26 那场死信风暴；
  · 剩下的主要是 `oc_16ed759795430734a90a7850ba33bec1`（今日 434 条、成功 1）；
  · 现有 CAP=3 是**按 dead_id** 计的，而同一个死目标会不断**产生新的 dead_id**，
    所以"每条死信 3 次"拦不住"同一目标无限重投"。

三道闸（都在 pending() 里前置判定，不触碰发送逻辑）
  ① 黑名单（policy.blacklist）：已知永不成功的目标，命中即 `skip:blacklist`
  ② selftest 白名单（policy.selftest_targets）：只允许在显式测试模式
     （环境变量 PUSH_ALLOW_SELFTEST=1 或 policy.test_mode=true）下发送，
     否则 `skip:selftest_target`
  ③ 次数上限（policy.max_attempts_per_payload，默认 3）：按
     `(target, sha256(payload))` **跨 dead_id 累计**，超限 `skip:max_retry`，
     并只写**一次**告警（policy.alert_state 记 key → 已告警）

为什么闸放在 pending() 而不是 default_sender()
  pending() 是"要不要发"的唯一决策点，run_once() 只消费 reason=="ready"；
  放这里可以保证三种跳过原因都出现在统计里（run_once 的 skipped 计数），
  且不会误伤 feishu_client / push_admin_server 等其它发送路径（本单不改它们）。

配置文件
  portal/work/redeliver_policy.json（缺失时自动用内置默认值并落盘，便于运维改）
    {
      "blacklist": ["ou_deadpayload_selftest_w41"],
      "selftest_targets": ["ou_deadpayload_selftest_w41"],
      "selftest_marker": "selftest",
      "max_attempts_per_payload": 3,
      "attempts_ttl_hours": 72,
      "enabled": true
    }
  计数器/告警状态
    portal/work/redeliver_attempts.json   {"<key>": {"n": 3, "first_ts": ..., "last_ts": ...}}
    portal/work/redeliver_alerts.jsonl    每次跨越上限只追加一行（一次性）
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import contextlib
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
WORK = os.path.join(HERE, "work")
POLICY_PATH = os.path.join(WORK, "redeliver_policy.json")
ATTEMPTS_PATH = os.path.join(WORK, "redeliver_attempts.json")
ALERTS_PATH = os.path.join(WORK, "redeliver_alerts.jsonl")

DEFAULT_POLICY = {
    "enabled": True,
    # 已知永不成功的目标：命中即不重投（按前缀匹配）
    "blacklist": ["ou_deadpayload_selftest_w41"],
    # 测试专用目标：仅在测试模式下发
    "selftest_targets": ["ou_deadpayload_selftest_w41"],
    # 目标名里出现该片段也视为 selftest（新测试目标不必改配置即可被拦）
    "selftest_marker": "selftest",
    # 同一 (target, payload) 跨 dead_id 的累计尝试上限
    "max_attempts_per_payload": 3,
    # 计数过期（小时）：超过该窗口的旧计数不再参与判定，避免永久封死一个目标
    "attempts_ttl_hours": 72,
}

_lock = threading.Lock()

# 线程锁只防同进程并发；跨进程（两个 redeliver 同时跑）必须再加文件锁，
# 否则 read-modify-write 会互相覆盖计数（T92 审计：双跑会把 attempts 写丢）。
_LOCK_PATH = ATTEMPTS_PATH + ".lock"


@contextlib.contextmanager
def _file_lock(timeout=10.0):
    """跨进程独占锁（Windows: msvcrt.locking；其它平台退化为线程锁）。"""
    os.makedirs(WORK, exist_ok=True)
    fh = open(_LOCK_PATH, "a+b")
    locked = False
    try:
        if os.name == "nt":
            import msvcrt
            deadline = time.time() + max(1.0, float(timeout))
            while True:
                try:
                    fh.seek(0)
                    msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
                    locked = True
                    break
                except OSError:
                    if time.time() >= deadline:
                        raise
                    time.sleep(0.05)
        yield
    finally:
        if locked:
            try:
                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
            except OSError:
                pass
        fh.close()


def _log():
    return logging.getLogger(__name__)


def _read_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def _write_json(path, obj):
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False, indent=1)
        os.replace(tmp, path)
        return True
    except OSError as exc:
        _log().warning("silent-except redeliver_policy write %s: %s", path, exc)
        return False


def load_policy(force=False):
    """读策略；缺失则落默认值（便于运维直接改文件）。"""
    if not force:
        cached = getattr(load_policy, "_cache", None)
        if cached is not None:
            return cached
    pol = dict(DEFAULT_POLICY)
    got = _read_json(POLICY_PATH, None)
    if isinstance(got, dict):
        pol.update({k: v for k, v in got.items() if k in DEFAULT_POLICY})
    else:
        _write_json(POLICY_PATH, DEFAULT_POLICY)
    load_policy._cache = pol
    return pol


def reset_cache():
    load_policy._cache = None


# ── ① 黑名单 / ② selftest 白名单 ───────────────────────────
def _match_any(target, patterns):
    t = str(target or "")
    for p in patterns or ():
        p = str(p or "")
        if not p:
            continue
        if t == p or t.startswith(p):
            return p
    return None


def test_mode():
    """显式测试模式：环境变量 PUSH_ALLOW_SELFTEST=1，或 policy.test_mode=true。"""
    env = str(os.environ.get("PUSH_ALLOW_SELFTEST", "")).strip().lower()
    if env in ("1", "true", "yes", "on"):
        return True
    return bool(load_policy().get("test_mode"))


def target_gate(target):
    """→ None（放行）/ "blacklist" / "selftest_target"。"""
    pol = load_policy()
    if not pol.get("enabled", True):
        return None
    hit = _match_any(target, pol.get("blacklist"))
    if hit:
        return "blacklist"
    marker = str(pol.get("selftest_marker") or "")
    is_self = bool(_match_any(target, pol.get("selftest_targets"))) or (
        bool(marker) and marker in str(target or "")
    )
    if is_self and not test_mode():
        return "selftest_target"
    return None


# ── ③ 次数上限（按 target+payload 跨 dead_id 累计）────────────
def attempt_key(target, payload):
    """跨 dead_id 的计数键 = sha256(target + 长度 + **完整** payload)。

    2026-11-20 T92 修复：原实现只取 `payload[:2000]` → 前 2000 字符相同的两条不同消息
    （典型：日报/周报这类长文本模板，前缀固定、差异在末尾）会共用同一个计数，
    累计到 CAP 后互相把对方判成 `skip:max_retry`，**消息被静默丢弃**。
    现在把完整文本与长度一起入键；版本前缀 `v2|` 保证新旧键不会撞在一起
    （升级当次旧键的计数自然作废——它们本来就是错的）。
    """
    text = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False, sort_keys=True)
    text = str(text or "")
    h = hashlib.sha256()
    h.update(b"v2|")
    h.update(str(target or "").encode("utf-8", "replace"))
    h.update(b"\x00")
    h.update(str(len(text)).encode("ascii"))          # 长度入键：同前缀不同长度也不再相撞
    h.update(b"\x00")
    h.update(text.encode("utf-8", "replace"))          # 全文，不截断
    return h.hexdigest()[:32]


def _load_attempts():
    return _read_json(ATTEMPTS_PATH, {})


def _prune(attempts, ttl_hours):
    cutoff = time.time() - max(1, int(ttl_hours)) * 3600
    out = {}
    for k, v in attempts.items():
        try:
            if float(v.get("last_ts") or 0) >= cutoff:
                out[k] = v
        except (TypeError, ValueError, AttributeError):
            continue
    return out


def attempts_for(target, payload):
    pol = load_policy()
    key = attempt_key(target, payload)
    with _lock:
        with _file_lock():
            attempts = _prune(_load_attempts(), pol.get("attempts_ttl_hours", 72))
    try:
        return int((attempts.get(key) or {}).get("n") or 0)
    except (TypeError, ValueError):
        return 0


def max_retry_gate(target, payload):
    """→ None 放行 / "max_retry"（已达上限）。"""
    pol = load_policy()
    if not pol.get("enabled", True):
        return None
    cap = int(pol.get("max_attempts_per_payload") or 3)
    if attempts_for(target, payload) >= cap:
        return "max_retry"
    return None


def note_attempt(target, payload, ok=False):
    """记一次尝试；返回 (n, crossed)——crossed=True 表示本次刚好跨过上限。"""
    pol = load_policy()
    if not pol.get("enabled", True):
        return 0, False
    cap = int(pol.get("max_attempts_per_payload") or 3)
    key = attempt_key(target, payload)
    now = time.time()
    with _lock:
        with _file_lock():          # T92：跨进程 read-modify-write
            attempts = _prune(_load_attempts(), pol.get("attempts_ttl_hours", 72))
            row = attempts.get(key) or {"n": 0, "first_ts": now}
            n = int(row.get("n") or 0) + 1
            row.update({"n": n, "last_ts": now, "target": str(target or "")[:120],
                        "ok": bool(ok)})
            attempts[key] = row
            _write_json(ATTEMPTS_PATH, attempts)
    return n, (n == cap + 1 or n == cap)


def mark_result(target, payload, ok=False):
    """发送完成后补记结果（T92：计数已前移到发送之前，结果随后回填）。"""
    pol = load_policy()
    if not pol.get("enabled", True):
        return False
    key = attempt_key(target, payload)
    try:
        with _lock:
            with _file_lock():
                attempts = _prune(_load_attempts(), pol.get("attempts_ttl_hours", 72))
                row = attempts.get(key)
                if not row:
                    return False
                row["ok"] = bool(ok)
                row["last_ts"] = time.time()
                attempts[key] = row
                return _write_json(ATTEMPTS_PATH, attempts)
    except Exception as exc:  # noqa: BLE001 - 补记失败不该影响投递结论
        _log().warning("silent-except redeliver_policy mark_result: %s", exc)
        return False


def alert_once(target, payload, n, reason="max_retry"):
    """跨越上限只告警一次（按 key 去重，落 redeliver_alerts.jsonl + 进程日志）。"""
    pol = load_policy()
    cap = int(pol.get("max_attempts_per_payload") or 3)
    key = attempt_key(target, payload)
    state = _read_json(os.path.join(WORK, "redeliver_alert_state.json"), {})
    if key in state:
        return False
    state[key] = {"ts": time.time(), "target": str(target or "")[:120], "n": n,
                  "reason": reason}
    _write_json(os.path.join(WORK, "redeliver_alert_state.json"), state)
    row = {
        "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "kind": "redeliver_cap_alert",
        "reason": reason,
        "target": str(target or "")[:120],
        "attempts": n,
        "cap": cap,
        "key": key,
        "advice": (
            "该 (target,payload) 已连续失败 %d 次（上限 %d），已停止重投。"
            "请确认目标是否仍可达（机器人是否在群/是否被踢/是否跨 app open_id），"
            "修复后删除 portal/work/redeliver_attempts.json 中对应 key 或等待 TTL 过期。"
            % (n, cap)
        ),
    }
    try:
        os.makedirs(WORK, exist_ok=True)
        with open(ALERTS_PATH, "a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    except OSError as exc:
        _log().warning("silent-except redeliver_policy alert append: %s", exc)
    _log().warning(
        "REDELIVER_CAP_ALERT target=%s attempts=%d cap=%d key=%s",
        row["target"], n, cap, key,
    )
    return True


def gate(item):
    """pending() 用：→ None 放行 / 具体跳过原因。"""
    target = item.get("target")
    payload = item.get("payload")
    g = target_gate(target)
    if g:
        return g
    return max_retry_gate(target, payload)


def stats_snapshot():
    pol = load_policy()
    attempts = _prune(_load_attempts(), pol.get("attempts_ttl_hours", 72))
    alerts = _read_json(os.path.join(WORK, "redeliver_alert_state.json"), {})
    return {
        "policy": pol,
        "test_mode": test_mode(),
        "tracked_keys": len(attempts),
        "over_cap": sum(1 for v in attempts.values()
                        if int(v.get("n") or 0) >= int(pol.get("max_attempts_per_payload") or 3)),
        "alerts_sent": len(alerts),
    }
