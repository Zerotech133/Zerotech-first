# -*- coding: utf-8 -*-
"""通用基础回测：四份契约（数据 / 信号 / 执行 / 结果）。

设计约束（2026-12-13 t83）：
- **不复用** `backtest_engine_v2.run_backtest`：其签名虽收 sig_buy/sig_sell，
  但内部绑死 chanlun（sig_zg / 3b_fail / score / 梯形加仓 / pool_today），
  用通用信号喂进去会产出**语义错误**的净值。本包是独立的日线执行器。
- 只复用 `COST` 常量（0.0015/边）与「原始价 / adj 价」的数据约定。
- 所有「不知道」必须显示为 UNKNOWN，不许编造。
"""
from __future__ import annotations

import hashlib
import json
import os

UNKNOWN = "unknown"

# 快照根白名单：`snapshot_dir` 来自 HTTP 请求，**不允许**任意路径读取
# （含 `..` / junction / symlink 指向的目录）。
# 2026-12-13 t87：主用 `GENERAL_BT_SNAPSHOT_ROOT`（单数，可含多个用 os.pathsep 分隔），
# `GENERAL_BT_SNAPSHOT_ROOTS`（复数）保留为兼容别名。
# **只有显式配置这两个之一才授权**；两个都未配置即 fail-closed。
# 2026-12-13 t87 修订：**删除** GENERAL_BT_DIR（作业目录）父目录的隐式授权 ——
# 它会把授权面无意放大到 jobs 的父目录（如 portal/data），且与「未配置默认拒绝」冲突。
SNAPSHOT_ROOT_ENV = "GENERAL_BT_SNAPSHOT_ROOT"
SNAPSHOT_ROOTS_ENV = "GENERAL_BT_SNAPSHOT_ROOTS"      # 兼容别名（关羽 t86 用此名）
SNAPSHOT_ENVS = (SNAPSHOT_ROOT_ENV, SNAPSHOT_ROOTS_ENV)


def allowed_snapshot_roots():
    roots = []
    for name in SNAPSHOT_ENVS:
        for part in (os.environ.get(name) or "").split(os.pathsep):
            if part.strip():
                roots.append(os.path.realpath(part.strip()))
    out, seen = [], set()          # 去重保序
    for r in roots:
        if r not in seen:
            seen.add(r)
            out.append(r)
    return out


def _within(real, root):
    """real 是否落在 root 内（含 root 本身）。用 commonpath 判，避免前缀误判。"""
    try:
        return os.path.commonpath([real, root]) == root
    except ValueError:          # 不同盘符 → 必不在同一根内
        return False


def assert_snapshot_allowed(snapshot_dir):
    """越界一律 ContractError（400），不吞不猜。"""
    if not snapshot_dir:
        raise ContractError("snapshot_dir required")
    real = os.path.realpath(snapshot_dir)      # 先解 junction/symlink/.. 再比
    roots = allowed_snapshot_roots()
    if not roots:
        raise ContractError(
            "snapshot_dir 未启用：需配置 %s（多个用 %r 分隔），"
            "当前白名单为空，拒绝读取任意路径" % (SNAPSHOT_ROOT_ENV, os.pathsep))
    for r in roots:
        if _within(real, r):
            return real
    raise ContractError("snapshot_dir 越界：%r 不在允许的快照根 %r 内" % (real, roots))

SCHEMA_DATA = "general_bt/data/v1"
SCHEMA_SIGNAL = "general_signal/v1"
SCHEMA_EXEC = "general_bt/exec/v1"
SCHEMA_RESULT = "general_bt/result/v1"
ENGINE_VERSION = "general_bt/0.1"

# 快照准入登记（t120 / P1-1）：白名单授权的是「目录集合」，不是「快照集合」——
# 任何能在 snapshots/ 下建目录的人都能让目录自动合法，manifest 的自述字段又只自报不自核。
# 所以再加一道显式登记：**未登记的快照一律不可用**（fail-closed）。
REGISTRY_SCHEMA = "general_bt/snapshot_registry/v1"
REGISTRY_ENV = "GENERAL_BT_REGISTRY_PATH"   # 测试/运维可覆盖；未设则用仓内默认路径
REGISTRY_PURPOSES = ("mechanism_only", "research_ok")

# 与 backtest_engine_v2.COST 同值（单边费用率）；此处不 import 老引擎，避免耦合
DEFAULT_COST = 0.0015
DEFAULT_SLIPPAGE_BPS = 0.0


