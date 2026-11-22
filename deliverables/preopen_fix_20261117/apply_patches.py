"""Apply F1 / F2 fixes to production files, with anchor assertions.

Default is --dry: read-only, prints anchors and preview, writes NOTHING.
--apply writes only the selected patch(es), after:
  * asserting each anchor occurs exactly once (project rule),
  * creating a backup ONLY if one does not already exist (never overwrite),
  * re-reading the file and asserting the new string exists / old is gone,
  * compile() syntax check without creating __pycache__.

F1 = premarket_data_gate.py::_xt_remote_asof()  (C12 false red, no ordering assumption)
F2 = paper_trade.py::acc["pending_buys"] = []   (09:35 order evaporation)

Usage:
  python apply_patches.py --dry
  python apply_patches.py --apply --only f1
  python apply_patches.py --apply --only f2
  python apply_patches.py --apply
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import os
import sys

FIXDIR = "C:/aios/deliverables/preopen_fix_20261117"
F1_FILE = "C:/aios/tools/premarket_data_gate.py"
F2_FILE = "C:/aios/quant_backtest/paper_trade.py"
BACKUP_DIR = FIXDIR + "/backup"

NEW_F1 = '''def _xt_remote_asof():
    """C12: real trade_date max from remote /api/data/table/<table>.

    FIX 2026-11-17: NEVER assume server row ordering. Measured on
    ts_us_daily: limit=20 -> max 20200205, limit=200 -> max 20201203
    (ASCENDING dates, order_fallback=True). A fixed head-20 probe therefore
    produced a false C12_XT_REMOTE_US FAIL (lag 2476) and a wrong
    collect_stop attribution. Now: narrow start_date window + large limit
    + max(dates), plus a second probe from the day after the first max to
    defeat limit truncation. Missing data -> reachable=False -> PENDING,
    never a guessed date and never a false red.
    """
    import datetime as _dtx
    try:
        if XT_SYS_PATH not in sys.path:
            sys.path.insert(0, XT_SYS_PATH)
        from xtcloud_client import XtCloud
    except Exception as e:
        return {m: {"table": XT_TABLES[m], "reachable": False, "asof": None,
                    "n_rows": 0, "error": "client_import: %r" % (e,)}
                for m in XT_MARKETS}

    c = XtCloud(timeout=8, retries=0)
    win_days = 6
    win_limit = 5000
    win = (_dtx.date.today() - _dtx.timedelta(days=win_days)).strftime("%Y%m%d")
    out = {}
    for m, tbl in XT_TABLES.items():
        rec = {"table": tbl, "reachable": False, "asof": None,
               "n_rows": 0, "error": None, "window_start": win,
               "window_limit": win_limit, "order_fallback": False,
               "second_probe_asof": None}
        try:
            j = c.table(tbl, limit=win_limit, start_date=win)
            rec["order_fallback"] = bool(j.get("order_fallback"))
            cols = j.get("columns") or []
            rows = j.get("rows") or []
            di = next((i for i, x in enumerate(cols)
                       if str(x).lower() in ("trade_date", "date", "dt", "day")), None)
            if di is None:
                rec["error"] = "no_date_column: %r" % (cols[:12],)
                out[m] = rec
                continue
            vals = [_d8(r[di]) for r in rows
                    if len(r) > di and r[di] is not None]
            vals = [v for v in vals if v and len(v) == 8 and v.isdigit()]
            if not vals:
                rec["error"] = "empty_rows_in_window"
                out[m] = rec
                continue
            asof = max(vals)
            rec["n_rows"] = len(rows)
            nxt = (_dtx.date(int(asof[0:4]), int(asof[4:6]), int(asof[6:8]))
                   + _dtx.timedelta(days=1)).strftime("%Y%m%d")
            j2 = c.table(tbl, limit=win_limit, start_date=nxt)
            c2 = j2.get("columns") or []
            r2 = j2.get("rows") or []
            d2 = next((i for i, x in enumerate(c2)
                      if str(x).lower() in ("trade_date", "date", "dt", "day")), None)
            if d2 is not None:
                v2 = [_d8(r[d2]) for r in r2
                      if len(r) > d2 and r[d2] is not None]
                v2 = [v for v in v2 if v and len(v) == 8 and v.isdigit()]
                if v2:
                    rec["second_probe_asof"] = max(v2)
                    if max(v2) > asof:
                        asof = max(v2)
            rec["asof"] = asof
            rec["reachable"] = True
        except Exception as e:
            rec["error"] = repr(e)
        out[m] = rec
    return out


'''

F2_OLD = '    acc["pending_buys"] = []'
F2_NEW = '''    # v2.3 fix 2026-11-17: retain buy orders that had NO visible price.
    # Old code cleared all pending_buys unconditionally, so a late minute
    # shard silently evaporated every overnight order while open said rc=0.
    acc["pending_buys"] = [b for b in orders if not px.get(b.get("code"))]
    if acc["pending_buys"]:
        print("[open][FAIL-LOUD] %d buy orders had no visible price and were "
              "retained; open is NOT a full fill. Check minute shard timing."
              % len(acc["pending_buys"]))'''


def _read(path):
    with open(path, "rb") as f:
        b = f.read()
    return b, b.decode("utf-8")


def _eol(text):
    return "\r\n" if "\r\n" in text else "\n"


def build_f1(text):
    lines = text.splitlines(keepends=True)
    eol = _eol(text)
    hits = [i for i, l in enumerate(lines) if l.startswith("def _xt_remote_asof():")]
    if len(hits) != 1:
        raise RuntimeError("F1 anchor def count=%d (want 1)" % len(hits))
    i0 = hits[0]
    nxt = [i for i, l in enumerate(lines) if i > i0 and l.startswith("def ")]
    if not nxt:
        raise RuntimeError("F1 cannot find next top-level def")
    i1 = nxt[0]
    block = eol.join(NEW_F1.split("\n"))
    out = "".join(lines[:i0]) + block + "".join(lines[i1:])
    assert out.count("def _xt_remote_asof():") == 1
    assert "start_date=win" in out
    return out, {"start_line": i0 + 1, "end_line_exclusive": i1 + 1,
                 "next_def": lines[i1].strip(), "eol": repr(eol)}


def build_f2(text):
    n = text.count(F2_OLD)
    if n != 1:
        raise RuntimeError("F2 anchor count=%d (want 1)" % n)
    eol = _eol(text)
    out = text.replace(F2_OLD, eol.join(F2_NEW.split("\n")), 1)
    assert "retain buy orders that had NO visible price" in out
    assert F2_OLD not in out
    return out, {"anchor_count": n, "eol": repr(eol)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry", action="store_true", help="read-only preview (default)")
    ap.add_argument("--apply", action="store_true", help="actually write production files")
    ap.add_argument("--only", choices=("f1", "f2"), default=None)
    args = ap.parse_args()
    if args.apply and args.dry:
        print("ERROR: --apply and --dry are mutually exclusive")
        return 2
    do_write = args.apply
    targets = []
    if args.only in (None, "f1"):
        targets.append(("f1", F1_FILE, build_f1))
    if args.only in (None, "f2"):
        targets.append(("f2", F2_FILE, build_f2))

    report = {"mode": "APPLY" if do_write else "DRY", "patches": [],
              "ok": True, "checked_at": datetime.datetime.now().isoformat(timespec="seconds")}
    for tag, path, builder in targets:
        raw, text = _read(path)
        try:
            new_text, meta = builder(text)
            compile(new_text, path, "exec")
            item = {"id": tag, "path": path, "anchor": "OK",
                    "sha256_16_before": hashlib.sha256(raw).hexdigest()[:16],
                    "bytes_before": len(raw),
                    "bytes_after": len(new_text.encode("utf-8")),
                    "compile": "OK", "meta": meta}
            if do_write:
                os.makedirs(BACKUP_DIR, exist_ok=True)
                bak = os.path.join(BACKUP_DIR, os.path.basename(path) + ".bak_20261117")
                if not os.path.exists(bak):
                    with open(bak, "wb") as f:
                        f.write(raw)
                with open(path, "wb") as f:
                    f.write(new_text.encode("utf-8"))
                raw2, text2 = _read(path)
                if tag == "f1":
                    assert "start_date=win" in text2
                    # The new docstring legitimately quotes "limit=20" when
                    # describing the old bug, so assert the STATEMENT is gone.
                    assert "j = c.table(tbl, limit=20)" not in text2
                if tag == "f2":
                    assert F2_OLD not in text2
                    assert "FAIL-LOUD" in text2
                compile(text2, path, "exec")
                item["backup"] = bak
                item["sha256_16_after"] = hashlib.sha256(raw2).hexdigest()[:16]
                item["write_verified"] = True
            report["patches"].append(item)
        except Exception as e:
            report["ok"] = False
            report["patches"].append({"id": tag, "path": path,
                                      "anchor": "FAIL", "error": repr(e)})
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
