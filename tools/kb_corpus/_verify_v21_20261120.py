# -*- coding: utf-8 -*-
r"""v2.1 重刷的硬验证（2026-11-20）。

断言三层口径都能逐条反算，而不只是总数对得上：
  v2-disk（6,948） ⊆ v2-current（8,217） ⊆ v2.1（8,383）
其中 v2-disk 必须与首刷落盘档 `_reclass_v2_20261120/` 的 unit_domain 100% 一致。

另校验快照 v1.3 的研报隔离不变量与清单行数。
"""
from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

KB = Path(r"C:/项目/知识库")
SRC = KB / "30_知识单元"
DISK = SRC / "_reclass_v2_20261120"
NEW = SRC / "_reclass_v2_1_20261120"
REVIEW = KB / "80_复核"
SNAP = Path(r"C:/项目/老田的AI助手/portal/static/kb_units_all.json")

sys.path.insert(0, str(Path(__file__).resolve().parent))
from unit_classify import (ANCHOR_MID_EXTRA_V21, RULES, anchor_stats,  # noqa: E402
                           is_finance_anchored)

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass


def load(p: Path) -> list:
    with p.open("r", encoding="utf-8") as f:
        return [json.loads(l) for l in f if l.strip()]


def main() -> int:
    assert set(RULES) == {"v1", "v2-disk", "v2", "v2.1"}, sorted(RULES)
    assert len(ANCHOR_MID_EXTRA_V21) == 12

    n_all = n_disk = n_cur = n_v21 = 0
    mismatch_disk = mismatch_v21 = reverse = 0
    diff_words = Counter()
    for p in sorted(DISK.glob("*_v2.jsonl")):
        proj = p.name.replace("_v2.jsonl", "")
        q = NEW / (proj + "_v21.jsonl")
        assert q.is_file(), f"缺 v2.1 档：{q}"
        a, b = load(p), load(q)
        assert len(a) == len(b), f"{proj} 行数不同：{len(a)} vs {len(b)}"
        disk_by = {r.get("unit_id"): r for r in a}
        for r in b:
            d = disk_by.get(r.get("unit_id"))
            assert d is not None, f"{proj} unit_id 对齐失败：{r.get('unit_id')}"
            claim = r.get("claim") or ""
            n_all += 1
            fd = is_finance_anchored(claim, anchor_stats(claim, "v2-disk"), "v2-disk")
            fc = is_finance_anchored(claim, anchor_stats(claim, "v2"), "v2")
            f21 = is_finance_anchored(claim, anchor_stats(claim, "v2.1"), "v2.1")
            if fd != (d.get("unit_domain") == "finance"):
                mismatch_disk += 1
            if f21 != (r.get("unit_domain") == "finance"):
                mismatch_v21 += 1
            if r.get("wordlist_version") != "v2.1" or r.get("classify_rule_version") != "v2.1":
                mismatch_v21 += 1
            if (fd and not fc) or (fc and not f21):
                reverse += 1
            n_disk += fd
            n_cur += fc
            n_v21 += f21
            if (not fc) and f21:
                for w in ANCHOR_MID_EXTRA_V21:
                    if w in claim:
                        diff_words[w] += 1
    print(f"逐条反算：n={n_all}  v2-disk={n_disk}  v2-current={n_cur}  v2.1={n_v21}")
    print(f"不一致：v2-disk {mismatch_disk} / v2.1 {mismatch_v21}；包含关系反转 {reverse}")
    assert (n_all, n_disk, n_cur, n_v21) == (19738, 6948, 8217, 8383)
    assert mismatch_disk == 0 and mismatch_v21 == 0 and reverse == 0

    diff_n = sum(1 for _ in (REVIEW / "v2_to_v21_diff_20261120.csv").open("r", encoding="utf-8-sig")) - 1
    list_n = sum(1 for _ in (REVIEW / "off_domain_list_v21_20261120.csv").open("r", encoding="utf-8-sig")) - 1
    assert diff_n == n_v21 - n_cur == 166, diff_n
    assert list_n == n_all - n_v21 == 11355, list_n
    print(f"清单：diff {diff_n} 行 / off_domain {list_n} 行；救回命中词 top：{diff_words.most_common(6)}")

    d = json.loads(SNAP.read_text(encoding="utf-8"))
    us = d["units"]
    assert d["version"] == "1.3" and d["metrics"]["wordlist_version"] == "v2.1"
    assert len(us) == d["total"] == 516
    assert all(u.get("wordlist_version") == "v2.1" for u in us)
    assert all(u["source"] != "研报" or u["kb_domain"] == "macro_research" for u in us)
    assert all(u["source"] == "研报" or u["kb_domain"] != "macro_research" for u in us)
    assert all(not u["anchor_conflict"] or u["source"] == "研报" for u in us)
    m = d["metrics"]
    assert (m["by_kb_domain"]["trading"]["n"], m["by_kb_domain"]["macro_research"]["n"],
            m["by_kb_domain"]["off_domain"]["n"]) == (43, 463, 10)
    man_n = sum(1 for _ in (REVIEW / "macro_research_manifest_v13_20261120.csv").open("r", encoding="utf-8-sig")) - 1
    assert man_n == 463, man_n
    print(f"快照 v1.3：trading 43 / macro 463 / off 10；研报清单 {man_n} 行；隔离不变量全过")
    print("VERIFY_V21_OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
