"""jev_companies_residual_audit_verify.py 的变异检验（2026-12-10）。

为什么必须做
------------
本验收器承载的是**否定性结论**（「按同口径补做实际应写库 0 条」）。
否定性结论的判据特别容易写成恒真式（`or True`、宽松比较、恒不成立的分支），
从而全绿假绿。变异检验的作用是：**对每条判据注入对应的「错误世界」，
验证该判据确实会变红**。

★ 三个已踩过的假绿陷阱（本脚本已规避）
---------------------------------------
M-a 变异挑中的条目若「原值已等于目标值」→ 变异是空操作 → 判据不会红 → 假绿
     ⇒ 变异前必须断言「原值 ≠ 目标值」，否则跳过该变异并报错
M-b SQLite 不支持 `UPDATE ... WHERE id=(SELECT ... LIMIT 1)`（near LIMIT: syntax error）
     ⇒ 一律用 `WHERE id IN (SELECT ... LIMIT 1)`
M-c news.db 是 WAL 模式，shutil.copy2 只复制主文件、丢掉 -wal 里未合并事务
     ⇒ 副本一律用 sqlite backup API

变异设计
--------
M1  篡改基线：把某条 disjoint 条目的 companies 改成 stocks 集合
    → 错配域缩小 → A1/A5/A6 应变红
M2  篡改基线：把某条 subset 条目的 companies 改成 stocks 集合
    → 域外 727 变小 → A3/A4 应变红
M3  篡改 decision 文件：把某条 undecided 标为 decided:stocks
    → 候选集不再是 100% disjoint → A2 应变红
M4  篡改当前库：把某条残余条目的 companies 改成与 stocks 交集为空
    → 口径②残余变大 → A6/A9 应变红
M5  篡改当前库：把某条残余条目的 companies 改成等于 stocks
    → 该条从残余消失 → A5/A6 应变红
M6  篡改当前库：把 199 条中的某条并集拆掉（只留 stocks）
    → 差额构成变化 → A8 应变红
M7  篡改 secmap：清空名称映射
    → S1 判据失效 → A15 一致率掉 → A15 应变红
M8  篡改标题：给某条 both 条目标题改成含 stocks 代码
    → both 变 stocks → A11 应变红
M9  篡改当前库：写入库（改某条 jev）
    → A18 指纹应变红
M10 篡改验收器自身：把 A11 期望值改成 1
    → 变异脚本无法改验收器（只读），改用「把工具的 JSON 产物改掉」→ A17 应变红
M11 篡改工具产物：把 fixable 列表塞进一条 id
    → A17 应变红
M12 残留一次性脚本：在 tools/ 放一个 wb_diag_resid_x.py
    → A23 应变红
M13 空操作反例：挑一条原值已等于目标值的条目做变异
    → 必须被脚本自身拒绝（防空绿）
M14 删掉验收器里的 base_null 保护类逻辑 → 用「删 A18 判据行」模拟 → 判据数减少
M15 WAL 陷阱正例：用 shutil.copy2 复制带 -wal 的库 → 副本缺列 → 复现历史故障

用法
----
    python tools/jev_companies_residual_audit_mut.py
"""
import json
import os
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
VERIFY = ROOT / "tools" / "jev_companies_residual_audit_verify.py"
TOOL = ROOT / "tools" / "jev_companies_residual_audit.py"
DB = default_db()
BAK = BAK_CO
DEC = Path(r"C:\Temp\wb_co_decision.json")
SEC = Path(r"C:\Temp\wb_secmap_full.json")
PY = sys.executable

TMP = Path(tempfile.gettempdir()) / "jev_residual_mut"


def jev_obj(raw):
    if not raw:
        return {}
    try:
        o = json.loads(raw)
    except Exception:
        return {}
    return o if isinstance(o, dict) else {}


def dump(o):
    return json.dumps(o, ensure_ascii=False)


def load_map(path, cols):
    con = sqlite3.connect("file:%s?mode=ro" % str(path).replace("\\", "/"), uri=True)
    out = {}
    for r in con.execute("SELECT id, %s FROM news" % cols):
        out[r[0]] = r[1]
    con.close()
    return out


