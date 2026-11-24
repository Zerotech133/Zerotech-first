# -*- coding: utf-8 -*-
"""build_data_lineage / verify_data_lineage_coverage 的契约测试。

守的是「生成器与校验脚本共用同一套原子能力」这条 —— 一旦有人把
_dir_size / _is_reparse / resolve_storage_path 在两边各写一份，
这里会先红。

依赖真实目录结构的用例（junction）在前提失效时 SKIP，不判 FAIL。
"""
import os
import stat
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from tools.build_data_lineage import (  # noqa: E402
    STORAGE_GROUPS, _dir_size, _is_reparse, all_storage_entries, resolve_storage_path,
)


# ── 路径解析：三种前缀 ─────────────────────────────────────────────
def test_resolve_knowledge_prefix_goes_to_kb_root():
    """knowledge/xxx 指向 C:\\项目\\知识库\\xxx，不是仓内。"""
    p = resolve_storage_path("knowledge/00_数据仓")
    assert p.name == "00_数据仓"
    assert p.parent.name == "知识库"


def test_resolve_dotdot_goes_outside_repo():
    """../zerobound-kg/data 指向仓外的 C:\\项目\\zerobound-kg\\data。"""
    p = resolve_storage_path("../zerobound-kg/data")
    assert p.name == "data"
    assert p.parent.name == "zerobound-kg"
    assert "zerobound-kg" in str(p)


def test_resolve_plain_is_inside_repo():
    p = resolve_storage_path("quant_backtest/data")
    assert str(p).replace("\\", "/").endswith("quant_backtest/data")


# ── reparse 判定 ───────────────────────────────────────────────────
def test_is_reparse_true_for_repo_junction():
    """仓内 zerobound-kg 是 Junction（实测 LinkType=Junction）。"""
    j = REPO / "zerobound-kg"
    if not j.exists():
        pytest.skip("仓内 zerobound-kg 不存在，用例前提失效")
    if not (getattr(os.stat(j, follow_symlinks=False), "st_file_attributes", 0)
            & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        pytest.skip("仓内 zerobound-kg 已不是 Junction（改成真实目录了）")
    assert _is_reparse(j) is True


def test_is_reparse_false_for_normal_dir(tmp_path):
    d = tmp_path / "plain"
    d.mkdir()
    assert _is_reparse(d) is False


def test_is_reparse_false_for_missing_path(tmp_path):
    """不存在的路径不能抛异常（os.stat 会 OSError），必须返回 False。"""
    assert _is_reparse(tmp_path / "nope") is False


# ── 体积计算 ───────────────────────────────────────────────────────
def test_dir_size_counts_files_and_bytes(tmp_path):
    d = tmp_path / "t"
    d.mkdir()
    (d / "a.bin").write_bytes(b"x" * 1000)
    (d / "b.bin").write_bytes(b"y" * 500)
    sub = d / "sub"
    sub.mkdir()
    (sub / "c.bin").write_bytes(b"z" * 250)
    n, b = _dir_size(d)
    assert n == 3
    assert b == 1750


def test_dir_size_skips_junction_child(tmp_path):
    """父目录里的 junction 子目录不能被跟随进去。

    造一个最小的可验证场景：parent/small.bin + parent/link(junction→target)，
    target 里放 5 KB。断言父目录只数到 1 个文件 100 B —— 若跟随了 junction，
    会变成 2 个文件 5100 B。
    （`mklink /J` 建目录 junction 不需要管理员权限；失败则 SKIP。）
    """
    import subprocess as sp

    target = tmp_path / "target"
    target.mkdir()
    (target / "big.bin").write_bytes(b"x" * 5000)
    parent = tmp_path / "parent"
    parent.mkdir()
    (parent / "small.bin").write_bytes(b"y" * 100)
    link = parent / "link"

    r = sp.run(["cmd", "/c", "mklink", "/J", str(link), str(target)],
               capture_output=True, text=True, encoding="gbk", errors="replace",
               stdin=sp.DEVNULL)
    if r.returncode != 0 or not link.exists():
        pytest.skip("无法创建 junction（%s）" % (r.stderr or r.stdout or "").strip()[:80])
    if not _is_reparse(link):
        pytest.skip("建出来的不是 reparse point，环境不支持该用例")

    n, b = _dir_size(parent)
    assert n == 1, "父目录只应数到 small.bin；数到 %d 个说明 junction 被跟随了" % n
    assert b == 100


# ── 组定义完整性 ───────────────────────────────────────────────────
def test_storage_groups_have_seven_groups():
    assert len(STORAGE_GROUPS) == 7, "七组：数据根/语料/备份/模型/产物/工具/基础设施"


def test_all_storage_entries_have_no_duplicate_paths():
    paths = [rel for _label, rel, _desc in all_storage_entries()]
    dup = {p for p in paths if paths.count(p) > 1}
    assert not dup, "组定义里有重复路径：%s" % dup


def test_all_storage_entries_all_resolvable():
    """每个组路径都能解析成绝对路径，且不抛异常（存在性另测）。"""
    for _label, rel, _desc in all_storage_entries():
        p = resolve_storage_path(rel)
        assert p.is_absolute(), rel


def test_every_group_has_items():
    for label, items in STORAGE_GROUPS:
        assert items, "组「%s」是空的" % label


# ── ⑧ 收口判据：校验脚本不得自带第二套实现 ───────────────────────────
# 背景：上一版校验脚本 import 了 _dir_size / _is_reparse 就以为收口了，
# 路径解析却仍各写一份（startswith("knowledge/") + REPO / rel）。
# 两边各自都跑得通、结果互相不认 —— 这类漂移只能靠机检挡住。
VERIFIER = REPO / "tools" / "verify_data_lineage_coverage.py"

# 共享能力清单：能力 → 生成器里的唯一实现
SHARED_CAPS = {
    "体积计算": "_dir_size",
    "reparse 判定": "_is_reparse",
    "路径解析": "resolve_storage_path",
}

# ⑨ 补：语义特征。文本 grep 只挡「写成什么样」，挡不住「换个名字重写一遍」。
# 每个能力给一组特征串；某函数体内命中 >=2 个即判为「疑似重写」，无论它叫什么名字。
CAP_SIGNATURES = {
    "体积计算": ("_dir_size", ("os.walk", "st_size", "rglob")),
    "reparse 判定": ("_is_reparse", ("st_file_attributes", "FILE_ATTRIBUTE_REPARSE_POINT",
                                     "follow_symlinks")),
    "路径解析": ("resolve_storage_path", ('startswith("knowledge/"', "KB_ROOT",
                                          "REPO / rel", "REPO / r")),
}

# 「有意不共享」白名单：每个函数都必须在这里写明理由，否则判红。
INTENTIONALLY_LOCAL = {
    "scan": "全仓扫描与聚合 —— 校验必须独立发现仓里有什么；复用生成器的 STORAGE_GROUPS "
            "清单就等于自己批自己，永远 PASS 但没意义",
    "page_listed": "从页面 HTML 抽已列路径，属于校验侧职责",
    "main": "命令行入口（argparse + 调 scan 与页面比对 + 判 rc），不属于共享能力范围",
}


def test_verifier_imports_every_shared_capability():
    """逐个能力核：三项原子能力都必须从生成器 import。"""
    src = VERIFIER.read_text(encoding="utf-8")
    for cap, fn in SHARED_CAPS.items():
        assert fn in src, "校验脚本没有引用共享能力「%s」(%s)" % (cap, fn)


def test_verifier_defines_no_duplicate_helper():
    """AST 级：校验脚本不得自己定义这四项中的任何一个。"""
    import ast
    tree = ast.parse(VERIFIER.read_text(encoding="utf-8"))
    defined = {n.name for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)}
    dup = set(SHARED_CAPS.values()) & defined
    assert not dup, "校验脚本自己定义了 %s，应 import 生成器的同名实现" % sorted(dup)


