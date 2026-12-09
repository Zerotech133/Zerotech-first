#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""I2 · 关联集构建（实例一接线 · 第二段）

## 职责

对每一条触发（因子撞出的票），**立刻**拼出它的关联集：
属于什么题材、与同批哪些票共振、在图谱里有哪些关系。

这一步不写任何结论、不做评级 —— 只把"这一坨东西关联到什么"摊平，
让第三段（评级）有可复算的输入。

## 数据源（全部只读）

| 槽位 | 来源 | 实测时效 |
|---|---|---|
| `industry` | 台账自带（实测 0% 空） | 与 batch 同日 |
| `themes` | `quant_backtest/data/tdx/ts_kpl_concept_cons/part_*.parquet` | 最新分区 trade_date |
| `kg_relations` | `quant_backtest/data/tushare/_jev_kg/{day}_{board}_{kind}.json` | 快照 day |
| `batch_cluster` | 触发文件本身（批内 group by） | 与 batch 同日 |

## ★四个必须说清的时效坑

1. **题材表最新分区未必是"当日"**。实测 `part_0047.parquet` 的 trade_date 是
   20261207，而 batch 是 20261208 —— **lag 1 天**。题材归属是慢变量（票属于
   "半导体"不会天天变），用最新可得分区是合理的，但**必须显式写 asof 与 lag_days**，
   绝不冒充当日。

2. **图谱快照严重滞后**。`_jev_kg/` 最新是 20261109，比 batch 晚 **30 天**；
   且只覆盖部分板块（实测 48 个文件、两种 kind）。取不到就标 `missing:kg_snapshot`，
   取到但滞后过大则标 `degraded:kg_stale_{N}d`。**不静默、不假装是当日。**

3. **题材表分区行数会腰斩，成分数不会**。实测 part_0044（13971 行）与
   part_0046（28226 行）差一倍，但不同成分数分别是 4375 / 4386 —— 差的是
   **每成分的记录条数**，不是覆盖面。所以完整性判据用 **distinct con_code 数**，
   不用行数。

4. **图谱板块名与台账 industry 名对得上靠的是"中文名原样"**。
   `snap_path` 只把非中文数字字母的字符替换成 `_`，而台账 industry 全是中文，
   所以文件名里的板块名 == 台账 industry。若日后 industry 出现英文/含符号名，
   这里会失配 —— 失配表现为 `missing:kg_snapshot`，不会串到别的板块。

## 产物

    C:/aios/data/factor_bridge/relset/relset_{batch}_{ts_code}.json
    C:/aios/data/factor_bridge/relset/report_{batch}.md

## 用法

    python tools/factor_bridge_i2.py --batch 20261208
    python tools/factor_bridge_i2.py --batch 20261208 --force

只读，不写 DATA1 仓。
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import sys
from datetime import datetime

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO not in sys.path:
    sys.path.insert(0, REPO)

THEME_DIR = os.path.join(REPO, "quant_backtest", "data", "tdx", "ts_kpl_concept_cons")
KG_DIR = os.path.join(REPO, "quant_backtest", "data", "tushare", "_jev_kg")
TRIG_DIR = os.path.join(REPO, "data", "factor_bridge", "triggers")
OUT_DIR = os.path.join(REPO, "data", "factor_bridge", "relset")

KG_STALE_DAYS = 7          # 图谱快照滞后超过这个天数算降级
THEME_STALE_DAYS = 5       # 题材快照滞后超过这个天数算降级


# ── 题材索引 ─────────────────────────────────────────────────
def pick_theme_partition(theme_dir: str = THEME_DIR) -> tuple:
    """选 trade_date 最大的 parquet 分区 → (path, trade_date, n_distinct_con)。

    分区文件名 part_XXXX 与日期不同序（part_0044 是 1130、part_0045 是 1202），
    所以必须读列取最大 trade_date，不能按文件名猜。
    """
    try:
        import pandas as pd
    except Exception as exc:  # noqa: BLE001
        print("[i2] pandas 不可用: %s" % exc, file=sys.stderr)
        return None, None, 0
    files = sorted(glob.glob(os.path.join(theme_dir, "part_*.parquet")))
    if not files:
        return None, None, 0
    best = (None, None, 0)
    for f in files:
        try:
            df = pd.read_parquet(f, columns=["trade_date", "con_code"])
        except Exception as exc:  # noqa: BLE001
            print("[i2] 跳过读不动的分区 %s: %s" % (os.path.basename(f), exc), file=sys.stderr)
            continue
        if df.empty:
            continue
        day = str(df["trade_date"].iloc[0])
        n_distinct = int(df["con_code"].nunique())
        if best[1] is None or day > best[1]:
            best = (f, day, n_distinct)
    return best


