# -*- coding: utf-8 -*-
"""外部治理产物的准入通道。

外部（马良 / 张怡 / 任何 A 组席位）**只能写收件箱**：

    data/_inbox/<team>/<dataset>/
        manifest.json      契约（9 个必填字段）
        data.parquet       实际数据（parquet / csv 都行）

本模块是把它搬进数据仓的**唯一入口**：

    python -m data_hub ingest --from data/_inbox/maliang/kg_entities

四道闸（任一不过即整目录拒绝，不落半截数据）：
    ① 契约完整     manifest 9 字段齐 + domain/freq 在枚举内
    ② 数据可读     能解析、非空、行数与 manifest 声明对得上
    ③ 质量        复用 collect.check_frame（日期列无空、主键无空、无全空行）
    ④ 幂等         同 team/dataset 已存在则拒绝，--replace 才覆盖

通过后：
    · 原子落 data/_curated/<team>/<dataset>/part_NNNN.parquet
    · 写 _provenance.json —— manifest 全量快照 + 准入时间 + 校验结果 + sha256
    · 登记 catalog.json（表级，带 team/producer/upstream）
    · 登记 agent_platform/catalogs/data_catalog.yaml（数据集级）—— 失败不阻断主流程
    · 回执落 data/_inbox/_accepted/

失败后：
    · 整目录移到 data/_inbox/_rejected/<ts>_<team>_<dataset>/，同时写 _reason.json

设计取舍：
    · 准入产物与采集产物**物理隔离**（_curated vs 各源目录）。
      理由：「谁治理的」日后一定会被追问，物理隔离是最省力的证据。
    · manifest 的 producer / upstream **必填**。没有它俩，数据入库后说不清
      是谁治理的、从哪来的，出问题无法定责。
    · 默认拒绝覆盖（幂等从严）：同数据集再投一次要么换 dataset 名，
      要么显式 --replace。避免「悄悄换了内容但没人知道」。
"""
from __future__ import annotations

import hashlib
import io
import json
import logging
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import pandas as pd

from . import registry

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent

# 全部落在主仓 quant_backtest/data 下（与 collect 的 data_hub_landing 分开）
DATA_ROOT = REPO / "quant_backtest" / "data"
INBOX = DATA_ROOT / "_inbox"
CURATED = DATA_ROOT / "_curated"
CATALOG_FILE = DATA_ROOT / "catalog.json"
DATASET_CATALOG = REPO / "agent_platform" / "catalogs" / "data_catalog.yaml"

REQUIRED_FIELDS = (
    "dataset", "team", "domain", "freq", "date_col", "key_cols",
    "producer", "upstream", "description",
)

# dataset / team 只允许小写字母数字下划线连字符，避免路径穿越与跨平台问题
_SAFE = re.compile(r"^[a-z0-9][a-z0-9_\-]{0,63}$")


class Reject(Exception):
    """准入失败。message 会写进 _reason.json 并回显。"""

    def __init__(self, gate: str, issues: list[str]):
        self.gate = gate
        self.issues = issues
        super().__init__("%s: %s" % (gate, "; ".join(issues)))


# ───────────────────────────── ① 契约 ─────────────────────────────

