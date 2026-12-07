# -*- coding: utf-8 -*-
"""LLM 埋点门面（调用侧只用这一个入口）。

★ 提交归属勘误（2026-12-07）：
  本文件的实际提交落在 dd8c97d9d（"prompt_versions.json 重生成…"）——
  那是并行会话的提交信息，与本文件无关。成因：git add 与 git commit 之间
  插入了别的进程，把暂存内容连同它自己的 message 一起提交走
  （文件内容完整未丢，只是提交信息语义被覆盖）。
  按惯例不改写他人提交，勘误写在此 docstring 里，
  `git show dd8c97d9d -- tools/llm_telemetry.py` 可读到。

为什么需要门面（2026-12-07）：
  tools/llm_ledger.py 已经能落账，但它要求调用方自己处理三件事，
  每个调用点各写一遍必然出岔子：
    ① import 路径：llm_ledger 在 tools/ 下，而调用方分布在
       agent_platform/、osint_pipeline/、portal/ 三个目录
    ② 台账写入**不能拖垮业务**：llm_ledger.record_call 内部
       connect_timeout=10 —— PG 挂了的话每次 LLM 调用都白等 10 秒
    ③ 失败必须可观测但不可阻断

本模块提供：
    record_llm_call(...)   —— 一次调用一条台账（同步、失败不抛）
    ledger_status()        —— 埋点健康状态（供自检与运维查看）
    reset_circuit()        —— 手动复位熔断

熔断策略：
  连续失败达 FAIL_THRESHOLD 次 → 打开熔断，OPEN_SECONDS 秒内直接跳过写入
  （记 skipped_circuit 计数，不打连接、不等超时），到期后半开重试一次。
  熔断期间业务完全不受影响，只是台账暂时缺记录 —— 这是明确的取舍：
  观测缺失优于业务阻塞。

用法：
    from llm_telemetry import record_llm_call
    record_llm_call(model="qwen3.5:9b", endpoint="/api/chat",
                    prompt_tokens=120, response_tokens=340,
                    latency_ms=1850, status="ok", caller="osint_pipeline")
"""
from __future__ import annotations

import importlib.util
import sys
import threading
import time
from pathlib import Path
from typing import Any, Dict, Optional

# llm_ledger.py 的绝对路径（tools/ 目录）
_TOOLS_DIR = Path(__file__).resolve().parent
_LEDGER_PATH = _TOOLS_DIR / "llm_ledger.py"

# 熔断参数
FAIL_THRESHOLD = 3         # 连续失败多少次后打开熔断
OPEN_SECONDS = 60.0         # 熔断持续时间（秒）

_lock = threading.Lock()
_state = {
    "module": None,
    "load_error": "",
    "consecutive_failures": 0,
    "circuit_open_until": 0.0,
    "written": 0,
    "write_failures": 0,
    "skipped_circuit": 0,
    "skipped_no_module": 0,
}

# 按 caller 维度累计（各调用点独立加载模块实例时，全局计数会被拆散，
# 这份 per-caller 计数挂在进程级共享字典上，口径稳定）
_CALLER_STATS: Dict[str, Dict[str, int]] = {}


def _load_ledger():
    """按绝对路径加载 llm_ledger 模块（避免依赖 sys.path 与工作目录）。"""
    with _lock:
        if _state["module"] is not None:
            return _state["module"]
        if _state["load_error"]:
            return None
        try:
            if not _LEDGER_PATH.exists():
                _state["load_error"] = "llm_ledger.py 不存在: %s" % _LEDGER_PATH
                return None
            spec = importlib.util.spec_from_file_location(
                "llm_ledger_telemetry", str(_LEDGER_PATH))
            if spec is None or spec.loader is None:
                _state["load_error"] = "无法为 %s 创建 import spec" % _LEDGER_PATH
                return None
            mod = importlib.util.module_from_spec(spec)
            # ★ 必须在 exec_module 之前注册进 sys.modules：
            #   llm_ledger 里 @dataclass 装饰器会反查 sys.modules[cls.__module__].__dict__
            #   来解析 string annotations；模块未注册时拿到 None，直接抛
            #   AttributeError: 'NoneType' object has no attribute '__dict__'。
            #   （Python 官方动态加载示例同样要求先注册再 exec。）
            sys.modules[spec.name] = mod
            spec.loader.exec_module(mod)
            _state["module"] = mod
            return mod
        except Exception as exc:  # noqa: BLE001 — 加载失败降级为不埋点
            _state["load_error"] = "%s: %s" % (type(exc).__name__, str(exc)[:160])
            return None


