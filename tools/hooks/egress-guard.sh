#!/bin/sh
# egress-guard.sh — pre-commit 闸门：拦「新代码直写外部通道 API」（飞书/企微/钉钉/Telegram）
#
# 拦什么：暂存 .py 命中 im/v1/messages / bot/v2/hook / tenant_access_token/internal /
#         qyapi.weixin.qq.com / api.telegram.org / oapi.dingtalk.com 且不在白名单（9 个文件）。
# 为什么：2026-12-01 全量重审发现 10-27 审计后 35 天无人执行，新增 4 个绕过文件，
#         没有拦新代码的闸门。详见 tools/hooks/egress_guard.py 头部。
#
# 只查**本次暂存**的 .py（快，1 个文件 < 0.5s），不看工作区里没 add 的东西。
#
# 安装（在仓库根执行）：
#     cp tools/hooks/egress-guard.sh .git/hooks/egress-guard.sh && chmod +x .git/hooks/egress-guard.sh
#     （并把 `sh "$_hookdir/egress-guard.sh" || exit $?` 一行加进 .git/hooks/pre-commit）
#
# 回滚：
#     rm -f .git/hooks/egress-guard.sh     # 并从 pre-commit 删掉那一行
#
# 临时绕过（只允许在 commit message 里写明理由）：
#     EGRESS_GATE=0 git commit -m "hotfix: 明知故犯 + 理由"
#
# 依赖：python（python / python3 / py 任一）、git。缺 python 时 fail-open 并大声提示。
set -u

GATE_ENV="${EGRESS_GATE:-1}"
if [ "$GATE_ENV" = "0" ]; then
    echo "[egress-guard] EGRESS_GATE=0 → 本次跳过检查（记得在 commit message 里写明理由）"
    exit 0
fi

ROOT=$(git rev-parse --show-toplevel 2>/dev/null)
if [ -z "${ROOT:-}" ]; then
    echo "[egress-guard] 不在 git 仓库内 → 跳过"
    exit 0
fi

CHECKER="$ROOT/tools/hooks/egress_guard.py"
if [ ! -f "$CHECKER" ]; then
    echo "[egress-guard] 警告：找不到 $CHECKER，闸门跳过（fail-open）"
    echo "                       请确认 tools/hooks/egress_guard.py 已随仓库分发。"
    exit 0
fi

# ⚠️ 本机 python.exe 是 GUI 子系统（PE Subsystem=2，与 pythonw.exe SHA256 相同）——
#    `exec "$PY" ...` 会立即返回、python 还在后台，闸门扫不到任何文件却显示 0 命中。
#    必须优先用 console 版，且不用 exec。见 ps1-exitcode-guard.sh 的实测矩阵。

# 1) 仓库内置的 console 版
CONSOLE_PY="$ROOT/bin/python_console.exe"
# 2026-12-08 军师代劳（工具链自身故障）：`-f` 只证明文件存在，不证明能跑。
# 受限 PATH（计划任务环境）下 bin/python_console.exe 加载不到 CRT → rc=127，
# 提交被拒且报错指向钩子而非真因。加上可运行性测试后，跑不了就落到下面的
# 分支 3（找不到 python 时 fail-open exit 0），不再硬崩。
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
    echo "[egress-guard] 警告：找不到 python，闸门跳过（fail-open）"
    exit 0
fi

if command -v cmd >/dev/null 2>&1; then
    cmd /c ""$PY" -X utf8 "$CHECKER" --staged --root "$ROOT""
    exit $?
fi
"$PY" -X utf8 "$CHECKER" --staged --root "$ROOT"
exit $?
