// 通用回测基础版前端：可注入 fake fetch 的交互测试（node，无浏览器依赖）
// 运行：node general_backtest_page_test.mjs <html路径>
import fs from "node:fs";
import vm from "node:vm";
import assert from "node:assert/strict";

const htmlPath = process.argv[2];
if (!htmlPath) { console.error("usage: node general_backtest_page_test.mjs <html>"); process.exit(2); }
const html = fs.readFileSync(htmlPath, "utf8");

const m = html.match(/\/\*GBT_START\*\/([\s\S]*?)\/\*GBT_END\*\//);
assert.ok(m, "页面里找不到 /*GBT_START*/ … /*GBT_END*/ 标记段");
const code = m[1];

// ---- localStorage 桩 ----
function makeLS() {
  const store = new Map();
  return {
    getItem: (k) => (store.has(k) ? store.get(k) : null),
    setItem: (k, v) => store.set(k, String(v)),
    removeItem: (k) => store.delete(k),
    _dump: () => Object.fromEntries(store),
  };
}

/** 模拟浏览器 Window.fetch 的接收者约束：this 必须是 win，否则抛 Illegal invocation。
 *  真实浏览器里这是 TypeError: Failed to execute 'fetch' on 'Window': Illegal invocation；
 *  Node 里普通函数桩不检查 this —— 正是 t91 被掩盖的那条约束。 */
function makeStrictFetch(win, routes) {
  const calls = [];
  function strict(url, opts) {
    if (this !== win) {
      throw new TypeError("Failed to execute 'fetch' on 'Window': Illegal invocation");
    }
    calls.push({ url: String(url), method: (opts && opts.method) || "GET" });
    const key = String(url).split("?")[0];
    const r = routes[key];
    if (!r) {
      return Promise.resolve({ status: 404, text: () => Promise.resolve(JSON.stringify({ ok: false, error: "no such route: " + key })) });
    }
    return Promise.resolve({ status: r.status, text: () => Promise.resolve(r.body) });
  }
  strict.calls = calls;
  return strict;
}

function loadPage(opts = {}) {
  const window = {};
  const strict = opts.strictRoutes ? makeStrictFetch(window, opts.strictRoutes) : null;
  if (strict) window.fetch = strict;     // 与浏览器一致：全局 fetch 就是 window.fetch
  const sandbox = {
    window,
    localStorage: makeLS(),
    document: undefined,                 // 让 init() 直接返回，测试只走可注入层
    setInterval: () => 1,
    clearInterval: () => {},
    setTimeout: (f) => f(),
    fetch: strict || (() => Promise.reject(new Error("测试必须显式注入 fetch"))),
    console,
    Date, JSON, Math, String, Number, Array, Object, parseFloat, parseInt, isFinite,
    encodeURIComponent, decodeURIComponent, Error, TypeError,
  };
  vm.createContext(sandbox);
  vm.runInContext(code, sandbox, { filename: "general_backtest.inline.js" });
  assert.ok(window.GBT, "页面未导出 window.GBT");
  return window.GBT;
}

function fakeUi() {
  const rec = { job: [], poll: [], route: [], hist: [], errors: [], results: [], reused: [], payload: [] };
  return {
    rec,
    setJobLine: (t) => rec.job.push(t),
    setPollLine: (t) => rec.poll.push(t),
    setStopEnabled: () => {},
    setRouteState: (t) => rec.route.push(t),
    setHistNote: (t) => rec.hist.push(t),
    showPayload: (b) => rec.payload.push(b),
    showError: (h, b, x) => rec.errors.push({ head: h, body: b, extra: x || null }),
    clearError: () => {},
    hideResult: () => { rec.results.push({ hidden: true }); },
    renderResult: (r, job) => rec.results.push({ job, result: r }),
    renderHistory: () => {},
    renderHistoryResult: () => {},
    pushHistory: () => {},
    setReusedBadge: (on, job) => rec.reused.push({ on, job }),
  };
}

/** 依次返回预设响应：每个元素 {status, text} */
function seqFetch(responses, calls) {
  let i = 0;
  return (url, opts) => {
    calls.push({ url, method: (opts && opts.method) || "GET", body: opts && opts.body });
    const r = responses[Math.min(i, responses.length - 1)];
    i += 1;
    return Promise.resolve({ status: r.status, text: () => Promise.resolve(r.text) });
  };
}

const RESULT_OK = {
  schema: "general_bt/result/v1",
  summary: { total_return_pct: 3.5, max_drawdown_pct: -1.4286, n_trades: 1, win_rate_pct: 100, avg_invested_pct: 12.5 },
  equity_curve: [
    { date: "20250102", nav: 1.0, equity: 1.0, inv_pct: 0 },
    { date: "20250103", nav: 1.05, equity: 1.05, inv_pct: 20 },
    { date: "20250106", nav: 1.035, equity: 1.035, inv_pct: 20 },
  ],
  trades: [
    { symbol: "600000.SH", signal_date: "20250102", exec_date: "20250103", side: "buy", price: 10.2, qty: 0.1, fee: 0.0015, pnl: null },
    { symbol: "600000.SH", signal_date: "20250103", exec_date: "20250106", side: "sell", price: 10.4, qty: 0.1, fee: 0.0015, pnl: 0.0184 },
  ],
  params_effective: { d0: "20250101", d1: "20250106", cost_per_side: 0.0015, cost_round_trip: 0.003,
                      strategy_id: "ma_cross", strategy_version: "1", snapshot_dir: "/tmp/snap" },
  snapshot: { snapshot_id: "demo", source: "manifest", sha256: "abc", bar_count: 1200 },
  versions: { engine: "general_bt/0.1", result: "general_bt/result/v1" },
  signal_meta: { strategy_id: "ma_cross", strategy_version: "1", asof: "20250106", n_signals: 2 },
};

const tests = [];
function t(name, fn) { tests.push({ name, fn }); }

// ---------------- 纯函数 ----------------
t("validateSignal：合法信号通过", (GBT) => {
  const r = GBT.validateSignal({
    schema: "general_signal/v1", strategy_id: "ma_cross", strategy_version: "1", asof: "20250630",
    signals: [{ symbol: "600000.SH", signal_date: "20250303", action: "buy" }],
  });
  assert.equal(r.ok, true, JSON.stringify(r.errors));
});

t("validateSignal：schema/asof/action/先于可用日 全部报错", (GBT) => {
  const r = GBT.validateSignal({
    schema: "wrong", strategy_id: "", strategy_version: "", asof: "20250630",
    signals: [{ symbol: "X", signal_date: "20250701", action: "hold" }],
  });
  assert.equal(r.ok, false);
  const joined = r.errors.join("|");
  assert.ok(joined.includes("general_signal/v1"), joined);
  assert.ok(joined.includes("strategy_id"), joined);
  assert.ok(joined.includes("asof"), joined);
  assert.ok(joined.includes("signal_date"), joined);
  assert.ok(joined.includes("action"), joined);
});

// ---------------- 提交体 ----------------
t("buildBody：成本键是 cost_per_side 且带 max_defer_days", (GBT) => {
  const b = GBT.buildBody({
    strategyId: "ma_cross", snapshotDir: "/tmp/snap", d0: "20250101", d1: "20250630",
    topN: "5", slotPct: "0.2", cost: "0.0015", slippageBps: "0", maxDeferDays: "5",
    initCash: "1", adjust: "none", limitCheck: "true", signalJson: "",
  });
  assert.equal(b.params.cost_per_side, 0.0015);
  assert.equal(b.params.max_defer_days, 5);
  assert.equal(b.params.limit_check, true);
  assert.equal(b.signal_payload, undefined);
  assert.equal(b.strategy_id, "ma_cross");
});

t("buildBody：坏输入直接抛错（不静默降级）", (GBT) => {
  const base = { strategyId: "ma_cross", snapshotDir: "/tmp/snap", d0: "20250101", d1: "20250630" };
  assert.throws(() => GBT.buildBody({ ...base, d1: "2024" }), /8 位日期/);
  assert.throws(() => GBT.buildBody({ ...base, d0: "20250701" }), /d0 必须早于 d1/);
  assert.throws(() => GBT.buildBody({ ...base, snapshotDir: "" }), /snapshot_dir 必填/);
  assert.throws(() => GBT.buildBody({ ...base, signalJson: "{bad json" }), /解析失败/);
  assert.throws(() => GBT.buildBody({ ...base, signalJson: '{"schema":"x"}' }), /未过契约校验/);
});

// ---------------- 曲线/回撤 ----------------
t("pickCurve：equity 优先，只有 nav 时回退并报键名", (GBT) => {
  const a = GBT.pickCurve({ equity_curve: [{ date: "d1", equity: 1.1 }, { date: "d2", nav: 1.2 }] });
  assert.equal(a.key, "equity");
  assert.equal(a.points.length, 1);   // 第二条只有 nav，与已锁定的 equity 不同键 → 跳过
  assert.equal(a.skipped, 1);
  const b = GBT.pickCurve({ equity_curve: [{ date: "d1", nav: 0.9 }, { date: "d2", nav: 1.0 }] });
  assert.equal(b.key, "nav");
  assert.equal(b.points.length, 2);
  assert.equal(GBT.pickCurve({}).key, null);
});

t("computeMddPct：按峰值回撤算，与点序无关", (GBT) => {
  const mdd = GBT.computeMddPct([
    { value: 1.0 }, { value: 1.2 }, { value: 0.9 }, { value: 1.1 },
  ]);
  assert.equal(mdd, -25);   // 1.2 → 0.9 = -25%
  assert.equal(GBT.computeMddPct([]), null);
});

t("consistency：summary 与原始数组打架时敢报", (GBT) => {
  const curve = GBT.pickCurve({ equity_curve: [{ date: "a", equity: 1.0 }, { date: "b", equity: 1.1 }] });
  const warns = GBT.consistency({ total_return_pct: 99, max_drawdown_pct: -50, n_trades: 7 }, curve, []);
  assert.ok(warns.some((w) => w.includes("最大回撤")), warns.join("|"));
  assert.ok(warns.some((w) => w.includes("成交笔数")), warns.join("|"));
  assert.ok(warns.some((w) => w.includes("总收益")), warns.join("|"));
});

t("consistency：真实结果一致时不报", (GBT) => {
  const curve = GBT.pickCurve(RESULT_OK);
  var warns = GBT.consistency(RESULT_OK.summary, curve, RESULT_OK.trades);
  assert.equal(warns.length, 0, warns.join(" | "));   // 跨 vm realm 不能比数组原型
});

// ---------------- 响应分类与错误 ----------------
t("classify：done/400/404/500/HTML/failed 都能分出类", (GBT) => {
  const done = GBT.classify(200, JSON.stringify({ ok: true, job: "j1", status: "done", result: { a: 1 } }));
  assert.equal(done.kind, "done");
  assert.equal(done.job, "j1");
  assert.ok(done.result);
  const bad = GBT.classify(400, JSON.stringify({ ok: false, error: "params missing: d0" }));
  assert.equal(bad.kind, "error");
  assert.match(bad.error, /params missing/);
  const nf = GBT.classify(404, JSON.stringify({ ok: false, error: "job not found" }));
  assert.equal(nf.kind, "notfound");
  const html = GBT.classify(502, "<html>bad gateway</html>");
  assert.equal(html.kind, "notjson");
  assert.match(GBT.errorText(html), /HTTP 502/);
  assert.match(GBT.errorText(html), /bad gateway/);
  const failed = GBT.classify(200, JSON.stringify({ ok: true, job: "j2", status: "failed", error: "boom", error_detail: "tb-line" }));
  assert.equal(failed.kind, "failed");
  assert.match(GBT.errorText(failed), /boom/);
  assert.match(GBT.errorText(failed), /tb-line/);
});

t("errorText：后端 error_detail 必须出现在原文里（负控不准吞）", (GBT) => {
  const c = GBT.classify(500, JSON.stringify({ ok: false, error: "internal error: X", error_detail: "Traceback ... ZeroDivisionError" }));
  const txt = GBT.errorText(c);
  assert.match(txt, /ZeroDivisionError/);
  assert.match(txt, /internal error: X/);
});

t("acceptResult：job 不一致就拒收（防串号/冒充）", (GBT) => {
  const ok = GBT.acceptResult({}, "j1", GBT.classify(200, JSON.stringify({ ok: true, job: "j1", status: "done", result: { s: 1 } })));
  assert.equal(ok.ok, true);
  const bad = GBT.acceptResult({}, "j1", GBT.classify(200, JSON.stringify({ ok: true, job: "j2", status: "done", result: { s: 1 } })));
  assert.equal(bad.ok, false);
  assert.match(bad.reason, /≠/);
  const none = GBT.acceptResult({}, "j1", GBT.classify(200, JSON.stringify({ ok: true, job: "j1", status: "running" })));
  assert.equal(none.ok, false);
});

// ---------------- 交互：提交 → 取结果 ----------------
t("交互：submit(同步 done) → 先取结果再渲染，且显示 job 与复用标记", async (GBT) => {
  const calls = [];
  const ui = fakeUi();
  GBT.setUi(ui);
  GBT.setDeps({
    fetch: seqFetch([
      { status: 200, text: JSON.stringify({ ok: true, job: "gbt-1", status: "done", reused: true }) },
      { status: 200, text: JSON.stringify({ ok: true, job: "gbt-1", status: "done", result: RESULT_OK }) },
    ], calls),
  });
  const r = await GBT.submit({
    strategyId: "ma_cross", snapshotDir: "/tmp/snap", d0: "20250101", d1: "20250630",
    topN: "5", slotPct: "0.2", cost: "0.0015", slippageBps: "0", maxDeferDays: "5",
    initCash: "1", adjust: "none", limitCheck: "true", signalJson: "",
  });
  assert.equal(r.ok, true);
  assert.equal(calls[0].method, "POST");
  assert.equal(calls[0].url, "/api/general_bt/submit");
  assert.equal(calls[1].method, "GET");
  assert.match(calls[1].url, /\/api\/general_bt\/result\?job=gbt-1$/);
  assert.ok(ui.rec.job.some((x) => x.includes("gbt-1")), JSON.stringify(ui.rec.job));
  assert.ok(ui.rec.reused.some((x) => x.on === true && x.job === "gbt-1"), "未标记 reused");
  const rendered = ui.rec.results.filter((x) => x.result);
  assert.equal(rendered.length, 1);
  assert.equal(rendered[0].job, "gbt-1");
  assert.equal(ui.rec.errors.length, 0);
});

t("交互：结果接口 400 → 显示错误原文，且不渲染任何结果", async (GBT) => {
  const ui = fakeUi();
  GBT.setUi(ui);
  GBT.setDeps({
    fetch: seqFetch([
      { status: 200, text: JSON.stringify({ ok: true, job: "gbt-2", status: "done" }) },
      { status: 400, text: JSON.stringify({ ok: false, error: "job required" }) },
    ], []),
  });
  await GBT.submit({
    strategyId: "ma_cross", snapshotDir: "/tmp/snap", d0: "20250101", d1: "20250630",
    topN: "5", slotPct: "0.2", cost: "0.0015", slippageBps: "0", maxDeferDays: "5",
    initCash: "1", adjust: "none", limitCheck: "true", signalJson: "",
  });
  assert.equal(ui.rec.results.filter((x) => x.result).length, 0, "错误时不许渲染结果");
  assert.ok(ui.rec.errors.length >= 1, "错误必须被显示");
  assert.match(ui.rec.errors[0].body, /job required/);
});

t("交互：submit 返回 404（未接线）→ 明确说未接线，不伪造成结果", async (GBT) => {
  const ui = fakeUi();
  GBT.setUi(ui);
  GBT.setDeps({
    fetch: seqFetch([{ status: 404, text: "<html>not found</html>" }], []),
  });
  const r = await GBT.submit({
    strategyId: "ma_cross", snapshotDir: "/tmp/snap", d0: "20250101", d1: "20250630",
    topN: "5", slotPct: "0.2", cost: "0.0015", slippageBps: "0", maxDeferDays: "5",
    initCash: "1", adjust: "none", limitCheck: "true", signalJson: "",
  });
  assert.equal(r.ok, false);
  assert.ok(ui.rec.route.some((x) => x.includes("未接线")), JSON.stringify(ui.rec.route));
  assert.equal(ui.rec.results.filter((x) => x.result).length, 0);
});

t("交互：后端串号（结果 job 与本次不符）→ 拒收并报错", async (GBT) => {
  const ui = fakeUi();
  GBT.setUi(ui);
  GBT.setDeps({
    fetch: seqFetch([
      { status: 200, text: JSON.stringify({ ok: true, job: "gbt-3", status: "done" }) },
      { status: 200, text: JSON.stringify({ ok: true, job: "gbt-OTHER", status: "done", result: RESULT_OK }) },
    ], []),
  });
  await GBT.submit({
    strategyId: "ma_cross", snapshotDir: "/tmp/snap", d0: "20250101", d1: "20250630",
    topN: "5", slotPct: "0.2", cost: "0.0015", slippageBps: "0", maxDeferDays: "5",
    initCash: "1", adjust: "none", limitCheck: "true", signalJson: "",
  });
  assert.equal(ui.rec.results.filter((x) => x.result).length, 0, "串号结果不许渲染");
  assert.ok(ui.rec.errors.some((e) => /拒收|≠/.test(e.head + e.body)), JSON.stringify(ui.rec.errors));
});

t("交互：坏信号在提交前就被挡住，不发请求", async (GBT) => {
  const calls = [];
  const ui = fakeUi();
  GBT.setUi(ui);
  GBT.setDeps({ fetch: seqFetch([{ status: 200, text: "{}" }], calls) });
  const r = await GBT.submit({
    strategyId: "ma_cross", snapshotDir: "/tmp/snap", d0: "20250101", d1: "20250630",
    topN: "5", slotPct: "0.2", cost: "0.0015", slippageBps: "0", maxDeferDays: "5",
    initCash: "1", adjust: "none", limitCheck: "true",
    signalJson: '{"schema":"general_signal/v1","strategy_id":"ma_cross","strategy_version":"1","asof":"20250630","signals":[{"symbol":"A","signal_date":"20250701","action":"buy"}]}',
  });
  assert.equal(r.ok, false);
  assert.equal(calls.length, 0, "坏输入不该发请求");
  assert.ok(ui.rec.errors.length === 1);
  assert.match(ui.rec.errors[0].body, /不可先于可用日|signal_date/);
});

// ---------------- 严格 this 守卫（t91 回归） ----------------
// 用例 → loadPage 的参数：给这两条装严格 fetch，其余沿用旧桩
const testOpts = {
  "严格 this：默认 fetch 以 window 为接收者 → 提交成功（t91 修复回归）": {
    strictRoutes: {
      "/api/general_bt/schema": { status: 200, body: JSON.stringify({ ok: true, versions: { engine: "general_bt/0.1", result: "general_bt/result/v1" }, strategies: ["ma_cross"], result: "general_bt/result/v1" }) },
      "/api/general_bt/submit": { status: 200, body: JSON.stringify({ ok: true, job: "gbt-strict-1", status: "done" }) },
      "/api/general_bt/result": { status: 200, body: JSON.stringify({ ok: true, job: "gbt-strict-1", status: "done", result: RESULT_OK }) },
    },
  },
};

const FORM = () => ({
  strategyId: "ma_cross", snapshotDir: "/tmp/snap", d0: "20250101", d1: "20250630",
  topN: "5", slotPct: "0.2", cost: "0.0015", slippageBps: "0", maxDeferDays: "5",
  initCash: "1", adjust: "none", limitCheck: "true", signalJson: "",
});

t("严格 this：默认 fetch 以 window 为接收者 → 提交成功（t91 修复回归）", async (GBT) => {
  const ui = fakeUi();
  GBT.setUi(ui);
  // 不 setDeps：走页面默认实现。若退回「存裸 fetch」，strictFetch 会因 this=deps 抛错。
  const r = await GBT.submit(FORM());
  assert.equal(r.ok, true, JSON.stringify(ui.rec.errors));
  const rendered = ui.rec.results.filter((x) => x.result);
  assert.equal(rendered.length, 1, "默认 fetch 路径必须真的拿到并渲染结果");
  assert.equal(rendered[0].job, "gbt-strict-1");
  assert.equal(ui.rec.errors.length, 0);
});

t("严格 this：存裸 fetch（未绑定）→ 旧实现必红，且错误进错误框", async (GBT) => {
  const ui = fakeUi();
  GBT.setUi(ui);
  // 把「裸函数」塞进 deps：调用时 this === deps ≠ window → 浏览器会抛 Illegal invocation
  GBT.setDeps({ fetch: makeStrictFetch({ /* 永远不是接收者 */ }, {}) });
  const r = await GBT.submit(FORM());
  assert.equal(r.ok, false, "未绑定实现必须失败，不能被当成成功");
  assert.ok(ui.rec.errors.length >= 1, "同步抛出也必须进错误框");
  assert.match(ui.rec.errors[0].body, /Illegal invocation/, ui.rec.errors[0].body);
  assert.equal(ui.rec.results.filter((x) => x.result).length, 0, "失败时不许渲染结果");
});

// ---------------- 真后端结果（若提供） ----------------
const realPath = process.env.GBT_REAL_RESULT;
if (realPath && fs.existsSync(realPath)) {
  const real = JSON.parse(fs.readFileSync(realPath, "utf8"));

  t("真实后端结果：曲线可解析且自洽（页面判据对真数据也成立）", (GBT) => {
    const cur = GBT.pickCurve(real);
    assert.ok(cur.key, "真实结果里 equity_curve 没有可识别净值键");
    assert.ok(cur.points.length > 0, "真实结果曲线点数为 0");
    const warns = GBT.consistency(real.summary, cur, real.trades);
    assert.equal(warns.length, 0, "页面自洽检查在真实结果上报警：" + warns.join(" | "));
  });

  t("真实后端结果：成交字段齐全（signal_date/exec_date 分列、pnl 允许 null）", (GBT) => {
    assert.ok(Array.isArray(real.trades), "trades 不是数组");
    for (const tr of real.trades) {
      for (const k of ["symbol", "signal_date", "exec_date", "side", "price", "qty", "fee"]) {
        assert.ok(k in tr, "trades 缺字段 " + k);
      }
      assert.ok("pnl" in tr, "trades 缺 pnl（null 也必须在）");
      if (tr.side === "buy") assert.equal(tr.pnl, null, "买入笔 pnl 应为 null");
    }
  });

  t("真实后端结果：params_effective 带 cost_per_side/cost_round_trip（单边口径）", (GBT) => {
    const pe = real.params_effective || {};
    assert.ok("cost_per_side" in pe, "params_effective 缺 cost_per_side");
    assert.ok("cost_round_trip" in pe, "params_effective 缺 cost_round_trip");
    assert.ok(Math.abs(pe.cost_round_trip - pe.cost_per_side * 2) < 1e-12, "往返 ≠ 2×单边");
  });

  t("真实后端结果：snapshot.source 属于约定值域", (GBT) => {
    const src = (real.snapshot || {}).source;
    assert.ok(["manifest", "computed", "unknown"].includes(src), "未知 source=" + src);
  });
}

// ---------------- 运行 ----------------
let pass = 0, fail = 0;
for (const { name, fn } of tests) {
  const GBT = loadPage(testOpts[name] || {});
  try {
    await fn(GBT);
    pass += 1;
    console.log("  PASS  " + name);
  } catch (e) {
    fail += 1;
    console.log("  FAIL  " + name + "\n        " + (e && e.message ? e.message.split("\n")[0] : e));
  }
}
console.log(`\n${pass} passed, ${fail} failed`);
process.exit(fail ? 1 : 0);
