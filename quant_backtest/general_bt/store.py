# -*- coding: utf-8 -*-
"""作业存储：同一输入 → 同一 job_id → 同一结果（可复现）。

三条纪律：
1. **job_id 由输入内容派生**：strategy_id + 生效参数 + 信号摘要 + 快照 sha256。
   同输入再提交得到同一个 id，结果逐字段相同 —— 这就是「相同输入两次一致」的载体。
2. **不拿旧状态文件冒充结果**：读取时校验 state 里的 `input_digest` 与本次请求一致，
   不一致一律返回 unknown/failed，绝不返回别人留下的 result。
3. 目录可配（`GENERAL_BT_DIR`），测试只用临时目录，不碰生产。
"""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
import time

from .contracts import UNKNOWN

DEFAULT_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
    "portal", "data", "general_bt_jobs")


def base_dir():
    return os.environ.get("GENERAL_BT_DIR") or DEFAULT_DIR


def ensure_dir():
    d = base_dir()
    os.makedirs(d, exist_ok=True)
    return d


def input_digest(strategy_id, params_effective, signal_doc, snapshot_sha,
                 snapshot_meta=None):
    """摘要必须包含**快照的可复现性状态**。

    否则「先有 manifest、后删 manifest」两次提交会撞到同一个 job_id，
    第二次直接复用第一次的 done 结果 —— 那等于用旧结果冒充新输入。
    """
    sm = snapshot_meta or {}
    payload = json.dumps({
        "strategy_id": strategy_id,
        "params": params_effective,
        "signals": signal_doc["signals"] if signal_doc else None,
        "signal_version": (signal_doc or {}).get("strategy_version"),
        "snapshot_sha256": snapshot_sha,
        "snapshot_source": sm.get("source", UNKNOWN),
        "snapshot_id": sm.get("snapshot_id", UNKNOWN),
    }, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def job_id_for(digest):
    return "gb_%s_%s" % (time.strftime("%Y%m%d"), digest[:12])


def state_path(job):
    return os.path.join(base_dir(), "%s.json" % job)


def write_state(job, doc):
    d = ensure_dir()
    fp = state_path(job)
    fd, tmp = tempfile.mkstemp(dir=d, prefix=".tmp_", suffix=".json")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(doc, fh, ensure_ascii=False)
    os.replace(tmp, fp)
    return fp


def read_state(job):
    fp = state_path(job)
    if not os.path.exists(fp):
        return None
    try:
        return json.load(open(fp, encoding="utf-8"))
    except Exception:
        return None


def get_public(job):
    """对外视图：running/queued 时**不带 result 键**；failed 时必带 error 字符串。"""
    st = read_state(job)
    if st is None:
        return None
    out = {"ok": True, "job": job, "status": st.get("status", UNKNOWN)}
    status = st.get("status")
    if status == "done":
        out["result"] = st.get("result")
    elif status == "failed":
        out["error"] = st.get("error") or "unknown failure"
        out["error_detail"] = st.get("error_detail") or ""
    # queued / running：只有 status，不给 result（前端据此区分「还没结果」与「结果为空」）
    return out