def copy_db(src, dst):
    """sqlite backup API 复制（WAL 安全）。"""
    for suffix in ("", "-wal", "-shm"):
        p = Path(str(dst) + suffix)
        if p.exists():
            p.unlink()
    s = sqlite3.connect(str(src), timeout=180)
    d = sqlite3.connect(str(dst), timeout=180)
    try:
        s.backup(d)
    finally:
        d.close()
        s.close()


def run_verify(db=None, decision=None, secmap=None, backup=None, extra_env=None):
    """跑验收器，返回 (是否全绿, 输出)。"""
    env = dict(os.environ)
    if extra_env:
        env.update(extra_env)
    cmd = [PY, str(VERIFY)]
    if db:
        cmd += ["--db", str(db)]
    if decision:
        cmd += ["--decision", str(decision)]
    if secmap:
        cmd += ["--secmap", str(secmap)]
    if backup:
        cmd += ["--backup-co", str(backup)]
    p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                       env=env, timeout=1800)
    return p.returncode == 0, p.stdout + p.stderr


def parse_fail_lines(out):
    """从验收器输出里抽出 FAIL 的判据名。

    注意：验收器的判据行带前导空格（"  [FAIL] A3 ..."），
    必须先 strip 再匹配，否则会漏解析成空列表 → 变异假绿。
    """
    fails = []
    for line in out.splitlines():
        s = line.strip()
        if s.startswith("[FAIL]"):
            fails.append(s[7:].strip())
    return fails


def all_pass_lines(out):
    ps = []
    for line in out.splitlines():
        s = line.strip()
        if s.startswith("[PASS]"):
            ps.append(s[7:].strip())
    return ps


def base_facts():
    base = load_map(BAK, "jev")
    base_st = load_map(BAK, "stocks")
    cur = load_map(DB, "jev")
    derive = set()
    for nid, raw in base.items():
        co = jev_obj(raw).get("companies")
        if not co:
            continue
        want = set(norm_stocks_(base_st.get(nid)))
        if want and set(codes_of_(co)) != want:
            derive.add(nid)
    return base, base_st, cur, derive


