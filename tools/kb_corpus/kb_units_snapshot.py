# -*- coding: utf-8 -*-
"""知识单元全量快照 v1.3：书籍/研报/策略经典 三源 → portal/static/kb_units_all.json。

v1.3 相对 v1.2：锚点词表 v2 → v2.1（新增 12 个中锚点词），只加列、不改既有语义：
    unit.wordlist_version = "v2.1"   —— 与 v1.2 快照按此列区分，避免同名 domain 值漂移被误读
    top.metrics.wordlist_version / rule_version
  v2.1 只扩词、不改阈值；研报层仍按来源定域（SOURCE_DOMAIN_OVERRIDE，d1），不受词表影响。
  v1.2 快照已被本脚本用原子写覆盖，旧值可从 unit.wordlist_version 与交付文档追溯。

v1.2 相对 v1.1 加一列、加一块聚合，既有字段一个不改（页面按 v1.1 字段读，必须向后兼容）：
    unit.kb_domain      trading / macro_research / off_domain  —— 库域三分（规则 d1）
    unit.domain_reason  source:研报 / anchor_pass / anchor_block
    unit.anchor_conflict  锚点判 finance 但来源把它划进 macro_research（=撞词），仅这类为 true
    top.metrics.by_kb_domain / metrics.research_isolation

★ 为什么要多这一层（否则就是不诚实的统计）：
  v1.1 的 `domain` 只答"锚点够不够"。研报 463 条里 20 条被判 finance，逐条核过没有一条
  是交易技术——"专项债发行明显放量""螺纹钢量价共振""800G 需求持续放量"，命中的是
  放量/量价/中枢/主力/期货。把 443 条宏观研报记成 non_finance，读表的人会以为是"噪声待删"，
  实际它们是另一个域：不该丢，也不该混进交易技术复核批。
  v1.2 把它们标成 macro_research 并单独出清单（80_复核/macro_research_manifest_*.csv），
  下游按 kb_domain 过滤即可，不用再人工挑。

v1.1 相对 v1.0 只加列、不改既有字段：
  每个 unit 追加
    domain          finance / non_finance   —— v2 金融锚点硬门槛的判定（与单元打标同源）
    anchor_score    命中分（强 3 / 中 2 / 弱 1）
    locatable       出处是否可定位（book + chapter + p1 三者齐全）
    web_coverage    covered / unverifiable   —— 有无可联网核对的 URL
    credibility     0-100，= 40×locatable + 30×证据具体性 + 30×交叉支持
  顶层追加
    version         "1.1"
    metrics         三类聚合：联网覆盖率、可定位率、按领域/按概念的可信度

★ 联网覆盖率为什么在这层几乎是 0：
  这 516 条来自 PDF（书/研报/笔记），evidence 是页码与摘句，**不含任何 URL**。
  实测全库带 http 的行只出现在 95_KG/atoms.jsonl（692/64079 = 1.1%），那是视频原子层，
  不是这一层。所以 `web_coverage=unverifiable` 是"这层的证据形态就不带链接"，
  不是"没去核"。要真提升这一列，得给书/研报接外部核对源（公告库/交易所/DOI），
  那是另一件事，不在快照里假装有。

用法：python tools/kb_corpus/kb_units_snapshot.py
"""
from __future__ import annotations

import json
import csv
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from safe_json import SafeJsonError, backup_then_atomic_write  # noqa: E402
from unit_classify import anchor_stats, is_finance_anchored, kb_domain  # noqa: E402

REPO = Path(r"C:\项目\老田的AI助手")
STATIC = REPO / "portal" / "static"
ROOTS = [("书籍", Path(r"C:/项目/PDF/_ingest")),
         ("研报", Path(r"C:/项目/PDF/_ingest_reports")),
         ("策略经典", Path(r"C:/项目/PDF/_ingest_notes"))]
MANIFEST = Path(r"C:/项目/知识库/80_复核/macro_research_manifest_v13_20261120.csv")

VERSION = "1.3"
WORDLIST_VERSION = "v2.1"
RULE_VERSION = "v2.1"


