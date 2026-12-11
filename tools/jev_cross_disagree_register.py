#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
2026-12-11 INTEL0：远端异议三方交叉结果落库（老田拍板「干」授权，登记性质，不改主源 news.jev）。

两件事：
1. A/X 类（437 条）写入 jev_review_queue：review_type='human_cross_disagree'，status='pending'。
   - note 记分类理由与 SLA（人工确认二阶逻辑；SLA=7 天消化，过期未处理升级 A0 例会）。
   - 幂等：id 已存在（同 review_type）则跳过。
2. U 类（237 条）登记 jev_source_defect：defect_type='missing_reason'（主源 jev 无 reason，
   链条判据 C 无输入），severity='low'，status='open'。
   - 幂等：同 id+defect_type 已存在则跳过。

安全纪律：
- 写库前对目标表做全量备份（jsonl，落到 _vault 同级备份目录）；
- 只 INSERT 新行，不 UPDATE/DELETE 既有行（register-only）；
- 写后查库验证行数与抽样，不信任退出码（进程被杀≠写库失败的判例反例同样适用）；
- 活库口径：验证用目标 id 集合逐条比对，不用全表指纹。

用法：
    python jev_cross_disagree_register.py            # 执行
    python jev_cross_disagree_register.py --dry-run  # 预检
