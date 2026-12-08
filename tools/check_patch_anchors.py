# -*- coding: utf-8 -*-
"""patch 锚点唯一性预检（2026-12-08 军师席）

问题
----
worker 让模型产出 {file, old, new} 补丁，落地时要求 `old` 在目标文件里
**恰好出现 1 次**。不满足就整单作废，报：

    CodeExecError: old_not_unique: agent_platform/a0_agent.py 里 old 出现 ×0
    （必须恰好 1 次，不猜改哪一处）

两种典型失败（2026-12-08 实测 D-20261208-002 连败 3 次）：
  · ×0 —— 锚点指向**不存在**的行。模型常假设「要改的分支已经存在」，
          于是锚在该分支上，而它正是要新增的。
  · ×N —— 锚点太短/太通用，文件里有多处。

这个检查**派单前就能做**，不必让 worker 烧一次尝试去发现。

用法
----
    # 直接给锚点（可重复）
    python -X utf8 tools/check_patch_anchors.py --file agent_platform/a0_agent.py \
        --anchor "    return OllamaLLM().chat(persona, user, model=model)"

    # 从某张卡的 desc 里自动抽取「带缩进的代码行」锚点再查
    python -X utf8 tools/check_patch_anchors.py --card D-20261208-003

    # 指定 worktree 根（默认主仓）
    python -X utf8 tools/check_patch_anchors.py --card D-... --repo .worktrees/D-...

判定
----
A1 每条锚点在目标文件里恰好出现 1 次
A2 锚点为空 → 跳过（不算失败，但要提示）
A3 --card 模式下，抽取到的锚点数必须 >= 1（抽不到说明题面里没有可定位的锚点）

退出码：0 全唯一 / 1 有锚点不唯一或不存在 / 2 前置失败
"""
from __future__ import annotations

import argparse
import io
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent

# 反引号里的内容；只挑「看起来是代码」的（含缩进，或含 = ( ) / 等符号）
BACKTICK = re.compile(r"`([^`]+)`")


def _load_card_desc(repo: Path, tid: str) -> tuple:
    sys.path.insert(0, str(repo / "tools"))
    import dispatch_task as D  # noqa: PLC0415
    cur = D.fold(str(repo / "work" / "p1" / "dispatch_queue.jsonl"))
    v = cur.get(tid) or {}
    return v.get("desc") or "", (v.get("allowed_paths") or [])


def _extract_anchors(desc: str) -> list:
    """从题面抽取候选锚点。

    两轮：
      ① 反引号内、且像代码的（首选——题面作者显式标记过，最可靠）
      ② 反引号抽不到时，退而扫正文里「像代码的行」：
         含 >=2 个代码符号（( ) = : " / [ ]）且长度 >= 12 的最小片段。
         为什么需要：2026-12-08 我自己写的两张卡把锚点直接放在正文里没加反引号，
         ① 抽到 0 条 → A3 报红，而那两卡的锚点其实是唯一的 —— 工具误报。
         修法是放宽抽取，不是逼作者改题面。
    """
    out = []
    for m in BACKTICK.finditer(desc):
        s = m.group(1)
        if not s.strip():
            continue
        if s[:1] in (" ", "\t") or any(t in s for t in ("(", ")", "=", ":", "return", "def ")):
            if re.fullmatch(r"[\w./\\-]+\.(?:py|ps1|sh|json|yaml|yml|md|sql|js|ts|html)", s.strip()):
                continue
            out.append(s)
    if out:
        return out

    # ② 兜底：只扫 **ASCII 片段**（锚点一定是 ASCII 代码，中文说明会污染边界）
    cands = []
    for m in re.finditer(r"[\x20-\x7e]{12,120}", desc):
        seg = m.group(0).strip()
        if not seg:
            continue
        if re.fullmatch(r"[\w./\\-]+\.(?:py|ps1|sh|json|yaml|yml|md|sql|js|ts|html)[,，]?", seg):
            continue
        sym = sum(1 for ch in '()=:"/[]' if ch in seg)
        if sym >= 2 and re.search(r"[A-Za-z_][A-Za-z0-9_]*\s*[=(]", seg):
            cands.append(seg)
    # 去重保序
    seen = set()
    for c in cands:
        if c not in seen:
            seen.add(c)
            out.append(c)
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="patch 锚点唯一性预检")
    ap.add_argument("--repo", default=str(REPO))
    ap.add_argument("--file", default="", help="目标文件（仓内相对路径）")
    ap.add_argument("--anchor", action="append", default=[], help="锚点字符串，可重复")
    ap.add_argument("--card", default="", help="从卡的 desc 自动抽取锚点")
    a = ap.parse_args(argv)

    repo = Path(a.repo)
    anchors = list(a.anchor)
    target = a.file

    if a.card:
        try:
            desc, paths = _load_card_desc(repo, a.card)
        except Exception as e:  # noqa: BLE001
            print("[前置失败] 读不到卡 %s：%s: %s" % (a.card, type(e).__name__, e))
            return 2
        if not desc:
            print("[前置失败] 卡 %s 没有 desc" % a.card)
            return 2
        if not target:
            target = paths[0] if paths else ""
        extracted = _extract_anchors(desc)
        print("  从 %s 的 desc 抽到 %d 条候选锚点" % (a.card, len(extracted)))
        if not extracted:
            print("  x A3 题面里没有可定位的锚点（模型只能靠猜 → 大概率 old_not_unique）")
            return 1
        anchors.extend(extracted)

    if not target:
        print("[前置失败] 没给 --file，且卡里没有 allowed_paths")
        return 2
    # 多目标文件时逐个查：一张卡改两个文件，锚点必须在**每个**文件里都唯一
    targets = []
    if a.card:
        _, paths = _load_card_desc(repo, a.card)
        targets = list(paths)
    if not targets:
        targets = [target]

    fails = 0
    for target in targets:
        fp = repo / target
        if not fp.is_file():
            print("[前置失败] 目标文件不存在：%s" % fp)
            return 2
        raw = io.open(fp, encoding="utf-8", errors="replace").read()
        crlf = raw.count("\r\n")
        print("  目标：%s  %d 字符  换行=%s"
              % (target, len(raw), "CRLF×%d" % crlf if crlf else "LF"))
        for s in anchors:
            if not s.strip():
                print("  - [skip] 空锚点")
                continue
            n = raw.count(s)
            if n == 1:
                print("  - [OK]   出现 1 次  %r" % (s[:60] + ("…" if len(s) > 60 else "")))
            else:
                fails += 1
                why = "文件里没有这段（锚点错，模型只能猜）" if n == 0 else "出现 %d 次（不唯一）" % n
                print("  - [FAIL] %s 里出现 %d 次 ← %s\n            %r" % (target, n, why, s[:80]))

    print()
    if fails:
        print("锚点不合格 %d 条：worker 会遇到 old_not_unique（全有或全无，整单作废）" % fails)
        return 1
    print("全部锚点在目标文件里恰好出现 1 次")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
