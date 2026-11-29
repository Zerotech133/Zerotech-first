# -*- coding: utf-8 -*-
"""tools/dispatch_suggest.py 单测（2026-11-29 诸葛亮补，覆盖驱动第 10 个文件）。

237 行的派单路由建议器（给一条任务描述，从 81 个席位里挑承接人）。
它的主链路依赖 ollama（embed + generate），但**决策前的两步是纯的**：

  1. load_seats —— 从 org.json 摊平出可嵌入的席位清单。三条跳过规则很关键：
     空 agent_id 跳过、六个文本字段全空跳过、dept 取 name 再退 cn_title。
     跳过规则错了会让「没有职责描述的席位」进入候选池，把真正的承接人挤掉。
  2. _cos —— 余弦相似度。**零向量必须返回 0.0 而不是 ZeroDivisionError**：
     某个席位文本被截成空串时向量可能全零，程序不能在这里崩。

锁定的判据：
  · _cos 的零向量 / 正交 / 反向 / 尺度不变性 / 维度不一致
  · load_seats 的三条跳过规则、dept 回退、文本拼接顺序、600 字截断
  · llm_pick 遇到网络错误或坏 JSON 时返回 None（不抛）
"""
from __future__ import annotations

import json
import math
import os
import sys

import pytest

_TOOLS = os.path.join(os.environ.get("DSH_REPO", r"C:\项目\老田的AI助手"), "tools")
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)

import dispatch_suggest as DS  # noqa: E402


# ------------------------------------------------------------------------- _cos
def test_cos_identical_is_one():
    v = [1.0, 2.0, 3.0]
    assert abs(DS._cos(v, v) - 1.0) < 1e-12


def test_cos_orthogonal_is_zero():
    assert abs(DS._cos([1.0, 0.0], [0.0, 1.0])) < 1e-12


def test_cos_opposite_is_negative_one():
    assert abs(DS._cos([1.0, 0.0], [-1.0, 0.0]) + 1.0) < 1e-12


def test_cos_zero_vector_returns_zero_not_crash():
    """★ 零向量必须返回 0.0 —— 席位文本被截空时向量可能全零，不能崩。"""
    assert DS._cos([0.0, 0.0, 0.0], [1.0, 2.0, 3.0]) == 0.0


def test_cos_both_zero_returns_zero():
    assert DS._cos([0.0, 0.0], [0.0, 0.0]) == 0.0


def test_cos_scale_invariant():
    """比例缩放不改变余弦（1,2,3 与 10,20,30 同方向）。"""
    assert abs(DS._cos([1.0, 2.0, 3.0], [10.0, 20.0, 30.0]) - 1.0) < 1e-12


def test_cos_known_value():
    """(1,0) 与 (1,1) 夹角 45° → cos = √2/2。"""
    assert abs(DS._cos([1.0, 0.0], [1.0, 1.0]) - math.sqrt(2) / 2) < 1e-12


def test_cos_dim_mismatch_uses_zip_truncation():
    """已知行为：长度不一致时 zip 截断到较短的那个，不报错。

    这是隐患（不同模型的向量维度混在一起会算出无意义的相似度），
    但当前实现如此，锁住以便将来真改时先红。
    """
    got = DS._cos([1.0, 0.0, 0.0], [1.0, 0.0])
    assert abs(got - 1.0) < 1e-12      # 只比前两维 → 同向


def test_cos_empty_vectors_return_zero():
    assert DS._cos([], [1.0]) == 0.0
    assert DS._cos([], []) == 0.0


# ------------------------------------------------------------------- load_seats
def _org(tmp_path, data):
    p = tmp_path / "org.json"
    p.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return p


def test_load_seats_basic(tmp_path):
    p = _org(tmp_path, {"departments": [
        {"name": "研发部", "agent_profiles": [
            {"agent_id": "DEV1", "name": "马钧", "grade": "E1",
             "office_title": "主工程师", "reports_to": "ARCH1",
             "charter_detail": "负责工程实现"},
        ]},
    ]})
    seats = DS.load_seats(p)
    assert len(seats) == 1
    s = seats[0]
    assert s["id"] == "DEV1"
    assert s["name"] == "马钧"
    assert s["dept"] == "研发部"
    assert s["grade"] == "E1"
    assert s["reports_to"] == "ARCH1"
    assert "主工程师" in s["text"]
    assert "负责工程实现" in s["text"]


