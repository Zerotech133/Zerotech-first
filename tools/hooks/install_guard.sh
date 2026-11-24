#!/bin/sh
# install_guard.sh — 幂等安装 ps1-exitcode-guard 到某个仓库的 .git/hooks/pre-commit
#
# 用法：
#     sh tools/hooks/install_guard.sh            # 装到当前 git 仓库
#     sh tools/hooks/install_guard.sh C:/x/repo  # 装到指定仓库
#     sh tools/hooks/install_guard.sh --check    # 只看状态，不改
#     sh tools/hooks/install_guard.sh --uninstall
#
# 语义：
#   - 已有 pre-commit 且不是本闸门 → 改名 pre-commit.base，pre-commit 换成 shim
#   - 已有 pre-commit 且就是本闸门 → 只刷新 shim（幂等，可反复跑）
#   - shim 内容 5 行，只做一件事：exec 仓库里的 tools/hooks/ps1-exitcode-guard.sh
#     —— 保证全仓只有一份真源，改闸门不用重装
#   - 卸载：恢复 pre-commit.base；没有 base 就删 shim
#
# 回滚（手工等价操作）：
#     mv .git/hooks/pre-commit.base .git/hooks/pre-commit 2>/dev/null || rm -f .git/hooks/pre-commit
set -u

ACTION="install"
TARGET=""
for a in "$@"; do
    case "$a" in
        --check) ACTION="check" ;;
        --uninstall) ACTION="uninstall" ;;
        -*) echo "未知参数: $a" >&2; exit 2 ;;
        *) TARGET="$a" ;;
    esac
done

if [ -z "$TARGET" ]; then
    TARGET=$(git rev-parse --show-toplevel 2>/dev/null || echo "")
fi
if [ -z "$TARGET" ] || [ ! -d "$TARGET/.git" ]; then
    echo "不是 git 仓库: ${TARGET:-<current dir>}" >&2
    exit 2
fi

HOOKS="$TARGET/.git/hooks"
HOOK="$HOOKS/pre-commit"
BASE="$HOOKS/pre-commit.base"
SRC="$TARGET/tools/hooks/ps1-exitcode-guard.sh"
mkdir -p "$HOOKS"

is_ours() {
    [ -f "$HOOK" ] && grep -q "ps1-exitcode-guard.sh" "$HOOK" 2>/dev/null
}

SHIM='#!/bin/sh
# 本文件由 tools/hooks/install_guard.sh 生成，请不要手改。
# 真源：tools/hooks/ps1-exitcode-guard.sh ；卸载：sh tools/hooks/install_guard.sh --uninstall
ROOT=$(git rev-parse --show-toplevel 2>/dev/null || echo .)
GUARD="$ROOT/tools/hooks/ps1-exitcode-guard.sh"
if [ ! -f "$GUARD" ]; then
    echo "[ps1-exitcode-guard] 警告：$GUARD 不存在，闸门跳过（fail-open）"
    exit 0
fi
exec sh "$GUARD" "$@"'

case "$ACTION" in
    check)
        echo "repo:   $TARGET"
        echo "guard:  $SRC $([ -f "$SRC" ] && echo '(ok)' || echo '(缺失!)')"
        if is_ours; then
            echo "hook:   $HOOK （已安装本闸门）"
        elif [ -f "$HOOK" ]; then
            echo "hook:   $HOOK （是别人的钩子，安装时会被改名成 pre-commit.base）"
        else
            echo "hook:   未安装"
        fi
        [ -f "$BASE" ] && echo "backup: $BASE （原钩子备份）"
        ;;
    install)
        if [ ! -f "$SRC" ]; then
            echo "真源缺失: $SRC" >&2
            exit 2
        fi
        if [ -f "$HOOK" ] && ! is_ours && [ ! -f "$BASE" ]; then
            mv "$HOOK" "$BASE"
            echo "已把原 pre-commit 备份为 pre-commit.base"
        fi
        printf '%s\n' "$SHIM" > "$HOOK"
        chmod +x "$HOOK" 2>/dev/null || true
        chmod +x "$SRC" 2>/dev/null || true
        echo "已安装: $HOOK → $SRC"
        ;;
    uninstall)
        if [ -f "$BASE" ]; then
            mv "$BASE" "$HOOK"
            echo "已恢复原 pre-commit（来自 pre-commit.base）"
        else
            rm -f "$HOOK"
            echo "已删除 $HOOK"
        fi
        ;;
esac
