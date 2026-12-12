#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""project_wiki：生成仓库 Wiki（仓库地图 / 核心模块 / ADR 索引 / 约定入口）。

用法：
  python -X utf8 tools/project_wiki.py             # 生成 docs/project_wiki.md
  python -X utf8 tools/project_wiki.py --check     # 只校验结构+时效；0=可接受，1=结构漂移/超期
  python -X utf8 tools/project_wiki.py --check-strict   # 逐字相符（钉快照/发布前用）

## --check 为什么不再是「逐字相等」（2026-12-12 t25）

改前 `--check` 是「永远红型」门禁：它把 `work/codebase_intel` 的**实时统计**写进正文
再自比，而别的席位一直在改 .py —— 于是几乎每天都红，红得没有信息量。

t22 的三档注入实验把翻红通道拆开了（注入后全部还原、sha256 相等）：

    S1 给已有文件加函数   → 统计行（符号 +1）  ┐
    S2 新增一个 .py 模块  → 模块清单多一行    ├→ 只要「逐字比」就都会红
    S3 改已存在模块首行   → 说明列变化        ┘

只剔统计行只能解 S1（曹操初版方案的自我纠正），S2/S3 仍在。

所以现在分两条判据、各自说清在比什么：
  · **结构**：剔除 volatile 行（目录计数行 / 统计行 / as_of 行）后逐行比。
    不同 → rc=1 且**打出三类计数**（新增模块 / 消失模块 / 说明变化），
    让人一眼看出"是多了模块、少了模块、还是说明改了"，而不是只丢一行 STALE。
  · **时效**：结构相同才看 `as_of` 行；超过 `--max-age`（默认 24h）→ rc=1。
    这条是负控：证明门禁不是永远绿 —— 结构没变但 wiki 十天没重生成，也要红。

