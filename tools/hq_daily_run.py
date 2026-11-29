#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""A0 每日跑板：13 部门负责人真实云端汇报 → 田丰简报（可被计划任务调用）。

- 每天 07:50 执行；13 位负责人按 org.json 逐一调用云端模型；
- 3 并发；失败显式记录，不伪造；
- 产物：deliverables/daily_briefs/<date>/rollup.json + a0_briefing.md
- 退出码：0=13/13；2=部分失败；1=无真源/参数错误
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import datetime
import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ORG = ROOT / "agent_platform" / "registry" / "org.json"
DEFAULT_BASE = "http://127.0.0.1:8796"
sys.path.insert(0, str(ROOT / "tools"))

SYSTEM_TMPL = (
    "你是{name}（{lead}），零界{dept}负责人。只从你的职能面做部门早报；"
    "不编造具体数字，缺证据标需查证；不代替田丰派单、不代替老田拍板。"
    "只输出JSON：{\"status\":\"green|amber|red\","
    "\"yesterday_done\":[\"昨天实际完成、有证据的事\"],"
    "\"in_progress\":[\"今天正在做/未完成的事\"],"
    "\"blockers\":[\"当前卡点/正在卡点\"],"
    "\"decision_requests\":[\"需A0/老田决策事项\"],"
    "\"research_topics\":[{\"title\":\"研究题\",\"question\":\"研究问题\"}]}"
)


# 中军帐常任指挥席：每天也必须报“昨天完成/正在做/当前卡点”
COMMAND_LEADS = [
    {"lead": "AI1", "dept": "zhong", "name": "中军帐·诸葛亮", "role": "军师"},
    {"lead": "ZHAOYUN", "dept": "zhong", "name": "中军帐·赵云治理", "role": "治理"},
    {"lead": "GUANYU", "dept": "zhong", "name": "中军帐·关羽整治", "role": "整治"},
    {"lead": "HUANGZHONG", "dept": "zhong", "name": "中军帐·黄忠验收", "role": "验收"},
]


def _leads(include_command: bool = True) -> list[dict]:
    d = json.loads(ORG.read_text(encoding="utf-8-sig"))
    out, seen = [], set()
    for dept in d.get("departments", []):
        lead = dept.get("lead")
        if not lead or lead == "A0" or lead in seen:
            continue
        seen.add(lead)
        out.append({"lead": lead, "dept": dept.get("dept"), "name": dept.get("name")})
    if include_command:
        for lead in COMMAND_LEADS:
            if lead["lead"] not in seen:
                seen.add(lead["lead"])
                out.append(dict(lead))
    return out


def _context() -> str:
    try:
        import hq_directives
        ds = hq_directives.build_directives().get("directives") or []
        return "\n".join((x.get("kind") or "") + ":" + (x.get("topic") or "")
                         for x in ds if x.get("status") == "open")[:1500]
    except Exception:  # noqa: BLE001
        return ""


def _brief_digest(path) -> str:
    """把 hq/data_brief JSON 压成 17 席可消费的短上下文；失败返回空串。"""
    try:
        d = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return ""
    h = d.get("data_health") or {}
    a = h.get("assets") or {}
    cat = h.get("catalog") or {}
    fresh = h.get("freshness") or {}
    lines = [
        "数据简报 %s（DATA1 张松）" % (d.get("as_of") or ""),
        "资产 all=%s registered=%s exposed=%s；catalog v%s/%s 表；数据时点 %s（%s 天）" % (
            a.get("all"), a.get("registered"), a.get("exposed"),
            cat.get("version"), cat.get("tables"), fresh.get("data_date"), fresh.get("age_days")),
    ]
    for x in (d.get("alarms") or [])[:4]:
        lines.append("告警[%s] %s" % (x.get("code"), x.get("summary")))
    for x in (d.get("mining_signals") or [])[:4]:
        lines.append("信号[%s] %s" % (x.get("id"), x.get("summary")))
    for x in (d.get("questions") or [])[:3]:
        lines.append("待决[%s] %s" % (x.get("to"), x.get("q")))
    for x in (d.get("boundaries") or [])[:2]:
        lines.append("边界: %s" % x)
    return "\n".join(lines)[:3000]


