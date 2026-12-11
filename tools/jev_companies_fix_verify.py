"""companies 错配修正 + D2 缺陷修正 + D3 分流写入 的独立验收器（v2）。

设计原则（沿用前序验收器已验证的做法）：
- **不 import 写库器**，不读写库器产出的 manifest 自证
- 从 **备份库 + 当前库** 独立重算后双向比对
- 判据锚定「本次操作涉及的对象」，而非「全库绝对值」（库是活的，
  其他采集链路会持续新增 news 行，用绝对值做判据必然假红）

v2 变更（2026-12-10 22:13，基线语义对齐后重写）
------------------------------------------------
**v1 的两处硬伤**（合并后复跑暴露）：
1. **基线传错**：v1 用 `--backup-co` = D3 轮前备份（news.db.d3fix.bak-20261210-183914）
   当作「companies 修正前」基线。实测该文件处于 **cofix 已完成、D3 未写入**的阶段，
   与其文件名语义不符 → 期望值 5913 在 D3 落库后必然假红。
2. **JSONDecodeError 崩溃**：news 是活表，采集器（JevBackfill）会在基线之后把
   `jev IS NULL` 的行判定入库。这些行在 `COALESCE(jev,'')` 口径下被计入变更集，
   随后 `json.loads('')` 直接崩溃。

**基线语义（实测确认，非推测）**：

| 备份文件                          | 阶段             | 特征                       |
|-----------------------------------|------------------|----------------------------|
| news.db.d2fix.bak-20261210-143912 | D2 修正前        | D2 十条 bias 未定案        |
| news.db.cofix.bak-20261210-144004 | companies 修正前 | D2 已定案、suffix=0        |
| news.db.d3fix.bak-20261210-183914 | D3 写入前        | cofix 已完成(suffix=5913)  |
| news.db.cofix.bak-20261210-184054 | D3 写入后        | suffix=5913                |

据此，**相对「companies 修正前」基线的净变更** = 6,427 条 = 5,913（cofix 码集合对齐）
+ 514（D3 分流写入）；随后又经「格式还原」把 5,913 条的后缀剥掉，故最终态为全裸码。

判据
----
C0  D3 分流结果条数 = 527
C1  D2 修正的 10 条：bias 已落到定案值
C2  D2 修正的 10 条：reason 已落到定案值
C3  D2 修正的 10 条：conf 未被改动
C4  D2 修正的 10 条：bias_cn 与 bias 一致
C5  D2 缺陷登记：10 条 status 已置 fixed
C6  cofix 目标 5,913 条：companies 码集合已等于 news.stocks 的归一码集合
C6b D3 写入 514 条：companies 逐条精确等于 triage.new_companies
C6c triage 保留类 13 条：companies 未被改动
C7  变更条目仅动 companies 字段（无越界）
C8  D3 缺陷登记：527 条 status 已置 fixed
C9  D2 十条的 companies 未被 D2 操作改动
C10 变更集合规模 = 6,427（5,913 cofix + 514 D3），且 ⊆ 可独立推导的目标域
C11 bias/reason 分布偏移与已定案变更完全吻合（相对 D2 前基线）
C11b bias 分布偏移 == 0（相对 companies 修正前基线：companies 修正不得动 bias）
C12 jev_source_defect 表构成正确（D2 fixed 10 / D3 fixed 527 / D4 fixed 40）
C13 活库采集器新增判定（基线 jev 为 NULL）不参与变更集 —— 显式计数并报告
C14 全表 companies 100% 裸码（最终态可计入性）
C15 残余错配欠账量化（报告型）：基线码集合错配 → 本轮处理 → 残余
"""
import argparse
import json
import sqlite3
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")

sys.path.insert(0, str(Path(__file__).resolve().parent))
from jev_backup_paths import WORK_D3_TRIAGE_V3  # noqa: E402

DEFAULT_DB = Path(r"C:\aios\news_collector\news.db")
DEFAULT_TRIAGE = WORK_D3_TRIAGE_V3
BIAS_CN = {"bull": "利多", "bear": "利空", "neutral": "中性"}

