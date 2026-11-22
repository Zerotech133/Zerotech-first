"""C12 remote asof probe v2: do NOT assume server row ordering.

Background (2026-11-17 preopen selfcheck):
  premarket_data_gate.py::_xt_remote_asof() used table(tbl, limit=20) and
  max(dates), assuming "server returns newest first".  Real measurement on
  ts_us_daily: limit=20 -> max 20200205; limit=200 -> max 20201203.
  The server returns ASCENDING dates, so a fixed head-20 probe always reads
  the OLDEST rows and produces C12_XT_REMOTE_US FAIL (lag=2476), which then
  mis-attributes US as collect_stop.  The response also carries
  order_fallback=True, which is the server's own "sort not applied" flag.

Fix: query with a narrow start_date window plus a large limit, then take
max(dates).  A second probe starting the day AFTER the first max guards
against limit truncation.  Works for ascending, descending and fallback.

This module is a standalone, side-effect-free implementation plus falsifiers.
It does NOT edit production code; apply_patches.py owns that.
"""

from __future__ import annotations

import datetime as _dt
import json
import sys

WINDOW_DAYS = 6
WINDOW_LIMIT = 5000
_DATE_KEYS = ("trade_date", "date", "dt", "day")


def _d8(v):
    s = str(v).replace("-", "").replace("/", "").strip()[:8]
    return s if len(s) == 8 and s.isdigit() else None


def _date_col(cols):
    for i, x in enumerate(cols or []):
        if str(x).lower() in _DATE_KEYS:
            return i
    return None


def _dates(j):
    cols = j.get("columns") or []
    rows = j.get("rows") or []
    di = _date_col(cols)
    if di is None:
        return None
    out = []
    for r in rows:
        if len(r) > di and r[di] is not None:
            d = _d8(r[di])
            if d:
                out.append(d)
    return out


def _next_day(d8):
    d = _dt.date(int(d8[0:4]), int(d8[4:6]), int(d8[6:8])) + _dt.timedelta(days=1)
    return d.strftime("%Y%m%d")


def remote_asof(client, tbl, today=None, window_days=WINDOW_DAYS,
                limit=WINDOW_LIMIT):
    """Return an auditable asof record. Never guesses when data is missing."""
    today = today or _dt.date.today()
    win = (today - _dt.timedelta(days=window_days)).strftime("%Y%m%d")
    rec = {
        "table": tbl,
        "reachable": False,
        "asof": None,
        "window_start": win,
        "window_limit": limit,
        "n_rows": 0,
        "order_fallback": False,
        "truncated": False,
        "second_probe_asof": None,
        "error": None,
    }
    try:
        j = client.table(tbl, limit=limit, start_date=win)
        rec["order_fallback"] = bool(j.get("order_fallback"))
        vals = _dates(j)
        if vals is None:
            rec["error"] = "no_date_column: %r" % ((j.get("columns") or [])[:12],)
            return rec
        if not vals:
            rec["error"] = "empty_rows_in_window"
            return rec
        rec["n_rows"] = len(j.get("rows") or [])
        rec["truncated"] = rec["n_rows"] >= limit
        asof = max(vals)
        # Anti-truncation probe: anything strictly after `asof` must win.
        j2 = client.table(tbl, limit=limit, start_date=_next_day(asof))
        vals2 = _dates(j2) or []
        if vals2:
            later = max(vals2)
            rec["second_probe_asof"] = later
            if later > asof:
                asof = later
        rec["asof"] = asof
        rec["reachable"] = True
    except Exception as e:
        rec["error"] = repr(e)
    return rec


def legacy_asof(client, tbl, limit=20):
    """The old implementation, kept ONLY as a falsifier control."""
    j = client.table(tbl, limit=limit)
    vals = _dates(j)
    return max(vals) if vals else None


# --------------------------------------------------------------------------
# falsifiers: dates built from codepoints so no literal can be corrupted in
# transit (project rule: date/number literals must be ord()-verifiable).
# --------------------------------------------------------------------------
def _s(*codes):
    return "".join(chr(c) for c in codes)


D_OLDEST = _s(50, 48, 50, 48, 48, 49, 48, 50)      # 20200102
D_OLD2 = _s(50, 48, 50, 48, 48, 50, 48, 53)        # 20200205
D_WIN = _s(50, 48, 50, 54, 49, 49, 49, 49)         # 20261111
D_US = _s(50, 48, 50, 54, 49, 49, 49, 51)          # 20261113
D_CN = _s(50, 48, 50, 54, 49, 49, 49, 54)          # 20261116
TODAY = _dt.date(2026, 11, 17)