def load_manifest(src: Path) -> dict:
    p = src / "manifest.json"
    if not p.exists():
        raise Reject("闸① 契约", ["缺 manifest.json（收件箱里必须有）"])
    try:
        m = json.loads(p.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise Reject("闸① 契约", ["manifest.json 不是合法 JSON: %s" % e])
    if not isinstance(m, dict):
        raise Reject("闸① 契约", ["manifest.json 顶层必须是对象"])
    return m


def validate_manifest(m: dict) -> None:
    issues: list[str] = []
    missing = [k for k in REQUIRED_FIELDS if k not in m or m[k] in (None, "", [])]
    if missing:
        issues.append("缺必填字段: %s" % missing)

    for k in ("dataset", "team"):
        v = m.get(k)
        if v is not None and not _SAFE.match(str(v)):
            issues.append("%s=%r 只允许小写字母/数字/下划线/连字符（≤64 字符）" % (k, v))

    if m.get("domain") and m["domain"] not in registry.DOMAINS:
        issues.append("domain=%r 不在 %s" % (m["domain"], sorted(registry.DOMAINS)))
    if m.get("freq") and m["freq"] not in registry.FREQS:
        issues.append("freq=%r 不在 %s" % (m["freq"], sorted(registry.FREQS)))

    kc = m.get("key_cols")
    if kc is not None and (not isinstance(kc, list) or not all(isinstance(x, str) for x in kc)):
        issues.append("key_cols 必须是字符串列表")

    # producer / upstream 是定责字段，空字符串等同于缺失
    for k in ("producer", "upstream"):
        if isinstance(m.get(k), str) and not m[k].strip():
            issues.append("%s 是空白字符串（这一项用于定责，必须写清）" % k)

    if issues:
        raise Reject("闸① 契约", issues)


# ─────────────────────────── ② 数据可读 ───────────────────────────

def _flatten_one(obj: dict) -> dict:
    """把一行嵌套 JSON 压成一层：标量原样，list/dict 转 JSON 字符串。

    为什么不丢信息：嵌套值以 JSON 文本保留，需要时 `json.loads` 即可还原。
    为什么必须压：parquet 支持嵌套，但 catalog 的 date_col / key_cols 检查、
    以及下游 pandas 消费都按扁平表假设走，混着来会两边都不好用。
    """
    out = {}
    for k, v in obj.items():
        if isinstance(v, (dict, list)):
            out[k] = json.dumps(v, ensure_ascii=False)
        else:
            out[k] = v
    return out


def load_data(src: Path) -> tuple[pd.DataFrame, Path]:
    exts = (".parquet", ".csv", ".jsonl", ".ndjson", ".json")
    cands = sorted(f for e in exts for f in src.glob("*" + e))
    # 排除：我们自己写的回执/血缘（_ 开头）+ 契约本身（manifest.json）
    cands = [f for f in cands
             if not f.name.startswith("_") and f.name.lower() != "manifest.json"]
    if not cands:
        raise Reject("闸② 数据可读",
                     ["收件箱里没有 parquet / csv / jsonl（实际看的是 %s）" % src])
    if len(cands) > 1:
        raise Reject("闸② 数据可读",
                     ["收件箱里有 %d 个数据文件，一次只接受一个: %s"
                      % (len(cands), [f.name for f in cands])])
    f = cands[0]
    try:
        if f.suffix == ".parquet":
            df = pd.read_parquet(f)
        elif f.suffix == ".csv":
            df = pd.read_csv(f)
        else:
            # jsonl / ndjson / json：逐行解析，嵌套压平
            recs = []
            bad = 0
            with f.open(encoding="utf-8") as fh:
                buf = fh.read()
            if f.suffix == ".json":
                # 整个文件可能是数组，也可能是单对象
                try:
                    whole = json.loads(buf)
                except json.JSONDecodeError as e:
                    raise Reject("闸② 数据可读",
                                 ["%s 不是合法 JSON: %s" % (f.name, e)])
                if isinstance(whole, list):
                    recs = [r for r in whole if isinstance(r, dict)]
                elif isinstance(whole, dict):
                    recs = [whole]
            else:
                for i, line in enumerate(buf.splitlines(), 1):
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        o = json.loads(line)
                    except json.JSONDecodeError:
                        bad += 1
                        continue
                    if isinstance(o, dict):
                        recs.append(o)
                    else:
                        bad += 1
            if bad:
                raise Reject("闸② 数据可读",
                             ["%s 有 %d 行不是合法 JSON 对象" % (f.name, bad)])
            if not recs:
                raise Reject("闸② 数据可读", ["%s 解析后 0 条记录" % f.name])
            df = pd.DataFrame([_flatten_one(r) for r in recs])
    except Reject:
        raise
    except Exception as e:  # noqa: BLE001 —— 任何解析失败都算拒绝
        raise Reject("闸② 数据可读", ["解析 %s 失败: %s: %s" % (f.name, type(e).__name__, e)])
    if df is None or df.empty:
        raise Reject("闸② 数据可读", ["%s 是空表（0 行）" % f.name])
    return df, f


def check_rows(df: pd.DataFrame, m: dict, data_file: Path) -> None:
    """行数对账：manifest 若声明 rows，必须与实读一致。"""
    declared = m.get("rows")
    if declared is None:
        return
    if int(declared) != len(df):
        raise Reject("闸② 数据可读",
                     ["manifest 声明 %s 行，实读 %d 行（%s）"
                      % (declared, len(df), data_file.name)])


# ───────────────────────────── ③ 质量 ─────────────────────────────

def check_quality(df: pd.DataFrame, m: dict) -> dict:
    from .collect import check_frame  # 延迟导入：避免循环 + 加快 --help

    verdict = check_frame(df, date_col=m["date_col"], key_cols=tuple(m["key_cols"]))
    if not verdict["ok"]:
        raise Reject("闸③ 质量", verdict["issues"])
    return verdict


# ───────────────────────────── ④ 幂等 ─────────────────────────────

def dest_dir(team: str, dataset: str) -> Path:
    return CURATED / team / dataset


def check_idempotent(dest: Path, replace: bool) -> str:
    """返回 'new' / 'append' / 'replace'。"""
    if not dest.exists():
        return "new"
    existing = sorted(dest.glob("part_*.parquet"))
    if not existing:
        return "new"
    if not replace:
        raise Reject("闸④ 幂等",
                     ["%s 已存在 %d 个分片。要覆盖必须显式 --replace；"
                      "或给 manifest 换个 dataset 名（如 kg_entities_v2）"
                      % (dest.relative_to(REPO), len(existing))])
    return "replace"


# ────────────────────────────── 落盘 ──────────────────────────────

def _sha256(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def write_part(dest: Path, df: pd.DataFrame, mode: str) -> Path:
    """原子写。replace 模式先清空旧分片（写成功后才删，避免半截）。"""
    dest.mkdir(parents=True, exist_ok=True)
    idx = len(list(dest.glob("part_*.parquet")))
    if mode == "replace":
        idx = 0
    target = dest / ("part_%04d.parquet" % idx)
    tmp = target.with_name(target.name + ".tmp")
    df.to_parquet(tmp, index=False)
    os.replace(tmp, target)
    if mode == "replace":
        for f in dest.glob("part_*.parquet"):
            if f != target:
                f.unlink()
    return target


def write_provenance(dest: Path, m: dict, verdict: dict, part: Path,
                     data_file: Path, mode: str) -> Path:
    p = dest / "_provenance.json"
    payload = {
        "manifest": m,                      # 全量快照，不做裁剪
        "accepted_at": datetime.now().isoformat(timespec="seconds"),
        "gate3_check": verdict,
        "mode": mode,
        "part": part.name,
        "rows": int(pd.read_parquet(part).shape[0]),
        "columns": list(pd.read_parquet(part).columns),
        "source_file": data_file.name,
        "sha256": _sha256(part),
        "landed_by": "data_hub.ingest",
    }
    tmp = p.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, p)
    return p


# ───────────────────────────── ② 登记 ─────────────────────────────

def _auto_align_registry() -> None:
    """catalog.json 写盘后自动对齐 warehouse_registry（fail-open，2026-12-14）。

    背景同 build_catalog._auto_align_registry：catalog 是登记真源，写后
    warehouse_registry.catalog_sha256 若不跟上，metadata_consistency 即红。
    DataHub-IngestAuto 白天跑 ingest 直写 catalog.json（09:00/16:00），
    12-13 实测两次造成 sha 漂移，直到次日 06:25 日批才被修正——根因就是
    register_catalog 缺这一步。机制复用仓内已有 registry_align.py --apply：
    - fail-open：align 是元数据对齐，失败绝不能影响准入结果，只 print 警告；
    - 幂等：已对齐时 registry_align 不写盘（already_aligned），重复跑无害；
    - 并发：registry_align --apply 自带 C:\\Temp\\registry_align.lock 互斥，
      撞锁（日批正在跑）时 exit=2 → 留警告，等下一次触发即可。
    """
    try:
        align = REPO / "tools" / "datawarehouse" / "registry_align.py"
        if not align.exists():
            _log.warning("[align][warn] registry_align.py 不存在，跳过")
            return
        r = subprocess.run(
            [sys.executable, "-X", "utf8", str(align), "--apply", "--json"],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            stdin=subprocess.DEVNULL, cwd=str(REPO),
        )
        if r.returncode == 0:
            _log.info("[align] registry 已对齐（registry_align rc=0）")
        else:
            _log.warning("[align][warn] registry_align rc=%s: %s"
                         % (r.returncode, ((r.stderr or r.stdout or "").strip()[:200])))
    except Exception as e:  # noqa: BLE001 —— 自动对齐失败不影响 catalog/准入
        _log.warning("[align][warn] 自动对齐失败（不影响 catalog）: %s", e)


def register_catalog(team: str, dataset: str, m: dict, part: Path, rows: int) -> bool:
    """登记到 catalog.json（表级）。返回是否改动。"""
    if not CATALOG_FILE.exists():
        return False
    d = json.loads(CATALOG_FILE.read_text(encoding="utf-8"))
    tables = d.get("tables")
    if not isinstance(tables, dict):
        return False
    key = "%s__%s" % (team, dataset)      # 双下划线，避免与采集表名撞
    # 2026-11-26：补上采集表必备的 freshness / desc / done，
    # 否则 build_catalog._summarize 与 datamart 侧按采集表假设读会 KeyError。
    try:
        import pandas as _pd
        _dcol = m.get("date_col")
        _df = _pd.read_parquet(part, columns=[_dcol]) if _dcol else None
        _fr = ""
        if _df is not None and len(_df):
            _v = _df[_dcol].astype(str).str.replace("-", "", regex=False)
            _fr = str(_v.max())[:8]
    except Exception:  # noqa: BLE001 —— 算不出 freshness 不该阻断准入
        _fr = ""

    entry = {
        "source": "curated",
        "store": str(part.parent).replace("\\", "/"),
        "files": len(list(part.parent.glob("part_*.parquet"))),
        "rows": rows,
        "layout": "part",
        "freq": m["freq"],
        "date_col": m["date_col"],
        "freshness": _fr,
        "desc": (m.get("description") or "")[:60],
        "done": True,
        "priority": 1,
        "team": team,
        "producer": m["producer"],
        "upstream": m["upstream"],
        "description": m["description"],
        "curated": True,
        "path": str(part.parent).replace("\\", "/"),
        # 2026-11-26：必须显式写状态。
        # 过了四道闸才走到这里，所以是 verified。
        # 之前漏写导致：ingest --replace 重写条目后 verification_status 变 None，
        # catalog 里冒出 status=None 的条目（--stale 筛不出来，看板也不显示）。
        "verification_status": "verified",
        "readiness_basis": "curated_provenance",
        "manifest_status": "closed",
    }
    tables[key] = entry
    # 2026-12-14（张松 t_c7ab763e）：直写 catalog.json 必须同步 `updated` 字段。
    # 此前只写 tables 键、不改 updated → 白天 ingest 后 catalog 内容 sha 变了但
    # updated 停在晨批时刻，registry.catalog_sha256 落后到下一次日批才被
    # registry_align 修正（12-13 实测：09:01/16:00 DataHub-IngestAuto 两次漂移，
    # 10:00 DW 重建对齐一次、16:00 后又漂 → metadata_consistency 报
    # registry_catalog_sha_mismatch 直到 12-14 06:25 日批）。updated 语义 =
    # 文件内容最后变更时刻，与 build_catalog 写盘口径一致。
    d["updated"] = datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
    tmp = CATALOG_FILE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, CATALOG_FILE)
    # 写后自动对齐 warehouse_registry（fail-open，同 build_catalog._auto_align_registry
    # 的机制：catalog 是登记真源，registry 的 catalog_sha256 必须跟上，否则
    # metadata_consistency 红；失败不影响准入结果，只留警告）。
    _auto_align_registry()
    return True


