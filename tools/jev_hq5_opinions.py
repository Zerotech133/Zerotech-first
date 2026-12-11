#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
2026-12-11 INTEL0：老田令「让五角色给出意见」——指挥部五席（田丰/诸葛亮/赵云/黄忠/关羽）
就 JEV 远端异议四项处置征求意见。

- 复用 hq_cloud_think 同一传输（8796 /api/chat，_build_opener 免代理），不重造通道；
- 五席身份用 agent_platform/command_hq/roles.py 真源（seat_id + prompts 真源文件）；
- system = 五席专属 prompt 文件（agent_platform/prompts/*，真源），user = 自包含议题；
- 意见落盘 tools/work/hq5_opinions/*.json，stdout 打汇总；
- degraded 如实透传，不伪造云端主绑成功（SOP v0.2 §七.5.4）。

用法：python jev_hq5_opinions.py            # 全量 5 席
      python jev_hq5_opinions.py --one GUANYU   # 单席（调试）
"""
from __future__ import annotations

import json
import sys
import time
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.stdout.reconfigure(encoding="utf-8")

from hq_cloud_think import DEFAULT_BASE, _build_opener  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
OUT_DIR = Path(__file__).resolve().parent / "work" / "hq5_opinions"

ROLES = [
    ("TIANFENG", "田丰", "A0", REPO / "agent_platform/prompts/a0_chief.md",
     "目标拆解/派单/汇总/推进"),
    ("ZHUGE", "诸葛亮", "AI1", REPO / "agent_platform/prompts/zhuge_redteam.md",
     "反向质询/pre-mortem/找反例/挑战前提"),
    ("ZHAOYUN", "赵云", "ZHAOYUN", REPO / "agent_platform/prompts/zhaoyun_governance.md",
     "独立证据复核/审计/经验归档"),
    ("HUANGZHONG", "黄忠", "HUANGZHONG", REPO / "agent_platform/prompts/delivery_acceptance_chief.md",
     "验收标准/抽样/质量终检/放行或拒收"),
    ("GUANYU", "关羽", "GUANYU", REPO / "agent_platform/prompts/guanyu_code_audit_governance.md",
     "代码审计/技术债/门禁/整改建议"),
]

TOPIC = """## 背景（自包含，2026-12-11，马超/INTEL0）

情报部对远端复核流水线断链排查后修复闭环：远端 R1-32B 判完的 done.jsonl（16,805 行，
跨文件重复后唯一 10,424 条）已落库 jev_remote_review_log，agree=1 4,227（40.6%）/
disagree 6,317。disagree 做了三方交叉（R 远端 × T 标题事实判据 × C 主源链条自洽）：
- B·主源有理（远端漏读/保守偏差）：5,643（89.3%，硬证据 T 同向仅 194，余为链条低置信）
- A·远端有理信号（主源方向存疑，多为地缘二阶逻辑）：286（4.5%）
- X·高危人工（信号打架/反向，机器在此类错误率约 50%）：151（2.4%，其中真翻转 bull↔bear 149 条）
- U·证据不足（主源 jev 无 reason 字段，链条判据无输入）：237（3.8%）

## 马超已执行（老田拍板「干」授权，登记性质不改主源）

1. A/X 共 437 条写入 jev_review_queue，review_type='human_cross_disagree'（★注意：
   老田列的是 review_type='human'，马超用了 'human_cross_disagree' 以与 ai_remote_review
   既有行区分——queue.id 是主键，437 个 news id 已被旧 ai 行占用，故用 'xc:' 前缀新行、
   src_id 记 note），status='pending'，SLA=7 天、逾期升级 A0 例会。
2. T 词表 SUPPLY_DOWN_FACT 增「库存减少」一词（自检 0 失败）。★但老田期望「把 5,447 条
   低置信 B 类中的库存语境子集升级」——实际只把 X 类 2 条升级为 B 硬证据，B 类库存语境
   样本仍停留在低置信（它们 T 判据本来就判不出反向，升级路径未被证实）。
3. U 类 236/237 登记 jev_source_defect（missing_reason、low、open）；1 条已被 D2 修复记录
   占主键，跳过。
4. 真翻转 149 条已含于 X 类（未单独标记优先级，仅 direction_conflict=1 覆盖 X 全体 151 条）。

## 请发表意见（只从你的职责面，输出：结论/依据/风险/建议 四节）

1. 老田原列第 1 条 review_type='human' vs 马超实际 'human_cross_disagree'——哪个对？要不要改？
2. T 词表升级效果与老田期望的差距怎么处理（扩词表？改 B 类置信逻辑？还是接受现状）？
3. 人工队列 437+200（legacy pending 闲置 34 天）的消费者与验收方式应如何定？
4. 真翻转 149 条要不要从 X 类单独拉出优先级标记？
5. 你职责面内有无被遗漏的风险？
"""


def call_seat(seat_id, system, user, timeout=300):
    # extra 仅 deepseek 绑定席实际消费（serve 网关只对 deepseek 前缀透传）：
    # v4-pro 为推理模型，reasoning 与正文共用预算，8192 仍会被五席长议题吃光
    # （2026-12-11 实测 finish=length）——reasoning_effort=minimal 实证可把
    # reasoning 压到 86 token（11-13 判例）。glm/ollama 席忽略该字段，无副作用。
    payload = {"agent": seat_id, "system": system, "purpose": "hq_role_opinion",
               "user": user, "extra": {"reasoning_effort": "minimal"}}
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(DEFAULT_BASE.rstrip("/") + "/api/chat", data=body,
                                 headers={"Content-Type": "application/json"}, method="POST")
    with _build_opener(DEFAULT_BASE).open(req, timeout=timeout) as r:
        env = json.loads(r.read().decode("utf-8"))
    if not env.get("ok"):
        raise RuntimeError("cloud_think_failed: %s" % str(env.get("error") or env)[:300])
    data = env.get("data") or {}
    text = str(data.get("text") or "").strip()
    if not text:
        raise RuntimeError("cloud_think_empty")
    return {
        "schema": "hq_role_opinion/v1",
        "seat_id": seat_id,
        "binding": env.get("binding") or data.get("binding_resolved") or "",
        "degraded": bool(env.get("degraded")),
        "fallback_from": env.get("fallback_from"),
        "fallback_reason": env.get("fallback_reason"),
        "latency_ms": env.get("latency_ms"),
        "text": text,
        "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
    }


def main():
    only = None
    if "--one" in sys.argv:
        only = sys.argv[sys.argv.index("--one") + 1]
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    for seat_id, cn, _sid, prompt_path, duty in ROLES:
        if only and seat_id != only:
            continue
        print("=" * 60)
        print("席位: %s（%s，%s）" % (cn, seat_id, duty))
        system = prompt_path.read_text(encoding="utf-8-sig")
        t0 = time.time()
        try:
            res = call_seat(seat_id, system, TOPIC)
        except Exception as exc:  # noqa: BLE001
            print("  !! 失败: %s: %s" % (type(exc).__name__, str(exc)[:200]))
            res = {"schema": "hq_role_opinion/v1", "seat_id": seat_id, "error": "%s: %s" % (
                type(exc).__name__, str(exc)[:300]), "ts": time.strftime("%Y-%m-%d %H:%M:%S")}
        res["wall_s"] = round(time.time() - t0, 1)
        fp = OUT_DIR / ("%s_%s.json" % (seat_id, stamp))
        fp.write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
        print("  binding=%s degraded=%s wall=%ss -> %s" % (
            res.get("binding"), res.get("degraded"), res.get("wall_s"), fp.name))
        if "error" not in res:
            print("  --- 意见 ---")
            for line in res["text"].splitlines():
                print("  " + line)
    print("=" * 60)
    print("完成，产物目录: %s" % OUT_DIR)


if __name__ == "__main__":
    main()
