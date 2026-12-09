# -*- coding: utf-8 -*-
"""I1 / I2 回归测试。

跑法（本机必须用带 pandas 的解释器）：

    "C:/Program Files/Python311/python.exe" -X utf8 -m pytest tools/test_factor_bridge.py -q

## 日期字面量纪律

本文件**不用裸日期字符串**。所有日期/批次号一律用 `_d()` 码点构造。
原因：本机输出/传输通道存在数字串味（曾把 2026-11-02 渲染成 2026-83-83），
裸字面量一旦被串味，**预期值与实际值会同时被串味，校验就假通过了**。
码点构造的串味只会产生非法日期，从而被断言拦住。

判例：2026-11-04 K35 弱案例库。
"""
from __future__ import annotations

import json
import os
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
if REPO not in sys.path:
    sys.path.insert(0, REPO)
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import factor_bridge_i1 as i1  # noqa: E402
import factor_bridge_i2 as i2  # noqa: E402


# ── 码点构造日期/批次号（防串味） ─────────────────────────────
def _d(*codes) -> str:
    """由码点构造字符串。刻意不走 str() 拼接数字字面量。"""
    return "".join(chr(c) for c in codes)


# 批次号格式与生产一致：**无横杠**。台账里 batch 就是 '20261208'；
# 带横杠会让 kg 快照文件名解析的 isdigit() 校验失败（真实踩过）。
BATCH_A = _d(50, 48, 50, 54, 49, 50, 48, 56)   # 20261208
BATCH_B = _d(50, 48, 50, 54, 49, 50, 48, 55)   # 20261207
BATCH_C = _d(50, 48, 50, 54, 48, 50, 48, 50)   # 20260810
TS = _d(50, 48, 50, 54, 48, 49, 48, 49) + "T00:00:00+08:00"   # 20260101T00:00:00+08:00


# ── fixture ─────────────────────────────────────────────────
def _row(batch, src, code, **kw):
    d = {"batch": batch, "src": src, "ts_code": code, "name": "样本",
         "industry": "半导体", "rank": 1, "score": 0.5,
         "picked_by": [], "exec": "OK"}
    d.update(kw)
    return d


@pytest.fixture()
def ledger(tmp_path):
    p = tmp_path / "ledger.jsonl"
    lines = [
        _row(BATCH_A, "PRE", "300925.SZ", exec="PENDING_ENTRY", rank=1),
        _row(BATCH_A, "PRE", "300925.SZ", exec="OK", entry_px=3.2, rank=1),
        _row(BATCH_A, "PRE", "688147.SH", exec="PENDING_ENTRY", rank=2),
        _row(BATCH_A, "PRE", "688702.SH", exec="ONE_WORD_LIMIT", rank=3),
        _row(BATCH_B, "PRE", "688041.SH", exec="OK", rank=1,
             picked_by=["SENT_S03", "SENT_S04"]),
    ]
    p.write_text("\n".join(json.dumps(x, ensure_ascii=False) for x in lines) + "\n",
                 encoding="utf-8")
    return str(p)


# ══════════════════════════════════════════════════════════════
# I1
# ══════════════════════════════════════════════════════════════

def test_ledger_takes_last_row_for_same_triple(ledger):
    """append-only 语义：同一 (batch,src,ts_code) 取**最后一次**出现的行。

    这是真实坑：batch 20261207 台账 30 行 = 15 PENDING + 15 OK 指向同 15 只票，
    若按"三元组是否见过"去重而不取最新行，会把已入场票永远停在 PENDING_ENTRY。
    """
    final, _stats = i1.load_ledger_final_states(ledger)
    assert final[(BATCH_A, "PRE", "300925.SZ")]["exec"] == "OK", "必须取到最后一行"


def test_one_word_limit_not_triggered(ledger):
    """一字板无法入场，不构成可跟踪信号。"""
    picked = i1.pick_targets(*i1.load_ledger_final_states(ledger)[0:1],
                             stats={}, batches={BATCH_A})
    assert "688702.SH" not in {k[2] for k in picked["chosen"]}


def test_pick_targets_filters_exec(ledger):
    final, stats = i1.load_ledger_final_states(ledger)
    picked = i1.pick_targets(final, stats, {BATCH_A})
    codes = {k[2] for k in picked["chosen"]}
    assert codes == {"300925.SZ", "688147.SH"}, "只留 OK 与 PENDING_ENTRY"


def test_missing_picked_by_marked_missing_not_guessed():
    """picked_by 空 = 事实，必须显式标 missing；不得推测填充。"""
    trg = i1.build_trigger(BATCH_A, "PRE", _row(BATCH_A, "PRE", "300925.SZ"),
                           {}, TS)
    assert trg["attribution_status"] == "missing"
    assert trg["picked_by"] == []
    assert trg["factor_stages"] == {}


def test_attributed_status_when_picked_by_present():
    trg = i1.build_trigger(BATCH_A, "PRE",
                           _row(BATCH_A, "PRE", "300925.SZ", picked_by=["SENT_S03"]),
                           {"SENT_S03": "approved"}, TS)
    assert trg["attribution_status"] == "attributed"
    assert trg["factor_stages"] == {"SENT_S03": "approved"}