"""
from __future__ import annotations

import json
import shutil
import sqlite3
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.stdout.reconfigure(encoding="utf-8")

# jev_backup_paths.py 目前只在分支（task/INTEL0-jev-1211）里，master 合并前不存在；
# master 侧不应留未跟踪同名副本（会挡 merge）。回落路径与该模块 default_db() 口径一致。
try:
    from jev_backup_paths import default_db  # noqa: E402
    DB = default_db()
except ImportError:
    DB = Path(r"C:\aios\news_collector\news.db")

DETAIL = Path(r"C:\项目\老田的AI助手\tools\work\disagree_cross\disagree_cross_detail_20261211_093618.jsonl")
BACKUP_DIR = Path(r"C:\项目\_vault\patches\dbbackup")
REVIEW_TYPE = "human_cross_disagree"
DEFECT_TYPE = "missing_reason"
NOW = time.strftime("%Y-%m-%d %H:%M:%S")
SLA_DEADLINE = time.strftime("%Y-%m-%d", time.localtime(time.time() + 7 * 86400))
SLA_NOTE = (f"SLA=7天(至{SLA_DEADLINE})；A类=人工确认地缘/二阶逻辑，"
            "X类=机器错误率约50%一律人工；逾期升级A0例会")


def load_detail():
    rows = []
    with open(DETAIL, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            o = json.loads(line)
            if o.get("cat") in ("A", "X", "U"):
                rows.append(o)
    return rows


def backup_tables(conn):
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    out = []
    for table in ("jev_review_queue", "jev_source_defect"):
        rows = conn.execute("SELECT * FROM %s" % table).fetchall()
        cols = [r[1] for r in conn.execute("PRAGMA table_info(%s)" % table)]
        fp = BACKUP_DIR / ("%s_bak_%s.jsonl" % (table, stamp))
        with open(fp, "w", encoding="utf-8") as f:
            for r in rows:
                f.write(json.dumps(dict(zip(cols, r)), ensure_ascii=False, default=str) + "\n")
        out.append((table, len(rows), fp))
    return out


def main():
    dry = "--dry-run" in sys.argv
    rows = load_detail()
    q_rows = [r for r in rows if r["cat"] in ("A", "X")]
    d_rows = [r for r in rows if r["cat"] == "U"]
    print("输入明细: %s" % DETAIL.name)
    print("A+X 待入队: %d 条 / U 待登记 defect: %d 条" % (len(q_rows), len(d_rows)))

    conn = sqlite3.connect(str(DB))
    conn.execute("PRAGMA busy_timeout=5000")
    cur = conn.cursor()

    # 幂等预检：已存在的目标 id
    # ★ jev_review_queue.id / jev_source_defect.id 都是主键，而 A/X 437 条的 news id
    #   已被 ai_remote_review(resolved) 行占用 ⇒ 人工复核行用前缀 'xc:' 建新行，
    #   源 news id 记入 note（可追溯）。defect 表仅 1 条 id 冲突，跳过即可。
    q_ids = ["xc:" + r["id"] for r in q_rows]
    d_ids = [r["id"] for r in d_rows]
    have_q = set()
    for i in range(0, len(q_ids), 500):
        chunk = q_ids[i:i + 500]
        have_q |= {r[0] for r in cur.execute(
            "SELECT id FROM jev_review_queue WHERE review_type=? AND id IN (%s)"
            % ",".join("?" * len(chunk)), [REVIEW_TYPE] + chunk)}
    have_d = set()
    for i in range(0, len(d_ids), 500):
        chunk = d_ids[i:i + 500]
        have_d |= {r[0] for r in cur.execute(
            "SELECT id FROM jev_source_defect WHERE defect_type=? AND id IN (%s)"
            % ",".join("?" * len(chunk)), [DEFECT_TYPE] + chunk)}
    # defect.id 是主键：同 id 任何 defect_type 已存在都不可再插
    have_d_any = set()
    for i in range(0, len(d_ids), 500):
        chunk = d_ids[i:i + 500]
        have_d_any |= {r[0] for r in cur.execute(
            "SELECT id FROM jev_source_defect WHERE id IN (%s)"
            % ",".join("?" * len(chunk)), chunk)}
    new_pairs = [(r, "xc:" + r["id"]) for r in q_rows if ("xc:" + r["id"]) not in have_q]
    new_d = [r for r in d_rows if r["id"] not in have_d and r["id"] not in have_d_any]
    print("幂等预检: 队列已有 %d / 待写 %d；defect 已有 %d / 待写 %d"
          % (len(have_q), len(new_pairs), len(have_d), len(new_d)))
    if dry:
        print("(dry-run，不写库)")
        return

    if new_pairs or new_d:
        for table, n, fp in backup_tables(conn):
            print("备份: %s %d 行 -> %s" % (table, n, fp))

    # 1) 队列（只 INSERT 新行）；conf/bias 从 news.jev JSON 解析（model_conf 优先回落 conf）
    ins_q = 0
    for r, qid in new_pairs:
        row = cur.execute("SELECT title, stocks, jev FROM news WHERE id=?", [r["id"]]).fetchone()
        if row is None:
            print("!! news 无此 id，跳过: %s" % r["id"])
            continue
        title, stocks, jev_txt = row
        conf = bias = None
        try:
            j = json.loads(jev_txt) if jev_txt else {}
            conf = j.get("model_conf", j.get("conf"))
            bias = j.get("bias")
        except ValueError:
            pass
        cur.execute(
            "INSERT INTO jev_review_queue"
            " (id, queued_at, conf, bias, title, stocks, original_jev, status,"
            "  review_type, direction_conflict, note)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?, ?)",
            (qid, NOW, conf, bias, title, stocks, jev_txt, REVIEW_TYPE,
             1 if r["cat"] == "X" else 0,
             "src_id=%s | %s | 主源:%s 远端:%s T:%s | %s" % (r["id"], r["cat"], r["main_bias"],
                                                             r["llm_bias"], r["t_dir"] or "None",
                                                             r["why"][:70])))
        ins_q += cur.rowcount

    # 2) defect（只 INSERT 新行）
    ins_d = 0
    for r in new_d:
        cur.execute(
            "INSERT INTO jev_source_defect"
            " (id, defect_type, detail, main_bias, expect_bias, severity,"
            "  review_source, status, note, created_at)"
            " VALUES (?, ?, ?, ?, ?, 'low', 'remote_cross_disagree', 'open', ?, ?)",
            (r["id"], DEFECT_TYPE,
             "主源 jev 无 reason 字段，链条判据 C 无输入；远端 %s/主源 %s" % (r["llm_bias"], r["main_bias"]),
             r["main_bias"], None,
             "U类证据不足(交叉分析 %s)" % DETAIL.name, NOW))
        ins_d += cur.rowcount

    conn.commit()

    # 写后查库验证（不信任退出码）
    vq = cur.execute("SELECT COUNT(*) FROM jev_review_queue WHERE review_type=?", [REVIEW_TYPE]).fetchone()[0]
    vd = cur.execute("SELECT COUNT(*) FROM jev_source_defect WHERE defect_type=?", [DEFECT_TYPE]).fetchone()[0]
    # 目标 id 集合逐条核对（活库口径）
    miss_q = []
    for i in range(0, len(q_ids), 500):
        chunk = q_ids[i:i + 500]
        got = {r[0] for r in cur.execute(
            "SELECT id FROM jev_review_queue WHERE review_type=? AND id IN (%s)"
            % ",".join("?" * len(chunk)), [REVIEW_TYPE] + chunk)}
        miss_q.extend(x for x in chunk if x not in got)
    miss_d = []
    for i in range(0, len(d_ids), 500):
        chunk = d_ids[i:i + 500]
        got = {r[0] for r in cur.execute(
            "SELECT id FROM jev_source_defect WHERE defect_type=? AND id IN (%s)"
            % ",".join("?" * len(chunk)), [DEFECT_TYPE] + chunk)}
        miss_d.extend(x for x in chunk if x not in got)
    print("落库: queue +%d (在库 %d) / defect +%d (在库 %d)" % (ins_q, vq, ins_d, vd))
    print("逐条核对: 队列缺失 %d / defect 缺失 %d" % (len(miss_q), len(miss_d)))
    if miss_q or miss_d:
        print("!! 存在缺失，抽查:", miss_q[:5], miss_d[:5])
        sys.exit(1)
    print("OK: A/X 已入人工队列（SLA 已写入 note），U 类已登记 defect")


if __name__ == "__main__":
    main()