`--check-strict` 保留旧的逐字语义（连统计行的数字都要一致），给「钉快照 / 发布前」
这类需要完全可复现的场合用。日常门禁请用 `--check`。
"""
from __future__ import annotations

import argparse
import datetime as dt
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
DEFAULT_OUT = REPO / "docs" / "project_wiki.md"
ADR_DIR = REPO / "docs" / "adr"

# ── volatile 行：这些行按定义"每次生成都可能变"，结构比对时必须两侧同剔 ──
# ① 目录计数行   | `portal/` | 1234 |
# ② 统计行       codebase_intel 统计：模块 **3545** / 符号 **41508**。
# ③ as_of 行     > as_of: 2026-12-12T11:09:41+08:00
VOLATILE_PATTERNS = (
    re.compile(r"^\| `[^`]+/` \| \d+ \|$"),
    re.compile(r"^codebase_intel 统计：模块 \*\*\d+\*\* / 符号 \*\*\d+\*\*。$"),
    re.compile(r"^> as_of: .*$"),
)

AS_OF_PREFIX = "> as_of: "
MODULE_ROW = re.compile(r"^\| `([^`]+)` \| (.*) \|$")


def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8-sig")
    except OSError:
        return ""


def _strip_volatile(text: str) -> str:
    """剔掉 volatile 行后返回可逐行比对的结构文本。**比对两侧必须同用这个函数。**"""
    keep = []
    for line in text.replace("\r\n", "\n").split("\n"):
        if any(p.match(line) for p in VOLATILE_PATTERNS):
            continue
        keep.append(line)
    return "\n".join(keep)


def _module_rows(text: str) -> dict[str, str]:
    r"""只取「## 2. 核心模块」表里的 路径 → 说明，用于算三类计数。

    注意不能全文件匹配 ``| `x` | y |``：目录计数行的形状也是 ``| `dir/` | n |``，
    会把"目录数变了"误报成"模块说明变了"。
    """
    rows: dict[str, str] = {}
    in_section = False
    for line in text.replace("\r\n", "\n").split("\n"):
        if line.startswith("## "):
            in_section = line.startswith("## 2. ")
            continue
        if not in_section:
            continue
        m = MODULE_ROW.match(line)
        if m:
            rows[m.group(1)] = m.group(2).strip()
    return rows


def _diff_counts(doc_text: str, live_text: str) -> tuple[int, int, int]:
    """(新增模块, 消失模块, 说明变化)。doc=盘上文件，live=实时 render。"""
    old, new = _module_rows(doc_text), _module_rows(live_text)
    added = len(set(new) - set(old))
    gone = len(set(old) - set(new))
    changed = sum(1 for k in set(old) & set(new) if old[k] != new[k])
    return added, gone, changed


def _file_as_of(text: str) -> str:
    for line in text.replace("\r\n", "\n").split("\n"):
        if line.startswith(AS_OF_PREFIX):
            return line[len(AS_OF_PREFIX):].strip()
    return ""


def _now_iso() -> str:
    """`2026-12-12T11:09:41+08:00` 形状（本机时区就是 +08:00）。"""
    return dt.datetime.now().astimezone().replace(microsecond=0).isoformat()


def _as_of_age_hours(text: str, now: dt.datetime | None = None) -> float | None:
    """as_of 距现在多少小时；缺行/解析不了 → None（**不猜**）。"""
    raw = _file_as_of(text)
    if not raw:
        return None
    try:
        ts = dt.datetime.fromisoformat(raw)
    except ValueError:
        return None
    if ts.tzinfo is None:
        ts = ts.astimezone()
    now = now or dt.datetime.now().astimezone()
    return (now - ts).total_seconds() / 3600.0


def _adr_rows(adr_dir: Path = ADR_DIR) -> list[tuple[str, str]]:
    rows = []
    if not adr_dir.is_dir():
        return rows
    for p in sorted(adr_dir.glob("ADR-*.md")):
        title = ""
        for line in _read_text(p).splitlines():
            line = line.strip()
            if line.startswith("#"):
                title = line.lstrip("#").strip()
                break
        rows.append((p.name, title or p.stem))
    return rows


def _convention_rows() -> list[str]:
    rows = []
    agents = REPO / "AGENTS.md"
    for line in _read_text(agents).splitlines():
        line = line.strip()
        if line.startswith("## "):
            rows.append(line[3:].strip())
    return rows


def _load_map():
    sys.path.insert(0, str(HERE))
    try:
        import codebase_intel as ci

        return ci.build_map(REPO, use_cache=False)
    except Exception:
        return {"file_count": 0, "symbol_count": 0, "modules": []}


def render(as_of: str | None = None) -> str:
    """生成全文。`as_of` 缺省取当前时刻；校验时可回填文件里的原值做逐字比。"""
    data = _load_map()
    modules = data.get("modules") or []
    top = {}
    for m in modules:
        rel = str((m or {}).get("path") or "")
        if not rel:
            continue
        head = rel.split("/", 1)[0]
        top[head] = top.get(head, 0) + 1

    lines = [
        "# 零界项目 Wiki（自动生成）",
        AS_OF_PREFIX + (as_of or _now_iso()),
        "",
        "> 由 `tools/project_wiki.py` 生成；`--check` 校验是否与仓库现状一致。",
        "> 仓库地图/ADR 索引/约定入口的单一自动快照；人工正文请写 docs/ 对应专题。",
        "",
        "## 1. 仓库地图",
        "",
        "| 顶层目录 | Python 模块数（codebase_intel scope） |",
        "|---|---:|",
    ]
    for name in sorted(top):
        lines.append("| `%s/` | %d |" % (name, top[name]))
    lines += [
        "",
        "codebase_intel 统计：模块 **%d** / 符号 **%d**。" % (
            int(data.get("file_count") or 0), int(data.get("symbol_count") or 0)
        ),
        "",
        "## 2. 核心模块（按路径）",
        "",
        "| 模块 | 说明 |",
        "|---|---|",
    ]
    for m in sorted(modules, key=lambda x: str((x or {}).get("path") or "")):
        rel = str((m or {}).get("path") or "")
        if not rel:
            continue
        doc = str((m or {}).get("doc") or "").replace("|", "\\|")
        lines.append("| `%s` | %s |" % (rel, doc or "—"))
    lines += [
        "",
        "## 3. ADR 索引",
        "",
        "| ADR | 标题 |",
        "|---|---|",
    ]
    for name, title in _adr_rows():
        lines.append("| [%s](adr/%s) | %s |" % (name, name, title.replace("|", "\\|")))
    lines += [
        "",
        "## 4. 约定与入口",
        "",
        "- 开发宪法：[AGENTS.md](../AGENTS.md)",
        "- 文档总索引：[docs/README.md](README.md)",
        "- 交付物：[deliverables/](../deliverables/)",
        "- 代码库智能：`python -X utf8 tools/codebase_intel.py map|search|refs|impact`",
        "",
        "### AGENTS.md 章节",
        "",
    ]
    for row in _convention_rows():
        lines.append("- %s" % row)
    lines.append("")
    return "\n".join(lines)


def check_file(out: Path, *, max_age_hours: float = 24.0,
               strict: bool = False, live_text: str | None = None) -> tuple[int, list[str]]:
    """校验一份 wiki。返回 (rc, 消息行)。**纯读，不写任何文件。**

    宽松（默认）：结构（剔 volatile 后）必须逐行相同；再看 as_of 时效。
    严格（--check-strict）：连 volatile 行都要一致（as_of 用文件里的原值回填后比）。

    `live_text`：注入"实时全文"（默认现场 render）。给测试用 —— 否则一次校验里
    会 render 两次，而仓是活的，两次之间可能已经变了，断言就变成在测仓的抖动。
    """
    msgs: list[str] = []
    if not out.is_file():
        return 1, ["[project_wiki] MISSING %s" % out]

    current = _read_text(out)
    file_as_of = _file_as_of(current)
    live = live_text if live_text is not None else render(as_of=file_as_of or None)

    if strict:
        if current.replace("\r\n", "\n") != live:
            msgs.append("[project_wiki] STALE（strict 逐字比）%s" % out)
            return 1, msgs
        msgs.append("[project_wiki] OK（strict 逐字比）%s" % out)
        return 0, msgs

    # ── ① 结构比：两侧同剔 volatile ──
    if _strip_volatile(current) != _strip_volatile(live):
        added, gone, changed = _diff_counts(current, live)
        msgs.append(
            "[project_wiki] STALE 结构变化：新增模块 %d / 消失模块 %d / 说明变化 %d（重跑生成器）"
            % (added, gone, changed))
        return 1, msgs

    # ── ② 时效比：结构没变才看 as_of ──
    # 缺 as_of 行的老文件：**不判时效**（判不了就不猜），但必须把这件事说出口，
    # 否则"没有时间戳"会静默变成"永远新鲜"—— 和直接洗白没区别。
    age = _as_of_age_hours(current)
    if age is None:
        msgs.append("[project_wiki] OK 结构一致；WARN 缺/读不懂 as_of 行 → 本次不判时效"
                    "（重跑生成器可补上）")
        return 0, msgs
    if age > float(max_age_hours):
        msgs.append("[project_wiki] STALE 结构一致但已 %.1fh 未重生成（上限 %.0fh）"
                    % (age, max_age_hours))
        return 1, msgs
    msgs.append("[project_wiki] OK 结构一致，as_of=%s（%.1fh 前）" % (file_as_of, age))
    return 0, msgs


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="生成/校验项目 Wiki")
    ap.add_argument("--out", default=str(DEFAULT_OUT), help="输出路径（默认 docs/project_wiki.md）")
    ap.add_argument("--check", action="store_true", help="只校验结构+时效，不写文件")
    ap.add_argument("--check-strict", action="store_true",
                    help="逐字校验（含统计行/as_of；钉快照、发布前用）")
    ap.add_argument("--max-age", type=float, default=24.0,
                    help="as_of 允许的最大年龄（小时，默认 24；只对 --check 生效）")
    args = ap.parse_args(argv)

    out = Path(args.out)
    if not out.is_absolute():
        out = REPO / out

    if args.check or args.check_strict:
        rc, msgs = check_file(out, max_age_hours=args.max_age, strict=args.check_strict)
        for m in msgs:
            print(m)
        return rc

    text = render()
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8", newline="\n")
    print("[project_wiki] wrote %s (%d chars)" % (out, len(text)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
