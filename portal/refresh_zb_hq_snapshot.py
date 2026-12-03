# -*- coding: utf-8 -*-
"""CMP-266 工作台「指挥部」页面（/zb-hq）快照刷新器。

只读：从 ZeroBound 控制面 API 拉组织席位与 R1/R2 值班例程，
写 portal/data/zb_hq_snapshot.json 供页面 fetch；不改任何控制面数据。

凭据纪律：API key 只走 ZEROBOUND_API_KEY 环境变量，不落盘、不进日志、不回显。
数据纪律：快照只含组织元数据（席位 name/title/status、例程规格与 run 状态），
无凭据、无账本、无工单正文；/org 组织图页同口径。

用法（心跳环境变量已注入时直接跑）：
    python -X utf8 portal/refresh_zb_hq_snapshot.py
手动补跑（无 env 时需显式给 key）：
    set ZEROBOUND_API_KEY=... && python -X utf8 portal/refresh_zb_hq_snapshot.py

刷新时机：R1/R2 值班例程收尾各刷一次（登记于指挥部 runbook）。
"""
import json
import os
import sys
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

REPO = os.path.dirname(os.path.abspath(__file__))          # portal/
OUT = os.path.join(REPO, "data", "zb_hq_snapshot.json")

# 本部署已知公司（非密钥，仅免去手动传参；env 优先）
_DEFAULT_COMPANY_ID = "266d88d7-4401-4c39-a4bf-b78e5611487c"
_HQ_AGENT_ID = "3a64d89d-f864-4623-abb9-c44751535577"      # 总裁办助理（指挥部本席）
_CST = timezone(timedelta(hours=8))                        # Asia/Shanghai 无夏令时

# 例程识别：本席名下两条值班例程（标题前缀匹配，勿改标题）
_ROUTINE_KEYS = {"指挥部·作战值班": "r1", "指挥部·全时段值班": "r2"}


def _api(base, key, path):
    req = urllib.request.Request(
        base + path, headers={"Authorization": "Bearer " + key,
                              "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _run_summary(run):
    if not run:
        return None
    fr = run.get("failureReason") or ""
    return {"status": run.get("status"),
            "triggeredAt": run.get("triggeredAt"),
            "completedAt": run.get("completedAt"),
            "failureReason": fr[:120] if fr else None}


def _routine_snapshot(r):
    trigs = [t for t in (r.get("triggers") or [])
             if t.get("kind") == "schedule" and t.get("enabled")]
    nexts = sorted(t.get("nextRunAt") for t in trigs if t.get("nextRunAt"))
    return {
        "id": r.get("id"), "title": r.get("title"), "status": r.get("status"),
        "triggers": [{"cron": t.get("cronExpression"),
                      "timezone": t.get("timezone"),
                      "label": t.get("label"),
                      "nextRunAt": t.get("nextRunAt")} for t in trigs],
        "nextRunAt": nexts[0] if nexts else None,
        "concurrencyPolicy": r.get("concurrencyPolicy"),
        "catchUpPolicy": r.get("catchUpPolicy"),
        "activityGatePolicy": r.get("activityGatePolicy"),
        "activityGateScope": r.get("activityGateScope"),
        "lastRun": _run_summary(r.get("lastRun")),
    }


def _tree(node, titles):
    return {"id": node.get("id"), "name": node.get("name"),
            "title": titles.get(node.get("id")),
            "status": node.get("status"),
            "children": [_tree(c, titles)
                         for c in sorted(node.get("reports") or [],
                                         key=lambda x: x.get("name") or "")]}


def main():
    base = (os.environ.get("ZEROBOUND_API_URL") or "").rstrip("/")
    base = base[:-4] if base.endswith("/api") else base
    key = os.environ.get("ZEROBOUND_API_KEY") or ""
    cid = os.environ.get("ZEROBOUND_COMPANY_ID") or _DEFAULT_COMPANY_ID
    if not base or not key:
        print("[zb-hq] 缺 ZEROBOUND_API_URL / ZEROBOUND_API_KEY 环境变量，退出",
              file=sys.stderr)
        return 2

    company = _api(base, key, "/api/companies/%s" % cid)
    agents = _api(base, key, "/api/companies/%s/agents" % cid)
    routines = _api(base, key, "/api/companies/%s/routines" % cid)
    org = _api(base, key, "/api/companies/%s/org" % cid)

    titles = {a.get("id"): a.get("title") for a in agents}
    by_id = {a.get("id"): a for a in agents}
    hq = by_id.get(_HQ_AGENT_ID) or {}

    routine_out = {}
    for r in routines:
        k = _ROUTINE_KEYS.get((r.get("title") or "").strip())
        if k and r.get("assigneeAgentId") == _HQ_AGENT_ID:
            routine_out[k] = _routine_snapshot(r)

    snap = {
        "schema": "zb_hq_snapshot.v1",
        "generatedAt": datetime.now(_CST).isoformat(timespec="seconds"),
        "company": {"id": cid, "name": company.get("name")},
        "hq": {"id": hq.get("id"), "name": hq.get("name"),
               "title": hq.get("title"), "status": hq.get("status")},
        "org": {
            "totalSeats": len(agents),
            "directReportCount": sum(
                1 for a in agents if a.get("reportsTo") == _HQ_AGENT_ID),
            # 控制面 /org 多根（独立席位单列）；页面在顶上虚挂「老田 · 董事会」
            "roots": [_tree(n, titles)
                      for n in sorted(org, key=lambda x: x.get("name") or "")],
        },
        "routines": routine_out,
        "source": "ZeroBound 控制面 API（只读拉取；本快照不含凭据/账本/工单正文）",
    }

    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    tmp = OUT + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        json.dump(snap, f, ensure_ascii=False, indent=1)
        f.write("\n")
    os.replace(tmp, OUT)
    print("[zb-hq] 快照已写 %s（席位 %d，例程 %d，generatedAt=%s）"
          % (OUT, len(agents), len(routine_out), snap["generatedAt"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
