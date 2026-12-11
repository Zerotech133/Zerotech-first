# -*- coding: utf-8 -*-
"""INTEL0 五角色会议：wrong 63 条回写裁量（A 批准 / B 维持 / C 部分批准）。

老田 2026-12-11 17:04「邀请五角色开会决定」。逐席自包含议题、单轮表态，
degraded 如实标注（不伪造载体成功）；产出计票 + 纪要 JSONL/JSON，供马超
汇总呈报 A0 裁决。本脚本只开会不落库、不改主源。
"""
import json
import os
import re
import sqlite3
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.stdout.reconfigure(encoding="utf-8")

from jev_hq5_opinions import ROLES, call_seat  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
WORK = REPO / "tools" / "work" / "wp2_council"
DB = Path(os.environ.get("JEV_DB") or (REPO / "news_collector" / "news.db"))

BRIEF = """【会议议题】wrong 63 条是否回写主源 news.jev 的 bias 字段（五角色会议，A0 委托）。

【背景事实】
- JEV 人工复核队列 1,113 条已消费至 pending 38；其中 63 条（fc 10 + xc 53）被「双独立异族判据」同向反对主源：判据1=远端 R1-32B/Qwen 批间复核反对票，判据2=8796 deepseek-v4-flash 异族第三方盲读（与判据1 模型族异源）。两票同向 → decision=wrong（按规范只标记、不自动回写）。
- 主源方向分布：bull 33 / bear 30。典型案例：油轮遇袭链主源判 bear（遇袭），双票判 bull（供给中断=油价利多）——属「前提读反」类，恰是机器四路判据历史上错误率 ~50% 的子集的反向利用（本批有两条独立机器票同向 + 关羽抽检 4/4 标题事实核验通过，含 wrong 2 条全抽）。
- 上位纪律：①回写主源属 L1 级动作，须 A0 批准；②判据优先级 T 标题事实 > C 链条自洽 > P prompt 条款 > H 人工判读；③news 表是活库（JevBackfill 定时任务在跑），回写 bias 会即时影响下游 intraday_watch 等消费方。
- 关羽已 ACK 消费规范 v1.1 并抽检通过；黄忠已会签（双判据拆分记录、IN 精确匹配）。

【会议选项】
A = 全批回写：63 条按 wrong 判定翻转主源 bias（带备份+回滚脚本）。
B = 全部维持不回写：wrong 标记留档，主源零动作。
C = 部分批准：只批某子集（如仅 fc 10 强证据、或要求先跑第三票/人工抽验若干条再定）。

【你的表态格式】（300 字内）
1. 表态：A / B / C（选 C 须写明子集边界）；
2. 依据：一到两条，可引用上述事实或你的职责视角；
3. 风险提示（若有）：回写后果、判据盲区、流程缺口。"""


def collect_opinions():
    WORK.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect("file:%s?mode=ro" % str(DB).replace("\\", "/"), uri=True)
    stats = db.execute(
        "SELECT review_type, COUNT(*) FROM jev_review_queue"
        " WHERE status='resolved' AND decision='wrong' AND review_type IN"
        " ('remote_flip_conflict','human_cross_disagree','legacy_manual_queue')"
        " GROUP BY 1").fetchall()
    db.close()
    stats_line = "; ".join("%s=%d" % (t, n) for t, n in stats)
    user = BRIEF + "\n\n【库里实测】wrong 构成：%s" % stats_line

    results = []
    out_path = WORK / ("council_%s.jsonl" % time.strftime("%Y%m%d_%H%M%S"))
    for seat_id, name, seat, prompt_path, duty in ROLES:
        prompt = Path(prompt_path).read_text(encoding="utf-8")
        t0 = time.time()
        try:
            res = call_seat(seat_id, prompt, user)
            text = res.get("text") or ""
            rec = {
                "seat": seat_id, "name": name, "duty": duty,
                "binding": res.get("binding"), "degraded": res.get("degraded"),
                "wall": round(time.time() - t0, 1), "text": text,
            }
        except Exception as exc:
            rec = {"seat": seat_id, "name": name, "duty": duty,
                   "error": "%s: %s" % (type(exc).__name__, str(exc)[:200]),
                   "wall": round(time.time() - t0, 1)}
        # 投票解析：表态行首 A/B/C
        m = re.search(r"表态[:：]\s*([ABC])", rec.get("text") or "")
        rec["vote"] = m.group(1) if m else ("NO_VOTE" if "error" in rec else "UNCLEAR")
        results.append(rec)
        with open(out_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        flag = "ERR" if "error" in rec else ("DEGRADED" if rec.get("degraded") else "OK")
        print("[%s] %s(%s) vote=%s binding=%s %.0fs [%s]" % (
            seat_id, name, seat, rec["vote"], rec.get("binding"), rec["wall"], flag),
            flush=True)
    return results, out_path


if __name__ == "__main__":
    res, path = collect_opinions()
    votes = {}
    for r in res:
        votes[r["vote"]] = votes.get(r["vote"], 0) + 1
    print("计票:", votes, "| 纪要:", path)