# CMP-483：dataset 级自动登记的**正确实现**（替代 CMP-480 的临时停写封堵）。
#
# 旧实现两个硬伤（复现证据见 CMP-480/CMP-483）：
#   1) 用 yaml.safe_dump 整体重写整份文件 → 丢 53 行治理变更注释头，并把顶层
#      列表压成 0 缩进（"\n  - id: " → "\n- id: "），破坏 router.load_seed 契约与
#      tools/datawarehouse/tests/test_data_catalog.py::test_09；
#   2) 匹配/写入用键 "id"，但 datasets 段实际是 "dataset_id"（实测 317/317），
#      导致每次投递都追加一条 id:<team>/<dataset> 的非法条目，schema 也与 datasets
#      段不一致（缺 kind/path/owner）。
#
# 现实现（CMP-483）：
#   · 读：ruamel.yaml round-trip（YAML() + preserve_quotes）读取，保留注释；
#   · 写：**不做整文件 re-dump**。对真实文件实测，ruamel 整文件重排会顺带改写
#     resources 段多行 plain scalar 的折行等无关位置（+46/-53 行、46 个 hunk），
#     违背「diff 只含预期条目」。因此只在 datasets 段内做外科式拼接：
#       新增 → 在 datasets 段末尾追加一段用 ruamel 序列化的条目；
#       更新 → 只替换该条目自身的块；其余字节原样不动。
#     注释头与 `  - id: ` 缩进因此天然保留（不在写路径上被重排）。
#   · 匹配/写入统一走 dataset_id（裸名，如 ts_adj_factor），与 datasets 段口径一致；
#     不与 catalog.json 的 team__dataset 键混用（理由见 register_dataset_catalog
#     的 docstring：两层登记 join key 不同，混用会让按裸 dataset_id 查表的消费者落空）。
#   · 幂等：重投同一数据集、字段未变则不写盘（返回 True 表示登记已成立）。
#   · ruamel 不可用 → 安全跳过（返回 False），**绝不回退 yaml.safe_dump**。
REGISTER_DATASET_CATALOG_ENABLED = True

