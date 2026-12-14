# -*- coding: utf-8 -*-
"""P0-2b：general_backtest.html 的三数 KPI + 并发 deduped 负控。

判据（任务书 t122）：
  1. 三个标签在 HTML 里都存在（静态断言）
  2. 「只买不卖」的假 summary → 渲染 买入 1 / 卖出 0 / 平仓 0，且不再出现「成交笔数」这一个笼统标签
  3. 缺字段负控：只含 n_trades 的旧 summary → 三数位都显示「（旧数据无此字段）」，**不许是 0**
  4. （事件页在 test_event_impact_page.py 里测）
  5. deduped 负控：{"ok":true,"status":"running","deduped":true} → 不渲染 KPI，只显示仍在进行

实现分两层：
  · 静态层：纯 Python 读文件（标签、常量、分支是否真的写进页面）；
  · 执行层：node + vm 跑页面里那段真实 JS（`window.GBT`），断言 buildKpis / classify / tick 的行为。
    —— 不复制逻辑、不 mock 被测函数，跑的就是浏览器会跑的那段代码。
"""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
PAGE = ROOT / "portal" / "general_backtest.html"
NODE = shutil.which("node")

OLD_MISSING = "（旧数据无此字段）"


@pytest.fixture(scope="module")
def html() -> str:
    assert PAGE.is_file(), "页面不存在：%s" % PAGE
    raw = PAGE.read_bytes()
    assert not raw.startswith(b"\xef\xbb\xbf"), "页面不应带 UTF-8 BOM"
    text = raw.decode("utf-8")
    assert text.count("\r\n") == text.count("\n") > 0, "页面应为 CRLF 行尾（gitattributes: portal/*.html）"
    return text


# ---------------------------------------------------------------- 静态层（判据 1）
def test_three_labels_present(html):
    for label in ("买入笔数", "卖出笔数", "平仓往返"):
        assert '"%s"' % label in html, "KPI 标签缺失：%s" % label
    assert OLD_MISSING in html, "缺字段文案常量缺失"


def test_legacy_label_explains_n_trades(html):
    """n_trades 必须在副标题里作为「旧字段」出现，不能直接占据三数位。"""
    assert "旧字段 n_trades=" in html
    assert "同义，仅作对照" in html


def test_deduped_is_captured_and_surfaced(html):
    assert "out.deduped = json.deduped === true;" in html, "classify 未提取 deduped（200+running 场景会误判完成）"
    assert "deduped：" in html, "轮询行未提示 deduped"
    assert "KPI 待 status=done 后再渲染" in html, "未声明 running 阶段不渲染 KPI"


