# -*- coding: utf-8 -*-
"""诸葛亮(AI1) 席位技能 双份一致性检查（2026-12-08 军师席）

背景
----
AI1 的技能包有两份：
  · 运行时真源  ~/.hermes/profiles/AI1/skills/<pack>/SKILL.md
  · 仓内镜像    agent_platform/skills/ai1/<pack>/SKILL.md（进 git，可评审）

双份副本最大的风险是**静默漂移**——改了运行时那份忘了同步仓里（或反之），
两边各自演化，几个月后没人说得清哪份是真的。所以在这里做字节级比对。

判据
----
S1  两侧 5 个包都存在
S2  每对文件字节完全一致（sha256 相同）
S3  仓内镜像的 frontmatter 可解析，且 name 与目录名一致
S4  仓内 registry（ai1_registry.json）登记的 path 全部存在
S5  能力卡两侧一致，且 capabilities 条目数与 total 自洽

用法
----
    python -X utf8 tools/verify_ai1_skills_sync.py
    python -X utf8 tools/verify_ai1_skills_sync.py --profile <dir> --repo <dir>

退出码：0 全一致 / 1 有漂移 / 2 前置失败
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
DEFAULT_PROFILE = Path.home() / ".hermes" / "profiles" / "AI1" / "skills"
PACKS = (
    "seat-supervision",
    "judge-and-verifier",
    "dispatch-spec",
    "false-completion",
    "command-console",
)


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def _frontmatter_name(p: Path):
    try:
        raw = p.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    if not raw.startswith("---"):
        return None
    parts = raw.split("---", 2)
    if len(parts) < 3:
        return None
    for line in parts[1].splitlines():
        line = line.strip()
        if line.startswith("name:"):
            return line.split(":", 1)[1].strip().strip('"').strip("'")
    return None


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="AI1 席位技能双份一致性检查")
    ap.add_argument("--profile", default=str(DEFAULT_PROFILE))
    ap.add_argument("--repo", default=str(REPO))
    a = ap.parse_args(argv)

    prof = Path(a.profile)
    repo_skills = Path(a.repo) / "agent_platform" / "skills" / "ai1"

    if not prof.is_dir():
        print("[前置失败] 运行时技能目录不存在：%s" % prof)
        return 2
    if not repo_skills.is_dir():
        print("[前置失败] 仓内镜像目录不存在：%s" % repo_skills)
        return 2

    fails, notes = [], []

    # ---- S1 / S2：逐包存在性与字节一致 ----
    missing = []
    drift = []
    for pk in PACKS:
        sp = prof / pk / "SKILL.md"
        rp = repo_skills / pk / "SKILL.md"
        if not sp.is_file() or not rp.is_file():
            missing.append("%s(运行时=%s 仓内=%s)" % (pk, sp.is_file(), rp.is_file()))
            continue
        hs, hr = _sha(sp), _sha(rp)
        if hs != hr:
            drift.append("%s  运行时 %d B/%s  仓内 %d B/%s"
                         % (pk, sp.stat().st_size, hs[:12], rp.stat().st_size, hr[:12]))
    if missing:
        fails.append("S1 缺文件 %d 个：%s" % (len(missing), "; ".join(missing)))
    else:
        notes.append("S1 五个包两侧都在 ✓")
    if drift:
        fails.append("S2 内容漂移 %d 个：%s" % (len(drift), "; ".join(drift)))
    else:
        notes.append("S2 五个包字节一致 ✓")

    # ---- S3：镜像 frontmatter ----
    bad_fm = []
    for pk in PACKS:
        rp = repo_skills / pk / "SKILL.md"
        if not rp.is_file():
            continue
        nm = _frontmatter_name(rp)
        if nm != pk:
            bad_fm.append("%s(frontmatter name=%r)" % (pk, nm))
    if bad_fm:
        fails.append("S3 frontmatter 不合：%s" % "; ".join(bad_fm))
    else:
        notes.append("S3 五个镜像 frontmatter 的 name 与目录名一致 ✓")

    # ---- S4：registry 登记路径存在 ----
    reg_p = Path(a.repo) / "agent_platform" / "skills" / "ai1_registry.json"
    if not reg_p.is_file():
        fails.append("S4 registry 不存在：%s" % reg_p)
    else:
        reg = json.loads(reg_p.read_text(encoding="utf-8"))
        if reg.get("schema") != "seat_skills/v1":
            fails.append("S4 registry schema=%r（应为 seat_skills/v1）" % reg.get("schema"))
        gone = [s.get("path") for s in (reg.get("skills") or [])
                if s.get("path") and not (Path(a.repo) / s["path"]).is_file()]
        if gone:
            fails.append("S4 registry 登记但文件不存在 %d 条：%s" % (len(gone), gone))
        else:
            notes.append("S4 registry %d 条登记路径全部存在 ✓" % len(reg.get("skills") or []))
        if reg.get("total") != len(reg.get("skills") or []):
            fails.append("S4 registry total=%r 与条目数 %d 不符"
                         % (reg.get("total"), len(reg.get("skills") or [])))

    # ---- S5：能力卡 ----
    cp, cr = prof / "CAPABILITIES.json", repo_skills / "CAPABILITIES.json"
    if not cp.is_file() or not cr.is_file():
        fails.append("S5 能力卡缺失（运行时=%s 仓内=%s）" % (cp.is_file(), cr.is_file()))
    else:
        if _sha(cp) != _sha(cr):
            fails.append("S5 能力卡两侧不一致（运行时 %s / 仓内 %s）"
                         % (_sha(cp)[:12], _sha(cr)[:12]))
        else:
            d = json.loads(cr.read_text(encoding="utf-8"))
            n = len(d.get("capabilities") or [])
            if d.get("total") != n:
                fails.append("S5 能力卡 total=%r 与条目数 %d 不符" % (d.get("total"), n))
            else:
                notes.append("S5 能力卡一致且自洽（%d 项）✓" % n)

    for x in notes:
        print("  [OK] %s" % x)
    for x in fails:
        print("  [FAIL] %s" % x)
    print()
    if fails:
        print("两侧不一致：%d 条不满足。修法：以运行时为准覆盖仓内镜像后重跑。" % len(fails))
        return 1
    print("全部一致：5 个技能包 + 能力卡，运行时与仓内镜像字节相同")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