_log = logging.getLogger(__name__)

# datasets 段（资产级）用 4 个中文域分类；ingest manifest 的 domain 是
# registry.DOMAINS 的英文枚举（quote/finance/...），两层口径不同。登记时按本表
# 落到资产域，避免同一 domain 字段混两套词汇（by_domain 统计才能对得上）。
_DATASET_DOMAIN_MAP = {
    "quote": "接口数据", "finance": "接口数据", "disclosure": "接口数据",
    "flow": "接口数据", "macro": "接口数据", "derivatives": "接口数据",
    "overseas": "接口数据", "crypto": "接口数据", "alt": "接口数据",
    "community": "开源情报",
}
_DATASET_DOMAINS = frozenset(_DATASET_DOMAIN_MAP.values())
# 本函数负责维护的字段（datasets 段要求的资产结构字段，见 CMP-483 §五.4）；
# 其余字段（lifecycle/freshness/grants/verified/what 等）一律不碰。
_DATASET_MANAGED_FIELDS = (
    "dataset_id", "domain", "label", "kind", "path",
    "owner", "registered", "exposed", "access",
)
_DS_HEAD = re.compile(r"^datasets:\s*(?P<inline>.*)$")
_DS_ENTRY = re.compile(r"^  - dataset_id:\s*(?P<val>.+?)\s*$")


