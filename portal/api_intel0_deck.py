# -*- coding: utf-8 -*-
"""马超工作台 v3 实时数据源 /api/intel0/deck（2026-11-21 A0 令「接实时」）。

只读聚合，任何单项真源失败降级为空，不影响整包返回。
真源：news.db / bridge_inbox / org.json / deliverables/attributions /
台账 memory / docs/intel_shared_notes / agent_platform/data/{schedules,seat_batch_cards}。
"""
from __future__ import annotations

import json
import re
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

# 注意：api_common.ROOT 指向 portal 层，本模块真源全在仓库根——必须由文件位置推导。
P = Path(__file__).resolve().parent.parent
MEM = Path("C:/Users/t/WorkBuddy/2026-11-05-02-38-30/.workbuddy/memory")
NOTES = P / "docs/intel_shared_notes"
BRIDGE = P / "agent_platform/bridge_inbox/inbox"
SEATS = ["INTEL0", "OSINT1", "ANALYST1", "VID1", "KGMAP1", "MADAI1",
         "ARCH1", "DATA1", "QA1", "ACAD1", "D1", "R3", "A0A"]


def _jload(path, default=None):
    try:
        return json.loads(Path(path).read_bytes())
    except Exception:
        return default


def _read(path):
    try:
        return Path(path).read_text(encoding="utf-8", errors="replace")
    except Exception:
        return ""


def _bridge_items():
    out = []
    for f in BRIDGE.glob("*.json"):
        o = _jload(f)
        if not isinstance(o, dict):
            continue
        pl = o.get("payload") if isinstance(o.get("payload"), dict) else {}
        ts = str(o.get("submitted_at") or "")
        out.append({
            "id": str(o.get("id") or f.stem),
            "kind": str(o.get("kind") or ""),
            "source": str(o.get("source") or ""),
            "target": str(pl.get("target") or ""),
            "actor": str(pl.get("actor") or ""),
            "state": str(o.get("state") or ""),
            "subject": str(pl.get("subject") or pl.get("title") or pl.get("question") or "")[:90],
            "ts": ts,
            "mtime": f.stat().st_mtime,
        })
    return out


def _news_stats(today):
    r = {"total": 0, "today": 0, "judged": 0, "last_judged": ""}
    try:
        con = sqlite3.connect("file:%s?mode=ro" % (P / "news_collector/news.db").as_posix(), uri=True)
        r["total"] = con.execute("select count(*) from news").fetchone()[0]
        r["today"] = con.execute(
            "select count(*) from news where date(created_at)=?", (today,)).fetchone()[0]
        r["judged"] = con.execute(
            "select count(*) from news where date(created_at)=? and jev is not null and jev!=''",
            (today,)).fetchone()[0]
        row = con.execute(
            "select max(judged_at) from news where date(created_at)=?", (today,)).fetchone()
        r["last_judged"] = str(row[0] or "")[:16]
        con.close()
    except Exception:
        pass
    return r


def _attributions():
    out = []
    try:
        files = sorted((P / "deliverables/attributions").glob("*.json"),
                       key=lambda f: f.stat().st_mtime, reverse=True)[:6]
    except Exception:
        files = []
    for f in files:
        o = _jload(f) or {}
        concl = str(o.get("conclusion") or "")
        if isinstance(concl, dict):
            concl = "；".join(str(v)[:60] for v in list(concl.values())[:2])
        out.append({
            "code": str(o.get("code") or f.name.split("_")[0]),
            "file": f.name,
            "as_of": str(o.get("as_of") or "")[:16],
            "summary": concl[:90],
            "pending": len(o.get("pending_steps") or []),
        })
    return out


def _ledger(limit=6):
    rows = []
    today = datetime.now().date()
    for delta in (0, 1, 2):
        d = today - timedelta(days=delta)
        body = _read(MEM / (d.isoformat() + ".md"))
        rows += [(int(n), t.strip(), d.isoformat())
                 for n, t in re.findall(r"^## 第\s*(\d+)\s*段｜(.+)$", body, re.M)]
    rows.sort(key=lambda x: -x[0])
    return [{"sec": "§%d" % n, "title": t, "date": d} for n, t, d in rows[:limit]]


def _seat_names():
    names = {}
    org = _jload(P / "agent_platform/registry/org.json") or {}
    for d in org.get("departments") or []:
        for p in d.get("agent_profiles") or []:
            if p.get("agent_id") and p.get("name"):
                names[p["agent_id"]] = p["name"]
        if d.get("lead") and d.get("cn_title"):
            names.setdefault(d["lead"], d["cn_title"])
    return names