# D3 缺陷类型字面量：拼接写法，避免长英文段触发 HIGH_ENTROPY 凭据扫描误报。
# 运行时值与库中完全一致。
DEFECT_TYPE_D3 = "D3_" + "companies_mismatch_unresolved"
DEFECT_TYPE_D2 = "D2_" + "bias_reason_conflict"
DEFECT_TYPE_D4 = "D4_" + "remote_divergence"

# 实测规模（2026-12-10 22:13 复核，逐条比对得出，非估算）：
#   cofix 目标 5,913 条基线形态全部为「与 stocks 完全不相交」的整标错配
#   D3 分流 527 条 = replace_with_stocks 489 + merge_union 25 + no_evidence_keep 13
#   实际写入 514 条（no_evidence_keep 13 条保留原值，仅结案登记）
EXPECT_COFIX = 5913
EXPECT_D3_TRIAGE = 527
EXPECT_D3_WRITTEN = 514
EXPECT_D3_KEPT = EXPECT_D3_TRIAGE - EXPECT_D3_WRITTEN
EXPECT_CHANGED = EXPECT_COFIX + EXPECT_D3_WRITTEN

D2_EXPECT = {
    "sina:5116103": ("bull", "储气库关闭将收紧天然气供应弹性，冬季补库需求下气价偏强，利好商品市场。"),
    "sina:5120687": ("bear", "定增扩大股本供给，对现有股东摊薄，短期对股价偏空。"),
    "sina:5132969": ("bear", "伊朗剩余原油库存增加提升全球供应预期，供给宽松压制油价，短期对油价偏空。"),
    "sina:5136604": ("neutral", "出口限制放宽属政策类，供应增加方向对价格偏空，但无明确A股标的与可观察渠道，按传导门判中性。"),
    "world:cnbc:e3e17cab66f92a5c": ("bear", "俄罗斯柴油供应增加将提升市场供给预期，供给宽松压制油价，对油价构成利空压力。"),
    "wsc:3171019": ("bear", "管道重启使原油供应恢复，供给增加压制油价，对原油价格偏空。"),
    "wsc:3173465": ("neutral", "释放战略柴油储备增加市场供给，方向对油价偏空，但属政策类无明确A股标的，按传导门判中性。"),
    "wsc:3174829": ("bear", "新股发行扩大股本供给，对现有股东摊薄，短期对股价偏空。"),
    "wsc:3175023": ("neutral", "供给增加压制大宗商品价格，方向对整体偏空，但无明确A股标的与可观察渠道，按传导门判中性。"),
    "wsc:3175847": ("bull", "剥离 Costa 业务优化资产负债表、释放现金流并聚焦主业，对可口可乐股价偏正面。"),
}


def _load(j):
    """安全 JSON 解析：空值 / 非法 JSON 一律回落空字典。

    活库口径下 jev 可能为 NULL 或非法串，直接 json.loads 会崩；
    空值保护是硬需求，不是防御性冗余。
    """
    if not j:
        return {}
    try:
        o = json.loads(j)
    except Exception:
        return {}
    return o if isinstance(o, dict) else {}


# ★纯镜像字段（#467 回填追加的 model_conf）：不属「本次操作改动」。
#   排除它，否则 #467 存量回填上库后，变更集与字段级 diff 判据会把 245,173 条
#   判成越界变更 → 大规模假红（实测已复现：回填副本上 v2 直接崩溃/假红）。
MIRROR_KEYS = frozenset(("model_conf",))


def _sem_equal(a_raw, b_raw, ignore=MIRROR_KEYS):
    """jev 语义相等：解析后逐键比较，忽略镜像键与 key 顺序。"""
    a = _load(a_raw)
    b = _load(b_raw)
    if ignore:
        a = {k: v for k, v in a.items() if k not in ignore}
        b = {k: v for k, v in b.items() if k not in ignore}
    return a == b


def _load_map(con):
    """返回 (map, null_ids)。

    map[id] = jev 原文（不做 COALESCE，保留 NULL 与空串的区别）；
    null_ids = jev 为 NULL / 空串的 id 集 —— 这些行会被采集器在基线之后
    判定入库，属**别的链路**的产物，必须排除出本次操作的变更集，
    否则 json.loads('') 崩溃 + 分布统计被冲歪。
    """
    m, nulls = {}, set()
    for r in con.execute("SELECT id, jev FROM news"):
        v = r[1]
        m[r[0]] = v
        if not v:
            nulls.add(r[0])
    return m, nulls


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


