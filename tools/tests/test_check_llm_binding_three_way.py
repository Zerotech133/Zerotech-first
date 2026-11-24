# -*- coding: utf-8 -*-
"""三方对账（org / 五角色台账 / 载体 config）测试。

重点守两件事：
  1. 三方一致 → 不报；单边漂移 → 报；**两侧同旧 → 必须报**（本工具存在的理由）；
  2. 反向验证：把第三个源关掉（--two-way-only，等价旧口径 org↔台账）时，
     「两侧同旧」那条用例必须变绿 —— 证明盲区真实存在、本工具确实补上了它。

全部用 tmp_path 造数据，不碰真仓、不读本机 ~/.hermes。
"""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

TOOL = Path(__file__).resolve().parents[2] / "tools" / "check_llm_binding_three_way.py"
_spec = importlib.util.spec_from_file_location("check_llm_binding_three_way", str(TOOL))
CB = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(CB)


# ---------------------------------------------------------------------------
# 造数据
# ---------------------------------------------------------------------------
def _write_json(path: Path, obj) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")
    return path


def _write_config(path: Path, default: str, provider: str = "custom") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "model:\n"
        "  # 天枢中转\n"
        "  provider: %s\n"
        "  default: %s\n"
        "  api_key: \"sk-should-never-be-read\"\n"
        "  local_fallback:\n"
        "    provider: ollama\n"
        "    default: qwen3.5:9b\n" % (provider, default),
        encoding="utf-8",
    )
    return path


def _env(tmp_path: Path, org_binding: str, ledger_binding: str, config_default,
         provider: str = "custom", seat: str = "GUANYU") -> Path:
    """建一个最小仓库根 + profiles 根，返回 root。"""
    root = tmp_path / "repo"
    _write_json(root / "agent_platform" / "registry" / "org.json", {
        "departments": [{"dept": "chief_line", "agent_profiles": [
            {"agent_id": seat, "llm_binding": org_binding, "grade": "E3"},
        ]}],
    })
    _write_json(root / "agent_platform" / "registry" / "five_roles_onboard.json", {
        "roles": [{"agent_id": seat, "llm_binding": ledger_binding, "status": "active"}],
    })
    profiles = tmp_path / "profiles"
    if config_default is not None:
        _write_config(profiles / seat.lower() / "config.yaml", config_default, provider)
    return root


def _run(root: Path, tmp_path: Path, *extra):
    argv = ["--root", str(root), "--profiles-root", str(tmp_path / "profiles"), *extra]
    return CB.main(argv)


def _row(root: Path, tmp_path: Path, two_way: bool = False, seat: str = "GUANYU"):
    org = CB._read_json(root / "agent_platform" / "registry" / "org.json")
    led = CB._read_json(root / "agent_platform" / "registry" / "five_roles_onboard.json")
    rep = CB.check(org, led, tmp_path / "profiles", [seat], two_way)
    assert len(rep["rows"]) == 1, rep["rows"]
    return rep, rep["rows"][0]


# ---------------------------------------------------------------------------
# 判定口径单测
# ---------------------------------------------------------------------------
def test_model_of_takes_last_slash_segment():
    """模型名取最后一个 / 之后：provider 是中转商，不能拿它推厂商。"""
    assert CB.model_of("glm/glm-5.3") == "glm-5.3"
    assert CB.model_of("deepseek/deepseek-v4-pro") == "deepseek-v4-pro"
    assert CB.model_of("openai/gpt-6.0") == "gpt-6.0"
    assert CB.model_of("glm-5.3") == "glm-5.3"
    assert CB.model_of("none") == ""
    assert CB.model_of("") == ""


def test_provider_of_prefix():
    assert CB.provider_of("glm/glm-5.3") == "glm"
    assert CB.provider_of("deepseek/deepseek-v4-pro") == "deepseek"
    assert CB.provider_of("glm-5.3") == ""


def test_config_parser_ignores_api_key(tmp_path):
    """只读 model.provider/default；api_key 不进结果（防止顺手把密钥带进报告）。"""
    cfg = _write_config(tmp_path / "guanyu" / "config.yaml", "glm-5.3")
    res = CB.read_carrier_config(tmp_path / "guanyu")
    assert res["exists"] is True
    assert res["default"] == "glm-5.3" and res["provider"] == "custom"
    assert "sk-should-never-be-read" not in json.dumps(res, ensure_ascii=False)


