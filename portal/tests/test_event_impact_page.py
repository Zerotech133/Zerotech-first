# -*- coding: utf-8 -*-
"""portal/event_impact.html 的静态检查 + 可注入 fetch 的交互测试（最终契约版）。

契约（2026-12-13 定稿，B 档）：
  研究  POST /api/event_impact/study        → event_study/result/v1（逐事件 + coverage，NOT_TRADABLE）
  草案  POST /api/event_impact/signal_draft → {draft:{draft_id, schema:"event_signal/v1", rejected:[]}}
  交易  POST /api/event_impact/trade        → 只收 {draft_id, manual_review, snapshot_id, timing_policy}
                                              **请求里出现 signal_payload → 400 client_payload_not_accepted**
  结果  GET  /api/event_impact/result?job=  → general_bt/result/v1（代理）

字段名（曹操 t92 改名，旧名作废、无别名）：
  available_at / timing_mode / first_eligible_open / delay_vs_earliest_days / actual_exec_open
请求键仍是 `timing_policy`（马超定稿）——请求键与结果字段名不同，这是有意的，不是笔误。

硬纪律：
  - 页面**不得**存在 toSignalPayload 或任何"客户端拼信号再提交"的路径（无后路）；
  - 缺 draft_id → 阻止提交并显示「服务端草稿不可用」，0 次请求；
  - 前端校验只是 UX，不是安全边界（页面必须这么写）；
  - snapshot_id 解析器未实现，页面不得称"已可用"。
"""
from __future__ import annotations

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
def test_routes_are_event_side(html):
    for key, path in (("study", "/api/event_impact/study"),
                      ("draft", "/api/event_impact/signal_draft"),
                      ("trade", "/api/event_impact/trade"),
                      ("result", "/api/event_impact/result")):
        assert '%s: "%s"' % (key, path) in html, "缺路由常量 %s" % key
    assert '"/api/general_bt/submit"' not in html, "事件页不得把 general_bt.submit 作为交易入口"
    assert "前端不得直连 general_bt" in html


def test_no_client_side_signal_construction(html):
    """B 档：页面不许再有 toSignalPayload / 客户端拼 signal_payload 的路径。"""
    assert "toSignalPayload" not in html, "toSignalPayload 必须彻底删除（无后路）"
    assert "signal_payload:" not in html, "交易请求体不得构造 signal_payload"
    js = html[html.index("/*EVT_START*/"):html.index("/*EVT_END*/")]
    # 只禁「构造」：注释里提到 signal_date（解释为什么不能前端拼）是允许的
    assert "signal_date:" not in js, "页面不得构造 signal_date 字段（时间门由桥推）"
    assert "signal_date = " not in js
    assert ".signal_date =" not in js


def test_submit_body_is_draft_id_only(html):
    assert "draft_id: draftId" in html
    assert "manual_review: true" in html
    assert "snapshot_id: v.payload.snapshot_id" in html
    assert "client_payload_not_accepted" in html, "必须能区分流程错误码"


def test_frontend_guard_is_not_claimed_as_boundary(html):
    assert "前端校验不是安全边界" in html
    assert "减少误操作" in html


def test_snapshot_resolver_not_claimed_ready(html):
    # 2026-12-13 队长准许的定点文案更新：解析器已实现，但 8091 旧进程未重启 ⇒ 不可当现网可用
    assert "解析器已实现" in html
    assert "不可当现网可用" in html
    assert "解析器尚未实现" not in html, "旧措辞（尚未实现）已过时，会误导读者"


def test_available_at_is_backend_derived_not_required(html):
    """available_at 由后端派生（max(published_at, first_seen_at)），页面不得再要求客户端填。"""
    assert "available_at 必填" not in html, "不得再把 available_at 当客户端必填"
    assert "由后端派生" in html or "后端派生" in html
    assert "deriveAvailableAt" in html, "必须有能力判断客户端值是否与派生值一致"
    js = html[html.index("/*EVT_START*/"):html.index("/*EVT_END*/")]
    assert '"available_at"' in js, "剥字段时要显式提到它"


def test_canonical_field_names(html):
    for name in ("available_at", "timing_mode", "first_eligible_open",
                 "delay_vs_earliest_days", "actual_exec_open"):
        assert name in html, "缺 canonical 字段 %s" % name
    for old in ("effective_at", "timing_policy\"", "first_executable_open_at", "extra_lag_trading_days"):
        assert old not in html, "旧字段名残留：%s" % old


def test_coverage_and_rejected_rendering(html):
    for col in ("n_events", "n_return", "n_bench", "n_excess", "n_with_extra_lag", "n_date_only_proxy"):
        assert col in html
    assert "calendar_mismatch" in html and "需人看" in html, "calendar_mismatch 必须单列并标『需人看』"


def test_research_boundary_words(html):
    assert "NOT_TRADABLE" in html and "不可交易" in html
    assert "事件影响 = 交易收益" not in html and "事件影响=交易收益" not in html
    assert "strict_close" in html


def test_no_baked_numbers_and_no_popups(html):
    assert not re.search(r"\"mean_excess\"\s*:\s*-?\d", html)
    assert not re.search(r"total_return_pct\s*:\s*-?\d", html)
    for bad in ("alert(", "confirm(", "prompt(", "eval("):
        assert bad not in html


