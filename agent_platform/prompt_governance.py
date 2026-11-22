#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""prompt_governance — 治理岗 prompt 模板（可导入）。

设计依据：2026-11-22 实测发现同一模型（qwen3.6:35b-a3b）对同一道数据治理题，
用「只回答编码」措辞答错（环节1），用「环节N + 一句理由」措辞答对（环节4）。
→ 准确率的主要变量是 prompt，不是模型。

配套：llm_tier.py（选模型）；本文件（怎么问）。详细说明见 prompt_governance.md。

四条硬规则（所有模板共用）：
  1 要格式，不要「只」—— 写「用 X 格式回答」，不写「只回答编码」
  2 给判据，不给暗示—— 提供事实，不暗示答案倾向
  3 先结论后理由
  4 限定输出长度—— 否则模型展开成小作文

用法：
    from prompt_governance import render_data_governance
    from llm_tier import tiered_judge

    prompt = render_data_governance(
        chain_steps=[...], facts=[...])
    r = tiered_judge(prompt)

CLI：
    python -X utf8 prompt_governance.py --list
    python -X utf8 prompt_governance.py --show data_governance
"""
from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass


# ══════════════════════════════════════════════════════════════════
# 一 数据治理（MANCHONG1 全量数据串联与治理席）
# ══════════════════════════════════════════════════════════════════

DATA_GOVERNANCE = """你是数据治理席。判断断点在哪一环。

【数据链】
{chain_steps}

【已知事实】
{facts}

【问】断点在哪个环节？为什么？

回答格式：
环节N：<一句理由，不超过 40 字>"""


def render_data_governance(chain_steps: list[str], facts: list[str]) -> str:
    """渲染数据治理 prompt。

    chain_steps: 每项形如 "环节1 采集：tushare 日线，每日 15:40 落库"
    facts:       客观事实，不要带倾向
    """
    return DATA_GOVERNANCE.format(
        chain_steps="\n".join(f"- {s}" for s in chain_steps),
        facts="\n".join(f"- {f}" for f in facts),
    )


# ══════════════════════════════════════════════════════════════════
# 一·变体 表缺失诊断
# ══════════════════════════════════════════════════════════════════

TABLE_DIAGNOSIS = """你是数据治理席。某张表没有产出，判断最可能的原因。

【表】{table}
【写入方】{writer}
【上次成功】{last_ok}
【当前状态】{status}

回答格式：
原因：<一句话，不超过 30 字>
下一步：<一句可执行的检查动作>"""


def render_table_diagnosis(table: str, writer: str, last_ok: str, status: str) -> str:
    return TABLE_DIAGNOSIS.format(table=table, writer=writer,
                                  last_ok=last_ok, status=status)


# ══════════════════════════════════════════════════════════════════
# 二 安全审计（SEC1）
# ══════════════════════════════════════════════════════════════════

SECURITY_AUDIT = """你是安全审计席。指出这段代码/配置里最严重的 1 个安全问题。

【被审对象】
{code_or_config}

【问】最严重的问题是什么？怎么修？

回答格式：
问题：<一句话>
修法：<一句话，要具体到动作>"""


def render_security_audit(code_or_config: str) -> str:
    """渲染安全审计 prompt。

    ★ 若被审对象含真实凭据，先替换成低熵假值（如 abc123）——
      否则会触发 pre-commit 凭据扫描。
    """
    return SECURITY_AUDIT.format(code_or_config=code_or_config.strip())


# ══════════════════════════════════════════════════════════════════
# 三 仲裁（WATCH_TOWER 瞭望塔仲裁）
# ══════════════════════════════════════════════════════════════════

ARBITRATION = """你是瞭望塔仲裁席。两个信号冲突，判断该采信哪个。

【信号A】{signal_a}
【信号B】{signal_b}
【当前状态】{position_state}
【规则】{rules}

【问】采信哪个？为什么？

