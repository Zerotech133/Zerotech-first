"""#463 甲类 78 条最终方向定案（链条自洽性 + prompt 条款一致性双判据）。

判据（均独立于投票，且互为独立证据源）
------------------------------------
  判据一：链条自洽性（tools/jev_chain_consistency.analyze）
          检验 reason 内部因果链是否自洽：结论位方向词与 bias 是否矛盾、
          供需前提与结论方向是否倒置。
  判据二：prompt 明示条款一致性（tools/jev_prompt_clause_check）
          检验 reason 是否违反唯一真源 prompt 的硬条款（P3 股本供给须 bear、
          P4 reason 不得只写方向词、P5 自认 E0 却给方向、P6 有标的+经营类
          不得 neutral、P6b 无标的不得给方向）。
  质量分 = 自洽加成(±2) − 条款违反数；分高者胜。

保守规则（老田既有裁定：不自动改写主源 news.jev）
------------------------------------------------
  keep_main        → 最终方向 = 主源方向
  flip_to_remote   → 最终方向 = 远端方向
  neutral_gap      → 最终方向 = **主源方向**（远端给 neutral 属「保守 vs
                     给方向」口径分歧；实测远端链条倒置率不低于主源，
                     不能以远端保守为由改写主源方向），标注「口径分歧」
  manual           → 质量分持平，**保留主源方向**并标注「需人工复核」，
                     同时登记待办（不静默丢弃）

产出
----
  C:/Temp/wb_jia78_final.json   逐条定案（方向 + 依据 + 质量分）
  只定案、只落 jev_manual_arbitration / jev_source_defect，
  **不写 news.jev**（老田裁定：不自动改写主源）
"""
import collections
import json
import sqlite3
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
sys.path.insert(0, r"C:\aios\tools")

import jev_chain_consistency as CC
import jev_prompt_clause_check as PC

DB = "C:/aios/news_collector/news.db"
SRC = Path(r"C:\Temp\wb_jia78_verdict.json")
OUT = Path(r"C:\Temp\wb_jia78_final.json")


def main():
    v78 = json.loads(SRC.read_text(encoding="utf-8"))
    con = sqlite3.connect("file:%s?mode=ro" % DB, uri=True)
    con.row_factory = sqlite3.Row

    rows = []
    for x in v78:
        nid = x["id"]
        r = con.execute("SELECT stocks, jev FROM news WHERE id=?", (nid,)).fetchone()
        stocks, companies = [], []
        if r:
            raw = r["stocks"]
            try:
                stocks = json.loads(raw) if isinstance(raw, str) \
                    and raw.strip().startswith("[") else (raw or [])
            except Exception:
                stocks = []
            if isinstance(stocks, str):
                stocks = [stocks]
            try:
                companies = (json.loads(r["jev"]) or {}).get("companies") or []
            except Exception:
                companies = []

        adj = PC.adjudicate(x["main_reason"], x["main_bias"],
                            x["remote_reason"], x["remote_bias"],
                            stocks, stocks, companies, companies,
                            main_title=x["title"], remote_title=x["title"])
        ma = CC.analyze(x["main_reason"], (x["main_bias"] or "").lower())
        ra = CC.analyze(x["remote_reason"], (x["remote_bias"] or "").lower())

        mv = PC.check_clauses(x["main_reason"], x["main_bias"], stocks, companies)
        rv = PC.check_clauses(x["remote_reason"], x["remote_bias"], stocks, companies)

        def tier(an, vs):
            s = 0
            if an["level"] == "L3":
                s += 2
            elif an["level"] in ("L0", "L1"):
                s -= 2
            return s - len(vs)

        ms, rs = tier(ma, mv), tier(ra, rv)

        # 最终方向（保守规则）
        if adj["verdict"] == "flip_to_remote":
            final = x["remote_bias"]
            note = "定案=远端方向"
        elif adj["verdict"] == "keep_main":
            final = x["main_bias"]
            note = "定案=主源方向"
        elif adj["verdict"] == "neutral_gap":
            final = x["main_bias"]
            note = "定案=主源方向（口径分歧：远端保守，不以远端改写主源）"
        else:
            final = x["main_bias"]
            note = "定案=主源方向（质量分持平，保留主源并登记待人工复核）"

        rows.append({
            "id": nid, "subclass": x["subclass"], "title": x["title"],
            "main_bias": x["main_bias"], "remote_bias": x["remote_bias"],
            "cloud": x.get("cloud"),
            "main_reason": x["main_reason"], "remote_reason": x["remote_reason"],
            "main_level": ma["level"], "remote_level": ra["level"],
            "main_viol": mv, "remote_viol": rv,
            "main_score": ms, "remote_score": rs,
            "verdict": adj["verdict"], "basis": adj["reason"],
            "final_bias": final, "final_note": note,
            "stocks": stocks, "companies": companies,
        })

    print("=" * 78)
    print("#463 甲类 78 条最终方向定案（链条自洽 + prompt 条款 双判据）")
    print("=" * 78)
    print("裁决分布:")
    for k, v in collections.Counter(x["verdict"] for x in rows).most_common():
        print("  %-16s %d" % (k, v))
    print()
    print("质量分对比（主源 vs 远端）：")
    wins = collections.Counter(
        "主源高" if x["main_score"] > x["remote_score"]
        else ("远端高" if x["remote_score"] > x["main_score"] else "持平")
        for x in rows)
    for k, v in wins.most_common():
        print("  %-8s %d" % (k, v))

    print()
    print("条款违反统计（主源 / 远端）：")
    mv_all = collections.Counter(c[0] for x in rows for c in x["main_viol"])
    rv_all = collections.Counter(c[0] for x in rows for c in x["remote_viol"])
    for k in sorted(set(list(mv_all) + list(rv_all))):
        print("  %-5s 主源 %-4d 远端 %d" % (k, mv_all.get(k, 0), rv_all.get(k, 0)))

    print()
    print("最终方向分布:")
    for k, v in collections.Counter(x["final_bias"] for x in rows).most_common():
        print("  %-10s %d" % (k, v))
    changed = sum(1 for x in rows if x["final_bias"] != x["main_bias"])
    print("  与主源方向不同: %d 条（只定案，不回写 news.jev）" % changed)

    print()
    print("=== 抽样：定案=远端方向（主源被判不自洽/违规）===")
    n = 0
    for x in rows:
        if x["final_bias"] == x["main_bias"]:
            continue
        print("  %-26s %s | 主源 %s(%s,违规%d) → 远端 %s(%s,违规%d)"
              % (x["id"][:26], x["subclass"], x["main_bias"], x["main_level"],
                 len(x["main_viol"]), x["remote_bias"], x["remote_level"],
                 len(x["remote_viol"])))
        print("     主源: %s" % x["main_reason"][:74])
        print("     远端: %s" % x["remote_reason"][:74])
        n += 1
        if n >= 6:
            break

    print()
    print("=== 抽样：仍需人工（质量分持平）===")
    n = 0
    for x in rows:
        if x["verdict"] != "manual":
            continue
        print("  %-26s %s | 主源 %s(%s,违规%d) / 远端 %s(%s,违规%d)"
              % (x["id"][:26], x["subclass"], x["main_bias"], x["main_level"],
                 len(x["main_viol"]), x["remote_bias"], x["remote_level"],
                 len(x["remote_viol"])))
        print("     主源: %s" % x["main_reason"][:74])
        print("     远端: %s" % x["remote_reason"][:74])
        n += 1
        if n >= 5:
            break

    OUT.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    print()
    print("已写 %s" % OUT)
    con.close()


if __name__ == "__main__":
    main()