# 2026-11-27 t_62c1ad17 根治：tianshu 凭证迁出 .hermes/profiles（判例：07:50 日报 8/17 静默降级——
# dengzhi1 的 base_url 被改成 5 号机 + 占位 key → 直连 404 → 静默回落本地 9 席超时）。
# 独立凭证文件只放 base_url + api_key，不被任何席位共用；本地文件，禁止入库。
TIANSHU_CREDS_CFG = ROOT / "config" / "tianshu_credentials.local.yaml"


class CredsMissingError(RuntimeError):
    """tianshu 凭证缺失（env 与独立凭证文件均不可用）。与网络故障区分开。"""


def _tianshu_creds():
    """tianshu 凭证：优先环境变量，回落独立凭证文件 config/tianshu_credentials.local.yaml。

    两者都缺失时抛 CredsMissingError —— 不再静默返回 None 让 _ask 误判为网络故障。
    """
    key = os.environ.get("TIANSHU_API_KEY") or ""
    base = os.environ.get("TIANSHU_BASE_URL") or ""
    if key and base:
        return {"url": base.rstrip("/") + "/chat/completions", "key": key}
    try:
        with open(TIANSHU_CREDS_CFG, encoding="utf-8", errors="replace") as f:
            for line in f:
                st = line.strip()
                if not st or st.startswith("#"):
                    continue
                if st.startswith("base_url:") and not base:
                    base = st.split(":", 1)[1].strip().strip("\"'")
                elif st.startswith("api_key:") and not key:
                    key = st.split(":", 1)[1].strip().strip("\"'")
    except OSError as e:
        raise CredsMissingError(
            "creds_missing: 凭证文件 %s 不可读: %s" % (TIANSHU_CREDS_CFG, e)) from e
    if not (key and base):
        raise CredsMissingError(
            "creds_missing: 环境变量与 %s 均未提供完整 base_url/api_key" % TIANSHU_CREDS_CFG)
    return {"url": base.rstrip("/") + "/chat/completions", "key": key}


def _ask_direct_tianshu(system: str, user: str, timeout: int, model: str = "glm-5.3-flash"):
    """直连 tianshu。返回与 _ask 同构的 dict；凭证缺失抛 CredsMissingError（由 _ask 分类记录），
    空文本返回 None（由调用方回落 8796）。

    2026-11-25 实测：同一请求 27.1 秒，finish=stop，输出完整 JSON。
    """
    creds = _tianshu_creds()
    body = json.dumps({
        "model": model,
        "messages": [{"role": "system", "content": system},
                     {"role": "user", "content": user}],
        # 2026-11-26 18:05 充值后调回 12000：reasoning_tokens 实测 4203 + 输出 721，
        # 8000 只剩 3076 余量（推理波动会重演 finish=length 空回），12000 余量 7076。
        # 充值后实测 100000 tokens 也能过，12000 完全在范围内。
        "max_tokens": 12000,
        "temperature": 0.3,
    }, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        creds["url"], data=body, method="POST",
        headers={"Content-Type": "application/json",
                 "Authorization": "Bearer " + creds["key"]},
    )
    t = time.time()
    with urllib.request.urlopen(req, timeout=timeout) as r:
        j = json.loads(r.read().decode("utf-8"))
    ch = (j.get("choices") or [{}])[0]
    txt = str((ch.get("message") or {}).get("content") or "").strip()
    if not txt:
        return None
    return {"text": txt,
            "binding": "tianshu/" + str(j.get("model") or model),
            "latency_ms": int((time.time() - t) * 1000),
            "degraded": False,
            # 2026-11-26：记实际版本与 token，便于速度变化时归因
            "model_version": j.get("model"),
            "usage": j.get("usage")}


