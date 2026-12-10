"""jev_companies_fix_verify.py (v2) 的配套变异检验。

纪律：验收器若抓不住人为注入的错误，就等于没验。
每条变异必须在副本库上注入 → 跑验收器 → 断言对应判据 FAIL。

副本用 sqlite backup API 复制（活库是 WAL 模式，shutil.copy2 会丢 -wal 事务）。

用法：
    python tools/jev_companies_fix_verify_mut.py
    python tools/jev_companies_fix_verify_mut.py --keep    # 保留副本（调试用）

退出码 0 = 全部变异均被捕获。
"""
import argparse
import json
import re
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")

sys.path.insert(0, str(Path(__file__).resolve().parent))
from jev_backup_paths import BAK_CO, BAK_D2  # noqa: E402

PY = sys.executable
TOOL = str(Path(__file__).resolve().parent / "jev_companies_fix_verify.py")
DEFAULT_DB = Path(r"C:\aios\news_collector\news.db")
DEFAULT_BAK_D2 = BAK_D2
DEFAULT_BAK_CO = BAK_CO
DEFAULT_TRIAGE = Path(r"C:\Temp\wb_d3_triage_v3.json")
DEFAULT_TMP = Path(r"C:\Temp\jev_companies_mut")


def copy_db(src_path, dst):
    src = sqlite3.connect("file:%s?mode=ro" % str(src_path).replace("\\", "/"), uri=True)
    out = sqlite3.connect(dst)
    src.backup(out)
    out.close()
    src.close()


class Ctx(object):
    def __init__(self, db, bak_d2, bak_co, triage):
        self.db = db
        self.bak_d2 = bak_d2
        self.bak_co = bak_co
        self.triage = triage
        self.tri_map = {t["id"]: t for t in
                        json.loads(Path(triage).read_text(encoding="utf-8"))}
        self._base = None

    def base_map(self):
        if self._base is None:
            co = sqlite3.connect("file:%s?mode=ro" % str(self.bak_co).replace("\\", "/"),
                                 uri=True)
            self._base = {}
            for r in co.execute("SELECT id, jev FROM news"):
                self._base[r[0]] = r[1]
            co.close()
        return self._base

    def pick_changed(self, con, exclude_ids=()):
        """挑一个确实在变更集里（相对基线有变更）且当前 companies 非空的条目。

        返回 (id, 基线jev)。变更集内的条目才可能让判据变红；
        挑集合外的条目会让变异变成空操作（假绿）。
        """
        base = self.base_map()
        for row in con.execute("SELECT id, jev FROM news"):
            if row[0] in exclude_ids:
                continue
            b = base.get(row[0])
            if b is None or b == row[1]:
                continue
            try:
                o = json.loads(row[1] or "")
            except Exception:
                continue
            if o.get("companies"):
                return row[0], b
        return None, None

    def upd(self, con, nid, jev):
        con.execute("UPDATE news SET jev=? WHERE id IN "
                    "(SELECT id FROM news WHERE id=? LIMIT 1)", (jev, nid))
        con.commit()

    def load(self, con, nid):
        r = con.execute("SELECT jev FROM news WHERE id=?", (nid,)).fetchone()
        return json.loads(r[0]) if r and r[0] else {}


# ── 变异定义 ──
def mut_m1(ctx, con):
    """C6b：D3 写入条的 companies 改错"""
    for nid, t in ctx.tri_map.items():
        o = ctx.load(con, nid)
        cs = o.get("companies") or []
        want = list(t.get("new_companies") or [])
        if cs and cs == want:
            new = list(cs)
            new[0] = "999999"
            o["companies"] = new
            ctx.upd(con, nid, json.dumps(o, ensure_ascii=False))
            return nid
    return None


def mut_m2(ctx, con):
    """C6：cofix 目标条（不在 D3 分流集合内）的 companies 改错"""
    nid, _b = ctx.pick_changed(con, exclude_ids=set(ctx.tri_map))
    if not nid:
        return None
    o = ctx.load(con, nid)
    new = list(o.get("companies") or [])
    new[0] = "888888"
    o["companies"] = new
    ctx.upd(con, nid, json.dumps(o, ensure_ascii=False))
    return nid