class ContractError(ValueError):
    """输入不满足契约。调用方必须把它转成 4xx，且**不得写生产状态**。"""


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def load_manifest(snapshot_dir):
    """读快照清单；缺失字段一律 UNKNOWN，绝不补猜。

    2026-12-14 t113：**清单里写的 sha256 只是一句声明**。必须在运行时与
    `bars.parquet` 的实测哈希逐字节比对，否则「改了 bars 不改 manifest」的两次
    提交会撞到同一个 `input_digest` → 第二次直接复用第一次的 done 结果，
    等于拿旧结果冒充新输入（这是可复现性主张被架空的根因）。

    返回 dict：
      source            sha256 的**来源**：manifest / computed / unknown
      sha256            **实际内容哈希**（用于 job 身份，永远优先实测）
      declared_sha256   manifest 里写的那一句（无则 unknown）
      actual_sha256     bars.parquet 实测哈希（文件不在则 unknown）
      sha_mismatch      True=声明与实测不符 / False=一致 / None=无法判定
      reproducible      只有「声明存在且与实测一致」才为 True
    """
    fp = os.path.join(snapshot_dir, "snapshot_manifest.json")
    doc = {}
    if os.path.exists(fp):
        try:
            doc = json.load(open(fp, encoding="utf-8"))
        except Exception:
            doc = {}
    bars_fp = os.path.join(snapshot_dir, "bars.parquet")
    declared = doc.get("sha256", UNKNOWN) if doc else UNKNOWN
    actual = sha256_file(bars_fp) if os.path.exists(bars_fp) else UNKNOWN
    if declared != UNKNOWN:
        source = "manifest"
    elif actual != UNKNOWN:
        source = "computed"
    else:
        source = UNKNOWN
    if declared != UNKNOWN and actual != UNKNOWN:
        mismatch = declared != actual
    else:
        mismatch = None            # 缺声明或缺文件：**无法判定**，不是「一致」
    out = {
        "source": source,
        "snapshot_id": doc.get("snapshot_id", UNKNOWN),
        "bar_count": doc.get("bar_count", UNKNOWN),
        # job 身份用实测值：文件变了 → 摘要必变 → 不可能复用旧 done
        "sha256": actual if actual != UNKNOWN else declared,
        "declared_sha256": declared,
        "actual_sha256": actual,
        "sha_mismatch": mismatch,
        "created_at": doc.get("created_at", UNKNOWN),
        "calendar_days": doc.get("calendar_days", UNKNOWN),
    }
    # 「有 sha256」不等于「快照已冻结」：必须显式标出可复现性等级
    if mismatch is True:
        out["reproducible"] = False
        out["reproducibility_note"] = (
            "manifest 声明 %s 与 bars.parquet 实测 %s 不一致：快照被改写或清单未同步，"
            "**不可复现，且不得复用任何历史结果**（fail-closed）"
            % (str(declared)[:16], str(actual)[:16]))
    elif source == "manifest":
        out["reproducible"] = True
        out["reproducibility_note"] = (
            "manifest 声明 sha256 且与 bars.parquet 实测一致（运行时逐字节比对）")
    elif source == "computed":
        out["reproducible"] = False
        out["reproducibility_note"] = (
            "manifest missing：sha256 为实测文件哈希，只能证明「本次这份文件」；"
            "不能证明快照已固定，**不满足同输入可复现验收**")
    else:
        out["reproducible"] = False
        out["reproducibility_note"] = "no manifest and no bars.parquet hash available"
    return out


TRADABLE_REASON_NOT_REPRODUCIBLE = "snapshot_not_reproducible"


TRADABLE_REASON_NOT_REPRODUCIBLE = "snapshot_not_reproducible"
# t139：按登记 purpose 输出准入三态（缺/未知 → null + 原因，页面三态不默认 true）
TRADABLE_REASON_PURPOSE_UNKNOWN = "purpose_unknown"
TRADABLE_REASON_MECHANISM_ONLY = "purpose_mechanism_only"
TRADABLE_REASON_LEGACY = "base_result_legacy"


