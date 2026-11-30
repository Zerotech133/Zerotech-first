#!/bin/sh
# =============================================================================
# [WB-GUARD] 共享主 worktree 直提守卫 · 2026-11-06（2026-11-30 t35 加第三档 scoped）
# -----------------------------------------------------------------------------
# 要解决的问题：多条并行线都在同一个共享主工作区（仓库根）上直接改文件、直接提交。
#   症状：主工作区长期 80 已修改 / 335 未跟踪；提交混进同一个索引，无法区分谁改了什么；
#         一条线 rebase 或 reset 会碰到别人的活。
#   做法：主工作区视作「只读共享区」，改动应落在 .worktrees/<name>/ 里。
#
# 判据（不依赖分支名、不依赖路径配置）：
#   主 worktree   →  git rev-parse --git-dir  ==  --git-common-dir
#   链接 worktree →  --git-dir = .git/worktrees/<name>，与 common-dir 不同（一律放行）
#
# 三档模式（2026-11-30 由两档扩到三档）：
#   audit  （默认）  只记录 + 警告，不阻断。先量清「谁在共享区提交、提交多少」。
#   scoped           按路径前缀分级：命中 $GIT_COMMON/WB_GUARD_SCOPED_PATHS 里任一前缀的
#                    **暂存文件** 阻断，其余放行。前缀表为空/不存在 ⇒ 等同 audit（不拦任何东西）。
#                    用途：全局 enforce 会一次封停所有人（实测最近 7 天 master 430 次提交
#                    ≈60 次/天，含大量计划任务的仓内提交），所以先只对「最容易互相踩」的
#                    目录上闸，由人逐步加前缀。
#   enforce          拒绝一切主工作区提交（全局）。
#
# 模式解析优先级（向后兼容）：
#   1) WB_GUARD_MODE=enforce 或 $GIT_COMMON/WB_GUARD_ENFORCE 存在  → enforce
#   2) WB_GUARD_MODE=scoped  或 $GIT_COMMON/WB_GUARD_SCOPED 存在    → scoped
#   3) 其余                                                        → audit
#
# 豁免（按优先级）：
#   WB_ALLOW_MAIN_WT=1              单次放行（脚本/迁移期用）
#   $GIT_COMMON/WB_ALLOW_MAIN_COMMIT 存在即放行（长期豁免，用完请删）
#
# 留痕：$GIT_COMMON/wb-main-wt-commits.log
#   字段：时间 \t branch=.. \t files=N \t scope=audit|allowed|blocked|mixed|exempt \t 摘要
# 卸载：python tools/git-hooks/install_guard.py --uninstall
# =============================================================================
set -u

ROOT="$(git rev-parse --show-toplevel 2>/dev/null)" || exit 0
GITDIR="$(git rev-parse --git-dir 2>/dev/null)" || exit 0
COMMONDIR="$(git rev-parse --git-common-dir 2>/dev/null)" || exit 0

# 相对路径按 ROOT 归一化（主 worktree 里 --git-dir 返回的是相对 ".git"）
norm() {
    case "$1" in
        /* | [A-Za-z]:[\\/]*) printf '%s' "$1" ;;
        *) printf '%s/%s' "$ROOT" "$1" ;;
    esac
}

G="$(norm "$GITDIR")"
C="$(norm "$COMMONDIR")"

# 链接 worktree（或裸仓库场景）→ 不是共享主工作区，放行
if [ "$G" != "$C" ]; then
    exit 0
fi

BRANCH="$(git rev-parse --abbrev-ref HEAD 2>/dev/null || echo '?')"
STAGED="$(git diff --cached --name-only 2>/dev/null)"
N="$(printf '%s\n' "$STAGED" | sed '/^$/d' | wc -l | tr -d ' ')"
SAMPLE="$(printf '%s\n' "$STAGED" | sed '/^$/d' | head -4 | tr '\n' ' ')"
LOG="$C/wb-main-wt-commits.log"
STAMP="$(date '+%Y-%m-%d %H:%M:%S')"

# ---- 模式判定（enforce 最高，其次 scoped，其余 audit）----
MODE="${WB_GUARD_MODE:-audit}"
if [ -f "$C/WB_GUARD_ENFORCE" ]; then
    MODE="enforce"
fi
if [ "$MODE" != "enforce" ]; then
    if [ "$MODE" = "scoped" ] || [ -f "$C/WB_GUARD_SCOPED" ]; then
        MODE="scoped"
    fi
fi

# ---- scoped：按前缀把暂存文件分成「命中 / 未命中」----
SCOPE="audit"
HIT_LIST=""
HIT_N=0
PFX_LIST=""
if [ "$MODE" = "scoped" ]; then
    SCOPE="allowed"
    SCOPED_FILE="$C/WB_GUARD_SCOPED_PATHS"
    TMP_PFX="$C/.wb-guard-pfx.$$"
    TMP_HIT="$C/.wb-guard-hit.$$"
    : > "$TMP_PFX" 2>/dev/null || true
    : > "$TMP_HIT" 2>/dev/null || true
    if [ -f "$SCOPED_FILE" ]; then
        # 去注释/去空白行/去行尾空白；前缀不需要转义（用 case 做字面前缀匹配）
        sed 's/#.*//' "$SCOPED_FILE" 2>/dev/null \
            | sed 's/^[[:space:]]*//; s/[[:space:]]*$//' \
            | sed '/^$/d' > "$TMP_PFX" 2>/dev/null || true
    fi
    if [ -s "$TMP_PFX" ]; then
        printf '%s\n' "$STAGED" | sed '/^$/d' | while IFS= read -r f; do
            [ -n "$f" ] || continue
            while IFS= read -r pfx; do
                [ -n "$pfx" ] || continue
                case "$f" in
                    "$pfx"*) printf '%s\n' "$f" >> "$TMP_HIT"; break ;;
                esac
            done < "$TMP_PFX"
        done
    fi
    HIT_N="$(wc -l < "$TMP_HIT" 2>/dev/null | tr -d ' ')"
    [ -n "$HIT_N" ] || HIT_N=0
    HIT_LIST="$(cat "$TMP_HIT" 2>/dev/null)"
    PFX_LIST="$(cat "$TMP_PFX" 2>/dev/null)"
    rm -f "$TMP_PFX" "$TMP_HIT" 2>/dev/null || true
    if [ "$HIT_N" -gt 0 ]; then
        if [ "$N" -gt 0 ] && [ "$HIT_N" -ge "$N" ]; then
            SCOPE="blocked"
        else
            SCOPE="mixed"
        fi
    fi