def _dataset_owner(team: str, m: dict) -> str:
    """owner 兜底：manifest 无 owner 字段时取 team 大写（席位代号）。

    datasets 段 owner 是席位代号（DATA1 / VID1 / MADAI1 ...），不是人名。
    投递方 team 就是该数据的治理责任方，故默认 owner=team.upper()；若 manifest
    显式给 owner 则优先用它。team 由闸①保证非空且合法，这里再兜一层 "DATA1"，
    确保永远不写空壳。
    """
    raw = m.get("owner") or team
    return str(raw).strip().upper() or "DATA1"


def _rel_curated_path(team: str, dataset: str) -> str:
    """数据集在仓内的物理路径（相对仓根、反斜杠，与 datasets 段既有风格一致）。"""
    p = CURATED / team / dataset
    try:
        return str(p.relative_to(REPO)).replace("/", "\\")
    except ValueError:
        return str(p).replace("/", "\\")


def _build_dataset_entry(team: str, dataset: str, m: dict) -> dict:
    """按 datasets 段既有 schema 构造资产条目（至少 9 个结构字段）。"""
    raw_domain = str(m.get("domain") or "")
    domain = _DATASET_DOMAIN_MAP.get(raw_domain, raw_domain)
    if domain not in _DATASET_DOMAINS:
        domain = "接口数据"          # 未知域落到接口数据，不写空壳
    producer = str(m.get("producer") or "").strip()
    return {
        "dataset_id": dataset,       # 裸名，与 datasets 段既有条目同口径
        "domain": domain,
        "label": ("%s.%s" % (producer, dataset)) if producer else dataset,
        "kind": "dir",               # 准入产物是 part_NNNN.parquet 目录
        "path": _rel_curated_path(team, dataset),
        "owner": _dataset_owner(team, m),
        "registered": True,
        "exposed": False,
        "access": "read_only",
    }


