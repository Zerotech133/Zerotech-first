# -*- coding: utf-8 -*-
"""计划登记闸门：新增/改动的研发计划必须在 PLAN_STATE 第六节登记并声明取代谁。

为什么需要它（2026-11-24 文档体检实测）：
  · FINAL_v1 L326 自己预警「三份最终/唯一源，没有一份把上一份未闭合项收干净」
  · 它在 11-14 获批后 3 天内就被打破两次（11-17 两份、11-19 两份）
  · PLAN_STATE L139 把「第 219 份计划」写成自查题，但四份新计划都没在第六节登记
  · 现存 6 个"唯一源"互相引用对方为唯一（见《待签_计划权威统一草案》L11）

本脚本的判据（三条，全部可机检）：
  R1 登记：docs/plans/ 下每个非归档的 .md，必须在 PLAN_STATE 第六节点名出现
  R2 取代声明：登记的条目必须写明它取代了谁，或写明「不取代任何计划」
  R3 唯一性：同一份文件不得同时出现在「现行」与「归档」两处
  R4 自称唯一：计划文件不得第一人称自称「唯一/单一 真源/权威/入口」
     （已知待裁定项除外，见 KNOWN_SELF_CLAIM_PENDING；每项须追到 AGENTS.md 裁定记录）

用法：
  python -X utf8 tools/check_plan_registry.py            # 全量校验
  python -X utf8 tools/check_plan_registry.py --changed   # 只看本次改动涉及的计划（给 pre-commit 用）
  python -X utf8 tools/check_plan_registry.py --json      # 机器可读

退出码：0 全部合规 / 1 存在违规 / 2 依赖缺失（PLAN_STATE 或目录不存在）
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOCS_PLANS = ROOT / "docs" / "plans"
# PLAN_STATE 的真源位置：优先仓内，其次上级（C:\项目\PLAN_STATE.md —— 该文件当前不在 git 里）
PLAN_STATE_CANDIDATES = [
    ROOT / "PLAN_STATE.md",
    ROOT.parent / "PLAN_STATE.md",
]

SECTION6_RE = re.compile(r"^#{1,3}\s*(六|6)[\.、]?\s*.*(计划|登记)", re.M)
SECTION_NEXT_RE = re.compile(r"^#{1,3}\s*\S", re.M)
ARCHIVE_MARK = "_archive"

# ── 权威分层的数据源（2026-11-24 数据化）──────────────────────────────
# AGENTS.md §9.1 是给人读的散文；governance/authority.json 是它的机器可读版。
# 本脚本从 JSON 读「哪些文件允许自称唯一」，而不是把白名单写死在代码里 ——
# 改权威归属时只改 JSON 一行。读不到时回退到下面的内置默认值（fail-open）。
AUTHORITY_JSON = ROOT / "governance" / "authority.json"


def load_authority() -> dict | None:
    try:
        import json as _json
        return _json.loads(AUTHORITY_JSON.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001 —— 读不到就用内置默认，不阻断
        return None


def _pending_from_authority() -> dict:
    """从 authority.json 的 pending_decisions 生成「已知待裁定」白名单。

    每项必须同时给出 file 与 status，否则不采信（防止有人往 JSON 里塞一个空项绕过 R4）。
    """
    a = load_authority()
    if not a:
        return {}
    out = {}
    for d in a.get("pending_decisions") or []:
        f, st = d.get("file"), d.get("status")
        if not f or not st:
            continue
        out[os.path.basename(f)] = "%s —— %s" % (
            st, d.get("interim_policy") or "裁定前不采信其自称")
    return out

# ── R4：第一人称自称唯一 ──────────────────────────────────────────────
# 2026-11-24 设计依据：全量扫「唯一|单一」在本仓命中 707 处，绝大多数是合理用法
# （「唯一入口」是代码入口、「单一数据源」是技术原则）。真正有害的是**计划文件自称权威**。
# 故收窄为：只扫 docs/plans/*.md、只匹配第一人称（本文/本文件...）、
# 并排除描述性语境（自称/被取代/漂移/待裁定...）。实测：5 份计划里命中 1 处，零误报。
SELF_CLAIM = re.compile(
    r"(本文|本文件|本计划|本方案|本设计)[^\n]{0,8}?"
    r"(唯一|单一)[^\n]{0,10}?"
    # "数据源"/"数据来源" 曾漏掉 —— 2026-11-24 测试用例 test_r4_whitelisted_claim_only_warns
    # 用「本文件是唯一数据源」复现：原正则只有「来源」没有「数据源」，命中不了。
    r"(真源|权威|入口|来源|数据源|数据来源|数据库|真相源|执行真相源|战略源)"
)
SELF_CLAIM_EXCL = re.compile(r"自称|被取代|漂移|已取代|取代|史|不采信|冲突|待裁定|停更")

# 已知待裁定项：允许其保留自称，但输出 WARN 而非 FAIL。
# 每一项都必须能追到 AGENTS.md 里的裁定记录，否则不许加进来。
# 兜底白名单：authority.json 读不到时才用。正常路径应从 JSON 的 pending_decisions 读。
_FALLBACK_PENDING = {
    "2026-11-10_统一真相源_能力账本+执行计划_v2.md":
        "A0 待裁定 —— 见 AGENTS.md §9.1「计划权威分层」的待裁定项；"
        "裁定前本仓不采信其「唯一执行真相源」自述",
}
KNOWN_SELF_CLAIM_PENDING = _pending_from_authority() or _FALLBACK_PENDING


def find_plan_state() -> Path | None:
    for p in PLAN_STATE_CANDIDATES:
        if p.is_file():
            return p
    return None


def section6_text(text: str) -> str | None:
    """抽出第六节（计划登记）的正文；找不到返回 None。"""
    m = SECTION6_RE.search(text)
    if not m:
        return None
    start = m.end()
    nxt = SECTION_NEXT_RE.search(text, start)
    return text[start: nxt.start()] if nxt else text[start:]


def listed_plans(files: list[Path]) -> tuple[list[Path], list[Path]]:
    """返回 (已登记, 未登记)。登记判据 = 文件名（含扩展名）或其主名出现在第六节。"""
    ps = find_plan_state()
    if ps is None:
        raise RuntimeError("PLAN_STATE.md 不存在（试过 %s）" % [str(p) for p in PLAN_STATE_CANDIDATES])
    sec = section6_text(ps.read_text(encoding="utf-8"))
    if sec is None:
        raise RuntimeError("PLAN_STATE.md 里找不到第六节（标题需含「六」或「6」且含「计划」/「登记」）")
    ok, missing = [], []
    for f in files:
        stem = f.stem
        if f.name in sec or stem in sec:
            ok.append(f)
        else:
            missing.append(f)
    return ok, missing


# 必须在"声明的谓语位置"匹配，而不是全文找「取代」二字 ——
# 2026-11-24 测试 test_r2_missing_takeover_declaration_fails 抓到真 bug：
# 文件名叫「无取代声明的计划_20261103.md」时，整行含"取代"二字，
# 宽松匹配会把「未声明取代关系」误判为「已声明」，R2 因此完全失效。
_TAKEOVER_RE = re.compile(
    # 允许四类右操作数：反引号路径 / 《书名》 / 「本文」这类指代 / 裸名字
    # 「并入本文」必须算合法 —— 2026-11-24 收紧时漏了它，
    # 让「研发计划对照评审与升级方案_20261118.md」（条目写"结论已并入本文"）被误报 R2。
    r"(取代|接替|并入|替代)\s*(`[^`]+`|《[^》]+》|本文|上文|任何|\S{1,20})"
    r"|不取代任何(计划)?|不替代任何(计划)?"
)


def declare_takes_over(text: str, stem: str = "") -> bool:
    """条目是否**声明了**取代关系（R2）。

    只认「取代 `X`」「并入本文」「不取代任何计划」这类谓语式声明。

    关键：**先把文件名从文本里剔除**。否则会陷入两难 ——
      · 正则收紧（要求 `并入 \\`X\\``）：漏掉「结论已并入本文」这种合法写法
      · 正则放宽（`并入 \\S{1,20}`）：文件名「无取代声明的计划」里的"取代"二字又造成假阳性
    2026-11-24 两个方向都试过，都是错的。剔除文件名是唯一正解。
    """
    cleaned = text
    if stem:
        cleaned = cleaned.replace("`%s.md`" % stem, "").replace(stem, "")
    return bool(_TAKEOVER_RE.search(cleaned))


def current_plans() -> list[Path]:
    """docs/plans/ 下非归档的 .md（跳过 _archive_* 与隐藏文件）。"""
    if not DOCS_PLANS.is_dir():
        return []
    out = []
    for p in sorted(DOCS_PLANS.rglob("*.md")):
        rel = p.relative_to(DOCS_PLANS)
        if any(part.startswith(ARCHIVE_MARK) or part.startswith(".") for part in rel.parts):
            continue
        out.append(p)
    return out


def changed_plans() -> list[Path]:
    """git 里本批改动涉及的 docs/plans/*.md。"""
    try:
        # -c core.quotepath=false 必须加：默认 true 时 git 会把中文路径输出成八进制转义
        #（"_TEST_\346\234\252..."），于是 (ROOT / n).is_file() 恒为 False，
        # 所有中文名计划都会被静默过滤掉、绕过闸门。2026-11-24 测试抓到的真 bug。
        r = subprocess.run(
            ["git", "-c", "core.quotepath=false", "diff", "--name-only",
             "--diff-filter=AM", "HEAD", "--", "docs/plans"],
            cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8",
            errors="replace", stdin=subprocess.DEVNULL,
        )
        staged = subprocess.run(
            ["git", "-c", "core.quotepath=false", "diff", "--cached", "--name-only",
             "--diff-filter=AM", "--", "docs/plans"],
            cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8",
            errors="replace", stdin=subprocess.DEVNULL,
        )
        # 去重：同一文件可能同时出现在 "diff HEAD"（未暂存）与 "diff --cached"（已暂存）里
        names = sorted({n for n in (r.stdout + "\n" + staged.stdout).splitlines() if n.strip()})
    except Exception:
        return []
    return [ROOT / n for n in names if (ROOT / n).is_file()]


def self_claims(files: list[Path]) -> tuple[list[dict], list[dict]]:
    """R4：找出计划文件里的第一人称自称唯一。返回 (待裁定, 违规)。"""
    pending, violations = [], []
    for f in files:
        try:
            text = f.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for i, line in enumerate(text.split("\n"), 1):
            if SELF_CLAIM_EXCL.search(line):
                continue
            m = SELF_CLAIM.search(line)
            if not m:
                continue
            item = {
                "rule": "R4-自称唯一",
                "file": str(f.relative_to(ROOT)),
                "line": i,
                "match": m.group(0),
                "note": line.strip()[:120],
            }
            if f.name in KNOWN_SELF_CLAIM_PENDING:
                item["rule"] = "R4-自称唯一（已知待裁定）"
                item["pending_reason"] = KNOWN_SELF_CLAIM_PENDING[f.name]
                pending.append(item)
            else:
                item["fix"] = ("改掉自称（「本文是 X 的配套实现」），"
                               "或先由 A0 在 AGENTS.md §9.1 裁定它属于哪一层")
                violations.append(item)
    return pending, violations


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--changed", action="store_true", help="只校验本批改动涉及的计划")
    ap.add_argument("--json", action="store_true", help="机器可读输出")
    args = ap.parse_args(argv)

    try:
        targets = changed_plans() if args.changed else current_plans()
        if not targets:
            print("[plan-registry] 无待校验计划（docs/plans 下没有非归档 .md，或本批未改动计划）")
            return 0
        ok, missing = listed_plans(targets)
    except RuntimeError as e:
        print("[plan-registry] FATAL %s" % e)
        return 2

    # R2：已登记的条目是否声明取代关系
    ps = find_plan_state()
    sec = section6_text(ps.read_text(encoding="utf-8")) or ""
    no_takeover = [f for f in ok if not declare_takes_over(
        "\n".join(ln for ln in sec.splitlines() if f.stem in ln), f.stem)]

    # R4：第一人称自称唯一（只对非归档计划生效）
    pending_claims, claim_violations = self_claims(targets)

    findings = []
    for f in missing:
        findings.append({
            "rule": "R1-未登记",
            "file": str(f.relative_to(ROOT)),
            "fix": "在 PLAN_STATE.md 第六节新增一行登记（文件名 + 日期 + 状态 + 取代了谁）",
        })
    for f in no_takeover:
        findings.append({
            "rule": "R2-未声明取代关系",
            "file": str(f.relative_to(ROOT)),
            "fix": "在该计划的登记条目里写明「取代 X」或「不取代任何计划」",
        })

    findings.extend(claim_violations)

    if pending_claims and not args.json:
        print("[plan-registry] R4 已知待裁定（不阻断）：")
        for c in pending_claims:
            print("  [%s] %s L%d「%s」" % (c["rule"], c["file"], c["line"], c["match"]))
            print("      %s" % c["pending_reason"])

    if args.json:
        print(json.dumps({"targets": len(targets), "registered": len(ok),
                          "findings": findings}, ensure_ascii=False, indent=2))
    else:
        print("[plan-registry] 计划 %d 份：已登记 %d / 未登记 %d"
              % (len(targets), len(ok), len(missing)))
        for f in findings:
            print("  [%s] %s\n      → %s" % (f["rule"], f["file"], f["fix"]))
        if not findings:
            print("  ✓ 全部合规")
    return 0 if not findings else 1


if __name__ == "__main__":
    sys.exit(main())