# ---------------------------------------------------------------------------
# 用例 1：三方一致 → pass
# ---------------------------------------------------------------------------
def test_case_consistent_passes(tmp_path):
    root = _env(tmp_path, "glm/glm-5.3", "glm/glm-5.3", "glm-5.3")
    rep, row = _row(root, tmp_path)
    assert row["kind"] == "consistent_triple", row
    assert rep["ok"] is True and rep["summary"]["bad"] == 0
    assert _run(root, tmp_path, "--strict") == 0


# ---------------------------------------------------------------------------
# 用例 2：单边漂移（台账旧）→ 报出来
# ---------------------------------------------------------------------------
def test_case_ledger_drift_reported(tmp_path):
    root = _env(tmp_path, "glm/glm-5.3", "deepseek/deepseek-flash", "glm-5.3")
    rep, row = _row(root, tmp_path)
    assert row["kind"] == "ledger_drift", row
    assert "台账是 outlier" in row["detail"]
    assert rep["ok"] is False
    assert _run(root, tmp_path, "--strict") == 1
    assert _run(root, tmp_path) == 0, "默认口径只报不拦"


# ---------------------------------------------------------------------------
# 用例 3（核心）：两侧同旧 —— org+台账都旧、载体新 → 必须报出来
# ---------------------------------------------------------------------------
def test_case_two_sided_stale_must_be_reported(tmp_path):
    root = _env(tmp_path, "glm/glm-5.3", "glm/glm-5.3", "deepseek-v4-pro")
    rep, row = _row(root, tmp_path)
    assert row["kind"] == "two_sided_stale", row
    assert "两侧同旧" in row["detail"]
    assert rep["ok"] is False and rep["summary"]["two_sided_stale"] == 1
    assert _run(root, tmp_path, "--strict") == 1


# ---------------------------------------------------------------------------
# 反向验证：关掉第三个源（旧口径 org↔台账）→ 两侧同旧变绿，说明盲区真实存在
# ---------------------------------------------------------------------------
def test_reverse_two_way_only_misses_two_sided_stale(tmp_path):
    root = _env(tmp_path, "glm/glm-5.3", "glm/glm-5.3", "deepseek-v4-pro")
    rep2, row2 = _row(root, tmp_path, two_way=True)
    assert row2["kind"] in ("consistent_pair", "consistent"), row2
    assert rep2["ok"] is True and rep2["summary"]["bad"] == 0
    # 旧口径连 --strict 都不会拦：这就是要补的盲区
    assert _run(root, tmp_path, "--two-way-only", "--strict") == 0
    # 同一份数据，三方口径必须拦
    assert _run(root, tmp_path, "--strict") == 1
    # 且单边漂移在旧口径下仍能报（说明旧口径不是全瞎，是只瞎这一类）
    root2 = _env(tmp_path / "second", "glm/glm-5.3", "deepseek/deepseek-flash", "glm-5.3")
    _, row3 = _row(root2, tmp_path / "second", two_way=True)
    assert row3["kind"] == "ledger_drift", row3


# ---------------------------------------------------------------------------
# 边界分类
# ---------------------------------------------------------------------------
def test_no_profile_is_by_design_not_error(tmp_path):
    root = _env(tmp_path, "ollama/qwen3.5:9b", "", None)  # 纯 Python 运行体：无 profile
    rep, row = _row(root, tmp_path)
    assert row["kind"] == "by_design", row
    assert rep["summary"]["bad"] == 0
    assert _run(root, tmp_path, "--strict") == 0


def test_provider_mismatch_is_warn_not_fail(tmp_path):
    """provider 差异（custom 中转 vs 登记 glm）只报 warn，不进 bad。"""
    root = _env(tmp_path, "glm/glm-5.3", "glm/glm-5.3", "glm-5.3", provider="custom")
    rep, row = _row(root, tmp_path)
    assert row["kind"] == "consistent_triple", row
    assert "provider 差异" in row["warn"], row
    assert rep["ok"] is True and _run(root, tmp_path, "--strict") == 0


def test_unbound_but_configured_is_reported_not_failed(tmp_path):
    """登记 none 但载体配了模型：要说出来，但不拦（多为 observer/规则执行体）。"""
    root = _env(tmp_path, "none", "", "deepseek-v4-flash")
    rep, row = _row(root, tmp_path)
    assert row["kind"] == "unbound_configured", row
    assert rep["summary"]["bad"] == 0
    assert rep["summary"]["unbound_configured"] == 1
    assert _run(root, tmp_path, "--strict") == 0


