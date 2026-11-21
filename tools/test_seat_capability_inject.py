# -*- coding: utf-8 -*-
"""三席位能力/技能卡结构测试。

K-QUANT-20261026-TFSEAT：田丰 15 能力 / 15 卡（原有断言保留）。
K-QUANT-20261026-SEATCARDS（历史工单）：赵云原 14 能力 / 14 卡；诸葛亮原 8 能力 / 8 卡
（当前口径见下方常量：赵云 16 / 16；诸葛亮 10 能力 + 历史卡 llm-gpt6 = 11 卡）
（3 张既有卡不重复注入 + 5 张新卡），并新增「三席位每项能力都有卡」一致性断言。

2026-11-21 对齐（赵云能力重组 + 诸葛亮载体演进）：
  · 赵云真值以**线上能力卡**（~/.hermes/profiles/zhaoyun/skills/CAPABILITIES.json）为准，16 条
    （+t-decision-engine 做T决策引擎 paper、+t-approval-terminal 做T审批终端 ready）；
  · 注入器内置赵云清单同步到 16 条 / 16 卡，避免一跑 --force 就把两条独有技能抹掉；
  · 卡存在性改为读**盘上 SKILL.md**（不再只看注入器模板 dict），否则永远看不到真实缺卡；
  · 诸葛亮：能力清单 10 条（llm-gpt6 已被 llm-carrier 取代），盘上保留历史卡 llm-gpt6，
    故「期望卡」= 10 + 1 历史 = 11；
  · VALID_STATUS 补齐 degraded_relay / degraded_rule / paper / manual。
"""
import importlib.util
import json
import os
import pathlib
import sys

import pytest

HERE = pathlib.Path(__file__).resolve().parent
MOD_PATH = HERE / "seat_capability_inject.py"


def _load():
    spec = importlib.util.spec_from_file_location("seat_capability_inject_t", MOD_PATH)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


M = _load()

SEATS = ("tianfeng", "zhaoyun", "zhuge")

TIANFENG_EXPECTED = {
    "devtask", "ticket-gate", "council-route", "health-card", "task-exit-audit",
    "experience-review", "z-series", "memory-card", "council-hall", "docs-index",
    "llm-glm", "mutual-review", "case-sign-chain", "governance-ai",
    "worktree-hygiene",
    "product-spec", "architecture-design", "code-reference",
    "task-orchestration", "decision-arbitration",
    "rd-planning", "workflow-dynamics", "dispatch-live",
    "implementation-supervision", "qa-acceptance", "release-rollback",
    "codebase-intelligence", "sandbox-verification", "eval-harness", "observability-trace",
    "spec-driven-delivery", "security-gate", "approval-inbox", "browser-verification",
    "memory-rag", "durable-workflow", "model-routing", "product-metrics",
    "agent-onboarding", "credential-catalog",
}

ZHAOYUN_EXPECTED = {
    "task-exit-audit", "health-card", "task-launch-probe", "backup-bundles",
    "worktree-hygiene", "docs-archive", "experience-write", "mutual-review",
    "lookahead-guard", "council-hall", "harness-runner", "llm-deepseek",
    "governance-ai", "case-sign-chain",
    # 2026-11-21：赵云独有做T业务线两条（线上能力卡已 16 条）
    "t-decision-engine", "t-approval-terminal",
}

ZHONGE_EXPECTED = {
    "adversarial-review", "evidence-audit", "pre-mortem",
    "zhuge-brief", "os-suggest", "council-advise", "brief-trend",
    # 2026-11-21：载体演进后新增三条 + 历史卡 llm-gpt6（已被 llm-carrier 取代但盘上保留）
    "llm-carrier", "carrier-switch", "challenge-channel", "llm-gpt6",
}
ZHONGE_LEGACY_CARDS = {"llm-gpt6"}                       # 历史卡：不再出现在能力清单，盘上保留
ZHONGE_INJECTED_CAPS = ZHONGE_EXPECTED - ZHONGE_LEGACY_CARDS  # 能力清单真值 = 10 条

# 诸葛亮 OpenClaw workspace 既有 3 卡：不在 SKILL_CARDS 内（注入器缺才建、不覆盖重写）。
ZHONGE_PREEXISTING_CARDS = {"adversarial-review", "evidence-audit", "pre-mortem"}
# 本工单实际新增的卡：赵云 11 张（既有 3 张已落盘）+ 诸葛 5 张 = dry-run 预期 16 张。
INJECTED_ZHAOYUN_CARDS = ZHAOYUN_EXPECTED - {"task-exit-audit", "task-launch-probe", "mutual-review"}
INJECTED_ZHONGE_CARDS = ZHONGE_INJECTED_CAPS - ZHONGE_PREEXISTING_CARDS

