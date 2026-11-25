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
        (#5 真菌检测：neutral + 正向 reason → 仅留痕
         'neutral', '行业指南推动真菌检测普及，预计 2026 年业绩稳健增长。', False),
    ]
    for bias, reason, should_revert in cases:
        j = _j(bias, reason)
        out, tag = N.guard_reason_bias(j, 'test')
        assert tag is not None, (bias, reason)
        if should_revert:
            assert out['bias'] == 'neutral', (bias, out)
            assert out['conf'] == 0.5 and out['impact'] == 'low', out
            assert out['prob']['neutral'] > out['prob']['bull'], out['prob']
            assert 'logonly' not in tag, tag
        else:
            assert out['bias'] == 'neutral' and out['conf'] == 0.6, out
            assert 'logonly' in tag, tag
    print('  [OK] 4 条真实矛盾：3 回落 + 1 留痕')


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
    test_remote_same_function()
    test_idempotent()
    print('ALL PASS')
