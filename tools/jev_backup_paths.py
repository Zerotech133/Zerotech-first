# -*- coding: utf-8 -*-
"""JEV 基线备份路径集中定义（单一真源）。

背景（2026-12-11）：
    19 个 `news.db.*bak-*` 基线备份原落在 `C:\\Temp\\`（系统临时目录，随时可能被
    清理任务扫掉）。同日按老田授权迁至 vault 归档地：
        `C:\\项目\\_vault\\patches\\dbbackup\\news_db_bak_20261210\\`
    迁移方式为同卷 rename（st_dev 相同），迁移前后 57 个文件逐一 sha256 复核一致。

    本模块把这批备份的路径集中到一处，避免将来再迁一次要逐个改 N 个硬编码。
    历史上曾有 7 处硬编码散落在 6 个文件里（tools/ 下 2 处 + 分支上 4 处）。

清单与语义反推（19 个 = 16 个唯一全库状态 + 3 组冗余副本）：
    详见 `deliverables/2026-12-10_JEV主源方向定案收口报告_463-467.md` §7.4
    与 `.workbuddy/memory/MEMORY.md`「基线备份全在 ...」条目。

回滚：
    把 BACKUP_DIR 改回 `C:\\Temp` 并把文件 move 回去即可（vault 内
    `news_db_bak_20261210/MANIFEST.txt` 记有逐文件原路径 + sha256）。

━━━ 第二类资产：验收判据输入工作文件（2026-12-11 同批归档）━━━━━━━━━━━━

    与基线备份的差别：
        - 基线备份 = 整库快照，用于「比对前态」
        - 工作文件 = **判据输入**（判定结果 / 分流结果 / 证券主数据快照），
          用于「算期望值」；其期望值已写死在验收器里
          （EXPECT_COFIX=5913 / D3 写入 514 条 等）

    原位置同为 `C:\\Temp\\`，同样面临被系统清理扫掉的风险。同日归档至：
        `C:\\项目\\_vault\\patches\\jev_workfiles\\20261211\\`
    5 个文件（含 1 个同哈希冗余副本 + 1 个历史版本），迁移前后 sha256 5/5 一致。

    ★★冻结副本 vs 工作副本（2026-12-11 修复的自我摧毁隐患）：
        `jev_secmap_refresh.py` 的 OUT 与 OLD **原本指向同一路径**
        （`C:\\Temp\\wb_secmap_full.json`）⇒ 重跑刷新会**原地覆盖**主数据快照，
        判据输入被工具自己摧毁。现拆为：
            WORKFILES_DIR  = 冻结归档（验收器只读这里，永不写）
            WORKDIR        = 工作副本（刷新脚本可安全重建）
        ⇒ 刷新脚本重跑不再破坏验收基线。
"""
from __future__ import annotations

import os
from pathlib import Path

# ── 归档根目录（2026-12-11 由 C:\\Temp 迁入）──────────────────────────────
BACKUP_DIR = Path(r"C:\项目\_vault\patches\dbbackup\news_db_bak_20261210")

# ── 验收判据输入工作文件：冻结归档（只读，验收器唯一读源）─────────────────
WORKFILES_DIR = Path(r"C:\项目\_vault\patches\jev_workfiles\20261211")
# companies 判定结果（decided 6210 + undecided 527）
WORK_CO_DECISION = WORKFILES_DIR / "wb_co_decision.json"
# D3 分流结果 v3（527 条，被 companies_fix_verify 用作 DEFAULT_TRIAGE）
WORK_D3_TRIAGE_V3 = WORKFILES_DIR / "wb_d3_triage_v3.json"
# 证券主数据快照（name 5913 + meta 5913）
WORK_SECMAP_FULL = WORKFILES_DIR / "wb_secmap_full.json"

# 工作副本目录：刷新/重建类脚本的输出落点（可安全覆盖，与冻结归档分离）
WORKDIR = Path(r"C:\Temp")

# ── 各验收器/测试实际使用的基线 ───────────────────────────────────────────
# companies 修正前基线（D2 十条 10/10 已定案、suffix=0）
BAK_CO = BACKUP_DIR / "news.db.cofix.bak-20261210-144004"
# D2 修正前基线（D2 十条仅 3/10 已落定案）
BAK_D2 = BACKUP_DIR / "news.db.d2fix.bak-20261210-143912"
# D3 写入前基线（suffix=5913 已完成、D3 未写入）
BAK_D3 = BACKUP_DIR / "news.db.d3fix.bak-20261210-183914"
# 仲裁回写前真源基线（arb=260 已写入、jev 尚未回写）
BAK_ARBWRITE = BACKUP_DIR / "news.db.arbwrite.bak-20261210-120558"
# 远端复核回写轮前基线（活测试 test_jev_remote_writeback_mutation.py 硬依赖）
BAK_REMOTE_WB = BACKUP_DIR / "news.db.remote_wb.bak-20261210-075417"

# 真库 news.db（活库，采集器持续写）
LIVE_DB = Path(r"C:\aios\news_collector\news.db")


def default_db() -> Path:
    """真库 news.db 的稳健解析。

    优先级：
      1. 环境变量 ``JEV_DB``（供 CI / 隔离环境强制指定）
      2. 本仓库根下的 news_collector/news.db（主工作区）
      3. 主工作区 C:\\aios\\news_collector\\news.db（worktree / 分支场景回落）

    2026-12-11 起，worktree 内的脚本不再硬编码 C:\\aios 作 ROOT ⇒
    分支副本在 worktree 里也能直接跑验收。
    """
    env = os.environ.get("JEV_DB")
    if env:
        return Path(env)
    root = Path(__file__).resolve().parents[1]
    local = root / "news_collector" / "news.db"
    if local.exists():
        return local
    return LIVE_DB if LIVE_DB.exists() else local


__all__ = [
    "BACKUP_DIR",
    "BAK_CO",
    "BAK_D2",
    "BAK_D3",
    "BAK_ARBWRITE",
    "BAK_REMOTE_WB",
    "WORKFILES_DIR",
    "WORK_CO_DECISION",
    "WORK_D3_TRIAGE_V3",
    "WORK_SECMAP_FULL",
    "WORKDIR",
    "LIVE_DB",
    "default_db",
]