def validate_units_payload(parsed, existing: dict | None = None) -> None:
    """schema 校验：dict/total=int==len(units)/unit 必填字段；空快照不覆盖已有非空快照。"""
    if not isinstance(parsed, dict):
        raise ValueError("payload 不是 dict")
    units = parsed.get("units")
    if not isinstance(units, list):
        raise ValueError("payload.units 不是 list")
    if not isinstance(parsed.get("total"), int) or parsed["total"] != len(units):
        raise ValueError(f"total 与 units 数不一致：{parsed.get('total')} vs {len(units)}")
    required = ("source", "book", "claim")
    for i, u in enumerate(units):
        if not isinstance(u, dict):
            raise ValueError(f"units[{i}] 不是 dict")
        for key in required:
            if not str(u.get(key) or "").strip():
                raise ValueError(f"units[{i}] 缺字段 {key}")
        # v1.1 新列必须齐（写错一个字段名，页面读到 undefined 也不会报错，所以这里硬卡）
        for key in ("domain", "credibility", "web_coverage", "locatable"):
            if key not in u:
                raise ValueError(f"units[{i}] 缺 v1.1 字段 {key}")
        # v1.2 的库域列：三值枚举，写错一个值等于把研报又混回交易技术批
        if u.get("kb_domain") not in ("trading", "macro_research", "off_domain"):
            raise ValueError(f"units[{i}] kb_domain 非法：{u.get('kb_domain')!r}")
        # v1.3 词表列：缺了它就无法区分这份快照是 v2 还是 v2.1 的 domain 值
        if u.get("wordlist_version") != WORDLIST_VERSION:
            raise ValueError(f"units[{i}] wordlist_version 非法：{u.get('wordlist_version')!r}")
    if not units and isinstance(existing, dict) and (existing.get("units") or []):
        raise ValueError("拒绝空快照覆盖已有非空快照（源目录缺失？）")


def enrich(u: dict, concept_n: int = 1, book_n: int = 1) -> dict:
    """给单条单元补 v1.1 的字段。

    credibility = 40×locatable + 30×evidence_specific + 30×cross_supported
      locatable          书/章/页码三者齐全
      evidence_specific  摘句含阿拉伯数字或年份（可核对的具体事实）=1；仅 >=40 字 =0.5
      cross_supported    同概念在库内 >=2 条 =1；同书 >=2 条 =0.5

    ★ 为什么换掉第一版公式（60×locatable + 40×evidence非空）：
      实测 516 条全部 100 分 —— 书/章/页码和非空证据本来就是入库门槛，
      这条公式量的是"有没有入库"，不是"可不可信"。一个恒等于 100 的列
      会让人以为核对过了，比没有这一列更糟。
    """
    claim = u.get("claim") or ""
    claim = claim if isinstance(claim, str) else ""
    st = anchor_stats(claim, WORDLIST_VERSION)
    fin = is_finance_anchored(claim, st, WORDLIST_VERSION)
    locatable = all(str(u.get(k) or "").strip() for k in ("book", "chapter", "p1"))
    ev = str(u.get("evidence") or "").strip()
    if any(ch.isdigit() for ch in ev):
        ev_specific = 1.0
    elif len(ev) >= 40:
        ev_specific = 0.5
    else:
        ev_specific = 0.0
    cross = 1.0 if concept_n >= 2 else (0.5 if book_n >= 2 else 0.0)
    cred = round(100 * (0.40 * (1.0 if locatable else 0.0)
                        + 0.30 * ev_specific
                        + 0.30 * cross), 1)
    u = dict(u)
    u["domain"] = "finance" if fin else "non_finance"
    kd, why = kb_domain(u.get("source"), claim, st, WORDLIST_VERSION)
    u["kb_domain"] = kd
    u["wordlist_version"] = WORDLIST_VERSION
    u["domain_reason"] = why
    # 撞词留痕：锚点说金融、来源把它划进宏观研报。只在这类记录上为 true，
    # 用来回答"研报层到底有几条是被放量/量价这类词捞上来的"。
    u["anchor_conflict"] = bool(fin and kd == "macro_research")
    u["anchor_score"] = st["anchor_score"]
    u["locatable"] = locatable
    # 这一层没有 URL：有 http 才算 covered，否则 unverifiable（不是 0 分，是"该形态没有"）
    u["web_coverage"] = "covered" if "http" in claim or "http" in ev else "unverifiable"
    u["credibility"] = cred
    return u


