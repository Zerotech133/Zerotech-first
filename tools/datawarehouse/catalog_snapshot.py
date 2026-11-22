# -*- coding: utf-8 -*-
"""目录快照：catalog（当前 v12）与来源资格 registry 一致性 + 物理漂移抽样（只读）。

用法：
    python tools/datawarehouse/catalog_snapshot.py --json
退出码：0=一致 / 1=发现漂移或登记陈旧 / 2=登记文件缺失

漂移口径（K-DATA-20261027-SMALL3，2026-11-20 T83 修订）：
- 文件数按 catalog `layout` 选扩展名：parquet/part/by_code/by_date/by_code_month/
  by_period/single → `*.parquet`；jsonl → `*.jsonl`；sqlite/pg 等库型不做文件数比对（files_na）；
- **空壳片不计**（T83）：parquet 片若 `num_rows == 0` 视为空壳，不计入「磁盘片数」。
  空壳由 `quarantine_empty_parquet.py`（T58）隔离，**不代表数据缺失**；
  与 `verify_tushare_sync` 的基线口径一致（T59 起那边已只数非空）。
  为控成本采用两段式：先按文件名快数（秒级），**只有 |diff|>1 时才对该表读 parquet footer
  重数非空片**；重数后与登记一致 → 降级 info（空壳不计），仍不一致 → 保持 warn 并给出三个数。
- 非文件型 store（`layout=pg` / `sqlite` / URI 形 store）：不查 store 存在性、不查文件数（na）；
- `verification_status=placeholder_empty` 且 files=0、store 不存在：归 info（**声明未采集**），
  不计 issue —— 它本来就没被采集，不是"丢了"；
- 差异分级：|diff|≤1 → drift_info（登记时点快照 vs 实时写，不计 issue）；
  |diff|>1 → drift_warn（计 issue）；登记 files 为 null/0 而磁盘>0 → drift_info；
- store 缺失始终报（missing_stores，计 issue）。
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common  # noqa: E402

SAMPLE_TABLES = 25
# T92：小表阈值。reg 小于它时，|diff|==1 已是不可忽略的相对损失（如 reg=2 掉 1 片 = 50%），
# 不再降级为 info，而是判 warn。
SMALL_TABLE_REL = 20
# T92：diff==0 的快路径不再"永远信任文件名"——距上次全量 footer 校验超过这么多天就强制读一次
# footer（每天最多一次全表读，成本可控；us_daily 这类超 60000 片的表由 count_nonempty 返回 -1
# 表示"不可知"，不会真去读几十万次）。
FULL_FOOTER_DAYS = 7
# 兜底全量校验的成本上限：片数超过它的表在 force_footer 路径下不读 footer（返回 -1 不可知），
# 以免把 CLI/MCP 调用拖进几十秒。片数差异 >=1 的按需路径仍用 count_nonempty_parquet 的
# 60000 上限（那里是"必须数准"的场景）。
FALLBACK_MAX_FILES = 3000
FULL_CHECK_PATH = Path(__file__).with_name(".catalog_full_check.json")

# layout → 物理文件扩展名；库型（sqlite/pg）与未知 layout 不做文件数比对
LAYOUT_EXT = {
    "parquet": ".parquet",
    "part": ".parquet",
    "by_code": ".parquet",
    "by_date": ".parquet",
    "by_code_month": ".parquet",
    "by_period": ".parquet",
    "single": ".parquet",
    "jsonl": ".jsonl",
}


def compare_sha(catalog_sha: str | None, registry: dict) -> dict:
    want = (registry or {}).get("catalog_sha256")
    return {"catalog_sha256": catalog_sha, "registry_catalog_sha256": want,
            "match": bool(catalog_sha and want and catalog_sha == want)}


def _count_files(store: Path, ext: str) -> int:
    """只数文件不读内容；store 本身是文件（single 布局）按 1 个算。"""
    if store.is_dir():
        return len(list(store.glob("*" + ext)))
    return 1


# 非文件型 store：catalog 里 store 写成 URI（pg://host:port/db/table）或布局本身就是库，
# 它们没有"分片文件"概念 —— 拿 Path(...).exists() 判会永远 False，误报 missing_store。
NON_FILE_LAYOUTS = {"pg", "postgres", "sqlite", "sqlite3", "db", "table", "view"}
URI_STORE_RE = re.compile(r"^[a-z][a-z0-9+.\-]*://", re.I)


def _is_nonfile_store(layout: str, raw_store: str) -> bool:
    return layout in NON_FILE_LAYOUTS or bool(URI_STORE_RE.match(str(raw_store or "")))


def _full_check_state() -> dict:
    try:
        with open(FULL_CHECK_PATH, encoding="utf-8") as f:
            got = json.load(f)
        return got if isinstance(got, dict) else {}
    except (OSError, ValueError):
        return {}


def full_check_due(today: str | None = None, days: int = FULL_FOOTER_DAYS) -> bool:
    """距上次全量 footer 校验是否已超过 days 天（从未校验 → 立刻到期）。"""
    last = str(_full_check_state().get("last_full") or "")
    if not last:
        return True
    today = today or dt.date.today().isoformat()
    try:
        d0 = dt.date.fromisoformat(last)
        d1 = dt.date.fromisoformat(today)
    except ValueError:
        return True
    return (d1 - d0).days >= days


def mark_full_check(today: str | None = None) -> None:
    """记下本次已做全量 footer 校验（写在模块同目录的隐藏点文件，不入 catalog）。"""
    today = today or dt.date.today().isoformat()
    try:
        with open(FULL_CHECK_PATH, "w", encoding="utf-8") as f:
            json.dump({"last_full": today}, f)
    except OSError as exc:  # 写不了不影响主流程（下次仍会到期重试）
        print("[warn] 无法写全量校验状态 %s: %s" % (FULL_CHECK_PATH.name, exc), file=sys.stderr)


def count_nonempty_parquet(store: Path, ext: str, limit_files: int = 60000) -> int:
    """只数 `num_rows > 0` 的 parquet 片（T83 口径：空壳片不计）。

    为什么需要：T58 隔离了 7.7 万个空壳片后，登记侧（只数非空）与磁盘侧（glob 全数）
    口径不一致 → 每次隔离后在跑的表都会漂 `drift_warn`。这里把磁盘侧也对齐到"非空"。
    为什么要 limit：us_daily 这类 2 万片的表全量读 footer 要几十秒；超限就返回 -1，
    由调用方保留"物理片数"并在输出里标注 `files_nonempty=-1`（诚实不可知，不猜）。
    """
    try:
        files = sorted(store.glob("*" + ext)) if store.is_dir() else [store]
    except OSError:
        return -1
    if len(files) > limit_files:
        return -1
    try:
        import pyarrow.parquet as pq  # noqa: WPS433 - 只在需要时导入
    except ImportError:
        return -1
    n = 0
    for f in files:
        try:
            if int(pq.ParquetFile(f).metadata.num_rows) > 0:
                n += 1
        except Exception:  # noqa: BLE001 - 读不了的片不计入非空，也不让整表失败
            continue
    return n


def drift_sample(catalog: dict, limit: int = SAMPLE_TABLES, force_footer: bool = False) -> list:
    """按 catalog layout 抽样比对 store 存在性与文件数（不读内容，必要才读 footer）。

    每行 file_check 取值：ok / info（空壳不计、占位表未采集、大表 ±1）/ warn /
    na（sqlite/pg 等库型跳过）/ store_missing（store 不存在，始终报）。

    2026-11-20 T92 修复（原实现有两处盲区）：
      ① 原 `|diff|>1` 才读 footer → 片数不变而非空片数变了（某片被写成空壳/隔离后放回）
         永远发现不了。现在 `|diff|>=1` 就读 footer；
      ② 原 `|diff|==1` 一律 info → 小表按相对比例可能是灾难性的（reg=2 掉 1 片 = 50%）。
         现在 `reg < SMALL_TABLE_REL` 时升级为 warn；
      ③ `diff==0` 快路径保留，但 `force_footer=True`（由 full_check_due 决定，默认 7 天一次）
         时同样读 footer 兜底。
    """
    rows = []
    tables = (catalog or {}).get("tables") or {}
    for name in sorted(tables)[:limit]:
        e = tables[name] or {}
        layout = str(e.get("layout") or "").strip().lower()
        raw_store = str(e.get("store") or "")
        store = Path(raw_store)
        if raw_store and not store.is_absolute():
            store = Path(common.REPO) / store  # task-77：相对 store 按主仓根解析（不依赖 cwd）
        reg = e.get("files")
        item = {"table": name, "layout": layout or None,
                "store_exists": bool(raw_store) and store.exists(),
                "files_registered": reg}
        # T83：pg:// 这类 URI store 与库型 layout 没有分片文件，不参与 store/文件数判定
        if _is_nonfile_store(layout, raw_store):
            item["store_exists"] = True  # 不是文件路径，别判 False
            item["files_na"] = True
            item["file_check"] = "na"
            item["na_reason"] = "layout=%s / URI store，无分片文件可比" % (layout or "?")
            rows.append(item)
            continue
        if not item["store_exists"]:
            # T83：catalog 自己标了 placeholder_empty（声明但未采集）的表，store 不存在属预期
            vstatus = str(e.get("verification_status") or "")
            if vstatus == "placeholder_empty" or reg == 0:
                item["file_check"] = "info"
                item["files_on_disk"] = 0
                item["info_reason"] = ("占位表（verification_status=%s）尚未采集，"
                                       "store 不存在属预期" % (vstatus or "-"))
                rows.append(item)
                continue
            item["file_check"] = "store_missing"
            rows.append(item)
            continue
        ext = LAYOUT_EXT.get(layout)
        if ext is None:
            # sqlite/pg（库内表，没有分片文件）或未知 layout：跳过文件数比对，不制造误报
            item["files_na"] = True
            item["file_check"] = "na"
            item["na_reason"] = "layout=%s 不做文件数比对" % (layout or "?")
            rows.append(item)
            continue
        try:
            files = _count_files(store, ext)
        except OSError:
            files = -1
        item["files_on_disk"] = files
        item["pattern"] = "*" + ext
        if files < 0:
            item["files_na"] = True
            item["file_check"] = "na"
            item["na_reason"] = "文件盘点失败"
            rows.append(item)
            continue
        if not isinstance(reg, int) or isinstance(reg, bool) or reg < 0:
            # 登记值不可比：缺登记 ≠ 漂移，归 info 提示补登记
            item["diff"] = None
            item["file_check"] = "info"
            item["info_reason"] = "登记 files 不可比（%r）" % (reg,)
            rows.append(item)
            continue
        diff = files - reg
        item["diff"] = diff
        if reg == 0 and files > 0:
            item["file_check"] = "info"
            item["info_reason"] = "登记 files=0 而磁盘 %d 个，需补登记" % files
        else:
            # T92：只要片数有任何差异就读 footer 重数非空片；diff==0 时由 force_footer 兜底。
            diff_forced = abs(diff) >= 1
            need_footer = diff_forced or force_footer
            nonempty = -1
            if need_footer and ext == ".parquet":
                # 兜底路径（diff==0 但 7 天到期）给成本上限；按需路径（真差异）不设这个上限
                cap = None if diff_forced else FALLBACK_MAX_FILES
                nonempty = (count_nonempty_parquet(store, ext) if cap is None
                            else count_nonempty_parquet(store, ext, limit_files=cap))
                item["footer_checked"] = nonempty >= 0
                if cap is not None and nonempty < 0:
                    item["footer_skipped"] = "片数 > %d，兜底校验跳过（按需路径仍会读）" % cap
            small = reg < SMALL_TABLE_REL
            if nonempty >= 0:
                item["files_on_disk_nonempty"] = nonempty
                d2 = nonempty - reg
                item["diff_nonempty"] = d2
                if d2 == 0:
                    if diff == 0:
                        item["file_check"] = "ok"      # 兜底校验也通过
                    else:
                        item["file_check"] = "info"    # 差异全是空壳片（T58 隔离/新写空壳）
                        item["info_reason"] = (
                            "空壳片不计：物理 %d 片，其中 %d 片 num_rows=0"
                            "（与登记 %d 的非空口径一致）" % (files, files - nonempty, reg))
                elif abs(d2) == 1 and not small:
                    item["file_check"] = "info"
                    item["info_reason"] = "登记时点快照 vs 实时写（非空片 diff=%+d）" % d2
                else:
                    item["file_check"] = "warn"
                    item["info_reason"] = (
                        "非空片 %d vs 登记 %d（物理 %d 片）%s"
                        % (nonempty, reg, files,
                           "；小表 reg<%d，±1 即升级" % SMALL_TABLE_REL if small and abs(d2) == 1 else ""))
            else:
                # footer 不可知（非 parquet / 超上限 / 读不了）：退回物理片数判定，
                # 但小表的 ±1 仍然升级为 warn（相对比例不可忽略）。
                if abs(diff) > 1 or (abs(diff) == 1 and small):
                    item["file_check"] = "warn"
                    item["info_reason"] = (
                        "物理片 %d vs 登记 %d（diff=%+d）%s"
                        % (files, reg, diff,
                           "；小表 reg<%d，±1 即升级" % SMALL_TABLE_REL if abs(diff) == 1 and small else ""))
                elif abs(diff) == 1:
                    item["file_check"] = "info"
                    item["info_reason"] = "登记时点快照 vs 实时写（diff=%+d）" % diff
                else:
                    item["file_check"] = "ok"
        rows.append(item)
    return rows


def _drift_brief(row: dict) -> dict:
    """info/warn 明细的紧凑投影（输出不膨胀）。"""
    return {"table": row.get("table"), "layout": row.get("layout"),
            "files_registered": row.get("files_registered"),
            "files_on_disk": row.get("files_on_disk"), "diff": row.get("diff"),
            "reason": row.get("info_reason")}


def collect(limit: int = SAMPLE_TABLES, force_footer: bool | None = None) -> dict:
    if force_footer is None:
        force_footer = full_check_due()
    catalog = common.load_json(common.CATALOG)
    registry = common.load_json(common.REGISTRY)
    if not isinstance(catalog, dict) or not isinstance(catalog.get("tables"), dict):
        return {"tool": "catalog_snapshot", "code": common.EXIT_NOT_READY,
                "error": "catalog.json 不可读", "path": common.rel(common.CATALOG)}
    if not isinstance(registry, dict):
        return {"tool": "catalog_snapshot", "code": common.EXIT_NOT_READY,
                "error": "warehouse_registry.json 不可读", "path": common.rel(common.REGISTRY)}

    tables = catalog["tables"]
    cat_sha = common.sha256_file(common.CATALOG)
    sha_cmp = compare_sha(cat_sha, registry)
    src = Counter(v.get("source") for v in tables.values())
    layout = Counter(v.get("layout") for v in tables.values())
    vstatus = Counter(v.get("verification_status") for v in tables.values())
    mstatus = Counter(v.get("manifest_status") for v in tables.values())
    qstatus = Counter((r or {}).get("qualification_status") for r in registry.get("physical_tables") or [])
    sample = drift_sample(catalog, limit=limit, force_footer=bool(force_footer))
    warns = [s for s in sample if s.get("file_check") == "warn"]
    infos = [s for s in sample if s.get("file_check") == "info"]
    nas = [s for s in sample if s.get("file_check") == "na"]
    # T83：只有真正判定为 store_missing 的才算缺失；占位表（placeholder_empty）已归 info，
    # 不能再用 "store_exists=False" 兜一遍，否则 info 与 issue 自相矛盾。
    missing_stores = [s["table"] for s in sample if s.get("file_check") == "store_missing"]

    issues = []
    if not sha_cmp["match"]:
        issues.append("registry.catalog_sha256 与当前 catalog 不一致（登记陈旧）")
    if missing_stores:
        issues.append("抽样中 %d 张表 store 不存在" % len(missing_stores))
    if warns:
        issues.append("抽样中 %d 张表文件数与登记差异 >1（drift_warn）" % len(warns))
    # task-77：generated_at 可能为 None/非字符串（旧 registry/坏 JSON），不能直接字符串比较
    regen = registry.get("generated_at")
    if not isinstance(regen, str) or not regen:
        issues.append("registry generated_at 缺失/非字符串（%r），需重生成" % (regen,))
    elif regen < "2026-10-20":
        issues.append("registry generated_at=%s（早于 10-20，需重生成）" % regen)

    return {
        "tool": "catalog_snapshot",
        "code": common.EXIT_WARN if issues else common.EXIT_OK,
        "catalog": {
            "version": catalog.get("version"), "updated": catalog.get("updated"),
            "tables": len(tables), "aliases": len(catalog.get("aliases") or {}),
            "sha256": cat_sha, "by_source": dict(src), "by_layout": dict(layout),
            "verification_status": dict(vstatus), "manifest_status": dict(mstatus),
        },
        "registry": {
            "generated_at": registry.get("generated_at"),
            "physical_count": registry.get("physical_count"),
            "display_count": registry.get("display_count"),
            "catalog_sha256_match": sha_cmp["match"],
            "qualification_status": dict(qstatus),
        },
        "drift_sample": {"tables": len(sample), "force_footer": bool(force_footer),
                         "footer_checked": [s["table"] for s in sample if s.get("footer_checked")],
                         "missing_stores": missing_stores,
                         "file_count_mismatch": [s["table"] for s in warns],
                         "drift_warn": [_drift_brief(s) for s in warns],
                         "drift_info": [_drift_brief(s) for s in infos],
                         "files_na": [s["table"] for s in nas]},
        "issues": issues,
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="目录快照（只读）")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--limit", type=int, default=SAMPLE_TABLES)
    ap.add_argument("--full-footer", action="store_true",
                    help="强制对抽样表全量读 footer（默认每 %d 天自动一次）" % FULL_FOOTER_DAYS)
    a = ap.parse_args(argv)
    force = True if a.full_footer else None
    res = collect(max(1, int(a.limit)), force_footer=force)
    if res.get("drift_sample", {}).get("force_footer"):
        mark_full_check()
    return common.emit(res, as_json=a.json, title="catalog_snapshot")


if __name__ == "__main__":
    raise SystemExit(main())
