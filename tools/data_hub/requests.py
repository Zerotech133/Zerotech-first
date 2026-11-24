# -*- coding: utf-8 -*-
"""补齐需求单：把 govern 的欠账清单变成「谁该补、怎么补」的结构化单子。

存在理由（2026-11-25 实测）：
  govern 报 21 张欠账，而两个 tail sync 的表覆盖与它**完全不相交** ——
    ts_tail_sync.py 补的是 express/forecast/hk_daily/hk_hold/irm_qa_sh/irm_qa_sz/
      moneyflow_hsgt/top_inst，这 8 张恰好都不在欠账里（说明补得很好）；
    xtcloud 的 14 张没有任何补齐器（tdx_tail_sync 按 mtime 判，不按表名）。
  所以「补齐任务全 Result=0 但欠账不降」的原因不是补得少，是**补的完全不相交**。

本模块做四件事：
  1 按 source 分组，逐张判定「谁该补」（有人管 / 无人管 / 该 deprecate）
  2 生成结构化需求单（JSON + Markdown）
  3 与上一轮需求单对照：哪些已补、哪些仍在、哪些新出现
  4 状态落 tools/data_hub/state/requests.json，供下次对照

用法：
    python -m tools.data_hub requests            # 生成并落盘
    python -m tools.data_hub requests --no-write # 只看
"""
from __future__ import annotations

import json
import re
import sys
from datetime import date, datetime
from pathlib import Path

import yaml

from . import govern, registry

HERE = Path(__file__).resolve().parent
STATE = HERE / "state" / "requests.json"
OUT_DIR = HERE.parent.parent / "reports" / "data_hub"

# 补齐器覆盖表：从脚本里按配方键正则提取（不硬编码，脚本改了这里自动跟）
SYNC_SCRIPTS = {
    "tushare": ("quant_backtest/ts_tail_sync.py", "ts_tail_sync"),
    "tdx": ("quant_backtest/tdx_tail_sync.py", "tdx_tail_sync"),
}
# 按 mtime 判、不按表名配方的补齐器：只能标「可能覆盖」，不能承诺
MTIME_BASED = {"tdx_tail_sync"}
# 已知没有补齐器的源（实测确认）
NO_FILLER = {"xtcloud"}


def _recipes(rel: str) -> set[str]:
    p = registry.REPO / rel
    if not p.exists():
        return set()
    t = p.read_text(encoding="utf-8", errors="replace")
    return set(re.findall(r'["\']([a-z][a-z0-9_]{2,30})["\']\s*:\s*\{', t))


def coverage() -> dict:
    """{source: (script_name | None, 覆盖表集合, 是否按 mtime 判)}"""
    out = {}
    for src, (rel, name) in SYNC_SCRIPTS.items():
        out[src] = (name, _recipes(rel), name in MTIME_BASED)
    return out


# ── C2（2026-11-25）：登记归属 ─────────────────────────────────────────────
# 需求单原来对「没人管」只输出 unmapped 三个字，看单的人分不清两种完全不同的状态：
#   甲 真没登记（黑户）        乙 已登记、但补它要改 sync 逻辑、需 owner 拍板
# data_catalog.yaml 的 datasets 段本来就有 owner 字段，读它即可区分。
# 注意 dataset_id 与 catalog 表名并不同名（catalog[cyq_chips] ↔ datasets[ts_cyq_chips]），
# 按 id 匹配会全落空；按物理 path 归一化匹配才可靠（同 build() 里 store 的用法）。
CATALOG_YAML = registry.REPO / "agent_platform" / "catalogs" / "data_catalog.yaml"


def _norm_path(p) -> str:
    """store/path 归一口径：反斜杠→斜杠、剥仓库前缀、去首尾斜杠、转小写。"""
    s = str(p or "").replace(chr(92), "/").strip().rstrip("/").lower()
    s = s.replace(str(registry.REPO).replace(chr(92), "/").lower(), "")
    return s.lstrip("/")


NOT_REGISTERED = "未登记"                  # datasets 里有这条，但 owner 为空
NO_DATASET = "未登记(无此数据集)"          # datasets 里根本没有这条 path


def _warn(msg: str) -> None:
    """降级/冲突提示统一走 stderr。

    t14/E4：上一版 `except Exception: return {}` 是静默降级 —— yaml 坏掉时整份
    需求单会整齐显示「未登记」，看着像「全员没登记」，与 C2 要消除的混淆同源。
    降级可以 fail-open，但必须**看得见**；走 stderr 不污染 md 表格与 stdout 读数。
    """
    print("[warn] %s" % msg, file=sys.stderr)


