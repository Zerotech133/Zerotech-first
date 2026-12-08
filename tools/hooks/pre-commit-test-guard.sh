#!/bin/sh
# pre-commit-test-guard.sh — pre-commit 闸门：只跑与本次暂存文件相关的测试
#
# 拦什么：暂存的 .py 若已有对应测试文件，而该测试跑不过 → 拒绝提交。
#   映射规则：tools/xxx.py → tools/tests/test_xxx.py（agent_platform / portal 同理）；
#             改动的 test_*.py 跑它自己。
# 不拦什么：没有对应测试的模块（本闸门不考核覆盖率，只防「已被守护的模块被改坏」）。
#   一个匹配都没有时立刻 exit 0，不拖慢无关提交。
#
# 为什么不做全量测试：全仓 400+ 个测试文件要几分钟，每次提交都跑会把所有人堵住。
# 相关测试通常 1-3 个文件、< 2s。
#
# 临时绕过（只允许在 commit message 里写明理由）：
#     TEST_GATE=0 git commit -m "hotfix: 明知故犯 + 理由"
#
# 装法（本仓）：把本文件拷到 .git/hooks/pre-commit-test-guard.sh，
#   并在 .git/hooks/pre-commit 的 wrapper 里加一段调用（见安装说明）。
# 回滚：删掉 .git/hooks/pre-commit-test-guard.sh 与 wrapper 里那段调用即可。
#
# ⚠️ 本机 python.exe 有 GUI 子系统版本（Subsystem=2）——直接调用会立即返回、
#    子进程还在后台，于是「跑了 0 个测试却显示通过」。所以优先用 console 版，
#    且**一律不用 exec**：Git Bash 下 exec 不保证等待。
set -u

GATE_ENV="${TEST_GATE:-1}"
if [ "$GATE_ENV" = "0" ]; then
    echo "[test-gate] TEST_GATE=0 → 本次跳过（记得在 commit message 里写明理由）"
    exit 0
fi

ROOT=$(git rev-parse --show-toplevel 2>/dev/null)
if [ -z "${ROOT:-}" ]; then
    echo "[test-gate] 不在 git 仓库内 → 跳过"
    exit 0
fi

CHECKER="$ROOT/tools/run_tests_for_staged.py"
if [ ! -f "$CHECKER" ]; then
    echo "[test-gate] 警告：找不到 $CHECKER → 闸门跳过（fail-open）"
    exit 0
fi

# 1) 仓库内置 console 版 python（会等待子进程）
CONSOLE_PY="$ROOT/bin/python_console.exe"
if [ -f "$CONSOLE_PY" ] && "$CONSOLE_PY" --version >/dev/null 2>&1; then
    "$CONSOLE_PY" -X utf8 "$CHECKER" --staged --root "$ROOT"
    exit $?
fi

# 2) 系统里其它 console 版
if [ -f "/c/aios/bin/python_console.exe" ] && "/c/aios/bin/python_console.exe" --version >/dev/null 2>&1; then
    "/c/aios/bin/python_console.exe" -X utf8 "$CHECKER" --staged --root "$ROOT"
    exit $?
fi

# 3) 回退：cmd /c 包装（cmd 会等 GUI 子进程）
PY=""
for cand in python python3 py; do
    if command -v "$cand" >/dev/null 2>&1; then
        PY="$cand"
        break
    fi
done
if [ -z "$PY" ]; then
    echo "[test-gate] 警告：找不到 python → 闸门跳过（fail-open）"
    exit 0
fi

if command -v cmd >/dev/null 2>&1; then
    cmd /c ""$PY" -X utf8 "$CHECKER" --staged --root "$ROOT""
    exit $?
fi
"$PY" -X utf8 "$CHECKER" --staged --root "$ROOT"
exit $?
