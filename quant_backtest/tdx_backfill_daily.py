# -*- coding: utf-8 -*-
r"""一次性回补 TDX ts_daily 的历史窗口（2020-01-02 → 2023-07-30）。

背景：`tdx_sync.py` 的日常增量只从本地最新日期往前拉，不会补本地窗口之前
的历史。本地 ts_daily 起点是 2023-07-31；远端可访问窗口约 2020-01-02 起，
缺失约 390 万行。本脚本只做一次后台回补，不参与夜批。

安全边界：
- 只写 `data/tdx/ts_daily/part_1xxx.parquet`，不覆盖现有 part_0000..；
- 先写 `.tmp` 再原子替换，按 `(ts_code, trade_date)` 去重；
- 断点状态在 `data/tdx/_backfill_daily_state.json`，中断可续；
- 完成前不改主 `_manifest.json`；完成后只增加 rows/part 并保留 done。
"""
from __future__ import annotations

import argparse
import json
import os
import time
from datetime import datetime
from pathlib import Path

import pandas as pd
import requests

BASE = "http://rookie.xtcloud-tech.com:48088"
REPO = Path(__file__).resolve().parents[1]
OUT = REPO / "quant_backtest" / "data" / "tdx" / "ts_daily"
STATE = REPO / "quant_backtest" / "data" / "tdx" / "_backfill_daily_state.json"
MANIFEST = REPO / "quant_backtest" / "data" / "tdx" / "_manifest.json"
LOG = Path(r"C:\Temp\tdx_backfill_daily.log")
PAGE = 5000
MAX_OFFSET = 8_230_000  # 远端 ts_daily 可访问窗口的末端（2020-01-02 附近）
CUTOFF = "20230731"     # 只补这个日期之前
START_PART = 1000
CHUNK_ROWS = 200_000

SESS = requests.Session()
SESS.trust_env = False


def log(msg: str) -> None:
    line = f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] {msg}"
    print(line, flush=True)
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with LOG.open("a", encoding="utf-8") as fh:
        fh.write(line + "\n")


def get(path: str, params: dict, timeout: int = 90) -> dict:
    last = ""
    for attempt in range(4):
        try:
            r = SESS.get(BASE + path, params=params, timeout=timeout)
            if r.status_code == 200:
                return r.json()
            last = f"HTTP {r.status_code} {r.text[:160]}"
        except Exception as exc:  # noqa: BLE001
            last = f"{type(exc).__name__}: {exc}"
        time.sleep(2 * (attempt + 1))
    raise RuntimeError(f"GET {path} failed: {last}")


def norm_date(value) -> str:
    s = str(value or "").strip().replace("-", "").replace("/", "")
    if " " in s:
        s = s.split(" ", 1)[0]
    if "T" in s:
        s = s.split("T", 1)[0]
    if "." in s:
        s = s.split(".", 1)[0]
    return s[:8]


def load_state() -> dict:
    if STATE.exists():
        return json.loads(STATE.read_text(encoding="utf-8"))
    return {
        "next_offset": MAX_OFFSET,
        "next_part": START_PART,
        "rows_written": 0,
        "done": False,
        "started_at": datetime.now().isoformat(timespec="seconds"),
    }


def save_state(state: dict) -> None:
    tmp = STATE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, STATE)


def write_chunk(rows: list[dict], cols: list[str], state: dict) -> None:
    if not rows:
        return
    df = pd.DataFrame(rows, columns=cols)
    df = df.drop_duplicates(subset=["ts_code", "trade_date"], keep="first")
    part = OUT / f"part_{state['next_part']:04d}.parquet"
    tmp = part.with_suffix(".parquet.tmp")
    df.to_parquet(tmp, index=False)
    os.replace(tmp, part)
    state["next_part"] += 1
    state["rows_written"] += len(df)
    log(f"part={part.name} rows={len(df)} total_written={state['rows_written']}")


def update_manifest(state: dict) -> None:
    if not MANIFEST.exists():
        return
    m = json.loads(MANIFEST.read_text(encoding="utf-8"))
    st = m.setdefault("ts_daily", {"offset": 0, "part": START_PART, "rows": 0, "done": True})
    st["rows"] = int(st.get("rows") or 0) + int(state["rows_written"])
    st["part"] = max(int(st.get("part") or 0), int(state["next_part"]))
    st["files"] = len(list(OUT.glob("part_*.parquet")))
    st["done"] = True
    st["backfill_2020_2023"] = {
        "rows": int(state["rows_written"]),
        "completed_at": datetime.now().isoformat(timespec="seconds"),
    }
    tmp = MANIFEST.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(m, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, MANIFEST)
    log(f"manifest updated rows=+{state['rows_written']} next_part={state['next_part']}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cutoff", default=CUTOFF)
    ap.add_argument("--max-offset", type=int, default=MAX_OFFSET)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    OUT.mkdir(parents=True, exist_ok=True)
    state = load_state()
    if state.get("done"):
        log("already done")
        return 0
    if args.dry_run:
        d = get("/api/data/table/ts_daily", {"limit": 3, "offset": state["next_offset"]})
        log(f"dry-run offset={state['next_offset']} total={d.get('total')} rows={d.get('rows', [])[:2]}")
        return 0

    log(f"start next_offset={state['next_offset']} next_part={state['next_part']} cutoff={args.cutoff}")
    buf: list[dict] = []
    cols: list[str] = []
    offset = min(int(state["next_offset"]), args.max_offset)
    empty_pages = 0

    while offset >= 0:
        d = get("/api/data/table/ts_daily", {"limit": PAGE, "offset": offset})
        rows = d.get("rows", []) or []
        page_cols = d.get("columns", []) or []
        if not rows:
            empty_pages += 1
            if empty_pages >= 3 and offset >= args.max_offset:
                offset -= PAGE
                state["next_offset"] = offset
                save_state(state)
                continue
            break
        empty_pages = 0
        cols = page_cols or cols
        mapped = [dict(zip(cols, r)) for r in rows]
        dates = [norm_date(x.get("trade_date")) for x in mapped]
        old = [x for x, dt in zip(mapped, dates) if dt and dt < args.cutoff]
        buf.extend(old)
        if buf and len(buf) >= CHUNK_ROWS:
            write_chunk(buf, cols, state)
            buf = []
            save_state(state)
        if any(dt and dt >= args.cutoff for dt in dates):
            log(f"reached cutoff at offset={offset} max_date={max(dates)}")
            break
        offset -= PAGE
        state["next_offset"] = offset
        save_state(state)
        time.sleep(0.12)

    if buf:
        write_chunk(buf, cols, state)
    state["done"] = True
    state["completed_at"] = datetime.now().isoformat(timespec="seconds")
    save_state(state)
    update_manifest(state)
    log(f"done rows_written={state['rows_written']} parts={state['next_part'] - START_PART}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