def dataset_owners() -> dict[str, str]:
    """{归一化 path: owner}，来自 data_catalog.yaml 的 datasets 段。

    yaml 读不到时返回空 dict —— 需求单退化成改动前行为，绝不因它整份失败；
    但会打一行 stderr 说明原因（t14/E4），不再静默。

    值语义（t14/E2）：**键存在与否**才表示「datasets 里有没有这条」；
    值可能是空串（登记了但 owner 字段空/纯空白）。调用方必须用 `in` 判断存在性，
    不能只靠取值的真假——否则「登记了没写 owner」与「压根没登记」又被混为一谈。
    """
    try:
        doc = yaml.safe_load(CATALOG_YAML.read_text(encoding="utf-8")) or {}
    except Exception as exc:  # noqa: BLE001
        _warn(
            "data_catalog.yaml 读取失败：%s: %s；登记归属列将全部显示「未登记」"
            % (type(exc).__name__, exc)
        )
        return {}
    out: dict[str, str] = {}
    for d in (doc.get("datasets") or []):
        if not isinstance(d, dict):
            continue
        p = _norm_path(d.get("path"))
        if not p:
            continue
        owner = str(d.get("owner") or "").strip()  # t14/E2a：纯空白先 strip 再判空
        if p in out and out[p] != owner:
            # t14/E1：同 path 多条不同 owner。setdefault 先到先得的行为保留，
            # 但必须告警——否则谁赢取决于 yaml 行序，将来加登记时无人察觉。
            _warn(
                "datasets 同 path 多条不同 owner：%s 取首条 %r，忽略后来的 %r"
                % (p, out[p], owner)
            )
            continue
        out.setdefault(p, owner)
    return out


def catalog_owner_label(owners: dict[str, str], key: str) -> str:
    """登记归属的展示文案（t14/E2b）。

    「登记了但 owner 为空」→「未登记」；「datasets 里根本没这条」→「未登记(无此数据集)」。
    两者必须看得出差别，否则读单的人分不清「漏填 owner」与「漏登记」。
    """
    if key not in owners:
        return NO_DATASET
    return owners.get(key) or NOT_REGISTERED


def _owner_of(table: str, source: str, cov: dict, store: str = "") -> tuple[str, str]:
    """返回 (owner, hint)。owner: 'sync:<name>' / 'unmapped'

    2026-11-25 修：原来只看 catalog 的 source 字段，并写死 NO_FILLER={"xtcloud"} ——
    但那 14 张 source=xtcloud 的表数据实际落在 data/tdx/ 下，由 tdx_tail_sync
    按 mtime 兜底（它扫 data/tdx/*/ 里最新文件 mtime，落后 36h 就补，不看表名）。
    用 source 判归属会把这批全判成 unmapped，是标签错配。

    现在按**物理存放目录**判归属：/data/tdx/ → tdx_tail_sync（mtime 制）；
    /data/tushare/ → 查 ts_tail_sync 的配方表名。
    """
    s = (store or "").replace(chr(92), "/").lower()
    if "/data/tdx/" in s:
        name, _tables, _mt = cov.get("tdx", ("tdx_tail_sync", set(), True))
        return "sync:%s?" % name, ("按 mtime 兜底（扫 data/tdx/，落后 36h 就补），" +
                                 "可能覆盖但不保证；远端无数据时补 0 行")
    if "/data/tushare/" in s:
        name, tables, _mt = cov.get("tushare", ("ts_tail_sync", set(), False))
        if table in tables:
            return "sync:%s" % name, "在 %s 的配方里" % name
        return "unmapped", "%s 的 10 条配方里没有这张表" % name
    # 兜底：沿用 source 判断（其他源）
    if source in cov:
        name, tables, mtime_based = cov[source]
        if mtime_based:
            return "sync:%s?" % name, "按 mtime 判、不按表名，可能覆盖但不保证"
        if table in tables:
            return "sync:%s" % name, "在 %s 的配方里" % name
        return "unmapped", "%s 的配方里没有这张表" % name
    return "unmapped", "store 路径无法归属（%s），且 source=%s 无补齐器" % (store or "空", source)


def _action_of(row: dict, owner: str) -> str:
    grade = row.get("grade")
    lag = row.get("lag_days") or 0
    if owner.startswith("sync:"):
        return "等补齐器跑；连续两轮未动则查远端是否还有该表"
    if grade == "broken" and lag > 90:
        return "超 90 天无补齐器 —— 先确认远端是否已下架，是则 deprecate，否则新建补齐器"
    if grade == "broken":
        return "新建/挂上该源的补齐器；或确认上游发布节律后调 SLA"
    return "补一次即可；若本就低频，考虑加 freshness_sla_overrides"


