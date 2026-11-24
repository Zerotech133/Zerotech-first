# -*- coding: utf-8 -*-
"""统一的 node 二进制解析（portal 测试共用）。

## 为什么需要这个模块（2026-11-25 实测）

本机 `shutil.which("node")` 解析到：
    C:\\Users\\t\\AppData\\Roaming\\dsh-desktop\\harness\\.desktop-bin\\node.cmd

而那个 `.cmd` 的内容是：
    @chcp 65001 >nul
    @echo off
    @set ELECTRON_RUN_AS_NODE=1
    "C:\\Users\\t\\AppData\\Local\\Programs\\DSH Desktop\\DSH Desktop.exe" %*

即 **DSH Desktop 的 Electron 包装**，不是真正的 Node.js。

### 后果：多行 `-e` 脚本被静默截断

批处理（cmd.exe）按行解析参数，含换行的字符串在第一个换行处被截断。
实测对比（同一段 JS，含换行）：

| 调用方式 | rc | stdout |
|---|---|---|
| `node.cmd -e <多行>` | **0** | **空** ← 静默失败 |
| `node.cmd -e <单行>` | 0 | 正常 |
| `node.exe -e <多行>` | 0 | **正常** |
| `node.cmd - < stdin` | 0 | 正常 |
| `node.cmd <临时文件>` | 0 | 正常 |

**rc=0 + stdout 空**是最坏的失败形态：调用方 `assert r.returncode == 0` 会通过，
然后在 `r.stdout.strip().splitlines()[-1]` 上抛 `IndexError` —— 看起来像用例写错了。

受影响的用例：
  - `test_acad1_sso_client.py::test_client_mock_sso_401_and_no_token_persistence`
  - `test_d1_envelope_ui.py::test_ifs_client_unwrap_legacy_and_envelope`
  - `test_intel_dossier_skeleton.py::test_historical_eligibility_fails_closed`（报 SyntaxError: Unexpected end of input）
  - `test_nginx_auth_request.py::test_a0_mainchat_direct_readonly_executable`（stdout 空）

## 解法

优先返回真正的 `node.exe`；找不到才回退 `shutil.which("node")`。
注意：即使回退到 `.cmd`，用例也不该挂 —— 调用方可用 `stdin` 或临时文件方式传脚本，
但本模块的选择已经让绝大多数场景（含 `-e` 多行）正常工作。
"""

from __future__ import annotations

import os
import shutil

# 真 Node.js 的常见安装位置（按优先级）
_EXE_CANDIDATES = (
    r"C:\Program Files\nodejs\node.exe",
    r"C:\Program Files (x86)\nodejs\node.exe",
    os.path.expandvars(r"%LOCALAPPDATA%\Programs\nodejs\node.exe"),
    os.path.expandvars(r"%ProgramFiles%\nodejs\node.exe"),
)


def resolve_node() -> str | None:
    """返回可用的 node 可执行路径；没有则 None。

    优先 `.exe`（能正确接收含换行的 `-e` 参数），其次 PATH 上的非批处理包装。
    """
    for cand in _EXE_CANDIDATES:
        if cand and os.path.isfile(cand) and cand.lower().endswith(".exe"):
            return cand

    found = shutil.which("node")
    if found and not found.lower().endswith((".cmd", ".bat")):
        return found
    # 最后兜底：即使用例拿到 .cmd，单行脚本仍可用；多行脚本请改用 stdin / 临时文件
    return found


NODE = resolve_node()
NODE_IS_EXE = bool(NODE) and NODE.lower().endswith(".exe")

__all__ = ["NODE", "NODE_IS_EXE", "resolve_node"]