fi

# ---- 显式豁免（先算好 scope 再放行，日志里能看到当时命中了多少）----
EXEMPT=""
if [ "${WB_ALLOW_MAIN_WT:-}" = "1" ]; then
    EXEMPT="WB_ALLOW_MAIN_WT=1"
elif [ -f "$C/WB_ALLOW_MAIN_COMMIT" ]; then
    EXEMPT="WB_ALLOW_MAIN_COMMIT"
fi
if [ -n "$EXEMPT" ] && [ "$SCOPE" != "audit" ]; then
    SCOPE="exempt"
fi

# ---- 留痕（无论最终放行还是拒绝都先记一笔；scope= 字段供统计）----
printf '%s\tbranch=%s\tfiles=%s\tscope=%s\t%s%s\n' \
    "$STAMP" "$BRANCH" "$N" "$SCOPE" "${EXEMPT:+EXEMPT:$EXEMPT }" "$SAMPLE" >> "$LOG" 2>/dev/null || true

if [ -n "$EXEMPT" ]; then
    if [ "$EXEMPT" = "WB_ALLOW_MAIN_WT=1" ]; then
        echo "[wb-guard] WB_ALLOW_MAIN_WT=1 → 本次放行（已留痕，scope=${SCOPE}）" >&2
    else
        echo "[wb-guard] 检测到 WB_ALLOW_MAIN_COMMIT → 放行（已留痕，scope=${SCOPE}）；用完请删除该文件" >&2
    fi
    exit 0
fi

# ---- enforce：拒绝（行为与 2026-11-06 版完全一致）----
if [ "$MODE" = "enforce" ]; then
    cat >&2 <<'EOF'

============================================================
 提交被拒绝：这里是共享主工作区，不做开发提交
------------------------------------------------------------
 主工作区被多条并行线共用。在这里提交会把不同线的改动
 塞进同一个索引，出问题时无法分离，也没人敢 rebase。

 请改用独立 worktree（一条线一个目录）：

   git worktree add .worktrees/<名字> -b task/<任务名>
   cd .worktrees/<名字>
   # 在那边改、在那边提交、在那边跑测试

 临时放行（会留痕到 .git/wb-main-wt-commits.log）：

   WB_ALLOW_MAIN_WT=1 git commit ...

 确实需要长期放行：在 .git/ 下建空文件 WB_ALLOW_MAIN_COMMIT
============================================================

EOF
    echo "[wb-guard] 已阻断。分支 $BRANCH，暂存 $N 个文件。明细见 $LOG" >&2
    exit 1
fi

# ---- scoped：命中受管前缀才阻断 ----
if [ "$MODE" = "scoped" ]; then
    if [ "$HIT_N" -gt 0 ]; then
        {
            echo "[wb-guard] 主工作区直提被拦：以下 $HIT_N 个文件落在受管路径内（scope=${SCOPE}）"
            printf '%s\n' "$HIT_LIST" | sed '/^$/d' | sed 's/^/  /'
            echo "受管前缀（$C/WB_GUARD_SCOPED_PATHS）："
            printf '%s\n' "$PFX_LIST" | sed '/^$/d' | sed 's/^/  /'
            echo "改法二选一："
            echo "  ① 在 .worktrees/<name>/ 里改并提交（推荐）"
            echo "  ② 单次放行：WB_ALLOW_MAIN_WT=1 git commit ..."
            echo "  ③ 长期豁免：touch .git/WB_ALLOW_MAIN_COMMIT"
            echo "明细见 $LOG"
        } >&2
        exit 1
    fi
    echo "[wb-guard] scoped 模式：暂存 $N 个文件均不在受管前缀内 → 放行（已留痕，scope=allowed）" >&2
    exit 0
fi

# ---- audit：只提示 ----
echo "[wb-guard] 注意：正在共享主工作区提交（${N} 个文件，分支 ${BRANCH}）" >&2
echo "[wb-guard] 当前为 audit 模式，放行并留痕：$LOG" >&2
echo "[wb-guard] 规范做法：tools/new-wt.sh <名字>（等价于 git worktree add .worktrees/<名字> -b task/<名字>）" >&2
exit 0