REQUIRED_KEYS = {"name", "what", "how", "boundary", "status"}
# 2026-11-21：补 degraded_relay / degraded_rule / paper / manual——能力卡早已在用这些状态
VALID_STATUS = {"ready", "pending_key", "pending_wiring",
                "degraded_relay", "degraded_rule", "paper", "manual"}
PENDING_STATUS = {"pending_key", "pending_wiring"}


def _card_names(seat):
    """该席位当前可用的全部技能卡名（含历史已落盘、不在 SKILL_CARDS 里的卡）。"""
    names = set(M.SKILL_CARDS[seat])
    if seat == "zhuge":
        names |= ZHONGE_PREEXISTING_CARDS
    return names


def _disk_card_names(seat):
    """盘上真实技能卡名（<home>/skills/<name>/SKILL.md 存在才算有卡）。"""
    home = pathlib.Path(M.HOMES[seat])
    d = home / "skills"
    if not d.is_dir():
        return set()
    return {p.name for p in d.iterdir() if (p / "SKILL.md").is_file()}


def _live_cap_path(seat):
    return pathlib.Path(M.HOMES[seat]) / "skills" / "CAPABILITIES.json"


def _live_cap_names(seat):
    """线上能力卡（真源）里的能力名；卡不存在时返回 None（由调用方决定 skip）。"""
    p = _live_cap_path(seat)
    if not p.is_file():
        return None
    data = json.loads(p.read_text(encoding="utf-8-sig"))
    return [c.get("name") for c in (data.get("capabilities") or []) if isinstance(c, dict)]


# ---------------- 田丰（ROLEV3：15 能力 + 5 全在性能力 = 20 能力 / 20 卡） ----------------

def test_tianfeng_capability_set_complete():
    caps = M.CAPABILITIES["tianfeng"]
    names = [c["name"] for c in caps]
    assert len(names) == len(set(names)), "能力名重复"
    assert set(names) == TIANFENG_EXPECTED
    assert len(caps) == 40


def test_tianfeng_capability_fields_valid():
    for c in M.CAPABILITIES["tianfeng"]:
        assert REQUIRED_KEYS <= set(c), c
        assert c["status"] in VALID_STATUS, c
        assert c["what"] and c["how"] and c["boundary"], c


def test_every_tianfeng_capability_has_skill_card():
    card_names = set(M.SKILL_CARDS["tianfeng"])
    cap_names = {c["name"] for c in M.CAPABILITIES["tianfeng"]}
    assert card_names == cap_names, "缺卡: %s / 多卡: %s" % (
        sorted(cap_names - card_names), sorted(card_names - cap_names))


# ---------------- 赵云（当前 16 能力 / 16 卡；历史工单为 14/14） ----------------

def test_zhaoyun_capability_set_complete():
    """赵云真值读**线上能力卡**（16 条）；注入器内置清单必须与线上一致，否则 --force 会回退。"""
    live = _live_cap_names("zhaoyun")
    if live is None:
        pytest.skip("线上能力卡不存在：%s" % _live_cap_path("zhaoyun"))
    assert len(live) == len(set(live)), "赵云能力名重复"
    assert set(live) == ZHAOYUN_EXPECTED, "线上卡与期望不一致: 缺 %s / 多 %s" % (
        sorted(ZHAOYUN_EXPECTED - set(live)), sorted(set(live) - ZHAOYUN_EXPECTED))
    assert len(live) == 16, "线上能力卡应为 16 条，实际 %d" % len(live)
    builtin = [c["name"] for c in M.CAPABILITIES["zhaoyun"]]
    assert set(builtin) == ZHAOYUN_EXPECTED, "注入器内置清单未同步: 缺 %s / 多 %s" % (
        sorted(ZHAOYUN_EXPECTED - set(builtin)), sorted(set(builtin) - ZHAOYUN_EXPECTED))


def test_zhaoyun_skill_card_set_complete():
    card_names = set(M.SKILL_CARDS["zhaoyun"])
    assert len(card_names) == 16
    assert card_names == ZHAOYUN_EXPECTED, "缺卡: %s / 多卡: %s" % (
        sorted(ZHAOYUN_EXPECTED - card_names), sorted(card_names - ZHAOYUN_EXPECTED))


