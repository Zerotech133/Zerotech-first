# -*- coding: utf-8 -*-
"""同形字符审计：找出混进代码/文档的西里尔、希腊、全角字符（2026-11-16 WO-CHAR-AUDIT）。

## 为什么

`gap_up` 里的拉丁 a/n 若被替换成同形的西里尔码位（U+0430 / U+043F），肉眼看不出、grep 搜不到、
测试也抓不住——因为测试是照着同一个错误输入写的。这类污染只在「拿它去查另一个东西」时暴露。

代码里有测试挡着，**汇报和文档里没有**，所以这个检查要能独立跑。

## 规则

| 级别 | 触发 | 说明 |
|---|---|---|
| ERROR | **代码标识符**里含西里尔/希腊/全角字母 | 变量名/函数名绝不该有这些字符（字符串字面量已先剥离） |
| ERROR | 代码行里出现西里尔字母 | 数据键名被污染最可能的形态 |
| WARN | 中文文档里出现全角**字母或数字** | 复制粘贴常见，影响搜索与比对 |
| 不报 | 希腊字母（Σ/Δ/ρ/Π）孤立出现在注释或文档里 | 合法的数学符号 |
| 不报 | 全角标点（：（）「」) | 正常中文标点 |

    python -X utf8 tools/char_audit.py                  # 扫 tools/ docs/ 默认范围
    python -X utf8 tools/char_audit.py --paths tools docs/ops
    python -X utf8 tools/char_audit.py --strict          # WARN 也算失败
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
DEFAULT_PATHS = ("tools", "docs/ops")
DEFAULT_IGNORE = ("/evidence/", ".raw.", "_raw.json", "deliverables/")
SUFFIXES = {".py", ".md", ".json", ".yaml", ".yml", ".jsonl", ".cmd", ".ps1"}

CYRILLIC = re.compile(r"[\u0400-\u04FF]")
GREEK = re.compile(r"[\u0370-\u03FF]")
# 只盯**全角字母与数字**（ａｂｃ／ＡＢＣ／１２３）。全角标点（：（）「」）是正常中文标点，不算污染。
FULLWIDTH_ASCII = re.compile(r"[\uFF10-\uFF19\uFF21-\uFF3A\uFF41-\uFF5A]")
# 标识符污染：拉丁标识符里混入西里尔/希腊/全角字母
POLLUTED_IDENT = re.compile(
    r"[A-Za-z_][A-Za-z0-9_]*[\u0370-\u04FF\uFF21-\uFF3A\uFF41-\uFF5A][A-Za-z0-9_]*")


def _is_ident_line(line: str) -> bool:
    """粗略判断这一行是否代码（非注释、非纯文本）。"""
    s = line.strip()
    return bool(s) and not s.startswith(("#", "//", "*", ">", "-", "|"))


def audit_file(path: Path, rel: str) -> list[dict]:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    code_like = path.suffix in {".py", ".json", ".yaml", ".yml", ".jsonl"}
    out = []
    for i, line in enumerate(text.splitlines(), 1):
        cy = CYRILLIC.search(line)
        if cy:
            # 西里尔出现在代码行里 → ERROR（标识符污染最可能）
            sev = "ERROR" if (code_like and _is_ident_line(line)) else "WARN"
            out.append({"file": rel, "line": i, "char": cy.group(),
                        "codepoint": "U+%04X" % ord(cy.group()),
                        "severity": sev, "kind": "cyrillic",
                        "text": line.strip()[:90]})
            continue
        # 希腊字母（Σ/Δ/ρ/Π）是合法数学符号，行内孤立出现不报；
        # 只有混进标识符才算污染，由 audit_code_identifiers 负责。
        fw = FULLWIDTH_ASCII.search(line)
        if fw:
            out.append({"file": rel, "line": i, "char": fw.group(),
                        "codepoint": "U+%04X" % ord(fw.group()),
                        "severity": "WARN", "kind": "fullwidth",
                        "text": line.strip()[:90],
                        "note": "全角英数会影响搜索与比对"})
    return out


def audit_code_identifiers(path: Path, rel: str) -> list[dict]:
    """专查 Python 标识符：任何非 ASCII 字母混进名字里都是 ERROR。"""
    if path.suffix != ".py":
        return []
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    out = []
    bad = POLLUTED_IDENT
    # 先剥离字符串字面量与注释："trainΔA" 是显示用的中文列名，不是标识符
    strip = re.compile(r'"(?:[^"\\\\]|\\\\.)*"|\'(?:[^\'\\\\]|\\\\.)*\'|#.*$')
    for i, line in enumerate(text.splitlines(), 1):
        code = strip.sub('""', line)
        for m in bad.finditer(code):
            out.append({"file": rel, "line": i, "char": m.group(),
                        "codepoint": "-", "severity": "ERROR", "kind": "identifier",
                        "text": line.strip()[:90],
                        "note": "标识符含非 ASCII 字符"})
    return out


def scan(paths: list[str], ignore: tuple[str, ...] = DEFAULT_IGNORE) -> list[dict]:
    found: list[dict] = []
    for p in paths:
        root = (REPO / p) if not Path(p).is_absolute() else Path(p)
        if root.is_file():
            files = [root]
            base = root.parent
        elif root.is_dir():
            files = [f for f in sorted(root.rglob("*"))
                     if f.is_file() and f.suffix in SUFFIXES
                     and not any(ig in str(f).replace("\\", "/") for ig in ignore)]
            base = root
        else:
            continue
        for f in files:
            try:
                rel = str(f.relative_to(REPO))
            except ValueError:
                rel = str(f)
            found += audit_file(f, rel)
            found += audit_code_identifiers(f, rel)
    return found


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="同形字符审计")
    ap.add_argument("--paths", nargs="*", default=list(DEFAULT_PATHS))
    ap.add_argument("--strict", action="store_true", help="WARN 也算失败")
    ap.add_argument("--include-evidence", action="store_true", help="连证据目录一起扫（默认跳过）")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    hits = scan(args.paths, () if args.include_evidence else DEFAULT_IGNORE)
    errors = [h for h in hits if h["severity"] == "ERROR"]
    warns = [h for h in hits if h["severity"] == "WARN"]

    if args.json:
        import json as _json
        print(_json.dumps({"errors": errors, "warnings": warns}, ensure_ascii=False, indent=1))
    else:
        for h in hits:
            print("%-5s %s:%d  [%s %s] %s" % (h["severity"], h["file"], h["line"],
                                              h["char"], h["codepoint"], h["text"]))
        print()
        print("扫描范围 %s ｜ ERROR %d ｜ WARN %d" % (", ".join(args.paths), len(errors), len(warns)))
        if not hits:
            print("未发现同形字符污染")
    bad = len(errors) + (len(warns) if args.strict else 0)
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
