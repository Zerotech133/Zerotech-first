# -*- coding: utf-8 -*-
"""田丰总监察（K-ORG-121 L4 · A0 巡察）

职责（老田拍板：田丰要监控所有人有没有执行）：
1. 全员点名：谁 48h 无心跳（该干活没干活的直接亮牌）
2. 工单体检：doing >72h 催办、review 滞留、孤儿单
3. 影子纪律：shadow 成员若有产码动作=违规
4. 产出判读：调 qwen3.5:9b 给一段一句话简报（可选 --llm；qwen2.5:7b 已于 10-24 清理）
5. 决策记忆（P1-5 W4，2026-10-31）：本轮巡察摘要 append 到
   agent_platform/data/memory/agent__A0__decision.jsonl（受控：A0_DECISION_MEMORY=off 可关；
   幂等：同一摘要不重复写；失败不影响巡察主流程；只写摘要，不写任务描述/催办文本）

用法：
  python tools/a0_patrol.py            # 纯规则巡察（含决策记忆 append）
  python tools/a0_patrol.py --llm      # 带 LLM 判读
  python tools/a0_patrol.py --no-memory  # 只巡察，不写决策记忆
挂载：计划任务 A0Patrol 每 30min（下一步注册）
"""
import hashlib
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
from legion_pulse import heartbeat, recent
import logging
# safe_path=true 时脚本目录不入 sys.path：把本树根加入 path（helper 同目录）
import sys as _sys
from pathlib import Path as _Path
for _p in _Path(__file__).resolve().parents:
    if (_p / "safe_urlopen.py").exists():
        _sys.path.insert(0, str(_p))
        break

try:
    from safe_urlopen import safe_urlopen
except ImportError:  # 作为包导入时
    try:
        from safe_urlopen import safe_urlopen
    except ImportError:  # 作为包/仓库根导入时
        from tools.safe_urlopen import safe_urlopen

ORG = ROOT / "agent_platform" / "registry" / "org.json"
HR = ROOT / "agent_platform" / "hr"

# ── A0 决策记忆（P1-5 W4，2026-10-31）──────────────────────────────
# 背景：A0 决策记忆自 2026-10-15 旧晨巡 automation 停摆后不再写入；
# A0Patrol（K-ORG-121）每 30min 只落 llm_tool_audit 心跳/催办，无决策记忆。
# 本段为最小修复：把本轮巡察摘要 append 到契约层已有的 A0 决策账（append-only）。
# 约束：受控（env 可关）、幂等（同摘要不重复）、失败不影响巡察、只写摘要不写敏感明细。
DECISION_MEMORY = (ROOT / "agent_platform" / "data" / "memory"
                   / "agent__A0__decision.jsonl")
DECISION_SCHEMA = "a0_patrol_decision/v1"
DECISION_KILL_ENV = "A0_DECISION_MEMORY"
_DECISION_KILL_VALUES = ("off", "0", "false", "no")

# ── 2026-11-21 P1：bridge inbox 滞留扫描（审批单 _code_change_request_patrol_bridge_DRAFT.md）──
# 背景：ACK 纪律（org.json 2026-11-21）要求工单 24h 时限、超时升级，但巡察
# 此前不扫 bridge_inbox，滞留件在 verdict 中不可见（实测 lg-5eeb43ac2530
# 滞留 2 天仍报「0单滞留」）。本段最小修复：只读扫描 + 计数进 verdict +
# heartbeat 升级（复用既有通道，不外发飞书、不自动消费、不代 ACK）。
BRIDGE_INBOX_DIR = ROOT / "agent_platform" / "bridge_inbox" / "inbox"
BRIDGE_STALE_H = 24  # ACK 纪律时限；硬编码为文档值，改值须另单


