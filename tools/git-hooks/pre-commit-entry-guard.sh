#!/bin/sh
# [WB-ENTRY-GUARD] 主入口批量删除守卫 · 2026-11-19
# -----------------------------------------------------------------------------
# 要解决的问题：
#   2026-11-19 审计发现主仓暂存区有 3056 个 data/ 文件删除，
#   磁盘上文件还在但索引里标记删除 —— 一旦提交就是"版本控制里丢失"，
#   下次 clone / checkout 就没有了。这类事故没有任何提示。
#
# 判定：
#   1 一次提交删除 > $ENTRY_BULK_DELETE_MAX（默认 100）个文件 → 阻断
#   2 删除路径命中敏感模式（.env / auth.json / *key* / _vault / secrets）→ 阻断
#   3 删除 data/ 下 > 50 个文件 → 只告警
#
# 豁免：
#   ENTRY_BULK_DELETE_MAX=<数字>    调高阈值
#   ENTRY_ALLOW_BULK_DELETE=1       完全放开（主入口在 INBOX 报备后用）
#
# 设计约束（重要）：
#   **只用 git 命令 + shell 内建**，不依赖 wc / grep / awk / sed / sort。
#   原因：2026-11-19 实测发现 hook 运行环境里这些外部工具可能不在 PATH，
#   用了会静默失败（line 34: wc: command not found）然后放行 —— 比不装更危险。
# -----------------------------------------------------------------------------

_max="${ENTRY_BULK_DELETE_MAX:-100}"
_allow="${ENTRY_ALLOW_BULK_DELETE:-0}"

# 拿暂存的删除文件列表（git 命令，一定可用）
_dels=$(git diff --cached --name-only --diff-filter=D 2>/dev/null)
if [ -z "$_dels" ]; then
    exit 0
fi

# ---- 用 shell 内建遍历：计数 + 敏感匹配 + 顶层构成 ----
_n=0
_n_data=0
_sens=""
_tops=""

_old_ifs="$IFS"
IFS='
'
for _f in $_dels; do
    _n=$((_n + 1))

    # 敏感路径（case 模式匹配，纯内建）
    case "$_f" in
        .env|*/.env|.env.*|*/.env.*|auth.json|*/auth.json)
            _sens="$_sens  $_f
" ;;
        *_vault/*|_vault/*|*_restic_repo/*|_restic_repo/*|*/secrets/*|secrets/*)
            _sens="$_sens  $_f
" ;;
        *key*|*KEY*)
            _sens="$_sens  $_f
" ;;
    esac

    # data/ 删除计数
    case "$_f" in
        data/*) _n_data=$((_n_data + 1)) ;;
    esac

    # 顶层目录构成（最多记 6 个不同顶层）
    case "$_f" in
        */*) _top="${_f%%/*}" ;;
        *)   _top="(根)" ;;
    esac
    case "$_tops" in
        *"[$_top]"*) : ;;
        *) _tops="$_tops[$_top]" ;;
    esac
done
IFS="$_old_ifs"

# ---- 1 敏感路径删除 → 阻断 ----
if [ -n "$_sens" ]; then
    echo ""
    echo "=================================================================="
    echo "[WB-ENTRY-GUARD] 提交被拒：删除命中敏感路径"
    echo "=================================================================="
    printf '%s' "$_sens" | while IFS= read -r l; do
        [ -n "$l" ] && echo "  DEL$l"
    done
    echo ""
    echo "  这些路径不得因删除而消失于版本控制（ENTRY.md §2.5）。"
    echo "  处置：git restore --staged <路径>"
    echo "=================================================================="
    exit 1
fi

# ---- 2 批量删除 → 阻断 ----
if [ "$_n" -gt "$_max" ]; then
    if [ "$_allow" = "1" ]; then
        echo "  [WB-ENTRY-GUARD] 批量删除 $_n 个（已用 ENTRY_ALLOW_BULK_DELETE=1 放行）"
    else
        echo ""
        echo "=================================================================="
        echo "[WB-ENTRY-GUARD] 提交被拒：批量删除 $_n 个文件（阈值 $_max）"
        echo "=================================================================="
        echo "  涉及顶层目录：$_tops"
        echo ""
        echo "  为什么拦：2026-11-19 发现主仓有 3056 个 data/ 删除卡在暂存区，"
        echo "            磁盘上文件还在但索引里标记删除 —— 提交后版本控制里就没了。"
        echo ""
        echo "  三种处置："
        echo "    a) 若是暂存区误标（文件仍在磁盘）："
        echo "         git restore --staged <路径>"
        echo "    b) 若确实要删：主入口在 C:\\项目\\INBOX.md 报备后，"
        echo "         用 ENTRY_ALLOW_BULK_DELETE=1 提交一次"
        echo "    c) 若是数据重生成：先确认新数据已就位，再按 b 走"
        echo "=================================================================="
        exit 1
    fi
fi

# ---- 3 data/ 删除只告警 ----
if [ "$_n_data" -gt 50 ]; then
    echo "  [WB-ENTRY-GUARD] 本次提交删除 data/ 下 $_n_data 个文件（未阻断）"
    echo "                   若这是清理，请在 commit message 里写清原因"
fi

exit 0
