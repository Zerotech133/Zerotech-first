#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""governance_review — 治理岗「按需复核」的调用方（C3 方案落地）。

定位：
  治理岗（MANCHONG1 / SEC1 / WATCH_TOWER 等）**保持云端 deepseek 绑定不变**。
  本模块只在「需要 32B 判一次」的时候被显式调用：
    1 数据绝对不能出内网（合规硬要求）
    2 云端不可用时的兜底
    3 单次高价值判断（人工触发的疑难复核）

★ 不改任何席位的 llm_binding —— 这是 C3 与 C1/C2 的本质区别。

依赖：llm_tier.py（端点与分级逻辑）、prompt_governance.py（怎么问）

用法：
    from governance_review import review_data_governance, review_arbitration

    # 数据治理：断点判定
    r = review_data_governance(
        chain_steps=["环节1 采集：...", ...],
        facts=["今天是周日", "表里最新是上周五"],
    )
    print(r.answer, r.model, r.elapsed)

    # 仲裁：信号冲突
    r = review_arbitration(
        signal_a="4H BOS 向上...",
        signal_b="14:30 公告减持 2%",
        position_state="持仓 +3%，止损 -2%，现在 14:50",
        rules=["公告时间距今不到 30 分钟属新信息", "止损优先于技术形态"],
    )

CLI：
    python -X utf8 governance_review.py --kind data_governance --json-file payload.json
    python -X utf8 governance_review.py --selftest