def tradability(snap, entry=None):
    """可交易性：**单一真源**，runner 不重算。

    带 `entry`（registry 登记项）时按 purpose 判定三态：
      mechanism_only                → (False, "purpose_mechanism_only")
      research_ok + reproducible    → (True, None)
      research_ok + 不可复现        → (False, "snapshot_not_reproducible")
      purpose 缺失 / 非法            → (None, "purpose_unknown")   ← **不是 True，也不是 False**
    不带 `entry` 时退回 t131 的旧语义（按 reproducible 二元判定），仅供单元级调用；
    **runner 一律传 entry**，生产路径永远是 purpose 感知的。
    """
    snap = snap or {}
    if entry is None:
        if snap.get("reproducible") is True:
            return True, None
        return False, TRADABLE_REASON_NOT_REPRODUCIBLE
    purpose = (entry or {}).get("purpose")
    if purpose == "mechanism_only":
        return False, TRADABLE_REASON_MECHANISM_ONLY
    if purpose == "research_ok":
        if snap.get("reproducible") is True:
            return True, None
        return False, TRADABLE_REASON_NOT_REPRODUCIBLE
    return None, TRADABLE_REASON_PURPOSE_UNKNOWN


def assert_registry_consistent(entry, snap, snapshot_id=None):
    """登记项里**声明**的 sha256 必须与 bars 实测相等；不等即 400。不声明则不校验。"""
    entry = entry or {}
    declared = entry.get("sha256")
    if not declared:
        return entry
    actual = (snap or {}).get("actual_sha256") or (snap or {}).get("sha256")
    if actual and str(declared) != str(actual):
        raise ContractError(
            "snapshot_registry_sha_mismatch: %r 登记 sha256=%s 与 bars.parquet 实测 %s 不一致，"
            "拒绝运行（登记必须与冻结内容同步）"
            % (snapshot_id, str(declared)[:16], str(actual)[:16]))
    return entry


def assert_manifest_consistent(snap):
    """清单与文件不一致 → 400（fail-closed）。放在任何读写状态之前。"""
    if snap.get("sha_mismatch") is True:
        raise ContractError(
            "snapshot_manifest_sha_mismatch: manifest 声明 %r 与 bars.parquet 实测 %r 不一致，"
            "拒绝运行（快照不可变：清单必须与文件同步）"
            % (snap.get("declared_sha256"), snap.get("actual_sha256")))
    return snap


def validate_signal_doc(doc):
    """信号契约校验。任何缺项 → ContractError（不猜、不降级）。"""
    if not isinstance(doc, dict):
        raise ContractError("signal payload must be an object")
    if doc.get("schema") != SCHEMA_SIGNAL:
        raise ContractError("signal.schema must be %r, got %r"
                            % (SCHEMA_SIGNAL, doc.get("schema")))
    sid = doc.get("strategy_id")
    sver = doc.get("strategy_version")
    asof = doc.get("asof")
    if not sid:
        raise ContractError("signal.strategy_id required")
    if not sver:
        raise ContractError("signal.strategy_version required")
    if not isinstance(asof, str) or len(asof) != 8 or not asof.isdigit():
        raise ContractError("signal.asof must be YYYYMMDD")
    sigs = doc.get("signals")
    if not isinstance(sigs, list):
        raise ContractError("signal.signals must be a list")
    clean = []
    for i, s in enumerate(sigs):
        if not isinstance(s, dict):
            raise ContractError("signals[%d] must be object" % i)
        sym = s.get("symbol")
        day = s.get("signal_date")
        act = s.get("action")
        if not sym:
            raise ContractError("signals[%d].symbol required" % i)
        if not isinstance(day, str) or len(day) != 8 or not day.isdigit():
            raise ContractError("signals[%d].signal_date must be YYYYMMDD" % i)
        if day > asof:
            raise ContractError("signals[%d].signal_date %s > asof %s（信号不可先于可用日）"
                                % (i, day, asof))
        if act not in ("buy", "sell"):
            raise ContractError("signals[%d].action must be buy|sell" % i)
        pr = s.get("priority")
        if pr is not None and not isinstance(pr, (int, float)):
            raise ContractError("signals[%d].priority must be number" % i)
        clean.append({"symbol": str(sym), "signal_date": day, "action": act,
                      "priority": pr})
    return {"strategy_id": str(sid), "strategy_version": str(sver),
            "asof": asof, "signals": clean}


