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
import subprocess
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


def write_state(job, doc, skip_if_exists=False):
    """原子写状态。skip_if_exists=True 时若已有状态文件则**不覆盖**，返回 None。"""
    d = ensure_dir()
    fp = state_path(job)
    if skip_if_exists and os.path.exists(fp):
        return None
    fd, tmp = tempfile.mkstemp(dir=d, prefix=".tmp_", suffix=".json")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(doc, fh, ensure_ascii=False)
    os.replace(tmp, fp)
    return fp


def try_claim(job, doc):
    """并发认领（t123）：O_CREAT|O_EXCL 原子创建，只有一个调用者能拿到 True。

    拿到 True 的进程负责计算；拿不到的直接去读状态（可能 running / done）。
    """
    d = ensure_dir()
    fp = state_path(job)
    try:
        fd = os.open(fp, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        return False
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(doc, fh, ensure_ascii=False)
    return True


# ── stale running 接管（t129）──────────────────────────────────────────
# 阈值默认 600 秒；用 GENERAL_BT_STALE_RUNNING_SEC 覆盖（每次读环境变量，测试可 monkeypatch）
DEFAULT_STALE_RUNNING_SEC = 600


def stale_running_sec():
    try:
        return int(os.environ.get("GENERAL_BT_STALE_RUNNING_SEC") or DEFAULT_STALE_RUNNING_SEC)
    except Exception:
        return DEFAULT_STALE_RUNNING_SEC


def pid_alive(pid):
    """本机进程是否存活。Windows 用 OpenProcess+GetExitCodeProcess，其它平台 os.kill(0)。"""
    try:
        pid = int(pid)
    except Exception:
        return False
    if pid <= 0:
        return False
    if os.name == "nt":
        import ctypes
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        STILL_ACTIVE = 259
        k32 = ctypes.windll.kernel32
        h = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not h:
            return False
        try:
            code = ctypes.c_ulong()
            ok = k32.GetExitCodeProcess(h, ctypes.byref(code))
            return bool(ok) and code.value == STILL_ACTIVE
        finally:
            k32.CloseHandle(h)
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except Exception:
        return False


def state_age_sec(job):
    fp = state_path(job)
    try:
        return max(0.0, time.time() - os.path.getmtime(fp))
    except Exception:
        return None


def running_verdict(job):
    """判定既有 running 状态该怎么处理。

    返回 (verdict, state)：
      ("missing", None)           没有状态文件 → 可正常认领
      ("done"/"failed"/..., st)   已有终态 → 直接复用/报错
      ("fresh", st)               持有者活着或未到阈值 → 不得抢
      ("unknown_owner", st)       老 state 无 owner_pid → **无法判定，不得接管**
      ("stale", st)               持有者已死且超阈值 → 允许接管
    """
    st = read_state(job)
    if st is None:
        return "missing", None
    if st.get("status") != "running":
        return st.get("status", UNKNOWN), st
    owner = st.get("owner_pid")
    if owner in (None, "", UNKNOWN):
        return "unknown_owner", st          # 缺字段 ≠ 已死：不得因此接管
    age = state_age_sec(job)
    alive = pid_alive(owner)
    if alive:
        return "fresh", st
    if age is None or age <= stale_running_sec():
        return "fresh", st                  # 死了但还没到阈值 → 仍不抢
    return "stale", st


def takeover(job, doc, prev):
    """接管：把 taken_over_from 写进新状态并覆盖同一 job（不删文件、不改 job id）。"""
    doc = dict(doc)
    doc["taken_over_from"] = {"owner_pid": prev.get("owner_pid"),
                              "started_at": prev.get("started_at") or prev.get("created_at"),
                              "state_age_sec": state_age_sec(job)}
    write_state(job, doc)
    return doc


REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_GIT_CACHE = {}


def git_commit():
    """当前代码版本（HEAD）。取不到写 unknown —— 不许编。"""
    if "v" in _GIT_CACHE:
        return _GIT_CACHE["v"]
    val = "unknown"
    try:
        out = subprocess.run(["git", "rev-parse", "HEAD"], cwd=REPO_ROOT,
                             capture_output=True, text=True, timeout=10,
                             stdin=subprocess.DEVNULL)
        if out.returncode == 0 and out.stdout.strip():
            val = out.stdout.strip()
    except Exception:
        pass
    _GIT_CACHE["v"] = val
    return val


def audit_fields(signal_doc, actor=None):
    """state 的三项审计字段（t123 / 赵云 G5）：信号原文、代码版本、提交主体。"""
    sig = signal_doc or {}
    signals = sig.get("signals")
    return {
        "signals": signals if signals is not None else UNKNOWN,
        "signal_asof": sig.get("asof") or UNKNOWN,
        "signal_version": sig.get("strategy_version") or UNKNOWN,
        "engine_git_commit": git_commit(),
        "actor": (actor or "").strip() or UNKNOWN,
    }


AUDIT_KEYS = ("signals", "engine_git_commit", "actor")


def read_audit(job):
    """读审计字段；旧 state 缺字段一律按 unknown（不报错、不猜）。"""
    st = read_state(job) or {}
    return {k: st.get(k, UNKNOWN) for k in AUDIT_KEYS}


def read_state(job):
    fp = state_path(job)
    if not os.path.exists(fp):
        return None
    try:
        return json.load(open(fp, encoding="utf-8"))
    except Exception:
        return None


def _with_current_tradability(st, res):
    """t143：公开视图按**当前** registry 重算准入三态（t141 里因范围问题撤回过，本卡补回）。

    为什么必须在读侧重算：runner 的 reused 分支只在**重提**时刷新 state；
    如果只信 state 里那份 `tradable`，那么「登记降级（research_ok → mechanism_only）后
    **不重提、直接 GET**」仍会返回 `tradable=True` —— 等于用旧结论冒充新准入。
    这里只改返回的副本，**不改写 state 本体**（旧结果仍只读可见、可审计）；
    `tradable_refreshed_by` 若已在 state 里（runner 重提时写的）原样保留。
    """
    from . import contracts

    snap = st.get("snapshot") or {}
    out = dict(res)
    try:
        entry = contracts.assert_registered(snap.get("snapshot_id"))
    except Exception:
        out["tradable"] = None
        out["tradable_reason"] = "registry_unavailable"
        out["tradable_purpose"] = None
        out["tradable_source"] = "current_registry"
        return out

    purpose = (entry or {}).get("purpose")
    if "tradable" not in res:
        out["tradable"] = None
        out["tradable_reason"] = contracts.TRADABLE_REASON_LEGACY
        out["tradable_note"] = ("旧 state 无准入标记：只读可见，不得当作可交易结论；"
                                "如需可交易判定请重跑（会走登记准入）")
        out["tradable_purpose"] = purpose
        out["tradable_source"] = "state_legacy"
        return out

    tradable, reason = contracts.tradability(snap, entry)
    out["tradable"] = tradable
    out["tradable_reason"] = reason
    out["tradable_purpose"] = purpose
    out["tradable_source"] = "current_registry"      # 明确：这个三态是「读时」算的
    return out


def get_public(job):
    """对外视图：running/queued 时**不带 result 键**；failed 时必带 error 字符串。"""
    st = read_state(job)
    if st is None:
        return None
    out = {"ok": True, "job": job, "status": st.get("status", UNKNOWN)}
    status = st.get("status")
    if status == "done":
        res = st.get("result")
        # t139/t143：旧结果只读可见；准入三态**每次读都按当前 registry 重算**
        if isinstance(res, dict):
            res = _with_current_tradability(st, res)
        out["result"] = res
    elif status == "failed":
        out["error"] = st.get("error") or "unknown failure"
        out["error_detail"] = st.get("error_detail") or ""
    # queued / running：只有 status，不给 result（前端据此区分「还没结果」与「结果为空」）
    return out
