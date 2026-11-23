# -*- coding: utf-8 -*-
"""FACTOR1 执行位 · 挖掘闭环审计（no_agent 脚本任务，零 token）。

等价于旧 cron 任务「因子挖掘闭环·审计位」：
  阶段分布 / 待审队列 / 抽检留痕 / 闭环是否在位。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _common import (load_proposals, stage_counts, pick, oos_verdict, render,
                     closed_loop_line, is_number)

props = load_proposals()
sc = stage_counts(props)
loop_line, _ = closed_loop_line(props)

lines = ["## 一、阶段分布", "", f"- 提案总数：**{len(props)}**", ""]
for k in ("crosschecking", "pending_approval", "approved", "rejected", "flagged"):
    if sc.get(k):
        lines.append(f"- {k}: {sc[k]}")
other = {k: v for k, v in sc.items() if k not in
         ("crosschecking", "pending_approval", "approved", "rejected", "flagged")}
for k, v in other.items():
    lines.append(f"- {k}: {v}")
lines += ["", "## 二、待审队列", ""]
pend = [p for p in props if p.get("stage") == "pending_approval"]
if not pend:
    lines.append("- 无待审批提案")
for p in sorted(pend, key=lambda x: str(x.get("proposal_id"))):
    cc = (p.get("crosscheck") or {}).get("verdict") or "-"
    lines.append(f"- `{p.get('proposal_id')}` {p.get('factor_id')} 复核裁定={cc} "
                 f"更新={str(p.get('updated_at'))[:16]}")

lines += ["", "## 三、抽检（各阶段 2 条，按 proposal_id 升序确定性抽取）", ""]
checked = ok = 0
bad_ids = []
for stage in ("pending_approval", "crosschecking"):
    for p in pick(props, stage, 2):
        checked += 1
        have, missing = oos_verdict(p)
        verdict = (p.get("crosscheck") or {}).get("verdict")
        good = not missing and verdict
        if good:
            ok += 1
        else:
            bad_ids.append((p.get("proposal_id"), missing, verdict))
        lines.append(f"- `{p.get('proposal_id')}` [{stage}] OOS 齐备={len(have)}/3"
                     f"{'（缺 ' + ','.join(missing) + '）' if missing else ''} 复核裁定={verdict or '缺失'} "
                     f"→ {'合格' if good else '存疑'}")

lines += ["", "## 四、闭环判定", "", f"- {loop_line}"]
if bad_ids:
    lines += ["", "## 五、证据存疑清单", ""]
    for pid, missing, verdict in bad_ids:
        lines.append(f"- `{pid}`：缺 {','.join(missing) or '复核裁定'}")

lines += ["", "---", "", f"抽检 {ok}/{checked} 合格 · 需张松监督席跟进的存疑件 {len(bad_ids)} 条"]
print(render("挖掘闭环审计（FACTOR1 执行位）", lines), end="")