def aggregate(units: list) -> dict:
    n = len(units)
    if not n:
        return {}
    covered = sum(1 for u in units if u["web_coverage"] == "covered")
    loc = sum(1 for u in units if u["locatable"])

    def cred(sub):
        return round(sum(x["credibility"] for x in sub) / len(sub), 1) if sub else None

    by_dom = {}
    for d in ("finance", "non_finance"):
        sub = [u for u in units if u["domain"] == d]
        by_dom[d] = {"n": len(sub), "credibility": cred(sub)}
    by_kb = {}
    for d in ("trading", "macro_research", "off_domain"):
        sub = [u for u in units if u["kb_domain"] == d]
        by_kb[d] = {"n": len(sub), "credibility": cred(sub)}
    research = [u for u in units if u["kb_domain"] == "macro_research"]
    conflict = sum(1 for u in units if u.get("anchor_conflict"))
    by_concept = {}
    for u in units:
        c = (u.get("concept") or "（无概念）").strip() or "（无概念）"
        by_concept.setdefault(c, []).append(u)
    top = sorted(by_concept.items(), key=lambda kv: -len(kv[1]))[:15]
    creds = sorted(u["credibility"] for u in units)
    by_source = {}
    for s in ("书籍", "研报", "策略经典"):
        sub = [u for u in units if u["source"] == s]
        if sub:
            by_source[s] = {"n": len(sub), "credibility": cred(sub),
                            "finance": sum(1 for u in sub if u["domain"] == "finance")}
    return {
        "total": n,
        "wordlist_version": WORDLIST_VERSION,
        "rule_version": RULE_VERSION,
        "web_coverage": {"covered": covered, "unverifiable": n - covered,
                         "rate": round(covered / n, 4)},
        "locatable_rate": round(loc / n, 4),
        "credibility": cred(units),
        "credibility_spread": {"min": creds[0], "p50": creds[len(creds) // 2],
                               "max": creds[-1]},
        "by_domain": by_dom,
        "by_kb_domain": by_kb,
        "research_isolation": {
            "macro_research": len(research),
            "anchor_finance_but_macro": conflict,
            "rule": "SOURCE_DOMAIN_OVERRIDE：研报层按来源定域，不看锚点（d1）",
            "note": "下游筛选交易技术批请用 kb_domain != 'macro_research'，不要用 domain",
        },
        "by_source": by_source,
        "by_concept_top": {k: {"n": len(v), "credibility": cred(v)} for k, v in top},
        "note": "web_coverage.unverifiable = 该层证据形态不含 URL（PDF 页码），非未核实",
    }


def main() -> int:
    units = []
    for label, root in ROOTS:
        if not root.exists():
            continue
        for d in sorted(p for p in root.glob("*") if p.is_dir()):
            ku = d / "knowledge_units.jsonl"
            if not ku.exists():
                continue
            for line in ku.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                try:
                    u = json.loads(line)
                except Exception:  # noqa: BLE001
                    continue
                if not u.get("claim"):
                    continue
                units.append({"source": label, "book": u.get("book") or d.name,
                              "chapter": u.get("chapter", ""),
                              "p1": u.get("page_start"), "p2": u.get("page_end"),
                              "concept": u.get("concept", ""), "claim": u.get("claim", ""),
                              "evidence": u.get("evidence", "")})
    from collections import Counter
    concept_n = Counter((u.get("concept") or "").strip() for u in units)
    book_n = Counter((u.get("book") or "").strip() for u in units)
    units = [enrich(u,
                    concept_n[(u.get("concept") or "").strip()],
                    book_n[(u.get("book") or "").strip()]) for u in units]
    OUT = STATIC / "kb_units_all.json"
    payload = {"version": VERSION,
               "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
               "total": len(units), "metrics": aggregate(units), "units": units}
    existing = None
    if OUT.is_file():
        try:
            existing = json.loads(OUT.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            existing = None
    try:
        backup_then_atomic_write(OUT, payload, validator=lambda parsed: validate_units_payload(parsed, existing))
    except SafeJsonError as exc:
        print(f"写盘失败（保留旧快照）：{exc}", flush=True)
        return 1
    write_macro_manifest(units)
    m = payload["metrics"]
    print(json.dumps({
        "version": VERSION, "wordlist": WORDLIST_VERSION, "total": len(units),
        "by_source": {s: sum(1 for u in units if u["source"] == s) for s in ("书籍", "研报", "策略经典")},
        "finance": m["by_domain"]["finance"]["n"],
        "by_kb_domain": {k: v["n"] for k, v in m["by_kb_domain"].items()},
        "macro_anchor_conflict": m["research_isolation"]["anchor_finance_but_macro"],
        "web_coverage_rate": m["web_coverage"]["rate"],
        "locatable_rate": m["locatable_rate"],
        "credibility": m["credibility"],
    }, ensure_ascii=False), flush=True)
    return 0


def write_macro_manifest(units: list) -> None:
    """把 macro_research 单独出清单：下一批复核直接按这份排除，不用再人工挑。

    CSV 用 utf-8-sig（Excel 直接打开不乱码），一行一单元，可 join 回快照的 book+p1。
    """
    rows = [u for u in units if u["kb_domain"] == "macro_research"]
    if not rows:
        return
    MANIFEST.parent.mkdir(parents=True, exist_ok=True)
    cols = ("source", "book", "chapter", "p1", "p2", "concept",
            "domain", "kb_domain", "anchor_score", "anchor_conflict", "claim_head")
    with MANIFEST.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(cols), extrasaction="ignore")
        w.writeheader()
        for u in rows:
            r = {k: u.get(k, "") for k in cols}
            r["claim_head"] = (u.get("claim") or "")[:120].replace("\n", " ")
            w.writerow(r)
    print(f"→ 研报清单 {len(rows)} 条：{MANIFEST}", flush=True)


if __name__ == "__main__":
    sys.exit(main())