# ---------------- 诸葛亮（当前 10 能力 + 历史卡 llm-gpt6 = 11 卡；历史工单为 8/8） ----------------

def test_zhuge_capability_set_complete():
    """诸葛亮能力清单 10 条：llm-gpt6 已被 llm-carrier 取代，只在盘上留历史卡、不回能力清单。"""
    caps = M.CAPABILITIES["zhuge"]
    names = [c["name"] for c in caps]
    assert len(names) == len(set(names)), "诸葛亮能力名重复"
    assert set(names) == ZHONGE_INJECTED_CAPS, "缺: %s / 多: %s" % (
        sorted(ZHONGE_INJECTED_CAPS - set(names)), sorted(set(names) - ZHONGE_INJECTED_CAPS))
    assert len(caps) == 10
    assert ZHONGE_LEGACY_CARDS & set(names) == set(), "历史卡 llm-gpt6 不得回到能力清单"


def test_zhuge_skill_card_set_complete():
    """以盘上真实卡为准：10 条能力卡 + 历史卡 llm-gpt6 = 11；模板不得重复注入既有 3 卡。"""
    disk = _disk_card_names("zhuge")
    assert disk == ZHONGE_EXPECTED, "盘上卡与期望不一致: 缺 %s / 多 %s" % (
        sorted(ZHONGE_EXPECTED - disk), sorted(disk - ZHONGE_EXPECTED))
    injected = set(M.SKILL_CARDS["zhuge"])
    assert injected & ZHONGE_PREEXISTING_CARDS == set(), "既有 3 卡不得重复注入（不覆盖重写）"
    assert injected <= ZHONGE_EXPECTED, "注入模板含期望之外的卡: %s" % sorted(injected - ZHONGE_EXPECTED)


# ---------------- 三席位一致性 / 卡格式 / pending 标注 ----------------

def test_skill_card_format():
    for seat in SEATS:
        for name, body in M.SKILL_CARDS[seat].items():
            assert body.startswith("---\nname: "), (seat, name)
            header = body.split("---")[1]
            assert "description:" in header, (seat, name)
            assert "name: %s" % name in header, (seat, name)
            assert "\n# " in body, (seat, name)


def test_every_seat_capability_has_skill_card():
    """三席位一致性：每项能力在**盘上**都有卡；盘上多出的卡只允许是已登记的历史卡。"""
    for seat in SEATS:
        cap_names = {c["name"] for c in M.CAPABILITIES[seat]}
        card_names = _disk_card_names(seat)
        assert cap_names - card_names == set(), "%s 缺卡: %s" % (
            seat, sorted(cap_names - card_names))
        extra = card_names - cap_names
        assert extra <= ZHONGE_LEGACY_CARDS, "%s 多卡: %s（只允许历史卡 %s）" % (
            seat, sorted(extra), sorted(ZHONGE_LEGACY_CARDS))


def test_every_seat_capability_fields_valid():
    for seat in SEATS:
        for c in M.CAPABILITIES[seat]:
            assert REQUIRED_KEYS <= set(c), (seat, c)
            assert c["status"] in VALID_STATUS, (seat, c)
            assert c["what"] and c["how"] and c["boundary"], (seat, c)


def test_pending_capabilities_marked_pending_in_card():
    """pending 项必须在卡里如实标注 pending_key/pending_wiring，不虚报 ready。"""
    pending = [(seat, c["name"], c["status"])
               for seat in SEATS for c in M.CAPABILITIES[seat]
               if c["status"] in PENDING_STATUS]
    assert pending, "缺少 pending 项样本（诸葛 brief-trend/llm-gpt6）"
    for seat, name, status in pending:
        card = M.SKILL_CARDS[seat].get(name, "")
        assert status in card, "卡未如实标注 %s: %s/%s" % (status, seat, name)