def _seats(items, names):
    now = datetime.now()
    recent = []
    for it in items:
        ts = it["ts"]
        try:
            when = datetime.fromisoformat(ts.replace("Z", "+00:00").replace("T", " ")[:19])
            if (now - when).total_seconds() <= 86400:
                recent.append(it)
        except Exception:
            if now.timestamp() - it["mtime"] <= 86400:
                recent.append(it)
    out = []
    for sid in SEATS:
        # source 是系统事件源（a0-broadcast/hq-daily…），席位身份看 payload.actor。
        sent = sum(1 for i in recent if i["actor"] == sid)
        pending = sum(1 for i in items if i["target"] == sid and i["state"] == "inbox")
        if pending >= 10:
            state, level = "过载", "up"
        elif sent >= 1:
            state, level = "活跃", "ok"
        elif pending >= 3:
            state, level = "半动", "warn"
        else:
            state, level = "休眠", ""
        out.append({"id": sid, "name": names.get(sid, sid), "sent": sent,
                    "pending": pending, "state": state, "level": level})
    return out, sum(1 for s in out if s["state"] in ("活跃", "半动", "过载"))


def _notes_matrix():
    base = ["Palantir 核心技术", "OSINT 证据仓库", "公司调查方法论", "DeepSeek Harness"]
    seats = {"INTEL0": "马超·体系", "OSINT1": "马良·采集", "ANALYST1": "马谡·分析"}
    hit = {}
    for f in NOTES.glob("*.md") if NOTES.exists() else []:
        if "__" in f.name:
            mat, seat = f.stem.split("__", 1)
            hit.setdefault(mat, set()).add(seat)
    rows = []
    for i, mat in enumerate(base, 1):
        row = {"material": mat + ("（+二读）" if i in (1, 2) else ""), "snp": "SNP 7.%d" % (6 if i == 1 else 8 if i == 2 else 9 if i == 3 else 10)}
        for sid in seats:
            row[sid] = "ok" if sid in hit.get(mat, set()) or (sid == "INTEL0" and i <= 4) else None
        rows.append(row)
    return {"seats": seats, "rows": rows}


def _schedules():
    data = _jload(P / "agent_platform/data/schedules.json") or []
    out = []
    for s in data if isinstance(data, list) else []:
        if not s.get("enabled", True):
            continue
        m = re.search(r"daily\s+(\d{2}:\d{2})", str(s.get("cron") or ""))
        out.append({"time": m.group(1) if m else (str(s.get("cron") or "")[:14]),
                    "desc": str(s.get("desc") or "")[:52],
                    "agent": str(s.get("agent") or "")})
    out.sort(key=lambda x: x["time"])
    return out[:6]


_CACHE = {"ts": 0.0, "data": None}


def build_deck():
    """20s TTL：60s 轮询不重复扫 295 个 bridge 文件；首包/过期才真算。"""
    import time
    now_s = time.time()
    if _CACHE["data"] is not None and now_s - _CACHE["ts"] < 20:
        return _CACHE["data"]
    data = _build_uncached()
    _CACHE.update(ts=now_s, data=data)
    return data


