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


EVENT_PAGE = ROOT / "portal" / "event_impact.html"
"""追加（t133）：准入横幅 tradable / tradable_reason 的四格判据。

四格（任务书）：
  1. tradable=true → 无横幅（show=false，DOM 里不出现警示元素）
  2. tradable=false + reason → 横幅出现且含中文原因
  3. 字段缺失 → 「不可判定（后端未返回 tradable）」，不许当 true
  4. 既有页面测试全绿（由整文件 pytest 计数体现）
另加：两页原因码映射必须一致（防"两处各写一遍"漂移）。
"""

SCENARIO_HARNESS = r"""
import fs from "node:fs";
import vm from "node:vm";
import assert from "node:assert/strict";

function loadPage(path, exportName, markers) {
  const html = fs.readFileSync(path, "utf8");
  let code;
  if (markers) {
    const m = html.match(new RegExp("/\\*" + markers[0] + "\\*/([\\s\\S]*?)/\\*" + markers[1] + "\\*/"));
    assert.ok(m, path + " 缺 " + markers.join("/") + " 标记段");
    code = m[1];
  } else {
    const blocks = [...html.matchAll(/<script(?![^>]*\bsrc=)[^>]*>([\s\S]*?)<\/script>/g)].map(x => x[1]);
    code = blocks.find(b => b.includes("window." + exportName));
    assert.ok(code, path + " 未找到导出 window." + exportName + " 的内联脚本");
  }
  const window = {};
  const sandbox = { window, console, Date, JSON, Math, String, Number, Array, Object, Boolean,
    parseFloat, parseInt, isFinite, isNaN, encodeURIComponent, decodeURIComponent,
    Error, TypeError, Promise, setTimeout: f => f(), clearTimeout: () => {},
    setInterval: () => 1, clearInterval: () => {},
    localStorage: { getItem: () => null, setItem: () => {}, removeItem: () => {} },
    document: undefined, fetch: () => Promise.reject(new Error("x")) };
  vm.createContext(sandbox);
  vm.runInContext(code, sandbox, { filename: path });
  const api = window[exportName];
  assert.ok(api, path + " 未导出 window." + exportName);
  return api;
}

const general = loadPage(process.argv[2], "GBT", null);
const event = loadPage(process.argv[3], "EVT", ["EVT_START", "EVT_END"]);

// ---- 判据 1：tradable=true → 不显示 ----
for (const [name, api] of [["general", general], ["event", event]]) {
  const b = api.tradableBanner({ tradable: true, tradable_reason: null });
  assert.equal(b.show, false, name + "：tradable=true 不得显示横幅");
  assert.equal(b.kind, "ok");
  assert.equal(b.text, "");
}

// ---- 判据 2：tradable=false + reason → 出现且含中文 ----
const CASES = [
  ["snapshot_not_reproducible", "快照不可复现（缺清单哈希）"],
  ["base_result_legacy", "基础结果来自旧版本，未带准入标记"],
];
for (const [name, api] of [["general", general], ["event", event]]) {
  for (const [code, zh] of CASES) {
    const b = api.tradableBanner({ tradable: false, tradable_reason: code });
    assert.equal(b.show, true, name + "：tradable=false 必须显示横幅");
    assert.equal(b.kind, "blocked");
    assert.ok(b.text.includes("不可交易"), name + "：横幅要写明不可交易：" + b.text);
    assert.ok(b.text.includes(zh), name + "：原因码 " + code + " 未映射成中文：" + b.text);
  }
  // 未知原因码要显式暴露，不静默
  const u = api.tradableBanner({ tradable: false, tradable_reason: "brand_new_code" });
  assert.ok(u.text.includes("未知原因码：brand_new_code"), name + "：未知原因码必须显式：" + u.text);
  // 缺原因码也不能空着
  const n = api.tradableBanner({ tradable: false, tradable_reason: null });
  assert.ok(n.text.includes("（后端未给出原因码）"), name + "：缺原因码要说明：" + n.text);
}

// ---- 判据 3：字段缺失 → 不可判定，不许当 true ----
for (const [name, api] of [["general", general], ["event", event]]) {
  for (const res of [{}, { tradable: undefined }, { tradable: null },
                     { tradable: "true" }, { tradable: 1 }]) {
    const b = api.tradableBanner(res);
    assert.equal(b.show, true, name + "：缺失/非布尔时必须显示横幅，不许静默当 true");
    assert.equal(b.kind, "unknown");
    assert.ok(b.text.includes("不可判定（后端未返回 tradable）"), name + "：文案不符：" + b.text);
  }
}

// ---- 附带：两页原因码映射必须一致（防两处各写一遍漂移）----
const g = general.TRADABLE_REASON_ZH, e = event.TRADABLE_REASON_ZH;
assert.deepEqual(Object.keys(g).sort(), Object.keys(e).sort(),
  "两页原因码键集合不一致：general=" + Object.keys(g) + " event=" + Object.keys(e));
for (const k of Object.keys(g)) {
  assert.equal(g[k], e[k], "原因码 " + k + " 的中文映射两页不一致");
}
assert.equal(general.TRADABLE_MISSING, event.TRADABLE_MISSING, "缺失文案两页不一致");

console.log("TRADABLE_OK");
"""


def test_tradable_banner_four_criteria(tmp_path):
    assert NODE, "node 缺失属环境问题，不算通过"
    h = tmp_path / "tradable_harness.mjs"
    h.write_text(SCENARIO_HARNESS, encoding="utf-8")
    proc = subprocess.run(
        [NODE, str(h), str(PAGE), str(EVENT_PAGE)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        stdin=subprocess.DEVNULL,
    )
    out = (proc.stdout or "") + (proc.stderr or "")
    assert proc.returncode == 0, "node 执行失败：\n" + out[-4000:]
    assert "TRADABLE_OK" in out


def test_tradable_banner_elements_exist():
    for page, eid in ((PAGE, 'id="tradable-banner"'), (EVENT_PAGE, 'id="trade-tradable"')):
        html = page.read_bytes().decode("utf-8")
        assert eid in html, "%s 缺少横幅容器 %s" % (page.name, eid)
        assert "tradableBanner" in html, "%s 未实现 tradableBanner" % page.name
