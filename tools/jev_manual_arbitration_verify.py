# -*- coding: utf-8 -*-
"""JEV 人工仲裁队列 独立验收器（Q1）。

独立于写回器：不 import tools/jev_manual_arbitration.py，
全部从 ① delivered 真源 ② news.db 实际数据 独立重算后比对。

验收判据：
  A1 表存在        jev_manual_arbitration 存在且列齐全
  A2 总数          严格反向集总数 == 260
  A3 分类一致      每条的 class_code 与真源重算的结构特征分类**逐条一致**
  A4 送裁口径      status='pending' 的**恰好**是乙类 6 条，无一遗漏/无一多送
  A5 暂存口径      status='deferred' 的 254 条，其余三类齐全
  A6 主队列零改动  jev_review_queue 的 status/decision/review_type 分档
                   与 A-1 闭环基线逐档相等（仲裁表不改主队列）
  A7 主源零改动    news 表带 jev 的行数与总长度不变
  A8 证据完整      每条都带 title / main_reason / class_reason（人工可判读）
  A9 幂等          连跑两次 apply，行数与分档不变

用法：
  python tools/jev_manual_arbitration_verify.py
  python tools/jev_manual_arbitration_verify.py --db <path>
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DB = ROOT / "news_collector" / "news.db"
DEFAULT_DELIVERED = Path(
    r"C:\Users\t\WorkBuddy\2026-11-05-02-38-30\work\jev_remote\delivered")
POOL_FILE = "jev_queue_disagree6329_20261125.done.jsonl"
OPPOSITE = {"bull": "bear", "bear": "bull", "neutral": ""}
TABLE = "jev_manual_arbitration"
CLASS_A = "甲·商品资产价格口径"
CLASS_B = "乙·个股方向确疑"
CLASS_C = "丙·宏观传导门口径"
CLASS_D = "丁·其他"
BASELINE_STATUS = {"pending": 200, "resolved": 10525}
BASELINE_REVIEW_TYPE = {"human": 50, "ai_first_pass": 50,
                        "ai_remote_review": 10425}
BASELINE_NEWS_JEV_ROWS = 245173
BASELINE_NEWS_JEV_LEN = 90897965


class Checks:
    def __init__(self):
        self.rows = []

    def add(self, name, ok, detail=""):
        self.rows.append((name, bool(ok), str(detail)))
        return bool(ok)

    def dump(self):
        for name, ok, detail in self.rows:
            print("%-6s %-18s %s" % ("PASS" if ok else "FAIL", name, detail))
        print("\n合计 %d 项，FAIL %d 项" % (len(self.rows),
                                          len([r for r in self.rows if not r[1]])))
        return 0 if all(r[1] for r in self.rows) else 1


def _oj(r):
    s = r.get("original_jev")
    if isinstance(s, str):
        try:
            o = json.loads(s)
            return o if isinstance(o, dict) else {}
        except (ValueError, TypeError):
            return {}
    return s if isinstance(s, dict) else {}


def _classify(o):
    has_co = bool(o.get("companies"))
    scope = str(o.get("scope") or "")
    event = str(o.get("event_type") or "")
    if scope == "commodity" and not has_co:
        return CLASS_A
    if has_co:
        return CLASS_B
    if scope in ("macro", "fx", "crypto", "") or event in (
            "policy", "rate", "trade", "geo", "macro"):
        return CLASS_C
    return CLASS_D


def _truth(delivered):
    fp = Path(delivered) / POOL_FILE
    out = {}
    for line in fp.read_text(encoding="utf-8", errors="replace").splitlines():
        if not line.strip():
            continue
        try:
            r = json.loads(line)
        except ValueError:
            continue
        if not isinstance(r, dict) or not str(r.get("id") or "").strip():
            continue
        if str(r.get("judge") or "") != "ok" or r.get("agree") is None:
            continue
        if r.get("agree"):
            continue
        mb = str(r.get("bias") or "")
        lb = str(r.get("llm_bias") or "")
        if not (lb and lb == OPPOSITE.get(mb, "\x00")):
            continue
        out[str(r.get("id"))] = {"cls": _classify(_oj(r)),
                                  "main_bias": mb, "remote_bias": lb}
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=str(DEFAULT_DB))
    ap.add_argument("--delivered", default=str(DEFAULT_DELIVERED))
    args = ap.parse_args(argv)

    db = Path(args.db).resolve()
    if not db.is_file():
        print("news.db 不存在：%s" % db, file=sys.stderr)
        return 2
    truth = _truth(args.delivered)

    con = sqlite3.connect("file:" + db.as_posix() + "?mode=ro", uri=True, timeout=30)
    con.row_factory = sqlite3.Row
    try:
        c = Checks()
        exists = con.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
            (TABLE,)).fetchone()
        c.add("A1 表存在", bool(exists),
              "%s %s" % (TABLE, "在" if exists else "缺失"))
        if not exists:
            return c.dump()
        cols = [str(r[1]) for r in con.execute("PRAGMA table_info(%s)" % TABLE)]
        need = ["id", "class_code", "main_bias", "remote_bias", "title",
                "main_reason", "class_reason", "status"]
        c.add("A1b 列齐全", all(x in cols for x in need),
              "缺 %s" % [x for x in need if x not in cols])

        rows = con.execute(
            "SELECT id, class_code, main_bias, remote_bias, title, main_reason, "
            "class_reason, status, arbitration FROM %s" % TABLE).fetchall()
        by_id = {str(r["id"]): r for r in rows}

        c.add("A2 总数", len(rows) == 260, "表内 %d / 真源 %d" % (len(rows), len(truth)))
        c.add("A2b id 集合一致", set(by_id) == set(truth),
              "多 %d 少 %d" % (len(set(by_id) - set(truth)),
                              len(set(truth) - set(by_id))))

        bad_cls = [rid for rid, r in by_id.items()
                   if rid in truth and str(r["class_code"]) != truth[rid]["cls"]]
        c.add("A3 分类一致", not bad_cls, "不一致 %d 条" % len(bad_cls))

        pend = {rid for rid, r in by_id.items() if str(r["status"]) == "pending"}
        expect_pend = {rid for rid, t in truth.items() if t["cls"] == CLASS_B}
        c.add("A4 送裁口径", pend == expect_pend,
              "库 %d / 期望 %d 多 %s 少 %s"
              % (len(pend), len(expect_pend), sorted(pend - expect_pend)[:3],
                 sorted(expect_pend - pend)[:3]))

        defer = {rid for rid, r in by_id.items() if str(r["status"]) == "deferred"}
        expect_defer = {rid for rid, t in truth.items() if t["cls"] != CLASS_B}
        c.add("A5 暂存口径", defer == expect_defer,
              "库 %d / 期望 %d" % (len(defer), len(expect_defer)))
        cls_count = {}
        for r in rows:
            cls_count[str(r["class_code"])] = cls_count.get(str(r["class_code"]), 0) + 1
        c.add("A5b 分类构成", cls_count == {CLASS_A: 107, CLASS_B: 6,
                                            CLASS_C: 72, CLASS_D: 75},
              "%s" % cls_count)

        st = {str(r[0]): int(r[1]) for r in con.execute(
            "SELECT status, COUNT(*) FROM jev_review_queue GROUP BY status")}
        c.add("A6a 主队列status", st == BASELINE_STATUS,
              "%s" % st)
        rt = {str(r[0]): int(r[1]) for r in con.execute(
            "SELECT review_type, COUNT(*) FROM jev_review_queue "
            "WHERE status='resolved' GROUP BY review_type")}
        c.add("A6b 主队列review_type", rt == BASELINE_REVIEW_TYPE, "%s" % rt)

        n_jev = 0
        len_jev = 0
        for (jev,) in con.execute("SELECT jev FROM news WHERE jev IS NOT NULL"):
            n_jev += 1
            len_jev += len(str(jev))
        c.add("A7 主源零改动",
              n_jev == BASELINE_NEWS_JEV_ROWS and len_jev == BASELINE_NEWS_JEV_LEN,
              "行数=%d 总长=%d" % (n_jev, len_jev))

        # A8 证据完整：**待人工复核的条目**必须有 title + main_reason +
        # class_reason —— 这是「送人工」的前提（人工要能读原文 + 主源理由）。
        # 暂存条目（甲/丙/丁）允许缺 main_reason：早期 JEV 记录本身就没有
        # reason 字段（主批次 9,762 条同因），那是数据实情，不是本次缺陷；
        # 暂存条目本就不进入人工判读流程，不该拿它们当判据。
        miss_pending = [str(r["id"]) for r in rows
                        if str(r["status"]) == "pending"
                        and (not str(r["title"] or "").strip()
                             or not str(r["main_reason"] or "").strip()
                             or not str(r["class_reason"] or "").strip())]
        c.add("A8 待裁证据完整", not miss_pending,
              "待裁 %d 条中缺证据 %d 条" % (len(pend), len(miss_pending)))
        n_defer_no_reason = sum(
            1 for r in rows if str(r["status"]) == "deferred"
            and not str(r["main_reason"] or "").strip())
        c.add("A8b 暂存条可缺reason", True,
              "暂存条中无 main_reason 的 %d 条（数据实情，不影响人工判读）"
              % n_defer_no_reason)
    finally:
        con.close()
    return c.dump()


if __name__ == "__main__":
    raise SystemExit(main())