def build(*, today: date | None = None) -> dict:
    rep = govern.audit(today=today)
    cov = coverage()
    # govern 的 stale 行不带 store，从 catalog.json 按表名补 —— 归属判定必须看
    # 物理目录（/data/tdx/ 归 tdx_tail_sync，/data/tushare/ 归 ts_tail_sync），
    # 而不是 catalog 的 source 字段（source=xtcloud 的表落在 data/tdx/ 下）。
    try:
        _cat = json.loads((registry.REPO / "quant_backtest/data/catalog.json").read_text(encoding="utf-8"))
        _meta = _cat.get("tables") or {}
    except Exception:  # noqa: BLE001
        _meta = {}
    # C2：登记归属（data_catalog.yaml 的 datasets.owner），按物理 path 归一化匹配。
    _ds_owners = dataset_owners()
    items = []
    for r in rep["stale"]:
        _store = (_meta.get(r["table"]) or {}).get("store") or ""
        _key = _norm_path(_store)
        owner, hint = _owner_of(r["table"], r.get("source") or "", cov, _store)
        # 登记归属只作「该归谁决策」的补充信息，不参与 owner 判定（sync:/unmapped 语义不变）。
        # t14：存在性用 `in` 判，不用取值真假 —— 空 owner 与「无此数据集」必须分开。
        catalog_owner = _ds_owners.get(_key, "")
        owner_label = catalog_owner_label(_ds_owners, _key)
        if owner == "unmapped":
            # 控制台输出在 __main__.py（本次不在改动范围），它只打印 owner_hint，
            # 故把归属并进 hint，让「无人认领」那几条当场能看出归谁决策。
            hint = "%s；登记归属：%s" % (hint, owner_label)
        items.append({
            "table": r["table"],
            "source": r.get("source"),
            "freq": r.get("freq"),
            "freshness": r.get("freshness"),
            "lag_days": r.get("lag_days"),
            "sla_days": r.get("sla_days"),
            "grade": r.get("grade"),
            "lag_basis": r.get("lag_basis"),
            "owner": owner,
            "catalog_owner": catalog_owner,
            "catalog_owner_label": owner_label,
            "dataset_registered": _key in _ds_owners,
            "owner_hint": hint,
            "action": _action_of(r, owner),
        })
    items.sort(key=lambda x: (-(x["lag_days"] or 0)))

    by_src: dict[str, int] = {}
    by_owner: dict[str, int] = {}
    for it in items:
        by_src[it["source"]] = by_src.get(it["source"], 0) + 1
        by_owner[it["owner"]] = by_owner.get(it["owner"], 0) + 1

    prev = {}
    if STATE.exists():
        try:
            state = json.loads(STATE.read_text(encoding="utf-8"))
            # state 结构：{history: [{as_of, items}, ...]}，取最后一轮做对照。
            # 早期版本直接写 {as_of, items}，这里兼容。
            hist = state.get("history") or ([state] if state.get("items") is not None else [])
            prev = hist[-1] if hist else {}
        except Exception:  # noqa: BLE001
            prev = {}
    prev_tables = {it["table"] for it in (prev.get("items") or [])}
    now_tables = {it["table"] for it in items}

    return {
        "as_of": (today or date.today()).isoformat(),
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "total": len(items),
        "by_source": by_src,
        "by_owner": by_owner,
        "items": items,
        "diff_vs_prev": {
            "as_of_prev": prev.get("as_of") or "",
            "fixed": sorted(prev_tables - now_tables),
            "still": sorted(prev_tables & now_tables),
            "new": sorted(now_tables - prev_tables),
        },
        "coverage": {k: {"script": v[0], "tables": sorted(v[1]), "mtime_based": v[2]}
                     for k, v in cov.items()},
    }


