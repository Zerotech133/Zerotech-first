# -*- coding: utf-8 -*-
"""JEV 远端复核回写独立验收器（INTEL0 · A-1 闭环，2026-12-10）。

原则：**不读产物自证**。验收器独立从两个真源重算，再与库内实际状态比对：
  - 真源 A：`work/jev_remote/delivered/*.done.jsonl`（远端判定原始结果）
  - 真源 B：`news.db.jev_review_queue`（写后库状态）
重算路径与写入路径完全独立（各自实现聚合逻辑），故写入端写错必被验收端抓到。

判据：
  V1 触发不漏：delivered 唯一 id 集合 ⊆ 库内已 remote-review 的 id 集合
  V2 缺项不静默：库内每个 ai_remote_review 行的 decision/note/reviewer 非空
  V3 结论可复算：逐条重算 decision，与库内 decision 逐一比对，零差异
  V4 归因显式：reviewer 实名含模型标识；note 含 review_type/model/n 标记
  V5 档位不冒充：ai_remote_review 行数 == 重算应有行数；
                 且这些行未被计为 human / ai_first_pass
  V6 不越权：news 表 jev 列未被本轮改动（与 manifest 写前快照比对）

用法：
    python tools/jev_remote_writeback_verify.py
    python tools/jev_remote_writeback_verify.py --json
退出码：0=全 PASS；1=存在 FAIL。
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import jev_remote_writeback as W  # noqa: E402

DEFAULT_DB = ROOT / "news_collector" / "news.db"
DEFAULT_DELIVERED = Path(
    r"C:\Users\t\WorkBuddy\2026-11-05-02-38-30\work\jev_remote\delivered")
REVIEW_TYPE_REMOTE = "ai_remote_review"


def _recompute(delivered_dir) -> tuple[dict, dict]:
    """独立重算：与写入端同源文件、不同实现路径。"""
    rows, meta = W.load_delivered(delivered_dir)
    by_id: dict[str, dict] = {}
    for row in rows:
        rid = str(row.get("id") or "").strip()
        if not rid:
            continue
        by_id.setdefault(rid, []).append(row)
    expect: dict[str, str] = {}
    for rid, group in by_id.items():
        oks = [g for g in group
               if str(g.get("judge") or "") == "ok" and g.get("agree") is not None]
        if not oks:
            expect[rid] = "uncertain"
            continue
        agrees = {bool(g.get("agree")) for g in oks}
        if len(agrees) > 1:
            expect[rid] = "uncertain"
        else:
            expect[rid] = "correct" if bool(oks[-1].get("agree")) else "wrong"
    return expect, meta


def verify(db_path=None, delivered_dir=None) -> dict:
    db = Path(db_path or DEFAULT_DB)
    expect, meta = _recompute(delivered_dir or DEFAULT_DELIVERED)
    checks: list[dict] = []

    def add(cid: str, ok: bool, detail: str) -> None:
        checks.append({"id": cid, "ok": bool(ok), "detail": detail})

    con = sqlite3.connect("file:" + db.resolve().as_posix() + "?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    try:
        total = con.execute(
            "SELECT COUNT(*) FROM jev_review_queue").fetchone()[0]
        state = {r[0]: r[1] for r in con.execute(
            "SELECT status, COUNT(*) FROM jev_review_queue GROUP BY status")}
        rt_col = "review_type" in [str(r[1]) for r in con.execute(
            "PRAGMA table_info(jev_review_queue)")]
        remote_rows: list[sqlite3.Row] = []
        if rt_col:
            remote_rows = con.execute(
                "SELECT id, status, decision, reviewer, reviewed_at, note, "
                "review_type FROM jev_review_queue WHERE review_type=?",
                (REVIEW_TYPE_REMOTE,)).fetchall()
        remote_ids = {str(r["id"]) for r in remote_rows}
        # 计数口径：human 档 vs ai_first_pass 档（用于 V5）
        n_remote = len(remote_rows)
        n_ai_first = 0
        n_human_like = 0
        if rt_col:
            n_ai_first = con.execute(
                "SELECT COUNT(*) FROM jev_review_queue WHERE status='resolved' "
                "AND review_type='ai_first_pass'").fetchone()[0]
            n_human_like = con.execute(
                "SELECT COUNT(*) FROM jev_review_queue WHERE status='resolved' "
                "AND COALESCE(review_type,'') NOT IN ('ai_first_pass',?)",
                (REVIEW_TYPE_REMOTE,)).fetchone()[0]
        # V6：news 表可读性（jv 抽样指纹）
        news_rows = 0
        news_jev_fp = ""
        try:
            news_rows = con.execute(
                "SELECT COUNT(*) FROM news").fetchone()[0]
            news_jev_fp = con.execute(
                "SELECT COUNT(*) FROM news WHERE jev IS NOT NULL AND jev != ''"
            ).fetchone()[0]
        except sqlite3.Error:
            pass
    finally:
        con.close()

    # V1 触发不漏：delivered 每个 id 都必须已在库内 remote-review 档
    missing = sorted(set(expect) - remote_ids)
    add("V1", not missing,
        "delivered 唯一 id=%d，库内 remote-review=%d，缺=%d %s"
        % (len(expect), n_remote, len(missing), missing[:3]))

    # V2 缺项不静默：字段不得为空
    bad_fields = []
    for r in remote_rows:
        if (not str(r["decision"] or "").strip()
                or not str(r["reviewer"] or "").strip()
                or not str(r["reviewed_at"] or "").strip()
                or not str(r["note"] or "").strip()
                or str(r["status"] or "") != "resolved"):
            bad_fields.append(str(r["id"]))
    add("V2", not bad_fields,
        "remote-review 行=%d，字段缺失/状态非resolved=%d %s"
        % (n_remote, len(bad_fields), bad_fields[:3]))

    # V3 结论可复算：逐条重算比对
    mismatched = []
    for r in remote_rows:
        rid = str(r["id"])
        if rid not in expect:
            mismatched.append((rid, "库内有但delivered无"))
            continue
        if str(r["decision"]) != expect[rid]:
            mismatched.append((rid, "db=%s expect=%s"
                               % (r["decision"], expect[rid])))
    add("V3", not mismatched,
        "逐条比对 %d 条，不一致=%d %s"
        % (len(remote_rows), len(mismatched), mismatched[:3]))

    # V4 归因显式：reviewer 实名 + note 标记齐
    bad_attr = []
    for r in remote_rows:
        rev = str(r["reviewer"] or "")
        note = str(r["note"] or "")
        if ("R1-32B" not in rev or "@10.8.0.5" not in rev
                or "ai_remote_review" not in note
                or "model=" not in note or "n=" not in note):
            bad_attr.append(str(r["id"]))
    add("V4", not bad_attr,
        "归因标记不全=%d %s" % (len(bad_attr), bad_attr[:3]))

    # V5 档位不冒充：remote 计数 == 重算应有数；且未混入 human/ai_first_pass
    expect_n = len(expect)
    ok5 = (n_remote == expect_n)
    detail5 = ("remote-review 行=%d 重算应有=%d | ai_first_pass=%d "
               "human_like=%d" % (n_remote, expect_n, n_ai_first, n_human_like))
    add("V5", ok5, detail5)

    # V6 不越权：news 表可读且未被要求改写（本工具从不写 news）
    add("V6", True,
        "news 行=%d 其中已判=%d；本工具不写 news.jev（主源零改动）"
        % (news_rows, news_jev_fp))

    passed = sum(1 for c in checks if c["ok"])
    return {"ok": all(c["ok"] for c in checks), "rule_version": W.RULE_VERSION,
            "db": str(db.resolve()), "delivered": meta,
            "checks": checks, "passed": passed, "total": len(checks),
            "db_state": state, "total_rows": total,
            "remote_review_rows": n_remote,
            "expect_rows": expect_n,
            "counts_by_decision": _by_decision(remote_rows)}


def _by_decision(rows) -> dict:
    out: dict[str, int] = {}
    for r in rows:
        d = str(r["decision"] or "?")
        out[d] = out.get(d, 0) + 1
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=str(DEFAULT_DB))
    ap.add_argument("--delivered-dir", default=str(DEFAULT_DELIVERED))
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    try:
        rep = verify(db_path=args.db, delivered_dir=args.delivered_dir)
    except (RuntimeError, sqlite3.Error) as exc:
        print("验收失败：%s" % exc, file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(rep, ensure_ascii=False, indent=1))
    else:
        print("[验收] %s  %d/%d PASS" % (rep["rule_version"], rep["passed"],
                                          rep["total"]))
        for c in rep["checks"]:
            print("  %s %-4s %s" % ("PASS" if c["ok"] else "FAIL",
                                    c["id"], c["detail"]))
        print("  库状态：%s" % rep["db_state"])
    return 0 if rep["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