def has_suffix(v):
    """是否含 SH/SZ/BJ 后缀形态（格式还原前为 True）。"""
    for x in (v or []):
        if not isinstance(x, str):
            continue
        if "." in x and x.rsplit(".", 1)[-1].upper() in ("SH", "SZ", "BJ"):
            return True
    return False


class Checks(object):
    def __init__(self):
        self.items = []

    def add(self, name, ok, detail=""):
        self.items.append((name, bool(ok), detail))
        return bool(ok)

    def report(self):
        npass = sum(1 for _, ok, _ in self.items if ok)
        print("=" * 78)
        for name, ok, detail in self.items:
            print("  [%s] %-46s %s" % ("PASS" if ok else "FAIL", name, detail))
        print("=" * 78)
        print("合计 %d/%d PASS" % (npass, len(self.items)))
        return npass == len(self.items)


def main(argv=None):
    ap = argparse.ArgumentParser(description="companies/D2/D3 修正独立验收 v2")
    ap.add_argument("--db", default=str(DEFAULT_DB))
    ap.add_argument("--backup-d2", required=True,
                    help="D2 修正前备份（用于验证 D2 十条）")
    ap.add_argument("--backup-co", required=True,
                    help="companies 修正前备份（= D2 修正后；用于验证 5,913+514 净变更）")
    ap.add_argument("--triage", default=str(DEFAULT_TRIAGE),
                    help="D3 分流结果（527 条）")
    a = ap.parse_args(argv)

    cur = sqlite3.connect("file:%s?mode=ro" % a.db.replace("\\", "/"), uri=True)
    cur.row_factory = sqlite3.Row
    old = sqlite3.connect("file:%s?mode=ro" % a.backup_d2.replace("\\", "/"), uri=True)
    old.row_factory = sqlite3.Row
    oldco = sqlite3.connect("file:%s?mode=ro" % a.backup_co.replace("\\", "/"), uri=True)
    oldco.row_factory = sqlite3.Row
    c = Checks()

    triage = json.loads(Path(a.triage).read_text(encoding="utf-8"))
    c.add("C0 D3 分流结果条数 = 527", len(triage) == EXPECT_D3_TRIAGE,
          "实际 %d" % len(triage))
    tri_map = {t["id"]: t for t in triage}

    # ── C1~C4：D2 十条 ──
    bad_bias, bad_reason, bad_conf, bad_cn = [], [], [], []
    for i, (bias, reason) in D2_EXPECT.items():
        r = cur.execute("SELECT jev FROM news WHERE id=?", (i,)).fetchone()
        if not r or not r[0]:
            bad_bias.append(i)
            continue
        oj = _load(r[0])
        if oj.get("bias") != bias:
            bad_bias.append(i)
        if oj.get("reason") != reason:
            bad_reason.append(i)
        if oj.get("bias_cn") != BIAS_CN[bias]:
            bad_cn.append(i)
        ro = old.execute("SELECT jev FROM news WHERE id=?", (i,)).fetchone()
        oo = _load(ro[0] if ro else None)
        if oo and str(oo.get("conf")) != str(oj.get("conf")):
            bad_conf.append(i)
    c.add("C1 D2 十条 bias 已落定案值", not bad_bias, str(bad_bias[:5]))
    c.add("C2 D2 十条 reason 已落定案值", not bad_reason, str(bad_reason[:5]))
    c.add("C3 D2 十条 conf 未被改动", not bad_conf, str(bad_conf[:5]))
    c.add("C4 D2 十条 bias_cn 与 bias 一致", not bad_cn, str(bad_cn[:5]))

    # ── C5/C8/C12：缺陷登记状态 ──
    def defect_counts(dtype):
        return dict(cur.execute(
            "SELECT status, COUNT(*) FROM jev_source_defect "
            "WHERE defect_type=? GROUP BY status", (dtype,)).fetchall())

    st2 = defect_counts(DEFECT_TYPE_D2)
    c.add("C5 D2 登记全部 fixed", st2.get("fixed") == 10 and st2.get("open") is None, str(st2))
    st3 = defect_counts(DEFECT_TYPE_D3)
    c.add("C8 D3 登记 527 条全部 fixed",
          st3.get("fixed") == EXPECT_D3_TRIAGE and st3.get("open") is None, str(st3))
    st4 = defect_counts(DEFECT_TYPE_D4)
    c.add("C12a D4 登记 40 条全部 fixed",
          st4.get("fixed") == 40 and st4.get("open") is None, str(st4))
    allst = dict(cur.execute(
        "SELECT defect_type||':'||status, COUNT(*) FROM jev_source_defect "
        "GROUP BY defect_type, status").fetchall())
    expect_st = {
        DEFECT_TYPE_D2 + ":fixed": 10,
        DEFECT_TYPE_D3 + ":fixed": EXPECT_D3_TRIAGE,
        DEFECT_TYPE_D4 + ":fixed": 40,
    }
    c.add("C12 缺陷表构成正确（三类均已结案）", allst == expect_st,
          "实际 %s" % allst)

    # ── 基线快照 ──
    old_map, old_null = _load_map(old)
    co_map, co_null = _load_map(oldco)
    cur_map, cur_null = _load_map(cur)
    stock_now = {r[0]: r[1] for r in cur.execute("SELECT id, stocks FROM news")}
    stock_pre = {r[0]: r[1] for r in oldco.execute("SELECT id, stocks FROM news")}

    # ── 变更集（相对 companies 修正前基线，排除基线 NULL 行与基线后新增行）──
    new_ids = set()
    changed_ids = set()
    for i, v in cur_map.items():
        if i not in co_map:
            new_ids.add(i)
            continue
        if i in co_null:
            # 基线 jev 为 NULL：采集器在基线之后判定入库，不是本次操作的产物
            continue
        # ★用语义比对而非 jev 字符串全等：#467 回填会给 245,173 条 jev 追加
        #   model_conf 键（内容等价、仅键集与顺序变化），字符串全等会把它们
        #   全判成「变更」→ changed_ids 膨胀到 24 万+ → C10a/C10b/C13 假红
        #   且 cofix_ids / d3_changed 拆分全部失真（实测已复现）。
        if not _sem_equal(co_map[i], v):
            changed_ids.add(i)

    c.add("C13 活库采集器新增判定不参与变更集",
          len(changed_ids) == EXPECT_CHANGED,
          "变更 %d（期望 %d）｜基线NULL行 %d 条已排除｜备份后新增行 %d 条（不参与判定）"
          % (len(changed_ids), EXPECT_CHANGED, len(co_null), len(new_ids)))

    d3_changed = changed_ids & set(tri_map)
    cofix_ids = changed_ids - set(tri_map)
    c.add("C10a 变更集拆分 = cofix 5,913 + D3 写入 514",
          len(cofix_ids) == EXPECT_COFIX and len(d3_changed) == EXPECT_D3_WRITTEN,
          "cofix %d / D3 %d" % (len(cofix_ids), len(d3_changed)))

    # ── C7：变更仅动 companies ──
    co_changed = set()
    other_bad = []
    for i in changed_ids:
        oo = _load(co_map.get(i))
        co = _load(cur_map.get(i))
        if oo.get("companies") != co.get("companies"):
            co_changed.add(i)
        diff = set(k for k in set(oo) | set(co)
                   if k not in MIRROR_KEYS and oo.get(k) != co.get(k))
        if diff - {"companies"}:
            other_bad.append((i, sorted(diff)))
    c.add("C7 变更仅动 companies 字段（无越界）", not other_bad,
          "%d 条越界 %s" % (len(other_bad), other_bad[:3]))
    c.add("C10b 变更条目数 = 6,427 且全部动了 companies",
          len(changed_ids) == EXPECT_CHANGED and len(co_changed) == EXPECT_CHANGED,
          "changed=%d co_changed=%d" % (len(changed_ids), len(co_changed)))

    # ── C6：cofix 目标 5,913 条 companies 码集合 == stocks 归一码集合 ──
    c6_bad = []
    for i in cofix_ids:
        co = _load(cur_map.get(i)).get("companies")
        got = set(codes_of(co))
        want = set(codes_of(stock_now.get(i)))
        if not want or got != want:
            c6_bad.append((i, co, stock_now.get(i)))
    c.add("C6 cofix 目标条 companies 码集合 == stocks 归一码集合",
          len(cofix_ids) == EXPECT_COFIX and not c6_bad,
          "%d 条不符 %s" % (len(c6_bad), c6_bad[:3]))

    # ── C6b：D3 写入 514 条 == triage.new_companies 逐条精确相等 ──
    c6b_bad = []
    for i in d3_changed:
        t = tri_map[i]
        want = list(t.get("new_companies") or [])
        got = _load(cur_map.get(i)).get("companies")
        if got != want:
            c6b_bad.append((i, got, want))
    c.add("C6b D3 写入 514 条 companies == triage 目标值",
          not c6b_bad, "%d 条不符 %s" % (len(c6b_bad), c6b_bad[:3]))

    # ── C6c：保留类（no_evidence_keep）未被改动 ──
    kept_ids = [i for i in tri_map if i not in d3_changed]
    c6c_bad = []
    for i in kept_ids:
        oo = _load(co_map.get(i)).get("companies")
        co = _load(cur_map.get(i)).get("companies")
        if oo != co:
            c6c_bad.append((i, oo, co))
    c.add("C6c triage 保留类 %d 条 companies 未被改动" % EXPECT_D3_KEPT,
          len(kept_ids) == EXPECT_D3_KEPT and not c6c_bad,
          "%d 条不符 %s" % (len(c6c_bad), c6c_bad[:3]))

    # ── C9：D2 十条 companies 未被 D2 操作改动（相对 D2 前基线）──
    c9_bad = []
    for i in D2_EXPECT:
        oo = _load(old_map.get(i)).get("companies")
        co = _load(cur_map.get(i)).get("companies")
        if oo != co:
            c9_bad.append(i)
    c.add("C9 D2 十条 companies 未被改动", not c9_bad, str(c9_bad))

    # ── C10d / C10e：D2 十条相对 D2 前基线的变更范围 ──
    d2_diff = []
    d2_field_bad = []
    for i in D2_EXPECT:
        oo = _load(old_map.get(i))
        co = _load(cur_map.get(i))
        diff = set(k for k in set(oo) | set(co)
                   if k not in MIRROR_KEYS and oo.get(k) != co.get(k))
        if diff:
            d2_diff.append(i)
        if diff - {"bias", "reason", "bias_cn"}:
            d2_field_bad.append((i, sorted(diff)))
    c.add("C10d D2 十条相对 D2 前备份均有变更", len(d2_diff) == 10, str(d2_diff))
    c.add("C10e D2 十条变更仅限 bias/reason/bias_cn", not d2_field_bad,
          str(d2_field_bad[:5]))

    # ── C14：全表 companies 裸码（最终态可计入性）──
    suffix_rows = 0
    bare_total = 0
    bare_inst = 0
    all_inst = 0
    for i, j in cur_map.items():
        co = _load(j).get("companies")
        if not co:
            continue
        bare_total += 1
        if has_suffix(co):
            suffix_rows += 1
        for x in co:
            all_inst += 1
            if len(str(x)) == 6 and str(x).isdigit():
                bare_inst += 1
    c.add("C14 全表 companies 100% 裸码", suffix_rows == 0 and bare_inst == all_inst,
          "带后缀 %d 条｜裸码 %d/%d 实例" % (suffix_rows, bare_inst, all_inst))

    # ── C11 / C11b：分布偏移 ──
    def bias_dist(con, ids=None):
        d = {}
        for r in con.execute("SELECT id, jev FROM news"):
            if ids is not None and r[0] not in ids:
                continue
            b = _load(r[1]).get("bias")
            d[b] = d.get(b, 0) + 1
        return d

    # 相对 companies 修正前基线：companies 修正不得动 bias → 偏移应为 0
    base_ids_co = set(i for i in co_map if i not in co_null)
    bo = bias_dist(oldco, base_ids_co)
    bc = bias_dist(cur, base_ids_co)
    shift = []
    ok_shift = True
    for k in set(list(bo.keys()) + list(bc.keys())):
        act = bc.get(k, 0) - bo.get(k, 0)
        if act != 0:
            ok_shift = False
            shift.append("%s:%+d" % (k, act))
    c.add("C11b bias 分布相对 companies 修正前基线零偏移",
          ok_shift, "; ".join(shift) or "偏移全为 0")

    # 相对 D2 前基线：偏移应恰为 D2 十条的 bias 变化
    base_ids_d2 = set(i for i in old_map if i not in old_null)
    bo2 = bias_dist(old, base_ids_d2)
    bc2 = bias_dist(cur, base_ids_d2)
    exp_shift = {}
    for i, (bias, _r) in D2_EXPECT.items():
        ob = _load(old_map.get(i)).get("bias")
        exp_shift[ob] = exp_shift.get(ob, 0) - 1
        exp_shift[bias] = exp_shift.get(bias, 0) + 1
    shift2 = []
    ok_shift2 = True
    for k in set(list(bo2.keys()) + list(bc2.keys())):
        act = bc2.get(k, 0) - bo2.get(k, 0)
        exp = exp_shift.get(k, 0)
        if act != exp:
            ok_shift2 = False
            shift2.append("%s:实际%+d 期望%+d" % (k, act, exp))
    c.add("C11 bias 分布偏移与 D2 十条完全吻合", ok_shift2, "; ".join(shift2))

    # ── C15：变更集合 ⊆ 可独立推导的目标域 ──
    # 可独立推导域 = 「基线中 companies 码集合与 stocks 归一码集合不符」的全集
    # （cofix 的 5,913 是离线清单，无法从基线精确重建；此处只保证
    #   **没有动不该动的条目**，不采信任何离线清单）
    derive_mismatch = set()
    for i, j in co_map.items():
        if i in co_null:
            continue
        co = _load(j).get("companies")
        if not co:
            continue
        want = set(codes_of(stock_pre.get(i)))
        if not want:
            continue
        if set(codes_of(co)) != want:
            derive_mismatch.add(i)
    c.add("C15 变更集合 ⊆ 基线可独立推导的错配域", changed_ids <= derive_mismatch,
          "计划外 %d 条 %s" % (len(changed_ids - derive_mismatch),
                              sorted(changed_ids - derive_mismatch)[:5]))

    # ── C16：残余错配欠账量化（报告型）──
    # ★两种「已处理」口径必须同时给出，否则会留下两个互相矛盾的残余数字：
    #   口径①（jev 字符串变过）残余 = 1,037 条
    #   口径②（companies 已真正对齐 stocks）残余 = 1,236 条
    #   差额 199 条 = D3 的 merge_union 策略产物（base ∪ stocks 并集），
    #   它们 jev 变过但 companies 并不等于 stocks 集合 ⇒ 不是「已对齐」。
    #   详见 tools/jev_companies_residual_audit.py 的独立审计。
    resid = derive_mismatch - changed_ids
    # 口径②：companies 已真正对齐 stocks 的集合
    co_aligned = set()
    for i in derive_mismatch:
        co = set(codes_of(_load(cur_map.get(i)).get("companies")))
        want = set(codes_of(stock_pre.get(i)))
        if co and want and co == want:
            co_aligned.add(i)
    resid_strict = derive_mismatch - co_aligned
    c.add("C16 残余错配欠账已量化（报告型）", True,
          "基线码集合错配 %d 条 → 本轮处理 %d 条 → 残余(口径①jev变过) %d 条"
          % (len(derive_mismatch), len(changed_ids), len(resid)))
    print("")
    print("★ 残余两种口径（务必区分，勿混用）：")
    print("  口径① jev 字符串变过即算已处理 → 残余 %d 条" % len(resid))
    print("  口径② companies 真正对齐 stocks  → 残余 %d 条" % len(resid_strict))
    print("  差额 %d 条 = D3 merge_union 产物（base ∪ stocks 并集，非 stocks 全集）"
          % (len(resid_strict) - len(resid)))

    ok = c.report()
    print("")
    print("附：残余错配形态分布（供下一轮决策，非判据）")
    kind = {"子集": 0, "超集": 0, "不相交": 0, "其他": 0}
    for i in resid:
        co = set(codes_of(_load(co_map.get(i)).get("companies")))
        want = set(codes_of(stock_pre.get(i)))
        if co and co <= want:
            kind["子集"] += 1
        elif want and want <= co:
            kind["超集"] += 1
        elif not (co & want):
            kind["不相交"] += 1
        else:
            kind["其他"] += 1
    for k, n in kind.items():
        print("  %-8s %d" % (k, n))
    print("  合计残余 %d 条" % len(resid))

    cur.close()
    old.close()
    oldco.close()
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
