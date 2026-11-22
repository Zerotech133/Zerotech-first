"""F2: retain buy orders that had no visible price, instead of clearing all.

Root cause (2026-11-16 P0): paper_trade.py:735 did
    acc["pending_buys"] = []
unconditionally. When the minute shard had not landed by 09:35,
resolve_visible_prices() returned an empty dict, every buy hit
`if not quote: continue`, and all 6 overnight orders silently vanished
while cmd_open still returned rc=0 (false green).

Minimal fix: derive the retained list from the SAME px dict the loop used.
`code not in px` means exactly "no visible price", so no other branch
(cash limit, add-on rejection, core cap) changes behaviour.

This module is side-effect free; apply_patches.py owns the production edit.
"""

from __future__ import annotations

import json
import sys


def retain_unfilled(orders, px):
    """Return the buy orders that must be kept for the next open.

    Only orders WITHOUT a visible price are retained. Orders that had a
    price but were skipped by strategy rules are intentionally dropped,
    preserving the original semantics.
    """
    # `quote = px.get(c); if not quote` means a falsy quote is ALSO "no
    # visible price". Membership alone would wrongly drop those orders.
    return [b for b in (orders or []) if not (px or {}).get(b.get("code"))]


def legacy_retain(orders, px):
    """The old behaviour, kept ONLY as a falsifier control."""
    return []


def _s(*codes):
    return "".join(chr(c) for c in codes)


C1 = _s(48, 48, 48, 48, 49, 49, 46, 83, 90)   # 000011.SZ
C2 = _s(48, 48, 50, 51, 52, 51, 46, 83, 90)   # 002343.SZ
C3 = _s(48, 48, 48, 53, 54, 48, 46, 83, 90)   # 000560.SZ
C4 = _s(48, 48, 48, 55, 54, 56, 46, 83, 90)   # 000768.SZ
C5 = _s(48, 48, 50, 50, 50, 56, 46, 83, 90)   # 002228.SZ
C6 = _s(48, 48, 50, 52, 52, 51, 46, 83, 90)   # 002443.SZ


def _orders(*codes):
    return [{"code": c, "name": "n" + c, "tier": "T2",
             "list_basis_date": _s(50, 48, 50, 54, 49, 49, 49, 54)}
            for c in codes]


def selftest():
    cases = []

    def add(name, ok, got, want):
        cases.append({"case": name, "ok": bool(ok), "got": got, "want": want})

    six = _orders(C1, C2, C3, C4, C5, C6)

    # 1) The exact 2026-11-16 incident: all six prices missing.
    got = retain_unfilled(six, {})
    add("all_six_no_price_retained", len(got) == 6, len(got), 6)
    add("legacy_control_drops_all", len(legacy_retain(six, {})) == 0,
        len(legacy_retain(six, {})), 0)

    # 2) Partial quotes: only the quoted codes are consumed.
    px = {C1: {"price": 10.0}, C4: {"price": 8.0}}
    got2 = retain_unfilled(six, px)
    add("partial_quotes_retain_four", len(got2) == 4, len(got2), 4)
    add("partial_quotes_correct_codes",
        [b["code"] for b in got2] == [C2, C3, C5, C6],
        [b["code"] for b in got2], [C2, C3, C5, C6])

    # 3) All quoted -> nothing left (normal full-fill day).
    allpx = {c: {"price": 1.0} for c in (C1, C2, C3, C4, C5, C6)}
    add("all_quoted_clears", retain_unfilled(six, allpx) == [],
        len(retain_unfilled(six, allpx)), 0)

    # 4) Empty order list.
    add("empty_orders", retain_unfilled([], {}) == [],
        len(retain_unfilled([], {})), 0)

    # 5) Falsy quote value counts as no price (matches `if not quote`).
    px_falsy = {C2: None, C3: {}}
    add("falsy_quote_is_no_price",
        [b["code"] for b in retain_unfilled(six, px_falsy)]
        == [C1, C2, C3, C4, C5, C6],
        len(retain_unfilled(six, px_falsy)), 6)

    # 6) Order objects are kept by identity, no field loss.
    got6 = retain_unfilled(six, {})
    add("no_field_loss", all("list_basis_date" in b for b in got6)
        and got6[0] is six[0], True, True)

    # 7) Duplicate codes are both retained (no silent dedup).
    dup = _orders(C1, C1, C2)
    add("duplicate_codes_both_kept", len(retain_unfilled(dup, {})) == 3,
        len(retain_unfilled(dup, {})), 3)

    # 8) px None must not crash.
    add("px_none_is_safe", len(retain_unfilled(six, None)) == 6,
        len(retain_unfilled(six, None)), 6)

    ok = all(x["ok"] for x in cases)
    return {"all_ok": ok, "cases": cases,
            "passed": sum(1 for x in cases if x["ok"]), "total": len(cases)}


if __name__ == "__main__":
    out = selftest()
    print(json.dumps(out, ensure_ascii=False, indent=2))
    sys.exit(0 if out["all_ok"] else 1)
