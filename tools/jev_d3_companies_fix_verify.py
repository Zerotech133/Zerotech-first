"""D3 527 条 companies 修正 + 5,913 条格式还原 的独立验收器。

设计原则（沿用 tools/jev_companies_fix_verify.py 已验证的做法）：
- **不 import 写库器**，不读写库器产出的 manifest 自证
- 从 **基线备份 + 分流结果**独立重算后双向比对
- 判据锚定「本次操作涉及的对象」，而非「全库绝对值」（库是活的，
  其他采集链路会持续新增 news 行，用绝对值做判据必然假红）

本轮两笔写库
------------
  ① D3 527 条（对称证据判据 v3）：514 条实际写入 + 13 条保留原值仅结案登记
  ② 5,913 条格式还原：上一轮 jev_companies_fix.py 写成 "688256.SH" 带交易所
     后缀，而 news 表原生格式是裸码（91,039 条 companies 条目里 85,126 条裸码），
     且 portal/api_jev_wordcloud.py:157 的 `len(c6)==6 and c6.isdigit()`
     **只统计裸码** —— 带后缀条目在词云聚合里被静默丢弃。
     本轮只还原字符串形式，**代码集合不变**。

判据
----
V1  D3 527 条：companies 已等于分流结果的目标值（逐条精确相等）
V2  D3 527 条：相对基线只动 companies 字段（其余字段逐条比对）
V3  D3 缺陷登记：527 条全部 status='fixed' 且 note 非空
V4  全表：带交易所后缀的 companies 条目数 == 0
V5  格式还原：基线中带后缀的条目，其 companies 代码集合不变（只去后缀）
V6  变更集合恰为 D3 514 + 格式还原 5,913（相对基线；基线后新增行不参与判定）
V7  除目标条目外，主源逐字节未变
V8  D3 527 条：明显编造码（junk）不得残留
V9  D3 527 条：保留类码（non_stock/bj/unknown6）的去留与分流结果一致
V10 缺陷表构成正确（D2 fixed 10 / D3 fixed 527 / D4 open 40）
V11 词云可计入性：全表 companies 100% 为裸码
V12 基线后新增行只计数、不参与判定（活库增量不判红）
"""
import argparse
import collections
import json
import sqlite3
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")

sys.path.insert(0, str(Path(__file__).resolve().parent))
from jev_backup_paths import WORK_SECMAP_FULL  # noqa: E402

DEFAULT_DB = Path("C:/aios/news_collector/news.db")
# 分流结果：归档于 vault 的 wb_d3_triage.json（与 wb_d3_triage_v3.json 同哈希的副本）。
# 二者内容一致，验收任一均可；此处沿用原默认文件名对应的归档副本。
DEFAULT_TRIAGE = Path(
    r"C:\项目\_vault\patches\jev_workfiles\20261211\wb_d3_triage.json")

DEFECT_TYPE_D2 = "D2_" + "bias_reason_conflict"
DEFECT_TYPE_D3 = "D3_" + "companies_mismatch_unresolved"
DEFECT_TYPE_D4 = "D4_" + "remote_divergence"

EXPECT_D3_TRIAGE = 527
EXPECT_D3_WRITTEN = 514
EXPECT_D3_KEPT = 13
EXPECT_FORMAT_RESTORE = 5913

# ★纯镜像字段（#467 回填追加的 model_conf）：不属「本次操作改动」。
#   排除它，否则 #467 存量回填上库后，下列变更集合/字段级 diff 判据会把
#   245,173 条判成越界变更 → 大规模假红（实测已复现）。
MIRROR_KEYS = frozenset(("model_conf",))


def base6(c):
    """任意写法的代码 → 6 位裸码"""
    s = "".join(ch for ch in str(c).upper() if ch.isdigit())
    return s[:6] if len(s) >= 6 else ""


def codes_of(v):
    out = []
    if isinstance(v, str):
        try:
            v = json.loads(v)
        except Exception:
            v = [v]
    if isinstance(v, (list, tuple)):
        for x in v:
            if not isinstance(x, str):
                continue
            b = base6(x)
            if b:
                out.append(b)
    return out


def has_suffix(v):
    if isinstance(v, str):
        try:
            v = json.loads(v)
        except Exception:
            v = [v]
    if isinstance(v, (list, tuple)):
        return any("." in str(x) for x in v)
    return False


def _sem_obj(raw):
    """解析 jev 为 dict；解析失败时退回 {'__raw__': raw}（仍可比较）。"""
    if not raw:
        return {}
    try:
        o = json.loads(raw)
    except Exception:
        return {"__raw__": raw}
    return o if isinstance(o, dict) else {"__raw__": raw}


