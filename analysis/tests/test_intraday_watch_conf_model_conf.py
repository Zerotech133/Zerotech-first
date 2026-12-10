# -*- coding: utf-8 -*-
"""#467 conf → model_conf 双读兼容回归测试。

防回退点：
  1. _jev_conf 必须 model_conf 优先、缺失回落 conf
  2. 坏值/缺字段一律 None（坏数据不得变成信号）
  3. intraday_watch 的两处消费点不得直读 jev.get("conf")（必须走 _jev_conf）
  4. news_ai.py 写侧双写仍在（model_conf + conf 兼容镜像）
"""
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
IW = ROOT / "analysis" / "intraday_watch.py"
NAI = ROOT / "news_collector" / "news_ai.py"


@pytest.fixture(scope="module")
def iw_mod():
    import sys
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from analysis import intraday_watch as m
    return m


@pytest.mark.parametrize("jev,want", [
    ({"model_conf": 0.85, "conf": 0.60}, 0.85),   # 正名优先
    ({"conf": 0.60}, 0.60),                        # 存量回落
    ({"model_conf": 0.0, "conf": 0.9}, 0.0),       # 0 是有效值，不回落
    ({"model_conf": None, "conf": 0.5}, 0.5),      # None 回落
    ({"model_conf": "0.75"}, 0.75),                # 字符串数值
])
def test_jev_conf_dual_read(iw_mod, jev, want):
    got = iw_mod._jev_conf(jev)
    assert got is not None
    assert abs(got - want) < 1e-9


@pytest.mark.parametrize("jev", [
    {},
    None,
    {"conf": "bad"},
    {"model_conf": float("nan")},
    {"model_conf": float("inf")},
])
def test_jev_conf_bad_values_none(iw_mod, jev):
    assert iw_mod._jev_conf(jev) is None


def test_consumers_use_helper():
    """两处消费点必须走 _jev_conf，不得直读 jev.get("conf")。

    注意：_jev_conf 函数体内部本就有一处 jev.get("conf")（回落逻辑），
    那是正确实现，判据只查函数外的消费点。
    """
    src = IW.read_text(encoding="utf-8")
    assert "def _jev_conf(" in src
    n_use = len(re.findall(r"_jev_conf\(jev\)", src))
    assert n_use >= 2, "消费点未全部改用 _jev_conf（实际 %d 处）" % n_use
    start = src.find("def _jev_conf(")
    end = src.find("\ndef ", start + 1)
    outside = src[:start] + (src[end:] if end > 0 else "")
    assert 'jev.get("conf")' not in outside, "函数外仍有直读 conf 的消费点"


def test_writer_dual_write():
    """写侧双写：model_conf 正名 + conf 兼容镜像。"""
    nai = NAI.read_text(encoding="utf-8")
    assert 'd.get("model_conf", d.get("conf"))' in nai
    assert 'd["conf"] = conf' in nai
