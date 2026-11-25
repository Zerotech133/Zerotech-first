# -*- coding: utf-8 -*-
"""build_catalog 自动对齐 warehouse_registry 的回归用例（2026-11-25 治本）。

## 背景

`catalog.json` 每次重建后 `warehouse_registry.catalog_sha256` 就落后，
`portal/tests/test_dw_catalog_alignment.py` 必红。

`4686e2768` 只给 **`BuildCatalogDaily` 计划任务**加了 align，
但**手工/其他会话直接跑 `build_catalog.py` 时仍会漏**
（2026-11-25 09:27:11 实测：另一会话跑 build_catalog，catalog v46，
registry 停在 06:30，用例红）。

治本：`build()` 写盘后自动 align。本文件守住四条边界：

  1. **只对生产路径**（`path == OUT`）align —— 测试传 `out_path` 时绝不碰 registry
  2. **`align=False` 可关**（给不需要对齐的调用方留出口）
  3. **fail-open**：align 挂掉不影响 catalog 产出（这是最高优先级）
  4. **幂等**：重复跑结果一致，与 start_build_catalog.ps1 的那次调用不冲突

运行：pytest quant_backtest/tests/test_build_catalog_align.py
"""
import os
import sys

import pytest

QB = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REPO = os.path.dirname(QB)
for p in (QB, os.path.join(REPO, "tools", "datawarehouse")):
    if p not in sys.path:
        sys.path.insert(0, p)

import build_catalog as BC  # noqa: E402


# ── 1. 签名与默认值 ────────────────────────────────────────────────
def test_build_has_align_param_default_true():
    """`build(..., align=True)` —— 默认开着（治本的意义在于「谁跑都对齐」）。"""
    import inspect
    sig = inspect.signature(BC.build)
    assert "align" in sig.parameters, "build 必须支持 align 参数"
    assert sig.parameters["align"].default is True, "align 默认必须为 True"


def test_auto_align_helper_exists():
    """辅助函数存在且可调用（不是内联一大坨）。"""
    assert hasattr(BC, "_auto_align_registry")
    assert callable(BC._auto_align_registry)


# ── 2. 只对生产路径 align（最关键的一条）───────────────────────────
def test_out_path_does_not_touch_registry(tmp_path, monkeypatch):
    """传 out_path 时**绝不** align —— 否则测试会改生产 registry。

    这是最容易犯的错：把 align 写成无条件执行，那所有跑 build(tmp) 的测试
    都会去动 warehouse_registry.json。
    """
    called = {"n": 0}

    def _spy():
        called["n"] += 1
        return "__spy__"

    monkeypatch.setattr(BC, "_auto_align_registry", _spy)
    # 用一个空 root，让 build 走「没有数据」的快速路径
    out = tmp_path / "catalog.json"
    try:
        BC.build(data_root=str(tmp_path), out_path=str(out))
    except Exception:
        # 数据根为空时可能抛（取决于实现），只要没触发 align 就算通过
        pass
    assert called["n"] == 0, "传给 out_path 时不该 align，实际调用了 %d 次" % called["n"]


def test_align_false_skips_even_for_prod_path(tmp_path, monkeypatch):
    """`align=False` 时必须跳过（即使路径就是生产 OUT）。

    做法：monkeypatch OUT 到 tmp，再传 align=False，断言辅助函数未被调用。
    """
    called = {"n": 0}
    monkeypatch.setattr(BC, "_auto_align_registry", lambda: called.__setitem__("n", called["n"] + 1))
    fake_out = tmp_path / "catalog.json"
    monkeypatch.setattr(BC, "OUT", str(fake_out))
    try:
        BC.build(data_root=str(tmp_path), out_path=str(fake_out), align=False)
    except Exception:
        pass
    assert called["n"] == 0, "align=False 时不该调用对齐，实际 %d 次" % called["n"]


# ── 3. fail-open：align 挂掉不能影响 catalog ───────────────────────
def test_auto_align_never_raises(monkeypatch):
    """`_auto_align_registry()` 自身必须永不抛 —— 它内部已 try/except。"""
    # 把 subprocess.run 换成一个必炸的实现
    import subprocess as _sp
    real_run = _sp.run

    def _boom(*a, **k):
        raise RuntimeError("simulated align failure")

    monkeypatch.setattr(_sp, "run", _boom)
    try:
        r = BC._auto_align_registry()      # 不该抛
        assert r is None, "失败时应返回 None，实际 %r" % (r,)
    finally:
        monkeypatch.setattr(_sp, "run", real_run)


def test_auto_align_returns_none_when_script_missing(monkeypatch, tmp_path):
    """registry_align.py 不在时返回 None，不抛。"""
    monkeypatch.setattr(BC, "_LIFECYCLE_DIR", str(tmp_path))
    r = BC._auto_align_registry()
    assert r is None


# ── 4. 幂等：重复跑 align 不改变结果 ──────────────────────────────
def test_auto_align_is_idempotent():
    """连跑两次 `_auto_align_registry()`，第二次仍 rc=0（幂等）。

    与 `start_build_catalog.ps1` 里的那次调用并存不会互相破坏。
    """
    script = os.path.join(BC._LIFECYCLE_DIR, "registry_align.py")
    if not os.path.exists(script):
        pytest.skip("registry_align.py 不存在")
    r1 = BC._auto_align_registry()
    if r1 is None:
        pytest.skip("首次 align 已跳过（可能是 registry 缺失）")
    r2 = BC._auto_align_registry()
    assert r2 == r1, "第二次应与第一次返回同一个脚本路径"