def effective_params(params):
    """把「用户显式输入」与「最终生效值」分开记录。

    结果契约要求记录**完整生效参数**，而不只是用户填的那几个；且必须是**钳制后**的值。
    成本口径与 backtest_engine_v2 对齐：per-side（买入 L1338 / 卖出 L1080 各收一次），
    往返 = 2 × cost_per_side。
    """
    p = dict(params or {})
    cost = float(p.get("cost_per_side", p.get("cost", DEFAULT_COST)))
    slip = float(p.get("slippage_bps", DEFAULT_SLIPPAGE_BPS))
    eff = {
        "d0": p.get("d0"),
        "d1": p.get("d1"),
        "top_n": int(p.get("top_n", 10)),
        "slot_pct": float(p.get("slot_pct", 0.08)),
        "cost_per_side": max(0.0, min(0.05, cost)),
        "cost_round_trip": max(0.0, min(0.05, cost)) * 2.0,
        "slippage_bps": max(0.0, min(200.0, slip)),
        "limit_check": bool(p.get("limit_check", False)),
        "max_defer_days": max(0, min(60, int(p.get("max_defer_days", 5)))),
        "init_cash": float(p.get("init_cash", 1.0)),
        "adjust": p.get("adjust", "none"),
    }
    missing = [k for k in ("d0", "d1") if not eff.get(k)]
    if missing:
        raise ContractError("params missing: %s" % ",".join(missing))
    if not (0 < eff["slot_pct"] <= 1.0):
        raise ContractError("params.slot_pct out of range (0,1]")
    if eff["init_cash"] <= 0:
        raise ContractError("params.init_cash must be > 0")
    if eff["adjust"] not in ("none", "qfq"):
        raise ContractError("params.adjust must be none|qfq")
    return eff


# --------------------------------------------------------------------------- #
# 快照准入登记（t120 / P1-1）
#
# 设计要点（与既有逻辑**零耦合**：不改 assert_snapshot_allowed / load_manifest）：
#   · 白名单（assert_snapshot_allowed）解决「能不能读这个路径」；
#   · 登记（assert_registered）解决「这个快照有没有资格被用」。
#   两者是不同问题：目录能读 ≠ 快照可信。
# --------------------------------------------------------------------------- #
def registry_path():
    """登记文件路径：优先环境变量，否则仓内 `quant_backtest/snapshots/registry.json`。"""
    env = os.environ.get(REGISTRY_ENV)
    if env:
        return env
    here = os.path.dirname(os.path.abspath(__file__))          # .../quant_backtest/general_bt
    return os.path.join(os.path.dirname(here), "snapshots", "registry.json")


def load_registry(path=None):
    """读准入登记并校验结构。

    **fail-closed**：文件缺失 / 非法 JSON / schema 不符 / snapshots 非对象 → 一律
    ContractError，绝不返回空登记（空登记会被误读成"没有快照被禁"）。
    """
    p = path or registry_path()
    if not os.path.exists(p):
        raise ContractError(
            "snapshot_registry_missing: 登记文件 %r 不存在；未登记快照一律不可用"
            "（fail-closed，不静默放行）" % p)
    try:
        with open(p, encoding="utf-8") as fh:
            doc = json.load(fh)
    except Exception as exc:
        raise ContractError("snapshot_registry_invalid_json: %r 解析失败: %s" % (p, exc))
    if not isinstance(doc, dict):
        raise ContractError("snapshot_registry_bad_schema: 顶层必须是对象，实际 %s"
                            % type(doc).__name__)
    if doc.get("schema") != REGISTRY_SCHEMA:
        raise ContractError("snapshot_registry_bad_schema: 期望 schema=%r，实际 %r"
                            % (REGISTRY_SCHEMA, doc.get("schema")))
    snaps = doc.get("snapshots")
    if not isinstance(snaps, dict):
        raise ContractError("snapshot_registry_bad_schema: snapshots 必须是对象，实际 %s"
                            % type(snaps).__name__)
    return doc


def assert_registered(snapshot_id, path=None):
    """快照准入断言：返回登记项（dict）；未登记/条目非法 → ContractError。

    消息里必须含 `snapshot_not_registered` 子串——调用方与测试都按它判定。
    """
    if not isinstance(snapshot_id, str) or not snapshot_id.strip():
        raise ContractError("snapshot_not_registered: snapshot_id 为空")
    doc = load_registry(path)
    entry = doc["snapshots"].get(snapshot_id)
    if not isinstance(entry, dict):
        raise ContractError(
            "snapshot_not_registered: %r 未在 %s 登记（已登记 %d 个）"
            % (snapshot_id, REGISTRY_SCHEMA, len(doc["snapshots"])))
    purpose = entry.get("purpose")
    if purpose not in REGISTRY_PURPOSES:
        raise ContractError(
            "snapshot_registry_bad_entry: %r 的 purpose=%r 不在 %r 内"
            % (snapshot_id, purpose, list(REGISTRY_PURPOSES)))
    return dict(entry)
