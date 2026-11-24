# -*- coding: utf-8 -*-
"""校验 data_lineage.html 的存储层覆盖率：全仓 >100 MB 的目录一个不落。

这条校验的存在理由（2026-11-25 三版返工）：
  1. 第一~三版都只覆盖 16/37 —— 因为扫描用了「排除法」
     （`Where-Object { $_.Name -notmatch '^(\...|backup|backups|work|research|...)' }`），
     而 backups 正是全仓最大单块 75.2 GB，被排除后三版都没看见。
  2. 仓内 zerobound-kg 是 Junction → C:\\项目\\zerobound-kg，os.walk 会走进去，
     同一份 18.9 GB 被算两遍。
  3. 只报「覆盖 36/36」这种总数不能证明「一个不落」，必须逐项打印。

本脚本的做法：
  · **全量扫**三个仓根（AI助手 / 知识库 / zerobound-kg），不排除任何业务目录；
  · 只跳过 REPARSE_POINT（Junction / symlink）—— 复用生成器的同一函数，避免两套逻辑漂移；
  · 从页面 HTML 抽出「已列路径」，**归一化成绝对路径**后与扫描结果比对
    （不用字符串包含，避免 data 命中 database 这类误判）；
  · 逐行打印「有 / 缺」，有缺则 rc=1。

用法：
    python tools/verify_data_lineage_coverage.py
    python tools/verify_data_lineage_coverage.py --threshold 50
"""
from __future__ import annotations

import argparse
import os
import pathlib
import re
import sys

REPO = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

# 复用生成器的体积计算与 reparse 判定（单一真源，不复制逻辑）
from tools.build_data_lineage import _dir_size, _is_reparse  # noqa: E402

HTML = REPO / "portal" / "static" / "data_lineage.html"
KB_ROOT = pathlib.Path(r"C:\项目\知识库")
# 三个仓根：数据不全在 AI助手 下面
ROOTS = [("AI助手", REPO), ("知识库", KB_ROOT), ("zerobound-kg", pathlib.Path(r"C:\项目\zerobound-kg"))]
# 聚合粒度：这两个前缀按「前两级」聚合，其余按一级
TWO_LEVEL = ("quant_backtest", "agent_platform", "news_collector", "portal")


def scan(threshold_mb: float) -> list[dict]:
    rows = []
    for label, root in ROOTS:
        if not root.exists():
            continue
        agg: dict[str, list] = {}
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if not _is_reparse(pathlib.Path(dirpath) / d)]
            p = pathlib.Path(dirpath)
            try:
                rel = p.relative_to(root)
            except ValueError:
                continue
            parts = rel.parts
            key = parts[0] if parts else "."
            if len(parts) >= 2 and parts[0] in TWO_LEVEL:
                key = parts[0] + "/" + parts[1]
            total = 0
            for f in filenames:
                try:
                    total += os.lstat(os.path.join(dirpath, f)).st_size
                except OSError:
                    pass
            a = agg.setdefault(key, [0, 0])
            a[0] += total
            a[1] += len(filenames)
        for k, (b, n) in agg.items():
            if b >= threshold_mb * 1048576:
                # 绝对路径：用于与页面比对
                if "/" in k:
                    abspath = root / k
                else:
                    abspath = root / k
                try:
                    canonical = abspath.resolve()
                except OSError:
                    canonical = abspath
                is_j = "/" not in k and len(list(abspath.parent.glob(k))) == 1 and _is_reparse(abspath)
                rows.append({"root": label, "dir": k, "mb": round(b / 1048576, 1),
                             "files": n, "canonical": str(canonical), "junction": is_j})
    rows.sort(key=lambda x: -x["mb"])
    return rows


def page_listed() -> set[str]:
    """从页面 HTML 抽出已列的存储路径，归一化为绝对路径。"""
    h = HTML.read_text(encoding="utf-8")
    rels = re.findall(r"<tr><td class='mono'>([^<]+)</td>", h)
    out = set()
    for rel in rels:
        r = rel.strip()
        if r.startswith("knowledge/"):
            p = KB_ROOT / r.split("/", 1)[1]
        else:
            p = REPO / r
        try:
            out.add(str(p.resolve()))
        except OSError:
            out.add(str(p))
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--threshold", type=float, default=100.0, help="体积门槛（MB）")
    a = ap.parse_args()
    if not HTML.exists():
        print("页面尚未生成：python tools/build_data_lineage.py")
        return 2

    rows = scan(a.threshold)
    listed = page_listed()
    print("=== 全仓 >%g MB 的目录（共 %d 个，合计 %.1f GB）===" % (a.threshold, len(rows), sum(r["mb"] for r in rows) / 1024))
    print()
    missing = []
    for r in rows:
        hit = r["canonical"] in listed
        # Junction 项：页面不列（避免重复计入），但必须在说明里提到
        if r["junction"]:
            note = "Junction，页面按不重复计入（说明项）"
            ok = True
        else:
            note = "已列" if hit else "!! 缺"
            ok = hit
        print("  %-26s %-34s %9.1f MB  %7d 文件  %s"
              % (r["root"], r["dir"], r["mb"], r["files"], note))
        if not ok:
            missing.append(r)

    print()
    covered = len(rows) - len(missing)
    print("覆盖 %d / %d 项（Junction 项按说明处理）" % (covered, len(rows)))
    print("合计 %.1f GB" % (sum(r["mb"] for r in rows) / 1024))
    if missing:
        print()
        print("!! 以下 >%g MB 的目录未在页面中出现：" % a.threshold)
        for r in missing:
            print("   %s / %s  (%.1f MB)" % (r["root"], r["dir"], r["mb"]))
        print("判定: FAIL")
        return 1
    print("判定: PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
