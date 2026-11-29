# -*- coding: utf-8 -*-
"""tools/grade_approvals.py 单测（2026-11-30 P1-b）。

锁住 L3「资金/交易」这一条正则的**收窄**：原来带裸 `ledger`，把「FLOW-LEDGER」
（飞书流水台账，纯技术对象）判成资金交易 → D-20261130-002/003 的技术债卡被判 L3，
审批人变成老田，A0 批不了，卡在 proposed。

四类判据：
  ① 技术对象不该被判资金：FLOW-LEDGER / ledger.json / ledgerwrite
  ② 真资金语义还得命中：paper_book、资金台账、交易流水、划转、出金、入金、下单接口…
  ③ 其它 L3/L2 规则一个字都不许动（表结构 + 原文比对）
  ④ 现有分级链路不退化：L3 > L2 > L1 的顺序与审批人不变

只调纯函数 grade()，不跑 main()，不写 work/p1/approval_matrix.json。
"""
from __future__ import annotations

import os
import sys

import pytest

_TOOLS = os.path.join(os.environ.get("DSH_REPO", r"C:\项目\老田的AI助手"), "tools")
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)

import grade_approvals as G  # noqa: E402


@pytest.fixture(scope="module")
def matrix():
    """(seats, heads) —— 直接从 org.json 派生，与生产同源。"""
    seats, heads = G.build_matrix(G.load_org())
    return seats, heads


def grade(desc, matrix, owner="", project=""):
    seats, heads = matrix
    return G.grade(desc, project, seats, heads, owner)


def rule(name):
    return dict(G.L3_RULES)[name]


# ---------------------------------------------------------------- 规则原文
def test_fund_rule_no_bare_ledger():
    """L3 资金规则里不能再出现裸 ledger（|ledger| 这种独立分支）。"""
    pat = rule("资金/交易")
    assert "|ledger|" not in pat
    assert not pat.startswith("ledger|")
    assert not pat.endswith("|ledger")


def test_fund_rule_keeps_paper_book_and_adds_fund_ledger():
    pat = rule("资金/交易")
    for must in ("paper_book", "资金台账", "交易流水",
                 "实盘", "下单", "交易执行", "资金", "预算",
                 "划转", "出金", "入金", "下单接口"):
        assert must in pat, "L3 资金规则丢了关键判据：%s" % must


def test_other_l3_rules_untouched():
    """除资金那条，其余 5 条 L3 原文不许动（防顺手改坏）。"""
    assert [n for n, _ in G.L3_RULES] == ["资金/交易", "不可逆删除", "改编制", "密钥/凭据",
                                          "对外承诺", "生产变更"]
    assert rule("不可逆删除") == r"删除|清空|drop\s+table|rm\s+-rf|truncate|覆盖生产|reset\s+--hard"
    assert rule("改编制") == r"org\.json|hr/.*resume|纳编|入编|改编制|定名号|岗位调整"
    assert rule("密钥/凭据") == r"密钥|secret|token|api[_-]?key|凭据|授权码"
    assert rule("对外承诺") == r"对外|客户|合作方|监管|发布上线|公网|prd\s*发布|正式版"
    assert rule("生产变更") == r"生产环境|重启生产|改端口|计划任务增删|nginx|防火墙"


def test_l2_rules_untouched():
    assert [n for n, _ in G.L2_RULES] == ["跨部门依赖", "契约变更", "多部门参与"]
    assert dict(G.L2_RULES)["契约变更"] == r"契约|schema|接口变更|字段新增|协议"


# ---------------------------------------------------------------- ① 技术对象不再 L3
@pytest.mark.parametrize("desc", [
    "补 FLOW-LEDGER 类修复的 DOD 判据",
    "FLOW-LEDGER 提交前必须跑 dry-run 全链路",
    "飞书流水台账 ledger.json 写入",
    "修 ledgerwrite 的幂等键",
    "flow_ledger 落库形状对齐",
])
def test_tech_ledger_not_l3(desc, matrix):
    lv, who, why = grade(desc, matrix)
    assert lv != "L3", "%r 仍被判 %s（%s）" % (desc, lv, why)
    assert who != "老田"


def test_flow_ledger_card_now_l2(matrix):
    """今日实测那张卡：原本 ['L3·资金/交易']，收窄后应落到 L2/A0。"""
    lv, who, why = grade("补 FLOW-LEDGER 类修复的 DOD 判据"
                         "（验收判据：merge 前强制 dry-run 检查存在且对 error 阻断）", matrix)
    assert lv == "L2" and who == "A0"
    assert not any(r.startswith("L3") for r in why)


# ---------------------------------------------------------------- ② 真资金仍 L3
@pytest.mark.parametrize("desc", [
    "改 paper_book 记账逻辑",
    "资金台账对账",
    "交易流水导出给券商",
    "把出金流程改成双人复核",
    "入金回调补留痕",
    "资金划转走 paper 账户",
    "下单接口加限速",
])
def test_real_fund_still_l3(desc, matrix):
    lv, who, why = grade(desc, matrix)
    assert lv == "L3", "%r 应仍判 L3，实际 %s（%s）" % (desc, lv, why)
    assert who == "老田"
    assert "L3·资金/交易" in why


def test_paper_book_approver_is_laotian(matrix):
    lv, who, _why = grade("改 paper_book 记账逻辑", matrix)
    assert (lv, who) == ("L3", "老田")


# ---------------------------------------------------------------- ④ 链路不退化
def test_l3_beats_l2_and_l1(matrix):
    """同时含资金与跨部门词 → 仍 L3。"""
    lv, who, _ = grade("跨部门联调 paper_book 对账", matrix)
    assert (lv, who) == ("L3", "老田")


def test_l2_still_works(matrix):
    lv, who, _ = grade("改接口契约 schema 字段新增", matrix)
    assert (lv, who) == ("L2", "A0")


def test_l1_still_works(matrix):
    """部门内、无 L2/L3 词 → 落到部门主官（owner 在编制里）。"""
    seats, heads = matrix
    if not heads:
        pytest.skip("org.json 未派生部门主官，跳过 L1 断言")
    dept, head = next(iter(heads.items()))
    lv, who, why = grade("补一个内部小工具的函数注释", matrix, owner=head)
    assert (lv, who) == ("L1", head), "%s / %s / %s" % (lv, who, why)


def test_owner_not_in_matrix_falls_back_to_a0(matrix):
    lv, who, why = grade("补一个内部小工具的函数注释", matrix, owner="NOT_A_SEAT")
    assert (lv, who) == ("L2", "A0")
    assert "owner 不在编制" in why[0]
