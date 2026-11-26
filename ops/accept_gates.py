# -*- coding: utf-8 -*-
"""四道准入闸的失败路径验收 —— 一键跑完，每闸都有跑前自检。

用法：
    python ops/accept_gates.py

它会：
    1. 记录测试前的 catalog 快照 + 目标侧真实数据 sha256
    2. 逐闸造一个**只打那道闸**的用例（造完先自检确实是脏的）
    3. 预检 → 真跑 → 查收件箱原物 → 查 catalog 变化
    4. 清理，再跑一次同样的复核确认回到测试前状态
    5. 打印逐闸对照表 + 总判定

对照的七条约束（每条都是先犯错才知道它有用）：
    · 闸数 = 用例数（造两个打同一道闸 = 漏测）
    · 单闸用例结构性保证只打那一道
    · 每闸后都查 catalog（区分「闸有洞」与「用例造错」的唯一证据）
    · **造完先自检输入确实是脏的**（nrows 分支没走到就是这么翻车的）
    · 不在预检里的闸单独说明（闸④ 要看目标目录）
    · 验目标侧原数据哈希未变
    · 清理后逐项复核回到测试前

退出码：0 = 全绿；1 = 有项不通过；3 = 用例自检失败。
"""

"""四道闸的失败路径验收 —— 一键跑完，每闸后都复核 catalog。

对照约束：
  · 先列全闸再逐个造用例（闸数 = 用例数）
  · 单闸用例结构性保证只打那一道
  · 每闸测完都重看 catalog（不只看出没被拒）
  · 被拒后原物还在 + 目标侧原数据 sha256 未变
  · 清理后回到测试前状态
"""
import atexit
import hashlib
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pandas as pd

REPO = Path(r"C:\项目\老田的AI助手")
DATA = REPO / "quant_backtest" / "data"
INBOX = DATA / "_inbox"
CURATED = DATA / "_curated"
CATALOG = DATA / "catalog.json"
PY = r"C:\Program Files\Python311\python.exe"

results = []

# 每个用例该打哪道闸 —— 自检按这个断言
_selfcheck = {
    "g1_contract": "contract",
    "g2_rows": "rows",
    "g3_quality": "quality",
}


def run(args, cwd=None):
    r = subprocess.run(args, capture_output=True, text=True, encoding="utf-8",
                       errors="replace", stdin=subprocess.DEVNULL,
                       cwd=str(cwd or (REPO / "tools")))
    return r.returncode, (r.stdout or "") + (r.stderr or "")


def snapshot():
    """catalog 快照：总表数 / curated 数 / 每个 key 的 status。"""
    d = json.loads(CATALOG.read_text(encoding="utf-8"))["tables"]
    ks = sorted(k for k in d if "__" in k)
    return {
        "total": len(d),
        "curated": len(ks),
        "status": {k: d[k].get("verification_status") for k in ks},
        "rows": {k: d[k].get("rows") for k in ks},
    }


def diff_snap(a, b):
    """返回快照差异描述；空表示无变化。"""
    out = []
    if a["total"] != b["total"]:
        out.append("总表数 %d → %d" % (a["total"], b["total"]))
    if a["curated"] != b["curated"]:
        out.append("curated %d → %d" % (a["curated"], b["curated"]))
    for k in set(a["status"]) | set(b["status"]):
        sa, sb = a["status"].get(k), b["status"].get(k)
        if sa != sb:
            out.append("%s status %s → %s" % (k, sa, sb))
        ra, rb = a["rows"].get(k), b["rows"].get(k)
        if ra != rb:
            out.append("%s rows %s → %s" % (k, ra, rb))
    return out


def make_case(name, *, override=None, nrows=2, key_null=False, desc=""):
    """造一个单闸用例。默认所有判据都满足，只在 override / key_null 上做错。"""
    d = INBOX / "testneg" / name
    d.mkdir(parents=True, exist_ok=True)
    ids = ["K%d" % (i + 1) for i in range(nrows)]
    if key_null:
        ids[1] = None   # 第二个置空，不论 nrows 多少
    pd.DataFrame({
        "sample_id": ids,
        "trade_date": ["2026112%d" % (i + 1) for i in range(nrows)],
        "value": [float(i) for i in range(nrows)],
    }).to_parquet(d / "data.parquet", index=False)
    m = {
        "dataset": name, "team": "testneg", "domain": "alt", "freq": "D",
        "date_col": "trade_date", "key_cols": ["sample_id"],
        "producer": "验收用例", "upstream": "构造",
        "description": desc or "闸用例", "rows": nrows,
    }
    m.update(override or {})
    (d / "manifest.json").write_text(json.dumps(m, ensure_ascii=False, indent=2),
                                     encoding="utf-8")

    # ── 跑前自检：确认写进去的确实是脏数据 ──
    # 传说中「nrows=3 时分支没走到，造出的数据完全干净，闸正确放行却被判成闸有洞」
    # 就是这么来的。自检不过直接退出，不跑后面的。
    back = pd.read_parquet(d / "data.parquet")
    back_m = json.loads((d / "manifest.json").read_text(encoding="utf-8"))
    null_keys = int(back["sample_id"].isna().sum()) if "sample_id" in back.columns else -1
    print("    自检 producer=%-12r  rows=%-4s(声明)/%-4d(实读)  null_keys=%d"
          % (back_m.get("producer"), back_m.get("rows"), len(back), null_keys))

    expected = _selfcheck.get(name)
    if expected == "contract":
        ok = (back_m.get("producer") == "") or (back_m.get("date_col") == "")
        what = "producer/date_col 必须有一个为空"
    elif expected == "rows":
        ok = (back_m.get("rows") is not None) and (int(back_m["rows"]) != len(back))
        what = "manifest rows 必须 != 实读行数"
    elif expected == "quality":
        ok = null_keys > 0
        what = "主键 sample_id 必须含至少一个空值"
    else:
        ok = True
        what = "(无自检规则)"
    if not ok:
        print("    ❌ 自检失败：%s —— 用例是干净的，不能拿来测这道闸" % what)
        raise SystemExit(3)
    print("    ✅ 自检通过：%s" % what)
    return d


