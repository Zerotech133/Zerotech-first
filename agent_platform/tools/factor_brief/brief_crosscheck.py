# -*- coding: utf-8 -*-
"""庞德 · 复核官 · 每日存疑复核清单（no_agent 脚本任务，零 token）。

等价于旧 cron 任务「庞德存疑复核清单」：列出 FLAGGED / CONTRADICTED / needs_human_recheck 的提案，
对照 validation.oos 数值给处置建议（继续补证 / 需人工复核）。
判定全部来自 crosscheck.verdict 与 reasons，不依赖模型。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _common import load_proposals, stage_counts, oos_of, render

props = load_proposals()
sc = stage_counts(props)

verdicts = {}
for p in props:
    v = ((p.get("crosscheck") or {}).get("verdict") or "NONE")
    verdicts[v] = verdicts.get(v, 0) + 1

lines = ["## 一、复核裁定分布", ""]
for k in sorted(verdicts, key=lambda x: -verdicts[x]):
    lines.append(f"- {k}: {verdicts[k]}")
lines += ["", f"- 阶段：crosschecking {sc.get('crosschecking', 0)} · "
              f"pending_approval {sc.get('pending_approval', 0)} · approved {sc.get('approved', 0)}",
          "", "## 二、存疑 / 反向清单", ""]

flagged = [p for p in props
           if ((p.get("crosscheck") or {}).get("verdict") in ("FLAGGED", "CONTRADICTED"))
           or p.get("needs_human_recheck")]
flagged.sort(key=lambda p: str(p.get("proposal_id")))

if not flagged:
    lines.append("- 无存疑提案")
for p in flagged:
    cc = p.get("crosscheck") or {}
    oos = oos_of(p)
    verdict = cc.get("verdict")
    reasons = cc.get("reasons") or []
    if isinstance(reasons, list):
        reasons = "；".join(str(r)[:60] for r in reasons[:2])
    if verdict == "CONTRADICTED":
        action = "需人工复核（反向证据，禁提审）"
    elif verdict == "FLAGGED":
        action = "继续补证（存疑未反向）"
    else:
        action = "需人工复核（needs_human_recheck）"
    lines += [
        f"- `{p.get('proposal_id')}` {p.get('factor_id')} [{p.get('stage')}]",
        f"  - 存疑原因：{reasons or verdict}",
        f"  - OOS 对照：ic_mean={oos.get('ic_mean')} ic_t={oos.get('ic_t')} status={oos.get('oos_status')}",
        f"  - 建议处置：{action}",
    ]

lines += ["", "---", "", f"存疑共 {len(flagged)} 条（CONTRADICTED "
                          f"{sum(1 for p in flagged if ((p.get('crosscheck') or {}).get('verdict') == 'CONTRADICTED'))} / "
                          f"FLAGGED {sum(1 for p in flagged if ((p.get('crosscheck') or {}).get('verdict') == 'FLAGGED'))}）"]
print(render("庞德存疑复核清单（FACTOR1 复核官）", lines), end="")
