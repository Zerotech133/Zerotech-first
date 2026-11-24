"""能力自检测试（WO-ZHAOYUN-CAP2）。"""

from __future__ import annotations

import importlib.util
import json
import time
from pathlib import Path

_WT = Path(__file__).resolve().parents[2]
_TOOL = _WT / "agent_platform" / "tools" / "capability_self_audit.py"
_spec = importlib.util.spec_from_file_location("capability_self_audit", str(_TOOL))
CA = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(CA)


def _profile(tmp_path, caps, generated_at=None):
    p = tmp_path / "profile"
    (p / "skills").mkdir(parents=True)
    (p / "skills" / "CAPABILITIES.json").write_text(
        json.dumps(
            {
                "generated_at": generated_at or time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                "total": len(caps),
                "ready": sum(1 for c in caps if c.get("status") == "ready"),
                "capabilities": caps,
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return p


def _tool_ref(tmp_path):
    f = tmp_path / "tools" / "ok_tool.py"
    f.parent.mkdir()
    f.write_text("# ok", encoding="utf-8")
    return str(f)


def test_ok_capabilities(tmp_path):
    ref = _tool_ref(tmp_path)
    prof = _profile(
        tmp_path,
        [
            {"name": "cap-a", "how": "python %s" % ref, "status": "ready"},
            {"name": "cap-b", "how": "无脚本", "status": "pending_key"},
        ],
    )
    rep = CA.check(prof)
    assert rep["ok"] is True and rep["drift"] == []
    assert rep["stale"] is False


def test_missing_ref_drift(tmp_path):
    prof = _profile(
        tmp_path,
        [
            {
                "name": "cap-bad",
                "how": "python C:/not/exist/paper_tool.py",
                "status": "ready",
            },
        ],
    )
    rep = CA.check(prof)
    assert rep["ok"] is False
    assert any(
        d["kind"] == "missing_ref" and d["capability"] == "cap-bad"
        for d in rep["drift"]
    )


def test_stale_generated_at(tmp_path):
    ref = _tool_ref(tmp_path)
    prof = _profile(
        tmp_path,
        [{"name": "cap-a", "how": ref, "status": "ready"}],
        generated_at="2020-01-01T00:00:00+08:00",
    )
    rep = CA.check(prof, max_age_hours=48)
    assert rep["ok"] is False and rep["stale"] is True
    assert any(d["kind"] == "stale" for d in rep["drift"])


def test_no_ref_ready_entry_is_warning(tmp_path):
    prof = _profile(tmp_path, [{"name": "cap-noref", "how": "手工", "status": "ready"}])
    rep = CA.check(prof)
    assert rep["ok"] is True
    assert any(w["kind"] == "no_ref" for w in rep["warnings"])


def test_unreadable_profile(tmp_path):
    rep = CA.check(tmp_path / "nope")
    assert rep["ok"] is False and rep["error"] == "capabilities_unreadable"


# ---------------- 卡 ↔ registry 双向对账（2026-11-25 T10 补盲区） ----------------

def _registry(tmp_path, skills, source):
    p = tmp_path / "registry.json"
    p.write_text(
        json.dumps(
            {
                "schema": "zhaoyun_skills/v1",
                "generated_at": "2026-11-22T12:24:08+0800",
                "source": str(source),
                "total": len(skills),
                "skills": skills,
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return p


def _skill_entry(tmp_path, name, verify_cmd=None):
    """造一个「registry 里登记齐全」的条目：SKILL.md 与 verify.py 都真实存在。"""
    d = tmp_path / "skills_repo" / name
    (d / "scripts").mkdir(parents=True, exist_ok=True)
    (d / "SKILL.md").write_text("# %s" % name, encoding="utf-8")
    script = d / "scripts" / "verify.py"
    script.write_text("# verify", encoding="utf-8")
    return {
        "name": name,
        "path": str(d / "SKILL.md"),
        "verify_cmd": verify_cmd or ("python %s" % script),
        "legacy_capability": name,
    }


def test_card_not_in_registry_is_drift(tmp_path):
    """盲区核心：卡里有、registry 没有 → 必须报 card_not_in_registry（此前静默）。"""
    ref = _tool_ref(tmp_path)
    prof = _profile(
        tmp_path,
        [
            {"name": "cap-a", "how": "python %s" % ref, "status": "ready"},
            {"name": "t-blindspot-probe", "how": "python %s" % ref, "status": "paper"},
        ],
    )
    reg = _registry(tmp_path, [_skill_entry(tmp_path, "cap-a")], prof / "skills" / "CAPABILITIES.json")
    rep = CA.check(prof, registry_path=reg)
    assert rep["ok"] is False
    hits = [d for d in rep["drift"] if d["kind"] == "card_not_in_registry"]
    assert [d["capability"] for d in hits] == ["t-blindspot-probe"], rep["drift"]
    assert rep["card_registry"]["in_card_not_registry"] == ["t-blindspot-probe"]


def test_registry_not_in_card_is_drift(tmp_path):
    """反向：registry 有、卡里没有（能力删了/改名）→ registry_not_in_card。"""
    ref = _tool_ref(tmp_path)
    prof = _profile(tmp_path, [{"name": "cap-a", "how": "python %s" % ref, "status": "ready"}])
    reg = _registry(
        tmp_path,
        [_skill_entry(tmp_path, "cap-a"), _skill_entry(tmp_path, "cap-ghost")],
        prof / "skills" / "CAPABILITIES.json",
    )
    rep = CA.check(prof, registry_path=reg)
    assert rep["ok"] is False
    hits = [d for d in rep["drift"] if d["kind"] == "registry_not_in_card"]
    assert [d["capability"] for d in hits] == ["cap-ghost"], rep["drift"]
    assert rep["card_registry"]["in_registry_not_card"] == ["cap-ghost"]


def test_card_registry_mismatch_when_verify_script_missing(tmp_path):
    """两边都有但 registry 的 verify 脚本是死链 → card_registry_mismatch（能定位到缺哪个文件）。"""
    ref = _tool_ref(tmp_path)
    prof = _profile(tmp_path, [{"name": "cap-a", "how": "python %s" % ref, "status": "ready"}])
    entry = _skill_entry(tmp_path, "cap-a")
    entry["verify_cmd"] = "python %s" % (tmp_path / "nope" / "verify.py")
    reg = _registry(tmp_path, [entry], prof / "skills" / "CAPABILITIES.json")
    rep = CA.check(prof, registry_path=reg)
    assert rep["ok"] is False
    hits = [d for d in rep["drift"] if d["kind"] == "card_registry_mismatch"]
    assert hits and hits[0]["capability"] == "cap-a", rep["drift"]
    assert "verify.py" in hits[0]["detail"], hits[0]["detail"]


def test_no_cross_seat_false_positive_when_source_differs(tmp_path):
    """默认不比对「不是从这张卡生成」的 registry：否则拿赵云 registry 套诸葛卡会满屏假漂移。"""
    ref = _tool_ref(tmp_path)
    prof = _profile(tmp_path, [{"name": "zhuge-only", "how": "python %s" % ref, "status": "ready"}])
    other_source = tmp_path / "someone_else" / "CAPABILITIES.json"
    reg = _registry(tmp_path, [_skill_entry(tmp_path, "zhaoyun-only")], other_source)
    rep = CA.check(prof, registry_path=None)  # 不显式指定就只认默认 registry，且源不一致 → 不比对
    assert [d for d in rep["drift"] if d["kind"].startswith(("card_not_in_registry", "registry_not_in"))] == []
    # 显式指定同一个 registry 则必须比对（供盲区回归测试使用）
    rep2 = CA.check(prof, registry_path=reg)
    assert any(d["kind"] == "card_not_in_registry" for d in rep2["drift"])


# ---------------- how 多入口：部分缺失必须报出来（2026-11-25 T14） ----------------

def test_partial_ref_multi_entry_reported_as_warning(tmp_path):
    """how 写 3 个入口、只有 1 个存在 → 报 partial_ref（warn 级，声明 3 / 检出 1）。

    旧实现只 re.search 第一个 .py：首入口在就直接 continue，后两个缺失永远看不见。
    """
    ref = _tool_ref(tmp_path)                       # 唯一存在的入口
    miss1 = tmp_path / "tools" / "nope_one.py"
    miss2 = tmp_path / "tools" / "nope_two.py"
    prof = _profile(tmp_path, [{
        "name": "cap-multi", "status": "ready",
        "boundary": "b",
        "how": "python %s；备选 python %s；页面 %s" % (ref, miss1, miss2),
    }])
    rep = CA.check(prof)
    partial = [w for w in rep["warnings"] if w["kind"] == "partial_ref"]
    assert partial, rep["warnings"]
    w = partial[0]
    assert (w["declared"], w["found"], len(w["missing"])) == (3, 1, 2), w
    assert "nope_one.py" in " ".join(w["missing"]) and "nope_two.py" in " ".join(w["missing"]), w
    assert "声明了 3 个入口，检出 1 个" in w["detail"], w["detail"]
    # 不升 fail：首入口存在时不应产出 missing_ref drift
    assert [d for d in rep["drift"] if d["kind"] == "missing_ref"] == [], rep["drift"]
    assert rep["ok"] is True


def test_first_ref_missing_still_drift(tmp_path):
    """首入口缺失仍是 drift（保留旧强度：不因改成多入口而放宽）。"""
    ref = _tool_ref(tmp_path)
    miss = tmp_path / "tools" / "nope_first.py"
    prof = _profile(tmp_path, [{
        "name": "cap-first-miss", "status": "ready", "boundary": "b",
        "how": "python %s；备选 python %s" % (miss, ref),
    }])
    rep = CA.check(prof)
    assert [d["kind"] for d in rep["drift"] if d["kind"] == "missing_ref"] == ["missing_ref"], rep["drift"]
    assert rep["ok"] is False
    assert rep["drift"][0]["ref"].endswith("nope_first.py"), rep["drift"][0]


def test_multi_entry_all_present_no_warning(tmp_path):
    """所有入口都在 → 不出 partial_ref/ no_ref（防假漂移）。"""
    ref1 = _tool_ref(tmp_path)
    ref2 = tmp_path / "tools" / "ok_tool2.py"
    ref2.write_text("# ok", encoding="utf-8")
    prof = _profile(tmp_path, [{
        "name": "cap-all", "status": "ready", "boundary": "b",
        "how": "python %s；再 python %s" % (ref1, ref2),
    }])
    rep = CA.check(prof)
    assert rep["ok"] is True, rep["drift"]
    assert rep["warnings"] == [], rep["warnings"]
