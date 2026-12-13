# -*- coding: utf-8 -*-
"""portal/general_backtest.html 的静态检查 + 可注入 fake fetch 的交互测试入口。

分两层：
  1. 静态层（本文件，纯 Python）：结构/路由/禁止项/关键语义是否真的写进页面；
  2. 交互层（node portal/tests/general_backtest_page_test.mjs）：把页面里的 <script> 抽出来，
     在 vm 里注入 fake fetch / fake ui 跑「提交 → 轮询 → 渲染 → 报错」的真实状态机。

为什么交互测试让 node 跑而不是 Python：页面逻辑是 JS，Python 侧没有 JS 引擎；
用 node 执行同一份源码，测的就是**页面上真正会跑的那段代码**，不是它的复制品。

硬约束（踩过的坑）：subprocess.run 必须显式 stdin=DEVNULL —— pytest 捕获期 stdin 句柄已关闭，
子进程继承会触发 `OSError: [WinError 6] 句柄无效`，表现为「单跑过、整套偶发红」。
"""
from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
PAGE = ROOT / "portal" / "general_backtest.html"
NODE_TEST = Path(__file__).resolve().parent / "general_backtest_page_test.mjs"

SUBMIT_ROUTE = "/api/general_bt/submit"
RESULT_ROUTE = "/api/general_bt/result"
SCHEMA_ROUTE = "/api/general_bt/schema"


@pytest.fixture(scope="module")
def html() -> str:
    assert PAGE.is_file(), "页面不存在：%s" % PAGE
    raw = PAGE.read_bytes()
    assert not raw.startswith(b"\xef\xbb\xbf"), "页面不应带 UTF-8 BOM"
    text = raw.decode("utf-8")
    # .gitattributes: `portal/*.html text eol=crlf` —— 本仓的页面一律 CRLF（wb-eol 门禁会拦 LF）
    assert text.count("\r\n") == text.count("\n") > 0, "页面应为 CRLF 行尾（.gitattributes: portal/*.html）"
    return text


# ---------------------------------------------------------------- 静态：路由与禁止项
def test_routes_are_the_agreed_two_plus_schema(html):
    assert SUBMIT_ROUTE in html
    assert RESULT_ROUTE in html
    assert SCHEMA_ROUTE in html, "首屏探测应走 /schema（能区分未接线与 job 不存在）"
    # 不得误绑专用链路：正文可以「提到」它解释边界，但可执行代码里不许出现
    js = html[html.index("/*GBT_START*/"):html.index("/*GBT_END*/")]
    assert "/api/bt2_run" not in js, "通用页的 JS 不得调用 bt2 专用链路"
    assert 'href="/bt2_view.html"' in html, "应在导航里给出专用页入口，而不是混进本页"


def test_no_external_resources(html):
    """离线可开：不允许任何外链脚本/样式/CDN。"""
    for m in re.finditer(r'(?:src|href)\s*=\s*"([^"]+)"', html):
        url = m.group(1)
        if url.startswith("data:"):
            continue
        assert url.startswith("/"), "外部资源禁止：%r（只允许本机 /static 与同源绝对路径）" % url
    assert "cdn" not in html.lower()
    assert "googleapis" not in html.lower()


def test_no_popups_and_no_eval(html):
    for bad in ("alert(", "confirm(", "prompt(", "eval("):
        assert bad not in html, "页面禁止 %s" % bad


def test_no_baked_result_numbers(html):
    """零 mock：页面里不能有「结果型」数据字面量。"""
    assert not re.search(r"equity_curve\s*[:=]\s*\[", html), "不得内置 equity_curve 数组"
    assert not re.search(r'"nav"\s*:\s*0?\.\d', html), "不得内置净值点"
    assert not re.search(r"total_return_pct\s*:\s*-?\d", html), "不得内置收益数字"
    # 正向断言：页面必须明说「不显示示例结果」，而不是静默兜底
    assert ("不显示" in html and "示例结果" in html) or ("零 mock" in html), \
        "页面应显式声明不会用示例/伪造结果顶替"