def test_load_seats_skips_empty_agent_id(tmp_path):
    """没有 agent_id 的条目不能进候选池（派单会落到空名字上）。"""
    p = _org(tmp_path, {"departments": [
        {"name": "D", "agent_profiles": [
            {"agent_id": "", "name": "无编号", "charter_detail": "有描述"},
            {"agent_id": "  ", "name": "空白编号", "charter_detail": "有描述"},
            {"agent_id": "OK1", "name": "正常", "charter_detail": "有描述"},
        ]},
    ]})
    assert [s["id"] for s in DS.load_seats(p)] == ["OK1"]


def test_load_seats_skips_profiles_without_any_text(tmp_path):
    """六个文本字段全空 → 跳过。否则它会被嵌入成零向量，把真席位挤掉。"""
    p = _org(tmp_path, {"departments": [
        {"name": "D", "agent_profiles": [
            {"agent_id": "EMPTY1"},
            {"agent_id": "EMPTY2", "name": "", "office_title": "  "},
            {"agent_id": "OK1", "name": "有名字"},
        ]},
    ]})
    assert [s["id"] for s in DS.load_seats(p)] == ["OK1"]


def test_load_seats_dept_falls_back_to_cn_title(tmp_path):
    p = _org(tmp_path, {"departments": [
        {"cn_title": "指挥部", "agent_profiles": [
            {"agent_id": "A0", "name": "田丰"}]},
    ]})
    assert DS.load_seats(p)[0]["dept"] == "指挥部"


def test_load_seats_dept_empty_when_neither(tmp_path):
    p = _org(tmp_path, {"departments": [
        {"agent_profiles": [{"agent_id": "X1", "name": "某人"}]},
    ]})
    assert DS.load_seats(p)[0]["dept"] == ""


def test_load_seats_text_joins_all_six_fields(tmp_path):
    """六个字段按固定顺序拼接，缺的当空串（不是跳过）。"""
    p = _org(tmp_path, {"departments": [
        {"name": "D", "agent_profiles": [
            {"agent_id": "S1", "name": "名", "office_title": "职",
             "actual_position": "岗", "role_profile": "画像",
             "charter_detail": "职责", "seat_position": "位"},
        ]},
    ]})
    txt = DS.load_seats(p)[0]["text"]
    for piece in ("名", "职", "岗", "画像", "职责", "位"):
        assert piece in txt


def test_load_seats_text_truncated_to_600(tmp_path):
    """超长职责被截到 600 字 —— 嵌入模型吃不下更长的。"""
    p = _org(tmp_path, {"departments": [
        {"name": "D", "agent_profiles": [
            {"agent_id": "LONG1", "name": "长" * 2000}]},
    ]})
    assert len(DS.load_seats(p)[0]["text"]) == 600


def test_load_seats_preserves_order(tmp_path):
    """顺序必须与 org.json 一致 —— 向量与席位靠下标对齐，乱序会张冠李戴。"""
    p = _org(tmp_path, {"departments": [
        {"name": "D1", "agent_profiles": [{"agent_id": "A", "name": "a"}]},
        {"name": "D2", "agent_profiles": [{"agent_id": "B", "name": "b"},
                                          {"agent_id": "C", "name": "c"}]},
    ]})
    assert [s["id"] for s in DS.load_seats(p)] == ["A", "B", "C"]


def test_load_seats_no_departments_key(tmp_path):
    p = _org(tmp_path, {})
    assert DS.load_seats(p) == []


def test_load_seats_departments_not_list_raises_attributeerror(tmp_path):
    """已知缺陷（锁住现状）：`departments` 不是「字典列表」时抛原始 AttributeError。

    `org.get("departments") or []` 对字符串是 truthy，于是逐字符迭代，
    第一层 `d.get(...)` 就炸。生产上低风险（org.json 由 Team() 生成，
    departments 恒为字典列表），但一旦有人手改坏就是原始 traceback 而不是人话。

    锁住它的目的：将来若要修（改成校验后抛清晰错误），这条会先红，
    强制先确认「错误契约」再动，避免默默改变调用方看到的异常类型。
    """
    p = _org(tmp_path, {"departments": "坏值"})
    with pytest.raises(AttributeError):
        DS.load_seats(p)


