# -*- coding: utf-8 -*-
"""T53 单测：merge_parquet 退出码拆分（rc=4 合法空目录 / rc=1 结构冲突）+ 调用侧按码分流。

只碰 tempfile 临时目录（桩 parquet），**不读不写** quant_backtest/data 真实数据根。
可独立跑：`python -B tools/test_merge_rc_split.py`，也可被 pytest 收集。

三条验收用例：
  A) 只有空目录 → merge rc=4 → refresh REPLACE **继续** → 校验通过 → 替换成功（rc=0）；
  B) ST_CONFLICT（一目录两表）→ merge rc=1 → refresh **立即阻断**（rc=1，live 不变）；
  C) 少 1 张表（62→61）→ 护栏 **必须拦住**（rc=1，live 仍 62 张）。
附加（直接打 merge_parquet 本体，不 mock）：
  D1) 只有空目录 → 真返回 4；
  D2) 一目录两套 schema → 真返回 1。

注意：count_source_rows / count_product_rows **不 mock** —— 它们读真实 footer，
mock 掉会把「旧层 62 张」量成「61 张」，护栏就等于没测（第一次写测时踩过这个坑）。
只 mock run_merge（只为控制退出码与 payload，省掉真合并的 20+ 分钟）。
"""
from __future__ import annotations

import importlib.util
import io
import shutil
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
FAILS = []
PASSED = [0]
_REAL_OUT = sys.stdout   # check() 直接写真实 stdout：Sandbox 里 sys.stdout 被换成了 StringIO


def _load(name, filename):
    spec = importlib.util.spec_from_file_location(name, str(HERE / filename))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def check(name, cond, detail=""):
    if cond:
        PASSED[0] += 1
        print("PASS %s" % name, file=_REAL_OUT, flush=True)
    else:
        FAILS.append((name, detail))
        print("FAIL %s  %s" % (name, detail), file=_REAL_OUT, flush=True)


def _pq_write(path, rows=2, col="x"):
    import pyarrow as pa
    import pyarrow.parquet as pq
    path.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(pa.table({col: list(range(rows))}), str(path))
    return path


def _flat(dirpath, n, rows=1):
    """在 dirpath 下平铺 n 个 parquet（每表 rows 行）——产物层/旧层都是这个形态。"""
    Path(dirpath).mkdir(parents=True, exist_ok=True)
    for i in range(n):
        _pq_write(Path(dirpath) / ("t%02d.parquet" % i), rows)
    return Path(dirpath)


def _payload(dirs):
    """按 dirs 的 status 反算 totals，形状与 merge_parquet 的 JSON 一致。"""
    tables = sum(int(d.get("tables") or 0) for d in dirs)
    rows = sum(int(d.get("rows") or 0) for d in dirs)
    t = {
        "dirs_selected": len(dirs),
        "tables": tables,
        "dirs_merged": sum(1 for d in dirs if d["status"] == "merged"),
        "dirs_planned": 0,
        "dirs_skipped": sum(1 for d in dirs if d["status"] in
                            ("skipped_all_empty", "skipped_schema_conflict",
                             "skipped_out_exists")),
        "dirs_empty": sum(1 for d in dirs if d["status"] == "skipped_all_empty"),
        "dirs_conflict": sum(1 for d in dirs if d["status"] == "skipped_schema_conflict"),
        "dirs_exists": sum(1 for d in dirs if d["status"] == "skipped_out_exists"),
        "dirs_failed": 0,
        "dirs_partial": 0,
        "files_in": tables,
        "files_failed": 0,
        "rows_out": rows,
    }
    return {"totals": t, "dirs": dirs}


class Sandbox:
    def __init__(self):
        self.root = Path(tempfile.mkdtemp(prefix="t53_"))
        self.saved = sys.stdout
        self.buf = io.StringIO()

    def __enter__(self):
        sys.stdout = self.buf
        return self

    def __exit__(self, *exc):
        sys.stdout = self.saved
        shutil.rmtree(self.root, ignore_errors=True)
        return False

    def out_text(self):
        return self.buf.getvalue()


def _rc(*, code, payload, src):
    """装好 run_merge 桩的 refresh_curated 模块。"""
    mod = _load("rc_t53_%s" % code, "refresh_curated.py")
    mod.run_merge = lambda *a, **k: (code, payload, "")
    return mod


def case_a_empty_dirs_continue():
    """A) 只有空目录（rc=4）→ 放行 → 校验通过 → 替换成功。"""
    with Sandbox() as sb:
        root = sb.root
        src = root / "src"
        _pq_write(src / "daily" / "a.parquet", 2)
        _pq_write(src / "daily_basic" / "b.parquet", 2)
        out = _flat(root / "curated", 2, rows=2)
        _flat(root / "curated.tmp", 2, rows=2)
        dirs = [
            {"dir": "daily", "status": "merged", "tables": 1, "rows": 2},
            {"dir": "daily_basic", "status": "merged", "tables": 1, "rows": 2},
            {"dir": "empty1", "status": "skipped_all_empty", "tables": 0, "rows": 0},
            {"dir": "empty2", "status": "skipped_all_empty", "tables": 0, "rows": 0},
        ]
        mod = _rc(code=4, payload=_payload(dirs), src=src)
        rc = mod.main(["--src", str(src), "--out", str(out), "--replace", "--no-log"])
        live = sorted(f.name for f in out.glob("*.parquet"))
        text = sb.out_text()
        check("A1 rc=4 时 REPLACE 继续并成功（rc=0）", rc == 0, "rc=%s" % rc)
        check("A2 空目录被显式记为「合法跳过」而不是失败",
              "exit=4" in text and "合法跳过" in text, text[-400:])
        check("A3 live 层被替换（2 张表在位）", live == ["t00.parquet", "t01.parquet"], str(live))