def test_verifier_has_no_own_path_rules():
    """文本级：不得出现自有路径规则的指纹。

    这些指纹是上一版实际用过的写法；路径规则一变，它们会和生成器分叉。
    """
    src = VERIFIER.read_text(encoding="utf-8")
    banned = [
        'startswith("knowledge/")',
        "KB_ROOT /",
        "REPO / rel",
        "REPO / r)",
    ]
    hits = [b for b in banned if b in src]
    assert not hits, ("校验脚本出现自有路径规则 %r —— 应改用 resolve_storage_path()。"
                      "「共用同一套函数」要按能力逐个核，不能只看 import 了几个名字。" % hits)


def test_verifier_does_not_reimplement_by_other_name():
    """⑨ AST 语义特征级：**换个名字重写也必须被抓到**。

    文本 grep 查的是固定写法，改个变量名/函数名就绕过了。
    这里按「能力 → 语义特征串」判：某函数体内命中某项能力的 ≥2 个特征，
    无论它叫 `_measure_dir` 还是 `_calc_bytes`，都判为疑似重写。
    """
    import ast
    src = VERIFIER.read_text(encoding="utf-8")
    tree = ast.parse(src)
    bad = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.FunctionDef):
            continue
        if node.name in INTENTIONALLY_LOCAL:
            continue          # 已声明「有意不共享」，跳过特征匹配
        body = ast.get_source_segment(src, node) or ""
        for cap, (_shared_fn, sig) in CAP_SIGNATURES.items():
            hits = [s for s in sig if s in body]
            if len(hits) >= 2:
                bad.append("函数 %s 疑似重写了「%s」（命中特征 %s）"
                           % (node.name, cap, hits))
    assert not bad, ("检测到换名重写：\n  " + "\n  ".join(bad)
                     + "\n应 import 生成器的实现，或加进 INTENTIONALLY_LOCAL 并写明理由。")


def test_verifier_functions_all_declared():
    """⑨ 归属级：校验脚本里每个 def 都必须有明确归属。

    允许的只有两类：
      1) 白名单里的「有意不共享」函数（必须写明理由）；
      2) 不存在第二类 —— 共享能力的实现应当 import，不应当定义。
    这条挡住的是「默默长出一个辅助函数」。
    """
    import ast
    src = VERIFIER.read_text(encoding="utf-8")
    tree = ast.parse(src)
    defined = [n.name for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)]
    undeclared = [d for d in defined if d not in INTENTIONALLY_LOCAL]
    assert not undeclared, (
        "校验脚本出现未声明归属的函数 %s。\n"
        "要么 import 生成器的共享实现，要么加进 INTENTIONALLY_LOCAL 并写清「为什么必须独立」。"
        % undeclared)
    # 白名单里不能有空壳理由
    for name, why in INTENTIONALLY_LOCAL.items():
        assert why and len(why) >= 10, "白名单 %s 的理由太短，等于没写" % name