# ---------------------------------------------------------------- 静态：展示项齐备
@pytest.mark.parametrize("el_id", [
    "f-strategy-id", "f-source", "f-signal-json", "btn-sample", "btn-validate", "sig-status",
    "f-snapshot-dir", "f-d0", "f-d1", "f-topn", "f-slotpct",
    "f-cost", "f-slip", "f-defer", "f-initcash", "f-adjust", "f-limit",
    "btn-submit", "btn-stop", "job-line", "poll-line", "payload-body", "reuse-badge",
    "eff-body", "ver-body", "data-version", "clamp-note", "curve-key-note",
    "kpis", "chart", "chart-note", "trades-body", "trades-note", "expired-body",
    "consistency", "err-head", "err-body", "hist-list", "sec-upgrade",
])
def test_required_elements_exist(html, el_id):
    assert 'id="%s"' % el_id in html, "缺少元素 #%s" % el_id


def test_signal_and_exec_date_are_two_columns(html):
    """成交明细里必须是两列：信号日（收盘后可用）与执行日（次日开盘），不许合并。"""
    assert "信号日（收盘后可用）" in html
    assert "执行日（次日开盘）" in html
    assert "信号日/执行日" not in html
    trades_head = html[html.index('id="trades-body"') - 1200:html.index('id="trades-body"')]
    assert "信号日（收盘后可用）" in trades_head and "执行日（次日开盘）" in trades_head


def test_effective_params_and_versions_are_rendered(html):
    for key in ("params_effective", "versions", "snapshot", "signal_meta"):
        assert key in html, "结果区应渲染 %s" % key
    assert "后端已钳制窗口" in html, "d0/d1 被钳制时必须标出来"


def test_cost_is_per_side(html):
    assert "cost_per_side" in html
    assert "单边" in html and "往返" in html, "必须写清单边/往返，避免被读成双边"


def test_unknown_is_first_class(html):
    assert "gb-unk" in html
    assert '=== "unknown"' in html or "'unknown'" in html
    assert "不可复现" in html, "数据版本未知必须标不可复现"


def test_error_carries_backend_detail(html):
    assert "error_detail" in html, "后端 error_detail 必须进错误框"
    assert "响应原文" in html, "非 JSON 响应要贴原文"


def test_upgrade_section_is_disabled(html):
    assert "gb-disabled" in html
    seg = html[html.index('id="sec-upgrade"'):]
    assert seg.count("disabled") >= 3, "升级版区块应为禁用占位"
    assert "未实现" in seg


def test_history_is_separated_from_current(html):
    assert "历史任务" in html and "不是本次任务" in html
    assert "reused" in html, "同输入复用时必须显式提示（后端会返回 reused:true）"


# ---------------------------------------------------------------- 交互层（node）
def test_interaction_with_injected_fake_fetch():
    node = shutil.which("node")
    if not node:
        pytest.skip("本机没有 node，交互测试无法执行（不是通过）")
    assert NODE_TEST.is_file(), "交互测试脚本缺失：%s" % NODE_TEST
    proc = subprocess.run(
        [node, str(NODE_TEST), str(PAGE)],
        capture_output=True,       # 显式捕获，下面按 rc 判定
        stdin=subprocess.DEVNULL,  # Windows pytest 捕获期必备：否则 WinError 6 偶发
        text=True, encoding="utf-8", errors="replace", timeout=120,
    )
    out = (proc.stdout or "") + (proc.stderr or "")
    assert proc.returncode == 0, "交互测试未通过：\n" + out[-4000:]
    # t91：mjs 增到 18 条（+2 条严格 this 守卫）。判据改为「至少 16 且 0 failed」：
    # 下限能拦住「用例被删掉」，同时不为「新增用例」造红灯（数量不写死）。
    m = re.search(r"(\d+) passed, 0 failed", out)
    assert m and int(m.group(1)) >= 16, "用例数不达标（期望 ≥16 passed / 0 failed）：\n" + out[-2000:]