def _d2_field(ctx, con, nid, field, value):
    o = ctx.load(con, nid)
    o[field] = value
    ctx.upd(con, nid, json.dumps(o, ensure_ascii=False))
    return nid


def mut_m3(ctx, con):
    """C1：D2 十条 bias 改错"""
    nid = "sina:5116103"
    o = ctx.load(con, nid)
    return _d2_field(ctx, con, nid, "bias",
                     "bear" if o.get("bias") != "bear" else "bull")


def mut_m4(ctx, con):
    """C3：D2 十条 conf 改错"""
    return _d2_field(ctx, con, "sina:5120687", "conf", 0.123456)


def mut_m5(ctx, con):
    """C7：给变更条目加一个越界字段"""
    nid, _b = ctx.pick_changed(con)
    if not nid:
        return None
    o = ctx.load(con, nid)
    o["__越界字段__"] = "x"
    ctx.upd(con, nid, json.dumps(o, ensure_ascii=False))
    return nid


def mut_m6(ctx, con):
    """C6c：D3 保留类（no_evidence_keep）13 条之一被改动"""
    for t in ctx.tri_map.values():
        if t.get("action") != "no_evidence_keep":
            continue
        nid = t["id"]
        o = ctx.load(con, nid)
        cs = o.get("companies") or []
        if not cs:
            continue
        new = list(cs)
        new[0] = "777777"
        o["companies"] = new
        ctx.upd(con, nid, json.dumps(o, ensure_ascii=False))
        return nid
    return None


def mut_m7(ctx, con):
    """C14：把裸码改回带后缀"""
    nid, _b = ctx.pick_changed(con)
    if not nid:
        return None
    o = ctx.load(con, nid)
    o["companies"] = [c if "." in str(c) else "%s.SH" % c
                      for c in (o.get("companies") or [])]
    ctx.upd(con, nid, json.dumps(o, ensure_ascii=False))
    return nid


def mut_m8(ctx, con):
    """C9：D2 十条的 companies 被改"""
    nid = "sina:5132969"
    o = ctx.load(con, nid)
    o["companies"] = ["666666"]
    ctx.upd(con, nid, json.dumps(o, ensure_ascii=False))
    return nid


def mut_m9(ctx, con):
    """C8/C12：删掉一条 D3 缺陷登记"""
    con.execute("DELETE FROM jev_source_defect WHERE defect_type=? AND id IN "
                "(SELECT id FROM jev_source_defect WHERE defect_type=? LIMIT 1)",
                ("D3_companies_mismatch_unresolved",
                 "D3_companies_mismatch_unresolved"))
    con.commit()
    return "jev_source_defect"


def mut_m10(ctx, con):
    """C2：D2 十条 reason 改错"""
    return _d2_field(ctx, con, "wsc:3174829", "reason", "（变异注入的错误理由）")


def mut_m11(ctx, con):
    """C4：D2 十条 bias_cn 改错"""
    return _d2_field(ctx, con, "wsc:3175847", "bias_cn", "（变异）")


def mut_m12(ctx, con):
    """C10a/C10b：把一条变更集内的条目改回基线值（等于没改）"""
    nid, base_jev = ctx.pick_changed(con)
    if not nid:
        return None
    ctx.upd(con, nid, base_jev)
    return nid


def mut_m13(ctx, con):
    """C13：模拟采集器把基线 NULL 行判定入库 —— 验收器必须不崩溃、不假红"""
    co = sqlite3.connect("file:%s?mode=ro" % str(ctx.bak_co).replace("\\", "/"), uri=True)
    nulls = [r[0] for r in co.execute("SELECT id FROM news WHERE jev IS NULL LIMIT 50")]
    co.close()
    for nid in nulls:
        r = con.execute("SELECT jev FROM news WHERE id=?", (nid,)).fetchone()
        if r and r[0]:
            continue
        payload = json.dumps({"bias": "bull", "reason": "模拟采集器判定",
                              "companies": [], "conf": 0.5}, ensure_ascii=False)
        ctx.upd(con, nid, payload)
        return nid
    return None


