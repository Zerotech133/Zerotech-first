# -*- coding: utf-8 -*-
"""tushare 历史补数脚本（#4 / #5 的执行载体）。

当前状态：**未执行** —— vault 里的 token 不可用。
  · `TUSHARE_MCP_TOKEN_ENC` 指向 `C:\\项目\\_vault\\secrets.enc\\mcp\\tushare_mcp_token.age`（age 加密，本机无 age 工具）
  · `ROTATION_FILLBACK.env` 的 `R1_TUSHARE_TOKEN` / `R1_TUSHARE_MCP_TOKEN` 为空值
  · 实测 api.tushare.pro 全部返回 40101「您的token不对」

拿到有效 token 后，直接跑这些命令即可补齐：
    set TUSHARE_TOKEN=xxxxx
    python tushare_backfill.py stk_limit    --start 20230904 --end 20261117 --apply
    python tushare_backfill.py suspend_d    --start 20230904 --end 20261117 --apply
    python tushare_backfill.py daily_basic  --start 20150101 --end 20221231 --apply
    python tushare_backfill.py moneyflow    --start 20150101 --end 20221231 --apply

设计要点
--------
· 断点续跑：每次先查 PG 已有 (ts_code, trade_date) 的日期集合，跳过已完成的交易日
· 限速：tushare 单次 5000 行上限、每分钟调用配额有限，按日分批 + 可配置 sleep
· fail-visible：接口报错即整批中止并打印原始 msg，不静默跳过
"""
from __future__ import annotations

import io
import json
import os
import sys
import time
import urllib.request

OUT_DEFAULT = r"C:\Temp\tushare_backfill_log.txt"

ENVF = r"C:\项目\zhice-os-v2-windows-20260920\code\.env.local"

# 每个数据集：接口名 / PG 表 / 列映射
SPECS = {
    "stk_limit": {
        "api": "stk_limit",
        "table": "v2_stk_limit",
        "cols": ["ts_code", "trade_date", "up_limit", "down_limit", "source"],
        "fields": "ts_code,trade_date,up_limit,down_limit",
    },
    "suspend_d": {
        "api": "suspend_d",
        "table": "v2_suspend_d",
        "cols": ["ts_code", "trade_date", "suspend_timing", "suspend_type", "source"],
        "fields": "ts_code,trade_date,suspend_timing,suspend_type",
    },
    "daily_basic": {
        "api": "daily_basic",
        "table": "v2_daily_basic",
        "cols": ["ts_code", "trade_date", "close", "turnover_rate", "turnover_rate_f",
                 "volume_ratio", "pe", "pe_ttm", "pb", "ps", "ps_ttm", "dv_ratio", "dv_ttm",
                 "total_share", "float_share", "free_share", "total_mv", "circ_mv",
                 "source", "created_at"],
        "fields": ("ts_code,trade_date,close,turnover_rate,turnover_rate_f,volume_ratio,"
                   "pe,pe_ttm,pb,ps,ps_ttm,dv_ratio,dv_ttm,total_share,float_share,"
                   "free_share,total_mv,circ_mv"),
    },
    "moneyflow": {
        "api": "moneyflow",
        "table": "v2_moneyflow",
        "cols": ["ts_code", "trade_date", "buy_sm_vol", "buy_sm_amount", "sell_sm_vol",
                 "sell_sm_amount", "buy_md_vol", "buy_md_amount", "sell_md_vol", "sell_md_amount",
                 "buy_lg_vol", "buy_lg_amount", "sell_lg_vol", "sell_lg_amount",
                 "buy_elg_vol", "buy_elg_amount", "sell_elg_vol", "sell_elg_amount",
                 "net_mf_vol", "net_mf_amount", "source", "created_at"],
        "fields": ("ts_code,trade_date,buy_sm_vol,buy_sm_amount,sell_sm_vol,sell_sm_amount,"
                   "buy_md_vol,buy_md_amount,sell_md_vol,sell_md_amount,"
                   "buy_lg_vol,buy_lg_amount,sell_lg_vol,sell_lg_amount,"
                   "buy_elg_vol,buy_elg_amount,sell_elg_vol,sell_elg_amount,"
                   "net_mf_vol,net_mf_amount"),
    },
}


def get_token() -> str:
    t = os.environ.get("TUSHARE_TOKEN", "").strip()
    if t:
        return t
    # 兜底：从 vault 明文读（当前为空，仅为将来留口）
    p = r"C:\项目\_vault\secrets\ROTATION_FILLBACK.env"
    if os.path.exists(p):
        for ln in io.open(p, encoding="utf-8", errors="replace").read().splitlines():
            if ln.startswith("R1_TUSHARE_TOKEN="):
                return ln.split("=", 1)[1].strip()
    return ""


