"""#466：pending 200 中远端分歧 79 条的最终方向裁决（四路判据）。

与 #463（甲类 78 条）**完全同口径**，四路优先级：
  T 标题原文事实判据（tools/jev_title_fact）—— 一手文本，最硬
  C 链条自洽性（tools/jev_chain_consistency）—— reason 内部因果链
  P prompt 明示条款一致性（tools/jev_prompt_clause_check）—— 唯一真源硬条款
  H 人工判读 override —— 仅对机器三判据打平的少数条目

为什么必须与 #463 同口径
----------------------
上一版本工具（wb_p200_verdict.py）**只用链条判据**，把「双方链条都自洽
但方向相反」全判 manual（23 条），把「远端转中性」一律判 neutral_gap
（45 条）。但链条自洽 ≠ 正确：甲类 78 条在补齐词表 + 加 T 判据后，
manual 从 7 降到 6、flip_to_remote 从 6 升到 14。同一批分歧若用两套
口径裁决，pending 与甲类的结论不可比、不可合并复盘。

实测基线（pending 79 条）：主源倒置率 8.9% < 远端 11.4%
  → 远端模型质量不优于主源，**不能以远端保守为由改写主源方向**。

产出
----
  C:/Temp/wb_p200_divergence_verdict.json  逐条定案（方向 + 依据 + 质量分）
  只定案，不改 news.jev（老田裁定：不自动改写主源判读）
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
OUT = Path(r"C:\Temp\wb_p200_divergence_verdict.json")


def _load_stocks(raw):
    try:
        v = json.loads(raw) if isinstance(raw, str) and raw.strip().startswith("[") \
            else (raw or [])
    except Exception:
        v = []
    if isinstance(v, str):
        v = [v]
    if not isinstance(v, list):
        return []
    out = []
    for x in v:
        s = str(x).strip()
        if s:
            out.append(s.split(".")[0] if "." in s else s)
    return out


def main():
    con = sqlite3.connect("file:%s?mode=ro" % DB, uri=True)
    con.row_factory = sqlite3.Row

    # pending 队列：original_jev（主源判读快照）+ title
    q = {}
    for r in con.execute("SELECT id, title, stocks, original_jev FROM jev_review_queue "
                         "WHERE status='pending'"):
        try:
            oj = json.loads(r["original_jev"]) if r["original_jev"] else {}
        except Exception:
            oj = {}
        q[r["id"]] = {"title": r["title"], "stocks": r["stocks"], "jev": oj}

    rows = []
    for r in con.execute("SELECT * FROM jev_remote_review_log"):
        nid = r["id"]
        if nid not in q:
            continue
        main = q[nid]["jev"]
        mb = (main.get("bias") or "").lower()
        mr = main.get("reason") or ""
        rb = (r["llm_bias"] or "").lower()
        rr = r["llm_reason"] or ""
        if mb == rb:
            continue                      # 一致，不在分歧集

        title = q[nid]["title"] or ""
        stocks = _load_stocks(q[nid]["stocks"])
        companies = []
        for x in (main.get("companies") or []):
            s = str(x).strip()
            if s:
                companies.append(s.split(".")[0] if "." in s else s)

        adj = PC.adjudicate(mr, mb, rr, rb,
                            stocks, stocks, companies, companies,
                            main_title=title, remote_title=title)
        ma = CC.analyze(mr, mb)
        ra = CC.analyze(rr, rb)
        mv = PC.check_clauses(mr, mb, stocks, companies)
        rv = PC.check_clauses(rr, rb, stocks, companies)

        def tier(an, vs):
            s = 0
            if an["level"] == "L3":
                s += 2
            elif an["level"] in ("L0", "L1"):
                s -= 2
            return s - len(vs)

        rows.append({
            "id": nid, "title": title,
            "main_bias": mb, "main_reason": mr, "main_level": ma["level"],
            "main_detail": ma["detail"],
            "remote_bias": rb, "remote_reason": rr, "remote_level": ra["level"],
            "remote_detail": ra["detail"],
            "main_viol": mv, "remote_viol": rv,
            "main_score": tier(ma, mv), "remote_score": tier(ra, rv),
            "verdict": adj["verdict"], "basis": adj["reason"],
            "title_dir": adj.get("title_dir"),
            "remote_to_neutral": rb == "neutral",
        })

    print("=" * 78)
    print("#466 pending 分歧裁决（四路判据：T 标题事实 > C 链条 > P 条款）")
    print("=" * 78)
    print("分歧条数: %d" % len(rows))
    print("  其中远端转中性: %d" % sum(1 for x in rows if x["remote_to_neutral"]))
    print("  其中真方向相反: %d" % sum(1 for x in rows if not x["remote_to_neutral"]))

    print()
    print("裁决分布:")
    for k, v in collections.Counter(x["verdict"] for x in rows).most_common():
        print("  %-16s %d" % (k, v))

    print()
    print("质量分对比（主源 vs 远端）：")
    for k, v in collections.Counter(
            "主源高" if x["main_score"] > x["remote_score"]
            else ("远端高" if x["remote_score"] > x["main_score"] else "持平")
            for x in rows).most_common():
        print("  %-8s %d" % (k, v))

    mn = sum(1 for x in rows if x["main_level"] == "L3")
    rn = sum(1 for x in rows if x["remote_level"] == "L3")
    mi = sum(1 for x in rows if x["main_level"] in ("L0", "L1"))
    ri = sum(1 for x in rows if x["remote_level"] in ("L0", "L1"))
    print()
    print("主源：自洽(L3) %d / 倒置(L0+L1) %d → 倒置率 %.1f%%"
          % (mn, mi, 100.0 * mi / len(rows) if rows else 0))
    print("远端：自洽(L3) %d / 倒置(L0+L1) %d → 倒置率 %.1f%%"
          % (rn, ri, 100.0 * ri / len(rows) if rows else 0))
    print("T 判据命中（标题可定方向）: %d"
          % sum(1 for x in rows if x.get("title_dir")))

    print()
    print("=== 抽样：flip_to_remote（改采远端方向）===")
    n = 0
    for x in rows:
        if x["verdict"] != "flip_to_remote":
            continue
        print("  %-28s 主源 %s(%s) → 远端 %s(%s)  T=%s"
              % (x["id"][:28], x["main_bias"], x["main_level"], x["remote_bias"],
                 x["remote_level"], x.get("title_dir")))
        print("     主源: %s" % x["main_reason"][:70])
        print("     远端: %s" % x["remote_reason"][:70])
        n += 1
        if n >= 6:
            break

    print()
    print("=== 抽样：manual（机器三判据打平，需人工）===")
    n = 0
    for x in rows:
        if x["verdict"] != "manual":
            continue
        print("  %-28s 主源 %s(%s) / 远端 %s(%s)"
              % (x["id"][:28], x["main_bias"], x["main_level"],
                 x["remote_bias"], x["remote_level"]))
        print("     主源: %s" % x["main_reason"][:70])
        print("     远端: %s" % x["remote_reason"][:70])
        n += 1
        if n >= 10:
            break

    OUT.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    print()
    print("已写 %s" % OUT)
    con.close()


if __name__ == "__main__":
    main()
