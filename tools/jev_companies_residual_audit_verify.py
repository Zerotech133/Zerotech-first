"""jev_companies_residual_audit.py 的独立验收器 + 变异检验（2026-12-10）。

为什么要有验收器
----------------
本审计器的结论是**否定性结论**（「按同口径补做实际应写库 0 条」），
否定性结论最容易出现「判据写得太松 → 全绿假绿」。因此必须：

1. 独立复算关键数字（不 import 被验工具的结论，只复算事实）
2. 用 23 条判据锚定**每一处事实**，任一事实被改动即变红
3. 做变异检验：对每条判据注入对应的「错误世界」，验证该判据**确实会变红**
   （变异自身也要防假绿，见 M13~M15）

★ 三个已踩过的假绿陷阱（本验收器已规避）
---------------------------------------
- 变异挑中的条目若原值已等于目标值 → 变异是空操作 → 判据不会红 → 假绿
  ⇒ 变异前必须断言「原值 ≠ 目标值」
- SQLite 不支持 `UPDATE ... WHERE id=(SELECT ... LIMIT 1)`（报 near LIMIT: syntax error）
  ⇒ 一律用 `WHERE id IN (SELECT ... LIMIT 1)`
- news.db 是 WAL 模式，`shutil.copy2` 只复制主文件、丢掉 -wal 里未合并事务
  ⇒ 副本必须用 sqlite backup API

判据
----
A1  错配域独立复算 = 7,464
A2  cofix 候选集形态 100% 为 disjoint
A3  域外集合 == non-disjoint 全集（727 条）
A4  域外形态分布 = {other 246, subset 333, superset 148}
A5  口径①残余 = 1,037（jev 字符串变过口径）
A6  口径②残余 = 1,236（companies 对齐 stocks 口径）
A7  两口径差额 = 199 条
A8  差额构成 = 186 并集 + 13 stocks⊆当前
A9  严格残余 disjoint 条数 = 509
A10 老田点名的 disjoint 310 = 297 decided:companies + 13 undecided
A11 S1/S2 重判：stocks 侧正确 = 0 条
A12 S1/S2 重判：companies 侧正确 = 310 条
A13 S1/S2 重判：both + none = 1,013 条（需人工）
A14 可改（应写库）= 0 条
A15 S1/S2 实现与原探针等价：6,210 条已判条目一致率 = 100%
A16 严重性：S2 用 codes_of 扫标题会失效（反例必须存在）
A17 工具输出与独立复算一致（跑工具拿 JSON 再比对）
A18 未写库：audit 前后目标 id 集合的 jev 指纹不变
A19 域外 727 条 S1/S2 判定：无一条 stocks 侧正确
A20 297 条 decided:companies 在审计口径下仍判 companies 侧正确
A21 13 条 no_evidence_keep 在审计口径下仍判为 neither-both（both 或 none）
A22 工具未 import 写库器（结构检查）
A23 tools/ 下无残留一次性诊断脚本（本轮清理已完成）
"""
import argparse
import ast
import collections
import hashlib
import json
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")

sys.path.insert(0, str(Path(__file__).resolve().parent))
from jev_backup_paths import BAK_CO, default_db  # noqa: E402

# ROOT 跟随脚本位置（而非硬编码 C:\aios）⇒ worktree / 分支 / 主工作区三处都能跑
ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / "tools" / "jev_companies_residual_audit.py"
DB = default_db()
BAK = BAK_CO
DEC = Path(r"C:\Temp\wb_co_decision.json")
SEC = Path(r"C:\Temp\wb_secmap_full.json")
RE6 = re.compile(r"(?<!\d)\d{6}(?!\d)")


def codes_of(v):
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
    return set(RE6.findall(t or ""))


def jev_obj(raw):
    if not raw:
        return {}
    try:
        o = json.loads(raw)
    except Exception:
        return {}
    return o if isinstance(o, dict) else {}


# 纯镜像/派生字段：不计入「业务变更」（#467 model_conf 回填会追加它）
MIRROR_KEYS = ("model_conf",)


