# -*- coding: utf-8 -*-
"""事件影响入口 API（`/api/event_impact/*`）—— 与通用基础版隔离。

职责边界（2026-12-13 t97）：
- **只做接线**：研究调 `event_impact.engine.run_event_study`，交易调
  `event_impact.trading.run_event_trade`（后者再调 `general_bt`）。本模块
  **不造撮合、不算收益、不推可知时点** —— 那些是 t93/t94 的引擎与桥的职责。
- **不收客户端信号**（B 档）：`trade` 只接受服务端签发的 `draft_id`。请求里
  出现 `signal_payload` 一律 400 且 **零 job**；伪造/过期 `draft_id` 同样 400。
- **只认显式快照根**：`snapshot_id` 必须在 `general_bt.contracts.allowed_snapshot_roots()`
  的白名单根下解析出来；不接受调用方给的任意路径。

鉴权/频控不在这里做：由 `portal_api.py` 的原闸门（token → 写频控）先过，本模块
只处理已通过闸门的请求。
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import secrets
import sys
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
_QBT = os.path.join(_ROOT, "quant_backtest")
if _QBT not in sys.path:
    sys.path.insert(0, _QBT)

# ---- 结果类型（本 API 自己的稳定外层；内层仍是被调模块的原 schema）----
SCHEMA_STUDY = "event_impact/study/v1"
SCHEMA_TRADE = "event_impact/trade/v1"
SCHEMA_DRAFT = "event_signal/v1"          # 草案契约（赵云页面按此渲染）
TRADE_KEYS = frozenset({"draft_id", "manual_review", "snapshot_id", "timing_policy"})
DRAFT_TTL_SEC = 24 * 3600

STUDY_PATH = "/api/event_impact/study"
DRAFT_PATH = "/api/event_impact/signal_draft"
TRADE_PATH = "/api/event_impact/trade"
RESULT_PATH = "/api/event_impact/result"

EVENT_IMPACT_ROUTES = {
    "POST": {STUDY_PATH: "study", DRAFT_PATH: "signal_draft", TRADE_PATH: "trade"},
    "GET": {RESULT_PATH: "result"},
}


# ----------------------------------------------------------------- 错误
def _err(status, code, msg, **extra):
    body = {"ok": False, "error_code": code, "error": msg}
    body.update(extra)
    return status, body


# ------------------------------------------------------- 快照：显式根解析
def draft_dir():
    """草案持久目录（可用 env 覆盖，测试用）。

    与快照根同源判定：默认落在 portal/ 下，**不跟随调用方给的路径**。
    """
    d = os.environ.get("EVENT_IMPACT_DRAFT_DIR", "").strip()
    if not d:
        d = os.path.join(_HERE, ".event_impact_drafts")
    os.makedirs(d, exist_ok=True)
    return d


def resolve_snapshot(snapshot_id):
    """`snapshot_id` → (目录, sha256)。只认白名单根下的子目录。

    根白名单来自 `general_bt.contracts.allowed_snapshot_roots()`（既有判据），
    调用方无法通过传 `snapshot_id="../../etc"` 逃出根。

    t139：解析完**立刻**过登记准入（与 general_bt.runner 同一真源），
    未登记者在任何事件研究/草案落盘前就 400。
    """
    from general_bt import contracts as gbc

    sid = (snapshot_id or "").strip()
    if not sid:
        raise ValueError("snapshot_id required")
    if os.path.isabs(sid) or os.sep in sid or "/" in sid or ".." in sid:
        raise ValueError("snapshot_id 只能是白名单根下的目录名，不得含路径分隔符")

    cands = []
    for root in gbc.allowed_snapshot_roots():
        cand = os.path.join(str(root), sid)
        if os.path.isdir(cand):
            cands.append(os.path.realpath(cand))
    if not cands:
        raise ValueError("snapshot_id 在白名单根下不存在：%s" % sid)
    if len(cands) > 1:
        raise ValueError("snapshot_id 在多个白名单根下重复，拒绝歧义解析：%s" % sid)

    path = cands[0]
    gbc.assert_snapshot_allowed(path)      # 既有判据：realpath 后再比，防 junction/symlink

    # 目录名必须与快照自带 manifest 的 snapshot_id 一致：防止「同 sha 不同名」被拿错口径。
    man = os.path.join(path, "snapshot_manifest.json")
    if os.path.isfile(man):
        with io.open(man, encoding="utf-8-sig") as f:
            m = json.load(f)
        declared = str((m or {}).get("snapshot_id") or "").strip()
        if declared and declared != sid:
            raise ValueError("snapshot_id 与 manifest.snapshot_id 不一致：%s vs %s"
                             % (sid, declared))
    # t139/t141：登记准入，与 general_bt.runner **同口径**——
    #   ① 存在性：assert_registered(sid)
    #   ② sha 一致性：assert_registry_consistent(entry, load_manifest(path), sid)
    # 两档都在**任何事件研究/草案落盘之前**做，失败即 400（ValueError 子类）。
    entry = gbc.assert_registered(sid)
    gbc.assert_registry_consistent(entry, gbc.load_manifest(path), sid)
    return path, _dir_sha256(path)


def _dir_sha256(path):
    """快照目录内容指纹（文件名+大小+内容的稳定哈希），用于把草案绑到具体快照。"""
    h = hashlib.sha256()
    for name in sorted(os.listdir(path)):
        fp = os.path.join(path, name)
        if not os.path.isfile(fp):
            continue
        h.update(name.encode("utf-8"))
        with open(fp, "rb") as f:
            h.update(f.read())
    return h.hexdigest()


# --------------------------------------------------------------- 输入校验
def _events_and_asof(payload):
    """从请求体取 events / asof / default_tz；缺即 400（不构造默认值）。"""
    events = payload.get("events")
    if not isinstance(events, list) or not events:
        raise ValueError("events 必填且必须是非空数组")
    asof = str(payload.get("asof") or "").strip()
    if len(asof) != 8 or not asof.isdigit():
        raise ValueError("asof 必填，形如 YYYYMMDD")
    tz = str(payload.get("default_tz") or "Asia/Shanghai").strip() or "Asia/Shanghai"
    # 对照组：研究引擎只用同锚等权市场（market_ew/v1，t93）。给别的 kind 一律拒，
    # 不静默替换成默认值——那会让调用方以为「我指定的基准生效了」。
    bm = payload.get("benchmark")
    if bm is not None:
        kind = str(bm.get("kind") if isinstance(bm, dict) else "").strip()
        if kind != "market_ew":
            raise ValueError("benchmark.kind 只接受 market_ew（同锚等权市场对照）；收到 %r" % (bm,))
    return events, asof, tz


# ------------------------------------------------------------------ 研究
def handle_study(payload):
    from event_impact.engine import run_event_study

    try:
        events, asof, tz = _events_and_asof(payload)
        snap_dir, snap_sha = resolve_snapshot(payload.get("snapshot_id"))
    except ValueError as exc:
        return _err(400, "bad_request", str(exc))

    horizons = payload.get("horizons") or [1, 3, 5]
    try:
        horizons = [int(h) for h in horizons]
    except (TypeError, ValueError):
        return _err(400, "bad_request", "horizons 必须是整数数组")

    try:
        res = run_event_study(events, snap_dir, asof, horizons=tuple(horizons),
                              open_time=str(payload.get("open_time") or "09:30"),
                              default_tz=tz)
    except Exception as exc:                      # 引擎侧 ContractError 等
        return _err(400, "engine_rejected", "%s: %s" % (type(exc).__name__, exc))

    body = {
        "schema": SCHEMA_STUDY, "ok": True,
        "request": {"asof": asof, "snapshot_id": payload.get("snapshot_id"),
                    "default_tz": tz, "horizons": horizons,
                    "n_events_in": len(events)},
        "snapshot": {"sha256": snap_sha},
        "result": res,                             # 原样：event_study/result/v1
        "note": "研究结论（T0 收盘为基准，不假设可成交），不等于交易收益。",
    }
    return 200, body


# ------------------------------------------------------------ 信号草案
def handle_signal_draft(payload):
    from event_impact.trading import plan_event_trades

    try:
        events, asof, tz = _events_and_asof(payload)
        snap_dir, snap_sha = resolve_snapshot(payload.get("snapshot_id"))
    except ValueError as exc:
        return _err(400, "bad_request", str(exc))

    try:
        planned, rejected = plan_event_trades(
            events, snap_dir, asof, default_tz=tz,
            provided_trading_day=payload.get("trading_day"))
    except Exception as exc:
        return _err(400, "engine_rejected", "%s: %s" % (type(exc).__name__, exc))

    plan = planned.get("plan") or []
    # 回测窗口参数在**草案期**绑定：trade 请求体按裁 B 只有四键，不能带 params。
    # 缺 d0/d1 时桥会在执行前拒（params missing），所以这里先挡，不落草案。
    params = payload.get("params")
    if not isinstance(params, dict):
        return _err(400, "bad_params", "params 必填（含 d0/d1 回测窗口），草案期绑定")
    for k in ("d0", "d1"):
        v = str(params.get(k) or "").strip()
        if len(v) != 8 or not v.isdigit():
            return _err(400, "bad_params", "params.%s 必填，形如 YYYYMMDD" % k)
    signals = [{"symbol": p["symbol"], "signal_date": p["signal_date"],
                "event_id": p.get("event_id"), "action": "buy",
                "available_at": p.get("available_at"), "delay_days": p.get("delay_days"),
                "pit": "timestamp"} for p in plan]
    # 被拒事件一并标 pit，便于页面把 date_only/unknown 显式列出（不是隐去）
    rejected_view = []
    for r in rejected:
        reason = r.get("reason")
        pit = "date_only" if reason == "timestamp_granularity_date" else (
            "unknown" if reason in ("timezone_missing", "clock_anomaly") else "unknown")
        rejected_view.append(dict(r, pit=pit))

    draft_id = "d_" + secrets.token_urlsafe(18)
    now = int(time.time())
    rec = {
        "draft_id": draft_id, "schema": SCHEMA_DRAFT,
        "strategy_id": str(payload.get("strategy_id") or "event_bridge"),
        "strategy_version": str(payload.get("strategy_version") or "1"),
        "asof": asof, "default_tz": tz, "params": params,
        "snapshot_id": payload.get("snapshot_id"), "snapshot_sha256": snap_sha,
        # 绑定原始事实：事件原文 + 原始时戳，交易时**只用它重推**，不采信客户端
        "events": events,
        "signals": signals, "rejected": rejected_view,
        "created_at": now, "expires_at": now + DRAFT_TTL_SEC,
        "manual_review_required": True,
    }
    path = os.path.join(draft_dir(), draft_id + ".json")
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(rec, f, ensure_ascii=False)
    os.replace(tmp, path)

    draft = {k: rec[k] for k in ("draft_id", "schema", "strategy_id", "strategy_version",
                                 "asof", "snapshot_id", "snapshot_sha256", "params", "signals",
                                 "rejected", "expires_at")}
    return 200, {"schema": SCHEMA_DRAFT, "ok": True, "draft": draft,
                 "note": "草案是研究候选，NOT_TRADABLE；交易必须另经 trade 入口人工确认。"}


def load_draft(draft_id):
    """服务端真源：只认磁盘上的草案。找不到/过期/损坏 → ValueError。"""
    did = str(draft_id or "").strip()
    if not did or not did.startswith("d_") or "/" in did or "\\" in did or ".." in did:
        raise ValueError("draft_id 非法（只接受服务端签发值）")
    path = os.path.join(draft_dir(), did + ".json")
    if not os.path.isfile(path):
        raise ValueError("draft_id 不存在或已被清理")
    with open(path, encoding="utf-8-sig") as f:
        rec = json.load(f)
    if int(rec.get("expires_at") or 0) < int(time.time()):
        raise ValueError("draft_id 已过期（TTL %d 秒）" % DRAFT_TTL_SEC)
    if rec.get("draft_id") != did:
        raise ValueError("草案内容与 draft_id 不匹配")
    return rec


# ------------------------------------------------------------------ 交易
def handle_trade(payload):
    from event_impact.trading import run_event_trade

    # ① 客户端信号一律拒（在解析其它字段之前判，保证零副作用）
    if not isinstance(payload, dict):
        return _err(400, "bad_request", "body 必须是 JSON 对象")
    if "signal_payload" in payload or "signals" in payload:
        return _err(400, "client_payload_not_accepted",
                    "事件交易入口不接受 signal_payload/signals；只接受服务端 draft_id",
                    job=None)

    # ② 四键严格相等（多一键即拒，防夹带）
    keys = frozenset(payload.keys())
    if keys != TRADE_KEYS:
        return _err(400, "bad_request",
                    "trade 请求体必须严格等于 %s；实际 %s"
                    % (sorted(TRADE_KEYS), sorted(keys)))
    if payload.get("manual_review") is not True:
        return _err(400, "manual_review_required", "manual_review 必须为 true（人工核对确认）")
    if str(payload.get("timing_policy") or "") != "strict_close":
        return _err(400, "bad_request", "timing_policy 只接受 strict_close")

    # ③ 草案必须存在、未过期
    try:
        rec = load_draft(payload.get("draft_id"))
    except ValueError as exc:
        return _err(400, "bad_draft_id", str(exc), job=None)
    if str(payload.get("snapshot_id") or "") != str(rec.get("snapshot_id") or ""):
        return _err(400, "snapshot_mismatch",
                    "trade 的 snapshot_id 与草案绑定的不一致", job=None)

    # ④ 快照与草案绑定的 sha 一致（防「草案指向的目录被换掉」）
    try:
        snap_dir, snap_sha = resolve_snapshot(rec["snapshot_id"])
    except ValueError as exc:
        return _err(400, "bad_snapshot", str(exc), job=None)
    if snap_sha != rec.get("snapshot_sha256"):
        return _err(409, "snapshot_changed",
                    "快照内容与草案签发时不一致（sha256 变了），请重新生成草案", job=None)

    # ⑤ 用服务端存的原始事件重推，绝不采信客户端
    events = rec.get("events") or []
    if not events:
        return _err(400, "bad_draft", "草案缺原始事件，无法重推", job=None)

    params = dict(rec.get("params") or {})
    params.update({"strategy_id": rec.get("strategy_id") or "event_bridge",
                   "strategy_version": rec.get("strategy_version") or "1"})
    status, body = run_event_trade(
        events, snap_dir, rec["asof"], params,
        client_payload=None, client_trading_day=None,
        default_tz=rec.get("default_tz") or "Asia/Shanghai")
    if status != 200:
        return status, body
    body = dict(body)
    body["schema"] = SCHEMA_TRADE
    body["draft_id"] = rec["draft_id"]
    # 事件入口签发**独立** job id：桥返回的 job 就是 general_bt 的作业号，
    # 若直接对外，普通回测 job 也能经事件 result 查回（负控实测抓到过）。
    _base_job = body.get("base_job") or (body.get("result") or {}).get("base_job")
    body["base_job"] = _base_job
    _event_job = "ev_" + secrets.token_urlsafe(12)
    body["job"] = _event_job
    _record_event_job(_event_job, rec, body)
    body["request"] = {"draft_id": rec["draft_id"], "asof": rec["asof"],
                       "snapshot_id": rec["snapshot_id"], "timing_policy": "strict_close",
                       "manual_review": True}
    return 200, body


# ------------------------------------------------------------------ 结果
def _event_job_dir():
    d = os.path.join(draft_dir(), "jobs")
    os.makedirs(d, exist_ok=True)
    return d


def _record_event_job(job, rec, body):
    """把「事件 job」落盘：只有这里登记过的 job 才能被 result 入口查回来。

    绑定：draft_id / 事件哈希 / 快照 sha / base_job（general_bt 的 job）。
    没有这张表，`result` 就成了「任意 general_bt job 的裸转发」——
    前端可以把普通回测结果当事件交易展示。
    """
    rec_out = {
        "job": job, "schema": SCHEMA_TRADE, "draft_id": rec.get("draft_id"),
        "event_hash": _events_hash(rec.get("events") or []),
        "snapshot_id": rec.get("snapshot_id"),
        "snapshot_sha256": rec.get("snapshot_sha256"),
        "base_job": body.get("base_job") or (body.get("result") or {}).get("base_job"),
        "created_at": int(time.time()),
        "payload": body.get("result") or body,
    }
    path = os.path.join(_event_job_dir(), job + ".json")
    tmp = path + ".tmp"
    with io.open(tmp, "w", encoding="utf-8") as f:
        json.dump(rec_out, f, ensure_ascii=False)
    os.replace(tmp, path)


def _events_hash(events):
    h = hashlib.sha256()
    for ev in events:
        h.update(json.dumps(ev, sort_keys=True, ensure_ascii=False).encode("utf-8"))
    return h.hexdigest()


def handle_result(query):
    """GET /api/event_impact/result?job=

    只认**事件入口自己登记过**的 job。陌生 job（包括合法的 general_bt 普通回测）
    一律 404 `not_an_event_job` —— 不允许把通用裸结果包装成事件报告。
    """
    job = ""
    if isinstance(query, dict):
        job = str(query.get("job") or "").strip()
    elif isinstance(query, str):
        for kv in query.split("&"):
            if not kv:
                continue
            k, _, v = kv.partition("=")
            if k.strip() == "job":
                job = v.strip()
    if not job:
        return _err(400, "bad_request", "job 必填")
    if "/" in job or "\\" in job or ".." in job:
        return _err(400, "bad_request", "job 非法")

    path = os.path.join(_event_job_dir(), job + ".json")
    if not os.path.isfile(path):
        return _err(404, "not_an_event_job",
                    "该 job 不是事件交易入口签发的事件作业（普通回测 job 不可冒充事件报告）")
    with io.open(path, encoding="utf-8-sig") as f:
        rec = json.load(f)
    return 200, {"ok": True, "job": job, "schema": SCHEMA_TRADE,
                 "request": {"draft_id": rec.get("draft_id"),
                             "snapshot_id": rec.get("snapshot_id")},
                 "binding": {"event_hash": rec.get("event_hash"),
                             "snapshot_sha256": rec.get("snapshot_sha256"),
                             "base_job": rec.get("base_job")},
                 "result": rec.get("payload")}


# ------------------------------------------------------------ 统一分派
HANDLERS = {"study": handle_study, "signal_draft": handle_signal_draft,
            "trade": handle_trade}


def handle(method, path, query=None, payload=None):
    """portal 分发表入口：返回 (status, body)。"""
    method = (method or "").upper()
    path = (path or "").split("?")[0].rstrip("/") or "/"
    table = EVENT_IMPACT_ROUTES.get(method, {})
    name = table.get(path)
    if name is None:
        return _err(404, "no_such_route", "no such route: %s %s" % (method, path))
    if name == "result":
        return handle_result(query)
    return HANDLERS[name](payload if isinstance(payload, dict) else {})
