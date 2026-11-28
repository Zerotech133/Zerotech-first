# -*- coding: utf-8 -*-
"""check_tokens_drift.py — tokens.css 单一真源漂移门（工单 UI-UNIFY-TOKENS-20261103）。

背景
----
《零界UI宪法_v1》§4.1：**唯一物理真源 = portal/static/tokens.css**；
picks_public/static/tokens.css 等副本由构建/同步生成，不允许手工维护，
副本 hash 必须与真源一致并纳入门禁（§11 门禁表「令牌单一源 | tokens hash 检查 |
第二副本/漂移」）。2026-11-03 第二轮系统审计 P0-2 实测：3 份 tokens.css 副本
sha256 完全相同，属"设计系统被稀释"的典型风险，需一道自动门兜底。

做四件事
--------
1. 扫描根目录下所有 `tokens.css`（排除 .worktrees / node_modules / __pycache__
   等运行态目录，排除清单见 IGNORED_DIR_NAMES）；
2. 与真源 `portal/static/tokens.css` 做 sha256 比对，任何副本不一致即漂移；
3. 校对 EXPECTED_COPIES 声明的副本是否存在——真源缺失/副本缺失即失败；
   例外：**linked worktree**（.git 为文件）里副本目录被 .gitignore 忽略
   （portal/picks_public/、portal/work/ 均是），fresh checkout 本就无这些生成物，
   此时缺失降级为 WARN（--require-expected 可强制升级为失败）；
4. 发现未声明的"第二副本"（即使内容与真源相同）也判失败——单一真源不允许复制扩散。
5. 冻结历史快照分类（2026-11-29 D-20261129-002 按设计文档 §4.2 落地）：
   `portal/work/publish_rollback_<date>/` 下声明在 EXPECTED_COPIES 的一次性回滚备份
   按定义冻结当时的 tokens 值（设计文档 §2 表第 3 行「非长期生成物」；§4.2 明确预见
   「会随真源未来升级而冻结在旧值，届时 live root 门禁会报 DRIFT」，处置 A 归档 /
   B 改造 待 Lead/A0 决策）。冻结分类**不选 A/B**：只豁免「已声明的冻结副本」的
   hash 比对与缺失硬失败（保持 WARN 可见），未声明的新回滚快照仍判多余副本 FAIL
   （ratchet：新快照必须先登记 EXPECTED_COPIES）。§4.2 决策落单后，同一提交删除
   EXPECTED_COPIES 条目并撤销本分类。

退出码
------
0 = 无漂移 / 无缺失 / 无多余副本（已声明冻结副本不参与判定，仅 WARN 留痕）；
1 = 有漂移，或真源缺失，或预期副本缺失（非 linked worktree / --require-expected），
    或发现未声明副本，或根目录不可用；
2 = 参数错误（argparse 默认）。

用法
----
  python tools/check_tokens_drift.py                 # 扫脚本所在仓库/worktree
  python tools/check_tokens_drift.py --root PATH     # 指定根（如 live root：C:/项目/老田的AI助手）
  python tools/check_tokens_drift.py --json          # 机器可读（供 merge/test gate 消费）
  python tools/check_tokens_drift.py --quiet         # 静默，只留退出码
  python tools/check_tokens_drift.py --require-expected   # linked worktree 也强制要求副本存在

--json 与 --quiet 同用时仍输出 JSON（机器输出是唯一目的）。

说明：本脚本只读，不写任何文件；不删除副本、不改 tokens 内容。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from pathlib import Path

try:  # Windows 下 stdout 被重定向时默认 GBK，中文/符号会 UnicodeEncodeError
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, OSError):  # pragma: no cover - 老 Python/受限环境
    pass

# 唯一物理真源（相对根目录）；UI 宪法 v1 §4.1
CANONICAL_REL = "portal/static/tokens.css"

# 预期存在的 tokens.css 副本（真源 + 生成/备份副本）。
# 依据：2026-11-03 审计实测 3 份副本 sha256 相同；本单不删除副本。
# 副本退役/新增时：必须与本脚本、docs/design/2026-11-03_tokens单一真源说明_v1.md
# 同一提交更新（副本清单即唯一登记表）。
EXPECTED_COPIES = (
    CANONICAL_REL,  # 唯一真源（git 跟踪）
    "portal/picks_public/static/tokens.css",  # 选股公开静态发布产物（gitignore: portal/picks_public/）
    "portal/work/publish_rollback_20261028/static/tokens.css",  # 2026-10-28 发布回滚快照（gitignore: work/）
)

# 冻结历史快照前缀（2026-11-29 D-20261129-002，设计文档 §4.2 桥接）：
# 命中前缀且已声明在 EXPECTED_COPIES 的副本 = 一次性回滚备份，按定义冻结当时的
# tokens 值（非长期生成物，设计文档 §2 表第 3 行）。语义：豁免 hash 比对与缺失
# 硬失败（WARN 留痕）；**未声明**的命中前缀副本仍走多余副本 FAIL（ratchet：
# 新回滚快照必须先登记 EXPECTED_COPIES 才能冻结）。决策单（§4.2 A 归档 / B
# 改造）落单后同提交删除 EXPECTED_COPIES 条目并移除本前缀。
FROZEN_COPY_PREFIXES = ("portal/work/publish_rollback_",)

FROZEN_PENDING_DECISION = (
    "冻结历史快照：豁免 hash 比对与缺失硬失败（按定义冻结当时值）；"
    "处置待 Lead/A0 决策（设计文档 §4.2：A 回收站归档 / B 改造为周期性发布快照）"
)

# 扫描时整棵剪掉的目录名（运行态/缓存/隔离区，"等"=AGENTS.md §8 不入册目录）。
# 注意：.worktrees 必须排除——各任务 worktree 内的 tokens.css 属于各自分支，
# 不代表本树漂移，且会造成 O(worktree 数) 放大。
IGNORED_DIR_NAMES = frozenset(
    {
        ".git",
        ".worktrees",
        "node_modules",
        "__pycache__",
        ".venvs",
        ".venv",
        "venv",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
        ".tox",
        ".idea",
        ".vscode",
    }
)

TOKENS_NAME = "tokens.css"
STATUS_OK = "ok"
STATUS_DRIFT = "drift"
STATUS_MISSING = "missing"
STATUS_ABSENT_OPTIONAL = "absent_optional"
STATUS_UNEXPECTED = "unexpected"
STATUS_FROZEN = "frozen"  # 冻结历史快照：豁免 hash 比对与缺失硬失败（见 FROZEN_PENDING_DECISION）

_CHUNK = 1024 * 1024


def sha256_file(path: Path) -> str:
    """流式 sha256（大文件也不整读进内存）。"""
    digest = hashlib.sha256()
    with path.open("rb") as fp:
        for chunk in iter(lambda: fp.read(_CHUNK), b""):
            digest.update(chunk)
    return digest.hexdigest()


def is_linked_worktree(root: Path) -> bool:
    """linked worktree 判定：git worktree add 生成的 .git 是文件（gitdir 指针）。

    主工作树/普通 checkout 的 .git 是目录；没有 .git（临时测试根）按"严格根"处理。
    该判定只用于"gitignored 生成副本缺失是否容忍"，不参与 hash 判定。
    """
    git_entry = root / ".git"
    return git_entry.is_file()


def discover_tokens_copies(root: Path) -> list[str]:
    """返回根目录下所有 tokens.css 的相对路径（posix 分隔、已排序、确定性）。"""
    found: list[str] = []
    for dirpath, dirnames, filenames in os.walk(root):
        # 原地剪枝：不进入隔离/缓存/运行态目录
        dirnames[:] = sorted(d for d in dirnames if d not in IGNORED_DIR_NAMES)
        if TOKENS_NAME in filenames:
            abs_path = Path(dirpath) / TOKENS_NAME
            try:
                rel = abs_path.relative_to(root).as_posix()
            except ValueError:  # pragma: no cover - os.walk 不应给出根外路径
                continue
            found.append(rel)
    return sorted(found)


def check(root: Path, require_expected: bool = False) -> dict:
    """执行一次漂移检查，返回 JSON 契约 dict（不抛业务异常，rc 由结果决定）。"""
    root = root.resolve()
    payload: dict = {
        "ok": False,
        "rc": 1,
        "root": root.as_posix(),
        "canonical": CANONICAL_REL,
        "canonical_sha256": None,
        "expected_copies": list(EXPECTED_COPIES),
        "linked_worktree": is_linked_worktree(root),
        "require_expected": bool(require_expected),
        "scanned": [],
        "copies": [],
        "drift": [],
        "missing": [],
        "unexpected": [],
        "warnings": [],
        "summary": {"scanned": 0, "ok": 0, "drift": 0, "missing": 0,
                    "unexpected": 0, "warnings": 0},
        "error": None,
    }

    if not root.is_dir():
        payload["error"] = "根目录不存在或不是目录: %s" % root.as_posix()
        return payload

    canonical_path = root / CANONICAL_REL
    if not canonical_path.is_file():
        # 真源缺失 = 最严重漂移（绝不能"反正副本也没有"放过）
        payload["missing"].append(CANONICAL_REL)
        payload["copies"].append(
            {"path": CANONICAL_REL, "sha256": None, "expected": True,
             "status": STATUS_MISSING, "is_canonical": True}
        )
        payload["error"] = "真源缺失: %s" % canonical_path.as_posix()
        payload["summary"]["missing"] = 1
        return payload

    canonical_sha = sha256_file(canonical_path)
    payload["canonical_sha256"] = canonical_sha

    scanned = discover_tokens_copies(root)
    payload["scanned"] = scanned
    scanned_set = set(scanned)
    expected_set = set(EXPECTED_COPIES)

    # 1) 逐项校对预期副本（真源 + 生成/备份副本）
    for rel in EXPECTED_COPIES:
        path = root / rel
        is_canonical = rel == CANONICAL_REL
        # 冻结历史快照（2026-11-29 D-20261129-002，设计文档 §4.2）：已声明 +
        # 命中 FROZEN_COPY_PREFIXES = 一次性回滚备份，按定义冻结当时的 tokens
        # 值 → 豁免 hash 比对与缺失硬失败，WARN 留痕（处置待 Lead/A0 决策）。
        frozen = (not is_canonical) and rel.startswith(FROZEN_COPY_PREFIXES)
        if path.is_file():
            digest = sha256_file(path)
            if frozen:
                payload["copies"].append(
                    {"path": rel, "sha256": digest, "expected": True,
                     "status": STATUS_FROZEN, "is_canonical": False}
                )
                payload["warnings"].append(
                    {"path": rel, "reason": FROZEN_PENDING_DECISION}
                )
            else:
                status = STATUS_OK if digest == canonical_sha else STATUS_DRIFT
                payload["copies"].append(
                    {"path": rel, "sha256": digest, "expected": True,
                     "status": status, "is_canonical": is_canonical}
                )
                if status == STATUS_DRIFT:
                    payload["drift"].append(rel)
            continue

        # 缺失：真源已在上面拦截；副本缺失是否硬失败取决于根类型/严格开关
        if frozen:
            # 冻结快照缺失 = 回滚备份被移除，属预期内的清理/归档，WARN 留痕不阻断
            payload["copies"].append(
                {"path": rel, "sha256": None, "expected": True,
                 "status": STATUS_FROZEN, "is_canonical": False}
            )
            payload["warnings"].append(
                {"path": rel,
                 "reason": FROZEN_PENDING_DECISION + "（当前缺失，容忍）"}
            )
        elif payload["linked_worktree"] and not require_expected:
            payload["copies"].append(
                {"path": rel, "sha256": None, "expected": True,
                 "status": STATUS_ABSENT_OPTIONAL, "is_canonical": False}
            )
            payload["warnings"].append(
                {"path": rel,
                 "reason": "linked worktree 中为 gitignore 生成/备份副本，fresh checkout "
                           "缺省不存在；live root 必须以 --require-expected 或非 worktree 根运行"}
            )
        else:
            payload["copies"].append(
                {"path": rel, "sha256": None, "expected": True,
                 "status": STATUS_MISSING, "is_canonical": False}
            )
            payload["missing"].append(rel)

    # 2) 未声明的第二副本：即使 hash 相同也判失败（单一真源不允许复制扩散）
    for rel in scanned:
        if rel in expected_set:
            continue
        path = root / rel
        try:
            digest = sha256_file(path)
        except OSError:
            digest = None
        payload["copies"].append(
            {"path": rel, "sha256": digest, "expected": False,
             "status": STATUS_UNEXPECTED, "is_canonical": False}
        )
        payload["unexpected"].append(rel)

    drift_n = len(payload["drift"])
    missing_n = len(payload["missing"])
    unexpected_n = len(payload["unexpected"])
    ok_n = sum(1 for c in payload["copies"] if c["status"] == STATUS_OK)
    payload["summary"] = {
        "scanned": len(scanned),
        "ok": ok_n,
        "drift": drift_n,
        "missing": missing_n,
        "unexpected": unexpected_n,
        "warnings": len(payload["warnings"]),
    }
    payload["ok"] = not (drift_n or missing_n or unexpected_n)
    payload["rc"] = 0 if payload["ok"] else 1
    return payload


def _format_human(payload: dict) -> str:
    lines: list[str] = []
    lines.append("[tokens-drift] 根目录: %s" % payload["root"])
    if payload.get("linked_worktree"):
        lines.append("[tokens-drift] 模式: linked worktree（gitignored 生成副本缺失容忍，"
                     "live root 请用 --root 指向主工作树）")
    lines.append("[tokens-drift] 真源: %s sha256=%s"
                 % (payload["canonical"], payload.get("canonical_sha256") or "-"))
    lines.append("[tokens-drift] 预期副本: %d 个（含真源）" % len(payload["expected_copies"]))
    for copy in payload["copies"]:
        status = copy["status"]
        if status == STATUS_OK:
            tag = "OK    "
        elif status == STATUS_DRIFT:
            tag = "DRIFT "
        elif status == STATUS_MISSING:
            tag = "MISSING"
        elif status == STATUS_UNEXPECTED:
            tag = "EXTRA "
        else:
            tag = "WARN  "
        extra = ""
        if status == STATUS_DRIFT:
            extra = " sha256=%s != 真源 %s" % (copy["sha256"], payload["canonical_sha256"])
        elif status == STATUS_UNEXPECTED:
            extra = " sha256=%s（未在 EXPECTED_COPIES 声明）" % (copy["sha256"] or "读取失败")
        elif status == STATUS_ABSENT_OPTIONAL:
            extra = "（linked worktree 生成/备份副本缺省不存在，容忍）"
        lines.append("  %s %s%s" % (tag, copy["path"], extra))
    for warning in payload["warnings"]:
        lines.append("[tokens-drift] WARN 缺失 %s：%s" % (warning["path"], warning["reason"]))
    if payload["error"]:
        lines.append("[tokens-drift] ERROR %s" % payload["error"])
    counts = payload["summary"]
    if payload["ok"]:
        lines.append(
            "[tokens-drift] PASS：tokens 单一真源一致（扫描 %d 个；漂移 0；缺失 0；"
            "多余副本 0；警告 %d）" % (counts["scanned"], counts["warnings"])
        )
    else:
        lines.append(
            "[tokens-drift] FAIL：漂移 %d / 缺失 %d / 多余副本 %d（扫描 %d 个）"
            % (counts["drift"], counts["missing"], counts["unexpected"], counts["scanned"])
        )
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="tokens.css 单一真源漂移门（真源 = portal/static/tokens.css）"
    )
    parser.add_argument(
        "--root",
        default=None,
        help="扫描根目录（默认：本脚本所在仓库/worktree 根，即 tools/ 的上一级）",
    )
    parser.add_argument("--json", action="store_true", help="输出机器可读 JSON（rc 语义不变）")
    parser.add_argument("--quiet", action="store_true", help="静默：不输出人类可读文本，只留退出码")
    parser.add_argument(
        "--require-expected",
        action="store_true",
        help="linked worktree 中也要求 EXPECTED_COPIES 全部存在（默认：gitignored 生成副本缺失降级 WARN）",
    )
    return parser


def main(argv=None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.root:
        root = Path(args.root)
        if not root.is_absolute():
            root = Path.cwd() / root
    else:
        root = Path(__file__).resolve().parent.parent

    payload = check(root, require_expected=args.require_expected)

    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    elif not args.quiet:
        print(_format_human(payload))
    return int(payload["rc"])


if __name__ == "__main__":
    sys.exit(main())