def scan_bridge_stale(inbox_dir=None, now=None) -> list:
    """只读扫描 bridge inbox 滞留件（submitted_at 距今 > BRIDGE_STALE_H 小时）。

    红线：只读（不动/不删/不改 state）；坏 JSON 逐件登记 malformed 计数，
    不中断巡察；返回 {"stale": [...全量...], "malformed_n": n}，
    stale 按 age_h 降序；计数必须真实（防刷屏截断只发生在 patrol() 明细）。
    """
    import datetime as _dt
    d = Path(inbox_dir) if inbox_dir else BRIDGE_INBOX_DIR
    ref = now or _dt.datetime.now().timestamp()
    out, malformed = [], 0
    try:
        files = sorted(d.glob("*.json"))
    except OSError:
        return []
    for p in files:
        try:
            rec = json.loads(p.read_text(encoding="utf-8"))
            ts = str(rec.get("submitted_at") or "")[:19]
            t = _dt.datetime.strptime(ts, "%Y-%m-%dT%H:%M:%S").timestamp()
        except (OSError, ValueError):
            malformed += 1
            continue
        age_h = (ref - t) / 3600
        if age_h > BRIDGE_STALE_H:
            pl = rec.get("payload") if isinstance(rec.get("payload"), dict) else {}
            out.append({"id": rec.get("id") or p.stem,
                        "target": str(pl.get("target") or "?")[:16],
                        "age_h": round(age_h, 0)})
    out.sort(key=lambda x: -x["age_h"])
    return {"stale": out, "malformed_n": malformed}


def decision_enabled(env=None) -> bool:
    """决策记忆写盘开关（默认开；A0_DECISION_MEMORY=off 立即跳过，便于回滚）。"""
    env = os.environ if env is None else env
    return str(env.get(DECISION_KILL_ENV) or "").strip().lower() not in _DECISION_KILL_VALUES


def decision_summary(report: dict, ts: str = "") -> dict:
    """把巡察报告收敛成一行摘要（只含计数/席码/判词，不含任务描述与催办文本）。"""
    summary = {
        "schema": DECISION_SCHEMA,
        "ts": ts or time.strftime("%Y-%m-%d %H:%M"),
        "event": "patrol",
        "agent": "A0",
        "source": "a0_patrol",
        "verdict": str(report.get("verdict") or "")[:120],
        "n_members": int(report.get("n_members") or 0),
        "n_active_48h": int(report.get("n_active_48h") or 0),
        "n_idle": int(report.get("n_idle") or 0),
        "idle": [str(x)[:16] for x in (report.get("idle_48h") or [])][:64],
        "overdue_n": len(report.get("overdue_doing") or []),
        "review_stuck_n": len(report.get("review_stuck") or []),
        "escalations_n": len(report.get("escalations") or []),
        "bridge_stale_n": int(report.get("bridge_stale_n") or 0),
        "bridge_malformed_n": int(report.get("bridge_malformed_n") or 0),
    }
    canonical = json.dumps(summary, ensure_ascii=False, sort_keys=True,
                           separators=(",", ":"))
    summary["digest"] = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]
    return summary


def _last_memory_digest(path: Path) -> str:
    """只读最后一行的 digest（空文件/坏行/IO 错误一律返回空，不阻塞写入）。"""
    try:
        if not path.exists() or path.stat().st_size == 0:
            return ""
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            last = f.readlines()[-1].strip()
        return str(json.loads(last).get("digest") or "")
    except (OSError, ValueError, IndexError):
        return ""


def record_decision(report: dict, memory_path=None, ts: str = "", env=None) -> dict:
    """把本轮巡察摘要 append 到 A0 决策记忆（append-only）。

    返回 dict：{"ok": bool, "written": bool, "reason"/"error"/"digest", "path"}。
    - A0_DECISION_MEMORY=off：ok=True/written=False/reason=disabled；
    - 同摘要（digest 相同）：ok=True/written=False/reason=duplicate；
    - 任何异常：ok=False（不抛出），巡察主流程继续。
    """
    path = Path(memory_path) if memory_path is not None else DECISION_MEMORY
    if not decision_enabled(env):
        return {"ok": True, "written": False, "reason": "disabled",
                "path": str(path)}
    try:
        summary = decision_summary(report, ts=ts)
        path.parent.mkdir(parents=True, exist_ok=True)
        if _last_memory_digest(path) == summary["digest"]:
            return {"ok": True, "written": False, "reason": "duplicate",
                    "path": str(path), "digest": summary["digest"]}
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(summary, ensure_ascii=False) + "\n")
        return {"ok": True, "written": True, "path": str(path),
                "digest": summary["digest"], "ts": summary["ts"]}
    except Exception as exc:  # noqa: BLE001 记忆写盘失败不得影响巡察
        return {"ok": False, "written": False, "path": str(path),
                "error": "%s: %s" % (type(exc).__name__, str(exc)[:160])}