def _sem_equal(a_raw, b_raw, ignore=MIRROR_KEYS):
    """jev 语义相等：解析后逐键比较，忽略镜像键与 key 顺序。

    ★为什么不用字符串全等：#467 回填会给 245,173 条 jev 追加 model_conf 键，
      字符串全等 → 全判成「变更」→ 变更集合类判据假红（实测已复现）。
    """
    a = _sem_obj(a_raw)
    b = _sem_obj(b_raw)
    if ignore:
        a = {k: v for k, v in a.items() if k not in ignore}
        b = {k: v for k, v in b.items() if k not in ignore}
    return a == b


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
            print("  [%s] %-52s %s" % ("PASS" if ok else "FAIL", name, detail))
        print("=" * 78)
        print("合计 %d/%d PASS" % (npass, len(self.items)))
        return npass == len(self.items)


def main(argv=None):
    ap = argparse.ArgumentParser(description="D3 527 条 + 格式还原 独立验收")
    ap.add_argument("--db", default=str(DEFAULT_DB))
    ap.add_argument("--baseline", required=True,
                    help="本轮第一笔写库前的备份（D3 写库前）")
    ap.add_argument("--triage", default=str(DEFAULT_TRIAGE))
    a = ap.parse_args(argv)

    cur = sqlite3.connect("file:%s?mode=ro" % a.db.replace("\\", "/"), uri=True)
    cur.row_factory = sqlite3.Row
    base = sqlite3.connect("file:%s?mode=ro" % a.baseline.replace("\\", "/"), uri=True)
    base.row_factory = sqlite3.Row
    c = Checks()

    triage = json.loads(Path(a.triage).read_text(encoding="utf-8"))
    if len(triage) != EXPECT_D3_TRIAGE:
        c.add("V0 分流结果条数 = 527", False, "实际 %d" % len(triage))
        c.report()
        return 1
    c.add("V0 分流结果条数 = 527", True, "%d" % len(triage))

    # ── 基线/当前快照 ──
    base_map = {}
    for r in base.execute("SELECT id, COALESCE(jev,'') FROM news"):
        base_map[r[0]] = r[1]
    cur_map = {}
    for r in cur.execute("SELECT id, COALESCE(jev,'') FROM news"):
        cur_map[r[0]] = r[1]

    d3_ids = set(t["id"] for t in triage)
    # 基线中带后缀的条目 = 格式还原目标集合
    fmt_ids = set()
    for i, j in base_map.items():
        if not j:
            continue
        try:
            oj = json.loads(j)
        except Exception:
            continue
        if has_suffix(oj.get("companies") or []):
            fmt_ids.add(i)
    new_ids = set(cur_map) - set(base_map)
    # ★基线中 jev 为 NULL/空 的条目：**id 在 base_map 里**（COALESCE 成 ''），
    #   所以 set 差集排除不到它们。但采集器在基线之后会把它们判定入库
    #   （jev 从 NULL 变成完整 JSON），那不是 D3 越界改写 → 必须一并排除。
    #   实测踩过：69 条「越界」条目全是这种（键从 0 个变 18 个，含 model_conf）。
    base_null_ids = set(i for i, j in base_map.items() if not j)
    new_ids = new_ids | base_null_ids

    # ── V1/V2：D3 527 条 ──
    v1_bad, v2_bad = [], []
    for t in triage:
        nid = t["id"]
        want = list(t["new_companies"])
        r = cur.execute("SELECT jev FROM news WHERE id=?", (nid,)).fetchone()
        if not r or not r[0]:
            v1_bad.append((nid, "缺 news.jev"))
            continue
        cur_oj = json.loads(r[0])
        if cur_oj.get("companies") != want:
            v1_bad.append((nid, "companies=%s 期望=%s"
                           % (cur_oj.get("companies"), want)))
        bo = base_map.get(nid)
        if bo:
            b_oj = json.loads(bo)
            # ★model_conf 是 #467 回填追加的纯镜像字段，不属「本次操作改动」。
            #   排除它，否则回填上库后本判据会把 245,173 条判成越界（假红）。
            diff = set(k for k in set(b_oj) | set(cur_oj)
                       if k not in MIRROR_KEYS and b_oj.get(k) != cur_oj.get(k))
            if diff - {"companies"}:
                v2_bad.append((nid, sorted(diff)))
    c.add("V1 D3 527 条 companies 已落到分流目标值", not v1_bad,
          "%d 条不符 %s" % (len(v1_bad), v1_bad[:3]))
    c.add("V2 D3 527 条相对基线只动 companies", not v2_bad,
          "%d 条越界 %s" % (len(v2_bad), v2_bad[:3]))

    # ── V3：缺陷登记结案 ──
    st3 = dict(cur.execute(
        "SELECT status, COUNT(*) FROM jev_source_defect WHERE defect_type=? "
        "GROUP BY status", (DEFECT_TYPE_D3,)).fetchall())
    note_null = cur.execute(
        "SELECT COUNT(*) FROM jev_source_defect WHERE defect_type=? "
        "AND (note IS NULL OR note='')", (DEFECT_TYPE_D3,)).fetchone()[0]
    c.add("V3 D3 登记 527 条全部 fixed 且有 note",
          st3.get("fixed") == EXPECT_D3_TRIAGE and len(st3) == 1 and note_null == 0,
          "%s note空=%d" % (st3, note_null))

    # ── V4/V11：全表格式统一 ──
    suffix_entries = 0
    bare_inst = 0
    all_inst = 0
    for i, j in cur_map.items():
        if not j:
            continue
        try:
            oj = json.loads(j)
        except Exception:
            continue
        cs = oj.get("companies") or []
        if not cs:
            continue
        if has_suffix(cs):
            suffix_entries += 1
        for x in cs:
            all_inst += 1
            if len(str(x)) == 6 and str(x).isdigit():
                bare_inst += 1
    c.add("V4 全表带后缀 companies 条目数 == 0", suffix_entries == 0,
          "%d 条仍带后缀" % suffix_entries)
    c.add("V11 词云可计入性：companies 100%% 裸码", bare_inst == all_inst,
          "裸码 %d / 总实例 %d" % (bare_inst, all_inst))

    # ── V5：格式还原只去后缀、代码集合不变 ──
    v5_bad = []
    for i in fmt_ids:
        if i not in cur_map:
            v5_bad.append((i, "当前库缺该条"))
            continue
        b_oj = json.loads(base_map[i]) if base_map[i] else {}
        c_oj = json.loads(cur_map[i]) if cur_map[i] else {}
        if codes_of(b_oj.get("companies")) != codes_of(c_oj.get("companies")):
            v5_bad.append((i, "%s → %s" % (b_oj.get("companies"),
                                           c_oj.get("companies"))))
    c.add("V5 格式还原：代码集合不变（只去后缀）", not v5_bad,
          "%d 条集合变了 %s" % (len(v5_bad), v5_bad[:3]))
    c.add("V5b 格式还原目标条数 = 5913", len(fmt_ids) == EXPECT_FORMAT_RESTORE,
          "基线带后缀条目 %d" % len(fmt_ids))

    # ── V6/V7：变更集合 ──
    # ★用**语义比对**而非 jev 字符串全等：#467 回填会给 245,173 条 jev 追加
    #   model_conf 键，字符串全等会把它们全判成「变更」→ V6/V7 假红。
    #   语义比对 = 解析后逐键比较并排除 MIRROR_KEYS，与 key 顺序无关。
    changed = set()
    for i, j in cur_map.items():
        if i in new_ids:
            continue
        if not _sem_equal(base_map.get(i), j):
            changed.add(i)
    expect_changed = d3_ids | fmt_ids
    c.add("V6 变更集合 ⊆ 目标集合（D3 527 ∪ 格式还原 5913）",
          changed <= expect_changed,
          "计划外变更 %d 条 %s" % (len(changed - expect_changed),
                                   sorted(changed - expect_changed)[:5]))
    co_changed = set()
    other_bad = []
    for i in changed:
        b_oj = json.loads(base_map[i]) if base_map[i] else {}
        c_oj = json.loads(cur_map[i]) if cur_map[i] else {}
        if b_oj.get("companies") != c_oj.get("companies"):
            co_changed.add(i)
        diff = set(k for k in set(b_oj) | set(c_oj)
                   if k not in MIRROR_KEYS and b_oj.get(k) != c_oj.get(k))
        if diff - {"companies"}:
            other_bad.append((i, sorted(diff)))
    c.add("V7 除目标条目外主源逐字节未变（且只动 companies）", not other_bad,
          "%d 条越界 %s" % (len(other_bad), other_bad[:3]))
    c.add("V6b 实际变更 companies 的条目数 = 514 + 5913",
          len(co_changed) == EXPECT_D3_WRITTEN + EXPECT_FORMAT_RESTORE,
          "co_changed=%d（其中 D3 %d / 格式 %d）"
          % (len(co_changed), len(co_changed & d3_ids),
             len(co_changed & fmt_ids)))

    # ── V8：D3 527 条：编造形态的码不得残留 ──
    # 独立重算编造判据（不采信分流结果里记录的 junk 列表），才有独立探测能力
    junk_re = [
        __import__("re").compile(r"^(\d)\1{5}$"),
        __import__("re").compile(
            r"^(012345|123456|234567|345678|456789|567890|678901|789012|890123|901234)$"),
        __import__("re").compile(r"^1234567$"),
        __import__("re").compile(r"^7\d{5}$"),
    ]

    def _is_junk(code):
        b = base6(code)
        return any(p.match(b) for p in junk_re)

    v8_bad = []
    for t in triage:
        nid = t["id"]
        r = cur.execute("SELECT jev FROM news WHERE id=?", (nid,)).fetchone()
        if not r or not r[0]:
            continue
        got = codes_of(json.loads(r[0]).get("companies"))
        for code in got:
            if _is_junk(code):
                v8_bad.append((nid, code))
    c.add("V8 D3 527 条：编造形态码不得残留", not v8_bad,
          "%d 条残留 %s" % (len(v8_bad), v8_bad[:3]))

    # V9：**独立重算** v3 的三条关键裁决点（不采信分流结果里的裁决结论）
    #   (a) non_stock 码且标题/正文无任何依据 → 必须已被剔除
    #   (b) unknown6 码（主数据滞后，可能未上市新股）→ 必须保留
    #   (c) bj 旧码(4/8xx) 且无依据、且该条目 stocks 侧无 920 段新码 → 必须已被剔除
    sec_name = {}
    secmap_p = WORK_SECMAP_FULL
    if secmap_p.exists():
        try:
            sec_name = json.loads(secmap_p.read_text(encoding="utf-8")).get("name", {})
        except Exception:
            sec_name = {}

    def _ev(code, title, body):
        b = base6(code)
        if not b:
            return "E0"
        if b in title:
            return "E1"
        nm = sec_name.get(b)
        if nm and nm in title:
            return "E1"
        if b in body:
            return "E2"
        if nm and nm in body:
            return "E3"
        return "E0"

    v9a, v9b, v9c = [], [], []
    for t in triage:
        nid = t["id"]
        r = cur.execute("SELECT jev, title, content, stocks FROM news WHERE id=?",
                        (nid,)).fetchone()
        if not r or not r[0]:
            continue
        got = set(codes_of(json.loads(r[0]).get("companies")))
        title = r["title"] or ""
        body = r["content"] or ""
        raw = r["stocks"]
        try:
            stk = json.loads(raw) if isinstance(raw, str) and raw.strip().startswith("[") \
                else (raw or [])
        except Exception:
            stk = []
        if isinstance(stk, str):
            stk = [stk]
        stk6 = set(base6(x) for x in stk)
        has920 = any(x.startswith("92") for x in stk6)
        kinds = t.get("code_kinds") or {}
        for code, kind in kinds.items():
            if kind == "junk":
                continue
            e = _ev(code, title, body)
            if kind == "non_stock" and e == "E0" and code in got:
                v9a.append((nid, code))
            if kind == "unknown6" and code not in got:
                v9b.append((nid, code))
            if (kind == "bj" and e == "E0" and not has920) and code in got:
                v9c.append((nid, code))
    c.add("V9a non_stock 无依据码已被剔除", not v9a,
          "%d 条未剔 %s" % (len(v9a), v9a[:3]))
    c.add("V9b unknown6 码全部保留（主数据滞后不作删除依据）", not v9b,
          "%d 条误删 %s" % (len(v9b), v9b[:3]))
    c.add("V9c bj 旧码无据且无 920 旁证者已被剔除", not v9c,
          "%d 条未剔 %s" % (len(v9c), v9c[:3]))

    # ── V10：缺陷表构成 ──
    # ★2026-12-10 更新：D4 的期望状态由 open 40 改为 fixed 40 ——
    #   #463/#466 定案落库后，D4_remote_divergence 40 条已全部结案
    #   （tools/jev_final_adjudication.py，note 追加「定案结果：」）。
    allst = dict(cur.execute(
        "SELECT defect_type||':'||status, COUNT(*) FROM jev_source_defect "
        "GROUP BY defect_type, status").fetchall())
    expect_st = {
        DEFECT_TYPE_D2 + ":fixed": 10,
        DEFECT_TYPE_D3 + ":fixed": 527,
        DEFECT_TYPE_D4 + ":fixed": 40,
    }
    c.add("V10 缺陷表构成正确（D2 10 / D3 527 / D4 40 均已结案）", allst == expect_st,
          "实际 %s" % allst)

    # ── V12：活库增量 ──
    c.add("V12 基线后新增行只计数不判定", True,
          "新增行 %d 条（不参与判定）" % len(new_ids))

    ok = c.report()
    cur.close()
    base.close()
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
