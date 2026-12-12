# -*- coding: utf-8 -*-
"""project_wiki 生成器契约。

2026-12-12 t25 起：`--check` 分「结构」与「时效」两条判据（判据说明见 project_wiki.py 的
模块 docstring）。本文件首行保持原样 —— 它会在 docs/project_wiki.md 里以"说明列"出现，
改它等于改 wiki 正文（本卡禁止）。
"""
import datetime as dt
import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MOD = ROOT / "tools" / "project_wiki.py"


def _load():
    spec = importlib.util.spec_from_file_location("_project_wiki_test", str(MOD))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_adr_rows_parse_title(tmp_path):
    mod = _load()
    d = tmp_path / "adr"
    d.mkdir()
    (d / "ADR-001-test.md").write_text("# ADR-001 测试标题\n\n正文\n", encoding="utf-8")
    rows = mod._adr_rows(d)
    assert rows == [("ADR-001-test.md", "ADR-001 测试标题")]


def test_render_has_required_sections():
    mod = _load()
    text = mod.render()
    assert "# 零界项目 Wiki" in text
    assert "## 1. 仓库地图" in text
    assert "## 3. ADR 索引" in text
    assert "## 4. 约定与入口" in text
    assert "AGENTS.md" in text


def test_render_has_as_of_line():
    """标题下第二行必须是 `> as_of: <ISO8601 +08:00>`（时效判据的唯一时间来源）。"""
    mod = _load()
    lines = mod.render().split("\n")
    assert lines[0].startswith("# 零界项目 Wiki"), lines[0]
    assert lines[1].startswith("> as_of: "), "标题下第二行应为 as_of，实为 %r" % (lines[1],)
    stamp = lines[1][len("> as_of: "):].strip()
    parsed = dt.datetime.fromisoformat(stamp)
    assert parsed.utcoffset() is not None, "as_of 必须带时区（本机 +08:00）：%r" % (stamp,)


def test_strip_volatile_removes_three_channels():
    """三类 volatile 行必须剔掉，普通行不许误伤。

    这条锁的是 t22 的三档注入结论：S1 走统计行、S2 走目录计数行/模块清单、S3 走说明列。
    只剔统计行解不掉 S2/S3 —— 所以「消失的通道」本身要可枚举。
    """
    mod = _load()
    sample = "\n".join([
        "# 标题",
        "> as_of: 2026-12-12T11:00:00+08:00",          # 通道③
        "| `portal/` | 1234 |",                        # 通道①
        "codebase_intel 统计：模块 **3545** / 符号 **41508**。",   # 通道②
        "| `portal/x.py` | 某模块的说明 |",            # 普通模块行：必须保留
        "## 2. 核心模块（按路径）",
    ])
    kept = mod._strip_volatile(sample).split("\n")
    assert kept == ["# 标题", "| `portal/x.py` | 某模块的说明 |", "## 2. 核心模块（按路径）"], kept


def test_check_reports_three_counts_when_module_added(tmp_path):
    """结构变了 → rc=1 且输出含三类计数（三个数字都在），不许只丢一行 STALE。

    这是 A4b 的单元级锁：把「结构变了要说是哪种变化」变成可回归断言。
    两个方向都测（新增 / 消失），用 `live_text` 注入固定文本 —— 不注入的话
    check_file 内部会再 render 一次，仓是活的，断言会变成在测仓的抖动。
    """
    mod = _load()
    base = mod.render(as_of="2026-12-12T11:00:00+08:00")
    lines = base.split("\n")
    idx = max(i for i, ln in enumerate(lines) if ln.startswith("| `") and ln.endswith(" |"))

    # 方向一：实时多一行 → 新增模块 1
    live_more = lines[:idx + 1] + ["| `tools/_t25_fake.py` | 假模块 |"] + lines[idx + 1:]
    doc = tmp_path / "wiki_doc.md"
    doc.write_text(base, encoding="utf-8")
    rc, msgs = mod.check_file(doc, max_age_hours=10 ** 6, live_text="\n".join(live_more))
    text = "\n".join(msgs)
    assert rc == 1, msgs
    assert "新增模块 1" in text, text
    assert "消失模块 0" in text, text
    assert "说明变化 0" in text, text

    # 方向二：文件里多一行（实时没有）→ 消失模块 1
    doc_more = tmp_path / "wiki_doc_extra.md"
    doc_more.write_text("\n".join(lines[:idx + 1]
                                  + ["| `tools/_t25_gone.py` | 已消失模块 |"]
                                  + lines[idx + 1:]), encoding="utf-8")
    rc2, msgs2 = mod.check_file(doc_more, max_age_hours=10 ** 6, live_text=base)
    text2 = "\n".join(msgs2)
    assert rc2 == 1, msgs2
    assert "新增模块 0" in text2, text2
    assert "消失模块 1" in text2, text2
    assert "说明变化 0" in text2, text2

    # 方向三：同一模块的说明列变了 → 说明变化 1
    modules = mod._module_rows(base)
    key = sorted(modules)[0]
    row = "| `%s` | %s |" % (key, modules[key])
    changed_text = base.replace(row, "| `%s` | 改过的说明 |" % key, 1)
    assert changed_text != base, "构造说明变化失败：%r" % row
    doc_doc = tmp_path / "wiki_doc_changed.md"
    doc_doc.write_text(changed_text, encoding="utf-8")
    rc3, msgs3 = mod.check_file(doc_doc, max_age_hours=10 ** 6, live_text=base)
    text3 = "\n".join(msgs3)
    assert rc3 == 1, msgs3
    assert "说明变化 1" in text3, text3


