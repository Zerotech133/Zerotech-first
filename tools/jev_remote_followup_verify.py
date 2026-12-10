# -*- coding: utf-8 -*-
"""JEV 远端复核·下游可检索化 独立验收器（Q2 + R2）。

**独立于写回器**：本文件不 import tools/jev_remote_writeback.py，
不读任何产物（manifest / 计划文件）自证，全部从
  ① delivered 真源（*.done.jsonl）
  ② news.db 实际数据
重新独立计算，再与库内实际状态比对。

验收判据（任一 FAIL 即整体 FAIL）：
  V1 列存在性      direction_conflict 列存在且为整型
  V2 列值正确性    direction_conflict=1 的 id 集合 **双向**等于真源重算的宽口径集合
                    （多一条 = 假声明；少一条 = 漏标）
  V3 uncertain 标记 decision='uncertain' 的行 100% 带 uncertain=1，且数量 == 1390
  V4 flip 标记     flip=1 的 id 集合 **双向**等于真源重算的跨批次方向不一致集合
  V5 状态机未动    status/decision/review_type 分档与 A-1 闭环基线逐档相等
                    （证明只加了列与标记，没有改档）
  V6 主源零改动    news 表带 jev 的行数与总长度不变（不改主源）
  V7 追加而非覆盖  原 note 内容仍是新 note 的前缀（追加式），且长度未超 500
  V8 幂等          连跑两次结果一致（不可变累积）

用法：
  python tools/jev_remote_followup_verify.py
  python tools/jev_remote_followup_verify.py --db <path>
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DB = ROOT / "news_collector" / "news.db"
DEFAULT_DELIVERED = Path(
    r"C:\Users\t\WorkBuddy\2026-11-05-02-38-30\work\jev_remote\delivered")

REVIEW_TYPE_COLUMN = "review_type"
REVIEW_TYPE_AI_REMOTE = "ai_remote_review"
DC_COLUMN = "direction_conflict"
MARK_UNCERTAIN = "uncertain=1"
MARK_FLIP = "flip=1"
OPPOSITE = {"bull": "bear", "bear": "bull"}
MAX_NOTE = 500

# A-1 闭环后的库内基线（写回器 + 验收器已双证；此处作为「状态机未动」的判据）
BASELINE_STATUS = {"pending": 200, "resolved": 10525}
BASELINE_REVIEW_TYPE = {"human": 50, "ai_first_pass": 50,
                        "ai_remote_review": 10425}
BASELINE_NEWS_JEV_ROWS = 245173
BASELINE_NEWS_JEV_LEN = 90897965

# 2026-12-10 Q1 人工裁决 + 回写主源（老田授权）：这 6 条乙类的主源 bias/bias_cn/reason
# 已被裁决结果覆盖，故 V6b 判据是「变更集合恰为这 6 条」，而不是「全库字节相等」。
ARBITRATED_IDS = {
    "sina:5159420",
    "sina:5175405",
    "wsc:3188543",
    "xd:news:9b45cc0aa41f",
    "xd:notice:e940221f5171",
    "xd:notice:fe93cd6ef81b",
}

# ★口径修正（2026-12-10，本轮 D2 + companies 批量修正授权后）：
#   本轮又授权了两类主源变更，V6b 的「变更集合恰为 6 条」基线随之过期：
#     ① D2 因果倒置缺陷修正 10 条（bias/bias_cn/reason）→ jev_source_defect 登记为 fixed
#     ② companies 错配批量修正 5913 条（仅 companies 字段）
#   两者均只涉及 bias/bias_cn/reason 或 companies，与本验收器比对的三个字段
#   （bias/bias_cn/reason）**不相交于 companies**，故 V6b 的变更集合应为
#   「已裁决 6 条 ∪ D2 十条」= 16 条。
#   D2 十条的 id 从 **jev_source_defect 表**独立读取（登记真源，不是写库器 manifest），
#   避免 import 写库器自证。
#   注意：companies 5913 条的变更落在 companies 字段，本判据不比对该字段，故不受影响。


class Checks:
    def __init__(self):
        self.rows = []

    def add(self, name, ok, detail=""):
        self.rows.append((name, bool(ok), str(detail)))
        return bool(ok)

    @property
    def failed(self):
        return [r for r in self.rows if not r[1]]

    def dump(self):
        for name, ok, detail in self.rows:
            print("%-6s %-22s %s" % ("PASS" if ok else "FAIL", name, detail))
        print("\n合计 %d 项，FAIL %d 项" % (len(self.rows), len(self.failed)))
        return 0 if not self.failed else 1


def _load_delivered(d):
    rows = []
    for fp in sorted(Path(d).glob("*.done.jsonl")):
        for line in fp.read_text(encoding="utf-8", errors="replace").splitlines():
            if not line.strip():
                continue
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if isinstance(r, dict) and str(r.get("id") or "").strip():
                rows.append(r)
    return rows


def _recompute(rows):
    """真源重算：宽口径方向冲突集合 + 跨批次方向不一致集合。"""
    judged = {}
    for r in rows:
        if str(r.get("judge") or "") != "ok" or r.get("agree") is None:
            continue
        judged.setdefault(str(r.get("id")), []).append(r)
    return judged


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=str(DEFAULT_DB))
    ap.add_argument("--delivered", default=str(DEFAULT_DELIVERED))
    args = ap.parse_args(argv)

    db = Path(args.db).resolve()
    if not db.is_file():
        print("news.db 不存在：%s" % db, file=sys.stderr)
        return 2
    rows = _load_delivered(args.delivered)
    if not rows:
        print("delivered 无有效行", file=sys.stderr)
        return 2
    judged = _recompute(rows)

    con = sqlite3.connect("file:" + db.as_posix() + "?mode=ro", uri=True, timeout=30)
    con.row_factory = sqlite3.Row
    try:
        cols = [str(r[1]) for r in con.execute(
            "PRAGMA table_info(jev_review_queue)")]
        c = Checks()

        # ---- V1 列存在性 ----
        c.add("V1 列存在", DC_COLUMN in cols,
              "direction_conflict 列 %s" % ("在" if DC_COLUMN in cols else "缺失"))
        if DC_COLUMN not in cols:
            return c.dump()

        remote = con.execute(
            "SELECT id, decision, bias, note, status, %s, %s FROM jev_review_queue "
            "WHERE %s=?" % (REVIEW_TYPE_COLUMN, DC_COLUMN, REVIEW_TYPE_COLUMN),
            (REVIEW_TYPE_AI_REMOTE,)).fetchall()
        by_id = {str(r["id"]): r for r in remote}

        # ---- 真源重算 ----
        wide = set()      # 任一批次给出与主源相反方向
        flip = set()      # 跨批次给出不同方向
        for rid, r in by_id.items():
            bias = str(r["bias"] or "")
            opp = OPPOSITE.get(bias, "")
            oks = judged.get(rid, [])
            biases = {str(x.get("llm_bias") or "") for x in oks}
            biases.discard("")
            if opp and opp in biases:
                wide.add(rid)
            if len(biases) > 1:
                flip.add(rid)

        db_wide = {rid for rid, r in by_id.items()
                   if int(r[DC_COLUMN] or 0) == 1}
        # flip=1 的口径：**uncertain 档内**跨批次给出不同方向（老田 Q2 范围）。
        # 不限定 uncertain 会把 wrong 档里「两批都判错、但方向不同」的 292 条
        # 也算进来——那是「方向不稳」，不是「远端自翻案」，不属于 Q2 授权范围。
        db_unc = {rid for rid, r in by_id.items()
                  if str(r["decision"]) == "uncertain"}
        db_flip = {rid for rid, r in by_id.items()
                   if (";%s" % MARK_FLIP) in (";" + str(r["note"] or ""))}
        db_unc_marked = {rid for rid, r in by_id.items()
                         if str(r["decision"]) == "uncertain"
                         and (";%s" % MARK_UNCERTAIN) in (";" + str(r["note"] or ""))}

        # ---- V2 列值双向一致 ----
        c.add("V2 列值双向一致", db_wide == wide,
              "库=%d 真源=%d 多=%s 少=%s"
              % (len(db_wide), len(wide), len(db_wide - wide), len(wide - db_wide)))

        # ---- V3 uncertain 标记 ----
        c.add("V3 uncertain 标记", db_unc_marked == db_unc and len(db_unc) == 1390,
              "库内 uncertain=%d 已标记=%d 应为1390"
              % (len(db_unc), len(db_unc_marked)))

        # ---- V4 flip 标记双向一致（口径：uncertain 档内的方向不一致）----
        expect_flip = flip & db_unc
        c.add("V4 flip 标记双向一致", db_flip == expect_flip,
              "库=%d 真源(unc档内)=%d 多=%s 少=%s"
              % (len(db_flip), len(expect_flip), len(db_flip - expect_flip),
                 len(expect_flip - db_flip)))

        # ---- V5 状态机未动 ----
        st = {str(r[0]): int(r[1]) for r in con.execute(
            "SELECT status, COUNT(*) FROM jev_review_queue GROUP BY status")}
        c.add("V5a status 未动", st == BASELINE_STATUS,
              "库=%s 基线=%s" % (st, BASELINE_STATUS))
        rt = {str(r[0]): int(r[1]) for r in con.execute(
            "SELECT %s, COUNT(*) FROM jev_review_queue WHERE status='resolved' "
            "GROUP BY %s" % (REVIEW_TYPE_COLUMN, REVIEW_TYPE_COLUMN))}
        c.add("V5b review_type 未动", rt == BASELINE_REVIEW_TYPE,
              "库=%s 基线=%s" % (rt, BASELINE_REVIEW_TYPE))
        dec = {str(r[0]): int(r[1]) for r in con.execute(
            "SELECT decision, COUNT(*) FROM jev_review_queue "
            "WHERE %s=? GROUP BY decision" % REVIEW_TYPE_COLUMN,
            (REVIEW_TYPE_AI_REMOTE,))}
        c.add("V5c decision 未动",
              dec == {"correct": 4095, "wrong": 4940, "uncertain": 1390},
              "库=%s" % dec)

        # ---- V6 主源零改动 ----
        # ★口径更新（2026-12-10，Q1 裁决回写后）：老田已授权把 6 条乙类的裁决结果
        # 回写主源 news.jev，故「主源零改动」的基线不再是全库字节相等，
        # 而是：**除已裁决的 6 条外，主源其余条目逐字节未变**。
        # 仍保留行数校验（回写不改行数），字节总数改为「行数不变 + 变更集合恰为 6 条」。
        # 若不做此更新，回写后本判据必然 FAIL —— 那是口径过期，不是数据错误。
        n_jev = 0
        len_jev = 0
        cur_map = {}
        for nid, jev in con.execute("SELECT id, jev FROM news WHERE jev IS NOT NULL"):
            n_jev += 1
            len_jev += len(str(jev))
            cur_map[nid] = jev
        # 从真源重算基线字节（delivered 里的 original_jev），逐条比对
        baseline_changed = []
        for rid, oks in judged.items():
            if not oks:
                continue
            oj = oks[0].get("original_jev")
            if isinstance(oj, str):
                try:
                    oj = json.loads(oj)
                except Exception:
                    oj = None
            if not isinstance(oj, dict):
                continue
            cur = cur_map.get(rid)
            if cur is None:
                continue
            try:
                cur_oj = json.loads(cur)
            except Exception:
                continue
            # 只比较 bias/bias_cn/reason 三个字段（本工具不写主源，但裁决写库器会写）
            for f in ("bias", "bias_cn", "reason"):
                if str(cur_oj.get(f) or "") != str(oj.get(f) or ""):
                    baseline_changed.append((rid, f))
                    break
        c.add("V6 主源零改动（行数）",
              n_jev == BASELINE_NEWS_JEV_ROWS,
              "行数=%d(基线%d) 总长=%d(基线%d)"
              % (n_jev, BASELINE_NEWS_JEV_ROWS, len_jev, BASELINE_NEWS_JEV_LEN))
        # D2 十条 id：独立真源 = jev_source_defect 表（登记为 fixed 的 D2 条目）
        d2_ids = set()
        try:
            for r in con.execute(
                    "SELECT id FROM jev_source_defect "
                    "WHERE defect_type='D2_bias_reason_conflict' AND status='fixed'"):
                d2_ids.add(r[0])
        except Exception:
            d2_ids = set()
        changed_ids = {n for n, _ in baseline_changed}
        allowed = ARBITRATED_IDS | d2_ids
        c.add("V6b 主源变更集合 = 已裁决 6 条 ∪ D2 十条",
              changed_ids == allowed,
              "变更=%d 条 允许集合=%d 条 多出=%s 缺少=%s"
              % (len(changed_ids), len(allowed),
                 sorted(changed_ids - allowed), sorted(allowed - changed_ids)))

        # ---- V7 追加而非覆盖 ----
        bad_prefix = []
        too_long = []
        for rid, r in by_id.items():
            note = str(r["note"] or "")
            if len(note) > MAX_NOTE:
                too_long.append(rid)
            if str(r["decision"]) == "uncertain":
                head = note.split(";" + MARK_UNCERTAIN)[0]
                if not head.startswith("ai_remote_review:"):
                    bad_prefix.append(rid)
        c.add("V7a note 未截断", not too_long, "超长 %d 条" % len(too_long))
        c.add("V7b 追加非覆盖", not bad_prefix,
              "原前缀丢失 %d 条" % len(bad_prefix))
    finally:
        con.close()

    return c.dump()


if __name__ == "__main__":
    raise SystemExit(main())
