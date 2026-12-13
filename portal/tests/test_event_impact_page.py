# -*- coding: utf-8 -*-
"""portal/event_impact.html 的静态检查 + 可注入 fetch 的交互测试。

两层：
  1. 静态层（本文件）：页面结构、路由常量、禁用项、必须出现的诚实边界文字；
  2. 交互层（node + vm）：把页面 <script> 抽出来，注入 fake fetch / fake ui，
     跑「输入校验 → 研究 → 草案 → 交易」的真实状态机，并显式模拟原生 `window.fetch`
     的 **接收者约束**（t91 真 Edge 踩过：裸 fetch 以 deps.fetch 调用 → Illegal invocation）。

契约以张松 t93 的 `event_study/result/v1`（逐事件行 + 覆盖率）为主；
曹操 t92 的池化形态（excess_curve / t_stat / pit）为可选——后端给才画。
两条形态各有夹具，确保「后端没给的东西页面不自己算」。
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
PAGE = ROOT / "portal" / "event_impact.html"


@pytest.fixture(scope="module")
def html() -> str:
    assert PAGE.is_file(), "页面不存在：%s" % PAGE
    raw = PAGE.read_bytes()
    assert not raw.startswith(b"\xef\xbb\xbf"), "页面不应带 UTF-8 BOM"
    text = raw.decode("utf-8")
    assert text.count("\r\n") == text.count("\n") > 0, "页面应为 CRLF（.gitattributes: portal/*.html）"
    return text


# ---------------------------------------------------------------- 静态层
def test_page_is_standalone_and_new(html):
    """只新建：不得引用/改写基础版与 bt2 的实现（只允许导航链接）。"""
    assert "/api/bt2_run" not in html
    assert "window.fetch(url, opts)" in html or "window.fetch(url,opts)" in html, \
        "默认 fetch 必须以 window 为接收者（t91 教训）"


def test_three_routes_are_wired_as_constants(html):
    for path in ("/api/event_impact/study", "/api/event_impact/signal_draft",
                 "/api/general_bt/submit", "/api/general_bt/result"):
        assert path in html, "缺少路由常量 %s" % path
    assert "CONFIG" in html and "后端定稿后只改一处" in html


def test_not_tradable_is_first_class(html):
    assert "NOT_TRADABLE" in html
    assert "不可交易" in html
    # 禁止把研究结论说成交易收益
    assert "事件影响=交易收益" not in html.replace(" ", "")
    assert "事件影响 = 交易收益" not in html


def test_two_tabs_exist(html):
    assert 'id="tab-a"' in html and 'id="tab-b"' in html
    assert 'id="panel-a"' in html and 'id="panel-b"' in html
    assert "事件影响研究" in html and "事件信号交易" in html


def test_pit_denominators_are_side_by_side(html):
    assert 'id="pit-body"' in html
    assert "n_with_true_timestamp" in html
    assert "n_date_only_proxy" in html
    assert "真实时戳" in html and "日粒度代理" in html


def test_coverage_and_events_tables_exist(html):
    for el_id in ('id="coverage-body"', 'id="events-body"', 'id="excess-body"',
                  'id="trade-rows"', 'id="rejected-body"'):
        assert el_id in html, "缺少 %s" % el_id
    for col in ("n_events", "n_return", "n_bench", "n_excess"):
        assert col in html, "覆盖表缺列 %s" % col


def test_no_baked_numbers(html):
    assert not re.search(r"excess_curve\s*[:=]\s*\[\s*\{", html), "不得内置超额数据"
    assert not re.search(r"\"mean_excess\"\s*:\s*-?\d", html), "不得内置池化数值"
    assert not re.search(r"total_return_pct\s*:\s*-?\d", html), "不得内置交易数值"


def test_unknown_maps_to_chinese_word(html):
    assert 'UNKNOWN_TEXT = "未知"' in html
    assert "ev-unk" in html
    assert "不补 0" in html


def test_no_popups_or_eval(html):
    for bad in ("alert(", "confirm(", "prompt(", "eval("):
        assert bad not in html, "页面禁止 %s" % bad


def test_external_resources_are_local_only(html):
    for m in re.finditer(r'(?:src|href)\s*=\s*"([^"]+)"', html):
        url = m.group(1)
        if url.startswith("data:"):
            continue
        assert url.startswith("/"), "外部资源禁止：%r" % url


# ---------------------------------------------------------------- 交互层
HARNESS = r"""
import fs from "node:fs";
import vm from "node:vm";
import assert from "node:assert/strict";