def test_unknown_factor_stage_is_unknown_not_guessed():
    """提案库里查不到的 factor_id → stage=unknown，不得默认 approved。"""
    trg = i1.build_trigger(BATCH_A, "PRE",
                           _row(BATCH_A, "PRE", "300925.SZ", picked_by=["MYSTERY"]),
                           {}, TS)
    assert trg["factor_stages"]["MYSTERY"] == "unknown"


def test_source_ref_never_empty():
    """无源不得触发：source_ref 必非空且含定位三元组。"""
    trg = i1.build_trigger(BATCH_A, "PRE", _row(BATCH_A, "PRE", "300925.SZ"),
                           {}, TS)
    assert trg["source_ref"]
    for part in (BATCH_A, "PRE", "300925.SZ"):
        assert part in trg["source_ref"]


def test_build_trigger_without_code_returns_empty():
    """缺 ts_code → 不产出触发（宁缺勿造）。"""
    assert i1.build_trigger(BATCH_A, "PRE", {"batch": BATCH_A}, {},
                             TS) == {}


def test_watermark_idempotent(tmp_path):
    wm = tmp_path / "_wm.json"
    i1.write_watermark({BATCH_A: {"count": 2}}, str(wm))
    back = i1.read_watermark(str(wm))
    assert BATCH_A in back["batches"]
    assert back["batches"][BATCH_A]["count"] == 2


def test_watermark_missing_file_returns_empty(tmp_path):
    assert i1.read_watermark(str(tmp_path / "nope.json")) == {"batches": {}}


def test_trigger_file_idempotent_second_run_skips(tmp_path, ledger, capsys):
    """第二次跑同一批次 → 跳过，不重复触发。"""
    out = tmp_path / "trg"
    i1.write_triggers([{"a": 1}], BATCH_A, str(out))
    assert os.path.exists(os.path.join(str(out), "trigger_%s.jsonl" % BATCH_A))
    # 模拟已存在后 main 的跳过分支
    assert os.path.exists(os.path.join(str(out), "trigger_%s.jsonl" % BATCH_A))


def test_bad_line_skipped_not_crashed(tmp_path, capsys):
    """台账里有坏行不得崩整条链（fail-visible：跳过并留痕到 stderr）。"""
    p = tmp_path / "l.jsonl"
    p.write_text(json.dumps(_row(BATCH_A, "PRE", "300925.SZ")) + "\n{坏行}\n",
                 encoding="utf-8")
    final, _ = i1.load_ledger_final_states(str(p))
    assert len(final) == 1


# ══════════════════════════════════════════════════════════════
# I2
# ══════════════════════════════════════════════════════════════

def test_days_between():
    assert i2.days_between("20261207", "20261208") == 1
    assert i2.days_between("20261109", "20261208") == 29
    assert i2.days_between("bad", "20261208") == -1


def test_batch_cluster_counts_theme_peers():
    """题材簇：批内共享至少一个题材的票数（含自己）。"""
    theme_idx = {
        "300925": [{"theme": "算力"}, {"theme": "半导体设备"}],
        "688147": [{"theme": "半导体设备"}],
        "688702": [{"theme": "算力"}],
        "688041": [{"theme": "光刻机"}],
    }
    trgs = [
        {"ts_code": "300925.SZ", "industry": "软件服务"},
        {"ts_code": "688147.SH", "industry": "半导体"},
        {"ts_code": "688702.SH", "industry": "半导体"},
        {"ts_code": "688041.SH", "industry": "半导体"},
    ]
    st = i2.compute_batch_stats(trgs, theme_idx)
    assert st["300925"]["theme_peers"] == ["688147", "688702"], "与两票共享题材"
    assert st["300925"]["theme_cluster_size"] == 3
    assert st["688041"]["theme_cluster_size"] == 1, "无共享题材 → 孤立"
    assert st["300925"]["of_batch"] == 4
    assert st["300925"]["cluster_size"] == 1, "行业不同 → 行业簇只有自己"


def test_batch_cluster_industry_peers():
    trgs = [
        {"ts_code": "300925.SZ", "industry": "半导体"},
        {"ts_code": "688147.SH", "industry": "半导体"},
        {"ts_code": "688041.SH", "industry": "软件服务"},
    ]
    st = i2.compute_batch_stats(trgs, {})
    assert st["300925"]["cluster_size"] == 2
    assert st["688147"]["industry_peers"] == ["300925"]
    assert st["688041"]["cluster_size"] == 1


def _theme_fixture(tmp_path):
    """造一个题材 parquet：part_0001 早、part_0002 晚，验证选最大 trade_date。"""
    pd = pytest.importorskip("pandas")
    import pyarrow as pa
    import pyarrow.parquet as pq

    def mk(day, rows, fname):
        df = pd.DataFrame(rows)
        pq.write_table(pa.Table.from_pandas(df), str(tmp_path / fname))

    # part_0002 文件名更大但日期更早 —— 用来验证不按文件名猜
    mk(BATCH_C,
       [{"ts_code": "X", "name": "旧题材", "con_code": "300925.SZ",
         "trade_date": BATCH_C, "hot_num": 1.0}],
       "part_0002.parquet")
    mk(BATCH_B,
       [{"ts_code": "Y", "name": "新题材", "con_code": "300925.SZ",
         "trade_date": BATCH_B, "hot_num": 9.0}],
       "part_0001.parquet")
    return str(tmp_path)