def test_check_loose_ignores_stats_strict_does_not(tmp_path):
    """统计行数字变了：宽松 rc=0（S1 通道解开），严格 rc=1（逐字比仍抓得到）。"""
    mod = _load()
    live = mod.render(as_of="2026-12-12T11:00:00+08:00")
    bumped = live.replace("符号 **", "符号 **9", 1)      # 让统计行的符号数变一个量级
    assert bumped != live
    doc = tmp_path / "wiki_stat.md"
    doc.write_text(bumped, encoding="utf-8")

    rc_loose, _ = mod.check_file(doc, max_age_hours=10 ** 6)
    rc_strict, msgs_strict = mod.check_file(doc, max_age_hours=10 ** 6, strict=True)
    assert rc_loose == 0, "统计行属 volatile，宽松口径不该红"
    assert rc_strict == 1, "strict 是逐字比，统计行变了必须红"
    assert "strict" in "\n".join(msgs_strict)


def test_generated_wiki_is_current(tmp_path):
    """盘上 wiki 与仓现状一致（结构口径），且时效判据**真的会红**。

    四条断言（对应 t25 的 A4a/A5 与 A6 负控在单测层的等价物）：
      ① 文件存在；
      ② 宽松 --check rc=0（结构一致；max_age 放到无穷，避免"昨天生成的仓"必然红）；
      ③ 三类计数全 0（新增/消失/说明变化）；
      ④ 负控：把 as_of 改成 25h 前的副本必须 rc=1 —— 证明时效判据不是永远绿。
    """
    mod = _load()
    out = Path(mod.DEFAULT_OUT)

    # ①
    assert out.is_file(), "docs/project_wiki.md 未生成"
    text = out.read_text(encoding="utf-8").replace("\r\n", "\n")

    # ②
    rc, msgs = mod.check_file(out, max_age_hours=10 ** 6)
    assert rc == 0, "结构应与仓一致，实际 %r" % (msgs,)

    # ③
    added, gone, changed = mod._diff_counts(text, mod.render())
    assert (added, gone, changed) == (0, 0, 0), (
        "结构与盘上不一致：新增 %d / 消失 %d / 说明变化 %d" % (added, gone, changed))

    # ④ 负控（在 tmp 副本上做，绝不碰真文件）
    old = (dt.datetime.now().astimezone()
           - dt.timedelta(hours=25)).replace(microsecond=0).isoformat()
    body = [ln for ln in text.split("\n") if not ln.startswith("> as_of: ")]
    body.insert(1, "> as_of: " + old)
    stale = tmp_path / "wiki_stale.md"
    stale.write_text("\n".join(body), encoding="utf-8")
    rc_old, msgs_old = mod.check_file(stale, max_age_hours=24)
    assert rc_old == 1, "as_of=25h 前必须翻红（否则时效判据=永远绿）：%r" % (msgs_old,)
    assert any("结构一致但已" in m for m in msgs_old), msgs_old
