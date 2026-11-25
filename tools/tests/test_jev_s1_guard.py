# -*- coding: utf-8 -*-
"""S1 reason-bias 闸门回归测试（WO-INTEL0-POLICY-20261125-01）。

覆盖：抽检发现的 4 条真实矛盾 + 正常样本不误伤 + 远端同构调用。
纯函数测试，不发网络请求、不写 news.db。
"""
import sys
from pathlib import Path

sys.path.insert(0, r'C:/aios/news_collector')
import news_ai as N  # noqa: E402
import jev_remote_judge as R  # noqa: E402


def _j(bias, reason, conf=0.6, impact='medium'):
    j = {'bias': bias, 'reason': reason, 'conf': conf, 'impact': impact,
         'event_type': 'policy', 'scope': 'macro', 'companies': []}
    return N._validate_jev(j)


def test_four_real_contradictions():
    """抽检 4 条硬矛盾：3 条强制回落 + 1 条 neutral 仅留痕。"""
    cases = [
        (#4 越南航空：reason 自认无 A 股标的却 bull
         'bull', '越南增持越航股权利好航空业复苏预期，但 A 股无直接对应标的。', True),
        (#8 红果短剧：bias=bear 但 reason 说利好
         'bear', '治理同质化将提升行业内容质量与长期价值，利好优质短剧公司 A 股表现。', True),
        (#16 半条被子：reason 明说不构成利好却 bull
         'bull', '该标题为常规时政报道，无市场交易属性，不构成任何投资利好信号。', True),
        (#5 真菌检测：neutral + "增长"reason → 方案A剔除增长词后不再触发（保留方向）
         'neutral', '行业指南推动真菌检测普及，预计 2026 年业绩稳健增长。', None),
    ]
    for bias, reason, expect in cases:
        j = _j(bias, reason)
        out, tag = N.guard_reason_bias(j, 'test')
        if expect is True:   # 强制回落
            assert tag is not None and 'logonly' not in tag, (bias, reason, tag)
            assert out['bias'] == 'neutral', (bias, out)
            assert out['conf'] == 0.5 and out['impact'] == 'low', out
            assert out['prob']['neutral'] > out['prob']['bull'], out['prob']
        elif expect is False:  # 仅留痕
            assert tag is not None and 'logonly' in tag, (bias, reason, tag)
            assert out['bias'] == 'neutral' and out['conf'] == 0.6, out
        else:  # None: 方案A剔除"增长"后不再触发，方向/conf 保持原样
            assert tag is None, (bias, reason, tag)
            assert out['bias'] == bias and out['conf'] == 0.6, out
    print('  [OK] 抽检样本：3 回落 + 1 不触发(增长词已剔除)')


def test_no_false_positive():
    """正常样本不误伤：bull+bull reason / bear+bear reason / neutral 平静 reason。"""
    ok_cases = [
        ('bull', '央行降准 50bp 释放流动性，直接利好银行板块信贷投放。'),
        ('bear', '公司业绩暴雷，净利润同比下滑 60%，供给冲击明确。'),
        ('neutral', '财政部发布常规统计数据，市场影响有限。'),
    ]
    for bias, reason in ok_cases:
        j = _j(bias, reason)
        out, tag = N.guard_reason_bias(j, 'test')
        assert tag is None, (bias, reason, tag)
        assert out['bias'] == bias and out['conf'] == 0.6, out
    print('  [OK] 3 条正常样本零误伤')


def test_growth_context_no_false_positive():
    """S1复检方案A：'增长'出现在负向语境（放缓/拖累/承压）不误伤。

    复检回放暴露 55 条纯误伤——"增长放缓/拖累增长/增长承压"被机械判正向，
    bear 信号被回落成 neutral。方案A从 _JEV_GUARD_POS 剔除"增长"根治。
    """
    mis_cases = [
        ('bear', '报告称中东冲突将拖累多哥经济，导致 2026 年前增长放缓。'),
        ('bear', '苹果在英国非接触支付市场面临主导权受挑战风险，可能影响其业务增长。'),
        ('bear', '工资下降抑制消费能力，拖累经济增长预期，对股市构成压力。'),
        ('bear', '核心业务收入下滑预示盈利增长承压，对股价构成负面影响。'),
    ]
    for bias, reason in mis_cases:
        j = _j(bias, reason)
        out, tag = N.guard_reason_bias(j, 'test')
        assert tag is None, (bias, reason, tag)
        assert out['bias'] == 'bear' and out['conf'] == 0.6, out
    # 真·正向词"利好/提振"仍在词表——不因剔除"增长"误伤真矛盾
    assert '利好' in N._JEV_GUARD_POS and '提振' in N._JEV_GUARD_POS
    assert '增长' not in N._JEV_GUARD_POS
    print('  [OK] 4 条"增长放缓"负向语境零误伤 + 正向词表完整性')


def test_remote_same_function():
    """远端复用同一函数（同构纪律）。"""
    assert R.N.guard_reason_bias is N.guard_reason_bias
    j = _j('bull', '该消息 A 股无直接对应标的。')
    out, tag = R.N.guard_reason_bias(j, 'remote-test')
    assert out['bias'] == 'neutral' and 'neg_vs_bull' in tag
    print('  [OK] 远端同构调用')


def test_idempotent():
    """幂等：已回落样本再过一次闸门不再改变。"""
    j = _j('bull', '不构成任何投资利好信号。')
    out1, tag1 = N.guard_reason_bias(j, 'test')
    out2, tag2 = N.guard_reason_bias(out1, 'test')
    assert out1['bias'] == out2['bias'] == 'neutral'
    assert out1['conf'] == out2['conf'] == 0.5
    # 回落后再过闸门，reason 仍含否定词但 bias 已 neutral → 不再触发强制回落
    assert tag2 is None or 'logonly' in tag2, tag2
    print('  [OK] 幂等')


if __name__ == '__main__':
    print('=== S1 guard 回归测试 ===')
    test_four_real_contradictions()
    test_no_false_positive()
    test_growth_context_no_false_positive()
    test_remote_same_function()
    test_idempotent()
    print('ALL PASS')