class FakeClient:
    """Callable table() stub driven by a scripted response map."""

    def __init__(self, fn):
        self.fn = fn
        self.calls = []

    def table(self, tbl, **kw):
        self.calls.append((tbl, dict(kw)))
        return self.fn(tbl, kw)


def _resp(dates, order_fallback=False, cols=("ts_code", "trade_date")):
    return {
        "columns": list(cols),
        "rows": [["X%04d" % i, d] for i, d in enumerate(dates)],
        "total": len(dates),
        "order_fallback": order_fallback,
    }


def selftest():
    cases = []

    def add(name, ok, got, want):
        cases.append({"case": name, "ok": bool(ok), "got": got, "want": want})

    # 1) ASCENDING window: max must be the true latest, not the head-20 max.
    asc = [D_WIN, D_WIN, D_US, D_US, D_US]
    c = FakeClient(lambda t, k: _resp(asc, True) if not k.get("start_date", "") > D_US
                    else _resp([]))
    r = remote_asof(c, "ts_us_daily", TODAY)
    add("ascending_window_returns_true_max", r["asof"] == D_US, r["asof"], D_US)
    add("order_fallback_recorded", r["order_fallback"] is True,
        r["order_fallback"], True)

    # 2) legacy control on the same ascending data must be wrong (2020).
    c_legacy = FakeClient(lambda t, k: _resp([D_OLDEST, D_OLDEST, D_OLD2]))
    add("legacy_control_is_false_red", legacy_asof(c_legacy, "ts_us_daily") == D_OLD2,
        legacy_asof(c_legacy, "ts_us_daily"), D_OLD2)

    # 3) DESCENDING window (CN/HK shape) still returns the newest.
    desc = [D_CN, D_CN, D_US, D_WIN]
    c2 = FakeClient(lambda t, k: _resp(desc) if not k.get("start_date", "") > D_CN
                     else _resp([]))
    r2 = remote_asof(c2, "ts_daily", TODAY)
    add("descending_window_ok", r2["asof"] == D_CN, r2["asof"], D_CN)

    # 4) Second probe catches data later than a truncated first window.
    def later(t, k):
        sd = k.get("start_date", "")
        if sd > D_US:
            return _resp([D_CN, D_CN])
        return _resp([D_WIN, D_US], order_fallback=True)
    c3 = FakeClient(later)
    r3 = remote_asof(c3, "ts_us_daily", TODAY, window_days=6, limit=2)
    add("second_probe_updates_asof", r3["asof"] == D_CN, r3["asof"], D_CN)
    add("second_probe_recorded", r3["second_probe_asof"] == D_CN,
        r3["second_probe_asof"], D_CN)

    # 5) Empty window -> NOT reachable, never a guessed date.
    c4 = FakeClient(lambda t, k: _resp([]))
    r4 = remote_asof(c4, "ts_us_daily", TODAY)
    add("empty_rows_not_guessed", (not r4["reachable"]) and r4["asof"] is None,
        (r4["reachable"], r4["asof"]), (False, None))

    # 6) No date column -> error, not a silent None-as-PASS.
    c5 = FakeClient(lambda t, k: {"columns": ["ts_code", "close"],
                                  "rows": [["X", 1.0]], "total": 1})
    r5 = remote_asof(c5, "ts_daily", TODAY)
    add("no_date_column_is_error", bool(r5["error"]) and not r5["reachable"],
        (r5["reachable"], r5["error"]), (False, "no_date_column"))

    # 7) Remote exception -> error record, no crash.
    def boom(t, k):
        raise RuntimeError("upstream down")
    c6 = FakeClient(boom)
    r6 = remote_asof(c6, "ts_daily", TODAY)
    add("exception_is_captured", bool(r6["error"]) and not r6["reachable"],
        bool(r6["error"]), True)

    # 8) start_date is actually sent (otherwise the whole fix is inert).
    c7 = FakeClient(lambda t, k: _resp([D_US]) if not k.get("start_date", "") > D_US
                    else _resp([]))
    remote_asof(c7, "ts_us_daily", TODAY)
    sent = [kw.get("start_date") for _, kw in c7.calls]
    add("start_date_window_sent", all(sent) and sent[0] == D_WIN, sent[0], D_WIN)

    ok = all(x["ok"] for x in cases)
    return {"all_ok": ok, "cases": cases,
            "passed": sum(1 for x in cases if x["ok"]), "total": len(cases)}


if __name__ == "__main__":
    out = selftest()
    print(json.dumps(out, ensure_ascii=False, indent=2))
    sys.exit(0 if out["all_ok"] else 1)