def build_theme_index(theme_dir: str = THEME_DIR) -> tuple:
    """→ ({con_code6: [题材…]}, 快照元信息)。取最新分区。"""
    path, day, n_distinct = pick_theme_partition(theme_dir)
    meta = {"status": "ok", "asof": day, "partition": os.path.basename(path) if path else None,
            "n_distinct_con": n_distinct, "n_rows": 0}
    if not path:
        meta["status"] = "missing"
        return {}, meta
    try:
        import pandas as pd
    except Exception as exc:  # noqa: BLE001
        meta["status"] = "missing"
        meta["error"] = str(exc)
        return {}, meta
    df = pd.read_parquet(path)
    meta["n_rows"] = int(len(df))
    idx: dict = {}
    for row in df.itertuples(index=False):
        code = str(getattr(row, "con_code", "") or "")[:6]
        if not code:
            continue
        tname = str(getattr(row, "name", "") or "")
        tcode = str(getattr(row, "ts_code", "") or "")
        hot = getattr(row, "hot_num", None)
        try:
            hot = float(hot) if hot is not None else None
        except Exception:  # noqa: BLE001
            hot = None
        idx.setdefault(code, []).append({"theme": tname, "theme_code": tcode, "hot_num": hot})
    for v in idx.values():
        v.sort(key=lambda x: (-(x["hot_num"] or 0), x["theme"]))
    return idx, meta


# ── 图谱快照索引 ─────────────────────────────────────────────
def build_kg_index(kg_dir: str = KG_DIR) -> dict:
    """扫描 _jev_kg 目录 → {board: {day, path, kind}}（同 board 取 day 最大）。"""
    out: dict = {}
    if not os.path.isdir(kg_dir):
        return out
    for p in glob.glob(os.path.join(kg_dir, "*.json")):
        base = os.path.basename(p)[:-5]
        parts = base.split("_", 2)
        if len(parts) < 3:
            continue
        day, board, kind = parts[0], parts[1], parts[2]
        if not (day.isdigit() and len(day) == 8):
            continue
        cur = out.get(board)
        if cur is None or day > cur["day"]:
            out[board] = {"day": day, "path": p, "kind": kind}
    return out


def load_kg_for(board: str, kg_index: dict):
    """编译某板块的 KG；取不到返回 (None, 原因)。"""
    ent = kg_index.get(board)
    if not ent:
        return None, "missing:kg_snapshot"
    try:
        sys.path.insert(0, os.path.join(REPO, "portal"))
        import jev_kg  # noqa: WPS433
        kg = jev_kg.from_snapshot(ent["path"])
        return kg, None
    except Exception as exc:  # noqa: BLE001
        return None, "missing:kg_snapshot(%s)" % exc


# ── 关联集 ───────────────────────────────────────────────────
def days_between(d1: str, d2: str) -> int:
    """两个日期相差天数（d2 - d1）。解析不了返回 -1。

    容错三种输入形态（都真实可能踩到）：
      - '20261208'  台账 batch 号、parquet trade_date、kg 快照 day（无横杠）
      - '2026-12-08' 某些 parquet 版本把 trade_date 解析成 date/Timestamp 后 str() 的结果
      - datetime / date 对象
    任何一种解析失败都返回 -1（**表示"测不出"，不得当成 0 天**）。
    """
    def _p(x):
        if x is None:
            return None
        if hasattr(x, "strftime"):
            try:
                return datetime.strptime(x.strftime("%Y%m%d"), "%Y%m%d")
            except Exception:  # noqa: BLE001
                return None
        s = str(x).strip()
        s = s.split("T")[0].split(" ")[0]
        if len(s) == 8 and s.isdigit():
            fmt = "%Y%m%d"
        elif len(s) == 10 and s[4] == "-" and s[7] == "-":
            fmt = "%Y-%m-%d"
        else:
            return None
        try:
            return datetime.strptime(s, fmt)
        except Exception:  # noqa: BLE001
            return None

    a, b = _p(d1), _p(d2)
    if a is None or b is None:
        return -1
    return (b - a).days


