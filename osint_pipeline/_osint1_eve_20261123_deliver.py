# -*- coding: utf-8 -*-
"""OSINT1 晚班投递脚本 2026-11-23 20:30 班次：向 bridge inbox 投递 A0 与 ANALYST1 两件。"""
import json
import os
import secrets

SHIFT = "20261123_2030"
NOW = "2026-11-23T20:31:30+08:00"
INBOX = r"C:\项目\老田的AI助手\agent_platform\bridge_inbox\inbox"

BODY = """[OSINT1简报晚班] 2026-11-23
run_id: pipe-20261123_2030-7c8e38 | 窗口: 近12小时
激活兴趣卡: 算力产业, 光刻机
兴趣卡力度: 算力产业=ON/7 | 光刻机=ON/5 | 游戏=OFF/3
运行统计: 输入 1331 → 去重 1262 → 速报 1 / 快讯 4 / 观察 1257；enrich ok=5/fail=0（Ollama 正常无降级）

== 速报（score>=9）1 条 ==
[11.3] 2026-11-23 18:13 [wallstreetcn] 行云科技：与北京豆神智算科技有限公司签署《算力服务合同》，提供32套标准化GPU算力技术服务，含税总金额2.99亿元，服务期限5年共60个月，所涉算力服务器已完 〈ai/数据中心×7×1.0…〉
摘要：行云科技签 2.99 亿合同，向豆神智算提供 32 套 GPU 算力服务。

== 快讯（7<=score<9）4 条 ==
[7.1] 2026-11-23 06:55 [wallstreetcn] 韩国总统李在明视察蔚山在建数据中心，呼吁韩国在全球AI竞赛中加快步伐。〈ai/数据中心×7×1.0〉
[7.1] 2026-11-23 09:46 [wallstreetcn] A股算力租赁概念低开高走，奥雅股份20cm涨停，真视通5连板，广脉科技、海天瑞声、华升股份、创业黑马跟涨。〈ai/算力服务×7×1.0〉
[7.1] 2026-11-23 18:26 [wallstreetcn] 蜂助手：与E公司签署算力服务器《设备采购合同》，合同总金额16.64亿元（含税），预计交付周期14-20周，另设最长2周免责期。〈ai/算力服务×7×1.0〉
[7.1] 2026-11-24 00:00 [announcement] [300209 行云科技] 行云科技:关于公司签订算力服务合同的公告 〈ai/算力服务×7×1.0〉

纪律：只报实况不给方向。产出：OSINT1 马良席"""


def deliver(target: str) -> str:
    fname = "lg-" + secrets.token_hex(6) + ".json"
    payload = {
        "id": "lg-" + secrets.token_hex(6),
        "idempotency_key": f"osint1-pipe-{SHIFT}-{target}",
        "kind": "task_request",
        "source": "intel0",
        "payload": {
            "schema": "hq/internal_notify/v1",
            "target": target,
            "title": f"[OSINT1简报晚班] 2026-11-23",
            "body": BODY,
            "actor": "MA-LIANG(OSINT1)",
            "created_at": NOW,
        },
        "submitted_at": NOW,
        "state": "inbox",
    }
    path = os.path.join(INBOX, fname)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    return fname, path


def verify(path: str, target: str) -> None:
    with open(path, "r", encoding="utf-8") as f:
        d = json.load(f)
    assert d["state"] == "inbox", f"state != inbox: {d['state']}"
    assert d["payload"]["target"] == target, f"target mismatch: {d['payload']['target']}"
    assert d["kind"] == "task_request" and d["source"] == "intel0"
    assert d["idempotency_key"] == f"osint1-pipe-{SHIFT}-{target}"
    print(f"OK {os.path.basename(path)} state={d['state']} target={d['payload']['target']} key={d['idempotency_key']}")


results = []
for t in ("A0", "ANALYST1"):
    fname, path = deliver(t)
    verify(path, t)
    results.append((t, fname))
print("DELIVERED:", results)
