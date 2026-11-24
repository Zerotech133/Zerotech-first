# -*- coding: utf-8 -*-
"""能力自检（capability-self-audit）：核对 CAPABILITIES.json 与真实工具/新鲜度，漂移即报警。

检查项：
  1. 每条能力的 `how` 里引用的脚本/路径是否真实存在；
  2. status=ready 但引用脚本缺失 → drift（纸面能力）；
  3. CAPABILITIES.json 的 generated_at 超过 --max-age-hours → stale（能力卡过期）；
  4. 缺失/空能力名 → bad_entry。

只读；结果落 dev_events(patrol_verdict)；退出码 0 无漂移 / 1 有漂移 / 2 自身错误。
环境：CAPABILITY_AUDIT=off 跳过。
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sys
import time
from pathlib import Path

PLATFORM = Path(__file__).resolve().parents[1]
REPO = PLATFORM.parent
PROFILE = Path(os.path.expanduser("~")) / ".hermes" / "profiles" / "zhaoyun"
REGISTRY = PLATFORM / "skills" / "registry.json"
KILL_ENV = "CAPABILITY_AUDIT"
KILL_VALUES = ("off", "0", "false", "no")
MAX_AGE_HOURS = 48


def _read_json(path) -> dict | None:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None


def _resolve_repo_path(p: str) -> Path | None:
    """相对路径按仓根解析；空串返回 None（Path('') 会静默变成当前目录，不能用来判存在）。"""
    s = str(p or "").strip()
    if not s:
        return None
    pp = Path(s)
    return pp if pp.is_absolute() else (REPO / pp)


def _script_from_cmd(cmd: str) -> Path | None:
    """从 'python agent_platform/skills/x/scripts/verify.py' 里取出脚本路径。"""
    for tok in str(cmd or "").split():
        if tok.endswith(".py") or tok.endswith(".ps1"):
            return _resolve_repo_path(tok)
    return None


# how 里可核验入口的识别（保持与旧实现同一正则，避免识别面漂移）
_REF_RE = re.compile(r"([A-Za-z0-9_./\\-]+\.(?:py|ps1|html))")


def _refs_in_how(how: str) -> list[str]:
    """取 how 里**全部**脚本/页面入口（按出现顺序去重；旧实现只看第一个）。"""
    out: list[str] = []
    seen = set()
    for m in _REF_RE.finditer(str(how or "")):
        ref = m.group(1)
        if ref not in seen:
            seen.add(ref)
            out.append(ref)
    return out


def _ref_exists(ref: str) -> bool:
    """入口是否存在：绝对路径直判；相对路径先按仓根、再按 agent_platform 兜一层（沿用旧回退）。"""
    p = _resolve_repo_path(ref)
    if p is None:
        return False
    if p.exists():
        return True
    return (PLATFORM / str(ref)).exists()


def _same_card(declared_source: str, card_path: Path) -> bool:
    try:
        return Path(str(declared_source)).resolve() == card_path.resolve()
    except OSError:
        return False


def _card_registry_drift(prof: Path, caps: list[dict], registry_path=None) -> list[dict]:
    """能力卡 ↔ 技能注册表 **双向** 对账（2026-11-25 T10 补盲区）。

    背景：registry 由 build_skills.py 从某张卡生成，而审计此前**只遍历 registry**，
    于是「卡里有、registry 没有」的能力永远不被评估也不报警（t-sanchao 就这样静默了）。

    三条判据：
      · card_not_in_registry  —— 卡里有、registry 没有（未 build_skills）
      · registry_not_in_card  —— registry 有、卡里没有（能力删了/改名，registry 过期）
      · card_registry_mismatch —— 两边都有但对不上（SKILL.md 缺失 / verify 脚本缺失 /
                                  卡里 verify 与 registry verify_cmd 不一致）

    只对「同一对」比对：默认要求 registry.source 正是本次审计的卡（否则拿赵云的 registry
    去套诸葛亮的卡会满屏假漂移）；显式传 registry_path（CLI --registry）时无条件比对，
    供临时卡/回归测试使用。
    """
    reg_p = Path(registry_path) if registry_path else REGISTRY
    reg = _read_json(reg_p)
    if not reg or not (reg.get("skills") or []):
        if registry_path:
            return [{"kind": "registry_unreadable", "detail": "registry 读不到或为空：%s" % reg_p}]
        return []
    card_path = prof / "skills" / "CAPABILITIES.json"
    if registry_path is None and not _same_card(str(reg.get("source") or ""), card_path):
        # 这张卡不是该 registry 的数据源 → 不比对（避免跨席位假漂移）
        return []
    reg_map = {str(s.get("name")): s for s in reg.get("skills") or [] if s.get("name")}
    card_map = {str(c.get("name")): c for c in caps if c.get("name")}
    drift: list[dict] = []

    for name in sorted(set(card_map) - set(reg_map)):
        target = _script_from_cmd(str(card_map[name].get("verify") or ""))
        hint = ""
        if target is not None:
            hint = "；卡里的 verify 脚本 %s %s" % (target, "存在" if target.exists() else "不存在")
        drift.append({
            "kind": "card_not_in_registry",
            "capability": name,
            "registry": str(reg_p),
            "detail": "卡里有、registry 没有（该能力从未 build_skills，此前审计会静默放过）%s" % hint,
        })

    for name in sorted(set(reg_map) - set(card_map)):
        drift.append({
            "kind": "registry_not_in_card",
            "capability": name,
            "registry": str(reg_p),
            "detail": "registry 有、卡里没有（能力已删或改名，registry 过期）：%s" % (
                reg_map[name].get("path") or "(未登记 path)"),
        })

    for name in sorted(set(card_map) & set(reg_map)):
        s, c = reg_map[name], card_map[name]
        problems = []
        skill_md = _resolve_repo_path(str(s.get("path") or ""))
        if skill_md is None or not skill_md.exists():
            problems.append("SKILL.md 缺失：%s" % (s.get("path") or "(registry 未登记 path)"))
        vcmd = str(s.get("verify_cmd") or "")
        vscript = _script_from_cmd(vcmd)
        if vscript is None:
            problems.append("registry 未给 verify_cmd")
        elif not vscript.exists():
            problems.append("verify 脚本缺失：%s" % vscript)
        declared = str(c.get("verify") or "").strip()
        declared_script = _script_from_cmd(declared)
        if declared_script is not None:
            if not declared_script.exists():
                problems.append("卡里的 verify 脚本不存在：%s" % declared_script)
            elif vscript is not None and vscript.exists() \
                    and declared_script.resolve() != vscript.resolve():
                # 两个入口不一致是允许的（如 exclusive_check 是专用核验脚本），
                # 但 registry 的 verify 必须真的引用它，否则两处各说各话 → 算不一致。
                try:
                    body = vscript.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    body = ""
                if declared_script.name not in body:
                    problems.append(
                        "卡里 verify（%s）与 registry verify_cmd（%s）不一致，且后者未引用前者"
                        % (declared_script.name, vscript.name))
        if problems:
            drift.append({
                "kind": "card_registry_mismatch",
                "capability": name,
                "registry": str(reg_p),
                "detail": "；".join(problems),
            })
    return drift


def _registry_result():
    """优先用 Agent Skills 注册表做真实 verify；不可用时返回 None（回退旧逻辑）。"""
    try:
        sys.path.insert(0, str(PLATFORM / "tools"))
        from skill_registry import list_skills, verify_all  # noqa: WPS433

        rep = verify_all()
        drift = [
            {
                "kind": "verify_failed",
                "capability": r["name"],
                "detail": str(r.get("detail") or "")[:160],
            }
            for r in rep.get("results") or []
            if not r.get("ok")
        ]
        warnings = [
            {
                "kind": "manual",
                "capability": s.get("name"),
                "detail": "需人工核验（无自动 verify）",
            }
            for s in list_skills().get("skills") or []
            if s.get("manual")
        ]
        return {
            "drift": drift,
            "warnings": warnings,
            "total": rep.get("total", 0),
            "failed": rep.get("failed") or [],
        }
    except Exception:  # noqa: BLE001
        return None


def kill_switch_on(env=None) -> bool:
    env = os.environ if env is None else env
    return str(env.get(KILL_ENV) or "").strip().lower() in KILL_VALUES


def _parse_age_hours(ts: str) -> float:
    try:
        t = dt.datetime.fromisoformat(str(ts))
    except ValueError:
        return -1.0
    if t.tzinfo is None:
        t = t.astimezone()
    return (dt.datetime.now().astimezone() - t).total_seconds() / 3600.0


def _card_registry_summary(prof: Path, caps: list[dict], registry_path=None) -> dict:
    """对账读数（不判对错，只报两边集合差）：验收/巡检时能直接看到 in_card_not_registry。"""
    reg_p = Path(registry_path) if registry_path else REGISTRY
    reg = _read_json(reg_p) or {}
    reg_names = {str(s.get("name")) for s in reg.get("skills") or [] if s.get("name")}
    card_names = {str(c.get("name")) for c in caps if c.get("name")}
    compared = bool(registry_path) or _same_card(
        str(reg.get("source") or ""), prof / "skills" / "CAPABILITIES.json")
    return {
        "registry": str(reg_p),
        "registry_total": len(reg_names),
        "card_total": len(card_names),
        "compared": compared,
        "in_card_not_registry": sorted(card_names - reg_names) if compared else [],
        "in_registry_not_card": sorted(reg_names - card_names) if compared else [],
    }


def check(
    profile: Path | None = None,
    max_age_hours: float = MAX_AGE_HOURS,
    use_registry: bool | None = None,
    registry_path: str | Path | None = None,
) -> dict:
    prof = Path(profile) if profile else PROFILE
    if use_registry is None:
        try:
            use_registry = prof.resolve() == PROFILE.resolve()
        except OSError:
            use_registry = False
    path = prof / "skills" / "CAPABILITIES.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        return {
            "ok": False,
            "error": "capabilities_unreadable",
            "detail": type(exc).__name__,
            "drift": [],
        }
    caps = [c for c in (data.get("capabilities") or []) if isinstance(c, dict)]
    age = _parse_age_hours(data.get("generated_at") or "")
    stale = age < 0 or age > max_age_hours
    # 卡 ↔ registry 双向对账：与 use_registry 无关（补「卡里有、registry 没有」的盲区）
    card_reg_drift = _card_registry_drift(prof, caps, registry_path)
    reg = _registry_result() if use_registry else None
    if reg is not None:
        drift = list(reg["drift"]) + card_reg_drift
        warnings = list(reg["warnings"])
        if stale:
            drift.append(
                {
                    "kind": "stale",
                    "generated_at": data.get("generated_at"),
                    "age_hours": round(age, 1) if age >= 0 else None,
                    "max_age_hours": max_age_hours,
                    "detail": "能力卡生成时间过旧或缺失",
                }
            )
        return {
            "ok": not drift,
            "generated_at": data.get("generated_at") or "",
            "total": int(data.get("total") or len(caps)),
            "ready": int(data.get("ready") or 0),
            "stale": stale,
            "max_age_hours": max_age_hours,
            "drift": drift,
            "warnings": warnings,
            "card_registry": _card_registry_summary(prof, caps, registry_path),
            "source": "skills_registry",
            "checked_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        }
    drift = []
    warnings = []
    for c in caps:
        name = str(c.get("name") or "")
        how = str(c.get("how") or "")
        status = str(c.get("status") or "unknown")
        if not name:
            drift.append({"kind": "bad_entry", "detail": "能力名为空"})
            continue
        # 2026-11-25 T14：原来只看 how 里**第一个** .py，多入口能力（如 brief-trend 写了 3 个）
        # 会把「第一个在」误判成「整条完整」。现在逐个核：首入口缺失仍是 drift（沿用原强度），
        # 其余入口缺失只报 warn（how 里的路径不一定是必需入口，升 fail 会造假红）。
        refs = _refs_in_how(how)
        if not refs:
            if status == "ready":
                warnings.append(
                    {
                        "kind": "no_ref",
                        "capability": name,
                        "detail": "ready 能力未给出可核验脚本路径（建议补 how）",
                    }
                )
            continue
        if not _ref_exists(refs[0]):
            drift.append(
                {
                    "kind": "missing_ref",
                    "capability": name,
                    "ref": refs[0],
                    "status": status,
                    "detail": "引用脚本不存在（纸面能力）",
                }
            )
        if len(refs) > 1:
            missing = [r for r in refs if not _ref_exists(r)]
            if missing:
                warnings.append(
                    {
                        "kind": "partial_ref",
                        "capability": name,
                        "declared": len(refs),
                        "found": len(refs) - len(missing),
                        "missing": missing,
                        "detail": "本能力声明了 %d 个入口，检出 %d 个；缺：%s"
                                  % (len(refs), len(refs) - len(missing), "、".join(missing)),
                    }
                )
    age = _parse_age_hours(data.get("generated_at") or "")
    stale = age < 0 or age > max_age_hours
    drift.extend(card_reg_drift)   # 卡 ↔ registry 对账（fallback 分支同样要比）
    if stale:
        drift.append(
            {
                "kind": "stale",
                "generated_at": data.get("generated_at"),
                "age_hours": round(age, 1) if age >= 0 else None,
                "max_age_hours": max_age_hours,
                "detail": "能力卡生成时间过旧或缺失",
            }
        )
    return {
        "ok": not drift,
        "generated_at": data.get("generated_at") or "",
        "total": int(data.get("total") or len(caps)),
        "ready": int(data.get("ready") or 0),
        "stale": stale,
        "max_age_hours": max_age_hours,
        "drift": drift,
        "warnings": warnings,
        "card_registry": _card_registry_summary(prof, caps, registry_path),
        "checked_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
    }


def emit_audit(rep: dict) -> dict:
    try:
        sys.path.insert(0, str(REPO / "tools"))
        import events  # noqa: WPS433

        bad = len(rep.get("drift") or [])
        return events.emit(
            kind="patrol_verdict",
            task="ZHAOYUN",
            agent="ZHAOYUN",
            detail=(
                "capability_audit ok=%s drift=%d total=%d"
                % (rep.get("ok"), bad, rep.get("total", 0))
            )[:300],
        )
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": type(e).__name__}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="能力自检：能力卡 vs 真实工具/新鲜度/注册表")
    ap.add_argument("--profile", default=str(PROFILE))
    ap.add_argument("--max-age-hours", type=float, default=MAX_AGE_HOURS)
    ap.add_argument("--registry", default=None,
                    help="显式指定技能注册表做卡↔registry 对账（默认 agent_platform/skills/registry.json，"
                         "且仅当 registry.source 正是本次审计的卡时才比对）")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args(argv)
    if kill_switch_on():
        if not args.quiet:
            print(
                json.dumps({"ok": False, "skipped": "kill_switch"}, ensure_ascii=False)
            )
        return 0
    try:
        rep = check(Path(args.profile), args.max_age_hours, registry_path=args.registry)
        rep["audit"] = emit_audit(rep)
    except Exception as e:  # noqa: BLE001
        print(
            json.dumps(
                {"ok": False, "error": type(e).__name__, "detail": str(e)[:200]},
                ensure_ascii=False,
            )
        )
        return 2
    if args.json:
        print(json.dumps(rep, ensure_ascii=False, indent=1))
    elif not args.quiet:
        cr = rep.get("card_registry") or {}
        print(
            "能力自检 | total=%s ready=%s stale=%s drift=%d warnings=%d | 卡↔registry: card=%s registry=%s 比对=%s in_card_not_registry=%s"
            % (
                rep.get("total"),
                rep.get("ready"),
                rep.get("stale"),
                len(rep.get("drift") or []),
                len(rep.get("warnings") or []),
                cr.get("card_total", "?"),
                cr.get("registry_total", "?"),
                cr.get("compared", "?"),
                cr.get("in_card_not_registry") or [],
            )
        )
        for d in rep.get("drift") or []:
            print(
                "[漂移]",
                d.get("kind"),
                d.get("capability") or "",
                d.get("detail") or "",
            )
        for w in rep.get("warnings") or []:
            print(
                "[提示]",
                w.get("kind"),
                w.get("capability") or "",
                w.get("detail") or "",
            )
    return 0 if rep.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