def test_external_resources_local_only(html):
    for m in re.finditer(r'(?:src|href)\s*=\s*"([^"]+)"', html):
        if m.group(1).startswith("data:"):
            continue
        assert m.group(1).startswith("/"), "外部资源禁止：%r" % m.group(1)


# ---------------------------------------------------------------- 交互层
HARNESS = r"""
import fs from "node:fs";
import vm from "node:vm";
import assert from "node:assert/strict";

const html = fs.readFileSync(process.argv[2], "utf8");
const m = html.match(/\/\*EVT_START\*\/([\s\S]*?)\/\*EVT_END\*\//);
assert.ok(m, "页面缺 /*EVT_START*/ 标记段");

function makeLS() { const s = new Map(); return { getItem: k => (s.has(k) ? s.get(k) : null), setItem: (k, v) => s.set(k, String(v)), removeItem: k => s.delete(k) }; }

function makeStrictFetch(win, routes) {
  const calls = [];
  function strict(url, opts) {
    if (this !== win) throw new TypeError("Failed to execute 'fetch' on 'Window': Illegal invocation");
    calls.push({ url: String(url), method: (opts && opts.method) || "GET", body: opts && opts.body });
    const key = String(url).split("?")[0];
    const r = routes[key];
    if (!r) return Promise.resolve({ status: 404, text: () => Promise.resolve(JSON.stringify({ ok: false, error: "no such route: " + key })) });
    return Promise.resolve({ status: r.status, text: () => Promise.resolve(typeof r.body === "string" ? r.body : JSON.stringify(r.body)) });
  }
  strict.calls = calls;
  return strict;
}

function fakeUi() {
  const rec = { errors: [], studies: [], drafts: [], trades: [], states: [] };
  return { rec, setRouteState: () => {}, setStudyState: t => rec.states.push(["study", t]), setTradeState: t => rec.states.push(["trade", t]),
    showError: (h, b) => rec.errors.push({ head: h, body: b }), clearError: () => {},
    renderStudy: (r, e) => rec.studies.push({ r, e }), renderDraft: (d, g) => rec.drafts.push({ d, g }), renderTrade: (r, j) => rec.trades.push({ r, j }) };
}

function loadPage(opts = {}) {
  const window = {};
  const strict = opts.strictRoutes ? makeStrictFetch(window, opts.strictRoutes) : null;
  if (strict) window.fetch = strict;
  const sandbox = { window, localStorage: makeLS(), document: undefined,
    setInterval: () => 1, clearInterval: () => {}, setTimeout: f => f(),
    fetch: strict || (() => Promise.reject(new Error("测试须注入 fetch"))),
    console, Date, JSON, Math, String, Number, Array, Object, parseFloat, parseInt, isFinite,
    encodeURIComponent, decodeURIComponent, Error, TypeError };
  vm.createContext(sandbox);
  vm.runInContext(m[1], sandbox, { filename: "event_impact.inline.js" });
  assert.ok(window.EVT, "页面未导出 window.EVT");
  return window.EVT;
}

const STUDY = {
  schema: "event_study/result/v1", kind: "event_study", tradability: "not_assumed",
  timing_mode: "strict_close", delay_vs_earliest_days: 1,
  first_eligible_open: "2025-03-04 09:30:00+08:00", actual_exec_open: "2025-03-04 09:30:00+08:00",
  asof: "20251231", snapshot: { sha256: "abc", bar_count: 1200, source: "manifest" },
  results: [
    { event_id: "E1", symbol: "600000.SH", available_at: "2025-03-03 18:00:00+08:00",
      granularity: "timestamp", status: "ok", published_at: "2025-03-03 18:00:00+08:00",
      first_seen_at: "2025-03-03 18:01:00+08:00", excess: { "1": 0.008, "5": 0.022 }, unknown_fields: [] },
    { event_id: "E2", symbol: "000001.SZ", available_at: "2025-03-10", granularity: "date_only",
      status: "unknown", reason: "available_at_unknown", published_at: "unknown",
      first_seen_at: "2025-03-10 09:00:00+08:00", excess: { "1": "unknown" }, unknown_fields: ["published_at"] },
  ],
  coverage: { "1": { n_events: 2, n_return: 2, n_bench: 1, n_excess: 1, n_with_extra_lag: 1, n_date_only_proxy: 1, pct_return: 100.0, pct_excess: 50.0 } },
  excluded: [],
  rejected: [{ event_id: "E7", reason: "calendar_mismatch" }],
};

// 与后端 event_impact/contracts.REQUIRED 对齐：source / source_version / event_type /
// available_at(带时区) / first_seen_at(带时区)；published_at 可为 "unknown"
// fixture 形状：有 published_at / first_seen_at，**没有 available_at**（后端派生）
const EV = over => Object.assign({ event_id: "E1", symbol: "600000.SH",
  source: "synthetic", source_version: "v1", event_type: "announcement",
  first_seen_at: "2025-03-06 18:05:00+08:00", published_at: "unknown" }, over || {});
const FORM = over => Object.assign({
  snapshotId: "snap_20251231", snapshotDir: "", eventSource: "inline",
  eventsJson: JSON.stringify({ events: [EV()] }),
  benchKind: "market_ew", benchId: "",
  pre: "20", post: "20", d0: "20250101", d1: "20251231",
}, over || {});

const DRAFT = { draft_id: "dft_123", schema: "event_signal/v1", strategy_id: "evt_x", strategy_version: "1",
  asof: "20251231", signals: [{ symbol: "600000.SH", event_date: "20250306" }], rejected: [] };

const tests = [];
const t = (name, fn) => tests.push({ name, fn });

t("validateInputs：缺 snapshot_id → 拦截（且不再要求 snapshot_dir）", EVT => {
  const r = EVT.validateInputs(FORM({ snapshotId: "" }));
  assert.equal(r.ok, false);
  assert.ok(r.errors.join("|").includes("snapshot_id"), r.errors);
});

t("validateInputs：事件缺 first_seen_at / 缺时区 → 拦截", EVT => {
  const a = EVT.validateInputs(FORM({ eventsJson: JSON.stringify({ events: [EV({ first_seen_at: "" })] }) }));
  assert.equal(a.ok, false);
  const b = EVT.validateInputs(FORM({ eventsJson: JSON.stringify({ events: [EV({ first_seen_at: "2025-03-06 18:00:00" })] }) }));
  assert.equal(b.ok, false);
  assert.ok(b.errors.join("|").includes("时区"), b.errors);
});

t("validateInputs：trading_day 被剥掉（请求级派生，前端不提交）", EVT => {
  const r = EVT.validateInputs(FORM({ eventsJson: JSON.stringify({ events: [EV({ trading_day: "20250307" })] }) }));
  assert.equal(r.ok, true, r.errors);
  assert.equal(r.payload.events[0].trading_day, undefined);
});

t("hasTimezone：带时区认，裸时间不认", EVT => {
  assert.equal(EVT.hasTimezone("2025-03-06 18:00:00+08:00"), true);
  assert.equal(EVT.hasTimezone("2025-03-06 18:00:00"), false);
});

t("toSignalPayload 必须不存在（B 档无后路）", EVT => {
  assert.equal(typeof EVT.toSignalPayload, "undefined", "页面不得保留客户端信号构造入口");
});

t("coverageRows：n_with_extra_lag / n_date_only_proxy 并排带出", EVT => {
  const rows = EVT.coverageRows(STUDY);
  assert.equal(rows[0].n_with_extra_lag, 1);
  assert.equal(rows[0].n_date_only_proxy, 1);
});

t("tradingGuards：date_only → 阻止提交（UX 层）", EVT => {
  const g = EVT.tradingGuards({ signals: [{ symbol: "A", pit: "date_only" }] }, null);
  assert.equal(g.blocked, true);
});

t("交互：缺 first_seen_at → 0 次请求", async EVT => {
  const ui = fakeUi(); EVT.setUi(ui);
  let n = 0; EVT.setDeps({ fetch: () => { n += 1; return Promise.resolve({ status: 200, text: () => Promise.resolve("{}") }); } });
  const r = await EVT.runStudy(FORM({ eventsJson: JSON.stringify({ events: [EV({ first_seen_at: "" })] }) }));
  assert.equal(r.ok, false);
  assert.equal(n, 0);
});

t("交互：study 请求体顶层 asof 必须等于 params.d1（单一真源）", async EVT => {
  const ui = fakeUi(); EVT.setUi(ui);
  let body = null;
  EVT.setDeps({ fetch: (u, o) => {
    if (String(u) === "/api/event_impact/study") body = JSON.parse(o.body);
    return Promise.resolve({ status: 200, text: () => Promise.resolve(JSON.stringify({ ok: true, result: STUDY })) });
  } });
  const r = await EVT.runStudy(FORM({ d1: "20251231" }));
  assert.equal(r.ok, true, JSON.stringify(ui.rec.errors));
  assert.ok(body, "未发出 study 请求");
  assert.equal(body.asof, "20251231", "顶层 asof 必须 = d1，实得 " + JSON.stringify(body.asof));
});

t("交互：signal_draft 请求体顶层 asof 必须等于 params.d1", async EVT => {
  const ui = fakeUi(); EVT.setUi(ui);
  let body = null;
  EVT.setDeps({ fetch: (u, o) => {
    if (String(u) === "/api/event_impact/signal_draft") body = JSON.parse(o.body);
    return Promise.resolve({ status: 200, text: () => Promise.resolve(JSON.stringify({ ok: true, draft: DRAFT })) });
  } });
  const r = await EVT.makeDraft(FORM({ d1: "20250630" }));
  assert.equal(r.ok, true, JSON.stringify(ui.rec.errors));
  assert.ok(body, "未发出 draft 请求");
  assert.equal(body.asof, "20250630", "顶层 asof 必须 = d1，实得 " + JSON.stringify(body.asof));
});

t("交互：d1 为空或非法 → 拦截且 0 请求（study/draft 都不发）", async EVT => {
  const ui = fakeUi(); EVT.setUi(ui);
  const calls = [];
  EVT.setDeps({ fetch: (u) => { calls.push(String(u)); return Promise.resolve({ status: 200, text: () => Promise.resolve("{}") }); } });
  const a = await EVT.runStudy(FORM({ d1: "" }));
  assert.equal(a.ok, false);
  assert.ok(ui.rec.errors.some(e => e.body.indexOf("d1") >= 0), JSON.stringify(ui.rec.errors));
  const b = await EVT.makeDraft(FORM({ d1: "2025-12-31" }));
  assert.equal(b.ok, false);
  assert.equal(calls.length, 0, "日期非法不许发请求：" + calls.join(","));
});

t("交互：研究成功 → 渲染 canonical 字段", async EVT => {
  const ui = fakeUi(); EVT.setUi(ui);
  const r = await EVT.runStudy(FORM());
  assert.equal(r.ok, true, JSON.stringify(ui.rec.errors));
  assert.equal(ui.rec.studies[0].r.timing_mode, "strict_close");
  assert.equal(ui.rec.studies[0].r.delay_vs_earliest_days, 1);
});

t("交互：草案无 draft_id → 阻止提交、0 请求、提示服务端草稿不可用", async EVT => {
  const ui = fakeUi(); EVT.setUi(ui);
  const calls = [];
  EVT.setDeps({ fetch: (u) => { calls.push(String(u)); return Promise.resolve({ status: 200, text: () => Promise.resolve(JSON.stringify({ ok: true, draft: { schema: "event_signal/v1", strategy_id: "x", signals: [] } })) }); } });
  await EVT.makeDraft(FORM());
  calls.length = 0;
  const r = await EVT.submitTrade(FORM(), true);
  assert.equal(r.ok, false);
  assert.equal(calls.filter(u => u.indexOf("/trade") >= 0).length, 0, "无 draft_id 不许发交易请求");
  assert.ok(ui.rec.errors.some(e => e.head.indexOf("服务端草稿不可用") >= 0), JSON.stringify(ui.rec.errors));
});

t("交互：交易请求体只含 draft_id/manual_review/snapshot_id/timing_policy", async EVT => {
  const ui = fakeUi(); EVT.setUi(ui);
  const bodies = [];
  EVT.setDeps({ fetch: (u, o) => {
    if (String(u).indexOf("/signal_draft") >= 0) return Promise.resolve({ status: 200, text: () => Promise.resolve(JSON.stringify({ ok: true, draft: DRAFT })) });
    if (String(u).indexOf("/trade") >= 0) { bodies.push(JSON.parse(o.body)); return Promise.resolve({ status: 200, text: () => Promise.resolve(JSON.stringify({ ok: true, job: "gb_1" })) }); }
    return Promise.resolve({ status: 200, text: () => Promise.resolve(JSON.stringify({ ok: true, job: "gb_1", result: { summary: { total_return_pct: 0.5, max_drawdown_pct: -0.2, n_trades: 1 }, equity_curve: [{ date: "d1", equity: 1.0 }], trades: [], signal_meta: {}, timing_mode: "strict_close", delay_vs_earliest_days: 1 } })) });
  } });
  await EVT.makeDraft(FORM());
  const r = await EVT.submitTrade(FORM(), true);
  assert.equal(r.ok, true, JSON.stringify(ui.rec.errors));
  assert.equal(bodies.length, 1);
  const keys = Object.keys(bodies[0]).sort();
  assert.deepEqual(keys, ["draft_id", "manual_review", "snapshot_id", "timing_policy"], keys.join(","));
  assert.equal(bodies[0].signal_payload, undefined, "B 档：不得出现 signal_payload");
});

t("交互：400 client_payload_not_accepted → 提示改用草案流程", async EVT => {
  const ui = fakeUi(); EVT.setUi(ui);
  EVT.setDeps({ fetch: (u) => {
    const s = String(u);
    if (s.indexOf("/signal_draft") >= 0) return Promise.resolve({ status: 200, text: () => Promise.resolve(JSON.stringify({ ok: true, draft: DRAFT })) });
    return Promise.resolve({ status: 400, text: () => Promise.resolve(JSON.stringify({ ok: false, error_code: "client_payload_not_accepted", error: "signal_payload not accepted" })) });
  } });
  await EVT.makeDraft(FORM());
  const r = await EVT.submitTrade(FORM(), true);
  assert.equal(r.ok, false);
  assert.ok(ui.rec.errors[0].body.indexOf("client_payload_not_accepted") >= 0);
  assert.ok(ui.rec.errors[0].body.indexOf("请用「①生成草案") >= 0, ui.rec.errors[0].body);
});

t("交互：研究 404 → 明说未接线且不渲染", async EVT => {
  const ui = fakeUi(); EVT.setUi(ui);
  EVT.setDeps({ fetch: () => Promise.resolve({ status: 404, text: () => Promise.resolve("<html>nope</html>") }) });
  const r = await EVT.runStudy(FORM());
  assert.equal(r.ok, false);
  assert.equal(ui.rec.studies.length, 0);
});

t("交互：fixture 形状事件（无 available_at）通过校验，且请求体不自造该字段", async EVT => {
  const ui = fakeUi(); EVT.setUi(ui);
  const bodies = [];
  EVT.setDeps({ fetch: (u, o) => {
    if (o && o.body) bodies.push({ url: String(u), body: JSON.parse(o.body) });
    return Promise.resolve({ status: 200, text: () => Promise.resolve(JSON.stringify({ ok: true, result: STUDY })) });
  } });
  // 完全按 fixture.make_events() 的形状：有 published_at/first_seen_at，**没有 available_at**
  const fixtureEvent = { event_id: "evt:synthetic:600000.SH:2025-01-03:b1", source: "synthetic",
    source_version: "fixture/1", event_type: "earnings_forecast", symbol: "600000.SH",
    timezone: "Asia/Shanghai", published_at: "2025-01-03T18:00:00+08:00",
    first_seen_at: "2025-01-03T18:05:00+08:00" };
  const form = FORM({ eventsJson: JSON.stringify({ events: [fixtureEvent] }) });
  const v = EVT.validateInputs(form);
  assert.equal(v.ok, true, "fixture 形状事件被拦：" + JSON.stringify(v.errors));
  const r = await EVT.runStudy(form);
  assert.equal(r.ok, true, JSON.stringify(ui.rec.errors));
  assert.equal(bodies.length, 1);
  const sent = bodies[0].body.events[0];
  assert.equal(sent.available_at, undefined, "请求体不得自造 available_at");
  assert.equal(sent.event_date, undefined, "请求体不得带旧 event_date");
});

t("交互：客户端 available_at 与派生值不一致 → 拦截且 0 请求", async EVT => {
  const ui = fakeUi(); EVT.setUi(ui);
  let n = 0;
  EVT.setDeps({ fetch: () => { n += 1; return Promise.resolve({ status: 200, text: () => Promise.resolve("{}") }); } });
  const bad = EV({ available_at: "2025-03-06 09:00:00+08:00" });   // 派生应 = 18:05
  const v = EVT.validateInputs(FORM({ eventsJson: JSON.stringify({ events: [bad] }) }));
  assert.equal(v.ok, false, "冲突的 available_at 必须被拦");
  assert.ok(v.errors.join("|").includes("与后端派生值不一致"), v.errors.join("|"));
  const r = await EVT.runStudy(FORM({ eventsJson: JSON.stringify({ events: [bad] }) }));
  assert.equal(r.ok, false);
  assert.equal(n, 0, "校验失败不得发请求");
});

t("交互：available_at 与派生值一致 → 允许，但请求体仍剥掉该字段", async EVT => {
  const ui = fakeUi(); EVT.setUi(ui);
  const bodies = [];
  EVT.setDeps({ fetch: (u, o) => {
    if (o && o.body) bodies.push(JSON.parse(o.body));
    return Promise.resolve({ status: 200, text: () => Promise.resolve(JSON.stringify({ ok: true, result: STUDY })) });
  } });
  const same = EV({ available_at: "2025-03-06 18:05:00+08:00" });  // = first_seen_at（派生值）
  const v = EVT.validateInputs(FORM({ eventsJson: JSON.stringify({ events: [same] }) }));
  assert.equal(v.ok, true, JSON.stringify(v.errors));
  await EVT.runStudy(FORM({ eventsJson: JSON.stringify({ events: [same] }) }));
  assert.equal(bodies[0].events[0].available_at, undefined, "一致也不发（真源在后端）");
});

t("deriveAvailableAt：取 max(published, first_seen)；published=unknown 时取 first_seen", EVT => {
  const a = EVT.deriveAvailableAt("2025-01-03T18:00:00+08:00", "2025-01-03T18:05:00+08:00");
  const b = EVT.deriveAvailableAt("2025-01-03T18:05:00+08:00", "2025-01-03T18:00:00+08:00");
  assert.equal(a, b);
  const c = EVT.deriveAvailableAt("unknown", "2025-01-03T18:05:00+08:00");
  assert.equal(c, Date.parse("2025-01-03T18:05:00+08:00"));
  assert.equal(EVT.deriveAvailableAt("unknown", undefined), null);
});

t("交互：严格 this — 默认 fetch 以 window 为接收者 → 成功", async EVT => {
  const ui = fakeUi(); EVT.setUi(ui);
  const r = await EVT.runStudy(FORM());
  assert.equal(r.ok, true, JSON.stringify(ui.rec.errors));
});

t("交互：严格 this — 裸 fetch → 必败且错误进框", async EVT => {
  const ui = fakeUi(); EVT.setUi(ui);
  EVT.setDeps({ fetch: makeStrictFetch({}, {}) });
  const r = await EVT.runStudy(FORM());
  assert.equal(r.ok, false);
  assert.match(ui.rec.errors[0].body, /Illegal invocation/);
});

let pass = 0, fail = 0;
const ROUTES = {
  "/api/event_impact/study": { status: 200, body: { ok: true, result: STUDY } },
  "/api/event_impact/signal_draft": { status: 200, body: { ok: true, draft: DRAFT } },
  "/api/event_impact/trade": { status: 200, body: { ok: true, job: "gb_1" } },
  "/api/event_impact/result": { status: 200, body: { ok: true, job: "gb_1", result: { summary: { total_return_pct: 0.5, max_drawdown_pct: -0.2, n_trades: 1 }, equity_curve: [{ date: "d1", equity: 1.0 }, { date: "d2", equity: 1.005 }], trades: [{ symbol: "600000.SH", signal_date: "20250306", exec_date: "20250307", side: "sell", price: 10, qty: 1, fee: 0.015, pnl: 0.05 }], signal_meta: { strategy_id: "evt_x", asof: "20251231" }, timing_mode: "strict_close", delay_vs_earliest_days: 1 } } },
};
for (const { name, fn } of tests) {
  const EVT = loadPage({ strictRoutes: ROUTES });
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
        capture_output=True, stdin=subprocess.DEVNULL,
        text=True, encoding="utf-8", errors="replace", timeout=120,
    )
    out = (proc.stdout or "") + (proc.stderr or "")
    assert proc.returncode == 0, "交互测试未通过：\n" + out[-4000:]
    m = re.search(r"(\d+) passed, 0 failed", out)
    assert m and int(m.group(1)) >= 18, "用例数不达标（期望 ≥18）：\n" + out[-2000:]


# -*- coding: utf-8 -*-
"""追加：P0-2b 事件页 KPI 三数 + 「（未提供）」修复 + status!=done 负控。"""

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
PAGE = ROOT / "portal" / "event_impact.html"
NODE = shutil.which("node")

OLD_MISSING = "（旧数据无此字段）"
BASE_MISSING = "base 未返回"


@pytest.fixture(scope="module")
def kpi_html() -> str:
    return PAGE.read_bytes().decode("utf-8")


# ---------------------------------------------------------------- 静态层
def test_trade_kpi_three_labels_present(kpi_html):
    for label in ("买入笔数", "卖出笔数", "平仓往返"):
        assert '"%s"' % label in kpi_html, "事件页交易 KPI 缺标签：%s" % label
    assert OLD_MISSING in kpi_html
    assert BASE_MISSING in kpi_html
    assert "buildTradeKpis" in kpi_html


def test_trade_status_guard_written_into_page(kpi_html):
    assert 'st !== "done"' in kpi_html, "未处理 status!=done（deduped 是 200+running）"
    assert "未渲染 KPI" in kpi_html
    assert "deduped：复用已在运行的同一 job" in kpi_html


# ---------------------------------------------------------------- 执行层
KPI_HARNESS = r"""
import fs from "node:fs";
import vm from "node:vm";
import assert from "node:assert/strict";

