"""companies 错配残余的独立审计器（2026-12-10 23:xx 老田拍板第 1 项）。

背景
----
2026-12-10 老田授权 7,464 条 companies 错配修正，实际处理 6,427 条
（5,913 cofix 码集合对齐 + 514 D3 分流写入），另 13 条判为保留原值，
残余 1,037 条未处理。上一轮报告称其中「不相交 310 条与已修的 5,913 条同形态，
属已授权范围内漏做，建议按同口径补做」。

本工具对上述结论做**独立重算与实证**，结论与该建议相反，故固化工具以备复核。

★ 三个必须复现的口径陷阱（本工具已逐个踩过并修正）
---------------------------------------------------
1. **「已处理」不能用 jev 字符串变过来判**。cofix 改 companies、D3 改 companies，
   但 D3 的 merge_union 策略产出的是「base ∪ stocks」并集，**不等于** stocks 集合，
   于是这 199 条「jev 变过」却被误判为已对齐 → 残余从 1,037 变成 1,236。
   本工具用两种口径同时算，并显式报告差额来源。
2. **S2 判据不能用 codes_of() 扫标题**。codes_of 对 str 输入先 json.loads，
   失败则 v=[v]，然后把**整条标题的数字字符连成一个串**再取前 6 位：
   "…连续25周…ETF博时(588790)…" → 数字串 "2558879045" → 前 6 位 "255887" ≠ "588790"
   ⇒ S2 静默失效。正确实现是正则独立匹配 (?<!\\d)\\d{6}(?!\\d)。
   本工具内 _title_codes() 用正则实现；已用 wb_co_decision.json 的 6,210 条
   已判条目回测，一致率 100%（修复前 99.44%），证明与原探针口径等价。
3. **备份文件名不等于基线语义**。news.db.cofix.bak-* 与 news.db.d3fix.bak-*
   指向各自那轮动作**之前**的时点，与内容阶段无一一对应。基线必须按内容
   特征（suffix 计数 / D2 十条 bias 状态 / 缺陷登记状态）反推。

核心结论（实测）
----------------
- 错配域 7,464 条 = **6,737 条整标错配（disjoint）** + **727 条部分命中**，
  后者形态为 subset 333 / superset 148 / other 246。
- cofix 当年的判定候选 6,737 条 **100% 是 disjoint** —— 部分命中三类
  （727 条）**从未进入 cofix 的判定域**，因此不存在「漏做」，
  它们是「从未纳入该口径的条目」。
- 老田点名的「不相交 310 条」= 297 条（cofix 已判「companies 侧正确 → 保留」）
  + 13 条（D3 已判 no_evidence_keep → 保留原值）。**这两批本就是判定为保留的**，
  按同口径补做会把对的改错。
- 用 cofix 同口径（主数据 S1/S2）对严格残余 1,236 条重判：
  「该改成 stocks 全集」= **0 条**。

用法
----
    python tools/jev_companies_residual_audit.py
    python tools/jev_companies_residual_audit.py --json-out C:\\Temp\\x.json

只读，不写库。
"""
import argparse
import collections
import json
import re
import sqlite3
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")

sys.path.insert(0, str(Path(__file__).resolve().parent))
from jev_backup_paths import BAK_CO, default_db  # noqa: E402

# ROOT 跟随脚本位置（而非硬编码 C:\aios）⇒ worktree / 分支 / 主工作区三处都能跑
ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DB = default_db()
DEFAULT_BAK = BAK_CO
DECISION_FILE = Path(r"C:\Temp\wb_co_decision.json")
SECMAP_FILE = Path(r"C:\Temp\wb_secmap_full.json")

# 标题中独立出现的 6 位代码（不含粘连数字串）
RE6 = re.compile(r"(?<!\d)\d{6}(?!\d)")


def codes_of(v):
    """原 cofix 口径：兼容 list / json 字符串 / 裸字符串。"""
    out = []
    if v is None:
        return out
    if isinstance(v, str):
        try:
            v = json.loads(v)
        except Exception:
            v = [v]
    if isinstance(v, (list, tuple)):
        for x in v:
            if not isinstance(x, str):
                continue
            s = "".join(ch for ch in x.upper() if ch.isdigit())
            if len(s) >= 6:
                out.append(s[:6])
    return out


def norm_stocks(v):
    seen = []
    for c in codes_of(v):
        if c not in seen:
            seen.append(c)
    return seen


def title_codes(t):
    """标题中独立出现的 6 位代码。**不要用 codes_of 扫标题**（见 docstring 陷阱 2）。"""
    return set(RE6.findall(t or ""))


def jev_obj(raw):
    if not raw:
        return {}
    try:
        o = json.loads(raw)
    except Exception:
        return {}
    return o if isinstance(o, dict) else {}


# ★语义比对：解析后逐键比，忽略镜像字段 model_conf 与 key 顺序。
#   与 tools/jev_semantic_diff.py 同口径（2026-12-11）。
#   单独实现而非 import，是为了让本工具保持「零写库依赖 + 可独立运行」。
MIRROR_KEYS = ("model_conf",)


