# -*- coding: utf-8 -*-
"""JEV 远端复核·人工仲裁队列（Q1 落地，2026-12-10 INTEL0 老田拍板）。

老田拍板（回显确认）：
  Q1：260 条严格反向 → **只送乙类 6 条人工复核，其余 254 条暂存**
      （41% 是口径分歧，全量入队预期产出率低）

设计要点（为什么不复用 jev_review_queue）：
  - jev_review_queue 里这 260 条已是 status='resolved' / decision='wrong' /
    review_type='ai_remote_review'，**那是机器复核的结论**。
  - 若把它们改回 pending，会把「机器已判」与「待人工裁决」两种语义混在同一
    状态字段里；且 state machine 的任何变更都属拍板事项（本轮 Q2 明确
    「不改 decision」）。
  - 故另建独立表 `jev_manual_arbitration`：**只承载人工仲裁**，主队列零改动。
    人工裁决结论落在这张表，不覆盖机器复核的原始结论——两条线索各自可追溯。

表结构：
  id            TEXT PRIMARY KEY   对应 news.id
  class_code    TEXT               甲/乙/丙/丁 口径归因类
  class_reason  TEXT               归因依据（结构特征，可核查）
  main_bias     TEXT               主源 bias
  remote_bias   TEXT               远端 bias
  llm_conf      REAL               远端自评置信度
  title         TEXT
  stocks        TEXT
  main_reason   TEXT               主源 reason（人工复核的主要对象）
  scope         TEXT
  status        TEXT               'pending'（待人工裁决）| 'deferred'（暂存）| 'resolved'
  arbitration   TEXT               人工裁决：correct/wrong/uncertain
  reviewer      TEXT               裁决人
  reviewed_at   TEXT
  note          TEXT
  queued_at     TEXT
  created_at    TEXT

口径归因（用可核查结构特征，不靠模型互判自证）：
  甲·商品资产价格口径   scope=commodity 且无明确标的 → 口径分歧，暂存
  乙·个股方向确疑       有明确 A 股标的（companies 非空）→ 送人工复核
  丙·宏观传导门口径     scope=macro/fx/crypto/'' 或 event∈{policy,rate,trade,geo,macro}
  丁·其他               兜底

安全结构（沿用 tools/jev_remote_writeback.py 已批准的先例）：
  dry-run 默认 → --apply 才写；写前 sqlite backup API 备份 + 自检；
  单事务；事务内校验（表存在 + 行数 + 主队列零改动）；manifest 留痕；幂等可重跑。

用法：
  python tools/jev_manual_arbitration.py --plan
  python tools/jev_manual_arbitration.py --apply
  python tools/jev_manual_arbitration.py --list --status pending
  python tools/jev_manual_arbitration.py --resolve <id> --arbitration correct --reviewer 老田
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DB = ROOT / "news_collector" / "news.db"
DEFAULT_DELIVERED = Path(
    r"C:\Users\t\WorkBuddy\2026-11-05-02-38-30\work\jev_remote\delivered")
DEFAULT_BACKUP_DIR = Path(r"C:\Temp")
DEFAULT_MANIFEST_DIR = Path(r"C:\Temp")

RULE_VERSION = "jev-manual-arbitration/v1"
POOL_FILE = "jev_queue_disagree6329_20261125.done.jsonl"
OPPOSITE = {"bull": "bear", "bear": "bull", "neutral": ""}

TABLE = "jev_manual_arbitration"
STATUS_PENDING = "pending"
STATUS_DEFERRED = "deferred"
STATUS_RESOLVED = "resolved"
ARBITRATIONS = ("correct", "wrong", "uncertain")

CLASS_A = "甲·商品资产价格口径"
CLASS_B = "乙·个股方向确疑"
CLASS_C = "丙·宏观传导门口径"
CLASS_D = "丁·其他"
# 只有乙类送人工复核；其余三类暂存（老田 Q1 拍板）
MANUAL_CLASSES = (CLASS_B,)

EXPECT_TOTAL = 260
EXPECT_MANUAL = 6
EXPECT_DEFERRED = 254


def _connect_ro(db_path) -> sqlite3.Connection:
    p = Path(db_path).resolve()
    if not p.is_file():
        raise RuntimeError("news.db 不存在：%s" % p)
    con = sqlite3.connect("file:" + p.as_posix() + "?mode=ro", uri=True, timeout=20)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA query_only=ON")
    return con


def _read_delivered(path) -> list[dict]:
    fp = Path(path)
    if not fp.is_file():
        raise RuntimeError("delivered 文件不存在：%s" % fp)
    out = []
    for line in fp.read_text(encoding="utf-8", errors="replace").splitlines():
        if not line.strip():
            continue
        try:
            r = json.loads(line)
        except ValueError:
            continue
        if isinstance(r, dict) and str(r.get("id") or "").strip():
            out.append(r)
    return out


def _oj(r: dict) -> dict:
    s = r.get("original_jev")
    if isinstance(s, str):
        try:
            o = json.loads(s)
            return o if isinstance(o, dict) else {}
        except (ValueError, TypeError):
            return {}
    return s if isinstance(s, dict) else {}


def classify(r: dict, o: dict) -> tuple[str, str]:
    """口径归因：用结构特征，不靠模型互判自证。返回 (类码, 依据)。"""
    has_co = bool(o.get("companies"))
    scope = str(o.get("scope") or "")
    event = str(o.get("event_type") or "")
    if scope == "commodity" and not has_co:
        return CLASS_A, "scope=commodity 且无明确标的 → 供给冲击对资产价格方向，属口径分歧"
    if has_co:
        return CLASS_B, "有明确 A 股标的（companies 非空）→ 个股方向，需人工判读"
    if scope in ("macro", "fx", "crypto", "") or event in (
            "policy", "rate", "trade", "geo", "macro"):
        return CLASS_C, "scope=%s / event=%s → 传导门口径分歧" % (scope or "(空)", event or "(空)")
    return CLASS_D, "无 commodity/标的/宏观特征 → 混合，归其他"


def collect_strict_opposite(delivered_dir) -> list[dict]:
    """严格反向集：分歧池重跑后仍分歧 且 远端给出与主源相反方向。"""
    rows = _read_delivered(Path(delivered_dir) / POOL_FILE)
    out = []
    for r in rows:
        if str(r.get("judge") or "") != "ok" or r.get("agree") is None:
            continue
        if r.get("agree"):
            continue
        mb = str(r.get("bias") or "")
        lb = str(r.get("llm_bias") or "")
        if not (lb and lb == OPPOSITE.get(mb, "\x00")):
            continue
        o = _oj(r)
        cls, why = classify(r, o)
        out.append({
            "id": str(r.get("id")),
            "class_code": cls,
            "class_reason": why,
            "main_bias": mb,
            "remote_bias": lb,
            "llm_conf": r.get("llm_conf"),
            "title": str(r.get("title") or "")[:300],
            "stocks": str(r.get("stocks") or "[]")[:300],
            "main_reason": str(o.get("reason") or "")[:400],
            "scope": str(o.get("scope") or ""),
            "status": STATUS_PENDING if cls in MANUAL_CLASSES else STATUS_DEFERRED,
        })
    return out


def _table_exists(con) -> bool:
    try:
        r = con.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
            (TABLE,)).fetchone()
        return bool(r)
    except sqlite3.Error:
        return False


def create_table(con: sqlite3.Connection) -> None:
    con.execute(
        """CREATE TABLE IF NOT EXISTS %s (
            id TEXT PRIMARY KEY,
            class_code TEXT NOT NULL,
            class_reason TEXT,
            main_bias TEXT,
            remote_bias TEXT,
            llm_conf REAL,
            title TEXT,
            stocks TEXT,
            main_reason TEXT,
            scope TEXT,
            status TEXT NOT NULL DEFAULT 'pending',
            arbitration TEXT,
            reviewer TEXT,
            reviewed_at TEXT,
            note TEXT,
            queued_at TEXT,
            created_at TEXT
        )""" % TABLE)
    con.execute(
        "CREATE INDEX IF NOT EXISTS idx_jev_arb_status "
        "ON %s(status, class_code)" % TABLE)
    con.commit()


def _queue_fingerprint(con: sqlite3.Connection) -> str:
    """主队列指纹：确保 jev_review_queue 零改动。

    注意：row_factory=sqlite3.Row 时不能用 % 格式化（按位置展开失效），
    必须按下标取值。
    """
    h = hashlib.sha256()
    for r in con.execute(
            "SELECT id, status, decision, COALESCE(review_type,''), "
            "COALESCE(note,'') FROM jev_review_queue ORDER BY id"):
        h.update(("%s|%s|%s|%s|%s\x00" % (r[0], r[1], r[2], r[3], r[4]))
                 .encode("utf-8", "replace"))
    return h.hexdigest()


def build_plan(db_path=None, delivered_dir=None) -> dict:
    items = collect_strict_opposite(delivered_dir or DEFAULT_DELIVERED)
    counts = {
        "total": len(items),
        "by_class": {},
        "pending": 0,
        "deferred": 0,
    }
    for it in items:
        counts["by_class"][it["class_code"]] = (
            counts["by_class"].get(it["class_code"], 0) + 1)
        counts[it["status"]] += 1
    return {"items": items, "counts": counts, "rule_version": RULE_VERSION}


def _backup_db(db_path, backup_dir=None) -> Path:
    src_db = Path(db_path).resolve()
    d = Path(backup_dir or DEFAULT_BACKUP_DIR)
    d.mkdir(parents=True, exist_ok=True)
    dest = d / ("news.db.arb.bak-%s" % dt.datetime.now().strftime("%Y%m%d-%H%M%S"))
    if dest.exists():
        dest.unlink()
    src = sqlite3.connect(str(src_db), timeout=30)
    try:
        dst = sqlite3.connect(str(dest), timeout=30)
        try:
            src.backup(dst)
            dst.commit()
        finally:
            dst.close()
    finally:
        src.close()
    b = sqlite3.connect("file:" + dest.resolve().as_posix() + "?mode=ro", uri=True)
    try:
        n_backup = b.execute("SELECT COUNT(*) FROM jev_review_queue").fetchone()[0]
        integrity = b.execute("PRAGMA integrity_check").fetchone()[0]
    finally:
        b.close()
    s = sqlite3.connect("file:" + src_db.as_posix() + "?mode=ro", uri=True)
    try:
        n_src = s.execute("SELECT COUNT(*) FROM jev_review_queue").fetchone()[0]
    finally:
        s.close()
    if n_backup != n_src or str(integrity).lower() != "ok":
        raise RuntimeError("备份自检失败：backup_rows=%s src_rows=%s integrity=%s"
                           % (n_backup, n_src, integrity))
    return dest


def apply_plan(plan: dict, db_path=None, backup_dir=None,
               manifest_path=None) -> dict:
    db = Path(db_path or plan.get("db") or DEFAULT_DB)
    items = plan["items"]
    counts = plan["counts"]
    if counts["total"] != EXPECT_TOTAL:
        return {"ok": False, "error": "precheck_total_mismatch",
                "detail": "严格反向 %d 条 != 期望 %d" % (counts["total"], EXPECT_TOTAL)}
    if counts["pending"] != EXPECT_MANUAL or counts["deferred"] != EXPECT_DEFERRED:
        return {"ok": False, "error": "precheck_split_mismatch",
                "detail": "待裁 %d / 暂存 %d != 期望 %d / %d"
                          % (counts["pending"], counts["deferred"],
                             EXPECT_MANUAL, EXPECT_DEFERRED)}

    backup = _backup_db(db, backup_dir or DEFAULT_BACKUP_DIR)
    now = dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    con = sqlite3.connect(str(db.resolve()), timeout=30)
    con.row_factory = sqlite3.Row
    try:
        fp_before = _queue_fingerprint(con)
        con.execute("BEGIN IMMEDIATE")
        create_table(con)
        inserted = 0
        for it in items:
            cur = con.execute(
                "INSERT OR IGNORE INTO %s (id, class_code, class_reason, "
                "main_bias, remote_bias, llm_conf, title, stocks, main_reason, "
                "scope, status, queued_at, created_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)" % TABLE,
                (it["id"], it["class_code"], it["class_reason"], it["main_bias"],
                 it["remote_bias"], it["llm_conf"], it["title"], it["stocks"],
                 it["main_reason"], it["scope"], it["status"], now, now))
            inserted += int(cur.rowcount or 0)
        n_total = con.execute("SELECT COUNT(*) FROM %s" % TABLE).fetchone()[0]
        n_pending = con.execute(
            "SELECT COUNT(*) FROM %s WHERE status=?" % TABLE,
            (STATUS_PENDING,)).fetchone()[0]
        n_deferred = con.execute(
            "SELECT COUNT(*) FROM %s WHERE status=?" % TABLE,
            (STATUS_DEFERRED,)).fetchone()[0]
        fp_after = _queue_fingerprint(con)
        problems = []
        if n_total != EXPECT_TOTAL:
            problems.append("仲裁表总行数 %d != %d" % (n_total, EXPECT_TOTAL))
        if n_pending != EXPECT_MANUAL:
            problems.append("待人工 %d != %d" % (n_pending, EXPECT_MANUAL))
        if n_deferred != EXPECT_DEFERRED:
            problems.append("暂存 %d != %d" % (n_deferred, EXPECT_DEFERRED))
        if fp_before != fp_after:
            problems.append("主队列 jev_review_queue 被改动")
        if problems:
            con.rollback()
            return {"ok": False, "error": "verify_mismatch", "problems": problems,
                    "backup": str(backup), "inserted": inserted}
        con.commit()
    except Exception:
        try:
            con.rollback()
        except sqlite3.Error:
            pass
        raise
    finally:
        con.close()

    manifest = {
        "schema": "jev-manual-arbitration-manifest/v1",
        "rule_version": RULE_VERSION,
        "applied_at": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
        "db": str(db.resolve()), "backup": str(backup),
        "delivered": str(Path(plan.get("delivered") or DEFAULT_DELIVERED)),
        "counts": {**counts, "inserted": inserted, "table_total": n_total,
                   "table_pending": n_pending, "table_deferred": n_deferred},
        "policy": {
            "manual_classes": list(MANUAL_CLASSES),
            "rationale": "乙类 6 条是唯一「主源 reason 与标题事实相反」的硬证据；"
                         "甲/丙/丁 254 条以口径分歧为主，边际收益低，暂存",
        },
        "notes": [
            "只新增 jev_manual_arbitration 表；jev_review_queue 零改动（指纹校验）",
            "未写 news.jev 主源",
            "回滚：还原 backup（news.db.arb.bak-*）",
        ],
    }
    mp = Path(manifest_path) if manifest_path else (
        DEFAULT_MANIFEST_DIR / ("jev_manual_arbitration_%s.manifest.json"
                                % dt.datetime.now().strftime("%Y%m%d")))
    mp.parent.mkdir(parents=True, exist_ok=True)
    mp.write_text(json.dumps(manifest, ensure_ascii=False, indent=1),
                  encoding="utf-8")
    return {"ok": True, "applied": True, "backup": str(backup),
            "manifest": str(mp), "counts": manifest["counts"]}


def list_items(db_path=None, status=None, limit=50) -> list[dict]:
    con = _connect_ro(db_path or DEFAULT_DB)
    try:
        if not _table_exists(con):
            return []
        where, args = [], []
        if status:
            where.append("status=?")
            args.append(status)
        sql = ("SELECT id, class_code, main_bias, remote_bias, llm_conf, title, "
               "main_reason, status, arbitration, reviewer, reviewed_at, note "
               "FROM %s" % TABLE)
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY class_code, id LIMIT ?"
        args.append(int(limit))
        return [dict(r) for r in con.execute(sql, args)]
    finally:
        con.close()


def resolve_one(db_path, nid: str, arbitration: str, reviewer: str,
                note: str = "") -> dict:
    """人工裁决写入仲裁表（**不动主队列的机器复核结论**）。"""
    nid = str(nid or "").strip()
    arbitration = str(arbitration or "").strip().lower()
    reviewer = str(reviewer or "").strip()[:80]
    if not nid:
        raise ValueError("缺少 id")
    if arbitration not in ARBITRATIONS:
        raise ValueError("arbitration 必须是 %s" % "/".join(ARBITRATIONS))
    if not reviewer:
        raise ValueError("reviewer 必填")
    db = Path(db_path or DEFAULT_DB).resolve()
    con = sqlite3.connect(str(db), timeout=30)
    con.row_factory = sqlite3.Row
    try:
        if not _table_exists(con):
            return {"ok": False, "error": "table_missing"}
        row = con.execute("SELECT id, status FROM %s WHERE id=?" % TABLE,
                           (nid,)).fetchone()
        if not row:
            return {"ok": False, "error": "not_found", "id": nid}
        if row["status"] == STATUS_RESOLVED:
            return {"ok": False, "error": "already_resolved", "id": nid}
        stamp = dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        merged = str(note or "")[:400]
        cur = con.execute(
            "UPDATE %s SET status=?, arbitration=?, reviewer=?, reviewed_at=?, "
            "note=? WHERE id=? AND status<>?" % TABLE,
            (STATUS_RESOLVED, arbitration, reviewer, stamp, merged, nid,
             STATUS_RESOLVED))
        con.commit()
        if not cur.rowcount:
            return {"ok": False, "error": "update_failed", "id": nid}
        out = con.execute(
            "SELECT id, status, arbitration, reviewer, reviewed_at, note "
            "FROM %s WHERE id=?" % TABLE, (nid,)).fetchone()
    finally:
        con.close()
    return {"ok": True, "item": dict(out)}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=str(DEFAULT_DB))
    ap.add_argument("--delivered", default=str(DEFAULT_DELIVERED))
    ap.add_argument("--plan", action="store_true")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--status", default="")
    ap.add_argument("--resolve", default="")
    ap.add_argument("--arbitration", default="")
    ap.add_argument("--reviewer", default="")
    ap.add_argument("--note", default="")
    ap.add_argument("--limit", type=int, default=50)
    ap.add_argument("--backup-dir", default=str(DEFAULT_BACKUP_DIR))
    ap.add_argument("--manifest", default="")
    args = ap.parse_args(argv)

    if args.list:
        items = list_items(args.db, args.status or None, args.limit)
        print(json.dumps(items, ensure_ascii=False, indent=1))
        return 0
    if args.resolve:
        try:
            r = resolve_one(args.db, args.resolve, args.arbitration,
                            args.reviewer, args.note)
        except ValueError as exc:
            print(str(exc), file=sys.stderr)
            return 2
        print(json.dumps(r, ensure_ascii=False, indent=1))
        return 0 if r.get("ok") else 1

    plan = build_plan(args.db, args.delivered)
    plan["db"] = str(Path(args.db).resolve())
    plan["delivered"] = str(Path(args.delivered))
    c = plan["counts"]
    print("== 计划 ==")
    print("  严格反向总数 = %d" % c["total"])
    for k, v in sorted(c["by_class"].items()):
        print("    %-22s %d" % (k, v))
    print("  送人工复核（%s）= %d" % (",".join(MANUAL_CLASSES), c["pending"]))
    print("  暂存 = %d" % c["deferred"])
    if not args.apply:
        print("\n== dry-run（未写库）==")
        return 0
    result = apply_plan(plan, args.db, args.backup_dir,
                        args.manifest or None)
    print("\n== 执行结果 ==")
    print(json.dumps(result, ensure_ascii=False, indent=1))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
