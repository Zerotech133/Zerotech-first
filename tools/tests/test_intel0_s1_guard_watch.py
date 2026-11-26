# -*- coding: utf-8 -*-
"""INTEL0 S1 guard watch A裁定回归（2026-11-26）。

覆盖：logonly 降 INFO 不告警 / 硬矛盾仍 P1 / 增长回归仍 P2 /
测试标记剔除 / 混合只报告警级 / 退出码与 state 分级计数。
全部用临时日志 + 临时 state，不碰生产 ai.log 与生产 state 文件。
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, r"C:/aios/tools")
import intel0_s1_guard_watch as W  # noqa: E402

LOGONLY = "S1:pos_vs_neutral_logonly:利好"
NEG_BULL = "S1:neg_vs_bull:无直接"
POS_BEAR = "S1:pos_vs_bear:利好"
GROWTH = "S1:pos_vs_neutral_logonly:增长"


def _log(tmp_path, entries):
    p = tmp_path / "ai.log"
    p.write_text("\n".join(entries) + "\n", encoding="utf-8")
    return p


def _line(tag, title):
    # 时间戳动态生成，避免测试内写死日期字面量（码点纪律）
    return "[" + time.strftime("%m-%d %H:%M:%S") + "] jev S1 guard " + tag + " title=" + title


def test_logonly_downgraded_to_info(tmp_path):
    """A裁定核心：28 条 logonly 真实 tag 只计 INFO，不告警、退出码 0。"""
    p = _log(tmp_path, [_line(LOGONLY, "真实新闻" + str(i)) for i in range(28)])
    st = tmp_path / "state.json"
    total, test_n, real = W.scan_log(p)
    assert (total, test_n, len(real)) == (28, 0, 28)
    assert all(r["severity"] == "INFO" for r in real)
    rc = W.do_once(p, st)
    assert rc == 0, rc
    data = W.load_state(st)
    assert data["last_counts"]["info"] == 28 and data["last_counts"]["alert"] == 0
    assert data["alerted"] is False and data["alerts"] == []
    print("  [OK] 28 条 logonly → INFO / 退出码 0 / 零告警")


def test_hard_contradiction_still_p1(tmp_path):
    """硬矛盾（neg_vs_* / pos_vs_bear）仍报 P1、退出码 3。"""
    for tag in (NEG_BULL, POS_BEAR):
        p = _log(tmp_path, [_line(tag, "真实矛盾新闻")])
        st = tmp_path / ("st_" + tag.replace(":", "_") + ".json")
        assert W.do_once(p, st) == 3
        data = W.load_state(st)
        assert data["alerted"] is True
        assert data["first_real"]["severity"] == "P1"
        assert data["last_counts"]["alert"] == 1
    print("  [OK] neg_vs_bull / pos_vs_bear → P1 / 退出码 3")


def test_growth_regression_p2(tmp_path):
    """增长误伤回归仍报 P2（tag 或 title 含增长，优先于 INFO）。"""
    cases = [
        _line(GROWTH, "真实新闻"),
        _line(LOGONLY, "增长放缓误伤样本"),
    ]
    for i, line in enumerate(cases):
        p = _log(tmp_path, [line])
        st = tmp_path / ("st_growth_" + str(i) + ".json")
        assert W.do_once(p, st) == 3
        assert W.load_state(st)["first_real"]["severity"] == "P2"
    print("  [OK] tag/title 含增长 → P2 / 退出码 3")


def test_test_marker_excluded(tmp_path):
    """test / remote-test / verify-sample 测试标记不计为真实样本。"""
    p = _log(tmp_path, [
        _line(LOGONLY, "test"),
        _line(NEG_BULL, "remote-test"),
        _line(GROWTH, "verify-sample"),
    ])
    total, test_n, real = W.scan_log(p)
    assert (total, test_n, len(real)) == (3, 3, 0)
    assert W.do_once(p, tmp_path / "st.json") == 0
    print("  [OK] 三类测试标记剔除")


def test_mixed_only_alerts_fired(tmp_path):
    """混合场景：first_real 必须是告警级，不能是排前面的 logonly 观察档。"""
    p = _log(tmp_path, [_line(LOGONLY, "观察新闻"), _line(NEG_BULL, "矛盾新闻")])
    st = tmp_path / "st.json"
    assert W.do_once(p, st) == 3
    data = W.load_state(st)
    assert data["first_real"]["tag"] == NEG_BULL
    assert data["last_counts"]["info"] == 1 and data["last_counts"]["alert"] == 1
    print("  [OK] 混合场景 first_real 取告警级 / INFO 不混入")


def test_readonly_log(tmp_path):
    """只读性：扫描前后 ai.log 字节不变。"""
    p = _log(tmp_path, [_line(LOGONLY, "真实新闻")])
    before = p.read_bytes()
    W.do_once(p, tmp_path / "st.json")
    assert p.read_bytes() == before
    print("  [OK] ai.log 字节未变")


if __name__ == "__main__":
    print("=== INTEL0 S1 guard watch A裁定回归 ===")
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        for fn in (
            test_logonly_downgraded_to_info,
            test_hard_contradiction_still_p1,
            test_growth_regression_p2,
            test_test_marker_excluded,
            test_mixed_only_alerts_fired,
            test_readonly_log,
        ):
            fn(root)
    print("ALL PASS")
