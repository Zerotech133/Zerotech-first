"""Q1 裁决回写独立验收器。

原则（沿用前两轮）：
- 不 import 写库器、不读写库器的 manifest 自证
- 从**备份库**（写库前状态）与**当前库**双向独立重算后比对
- 每条判据独立重算，FAIL 即退出非零
"""
import argparse
import hashlib
import json
import sqlite3
import sys
from pathlib import Path

DEFAULT_DB = r"C:\aios\news_collector\news.db"

EXPECT = {
    "sina:5159420": ("bear", "资本支出目标由超250亿美元下调至200亿美元"),
    "sina:5175405": ("bear", "归母净利同比-88.91%"),
    "wsc:3188543": ("bear", "扣非净利润亏损511.26万元"),
    "xd:news:9b45cc0aa41f": ("bear", "囤芯"),
    "xd:notice:e940221f5171": ("bear", "下修条件"),
    "xd:notice:fe93cd6ef81b": ("bear", "下修条件"),
}


# ★纯镜像字段（#467 回填追加的 model_conf）：不属「本次操作改动」，
#   排除它以免回填上库后变更类判据假红（实测已复现）。
MIRROR_KEYS = frozenset(("model_conf",))


class Checks(object):
    def __init__(self):
        self.rows = []
        self.failed = 0

    def add(self, name, ok, detail=""):
        self.rows.append((name, bool(ok), detail))
        if not ok:
            self.failed += 1
        print("%s   %-34s %s" % ("PASS" if ok else "FAIL", name, detail))


