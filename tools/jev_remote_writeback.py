# -*- coding: utf-8 -*-
"""JEV 远端复核结果回写器（INTEL0 · A-1 闭环，2026-12-10）。

背景：`tools/jev_remote_pipeline.py` 的 export→push→pull→report 链条已把 10,425 条
远端 DeepSeek-R1 判定结果拉回本地 `work/jev_remote/delivered/*.done.jsonl`，
但链条**没有「回写」这一步**——结论全躺在文件里，`news.db.jev_review_queue`
一条未变。本工具补上这最后一步接线。

口径（对齐先例 `tools/intel_ai_first_pass.py`，2026-10-31 已批准做法）：
  - 目标表 `news.db.jev_review_queue`，**只写 status/decision/reviewer/reviewed_at/
    note/review_type 六列**；绝不写 `news.jev`（不自动回写主源）。
  - 目标态：`unreviewed_legacy` → `resolved`（这批是归档态里的历史堆积，
    远端复核已给出结论，属"已完成复核"）。
  - **独立 review_type 档 `ai_remote_review`**：既不冒充人工（human），
    也不混入 `ai_first_pass`（那是 N1-AI 初筛档，来源不同）。
  - **reviewer 实名登记**：`INTEL0-remote:R1-32B@10.8.0.5`——按「双模型对照降级档」
    C1 条要求，实调模型实名登记，不冒充 N1-AI / 人工。
  - decision 映射：agree=True → correct；agree=False → wrong；
    同一 id 多次判定**自相矛盾** → uncertain（不静默取最后一条）。
  - 错误行（judge=error）→ uncertain，并在 note 显式记 error 原因。

安全纪律（照先例）：
  - 默认 dry-run（只读 DB、不写文件）；`--apply` 才落盘；
  - `--apply` 前用 sqlite backup API 做一致性备份，备份自检行数 + integrity_check，
    失败即中止；
  - 单事务：只 UPDATE `status='unreviewed_legacy'` 的行，不覆盖其他状态；
    事务内校验「写入数 == legacy 减少数 == 新增 resolved 数」，不符即 rollback；
  - 写后落 manifest（计数/映射/备份路径/id 指纹/回滚指引）；
  - 幂等：已 resolved 的 id 不再重复写（同 id 二次执行 written=0）。

用法：
    python tools/jev_remote_writeback.py --dry-run
    python tools/jev_remote_writeback.py --json
    python tools/jev_remote_writeback.py --apply
    python tools/jev_remote_writeback.py --apply --backup-dir C:\\Temp
退出码：0=成功（含 no-op / dry-run）；1=参数/数据错误；2=备份或写库失败。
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

RULE_VERSION = "jev-remote-writeback/v1"
LEGACY_STATUS = "unreviewed_legacy"
RESOLVED_STATUS = "resolved"
REVIEW_TYPE_COLUMN = "review_type"
REVIEW_TYPE_HUMAN = "human"
REVIEW_TYPE_AI_FIRST_PASS = "ai_first_pass"
REVIEW_TYPE_AI_REMOTE = "ai_remote_review"
REVIEWER = "INTEL0-remote:R1-32B@10.8.0.5"
REMOTE_MODEL = "hengwen/DeepSeek-R1-Distill-Qwen-32B:q4_k_m"
DECISIONS = ("correct", "wrong", "uncertain")
MAX_NOTE = 500


# ---------------------------------------------------------------- 工具函数
def _connect_ro(db_path) -> sqlite3.Connection:
    p = Path(db_path).resolve()
    if not p.is_file():
        raise RuntimeError("news.db 不存在：%s" % p)
    con = sqlite3.connect("file:" + p.as_posix() + "?mode=ro", uri=True, timeout=20)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA query_only=ON")
    return con


def has_review_type(con: sqlite3.Connection) -> bool:
    try:
        cols = [str(r[1]) for r in con.execute(
            "PRAGMA table_info(jev_review_queue)")]
    except sqlite3.Error:
        return False
    return REVIEW_TYPE_COLUMN in cols


def ensure_review_type_column(con: sqlite3.Connection) -> bool:
    """幂等补列（与 tools/intel_ai_first_pass.py 同 SQL）。"""
    if has_review_type(con):
        return False
    con.execute("ALTER TABLE jev_review_queue ADD COLUMN %s TEXT NOT NULL "
                "DEFAULT ''" % REVIEW_TYPE_COLUMN)
    con.commit()
    return True


def load_delivered(delivered_dir) -> tuple[list[dict], dict]:
    """读全部 *.done.jsonl → (原始行, 元信息)。坏行 fail-visible 不静默丢。"""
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


def _judged_key(row: dict) -> str:
    """判定时序键。缺失时用空串（排最后，但由冲突逻辑兜住）。"""
    return str(row.get("judged_at") or "")


def aggregate(rows: list[dict]) -> tuple[dict, dict]:
    """同 id 聚合 → ({id: 结论}, 统计)。

    聚合口径（防"静默取最后一条"）：
      - 同一 id 的多条判定，**只统计 judge='ok' 且 agree 非 None** 的有效判定；
      - 这些有效判定的 agree 一致 → 用该结论；
      - 不一致（模型自相矛盾）→ uncertain，且在 note 标记冲突条数；
      - 无有效判定（全部 judge='error'）→ uncertain + error 原因；
      - 判定的 original_jev 与库内不一致时以库内为准，不改 original_jev。
    """
    by_id: dict[str, list[dict]] = {}
    stats = {"rows_total": len(rows), "ids_total": 0, "ids_multi": 0,
             "judge_ok": 0, "judge_error": 0, "judge_other": 0,
             "ids_conflict": 0, "ids_no_valid": 0}
    for row in rows:
        rid = str(row.get("id") or "").strip()
        if not rid:
            continue
        by_id.setdefault(rid, []).append(row)
    stats["ids_total"] = len(by_id)
    out: dict[str, dict] = {}
    for rid, group in by_id.items():
        if len(group) > 1:
            stats["ids_multi"] += 1
        oks = []
        errors = []
        for row in group:
            judge = str(row.get("judge") or "")
            if judge == "ok":
                stats["judge_ok"] += 1
                agree = row.get("agree")
                if agree is None:
                    continue
                oks.append(row)
            elif judge == "error":
                stats["judge_error"] += 1
                errors.append(row)
            else:
                stats["judge_other"] += 1
        agrees = {bool(r.get("agree")) for r in oks}
        if not oks:
            stats["ids_no_valid"] += 1
            err = str(errors[0].get("error") or "") if errors else "no_valid_judge"
            out[rid] = {"decision": "uncertain", "conflict": False,
                        "n_judgments": len(group), "n_valid": 0,
                        "error": err[:120], "agree": None,
                        "llm_bias": str(oks[0].get("llm_bias") or "") if oks else "",
                        "judged_at": _judged_key(group[-1])}
            continue
        # 取判定时序最后的一条有效判定作为代表
        last = sorted(oks, key=_judged_key)[-1]
        if len(agrees) > 1:
            stats["ids_conflict"] += 1
            out[rid] = {"decision": "uncertain", "conflict": True,
                        "n_judgments": len(group), "n_valid": len(oks),
                        "error": "", "agree": None,
                        "llm_bias": str(last.get("llm_bias") or ""),
                        "judged_at": _judged_key(last)}
            continue
        agree = bool(last.get("agree"))
        out[rid] = {"decision": "correct" if agree else "wrong",
                    "conflict": False, "n_judgments": len(group),
                    "n_valid": len(oks), "error": "",
                    "agree": agree,
                    "llm_bias": str(last.get("llm_bias") or ""),
                    "judged_at": _judged_key(last)}
    return out, stats


def _note_for(rid: str, info: dict) -> str:
    """note：来源 + 依据 + 判定次数 + 冲突/错误标记（≤500 字）。"""
    parts = ["ai_remote_review:%s" % REVIEWER,
             "model=%s" % REMOTE_MODEL,
             "n=%d" % int(info.get("n_valid") or 0)]
    if info.get("conflict"):
        parts.append("conflict=1")
    if info.get("error"):
        parts.append("error=%s" % str(info["error"])[:80])
    if info.get("llm_bias"):
        parts.append("llm_bias=%s" % info["llm_bias"][:20])
    if info.get("judged_at"):
        parts.append("judged_at=%s" % info["judged_at"][:30])
    return ";".join(parts)[:MAX_NOTE]


def build_plan(db_path=None, delivered_dir=None) -> dict:
    """只读计划：delivered 聚合 ↔ DB 状态交集（不写库/不写文件）。"""
    db = Path(db_path or DEFAULT_DB)
    rows, meta = load_delivered(delivered_dir or DEFAULT_DELIVERED)
    if not meta["exists"]:
        raise RuntimeError("delivered 目录不存在：%s" % meta["dir"])
    if not rows:
        raise RuntimeError("delivered 无有效判定行（bad_lines=%s）：%s"
                           % (meta["bad_lines"], meta["dir"]))
    agg, stats = aggregate(rows)

    con = _connect_ro(db)
    try:
        status_map: dict[str, str] = {}
        ids = list(agg.keys())
        chunk = 400
        for i in range(0, len(ids), chunk):
            part = ids[i:i + chunk]
            ph = ",".join("?" * len(part))
            for row in con.execute(
                    "SELECT id, status FROM jev_review_queue WHERE id IN (%s)"
                    % ph, part):
                status_map[str(row["id"])] = str(row["status"])
        total = con.execute("SELECT COUNT(*) FROM jev_review_queue").fetchone()[0]
        state = {r[0]: r[1] for r in con.execute(
            "SELECT status, COUNT(*) FROM jev_review_queue GROUP BY status")}
        rt_present = has_review_type(con)
    finally:
        con.close()

    items = []
    counts = {"agg_ids": len(agg), "writable": 0, "skipped_non_legacy": 0,
              "missing_in_db": 0, "decisions_all": {d: 0 for d in DECISIONS},
              "decisions_writable": {d: 0 for d in DECISIONS},
              "status_seen": {}, "conflict_ids": 0, "no_valid_ids": 0}
    for rid, info in sorted(agg.items()):
        st = status_map.get(rid, "missing")
        counts["status_seen"][st] = counts["status_seen"].get(st, 0) + 1
        decision = info["decision"]
        counts["decisions_all"][decision] += 1
        if info["conflict"]:
            counts["conflict_ids"] += 1
        if not info["n_valid"]:
            counts["no_valid_ids"] += 1
        writable = st == LEGACY_STATUS
        if writable:
            counts["writable"] += 1
            counts["decisions_writable"][decision] += 1
        elif st == "missing":
            counts["missing_in_db"] += 1
        else:
            counts["skipped_non_legacy"] += 1
        items.append({"id": rid, "status_in_db": st, "writable": writable,
                      "decision": decision, "conflict": info["conflict"],
                      "n_judgments": info["n_judgments"],
                      "n_valid": info["n_valid"],
                      "note": _note_for(rid, info)})
    return {
        "ok": True, "rule_version": RULE_VERSION,
        "db": str(db.resolve()), "delivered": meta,
        "aggregate_stats": stats, "review_type_column": rt_present,
        "total_rows": total, "status_counts": state,
        "counts": counts, "items": items, "db_written": False,
        "notes": [
            "远端复核≠人工复核：review_type=ai_remote_review、reviewer 实名登记",
            "同 id 判定自相矛盾 → uncertain，不静默取最后一条",
            "只写 status/decision/reviewer/reviewed_at/note/review_type；不写 news.jev",
        ],
    }


def _backup_db(db_path, backup_dir) -> Path:
    src = sqlite3.connect(str(Path(db_path).resolve()), timeout=30)
    bdir = Path(backup_dir)
    bdir.mkdir(parents=True, exist_ok=True)
    dest = bdir / ("news.db.remote_wb.bak-%s"
                   % dt.datetime.now().strftime("%Y%m%d-%H%M%S"))
    if dest.exists():
        raise RuntimeError("备份文件已存在：%s" % dest)
    dst = sqlite3.connect(str(dest))
    try:
        src.backup(dst)
        dst.commit()
    finally:
        dst.close()
        src.close()
    b = sqlite3.connect("file:" + dest.resolve().as_posix() + "?mode=ro", uri=True)
    try:
        n_backup = b.execute("SELECT COUNT(*) FROM jev_review_queue").fetchone()[0]
        integrity = b.execute("PRAGMA integrity_check").fetchone()[0]
    finally:
        b.close()
    s = sqlite3.connect("file:" + Path(db_path).resolve().as_posix() + "?mode=ro",
                        uri=True)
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
    """执行：备份 → 单事务写远端复核结论（仅 unreviewed_legacy）→ manifest。"""
    db = Path(db_path or plan.get("db") or DEFAULT_DB)
    writable = [x for x in plan["items"] if x["writable"]]
    if not writable:
        return {"ok": True, "applied": False, "written": 0,
                "reason": "no_writable_legacy", "counts": plan["counts"],
                "backup": None, "manifest": None}
    backup = _backup_db(db, backup_dir or DEFAULT_BACKUP_DIR)
    con = sqlite3.connect(str(db.resolve()), timeout=30)
    con.row_factory = sqlite3.Row
    added_col = False
    try:
        added_col = ensure_review_type_column(con)
        legacy_before = con.execute(
            "SELECT COUNT(*) FROM jev_review_queue WHERE status=?",
            (LEGACY_STATUS,)).fetchone()[0]
        remote_before = con.execute(
            "SELECT COUNT(*) FROM jev_review_queue WHERE status=? AND %s=?"
            % REVIEW_TYPE_COLUMN,
            (RESOLVED_STATUS, REVIEW_TYPE_AI_REMOTE)).fetchone()[0]
        con.execute("BEGIN IMMEDIATE")
        written = 0
        applied_ids: list[str] = []
        for it in writable:
            cur = con.execute(
                "UPDATE jev_review_queue SET status=?, decision=?, reviewer=?, "
                "reviewed_at=datetime('now','localtime'), note=?, %s=? "
                "WHERE id=? AND status=?" % REVIEW_TYPE_COLUMN,
                (RESOLVED_STATUS, it["decision"], REVIEWER, it["note"],
                 REVIEW_TYPE_AI_REMOTE, it["id"], LEGACY_STATUS))
            if cur.rowcount:
                written += 1
                applied_ids.append(it["id"])
        legacy_after = con.execute(
            "SELECT COUNT(*) FROM jev_review_queue WHERE status=?",
            (LEGACY_STATUS,)).fetchone()[0]
        remote_after = con.execute(
            "SELECT COUNT(*) FROM jev_review_queue WHERE status=? AND %s=?"
            % REVIEW_TYPE_COLUMN,
            (RESOLVED_STATUS, REVIEW_TYPE_AI_REMOTE)).fetchone()[0]
        expected = len(writable)
        if (written != expected or legacy_before - legacy_after != written
                or remote_after - remote_before != written):
            con.rollback()
            return {"ok": False, "error": "verify_mismatch",
                    "backup": str(backup), "written": written,
                    "expected": expected, "legacy_before": legacy_before,
                    "legacy_after": legacy_after, "remote_before": remote_before,
                    "remote_after": remote_after}
        con.commit()
    except Exception:
        try:
            con.rollback()
        except sqlite3.Error:
            pass
        raise
    finally:
        con.close()
    con = sqlite3.connect("file:" + db.resolve().as_posix() + "?mode=ro", uri=True)
    try:
        post = {r[0]: r[1] for r in con.execute(
            "SELECT status, COUNT(*) FROM jev_review_queue GROUP BY status")}
        post_remote = con.execute(
            "SELECT COUNT(*) FROM jev_review_queue WHERE status=? AND %s=?"
            % REVIEW_TYPE_COLUMN,
            (RESOLVED_STATUS, REVIEW_TYPE_AI_REMOTE)).fetchone()[0]
    finally:
        con.close()
    manifest = {
        "schema": "jev-remote-writeback-manifest/v1",
        "rule_version": plan.get("rule_version"),
        "applied_at": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
        "db": str(db.resolve()), "backup": str(backup),
        "delivered": plan.get("delivered"), "aggregate_stats": plan.get("aggregate_stats"),
        "reviewer": REVIEWER, "remote_model": REMOTE_MODEL,
        "review_type": REVIEW_TYPE_AI_REMOTE,
        "review_type_column_added": bool(added_col),
        "counts": {**plan.get("counts", {}), "written": written,
                   "legacy_before": legacy_before, "legacy_after": legacy_after},
        "applied_ids_count": len(applied_ids),
        "applied_ids_sha256": hashlib.sha256(
            "\n".join(sorted(applied_ids)).encode("utf-8")).hexdigest(),
        "post_state": {"status_counts": post, "resolved_ai_remote_review": post_remote},
        "notes": [
            "远端复核（ai_remote_review）≠人工复核；未改 news.jev 主源",
            "回滚：还原 backup（news.db.remote_wb.bak-*）",
        ],
    }
    mp = Path(manifest_path) if manifest_path else (
        DEFAULT_MANIFEST_DIR / ("jev_remote_writeback_%s.manifest.json"
                                % dt.datetime.now().strftime("%Y%m%d")))
    mp.parent.mkdir(parents=True, exist_ok=True)
    mp.write_text(json.dumps(manifest, ensure_ascii=False, indent=1),
                  encoding="utf-8")
    return {"ok": True, "applied": True, "written": written,
            "backup": str(backup), "manifest": str(mp),
            "legacy_after": legacy_after,
            "resolved_ai_remote_review": post_remote, "post_state": post}


def _fmt(plan: dict, applied=None) -> str:
    c = plan["counts"]
    s = plan["aggregate_stats"]
    lines = [
        "[%s] %s" % ("APPLY" if applied else "DRY-RUN", plan["rule_version"]),
        "db=%s" % plan["db"],
        "delivered=%s files=%s lines=%s bad=%s" % (
            plan["delivered"]["dir"], plan["delivered"]["files"],
            plan["delivered"]["lines"], plan["delivered"]["bad_lines"]),
        "聚合：rows=%s ids=%s 多判定ids=%s 冲突ids=%s 无有效ids=%s" % (
            s["rows_total"], s["ids_total"], s["ids_multi"], s["ids_conflict"],
            s["ids_no_valid"]),
        "库现状：total=%s legacy=%s resolved=%s pending=%s" % (
            plan["total_rows"], plan["status_counts"].get(LEGACY_STATUS),
            plan["status_counts"].get(RESOLVED_STATUS),
            plan["status_counts"].get("pending")),
        "可写（legacy）=%s 跳过非legacy=%s 库中缺失=%s" % (
            c["writable"], c["skipped_non_legacy"], c["missing_in_db"]),
        "映射（可写）：correct=%s wrong=%s uncertain=%s" % (
            c["decisions_writable"]["correct"], c["decisions_writable"]["wrong"],
            c["decisions_writable"]["uncertain"]),
    ]
    if applied:
        lines += [
            "apply：written=%s legacy_after=%s resolved_ai_remote=%s" % (
                applied.get("written"), applied.get("legacy_after"),
                applied.get("resolved_ai_remote_review")),
            "备份：%s" % applied.get("backup"),
            "manifest：%s" % applied.get("manifest"),
        ]
    for it in plan["items"][:5]:
        lines.append("  %-9s %-28s status=%-18s n=%s conflict=%s" % (
            it["decision"], it["id"], it["status_in_db"], it["n_valid"],
            it["conflict"]))
    return "\n".join(lines)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=str(DEFAULT_DB))
    ap.add_argument("--delivered-dir", default=str(DEFAULT_DELIVERED))
    ap.add_argument("--backup-dir", default=str(DEFAULT_BACKUP_DIR))
    ap.add_argument("--manifest", default="")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--apply", action="store_true")
    args = ap.parse_args(argv)
    if args.apply and args.dry_run:
        print("--apply 与 --dry-run 互斥", file=sys.stderr)
        return 1
    try:
        plan = build_plan(db_path=args.db, delivered_dir=args.delivered_dir)
    except (RuntimeError, ValueError, sqlite3.Error) as exc:
        print("构建计划失败：%s" % exc, file=sys.stderr)
        return 1
    applied = None
    if args.apply:
        try:
            applied = apply_plan(plan, db_path=args.db,
                                 backup_dir=args.backup_dir,
                                 manifest_path=args.manifest or None)
        except (RuntimeError, sqlite3.Error, OSError) as exc:
            print("写库失败：%s" % exc, file=sys.stderr)
            return 2
        if not applied.get("ok"):
            print(json.dumps(applied, ensure_ascii=False, indent=1), file=sys.stderr)
            return 2
    if args.json:
        print(json.dumps({**plan, "applied": applied}, ensure_ascii=False, indent=1))
    else:
        print(_fmt(plan, applied))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
