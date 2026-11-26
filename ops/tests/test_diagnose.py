# -*- coding: utf-8 -*-
"""ops/diagnose 的用例。

守的是 2026-11-26 建 P1 时踩出来的两件事（都是判错，不是崩）：

① **「一次性触发器」不能看 Repetition.Interval 为空**
   MSFT_TaskWeeklyTrigger 本来就没有 Repetition —— 它的周期在 DaysOfWeek/Interval。
   第一版按「rep 为空 = 一次性」判，把一张 NextRun=11/29 的周任务说成「死了」。
   真判据是 **NextRun**：有值会再跑，空才是不会再跑。

② **凭据类不能只看环境变量**
   XmapSync 环境变量 CAINIAO_MYSQL_DSN 未设置，但脚本有 _load_env_local_dsn()
   从配置文件加载 —— 真因是日志里那行「MySQL 不可达 (2003 ... timed out)」。
   取证的价值在于「把日志摆出来」，不在于「按环境变量猜结论」。

这两个错有一个共同点：**都是查一下就能避免的**，跟本次审计里另外三个同源
（AST 判据写宽 / grep 漏上下文 / 覆盖退役脚本）。
所以用例要守「判据本身对不对」，不只守「会不会崩」。
"""
from __future__ import annotations


import re
import sys
from pathlib import Path

import pytest

OPS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(OPS))

import diagnose as DG  # noqa: E402


# ── rule_for：任务名 → 取证规则 ──
@pytest.mark.parametrize("task,kind", [
    ("XmapSync", "credential"),
    ("AnnHistoryWeekly", "one_shot"),
    ("GlobalFutSync", "registered"),
    ("TdxSyncProbe", "log_based"),
    ("TdxSync_A_高频", "log_based"),
    ("TdxSync_B_财务", "log_based"),
])
def test_rule_matching(task, kind):
    assert DG.rule_for(task).get("kind") == kind


def test_unknown_task_gets_empty_rule():
    """没登记的任务不该硬套某个规则 —— 走通用取证。"""
    assert DG.rule_for("某个从没见过的任务") == {}


# ── ① 一次性判据：看 NextRun 不看 rep ──
def test_one_shot_judges_by_nextrun(monkeypatch):
    """ev_one_shot 必须按 **NextRun** 判「会不会再跑」，不按 Repetition。

    用 mock 而不是读源码：读源码要剥 docstring/缩进，两次都写错
    （先被注释里的「Repetition」误伤，又被 ast.get_source_segment 的缩进搞崩）。
    **验行为比验源码可靠**——源码怎么写怎么写都行，输出对不对才是判据。

    场景：周任务、rep 为空、NextRun 有值 → 必须说「还会再跑」。
    """
    def fake_ps(cmd, timeout=120):
        if "NextRunTime" in cmd:
            return "2026\u5e7411\u670829\u65e5 10:30:00"
        if "Triggers" in cmd or "Triggers" in cmd:
            return "MSFT_TaskWeeklyTrigger|start=2026-10-27T10:30:00+08:00|rep="
        return ""
    monkeypatch.setattr(DG, "ps", fake_ps)
    out = "\n".join(DG.ev_one_shot("AnnHistoryWeekly"))
    assert "还会再跑" in out, \
        "NextRun 有值时必须说「还会再跑」—— WeeklyTrigger 本就没有 Repetition，不能据此判死"
    assert "不会再跑" not in out.split("还会再跑")[0], "前半段不能先下「不会再跑」的结论"


def test_one_shot_reports_dead_when_nextrun_empty(monkeypatch):
    """反向对照：NextRun 为空 → 必须说「不会再跑」。"""
    def fake_ps(cmd, timeout=120):
        if "NextRunTime" in cmd:
            return ""          # 空
        return "MSFT_TaskTimeTrigger|start=2026-10-27T10:30:00+08:00|rep="
    monkeypatch.setattr(DG, "ps", fake_ps)
    out = "\n".join(DG.ev_one_shot("某个任务"))
    assert "不会再跑" in out, "NextRun 为空必须说「不会再跑」"


def test_one_shot_explains_both_branches():
    """源码里要同时说明「NextRun 有值」和「NextRun 为空」两种含义。"""
    import inspect
    src = inspect.getsource(DG.ev_one_shot)
    assert "还会再跑" in src, "NextRun 有值时要说明「还会再跑」"
    assert "不会再跑" in src, "NextRun 为空时要说明「不会再跑」"


# ── ② 凭据判据：不能从环境变量直接下结论 ──
def test_credential_does_not_conclude_from_env_alone():
    """ev_credential 里不能出现「未设置 ← 这就是缺的那个」这种断言。"""
    import inspect
    src = inspect.getsource(DG.ev_credential)
    assert "这就是缺的那个" not in src, \
        "环境变量未设置不等于缺凭据 —— 脚本可能从 .env 加载（XmapSync 就是这样）"
    # 必须提示「看日志更准」
    assert ("日志" in src) or ("_load_env" in src) or ("不一定是原因" in src), \
        "凭据类取证必须提示「真正的判据在日志里」"


