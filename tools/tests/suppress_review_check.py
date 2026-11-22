# -*- coding: utf-8 -*-
# 手动检查脚本，不是 pytest 用例，不要加 test_ 前缀。
# 本文件在**模块级**取 C:/项目/deliverables 的抑制令样本、逐份校验并跑完 6 个 case()
# （:47 assert len(sups)>=1、:48-51 逐份 assert schema/action、:74/79/98/112/128/147 六连 case）。
# 一旦命名为 test_*.py，pytest 会在**收集期**导入并执行整份脚本，deliverables 里那份
# 抑制令被清理/迁移时，全量 pytest 立刻在收集阶段 rc=2 中断（同 test_paper_trade_temporal_
# suppress.py 的坑，2026-11-20 一并处置）。故只手动跑：
#   python -X utf8 tools/tests/suppress_review_check.py
# 若将来要进 CI，请重写成真 pytest 用例：用 tmp_path 造抑制令/裁定文件夹具，别读
# C:/项目/deliverables 的真实日期样本；再改回 test_* 前缀并登记进 tools/test_gate.ps1
# 的 tools_key（tools 整个目录不进 fast，光加前缀不会被门跑）。
# 数据过期后如期失败，不许改断言凑绿——样本是 2026-11-16 那份抑制令校准的。
"""抑制令闭环的行为检查（手动脚本，非 pytest 用例）。

覆盖三件事：
  ① 复盘侧：抑制令存在即硬阻断（rc=2），不读预演篮子、不写累计台账；
  ② 抑制令读不出来时不许按「未抑制」放行；
  ③ 引擎侧：按 (src,batch) 排除被抑制批次，且排除条数恰好等于该批次条数。

日期/编号一律从产物动态读取，不写字面量；关键数字用 ord 序列复核。
"""
import contextlib
import importlib.util
import io
import json
import os
import shutil
import sys
import tempfile
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DELIV = ROOT.parent / "deliverables"
KG = ROOT.parent / "zerobound-kg"
sys.path.insert(0, str(ROOT / "tools" / "preopen"))
sys.path.insert(0, str(KG))
sys.path.insert(0, str(KG / "factor_proto"))

CLOSE = ROOT / "tools" / "review" / "close_review.py"
ENGINE = KG / "factor_proto" / "paper_engine.py"


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, str(path))
    m = importlib.util.module_from_spec(spec)
    sys.modules[name] = m
    spec.loader.exec_module(m)
    return m


sups = sorted(DELIV.glob("preopen_suppressed_*.json"))
# 2026-11-16 修：原先写死 assert len(sups) == 1 —— 那是把**环境计数**当断言。
# 11-16 的抑制令（15:48 落盘）一出现，本测试就在收集阶段直接红，
# 而代码一行没错：误报的原因是「断言绑在环境上」，不是「被测对象坏了」。
# 现改为取**最早那份**作样本（写本测试时它就在，断言都按它校准），
# 新增抑制令不得改变取样对象；同时逐份校验合法性，坏一份照样报。
assert len(sups) >= 1, ("suppressed file count", len(sups))
for _p in sups:
    _s = json.loads(_p.read_text(encoding="utf-8"))
    assert _s.get("schema") == "preopen_suppressed/v1", ("bad schema", _p.name)
    assert _s.get("action") == "suppress", ("bad action", _p.name)
sup = sups[0]
exec_day = sup.stem.split("_")[-1]
j = json.loads(sup.read_text(encoding="utf-8"))
batch = j["excluded_batches"][0]["batch"]
n_expect = int(j["excluded_batches"][0]["n"])

results = []


def case(name, fn):
    fn()
    results.append(name)
    print("  PASS", name)


mod = load(CLOSE, "close_review_sup")


def t_exists():
    s = mod.load_suppression(exec_day)
    assert s is not None and s.get("action") == "suppress"
    assert s["excluded_batches"][0]["src"] == "PRE"
case("有抑制令 → 返回抑制记录", t_exists)