def build_relset(trg: dict, theme_idx: dict, theme_meta: dict,
                 kg_cache: dict, kg_index: dict, batch_stats: dict) -> dict:
    """一条触发 → 一份关联集。四个槽位，缺项显式列名。"""
    code_full = str(trg.get("ts_code") or "")
    code = code_full[:6]
    batch = str(trg.get("batch") or "")
    missing: list = []
    degraded: list = []

    # ── 槽位 1：industry（台账自带）
    ind = str(trg.get("industry") or "")
    industry = {"value": ind, "status": "ok" if ind else "missing"}
    if not ind:
        missing.append("industry")

    # ── 槽位 2：themes（题材成分，最新分区）
    themes = []
    if theme_meta.get("status") != "ok":
        themes_slot = {"value": [], "status": "missing", "asof": theme_meta.get("asof")}
        missing.append("theme_snapshot")
    else:
        themes = theme_idx.get(code) or []
        lag = days_between(theme_meta.get("asof"), batch)
        themes_slot = {
            "value": [t["theme"] for t in themes],
            "status": "ok",
            "asof": theme_meta.get("asof"),
            "lag_days": lag,
            "n_distinct_con": theme_meta.get("n_distinct_con"),
            "detail": themes,
        }
        if lag > THEME_STALE_DAYS:
            themes_slot["status"] = "stale"
            degraded.append("theme_stale_%dd" % lag)
        if not themes:
            # 该票不属于任何题材 —— 这是事实，不是缺失
            themes_slot["not_in_any_theme"] = True

    # ── 槽位 3：kg_relations（按 industry 板块编译图谱）
    kg_slot = {"value": [], "status": "missing", "asof": None, "count": 0, "preds": {}}
    if not ind:
        missing.append("kg_snapshot")
        kg_slot["reason"] = "无 industry，无法定位板块快照"
    else:
        if ind not in kg_cache:
            kg_cache[ind] = load_kg_for(ind, kg_index)
        kg, reason = kg_cache[ind]
        if kg is None:
            kg_slot["reason"] = reason
            # missing 数组统一存**纯槽位名**（数组名已是 missing，不重复前缀）
            missing.append(reason.split("(")[0].replace("missing:", ""))
        else:
            try:
                rels = kg.of_code(code)
            except Exception as exc:  # noqa: BLE001
                rels = []
                kg_slot["reason"] = "of_code 失败: %s" % exc
            preds: dict = {}
            for r in rels:
                p = str(r.get("pred") or "?")
                preds[p] = preds.get(p, 0) + 1
            kg_slot = {
                "value": [{"pred": r.get("pred"), "subj": r.get("subj"),
                           "obj": r.get("obj"), "t": r.get("t"),
                           "delta_min": r.get("delta_min")} for r in rels[:50]],
                "status": "ok",
                "asof": kg.day,
                "count": len(rels),
                "preds": preds,
                "board": ind,
            }
            lag = days_between(kg.day, batch)
            kg_slot["lag_days"] = lag
            if lag > KG_STALE_DAYS:
                kg_slot["status"] = "stale"
                degraded.append("kg_stale_%dd" % lag)

    # ── 槽位 4：batch_cluster（批内共振）
    st = batch_stats.get(code, {})
    cluster = {
        "industry_peers": st.get("industry_peers", []),
        "theme_peers": st.get("theme_peers", []),
        "cluster_size": st.get("cluster_size", 0),
        "theme_cluster_size": st.get("theme_cluster_size", 0),
        "of_batch": st.get("of_batch", 0),
        "shared_themes": st.get("shared_themes", []),
    }
    if not cluster["of_batch"]:
        missing.append("batch_cluster")

    return {
        "relset_id": "rel-%s-%s-%s" % (batch, trg.get("src"), code),
        "trigger_id": trg.get("trigger_id"),
        "batch": batch,
        "src": trg.get("src"),
        "ts_code": code_full,
        "ts_code6": code,
        "name": trg.get("name"),
        "rank": trg.get("rank"),
        "score": trg.get("score"),
        "exec": trg.get("exec"),
        "attribution_status": trg.get("attribution_status"),
        "industry": industry,
        "themes": themes_slot,
        "kg_relations": kg_slot,
        "batch_cluster": cluster,
        "missing": sorted(set(missing)),
        "degraded": sorted(set(degraded)),
        "built_at": datetime.now().strftime("%Y-%m-%dT%H:%M:%S+08:00"),
    }


# ── 批内统计（共振） ─────────────────────────────────────────
def compute_batch_stats(triggers: list, theme_idx: dict) -> dict:
    """批内共振：同 industry 的同伙、与本票共享题材的同伙。"""
    of_batch = len(triggers)
    by_industry: dict = {}
    code_theme: dict = {}
    for t in triggers:
        code = str(t.get("ts_code") or "")[:6]
        ind = str(t.get("industry") or "")
        by_industry.setdefault(ind, []).append(code)
        code_theme[code] = {x["theme"] for x in (theme_idx.get(code) or [])}
    stats: dict = {}
    for t in triggers:
        code = str(t.get("ts_code") or "")[:6]
        ind = str(t.get("industry") or "")
        ind_peers = [c for c in by_industry.get(ind, []) if c != code]
        my_themes = code_theme.get(code, set())
        th_peers = []
        shared: dict = {}
        for other, ots in code_theme.items():
            if other == code:
                continue
            inter = my_themes & ots
            if inter:
                th_peers.append(other)
                for x in inter:
                    shared.setdefault(x, []).append(other)
        stats[code] = {
            "industry_peers": sorted(ind_peers),
            "theme_peers": sorted(th_peers),
            "cluster_size": 1 + len(ind_peers),
            "theme_cluster_size": 1 + len(th_peers),
            "of_batch": of_batch,
            "shared_themes": sorted(shared.keys()),
        }
    return stats


