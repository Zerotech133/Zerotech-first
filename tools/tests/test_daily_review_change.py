# -*- coding: utf-8 -*-
"""tools/daily_review.py 的「实质变化 + 停滞标记」判据回归（L1-1，2026-12-12）。

背景（老田 2026-12-12 拍板方案 A）：
  2026-11-23~12-11 的 80 席复盘卡，把日期换成 <DATE>、数字换成 <N> 后算 md5，
  80/80 席连续 ≥3 天同一 md5，60 席 12/12 天完全没变 —— 复盘退化成「每天重排同一段话」。
  本文件把两个判据钉死：
    ① 归一化 md5（日期/数字已替换）与上一复盘日相同 → 正文标 UNCHANGED；
    ② 连续（含当日）≥ STALL_MIN_DAYS(3) 天 UNCHANGED → _summary.json 的 stalled[]。

锁住的判据：
  1) `norm_body()` 把日期/数字替换掉；同一席 2026-12-03 与 2026-12-11 归一化后 md5 相同；
  2) 同一席 2026-12-02（607B 那批）与 2026-12-03 归一化后 md5 必须不同；
  3) ⑤ 标记行参与幂等：正文追加标记后再算 md5 不变（否则第二日必判 CHANGED）；
  4) compare_history：连续 3 天 → streak=3；2 天 → streak=2；内容变 → CHANGED；无历史 → BASELINE；
  5) 回放 2026-12-11（--from-history 语义，产物落 tmp）→ stalled[] 至少含
     DEV3/DEV2/DEV4/DEV5/DEV8/DOC1（实测连续 7 天同模板）；
  6) 安全阀：目标目录已有 *.md 且 day 不是今天 → SystemExit，且原文件一个字节不动；
  7) 回放不改历史：agent_platform/data/daily_review/2026-12-11/ 全部文件 sha256 前后一致。

真实历史目录只读；所有产物写 tmp_path。
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import time
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "tools" / "daily_review.py"
REAL = REPO_ROOT / "agent_platform" / "data" / "daily_review"
DAY = "2026-12-11"
PREV = "2026-12-10"
SEATS_STALLED = ["DEV3", "DEV2", "DEV4", "DEV5", "DEV8", "DOC1"]


def _load():
    spec = importlib.util.spec_from_file_location("_daily_review_l11", str(SCRIPT))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


DR = _load()


def _body(day: str, seat: str) -> str:
    return (REAL / day / (seat + ".md")).read_text(encoding="utf-8")


def _sha_tree(base: Path) -> dict:
    return {str(p.relative_to(base)).replace("\\", "/"): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(base.rglob("*")) if p.is_file()}


# ── 1) 归一化本身 ──────────────────────────────────────────────────────────
def test_norm_body_replaces_date_and_numbers():
    a = "# DEV3 每日复盘 2026-12-03\n\n*活动 35 次*\n"
    b = "# DEV3 每日复盘 2026-12-11\n\n*活动 7 次*\n"
    assert DR.norm_body(a) == DR.norm_body(b)
    assert "<DATE>" in DR.norm_body(a)
    assert "<N> 次" in DR.norm_body(a)


def test_marker_line_is_excluded_from_md5():
    base = "# X 每日复盘 2026-12-11\n\n**① 我今天有没有任务**：✅ 有任务\n"
    with_mark = base + "\n**⑤ 实质变化**：UNCHANGED —— 连续 3 天未变。\n"
    assert DR.body_md5(base) == DR.body_md5(with_mark), "⑤ 标记行必须不参与 md5（否则第二日必判 CHANGED）"


# ── 2) 真实历史：12-03 == 12-11，12-02 != 12-03 ───────────────────────────
def test_real_history_1203_equals_1211():
    assert REAL.is_dir(), "真实复盘目录不存在：%s" % REAL
    h03 = DR.body_md5(_body("2026-12-03", "DEV3"))
    h11 = DR.body_md5(_body(DAY, "DEV3"))
    assert h03 == h11, "DEV3 的 2026-12-03 与 2026-12-11 归一化 md5 应相同：%s vs %s" % (h03, h11)


def test_real_history_1202_differs_from_1203():
    f02 = REAL / "2026-12-02" / "DEV3.md"
    assert f02.is_file(), "缺 2026-12-02/DEV3.md"
    assert f02.stat().st_size == 607, "2026-12-02/DEV3.md 应为 607B（那批旧模板），实测 %d" % f02.stat().st_size
    h02 = DR.body_md5(f02.read_text(encoding="utf-8"))
    h03 = DR.body_md5(_body("2026-12-03", "DEV3"))
    assert h02 != h03, "12-02（607B 那批）与 12-03 必须判 CHANGED，实际 md5 相同：%s" % h02


# ── 3) compare_history 的三态与连续天数 ───────────────────────────────────
def _mk_day(root: Path, day: str, seat: str, text: str) -> None:
    d = root / day
    d.mkdir(parents=True, exist_ok=True)
    (d / (seat + ".md")).write_text(text, encoding="utf-8")


TMPL = "# %s 每日复盘 %s\n\n**① 我今天有没有任务**：✅ 有任务\n\n*活动 %d 次*\n"


def test_compare_history_streak_three(tmp_path):
    for d, n in (("2026-03-02", 3), ("2026-03-03", 9), ("2026-03-04", 1)):
        _mk_day(tmp_path, d, "S1", TMPL % ("S1", d, n))       # 数字不同 → 归一化后相同
    h = DR.body_md5(TMPL % ("S1", "2026-03-04", 1))
    cmp = DR.compare_history("2026-03-04", "S1", h, tmp_path)
    assert cmp["state"] == "UNCHANGED"
    assert cmp["streak"] == 3
    assert cmp["since"] == "2026-03-02"
    assert cmp["prev"] == "2026-03-03"


def test_compare_history_streak_two_below_threshold(tmp_path):
    for d in ("2026-03-03", "2026-03-04"):
        _mk_day(tmp_path, d, "S1", TMPL % ("S1", d, 5))
    h = DR.body_md5(TMPL % ("S1", "2026-03-04", 5))
    cmp = DR.compare_history("2026-03-04", "S1", h, tmp_path)
    assert cmp["state"] == "UNCHANGED" and cmp["streak"] == 2, "2 天不应触发 stalled（阈值 3）"


def test_compare_history_changed(tmp_path):
    _mk_day(tmp_path, "2026-03-03", "S1", TMPL % ("S1", "2026-03-03", 5) + "\n**新证据**：落库 1 条\n")
    h = DR.body_md5(TMPL % ("S1", "2026-03-04", 5))
    cmp = DR.compare_history("2026-03-04", "S1", h, tmp_path)
    assert cmp["state"] == "CHANGED" and cmp["streak"] == 1


def test_compare_history_baseline(tmp_path):
    cmp = DR.compare_history("2026-03-04", "S1", "deadbeef", tmp_path)
    assert cmp["state"] == "BASELINE"


# ── 4) 安全阀：不许覆盖历史目录 ───────────────────────────────────────────
def test_guard_refuses_existing_history_dir(tmp_path):
    root = tmp_path / "root"
    d = root / "2020-01-01"
    d.mkdir(parents=True)
    (d / "A0.md").write_text("# A0 每日复盘 2020-01-01\n", encoding="utf-8")
    before = (d / "A0.md").read_bytes()
    with pytest.raises(SystemExit) as ei:
        DR._guard_out_dir(d, "2020-01-01", root)
    assert "拒绝覆盖历史复盘目录" in str(ei.value)
    assert (d / "A0.md").read_bytes() == before, "守卫报错时不得动原文件"


def test_guard_allows_outside_root(tmp_path):
    """仓外回放目录可反复重跑（不在复盘根下 → 不拦）。"""
    root = tmp_path / "root"
    root.mkdir()
    out = tmp_path / "replay"
    out.mkdir()
    (out / "A0.md").write_text("# x\n", encoding="utf-8")
    DR._guard_out_dir(out, "2020-01-01", root)        # 不抛


def test_guard_allows_today(tmp_path):
    root = tmp_path / "root"
    d = root / "today"
    d.mkdir(parents=True)
    (d / "A0.md").write_text("# x\n", encoding="utf-8")
    DR._guard_out_dir(d, time.strftime("%Y-%m-%d"), root)   # 今日重跑必须放行，不抛


# ── 5) 回放 2026-12-11：stalled[] 必须含实测 6 席，且历史零改动 ───────────
def test_replay_20261211_stalled_contains_measured_seats(tmp_path):
    assert REAL.is_dir(), "真实复盘目录不存在：%s" % REAL
    hist = REAL / DAY
    before = _sha_tree(hist)
    out = tmp_path / "replay"
    s = DR.run(daily_dir=out, day=DAY, from_history=True, emit_heartbeat=False, root=REAL)
    after = _sha_tree(hist)
    assert before == after, "回放不得改动历史目录：%s" % hist

    stalled = s["stalled"]
    missing = [x for x in SEATS_STALLED if x not in stalled]
    assert not missing, "stalled 缺实测停滞席：%r（stalled=%r）" % (missing, stalled)
    assert s["day"] == DAY and s["n"] >= 80
    # 每席 stalled 的 streak 必须 ≥ 阈值，且 md 里落 ⑤ UNCHANGED 行
    det = {d["agent_id"]: d for d in s["stalled_detail"]}
    for seat in SEATS_STALLED:
        assert det[seat]["streak"] >= DR.STALL_MIN_DAYS, "%s streak=%s 未达阈值" % (seat, det[seat]["streak"])
        md = (out / (seat + ".md")).read_text(encoding="utf-8")
        assert DR.CHANGE_MARK + "：UNCHANGED" in md, "%s 的 md 未标 UNCHANGED" % seat
    # 反例：ARCH1 当日确实变了，不得进 stalled
    assert "ARCH1" not in stalled, "ARCH1 12-11 与 12-10 不同，不应被判停滞"
    assert DR.CHANGE_MARK + "：CHANGED" in (out / "ARCH1.md").read_text(encoding="utf-8")
    # summary 契约：老字段不能被新判据挤掉（下游 weekly_report / backfill 依赖）
    for k in ("day", "n", "no_task", "depts"):
        assert k in s, "summary 丢了老字段 %s" % k
    payload = json.loads((out / "_summary.json").read_text(encoding="utf-8"))
    assert payload["stalled"] == s["stalled"]


def test_replay_is_idempotent_same_day(tmp_path):
    """同一天连跑两次：⑤ 标记不得自我累积，stalled 结果一致。"""
    out = tmp_path / "replay2"
    s1 = DR.run(daily_dir=out, day=DAY, from_history=True, emit_heartbeat=False, root=REAL)
    md1 = (out / "DEV3.md").read_text(encoding="utf-8")
    s2 = DR.run(daily_dir=out, day=DAY, from_history=True, emit_heartbeat=False, root=REAL)
    md2 = (out / "DEV3.md").read_text(encoding="utf-8")
    assert md1 == md2, "第二次回放的正文应与第一次逐字相同（标记幂等）"
    assert s1["stalled"] == s2["stalled"]
    assert md2.count(DR.CHANGE_MARK) == 1, "⑤ 标记只能出现一次，实际 %d" % md2.count(DR.CHANGE_MARK)
