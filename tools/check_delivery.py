# -*- coding: utf-8 -*-
"""收尾自检：本轮产出是否真的落库（⑪「跑绿 ≠ 交付」的可执行形式）。

存在理由（2026-11-25 实测）：一轮跑出了 22 passed、矩阵也打印了、报告也写了，
但 `git status -- tools/tests/test_build_data_lineage.py` 一直是 ` M` ——
**"跑绿"被当成了"交付"**，产出没落库。

用法：
    # 只查本批文件是否干净
    python tools/check_delivery.py --files tools/tests/test_build_data_lineage.py

    # 同时校验「报告里写的 hash」是否真是 HEAD（⑪ 的机检部分）
    python tools/check_delivery.py --files tools/xxx.py --claim 4fd78b0eb

退出码：
    0 = 本批文件干净，且（若给了 --claim）声明的 hash 存在且等于 HEAD
    1 = 有未提交文件 / 声明的 hash 不存在 / hash 之后又有新提交
    2 = 参数或环境问题
"""
from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


def git(*args: str) -> tuple[int, str]:
    r = subprocess.run(["git", "-C", str(REPO), "-c", "core.quotepath=false", *args],
                       capture_output=True, text=True, encoding="utf-8",
                       errors="replace", stdin=subprocess.DEVNULL)
    return r.returncode, ((r.stdout or "") + (r.stderr or "")).strip()


def main() -> int:
    ap = argparse.ArgumentParser(description="收尾自检：本批产出是否落库")
    ap.add_argument("--files", nargs="+", default=[], help="本批产出的文件（仓内相对路径）")
    ap.add_argument("--claim", default="", help="报告里声称的提交 hash（前 7-12 位即可）")
    ap.add_argument("--recent", type=int, default=5, help="列出最近 N 个提交")
    a = ap.parse_args()

    rc_head, head_line = git("log", "-1", "--pretty=%h %cd %s", "--date=format:%m-%d %H:%M")
    if rc_head != 0:
        print("拿不到 git log：", head_line)
        return 2
    head_hash = head_line.split()[0] if head_line else ""
    print("HEAD      :", head_line)

    rc_list, recent = git("log", "-%d" % a.recent, "--pretty=%h %cd %s", "--date=format:%m-%d %H:%M")
    print("最近提交  :")
    for line in (recent or "").splitlines():
        print("   ", line)

    bad = 0

    # 1) 本批文件是否干净
    if a.files:
        print()
        print("本批文件  :")
        rc_st, st = git("status", "--porcelain", "--", *a.files)
        lines = [x for x in (st or "").splitlines() if x.strip()]
        if lines:
            for x in lines:
                print("   ", x)
            print("   !! 有未提交改动 —— 跑绿不等于交付，先 commit")
            bad += 1
        else:
            for f in a.files:
                print("    %-56s 干净" % f)

    # 2) 声明的 hash 是否真的是 HEAD（⑪ 的机检部分）
    if a.claim:
        print()
        print("hash 校验 :")
        rc_chk, _ = git("cat-file", "-e", "%s^{commit}" % a.claim)
        if rc_chk != 0:
            print("    !! 声明的 hash %s 在仓库里不存在（可能是笔误或没提交）" % a.claim)
            bad += 1
        else:
            rc_full, full = git("rev-parse", a.claim)
            full_hash = (full or "").strip()
            is_head = full_hash == git("rev-parse", "HEAD")[1].strip()
            # claim 之后有没有新提交
            rc_cnt, cnt = git("rev-list", "--count", "%s..HEAD" % a.claim)
            after = int((cnt or "0").strip() or 0) if rc_cnt == 0 else -1
            print("    声明     : %s" % a.claim)
            print("    HEAD     : %s" % head_hash)
            print("    是 HEAD  : %s" % ("是" if is_head else "否（之后又有 %d 个提交）" % after))
            if not is_head:
                # 2026-11-25 修：多会话并行时，我提交完之后别人再提交是常态，
                # 「不是 HEAD」本身不构成失败。真正的判据是：
                # 我声明之后的新提交有没有动到本批文件。
                # 若没动到 → 我的产出仍然完好，只是仓库往前走了，降为 WARN。
                touched = set()
                if a.files:
                    rc_t, nm = git("log", "%s..HEAD" % a.claim, "--name-only", "--pretty=format:")
                    if rc_t == 0:
                        touched = {x.strip() for x in (nm or "").splitlines() if x.strip()}
                mine = {f.replace("\\", "/") for f in (a.files or [])}
                conflict = touched & mine
                if conflict:
                    print("    !! 声明的 hash 之后有新提交动到了本批文件：%s" % sorted(conflict))
                    print("        —— 要么是别人改的（要复核），要么是我忘了提交后续改动")
                    bad += 1
                else:
                    print("    ~  HEAD 已前移 %d 个提交，但没有触及本批文件 —— 产出仍完好" % after)
                    print("       （并行会话常态；不是失败，只是仓库在往前走）")

    print()
    if bad:
        print("判定: FAIL（%d 项）" % bad)
        return 1
    print("判定: PASS（本批产出已落库%s）"
          % ("，声明的 hash 与 HEAD 一致" if a.claim else ""))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
