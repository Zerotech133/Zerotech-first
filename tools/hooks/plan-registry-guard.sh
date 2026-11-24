#!/bin/sh
# 计划登记闸门（pre-commit 版）：新增/改动的研发计划必须已在 PLAN_STATE 第六节登记
#
# 背景：2026-11-24 文档体检发现 —— FINAL_v1 在 11-14 获批后 3 天内被打破两次
# （11-17 两份、11-19 两份新计划），四份新计划都没在 PLAN_STATE 第六节登记。
# 口号式约束（AGENTS.md L109「不得再自称唯一」）两周内没拦住任何一次。
#
# 与 check_plan_registry.py 全量模式的分工（同 r1-guard.sh 的约定）：
#   本钩子      只查**本次暂存的** docs/plans/*.md（快，秒级）
#   计划任务    定期全量（慢但全面，覆盖绕过钩子的情况）
#
# 绕过：PLAN_REGISTRY_GATE=0 git commit ...  （仅紧急；必须在当批 commit message 里写明理由）

set -e
_hookdir=$(cd "$(dirname "$0")" && pwd)
# hooks 在 <repo>/.git/hooks，上两级才是仓库根（上**一**级是 .git 本身。
# 2026-11-24 实测：写成 /.. 会得到 .git，于是 tools/check_plan_registry.py 找不到，
# 表现为「所有计划改动都被拦」——假拦截，比假绿更隐蔽。测试抓到的。）
_gitroot=$(cd "$_hookdir/../.." && pwd)

if [ "${PLAN_REGISTRY_GATE:-1}" = "0" ]; then
    echo "[plan-registry] SKIP：PLAN_REGISTRY_GATE=0 已显式关闭（commit message 需写明理由）"
    exit 0
fi

# 本次暂存里是否有 docs/plans/*.md（排除 _archive_、排除纯删除）
_changed=$(git -C "$_gitroot" diff --cached --name-only --diff-filter=AM -- 'docs/plans/*.md' 2>/dev/null \
           | grep -v '_archive' || true)

if [ -z "$_changed" ]; then
    exit 0    # 没动计划文件，直接放行（绝大多数提交走这条，零开销）
fi

echo "[plan-registry] 检测到计划文件改动，校验登记状态…"
echo "$_changed" | sed 's/^/  - /'

# 找 python
PY=""
for cand in python python3 "/c/Program Files/Python311/python.exe"; do
    if command -v "$cand" >/dev/null 2>&1; then PY="$cand"; break; fi
    if [ -x "$cand" ]; then PY="$cand"; break; fi
done

if [ -z "$PY" ]; then
    echo "[plan-registry] WARN 找不到 python，跳过校验（不阻断提交）"
    exit 0
fi

cd "$_gitroot"

# fail-open：脚本本身缺失时不阻断（否则会拦下所有计划提交，且报错原因具有误导性）
if [ ! -f "$_gitroot/tools/check_plan_registry.py" ]; then
    echo "[plan-registry] WARN 找不到 tools/check_plan_registry.py（$_gitroot），跳过校验"
    exit 0
fi

if ! "$PY" -X utf8 tools/check_plan_registry.py --changed; then
    echo ""
    echo "[plan-registry] 已阻断提交。修法：在 PLAN_STATE.md 第六节登记该计划，"
    echo "               并写明「取代 X」或「不取代任何计划」，然后重新 commit。"
    echo "               紧急绕过：PLAN_REGISTRY_GATE=0 git commit ...（commit message 里写明理由）"
    exit 1
fi

exit 0