def api(token, endpoint, params, fields):
    body = {"api_name": endpoint, "token": token, "params": params, "fields": fields}
    req = urllib.request.Request("http://api.tushare.pro",
                                 data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read().decode())


def get_dsn():
    for ln in io.open(ENVF, encoding="utf-8").read().splitlines():
        if ln.strip().startswith("DB_MAIN_URL="):
            return ln.split("=", 1)[1].strip().replace("postgresql+psycopg2://", "postgresql://", 1)
    raise RuntimeError("DB_MAIN_URL not found")


def trade_days(token, start, end) -> list[str]:
    r = api(token, "trade_cal", {"exchange": "SSE", "start_date": start,
                                 "end_date": end, "is_open": "1"}, "cal_date,is_open")
    if r.get("code") != 0:
        raise RuntimeError(f"trade_cal failed: {r.get('msg')}")
    return [x[0] for x in (r["data"]["items"] or [])]


def main(argv):
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("dataset", choices=sorted(SPECS))
    ap.add_argument("--start", required=True)
    ap.add_argument("--end", required=True)
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--sleep", type=float, default=0.35, help="每交易日请求间隔秒")
    a = ap.parse_args(argv)

    log = []
    def L(s=""):
        log.append(str(s))
        print(s, flush=True)

    token = get_token()
    if not token:
        L("错误：没有有效 tushare token。请先 set TUSHARE_TOKEN=xxxxx")
        return 2

    spec = SPECS[a.dataset]
    L(f"数据集 {a.dataset} → {spec['table']}  {a.start}..{a.end}")

    import psycopg2
    con = psycopg2.connect(get_dsn(), connect_timeout=10)
    con.autocommit = False
    cur = con.cursor()

    cur.execute(f"select distinct trade_date from {spec['table']} where trade_date between %s and %s",
                (f"{a.start[:4]}-{a.start[4:6]}-{a.start[6:]}", f"{a.end[:4]}-{a.end[4:6]}-{a.end[6:]}"))
    have = {d.strftime("%Y%m%d") for (d,) in cur.fetchall()}
    L(f"PG 已有交易日: {len(have)}")

    days = [d for d in trade_days(token, a.start, a.end) if d not in have]
    L(f"待补交易日: {len(days)}")

    if not a.apply:
        L("[DRY-RUN] 加 --apply 执行")
        con.close()
        io.open(OUT_DEFAULT, "w", encoding="utf-8").write("\n".join(log))
        return 0

    TS = "now()"
    total = 0
    for i, d in enumerate(days, 1):
        r = api(token, spec["api"], {"trade_date": d}, spec["fields"])
        if r.get("code") != 0:
            L(f"  接口失败 {d}: {r.get('msg')}")
            break
        data = r.get("data") or {}
        items = data.get("items") or []
        if not items:
            L(f"  {d}: 0 行")
            time.sleep(a.sleep)
            continue
        buf = []
        for row in items:
            vals = list(row)
            # trade_date YYYYMMDD → ISO
            vals[1] = f"{vals[1][0:4]}-{vals[1][4:6]}-{vals[1][6:8]}"
            vals.append("tushare")
            if "created_at" in spec["cols"]:
                vals.append(TS)
            buf.append("\t".join("\\N" if v is None else str(v) for v in vals))
        cols = [c for c in spec["cols"] if c != "created_at"]
        # 用临时表承接，避免 COPY 里写表达式
        cur.execute("drop table if exists _t")
        cur.execute(f"create temp table _t as select {','.join(cols)} from {spec['table']} where false")
        cur.copy_expert(f"copy _t ({','.join(cols)}) from stdin with (format text, null '\\N')",
                        io.BytesIO(("\n".join(buf) + "\n").encode("utf-8")))
        cur.execute(f"""insert into {spec['table']} ({','.join(cols)})
                        select {','.join(cols)} from _t on conflict do nothing""")
        ins = cur.rowcount
        con.commit()
        total += ins
        if i % 20 == 0 or i == len(days):
            L(f"  {i}/{len(days)} 交易日 | 累计插入 {total:,} 行 | 当前 {d} {ins} 行")
        time.sleep(a.sleep)

    cur.execute(f"select count(*) from {spec['table']}")
    L(f"\n完成：{spec['table']} 现有 {cur.fetchone()[0]:,} 行（本轮插入 {total:,}）")
    con.close()
    io.open(OUT_DEFAULT, "w", encoding="utf-8").write("\n".join(log))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
