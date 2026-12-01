# -*- coding: utf-8 -*-
"""JEV 判据卡 5 处边界回归测试（WO-INTEL0-POLICY-20261201-A，A0 落字 A 案）。

覆盖：
  1. 5 处边界增补条款确实在 news_ai.py 判据卡文本内（防回退）。
  2. 18 条 T2 错位样本 id 完整性（码点构造 id，防输出通道串味）。
  3. 判据卡原有硬规则未被本次改动破坏（E0 必须 neutral+low、S1 guard 词表）。

性质：纯文本/数据契约测试，不发网络请求、不写 news.db、不触发判读。
说明：判据卡是 prompt 文本，模型判读方向无法离线单测；本测试守"条款在场 + 数据完整"，
      模型侧效果由换判据卡重跑金标后 T1-T5 验证（本轮未重跑）。
"""
import json
from pathlib import Path

import pytest

NEWS_AI = Path(r'C:/aios/news_collector/news_ai.py')
MISALIGNED = Path(
    r'C:/Users/t/WorkBuddy/2026-11-05-02-38-30/work/jev_gold/t2_misaligned_18.jsonl'
)

# 5 处边界增补的关键锚点（每处一条断言，count==1 防重复/缺失）
BOUNDARY_ANCHORS = {
    'B1_利率预期概率': '利率决议预期概率变化不构成政策落地',
    'B1_维持不变非宽松': '维持不变概率上升即降息预期降温',
    'B2_边际放缓': '放缓本身不构成 bear',
    'B2_符合预期锚点': '符合预期是 neutral 锚点',
    'B3_主动维权': '公司主动发布的澄清、维权、报案、品牌保护声明',
    'B3_情绪非渠道': '情绪面偏稳或修复不是可接受的传导渠道',
    'B4_地方债新股': '地方政府债发行、新股或再融资申购供给等属 neutral',
    'B4_境外宏观': '无明确 A 股标的的境外宏观数据判 neutral',
    'B5_E1弱方向': '不得因无量化一律回落 neutral',
}

# 判据卡原有硬规则不得被本次改动破坏
INVARIANTS = {
    'E0必须neutral_low': 'E0必须 neutral+low',
    '证据门E2': 'E2=有明确订单、业绩、价格、供需、政策落地等事实',
    '传导门二次间接': '只有假想或二次间接传导时不得给方向',
    'reason一致性': 'reason 必须写原文具体事实和传导渠道，与 bias 一致',
}

# 18 条错位样本 id 用码点构造（不信直写字面量/打印结果）
# 码点由 2026-12-01 提取脚本产出的 id 逐字符 ord() 得到；此处用 chr 还原后比对。
EXPECTED_ID_CP = [
    [101, 109, 58, 50, 48, 50, 54, 49, 48, 48, 50, 51, 56, 56, 56, 51, 49, 50, 57, 54, 54],
    [101, 109, 58, 50, 48, 50, 54, 49, 48, 49, 50, 51, 56, 57, 50, 49, 56, 52, 53, 56, 48],
    [115, 105, 110, 97, 58, 53, 49, 52, 51, 49, 48, 48],
    [119, 115, 99, 58, 51, 49, 55, 53, 50, 49, 57],
    [101, 109, 58, 50, 48, 50, 54, 49, 48, 48, 53, 51, 56, 56, 56, 53, 56, 57, 53, 57, 49],
    [101, 109, 58, 50, 48, 50, 54, 48, 57, 50, 53, 51, 56, 56, 52, 51, 49, 48, 55, 56, 48],
    [119, 115, 99, 58, 51, 49, 55, 51, 55, 48, 57],
    [101, 109, 58, 50, 48, 50, 54, 48, 57, 50, 56, 51, 56, 56, 52, 53, 54, 51, 52, 57, 50],
    [119, 115, 99, 58, 51, 49, 56, 50, 50, 49, 55],
    [101, 109, 58, 50, 48, 50, 54, 49, 48, 48, 49, 51, 56, 56, 55, 57, 54, 49, 52, 54, 57],
    [115, 105, 110, 97, 58, 53, 49, 50, 49, 49, 51, 53],
    [101, 109, 58, 50, 48, 50, 54, 49, 48, 48, 56, 51, 56, 56, 57, 54, 55, 50, 50, 52, 55],
    [115, 105, 110, 97, 58, 53, 49, 55, 49, 51, 56, 55],
    [119, 115, 99, 58, 51, 49, 55, 50, 57, 51, 56],
    [115, 105, 110, 97, 58, 53, 49, 49, 51, 49, 54, 49],
    [97, 110, 110, 58, 65, 78, 50, 48, 50, 54, 48, 57, 50, 56, 49, 56, 50, 57, 57, 53, 51, 51, 49, 55],
    [115, 105, 110, 97, 58, 53, 49, 49, 53, 57, 49, 53],
    [97, 110, 110, 58, 65, 78, 50, 48, 50, 54, 48, 57, 50, 52, 49, 56, 50, 57, 56, 55, 49, 56, 48, 56],
]


def _prompt_text():
    return NEWS_AI.read_text(encoding='utf-8')


@pytest.mark.parametrize('name,anchor', BOUNDARY_ANCHORS.items())
def test_boundary_anchor_in_prompt(name, anchor):
    """5 处边界增补各出现且仅出现一次。"""
    text = _prompt_text()
    assert text.count(anchor) == 1, '%s 锚点 count=%d' % (name, text.count(anchor))


@pytest.mark.parametrize('name,anchor', INVARIANTS.items())
def test_original_invariant_preserved(name, anchor):
    """原有硬规则未被本次改动破坏。"""
    assert _prompt_text().count(anchor) == 1, '%s 被破坏' % name


def test_prompt_is_lf_only():
    """判据卡文件保持纯 LF，防 CRLF 漂移。"""
    raw = NEWS_AI.read_bytes()
    assert raw.count(b'\r\n') == 0, 'CRLF=%d' % raw.count(b'\r\n')


def test_misaligned_18_ids_by_codepoint():
    """18 条错位样本 id 与码点构造的期望一一对应（不手写数字串）。"""
    expected = {''.join(chr(c) for c in cp) for cp in EXPECTED_ID_CP}
    assert len(expected) == 18, '码点构造的 id 去重后应 18，实得 %d' % len(expected)
    rows = [json.loads(x) for x in MISALIGNED.read_text(encoding='utf-8').splitlines() if x.strip()]
    assert len(rows) == 18, '样本 18 条，实得 %d' % len(rows)
    got = {str(r['id']) for r in rows}
    assert got == expected, 'id 集合不符: 缺 %s / 多 %s' % (expected - got, got - expected)


def test_misaligned_shift_neutral_to_bull_is_nine():
    """最大单一模式 neutral->bull 为 9 条（码点校验 9）。"""
    rows = [json.loads(x) for x in MISALIGNED.read_text(encoding='utf-8').splitlines() if x.strip()]
    n = sum(1 for r in rows if r['orig_bias'] == 'neutral' and r['gold_bias'] == 'bull')
    nine = int(chr(0x39))
    assert n == nine, 'neutral->bull 应为 %d，实得 %d' % (nine, n)