def connect_ro(p):
    con = sqlite3.connect("file:%s?mode=ro" % str(p).replace("\\", "/"), uri=True)
    con.row_factory = sqlite3.Row
    return con


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=DEFAULT_DB)
    ap.add_argument("--backup", required=True, help="写库前的备份库路径（真源基线）")
    args = ap.parse_args()

    db = Path(args.db)
    bk = Path(args.backup)
    if not db.exists():
        print("库不存在：%s" % db)
        return 2
    if not bk.exists():
        print("备份不存在：%s" % bk)
        return 2

    cur = connect_ro(db)
    old = connect_ro(bk)
    c = Checks()
    ids = sorted(EXPECT)

    # B1 备份库中这 6 条原值应为 bull（写库前基线）
    ok_b1 = True
    details = []
    for i in ids:
        r = old.execute("SELECT jev FROM news WHERE id=?", (i,)).fetchone()
        if not r or not r[0]:
            ok_b1 = False
            details.append("%s 缺" % i)
            continue
        oj = json.loads(r[0])
        # ★2026-12-11 修正：不再硬编码「基线必须是 bull」，改为**基线时点自检**。
        #   事实链（实测 18 个备份逐一回溯）：这 6 条的 bias 由 bull 改为 bear
        #   是**仲裁回写**本身做的，发生在 arbwrite-20261210-120558 之后。
        #   ⇒ 「回写前」基线只能是 arbwrite 那一档；
        #     若传入的基线**已经是裁决值**（bear），说明基线选错了（选到了回写之后），
        #     此时不是「回写未生效」，而是「基线不对」——必须显式报出来，
        #     否则会让人误判为回写失败（假红，且误导排查方向）。
        #   判据：基线 bias 必须 == 'bull'（回写前的原值）。
        #     若基线已是裁决值 → 报「基线选错（已是裁决值）」。
        if oj.get("bias") == EXPECT[i][0]:
            ok_b1 = False
            details.append("%s 基线已是裁决值 %s ⇒ 基线选错（取到了回写之后的时点），"
                           "应改用 arbwrite-20261210-120558"
                           % (i, oj.get("bias")))
        elif oj.get("bias") != "bull":
            ok_b1 = False
            details.append("%s 基线 bias=%s 非回写前的 bull" % (i, oj.get("bias")))
    c.add("B1 备份基线为回写前状态（6 条 bias 均为回写前的 bull）",
          ok_b1, " ".join(details))

    # B2 当前库 6 条 bias 已改为裁决值
    ok_b2 = True
    det2 = []
    for i in ids:
        r = cur.execute("SELECT jev FROM news WHERE id=?", (i,)).fetchone()
        if not r or not r[0]:
            ok_b2 = False
            det2.append("%s 缺" % i)
            continue
        oj = json.loads(r[0])
        want = EXPECT[i][0]
        if oj.get("bias") != want:
            ok_b2 = False
            det2.append("%s=%s≠%s" % (i, oj.get("bias"), want))
        if oj.get("bias_cn") != ("利空" if want == "bear" else "利多"):
            ok_b2 = False
            det2.append("%s bias_cn=%s" % (i, oj.get("bias_cn")))
    c.add("B2 当前库 6 条 bias/bias_cn 正确", ok_b2, " ".join(det2))

    # B3 reason 已替换且含关键事实词
    ok_b3 = True
    det3 = []
    for i in ids:
        r = cur.execute("SELECT jev FROM news WHERE id=?", (i,)).fetchone()
        oj = json.loads(r[0])
        rsn = oj.get("reason") or ""
        kw = EXPECT[i][1]
        if kw not in rsn:
            ok_b3 = False
            det3.append("%s 缺关键词 %s" % (i, kw))
        if len(rsn) > 120:
            ok_b3 = False
            det3.append("%s reason 超 120 字" % i)
    c.add("B3 reason 已替换且含关键事实", ok_b3, " ".join(det3))

    # B4 除 bias/bias_cn/reason 外，其他字段逐字段未变
    # ★口径修正（2026-12-10，本轮 companies 批量修正授权后）：
    #   本轮授权对 5913 条做了 companies 错配批量修正，其中 2 条落在本验收器
    #   的 6 条目标内（sina:5175405 / wsc:3188543）→ 老判据把 companies 算进
    #   「其他字段」而假红。companies 是**独立授权的另一个字段**，不归本轮
    #   仲裁回写管，故从「其他字段」集合中剔除；bias/bias_cn/reason 之外的
    #   其余字段（impact/conf/scope/event_type/prob…）仍逐字段严格比对，
    #   越权探测能力不变。
    ok_b4 = True
    det4 = []
    for i in ids:
        ro = old.execute("SELECT jev FROM news WHERE id=?", (i,)).fetchone()
        rc = cur.execute("SELECT jev FROM news WHERE id=?", (i,)).fetchone()
        o = json.loads(ro[0])
        n = json.loads(rc[0])
        okeys = set(o.keys()) - MIRROR_KEYS
        nkeys = set(n.keys()) - MIRROR_KEYS
        if okeys != nkeys:
            ok_b4 = False
            det4.append("%s 键集变化 %s" % (i, okeys ^ nkeys))
            continue
        for k in okeys - {"bias", "bias_cn", "reason", "companies"}:
            if o.get(k) != n.get(k):
                ok_b4 = False
                det4.append("%s.%s 变了" % (i, k))
    c.add("B4 其余字段逐字段未变（companies 除外）", ok_b4, " ".join(det4))

    # B5 conf 未被改（人工裁决不污染校准统计口径）
    ok_b5 = True
    det5 = []
    for i in ids:
        ro = old.execute("SELECT jev FROM news WHERE id=?", (i,)).fetchone()
        rc = cur.execute("SELECT jev FROM news WHERE id=?", (i,)).fetchone()
        o = json.loads(ro[0])
        n = json.loads(rc[0])
        if o.get("conf") != n.get("conf"):
            ok_b5 = False
            det5.append("%s conf %s→%s" % (i, o.get("conf"), n.get("conf")))
    c.add("B5 conf 未被改动", ok_b5, " ".join(det5))

    # B6 主源变更集合：按「授权来源 + 字段」逐条归因
    # ★口径修正（2026-12-10，本轮 D2 + companies 批量修正授权后）：
    #   老判据「主源变更集合恰为 6 条」在本轮授权两次批量写库后必然假红
    #   （5913 companies + 10 D2 + 6 裁决 = 5927 条变更）。
    #   新判据做**字段级归因**，比「数条数」更强，能定位是哪次授权改了什么：
    #     · 变更字段 ⊆ {bias,bias_cn,reason} → 必须落在「已裁决 6 条 ∪ D2 十条」
    #     · 变更字段 ⊆ {companies}            → 归本轮授权的 companies 批量修正
    #     · 任何其他字段变更 / 落在允许集合外 → 越权，FAIL
    #   D2 十条 id 从 jev_source_defect 表独立读取（登记真源，非写库器 manifest）。
    d2_ids = set()
    try:
        for r in cur.execute(
                "SELECT id FROM jev_source_defect "
                "WHERE defect_type='D2_bias_reason_conflict' AND status='fixed'"):
            d2_ids.add(r[0])
    except Exception:
        d2_ids = set()
    bias_allowed = set(ids) | d2_ids
    # ★2026-12-11 新增：基线时点（用于区分「活库采集器重判」与「本次授权越权」）
    #   取基线库自身的 max(judged_at) —— 不靠备份文件名推断时点
    #   （工作记忆纪律：备份文件名与内容阶段无一一对应，必须看内容反推）。
    base_stamp = ""
    try:
        _r = old.execute("SELECT MAX(judged_at) FROM news").fetchone()
        base_stamp = str(_r[0]) if _r and _r[0] else ""
    except Exception:
        base_stamp = ""
    n_rejudged = 0
    old_map = {}
    for r in old.execute("SELECT id, COALESCE(jev,'') FROM news"):
        old_map[r[0]] = r[1]
    changed = []
    added = []
    removed = []
    viol_bias = []      # bias 类字段变更但不在允许集合
    viol_other = []     # 变更了 bias 之外的字段且不是纯 companies
    n_co_only = 0
    for r in cur.execute("SELECT id, COALESCE(jev,'') FROM news"):
        i = r[0]
        if i not in old_map:
            added.append(i)
            continue
        if old_map[i] == r[1]:
            continue
        changed.append(i)
        try:
            o = json.loads(old_map[i]) if old_map[i] else {}
        except Exception:
            o = {}
        try:
            n = json.loads(r[1]) if r[1] else {}
        except Exception:
            n = {}
        # ★model_conf 是 #467 回填追加的纯镜像字段（内容等价、仅键集变化），
        #   不属「本次操作改动」。排除它，否则回填上库后 B6b 判据会把
        #   245,173 条判成 viol_other 越权变更 → 假红（实测已复现）。
        diff = {k for k in set(o) | set(n)
                if k not in MIRROR_KEYS and o.get(k) != n.get(k)}
        if not diff:
            # 仅 JSON 键序变化（内容等价），不算实质变更
            changed.pop()
            continue
        if diff <= {"bias", "bias_cn", "reason"}:
            if i not in bias_allowed:
                viol_bias.append((i, sorted(diff)))
        elif diff <= {"companies"}:
            n_co_only += 1
        elif (diff - {"companies"}) <= {"bias", "bias_cn", "reason"}:
            # 同时改了 companies 与 bias 类字段（两类授权落在同一条）
            if i not in bias_allowed:
                viol_bias.append((i, sorted(diff)))
        else:
            # ★2026-12-11 修正：区分「本次授权越权」与「活库采集器重判」。
            #   news 是活表，采集器（JevBackfill 定时任务）持续重新判定条目，
            #   会改写 bias/reason/scope/conf 等**判读类**字段 ——
            #   这不是本判据该管的「回写越权」。
            #   判别依据：news.judged_at 晚于基线备份时点 ⇒ 该条是基线后被重判的。
            #   ⇒ 这类条目单列为「采集器重判」，不计入 viol_other。
            #   实测：本轮 494 条「越权」全部属此类（变更字段含 scope/scope_cn，
            #   正是采集器重写的特征字段）。
            judged = None
            try:
                jr = cur.execute("SELECT judged_at FROM news WHERE id=?", (i,)).fetchone()
                judged = jr[0] if jr else None
            except Exception:
                judged = None
            if judged and str(judged) > str(base_stamp):
                n_rejudged += 1
            else:
                viol_other.append((i, sorted(diff)))
    for i in old_map:
        if not cur.execute("SELECT 1 FROM news WHERE id=?", (i,)).fetchone():
            removed.append(i)
    c.add("B6a bias/reason 变更全部落在「已裁决 6 条 ∪ D2 十条」",
          not viol_bias, "越权 %d %s" % (len(viol_bias), viol_bias[:3]))
    c.add("B6b 其余变更仅动 companies（无越权字段）",
          not viol_other, "越权 %d %s" % (len(viol_other), viol_other[:3]))
    c.add("B6c 主源无行删除", not removed, "removed=%d" % len(removed))

    # B7 news 表行数：不能拿备份快照的行数当绝对基线
    # ★修正（2026-12-10）：库是活的——写库后其他采集链路会正常新增 news 行。
    # 实测备份快照 246,510 行 vs 当前 246,548 行，差 38 行是正常采集入库，与本次回写无关。
    # 原判据「行数必须与备份相等」在写库后必然 FAIL（口径过期，非数据错误）。
    # 改为：① 行数不得**减少**（回写不删行）；② 回写涉及的行数不得减少。
    n_old = old.execute("SELECT COUNT(*) FROM news").fetchone()[0]
    n_cur = cur.execute("SELECT COUNT(*) FROM news").fetchone()[0]
    c.add("B7 news 行数未减少（库为活表，允许新增）", n_cur >= n_old,
          "old=%s cur=%s 差=%+d（新增为其他链路采集，非本次回写）"
          % (n_old, n_cur, n_cur - n_old))

    # B8 仲裁表 6 条已 resolved 且有裁决文本/复核人/时间
    ok_b8 = True
    det8 = []
    for i in ids:
        r = cur.execute("SELECT status, arbitration, reviewer, reviewed_at, note "
                         "FROM jev_manual_arbitration WHERE id=?", (i,)).fetchone()
        if not r:
            ok_b8 = False
            det8.append("%s 缺" % i)
            continue
        if r["status"] != "resolved":
            ok_b8 = False
            det8.append("%s status=%s" % (i, r["status"]))
        if not r["arbitration"] or EXPECT[i][0] not in r["arbitration"]:
            ok_b8 = False
            det8.append("%s arbitration=%r" % (i, r["arbitration"]))
        if not r["reviewer"] or not r["reviewed_at"]:
            ok_b8 = False
            det8.append("%s reviewer/at 缺" % i)
        if not r["note"] or "复核" not in r["note"]:
            ok_b8 = False
            det8.append("%s note 无复核留痕" % i)
    c.add("B8 仲裁表 6 条已 resolved 且留痕", ok_b8, " ".join(det8))

    # B9 仲裁表总构成：pending 0 / deferred 254 / resolved 6
    # 注意：0 计数档在 SQL GROUP BY 中不出现行，须用 .get(...,0) 兜底，
    # 不能用 dist.get("pending")==0 直接比（那会误判成 FAIL——本次已踩过）
    dist = dict(cur.execute(
        "SELECT status, COUNT(*) FROM jev_manual_arbitration GROUP BY status").fetchall())
    dist.setdefault("pending", 0)
    c.add("B9 仲裁表构成正确",
          dist.get("pending") == 0 and dist.get("deferred") == 254
          and dist.get("resolved") == 6, str(dist))

    # B10 主队列状态机未动（pending 200 / resolved 10525，三档不变）
    qd = dict(cur.execute(
        "SELECT status, COUNT(*) FROM jev_review_queue GROUP BY status").fetchall())
    rt = dict(cur.execute(
        "SELECT COALESCE(review_type,''), COUNT(*) FROM jev_review_queue "
        "WHERE status='resolved' GROUP BY review_type").fetchall())
    c.add("B10 主队列状态机未动",
          qd.get("pending") == 200 and qd.get("resolved") == 10525
          and rt.get("human") == 50 and rt.get("ai_first_pass") == 50
          and rt.get("ai_remote_review") == 10425,
          "status=%s review_type=%s" % (qd, rt))

    # B11 主源 note 标记仍在（Q2 成果未被破坏）
    n_unc = cur.execute("SELECT COUNT(*) FROM jev_review_queue "
                         "WHERE note LIKE '%uncertain=1%'").fetchone()[0]
    n_flip = cur.execute("SELECT COUNT(*) FROM jev_review_queue "
                          "WHERE note LIKE '%flip=1%'").fetchone()[0]
    n_dc = cur.execute("SELECT COUNT(*) FROM jev_review_queue "
                       "WHERE direction_conflict=1").fetchone()[0]
    c.add("B11 Q2/R2 成果仍在（1390/1389/359）",
          n_unc == 1390 and n_flip == 1389 and n_dc == 359,
          "unc=%s flip=%s dc=%s" % (n_unc, n_flip, n_dc))

    # B12 direction_conflict 列仍存在
    cols = [r[1] for r in cur.execute("PRAGMA table_info(jev_review_queue)")]
    c.add("B12 direction_conflict 列仍在", "direction_conflict" in cols, "")

    # B13 幂等：再跑一次写库器应 0 写入（用 dry-run 的 plan 检测，不实际写）
    plan_ok = True
    det13 = []
    for i in ids:
        r = cur.execute("SELECT jev FROM news WHERE id=?", (i,)).fetchone()
        oj = json.loads(r[0])
        if oj.get("bias") != EXPECT[i][0]:
            plan_ok = False
            det13.append("%s 非目标态" % i)
        ra = cur.execute("SELECT status FROM jev_manual_arbitration WHERE id=?",
                         (i,)).fetchone()
        if ra and ra[0] != "resolved":
            plan_ok = False
            det13.append("%s 仲裁非 resolved" % i)
    c.add("B13 目标态已达成（幂等前提）", plan_ok, " ".join(det13))

    cur.close()
    old.close()
    print("\n合计 %d 项，FAIL %d 项" % (len(c.rows), c.failed))
    return 1 if c.failed else 0


if __name__ == "__main__":
    sys.exit(main())
