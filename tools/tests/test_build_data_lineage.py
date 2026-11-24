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


# ── 五条判据的纯函数实现 ────────────────────────────────────────────
# 接受源码字符串而不是路径，这样「注入验证」可以在内存里跑，不必改生产文件。
def _v_imports(src: str) -> list[str]:
    """① import 级：三项能力是否**真的被 import**。

    注意不能用「函数名是否出现在源码里」判 —— 调用处也会出现名字，
    删掉 import 后调用处仍在，判据会误判为通过（⑩ 的 ① 专属用例当场抓到这一点）。
    所以走 AST 的 ImportFrom / Import。
    """
    import ast
    tree = ast.parse(src)
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            for a in node.names:
                imported.add(a.name)
        elif isinstance(node, ast.Import):
            for a in node.names:
                imported.add(a.name.split(".")[-1])
    return ["未 import 共享能力 %s(%s)" % (cap, fn)
            for cap, fn in SHARED_CAPS.items() if fn not in imported]


def _v_duplicate(src: str) -> list[str]:
    """② AST 同名级：是否自己定义了共享函数的同名实现。"""
    import ast
    defined = {n.name for n in ast.walk(ast.parse(src)) if isinstance(n, ast.FunctionDef)}
    return ["自己定义了 %s" % d for d in sorted(set(SHARED_CAPS.values()) & defined)]


def _v_pathrules(src: str) -> list[str]:
    """③ 文本指纹级：是否出现旧路径写法的特征串。"""
    banned = ['startswith("knowledge/")', "KB_ROOT /", "REPO / rel", "REPO / r)"]
    return ["自有路径规则指纹 %r" % b for b in banned if b in src]


def _v_renamed(src: str) -> list[str]:
    """④ AST 语义特征级：换个名字重写也必须被抓到。"""
    import ast
    out = []
    for node in ast.walk(ast.parse(src)):
        if not isinstance(node, ast.FunctionDef):
            continue
        if node.name in INTENTIONALLY_LOCAL:
            continue
        body = ast.get_source_segment(src, node) or ""
        for cap, (_shared_fn, sig) in CAP_SIGNATURES.items():
            hits = [s for s in sig if s in body]
            if len(hits) >= 2:
                out.append("函数 %s 疑似重写了「%s」（命中特征 %s）" % (node.name, cap, hits))
    return out


def _v_undeclared(src: str) -> list[str]:
    """⑤ 归属级：每个 def 都必须在白名单里并写明理由。"""
    import ast
    defined = [n.name for n in ast.walk(ast.parse(src)) if isinstance(n, ast.FunctionDef)]
    out = ["未声明归属的函数 %s" % d for d in defined if d not in INTENTIONALLY_LOCAL]
    for name, why in INTENTIONALLY_LOCAL.items():
        if not why or len(why) < 10:
            out.append("白名单 %s 的理由太短（%d 字符），等于没写" % (name, len(why or "")))
    return out


OLD_CHECKS = [("① import", _v_imports), ("② AST 同名", _v_duplicate), ("③ 文本指纹", _v_pathrules)]
NEW_CHECKS = [("④ AST 语义特征", _v_renamed), ("⑤ 归属白名单", _v_undeclared)]


# ── 对真实校验脚本的检查 ────────────────────────────────────────────
def test_verifier_imports_every_shared_capability():
    """① import 级：三项原子能力都必须从生成器 import。"""
    assert not _v_imports(VERIFIER.read_text(encoding="utf-8"))


def test_verifier_defines_no_duplicate_helper():
    """② AST 同名级：校验脚本不得自己定义同名实现。"""
    assert not _v_duplicate(VERIFIER.read_text(encoding="utf-8"))


def test_verifier_has_no_own_path_rules():
    """③ 文本指纹级：不得出现旧路径写法的特征串。"""
    assert not _v_pathrules(VERIFIER.read_text(encoding="utf-8"))


def test_verifier_does_not_reimplement_by_other_name():
    """④ AST 语义特征级：换名重写也要抓到。"""
    assert not _v_renamed(VERIFIER.read_text(encoding="utf-8"))


def test_verifier_functions_all_declared():
    """⑤ 归属级：每个 def 必须有归属、白名单理由必须写实。"""
    assert not _v_undeclared(VERIFIER.read_text(encoding="utf-8"))


# ── 注入验证（固化）：分两组跑，证明五条互补而非重复 ──────────────────
# 上一轮这一步是临时脚本（%TEMP%），跑完就没了。现在固化成用例：
# 每次跑测试都重新证明「旧三条对换名重写放行、新两条能抓到」。
RENAMED_REWRITE = '''

# --- INJECT: 换名字重写体积计算（不叫 _dir_size）---
def _calc_dir_bytes(path):
    total = 0
    for dirpath, dirnames, filenames in os.walk(path):
        for f in filenames:
            total += os.stat(os.path.join(dirpath, f)).st_size
    return total
'''

DECLARED_REWRITE = '''

# --- INJECT: 同名重复实现（旧判据②能抓）---
def _dir_size(p):
    return 0, 0
'''


