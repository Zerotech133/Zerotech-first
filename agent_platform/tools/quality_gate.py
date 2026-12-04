# -*- coding: utf-8 -*-
"""质量门自检工具（B2-d 研发/质量席）。

只读/可回滚：依次执行七项平台确定性检查（全部现有工具，不新增逻辑）：
  1. `python -m compileall -q agent_platform tools`（语法/字节码编译）
  2. `python tools/check_ports.py`（端口注册自检，非 strict）
  3. `python agent_platform/tools/scan_secrets.py --paths ...`（明文凭据扫描，不依赖 git）
  4. `python tools/check_name_uniqueness.py --json`（P3：编制一名一席 / 治理席带限定）
  5. `python agent_platform/tools/capability_self_audit.py --json`（P1：技能注册表 verify）
  6. `python agent_platform/evals/run_evals.py --smoke --json`（P1：行为评估 smoke 子集）
  7. `pytest <核心套件>`（P0：测试基线，排除 live-state 组）
每次执行：结果写 `agent_platform/data/quality_gate/status.json` + history.jsonl，
并给每席写 `agent_platform/data/quality_gate/<席>/status.json` + `dev_events`（patrol_verdict）。

环境/回滚：`QUALITY_GATE=off` 立即跳过；删除计划任务 + 本工具即回滚。
tests 检查解释器（CMP-152 方案A）：显式参数 `--tests-python` > 环境变量
  `QUALITY_GATE_TESTS_PYTHON` > 默认当前解释器（sys.executable，行为不变）；
  配置的解释器不存在时回退默认并给告警（warnings），不硬编码个人路径。
退出码：0 全过；1 有检查失败；2 自身错误。
用法：python agent_platform/tools/quality_gate.py --quiet
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

PLATFORM = Path(__file__).resolve().parents[1]
REPO = PLATFORM.parent
KILL_ENV = "QUALITY_GATE"
KILL_VALUES = ("off", "0", "false", "no")
TESTS_PYTHON_ENV = "QUALITY_GATE_TESTS_PYTHON"
DEFAULT_SEATS = ("QA1", "QA2", "SEC1", "SEC2")
TIMEOUT = 900
MAX_HISTORY = 2000


def kill_switch_on(env=None) -> bool:
    env = os.environ if env is None else env
    return str(env.get(KILL_ENV) or "").strip().lower() in KILL_VALUES


def _env_with_git(env=None) -> dict:
    """S4U/服务上下文 PATH 可能不含 Git → 为子进程补 Git 目录（scan_secrets 要 git status）。"""
    out = dict(os.environ if env is None else env)
    path = out.get("PATH", "")
    for cand in (
        r"C:\Program Files\Git\cmd",
        r"C:\Program Files\Git\bin",
        r"C:\Program Files (x86)\Git\cmd",
    ):
        if os.path.isdir(cand) and cand not in path:
            path = cand + os.pathsep + path
    out["PATH"] = path
    return out


def _run(argv: list, timeout: int = TIMEOUT, env=None) -> dict:
    t0 = time.time()
    try:
        proc = subprocess.run(
            argv,
            cwd=str(REPO),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            env=env,
        )
        tail = ((proc.stdout or "") + (proc.stderr or "")).strip()[-500:]
        return {
            "ok": proc.returncode == 0,
            "rc": proc.returncode,
            "elapsed_ms": int((time.time() - t0) * 1000),
            "tail": tail,
        }
    except subprocess.TimeoutExpired:
        return {
            "ok": False,
            "rc": None,
            "error": "timeout",
            "elapsed_ms": int((time.time() - t0) * 1000),
        }
    except OSError as exc:
        return {"ok": False, "rc": None, "error": type(exc).__name__}


_TEST_BASELINE = [
    "agent_platform/tests/test_check_trigger_chain.py",
    "agent_platform/tests/test_codex_bridge.py",
    "agent_platform/tests/test_evals.py",
    "agent_platform/tests/test_judge.py",
    "agent_platform/tests/test_mcp_client.py",
    "agent_platform/tests/test_mcp_http_docx.py",
    "agent_platform/tests/test_memory_v2.py",
    "agent_platform/tests/test_model_apply.py",
    "agent_platform/tests/test_model_router.py",
    "agent_platform/tests/test_office_lark.py",
    "agent_platform/tests/test_repair_lane.py",
    "agent_platform/tests/test_sandbox.py",
    "agent_platform/tests/test_skill_registry.py",
    "agent_platform/tests/test_trace_store.py",
    "agent_platform/tests/test_trace_usage.py",
    "agent_platform/tests/test_web_research.py",
    "agent_platform/tests/test_zhaoyun_cap2.py",
    "agent_platform/tests/test_zhaoyun_drill.py",
]


def _resolve_tests_python(py: str, tests_py: str = "", env=None) -> tuple:
    """tests 检查解释器解析（CMP-152 方案A）：显式参数 > 环境变量 > 默认 py。

    配置的解释器（文件路径或 PATH 可解析名）不存在时回退默认 py 并给告警，
    不硬编码个人路径、默认行为不变。返回 (interpreter, warning_or_None)。
    """
    env = os.environ if env is None else env
    configured = (
        str(tests_py or "").strip()
        or str(env.get(TESTS_PYTHON_ENV) or "").strip()
    )
    if not configured:
        return py, None
    if os.path.isfile(configured) or shutil.which(configured):
        return configured, None
    return py, "tests 解释器不可用，回退默认 %s：%s" % (py, configured)


def run_checks(py: str = sys.executable, tests_py: str = "") -> dict:
    tests_exe, tests_warn = _resolve_tests_python(py, tests_py)
    checks = {
        "compileall": _run([py, "-m", "compileall", "-q", "agent_platform", "tools"]),
        "ports": _run([py, "tools/check_ports.py"]),
        # 不依赖 git（S4U 任务上下文取不到 git 清单）：显式扫描受控目录
        "secrets": _run(
            [
                py,
                "agent_platform/tools/scan_secrets.py",
                "--paths",
                "agent_platform",
                "tools",
                "ops",
                "docs",
            ]
        ),
        # P3 名称唯一性 CI：编制内一名一席；治理/虚拟席必须带席位限定
        "names": _run([py, "tools/check_name_uniqueness.py", "--json"]),
        # P1 能力自检：CAPABILITIES 与真实工具/新鲜度核对（漂移即失败）
        "capabilities": _run(
            [py, "agent_platform/tools/capability_self_audit.py", "--json"]
        ),
        # P1 评估飞轮：行为目录 smoke 子集（快速，失败即阻断）
        "evals": _run([py, "agent_platform/evals/run_evals.py", "--smoke", "--json"]),
        # P0 测试基线：核心套件（排除 live-state 组：activity/glm/monday/真仓只读）
        # 解释器可配置（CMP-152 方案A）：--tests-python > QUALITY_GATE_TESTS_PYTHON > py
        "tests": _run(
            [tests_exe, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-o", "addopts="]
            + _TEST_BASELINE,
            timeout=240,
        ),
    }
    result = {
        "schema": "quality_gate/v1",
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "ok": all(c.get("ok") for c in checks.values()),
        "checks": checks,
    }
    if tests_warn:
        result["warnings"] = [tests_warn]
    return result


def record(result: dict, seats, status_root=None) -> dict:
    root = Path(status_root) if status_root else (PLATFORM / "data" / "quality_gate")
    root.mkdir(parents=True, exist_ok=True)
    (root / "status.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    hist = root / "history.jsonl"
    with open(hist, "a", encoding="utf-8") as f:
        f.write(json.dumps(result, ensure_ascii=False) + "\n")
    lines = hist.read_text(encoding="utf-8").splitlines()
    if len(lines) > MAX_HISTORY:
        hist.write_text("\n".join(lines[-MAX_HISTORY:]) + "\n", encoding="utf-8")
    for seat in seats:
        d = root / seat
        d.mkdir(parents=True, exist_ok=True)
        (d / "status.json").write_text(
            json.dumps({"seat": seat, **result}, ensure_ascii=False, indent=1),
            encoding="utf-8",
        )
    return {"root": str(root), "seats": list(seats)}


def emit_audit(seat: str, result: dict) -> dict:
    try:
        tools = str(REPO / "tools")
        if tools not in sys.path:
            sys.path.insert(0, tools)
        import events  # noqa: WPS433

        bad = [k for k, v in result.get("checks", {}).items() if not v.get("ok")]
        detail = "quality_gate ok=%s checks=%s%s" % (
            result.get("ok"),
            len(result.get("checks") or {}),
            (" failed=" + ",".join(bad)) if bad else "",
        )
        return events.emit(
            kind="patrol_verdict", task=seat, agent=seat, detail=detail[:300]
        )
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": type(exc).__name__}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="平台质量门只读自检")
    ap.add_argument("--seats", default=",".join(DEFAULT_SEATS))
    ap.add_argument("--status-dir", default="")
    ap.add_argument(
        "--tests-python",
        default="",
        help="tests(pytest) 检查所用解释器；缺省读环境变量 "
        + TESTS_PYTHON_ENV
        + "，再缺省用当前解释器（默认行为不变）",
    )
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args(argv)
    seats = tuple(s.strip().upper() for s in args.seats.split(",") if s.strip())
    if kill_switch_on():
        if not args.quiet:
            print(
                json.dumps({"ok": False, "skipped": "kill_switch"}, ensure_ascii=False)
            )
        return 0
    try:
        result = run_checks(tests_py=args.tests_python)
        record(result, seats, args.status_dir or None)
        audits = {s: emit_audit(s, result) for s in seats}
    except Exception as exc:  # noqa: BLE001
        print(
            json.dumps(
                {"ok": False, "error": type(exc).__name__, "detail": str(exc)[:200]},
                ensure_ascii=False,
            )
        )
        return 2
    if not args.quiet:
        if args.json:
            print(
                json.dumps(
                    {"result": result, "audits": audits}, ensure_ascii=False, indent=1
                )
            )
        else:
            for w in result.get("warnings", []):
                print("[warn] %s" % w)
            for k, v in result["checks"].items():
                print(
                    "%-12s ok=%s rc=%s %sms"
                    % (k, v.get("ok"), v.get("rc"), v.get("elapsed_ms"))
                )
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
