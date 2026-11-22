# -*- coding: utf-8 -*-
"""只读验收 ANALYST1（马谡）的 `analyst1:feishu` 派单绑定。

对应 C:/项目/INBOX.md「验收判据（批准后）」：
  1) gateway_state.json.platforms 出现 analyst1:feishu（state=connected）
  2) tools/list 可见 6 个 analyst1_* 工具
  3) 问「马谡链路状态如何」的 activity.state 与只读 MCP 直连一致

本脚本**只读**：不写 ~/.hermes 任何文件、不改 gateway_state.json、不重启服务、
不写业务数据。唯一子进程是按 profile 配置拉起只读 MCP server（可 --no-mcp 跳过）。

关于第 3 条：会话侧问句必须由人在 Hermes 会话里发出，脚本不能代发。
因此 session_question_verified 恒为 False，脚本只给出 MCP 直连侧的
activity.state 作为比对基线——**绝不把「不可测」写成「一致」**。
--no-mcp 时 MCP 未验证也会计入 blocking，overall 不会误报 BOUND。

用法（Python 3.9+，依赖 PyYAML）：
  pip install "PyYAML>=6.0,<7.0"
  python agent_platform/tools/verify_analyst1_feishu.py           # 人类可读摘要
  python agent_platform/tools/verify_analyst1_feishu.py --json     # 结构化输出
  python agent_platform/tools/verify_analyst1_feishu.py --no-mcp   # 只做静态检查

退出码：0=BOUND（全部判据通过），1=NOT_BOUND（列出 blocking），2=脚本自身异常。
"""
from __future__ import annotations

import argparse
import json
import os
import queue
import subprocess
import threading
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

import yaml

HERMES_HOME = Path(os.environ.get("HERMES_HOME") or (Path.home() / ".hermes"))
REPO = Path(os.environ.get("ZB_PROJECT_ROOT") or Path(__file__).resolve().parents[2])

PLATFORM_KEY = "analyst1:feishu"
REF_PROFILE = "acad1"
DEDICATED = ("FEISHU_APP_ID", "FEISHU_APP_SECRET", "FEISHU_BOT_OPEN_ID")
EXPECTED_TOOLS: Set[str] = {
    "analyst_status", "analyst_budget", "analyst_judge_dryrun",
    "analyst_screen", "analyst_track_record", "analyst_prompt_preview",
}
PROTOCOL_VERSION = "2024-11-05"
MCP_TIMEOUT = 20.0


def _parse_env(path: Path) -> Dict[str, str]:
    """解析 .env；不输出任何值，只用于键存在性与哈希比对。"""
    out: Dict[str, str] = {}
    if not path.is_file():
        return out
    with path.open("r", encoding="utf-8") as fh:
        for line in fh:
            stripped = line.strip()
            if stripped and not stripped.startswith("#") and "=" in stripped:
                key, value = stripped.split("=", 1)
                out[key.strip()] = value.strip()
    return out


def check_env(home: Path) -> Dict[str, Any]:
    """诊断 profile .env：三专属键是否齐备、是否复用了其他席位的 bot。"""
    env_path = home / "profiles" / "analyst1" / ".env"
    ref_path = home / "profiles" / REF_PROFILE / ".env"
    existing = _parse_env(env_path)
    ref = _parse_env(ref_path)
    missing = [key for key in DEDICATED if not existing.get(key)]
    reused = [key for key in DEDICATED
              if existing.get(key) and ref.get(key) and existing[key] == ref[key]]
    return {
        "exists": env_path.is_file(),
        "keys": sorted(existing),
        "dedicated_missing": missing,
        "reused_from_other_bot": reused,
        "complete": env_path.is_file() and not missing and not reused,
    }


def check_platform(home: Path) -> Dict[str, Any]:
    """核对 gateway_state.json.platforms['analyst1:feishu'] 的连接态。"""
    path = home / "gateway_state.json"
    base: Dict[str, Any] = {
        "present": False, "state": None, "error_code": None,
        "needs_attention": None, "connected": False, "note": None,
    }
    if not path.is_file():
        base["note"] = "gateway_state.json 缺失"
        return base
    with path.open("r", encoding="utf-8") as fh:
        data = json.load(fh)
    entry = (data.get("platforms") or {}).get(PLATFORM_KEY)
    if not isinstance(entry, dict):
        base["note"] = "platforms 中无 analyst1:feishu"
        return base
    state = entry.get("state")
    error_code = entry.get("error_code")
    needs_attention = entry.get("needs_attention")
    base.update({
        "present": True,
        "state": state,
        "error_code": error_code,
        "needs_attention": needs_attention,
        "connected": (state == "connected" and error_code is None
                      and needs_attention is not True),
        "note": "state=connected 且 error_code 为空且 needs_attention 非真",
    })
    return base


