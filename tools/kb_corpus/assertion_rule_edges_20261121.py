# -*- coding: utf-8 -*-
"""P2：REQUIRES / PRODUCES 规则推断版（独立影子图，不碰生产主图）。

为什么不用旧规则
----------------
`assertion_graph.py::infer_requires` 用「condition 含前提语 → 挂同 scope 无条件断言」，
两轮人工复核 0/14 成立，已默认关闭。本脚本**不启用它**，改用两条机械可核的规则：

  REQUIRES（seq_chain_same_unit）
    同一 legacy_unit 内，若断言 A 的 action.text 与断言 B 的 condition.text 有
    >=2 字共同词，且 A 的原文位置在 B 之前，则 B 依赖 A。
    依据：原文本身先后 + 动作词被下游条件复述，是文本事实，不是语义猜测。

  PRODUCES（verb_family）
    按 action.verb 族产出决策物：identify→Signal / buy→Entry / sell→Exit /
    stop_loss→StopLoss / avoid,prohibit,wait→RiskAlert / hold→Position。
    产出物 label 用 action.text 前 36 字，节点 id 内容寻址。

所有边 extra 带 derived=rule + rule=<规则名>，绝不记入 model 产出。
写独立库 `95_KG/kg/_assertion_rule_graph_20261121.db`，主图与 v10 断言图不动。
"""
from __future__ import annotations

import collections
import hashlib
import json
import re
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, r"C:/项目/老田的AI助手/tools/kb_corpus")
from assertion_extract import norm  # noqa: E402

KG = Path(r"C:/项目/知识库/95_KG")
SRC = KG / "_assertions" / "_merged_all_20261121_anchored.jsonl"
DB = KG / "kg" / "_assertion_rule_graph_20261121.db"
EDGES = KG / "_assertions" / "rule_edges_20261121.jsonl"
SUMMARY = KG / "_assertions" / "rule_edges_summary_20261121.json"

FAMILY = {
    "identify": "Signal", "classify": "Signal", "screen": "Signal",
    "buy": "Entry", "open_position": "Entry", "scale_in": "Entry",
    "sell": "Exit", "close_position": "Exit", "scale_out": "Exit", "reduce_position": "Exit",
    "stop_loss": "StopLoss", "avoid": "RiskAlert", "prohibit": "RiskAlert",
    "wait": "RiskAlert", "hold": "Position",
}
BIGRAM = re.compile(r"[\u4e00-\u9fffA-Za-z0-9]")


def grams(s: str) -> set:
    t = "".join(BIGRAM.findall(s or ""))
    return {t[i:i + 2] for i in range(len(t) - 1)}


def text_of(d: dict, key: str) -> str:
    v = d.get(key)
    return str((v or {}).get("text") or "") if isinstance(v, dict) else str(v or "")


def pos_in_claim(d: dict, claim: str) -> int:
    q = norm((d.get("evidence") or {}).get("quote") or "")
    c = norm(claim)
    return c.find(q) if q and c else -1


def load_claims():
    import glob
    out = {}
    for p in glob.glob(r"C:/项目/知识库/30_知识单元/*_units_effective.jsonl"):
        if ".bak" in p:
            continue
        for l in open(p, encoding="utf-8"):
            d = json.loads(l)
            out[d["unit_id"]] = d.get("claim") or ""
    return out


