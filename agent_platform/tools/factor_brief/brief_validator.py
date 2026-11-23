# -*- coding: utf-8 -*-
"""典韦 · 验证官 · 每日验证抽检（no_agent 脚本任务，零 token）。

等价于旧 cron 任务「典韦验证抽检」：抽 3 条 crosschecking，检查 validation.oos 字段齐备性。
⚠️ 字段以库里真实结构为准：ic_mean / ic_t / oos_status。
（旧 prompt 写的 excess_5d / hit_rate_5d 在库中不存在，属于旧任务的口径错误，本脚本按真实字段判定。）
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _common import load_proposals, stage_counts, pick, oos_of, oos_verdict, is_number, render

props = load_proposals()
sc = stage_counts(props)

lines = ["## 一、总量", "",
         f"- crosschecking：**{sc.get('crosschecking', 0)}** · pending_approval：{sc.get('pending_approval', 0)}",
         "", "## 二、抽检（3 条，确定性抽取）", ""]

checked = ok = 0
bad = []
for p in pick(props, "crosschecking", 3):
    checked += 1
    oos = oos_of(p)
    have, missing = oos_verdict(p)
    numeric_ok = is_number(oos.get("ic_mean")) and is_number(oos.get("ic_t"))
    good = not missing and numeric_ok
    if good:
        ok += 1
    else:
        reason = []
        if missing:
            reason.append("缺 " + ",".join(missing))
        if not numeric_ok:
            reason.append("ic_mean/ic_t 非数值")
        bad.append((p.get("proposal_id"), reason))
    lines.append(
        f"- `{p.get('proposal_id')}` {p.get('factor_id')}："
        f"ic_mean={oos.get('ic_mean')} ic_t={oos.get('ic_t')} status={oos.get('oos_status')} "
        f"gating={(p.get('validation') or {}).get('gating')} → {'合格' if good else '**不合格**'}")

lines += ["", "## 三、缺字段清单", ""]
if not bad:
    lines.append("- 无")
for pid, reason in bad:
    lines.append(f"- `{pid}`：{'；'.join(reason)}")

lines += ["", "---", "", f"抽检 {ok}/{checked} 字段齐备 · 不合格 {len(bad)} 条"]
print(render("典韦验证抽检（FACTOR1 验证官）", lines), end="")