const html = fs.readFileSync(process.argv[2], "utf8");
const m = html.match(/\/\*EVT_START\*\/([\s\S]*?)\/\*EVT_END\*\//);
assert.ok(m, "页面缺 /*EVT_START*/ 标记段");

const window = {};
const sandbox = { window, console, Date, JSON, Math, String, Number, Array, Object, Boolean,
  parseFloat, parseInt, isFinite, isNaN, encodeURIComponent, decodeURIComponent,
  Error, TypeError, Promise, setTimeout: f => f(), clearTimeout: () => {},
  setInterval: () => 1, clearInterval: () => {},
  localStorage: { getItem: () => null, setItem: () => {}, removeItem: () => {} },
  document: undefined, fetch: () => Promise.reject(new Error("test must inject fetch")) };
vm.createContext(sandbox);
vm.runInContext(m[1], sandbox, { filename: "event_impact.inline.js" });
const E = window.EVT;
assert.ok(E, "page did not export window.EVT");
assert.ok(typeof E.buildTradeKpis === "function", "buildTradeKpis not exported");

function kpi(label, res) {
  const row = E.buildTradeKpis(res).find(r => r[0] === label);
  assert.ok(row, "missing KPI row: " + label);
  return { value: row[1], sub: row[2] };
}

const BUY_ONLY = { summary: { n_buys: 1, n_sells: 0, n_round_trips: 0, n_trades: 0,
  avg_invested_pct: 5.0, total_return_pct: -0.1003, max_drawdown_pct: -0.1248 } };
assert.equal(kpi("买入笔数", BUY_ONLY).value, 1);
assert.equal(kpi("卖出笔数", BUY_ONLY).value, 0);
assert.equal(kpi("平仓往返", BUY_ONLY).value, 0);
assert.equal(E.buildTradeKpis(BUY_ONLY).filter(r => r[0] === "成交笔数").length, 0,
  "legacy single KPI label must be gone");

const LEGACY = { summary: { n_trades: 0, avg_invested_pct: 5.0 } };
for (const label of ["买入笔数", "卖出笔数", "平仓往返"]) {
  assert.equal(kpi(label, LEGACY).value, "（旧数据无此字段）", label + " must not show 0");
}

const NO_META = { summary: {} };
assert.equal(kpi("strategy_id", NO_META).value, "base 未返回");
assert.equal(kpi("asof", NO_META).value, "base 未返回");
assert.notEqual(kpi("strategy_id", NO_META).value, "（未提供）");

const WITH_META = { summary: {}, signal_meta: { strategy_id: "evt_block_discount9", asof: "20251231" } };
assert.equal(kpi("strategy_id", WITH_META).value, "evt_block_discount9");
assert.equal(kpi("asof", WITH_META).value, "20251231");
const TOP_LEVEL = { summary: {}, strategy_id: "evt_top", asof: "20251201" };
assert.equal(kpi("strategy_id", TOP_LEVEL).value, "evt_top");
assert.equal(kpi("asof", TOP_LEVEL).value, "20251201");
const VIA_BASE = { summary: {}, base: { signal_meta: { strategy_id: "evt_base", asof: "20251130" } } };
assert.equal(kpi("strategy_id", VIA_BASE).value, "evt_base");
assert.equal(kpi("asof", VIA_BASE).value, "20251130");

const rec = { trades: 0, states: [], errors: [] };
E.setUi({
  setTradeState: t => rec.states.push(t),
  showError: (h, b) => rec.errors.push({ h, b }),
  renderTrade: () => { rec.trades += 1; },
  clearError: () => {}, setRouteState: () => {}, setStudyState: () => {},
  renderStudy: () => {}, renderDraft: () => {}
});
E.state.draft = { draft_id: "d-1" };
E.state.guarding = { blocked: false };
E.setDeps({
  fetch: (url) => Promise.resolve({ status: 200, text: () => Promise.resolve(JSON.stringify(
    String(url).includes("result")
      ? { ok: true, status: "running", deduped: true, job: "j-1" }
      : { ok: true, job: "j-1" })) }),
  now: () => 0
});
const FORM = { d0: "20250101", d1: "20251231",
  // validateInputs 用的是页面表单字段名（camelCase），不是后端的 snapshot_id
  snapshotId: "real_cn_daily_20261213", eventSource: "inline", benchKind: "market_ew",
  eventsJson: JSON.stringify([{ event_id: "E1", symbol: "600000.SH", source: "synthetic",
    source_version: "v1", event_type: "announcement",
    first_seen_at: "2025-03-03 21:41:00+08:00", published_at: "2025-03-03 21:40:00+08:00" }]) };
await E.submitTrade(FORM, true);
assert.equal(rec.trades, 0, "status=running must not render trade KPI");
assert.equal(rec.errors.length, 0, "deduped is not an error");
const tail = rec.states[rec.states.length - 1] || "";
assert.ok(tail.includes("仍在进行"), "state line must say still running: " + tail);
assert.ok(tail.includes("deduped"), "state line must mention deduped: " + tail);

console.log("EVT_KPI_OK");
"""


def test_event_trade_kpi_and_deduped(tmp_path):
    assert NODE, "node is required for the execution-layer assertion (missing env is not a pass)"
    h = tmp_path / "evt_kpi.mjs"
    h.write_text(KPI_HARNESS, encoding="utf-8")
    proc = subprocess.run(
        [NODE, str(h), str(PAGE)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        stdin=subprocess.DEVNULL,
    )
    out = (proc.stdout or "") + (proc.stderr or "")
    assert proc.returncode == 0, "node failed:\n" + out[-4000:]
    assert "EVT_KPI_OK" in out


# -*- coding: utf-8 -*-
"""追加（t125）：事件页 coverage 标量分母（20/19/1/1）必须真的渲染进 coverage 表。

三条判据（黄忠 t124 判据 3 / e1）：
  1. 静态：渲染函数对四个标量键有分支；
  2. 动态：注入真实 coverage（n_events_input=20 / n_events_research_valid=19 /
     n_excluded_total=1 / n_date_only_proxy=1）→ coverage 表 HTML 里能 grep 到 20 / 19 / 1；
  3. 负向：缺这些键时显示「（后端未返回）」，不是「（未提供）」、也不是 0。
"""
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
PAGE = ROOT / "portal" / "event_impact.html"
NODE = shutil.which("node")

SCALAR_KEYS = ("n_events_input", "n_events_research_valid", "n_excluded_total", "n_date_only_proxy")
BACKEND_MISSING = "（后端未返回）"


@pytest.fixture(scope="module")
def cov_html() -> str:
    return PAGE.read_bytes().decode("utf-8")


# ---------------------------------------------------------------- 判据 1（静态）
def test_scalar_keys_have_branch(cov_html):
    for k in SCALAR_KEYS:
        assert k in cov_html, "页面缺标量键分支：%s" % k
    assert "coverageScalars" in cov_html
    assert "coverageHtml" in cov_html
    assert "isHorizonKey" in cov_html, "未把 horizon 键与标量键分开"
    # 标量行不能再用「（未提供）」兜底
    assert BACKEND_MISSING in cov_html


def test_render_uses_coverage_html(cov_html):
    assert 'el("coverage-body").innerHTML = coverageHtml(res);' in cov_html, \
        "渲染处必须直接用 coverageHtml（否则测试与页面会各拼一份）"


# ---------------------------------------------------------------- 判据 2 / 3（执行层）
COV_HARNESS = r"""
import fs from "node:fs";
import vm from "node:vm";
import assert from "node:assert/strict";

const html = fs.readFileSync(process.argv[2], "utf8");
const m = html.match(/\/\*EVT_START\*\/([\s\S]*?)\/\*EVT_END\*\//);
assert.ok(m, "页面缺 /*EVT_START*/ 标记段");
const window = {};
const sandbox = { window, console, Date, JSON, Math, String, Number, Array, Object, Boolean,
  parseFloat, parseInt, isFinite, isNaN, encodeURIComponent, decodeURIComponent,
  Error, TypeError, Promise, setTimeout: f => f(), clearTimeout: () => {},
  setInterval: () => 1, clearInterval: () => {},
  localStorage: { getItem: () => null, setItem: () => {}, removeItem: () => {} },
  document: undefined, fetch: () => Promise.reject(new Error("x")) };
vm.createContext(sandbox);
vm.runInContext(m[1], sandbox, { filename: "event_impact.inline.js" });
const E = window.EVT;
assert.ok(typeof E.coverageHtml === "function", "coverageHtml 未导出");
assert.ok(Array.isArray(E.COVERAGE_SCALARS), "COVERAGE_SCALARS 未导出");
assert.equal(E.BACKEND_MISSING, "（后端未返回）");

// 黄忠 t124 的真实 coverage：三个 horizon 行 + 四个标量分母
const REAL = { coverage: {
  "1":  { n_events: 20, n_return: 19, n_bench: 18, n_excess: 17, n_with_extra_lag: 1, n_date_only_proxy: 1, pct_return: 95, pct_excess: 85 },
  "3":  { n_events: 20, n_return: 19, n_bench: 18, n_excess: 17, n_with_extra_lag: 1, n_date_only_proxy: 1, pct_return: 95, pct_excess: 85 },
  "5":  { n_events: 20, n_return: 19, n_bench: 18, n_excess: 17, n_with_extra_lag: 1, n_date_only_proxy: 1, pct_return: 95, pct_excess: 85 },
  n_events_input: 20, n_events_research_valid: 19, n_excluded_total: 1, n_date_only_proxy: 1,
  n_with_extra_lag: 1, n_rejected_total: 0
} };

const out = E.coverageHtml(REAL);
// horizon 行只剩 3 行；标量键不得再被当成 horizon 行（旧实现的症状）
const horizonRows = (out.match(/<tr>(?!<td colspan="9")/g) || []).length;
assert.equal(horizonRows, 3, "horizon 行数应为 3，实际 " + horizonRows);
for (const k of ["n_events_input", "n_events_research_valid", "n_excluded_total", "n_date_only_proxy"]) {
  assert.ok(out.includes(k), "标量键未出现在 coverage 表：" + k);
}
// 判据 2：20 / 19 / 1 必须真的在 HTML 里
assert.ok(out.includes(">20<"), "缺 20：\n" + out);
assert.ok(out.includes(">19<"), "缺 19：\n" + out);
assert.ok(out.includes(">1<"), "缺 1：\n" + out);
// 标量行结构：名称列 + 值列
assert.ok(out.includes('<tr class="ev-scalar"><td colspan="2">n_events_input</td>'), "标量行结构不符");
// 真实数据下不得出现两种「缺失」文案
assert.ok(!out.includes("（未提供）"), "真实 coverage 下不应出现「（未提供）」");
assert.ok(!out.includes("（后端未返回）"), "真实 coverage 下不应出现「（后端未返回）」");

// 判据 3（负向）：只有 horizon 行、没有标量键 → 四个标量键都显示「（后端未返回）」，不是 0
const MISSING = { coverage: { "5": { n_events: 20, n_return: 19 } } };
const out2 = E.coverageHtml(MISSING);
const missCount = (out2.match(/（后端未返回）/g) || []).length;
assert.equal(missCount, E.COVERAGE_SCALARS.length,
  "每个缺的标量键都要显示「（后端未返回）」，实际 " + missCount);
const scalarRows2 = out2.split('<tr class="ev-scalar">').slice(1).join("");
assert.ok(!scalarRows2.includes("（未提供）"), "标量行不得退回旧文案「（未提供）」：" + scalarRows2);
for (const k of ["n_events_input", "n_date_only_proxy"]) {
  const re = new RegExp('<td colspan="2">' + k + '</td><td colspan="7" class="ev-unk">（后端未返回）</td>');
  assert.ok(re.test(out2), k + " 缺字段时必须是「（后端未返回）」而非 0：\n" + out2);
}
// 空 coverage：horizon 给「后端未提供 coverage」占位，标量仍逐键给「（后端未返回）」
const out3 = E.coverageHtml({});
assert.ok(out3.includes("后端未提供 coverage（不要用 0 代替）"));
assert.equal((out3.match(/（后端未返回）/g) || []).length, E.COVERAGE_SCALARS.length);

// coverage.scalars 子对象形态也要认
const NESTED = { coverage: { "5": { n_events: 20 }, scalars: { n_events_input: 20, n_events_research_valid: 19,
  n_excluded_total: 1, n_date_only_proxy: 1, n_with_extra_lag: 1, n_rejected_total: 0 } } };
const out4 = E.coverageHtml(NESTED);
assert.ok(out4.includes(">20<") && out4.includes(">19<") && out4.includes(">1<"), "scalars 子对象未识别");
assert.ok(!out4.includes("（后端未返回）"), "scalars 子对象有值时不得显示缺失：\n" + out4);

console.log("COV_OK");
"""


def test_coverage_scalars_render_and_missing_negative_control(tmp_path):
    assert NODE, "node 缺失属环境问题，不算通过"
    h = tmp_path / "cov_harness.mjs"
    h.write_text(COV_HARNESS, encoding="utf-8")
    proc = subprocess.run(
        [NODE, str(h), str(PAGE)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        stdin=subprocess.DEVNULL,
    )
    out = (proc.stdout or "") + (proc.stderr or "")
    assert proc.returncode == 0, "node 执行失败：\n" + out[-4000:]
    assert "COV_OK" in out