def patrol() -> dict:
    org = json.loads(ORG.read_text(encoding="utf-8"))
    members = [org.get("chief", {}).get("agent_id", "A0")]
    for d in org.get("departments", []):
        members += d.get("agents", [])
    acts = {}
    for r in recent(60 * 48):
        acts.setdefault(r.get("caller", "?"), 0)
        acts[r["caller"]] = acts.get(r["caller"], 0) + 1

    idle_48h = [m for m in set(members) if m not in acts]
    # 运行体豁免：探针活≠心跳（他们由守护任务看护，这里不算失职）
    runtimes = {"JEV_GATE", "JEV_REVIEW", "JEV_QD", "LARK_CARDS", "COWBRIDGE", "HERMES_UI"}
    idle_real = [m for m in idle_48h if m not in runtimes]

    tasks = {}
    try:
        tasks = json.loads((ROOT / ".worktrees" / "tasks.json").read_text(encoding="utf-8"))
    except Exception as exc:
        logging.getLogger(__name__).warning("silent-except %s: %s", "tools/a0_patrol.py", exc)
    now = time.time()
    overdue, review_stuck = [], []
    for k, v in tasks.items():
        if not isinstance(v, dict):
            continue
        try:
            ch = time.mktime(time.strptime(str(v.get("created", ""))[:19], "%Y-%m-%dT%H:%M:%S"))
        except Exception:
            continue
        age_h = (now - ch) / 3600
        if v.get("status") == "doing" and age_h > 72:
            overdue.append({"tid": k, "age_h": round(age_h, 0), "desc": str(v.get("desc", ""))[:36]})
        if v.get("status") == "review" and age_h > 168:
            review_stuck.append({"tid": k, "age_h": round(age_h, 0)})

    # ── 2026-11-21 P1：bridge inbox 滞留（只读；不消费/不代 ACK/不外发）──
    _bs = scan_bridge_stale()
    bridge_stale = _bs["stale"][:50]              # 明细防刷屏（全量可查函数）
    bridge_stale_n = len(_bs["stale"])            # 计数取全量，不截断
    bridge_malformed_n = int(_bs["malformed_n"])
    _bs_oldest = _bs["stale"][0] if _bs["stale"] else None

    # ── v2 三级监督链（K-ORG-122）──
    # 层1：A0 督部长——各部长今日是否有履职心跳（daily_review/council 类动作）
    org_full = json.loads(ORG.read_text(encoding="utf-8"))
    dept_report = []
    for d in org_full.get("departments", []):
        lead = d.get("lead")
        if not lead:
            continue
        dept_members = [m for m in d.get("agents", []) if m not in runtimes]
        idle_in_dept = [m for m in dept_members if m in idle_real]
        overdue_in_dept = [o for o in overdue if any(m in str(o.get("desc", "")) for m in dept_members)]
        lead_active_today = bool([r for r in recent(60 * 24) if r.get("caller") == lead])
        grade = "优" if (not idle_in_dept and not overdue_in_dept) else ("良" if lead_active_today else "待督办")
        dept_report.append({"dept": d.get("name", d.get("dept")), "lead": lead,
                            "members": len(dept_members), "idle": idle_in_dept,
                            "overdue": len(overdue_in_dept),
                            "lead_active": lead_active_today, "grade": grade})
    # 层2：部长督成员——违规清单直接点名（写给部长看的催办单）
    escalations = []
    for dp in dept_report:
        if dp["idle"] or dp["overdue"]:
            escalations.append({"to_lead": dp["lead"], "dept": dp["dept"],
                                "idle_members": dp["idle"], "overdue_n": dp["overdue"],
                                "msg": f"请{dp['lead']}催办：{len(dp['idle'])}人无任务活动、{dp['overdue']}单超期"})

    report = {
        "ts": time.strftime("%Y-%m-%d %H:%M"),
        "n_members": len(set(members)), "n_active_48h": len(acts),
        "idle_48h": sorted(idle_real), "n_idle": len(idle_real),
        "overdue_doing": overdue, "review_stuck": review_stuck,
        "bridge_stale": bridge_stale,          # 滞留件明细（id/target/age_h）
        "bridge_stale_n": bridge_stale_n,      # 滞留计数
        "bridge_malformed_n": bridge_malformed_n,  # 坏件计数（只登记不解析）
        "dept_grades": dept_report,       # A0 督部长：部门评级
        "escalations": escalations,       # 部长督成员：催办清单
        "verdict": "全员在岗" if not (idle_real or overdue or review_stuck
                                     or bridge_stale_n) else
                   f"{len(idle_real)}人无心跳 | {len(overdue)}单超期 | "
                   f"{len(review_stuck)}单滞留 | "
                   f"{bridge_stale_n}信箱滞留 | {len(escalations)}部门待督办",
    }
    heartbeat("A0", "patrol", f"巡察完成: {report['verdict']}",
              {"idle": len(idle_real), "overdue": len(overdue), "escalations": len(escalations)})
    for es in escalations:
        heartbeat(es["to_lead"], "escalated", es["msg"][:80], {"from": "A0"})
    if bridge_stale_n and _bs_oldest is not None:
        heartbeat("A0", "bridge_stale",
                  f"信箱滞留{bridge_stale_n}件超{BRIDGE_STALE_H}h"
                  f"（最老 {int(_bs_oldest['age_h'])}h）",
                  {"n": bridge_stale_n,
                   "oldest_id": str(_bs_oldest.get("id"))[:20]})
        # 说明：heartbeat 走 llm_tool_audit 落盘（既有通道）。飞书推送属
        # digest 超时分支，由既有机制决定，本变更不新增外发路径。
    # 2026-10-30 P99：ACAD1 研究账本一致性（只读；失败不阻塞巡察）
    try:
        import academy_ledger_check as _alc
        _led = _alc.run()
        report["academy_ledger"] = {
            "ok": _led["ok"],
            "errors": len(_led["errors"]),
            "warnings": len(_led["warnings"]),
            "queued_stale": _led["stats"]["queued_stale"],
            "by_stage": _led["stats"]["by_stage"],
        }
    except Exception as _e:  # noqa: BLE001
        report["academy_ledger"] = {"ok": False, "error": type(_e).__name__}

    return report