"""
from __future__ import annotations

import argparse
import json
import pathlib
import sys

# 同目录导入（agent_platform 下）
_HERE = pathlib.Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

from llm_tier import Result, strong_judge, tiered_judge  # noqa: E402
import prompt_governance as pg  # noqa: E402


# ══════════════════════════════════════════════════════════════════
# 三个「按需复核」入口
# ══════════════════════════════════════════════════════════════════

def review_data_governance(chain_steps: list[str], facts: list[str],
                           *, force_strong: bool = False) -> Result:
    """数据治理：断点判定。

    force_strong=False → 先本机快判（约 1s），拿不准再升级
    force_strong=True  → 直接 32B（约 13s，判对率最高）
    """
    prompt = pg.render_data_governance(chain_steps=chain_steps, facts=facts)
    return tiered_judge(prompt, force_strong=force_strong)


def review_table_diagnosis(table: str, writer: str, last_ok: str, status: str,
                           *, force_strong: bool = False) -> Result:
    """表缺失诊断。"""
    prompt = pg.render_table_diagnosis(table=table, writer=writer,
                                       last_ok=last_ok, status=status)
    return tiered_judge(prompt, force_strong=force_strong)


def review_security_audit(code_or_config: str, *,
                          force_strong: bool = False) -> Result:
    """安全审计。

    ★ 若 code_or_config 含真实凭据，调用方必须自己先换成低熵假值，
      否则本模块的文件或调用方代码会触发 pre-commit 凭据扫描。
    """
    prompt = pg.render_security_audit(code_or_config=code_or_config)
    return tiered_judge(prompt, force_strong=force_strong)


def review_arbitration(signal_a: str, signal_b: str, position_state: str,
                       rules: list[str], *, force_strong: bool = False) -> Result:
    """仲裁：信号冲突。

    rules 必须由人给（投资纪律是人定的），不要让模型自己发明。
    """
    prompt = pg.render_arbitration(signal_a=signal_a, signal_b=signal_b,
                                   position_state=position_state, rules=rules)
    return tiered_judge(prompt, force_strong=force_strong)


# ══════════════════════════════════════════════════════════════════
# 内网专用：强制 32B（数据不出网）
# ══════════════════════════════════════════════════════════════════

def review_offline_only(prompt: str) -> Result:
    """★ 合规场景：数据绝对不能出内网时用这个。

    只走 10.8.0.5 的 32B，绝不回落到云端。
    如果 32B 不可用，直接失败而不是降级到云端 —— 这正是「不出网」的含义。
    """
    r = strong_judge(prompt)
    if not r.ok:
        r.reason = "合规模式：32B 不可用，拒绝降级到云端（数据不能出内网）"
    return r


# ══════════════════════════════════════════════════════════════════
# CLI
# ══════════════════════════════════════════════════════════════════

KINDS = {
    "data_governance": (review_data_governance,
                        ("chain_steps", "facts")),
    "table_diagnosis": (review_table_diagnosis,
                        ("table", "writer", "last_ok", "status")),
    "security_audit": (review_security_audit, ("code_or_config",)),
    "arbitration": (review_arbitration,
                    ("signal_a", "signal_b", "position_state", "rules")),
}


def _selftest() -> int:
    print("=" * 92)
    print("selftest：按需复核四个入口")
    print("=" * 92)
    fails = 0

    # 1 数据治理（用 Q1 的真实数据）
    print("\n【1】review_data_governance（Q1 真实数据）")
    r = review_data_governance(
        chain_steps=[
            "环节1 采集：tushare 日线，每日 15:40 落库",
            "环节2 清洗：去掉 ST 与停牌，保留复权因子",
            "环节3 落库：写入 PG 表 daily，主键 (ts_code, trade_date)",
            "环节4 下游：选股脚本读 daily 表，按 trade_date = 今天()",
        ],
        facts=["今天是周日", "daily 表最新 trade_date 是上周五",
               "选股脚本报「无数据」"],
    )
    print(f"  ok={r.ok}  layer={r.layer}  model={r.model}  {r.elapsed}s")
    print(f"  答：{r.answer[:150]}")
    if not r.ok:
        fails += 1
        print(f"  error: {r.error[:120]}")

    # 2 内网专用（强制 32B，不回落）
    print("\n【2】review_offline_only（合规：不出网）")
    r2 = review_offline_only(
        "用一句话说明：为什么同一份代码在 Windows 和 Linux 上行为可能不同？")
    print(f"  ok={r2.ok}  model={r2.model}  {r2.elapsed}s")
    print(f"  答：{r2.answer[:150]}")
    if not r2.ok:
        fails += 1
        print(f"  error: {r2.error[:120]}")

    # 3 模板渲染（不调模型，只验 prompt）
    print("\n【3】prompt_governance 渲染（不调模型）")
    p = pg.render_arbitration(
        signal_a="4H BOS 向上 + 1H Supertrend 多头，但成交量连 3 根低于 20 日均量 60%",
        signal_b="14:30 公告「控股股东减持不超过 2%」",
        position_state="14:50，持仓 +3%，止损 -2%",
        rules=["公告时间距今不到 30 分钟属新信息",
               "止损优先于技术形态"],
    )
    checks = [
        ("含「必须写全称」", "必须写全称" in p),
        ("含 position_state", "持仓 +3%" in p),
        ("含 rules", "公告时间距今不到 30 分钟" in p),
        ("含「采信：」格式", "采信：" in p),
    ]
    for name, ok in checks:
        print(f"  {'✓' if ok else '✗'} {name}")
        if not ok:
            fails += 1

    print()
    print("=" * 92)
    print(f"  selftest {'全过' if fails == 0 else f'{fails} 项失败'}")
    print("=" * 92)
    return 0 if fails == 0 else 1


def main() -> int:
    ap = argparse.ArgumentParser(description="治理岗按需复核（C3 方案）")
    ap.add_argument("--kind", default="", choices=list(KINDS) + [""])
    ap.add_argument("--json-file", default="", help="参数 JSON 文件")
    ap.add_argument("--force-strong", action="store_true")
    ap.add_argument("--json", action="store_true", help="以 JSON 输出")
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args()

    if a.selftest:
        return _selftest()
    if not a.kind:
        ap.print_help()
        return 2
    if not a.json_file:
        print("需要 --json-file 提供参数", file=sys.stderr)
        return 2

    fn, keys = KINDS[a.kind]
    payload = json.loads(pathlib.Path(a.json_file).read_text(encoding="utf-8"))
    missing = [k for k in keys if k not in payload]
    if missing:
        print(f"缺少参数：{missing}", file=sys.stderr)
        return 2
    kwargs = {k: payload[k] for k in keys}
    r = fn(**kwargs, force_strong=a.force_strong)

    if a.json:
        print(json.dumps(r.to_dict(), ensure_ascii=False, indent=2))
    else:
        print(f"ok={r.ok}  layer={r.layer}  model={r.model}  {r.elapsed}s")
        if r.escalated:
            print(f"escalated=True  conflict={r.conflict}")
            print(f"reason: {r.reason}")
        print(f"\n{r.answer}")
        if r.error:
            print(f"\n[error] {r.error}")
    return 0 if r.ok else 1


if __name__ == "__main__":
    sys.exit(main())