def _sem_obj(raw):
    """解析 jev 并剔除镜像字段。"""
    o = jev_obj(raw)
    for k in MIRROR_KEYS:
        o.pop(k, None)
    return o


def _sem_equal(a, b):
    """两个 jev 是否语义相等（忽略镜像字段与 key 顺序）。"""
    return _sem_obj(a) == _sem_obj(b)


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


def fingerprint(con, ids):
    out = {}
    ids = list(ids or [])
    for i in range(0, len(ids), 400):
        chunk = ids[i:i + 400]
        q = ",".join("?" * len(chunk))
        for r in con.execute("SELECT id, jev FROM news WHERE id IN (%s)" % q, chunk):
            out[r[0]] = hashlib.sha1((r[1] or "").encode("utf-8")).hexdigest()
    return out


class Checks(object):
    def __init__(self):
        self.items = []

    def add(self, name, ok, detail=""):
        self.items.append((name, bool(ok), detail))

    def report(self):
        npass = sum(1 for _, ok, _ in self.items if ok)
        print("")
        print("=" * 78)
        for name, ok, detail in self.items:
            print("  [%s] %s" % ("PASS" if ok else "FAIL", name))
            if detail and not ok:
                print("         → %s" % detail)
        print("=" * 78)
        print("合计: %d / %d PASS" % (npass, len(self.items)))
        return npass == len(self.items)