def check_profile_mcp(home: Path) -> Dict[str, Any]:
    """核对 profile 级 config.yaml 是否显式登记 mcp_servers.analyst1。"""
    path = home / "profiles" / "analyst1" / "config.yaml"
    if not path.is_file():
        return {"exists": False, "registered": False}
    with path.open("r", encoding="utf-8") as fh:
        data = yaml.safe_load(fh) or {}
    servers = data.get("mcp_servers") or {}
    return {"exists": True, "registered": "analyst1" in servers}


def probe_mcp(home: Path, repo: Path, timeout: float = MCP_TIMEOUT) -> Dict[str, Any]:
    """按 profile 配置的 command/args/env 拉起只读 MCP，取工具清单与 activity 基线。"""
    cfg_path = home / "profiles" / "analyst1" / "config.yaml"
    result: Dict[str, Any] = {
        "spawned": False, "tools": [], "tools_ok": False,
        "activity_state": None, "protocol_version": None, "error": None,
    }
    if not cfg_path.is_file():
        result["error"] = "profile config.yaml 缺失"
        return result
    with cfg_path.open("r", encoding="utf-8") as fh:
        cfg = yaml.safe_load(fh) or {}
    server = (cfg.get("mcp_servers") or {}).get("analyst1")
    if not isinstance(server, dict) or not server.get("command"):
        result["error"] = "mcp_servers.analyst1 未配置 command"
        return result

    env = os.environ.copy()
    env.update({str(k): str(v) for k, v in (server.get("env") or {}).items()})
    env.setdefault("ZB_PROJECT_ROOT", str(repo))
    cmd = [str(server["command"])] + [str(a) for a in (server.get("args") or [])]

    proc = subprocess.Popen(
        cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        env=env, text=True, encoding="utf-8", errors="replace", bufsize=1,
    )
    reader: queue.Queue = queue.Queue()
    seq = [0]

    def _pump() -> None:
        try:
            assert proc.stdout is not None
            for line in iter(proc.stdout.readline, ""):
                reader.put(line)
        except (OSError, ValueError) as exc:
            reader.put(("__READ_ERROR__", type(exc).__name__))
        finally:
            reader.put(None)

    threading.Thread(target=_pump, daemon=True).start()

    def _request(method: str, params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        seq[0] += 1
        msg: Dict[str, Any] = {"jsonrpc": "2.0", "id": seq[0], "method": method}
        if params is not None:
            msg["params"] = params
        assert proc.stdin is not None
        proc.stdin.write(json.dumps(msg, ensure_ascii=False) + "\n")
        proc.stdin.flush()
        while True:
            item = reader.get(timeout=timeout)
            if item is None:
                raise RuntimeError("MCP stdout 提前关闭")
            if isinstance(item, tuple):
                raise RuntimeError("MCP stdout 读取失败: " + item[1])
            line = item.strip()
            if not line or not line.startswith("{"):
                continue
            resp = json.loads(line)
            if resp.get("id") == seq[0]:
                return resp
            # 非本请求的响应（通知等）丢弃，继续等

    try:
        init = _request("initialize", {
            "protocolVersion": PROTOCOL_VERSION, "capabilities": {},
            "clientInfo": {"name": "verify-analyst1-feishu", "version": "1.0.0"},
        })
        result["protocol_version"] = (init.get("result") or {}).get("protocolVersion")
        result["spawned"] = True
        tools_resp = _request("tools/list")
        names = {t["name"] for t in (tools_resp.get("result") or {}).get("tools", [])}
        result["tools"] = sorted(names)
        result["tools_ok"] = names == EXPECTED_TOOLS
        status_resp = _request("tools/call", {"name": "analyst_status", "arguments": {}})
        contents = ((status_resp.get("result") or {}).get("content") or [])
        if contents and isinstance(contents[0], dict) and contents[0].get("text"):
            payload = json.loads(contents[0]["text"])
            result["activity_state"] = (payload.get("activity") or {}).get("state")
    except (OSError, ValueError, KeyError, RuntimeError, json.JSONDecodeError,
            queue.Empty, subprocess.SubprocessError) as exc:
        result["error"] = "%s: %s" % (type(exc).__name__, str(exc)[:200])
    finally:
        try:
            if proc.stdin:
                proc.stdin.close()
            proc.terminate()
            proc.wait(timeout=timeout // 2)
        except (OSError, subprocess.TimeoutExpired) as exc:
            proc.kill()
            proc.wait(timeout=5)
            result["error"] = (result["error"] or "") + " | cleanup: " + type(exc).__name__
    return result


def evaluate(home: Path, with_mcp: bool = True,
             repo: Optional[Path] = None) -> Dict[str, Any]:
    """汇总验收结论；blocking 非空则 overall=NOT_BOUND，绝不把停摆写成正常。"""
    env = check_env(home)
    platform = check_platform(home)
    profile = check_profile_mcp(home)
    if with_mcp:
        mcp = probe_mcp(home, repo or REPO)
    else:
        mcp = {"spawned": False, "tools": [], "tools_ok": False,
               "activity_state": None, "protocol_version": None,
               "error": None, "skipped": True}

    blocking: List[str] = []
    if not env["exists"]:
        blocking.append("env_missing")
    if env["dedicated_missing"]:
        blocking.append("env_missing_dedicated_keys")
    if env["reused_from_other_bot"]:
        blocking.append("env_reuses_other_bot")
    if not platform["connected"]:
        blocking.append("platform_not_connected")
    if not profile["registered"]:
        blocking.append("profile_mcp_not_registered")
    if mcp.get("skipped"):
        blocking.append("mcp_tools_not_verified")  # 不可测 != 通过
    elif not mcp["tools_ok"]:
        blocking.append("mcp_tools_mismatch_or_probe_failed")

    return {
        "as_of": datetime.now().astimezone().isoformat(),
        "hermes_home": str(home),
        "platform_key": PLATFORM_KEY,
        "env": env,
        "platform": platform,
        "profile_mcp": profile,
        "mcp": mcp,
        "session_question_verified": False,
        "session_question_note": (
            "需人工在 Hermes 会话执行 /reload-mcp 后问『马谡链路状态如何』，"
            "与 mcp.activity_state 比对；脚本不代发会话消息，也不把不可测写成一致"
        ),
        "blocking": blocking,
        "overall": "NOT_BOUND" if blocking else "BOUND",
    }


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="只读验收 analyst1:feishu 绑定")
    ap.add_argument("--json", action="store_true", help="输出结构化 JSON")
    ap.add_argument("--no-mcp", action="store_true", help="跳过 MCP spawn（会阻止 BOUND 判定）")
    ap.add_argument("--home", default=str(HERMES_HOME), help="Hermes home 路径")
    args = ap.parse_args(argv)

    report = evaluate(Path(args.home), with_mcp=not args.no_mcp)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print("AS_OF", report["as_of"])
        print("OVERALL", report["overall"])
        print("PLATFORM_KEY", report["platform_key"])
        print("ENV_EXISTS", report["env"]["exists"],
              "DEDICATED_MISSING", report["env"]["dedicated_missing"],
              "REUSED", report["env"]["reused_from_other_bot"])
        print("PLATFORM_PRESENT", report["platform"]["present"],
              "STATE", report["platform"]["state"],
              "CONNECTED", report["platform"]["connected"])
        print("PROFILE_MCP_REGISTERED", report["profile_mcp"]["registered"])
        print("MCP_TOOLS_OK", report["mcp"]["tools_ok"],
              "MCP_TOOLS", report["mcp"]["tools"],
              "ACTIVITY_BASELINE", report["mcp"]["activity_state"])
        if report["mcp"].get("error"):
            print("MCP_ERROR", report["mcp"]["error"])
        print("SESSION_QUESTION_VERIFIED", report["session_question_verified"])
        print("BLOCKING", report["blocking"])
    return 0 if report["overall"] == "BOUND" else 1


if __name__ == "__main__":
    raise SystemExit(main())