def case_b_conflict_blocks():
    """B) ST_CONFLICT（rc=1）→ 立即阻断，live 原样。"""
    with Sandbox() as sb:
        root = sb.root
        src = root / "src"
        _pq_write(src / "daily" / "a.parquet", 2)
        out = _flat(root / "curated", 2, rows=2)
        tmp = _flat(root / "curated.tmp", 1, rows=2)
        before = sorted(f.name for f in out.glob("*.parquet"))
        dirs = [
            {"dir": "daily", "status": "merged", "tables": 1, "rows": 2},
            {"dir": "two_tables", "status": "skipped_schema_conflict",
             "tables": 1, "rows": 2},
        ]
        mod = _rc(code=1, payload=_payload(dirs), src=src)
        rc = mod.main(["--src", str(src), "--out", str(out), "--replace", "--no-log"])
        after = sorted(f.name for f in out.glob("*.parquet"))
        text = sb.out_text()
        check("B1 rc=1（结构冲突）时 REPLACE 被阻断", rc == 1, "rc=%s" % rc)
        check("B2 live 层原样（未被替换）", after == before, "%s -> %s" % (before, after))
        check("B3 tmp 保留（可事后查）", tmp.exists(), str(tmp.exists()))
        check("B4 提示里点明「结构冲突」", "结构冲突" in text, text[-400:])


def case_c_table_shrink_guard():
    """C) 少 1 张表（62→61）→ 护栏拦住（即使 merge 已按 rc=4 放行）。"""
    with Sandbox() as sb:
        root = sb.root
        src = root / "src"
        for i in range(61):
            _pq_write(src / "daily" / ("s%02d.parquet" % i), 1)
        out = _flat(root / "curated", 62, rows=1)   # 旧层 62 张
        _flat(root / "curated.tmp", 61, rows=1)     # 新层 61 张
        dirs = [
            {"dir": "daily", "status": "merged", "tables": 61, "rows": 61},
            {"dir": "empty1", "status": "skipped_all_empty", "tables": 0, "rows": 0},
        ]
        mod = _rc(code=4, payload=_payload(dirs), src=src)
        rc = mod.main(["--src", str(src), "--out", str(out), "--replace", "--no-log"])
        n_live = len(list(out.glob("*.parquet")))
        text = sb.out_text()
        check("C1 少 1 张表时护栏拦住（rc=1）", rc == 1, "rc=%s" % rc)
        check("C2 live 层仍是 62 张（未被替换）", n_live == 62, "live=%s" % n_live)
        check("C3 失败原因写明「表数 61 < 旧层 62」", "表数 61 < 旧层 62" in text, text[-400:])


def case_d_merge_real_exit_codes():
    """D) 直接打 merge_parquet 本体：空目录→4；一目录两套 schema→1。"""
    with Sandbox() as sb:
        root = sb.root
        src = root / "src"
        (src / "empty_a").mkdir(parents=True)
        (src / "empty_b").mkdir(parents=True)
        _pq_write(src / "conflict" / "one.parquet", 2, col="x")
        _pq_write(src / "conflict" / "two.parquet", 2, col="y")   # 两套 schema
        mp = _load("mp_t53_d", "merge_parquet.py")
        rc_empty = mp.main(["--src", str(src), "--out", str(root / "out1"),
                            "--dirs", "empty_a", "empty_b"])
        check("D1 只有空目录时 merge_parquet 返回 4", rc_empty == 4, "rc=%s" % rc_empty)
        rc_conf = mp.main(["--src", str(src), "--out", str(root / "out2"),
                           "--dirs", "conflict"])
        check("D2 一目录两套 schema 时 merge_parquet 返回 1", rc_conf == 1, "rc=%s" % rc_conf)


def main():
    case_a_empty_dirs_continue()
    case_b_conflict_blocks()
    case_c_table_shrink_guard()
    case_d_merge_real_exit_codes()
    print()
    print("PASSED=%d FAILED=%d" % (PASSED[0], len(FAILS)))
    for name, detail in FAILS:
        print("  FAILED: %s  %s" % (name, detail[:200]))
    return 1 if FAILS else 0


if __name__ == "__main__":
    raise SystemExit(main())


# ── pytest 收集入口（T88 审计，2026-11-20）─────────────────────────────────
# 本文件是**脚本式**用例（`case_*` + `main()`），pytest 默认只收 `test_*` 开头的函数，
# 于是 `pytest tools/test_merge_rc_split.py` 收集到 0 个用例、rc=5 "no tests ran" ——
# 在 CI/批量回归里**等于什么都没跑**，比没有测试更糟（它不红）。
# 下面这些薄包装只做一件事：调用同名 case，并把新增的 FAILS 变成断言失败。
def _run_case(fn):
    before = len(FAILS)
    fn()
    assert len(FAILS) == before, "失败的子断言：%s" % (FAILS[before:],)


def test_case_a_empty_dirs_continue():
    _run_case(case_a_empty_dirs_continue)


def test_case_b_conflict_blocks():
    _run_case(case_b_conflict_blocks)


def test_case_c_table_shrink_guard():
    _run_case(case_c_table_shrink_guard)


def test_case_d_merge_real_exit_codes():
    _run_case(case_d_merge_real_exit_codes)