def _circuit_open() -> bool:
    """熔断是否处于打开状态。"""
    with _lock:
        return time.time() < _state["circuit_open_until"]


def _bump_caller(caller: str, field: str, n: int = 1) -> None:
    """按 caller 累计埋点统计（进程级共享字典，各调用点独立加载模块实例时口径稳定）。"""
    with _lock:
        st = _CALLER_STATS.setdefault(caller, {"written": 0, "failed": 0,
                                                "skipped": 0})
        st[field] = st.get(field, 0) + n


def record_llm_call(
    model: str,
    endpoint: str = "/api/chat",
    prompt_tokens: int = 0,
    response_tokens: int = 0,
    latency_ms: int = 0,
    status: str = "ok",
    caller: str = "unknown",
    trace_id: str = "",
    error_type: str = "",
    note: str = "",
    extra: Optional[Dict[str, Any]] = None,
) -> bool:
    """写一条 LLM 调用台账。返回 True=已落账，False=未落账（不抛异常）。

    ★ 绝不抛异常、绝不阻塞超过一次连接超时：调用点可以直接调用。
    """
    if _circuit_open():
        with _lock:
            _state["skipped_circuit"] += 1
        _bump_caller(caller, "skipped")
        return False

    mod = _load_ledger()
    if mod is None:
        with _lock:
            _state["skipped_no_module"] += 1
        _bump_caller(caller, "skipped")
        return False

    try:
        rec = mod.CallRecord(
            model=model,
            endpoint=endpoint,
            prompt_tokens=int(prompt_tokens or 0),
            response_tokens=int(response_tokens or 0),
            latency_ms=int(latency_ms or 0),
            status=status,
            caller=caller,
            trace_id=trace_id,
            error_type=error_type,
            note=note,
            extra=dict(extra or {}),
        )
        row_id = mod.record_call(rec)
        ok = row_id is not None
    except Exception as exc:  # noqa: BLE001 — 埋点失败不阻断业务
        ok = False
        with _lock:
            _state["write_failures"] += 1
            _state["consecutive_failures"] += 1
            if _state["consecutive_failures"] >= FAIL_THRESHOLD:
                _state["circuit_open_until"] = time.time() + OPEN_SECONDS
        _bump_caller(caller, "failed")
        print("[llm_telemetry] WARN 埋点失败（已熔断，不影响业务）: %s: %s"
              % (type(exc).__name__, str(exc)[:120]), file=sys.stderr, flush=True)
        return False

    with _lock:
        if ok:
            _state["written"] += 1
            _state["consecutive_failures"] = 0
        else:
            # record_call 内部已吞异常并返回 None —— 视为失败
            _state["write_failures"] += 1
            _state["consecutive_failures"] += 1
            if _state["consecutive_failures"] >= FAIL_THRESHOLD:
                _state["circuit_open_until"] = time.time() + OPEN_SECONDS
    _bump_caller(caller, "written" if ok else "failed")
    return ok


def ledger_status() -> Dict[str, Any]:
    """埋点健康状态（不含任何凭据）。"""
    mod = _load_ledger()
    with _lock:
        st = dict(_state)
        callers = {k: dict(v) for k, v in _CALLER_STATS.items()}
    st["module_loaded"] = mod is not None
    st["circuit_open"] = time.time() < st.get("circuit_open_until", 0.0)
    st["circuit_open_until"] = round(st.get("circuit_open_until", 0.0), 1)
    st["fail_threshold"] = FAIL_THRESHOLD
    st["open_seconds"] = OPEN_SECONDS
    st["per_caller"] = callers
    st.pop("module", None)
    return st


def reset_circuit() -> None:
    """手动复位熔断（运维/测试用）。"""
    with _lock:
        _state["consecutive_failures"] = 0
        _state["circuit_open_until"] = 0.0


def main() -> int:
    import json
    print(json.dumps(ledger_status(), ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
