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

body = """【OSINT1 简报 · 晚班 20261121_1301】run_id pipe-20261121_1301-b9c7fe

■ 运行统计：输入 1830 → 去重 1576 → 速报 1 / 快讯 4 / 观察 1571；enrich ok=5/fail=0（Ollama 正常无降级）
■ 激活兴趣卡与力度：算力产业=ON/7 | 光刻机=ON/5 | 游戏=OFF/3
■ 窗口：近 12 小时

■ 速报（score>=9，全文含摘要）
[9.2] 2026-11-21 06:11 [wallstreetcn] 新云厂商（Neocloud）暴跌：算力租赁与数据中心概念股本周遭血洗，Nebius (NBIS) 收跌16.11%、本周累计下跌29.83%——连续第七周下跌 〈ai/数据中心×7×1.0…〉
  摘要：新云厂商暴跌：算力租赁概念股遭血洗，Nebius 连跌七周。

■ 快讯（7<=score<9，标题）
[7.2] 2026-11-20 20:02 [aknews] 鼎龙股份：已有10款高端晶圆光刻胶取得国内多家主流晶圆厂批量订单
[7.1] 2026-11-21 00:05 [wallstreetcn] 阿波罗与高盛宣布SpaceX 440亿美元GPU融资定价（为地面算力建设提供下一代英伟达 Vera Rubin）
[7.1] 2026-11-21 00:23 [wallstreetcn] 西班牙政府批准数据中心用水、能源和网络安全新规，2030 年前投资超 170 亿欧元扩建
[7.1] 2026-11-21 01:37 [wallstreetcn] 特朗普：不会允许美国公司在海外建设数据中心，将对在美国境外建设的数据中心征税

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
            "title": "[OSINT1简报晚班] 2026-11-21",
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