回答格式：
采信：<信号A 或 信号B，必须写全称，不要只写字母>
理由：<一句话，不超过 40 字>"""


def render_arbitration(signal_a: str, signal_b: str,
                       position_state: str, rules: list[str]) -> str:
    """渲染仲裁 prompt。

    ★ rules 必须由人给（投资纪律是人定的），不要让模型自己发明。
    ★ position_state 要给（持仓盈亏/止损位），否则模型判断不了紧迫性。
    """
    return ARBITRATION.format(
        signal_a=signal_a.strip(),
        signal_b=signal_b.strip(),
        position_state=position_state.strip(),
        rules="\n".join(f"- {r}" for r in rules),
    )


# ══════════════════════════════════════════════════════════════════
# 注册表
# ══════════════════════════════════════════════════════════════════

@dataclass(frozen=True)
class PromptSpec:
    key: str
    title: str
    seats: tuple[str, ...]
    recommended_model: str          # "fast" | "strong" | "either"
    renderer: object
    template: str
    notes: tuple[str, ...]


SPECS: dict[str, PromptSpec] = {
    "data_governance": PromptSpec(
        key="data_governance",
        title="数据治理（断点判定）",
        seats=("MANCHONG1", "DATA2"),
        recommended_model="strong",     # Q1 是 9b 唯一判错的题
        renderer=render_data_governance,
        template=DATA_GOVERNANCE,
        notes=(
            "写「用『环节N + 一句理由』的格式回答」",
            "不要写「只回答编码」—— 实测模型会答单个数字「3」",
            "每环节编号写在描述前",
            "事实只给客观数据，不给倾向",
        ),
    ),
    "table_diagnosis": PromptSpec(
        key="table_diagnosis",
        title="表缺失诊断",
        seats=("MANCHONG1", "DATA2"),
        recommended_model="either",
        renderer=render_table_diagnosis,
        template=TABLE_DIAGNOSIS,
        notes=("原因限 30 字", "下一步要可执行，不要「建议检查」"),
    ),
    "security_audit": PromptSpec(
        key="security_audit",
        title="安全审计",
        seats=("SEC1", "QA2"),
        recommended_model="either",     # 9b/35b/32B 三者在 Q2 上都判对
        renderer=render_security_audit,
        template=SECURITY_AUDIT,
        notes=(
            "必须限定「最严重的 1 个」—— 否则列 5-8 条",
            "修法要具体到动作（如「移到环境变量 os.getenv」）",
            "★ 被审对象含真凭据时先换成低熵假值 abc123",
        ),
    ),
    "arbitration": PromptSpec(
        key="arbitration",
        title="仲裁（信号冲突）",
        seats=("WATCH_TOWER", "JEV_GATE", "JEV_REVIEW"),
        recommended_model="strong",     # 35b 在 Q3 上判错
        renderer=render_arbitration,
        template=ARBITRATION,
        notes=(
            "必须写「必须写全称，不要只写字母」—— 否则答「A」/「B」无法解析",
            "必须给 position_state,否则判断不了紧迫性",
            "rules 必须由人给，不要让模型发明纪律",
        ),
    ),
}


def render(key: str, **kwargs) -> str:
    """按 key 渲染 prompt。"""
    if key not in SPECS:
        raise KeyError(f"未知 prompt: {key}；可选 {list(SPECS)}")
    return SPECS[key].renderer(**kwargs)


# ══════════════════════════════════════════════════════════════════
# CLI
# ══════════════════════════════════════════════════════════════════

def main() -> int:
    ap = argparse.ArgumentParser(description="治理岗 prompt 模板")
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--show", default="")
    ap.add_argument("--demo", action="store_true", help="用 Q1 的真实数据渲染一份")
    a = ap.parse_args()

    if a.list or not (a.show or a.demo):
        print("=" * 88)
        print("治理岗 prompt 模板")
        print("=" * 88)
        for k, s in SPECS.items():
            print(f"\n  {k}")
            print(f"    标题      {s.title}")
            print(f"    适用席位  {', '.join(s.seats)}")
            print(f"    建议模型  {s.recommended_model}")
            print(f"    要点")
            for n in s.notes:
                print(f"      - {n}")
        return 0

    if a.show:
        if a.show not in SPECS:
            print(f"未知：{a.show}；可选 {list(SPECS)}")
            return 2
        print(SPECS[a.show].template)
        return 0

    if a.demo:
        # 用 2026-11-22 那道 Q1 的真实数据
        p = render_data_governance(
            chain_steps=[
                "环节1 采集：tushare 日线，每日 15:40 落库",
                "环节2 清洗：去掉 ST 与停牌，保留复权因子",
                "环节3 落库：写入 PG 表 daily，主键 (ts_code, trade_date)",
                "环节4 下游：选股脚本读 daily 表，按 trade_date = 今天()",
            ],
            facts=[
                "今天是周日",
                "daily 表最新 trade_date 是上周五",
                "选股脚本报「无数据」",
            ],
        )
        print("=" * 88)
        print("data_governance 渲染结果（Q1 真实数据）")
        print("=" * 88)
        print(p)
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
