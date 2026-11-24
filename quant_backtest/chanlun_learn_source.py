# -*- coding: utf-8 -*-
"""I4 核心改造：把 l1_run 的数据源从静态 ledger JSON 切到 chanlun_pool.jsonl。

设计原则（不打无准备的仗）：
1. **不动 l1_run 的判定逻辑** —— 只换输入数据的**来源**，字段形状完全等价。
2. **默认 auto**：比较两侧最新日，谁新用谁，并在 findings 里写明选了哪个。
3. **可强制回退**：`source="json"` 走旧路，出问题能一行切回。
4. **字段映射有据**（实测 2026-11-25）：
      chanlun_pool.jsonl        旧 ledger JSON (days[day])
      ─────────────────         ──────────────────────────
      detect_date             →  键（day / found_day）
      reg (up|down|flat)      →  regime
      type ∈ {1买,2买,3买}    →  actions[].type = "sig_buy"  + stock=code
      type ∈ {1卖,2卖,3卖}    →  actions[].type = "sig_sell" + stock=code

为什么要换：旧源 `ledger_20251013_20261012.json` 是 2026-10-13 生成的一次性回放
（242 天，末 2026-10-12），上游 `poc_adapter_chanlun_*.json` 10-15 后停产。
于是 L1 每天 `recorded: 0`（信号全已记账）→ ledger 永远停在 10 月 →
czsc 判定 `skip_stale_ledger` 永久跳过。新源 `chanlun_pool.jsonl` 仍日更（末 2026-11-23）。
"""

import io


def _d8(v):
    """任意日期表示 → 8 位 YYYYMMDD 字符串；不合法返回空串。

    必须与 l1_run 的口径一致：closes 的键是 int 8 位（20250102），
    旧 ledger 的 days 键是 str 8 位（'20251013'），
    l1_run L351 用 `str(d)` 与 all_days 做**字符串**比较 —— 格式必须同为 8 位。
    """
    s = str(v or "").strip()
    if len(s) >= 10 and s[4] == "-" and s[7] == "-":
        s = s[:10].replace("-", "")
    if len(s) == 8 and s.isdigit():
        return s
    return ""


def pool_as_ledger_shape(pool_rows):
    """把 chanlun_pool.jsonl 的行列表转成 l1_run 需要的 {"days": {...}} 形状。

    纯函数，便于单测。
    """
    BUY = ("1买", "2买", "3买")
    SELL = ("1卖", "2卖", "3卖")
    days = {}
    for r in pool_rows:
        # D3（2026-11-25 审计）：脏行（None / 字符串 / list）直接跳过，不崩。
        # 修前实测：喂 None 会 AttributeError: 'NoneType' object has no attribute 'get'。
        if not isinstance(r, dict):
            continue
        day = _d8(r.get("detect_date"))
        if not day:
            continue
        code = str(r.get("code") or "").strip()
        if not code:
            continue
        t = str(r.get("type") or "")
        if t in BUY:
            act = "sig_buy"
        elif t in SELL:
            act = "sig_sell"
        else:
            continue
        ent = days.setdefault(day, {"regime": None, "actions": []})
        # regime：同一交易日的多条信号里 reg 应一致；不一致时保留首个非空
        if ent["regime"] is None:
            reg = r.get("reg")
            if reg:
                ent["regime"] = str(reg)
        ent["actions"].append({"type": act, "stock": code})
    return {"days": days}


def load_ledger(path, source="auto", pool_path=None, findings=None):
    """按 source 取 ledger 数据。返回 (doc, 说明字符串)。

    source:
      "json"  -> 只读旧静态 ledger JSON
      "pool"  -> 只读 chanlun_pool.jsonl（转形状）
      "auto"  -> 比较两侧 days 最新日，谁新用谁
    """
    import json
    import os

    # D1（2026-11-25 审计）：未知 source 必须报错，不得静默降级为 auto。
    # 修前实测：source='bogus' 会走 auto 分支并返回结果，参数名拼错完全看不出来。
    if source not in ("auto", "json", "pool"):
        raise ValueError(
            "未知 source=%r（允许：auto / json / pool）" % (source,))

    note = ""
    if source == "json":
        doc = json.load(io.open(path, encoding="utf-8"))
        return doc, "source=json（强制旧静态 ledger）"

    if source == "pool":
        if not pool_path or not os.path.exists(pool_path):
            raise FileNotFoundError("chanlun_pool.jsonl 不存在: %s" % pool_path)
        rows = []
        with io.open(pool_path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    rows.append(json.loads(line))
                except Exception:  # noqa: BLE001
                    continue
        doc = pool_as_ledger_shape(rows)
        return doc, "source=pool（chanlun_pool.jsonl，%d 行 → %d 天）" % (
            len(rows), len(doc["days"]))

    # auto
    old = None
    try:
        old = json.load(io.open(path, encoding="utf-8"))
    except Exception:  # noqa: BLE001
        old = None
    new = None
    if pool_path and os.path.exists(pool_path):
        rows = []
        try:
            with io.open(pool_path, encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        rows.append(json.loads(line))
                    except Exception:  # noqa: BLE001
                        continue
            new = pool_as_ledger_shape(rows)
        except Exception:  # noqa: BLE001
            new = None

    # 两侧可能一个 8 位、一个 10 位；比较前统一归一到 8 位（否则 '20261012' > '2026-11-23'）
    old_last = _d8(max((old.get("days") or {}).keys() or [""])) if old else ""
    new_last = _d8(max((new.get("days") or {}).keys() or [""])) if new else ""

    old_empty = not ((old or {}).get("days") or {})
    new_empty = not ((new or {}).get("days") or {})
    if old is None and new is None:
        raise FileNotFoundError("两个数据源都不可读")
    # D2（2026-11-25 审计）：两侧都「读到了但没有 days」= 没有可用数据。
    # 修前实测：会返回空表，到 l1_run 表现成「今天没信号」，
    # 与「数据源坏了」混为一谈 —— 必须显式报错。
    if old_empty and new_empty:
        raise ValueError(
            "两侧都无可用数据（旧 ledger days 空、pool days 空）；"
            "不要返回空表 —— 空表会被当成「今天没信号」。"
            " 旧=%r 新=%r" % (old_last, new_last))
    if new is None:
        return old, "source=auto → json（pool 不可读；末 %s）" % old_last
    if old is None:
        return new, "source=auto → pool（旧 ledger 不可读；末 %s）" % new_last
    if new_last >= old_last:
        note = "source=auto → pool（pool 末 %s >= ledger 末 %s）" % (new_last, old_last)
        return new, note
    note = "source=auto → json（ledger 末 %s > pool 末 %s）" % (old_last, new_last)
    return old, note


__all__ = ["pool_as_ledger_shape", "load_ledger"]
