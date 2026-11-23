# -*- coding: utf-8 -*-
"""OSINT1 晚班 bridge_inbox 投递脚本：A0 + ANALYST1 各一件。"""
import json
import os
import secrets
from datetime import datetime, timedelta, timezone

INBOX = r"C:\项目\老田的AI助手\agent_platform\bridge_inbox\inbox"
os.makedirs(INBOX, exist_ok=True)

now = datetime.now(timezone(timedelta(hours=8)))
iso = now.isoformat(timespec="seconds")  # 2026-11-21T12:2x:xx+08:00
shift_ts = now.strftime("%Y%m%d_%H%M")

body = """【OSINT1 简报 · 晚班 20261122_2031】run_id pipe-20261122_2031-9b26b2

■ 运行统计：输入 372 → 去重 341 → 速报 0 / 快讯 3 / 观察 338；enrich ok=3/fail=0（Ollama 正常无降级）
■ 激活兴趣卡与力度：算力产业=ON/7 | 光刻机=ON/5 | 游戏=OFF/3
■ 窗口：近 12 小时

■ 速报（score>=9，全文含摘要）
（本班次无速报条目）

■ 快讯（7<=score<9，标题）
[7.1] 2026-11-22 18:38 [wallstreetcn] 11月22日，深交所发布《关于进一步减免相关费用的通知》，推出新一批降费措施，包括免收交易单元使用费、网络投票服务费、减免交易通信服务费、下 〈ai/数据中心×7×1.0〉
[7.1] 2026-11-22 18:41 [wallstreetcn] 11月22日，上交所发布《关于进一步减免相关费用的通知》，推出新一批降费措施，包括免收交易单元使用费，减免数据中心相关服务费用等，并将今年初 〈ai/数据中心×7×1.0〉
[7.1] 2026-11-22 19:58 [wallstreetcn] 马斯克：特斯拉是一款有意识的汽车。  当然，人们对汽车"意识"程度的需求是有限度的。但真的是这样吗？  尤其是当汽车能够接入互联网时，其行动 〈ai/数据中心×7×1.0〉

纪律：只报实况不给方向。产出：OSINT1 马良席。"""

results = []
for target in ("A0", "ANALYST1"):
    item = {
        "id": "lg-" + secrets.token_hex(6),
        "idempotency_key": "osint1-pipe-" + shift_ts + "-" + target,
        "kind": "task_request",
        "source": "intel0",
        "payload": {
            "schema": "hq/internal_notify/v1",
            "target": target,
            "title": "[OSINT1简报晚班] 2026-11-22",
            "body": body,
            "actor": "MA-LIANG(OSINT1)",
            "created_at": iso,
        },
        "submitted_at": iso,
        "state": "inbox",
    }
    path = os.path.join(INBOX, item["id"] + ".json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(item, f, ensure_ascii=False, indent=2)

    # 回读复核
    with open(path, "r", encoding="utf-8") as f:
        rb = json.load(f)
    ok = rb["state"] == "inbox" and rb["payload"]["target"] == target
    results.append((path, rb["idempotency_key"], rb["state"], rb["payload"]["target"], ok))

for r in results:
    print("VERIFY", "OK" if r[4] else "FAIL", "|", r[0], "|", r[1], "| state=%s target=%s" % (r[2], r[3]))

if not all(r[4] for r in results):
    raise SystemExit(2)
