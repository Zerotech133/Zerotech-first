# -*- coding: utf-8 -*-
"""通用基础回测：一次完整运行（快照 → 信号 → 执行 → 结果 → 落状态）。

对外只有一个入口 `run_general_job(payload)`，返回 (http_status, body_dict)。
HTTP 层（portal/api_backtest_general.py）只做转调，保证**所有错误都是 JSON**。
"""
from __future__ import annotations

import os
import traceback

from . import contracts, data, engine, signals, store
from .contracts import ContractError, UNKNOWN


def run_general_job(payload):
    """payload: {"strategy_id", "snapshot_dir", "params", "signal_payload"?}

    返回 (status_code, body)。**400 一律在写状态之前**，保证坏数据不落生产。
    """
    try:
        return _run(payload)
    except ContractError as exc:
        return 400, {"ok": False, "error": str(exc)}
    except Exception as exc:  # 兜底：也要是 JSON，不能让框架吐 HTML
        return 500, {"ok": False,
                     "error": "internal error: %s" % exc,
                     "error_detail": traceback.format_exc()[-2000:]}


def _run(payload):
    if not isinstance(payload, dict):
        raise ContractError("payload must be an object")
    strategy_id = payload.get("strategy_id")
    if not strategy_id:
        raise ContractError("strategy_id required")
    snapshot_dir = contracts.assert_snapshot_allowed(payload.get("snapshot_dir"))
    if not os.path.isdir(snapshot_dir):
        raise ContractError("snapshot_dir not found: %r" % snapshot_dir)

    params = contracts.effective_params(payload.get("params") or {})
    # 生效参数里补齐策略标识，便于前端「全量渲染」时不缺项
    params["strategy_id"] = strategy_id
    params["snapshot_dir"] = snapshot_dir

    snap = contracts.load_manifest(snapshot_dir)
    # t113：清单声明的 sha256 必须与文件实测一致，否则一律拒（早于任何 job 状态写入）
    contracts.assert_manifest_consistent(snap)
    bars = data.load_bars(snapshot_dir, adjust=params.get("adjust", "none"))
    cal = data.calendar_of(bars)
    # 写状态**之前**做执行期校验：缺涨跌停列等错误不得留下任何 job 文件
    engine._require_limit_columns(bars, params.get("limit_check", False))

    # t139 准入顺序：白名单 → manifest/数据基本校验（上面已做，坏数据的原始错误优先暴露）
    # → **登记准入** → 任何 job 状态写入。未登记/登记文件缺失都在 try_claim 之前 400。
    entry = contracts.assert_registered(snap.get("snapshot_id"))
    contracts.assert_registry_consistent(entry, snap, snap.get("snapshot_id"))
    _tradable, _tradable_reason = contracts.tradability(snap, entry)

    if payload.get("signal_payload") is not None:
        sig = contracts.validate_signal_doc(payload["signal_payload"])
        if sig["strategy_id"] != strategy_id:
            raise ContractError("signal_payload.strategy_id %r != request %r"
                                % (sig["strategy_id"], strategy_id))
        # 外部信号：strategy_id 是**声明**，不要求已注册（通用接入面）
        # 只有在「由平台生成信号」的路径上才要求注册（见 else 分支）
    else:
        gen = signals.ensure_strategy(strategy_id)
        sig = gen(bars, cal, asof=params["d1"],
                  **(payload.get("signal_params") or {}))
    params["strategy_version"] = sig["strategy_version"]

    digest = store.input_digest(strategy_id, params, sig, snap["sha256"], snap)
    job = store.job_id_for(digest)

    # t123：审计三件套（信号原文 / 代码版本 / 提交主体）随状态落盘
    audit = store.audit_fields(sig, payload.get("actor"))
    running_doc = {"job": job, "status": "running", "input_digest": digest,
                   "strategy_id": strategy_id, "params": params,
                   "snapshot": snap, "created_at": _now(),
                   "started_at": _now(), "owner_pid": os.getpid()}
    running_doc.update(audit)

    # 并发单跑：O_EXCL 认领；已存在则判 running 是否已 stale（t129）
    claimed = store.try_claim(job, running_doc)
    if not claimed:
        verdict, prev = store.running_verdict(job)
        prev = prev or {}
        if prev.get("input_digest") not in (None, digest):
            return 409, {"ok": False, "job": job,
                         "error": "job id collision with different input; refusing to reuse"}
        if verdict == "done":
            # t141 R1：复用分支**不得直接返回旧视图**。
            # 旧 state 里的 tradable 是当初那次登记的结论；若登记已降级
            # （research_ok → mechanism_only），复用会把它当成新结论。
            # 这里用本次 `_tradable/_tradable_reason/entry.purpose` 覆盖并**落盘**，
            # 让后续 get_result 读到的就是当前准入 —— 不改其他字段，不动审计三件套。
            prev_doc = store.read_state(job) or {}
            prev_res = prev_doc.get("result")
            if isinstance(prev_res, dict):
                new_res = dict(prev_res)
                new_res["tradable"] = _tradable
                new_res["tradable_reason"] = _tradable_reason
                new_res["tradable_purpose"] = (entry or {}).get("purpose")
                new_res["tradable_refreshed_by"] = "t141 reuse"
                new_doc = dict(prev_doc)
                new_doc["result"] = new_res
                store.write_state(job, new_doc)
            return 200, {"ok": True, "job": job, "status": "done", "reused": True,
                         "tradable": _tradable, "tradable_reason": _tradable_reason}
        if verdict == "stale":
            # 持有者已死且超阈值：接管重跑，并把原持有者写进 taken_over_from
            running_doc = store.takeover(job, running_doc, prev)   # 留痕一路带到终态
            claimed = True
        elif verdict == "unknown_owner":
            # 老 state 无 owner_pid：无法判定存活 ⇒ 不抢，留痕
            return 200, {"ok": True, "job": job, "status": "running",
                         "deduped": True, "stale_unknown_owner": True}
        else:
            # 另一个请求正在算（或未到阈值）：不重复计算
            return 200, {"ok": True, "job": job, "status": prev.get("status", "running"),
                         "deduped": True}
    if not claimed:
        return 200, {"ok": True, "job": job, "status": "running", "deduped": True}
    try:
        result = engine.run_engine(bars, cal, sig, params, snap)
        # t131/t139：准入标记放 result **顶层**；三态由 registry purpose 决定（缺失 → None + 原因）
        result["tradable"] = _tradable
        result["tradable_reason"] = _tradable_reason
        result["tradable_purpose"] = (entry or {}).get("purpose")
    except ContractError as exc:
        store.write_state(job, {"job": job, "status": "failed", "input_digest": digest,
                                "error": str(exc), "error_detail": "",
                                "signals": audit["signals"],
                                "engine_git_commit": audit["engine_git_commit"],
                                "actor": audit["actor"],
                                "finished_at": _now()})
        return 400, {"ok": False, "job": job, "status": "failed", "error": str(exc)}
    except Exception as exc:
        tb = traceback.format_exc()[-2000:]
        store.write_state(job, {"job": job, "status": "failed", "input_digest": digest,
                                "error": "internal error: %s" % exc,
                                "error_detail": tb,
                                "signals": audit["signals"],
                                "engine_git_commit": audit["engine_git_commit"],
                                "actor": audit["actor"], "finished_at": _now()})
        return 500, {"ok": False, "job": job, "status": "failed",
                     "error": "internal error: %s" % exc, "error_detail": tb}

    store.write_state(job, {"job": job, "status": "done", "input_digest": digest,
                            "strategy_id": strategy_id, "params": params,
                            "snapshot": snap, "result": result,
                            "signals": audit["signals"],
                            "engine_git_commit": audit["engine_git_commit"],
                            "actor": audit["actor"],
                            "owner_pid": os.getpid(),
                            "taken_over_from": running_doc.get("taken_over_from"),
                            "finished_at": _now()})
    return 200, {"ok": True, "job": job, "status": "done"}


