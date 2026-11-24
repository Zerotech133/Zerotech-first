# -*- coding: utf-8 -*-
"""build_carrier_bindings —— 生成 registry/carrier_bindings.json

为什么需要它
------------
「某席位在本机跑不跑得起来」这件事此前没有任何登记处：`seat_audit.py` 用一张
21 行手写的 PROFILE_TO_SEAT 把 profile 目录名翻译成席位 ID，漏一条就误报
（ACAD1 有完整载体却被报成"无法唤起"）。

「绑什么模型」已有真源：`engine/org_profiles.py` 的 profile_index()，本脚本**不碰它**。
本脚本只补它没有的那一半：**席位 → 载体（hermes profile / 守护进程 / 只读视图）**。

匹配规则（按优先级，先命中先得）
--------------------------------
  1. declared   — hr/<SEAT>/resume.yaml 里显式写 `profile: <name>`
  2. declared   — registry/profile_seats.json 里该席的 carrier.name
  3. lower      — agent_id 小写同名
  4. alias      — 迁移期别名表（逐步清空）

载体状态（由 kind 决定判定口径）
--------------------------------
  staff    + hermes_profile : 目录+非空 .env → ready；有目录无 .env → unservable；无目录 → missing
  runtime  + daemon         : 读 registry/daemons.json 的实测登记 →
                              running / stopped / unknown（登记表里没这一席 → daemon_unknown）
                              running 与 stopped 都是**实测结论**，不是按名字推断；
                              unknown 表示「存在登记但无任何可核实证据」，不要当在跑。
  observer + readonly_view  : 恒 by_design

daemons.json 的边界
-------------------
  它记的是「守护进程此刻在不在跑」，会随时间失效（checked_at 就是为此存在）。
  carrier_bindings.json 随它变动，指纹也会变 —— 这是预期行为：
  载体状态是快照，不是恒定属性。

用法
----
    python -X utf8 build_carrier_bindings.py            # dry-run，只打印
    python -X utf8 build_carrier_bindings.py --apply    # 写 registry/carrier_bindings.json
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import pathlib
import re
import sys
from datetime import datetime

AP = pathlib.Path(r"C:\项目\老田的AI助手\agent_platform")
HR = AP / "hr"
ORG = AP / "registry" / "org.json"
PSEATS = AP / "registry" / "profile_seats.json"
DAEMONS = AP / "registry" / "daemons.json"
OUT = AP / "registry" / "carrier_bindings.json"
PROFILES = pathlib.Path.home() / ".hermes" / "profiles"

# 迁移期别名表。目标是把它们清空 —— 每个席位在 resume.yaml 里写一行 `profile:` 即可。
ALIAS = {
    "A0": "tianfeng", "ZHAOYUN": "zhaoyun", "DATA1": "zhangsong", "LUSU1": "kanze",
    "HUANGZHONG": "huangzhong", "ANALYST1": "analyst1", "FACTOR1": "factor-executor",
    "D1": "d1", "ARCH1": "arch1", "PM1": "pm1", "QA1": "qa1", "DEV3": "dev3",
    "MKT1": "mkt1", "LEG1": "leg1", "A0A": "a0a", "INTEL0": "intel0", "R3": "r3",
    "GUANYU": "guanyu", "ACAD1": "acad1",
}


NON_LLM_CARRIER_TYPES = {"scheduled_task", "python_daemon"}


def _parse_resume(p: pathlib.Path) -> dict:
    out: dict[str, str] = {}
    if not p.is_file():
        return out
    txt = p.read_text(encoding="utf-8", errors="replace")
    for key in ("agent_id", "name", "kind", "cn_name", "role_profile",
                "grade", "reports_to", "profile",
                "carrier_type", "carrier_name"):
        m = re.search(rf"(?m)^{key}\s*:\s*(.+)$", txt)
        if m:
            out[key] = m.group(1).strip().strip('"').strip("'")
    return out


def _env_ok(d: pathlib.Path) -> bool:
    """profile 可服务的判据：目录存在 **且 .env 文件存在**。

    2026-11-17 14:20 修正：原来要求「.env 非空」过严。
    实测本机 24 个 profile 里有注释-only 的 .env（如 A0 tianfeng 是 3 行注释 0 赋值），
    这是正常态、不影响加载。真正卡住的是**文件完全缺失**（如 ANALYST1）。
    判据改为只看文件是否存在。
    """
    return (d / ".env").is_file()


def _profile_ready(d) -> tuple:
    """profile 能不能点亮：.env 文件存在 **且** config.yaml 存在 —— 返回 (ok, 原因)。

    2026-11-17 t30 补：上面那条 14:20 的修正把判据放宽成「只看 .env 在不在」，
    这对 ANALYST1（完全没有 .env）是够的，但对 **有 .env 模板却没有 config.yaml** 的
    profile 不够用 —— 模型/provider/base_url 都在 config.yaml 里，缺它照样点不亮。
    判例 stock-analyst：.env 168B（三行模板注释）、无 config.yaml、空库、0 session
    —— 目录在、壳在，但跑不起来。

    这是结构性判据（不是给某个席位开特例）：目前只有 stock-analyst 与 houfeng-preopen
    缺 config.yaml，后者已由 profile_seats 的 scheduled_task 声明接管。
    """
    if d is None or not d.is_dir():
        return False, "无 profile 目录"
    if not _env_ok(d):
        return False, ".env 缺失"
    if not (d / "config.yaml").is_file():
        return False, "无 config.yaml（模型/provider 未配置）"
    return True, "ok"


def _profile_dirs() -> set:
    if not PROFILES.is_dir():
        return set()
    return {d.name for d in PROFILES.iterdir() if d.is_dir()}


def load_daemons() -> dict:
    """读守护进程实测登记表 registry/daemons.json → {agent_id: entry}。

    缺失/坏文件时返回 {}，runtime 席位一律退回 daemon_unknown ——
    宁可知不知道，也不假装在跑（2026-11-17 P2 前的口径就是这么来的）。
    """
    if not DAEMONS.is_file():
        return {}
    try:
        doc = json.loads(DAEMONS.read_text(encoding="utf-8"))
    except (ValueError, OSError):
        return {}
    if doc.get("schema") != "daemons/v1":
        return {}
    out = {}
    for d in doc.get("daemons") or []:
        aid = str((d or {}).get("agent_id") or "").strip()
        if aid:
            out[aid] = d
    return out


def _runtime_carrier(sid: str, daemons: dict) -> tuple[dict, bool, str]:
    """runtime 席位的载体判定：读实测登记表，返回 (carrier, required, reason)。"""
    d = daemons.get(sid) or {}
    status = str(d.get("status") or "").strip().lower()
    if status in ("running", "stopped"):
        carrier = {
            "type": "daemon",
            "name": d.get("daemon_name"),
            "status": status,
            "daemon_checked_at": d.get("checked_at"),
            "daemon_evidence": d.get("evidence"),
        }
        return carrier, True, f"kind=runtime → 守护进程（实测 {status}）"
    if status == "unknown":
        # 登记过但无证据 → 仍按盲区口径记 daemon_unknown，不升格成 stopped
        carrier = {
            "type": "daemon",
            "name": d.get("daemon_name"),
            "status": "daemon_unknown",
            "daemon_checked_at": d.get("checked_at"),
            "daemon_evidence": d.get("evidence"),
        }
        return carrier, True, "kind=runtime → 守护进程（已登记但无法核实运行状态）"
    carrier = {"type": "daemon", "name": None, "status": "daemon_unknown"}
    return carrier, True, "kind=runtime → 守护进程（未登记）"


def build() -> dict:
    dirs = _profile_dirs()
    daemons = load_daemons()
    pseats = {}
    if PSEATS.exists():
        try:
            data = json.loads(PSEATS.read_text(encoding="utf-8"))
            for s in (data.get("seats") or []):
                if isinstance(s, dict) and s.get("agent_id"):
                    pseats[str(s["agent_id"])] = s
        except (ValueError, OSError):
            pass

    # org 只用来判断「是否在编制内」，不参与载体判定
    org_ids = set()
    try:
        org = json.loads(ORG.read_text(encoding="utf-8"))
        for d in org.get("departments") or []:
            for prof in d.get("agent_profiles") or []:
                aid = str(prof.get("agent_id") or "").strip()
                if aid:
                    org_ids.add(aid)
    except (ValueError, OSError):
        pass

    seats = []
    if not HR.is_dir():
        sys.exit(f"hr 目录不存在: {HR}")
    for hd in sorted(HR.iterdir()):
        if not hd.is_dir() or hd.name[0] in "_.":
            continue
        r = _parse_resume(hd / "resume.yaml")
        sid = r.get("agent_id") or hd.name
        kind = (r.get("kind") or "").strip()

        # ── 匹配载体名（四条规则）
        name, rule = None, "none"
        if r.get("profile") and r["profile"] in dirs:
            name, rule = r["profile"], "declared"
        elif str((pseats.get(sid) or {}).get("carrier", {}).get("name") or "") in dirs:
            name = pseats[sid]["carrier"]["name"]
            rule = "declared"
        elif sid.lower() in dirs:
            name, rule = sid.lower(), "lower"
        elif ALIAS.get(sid) in dirs:
            name, rule = ALIAS[sid], "alias"

        # ── 状态判定（口径由 kind 决定）
        # 2026-11-24 补：声明式非 LLM 载体优先。本文件 L105 的注释早就写了
        # 「由 profile_seats 的 scheduled_task 声明接管」，但代码没有这条分支——
        # 于是靠计划任务跑的席位（如 houfeng-preopen）被当 staff 判成 missing。
        ct = (r.get("carrier_type") or "").strip()
        if ct in NON_LLM_CARRIER_TYPES:
            carrier = {
                "type": ct,
                "name": (r.get("carrier_name") or "").strip() or None,
                "status": "declared",
                "declared": True,
                "declared_in": "hr/%s/resume.yaml" % sid,
            }
            required = True
            reason = "hr 声明 %s → 非 LLM 载体（不走 hermes profile 判据）" % ct
            name, rule = None, "declared_carrier"
        elif kind == "observer":
            carrier = {"type": "readonly_view", "name": None, "status": "by_design"}
            required, reason = False, "kind=observer → 只读观察位"
        elif kind == "runtime":
            # 守护进程状态由 registry/daemons.json 的实测登记给出；
            # 该文件缺失或没这一席时才落回 daemon_unknown。
            carrier, required, reason = _runtime_carrier(sid, daemons)
        else:  # staff
            if not name:
                carrier = {"type": "hermes_profile", "name": None, "status": "missing"}
            else:
                d = PROFILES / name
                ok, why = _profile_ready(d)
                carrier = {
                    "type": "hermes_profile",
                    "name": name,
                    "status": "ready" if ok else "unservable",
                    "status_reason": why,
                    "env_bytes": (d / ".env").stat().st_size if (d / ".env").is_file() else None,
                    "config_bytes": (d / "config.yaml").stat().st_size if (d / "config.yaml").is_file() else None,
                }
            required, reason = True, "kind=staff"

        seats.append({
            "agent_id": sid,
            "cn_name": r.get("cn_name") or "",
            "kind": kind or "(空)",
            "grade": r.get("grade") or "",
            "in_org": sid in org_ids,
            "carrier": carrier,
            "carrier_required": required,
            "required_reason": reason,
            "match_rule": rule,
        })

    counts = {}
    for s in seats:
        st = s["carrier"]["status"]
        counts[st] = counts.get(st, 0) + 1

    # ── 补：profile_seats.json 里的席位不占编制、不在 hr/ 下，但**有载体**
    # （ZHAOYUN 的 zhaoyun 目录）。不补的话它会被误判成 orphan。
    seen = {s["agent_id"] for s in seats}
    for sid, ps in pseats.items():
        if sid in seen:
            continue
        decl = ps.get("carrier") or {}
        decl_type = str(decl.get("type") or "").strip()
        decl_status = str(decl.get("status") or "").strip()

        # 2026-11-17 P3（t29）：profile_seats 允许声明「非 LLM 载体」。
        # 判例 HOUFENG_PREOPEN：SEAT_CARD.base 写的是「Hermes profile，但执行入口为纯 Python，
        # 不依赖 hermes CLI」，实际载体是 Windows 计划任务 preopen_check_0530（每日 05:30 rc=0）。
        # 这类席位**没有 .env 是设计而不是故障** —— 若照 hermes_profile 口径算 unservable，
        # 明天的看护会把它当成"坏了"。所以声明值优先。
        # 但「声明」不能白免检：必须带 evidence（实测依据），否则退回按 .env 计算并记账。
        if (decl_type in NON_LLM_CARRIER_TYPES
                and decl_status in ("running", "stopped", "by_design")
                and str(decl.get("evidence") or "").strip()):
            seats.append({
                "agent_id": sid,
                "cn_name": ps.get("cn_name") or "",
                "kind": "profile_seat",
                "grade": "",
                "in_org": sid in org_ids,
                # 声明式非 LLM 载体没有 profile 名（是计划任务名），但这个席位仍带一个
                # profile 目录。把 profile 显式写进产物，否则只读 carrier_bindings 的人
                # 无法看出该目录已被认领（会误以为它是影子）。
                "profile": ps.get("profile"),
                "carrier": {
                    "type": decl_type,
                    "name": decl.get("name"),
                    "status": decl_status,
                    "declared": True,
                    "how": decl.get("how"),
                    "checked_at": decl.get("checked_at"),
                    "evidence": decl.get("evidence"),
                },
                "carrier_required": True,
                "required_reason": f"profile_seats 声明的非 LLM 载体（{decl_type}）",
                "match_rule": "declared",
            })
            counts = {}
            for s in seats:
                counts[s["carrier"]["status"]] = counts.get(s["carrier"]["status"], 0) + 1
            continue

        name = str(decl.get("name") or sid.lower())
        if name not in dirs:
            name = next((d for d in (sid.lower(), ps.get("profile") or "") if d in dirs), None)
        d = PROFILES / name if name else None
        ok, why = _profile_ready(d)
        seats.append({
            "agent_id": sid,
            "cn_name": ps.get("cn_name") or "",
            "kind": "profile_seat",
            "grade": "",
            "in_org": sid in org_ids,
            "profile": ps.get("profile"),
            "carrier": {
                "type": "hermes_profile",
                "name": name,
                "status": "ready" if ok else ("unservable" if d else "missing"),
                "status_reason": why,
                "env_bytes": (d / ".env").stat().st_size if (d and (d / ".env").is_file()) else None,
                "config_bytes": (d / "config.yaml").stat().st_size if (d and (d / "config.yaml").is_file()) else None,
            },
            "carrier_required": True,
            "required_reason": "profile_seats 登记的非编制席位（不占 org 编制但需载体）",
            "match_rule": "declared",
        })
        counts = {}
        for s in seats:
            counts[s["carrier"]["status"]] = counts.get(s["carrier"]["status"], 0) + 1

    # ── 差异：profile 在跑但三表都没登记（影子载体）
    # 2026-11-17 P3（t29）：声明式非 LLM 载体（如 houfeng-preopen → 计划任务）自身没有
    # profile 名，但该席位仍带着一个 profile 目录 —— 用 profile_seats 的 `profile` 字段
    # 把它记为"已认领"，否则它会永远挂在 orphans 里当影子。
    used = {s["carrier"]["name"] for s in seats if s["carrier"].get("name")}
    used |= {str(ps.get("profile")) for ps in pseats.values() if ps.get("profile")}
    known_pseat = {str(k) for k in pseats}
    orphans = []
    for name in sorted(dirs - used):
        guess = name.upper()
        status = "shadow" if guess not in org_ids and guess not in known_pseat else "orphan"
        orphans.append({"profile": name, "guess_seat": guess, "status": status,
                        "note": ("org 与 profile_seats 均无登记" if status == "shadow"
                                 else "有登记但载体未被采用")})

    # 内容指纹（不含 generated_at，保证幂等可复算）
    payload = json.dumps(seats, ensure_ascii=False, separators=(",", ":"))
    fp = hashlib.sha256(payload.encode("utf-8")).hexdigest()[:12]

    return {
        "schema": "carrier_bindings/v1",
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "generator": "agent_platform/tools/build_carrier_bindings.py",
        "sources": ["hr/*/resume.yaml", "registry/org.json",
                    "registry/profile_seats.json", "registry/daemons.json",
                    "~/.hermes/profiles"],
        "counts": {"total": len(seats), **counts},
        "fingerprint": fp,
        "seats": seats,
        "orphans": orphans,
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true", help="写 registry/carrier_bindings.json")
    args = ap.parse_args(argv)

    doc = build()
    c = doc["counts"]
    print(f"席位 {c['total']}: "
          f"ready={c.get('ready',0)} unservable={c.get('unservable',0)} "
          f"missing={c.get('missing',0)} daemon_unknown={c.get('daemon_unknown',0)} "
          f"by_design={c.get('by_design',0)}")
    if c.get("running") or c.get("stopped"):
        print(f"runtime 细化: running={c.get('running',0)} stopped={c.get('stopped',0)} "
              f"（来自 registry/daemons.json 实测）")
    print(f"指纹 {doc['fingerprint']}")

    rt = [s for s in doc["seats"] if s["kind"] == "runtime"]
    if rt:
        dist = {}
        for s in rt:
            dist[s["carrier"]["status"]] = dist.get(s["carrier"]["status"], 0) + 1
        print(f"\nruntime {len(rt)} 席守护进程分布: {dist}")
        for s in rt:
            print(f"  {s['agent_id']:<12} {s['carrier']['status']:<15} "
                  f"{s['carrier'].get('name') or '—'}")

    by_rule = {}
    for s in doc["seats"]:
        by_rule[s["match_rule"]] = by_rule.get(s["match_rule"], 0) + 1
    print(f"匹配规则分布: {by_rule}")

    if doc["orphans"]:
        print(f"\n未登记载体 {len(doc['orphans'])} 个:")
        for o in doc["orphans"]:
            print(f"  {o['profile']:<20} → {o['guess_seat']:<12} [{o['status']}] {o['note']}")

    need = [s for s in doc["seats"]
            if s["carrier_required"] and s["carrier"]["status"] in ("missing", "unservable")]
    print(f"\n需要载体但未就绪: {len(need)}")
    for s in need:
        print(f"  {s['agent_id']:<10} {s['carrier']['status']:<12} "
              f"{s.get('cn_name',''):<10} {s['carrier'].get('name') or '—'}")

    if not args.apply:
        print(f"\n[DRY-RUN] 未写文件。加 --apply 写到 {OUT}")
        return 0

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(doc, ensure_ascii=False, indent=1) + "\n",
                   encoding="utf-8", newline="\n")
    print(f"\n已写 {OUT} ({OUT.stat().st_size:,} B)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