def sem_equal(a, b):
    """两个 jev 是否语义相等（忽略镜像字段与 key 顺序）。"""
    def norm(raw):
        o = jev_obj(raw)
        for k in MIRROR_KEYS:
            o.pop(k, None)
        return o
    return norm(a) == norm(b)


def load_map(path, cols):
    con = sqlite3.connect("file:%s?mode=ro" % str(path).replace("\\", "/"), uri=True)
    out = {}
    for r in con.execute("SELECT id, %s FROM news" % cols):
        out[r[0]] = r[1]
    con.close()
    return out


def form_of(co_set, want):
    if not co_set or not want:
        return "empty"
    if co_set.isdisjoint(want):
        return "disjoint"
    if co_set < want:
        return "subset"
    if co_set > want:
        return "superset"
    return "other"


def main(argv=None):
    ap = argparse.ArgumentParser(description="companies 错配残余独立审计（只读）")
    ap.add_argument("--db", default=str(DEFAULT_DB))
    ap.add_argument("--backup-co", default=str(DEFAULT_BAK),
                    help="companies 修正前基线（阶段须按内容特征反推，别信文件名）")
    ap.add_argument("--decision", default=str(DECISION_FILE))
    ap.add_argument("--secmap", default=str(SECMAP_FILE))
    ap.add_argument("--json-out", default=None)
    a = ap.parse_args(argv)

    db = Path(a.db)
    bak = Path(a.backup_co)
    for p in (db, bak, Path(a.decision), Path(a.secmap)):
        if not p.exists():
            print("缺少必需文件: %s" % p)
            return 2

    dec = json.loads(Path(a.decision).read_text(encoding="utf-8"))
    sec = json.loads(Path(a.secmap).read_text(encoding="utf-8"))
    name_by_code = sec.get("name", {})

    base = load_map(bak, "jev")
    base_st = load_map(bak, "stocks")
    cur = load_map(db, "jev")
    cur_st = load_map(db, "stocks")
    titles = load_map(db, "title")

    # ── 步骤1：独立推导错配域（基线口径）──
    derive = set()
    for nid, raw in base.items():
        co = jev_obj(raw).get("companies")
        if not co:
            continue
        want = set(norm_stocks(base_st.get(nid)))
        if want and set(codes_of(co)) != want:
            derive.add(nid)

    # ── 步骤2：两种「已处理」口径 ──
    #   ★口径①必须用语义比对，不能用 jev 字符串全等（2026-12-11 修正）：
    #   #467 的 model_conf 回填给 245,173 条追加了 model_conf key，
    #   字符串必变但 companies 等业务字段逐键不变 ⇒ 字符串全等会把它们
    #   全部误判为「已处理」，把残余口径算小（loose 口径 1,037 → 0）。
    #   口径①与验收器 jev_companies_residual_audit_verify.py 必须同口径，
    #   否则 A17「工具输出与独立复算一致」永远不成立。
    changed_all = {n for n in derive if not sem_equal(base[n], cur.get(n))}  # 口径①
    co_aligned = set()                                                    # 口径②
    for n in derive:
        co = jev_obj(cur.get(n)).get("companies")
        if not co:
            continue
        want = set(norm_stocks(base_st.get(n)))
        if want and set(codes_of(co)) == want:
            co_aligned.add(n)

    resid_loose = derive - changed_all     # 老田口径 1,037
    resid_strict = derive - co_aligned     # 严格口径 1,236
    extra199 = resid_strict - resid_loose  # 口径差来源

    # ── 步骤3：候选集比对（证明 cofix 判定域 = 整标错配）──
    decided = {r[0]: r[1] for r in dec["decided"]}
    undecided_ids = set(r[0] for r in dec["undecided"])
    cand = set(decided) | undecided_ids
    cand_form = collections.Counter(
        form_of(set(codes_of(jev_obj(base[n]).get("companies"))),
                set(norm_stocks(base_st.get(n)))) for n in cand)
    derive_form = collections.Counter(
        form_of(set(codes_of(jev_obj(base[n]).get("companies"))),
                set(norm_stocks(base_st.get(n)))) for n in derive)
    outside = derive - cand

    # ── 步骤4：主数据 S1/S2 重判（与 cofix 同口径）──
    def judge(t, codes):
        tc = title_codes(t)
        nm_hit = name_by_code

        def hit(code):
            if code in tc:
                return True
            nm = nm_hit.get(code)
            if nm and nm in t:
                return True
            return False
        return any(hit(c) for c in codes)

    buckets = collections.defaultdict(list)
    side_of = {}
    for nid in sorted(resid_strict):
        co_b = set(codes_of(jev_obj(base.get(nid)).get("companies")))
        want = set(norm_stocks(base_st.get(nid)))
        t = titles.get(nid) or ""
        f = form_of(co_b, want)
        s_hit = judge(t, want) if want else False
        c_hit = judge(t, co_b) if co_b else False
        if s_hit and not c_hit:
            side = "stocks"
        elif c_hit and not s_hit:
            side = "companies"
        elif s_hit and c_hit:
            side = "both"
        else:
            side = "none"
        side_of[nid] = side
        buckets[f].append(nid)

    fixable = sorted(n for n in resid_strict if side_of[n] == "stocks")
    keep = sorted(n for n in resid_strict if side_of[n] == "companies")
    manual = sorted(n for n in resid_strict if side_of[n] in ("both", "none"))

    # ── 步骤5：老田点名的 310 条溯源 ──
    disjoint_loose = [n for n in resid_loose
                      if form_of(set(codes_of(jev_obj(base[n]).get("companies"))),
                                 set(norm_stocks(base_st.get(n)))) == "disjoint"]
    d310_decided = [n for n in disjoint_loose if n in decided and decided[n] == "companies"]
    d310_undecided = [n for n in disjoint_loose if n in undecided_ids]

    print("=== 1. 错配域与两种「已处理」口径 ===")
    print("  错配域(基线独立推导)        : %d" % len(derive))
    print("  口径① jev 字符串变过        : %d  → 残余 %d" % (len(changed_all), len(resid_loose)))
    print("  口径② companies 已对齐stocks: %d  → 残余 %d" % (len(co_aligned), len(resid_strict)))
    print("  口径差额 %d 条（jev 变过但 companies 未对齐）" % len(extra199))
    pat = collections.Counter()
    for n in extra199:
        co_b = set(codes_of(jev_obj(base[n]).get("companies")))
        co_c = set(codes_of(jev_obj(cur.get(n)).get("companies")))
        want = set(norm_stocks(base_st.get(n)))
        if co_c == co_b | want:
            pat["并集(base∪stocks) = D3 merge_union 产物"] += 1
        elif want <= co_c:
            pat["stocks⊆当前(其他)"] += 1
        else:
            pat["其它"] += 1
    for k, v in pat.most_common():
        print("     %-38s %d" % (k, v))

    print("")
    print("=== 2. cofix 判定域 vs 错配域（证明「漏做」不成立）===")
    print("  cofix 候选 %d 条形态分布 : %s" % (len(cand), dict(cand_form)))
    print("  错配域 %d 条形态分布      : %s" % (len(derive), dict(derive_form)))
    outside_form = collections.Counter(
        form_of(set(codes_of(jev_obj(base[n]).get("companies"))),
                set(norm_stocks(base_st.get(n)))) for n in outside)
    print("  域外(从未入判定域) %d 条形态: %s" % (len(outside), dict(outside_form)))
    print("  ★ 候选集是否 100%% 为整标错配(disjoint): %s" % (set(cand_form) == {"disjoint"}))
    print("  ★ 域外集合是否恰等于 non-disjoint 全集: %s" % (
        outside == set(n for n in derive
                       if form_of(set(codes_of(jev_obj(base[n]).get("companies"))),
                                  set(norm_stocks(base_st.get(n)))) != "disjoint")))

    print("")
    print("=== 3. 严格残余 %d 条：形态 × 主数据 S1/S2 判定 ===" % len(resid_strict))
    print("  %-10s %8s %10s %6s %6s %8s" % ("形态", "stocks", "companies", "both", "none", "合计"))
    for f in ("disjoint", "subset", "superset", "other", "empty"):
        rows = buckets.get(f, [])
        c = collections.Counter(side_of[n] for n in rows)
        print("  %-10s %8d %10d %6d %6d %8d" % (
            f, c["stocks"], c["companies"], c["both"], c["none"], len(rows)))
    print("  %-10s %8d %10d %6d %6d %8d" % (
        "合计", len(fixable), len(keep), len(manual) - 0,
        len([n for n in resid_strict if side_of[n] == "none"]), len(resid_strict)))

    print("")
    print("=== 4. 可执行性裁决（按 cofix 同口径）===")
    print("  可改（判 stocks 侧正确，应替换为 stocks 码集合）: %d" % len(fixable))
    print("  可保留（判 companies 侧正确，保持原值）        : %d" % len(keep))
    print("  需人工（both/none）                            : %d" % len(manual))
    print("  ★ 若按「同口径补做」，实际应写库的条数 = %d" % len(fixable))

    print("")
    print("=== 5. 老田点名的「不相交 310 条」溯源 ===")
    print("  老田口径残余中的 disjoint 条数 : %d" % len(disjoint_loose))
    print("    ├─ cofix 已判 companies 侧正确(保留) : %d" % len(d310_decided))
    print("    └─ D3 已判 no_evidence_keep(保留原值) : %d" % len(d310_undecided))
    print("  ★ 两者都是「已判定为保留」的条目，按同口径补做会把对的改错")

    if a.json_out:
        out = {
            "derive": sorted(derive),
            "resid_loose_1037": sorted(resid_loose),
            "resid_strict_1236": sorted(resid_strict),
            "extra199": sorted(extra199),
            "buckets": {k: v for k, v in buckets.items()},
            "side_of": side_of,
            "fixable": fixable,
            "keep": keep,
            "manual": manual,
            "outside_candidates": sorted(outside),
            "disjoint_loose": sorted(disjoint_loose),
            "d310_decided_keep": sorted(d310_decided),
            "d310_undecided_keep": sorted(d310_undecided),
        }
        Path(a.json_out).write_text(
            json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
        print("")
        print("JSON 落盘: %s" % a.json_out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
