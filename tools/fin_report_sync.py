# -*- coding: utf-8 -*-
"""财报数据补齐（按报告期）：拉 Tushare *_vip → 合并进按股票 parquet（增量、去重、可重拉）。

背景：TushareSync 增量不覆盖财报，本地 income/balancesheet/cashflow/fina_indicator
只到 2026-06-30（中报），缺 2026Q3。本工具按 period 拉全市场数据并合并到按股票文件。

用法：
  python tools/fin_report_sync.py --period 20260930 --dry-run
  python tools/fin_report_sync.py --period 20260930
红线：只写自身数据目录（data/tushare/{表}），不碰数据库/服务；操作前后写 kg 日志。
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
import urllib.request
from collections import defaultdict
from datetime import datetime
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
# safe_path=true 时脚本目录不入 sys.path：把本树根加入 path（helper 同目录）
import sys as _sys
from pathlib import Path as _Path
for _p in _Path(__file__).resolve().parents:
    if (_p / "safe_urlopen.py").exists():
        _sys.path.insert(0, str(_p))
        break

try:
    from safe_urlopen import safe_urlopen
except ImportError:  # 作为包导入时
    try:
        from safe_urlopen import safe_urlopen
    except ImportError:  # 作为包/仓库根导入时
        from tools.safe_urlopen import safe_urlopen

REPO = Path(r"C:\项目\老田的AI助手")
DATA = REPO / "quant_backtest" / "data" / "tushare"
VAULT = REPO / "tools" / "secrets" / "vault.py"
KG = Path(r"C:\Temp\kg_sync_task.log")
# 2026-12-13 t70（G-2）：每次拉取把「这次到底拉了哪些码」落盘。
# 没有它，事后只能看到合并后的产物 —— 而产物已被去重/折叠，无法反推取数阶段
# （今晚两次「拉了但不知道拉了谁」：cashflow 3,949 名单没落盘、t69 那一轮没落盘）。
AUDIT_DIR = REPO / "var" / "fetch_audit"
APIS = {
    "income": "income_vip",
    "balancesheet": "balancesheet_vip",
    "cashflow": "cashflow_vip",
    "fina_indicator": "fina_indicator_vip",
}
KEY_COLS = ("ts_code", "end_date", "report_type")
# 2026-12-12：fina_indicator 没有 report_type 列，键里带着它只会恒 None（显式写明，避免误解）。
# 注意：**不把 update_flag 放进键** —— 放进去会同时保留原始版与修正版两行（下游 11 处读取点
# 按 (ts_code,end_date) 取数会拿到重复行）；版本取舍交给 _version_rank() 的 tie-break。
KEY_COLS_BY_TABLE = {
    "fina_indicator": ("ts_code", "end_date"),
}


def _version_rank(row: dict) -> tuple:
    """同键取舍：update_flag 大者（修正版）优先，其次 ann_date 大者。两版 ann_date 常相同。"""
    uf = row.get("update_flag")
    return (str(uf) if uf is not None else "", str(row.get("ann_date") or ""))



def token() -> str:
    p = subprocess.run([sys.executable, str(VAULT), "decrypt", "mcp/tushare_mcp_token"],
                       capture_output=True, timeout=60)
    t = (p.stdout or b"").decode("utf-8", "replace").strip()
    if not t:
        raise RuntimeError("no token")
    return t


PAGE = 5000   # 2026-12-13 t69：保守页长。判「拉完」只靠「回来少于 PAGE」，不依赖各端点的上限
              # （cashflow_vip 单次只给 6,400 行、balancesheet 7,000 —— 用 7,000 判会误以为拉完）
MAX_PAGES = 40   # 2026-12-13 t70：硬上限，防服务端忽略 offset 时无限翻页（40×5000=20 万行，远超单期）


def fetch(tok: str, api: str, period: str, offset: int = 0, limit: int = PAGE) -> dict:
    body = json.dumps({"api_name": api, "token": tok,
                       "params": {"period": period, "offset": offset, "limit": limit},
                       "fields": ""}).encode()
    req = urllib.request.Request("http://api.tushare.pro", data=body,
                                 headers={"Content-Type": "application/json"}, method="POST")
    d = json.loads(safe_urlopen(req, timeout=120).read().decode())
    return {"code": d.get("code"), "msg": (d.get("msg") or "")[:150],
            "fields": (d.get("data") or {}).get("fields") or [],
            "items": (d.get("data") or {}).get("items") or []}


def _fp(items: list, fields: list):
    """本页指纹（首末行 ts_code+end_date+行数）。fields 缺失 → 返回 None（不可比较，不参与判重）。

    2026-12-13 t70：**必须区分「指纹为空」与「指纹相同」** —— 否则 fields=[] 时两页都是空集，
    会被误判成 repeated_page，把正常的多页拉取截断在第 2 页。
    """
    if not items or not fields or "ts_code" not in fields:
        return None
    i = fields.index("ts_code")
    j = fields.index("end_date") if "end_date" in fields else None
    first = items[0]
    last = items[-1]
    ka = (str(first[i]), str(first[j]) if j is not None else "")
    kb = (str(last[i]), str(last[j]) if j is not None else "")
    return (len(items), ka, kb)


def _git_head() -> str:
    try:
        return subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=str(REPO),
                              capture_output=True, text=True, timeout=10).stdout.strip()
    except Exception:  # noqa: BLE001
        return ""


def _write_audit(api: str, period: str, info: dict):
    """把本次拉取的码名清单落盘。失败**不阻断取数**，但把原因写进返回值。"""
    try:
        AUDIT_DIR.mkdir(parents=True, exist_ok=True)
        ts = datetime.now().strftime("%Y%m%dT%H%M%S")
        p = AUDIT_DIR / ("codes_%s_%s_%s.json" % (api, period, ts))
        p.write_text(json.dumps(info, ensure_ascii=False, indent=1), encoding="utf-8")
        return str(p)
    except Exception as e:  # noqa: BLE001
        return "ERROR %s: %s" % (type(e).__name__, str(e)[:150])


def fetch_all(tok: str, api: str, period: str) -> dict:
    """按 offset 翻页。停止条件（四选一，都写进 stop_reason）：
    empty_page（回来 0 行）/ short_page（少于 PAGE）/ repeated_page（与已见页指纹相同）
    / max_pages（触到 MAX_PAGES 硬上限，防服务端忽略 offset 时死循环）。
    每次调用写一份码名清单到 AUDIT_DIR（t70 / G-2）。
    """
    items: list = []
    fields: list = []
    offset = 0
    pages = 0
    seen = set()
    offset_trace: list = []
    page_rows: list = []
    page_code_counts: list = []

    def _finish(code, msg, reason):
        ci = fields.index("ts_code") if (fields and "ts_code" in fields) else None
        codes = sorted({str(r[ci]) for r in items}) if ci is not None else []
        info = {"api": api, "period": period,
                "fetched_at": datetime.now().astimezone().isoformat(timespec="seconds"),
                "git_head": _git_head(), "pages": pages, "PAGE": PAGE, "rows": len(items),
                "stop_reason": reason, "offset_trace": offset_trace,
                "page_rows": page_rows, "page_code_counts": page_code_counts,
                "fields_ok": bool(fields) and "ts_code" in fields,
                "code_count": len(codes), "codes": codes,
                "code": code, "msg": msg}
        audit = _write_audit(api, period, info)
        out = {"code": code, "msg": msg, "fields": fields, "items": items, "pages": pages,
               "stop_reason": reason,
               "fields_ok": bool(fields) and "ts_code" in fields,
               "code_count": len(codes), "audit": audit}
        if audit is None or audit.startswith("ERROR"):
            out["audit_write_failed"] = audit
            print("  WARN 码名清单落盘失败: %s" % audit, flush=True)
        return out

    while True:
        offset_trace.append(offset)
        r = fetch(tok, api, period, offset, PAGE)
        pages += 1
        if r["code"] != 0:
            return _finish(r["code"], r["msg"], "error")
        fields = r["fields"] or fields
        got = r["items"]
        items.extend(got)
        page_rows.append(len(got))
        ci = r["fields"].index("ts_code") if (r["fields"] and "ts_code" in r["fields"]) else None
        page_code_counts.append(len({str(x[ci]) for x in got}) if ci is not None else 0)
        if not got:
            return _finish(0, "", "empty_page")
        fp = _fp(got, r["fields"])
        if fp is not None and fp in seen:      # 只比「拿得到指纹」的页
            return _finish(0, "", "repeated_page")
        if fp is not None:
            seen.add(fp)
        if len(got) < PAGE:
            return _finish(0, "", "short_page")
        if pages >= MAX_PAGES:
            return _finish(0, "达到 MAX_PAGES=%d" % MAX_PAGES, "max_pages")
        offset += len(got)


def fname(ts_code: str) -> str:
    return ts_code.replace(".", "_") + ".parquet"


def merge_store(store: str, fields: list[str], items: list[list], dry_run: bool) -> dict:
    d = DATA / store
    kcols = KEY_COLS_BY_TABLE.get(store, KEY_COLS)   # 2026-12-12：键按表取，未列出表沿用默认
    files = list(d.glob("*.parquet"))  # noqa: F841 - 既有未使用变量（批2不改行为）
    by_code = defaultdict(list)
    for row in items:
        rec = dict(zip(fields, row))
        by_code[rec.get("ts_code")].append(rec)
    written = skipped = created = 0
    skips = []                       # 2026-12-13 t65：第 4 条起不再丢弃，全量留存待查
    t0 = time.time()
    for i, (code, rows) in enumerate(by_code.items(), 1):
        if not code:
            continue
        f = d / fname(code)
        try:
            if f.exists():
                old = pq.read_table(f)
                old_rows = old.to_pylist()
                # 2026-12-13 t62：用「上游 fields ∪ 旧文件列」的并集。旧文件永远不含上游新增列，
                # 只按 old.schema.names 写回会把它们静默丢弃（fina_indicator 89.8% 文件缺
                # update_flag 即此：tie-break 的修正版优先写盘后不留痕，留存率永远 1~4%）。
                schema_cols = list(dict.fromkeys(list(fields or []) + list(old.schema.names)))
            else:
                old_rows, schema_cols = [], fields
                created += 1
            # 去重：按表键取唯一；同键按 (update_flag, ann_date) 字典序取大（修正版优先）
            merged = {}
            for r in old_rows:
                key = tuple(str(r.get(k) if r.get(k) is not None else "") for k in kcols)
                merged[key] = r
            for r in rows:
                key = tuple(str(r.get(k) if r.get(k) is not None else "") for k in kcols)
                prev = merged.get(key)
                if prev is None or _version_rank(r) >= _version_rank(prev):
                    merged[key] = r
            out_rows = list(merged.values())
            if not dry_run:
                cols = schema_cols
                table = pa.table({c: [r.get(c) for r in out_rows] for c in cols})
                tmp = f.with_suffix(".parquet.tmp")
                pq.write_table(table, tmp)
                tmp.replace(f)
                written += 1
        except Exception as e:  # noqa: BLE001
            skipped += 1
            skips.append({"code": code, "file": f.name,
                          "exc": "%s: %s" % (type(e).__name__, str(e)[:200])})
            if skipped <= 3:
                print("  SKIP", code, type(e).__name__, str(e)[:80])
        if i % 1000 == 0:
            print("  [%s] %d/%d written=%d skipped=%d %.0fs" % (store, i, len(by_code), written, skipped, time.time() - t0), flush=True)
    if skips:                        # 2026-12-13 t65：控制台只打一行汇总，明细全量落盘可查
        # 2026-12-13 t66：从 C:\Temp 改到仓内 quant_backtest/var/（已 gitignore）—— C:\Temp 会被清理，
        # 「明细可查」必须活过重启。
        _d = DATA.parent / "var" / "fin_sync_skips"
        _d.mkdir(parents=True, exist_ok=True)
        _p = _d / ("fin_sync_skips_%s_%s.json"
                   % (store, datetime.now().strftime("%Y%m%d_%H%M%S")))
        _p.write_text(json.dumps(skips, ensure_ascii=False, indent=1), encoding="utf-8")
        print("  SKIPPED %d 个文件未写入，明细: %s" % (skipped, _p), flush=True)
    return {"store": store, "stocks": len(by_code), "written": written, "created": created,
            "skipped": skipped, "seconds": round(time.time() - t0, 1)}


def _merge_freshness(old: dict, fresh: dict) -> dict:
    """逐表浅合并 freshness 记录：只覆盖 fresh 提供的字段，其余原样保留。

    2026-12-12 t54 事故：原实现 `old.update(fresh)` 是**整条替换**，会把本次没提供的
    `latest_ann_date` 抹掉（t21 实测四表 20261030 → None，导致 dw_dashboard 的 lag_ann 变 None）。
    """
    out = dict(old or {})
    for store, entry in (fresh or {}).items():
        cur = dict(out.get(store) or {})
        cur.update(entry)
        out[store] = cur
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--period", default="20260930")
    ap.add_argument("--stores", default="income,balancesheet,cashflow,fina_indicator")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)
    stores = [s.strip() for s in args.stores.split(",") if s.strip() in APIS]
    tok = token()
    KG_TAIL = KG.read_text(encoding="utf-8", errors="replace").splitlines()[-3:] if KG.exists() else []
    if any("in_progress" in x for x in KG_TAIL):
        print("kg 日志有进行中操作，停止", file=sys.stderr)
        return 3
    results = []
    for store in stores:
        r = fetch_all(tok, APIS[store], args.period)
        ap = r.get("audit")
        ap_txt = "NO_AUDIT" if (not ap or str(ap).startswith("ERROR")) else "audit_written"
        print("[%s] %s rows=%d pages=%d stop=%s codes=%s %s code=%s %s"
              % (store, APIS[store], len(r["items"]), r.get("pages"), r.get("stop_reason"),
                 r.get("code_count"), ap_txt, r["code"], r["msg"]), flush=True)
        if ap and not str(ap).startswith("ERROR"):
            print("  清单: %s" % ap, flush=True)
        if r["code"] != 0 or not r["items"]:
            results.append({"store": store, "error": r["msg"] or "no rows", "rows": 0})
            continue
        res = merge_store(store, r["fields"], r["items"], args.dry_run)
        res["rows"] = len(r["items"])
        results.append(res)
    KG.open("a", encoding="utf-8").write(
        "fin_report_sync period=%s stores=%s dry_run=%s %s\n" % (
            args.period, ",".join(stores), args.dry_run,
            datetime.now().astimezone().isoformat(timespec="seconds")))
    freshness_error = None
    try:
        fresh = {}
        for res in results:
            if res.get("store") and res.get("rows"):
                fresh[res["store"]] = {"report_period": args.period, "rows": res.get("rows"),
                                       "updated_at": datetime.now().astimezone().isoformat(timespec="seconds")}
        if fresh and not args.dry_run:
            fp = DATA / "_fin_freshness.json"
            try:
                old = json.loads(fp.read_text(encoding="utf-8"))
            except FileNotFoundError:
                old = {}                 # 首次运行：文件确实不存在，才允许当空
            except Exception as e:       # noqa: BLE001
                # 2026-12-13 t66：读失败**绝不回写** —— 原来当空处理会把整表覆盖成空 dict（丢数据）。
                raise RuntimeError("freshness 读取失败，本次跳过回写: %s: %s"
                                   % (type(e).__name__, e)) from e
            old = _merge_freshness(old, fresh)
            fp.write_text(json.dumps(old, ensure_ascii=False, indent=1), encoding="utf-8")
    except Exception as e:  # noqa: BLE001
        # 2026-12-13 t65：原来是 pass —— 写盘失败完全不可见。改为留声 + 进汇总计数。
        freshness_error = "%s: %s" % (type(e).__name__, str(e)[:200])
        print("  WARN _fin_freshness 回写失败: %s" % freshness_error, flush=True)
    payload = {"period": args.period, "dry_run": args.dry_run, "results": results}
    # 2026-12-13 t67：两种失败分两个字段 —— skipped=本地读写不了，errors=上游没给/请求失败。
    skipped_total = (sum(int(r.get("skipped") or 0) for r in results)
                     + (1 if freshness_error else 0))
    errors_total = sum(1 for r in results if r.get("error"))
    if skipped_total:
        payload["skipped_total"] = skipped_total
    if errors_total:
        payload["errors_total"] = errors_total
    print(json.dumps(payload, ensure_ascii=False, indent=1), flush=True)
    # 退出码（t67，按 captain 批准映射）：0 正常 / 4 有文件被 skip / 5 上游没给或 freshness 失败
    if freshness_error or errors_total:
        return 5
    return 4 if skipped_total else 0


if __name__ == "__main__":
    sys.exit(main())