def _ask(lead: dict, date: str, base: str, timeout: int, data_brief: str = "") -> dict:
    y = (datetime.date.fromisoformat(date) - datetime.timedelta(days=1)).isoformat()
    text = ("报告日期 " + date + "｜统计昨天 " + y + "。\n"
            "请汇报：1) 昨天实际完成了什么（有证据，没做就写无）；"
            "2) 今天正在做什么；3) 当前卡点/正在卡点；4) 需 A0/老田决策；5) 研究题。\n"
            "当前未派单议题：\n" + (_context() or "（无）") + "\n请立即生成部门早报，供田丰汇总。")
    system = (SYSTEM_TMPL.replace("{name}", str(lead.get("name") or ""))
              .replace("{lead}", str(lead.get("lead") or ""))
              .replace("{dept}", str(lead.get("dept") or "")))
    if data_brief:
        system += "\n\n[零界数据简报]\n" + data_brief
    # 2026-11-25：优先直连 tianshu（8796 的 binding 不支持 custom provider；
    # 其唯一健康的 deepseek key 对本请求必失败）。直连失败才回落 8796。
    # 2026-11-27 t_62c1ad17：异常分类——凭证缺失/HTTP/网络分开记，不吞真实原因。
    direct, direct_reason = None, None
    try:
        direct = _ask_direct_tianshu(system, text, timeout)
    except CredsMissingError as e:
        direct_reason = str(e)[:160]
    except urllib.error.HTTPError as e:
        direct_reason = "HTTP %d" % e.code
    except (urllib.error.URLError, TimeoutError) as e:
        direct_reason = "network:%s" % type(e).__name__
    except Exception as e:  # noqa: BLE001 - 其他直连异常一律回落，不阻塞日报
        direct_reason = "%s:%s" % (type(e).__name__, str(e)[:120])
    if direct:
        return {"lead": lead, "text": direct["text"], "binding": direct["binding"],
                "latency_ms": direct["latency_ms"], "degraded": False,
                "model_version": direct.get("model_version"),
                "usage": direct.get("usage")}
    body = json.dumps({"agent": lead["lead"],
                       "system": system,
                       "purpose": "dept_report", "user": text,
                       # 2026-11-25：显式指定 tianshu 的 flash。
                       # 不指定时走 keypool 默认（deepseek-v4-pro @ api.deepseek.com），
                       # 该 key 对本请求必然失败 → fallback glm → 71~233 秒，ACAD1 曾达 167s 逼近 150s 阈值。
                       # 指定后同一请求 27.1 秒、finish=stop、输出完整 JSON。
                       "model": "deepseek-v4-flash",
                       "max_tokens": 8000}, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(base.rstrip("/") + "/api/chat", data=body,
                                 headers={"Content-Type": "application/json"}, method="POST")
    t = time.time()
    with urllib.request.urlopen(req, timeout=timeout) as r:
        env = json.loads(r.read().decode("utf-8"))
    if not env.get("ok"):
        raise RuntimeError(str(env.get("error") or "model_failed")[:200])
    txt = str((env.get("data") or {}).get("text") or "").strip()
    if not txt:
        raise RuntimeError("empty_model_text")
    return {"lead": lead, "text": txt, "binding": env.get("binding") or "",
            "latency_ms": env.get("latency_ms") or int((time.time() - t) * 1000),
            "degraded": bool(env.get("degraded")),
            # 2026-11-26：8796 的降级原因要落盘，否则「为什么慢」永远查不到
            "fallback_from": env.get("fallback_from") or ("direct-tianshu" if direct_reason else None),
            "fallback_reason": (direct_reason or str(env.get("fallback_reason") or "")[:160]) or None}


def _parse(lead: dict, text: str) -> dict:
    d = None
    t = str(text).strip().replace("```json", "").replace("```", "").strip()
    a, b = t.find("{"), t.rfind("}")
    if a >= 0 and b > a:
        try:
            d = json.loads(t[a:b + 1])
        except ValueError:
            d = None
    arr = lambda v: [str(x) for x in (v if isinstance(v, list) else [])][:6]  # noqa: E731
    st = (d or {}).get("status") or "amber"
    if st not in ("green", "amber", "red"):
        st = "amber"
    topics = []
    for x in (d or {}).get("research_topics") or []:
        if isinstance(x, str):
            topics.append({"title": x, "question": ""})
        elif isinstance(x, dict) and x.get("title"):
            topics.append({"title": str(x["title"]), "question": str(x.get("question") or "")})
    yesterday = arr((d or {}).get("yesterday_done") or (d or {}).get("highlights"))
    return {"lead": lead["lead"], "dept": lead["dept"], "dept_name": lead["name"],
            "status": st, "yesterday_done": yesterday,
            "in_progress": arr((d or {}).get("in_progress")),
            "highlights": yesterday,  # 兼容旧消费方
            "blockers": arr((d or {}).get("blockers")),
            "decision_requests": arr((d or {}).get("decision_requests")),
            "research_topics": topics[:6]}


def _notify_daily(date: str, reports: list[dict]) -> list[dict]:
    """把每席的 decision_requests/blockers 自动投递到 A0 inbox；失败不阻断。"""
    try:
        sys.path.insert(0, str(ROOT / "agent_platform"))
        from gateway import internal_notify
        out = []
        for r in reports:
            reqs = [str(x) for x in (r.get("decision_requests") or []) if str(x).strip()]
            blocks = [str(x) for x in (r.get("blockers") or []) if str(x).strip()]
            if not reqs and not blocks:
                continue
            lead = str(r.get("lead") or "")
            body = "\n".join(
                (["需决策："] + ["- " + x for x in reqs] if reqs else []) +
                (["卡点："] + ["- " + x for x in blocks] if blocks else []))
            env = internal_notify.emit(
                "A0",
                "[A0跑板] %s %s：需决策/卡点" % (lead, r.get("dept_name") or r.get("dept") or ""),
                body, kind="question", source="hq-daily",
                link="deliverables/daily_briefs/%s/rollup.json" % date,
                actor=lead)
            out.append({"lead": lead, "ok": bool(env.get("ok")), "env": env})
        return out
    except Exception as e:  # noqa: BLE001
        return [{"ok": False, "error": type(e).__name__ + ":" + str(e)[:200]}]


def run(date: str | None = None, base: str = DEFAULT_BASE, concurrency: int = 3,
        timeout: int = 120, write: bool = True, out_dir: Path | None = None,
        include_command: bool = True, data_brief: str = "", notify_inbox: bool = False) -> dict:
    date = date or datetime.date.today().isoformat()
    leads = _leads(include_command)
    reports, failed = [], []
    with cf.ThreadPoolExecutor(max_workers=max(1, concurrency)) as ex:
        futs = {ex.submit(_ask, l, date, base, timeout, data_brief): l for l in leads}
        for f in cf.as_completed(futs):
            l = futs[f]
            try:
                r = f.result()
                rep = _parse(l, r["text"])
                rep.update({"_binding": r.get("binding", ""), "_latency_ms": r.get("latency_ms"),
                            "_degraded": bool(r.get("degraded")),
                            # 2026-11-26：可观测性补充（只加字段，不改逻辑）
                            "_model_version": r.get("model_version"),
                            "_fallback_from": r.get("fallback_from"),
                            "_fallback_reason": r.get("fallback_reason"),
                            "_usage": r.get("usage")})
                reports.append(rep)
            except Exception as e:  # noqa: BLE001
                failed.append({"lead": l["lead"], "dept": l["dept"], "error": type(e).__name__ + ":" + str(e)[:160]})
    reports.sort(key=lambda x: [l["lead"] for l in leads].index(x["lead"]))
    topics = []
    for r in reports:
        for t in (r.get("research_topics") or []):
            topics.append({"id": "RT-%s-%02d" % (date.replace("-", ""), len(topics) + 1),
                           "title": t["title"], "question": t.get("question", ""),
                           "source_lead": r["lead"], "source_dept": r.get("dept_name")})
    briefing = {"schema": "hq/a0_briefing/v1", "date": date, "generated_at": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
                "headline": "部门早报：%d/%d 提交，%d 失败" % (len(reports), len(leads), len(failed)),
                "submitted": len(reports), "expected": len(leads), "failed": failed,
                "departments": reports, "research_topics": topics,
                "data_brief": data_brief}
    notifications = _notify_daily(date, reports) if notify_inbox else []
    briefing["notifications"] = notifications
    result = {"schema": "hq/dept_daily_run/v1", "date": date, "ok": len(reports) == len(leads),
              "submitted": len(reports), "expected": len(leads), "failed": failed,
              "reports": reports, "briefing": briefing, "notifications": notifications,
              "generated_at": briefing["generated_at"]}
    if write:
        out = Path(out_dir) if out_dir else (ROOT / "deliverables" / "daily_briefs" / date)
        out.mkdir(parents=True, exist_ok=True)
        tmp = out / "rollup.json.tmp"
        tmp.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, out / "rollup.json")
        (out / "a0_briefing.md").write_text(_markdown(result), encoding="utf-8")
        result["out_dir"] = str(out)
    return result


