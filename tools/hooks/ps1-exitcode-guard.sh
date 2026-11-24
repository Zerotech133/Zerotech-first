#!/bin/sh
# ps1-exitcode-guard.sh — pre-commit 闸门：拦住会让退出码永远为空的 .ps1 写法
#
# 拦什么：一条语句（含反引号续行）里同时出现
#   & <exe>  +  1>/2>/*>/1>>/2>>/*>> 到**文件**（不是 $null、不是 &1/&2）  +  5 行内 $LASTEXITCODE
# 为什么：2026-11-24 实测 PowerShell 5.1 下 `& python.exe ... 1> $out 2> $err` 根本不等待子进程，
#         $LASTEXITCODE 为空（或残留上一条命令的值），out/err 是 0 字节 —— 12 个计划任务因此
#         连续数周记 `rc=` 空却一直是绿灯。详见 tools/check_ps1_exitcode.py 顶部实测矩阵。
#
# 只查**本次暂存**的 .ps1（快，1 个文件 < 0.5s），不看工作区里没 add 的东西。
#
# 安装（在仓库根执行；把 HOOK 名换成 pre-commit）：
#     cp tools/hooks/ps1-exitcode-guard.sh .git/hooks/pre-commit && chmod +x .git/hooks/pre-commit
#   或者用随附的幂等安装器（推荐，会写 shim 指向本文件，永不产生第二份拷贝）：
#     sh tools/hooks/install_guard.sh            # 装到当前仓库
#     sh tools/hooks/install_guard.sh /d/other   # 装到别的仓库
#
# 回滚：
#     rm -f .git/hooks/pre-commit                # 单仓卸载
#   若仓库原本就有 pre-commit，安装器会把它改名成 pre-commit.base；回滚时
#     mv .git/hooks/pre-commit.base .git/hooks/pre-commit && rm -f .git/hooks/pre-commit.guard
#
# 临时绕过（只允许在 commit message 里写明理由）：
#     PS1_EXITCODE_GATE=0 git commit -m "hotfix: 明知故犯 + 理由"
#
# 依赖：python（python / python3 / py 任一）、git。缺 python 时 fail-open 并大声提示。
set -u

GATE_ENV="${PS1_EXITCODE_GATE:-1}"
if [ "$GATE_ENV" = "0" ]; then
    echo "[ps1-exitcode-guard] PS1_EXITCODE_GATE=0 → 本次跳过检查（记得在 commit message 里写明理由）"
    exit 0
fi

ROOT=$(git rev-parse --show-toplevel 2>/dev/null)
if [ -z "${ROOT:-}" ]; then
    echo "[ps1-exitcode-guard] 不在 git 仓库内 → 跳过"
    exit 0
fi

CHECKER="$ROOT/tools/check_ps1_exitcode.py"
if [ ! -f "$CHECKER" ]; then
    echo "[ps1-exitcode-guard] 警告：找不到 $CHECKER，闸门跳过（fail-open）"
    echo "                       请确认 tools/check_ps1_exitcode.py 已随仓库分发。"
    exit 0
fi

PY=""
for cand in python python3 py; do
    if command -v "$cand" >/dev/null 2>&1; then
        PY="$cand"
        break
    fi
done
if [ -z "$PY" ]; then
    echo "[ps1-exitcode-guard] 警告：找不到 python，闸门跳过（fail-open）"
    exit 0
fi

exec "$PY" -X utf8 "$CHECKER" --staged --root "$ROOT"