def test_injection_split_proves_checks_are_complementary():
    """注入「换名重写」：旧三条应全绿（盲区真实存在），新两条应全红（补上了）。

    这条是把「必须有红有绿」写成断言：若哪天五条全都变红，说明它们退化成了
    同一个断言写五遍；若新两条也变绿，说明语义特征判据失效了。
    """
    injected = VERIFIER.read_text(encoding="utf-8") + RENAMED_REWRITE

    old_hits = {name: fn(injected) for name, fn in OLD_CHECKS}
    new_hits = {name: fn(injected) for name, fn in NEW_CHECKS}

    assert all(v == [] for v in old_hits.values()), (
        "旧判据本应对「换名重写」放行（这是已知盲区），实际却报了：%s" % old_hits)
    assert all(v for v in new_hits.values()), (
        "新判据本应抓到「换名重写」，实际却放行：%s" % new_hits)


def test_injection_named_duplicate_is_caught_by_ast_same_name():
    """注入「同名空壳实现」：只有 ② 能抓到 —— 证明 ② 独立有效，不被 ④ 覆盖。

    注意注入体是 `def _dir_size(p): return 0, 0` —— 函数体内**没有任何语义特征串**，
    所以 ④ 抓不到它。这正好证明两条判据各管一类：
      ② 只看名字（同名即报，不看函数体写成什么）
      ④ 只看函数体特征（换名也能抓，但空壳不报）
    """
    injected = VERIFIER.read_text(encoding="utf-8") + DECLARED_REWRITE
    assert _v_duplicate(injected), "② AST 同名应抓到 _dir_size 重复定义"
    assert not _v_renamed(injected), (
        "④ 不该命中空壳同名函数（体内无特征串）—— 若命中说明 ④ 在按名字判，"
        "那就退化成 ② 的复制品了")


def test_injection_clean_source_passes_all_five():
    """反向对照：不注入时五条都必须全绿，否则判据本身是坏的。"""
    src = VERIFIER.read_text(encoding="utf-8")
    for name, fn in OLD_CHECKS + NEW_CHECKS:
        assert fn(src) == [], "未注入时 %s 却报错" % name


# ── ⑩ 专属用例：每条判据都要有「只有它能抓」的注入 ────────────────────
# 证明的是**分工**而不是**存在**：不只"注入后确实变红了"，
# 而是"这条红的只有它该红"。
LEGACY_PATH_LINE = '\n\n# --- INJECT: 旧路径写法（不带新 def）---\n_legacy_root = KB_ROOT / "x"\n'
HARMLESS_HELPER = '\n\n# --- INJECT: 无害新函数（体内无特征串）---\ndef _helper():\n    return 1\n'


def _src_without_import(base: str) -> str:
    """派生一个「删掉 resolve_storage_path 引用」的源，用于 ① 的专属用例。"""
    old = "_dir_size, _is_reparse, resolve_storage_path,"
    new = "_dir_size, _is_reparse,"
    assert old in base, "① 专属用例的锚点失效（import 行写法变了）"
    return base.replace(old, new, 1)


def test_each_check_has_dedicated_case():
    """⑩ 对角线矩阵：每个注入用例只让「它该抓的那条」变红。

    唯一允许的例外是 ⑤（归属白名单）—— 任何新增 def 都会触发它，
    所以它是 ②④ 用例的**超集**，不是重复。断言里显式放行这一项。
    """
    base = VERIFIER.read_text(encoding="utf-8")
    dedicated = [
        ("① 缺引用", _src_without_import(base), "① import"),
        ("② 同名空壳", base + DECLARED_REWRITE, "② AST 同名"),
        ("③ 旧路径写法", base + LEGACY_PATH_LINE, "③ 文本指纹"),
        ("④ 换名有特征", base + RENAMED_REWRITE, "④ AST 语义特征"),
        ("⑤ 未声明函数", base + HARMLESS_HELPER, "⑤ 归属白名单"),
    ]
    checks = OLD_CHECKS + NEW_CHECKS
    ALLOWED_EXTRA = {"⑤ 归属白名单"}   # 任何新 def 都会触发它

    matrix = []
    for label, src, main in dedicated:
        reds = {name for name, fn in checks if fn(src)}
        matrix.append((label, main, reds))

        assert main in reds, "%s 没让它该抓的「%s」变红（判据失效）" % (label, main)
        extra = reds - {main} - ALLOWED_EXTRA
        assert not extra, ("%s 额外让 %s 变红 —— 说明判据分工不清，"
                           "「%s」被别的判据代劳了" % (label, sorted(extra), main))

    # 打印矩阵（pytest -s 时可见，也方便排查）
    print("\n  矩阵（红 = 该判据报错）")
    header = "  " + "%-16s" % "注入用例" + "".join("%-14s" % n for n, _ in checks)
    print(header)
    for label, main, reds in matrix:
        row = "  %-16s" % label
        for name, _fn in checks:
            row += "%-14s" % ("红 ←" if name == main else ("红" if name in reds else "绿"))
        print(row)


def test_no_injection_turns_everything_red():
    """⑩ 第③条：任何单个注入都不能让五条全红 —— 全红说明它们是同一个断言写了几遍。"""
    base = VERIFIER.read_text(encoding="utf-8")
    injections = [
        ("① 缺引用", _src_without_import(base)),
        ("② 同名空壳", base + DECLARED_REWRITE),
        ("③ 旧路径写法", base + LEGACY_PATH_LINE),
        ("④ 换名有特征", base + RENAMED_REWRITE),
        ("⑤ 未声明函数", base + HARMLESS_HELPER),
    ]
    checks = OLD_CHECKS + NEW_CHECKS
    for label, src in injections:
        reds = [name for name, fn in checks if fn(src)]
        assert len(reds) < len(checks), (
            "注入「%s」让五条全红 %s —— 判据退化成同一个断言" % (label, reds))