def test_credential_mentions_env_file_loading():
    """要写清「环境变量没设 ≠ 没有凭据」这个坑。"""
    import inspect
    src = inspect.getsource(DG.ev_credential)
    assert ("环境变量没设" in src) or (".env" in src), \
        "必须提醒脚本可能从 .env / *_local.py 加载凭据"


# ── diagnose() 的输出结构 ──
def test_diagnose_structure():
    d = DG.diagnose("某个从没见过的任务", 1)
    assert d["task"] == "某个从没见过的任务"
    assert d["rc"] == 1
    assert d["classified"] == "failed"
    assert isinstance(d["sections"], list) and d["sections"], "至少要有一节证据"
    # 每节是 (标题, items) 二元组
    for title, items in d["sections"]:
        assert isinstance(title, str) and title
        assert isinstance(items, list) and items, "空证据节没意义"


def test_diagnose_has_exit_code_source_section():
    """每份取证都要有「退出码出处」—— 否则 rc=4 是什么没人知道。"""
    d = DG.diagnose("某个任务", 4)
    titles = [t for t, _ in d["sections"]]
    assert any("退出码" in t for t in titles), titles


def test_diagnose_has_log_section():
    """每份取证都要有「日志尾部」—— 这是最有用的一节。"""
    d = DG.diagnose("某个任务", 1)
    titles = [t for t, _ in d["sections"]]
    assert any("日志" in t for t in titles), titles


# ── render_md：产物必须说明「不下结论」 ──
def test_render_md_says_no_conclusion():
    d = DG.diagnose("某个任务", 1)
    md = DG.render_md(d)
    assert "只摆证据" in md, "md 开头必须声明「只摆证据，不下结论」"
    assert d["task"] in md
    assert "## 待办" in md or not d["actions"]


def test_render_md_has_all_sections():
    d = DG.diagnose("某个任务", 1)
    md = DG.render_md(d)
    for title, _ in d["sections"]:
        assert "## " + title in md, "节 %s 没写进 md" % title


# ── _root_cause：从取证结果提炼真因，让告警说真话 ──
import health_check_tasks as HC  # noqa: E402


def test_root_cause_from_log_exit_line():
    """日志尾部里的 `[exit 3] 菜鸟 MySQL 不可达：...` 应该提炼成「菜鸟 MySQL 不可达」。

    这是 2026-11-26 的实例：Rc=3 的语义是「跳过（锁占用或凭据缺失）」，
    但真因是 MySQL 连不上。**告警说「缺凭据」会让人按错方向修。**
    """
    d = {
        "sections": [
            ("日志尾部", [
                '日志 xx/xmap_sync.out（9295 B）：',
                '[exit 3] 菜鸟 MySQL 不可达：(2003, "Can\'t connect to MySQL server on \'192.168.203.48\' (timed out)")（host 见 DSN；内网不）',
            ]),
        ],
    }
    got = HC._root_cause(d)
    assert "MySQL 不可达" in got, got
    assert "凭据" not in got, "不该再提凭据 —— 真因在网络"
    assert "192.168" not in got, "IP 不该进告警正文（太长，md 里有）"


def test_root_cause_from_broken_registration():
    """注册信息读不到 → 「任务注册损坏」。"""
    d = {"sections": [("注册信息可读性", ["Get-ScheduledTaskInfo: ERR: 系统找不到指定的文件。",
                                        "⚠️ **任务注册信息读不到**"])]}
    assert HC._root_cause(d) == "任务注册损坏"


def test_root_cause_from_missing_script():
    d = {"sections": [("脚本路径", ["脚本 xx/y.py：**不存在** ❌"])]}
    assert "不存在" in HC._root_cause(d)


def test_root_cause_returns_empty_when_unknown():
    """提不出真因就返回空，让调用方退回 _short_why —— 不编。"""
    assert HC._root_cause({}) == ""
    assert HC._root_cause(None) == ""
    assert HC._root_cause({"sections": [("任务配置", ["State=Ready"])]}) == ""


def test_build_message_prefers_root_cause_over_short_why():
    """build_message 有取证时用真因，没取证时退回 _short_why。"""
    t1 = HC.TaskState("XmapSync", "", "", "3")
    t2 = HC.TaskState("GlobalFutSync", "", "", "")

    diags = {
        "XmapSync": {"sections": [("日志尾部", ['[exit 3] 菜鸟 MySQL 不可达：(2003, ...)'])]},
        "GlobalFutSync": {"sections": [("注册信息可读性", ["ERR: 系统找不到指定的文件"])]},
    }
    msg = HC.build_message([], [t1, t2], [], diags=diags)
    assert "MySQL 不可达" in msg, msg
    assert "注册损坏" in msg, msg
    assert "缺凭据" not in msg, "有取证时不该再说「缺凭据」"

    # 没有取证时退回原来的说法
    msg2 = HC.build_message([], [t1], [], diags=None)
    assert "缺凭据" in msg2 or "跳过" in msg2, msg2