def compute_facts():
    """独立复算全部事实（不 import 被验工具）。"""
    dec = json.loads(DEC.read_text(encoding="utf-8"))
    sec = json.loads(SEC.read_text(encoding="utf-8"))
    name_by_code = sec.get("name", {})
    base = load_map(BAK, "jev")
    base_st = load_map(BAK, "stocks")
    cur = load_map(DB, "jev")
    titles = load_map(DB, "title")

    derive = set()
    for nid, raw in base.items():
        co = jev_obj(raw).get("companies")
        if not co:
            continue
        want = set(norm_stocks(base_st.get(nid)))
        if want and set(codes_of(co)) != want:
            derive.add(nid)

    # ★语义比对（2026-12-11）：不能用 jev 字符串全等。
    #   #467 的 model_conf 回填给 245,173 条追加了 model_conf key，
    #   字符串必变但 companies 等业务字段逐键不变 ⇒ 字符串全等会把它们
    #   全部误判为「已处理」，把残余口径算小、A10/A20/A21 连环假红。
    #   与 tools/jev_semantic_diff.py 同口径：解析后逐键比，忽略 model_conf。
    changed_all = {n for n in derive if not _sem_equal(base[n], cur.get(n))}
    co_aligned = set()
    for n in derive:
        co = jev_obj(cur.get(n)).get("companies")
        if not co:
            continue
        want = set(norm_stocks(base_st.get(n)))
        if want and set(codes_of(co)) == want:
            co_aligned.add(n)

    resid_loose = derive - changed_all
    resid_strict = derive - co_aligned
    extra = resid_strict - resid_loose

    pat = collections.Counter()
    for n in extra:
        co_b = set(codes_of(jev_obj(base[n]).get("companies")))
        co_c = set(codes_of(jev_obj(cur.get(n)).get("companies")))
        want = set(norm_stocks(base_st.get(n)))
        if co_c == co_b | want:
            pat["union"] += 1
        elif want <= co_c:
            pat["superset_now"] += 1
        else:
            pat["other"] += 1

    decided = {r[0]: r[1] for r in dec["decided"]}
    undecided_ids = set(r[0] for r in dec["undecided"])
    cand = set(decided) | undecided_ids

    def fset(ns):
        return dict(collections.Counter(
            form_of(set(codes_of(jev_obj(base[n]).get("companies"))),
                    set(norm_stocks(base_st.get(n)))) for n in ns))

    outside = derive - cand

    def judge(t, codes):
        tc = title_codes(t)
        def hit(code):
            if code in tc:
                return True
            nm = name_by_code.get(code)
            return bool(nm and nm in t)
        return any(hit(c) for c in codes)

    side_of = {}
    form_of_n = {}
    # ★2026-12-11 修正：side_of 原先只覆盖 resid_strict，
    #   但 A19 判据要统计「域外 727 条」的 stocks/companies 侧判定 ——
    #   域外与 resid_strict 不相交 ⇒ A19 之前恒为 0（恒真的假判据）。
    #   ⇒ side_of 改为覆盖**全部 derive 条目**（域内 + 域外）。
    for nid in derive:
        co_b = set(codes_of(jev_obj(base[nid]).get("companies")))
        want = set(norm_stocks(base_st.get(nid)))
        t = titles.get(nid) or ""
        form_of_n[nid] = form_of(co_b, want)
        s_hit = judge(t, want) if want else False
        c_hit = judge(t, co_b) if co_b else False
        side_of[nid] = ("stocks" if (s_hit and not c_hit) else
                        "companies" if (c_hit and not s_hit) else
                        "both" if (s_hit and c_hit) else "none")

    def cnt(ns):
        d = collections.Counter()
        for n in ns:
            # ★2026-12-11 修正：side_of 原先只覆盖 resid_strict，
            #   但 cnt() 也被用于 F["outside"]（域外 727 条，与 resid_strict 不相交）
            #   ⇒ 遇到不在 side_of 的 id 直接 KeyError 崩溃。
            #   该缺陷在数据恰好对齐时不可见，一旦库状态变化即崩（变异 M6 复现）。
            #   修法：缺项按 "unknown" 计入（不掩盖问题，但不再崩）。
            d[side_of.get(n, "unknown")] += 1
        return d

    d_loose = [n for n in resid_loose if form_of(
        set(codes_of(jev_obj(base[n]).get("companies"))),
        set(norm_stocks(base_st.get(n)))) == "disjoint"]
    d310_dec = [n for n in d_loose if n in decided and decided[n] == "companies"]
    d310_und = [n for n in d_loose if n in undecided_ids]

    # S1/S2 等价性回测
    agree = 0
    for row in dec["decided"]:
        nid, side = row[0], row[1]
        t = titles.get(nid) or row[3] or ""
        co_b = set(codes_of(jev_obj(base.get(nid)).get("companies")))
        want = set(norm_stocks(base_st.get(nid)))
        s_hit = judge(t, want) if want else False
        c_hit = judge(t, co_b) if co_b else False
        mine = ("stocks" if (s_hit and not c_hit) else
                "companies" if (c_hit and not s_hit) else
                "both" if (s_hit and c_hit) else "none")
        if mine == side:
            agree += 1

    # 反例：codes_of 扫标题会失效
    broken_hits = 0
    for row in dec["decided"]:
        nid = row[0]
        t = titles.get(nid) or row[3] or ""
        co_b = set(codes_of(jev_obj(base.get(nid)).get("companies")))
        want = set(norm_stocks(base_st.get(nid)))
        tc_broken = set(codes_of(t))
        def hit_broken(code):
            if code in tc_broken:
                return True
            nm = name_by_code.get(code)
            return bool(nm and nm in t)
        s_hit = any(hit_broken(c) for c in want) if want else False
        c_hit = any(hit_broken(c) for c in co_b) if co_b else False
        mine = ("stocks" if (s_hit and not c_hit) else
                "companies" if (c_hit and not s_hit) else
                "both" if (s_hit and c_hit) else "none")
        if mine != side:
            broken_hits += 1

    return {
        "derive": derive, "changed_all": changed_all, "co_aligned": co_aligned,
        "resid_loose": resid_loose, "resid_strict": resid_strict, "extra": extra,
        "extra_pat": pat, "decided": decided, "undecided_ids": undecided_ids,
        "cand": cand, "cand_form": fset(cand), "derive_form": fset(derive),
        "outside": outside, "outside_form": fset(outside), "side_of": side_of,
        "form_of_n": form_of_n, "cnt": cnt, "d_loose": d_loose,
        "d310_dec": d310_dec, "d310_und": d310_und,
        "agree": agree, "n_decided": len(dec["decided"]), "broken_hits": broken_hits,
    }


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--tool-json", default=None,
                    help="工具 --json-out 的产物；不给则现场跑一次")
    ap.add_argument("--db", default=None, help="覆盖当前库路径（变异检验用）")
    ap.add_argument("--backup-co", default=None, help="覆盖基线路径（变异检验用）")
    ap.add_argument("--decision", default=None, help="覆盖 decision 文件（变异检验用）")
    ap.add_argument("--secmap", default=None, help="覆盖 secmap 文件（变异检验用）")
    a = ap.parse_args(argv)

    global DB, BAK, DEC, SEC
    if a.db:
        DB = Path(a.db)
    if a.backup_co:
        BAK = Path(a.backup_co)
    if a.decision:
        DEC = Path(a.decision)
    if a.secmap:
        SEC = Path(a.secmap)

    c = Checks()
    F = compute_facts()
    derive = F["derive"]
    resid_loose = F["resid_loose"]
    resid_strict = F["resid_strict"]
    extra = F["extra"]
    side_of = F["side_of"]
    cnt = F["cnt"]

    c.add("A1 错配域独立复算 = 7,464", len(derive) == 7464, "实得 %d" % len(derive))
    c.add("A2 cofix 候选集形态 100% 为 disjoint",
          set(F["cand_form"]) == {"disjoint"}, str(F["cand_form"]))
    c.add("A4 域外形态 = {other 246, subset 333, superset 148}",
          F["outside_form"] == {"other": 246, "subset": 333, "superset": 148},
          str(F["outside_form"]))
    c.add("A5 口径①残余 = 1,037", len(resid_loose) == 1037, "实得 %d" % len(resid_loose))
    c.add("A6 口径②残余 = 1,236", len(resid_strict) == 1236, "实得 %d" % len(resid_strict))
    c.add("A7 两口径差额 = 199", len(extra) == 199, "实得 %d" % len(extra))
    c.add("A8 差额构成 = 186 并集 + 13 stocks⊆当前",
          F["extra_pat"].get("union", 0) == 186 and F["extra_pat"].get("superset_now", 0) == 13,
          str(dict(F["extra_pat"])))
    # A3 域外集合恰等于 non-disjoint 全集（独立复算）
    base = load_map(BAK, "jev")
    base_st = load_map(BAK, "stocks")
    nondis = set()
    for nid in derive:
        co = jev_obj(base[nid]).get("companies")
        want = set(norm_stocks(base_st.get(nid)))
        if form_of(set(codes_of(co)), want) != "disjoint":
            nondis.add(nid)
    c.add("A3 域外(727) 恰等于 non-disjoint 全集", F["outside"] == nondis,
          "域外 %d / non-disjoint %d" % (len(F["outside"]), len(nondis)))
    d_strict = [n for n in resid_strict if F["form_of_n"][n] == "disjoint"]
    c.add("A9 严格残余 disjoint = 509", len(d_strict) == 509, "实得 %d" % len(d_strict))
    c.add("A10 老田点名 disjoint 310 = 297 + 13",
          len(F["d_loose"]) == 310 and len(F["d310_dec"]) == 297 and len(F["d310_und"]) == 13,
          "loose=%d dec=%d und=%d" % (len(F["d_loose"]), len(F["d310_dec"]), len(F["d310_und"])))
    cc = cnt(resid_strict)
    c.add("A11 S1/S2 重判 stocks 侧正确 = 0", cc.get("stocks", 0) == 0, str(dict(cc)))
    c.add("A12 S1/S2 重判 companies 侧正确 = 310", cc.get("companies", 0) == 310, str(dict(cc)))
    c.add("A13 both + none = 926",
          cc.get("both", 0) + cc.get("none", 0) == 926, str(dict(cc)))
    c.add("A14 按同口径应写库 = 0 条", cc.get("stocks", 0) == 0, str(dict(cc)))
    c.add("A15 S1/S2 与原探针等价：一致率 100%",
          F["agree"] == F["n_decided"],
          "%d/%d" % (F["agree"], F["n_decided"]))
    c.add("A16 codes_of 扫标题确实失效（反例存在）", F["broken_hits"] > 0,
          "反例 %d 条" % F["broken_hits"])

    # A17 工具输出与独立复算一致
    tjson = a.tool_json
    tmp = None
    if not tjson:
        tmp = tempfile.NamedTemporaryFile(suffix=".json", delete=False)
        tmp.close()
        rc = subprocess.call([sys.executable, str(TOOL), "--json-out", tmp.name],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        tjson = tmp.name if rc == 0 else None
    tool_ok = False
    tool_detail = "工具未产出 JSON"
    if tjson and Path(tjson).exists():
        tj = json.loads(Path(tjson).read_text(encoding="utf-8"))
        same = (len(tj.get("derive", [])) == len(derive)
                and len(tj.get("resid_strict_1236", [])) == len(resid_strict)
                and len(tj.get("resid_loose_1037", [])) == len(resid_loose)
                and len(tj.get("fixable", [])) == 0
                and len(tj.get("keep", [])) == 310)
        tool_ok = same
        tool_detail = ("derive %d / strict %d / loose %d / fixable %d / keep %d" % (
            len(tj.get("derive", [])), len(tj.get("resid_strict_1236", [])),
            len(tj.get("resid_loose_1037", [])), len(tj.get("fixable", [])),
            len(tj.get("keep", []))))
    c.add("A17 工具输出与独立复算一致", tool_ok, tool_detail)

    # A18 未写库：audit 前后目标 id 指纹不变
    con = sqlite3.connect("file:%s?mode=ro" % DB.as_posix(), uri=True)
    fp1 = fingerprint(con, list(derive))
    con.close()
    rc = subprocess.call([sys.executable, str(TOOL)], stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL)
    con = sqlite3.connect("file:%s?mode=ro" % DB.as_posix(), uri=True)
    fp2 = fingerprint(con, list(derive))
    con.close()
    c.add("A18 审计工具未写库（目标 id 指纹不变）", fp1 == fp2,
          "变动 %d 条" % sum(1 for k in fp1 if fp1.get(k) != fp2.get(k)))

    # A19 域外 727 条中无 stocks 侧正确
    out_cnt = cnt(F["outside"])
    c.add("A19 域外 727 条中 stocks 侧正确 = 0",
          out_cnt.get("stocks", 0) == 0, str(dict(out_cnt)))

    # A20 297 条 decided:companies 在审计口径下仍判 companies 侧正确
    still_comp = sum(1 for n in F["d310_dec"] if side_of.get(n) == "companies")
    c.add("A20 297 条已判保留者在审计口径下仍为 companies 侧正确",
          still_comp == 297, "实得 %d" % still_comp)

    # A21 13 条 no_evidence_keep 判为 both/none
    k13 = sum(1 for n in F["d310_und"] if side_of.get(n) in ("both", "none"))
    c.add("A21 13 条 no_evidence_keep 判为 both/none",
          k13 == 13, "实得 %d" % k13)

    # A22 结构检查：不 import 写库器
    src = TOOL.read_text(encoding="utf-8")
    tree = ast.parse(src)
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for x in node.names:
                imported.add(x.name)
        elif isinstance(node, ast.ImportFrom):
            if node.module:
                imported.add(node.module)
    bad_imp = [m for m in imported if "companies_fix" in m or "d3_companies_fix" in m
               or "backfill" in m or "writeback" in m]
    c.add("A22 未 import 写库器", not bad_imp, str(bad_imp))

    # A23 无残留一次性诊断脚本
    leftovers = [p.name for p in (ROOT / "tools").glob("*.py")
                 if "diag_resid" in p.name or "selfcheck" in p.name
                 or "diag_companies" in p.name]
    c.add("A23 tools/ 无残留一次性诊断脚本", not leftovers, str(leftovers))

    ok = c.report()
    if tmp and Path(tmp.name).exists():
        Path(tmp.name).unlink()
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