# ── 产物 ─────────────────────────────────────────────────────
def write_relset(rel: dict, out_dir: str = OUT_DIR) -> str:
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, "relset_%s_%s.json" % (rel["batch"], rel["ts_code"]))
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(rel, fh, ensure_ascii=False, indent=1)
    os.replace(tmp, path)
    return path


def write_report(rels: list, batch: str, theme_meta: dict, out_dir: str = OUT_DIR) -> str:
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, "report_%s.md" % batch)
    lines = [
        "# 关联集报告 · batch %s" % batch,
        "",
        "- 关联集条数：**%d**" % len(rels),
        "- 题材快照 asof：`%s`（distinct 成分 %s）"
        % (theme_meta.get("asof"), theme_meta.get("n_distinct_con")),
        "",
        "| # | ts_code | 名称 | 行业 | rank | 题材 | 同行业簇 | 题材簇 | 图谱关系 | 缺失 | 降级 |",
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for i, r in enumerate(rels, 1):
        th = ", ".join(r["themes"]["value"][:4]) or "—"
        if len(r["themes"]["value"]) > 4:
            th += " …(+%d)" % (len(r["themes"]["value"]) - 4)
        lines.append("| %d | `%s` | %s | %s | %s | %s | %d/%d | %d | %s | %s | %s |" % (
            i, r["ts_code"], r.get("name") or "", (r["industry"].get("value") or "—"),
            r.get("rank") if r.get("rank") is not None else "—",
            th,
            r["batch_cluster"]["cluster_size"], r["batch_cluster"]["of_batch"],
            r["batch_cluster"]["theme_cluster_size"],
            (str(r["kg_relations"]["count"]) + " (" + r["kg_relations"]["status"] + ")")
            if r["kg_relations"]["status"] != "missing" else "—",
            ", ".join(r["missing"]) or "—",
            ", ".join(r["degraded"]) or "—",
        ))
    lines += [
        "",
        "> 题材簇 = 本批内与该票共享至少一个题材的票数（含自己）。",
        "> 簇大说明这一批不是 %d 个独立信号，而是少数题材共振 + 陪跑。" % len(rels),
        "",
    ]
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        fh.write("\n".join(lines))
    os.replace(tmp, path)
    return path


# ── 主流程 ───────────────────────────────────────────────────
def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="I2 关联集构建（只读）")
    ap.add_argument("--batch", action="append", default=[], help="批次，可多次")
    ap.add_argument("--trigger-dir", default=TRIG_DIR)
    ap.add_argument("--out-dir", default=OUT_DIR)
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args(argv)

    if not args.batch:
        print("[i2] 必须指定 --batch", file=sys.stderr)
        return 2

    theme_idx, theme_meta = build_theme_index()
    kg_index = build_kg_index()
    kg_cache: dict = {}
    print("[i2] 题材快照 asof=%s distinct=%s；图谱快照板块 %d 个"
          % (theme_meta.get("asof"), theme_meta.get("n_distinct_con"), len(kg_index)))

    n_written = 0
    for batch in args.batch:
        tpath = os.path.join(args.trigger_dir, "trigger_%s.jsonl" % batch)
        if not os.path.exists(tpath):
            print("[i2] 找不到触发文件: %s（先跑 I1）" % tpath, file=sys.stderr)
            return 2
        triggers = []
        with open(tpath, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if line:
                    triggers.append(json.loads(line))
        if not triggers:
            print("[i2] 批次 %s 无触发" % batch)
            continue

        stats = compute_batch_stats(triggers, theme_idx)
        rels = []
        for t in triggers:
            rels.append(build_relset(t, theme_idx, theme_meta, kg_cache, kg_index, stats))
            write_relset(rels[-1], args.out_dir)

        rpath = write_report(rels, batch, theme_meta, args.out_dir)
        miss = sum(1 for r in rels if r["missing"])
        deg = sum(1 for r in rels if r["degraded"])
        print("[i2] batch=%s 关联集 %d 条 → %s" % (batch, len(rels), args.out_dir))
        print("[i2]   有缺失 %d 条，有降级 %d 条；报告: %s" % (miss, deg, rpath))
        n_written += len(rels)

    print("[i2] 完成：共写出 %d 份关联集" % n_written)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