def _md(d: dict) -> str:
    L = [
        "# 数据补齐需求单 · %s" % d["generated_at"],
        "",
        "> 来源：`tools/data_hub/govern.audit()` 的时效欠账清单，按「谁该补」分派。",
        "> 关键判据：**欠账表必须落在某个补齐器的覆盖范围内，否则永远不会被补**。",
        "",
        "## 一、总览",
        "",
        "| 项 | 值 |", "|---|---|",
        "| 欠账总数 | **%d** |" % d["total"],
        "| 按源 | %s |" % "、".join("%s %d" % (k, v) for k, v in
                                sorted(d["by_source"].items(), key=lambda kv: -kv[1])),
        "| 按归属 | %s |" % "、".join("%s %d" % (k, v) for k, v in
                                sorted(d["by_owner"].items(), key=lambda kv: -kv[1])),
        "",
    ]
    unmapped = [it for it in d["items"] if it["owner"] == "unmapped"]
    if unmapped:
        L += [
            "## 二、⚠️ 无人认领（%d 张）—— 这批永远不会被自动补齐" % len(unmapped),
            "",
            "> 「无人认领」＝没有补齐器覆盖，不等于没登记。「登记归属」取自 "
            "`data_catalog.yaml` 的 `datasets.owner`，是**该找谁决策**（要改 sync 逻辑/"
            "定口径），不是「该派谁去跑批」；「未登记」＝已登记但 owner 空，"
            "「未登记(无此数据集)」＝datasets 里根本没有这条 path，两者含义不同。",
            "",
            "| 表 | 源 | 频率 | 最新 | 滞后 | SLA | 分级 | 登记归属 | 建议动作 |",
            "|---|---|---|---|---|---|---|---|---|",
        ]
        for it in unmapped:
            L.append("| %s | %s | %s | %s | %sd | %sd | %s | %s | %s |" % (
                it["table"], it["source"], it["freq"], it["freshness"],
                it["lag_days"], it["sla_days"], it["grade"],
                it.get("catalog_owner_label") or NOT_REGISTERED, it["action"]))
        L.append("")
    owned = [it for it in d["items"] if it["owner"] != "unmapped"]
    if owned:
        L += [
            "## 三、已有归属（%d 张）" % len(owned),
            "",
            "| 表 | 源 | 最新 | 滞后 | 归属 | 说明 |",
            "|---|---|---|---|---|---|",
        ]
        for it in owned:
            L.append("| %s | %s | %s | %sd | %s | %s |" % (
                it["table"], it["source"], it["freshness"],
                it["lag_days"], it["owner"], it["owner_hint"]))
        L.append("")

    dp = d["diff_vs_prev"]
    L += [
        "## 四、与上一轮对照",
        "",
        "上一轮：%s" % (dp["as_of_prev"] or "（无历史，本轮为首份）"),
        "",
        "- **已补上（从清单消失）**：%s" % (", ".join(dp["fixed"]) or "无"),
        "- **仍在**：%d 张" % len(dp["still"]),
        "- **新出现**：%s" % (", ".join(dp["new"]) or "无"),
        "",
        "## 五、补齐器覆盖现状",
        "",
        "| 源 | 脚本 | 覆盖表数 | 判据 |",
        "|---|---|---|---|",
    ]
    for src, c in d["coverage"].items():
        L.append("| %s | %s | %d | %s |" % (
            src, c["script"] or "**无**", len(c["tables"]),
            "按 mtime（不按表名）" if c["mtime_based"] else "按配方表名"))
    L.append("")
    return "\n".join(L)


def write(d: dict, out_dir: Path | None = None, *, write_state: bool = True) -> tuple[Path, Path]:
    out = Path(out_dir or OUT_DIR)
    out.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M")
    js = out / ("requests_%s.json" % stamp)
    md = out / ("requests_%s.md" % stamp)
    js.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    md.write_text(_md(d), encoding="utf-8")
    if write_state:
        STATE.parent.mkdir(parents=True, exist_ok=True)
        hist = []
        if STATE.exists():
            try:
                old = json.loads(STATE.read_text(encoding="utf-8"))
                hist = old.get("history") or ([old] if old.get("items") is not None else [])
            except Exception:  # noqa: BLE001
                hist = []
        # 表集合没变就不新增一轮，只刷新时间戳 —— 否则一天跑 4 次 audit
        # 会塞进 4 条完全相同的记录，把 history 稀释掉。
        entry = {"as_of": d["as_of"], "generated_at": d["generated_at"],
                 "items": d["items"]}
        cur = frozenset(x["table"] for x in d["items"])
        if hist and frozenset(x["table"] for x in (hist[-1].get("items") or [])) == cur:
            hist[-1] = entry          # 同一集合：覆盖，保留最新时间戳
        else:
            hist.append(entry)        # 集合变了：才是新的一轮
        hist = hist[-20:]
        STATE.write_text(json.dumps({"history": hist}, ensure_ascii=False, indent=1),
                         encoding="utf-8")
    return js, md