def _dump_dataset_block(entry: dict) -> str:
    """把单条条目序列化成 `  - dataset_id:` + 4 空格字段的 YAML 片段。"""
    from ruamel.yaml import YAML
    ry = YAML()
    ry.allow_unicode = True
    ry.preserve_quotes = True
    ry.width = 100000              # 不折行，保证单条目稳定
    ry.indent(mapping=2, sequence=4, offset=2)   # 复刻 "  - dataset_id:" 缩进
    buf = io.StringIO()
    ry.dump([entry], buf)
    return buf.getvalue()


def _locate_datasets(lines: list[str]):
    for i, ln in enumerate(lines):
        m = _DS_HEAD.match(ln.rstrip("\r\n"))
        if m:
            return i, m.group("inline").strip()
    return None, None


def _datasets_region_end(lines: list[str], start: int) -> int:
    """datasets 段结束行（下一个列 0 起的顶层键；忽略空行与注释）。"""
    for j in range(start + 1, len(lines)):
        s = lines[j]
        if not s.strip() or s.startswith("#"):
            continue
        if not s[0].isspace():
            return j
    return len(lines)


def _find_entry_block(lines: list[str], lo: int, hi: int, dataset_id: str):
    for i in range(lo, hi):
        m = _DS_ENTRY.match(lines[i].rstrip("\r\n"))
        if not m:
            continue
        val = m.group("val").strip()
        if len(val) >= 2 and val[0] in ("'", '"') and val[-1] == val[0]:
            val = val[1:-1]
        if val != dataset_id:
            continue
        j = i + 1
        while j < hi and not re.match(r"^  - ", lines[j]):
            j += 1
        return i, j
    return None, None


def _norm_path(v) -> str:
    return str(v).replace("/", "\\").lower()


def _dataset_unchanged(existing: dict, desired: dict) -> bool:
    for k in _DATASET_MANAGED_FIELDS:
        a, b = existing.get(k), desired.get(k)
        if k == "path":
            if _norm_path(a) != _norm_path(b):
                return False
        elif a != b:
            return False
    return True


def _render_with_entry(text: str, entry: dict, dataset_id: str) -> str | None:
    """在 datasets 段内追加/替换单条条目，其余字节原样保留；不安全则返回 None。"""
    lines = text.splitlines(keepends=True)
    ds_start, inline = _locate_datasets(lines)
    if ds_start is None:
        return None
    region_end = _datasets_region_end(lines, ds_start)
    block = _dump_dataset_block(entry)
    ei, ej = _find_entry_block(lines, ds_start + 1, region_end, dataset_id)
    if ei is not None:
        return "".join(lines[:ei]) + block + "".join(lines[ej:])
    # 新增：只接受空值或空 flow 列表；其它 inline 结构不猜测，避免写坏
    if inline and inline not in ("[]",):
        return None
    if inline == "[]":
        eol = "\r\n" if lines[ds_start].endswith("\r\n") else "\n"
        lines[ds_start] = "datasets:" + eol
        region_end = _datasets_region_end(lines, ds_start)
    prefix = "".join(lines[:region_end])
    suffix = "".join(lines[region_end:])
    if prefix and not prefix.endswith(("\n", "\r")):
        prefix += "\n"
    return prefix + block + suffix


