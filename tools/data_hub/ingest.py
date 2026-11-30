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
import json
import os
import re
import shutil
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
    tmp = CATALOG_FILE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, CATALOG_FILE)
    return True


def register_dataset_catalog(team: str, dataset: str, m: dict) -> bool:
    """登记到 data_catalog.yaml（数据集级）。失败不阻断主流程。"""
    if not DATASET_CATALOG.exists():
        return False
    try:
        import yaml
        d = yaml.safe_load(DATASET_CATALOG.read_text(encoding="utf-8")) or {}
        ds = d.setdefault("datasets", [])
        if not isinstance(ds, list):
            return False
        key = "%s/%s" % (team, dataset)
        for item in ds:
            if isinstance(item, dict) and item.get("id") == key:
                item.update({"team": team, "producer": m["producer"],
                             "upstream": m["upstream"], "curated": True})
                break
        else:
            ds.append({
                "id": key,
                "name": m["dataset"],
                "domain": m["domain"],
                "freq": m["freq"],
                "team": team,
                "producer": m["producer"],
                "upstream": m["upstream"],
                "description": m["description"],
                "curated": True,
            })
        tmp = DATASET_CATALOG.with_suffix(".yaml.tmp")
        tmp.write_text(yaml.safe_dump(d, allow_unicode=True, sort_keys=False),
                       encoding="utf-8")
        os.replace(tmp, DATASET_CATALOG)
        return True
    except Exception:  # noqa: BLE001 —— 数据集级登记是附加项，失败不该阻断准入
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