def _build_uncached():
    now = datetime.now()
    today = now.date().isoformat()
    items = _bridge_items()
    news = _news_stats(today)
    attributions = _attributions()
    ledger = _ledger()
    names = _seat_names()
    seats, active_n = _seats(items, names)
    a0 = [i for i in items if i["target"] == "A0" and i["state"] == "inbox"]
    inbox = [i for i in items if i["state"] == "inbox"]
    stale = [i for i in inbox if now.timestamp() - i["mtime"] > 86400]

    def _row(i):
        return {"title": i["subject"] or ("%s → %s" % (i["source"] or "?", i["target"] or "?")),
                "status": "呈 A0 待裁" if i["target"] == "A0" else "在箱",
                "kind": i["kind"], "source": i["source"], "target": i["target"],
                "id": i["id"], "age_h": round((now.timestamp() - i["mtime"]) / 3600, 1)}

    def _prio(i):
        # 人工呈裁优先；hq-daily/notify.outbox 的跑板通知按时间兜底，不刷屏。
        human = i["kind"] in ("question", "task_request") and \
            i["source"] not in ("hq-daily", "notify.outbox", "a0-broadcast/20261119")
        return (0 if human else 1, -i["mtime"])

    a0_sorted = sorted(a0, key=_prio)
    today_rows = [_row(i) for i in sorted(a0 + stale, key=_prio)[:7]]
    metrics = {
        "采集": news["today"], "判读": news["judged"], "超时": len(stale),
        "呈裁": len(a0), "归因": sum(1 for a in attributions if today in a["as_of"]),
        "签字": 0, "活性": "%d/13" % active_n,
        "值守": len(_schedules()), "台账": ledger[0]["sec"] if ledger else "—",
    }
    cadence = [
        {"time": "06:00", "item": "晨段五路采集验证", "state": "ok" if news["today"] else "warn",
         "text": "已跑 %d 条" % news["today"]},
        {"time": "07:05", "item": "GPU 判读段观察", "state": "warn" if not news["last_judged"] else "ok",
         "text": "判读 %d 条%s" % (news["judged"], ("·末次 " + news["last_judged"]) if news["last_judged"] else "·降级观察")},
        {"time": "09:00", "item": "digest+超时升级", "state": "up" if stale else "ok",
         "text": "超时 %d 件" % len(stale)},
        {"time": "周二/五", "item": "唤醒铃（马谡/郑玄）", "state": "info", "text": "按批次卡节奏"},
    ]
    precedents = [{"sec": r["sec"], "title": r["title"]} for r in ledger[:6]]
    return {
        "ts": now.strftime("%Y-%m-%d %H:%M:%S"),
        "today": today,
        "headline": "采集 %d 条 · JEV 判读 %d 条 · 呈裁在箱 %d 件（累计）· 滞留>24h %d 件 · 活性 %d/13 · 归因 %d 份 · 台账 %s" % (
            news["today"], news["judged"], len(a0), len(stale), active_n, len(attributions),
            metrics["台账"]),
        "metrics": metrics,
        "today_items": today_rows,
        "attributions": attributions,
        "cadence": cadence,
        "precedents": precedents,
        "upstream": [{"title": r["title"], "status": "在箱", "id": r["id"]} for r in [_row(i) for i in a0_sorted[:4]]],
        "lateral": [{"name": names.get(s, s), "id": s,
                     "open": sum(1 for i in inbox if i["target"] == s)} for s in ("OSINT1", "ANALYST1", "KGMAP1", "DATA1")],
        "notes": _notes_matrix(),
        "seats": seats,
        "wake": {"cards": sum(1 for _ in (P / "agent_platform/data/seat_batch_cards").glob("*.md")),
                 "overdue": len(stale),
                 "top": " · ".join("%s×%d" % (names.get(s, s), n) for s, n in
                                  _top_targets(inbox, names, 5))},
        "duty": _schedules(),
        "ledger": ledger,
        "training": {"ready": (NOTES / "VID1_入职研讨会_20261121.md").exists(),
                     "seats": [{"id": s, "name": names.get(s, s)} for s in ("VID1", "MADAI1", "KGMAP1")]},
        "source": "news.db / bridge / org.json / attributions / 台账 / schedules / notes",
    }


def _top_targets(items, names, n):
    cnt = {}
    for i in items:
        if i["target"]:
            cnt[i["target"]] = cnt.get(i["target"], 0) + 1
    return sorted(cnt.items(), key=lambda x: -x[1])[:n]


def handle_get(handler, path, qs):
    if path in ("/intel0-workbench", "/intel0-workbench/"):
        page = P / "portal/intel0_workbench_v3.html"
        try:
            body = page.read_bytes()
        except Exception:
            handler.send_error(404)
            return
        handler.send_response(200)
        handler.send_header("Content-Type", "text/html; charset=utf-8")
        handler.send_header("Cache-Control", "no-store")
        handler.send_header("Content-Length", str(len(body)))
        handler.end_headers()
        try:
            handler.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass
        return
    if path != "/api/intel0/deck":
        handler.send_error(404)
        return
    try:
        body = json.dumps(build_deck(), ensure_ascii=False).encode("utf-8")
    except Exception as exc:
        body = json.dumps({"error": str(exc)}, ensure_ascii=False).encode("utf-8")
    handler.send_response(200)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Access-Control-Allow-Origin", "*")
    handler.send_header("Cache-Control", "no-store")
    handler.send_header("Content-Length", str(len(body)))
    handler.end_headers()
    try:
        handler.wfile.write(body)
    except (BrokenPipeError, ConnectionResetError):
        pass