def llm_brief(report: dict) -> str:
    try:
        import urllib.request
        p = f"""你是田丰（参谋长），对军团巡察报告做一句话判读（风险优先，30字内）：
在册{report['n_members']}人/48h活跃{report['n_active_48h']}/无心跳{report['n_idle']}人/超期工单{len(report['overdue_doing'])}张。
判读："""
        body = json.dumps({"model": "qwen3.5:9b", "prompt": p, "stream": False,
                           "options": {"num_predict": 60}}).encode()
        req = urllib.request.Request("http://127.0.0.1:11434/api/generate", data=body,
                                     headers={"Content-Type": "application/json"})
        with safe_urlopen(req, timeout=120) as r:
            return json.loads(r.read())["response"].strip()[:80]
    except Exception as e:
        return f"(LLM 判读不可用: {type(e).__name__})"


if __name__ == "__main__":
    rep = patrol()
    print(json.dumps(rep, ensure_ascii=False, indent=2))
    if "--no-memory" not in sys.argv:
        mem = record_decision(rep)
        if mem.get("written"):
            print("A0 决策记忆: +1 行 digest=%s" % mem.get("digest"))
        elif not mem.get("ok"):
            print("A0 决策记忆写入失败(不阻塞巡察): %s" % mem.get("error"),
                  file=sys.stderr)
    if "--llm" in sys.argv:
        print("田丰判读:", llm_brief(rep))