def test_three_way_split_reported(tmp_path):
    root = _env(tmp_path, "deepseek/deepseek-chat", "deepseek/deepseek-v4-pro", "glm-5.3-flash")
    rep, row = _row(root, tmp_path)
    assert row["kind"] == "three_way_split", row
    assert rep["summary"]["three_way_split"] == 1
    assert _run(root, tmp_path, "--strict") == 1


def test_missing_registry_returns_2(tmp_path):
    assert CB.main(["--root", str(tmp_path / "nope"), "--profiles-root", str(tmp_path)]) == 2


# ---------------------------------------------------------------------------
# declared / effective 双字段（2026-11-25 T33：AI1 的 llm_binding 是声明目标）
# ---------------------------------------------------------------------------
def _ai1_env(tmp_path, with_effective: bool):
    """AI1 场景：llm_binding=声明目标 openai/gpt-6.0，载体实际 deepseek-v4-pro。"""
    root = tmp_path / ("repo_eff" if with_effective else "repo_plain")
    profile = {
        "agent_id": "AI1",
        "llm_binding": "openai/gpt-6.0",
        "llm_tier": "strong",
        "binding_source": "declared_target：老田 2026-10-29 拍板 A",
    }
    if with_effective:
        profile.update({
            "llm_effective": "deepseek/deepseek-v4-pro",
            "llm_effective_source": "载体 ai1/config.yaml 实测 2026-11-25",
            "llm_effective_tier": "strong",
        })
    _write_json(root / "agent_platform" / "registry" / "org.json", {
        "departments": [{"dept": "academy", "agent_profiles": [profile]}],
    })
    # 台账里 AI1 记的是载体实际值
    _write_json(root / "agent_platform" / "registry" / "five_roles_onboard.json", {
        "roles": [{"agent_id": "AI1", "llm_binding": "deepseek/deepseek-v4-pro", "status": "active"}],
    })
    _write_config(tmp_path / "profiles" / "ai1" / "config.yaml", "deepseek-v4-pro", provider="deepseek")
    return root


def test_declared_effective_split_compares_effective(tmp_path):
    """有 llm_effective → 比 effective；declared 仍然可见且不参与判定（T33 核心）。"""
    root = _ai1_env(tmp_path, with_effective=True)
    org = CB._read_json(root / "agent_platform" / "registry" / "org.json")
    led = CB._read_json(root / "agent_platform" / "registry" / "five_roles_onboard.json")
    rep = CB.check(org, led, tmp_path / "profiles", ["AI1"], False)
    row = rep["rows"][0]
    assert row["declared"] == "openai/gpt-6.0", row
    assert row["effective"] == "deepseek/deepseek-v4-pro", row
    assert row["effective_tier"] == "strong" and "ai1/config.yaml" in row["effective_source"], row
    assert row["compared"] == "deepseek/deepseek-v4-pro", row
    assert row["kind"] == "consistent_triple", row
    assert rep["ok"] is True and rep["summary"]["bad"] == 0
    assert rep["summary"]["declared_effective_split"] == 1
    assert CB.main(["--root", str(root), "--profiles-root", str(tmp_path / "profiles"),
                    "--seats", "AI1", "--strict"]) == 0


def test_without_effective_declared_is_still_compared(tmp_path):
    """没有 llm_effective 的席位行为不变：仍拿 llm_binding 比 → 这里必然 org_drift。"""
    root = _ai1_env(tmp_path, with_effective=False)
    org = CB._read_json(root / "agent_platform" / "registry" / "org.json")
    led = CB._read_json(root / "agent_platform" / "registry" / "five_roles_onboard.json")
    rep = CB.check(org, led, tmp_path / "profiles", ["AI1"], False)
    row = rep["rows"][0]
    assert row["effective"] == "", row
    assert row["compared"] == "openai/gpt-6.0", row
    assert row["kind"] == "org_drift", row
    assert rep["ok"] is False and rep["summary"]["org_drift"] == 1
    assert CB.main(["--root", str(root), "--profiles-root", str(tmp_path / "profiles"),
                    "--seats", "AI1", "--strict"]) == 1