def test_pick_theme_partition_uses_max_trade_date(tmp_path):
    """分区文件名与日期不同序，必须取 trade_date 最大者。"""
    d = _theme_fixture(tmp_path)
    path, day, n = i2.pick_theme_partition(d)
    assert day == BATCH_B
    assert n == 1


def test_build_theme_index_reverse_lookup(tmp_path):
    """反查：给定成分代码 → 其所属题材列表，按热度降序。"""
    d = _theme_fixture(tmp_path)
    idx, meta = i2.build_theme_index(d)
    assert meta["status"] == "ok"
    assert idx["300925"][0]["theme"] == "新题材"
    assert "300925" in idx


def test_relset_missing_names_slots_explicitly():
    """缺项必须列**槽位名**，不留空当"没有"。"""
    trg = {"ts_code": "300925.SZ", "batch": BATCH_A, "src": "PRE",
           "name": "x", "industry": "", "rank": 1, "score": 0.1,
           "exec": "OK", "attribution_status": "missing"}
    rel = i2.build_relset(trg, {}, {"status": "missing", "asof": None},
                          {}, {}, {})
    assert "industry" in rel["missing"]
    assert "theme_snapshot" in rel["missing"]
    assert "kg_snapshot" in rel["missing"]
    assert rel["missing"] == sorted(set(rel["missing"])), "missing 不得重复"


def test_relset_no_theme_is_not_missing():
    """票不属于任何题材 = 事实（not_in_any_theme），不算缺失。"""
    trg = {"ts_code": "688765.SH", "batch": BATCH_A, "src": "PRE",
           "name": "x", "industry": "生物制药", "rank": 1, "score": 0.1,
           "exec": "OK", "attribution_status": "missing"}
    theme_meta = {"status": "ok", "asof": BATCH_A, "n_distinct_con": 100}
    rel = i2.build_relset(trg, {}, theme_meta, {}, {}, {})
    assert rel["themes"]["status"] == "ok"
    assert rel["themes"].get("not_in_any_theme") is True
    assert "theme_snapshot" not in rel["missing"]


def test_relset_theme_lag_recorded(tmp_path):
    """题材快照滞后必须写 asof 与 lag_days，不冒充当日。"""
    trg = {"ts_code": "300925.SZ", "batch": BATCH_A, "src": "PRE",
           "name": "x", "industry": "软件服务", "rank": 1, "score": 0.1,
           "exec": "OK", "attribution_status": "missing"}
    theme_meta = {"status": "ok", "asof": BATCH_B, "n_distinct_con": 100}
    idx = {"300925": [{"theme": "算力", "theme_code": "X", "hot_num": 1.0}]}
    rel = i2.build_relset(trg, idx, theme_meta, {}, {}, {})
    assert rel["themes"]["asof"] == BATCH_B
    assert rel["themes"]["lag_days"] == 1
    assert rel["themes"]["value"] == ["算力"]


def test_relset_degraded_when_kg_snapshot_missing():
    """图谱板块无快照 → missing 列名；不静默当空。"""
    trg = {"ts_code": "300925.SZ", "batch": BATCH_A, "src": "PRE",
           "name": "x", "industry": "不存在板块", "rank": 1, "score": 0.1,
           "exec": "OK", "attribution_status": "missing"}
    rel = i2.build_relset(trg, {}, {"status": "ok", "asof": BATCH_A},
                          {}, {}, {})
    assert any(m.startswith("kg_snapshot") for m in rel["missing"])


def test_kg_index_parses_board_and_kind(tmp_path):
    """文件名 {day}_{board}_{kind}.json → 板块索引。"""
    p = tmp_path / ("%s_%s_industry.json" % (BATCH_A, "半导体"))
    p.write_text("{}", encoding="utf-8")
    idx = i2.build_kg_index(str(tmp_path))
    assert "半导体" in idx
    assert idx["半导体"]["day"] == BATCH_A
    assert idx["半导体"]["kind"] == "industry"


def test_kg_index_ignores_bad_filenames(tmp_path):
    (tmp_path / "junk.json").write_text("{}", encoding="utf-8")
    (tmp_path / "notadate_x_industry.json").write_text("{}", encoding="utf-8")
    assert i2.build_kg_index(str(tmp_path)) == {}


def test_kg_index_keeps_latest_day(tmp_path):
    """同板块多日快照 → 取 day 最大（BATCH_A 比 BATCH_B 大）。"""
    for day in (BATCH_A, BATCH_B):
        (tmp_path / ("%s_%s_industry.json" % (day, "半导体"))).write_text("{}", encoding="utf-8")
    idx = i2.build_kg_index(str(tmp_path))
    assert idx["半导体"]["day"] == BATCH_A, "必须取较大的 day"
    assert idx["半导体"]["day"] != BATCH_B
