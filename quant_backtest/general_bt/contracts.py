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

    返回 dict：snapshot_id / bar_count / sha256 / created_at / calendar_days
    """
    fp = os.path.join(snapshot_dir, "snapshot_manifest.json")
    doc = {}
    if os.path.exists(fp):
        try:
            doc = json.load(open(fp, encoding="utf-8"))
        except Exception:
            doc = {}
    bars_fp = os.path.join(snapshot_dir, "bars.parquet")
    out = {
        "source": "manifest" if doc else UNKNOWN,
        "snapshot_id": doc.get("snapshot_id", UNKNOWN),
        "bar_count": doc.get("bar_count", UNKNOWN),
        "sha256": doc.get("sha256", UNKNOWN),
        "created_at": doc.get("created_at", UNKNOWN),
        "calendar_days": doc.get("calendar_days", UNKNOWN),
    }
    # 清单缺失时，用**实测**补两个可验证项（不冒充清单）
    if out["sha256"] == UNKNOWN and os.path.exists(bars_fp):
        out["sha256"] = sha256_file(bars_fp)
        out["source"] = "computed"
    # 「有 sha256」不等于「快照已冻结」：必须显式标出可复现性等级
    if out["source"] == "manifest":
        out["reproducible"] = True
        out["reproducibility_note"] = "manifest present (snapshot_id + sha256 declarative)"
    elif out["source"] == "computed":
        out["reproducible"] = False
        out["reproducibility_note"] = (
            "manifest missing：sha256 为实测文件哈希，只能证明「本次这份文件」；"
            "不能证明快照已固定，**不满足同输入可复现验收**")
    else:
        out["reproducible"] = False
        out["reproducibility_note"] = "no manifest and no bars.parquet hash available"
    return out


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