def t_absent():
    assert mod.load_suppression(exec_day + "_NO_SUCH_DAY") is None
case("无抑制令 → 返回 None（不误伤正常日）", t_absent)


def t_broken():
    tmp = Path(tempfile.mkdtemp())
    try:
        (tmp / ("preopen_suppressed_" + exec_day + ".json")).write_text("{broken", encoding="utf-8")
        old = mod.DELIV
        mod.DELIV = str(tmp)
        try:
            mod.load_suppression(exec_day)
        except SystemExit as e:
            assert e.code == 2, ("rc", e.code)
        else:
            raise AssertionError("坏抑制令被静默当成未抑制")
        finally:
            mod.DELIV = old
    finally:
        shutil.rmtree(str(tmp), ignore_errors=True)
case("抑制令损坏 → 显式阻断，不静默放行", t_broken)


def t_main_skipped():
    argv = sys.argv
    buf = io.StringIO()
    try:
        sys.argv = ["close_review.py", "--date", exec_day]
        with contextlib.redirect_stdout(buf):
            rc = mod.main()
    finally:
        sys.argv = argv
    assert rc == 0, ("rc", rc)
    assert "[SKIP]" in buf.getvalue(), buf.getvalue()
case("main 在抑制日 → rc=0 且打印 SKIP（按规则跳过，不标任务失败）", t_main_skipped)


def t_no_basket():
    argv = sys.argv
    called = []
    old = mod.load_basket
    mod.load_basket = lambda _day: called.append(_day) or {}
    try:
        sys.argv = ["close_review.py", "--date", exec_day]
        with contextlib.redirect_stdout(io.StringIO()):
            mod.main()
    finally:
        sys.argv = argv
        mod.load_basket = old
    assert not called, ("预演篮子被读取", called)
case("抑制日不读预演篮子、不写累计台账", t_no_basket)

# ---- 引擎侧 ----------------------------------------------------------------
eng = load(ENGINE, "paper_engine_sup")


def t_engine_exclude():
    ex = eng.suppressed_batches()
    assert ("PRE", batch) in ex, ("missing rule", sorted(ex))
    recs = eng.load_ledger()
    mine = [r for r in recs if (str(r.get("src")), str(r.get("batch"))) == ("PRE", batch)]
    kept = [r for r in recs if (str(r.get("src")), str(r.get("batch"))) not in ex]
    # 2026-11-16 修：原先断言「被剔除的总条数 == 本批次条数」。
    # 那只在**全库只有一条排除规则**时成立；11-16 抑制令把排除清单扩到三条后，
    # 总剔除数变成 15+15=30，而本批次仍是 15 —— 断言错在把「总量」当「本批次的量」。
    # 改成直接量本批次：条数对得上，且一条不漏地落在 kept 之外。
    assert len(mine) == n_expect, ("该批次条数", len(mine), n_expect)
    assert not [r for r in mine if r in kept], "该批次仍有记录漏进 kept"
    assert len(kept) > 0, "误把整本账清空"
case("引擎排除条数恰等于被抑制批次条数", t_engine_exclude)


def t_engine_marker():
    ex = eng.suppressed_batches()
    # 2026-11-16 修：原先拿「引擎规则数」比「单份抑制令的条目数」。
    # 引擎读的是**全部**裁定文件的并集，单份文件的条目数只是它的一部分，
    # 随着抑制令按天叠加，这比较必然失真。改成比并集本身。
    want = set()
    for p in sups:
        s = json.loads(p.read_text(encoding="utf-8"))
        for b in (s.get("excluded_batches") or []):
            want.add((str(b.get("src")), str(b.get("batch"))))
    assert ex == want, ("rule set", sorted(ex), sorted(want))
case("引擎读到的规则集 == 全部裁定文件的并集", t_engine_marker)

print("ALL PASS", len(results), "/", len(results))
print("CODEPOINTS exec_day", [ord(c) for c in exec_day])
print("CODEPOINTS batch  ", [ord(c) for c in batch])
print("CODEPOINTS n      ", [ord(c) for c in str(n_expect)])