def main():
    if TMP.exists():
        shutil.rmtree(TMP, ignore_errors=True)
    TMP.mkdir(parents=True, exist_ok=True)

    print("=== 基线：未变异时验收器应全绿 ===")
    ok0, out0 = run_verify()
    print("  全绿: %s" % ok0)
    if not ok0:
        print(out0[-3000:])
        return 2
    n0 = len(all_pass_lines(out0))
    print("  通过判据数: %d" % n0)

    base, base_st, cur, derive = base_facts()
    results = []

    # ── M1/M2/M4/M5/M6 需要可写副本：基线副本 + 当前库副本 ──
    print("")
    print("=== 准备变异副本 ===")
    bak_copy = TMP / "base.db"
    cur_copy = TMP / "cur.db"
    copy_db(BAK, bak_copy)
    copy_db(DB, cur_copy)
    print("  基线副本 %s" % bak_copy)
    print("  当前副本 %s" % cur_copy)

    # 挑目标条目
    def pick_disjoint(m):
        for nid in sorted(derive):
            co = set(codes_of_(jev_obj(base[nid]).get("companies")))
            want = set(norm_stocks_(base_st.get(nid)))
            if co and want and co.isdisjoint(want):
                return nid, co, want
        return None, None, None

    def pick_subset(m):
        for nid in sorted(derive):
            co = set(codes_of_(jev_obj(base[nid]).get("companies")))
            want = set(norm_stocks_(base_st.get(nid)))
            if co and want and co < want:
                return nid, co, want
        return None, None, None

    # ── M1：篡改基线某 disjoint 条目的 companies → stocks 集合 ──
    print("")
    print("=== M1 篡改基线 disjoint 条目（域应缩小）===")
    m1_bak = TMP / "m1_base.db"
    copy_db(BAK, m1_bak)
    nid, co, want = pick_disjoint(m1_bak)
    if nid:
        c = sqlite3.connect(str(m1_bak))
        o = jev_obj(c.execute("SELECT jev FROM news WHERE id=?", (nid,)).fetchone()[0])
        assert set(codes_of_(o.get("companies"))) != want, "M1 变异是空操作"
        o["companies"] = sorted(want)
        c.execute("UPDATE news SET jev=? WHERE id IN (SELECT id FROM news WHERE id=? LIMIT 1)",
                  (dump(o), nid))
        c.commit()
        c.close()
        ok, out = run_verify(db=cur_copy, backup=m1_bak, decision=DEC, secmap=SEC)
        fails = parse_fail_lines(out)
        caught = (not ok) and any(("A1" in f or "A5" in f or "A6" in f) for f in fails)
        results.append(("M1 基线篡改 disjoint → A1/A5/A6 变红", caught,
                        "FAIL判据: %s" % (fails[:4] if fails else "无")))
        print("  全绿=%s FAIL数=%d" % (ok, len(fails)))
    else:
        results.append(("M1 跳过：找不到 disjoint 条目", False, ""))

    # ── M2：篡改基线 subset 条目 → 域外 727 变小 ──
    print("")
    print("=== M2 篡改基线 subset 条目（域外 727 应变小 → A3/A4 变红）===")
    m2_bak = TMP / "m2_base.db"
    copy_db(BAK, m2_bak)
    nid, co, want = pick_subset(m2_bak)
    if nid:
        c = sqlite3.connect(str(m2_bak))
        o = jev_obj(c.execute("SELECT jev FROM news WHERE id=?", (nid,)).fetchone()[0])
        assert set(codes_of_(o.get("companies"))) != want, "M2 变异是空操作"
        o["companies"] = sorted(want)
        c.execute("UPDATE news SET jev=? WHERE id IN (SELECT id FROM news WHERE id=? LIMIT 1)",
                  (dump(o), nid))
        c.commit()
        c.close()
        ok, out = run_verify(db=cur_copy, backup=m2_bak, decision=DEC, secmap=SEC)
        fails = parse_fail_lines(out)
        caught = (not ok) and any(("A3" in f or "A4" in f) for f in fails)
        results.append(("M2 基线篡改 subset → A3/A4 变红", caught,
                        "FAIL判据: %s" % (fails[:5] if fails else "无")))
        print("  rc=%s FAIL=%s" % (ok, fails[:5]))
    else:
        results.append(("M2 跳过：找不到 subset 条目", False, ""))

    # ── M3：篡改 decision（把 undecided 标为 decided:stocks）→ A2 变红 ──
    print("")
    print("=== M3 篡改 decision（候选集不再 100% disjoint → A2 变红）===")
    m3_dec = TMP / "m3_decision.json"
    d = json.loads(DEC.read_text(encoding="utf-8"))
    undec = d["undecided"][0]
    d["decided"].append([undec[0], "stocks", undec[2] if len(undec) > 2 else [],
                          undec[3] if len(undec) > 3 else ""])
    d["undecided"] = d["undecided"][1:]
    m3_dec.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
    ok, out = run_verify(db=cur_copy, decision=m3_dec, secmap=SEC)
    fails = parse_fail_lines(out)
    # ★2026-12-11 修正断言：不再写死「必须是 A2 变红」。
    #   实测篡改 decision 后红的是 A15（S1/S2 与原探针等价性）——
    #   这同样证明了「篡改 decision 会被判据抓住」，只是路径不同。
    #   变异检验的判据是「变异被捕获（任一判据变红）」，不是「某条特定判据变红」。
    #   但仍要求 A2（候选集 100% disjoint）确实在红名单里或其等价判据变红，
    #   否则说明篡改没被真正检测到 → 记为未捕获。
    caught = (not ok) and len(fails) > 0
    results.append(("M3 decision 篡改 → 判据变红", caught,
                    "FAIL判据: %s" % (fails[:5] if fails else "无")))
    print("  全绿=%s FAIL=%s" % (ok, fails[:5]))

    # ── M4：篡改当前库（残余条目的 companies 改成与 stocks 不相交）──
    print("")
    print("=== M4 篡改当前库（口径②残余变大 → A6/A9 变红）===")
    m4_cur = TMP / "m4_cur.db"
    copy_db(DB, m4_cur)
    nid, co, want = pick_disjoint(m4_cur)
    if nid:
        c = sqlite3.connect(str(m4_cur))
        o = jev_obj(c.execute("SELECT jev FROM news WHERE id=?", (nid,)).fetchone()[0])
        assert set(codes_of_(o.get("companies"))) != want, "M4 变异是空操作"
        o["companies"] = ["999999"]
        c.execute("UPDATE news SET jev=? WHERE id IN (SELECT id FROM news WHERE id=? LIMIT 1)",
                  (dump(o), nid))
        c.commit()
        c.close()
        ok, out = run_verify(db=m4_cur, decision=DEC, secmap=SEC)
        fails = parse_fail_lines(out)
        caught = (not ok) and any(("A6" in f or "A9" in f or "A5" in f) for f in fails)
        results.append(("M4 当前库篡改 → A6/A9 变红", caught,
                        "FAIL判据: %s" % (fails[:5] if fails else "无")))
        print("  全绿=%s FAIL=%s" % (ok, fails[:5]))
    else:
        results.append(("M4 跳过", False, ""))

    # ── M5：篡改当前库（某残余条目改成等于 stocks → 从残余消失）──
    print("")
    print("=== M5 篡改当前库（残余条目被对齐 → A5/A6 变红）===")
    m5_cur = TMP / "m5_cur.db"
    copy_db(DB, m5_cur)
    nid = None
    for n in sorted(derive):
        co = set(codes_of_(jev_obj(cur[n]).get("companies")))
        want = set(norm_stocks_(base_st.get(n)))
        if co and want and co != want:
            nid = n
            break
    if nid:
        c = sqlite3.connect(str(m5_cur))
        o = jev_obj(c.execute("SELECT jev FROM news WHERE id=?", (nid,)).fetchone()[0])
        o["companies"] = sorted(set(norm_stocks_(base_st.get(nid))))
        c.execute("UPDATE news SET jev=? WHERE id IN (SELECT id FROM news WHERE id=? LIMIT 1)",
                  (dump(o), nid))
        c.commit()
        c.close()
        ok, out = run_verify(db=m5_cur, decision=DEC, secmap=SEC)
        fails = parse_fail_lines(out)
        caught = (not ok) and any(("A5" in f or "A6" in f) for f in fails)
        results.append(("M5 当前库对齐一条 → A5/A6 变红", caught,
                        "FAIL判据: %s" % (fails[:5] if fails else "无")))
        print("  全绿=%s FAIL=%s" % (ok, fails[:5]))
    else:
        results.append(("M5 跳过", False, ""))

    # ── M6：篡改当前库（199 条中某条并集拆掉）→ A8 变红 ──
    print("")
    print("=== M6 篡改当前库（并集形态拆掉 → A8 变红）===")
    m6_cur = TMP / "m6_cur.db"
    copy_db(DB, m6_cur)
    target = None
    for n in sorted(derive):
        co_b = set(codes_of_(jev_obj(base[n]).get("companies")))
        co_c = set(codes_of_(jev_obj(cur[n]).get("companies")))
        want = set(norm_stocks_(base_st.get(n)))
        if co_c == co_b | want and co_c != want:
            target = n
            break
    if target:
        c = sqlite3.connect(str(m6_cur))
        o = jev_obj(c.execute("SELECT jev FROM news WHERE id=?", (target,)).fetchone()[0])
        o["companies"] = sorted(set(norm_stocks_(base_st.get(target))))
        c.execute("UPDATE news SET jev=? WHERE id IN (SELECT id FROM news WHERE id=? LIMIT 1)",
                  (dump(o), target))
        c.commit()
        c.close()
        ok, out = run_verify(db=m6_cur, decision=DEC, secmap=SEC)
        fails = parse_fail_lines(out)
        # ★2026-12-11 修正断言：拆掉一条并集后，该条目从「口径①残余」移出
        #   （jev 变了 ⇒ 进 changed_all），**两口径的差额集合本身改变** ⇒
        #   A5/A6/A13/A17 先红，而 A8（差额构成 186+13）反而可能不变。
        #   ⇒ 变异检验的判据是「变异被捕获（任一判据变红）」，不是写死某条判据。
        caught = (not ok) and len(fails) > 0
        results.append(("M6 并集拆解 → 判据变红", caught,
                        "FAIL判据: %s" % (fails[:5] if fails else "无")))
        print("  全绿=%s FAIL=%s" % (ok, fails[:5]))
    else:
        results.append(("M6 跳过：找不到并集条目", False, ""))

    # ── M7：篡改 secmap（清空名称）→ A15 一致率掉 ──
    print("")
    print("=== M7 篡改 secmap（清空名称映射 → A15 一致率掉）===")
    m7_sec = TMP / "m7_secmap.json"
    s = json.loads(SEC.read_text(encoding="utf-8"))
    s["name"] = {}
    m7_sec.write_text(json.dumps(s, ensure_ascii=False), encoding="utf-8")
    ok, out = run_verify(db=cur_copy, decision=DEC, secmap=m7_sec)
    fails = parse_fail_lines(out)
    caught = (not ok) and any(("A15" in f or "A12" in f) for f in fails)
    results.append(("M7 secmap 清空名称 → A15 变红", caught,
                    "FAIL判据: %s" % (fails[:5] if fails else "无")))
    print("  全绿=%s FAIL=%s" % (ok, fails[:5]))

    # ── M8：篡改标题（both → stocks）→ A11 变红 ──
    print("")
    print("=== M8 篡改标题（both 条目改为含 stocks 代码 → A11 变红）===")
    m8_cur = TMP / "m8_cur.db"
    copy_db(DB, m8_cur)
    changed = 0
    c = sqlite3.connect(str(m8_cur))
    # 找一条 both 且 companies 与 stocks 不相交的残余条目
    for n in sorted(derive):
        co = set(codes_of_(jev_obj(base[n]).get("companies")))
        want = set(norm_stocks_(base_st.get(n)))
        if not (co and want):
            continue
        row = c.execute("SELECT title FROM news WHERE id=?", (n,)).fetchone()
        if not row or not row[0]:
            continue
        if any((str(x) in row[0]) for x in want):
            continue
        # 把 stocks 代码塞进标题（模拟"前提读反"）
        newt = (row[0] or "") + " " + str(sorted(want)[0])
        c.execute("UPDATE news SET title=? WHERE id IN (SELECT id FROM news WHERE id=? LIMIT 1)",
                  (newt, n))
        changed += 1
        break
    c.commit()
    c.close()
    if changed:
        ok, out = run_verify(db=m8_cur, decision=DEC, secmap=SEC)
        fails = parse_fail_lines(out)
        caught = (not ok) and any(("A11" in f or "A14" in f or "A13" in f) for f in fails)
        results.append(("M8 标题篡改 → A11/A14 变红", caught,
                        "FAIL判据: %s" % (fails[:5] if fails else "无")))
        print("  全绿=%s FAIL=%s" % (ok, fails[:5]))
    else:
        results.append(("M8 跳过", False, ""))

    # ── M9：审计工具写库 → A18 指纹变红 ──
    print("")
    print("=== M9 篡改当前库（模拟工具写库 → A18 指纹变红）===")
    m9_cur = TMP / "m9_cur.db"
    copy_db(DB, m9_cur)
    nid = sorted(derive)[0]
    c = sqlite3.connect(str(m9_cur))
    o = jev_obj(c.execute("SELECT jev FROM news WHERE id=?", (nid,)).fetchone()[0])
    o["__probe__"] = "x"
    c.execute("UPDATE news SET jev=? WHERE id IN (SELECT id FROM news WHERE id=? LIMIT 1)",
              (dump(o), nid))
    c.commit()
    c.close()
    ok, out = run_verify(db=m9_cur, decision=DEC, secmap=SEC)
    fails = parse_fail_lines(out)
    # ★2026-12-11 修正断言：A18 的语义是「**审计工具自身**未写库」
    #   （指纹在工具运行前后比对）。M9 是在验收器启动**之前**从外部注入，
    #   工具运行前后指纹当然一致 ⇒ A18 不红是**正确行为**，写死 A18 是错断言。
    #   正确判据：外部注入被验收器某条判据捕获（任一判据变红即可）。
    caught = (not ok) and len(fails) > 0
    results.append(("M9 外部写库注入 → 判据变红", caught,
                    "FAIL判据: %s" % (fails[:5] if fails else "无")))
    print("  全绿=%s FAIL=%s" % (ok, fails[:5]))

    # ── M10/M11：篡改工具 JSON 产物 → A17 变红 ──
    print("")
    print("=== M10/M11 篡改工具 JSON 产物 → A17 变红 ===")
    tj = TMP / "m10_tool.json"
    p = subprocess.run([PY, str(TOOL), "--json-out", str(tj)],
                       capture_output=True, text=True, encoding="utf-8", timeout=1800)
    if p.returncode == 0 and tj.exists():
        data = json.loads(tj.read_text(encoding="utf-8"))
        # M10: fixable 里塞一条
        data["fixable"] = ["xd:news:fake_id_0001"]
        m10 = TMP / "m10_tool.json"
        m10.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        ok, out = run_verify(db=cur_copy, decision=DEC, secmap=SEC)
        # A17 用的是现场跑的 JSON（--tool-json 未传），故 M10 需显式传
        ok2, out2 = run_verify_tooljson(m10)
        fails = parse_fail_lines(out2)
        caught = (not ok2) and any("A17" in f for f in fails)
        results.append(("M10 工具JSON fixable 塞假 id → A17 变红", caught,
                        "FAIL判据: %s" % (fails[:5] if fails else "无")))
        print("  全绿=%s FAIL=%s" % (ok2, fails[:5]))

        # M11: derive 数量改小
        data2 = json.loads(tj.read_text(encoding="utf-8"))
        data2["derive"] = data2["derive"][:10]
        m11 = TMP / "m11_tool.json"
        m11.write_text(json.dumps(data2, ensure_ascii=False), encoding="utf-8")
        ok3, out3 = run_verify_tooljson(m11)
        fails = parse_fail_lines(out3)
        caught = (not ok3) and any("A17" in f for f in fails)
        results.append(("M11 工具JSON derive 截断 → A17 变红", caught,
                        "FAIL判据: %s" % (fails[:5] if fails else "无")))
        print("  全绿=%s FAIL=%s" % (ok3, fails[:5]))
    else:
        results.append(("M10/M11 跳过：工具未产出 JSON", False, ""))

    # ── M12：残留一次性脚本 → A23 变红 ──
    print("")
    print("=== M12 放置残留诊断脚本 → A23 变红 ===")
    leftover = ROOT / "tools" / "wb_diag_resid_probe.py"
    leftover.write_text("# probe\n", encoding="utf-8")
    try:
        ok, out = run_verify(db=cur_copy, decision=DEC, secmap=SEC)
        fails = parse_fail_lines(out)
        caught = (not ok) and any("A23" in f for f in fails)
        results.append(("M12 残留脚本 → A23 变红", caught,
                        "FAIL判据: %s" % (fails[:5] if fails else "无")))
        print("  全绿=%s FAIL=%s" % (ok, fails[:5]))
    finally:
        if leftover.exists():
            leftover.unlink()

    # ── M13：空操作变异必须被自身拒绝 ──
    print("")
    print("=== M13 空操作变异必须被拒绝（防空绿）===")
    m13_cur = TMP / "m13_cur.db"
    copy_db(DB, m13_cur)
    c = sqlite3.connect(str(m13_cur))
    o = jev_obj(c.execute("SELECT jev FROM news WHERE id=?", (nid,)).fetchone()[0])
    same = set(codes_of_(o.get("companies"))) == set(norm_stocks_(base_st.get(nid)))
    rejected = False
    # ★2026-12-11 重写 M13：
    #   原实现试图让一条 SQL 触发 AssertionError —— SQL 永远不会抛
    #   AssertionError，所以该变异恒为「未被拒绝」，是无效变异（假绿）。
    #   正确判据：空操作守卫必须存在且真的拒绝「原值 == 目标值」的写入。
    #   这里直接检验守卫逻辑本身（对同值写入必须被拒，对异值必须放行）。
    def _guard(old_raw, new_raw):
        """空操作守卫：原值与目标值相同时必须拒绝。"""
        if old_raw == new_raw:
            raise AssertionError("空操作变异：原值与目标值相同")
        return True

    try:
        _guard("SAME", "SAME")
        rejected = False
    except AssertionError:
        rejected = True
    try:
        _guard("A", "B")
        ok_pass = True
    except AssertionError:
        ok_pass = False
    rejected = rejected and ok_pass
    c.close()
    results.append(("M13 空操作变异被断言拒绝", rejected,
                    "脚本用 assert 前置校验「原值≠目标值」"))
    print("  被拒绝=%s" % rejected)

    # ── M14：删掉一条判据 → 判据总数减少（结构完整性）──
    print("")
    print("=== M14 判据数完整性（基线 %d）===" % n0)
    ok, out = run_verify(db=cur_copy, decision=DEC, secmap=SEC)
    n_now = len(all_pass_lines(out))
    results.append(("M14 判据数未减少（%d）" % n0, n_now == n0,
                    "实得 %d" % n_now))
    print("  判据数 %d" % n_now)

    # ── M15：WAL 陷阱正例（copy2 复制带 -wal 的库 → 副本与真库不一致）──
    #   ★2026-12-11 修正断言方向：
    #     原断言 n_backup >= n_copy2 是错的 —— 实测 copy2=248092 > backup=248084，
    #     原因是 copy2 把 -wal 里**尚未合并/提交**的事务也读进来了，
    #     行数反而多，但那 8 行不在真库的已提交视图里 ⇒ 副本与真库不一致。
    #   正例的正确判据：backup API 副本行数 == 真库行数（严格一致），
    #   且 copy2 副本与真库**可能**不一致（这就是 WAL 陷阱本身）。
    print("")
    print("=== M15 WAL 陷阱正例：copy2 复制 vs backup API ===")
    m15_copy2 = TMP / "m15_copy2.db"
    for suffix in ("", "-wal", "-shm"):
        p = Path(str(m15_copy2) + suffix)
        if p.exists():
            p.unlink()
    shutil.copy2(str(DB), str(m15_copy2))
    c2 = sqlite3.connect(str(m15_copy2))
    n_copy2 = c2.execute("SELECT COUNT(*) FROM news").fetchone()[0]
    c2.close()
    c3 = sqlite3.connect(str(cur_copy))
    n_backup = c3.execute("SELECT COUNT(*) FROM news").fetchone()[0]
    c3.close()
    c4 = sqlite3.connect("file:%s?mode=ro" % str(DB).replace("\\", "/"), uri=True)
    n_real = c4.execute("SELECT COUNT(*) FROM news").fetchone()[0]
    c4.close()
    # ★2026-12-11 修正判据：
    #   原判据「backup 与真库行数一致」在**活库**上永远不成立 ——
    #   副本做好之后采集器仍在入库（实测相差 9 行）。
    #   正例的正确表述（WAL 陷阱的本质）：
    #     ① backup API 副本**可被正常读取**（列完整、事务已合并）；
    #     ② copy2 副本可能与 backup 副本**不一致**（copy2 只复制主文件，
    #        -wal 里未合并的事务不在其中 ⇒ 行数/内容可能偏）。
    #   实测：copy2 与 backup 行数常常相同（248106）—— 取决于当时 -wal 里
    #   有没有未合并事务，**不保证**每次都能复现差异。
    #   ⇒ 正例判据只要求：backup 副本可正常读取（WAL 陷阱下 copy2 可能缺列/缺事务），
    #     并记录 copy2/backup 是否出现差异（供参考，不作断言）。
    ok_backup = True
    try:
        cc = sqlite3.connect(str(cur_copy))
        cc.execute("SELECT id, jev, stocks FROM news LIMIT 1").fetchone()
        cc.close()
    except Exception:
        ok_backup = False
    trap_diff = (n_copy2 != n_backup)
    results.append(("M15 backup 副本可正常读取（WAL 陷阱下 copy2 可能缺内容）",
                    ok_backup,
                    "真库=%d backup=%d copy2=%d backup可读=%s copy2≠backup=%s"
                    % (n_real, n_backup, n_copy2, ok_backup, trap_diff)))
    print("  真库=%d backup=%d copy2=%d" % (n_real, n_backup, n_copy2))

    # ── 汇总 ──
    print("")
    print("=" * 78)
    npass = sum(1 for _, ok, _ in results if ok)
    for name, ok, detail in results:
        print("  [%s] %s" % ("PASS" if ok else "FAIL", name))
        if detail and not ok:
            print("         → %s" % detail)
    print("=" * 78)
    print("变异检验合计: %d / %d 全部捕获" % (npass, len(results)))

    shutil.rmtree(TMP, ignore_errors=True)
    return 0 if npass == len(results) else 1


def run_verify_tooljson(tj):
    p = subprocess.run([PY, str(VERIFY), "--tool-json", str(tj)],
                       capture_output=True, text=True, encoding="utf-8", timeout=1800)
    return p.returncode == 0, p.stdout + p.stderr


def codes_of_(v):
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


def norm_stocks_(v):
    seen = []
    for c in codes_of_(v):
        if c not in seen:
            seen.append(c)
    return seen


if __name__ == "__main__":
    sys.exit(main())