def register_dataset_catalog(team: str, dataset: str, m: dict) -> bool:
    """把准入数据集登记到 agent_platform/catalogs/data_catalog.yaml（资产级）。

    正确的 dataset 级自动登记（CMP-483）。失败不阻断主流程（本函数是附加项）。

    dataset_id 口径与跨 team 去重：
      · dataset_id = **裸数据集名**（如 daily_clean / ts_adj_factor），与 datasets
        段现有 317 条一致；**不用** catalog.json 的 `team__dataset` 键——后者是
        表级扁平命名空间，而 datasets 段是资产级，被 dataset_registry / _by_id /
        data_source_health / kpi_report 等按裸 dataset_id 查表，混用会让这些
        消费者全部查不到。
      · 去重键 = dataset_id。同一 dataset_id 已存在时：
          - path 相同 → 视为同一资产，按需更新（幂等，字段未变不写盘）；
          - path 不同 → 跨 team 同名冲突：不覆盖、返回 False 并告警，避免把别队
            的登记冲掉（登记缺失交由 DATA1 人工合并）。
    owner 兜底见 _dataset_owner：manifest 无 owner 时取 team 大写，绝不写空壳。
    """
    if not REGISTER_DATASET_CATALOG_ENABLED:
        return False
    if not DATASET_CATALOG.exists():
        return False
    try:
        from ruamel.yaml import YAML
    except ImportError:            # ruamel 不可用 → 安全跳过，绝不回退 safe_dump
        _log.warning("CMP-483: ruamel.yaml 不可用，跳过 dataset 级登记（不写盘）")
        return False
    try:
        text = DATASET_CATALOG.read_bytes().decode("utf-8")
        ry = YAML()
        ry.preserve_quotes = True
        doc = ry.load(text) or {}
        ds = doc.get("datasets")
        if not isinstance(ds, list):
            return False
        desired = _build_dataset_entry(team, dataset, m)
        did = desired["dataset_id"]
        existing = None
        for item in ds:
            if isinstance(item, dict) and item.get("dataset_id") == did:
                existing = item
                break
        if existing is not None:
            if _norm_path(existing.get("path")) != _norm_path(desired["path"]):
                _log.warning(
                    "CMP-483: dataset_id=%s 已被 path=%s 占用，"
                    "跨 team 同名冲突，跳过登记（不覆盖）",
                    did, existing.get("path"))
                return False
            if _dataset_unchanged(existing, desired):
                return True        # 幂等：字段未变，绝不写盘
            entry = dict(existing)
            entry.update(desired)  # 只覆盖本函数管理的 9 个字段，保留 lifecycle 等
        else:
            entry = desired
        new_text = _render_with_entry(text, entry, did)
        if new_text is None:
            _log.warning("CMP-483: datasets 段结构无法安全拼接，跳过登记（不写盘）")
            return False
        if new_text == text:
            return True
        tmp = DATASET_CATALOG.with_suffix(".yaml.tmp")
        tmp.write_bytes(new_text.encode("utf-8"))
        os.replace(tmp, DATASET_CATALOG)
        return True
    except Exception as e:  # noqa: BLE001 —— 数据集级登记是附加项，失败不阻断准入
        _log.warning("CMP-483: dataset 级登记异常，已跳过：%s", e)
        return False