MUTS = [
    ("M1", mut_m1, ["C6b"]),
    ("M2", mut_m2, ["C6"]),
    ("M3", mut_m3, ["C1"]),
    ("M4", mut_m4, ["C3"]),
    ("M5", mut_m5, ["C7"]),
    ("M6", mut_m6, ["C6c"]),
    ("M7", mut_m7, ["C14"]),
    ("M8", mut_m8, ["C9"]),
    ("M9", mut_m9, ["C8", "C12"]),
    ("M10", mut_m10, ["C2"]),
    ("M11", mut_m11, ["C4"]),
    ("M12", mut_m12, ["C10a", "C10b"]),
    ("M13", mut_m13, []),   # 期望：不崩溃、判据全绿（基线 NULL 行不算变更）
]


def main(argv=None):
    ap = argparse.ArgumentParser(description="companies 验收器 v2 变异检验")
    ap.add_argument("--db", default=str(DEFAULT_DB))
    ap.add_argument("--backup-d2", default=str(DEFAULT_BAK_D2))
    ap.add_argument("--backup-co", default=str(DEFAULT_BAK_CO))
    ap.add_argument("--triage", default=str(DEFAULT_TRIAGE))
    ap.add_argument("--tmp", default=str(DEFAULT_TMP))
    ap.add_argument("--keep", action="store_true", help="保留副本（调试用）")
    a = ap.parse_args(argv)

    tmp = Path(a.tmp)
    tmp.mkdir(parents=True, exist_ok=True)
    ctx = Ctx(a.db, a.backup_d2, a.backup_co, a.triage)

    results = []
    for tag, fn, expect_fail in MUTS:
        dbp = str(tmp / ("mut_%s.db" % tag))
        for suffix in ("", "-wal", "-shm"):
            p = Path(dbp + suffix)
            if p.exists():
                p.unlink()
        copy_db(a.db, dbp)
        con = sqlite3.connect(dbp)
        try:
            target = fn(ctx, con)
        except Exception as e:
            print("[%s] 变异注入异常: %s" % (tag, e))
            con.close()
            results.append((tag, False, None, "注入异常"))
            continue
        con.close()
        p = subprocess.run([PY, TOOL, "--db", dbp, "--backup-d2", a.backup_d2,
                            "--backup-co", a.backup_co, "--triage", a.triage],
                           capture_output=True, text=True, encoding="utf-8",
                           errors="replace")
        out = p.stdout or ""
        crashed = "Traceback" in out or "Traceback" in (p.stderr or "")
        fails = re.findall(r"\[FAIL\]\s+(\S+)", out)
        if crashed:
            ok, note = False, "验收器崩溃"
        elif expect_fail:
            hit = [f for f in expect_fail if f in fails]
            ok = bool(hit)
            note = "FAIL集=%s 期望命中=%s" % (fails, expect_fail)
        else:
            ok = (not fails) and ("合计" in out)
            note = "FAIL集=%s（期望全绿）" % fails
        results.append((tag, ok, target, note))
        print("[%s] %s  目标=%s  %s" % (tag, "PASS" if ok else "FAIL", target, note))

    print("")
    print("=" * 78)
    npass = sum(1 for _, ok, _, _ in results if ok)
    for tag, ok, _t, note in results:
        print("  [%s] %s  %s" % ("PASS" if ok else "FAIL", tag, note))
    print("=" * 78)
    print("变异检验合计 %d/%d PASS" % (npass, len(results)))

    if not a.keep:
        for tag, _fn, _e in MUTS:
            for suffix in ("", "-wal", "-shm"):
                p = tmp / ("mut_%s.db%s" % (tag, suffix))
                if p.exists():
                    p.unlink()
        try:
            tmp.rmdir()
        except OSError:
            pass
    return 0 if npass == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