def main() -> int:
    rows = [json.loads(l) for l in open(SRC, encoding="utf-8") if l.strip()]
    for p in (DB, EDGES, SUMMARY):
        if p.exists():
            print(f"[错误] 输出已存在，拒绝覆盖：{p}", file=sys.stderr)
            return 2
    claims = load_claims()

    con = sqlite3.connect(str(DB))
    con.executescript("""
    CREATE TABLE nodes(node_id TEXT PRIMARY KEY, node_type TEXT, label TEXT, extra TEXT);
    CREATE TABLE edges(edge_id TEXT PRIMARY KEY, src TEXT, dst TEXT, rel TEXT, extra TEXT);
    CREATE INDEX idx_edges_rel ON edges(rel);
    """)
    edge_rows = []

    def node(nid, typ, label, extra=None):
        con.execute("INSERT OR IGNORE INTO nodes VALUES(?,?,?,?)",
                    (nid, typ, label, json.dumps(extra or {}, ensure_ascii=False)))

    def edge(src, dst, rel, extra):
        k = hashlib.sha1((src + "|" + dst + "|" + rel).encode("utf-8")).hexdigest()[:14]
        if any(e[0] == k for e in edge_rows):
            return False
        con.execute("INSERT INTO edges VALUES(?,?,?,?,?)",
                    (k, src, dst, rel, json.dumps(extra, ensure_ascii=False)))
        edge_rows.append((k, src, dst, rel, extra))
        return True

    for d in rows:
        nid = "Assertion:" + str(d.get("assertion_id"))
        node(nid, "Assertion", text_of(d, "action")[:60],
             {"kind": d.get("kind"), "anchor_status": d.get("anchor_status")})
        # PRODUCES：verb 族 → 决策物节点
        verb = str((d.get("action") or {}).get("verb") or "")
        fam = FAMILY.get(verb)
        if fam:
            label = text_of(d, "action")[:36] or fam
            pid = "Produced:" + hashlib.sha1((fam + "|" + label).encode("utf-8")).hexdigest()[:12]
            node(pid, fam, label, {"derived": "rule", "rule": "verb_family", "verb": verb})
            edge(nid, pid, "PRODUCES",
                 {"derived": "rule", "rule": "verb_family", "verb": verb})

    # REQUIRES：同一 legacy_unit 内，按原文位置排序 + 动作词复述
    by_unit = collections.defaultdict(list)
    for d in rows:
        lid = (d.get("evidence") or {}).get("legacy_unit_id")
        if not lid:
            continue
        pos = pos_in_claim(d, claims.get(lid, ""))
        if pos < 0:
            continue
        by_unit[lid].append((pos, d))
    n_req = 0
    for lid, items in by_unit.items():
        items.sort(key=lambda x: x[0])
        for i, (_, later) in enumerate(items):
            cgram = grams(text_of(later, "condition"))
            if not cgram:
                continue
            for _, earlier in items[:i]:
                agram = grams(text_of(earlier, "action"))
                if len(agram & cgram) >= 2:
                    src = "Assertion:" + str(earlier.get("assertion_id"))
                    dst = "Assertion:" + str(later.get("assertion_id"))
                    if edge(src, dst, "REQUIRES",
                            {"derived": "rule", "rule": "seq_chain_same_unit",
                             "legacy_unit_id": lid, "shared_bigrams": len(agram & cgram)}):
                        n_req += 1
                    break

    con.commit()
    nodes = list(con.execute("SELECT node_type,COUNT(*) FROM nodes GROUP BY 1 ORDER BY 2 DESC"))
    rels = list(con.execute("SELECT rel,COUNT(*) FROM edges GROUP BY 1 ORDER BY 2 DESC"))
    summary = {
        "version": "20261121",
        "output_db": str(DB),
        "rules": {
            "REQUIRES": "seq_chain_same_unit（同段原文先后 + 动作词复述，>=2 共同二字组）",
            "PRODUCES": "verb_family（动作族 → 决策物）",
        },
        "old_requires_rule": "未启用：assertion_graph 旧前提语规则两轮人工复核 0/14 成立，已默认关闭",
        "nodes": {k: v for k, v in nodes},
        "edges": {k: v for k, v in rels},
        "anchored_units": len(by_unit),
        "note": "独立影子图，主图 graph_cache.db 与 v10 _assertion_graph.db 均未改动；"
                "所有边 derived=rule，不冒充模型产出",
    }
    with EDGES.open("w", encoding="utf-8", newline="\n") as f:
        for k, s, t, r, e in edge_rows:
            f.write(json.dumps({"edge_id": k, "src": s, "dst": t, "rel": r, "extra": e},
                               ensure_ascii=False) + "\n")
    SUMMARY.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    con.close()
    print(json.dumps(summary, ensure_ascii=False), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
