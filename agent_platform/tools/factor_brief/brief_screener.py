# -*- coding: utf-8 -*-
"""魏延 · 排查官 · 每日排查简报（no_agent 脚本任务，零 token）。

等价于旧 cron 任务「魏延排查简报」：抽 3 条 crosschecking，核查排查留痕是否含来源与日期。
判据用真实字段：screener（排查人/结论）、hypothesis（假设）、claim（主张）、created_at/updated_at。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _common import load_proposals, stage_counts, pick, render, parse_time

props = load_proposals()
sc = stage_counts(props)
cc_total = sc.get("crosschecking", 0)

lines = ["## 一、总量", "",
         f"- 提案总数：**{len(props)}**", f"- crosschecking：**{cc_total}**",
         f"- pending_approval：{sc.get('pending_approval', 0)} · approved：{sc.get('approved', 0)}",
         "", "## 二、抽检（3 条，确定性抽取）", ""]

checked = ok = 0
bad = []
for p in pick(props, "crosschecking", 3):
    checked += 1
    scr = p.get("screener") or {}
    hyp = p.get("hypothesis") or {}
    has_source = bool(scr.get("source") or p.get("source"))
    has_claim = bool((p.get("claim") or "").strip())
    has_date = bool(parse_time(p.get("created_at")) or parse_time(p.get("updated_at")))
    has_hyp = bool(hyp.get("statement") or hyp.get("template") or hyp.get("reasoning") or hyp)
    good = has_source and has_claim and has_date
    if good:
        ok += 1
    else:
        missing = []
        if not has_source:
            missing.append("来源")
        if not has_claim:
            missing.append("主张")
        if not has_date:
            missing.append("日期")
        bad.append((p.get("proposal_id"), missing))
    lines.append(f"- `{p.get('proposal_id')}` {p.get('factor_id')}：来源={'有' if has_source else '**缺**'} "
                 f"主张={'有' if has_claim else '**缺**'} 日期={'有' if has_date else '**缺**'} "
                 f"假设={'有' if has_hyp else '无'} → {'合格' if good else '**不合格**'}")

lines += ["", "## 三、缺来源/缺日期清单", ""]
if not bad:
    lines.append("- 无")
for pid, missing in bad:
    lines.append(f"- `{pid}`：缺 {','.join(missing)}")

lines += ["", "---", "", f"抽检 {ok}/{checked} 合格 · 不合格 {len(bad)} 条"]
print(render("魏延排查简报（FACTOR1 排查官）", lines), end="")
