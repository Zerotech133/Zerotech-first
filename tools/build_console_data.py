# -*- coding: utf-8 -*-
"""build_console_data.py — 主公控制台只读数据导出器（2026-11-24）。

一句话：把散在 6 个地方的运转事实，投影成一份 data.json，供 portal/static/console 前端消费。
**不造第二本账**：只读现有账本，不写回、不改源、不派单。

七类资产是「投影」，不是新分类体系：
  决策   ← work/p1/decisions/decisions.jsonl 的 decided 事件
  行动   ← .worktrees/tasks.json 里 status in (doing, review)
  风险   ← tasks 里 aborted + 质询卡里 overdue
  问题   ← work/zhuge_challenge/cards.jsonl 的 ref_questions
  机制   ← legion_agents/<seat>/workspace/skills/*/SKILL.md 与判例
  信号   ← /api/zhuge/brief 的 suggestions（规则归集）
  洞察   ← work/p1/memory/memory.jsonl（决策/教训/偏好）

用法：
  python -X utf8 tools/build_console_data.py
  python -X utf8 tools/build_console_data.py --out portal/static/console/data.json
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import re
import sys
import time
import urllib.request
from datetime import datetime, timedelta, timezone

BEIJING = timezone(timedelta(hours=8))
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MAX_PER_TYPE = 300


def now():
    return datetime.now(BEIJING)


def iso(dt):
    return dt.astimezone(BEIJING).isoformat(timespec="seconds")


def read_jsonl(path, limit=None):
    if not os.path.isfile(path):
        return []
    out = []
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return out[-limit:] if limit else out


def days_since(ts):
    if not ts:
        return None
    try:
        dt = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
    except ValueError:
        try:
            dt = datetime.strptime(str(ts)[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=BEIJING)
        except ValueError:
            return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=BEIJING)
    return round((now() - dt).total_seconds() / 86400.0, 1)


# ---------------------------------------------------------------- tasks
def load_tasks():
    p = os.path.join(REPO, ".worktrees", "tasks.json")
    if not os.path.isfile(p):
        return {}
    try:
        data = json.load(open(p, encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


ACTIVE_STATUS = ("doing", "review", "in_progress", "blocked")

# 与 tools/zhuge_challenge.py 同口径（历史卡没有 sla 字段，这里现算）
SLA_BY_SEVERITY = {"critical": 1, "high": 2, "medium": 3, "low": 5, "info": 7}
ESCALATE_TO = "A0"


def card_sla(card):
    sev = str(card.get("severity") or "medium").lower()
    days = SLA_BY_SEVERITY.get(sev, 3)
    created = None
    try:
        created = datetime.fromisoformat(str(card.get("created_at") or "").replace("Z", "+00:00"))
    except ValueError:
        pass
    if created and created.tzinfo is None:
        created = created.replace(tzinfo=BEIJING)
    owner = ((card.get("sla") or {}).get("owner")) or card.get("owner") or "UNOWNED"
    overdue, overdue_days = False, None
    if created:
        due = created + timedelta(days=days)
        overdue_days = round((now() - due).total_seconds() / 86400.0, 1)
        overdue = card.get("status") != "closed" and overdue_days > 0
    return {
        "owner": owner,
        "escalate_to": ESCALATE_TO if owner == "UNOWNED" else owner,
        "sla_days": days,
        "overdue": overdue,
        "overdue_days": overdue_days if overdue else None,
    }



def build_actions(tasks):
    rows = []
    for tid, v in tasks.items():
        if not isinstance(v, dict):
            continue
        if v.get("status") not in ACTIVE_STATUS:
            continue
        rows.append({
            "asset_id": tid,
            "type": "action",
            "source": "devtask:" + str(v.get("branch") or "-"),
            "topic": (v.get("desc") or tid)[:80],
            "detail": (v.get("note") or "")[:120],
            "owner": v.get("owner") or "UNOWNED",
            "status": v.get("status"),
            "created_at": v.get("created"),
            "age_days": days_since(v.get("created")),
        })
    rows.sort(key=lambda r: -(r.get("age_days") or 0))
    return rows


def build_risks(tasks, cards):
    tmap = {tid: (v.get("owner") or "") for tid, v in (tasks or {}).items() if isinstance(v, dict)}
    rows = []
    for tid, v in tasks.items():
        if isinstance(v, dict) and v.get("status") == "aborted":
            rows.append({
                "asset_id": tid, "type": "risk",
                "source": "devtask:aborted",
                "topic": (v.get("desc") or tid)[:80],
                "detail": (v.get("abort_reason") or "")[:120],
                "owner": v.get("owner") or "UNOWNED",
                "status": "aborted",
                "created_at": v.get("created"),
                "age_days": days_since(v.get("created")),
            })
    for c in cards:
        sla = card_sla(c)
        if sla.get("overdue"):
            rows.append({
                "asset_id": c.get("card_id"), "type": "risk",
                "source": "质询卡:" + str(c.get("date")),
                "topic": "质询卡超期未答（+%.1f 天）" % (sla.get("overdue_days") or 0),
                "detail": "责任人 %s → 升级 %s" % (sla.get("owner"), sla.get("escalate_to")),
                "owner": (tmap.get(str(((c.get("ref_questions") or [{}])[0]).get("target_task") or "").strip())
                          or sla.get("owner") or "UNOWNED"),
                "status": "overdue",
                "created_at": c.get("created_at"),
                "age_days": sla.get("age_days"),
            })
    rows.sort(key=lambda r: -(r.get("age_days") or 0))
    return rows


def build_problems(cards, tasks=None):
    """问题资产：同 target_task + dimension 只留最新一条，附 repeat（被质询轮次）。

    质询卡每天会重复问同一任务，若逐条展开，议题聚合会被同质噪音淹没
    （实测某任务被问 48 次、内容几乎相同）。这里做归并，保留最新表述。
    """
    tmap = {}
    for tid, v in (tasks or {}).items():
        if isinstance(v, dict):
            tmap[tid] = v.get("owner") or ""
    bucket = {}
    for c in cards:
        for q in (c.get("ref_questions") or []):
            key = (str(q.get("target_task") or "").strip(), str(q.get("dimension") or "model"))
            item = {
                "asset_id": "%s-%s" % (c.get("card_id"), q.get("q_id")),
                "type": "problem",
                "source": "质询卡 %s · %s" % (c.get("card_id"), c.get("date")),
                "topic": key[1],
                "detail": str(q.get("question") or "")[:200],
                "owner": (tmap.get(key[0]) or (c.get("sla") or {}).get("owner") or "UNOWNED"),
                "status": c.get("status"),
                "created_at": c.get("created_at"),
                "age_days": days_since(c.get("created_at")),
                "target_task": key[0],
                "repeat": 1,
            }
            cur = bucket.get(key)
            if cur is None:
                bucket[key] = item
            else:
                cur["repeat"] += 1
                if str(item.get("created_at") or "") > str(cur.get("created_at") or ""):
                    item["repeat"] = cur["repeat"]
                    bucket[key] = item
    rows = list(bucket.values())
    rows.sort(key=lambda r: (-(r.get("repeat") or 1), -(r.get("age_days") or 0)))
    return rows


def build_decisions():
    p = os.path.join(REPO, "work", "p1", "decisions", "decisions.jsonl")
    rows = []
    for ev in read_jsonl(p):
        if ev.get("event") != "decided":
            continue
        rec = ev.get("record") if isinstance(ev.get("record"), dict) else {}
        rows.append({
            "asset_id": ev.get("id"),
            "type": "decision",
            "source": "决策账本",
            "topic": str(rec.get("title") or ev.get("id"))[:80],
            "detail": str(rec.get("outcome") or rec.get("question") or "")[:160],
            "owner": str(rec.get("by") or ev.get("by") or "-"),
            "status": ev.get("status") or "decided",
            "created_at": ev.get("at"),
            "age_days": days_since(ev.get("at")),
        })
    rows.sort(key=lambda r: str(r.get("created_at") or ""), reverse=True)
    return rows


def build_mechanisms():
    rows = []
    for sk in glob.glob(os.path.join(REPO, "legion_agents", "*", "workspace", "skills", "*", "SKILL.md")):
        seat = sk.split(os.sep)[-4]
        name = os.path.basename(os.path.dirname(sk))
        try:
            head = open(sk, encoding="utf-8", errors="replace").read(600)
        except OSError:
            head = ""
        desc = ""
        for line in head.splitlines():
            if line.startswith("description:"):
                desc = line.split(":", 1)[1].strip().strip('"')[:140]
                break
        rows.append({
            "asset_id": "%s/%s" % (seat, name), "type": "mechanism",
            "source": "技能卡 " + seat, "topic": name, "detail": desc,
            "owner": seat, "status": "active",
            "created_at": None, "age_days": days_since(
                datetime.fromtimestamp(os.path.getmtime(sk), BEIJING).isoformat()),
        })
    rows.sort(key=lambda r: r["asset_id"])
    return rows


def build_insights():
    p = os.path.join(REPO, "work", "p1", "memory", "memory.jsonl")
    rows = []
    for m in read_jsonl(p):
        rows.append({
            "asset_id": "mem-%s" % str(m.get("ts"))[-6:],
            "type": "insight", "source": "记忆账本",
            "topic": m.get("kind") or "-",
            "detail": str(m.get("text") or "")[:160],
            "owner": "zhuge", "status": "stored",
            "created_at": m.get("ts"), "age_days": None,
        })
    return rows


# ---------------------------------------------------------------- 运转面
# 期望周期必须由人/配置声明，不能从 mtime 反推 —— 这是本舱的核心元数据。
# by_design=True 表示「本来就不按日写」（如 memory 只在结案时写），不算红。
SURFACE_SPEC = [
    # (路径, 期望周期 h, 说明, by_design)
    # 2026-11-24 首次校准：4 个告警里 2 个是路径指错、1 个是口径错、1 个是真问题。
    ("work/zhuge_challenge/cards.jsonl",    24,  "质询卡每日生成",   False),
    ("work/p1/decisions/decisions.jsonl",   24,  "决策账本同步",     False),
    ("work/p1/redteam/daily.jsonl",         24,  "红队日报",         False),
    ("portal/data/zhuge_adoption.jsonl",    24,  "采纳信号归集",     False),
    ("portal/work/push_flow.jsonl",         24,  "通知投递账本",     False),
    ("work/seat_brief_zhuge",               24,  "晨报双锚快照",     False),
    (".worktrees/tasks.json",               24,  "任务账本",         False),
    ("work/p1/rag/index.json",             168,  "RAG 索引重建",     True),
    ("work/p1/memory/memory.jsonl",        168,  "长期记忆写入",     True),
    ("work/p1/rag/grounding_usage.jsonl",  336,  "RAG 使用观测",     True),
]

KEY_TASKS = ("ZhugeChallengeDaily", "ZhugeAdoptionHarvest", "ZhugeBrief-0850",
             "ZhugeBrief-1750", "ZhugeBriefPush-0855", "ZhugeBriefPush-1755")


def _ps_tasks_live():
    """查关键计划任务的 LastRunTime / LastTaskResult。失败返回 (None, err)。"""
    import subprocess
    names = ",".join("'%s'" % n for n in KEY_TASKS)
    cmd = (
        "$ErrorActionPreference='SilentlyContinue';"
        "Get-ScheduledTask | Where-Object { $_.TaskName -in @(%s) } | ForEach-Object {"
        " $i=$_|Get-ScheduledTaskInfo;"
        " [pscustomobject]@{name=$_.TaskName;state=[string]$_.State;"
        "last=$i.LastRunTime.ToString('o');result=$i.LastTaskResult} } | ConvertTo-Json -Compress"
    ) % names
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-Command", cmd],
                           capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=25, stdin=subprocess.DEVNULL)
        if r.returncode != 0 or not (r.stdout or "").strip():
            return None, (r.stderr or "empty")[:160]
        data = json.loads(r.stdout)
        return (data if isinstance(data, list) else [data]), None
    except Exception as exc:  # noqa: BLE001
        return None, "%s: %s" % (type(exc).__name__, str(exc)[:160])


# 计划任务查询是这台机器上最慢的一步（实测 PowerShell 冷启动 + 计划任务枚举 ≈ 5s）。
# 服务端每次 live_payload 都会 importlib.reload 本模块，所以模块级缓存无效 ——
# 用 TEMP 文件缓存（跨 reload 有效，TTL 默认 60s），把 /api/data 从 6s 压到 <1s。
PS_CACHE = os.path.join(os.environ.get("TEMP") or r"C:\Temp", "zhuge_console_ps_cache.json")
PS_CACHE_TTL = 60.0


def _ps_tasks(ttl=None):
    """带文件缓存的计划任务查询。返回 (rows, err)。"""
    ttl = PS_CACHE_TTL if ttl is None else ttl
    try:
        if os.path.isfile(PS_CACHE) and (time.time() - os.path.getmtime(PS_CACHE)) < ttl:
            with open(PS_CACHE, encoding="utf-8") as fh:
                d = json.load(fh)
            return d.get("rows"), d.get("error")
    except (OSError, ValueError):
        pass
    rows, err = _ps_tasks_live()
    try:
        with open(PS_CACHE, "w", encoding="utf-8") as fh:
            json.dump({"rows": rows, "error": err, "at": now().isoformat()},
                      fh, ensure_ascii=False)
    except OSError:
        pass
    return rows, err


def _fs_time(rel):
    """文件或目录的最近写入时间。"""
    p = os.path.join(REPO, rel.replace("/", os.sep))
    if not os.path.exists(p):
        return None, False
    if os.path.isdir(p):
        newest = 0.0
        for root, _dirs, files in os.walk(p):
            for f in files:
                try:
                    newest = max(newest, os.path.getmtime(os.path.join(root, f)))
                except OSError:
                    pass
        return (newest or None), True
    return os.path.getmtime(p), True


def build_runtime_surface():
    """运转面：每个资产「该多久动一次 / 上次动是什么时候 / 超了几倍」。"""
    rows = []
    nowt = now().timestamp()
    for rel, hours, label, by_design in SURFACE_SPEC:
        mt, exists = _fs_time(rel)
        # A（2026-11-24）：采纳账本只认「生产写入」，verify: 测试流量不算。
        # 起因：我用 sid=verify:closed-loop-test 打通链路后，这一项从红直接变绿，
        # 会让人误以为采纳面自己活起来了。
        verify_note = ""
        only_verify = False
        if exists and rel.endswith("zhuge_adoption.jsonl"):
            try:
                p = os.path.join(REPO, rel.replace("/", os.sep))
                rows_ad = [json.loads(l) for l in open(p, encoding="utf-8") if l.strip()]
                prod = [r for r in rows_ad
                        if not str(r.get("suggestion_id") or "").startswith("verify:")]
                skipped = len(rows_ad) - len(prod)
                verify_note = " · 已排除 %d 条 verify 流量" % skipped
                if prod:
                    last_at = max(str(r.get("at") or "") for r in prod)
                    dt = datetime.fromisoformat(last_at.replace("Z", "+00:00"))
                    if dt.tzinfo is None:
                        dt = dt.replace(tzinfo=BEIJING)
                    mt = dt.timestamp()
                elif skipped:
                    only_verify = True
            except (OSError, ValueError, json.JSONDecodeError):
                pass
        if mt is None:
            rows.append({"asset_id": rel, "label": label, "kind": "ledger",
                         "expected_h": hours, "elapsed_h": None, "ratio": None,
                         "state": "black", "evidence": "文件不存在", "by_design": by_design})
            continue
        elapsed = round((nowt - mt) / 3600.0, 1)
        ratio = round(elapsed / hours, 2) if hours else None
        if ratio is None:
            state = "green"
        elif ratio <= 1:
            state = "green"
        elif ratio <= 2:
            state = "amber"
        else:
            state = "red"
        if by_design and state == "red":
            state = "amber"  # 本来就低频，不判红
        if only_verify:
            # 账本里只有测试流量 = 生产侧零写入，按停摆处理
            state = "red"
            elapsed, ratio = None, None
            rows.append({"asset_id": rel, "label": label, "kind": "ledger",
                         "expected_h": hours, "elapsed_h": None, "ratio": None,
                         "state": state, "by_design": by_design,
                         "evidence": "仅测试流量，无生产写入" + verify_note})
            continue
        rows.append({"asset_id": rel, "label": label, "kind": "ledger",
                     "expected_h": hours, "elapsed_h": elapsed, "ratio": ratio,
                     "state": state, "by_design": by_design,
                     "evidence": "mtime=%s%s" % (
                         datetime.fromtimestamp(mt, BEIJING).strftime("%m-%d %H:%M"),
                         verify_note)})

    tasks, err = _ps_tasks()
    if tasks:
        for t in tasks:
            name = t.get("name")
            last = t.get("last") or ""
            rc = t.get("result")
            hours = 24.0
            mt = None
            try:
                mt = datetime.fromisoformat(last.replace("Z", "+00:00")).timestamp()
            except (ValueError, AttributeError):
                pass
            if mt and mt > 0:
                elapsed = round((nowt - mt) / 3600.0, 1)
                ratio = round(elapsed / hours, 2)
                state = "green" if ratio <= 1 else ("amber" if ratio <= 2 else "red")
                # 时间在周期内但退出码非 0 = 跑了但失败，不能判绿
                if state == "green" and rc not in (0, None):
                    state = "amber"
            else:
                elapsed, ratio, state = None, None, "black"
            rows.append({"asset_id": "task:" + str(name), "label": "计划任务 " + str(name),
                         "kind": "task", "expected_h": hours, "elapsed_h": elapsed,
                         "ratio": ratio, "state": state, "by_design": False,
                         "rc": rc, "evidence": "last=%s rc=%s state=%s" % (last[:16], rc, t.get("state"))})
    order = {"red": 0, "black": 1, "amber": 2, "green": 3}
    rows.sort(key=lambda r: (order.get(r["state"], 9), -(r.get("ratio") or 0)))
    tally = {}
    for r in rows:
        tally[r["state"]] = tally.get(r["state"], 0) + 1
    return {"rows": rows, "tally": tally, "ps_error": err}


def _load_capture():
    """读最近一次催办草稿摘要（只读；未生成则返回 None）。"""
    p = os.path.join(REPO, "work", "console", "drafts", "latest.json")
    if not os.path.isfile(p):
        return None
    try:
        d = json.load(open(p, encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    owners = []
    for o, ts in (d.get("groups") or {}).items():
        mx = max((t.get("max_overdue") or 0) for t in ts) if ts else 0
        owners.append({"owner": o, "tasks": len(ts),
                       "rounds": sum((t.get("rounds") or 0) for t in ts),
                       "max_overdue": round(mx, 1)})
    owners.sort(key=lambda r: -r["max_overdue"])
    # C：by_owner 分发文本清单（文件名 → 责任人 / 大小）
    by_owner = []
    bdir = os.path.join(REPO, "work", "console", "drafts", "by_owner")
    if os.path.isdir(bdir):
        for fn in sorted(os.listdir(bdir)):
            if not fn.endswith(".md") or fn.startswith("_"):
                continue
            fp = os.path.join(bdir, fn)
            by_owner.append({"owner": fn[:-3], "file": fn,
                             "kb": round(os.path.getsize(fp) / 1024.0, 1)})
    # B：上一版发送记录（sent_log 追加式，重生成 latest.json 不会冲掉它）
    last_sent = None
    slog = os.path.join(REPO, "work", "console", "drafts", "sent_log.jsonl")
    if os.path.isfile(slog):
        try:
            for line in open(slog, encoding="utf-8"):
                line = line.strip()
                if line:
                    last_sent = json.loads(line)
        except (OSError, json.JSONDecodeError):
            pass
    return {"status": d.get("status"), "sent": d.get("sent"),
            "generated_at": d.get("generated_at"), "owners": len(owners),
            "tasks": d.get("tasks"), "rows": d.get("total_rows"),
            "md": d.get("md"), "top": owners[:8],
            "by_owner": by_owner, "last_sent": last_sent}


def build_brief():
    try:
        op = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with op.open("http://127.0.0.1:8091/api/zhuge/brief", timeout=8) as r:
            j = json.loads(r.read().decode("utf-8"))
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": "%s: %s" % (type(exc).__name__, str(exc)[:120]),
                "suggestions": [], "gaps": []}
    sug = []
    for s in (j.get("suggestions") or []):
        sug.append({
            "asset_id": s.get("id"), "type": "signal",
            "source": "建议引擎 · %s" % (s.get("domain") or "-"),
            "topic": "P%s" % s.get("priority"),
            "detail": str(s.get("reason") or "")[:180],
            "owner": "SYSTEM:brief", "status": "suggested",
            "created_at": s.get("as_of"), "age_days": days_since(s.get("as_of")),
            "link": s.get("link") or "",
        })
    return {"ok": True, "business_day": j.get("business_day"),
            "engine": j.get("engine"), "model_invoked": j.get("model_invoked"),
            "suggestions": sug, "gaps": j.get("gaps") or []}


_SEAT_MAP = None


def load_seat_map():
    """agent_id → {cn, grade, post, dept}。读 org.json（只读，进程内缓存）。"""
    global _SEAT_MAP
    if _SEAT_MAP is not None:
        return _SEAT_MAP
    out = {}
    p = os.path.join(REPO, "agent_platform", "registry", "org.json")
    try:
        d = json.load(open(p, encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        _SEAT_MAP = out
        return out
    for dep in d.get("departments") or []:
        dept = str(dep.get("cn_name") or dep.get("name") or "")
        for pr in (dep.get("agent_profiles") or []):
            aid = str(pr.get("agent_id") or "").strip()
            if not aid:
                continue
            out[aid] = {
                "cn": str(pr.get("cn_name") or pr.get("name") or ""),
                "grade": str(pr.get("grade") or ""),
                "post": str(pr.get("actual_position") or pr.get("office_title") or ""),
                "dept": dept,
            }
    # 指挥部成员补一句职务（org.json 的 command_hq 单独一块）
    _SEAT_MAP = out
    return out


# 不在编制但确实在干活的 owner：如实标注，不硬塞进某个席位
UNSTAFFED = {
    # 三种状态分开声明，别用布尔推断：
    #   staffed=True            → 在编（指挥部成员虽不在 departments 表，但确在编制）
    #   staffed=False           → 编制外（有明确主体，org.json 查无此席）
    #   staffed=False+unclaimed → 未认领（任务单根本没填 owner）
    "DSH-Lead": {"cn": "（编制外）执行主力", "dept": "— 不在 org.json",
                 "post": "会话级负责人", "grade": "", "staffed": False, "unclaimed": False},
    "ZHAOYUN": {"cn": "赵云", "dept": "指挥部·风控部", "post": "指挥部成员",
                "grade": "E2", "staffed": True, "unclaimed": False},
    "HUANGZHONG": {"cn": "黄忠", "dept": "直属参谋长线", "post": "验收官·指挥部成员",
                   "grade": "E3", "staffed": True, "unclaimed": False},
    "unknown-agent": {"cn": "（未认领）", "dept": "— 无归属",
                      "post": "历史任务未填 owner", "grade": "", "staffed": False, "unclaimed": True},
    "UNOWNED": {"cn": "（未认领）", "dept": "— 无归属",
                "post": "任务单缺 owner", "grade": "", "staffed": False, "unclaimed": True},
    "Codex·主控": {"cn": "Codex·主控", "dept": "— 外部工具", "post": "旧 Codex 线遗留",
                   "grade": "", "staffed": False, "unclaimed": False},
    "Codex-RAG后端": {"cn": "Codex-RAG后端", "dept": "— 外部工具", "post": "旧 Codex 线遗留",
                      "grade": "", "staffed": False, "unclaimed": False},
    "CodexWeb": {"cn": "Codex-Web", "dept": "— 外部工具", "post": "旧 Codex 线遗留",
                 "grade": "", "staffed": False, "unclaimed": False},
    "Codex": {"cn": "Codex", "dept": "— 外部工具", "post": "旧 Codex 线遗留",
              "grade": "", "staffed": False, "unclaimed": False},
    "T2": {"cn": "贾诩", "dept": "量化交易部", "post": "", "grade": "E2", "staffed": True, "unclaimed": False},
    "N1": {"cn": "许劭", "dept": "量化交易部", "post": "", "grade": "E2", "staffed": True, "unclaimed": False},
    "F1": {"cn": "荀彧", "dept": "量化交易部", "post": "", "grade": "E2", "staffed": True, "unclaimed": False},
    "T1": {"cn": "庞统", "dept": "量化交易部", "post": "", "grade": "E2", "staffed": True, "unclaimed": False},
    "ARCH1": {"cn": "曹操", "dept": "研发部", "post": "", "grade": "E3", "staffed": True, "unclaimed": False},
    "BACK1": {"cn": "王粲", "dept": "研究院", "post": "量化回测研究员", "grade": "E2",
              "staffed": True, "unclaimed": False},
}


def owner_kind(owner: str) -> str:
    """owner 的四类存在形式——不是一个布尔能表达的。

    seat      在编席位（org.json 有 agent_profiles 条目）
    session   会话执行身份（如 DSH-Lead：不是人事席位，是账本署名）
    unfilled  历史未填 owner（如 unknown-agent：派单时漏填，已停止新增）
    unclaimed 任务单确实缺 owner（UNOWNED）
    """
    m = load_seat_map()
    if owner in m and m[owner]["cn"]:
        return "seat"
    up = (owner or "").upper()
    if any(k.upper() == up for k in m):
        return "seat"
    if owner in ("DSH-Lead", "Codex·主控", "Codex", "CodexWeb", "Codex-RAG后端"):
        return "session"
    if owner == "UNOWNED":
        return "unclaimed"
    return "unfilled" if owner in ("unknown-agent",) else "unfilled"


def seat_info(owner: str) -> dict:
    """owner → 展示用信息（中文名/部门/职务/职级）。查不到不编造。"""
    m = load_seat_map()
    if owner in m and m[owner]["cn"]:
        return {"cn": m[owner]["cn"], "dept": m[owner]["dept"],
                "post": m[owner]["post"], "grade": m[owner]["grade"],
                "staffed": True, "owner_kind": "seat"}
    if owner in UNSTAFFED:
        d = dict(UNSTAFFED[owner])
        d["owner_kind"] = owner_kind(owner)
        return d
    # 大小写不敏感再试一次（账本里有 zhaoyun / DSH-Lead 混写）
    up = owner.upper()
    for k, v in m.items():
        if k.upper() == up and v["cn"]:
            return {"cn": v["cn"], "dept": v["dept"], "post": v["post"],
                    "grade": v["grade"], "staffed": True}
    return {"cn": "（未登记）" + owner, "dept": "— 查无此席",
            "post": "", "grade": "", "staffed": False,
            "owner_kind": owner_kind(owner)}


def _projects_of(owner: str, tasks: dict, limit: int = 3) -> list:
    """该 owner 在办/评审中的任务标题（按 created 倒序取前 N）。"""
    rows = []
    for tid, v in tasks.items():
        if not isinstance(v, dict):
            continue
        if (v.get("owner") or "") != owner:
            continue
        if v.get("status") not in ("doing", "review", "in_progress", "blocked"):
            continue
        rows.append((str(v.get("created") or ""), tid, (v.get("desc") or tid)))
    rows.sort(reverse=True)
    out = []
    for _c, tid, desc in rows[:limit]:
        out.append({"task_id": tid, "title": desc[:70], "status": "doing"})
    if out:
        return out
    # 没有在办任务：给「最近完成」，避免整行显示 —（对已完成型席位更诚实）
    done = []
    for tid, v in tasks.items():
        if not isinstance(v, dict):
            continue
        if (v.get("owner") or "") != owner or v.get("status") != "done":
            continue
        done.append((str(v.get("created") or ""), tid, (v.get("desc") or tid)))
    done.sort(reverse=True)
    for _c, tid, desc in done[:limit]:
        out.append({"task_id": tid, "title": desc[:70], "status": "done"})
    return out


def build_seats(tasks, brief):
    seats = {}
    for tid, v in tasks.items():
        if not isinstance(v, dict):
            continue
        o = v.get("owner") or "UNOWNED"
        d = seats.setdefault(o, {"owner": o, "total": 0, "doing": 0, "done": 0, "aborted": 0})
        d["total"] += 1
        st = v.get("status")
        if st in ACTIVE_STATUS:
            d["doing"] += 1
        elif st == "done":
            d["done"] += 1
        elif st == "aborted":
            d["aborted"] += 1
    rows = sorted(seats.values(), key=lambda r: -r["total"])
    # 采纳率/建议数按 owner 维度补
    for r in rows:
        r["signals"] = sum(1 for s in brief.get("suggestions") or []
                           if r["owner"] and r["owner"] in str(s.get("owner")))
        info = seat_info(r["owner"])
        r.update({"cn": info["cn"], "dept": info["dept"],
                  "post": info["post"], "grade": info["grade"],
                  "staffed": info["staffed"],
                  "unclaimed": info.get("unclaimed", False),
                  "owner_kind": info.get("owner_kind", "seat")})
        r["projects"] = _projects_of(r["owner"], tasks)
    return rows[:40]


# ---- 全编制投影（2026-11-25 老田：整个组织架构的智能体都要落地在平台里）----
# 判据四问：有简历（在册）／有 hermes profile 且 .env 非空（能跑）／
#           有 legion workspace 与能力卡（有身份与能力）／接过任务（真干过活）。
# 结果缓存到 TEMP（同 _ps_tasks 的理由：服务端每请求 reload 本模块，模块级缓存无效）。
SEAT_CACHE = os.path.join(os.environ.get("TEMP") or r"C:\Temp", "zhuge_console_seats_cache.json")
SEAT_CACHE_TTL = 300.0


def _home():
    return os.path.expanduser("~")


def _profile_dir(name):
    return os.path.join(_home(), ".hermes", "profiles", name) if name else ""


def _resolve_profile(aid, declared):
    base = os.path.join(_home(), ".hermes", "profiles")
    for cand in (declared, aid.lower(), aid):
        if cand and os.path.isdir(os.path.join(base, cand)):
            return cand
    return ""


def resume_meta(aid):
    """读 hr/<ID>/resume.yaml 的载体声明。

    真源在此：org.json 的 profile 字段全空，而 resume.yaml 里 24 席写了 profile，
    少数席位（如 HOUFENG_PREOPEN）用 carrier_type=carrier_name 声明了脚本型载体。
    2026-11-25 修正：原先只按 agent_id.lower() 找目录，A0（profile=tianfeng）、
    DATA1（profile=zhangsong）这类别名一律被判「无载体」——把活人冤枉成僵尸。
    """
    out = {"profile": "", "carrier_type": "", "carrier_name": ""}
    p = os.path.join(REPO, "agent_platform", "hr", aid, "resume.yaml")
    try:
        with open(p, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                for k in list(out):
                    if line.startswith(k + ":"):
                        out[k] = line.split(":", 1)[1].strip().strip("'\"")
    except OSError:
        pass
    return out


def carrier_kind(env_ok, script_hits, has_profile_dir):
    """载体类型判定（纯函数，便于单测）。

    优先级：profile（.env 非空，gateway 拉得起）> script（有专属计划任务）
    > profile_empty（目录在但 .env 空）> none。
    """
    if env_ok:
        return "profile"
    if script_hits:
        return "script"
    if has_profile_dir:
        return "profile_empty"
    return "none"


def declared_profile(aid):
    """兼容旧调用：只取 profile 名。"""
    return resume_meta(aid)["profile"]


# ---- 脚本型载体：计划任务名以席位 id / profile 名开头 ----
TASK_NAME_CACHE = os.path.join(os.environ.get("TEMP") or r"C:\Temp", "zhuge_console_tasknames.json")
TASK_NAME_TTL = 300.0


def _all_task_names(ttl=None):
    """取全部计划任务名（只取名字，不取 action，比 _ps_tasks 便宜）。缓存到 TEMP。"""
    ttl = TASK_NAME_TTL if ttl is None else ttl
    try:
        if os.path.isfile(TASK_NAME_CACHE) and (time.time() - os.path.getmtime(TASK_NAME_CACHE)) < ttl:
            with open(TASK_NAME_CACHE, encoding="utf-8") as fh:
                return json.load(fh)
    except (OSError, ValueError):
        pass
    names = []
    try:
        import subprocess
        r = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "Get-ScheduledTask | Select-Object -ExpandProperty TaskName"],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=60, stdin=subprocess.DEVNULL)
        if r.returncode == 0:
            names = [x.strip() for x in (r.stdout or "").splitlines() if x.strip()]
    except Exception:  # noqa: BLE001 查不到就当没有，不阻断
        names = []
    try:
        with open(TASK_NAME_CACHE, "w", encoding="utf-8") as fh:
            json.dump(names, fh, ensure_ascii=False)
    except OSError:
        pass
    return names


def _env_ready(profile):
    p = _profile_dir(profile)
    f = os.path.join(p, ".env") if p else ""
    try:
        return bool(f) and os.path.isfile(f) and os.path.getsize(f) > 0
    except OSError:
        return False


def _cap_total(aid):
    """能力卡条数。查 legion_agents 下所有可能目录：小写 id / 原 id / 大写 / profile 名。

    2026-11-25 修正：原先只查 <aid.lower()> 与 <aid>，AI1 的卡在 legion_agents/zhuge、
    ZHAOYUN 的卡在 legion_agents/zhaoyun（小写即命中），别名不一致就会漏。
    """
    names = []
    if aid == "AI1":
        names.append("zhuge")          # 诸葛亮的 curated 卡在 zhuge 目录，优先
    names += [aid.lower(), aid, aid.upper()]
    prof = declared_profile(aid)
    if prof:
        names.append(prof)
    seen = set()
    for n in names:
        if not n or n in seen:
            continue
        seen.add(n)
        cand = os.path.join(REPO, "legion_agents", n, "workspace", "skills", "CAPABILITIES.json")
        if os.path.isfile(cand):
            try:
                return json.load(open(cand, encoding="utf-8")).get("total")
            except (OSError, ValueError):
                return -1
    return None


def _build_all_seats_live(tasks):
    org_p = os.path.join(REPO, "agent_platform", "registry", "org.json")
    try:
        org = json.load(open(org_p, encoding="utf-8"))
    except (OSError, ValueError):
        return {"tally": {}, "by_department": [], "rows": []}
    agg = {}
    for tid, v in (tasks or {}).items():
        if not isinstance(v, dict):
            continue
        o = str(v.get("owner") or "").strip()
        if not o:
            continue
        d = agg.setdefault(o, {"total": 0, "doing": 0, "done": 0})
        d["total"] += 1
        st = v.get("status")
        if st in ACTIVE_STATUS:
            d["doing"] += 1
        elif st == "done":
            d["done"] += 1
    task_names = [n.lower() for n in _all_task_names()]
    rows = []
    for dep in (org.get("departments") or []):
        dept = str(dep.get("cn_name") or dep.get("name") or dep.get("dept_id") or "")
        for pr in (dep.get("agent_profiles") or []):
            aid = str(pr.get("agent_id") or "").strip()
            if not aid:
                continue
            declared = declared_profile(aid)
            meta = resume_meta(aid)
            prof = _resolve_profile(aid, declared)
            env_ok = _env_ready(prof)
            # 脚本型载体：任务名以 agent_id / profile 名 / carrier_name 开头或包含
            # （A0Patrol / ZhugeConsoleServe / preopen_check_0530 …）
            keys = [k.lower() for k in (aid, prof, declared, meta.get("carrier_name")) if k]
            script_hits = 0
            for n in task_names:
                if any(n.startswith(k) or (len(k) >= 6 and k in n) for k in keys):
                    script_hits += 1
            cap = _cap_total(aid)
            a = agg.get(aid, {"total": 0, "doing": 0, "done": 0})
            carrier = carrier_kind(env_ok, script_hits, bool(prof))
            # 2026-11-25 修口径：原来「有载体 + 零在办」一律判 idle，
            # 把「活干完了等着派新单」的席（赵云累计 532、关羽 124）也当空转，冤枉人。
            if carrier not in ("profile", "script"):
                landing = "no_carrier"
            elif a["doing"] > 0:
                landing = "running"
            elif a["total"] > 0:
                landing = "finished"      # 干过活、当前没有在办
            else:
                landing = "idle"
            rows.append({
                "agent_id": aid,
                "cn": str(pr.get("cn_name") or pr.get("name") or ""),
                "dept": dept,
                "grade": str(pr.get("grade") or ""),
                "post": str(pr.get("actual_position") or pr.get("office_title") or ""),
                "reports_to": str(pr.get("reports_to") or ""),
                "profile": prof,
                "declared_profile": declared,
                "has_env": env_ok,
                "carrier": carrier,
                "script_tasks": script_hits,
                "has_legion": os.path.isdir(os.path.join(REPO, "legion_agents", aid.lower())),
                "cap_total": cap,
                "tasks": a["total"], "doing": a["doing"], "done": a["done"],
                "landing": landing,
            })
    rows.sort(key=lambda r: (r["dept"], -r["tasks"], r["agent_id"]))
    by_dep = {}
    for r in rows:
        d = by_dep.setdefault(r["dept"], {"dept": r["dept"], "total": 0, "running": 0,
                                          "idle": 0, "finished": 0, "no_carrier": 0, "tasks": 0})
        d["total"] += 1
        d[r["landing"]] += 1
        d["tasks"] += r["tasks"]
    return {
        "total": len(rows),
        "tally": {
            "runnable": sum(1 for r in rows if r["carrier"] in ("profile", "script")),
            "by_carrier": {
                "profile": sum(1 for r in rows if r["carrier"] == "profile"),
                "script": sum(1 for r in rows if r["carrier"] == "script"),
                "profile_empty": sum(1 for r in rows if r["carrier"] == "profile_empty"),
                "none": sum(1 for r in rows if r["carrier"] == "none"),
            },
            "running": sum(1 for r in rows if r["landing"] == "running"),
            "idle": sum(1 for r in rows if r["landing"] == "idle"),
            "finished": sum(1 for r in rows if r["landing"] == "finished"),
            "no_carrier": sum(1 for r in rows if r["landing"] == "no_carrier"),
            "has_legion": sum(1 for r in rows if r["has_legion"]),
            "with_cap": sum(1 for r in rows if r["cap_total"] is not None),
            "with_tasks": sum(1 for r in rows if r["tasks"]),
            "script_tasks_total": sum(r["script_tasks"] for r in rows),
            "departments": len(by_dep),
        },
        "by_department": sorted(by_dep.values(), key=lambda d: -d["total"]),
        "rows": rows,
    }


def build_all_seats(tasks, ttl=None):
    """全编制投影（带 TEMP 文件缓存）。"""
    ttl = SEAT_CACHE_TTL if ttl is None else ttl
    try:
        if os.path.isfile(SEAT_CACHE) and (time.time() - os.path.getmtime(SEAT_CACHE)) < ttl:
            with open(SEAT_CACHE, encoding="utf-8") as fh:
                return json.load(fh)
    except (OSError, ValueError):
        pass
    data = _build_all_seats_live(tasks)
    try:
        with open(SEAT_CACHE, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False)
    except OSError:
        pass
    return data


def load_cards_folded():
    """按事件流折叠后的卡片列表（口径 = zhuge_challenge.load_ledger，唯一真源）。

    为什么必须折叠（2026-11-25 t19 修）：
    原实现只捞 `created` 事件、直接用卡内嵌的 status —— 而 created 时 status 恒为
    "open"，后续的 answered / closed 事件从不被应用。于是主公台恒显示
    open=total（实测 35/35），而账本是 33 open + 2 answered（ZQ-20261027-01 /
    ZQ-20261028-01 已于 11-24 21:12 答复）——「质询卡未闭环」KPI 多报 2 张。

    折叠逻辑一律复用 zhuge_challenge._apply_event（改真源即自动跟上）；只有在
    import 失败时才走本文件的 _fold_cards_local 兜底，那时**两处要一起改**。
    """
    path = os.path.join(REPO, "work", "zhuge_challenge", "cards.jsonl")
    raw = read_jsonl(path)
    try:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import zhuge_challenge as _Z  # noqa: PLC0415
        folded, _events = _Z.load_ledger(path)
        return list(folded.values())
    except Exception:  # noqa: BLE001 —— 导出器不能因为 import 失败就整页无数据
        return _fold_cards_local(raw)


def _fold_cards_local(raw_events):
    """兜底折叠：**口径必须与 zhuge_challenge.load_ledger/_apply_event 一致**，
    改一处要改两处。当前只覆盖会造成统计错位的三种事件（created/answered/closed），
    rejected 按真源语义「只留痕、不改状态」，这里同样忽略。"""
    cards = {}
    for ev in raw_events:
        if not isinstance(ev, dict):
            continue
        kind, cid = ev.get("event"), ev.get("card_id")
        if not cid:
            continue
        if kind == "created" and isinstance(ev.get("card"), dict):
            card = dict(ev["card"])
            card["status"] = "open"
            cards[cid] = card
        elif kind == "answered" and cid in cards:
            cards[cid].update({
                "status": "answered",
                "responded_by": ev.get("by"),
                "responded_note": ev.get("note"),
                "answered_at": ev.get("at"),
            })
        elif kind == "closed" and cid in cards:
            cards[cid].update({"status": "closed",
                               "outcome": ev.get("outcome"),
                               "closed_at": ev.get("at")})
    return list(cards.values())


def _cards_block(cards):
    """质询卡统计块（2026-11-25 t19：按折叠后的 status 数，不再恒等于 total）。

    返回 open/answered/closed 三个具名计数 + by_status 全量分布：
    账本里出现第 4 种状态（例如将来的 rejected 若升格为状态）时，by_status 会
    如实带出来，不会像原来那样被静默算进 open。
    """
    by_status = {}
    for c in cards:
        s = str(c.get("status") or "unknown")
        by_status[s] = by_status.get(s, 0) + 1
    return {
        "total": len(cards),
        "open": by_status.get("open", 0),
        "answered": by_status.get("answered", 0),
        "closed": by_status.get("closed", 0),
        "by_status": dict(sorted(by_status.items(), key=lambda kv: -kv[1])),
        "overdue": sum(1 for c in cards if card_sla(c)["overdue"]),
        # 2026-11-25：每张卡附 sla（SLA 天数/超期天数/升级对象），前端才能就地显示
        # 「超期 +N 天 / 责任人」并判断该给哪些按钮 —— 否则只能让人去别处搜卡号。
        "items": [dict(c, sla=card_sla(c), reply_quality=reply_quality(c)) for c in cards],
    }


# ---- 晨报推送尝试账（S1-3，2026-11-25）----
PUSH_LOG_DEFAULT = r"C:\Temp\zhuge_brief_push.log"


def build_push_health():
    """读推送尝试日志 → 最近一次成败 + 今日计数 + 失败原文。

    为什么单独做：S0-1 已让 zhuge_brief_push 每次尝试落一行日志，但失败仍然只能
    去 C:\\Temp 里翻。这里把它投影成一份可看的状态，让「晨报发没发出去、为什么
    没发出去」在台面上有答案 —— 这正是 2026-11-25 08:55 dead_letter 当时缺的东西。
    """
    path = os.environ.get("ZHUGE_PUSH_LOG") or PUSH_LOG_DEFAULT
    out = {"path": path, "exists": False, "state": "black",
           "attempts_today": 0, "fails_today": 0, "last": None,
           "evidence": "日志不存在（尚未尝试推送）"}
    try:
        if not os.path.isfile(path):
            return out
        rows = []
        with open(path, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    rows.append(json.loads(line))
                except ValueError:
                    continue
        if not rows:
            out.update(exists=True, evidence="日志存在但无有效行")
            return out
        today = now().strftime("%Y-%m-%d")
        today_rows = [r for r in rows if str(r.get("ts", ""))[:10] == today]
        last = rows[-1]
        out.update(
            exists=True,
            attempts_today=len(today_rows),
            fails_today=sum(1 for r in today_rows if not r.get("ok")),
            last={"ts": last.get("ts"), "ok": bool(last.get("ok")),
                  "attempt": last.get("attempt"),
                  "detail": str(last.get("detail") or "")[:200]},
        )
        if last.get("ok"):
            out.update(state="green",
                       evidence="最近一次尝试成功（%s）" % last.get("ts"))
        elif today_rows and out["fails_today"] == len(today_rows):
            out.update(state="red",
                       evidence="今日 %d 次尝试全部失败：%s"
                       % (len(today_rows), out["last"]["detail"]))
        else:
            out.update(state="amber",
                       evidence="最近一次失败：%s" % out["last"]["detail"])
        return out
    except OSError as exc:
        out.update(state="black", evidence="日志读取失败：%s" % exc)
        return out


def build_signal_dedup(signals):
    """建议去重计数（2026-11-25）。

    台面报「29 条建议」，但其中 HuangzhongEvidenceRefresh 失败六天报六条、
    锚 stale 三个市场各报一条——按「同一件事」归并后只有约 14 件。
    两个数都给，不让条数冒充事情数。
    """
    groups = {}
    for s in (signals or []):
        det = str(s.get("detail") or "")
        m = re.search(r"锚\s*(\w+)\s*状态", det)
        if m:
            key = "anchor:" + m.group(1)
        else:
            ids = re.findall(r"(T-\d{8}-\d{3}|K-[A-Za-z0-9\-]{4,}|ZQ-\d{8}-\d{2,})", det)
            key = ("task:" + ids[0]) if ids else ("title:" + det[:36])
        groups.setdefault(key, []).append(s)
    return {
        "raw": len(signals or []),
        "merged": len(groups),
        "dup_groups": sorted([{"key": k[:70], "n": len(v)} for k, v in groups.items() if len(v) > 1],
                             key=lambda x: -x["n"])[:8],
    }


REPLY_TEMPLATES = re.compile(r"按计划|按原计划|方案\s*\d|待办|照办|已安排|处理中")


def reply_quality(card):
    """答复质量：乱码 / 过短 / 模板套话 / 有实质内容 / 未答复。

    2026-11-25 实测：9 条 answered 里有 1 条乱码、1 条编码验证文本、2 条「按计划实施」，
    占 44% —— 这类答复在账上算「已响应」，但没有信息量，必须单独标出来。
    """
    note = str(card.get("response_note") or "")
    if not note.strip():
        return "none"
    q = note.count("?") + note.count("？")
    if q > max(3, len(note) * 0.2):
        return "garbled"
    if len(note) < 8:
        return "thin"
    if REPLY_TEMPLATES.search(note) and len(note) < 40:
        return "template"
    return "good"


def build_dispatch():
    """派单队列投影（2026-11-25）：proposed→approved→dispatched→accepted→done/rejected。

    直接复用 tools/dispatch_task.py 的折叠与 trace（同一套状态机，不另写一份）。
    函数内 import：dispatch_task 也 import 本模块，模块级互相 import 会成环。
    """
    tools_dir = os.path.dirname(os.path.abspath(__file__))
    if tools_dir not in sys.path:
        sys.path.insert(0, tools_dir)
    try:
        import importlib
        D = importlib.import_module("dispatch_task")
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": "%s: %s" % (type(exc).__name__, str(exc)[:120]),
                "total": 0, "rows": [], "tally": {}, "overdue": []}
    state = D.fold()
    rows = []
    for tid in state:
        t = D.trace(state, tid)
        if t:
            rows.append(t)
    order = {s: i for i, s in enumerate(D.STATUS_ORDER)}
    rows.sort(key=lambda r: (order.get(r.get("status"), 9), r["tid"]))
    # 卡点汇总（2026-11-25）：不只报「待批 N 张」，要报「卡在谁那里、卡了多久」
    bneck = {}
    for r in rows:
        if r.get("status") != "proposed":
            continue
        who = r.get("approver") or "未定审批人"
        step = (r.get("steps") or [{}])[-1]
        b = bneck.setdefault(who, {"approver": who, "count": 0, "oldest_h": 0.0, "tids": []})
        b["count"] += 1
        b["oldest_h"] = max(b["oldest_h"], float(step.get("dwell_h") or 0))
        b["tids"].append(r.get("tid"))
    return {
        "ok": True,
        "bottleneck": sorted(bneck.values(), key=lambda x: (-x["count"], -x["oldest_h"])),
        "total": len(rows),
        "rows": rows[:120],
        "tally": {s: sum(1 for r in rows if r.get("status") == s) for s in D.STATUS_ORDER},
        "overdue": D.overdue_list(state),
        "sla_hours": D.SLA_HOURS,
    }


def build_org_tree(seats_rows):
    """汇报树（2026-11-25）：A0 为根，部门主官挂 A0，席位挂主官。

    数据全部来自 seats_all 的 reports_to，不另造层级。
    reports_to 指向不在册/空/自指的席，单独归「未挂靠」，不硬塞进某个部门。
    """
    rows = seats_rows or []
    by_id = {str(r.get("agent_id")): r for r in rows if r.get("agent_id")}
    kids, roots, dangling = {}, [], []
    for aid, r in by_id.items():
        rt = str(r.get("reports_to") or "").strip()
        if rt and rt in by_id and rt != aid:
            kids.setdefault(rt, []).append(aid)
        elif rt and rt not in by_id and rt not in ("老田", "人类"):
            dangling.append(aid)          # 汇报对象查无此席
        else:
            roots.append(aid)

    def node(aid, depth=0):
        r = by_id.get(aid, {})
        return {
            "agent_id": aid,
            "cn": r.get("cn") or "",
            "dept": r.get("dept") or "",
            "grade": r.get("grade") or "",
            "post": r.get("post") or "",
            "reports_to": r.get("reports_to") or "",
            "landing": r.get("landing") or "",
            "carrier": r.get("carrier") or "",
            "tasks": r.get("tasks") or 0,
            "doing": r.get("doing") or 0,
            "cap_total": r.get("cap_total"),
            "depth": depth,
            "children": [node(c, depth + 1) for c in sorted(kids.get(aid, []))],
        }

    # 根排序：A0 最前，其余按在办任务数
    roots.sort(key=lambda a: (0 if a == "A0" else 1, -(by_id.get(a) or {}).get("doing") or 0))
    return {
        "total": len(by_id),
        "roots": [node(a) for a in roots],
        "dangling": [{"agent_id": a, "reports_to": (by_id.get(a) or {}).get("reports_to")}
                     for a in dangling],
        "max_depth": max([_depth_of(by_id, a) for a in by_id], default=0),
    }


def _depth_of(by_id, aid, limit=8):
    d, cur = 0, aid
    while d < limit:
        rt = str((by_id.get(cur) or {}).get("reports_to") or "").strip()
        if not rt or rt not in by_id or rt == cur:
            break
        cur, d = rt, d + 1
    return d


def build_payload():
    """组装控制台数据（纯读，无写）。server 与 CLI 共用。"""
    tasks = load_tasks()
    cards = load_cards_folded()
    brief = build_brief()

    assets = {
        "decision": build_decisions(),
        "action": build_actions(tasks),
        "risk": build_risks(tasks, cards),
        "problem": build_problems(cards, tasks),
        "mechanism": build_mechanisms(),
        "signal": brief.get("suggestions") or [],
        "insight": build_insights(),
    }
    for k in assets:
        for r in assets[k]:
            a = r.get("age_days")
            r["fresh"] = (a is None) or (a <= 30)
        assets[k] = assets[k][:MAX_PER_TYPE]

    return {
        "schema": "console_data/v1",
        "generated_at": iso(now()),
        "counts": {k: len(v) for k, v in assets.items()},
        "assets": assets,
        "tasks": {
            "total": len(tasks),
            "by_status": _tally(tasks, "status"),
            "owners": build_seats(tasks, brief),
        },
        "seats_all": build_all_seats(tasks),
        "org_tree": build_org_tree((build_all_seats(tasks) or {}).get("rows") or []),
        "cards": _cards_block(cards),
        "brief": {k: brief.get(k) for k in ("ok", "business_day", "engine", "model_invoked", "gaps", "error")},
        "surface": build_runtime_surface(),
        "capture": _load_capture(),
        "push_health": build_push_health(),
        "signal_dedup": build_signal_dedup(assets.get("signal") or []),
        "dispatch": build_dispatch(),
    }


def write_snapshot(payload, out_dir=None):
    """把 payload 落成 data.json + data.js —— CLI 与 8099 服务共用这一处。

    2026-11-25 S0-2 补：服务端原先自己 `json.dumps` 写单行，CLI 用 `indent=1`，
    两套格式导致每次自动刷新都产生万行级无意义 diff（实测 9,684 deletions）。
    统一到这里，格式只有一份。
    """
    out_dir = out_dir or os.path.join(REPO, "portal", "static", "console")
    os.makedirs(out_dir, exist_ok=True)
    out = os.path.join(out_dir, "data.json")
    tmp = out + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=1)
    os.replace(tmp, out)
    js = os.path.join(out_dir, "data.js")
    tmps = js + ".tmp"
    with open(tmps, "w", encoding="utf-8") as fh:
        fh.write("window.__CONSOLE_DATA__ = ")
        json.dump(payload, fh, ensure_ascii=False, indent=1)
        fh.write(";\n")
    os.replace(tmps, js)
    return out


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=os.path.join(REPO, "portal", "static", "console", "data.json"))
    args = ap.parse_args(argv)

    payload = build_payload()
    out = write_snapshot(payload, os.path.dirname(args.out))
    print("written:", out, "+", os.path.join(os.path.dirname(out), "data.js"))
    print("counts:", payload["counts"])
    print("tasks:", payload["tasks"]["total"], payload["tasks"]["by_status"])
    print("cards:", {k: payload["cards"][k] for k in
                     ("total", "open", "answered", "closed", "overdue")},
          "by_status:", payload["cards"]["by_status"],
          "brief_ok:", payload["brief"]["ok"])
    return 0


def _tally(tasks, field):
    out = {}
    for v in tasks.values():
        if isinstance(v, dict):
            out[str(v.get(field))] = out.get(str(v.get(field)), 0) + 1
    return dict(sorted(out.items(), key=lambda kv: -kv[1]))


if __name__ == "__main__":
    raise SystemExit(main())
