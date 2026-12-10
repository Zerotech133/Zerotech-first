# -*- coding: utf-8 -*-
"""JEV 远端复核·下游可检索化（Q2 + R2 落地，2026-12-10 INTEL0 老田拍板）。

老田拍板（回显确认）：
  Q2：1,390 条 uncertain → note 追加可检索标记，**不改 decision**（改档属状态机变更）
  R2：jev_review_queue 加 direction_conflict 列（**纯加列，不改既有列，不动主源**）
  R1：修正 A-1 报告 §十 表述为「不可执行」（另由 deliverables 台账承载）

本脚本只做两件事，都是**可回滚的元数据增强**，不产生任何裁决：
  (1) 加列 direction_conflict INTEGER NOT NULL DEFAULT 0
      语义 = **跨批次判定中至少一次给出与主源相反方向**（宽口径 359 条）
      口径依据（实测）：
        严口径（分歧池重跑后仍相反） = 260  ≡ 末次相反口径 = 260
          → 这 260 条下游本来就能用 note.llm_bias vs bias 现算，新增列**零增量**
        宽口径（任一批次相反）       = 359
          → 比末次相反多 99 条（曾判相反、最后一次已转中性或转向），**这才是列的增量**
      说明：宽口径是严口径的超集（359 ⊃ 260），严口径的 260 条全部命中。
  (2) 给 decision='uncertain' 的行追加 note 标记
      uncertain=1 → 全部 1,390（老田诉求：这批可检索）
      flip=1      → 其中跨批次方向不一致的 1,389（远端自翻案 / 方向冲突）
      另有 1 条两批皆 error（无任何有效判定，不是翻案），已有 error= 标记，不加 flip

**红线**：
  - 不写 news.jev 主源（写前后校验 news 表 jev 列指纹不变）
  - 不改 decision / status / reviewer / reviewed_at / review_type（只加列 + 追加 note）
  - 不改既有列的语义，只新增一列
  - 不覆盖已有 note 内容，只在末尾追加（追加式，与 api_jev_review.reopen 现有行为一致）

**安全结构**（沿用 tools/jev_remote_writeback.py 已批准的先例）：
  dry-run 默认 → --apply 才写；写前 sqlite backup API 备份 + 自检；
  单事务；事务内三重校验（计数不变 + 标记数达标 + 主源指纹不变）；manifest 留痕；幂等可重跑。

用法：
  python tools/jev_remote_followup.py --plan
  python tools/jev_remote_followup.py --apply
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

RULE_VERSION = "jev-remote-followup/v1"
REVIEW_TYPE_COLUMN = "review_type"
REVIEW_TYPE_AI_REMOTE = "ai_remote_review"
DIRECTION_CONFLICT_COLUMN = "direction_conflict"
MARK_UNCERTAIN = "uncertain=1"
MARK_FLIP = "flip=1"
OPPOSITE = {"bull": "bear", "bear": "bull"}
MAX_NOTE = 500
# 老田 Q2 拍板对应的期望值（用于事务内校验；任一不符即回滚）
EXPECT_UNCERTAIN_TOTAL = 1390
EXPECT_FLIP_TOTAL = 1389
EXPECT_DIRECTION_CONFLICT = 359


# ---------------------------------------------------------------- 工具函数
def _connect_ro(db_path) -> sqlite3.Connection:
    p = Path(db_path).resolve()
    if not p.is_file():
        raise RuntimeError("news.db 不存在：%s" % p)
    con = sqlite3.connect("file:" + p.as_posix() + "?mode=ro", uri=True, timeout=20)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA query_only=ON")
    return con


def table_columns(con: sqlite3.Connection, table: str = "jev_review_queue"):
    try:
        return [str(r[1]) for r in con.execute("PRAGMA table_info(%s)" % table)]
    except sqlite3.Error:
        return []


def has_direction_conflict(con: sqlite3.Connection) -> bool:
    return DIRECTION_CONFLICT_COLUMN in table_columns(con)


def ensure_direction_conflict_column(con: sqlite3.Connection) -> bool:
    """幂等加列（与 ensure_review_type_column 同款结构）。返回 True=本次新增。"""
    if has_direction_conflict(con):
        return False
    con.execute("ALTER TABLE jev_review_queue ADD COLUMN %s INTEGER NOT NULL "
                "DEFAULT 0" % DIRECTION_CONFLICT_COLUMN)
    con.commit()
    return True


def load_delivered(delivered_dir) -> tuple[list[dict], dict]:
    d = Path(delivered_dir)
    meta = {"dir": str(d), "exists": d.is_dir(), "files": 0, "lines": 0,
            "bad_lines": 0}
    rows: list[dict] = []
    if not d.is_dir():
        return rows, meta
    for fp in sorted(d.glob("*.done.jsonl")):
        meta["files"] += 1
        try:
            text = fp.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for line in text.splitlines():
            if not line.strip():
                continue
            meta["lines"] += 1
            try:
                row = json.loads(line)
            except ValueError:
                meta["bad_lines"] += 1
                continue
            if not isinstance(row, dict) or not str(row.get("id") or "").strip():
                meta["bad_lines"] += 1
                continue
            rows.append(row)
    return rows, meta


def _valid(row: dict) -> bool:
    return (str(row.get("judge") or "") == "ok"
            and row.get("agree") is not None)


def opposite_of(bias: str) -> str:
    return OPPOSITE.get(str(bias or ""), "")


def analyze(rows: list[dict], db_path) -> dict:
    """真源重算 → 每个 id 的标记决策（独立于库内字段，不读产物自证）。"""
    judged: dict[str, list[dict]] = {}
    for r in rows:
        if not _valid(r):
            continue
        judged.setdefault(str(r.get("id")), []).append(r)

    con = _connect_ro(db_path)
    try:
        db_rows = con.execute(
            "SELECT id, decision, bias, note, %s FROM jev_review_queue "
            "WHERE %s=?" % (REVIEW_TYPE_COLUMN, REVIEW_TYPE_COLUMN),
            (REVIEW_TYPE_AI_REMOTE,)).fetchall()
    finally:
        con.close()

    items = []
    stats = {"remote_rows": len(db_rows), "uncertain": 0,
             "conflict_dirs": 0, "flip": 0, "uncertain_marked": 0,
             "flip_marked": 0, "direction_conflict_ids": 0,
             "note_missing_uncertain": 0, "note_missing_flip": 0,
             "note_over_limit": 0}
    for r in db_rows:
        rid = str(r["id"])
        bias = str(r["bias"] or "")
        opp = opposite_of(bias)
        oks = judged.get(rid, [])
        biases = {str(x.get("llm_bias") or "") for x in oks}
        biases.discard("")
        # 方向冲突：跨批次出现过与主源相反的方向
        dc = bool(opp) and opp in biases
        # 远端自翻案：跨批次给出了**不同**方向（flip=1）
        flip = len(biases) > 1
        note = str(r["note"] or "")
        has_unc = (";%s" % MARK_UNCERTAIN) in (";" + note)
        has_flip = (";%s" % MARK_FLIP) in (";" + note)
        if dc:
            stats["direction_conflict_ids"] += 1
        if flip:
            stats["flip"] += 1
        if str(r["decision"]) == "uncertain":
            stats["uncertain"] += 1
            if not has_unc:
                stats["note_missing_uncertain"] += 1
            if flip and not has_flip:
                stats["note_missing_flip"] += 1
            new_note = note
            if not has_unc:
                new_note = (new_note + ";" + MARK_UNCERTAIN).lstrip(";")
            if flip and not has_flip:
                new_note = (new_note + ";" + MARK_FLIP).lstrip(";")
            if len(new_note) > MAX_NOTE:
                stats["note_over_limit"] += 1
                new_note = new_note[:MAX_NOTE]
            items.append({"id": rid, "decision": str(r["decision"]),
                          "bias": bias, "note": new_note,
                          "direction_conflict": 1 if dc else 0,
                          "mark_changed": new_note != note,
                          "needs_flip": flip})
        else:
            items.append({"id": rid, "decision": str(r["decision"]),
                          "bias": bias, "note": note,
                          "direction_conflict": 1 if dc else 0,
                          "mark_changed": False, "needs_flip": False})
    stats["uncertain_marked"] = sum(
        1 for it in items if (";%s" % MARK_UNCERTAIN) in (";" + it["note"]))
    stats["flip_marked"] = sum(
        1 for it in items if (";%s" % MARK_FLIP) in (";" + it["note"]))
    return {"items": items, "stats": stats}


def _backup_db(db_path, backup_dir=None) -> Path:
    """sqlite backup API 备份 + 自检（行数一致 + integrity ok）。"""
    src_db = Path(db_path).resolve()
    d = Path(backup_dir or DEFAULT_BACKUP_DIR)
    d.mkdir(parents=True, exist_ok=True)
    dest = d / ("news.db.followup.bak-%s"
                % dt.datetime.now().strftime("%Y%m%d-%H%M%S"))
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


def _news_fingerprint(con: sqlite3.Connection) -> tuple:
    """news 表 jev 列指纹（行数 + 内容 sha256）——主源零改动判据。"""
    h = hashlib.sha256()
    n = 0
    for (jev,) in con.execute("SELECT jev FROM news WHERE jev IS NOT NULL"):
        n += 1
        h.update(str(jev).encode("utf-8", "replace"))
        h.update(b"\x00")
    return (n, h.hexdigest())


def _decision_status_counts(con: sqlite3.Connection) -> dict:
    out = {}
    for st, dec, rt, n in con.execute(
            "SELECT status, decision, COALESCE(%s,''), COUNT(*) "
            "FROM jev_review_queue GROUP BY status, decision, COALESCE(%s,'')"
            % (REVIEW_TYPE_COLUMN, REVIEW_TYPE_COLUMN)):
        out["%s|%s|%s" % (st, dec, rt)] = n
    return out


def apply_plan(plan: dict, db_path=None, backup_dir=None,
               manifest_path=None) -> dict:
    db = Path(db_path or plan.get("db") or DEFAULT_DB)
    items = plan["items"]
    stats = plan["stats"]
    note_targets = [it for it in items if it["mark_changed"]]
    dc_targets = [it for it in items if it["direction_conflict"] == 1]

    if not note_targets and not dc_targets:
        return {"ok": True, "applied": False, "reason": "already_applied",
                "counts": stats, "backup": None, "manifest": None}

    backup = _backup_db(db, backup_dir or DEFAULT_BACKUP_DIR)
    con = sqlite3.connect(str(db.resolve()), timeout=30)
    con.row_factory = sqlite3.Row
    added_col = False
    try:
        added_col = ensure_direction_conflict_column(con)
        fp_before = _news_fingerprint(con)
        cnt_before = _decision_status_counts(con)

        con.execute("BEGIN IMMEDIATE")
        note_written = 0
        for it in note_targets:
            cur = con.execute(
                "UPDATE jev_review_queue SET note=? WHERE id=? "
                "AND decision='uncertain'", (it["note"], it["id"]))
            note_written += int(cur.rowcount or 0)
        dc_written = 0
        for it in dc_targets:
            # 只计真正变更的行：值已为 1 时不改（幂等重跑 rowcount=0）
            cur = con.execute(
                "UPDATE jev_review_queue SET %s=1 WHERE id=? AND %s=? "
                "AND COALESCE(%s,0)<>1"
                % (DIRECTION_CONFLICT_COLUMN, REVIEW_TYPE_COLUMN,
                   DIRECTION_CONFLICT_COLUMN),
                (it["id"], REVIEW_TYPE_AI_REMOTE))
            dc_written += int(cur.rowcount or 0)
        # 显式把非冲突行置 0（默认值已是 0，显式写保证幂等重跑后一致）
        non_dc = [it["id"] for it in items if it["direction_conflict"] == 0]
        for i in range(0, len(non_dc), 400):
            part = non_dc[i:i + 400]
            ph = ",".join("?" * len(part))
            con.execute(
                "UPDATE jev_review_queue SET %s=0 WHERE id IN (%s) "
                "AND %s=?" % (DIRECTION_CONFLICT_COLUMN, ph,
                              REVIEW_TYPE_COLUMN),
                part + [REVIEW_TYPE_AI_REMOTE])

        cnt_after = _decision_status_counts(con)
        fp_after = _news_fingerprint(con)
        unc_marked = con.execute(
            "SELECT COUNT(*) FROM jev_review_queue WHERE %s=? "
            "AND decision='uncertain' AND note LIKE ?"
            % REVIEW_TYPE_COLUMN,
            (REVIEW_TYPE_AI_REMOTE, "%%" + MARK_UNCERTAIN + "%%")).fetchone()[0]
        flip_marked = con.execute(
            "SELECT COUNT(*) FROM jev_review_queue WHERE %s=? "
            "AND note LIKE ?" % REVIEW_TYPE_COLUMN,
            (REVIEW_TYPE_AI_REMOTE, "%%" + MARK_FLIP + "%%")).fetchone()[0]
        dc_total = con.execute(
            "SELECT COUNT(*) FROM jev_review_queue WHERE %s=? AND %s=1"
            % (REVIEW_TYPE_COLUMN, DIRECTION_CONFLICT_COLUMN),
            (REVIEW_TYPE_AI_REMOTE,)).fetchone()[0]

        problems = []
        if cnt_before != cnt_after:
            problems.append("status/decision/review_type 分档被改动")
        if fp_before != fp_after:
            problems.append("news 主源指纹变化")
        if note_written != len(note_targets):
            problems.append("note 写入数不符 %s != %s"
                            % (note_written, len(note_targets)))
        if unc_marked != EXPECT_UNCERTAIN_TOTAL:
            problems.append("uncertain=1 标记数 %s != %s"
                            % (unc_marked, EXPECT_UNCERTAIN_TOTAL))
        if flip_marked != EXPECT_FLIP_TOTAL:
            problems.append("flip=1 标记数 %s != %s"
                            % (flip_marked, EXPECT_FLIP_TOTAL))
        if dc_total != EXPECT_DIRECTION_CONFLICT:
            problems.append("direction_conflict 计数 %s != %s"
                            % (dc_total, EXPECT_DIRECTION_CONFLICT))
        if problems:
            con.rollback()
            return {"ok": False, "error": "verify_mismatch",
                    "problems": problems, "backup": str(backup),
                    "note_written": note_written, "dc_written": dc_written,
                    "unc_marked": unc_marked, "flip_marked": flip_marked,
                    "dc_total": dc_total}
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
        "schema": "jev-remote-followup-manifest/v1",
        "rule_version": RULE_VERSION,
        "applied_at": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
        "db": str(db.resolve()), "backup": str(backup),
        "delivered": plan.get("delivered"),
        "direction_conflict_column_added": bool(added_col),
        "caliber": {
            "column": "跨批次判定中至少一次给出与主源相反方向（宽口径）",
            "strict_note": "严口径（分歧池重跑后仍相反）=260，与末次相反口径等价，"
                           "下游可用 note.llm_bias vs bias 现算",
            "wide_total": EXPECT_DIRECTION_CONFLICT,
            "strict_total": 260,
        },
        "counts": {**stats, "note_written": note_written, "dc_written": dc_written,
                   "uncertain_marked_total": unc_marked,
                   "flip_marked_total": flip_marked,
                   "direction_conflict_total": dc_total},
        "notes": [
            "只加列 + 追加 note 标记；未改 decision/status/reviewer/review_type",
            "未写 news.jev 主源（写前后 news 指纹一致）",
            "回滚：还原 backup（news.db.followup.bak-*）",
        ],
    }
    mp = Path(manifest_path) if manifest_path else (
        DEFAULT_MANIFEST_DIR / ("jev_remote_followup_%s.manifest.json"
                                % dt.datetime.now().strftime("%Y%m%d")))
    mp.parent.mkdir(parents=True, exist_ok=True)
    mp.write_text(json.dumps(manifest, ensure_ascii=False, indent=1),
                  encoding="utf-8")
    return {"ok": True, "applied": True, "backup": str(backup),
            "manifest": str(mp), "counts": manifest["counts"]}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=str(DEFAULT_DB))
    ap.add_argument("--delivered", default=str(DEFAULT_DELIVERED))
    ap.add_argument("--plan", action="store_true", help="只读计划（默认行为）")
    ap.add_argument("--apply", action="store_true", help="实际写库")
    ap.add_argument("--backup-dir", default=str(DEFAULT_BACKUP_DIR))
    ap.add_argument("--manifest", default="")
    args = ap.parse_args(argv)

    rows, meta = load_delivered(args.delivered)
    if not meta["exists"]:
        print("delivered 目录不存在：%s" % meta["dir"], file=sys.stderr)
        return 2
    if not rows:
        print("delivered 无有效行", file=sys.stderr)
        return 2
    plan = analyze(rows, args.db)
    plan["delivered"] = meta
    plan["db"] = str(Path(args.db).resolve())
    plan["rule_version"] = RULE_VERSION
    s = plan["stats"]
    print("== 计划 ==")
    print("  delivered: files=%d lines=%d bad=%d"
          % (meta["files"], meta["lines"], meta["bad_lines"]))
    print("  库内 remote 行 = %d，uncertain = %d"
          % (s["remote_rows"], s["uncertain"]))
    print("  需追加 uncertain=1 = %d" % s["note_missing_uncertain"])
    print("  需追加 flip=1      = %d" % s["note_missing_flip"])
    print("  direction_conflict 命中 = %d" % s["direction_conflict_ids"])
    if not args.apply:
        print("\n== dry-run（未写库）==")
        print(json.dumps(s, ensure_ascii=False, indent=1))
        return 0
    result = apply_plan(plan, args.db, args.backup_dir,
                        args.manifest or None)
    print("\n== 执行结果 ==")
    print(json.dumps(result, ensure_ascii=False, indent=1))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