def check_catalog(before, label):
    """每闸测完都复核 catalog，返回差异列表。"""
    now = snapshot()
    d = diff_snap(before, now)
    if d:
        print("    ⚠️ catalog 有变化: %s" % d)
    else:
        print("    catalog 无变化 ✅")
    return d


_cleaned = [False]


def _cleanup(verbose=True):
    """无条件清理。可被 atexit 反复调用（幂等）。"""
    if _cleaned[0]:
        return
    _cleaned[0] = True
    if verbose:
        print()
        print("=" * 78)
        print("清理")
        print("=" * 78)
    shutil.rmtree(INBOX / "testneg", ignore_errors=True)
    for p in (INBOX / "osint1",):
        if p.exists() and not any(x.is_dir() for x in p.iterdir()):
            shutil.rmtree(p, ignore_errors=True)
    # 误入 catalog 的 testneg__*（闸若有洞会漏进来）
    try:
        d = json.loads(CATALOG.read_text(encoding="utf-8"))
        tb = d.get("tables") or {}
        bad = [k for k in tb if k.startswith("testneg__")]
        if bad:
            for k in bad:
                del tb[k]
            CATALOG.write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")
            if verbose:
                print("  从 catalog 清掉误入: %s" % bad)
    except (OSError, ValueError):
        pass
    bad_dir = CURATED / "testneg"
    if bad_dir.exists():
        shutil.rmtree(bad_dir, ignore_errors=True)
        if verbose:
            print("  从 _curated 清掉误入: testneg")
    if verbose:
        print("  已清 testneg: %s" % (not (INBOX / "testneg").exists()))
        print("  收件箱剩余: %s" % [x.name for x in INBOX.iterdir()
                                  if x.is_dir() and not x.name.startswith("_")])