def get_result(job):
    if not job or not isinstance(job, str):
        return 400, {"ok": False, "error": "job required"}
    view = store.get_public(job)
    if view is None:
        return 404, {"ok": False, "error": "job not found", "job": job}
    return 200, view


def schema_doc():
    # 2026-12-13 t87：params 自描述**从 effective_params 派生**，不再手抄一份
    # （原来抄的是 `cost`，实现真正认的是 `cost_per_side` —— 自描述与实现不同源）。
    _probe = {"d0": "20000101", "d1": "20000102"}
    keys = list(contracts.effective_params(_probe))
    _desc = {"d0": "YYYYMMDD", "d1": "YYYYMMDD", "top_n": "int", "slot_pct": "float",
             "cost_per_side": "float（单边）", "cost_round_trip": "float(derived=2×per_side)",
             "slippage_bps": "float", "limit_check": "bool", "max_defer_days": "int",
             "init_cash": "float", "adjust": "none|qfq"}
    return {
        "ok": True,
        "versions": {"engine": contracts.ENGINE_VERSION,
                     "data": contracts.SCHEMA_DATA,
                     "signal": contracts.SCHEMA_SIGNAL,
                     "exec": contracts.SCHEMA_EXEC,
                     "result": contracts.SCHEMA_RESULT},
        "strategies": sorted(signals.REGISTRY),
        "submit": {"strategy_id": "str（已注册可省略 signal_payload；未注册必须自带）",
                   "snapshot_dir": "path（必须落在白名单根内，配置见 %s）"
                                   % contracts.SNAPSHOT_ROOT_ENV,
                   "params": {k: _desc.get(k, "any") for k in keys},
                   "signal_payload": "optional general_signal/v1（提供时不要求 strategy_id 已注册）"},
        "result": "general_bt/result/v1",
        "snapshot_roots_env": [contracts.SNAPSHOT_ROOT_ENV, contracts.SNAPSHOT_ROOTS_ENV],
        "unknown_fields": list(("snapshot_id", "sha256", "bar_count", "created_at")),
    }