def write_receipt(src: Path, team: str, dataset: str, dest: Path,
                  part: Path, rows: int, mode: str) -> Path:
    acc = INBOX / "_accepted"
    acc.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    p = acc / ("%s_%s_%s.json" % (ts, team, dataset))
    p.write_text(json.dumps({
        "team": team, "dataset": dataset, "mode": mode,
        "rows": rows, "part": str(part.relative_to(REPO)).replace("\\", "/"),
        "dest": str(dest.relative_to(REPO)).replace("\\", "/"),
        "from": str(src.relative_to(REPO)).replace("\\", "/"),
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    return p


def move_to_rejected(src: Path, team: str, dataset: str, reason: Reject) -> Path:
    rej = INBOX / "_rejected"
    rej.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    target = rej / ("%s_%s_%s" % (ts, team or "unknown", dataset or "unknown"))
    try:
        shutil.move(str(src), str(target))
    except Exception:  # noqa: BLE001
        target = src
    try:
        (Path(target) / "_reason.json").write_text(json.dumps({
            "rejected_at": datetime.now().isoformat(timespec="seconds"),
            "gate": reason.gate,
            "issues": reason.issues,
        }, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass
    return target


# ─────────────────────────────── 主流程 ───────────────────────────────

def resolve_src(src: str | Path) -> Path:
    """把用户给的路径解析成收件箱内的绝对路径。

    接受三种写法（实测三种都有人会写）：
      1. 绝对路径              C:\\...\\data\\_inbox\\maliang\\kg_entities
      2. 带 data/_inbox 前缀    data/_inbox/maliang/kg_entities
      3. 相对收件箱             maliang/kg_entities
    """
    p = Path(src)
    if p.is_absolute():
        return p.resolve() if p.exists() else p

    s = str(src).replace("\\", "/").strip("/")
    # 剥掉可能的前缀
    for pre in ("quant_backtest/data/_inbox/", "data/_inbox/", "_inbox/"):
        if s.startswith(pre):
            s = s[len(pre):]
            break
    return (INBOX / s).resolve()


def ingest(src: str | Path, *, dry_run: bool = False, replace: bool = False) -> dict:
    src = resolve_src(src)
    if not src.is_dir():
        raise Reject("入口", [
            "%s 不是目录。可写：绝对路径 / data/_inbox/<team>/<dataset> / <team>/<dataset>"
            % src,
            "收件箱根目錄是 %s" % INBOX,
        ])

    try:
        rel = src.relative_to(INBOX)
    except ValueError:
        raise Reject("入口", ["收件箱只能是 %s 下的子目录（实际 %s）"
                              % (INBOX.relative_to(REPO), src)])
    parts = rel.parts
    if len(parts) < 2:
        raise Reject("入口", ["目录层级必须是 <team>/<dataset>，实际 %s" % rel])
    team, dataset = parts[0], parts[1]
    if team.startswith("_"):
        raise Reject("入口", ["team 不能以 _ 开头（%s 是保留目录）" % team])

    m = load_manifest(src)
    validate_manifest(m)
    if m["team"] != team or m["dataset"] != dataset:
        raise Reject("闸① 契约", [
            "manifest 的 team/dataset (%s/%s) 与目录 (%s/%s) 不一致 —— "
            "目录是索引真源，manifest 必须与之对齐"
            % (m["team"], m["dataset"], team, dataset)])

    df, data_file = load_data(src)
    check_rows(df, m, data_file)
    verdict = check_quality(df, m)

    dest = dest_dir(team, dataset)
    mode = check_idempotent(dest, replace)

    result = {
        "team": team, "dataset": dataset, "rows": int(len(df)),
        "columns": list(df.columns), "mode": mode,
        "dest": str(dest.relative_to(REPO)).replace("\\", "/"),
        "checks": verdict,
        "dry_run": dry_run,
    }
    if dry_run:
        result["status"] = "dry_run_ok"
        return result

    part = write_part(dest, df, mode)
    write_provenance(dest, m, verdict, part, data_file, mode)
    register_catalog(team, dataset, m, part, int(len(df)))
    ds_ok = register_dataset_catalog(team, dataset, m)
    receipt = write_receipt(src, team, dataset, dest, part, int(len(df)), mode)

    # 不删原始件：移到 _accepted/ 留档。血缘要能追到「他当时交上来的那份」，
    # 删掉就只剩入库后的 parquet，说不清有没有被中途改过。
    archive = INBOX / "_accepted" / ("%s_%s_%s" % (
        datetime.now().strftime("%Y%m%d_%H%M%S"), team, dataset))
    try:
        if src.exists():
            shutil.move(str(src), str(archive))
    except Exception:  # noqa: BLE001 —— 归档失败不该让已经入库的数据回滚
        pass

    result.update({
        "status": "accepted",
        "part": str(part.relative_to(REPO)).replace("\\", "/"),
        "receipt": str(receipt.relative_to(REPO)).replace("\\", "/"),
        "dataset_catalog": ds_ok,
    })
    return result


def scan_inbox() -> list[dict]:
    """列出收件箱里所有待处理的 <team>/<dataset>，并给出预判。"""
    if not INBOX.exists():
        return []
    out: list[dict] = []
    for team_dir in sorted(INBOX.iterdir()):
        if not team_dir.is_dir() or team_dir.name.startswith("_"):
            continue
        for ds_dir in sorted(team_dir.iterdir()):
            if not ds_dir.is_dir():
                continue
            row = {"team": team_dir.name, "dataset": ds_dir.name,
                   "path": str(ds_dir.relative_to(REPO)).replace("\\", "/")}
            try:
                m = load_manifest(ds_dir)
                validate_manifest(m)
                # 与 ingest() 同一判据：目录是索引真源，manifest 必须对齐
                if m.get("team") != team_dir.name or m.get("dataset") != ds_dir.name:
                    raise Reject("闸① 契约", [
                        "manifest 的 team/dataset (%s/%s) 与目录 (%s/%s) 不一致"
                        % (m.get("team"), m.get("dataset"), team_dir.name, ds_dir.name)])
                # scan_inbox 与 ingest 必须跑同一套闸，否则预判「ready」而
                # 真投递被拒 —— 用户看到 ready 以为能进，实际进不去。
                # 2026-11-26 实测漏了闸②：manifest 写 999 行、实读 2 行，
                # --scan 报 ready，真投递才 rejected（闸② 数据可读）。
                df, data_file = load_data(ds_dir)
                check_rows(df, m, data_file)
                check_quality(df, m)
                row.update({"status": "ready", "rows": int(len(df))})
            except Reject as e:
                row.update({"status": "will_reject", "gate": e.gate, "issues": e.issues})
            except Exception as e:  # noqa: BLE001
                row.update({"status": "error", "issues": [str(e)]})
            out.append(row)
    return out