def main():
    # ── 记录测试前状态 ──
    print("=" * 78)
    print("测试前状态")
    print("=" * 78)
    base = snapshot()
    print("  总表数 %d / curated %d" % (base["total"], base["curated"]))
    for k in sorted(base["status"]):
        print("    %-32s %-7s %s" % (k, base["rows"].get(k), base["status"][k]))

    # 目标侧原数据哈希（防闸有 bug 覆盖）
    kg_part = CURATED / "osint1" / "kg_atoms" / "part_0000.parquet"
    kg_hash = hashlib.sha256(kg_part.read_bytes()).hexdigest() if kg_part.exists() else None
    print("  目标侧 kg_atoms sha256: %s..." % (kg_hash or "N/A")[:32])

    # ── 用例定义：一道闸一个 ──
    cases = [
        ("g1_contract", "闸① 契约", dict(override={"producer": ""}),
         "只缺 producer（其它字段全对）"),
        ("g2_rows", "闸② 数据可读", dict(override={"rows": 999}),
         "只行数不符（3 个字段全对、字段齐全）"),
        ("g3_quality", "闸③ 质量", dict(nrows=3, key_null=True),
         "只主键含 1 个空（行数对得上、字段齐全）"),
    ]

    # ── 逐闸执行 ──
    for name, gate, kw, why in cases:
        print()
        print("=" * 78)
        print("%s —— %s" % (gate, why))
        print("=" * 78)
        d = make_case(name, **kw)
        rc, out = run([PY, "-X", "utf8", "-m", "data_hub", "ingest", "--scan"])
        scan_status = None
        try:
            arr = json.loads(out)
            me = [x for x in arr if x.get("dataset") == name]
            if me:
                scan_status = me[0].get("status")
                print("  预检: %s  %s" % (scan_status, me[0].get("gate") or ""))
        except (ValueError, IndexError):
            print("  预检输出解析失败: %s" % out[:200])
        rc2, out2 = run([PY, "-X", "utf8", "-m", "data_hub",
                         "ingest", "--from", "testneg/" + name])
        real_gate, real_status = None, None
        try:
            j = json.loads(out2)
            real_status = j.get("status")
            real_gate = j.get("gate")
            print("  真跑: %s  %s" % (real_status, real_gate or ""))
            for i in (j.get("issues") or []):
                print("        - %s" % i)
        except ValueError:
            print("  真跑输出解析失败: %s" % out2[:200])
        alive = d.exists()
        print("  收件箱原物: %s" % ("还在 ✅" if alive else "❌ 不在了"))
        catdiff = check_catalog(base, name)
        results.append({
            "闸": gate, "用例": name, "预检": scan_status, "真跑": real_status,
            "真跑闸": real_gate, "原地保留": alive, "catalog变化": catdiff,
        })

    # ── 闸④（不在预检里）──
    print()
    print("=" * 78)
    print("闸④ 幂等 —— 同名已存在且不带 --replace")
    print("=" * 78)
    acc = None
    for p in (INBOX / "_accepted").glob("*/manifest.json"):
        if "osint1_kg_atoms" in str(p.parent):
            acc = p.parent
            break
    if acc:
        tgt = INBOX / "osint1" / "kg_atoms"
        if tgt.exists():
            shutil.rmtree(tgt)
        shutil.copytree(acc, tgt)
        print("  从留档复制: %s" % acc.name)
        rc, out = run([PY, "-X", "utf8", "-m", "data_hub", "ingest", "--scan"])
        scan4 = None
        try:
            arr = json.loads(out)
            me = [x for x in arr if x.get("dataset") == "kg_atoms"]
            scan4 = me[0].get("status") if me else None
        except (ValueError, IndexError):
            pass
        print("  预检: %s（闸④ 要看目标目录，预检不查，ready 是合理的）" % scan4)
        rc2, out2 = run([PY, "-X", "utf8", "-m", "data_hub",
                         "ingest", "--from", "osint1/kg_atoms"])
        try:
            j = json.loads(out2)
            print("  真跑: %s  %s" % (j.get("status"), j.get("gate")))
            for i in (j.get("issues") or []):
                print("        - %s" % i[:100])
            r4, g4 = j.get("status"), j.get("gate")
        except ValueError:
            r4, g4 = None, None
        # 目标侧哈希未变
        kg_hash2 = hashlib.sha256(kg_part.read_bytes()).hexdigest() if kg_part.exists() else None
        same = kg_hash == kg_hash2
        print("  目标侧 kg_atoms sha256: %s" % ("未变 ✅" if same else "❌ 变了！"))
        alive = tgt.exists()
        print("  收件箱原物: %s" % ("还在 ✅" if alive else "❌ 不在了"))
        catdiff = check_catalog(base, "g4")
        results.append({
            "闸": "闸④ 幂等", "用例": "dup_kg_atoms", "预检": scan4, "真跑": r4,
            "真跑闸": g4, "原地保留": alive, "catalog变化": catdiff,
            "哈希未变": same,
        })
        shutil.rmtree(tgt, ignore_errors=True)

    # ── 清理（也注册了 atexit，异常退出时同样会跑）──
    _cleanup(verbose=True)

    # ── 最终复核 ──
    print()
    print("=" * 78)
    print("清理后复核（应与测试前完全一致）")
    print("=" * 78)
    fin = snapshot()
    d = diff_snap(base, fin)
    print("  总表数 %d / curated %d" % (fin["total"], fin["curated"]))
    print("  与测试前差异: %s" % (d if d else "无 ✅"))
    kg_hash3 = hashlib.sha256(kg_part.read_bytes()).hexdigest() if kg_part.exists() else None
    print("  目标侧 kg_atoms sha256: %s" % ("未变 ✅" if kg_hash == kg_hash3 else "❌ 变了！"))

    # ── 汇总表 ──
    print()
    print("=" * 78)
    print("汇总")
    print("=" * 78)
    print("  %-14s %-16s %-14s %-10s %-10s %s" % ("闸", "用例", "预检", "真跑", "原地", "catalog"))
    for r in results:
        print("  %-14s %-16s %-14s %-10s %-10s %s" % (
            r["闸"], r["用例"], str(r["预检"]), str(r["真跑"]),
            "✅" if r["原地保留"] else "❌",
            "无变化" if not r["catalog变化"] else str(r["catalog变化"])))

    ok = (all(r["真跑"] == "rejected" for r in results)
          and all(r["原地保留"] for r in results)
          and not any(r["catalog变化"] for r in results)
          and not d)
    print()
    print("总体: %s" % ("全部通过 ✅" if ok else "有项不通过 ❌"))
    return 0 if ok else 1


if __name__ == "__main__":
    # 自检失败会 SystemExit(3)，那时还没走到清理段。
    # 注册 atexit 保证任何退出路径（正常 / SystemExit / 未捕获异常）都清理干净，
    # 否则 CI 里自检一失败就留垃圾，下次跑还可能撞名误判。
    atexit.register(lambda: _cleanup(verbose=False))
    sys.exit(main())