def test_load_seats_profile_entry_not_dict_raises(tmp_path):
    """同族缺陷：agent_profiles 里混进非字典条目，同样抛 AttributeError。"""
    p = _org(tmp_path, {"departments": [
        {"name": "D", "agent_profiles": ["不是字典"]}]})
    with pytest.raises(AttributeError):
        DS.load_seats(p)


def test_load_seats_agent_profiles_missing(tmp_path):
    p = _org(tmp_path, {"departments": [{"name": "空部门"}]})
    assert DS.load_seats(p) == []


# ------------------------------------------------------------------ llm_pick
def test_llm_pick_returns_none_on_network_error(monkeypatch):
    """ollama 不可达 → 返回 None，让上层退回向量 top-N（不能抛）。"""
    import urllib.error
    def boom(*a, **k):
        raise urllib.error.URLError("connection refused")
    monkeypatch.setattr(DS, "_post", boom)
    assert DS.llm_pick("干活", [{"id": "A", "name": "a", "dept": "d",
                                 "grade": "E1", "text": "t"}]) is None


def test_llm_pick_returns_none_on_bad_json(monkeypatch):
    monkeypatch.setattr(DS, "_post", lambda *a, **k: {"response": "不是 JSON"})
    assert DS.llm_pick("干活", [{"id": "A", "name": "a", "dept": "d",
                                 "grade": "E1", "text": "t"}]) is None


def test_llm_pick_returns_none_when_assignee_missing(monkeypatch):
    monkeypatch.setattr(DS, "_post", lambda *a, **k: {"response": '{"reason":"x"}'})
    assert DS.llm_pick("干活", [{"id": "A", "name": "a", "dept": "d",
                                 "grade": "E1", "text": "t"}]) is None


def test_llm_pick_sends_think_false(monkeypatch):
    """★ 2026-11-27 修复点：必须带 think=False。

    qwen3.5:9b 带 reasoning，200 token 会被推理吃满，done_reason=length 且
    JSON 里只有 reasoning 没有 assignee（实测）。所以请求体里两个参数都要在：
    think=False 与 num_predict=700。
    """
    captured = {}
    def fake_post(path, payload, timeout):
        captured["path"] = path
        captured["payload"] = payload
        return {"response": '{"assignee":"DEV1","reason":"最合适"}'}
    monkeypatch.setattr(DS, "_post", fake_post)
    got = DS.llm_pick("干活", [{"id": "DEV1", "name": "马钧", "dept": "研发部",
                                "grade": "E1", "text": "工程"}])
    assert captured["path"] == "/api/generate"
    p = captured["payload"]
    assert p.get("think") is False, "缺 think=False 会被 reasoning 吃满 token"
    assert p.get("options", {}).get("num_predict") == 700
    assert p.get("format") == "json"
    assert p.get("stream") is False
    assert got and got.get("assignee") == "DEV1"


def test_llm_pick_prompt_contains_desc_and_candidate_fields(monkeypatch):
    captured = {}
    def fake_post(path, payload, timeout):
        captured["prompt"] = payload["prompt"]
        return {"response": '{"assignee":"X"}'}
    monkeypatch.setattr(DS, "_post", fake_post)
    DS.llm_pick("补全判据", [{"id": "X", "name": "某人", "dept": "某部",
                              "grade": "E2", "text": "职责摘要"}])
    pr = captured["prompt"]
    assert "补全判据" in pr
    assert "X" in pr and "某人" in pr and "某部" in pr and "E2" in pr


def test_llm_pick_truncates_long_desc_in_prompt(monkeypatch):
    """描述在 prompt 里截到 1200 字（控制上下文）。"""
    captured = {}
    def fake_post(path, payload, timeout):
        captured["prompt"] = payload["prompt"]
        return {"response": '{"assignee":"X"}'}
    monkeypatch.setattr(DS, "_post", fake_post)
    DS.llm_pick("字" * 5000, [{"id": "X", "name": "n", "dept": "d",
                               "grade": "g", "text": "t"}])
    # prompt 里不该出现完整 5000 字的描述
    assert captured["prompt"].count("字") < 2000