def _now():
    import time
    return time.strftime("%Y-%m-%d %H:%M:%S")



def replay(job):
    """仅凭 state 重跑（t123）：不读请求、不复用旧 result，按落盘的信号与参数重算。

    返回 (status, body)；body 带 new_summary / old_summary / max_rel_diff。
    """
    st = store.read_state(job)
    if st is None:
        return 404, {"ok": False, "error": "job not found"}
    if st.get("status") != "done":
        return 409, {"ok": False, "error": "job not done: %s" % st.get("status")}
    sig = {"schema": "general_signal/v1",
           "strategy_id": st.get("strategy_id"),
           "strategy_version": st.get("signal_version") or "1",
           "asof": st.get("signal_asof") or st.get("params", {}).get("d1"),
           "signals": st.get("signals")}
    if not sig["signals"] or sig["signals"] == "unknown":
        return 409, {"ok": False, "error": "state has no signals; cannot replay"}
    params = dict(st.get("params") or {})
    snap_dir = params.pop("snapshot_dir", None) or st.get("snapshot", {}).get("path")
    bars = data.load_bars(snap_dir, adjust=params.get("adjust", "none"))
    cal = data.calendar_of(bars)
    result = engine.run_engine(bars, cal, sig, params, st.get("snapshot") or {})
    old = (st.get("result") or {}).get("summary") or {}
    new = result.get("summary") or {}
    worst = 0.0
    for k, v in old.items():
        if isinstance(v, (int, float)) and isinstance(new.get(k), (int, float)):
            denom = max(1e-12, abs(float(v)))
            worst = max(worst, abs(float(new[k]) - float(v)) / denom)
    return 200, {"ok": True, "job": job, "replayed": True,
                 "old_summary": old, "new_summary": new, "max_rel_diff": worst}