# ---------------------------------------------------------------- 执行层
HARNESS = r"""
import fs from "node:fs";
import vm from "node:vm";
import assert from "node:assert/strict";

const html = fs.readFileSync(process.argv[2], "utf8");
// 取包含 window.GBT 的那段内联 <script>（页面只有一个主脚本，但按内容定位更稳）
const blocks = [...html.matchAll(/<script(?![^>]*\bsrc=)[^>]*>([\s\S]*?)<\/script>/g)].map(m => m[1]);
const body = blocks.find(b => b.includes("window.GBT"));
assert.ok(body, "未找到包含 window.GBT 的内联脚本");

const window = {};
const sandbox = {
  window, console, Date, JSON, Math, String, Number, Array, Object, Boolean,
  parseFloat, parseInt, isFinite, isNaN, encodeURIComponent, decodeURIComponent,
  Error, TypeError, Promise, setTimeout: f => f(), clearTimeout: () => {},
  setInterval: () => 1, clearInterval: () => {},
  localStorage: { getItem: () => null, setItem: () => {}, removeItem: () => {} },
  document: undefined
};
vm.createContext(sandbox);
vm.runInContext(body, sandbox, { filename: "general_backtest.inline.js" });
const G = window.GBT;
assert.ok(G, "页面未导出 window.GBT");

function kpi(label, summary) {
  const row = G.buildKpis(summary).find(r => r[0] === label);
  assert.ok(row, "缺 KPI 行：" + label);
  return { value: row[1], sub: row[2] };
}

// ---- 判据 2：只买不卖 ----
const BUY_ONLY = { n_buys: 1, n_sells: 0, n_round_trips: 0, n_trades: 0,
                   avg_invested_pct: 5.0, total_return_pct: -0.1003, max_drawdown_pct: -0.1248 };
assert.equal(kpi("买入笔数", BUY_ONLY).value, 1);
assert.equal(kpi("卖出笔数", BUY_ONLY).value, 0);
assert.equal(kpi("平仓往返", BUY_ONLY).value, 0);
assert.equal(kpi("平仓往返", BUY_ONLY).sub, "旧字段 n_trades=0（同义，仅作对照）");
// 不再有笼统的「成交笔数」KPI
assert.equal(G.buildKpis(BUY_ONLY).filter(r => r[0] === "成交笔数").length, 0,
  "不应再出现笼统的『成交笔数』KPI 标签");

// ---- 判据 3：旧 job 只含 n_trades ----
const LEGACY = { n_trades: 0, avg_invested_pct: 5.0, total_return_pct: 0, max_drawdown_pct: 0 };
for (const label of ["买入笔数", "卖出笔数", "平仓往返"]) {
  const r = kpi(label, LEGACY);
  assert.equal(r.value, "（旧数据无此字段）", label + " 缺字段时不得显示 0/其他值");
  assert.notEqual(r.value, 0, label + " 不得显示 0");
}
assert.equal(kpi("平仓往返", LEGACY).sub, "旧字段 n_trades=0（同义，仅作对照）",
  "旧字段值只能出现在副标题，供人对照");

// 完全空的 summary：三数同样是缺字段，不是 0
for (const label of ["买入笔数", "卖出笔数", "平仓往返"]) {
  assert.equal(kpi(label, {}).value, "（旧数据无此字段）", label + " 空 summary 不得显示 0");
}

// ---- 判据 5：deduped 是 200 + running ----
const cls = G.classify(200, JSON.stringify({ ok: true, status: "running", deduped: true }));
assert.equal(cls.kind, "running", "deduped 响应必须归类为 running（不是 done/ok 即完成）");
assert.equal(cls.deduped, true, "deduped 未提取");
assert.equal(cls.status, "running");

// 驱动真实 tick()：注入 fetch/ui，确认 running 时不渲染 KPI、只更新状态行
const rec = { rendered: [], poll: [], errors: [] };
G.setUi({
  renderResult: (r, j) => rec.rendered.push({ r, j }),
  setPollLine: t => rec.poll.push(t),
  showError: (h, b) => rec.errors.push({ h, b }),
  hideResult: () => {}, renderParams: () => {}, renderHistory: () => {},
  renderHistoryResult: () => {}, pushHistory: () => {}, setReusedBadge: () => {}
});
G.setDeps({
  now: () => 1000,
  fetch: (url) => Promise.resolve({
    status: 200,
    text: () => Promise.resolve(JSON.stringify({ ok: true, status: "running", deduped: true }))
  })
});
G.state.job = "j-dedup-1";
G.state.jobStartedAt = 0;
await G.tick();

assert.equal(rec.rendered.length, 0, "status=running 时不得渲染 KPI/结果");
assert.equal(rec.errors.length, 0, "deduped 不是错误");
assert.ok(rec.poll.length > 0, "必须更新轮询状态行");
const line = rec.poll[rec.poll.length - 1];
assert.ok(line.includes("running"), "状态行应显示当前状态：" + line);
assert.ok(line.includes("deduped"), "状态行应点明 deduped（并发同输入复用同一 job）：" + line);
assert.ok(line.includes("KPI 待 status=done"), "状态行应说明 KPI 尚未渲染：" + line);

console.log("KPI_OK");
"""


def _run_harness(tmp_path: Path) -> str:
    assert NODE, "本机没有 node，执行层判据无法运行（这是环境缺失，不是通过）"
    h = tmp_path / "kpi_harness.mjs"
    h.write_text(HARNESS, encoding="utf-8")
    proc = subprocess.run(
        [NODE, str(h), str(PAGE)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        stdin=subprocess.DEVNULL,   # Windows: pytest 捕获期 stdin 已关，继承会 WinError 6
    )
    assert proc.returncode == 0, "node 执行失败：\nSTDOUT:\n%s\nSTDERR:\n%s" % (proc.stdout, proc.stderr)
    return proc.stdout


def test_kpi_render_and_negative_controls(tmp_path):
    out = _run_harness(tmp_path)
    assert "KPI_OK" in out
