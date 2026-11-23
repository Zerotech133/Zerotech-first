# -*- coding: utf-8 -*-
"""因子治理每日简报 · 公共层（确定性、零模型依赖）。

设计原则（2026-11-22 老田指令：cron 四席改纯脚本）：
- 只读 `factor_proposals.json`（factor_agent 的提案库），不调用 factor_agent 的写路径，
  避免触发 code-fingerprint / 独占锁 / 任何写副作用；
- 判定全部用真实存在字段，**不沿用旧 prompt 里写错字段名的那套**：
  旧 prompt 要求核查 validation.oos 的 excess_5d / hit_rate_5d，实际库里只有
  ic_mean / ic_t / oos_status —— 旧模式下模型只会报「缺字段」或幻觉编造。
- 输出 Markdown，no_agent cron 直接把 stdout 投递。
"""
import json
import os
from datetime import datetime, timedelta

PROPOSALS = r"C:\项目\zerobound-kg\factor_proto\factor_proposals.json"
BRIEF_HEADER = "因子治理日报 · {title} · {now}（确定性脚本，零模型）"


def now_str():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def load_proposals(path=PROPOSALS):
    with open(path, encoding="utf-8") as fh:
        db = json.load(fh)
    props = db.get("proposals") if isinstance(db, dict) else db
    return props or []


def parse_time(s):
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.strptime(str(s)[:19], fmt)
        except Exception:
            continue
    return None


def stage_counts(props):
    out = {}
    for p in props:
        k = p.get("stage") or "unknown"
        out[k] = out.get(k, 0) + 1
    return out


def oos_of(p):
    v = p.get("validation") or {}
    return v.get("oos") if isinstance(v.get("oos"), dict) else {}


def is_number(x):
    try:
        float(x)
        return True
    except Exception:
        return False


def oos_verdict(p):
    """返回 (齐备字段列表, 缺失字段列表)。字段以库里真实字段为准。"""
    oos = oos_of(p)
    need = ["ic_mean", "ic_t", "oos_status"]
    have = [k for k in need if oos.get(k) not in (None, "")]
    missing = [k for k in need if k not in have]
    return have, missing


def latest_update(props):
    ts = [parse_time(p.get("updated_at")) for p in props]
    ts = [t for t in ts if t]
    return max(ts) if ts else None


def pick(props, stage, n, prefer=None):
    """确定性抽检：按 proposal_id 升序取前 n 条（可加过滤谓词），不随机。"""
    pool = [p for p in props if p.get("stage") == stage]
    if prefer:
        pool = [p for p in pool if prefer(p)] or pool
    pool.sort(key=lambda p: str(p.get("proposal_id")))
    return pool[:n]


def render(title, lines):
    out = [BRIEF_HEADER.format(title=title, now=now_str()), ""]
    out.extend(lines)
    return "\n".join(out) + "\n"


def closed_loop_line(props, sla_days=3):
    lu = latest_update(props)
    if not lu:
        return "闭环状态：**断裂**（提案库无任何 updated_at）", None
    age = (datetime.now() - lu).days
    if age <= sla_days:
        return f"闭环状态：**在位**（最新 updated_at {lu:%Y-%m-%d %H:%M}，距今 {age} 天）", age
    return (f"闭环状态：**断裂**（最新 updated_at {lu:%Y-%m-%d %H:%M}，距今 {age} 天 > {sla_days} 天，"
            f"说明挖掘/扫描链当日未产出）"), age