def _markdown(r: dict) -> str:
    b = r["briefing"]
    lines = ["# 田丰早间简报 · " + r["date"], "",
             "- 部门汇报：%d/%d｜失败 %d" % (r["submitted"], r["expected"], len(r["failed"])), ""]
    for d in b["departments"]:
        lines += ["## %s（%s）· %s" % (d.get("dept_name") or d["dept"], d["lead"], d["status"]),
                  "- 昨天完成：" + ("；".join(d.get("yesterday_done") or d.get("highlights") or []) or "未填"),
                  "- 正在做：" + ("；".join(d.get("in_progress") or []) or "无"),
                  "- 当前卡点：" + ("；".join(d.get("blockers") or []) or "无"),
                  "- 需决策：" + ("；".join(d["decision_requests"]) or "无"), ""]
    if b.get("data_brief"):
        lines += ["## 数据简报（DATA1 张松）", ""]
        lines += ["- " + ln for ln in str(b["data_brief"]).splitlines()]
        lines += [""]
    if b["research_topics"]:
        lines += ["## 研究题"] + ["- %s（%s）" % (t["title"], t["source_lead"]) for t in b["research_topics"]]
    return "\n".join(lines) + "\n"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="A0 每日跑板")
    ap.add_argument("--date", default="")
    ap.add_argument("--base", default=DEFAULT_BASE)
    ap.add_argument("--concurrency", type=int, default=3)
    ap.add_argument("--timeout", type=int, default=120)
    ap.add_argument("--no-write", action="store_true")
    ap.add_argument("--out-dir", default="")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--no-command", action="store_true", help="只跑13部门，不含四席")
    ap.add_argument("--data-brief", default="", help="hq/data_brief/v1 JSON 路径；注入17席上下文")
    ap.add_argument("--notify-inbox", action="store_true", help="把 decision_requests/blockers 自动投递 A0 inbox")
    a = ap.parse_args(argv)
    try:
        r = run(a.date or None, a.base, a.concurrency, a.timeout,
                write=not a.no_write, out_dir=Path(a.out_dir) if a.out_dir else None,
                include_command=not a.no_command,
                data_brief=_brief_digest(a.data_brief) if a.data_brief else "",
                notify_inbox=a.notify_inbox)
    except Exception as e:  # noqa: BLE001
        print("daily_run_error: %s" % str(e)[:300], file=sys.stderr)
        return 1
    print(json.dumps({k: r.get(k) for k in ("schema", "date", "ok", "submitted", "expected", "failed", "out_dir")},
                     ensure_ascii=False, indent=2))
    return 0 if r["ok"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