def test_inject_refuses_to_overwrite_existing_card(tmp_path, monkeypatch):
    """护栏（2026-11-21）：已存在的 CAPABILITIES.json 默认拒绝覆盖；--merge 只补缺且保留未知字段。"""
    home = tmp_path / "zhaoyun"
    (home / "skills").mkdir(parents=True)
    cap = home / "skills" / "CAPABILITIES.json"
    cap.write_text(json.dumps({
        "schema": "seat_capabilities/v1", "seat": "zhaoyun",
        "generated_at": "2026-01-01T00:00:00+08:00",
        "total": 1, "ready": 1, "degraded_relay": 0, "degraded_rule": 0,
        "pending_wiring": 0, "pending_key": 0, "paper": 0,
        "capabilities": [{"name": "task-exit-audit", "what": "w", "how": "h",
                          "boundary": "b", "status": "ready", "domain": "keep-me"}],
        "domains": [{"id": "keep-me"}],
    }, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setitem(M.HOMES, "zhaoyun", str(home))

    before = cap.read_text(encoding="utf-8")
    M.inject(False, ["zhaoyun"])
    assert cap.read_text(encoding="utf-8") == before, "已存在的卡默认不得被覆盖"

    M.inject(False, ["zhaoyun"], merge=True)
    after = json.loads(cap.read_text(encoding="utf-8"))
    assert "domains" in after, "--merge 必须保留未知顶层字段"
    assert any(c.get("domain") == "keep-me" for c in after["capabilities"]), \
        "--merge 必须保留已有条目的字段"
    assert after["total"] == len(after["capabilities"]) >= 2, "--merge 应补入内置清单里缺失的能力"
    assert after["total"] == 16, "合并后应补齐到 16 条"


def test_inject_force_requires_accept_field_loss(tmp_path, monkeypatch):
    """--force 会丢字段时必须显式 --accept-field-loss，否则拒绝写盘（2026-11-21 护栏）。"""
    home = tmp_path / "zhaoyun"
    (home / "skills").mkdir(parents=True)
    cap = home / "skills" / "CAPABILITIES.json"
    cap.write_text(json.dumps({
        "schema": "seat_capabilities/v1", "seat": "zhaoyun",
        "generated_at": "2026-01-01T00:00:00+08:00",
        "total": 1, "ready": 1, "degraded_relay": 0, "degraded_rule": 0,
        "pending_wiring": 0, "pending_key": 0, "paper": 0,
        "capabilities": [{"name": "task-exit-audit", "what": "w", "how": "h",
                          "boundary": "b", "status": "ready", "domain": "keep-me"}],
        "domains": [{"id": "keep-me"}],
    }, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setitem(M.HOMES, "zhaoyun", str(home))

    before = cap.read_text(encoding="utf-8")
    M.inject(False, ["zhaoyun"], force=True)
    assert cap.read_text(encoding="utf-8") == before, "force 丢字段时未确认不得写盘"

    M.inject(False, ["zhaoyun"], force=True, accept_field_loss=True)
    after = json.loads(cap.read_text(encoding="utf-8"))
    assert "domains" not in after, "确认后按内置清单整体重写：分类字段被丢弃"
    assert after["total"] == 16


def test_inject_dry_run_reports_force_field_loss(tmp_path, monkeypatch, capsys):
    """dry-run 也要预告 --force 会丢哪些字段（与实跑行为一致，2026-11-21 修复）。"""
    home = tmp_path / "zhaoyun"
    (home / "skills").mkdir(parents=True)
    cap = home / "skills" / "CAPABILITIES.json"
    cap.write_text(json.dumps({
        "schema": "seat_capabilities/v1", "seat": "zhaoyun",
        "generated_at": "2026-01-01T00:00:00+08:00",
        "total": 1, "ready": 1, "degraded_relay": 0, "degraded_rule": 0,
        "pending_wiring": 0, "pending_key": 0, "paper": 0,
        "capabilities": [{"name": "task-exit-audit", "what": "w", "how": "h",
                          "boundary": "b", "status": "ready", "domain": "keep-me"}],
        "domains": [{"id": "keep-me"}],
    }, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setitem(M.HOMES, "zhaoyun", str(home))

    before = cap.read_text(encoding="utf-8")
    M.inject(True, ["zhaoyun"], force=True)
    out = capsys.readouterr().out
    assert "将丢弃" in out and "domains" in out, out
    assert cap.read_text(encoding="utf-8") == before, "dry-run 不得写盘"


def test_new_skill_card_count_matches_ticket():
    """历史工单 K-QUANT-20261026-SEATCARDS 的「11+5=16 张新卡」口径已随席位演进失效
    （赵云 16 条能力、诸葛亮 10 条能力 + 3 张既有卡）；改为断言当前真实口径：
    赵云模板 16 张且盘上 16 张；诸葛亮模板保持 5 张（不重复注入既有 3 卡）。
    """
    assert len(M.SKILL_CARDS["zhaoyun"]) == 16
    assert len(_disk_card_names("zhaoyun")) == 16
    assert len(M.SKILL_CARDS["zhuge"]) == 5, "诸葛亮模板应保持 5 张（既有 3 卡不重复注入）"