const htmlPath = process.argv[2];
const html = fs.readFileSync(htmlPath, "utf8");
const m = html.match(/\/\*EVT_START\*\/([\s\S]*?)\/\*EVT_END\*\//);
assert.ok(m, "页面缺 /*EVT_START*/ 标记段");

function makeLS() {
  const s = new Map();
  return { getItem: k => (s.has(k) ? s.get(k) : null), setItem: (k, v) => s.set(k, String(v)), removeItem: k => s.delete(k) };
}

// 严格接收者 fetch：this !== win 即抛 Illegal invocation（浏览器同约束）
function makeStrictFetch(win, routes) {
  const calls = [];
  function strict(url, opts) {
    if (this !== win) throw new TypeError("Failed to execute 'fetch' on 'Window': Illegal invocation");
    calls.push({ url: String(url), method: (opts && opts.method) || "GET" });
    const key = String(url).split("?")[0];
    const r = routes[key];
    if (!r) return Promise.resolve({ status: 404, text: () => Promise.resolve(JSON.stringify({ ok: false, error: "no such route: " + key })) });
    return Promise.resolve({ status: r.status, text: () => Promise.resolve(r.body) });
  }
  strict.calls = calls;
  return strict;
}

function fakeUi() {
  const rec = { errors: [], studies: [], drafts: [], trades: [], states: [], route: [] };
  return {
    rec,
    setRouteState: t => rec.route.push(t),
    setStudyState: t => rec.states.push(["study", t]),
    setTradeState: t => rec.states.push(["trade", t]),
    showError: (h, b) => rec.errors.push({ head: h, body: b }),
    clearError: () => {},
    renderStudy: (r, env) => rec.studies.push({ r, env }),
    renderDraft: (d, g) => rec.drafts.push({ d, g }),
    renderTrade: (r, job) => rec.trades.push({ r, job }),
  };
}

function loadPage(opts = {}) {
  const window = {};
  const strict = opts.strictRoutes ? makeStrictFetch(window, opts.strictRoutes) : null;
  if (strict) window.fetch = strict;
  const sandbox = {
    window, localStorage: makeLS(), document: undefined,
    setInterval: () => 1, clearInterval: () => {}, setTimeout: f => f(),
    fetch: strict || (() => Promise.reject(new Error("测试须注入 fetch"))),
    console, Date, JSON, Math, String, Number, Array, Object, parseFloat, parseInt, isFinite,
    encodeURIComponent, decodeURIComponent, Error, TypeError,
  };
  vm.createContext(sandbox);
  vm.runInContext(m[1], sandbox, { filename: "event_impact.inline.js" });
  assert.ok(window.EVT, "页面未导出 window.EVT");
  return window.EVT;
}

// ---- 夹具：张松 t93 形态（逐事件行 + 覆盖率，无池化）----
const ZHANGSONG = {
  schema: "event_study/result/v1", kind: "event_study", tradability: "not_assumed",
  engine_version: "event_study/0.1", benchmark_version: "bench/0.1", asof: "20251231",
  snapshot: { sha256: "abc123", bar_count: 1200, source: "manifest" },
  results: [
    { event_id: "E1", symbol: "600000.SH", effective_at: "20250303 21:40", anchor: "close",
      anchor_rule: "next_open", granularity: "timestamp", status: "ok", reason: null,
      published_at: "20250303 21:40", first_seen_at: "20250303 21:41",
      returns: { "1": 0.01, "3": 0.02, "5": 0.03 }, benchmark: { "1": 0.002 },
      excess: { "1": 0.008, "3": 0.015, "5": 0.022 }, unknown_fields: [] },
    { event_id: "E2", symbol: "000001.SZ", effective_at: "20250310", anchor: "date",
      anchor_rule: "next_open", granularity: "date_only", status: "unknown",
      reason: "no_session_after_known", published_at: "unknown", first_seen_at: "20250310 09:00",
      returns: { "1": 0.004 }, benchmark: {}, excess: { "1": "unknown" },
      unknown_fields: ["published_at"] },
  ],
  coverage: {
    "1": { n_events: 2, n_return: 2, n_bench: 1, n_excess: 1, pct_return: 100.0, pct_excess: 50.0 },
    "5": { n_events: 2, n_return: 1, n_bench: 1, n_excess: 1, pct_return: 50.0, pct_excess: 50.0 },
  },
  excluded: [{ event_id: "E9", reason: "clock_anomaly" }],
};

// ---- 夹具：曹操 t92 池化形态（含 excess_curve / t_stat / pit）----
const CAOCAO = {
  schema: "general_bt/event_study/v1", NOT_TRADABLE: true,
  excess_curve: [
    { h: -1, mean_excess: -0.001, n: 100 }, { h: 0, mean_excess: 0.0, n: 100 },
    { h: 1, mean_excess: 0.004, n: 99 }, { h: 5, mean_excess: 0.009, n: 95 },
  ],
  t_stat: { h5: 2.7 },
  pit: { n_with_true_timestamp: 1200, n_date_only_proxy: 34 },
};

const FORM = over => Object.assign({
  snapshotDir: "/tmp/snap", eventSource: "inline",
  eventsJson: JSON.stringify({ events: [{ event_id: "E1", symbol: "600000.SH", event_date: "20250303" }] }),
  firstKnownAt: "20250303 21:40", benchKind: "index", benchId: "000300.SH",
  pre: "20", post: "20", d0: "20250101", d1: "20251231",
}, over || {});

const tests = [];
const t = (name, fn) => tests.push({ name, fn });

t("validateInputs：缺首次可知时刻 / 缺基准 一律拦截，且不构造默认值", EVT => {
  const a = EVT.validateInputs(FORM({ firstKnownAt: "" }));
  assert.equal(a.ok, false);
  assert.ok(a.errors.join("|").includes("first_known_at"), a.errors);
  const b = EVT.validateInputs(FORM({ benchKind: "", benchId: "" }));
  assert.equal(b.ok, false);
  assert.ok(b.errors.join("|").includes("benchmark"), b.errors);
  const c = EVT.validateInputs(FORM());
  assert.equal(c.ok, true, c.errors);
  assert.equal(c.payload.first_known_at, "20250303 21:40");
});

t("validateInputs：事件缺 event_id/symbol/日期 → 报错", EVT => {
  const r = EVT.validateInputs(FORM({ eventsJson: JSON.stringify({ events: [{ symbol: "X" }] }) }));
  assert.equal(r.ok, false);
  const j = r.errors.join("|");
  assert.ok(j.includes("event_id") && j.includes("event_date"), j);
});

t("fmt：unknown / null / 缺失 三态分开（unknown → 未知，不显示 0）", EVT => {
  assert.equal(EVT.fmt("unknown").text, "未知");
  assert.equal(EVT.fmt(null).text, "null");
  assert.equal(EVT.fmt(undefined).text, "（未提供）");
  assert.equal(EVT.fmt(0).text, "0");
});

t("granularitySplit：真伪两类分开计数，date_only 行可回查", EVT => {
  const s = EVT.granularitySplit(ZHANGSONG.results);
  assert.equal(s.total, 2);
  assert.equal(s.timestamp, 1);
  assert.equal(s.date_only, 1);
  assert.equal(s.date_only_rows[0].event_id, "E2");
});

t("coverageRows：按 h 数值排序，四道分母原样带出（不补 0）", EVT => {
  const rows = EVT.coverageRows(ZHANGSONG);
  assert.equal(rows.length, 2);
  assert.equal(rows[0].h, "1");
  assert.equal(rows[0].n_bench, 1);
  assert.equal(rows[0].n_excess, 1);
  const empty = EVT.coverageRows({});
  assert.equal(empty.length, 0, "无 coverage 时应为空数组，不能编造行");
});

t("parseStudyRows：张松形态 has_pooled=false，曹操形态 has_pooled=true", EVT => {
  const z = EVT.parseStudyRows({ ok: true, result: ZHANGSONG });
  assert.equal(z.ok, true);
  assert.equal(z.has_pooled, false);
  assert.equal(z.tradability, "not_assumed");
  const c = EVT.parseStudyRows({ ok: true, result: CAOCAO });
  assert.equal(c.has_pooled, true);
});

t("pitSplit：后端给 pit.* 就用它；不给则 complete=false（页面再去按 granularity 统计）", EVT => {
  const withPit = EVT.pitSplit(CAOCAO);
  assert.equal(withPit.with_true_timestamp, 1200);
  assert.equal(withPit.date_only_proxy, 34);
  assert.equal(withPit.complete, true);
  const noPit = EVT.pitSplit(ZHANGSONG);
  assert.equal(noPit.complete, false);
  assert.equal(noPit.with_true_timestamp, null);
});

t("tradingGuards：date_only 事件进草案 → 阻止提交", EVT => {
  const blocked = EVT.tradingGuards({ signals: [{ symbol: "A", pit: "date_only" }, { symbol: "B" }] }, null);
  assert.equal(blocked.blocked, true);
  assert.equal(blocked.date_only_count, 1);
  const ok = EVT.tradingGuards({ signals: [{ symbol: "A" }] }, null);
  assert.equal(ok.blocked, false);
});

t("tradingGuards：rejected 原因分布合并（草案 + 结果）", EVT => {
  const g = EVT.tradingGuards({ signals: [{ symbol: "A" }], rejected: [{ reason: "date_only" }] },
                               { rejected: [{ reason: "date_only" }, { reason: "after_asof" }] });
  assert.equal(g.reasons["date_only"], 2);
  assert.equal(g.reasons["after_asof"], 1);
});

t("toSignalPayload：event_signal → general_signal 映射（schema 名换，字段同构）", EVT => {
  const p = EVT.toSignalPayload({ schema: "event_signal/v1", strategy_id: "evt_block_discount9",
    strategy_version: "1", asof: "20251231",
    signals: [{ symbol: "600000.SH", event_date: "20250303", signal_date: "20250303", action: "buy" }] });
  assert.equal(p.schema, "general_signal/v1");
  assert.equal(p.strategy_id, "evt_block_discount9");
  assert.equal(p.signals[0].signal_date, "20250303");
  const passthrough = { schema: "general_signal/v1", strategy_id: "x", signals: [] };
  assert.equal(EVT.toSignalPayload(passthrough), passthrough);
});

t("交互：缺 first_known_at → 0 次请求（不发）", async EVT => {
  const ui = fakeUi(); EVT.setUi(ui);
  const calls = [];
  EVT.setDeps({ fetch: (u, o) => { calls.push(u); return Promise.resolve({ status: 200, text: () => Promise.resolve("{}") }); } });
  const r = await EVT.runStudy(FORM({ firstKnownAt: "" }));
  assert.equal(r.ok, false);
  assert.equal(calls.length, 0, "缺输入不许发请求");
  assert.ok(ui.rec.errors.length >= 1);
});

t("交互：张松形态研究结果渲染，且不伪造池化曲线", async EVT => {
  const ui = fakeUi(); EVT.setUi(ui);
  EVT.setDeps({ fetch: () => Promise.resolve({ status: 200, text: () => Promise.resolve(JSON.stringify({ ok: true, result: ZHANGSONG })) }) });
  const r = await EVT.runStudy(FORM());
  assert.equal(r.ok, true);
  assert.equal(ui.rec.studies.length, 1);
  const parse = EVT.parseStudyRows({ ok: true, result: ui.rec.studies[0].r });
  assert.equal(parse.has_pooled, false, "该形态不得被判成有池化曲线");
  const states = ui.rec.states.map(s => s[1]).join("|");
  assert.ok(states.includes("not_assumed"), states);
});

t("交互：研究接口 404 → 明说未接线，不渲染研究区", async EVT => {
  const ui = fakeUi(); EVT.setUi(ui);
  EVT.setDeps({ fetch: () => Promise.resolve({ status: 404, text: () => Promise.resolve("<html>nope</html>") }) });
  const r = await EVT.runStudy(FORM());
  assert.equal(r.ok, false);
  assert.equal(ui.rec.studies.length, 0, "404 时不许渲染研究结果");
  assert.ok(ui.rec.errors.length >= 1);
  assert.match(ui.rec.errors[0].body, /HTTP 404/);
});

t("交互：未生成草案就提交 → 拒绝，0 次请求", async EVT => {
  const ui = fakeUi(); EVT.setUi(ui);
  let n = 0;
  EVT.setDeps({ fetch: () => { n += 1; return Promise.resolve({ status: 200, text: () => Promise.resolve("{}") }); } });
  const r = await EVT.submitTrade(FORM(), true);
  assert.equal(r.ok, false);
  assert.equal(n, 0);
});

t("交互：严格 this — 默认 fetch 以 window 为接收者 → 研究成功", async EVT => {
  const ui = fakeUi(); EVT.setUi(ui);
  const r = await EVT.runStudy(FORM());   // 不 setDeps：走页面默认实现
  assert.equal(r.ok, true, JSON.stringify(ui.rec.errors));
  assert.equal(ui.rec.studies.length, 1);
});

t("交互：严格 this — 存裸 fetch（未绑定）→ 被拒并显示 Illegal invocation", async EVT => {
  const ui = fakeUi(); EVT.setUi(ui);
  const dummy = {};
  const raw = makeStrictFetch(dummy, {});   // this !== dummy ⇒ 必抛
  EVT.setDeps({ fetch: raw });
  const r = await EVT.runStudy(FORM());
  assert.equal(r.ok, false, "未绑定实现必须失败");
  assert.ok(ui.rec.errors.length >= 1, "同步抛错必须进错误框");
  assert.match(ui.rec.errors[0].body, /Illegal invocation/);
  assert.equal(ui.rec.studies.length, 0);
});

let pass = 0, fail = 0;
for (const { name, fn } of tests) {
  const routes = {
    "/api/event_impact/study": { status: 200, body: JSON.stringify({ ok: true, result: ZHANGSONG }) },
    "/api/event_impact/signal_draft": { status: 200, body: JSON.stringify({ ok: true, draft: { schema: "event_signal/v1", strategy_id: "evt_block_discount9", strategy_version: "1", asof: "20251231", signals: [{ symbol: "600000.SH", signal_date: "20250303", action: "buy" }], rejected: [{ event_id: "E2", reason: "date_only" }] } }) },
    "/api/general_bt/submit": { status: 200, body: JSON.stringify({ ok: true, job: "gb_evt_1", status: "done" }) },
    "/api/general_bt/result": { status: 200, body: JSON.stringify({ ok: true, job: "gb_evt_1", status: "done", result: { summary: { total_return_pct: 1.5, max_drawdown_pct: -0.8, n_trades: 1 }, equity_curve: [{ date: "20250102", equity: 1.0 }, { date: "20250103", equity: 1.015 }], trades: [{ symbol: "600000.SH", signal_date: "20250102", exec_date: "20250103", side: "sell", price: 10, qty: 1, fee: 0.015, pnl: 0.1 }], signal_meta: { strategy_id: "evt_block_discount9", asof: "20251231" } } }) },
  };
  const EVT = loadPage({ strictRoutes: routes });
  try { await fn(EVT); pass += 1; console.log("  PASS  " + name); }
  catch (e) { fail += 1; console.log("  FAIL  " + name + "\n        " + (e && e.message ? String(e.message).split("\n")[0] : e)); }
}
console.log(`\n${pass} passed, ${fail} failed`);
process.exit(fail ? 1 : 0);
"""


def test_interaction_with_injected_fetch(tmp_path):
    node = shutil.which("node")
    if not node:
        pytest.skip("本机没有 node，交互测试无法执行（不是通过）")
    harness = tmp_path / "event_impact_harness.mjs"
    harness.write_text(HARNESS, encoding="utf-8", newline="\n")
    proc = subprocess.run(
        [node, str(harness), str(PAGE)],
        capture_output=True, stdin=subprocess.DEVNULL,   # Windows pytest 捕获期必备
        text=True, encoding="utf-8", errors="replace", timeout=120,
    )
    out = (proc.stdout or "") + (proc.stderr or "")
    assert proc.returncode == 0, "交互测试未通过：\n" + out[-4000:]
    m = re.search(r"(\d+) passed, 0 failed", out)
    assert m and int(m.group(1)) >= 16, "用例数不达标（期望 ≥16）：\n" + out[-2000:]
