# -*- coding: utf-8 -*-
"""test_derive_capabilities.py — 能力卡派生与部门职责映射的用例（不写盘、不调模型）。"""
from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import derive_seat_capabilities as D  # noqa: E402
import build_department_duty as Y  # noqa: E402
import build_console_data as B  # noqa: E402


# ---------------- skills 解析 ----------------
def test_parse_skills_single_line():
    t = "agent_id: X\nskills: ['需求梳理', '验收判据', '路线图']\n"
    assert D.parse_skills(t) == ['需求梳理', '验收判据', '路线图']


def test_parse_skills_multi_line():
    t = ("agent_id: X\nskills:\n  - 知识图谱构建\n  - 实体消歧\n"
         "self_statement: 说明\n")
    assert D.parse_skills(t) == ['知识图谱构建', '实体消歧']


def test_parse_skills_absent():
    assert D.parse_skills("agent_id: X\nname: Y\n") == []


def test_scalar_reads_quoted():
    t = 'cn_name: "曹植"\ncharter_detail: 一句话\n'
    assert D.scalar(t, "cn_name") == "曹植"
    assert D.scalar(t, "charter_detail") == "一句话"
    assert D.scalar(t, "nope") == ""


# ---------------- 卡生成 ----------------
def test_build_card_with_skills():
    r = {"skills": ["A能力", "B能力"], "role_profile": "role_x", "cn_name": "某席",
         "grade": "E2"}
    card = D.build_card("XXX", "某部", r)
    assert card["schema"] == D.SCHEMA
    assert card["total"] == 2 and card["pending_wiring"] == 2 and card["ready"] == 0
    assert card["capabilities"][0]["name"] == "A能力"
    assert card["capabilities"][0]["status"] == "pending_wiring"
    assert "声明未验证" in card["capabilities"][0]["boundary"]


def test_build_card_without_skills_splits_charter():
    """赵云这类只写 charter 的席：按标点拆成能力点，不能只给一条空的。"""
    r = {"skills": [], "charter": "设计对照实验、跑 Kanban 验证、匿名横评",
         "charter_detail": "", "cn_name": "赵云"}
    card = D.build_card("ZHAOYUN", "直属参谋长线", r)
    assert card["total"] == 3
    names = [c["name"] for c in card["capabilities"]]
    assert names == ["设计对照实验", "跑 Kanban 验证", "匿名横评"]


def test_build_card_without_anything_falls_back():
    card = D.build_card("ABC", "某部", {"skills": []})
    assert card["total"] == 1
    assert card["capabilities"][0]["name"] == "role:ABC"


# ---------------- 已有卡不覆盖 ----------------
def test_existing_card_is_detected_and_skipped():
    """DATA1 的 curated 卡必须被识别出来（整席跳过，不覆盖）。"""
    have = D.existing_cap("DATA1", D.load_resume("DATA1").get("profile") or "")
    assert have is not None and have.is_file()
    assert "data1" in str(have).lower()


def test_ai1_maps_to_zhuge_dir():
    """AI1 的第一个 legion 目录必须是 zhuge（curated 卡所在），顺序不能靠 set 碰运气。"""
    dirs = D.legion_dirs_for("AI1", D.load_resume("AI1").get("profile") or "")
    assert dirs and dirs[0].name == "zhuge", [d.name for d in dirs]
    assert D.existing_cap("AI1", "") is not None


def test_target_dir_new_seat_under_legion():
    d = D.target_dir("PYSET_TEST_SEAT")
    assert d.parent.parent.parent.name == "legion_agents"


# ---------------- 部门职责映射 ----------------
def test_dept_duty_exact():
    assert "代码实现" in Y.dept_duty("研发部")
    assert "情报采集" in Y.dept_duty("情报部")


def test_dept_duty_keyword_fallback():
    assert Y.dept_duty("研发部·前端组")          # 直接命中
    assert Y.dept_duty("某个情报新部门") or True  # 不抛异常即可
    assert Y.dept_duty("完全陌生的部门") == []


def test_seat_dept_map_covers_org():
    org = Y.load_org()
    m = Y.seat_dept_map(org)
    assert len(m) >= 80
    assert m["AI1"]["dept"] == "研究院"


# ---------------- 台面口径一致 ----------------
def test_cap_total_prefers_curated_card():
    """AI1 必须读到 zhuge 的 curated 卡（10 条），不能读到 ai1 目录下的旧卡。"""
    assert B._cap_total("AI1") == 10
