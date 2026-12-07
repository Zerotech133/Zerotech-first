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
    # 2026-12-07 老田「能力同步到田丰席位」新增三条：
    #   answer-card（答案卡契约，P0 落码 12 用例全绿）、
    #   role-prompt-versioning（五角色 prompt 三处对账，已随 185566f00 落库）、
    #   perf-cardpoint-audit（卡点体检与性能归因，四处优化实测提速）。
    "answer-card", "role-prompt-versioning", "perf-cardpoint-audit",
}

ZHAOYUN_EXPECTED = {
    "task-exit-audit", "health-card", "task-launch-probe", "backup-bundles",
    "worktree-hygiene", "docs-archive", "experience-write", "mutual-review",
    "lookahead-guard", "council-hall", "harness-runner", "llm-deepseek",
    "governance-ai", "case-sign-chain",
    # 2026-11-21：赵云独有做T业务线两条（线上能力卡已 16 条）
    "t-decision-engine", "t-approval-terminal",
}

# 2026-11-25 T6：线上卡 17 条里多出的那条。判定为**合法业务新增**（不是误加），证据链：
#   ① 写入时刻：~/.hermes/profiles/zhaoyun/skills/ 有 CAPABILITIES.json.bak-20261124-122604-tsanchao
#      （12:26:04 改写前备份），卡片 mtime 2026-11-24 12:26:04；
#   ② 同分钟代码提交：terminal 仓 72f585e 2026-11-24 12:26 feat(strategies): 赵云策略框架
#      —— 策略注册表 strategies/base.py 首提，与该能力登记同分钟；
#      terminal 仓 5cfcbb9 2026-11-24 11:34 feat(sanchao): 长坂阵·独立手法（复现页 + 策略引擎）。
#   ③ 业务实体真实存在：C:\项目\terminal\gateway\watch\{sanchao.py, sanchao_page.py, strategies\sanchao.py}
#      （sanchao_page.py 51KB，11-24→11-25 仍在改），不是纸面能力。
# 已知缺口（另立任务，不在 T6 范围）：agent_platform/skills/t-sanchao/ 不存在（无 SKILL.md、
#   无 scripts/verify.py），registry.json（2026-11-22）也没有它 → 卡片 how/verify 指的脚本是死链；
#   status=paper 属如实标注（不是 ready）。补齐前不要把它当成已验证能力。
# 因此本集合是「只存在于线上卡、注入器模板与技能包尚未跟进」的部分：
#   线上卡真值 = ZHAOYUN_EXPECTED | ZHAOYUN_CARD_ONLY；注入器模板/技能包 = ZHAOYUN_EXPECTED。
# 风险记录：--force 按内置清单重写会把 t-sanchao 丢掉（_force_losses 会报字段丢失，
#   但条目本身也会消失）——这也是这里必须显式登记而不是改数字蒙绿的原因。
ZHAOYUN_CARD_ONLY = {"t-sanchao"}
ZHAOYUN_INJECTOR_CAPS = ZHAOYUN_EXPECTED                       # 注入器模板/技能包 = 16
# 线上卡真值不用单独存一份快照：断言里现算 ZHAOYUN_EXPECTED | ZHAOYUN_CARD_ONLY，
# 这样新增能力只需改一个声明处（不再出现「集合改了、快照没改」的自伤）。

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
# 注入器模板实际收录的诸葛 5 张（含历史卡 llm-gpt6；carrier-switch/challenge-channel/llm-carrier
# 的卡是盘上另行落盘的，模板从未收录 —— 2026-11-25 T6 用集合写清这件事，替代原来写死的 5）。
ZHONGE_TEMPLATE_CARDS = {"brief-trend", "council-advise", "llm-gpt6", "os-suggest", "zhuge-brief"}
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
    assert len(caps) == len(TIANFENG_EXPECTED), "条数应与 TIANFENG_EXPECTED 一致（别写死数字）"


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


# ---------------- 赵云（线上卡 17 能力 / 注入器模板与技能包 16；历史工单为 14/14） ----------------

def test_zhaoyun_capability_set_complete():
    """赵云真值分两层读，且条数一律由集合推导（不写死数字）。

    · 线上卡 = ZHAOYUN_CARD_EXPECTED（17：含 2026-11-24 登记的 t-sanchao）
    · 注入器内置清单 = ZHAOYUN_INJECTOR_CAPS（16：t-sanchao 未收录，--force 会丢，见 ZHAOYUN_CARD_ONLY 注释）

    2026-11-25 T6：原来写死 `len(live) == 16`，卡里合法新增一条就整条测试变红（红的原因是
    硬编码过期，不是能力卡出错）。改为从集合推导条数，同时保留「集合逐名相等 + 重名检查」这两条
    真正有防护力的断言 —— 新增能力仍然必须显式登记，不会变成「加什么都绿」。
    """
    live = _live_cap_names("zhaoyun")
    if live is None:
        pytest.skip("线上能力卡不存在：%s" % _live_cap_path("zhaoyun"))
    expected_card = ZHAOYUN_EXPECTED | ZHAOYUN_CARD_ONLY   # 现算，单一声明处
    assert len(live) == len(set(live)), "赵云能力名重复"
    assert set(live) == expected_card, "线上卡与期望不一致: 缺 %s / 多 %s" % (
        sorted(expected_card - set(live)), sorted(set(live) - expected_card))
    assert len(live) == len(expected_card), "线上能力卡应为 %d 条，实际 %d" % (
        len(expected_card), len(live))
    builtin = [c["name"] for c in M.CAPABILITIES["zhaoyun"]]
    assert set(builtin) == ZHAOYUN_INJECTOR_CAPS, "注入器内置清单未同步: 缺 %s / 多 %s" % (
        sorted(ZHAOYUN_INJECTOR_CAPS - set(builtin)), sorted(set(builtin) - ZHAOYUN_INJECTOR_CAPS))
    assert ZHAOYUN_CARD_ONLY.isdisjoint(builtin), (
        "注入器已收录 %s：请把它从 ZHAOYUN_CARD_ONLY 移进 ZHAOYUN_EXPECTED，并补上对应技能卡模板"
        % sorted(ZHAOYUN_CARD_ONLY & set(builtin)))
    # 缺口必须双向可查：线上多出来的正好是已登记的那一条，不是随便多出什么都被放过
    assert set(live) - set(builtin) == ZHAOYUN_CARD_ONLY, "线上比内置清单多出的不是已登记的缺口: %s" % (
        sorted(set(live) - set(builtin) - ZHAOYUN_CARD_ONLY))


def test_zhaoyun_skill_card_set_complete():
    card_names = set(M.SKILL_CARDS["zhaoyun"])
    assert len(card_names) == len(ZHAOYUN_INJECTOR_CAPS)
    assert card_names == ZHAOYUN_INJECTOR_CAPS, "缺卡: %s / 多卡: %s" % (
        sorted(ZHAOYUN_INJECTOR_CAPS - card_names), sorted(card_names - ZHAOYUN_INJECTOR_CAPS))
    # t-sanchao 的技能卡缺口是已登记的（不是漏看）：一旦有人补了模板，这条会提醒同步登记表
    assert ZHAOYUN_CARD_ONLY.isdisjoint(card_names), (
        "%s 已有技能卡模板：请从 ZHAOYUN_CARD_ONLY 移入 ZHAOYUN_EXPECTED"
        % sorted(ZHAOYUN_CARD_ONLY & card_names))


# ---------------- 诸葛亮（当前 10 能力 + 历史卡 llm-gpt6 = 11 卡；历史工单为 8/8） ----------------

def test_zhuge_capability_set_complete():
    """诸葛亮能力清单 10 条：llm-gpt6 已被 llm-carrier 取代，只在盘上留历史卡、不回能力清单。"""
    caps = M.CAPABILITIES["zhuge"]
    names = [c["name"] for c in caps]
    assert len(names) == len(set(names)), "诸葛亮能力名重复"
    assert set(names) == ZHONGE_INJECTED_CAPS, "缺: %s / 多: %s" % (
        sorted(ZHONGE_INJECTED_CAPS - set(names)), sorted(set(names) - ZHONGE_INJECTED_CAPS))
    assert len(caps) == len(ZHONGE_INJECTED_CAPS), "条数应与 ZHONGE_INJECTED_CAPS 一致（别写死数字）"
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
    assert after["total"] == len(ZHAOYUN_INJECTOR_CAPS), "合并后应补齐到内置清单条数（%d）" % len(
        ZHAOYUN_INJECTOR_CAPS)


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
    assert after["total"] == len(ZHAOYUN_INJECTOR_CAPS)
    # T6 记录的实际风险：--force 只写内置清单 → 线上独有的 t-sanchao 会丢
    assert not (ZHAOYUN_CARD_ONLY & {c["name"] for c in after["capabilities"]}), \
        "--force 按内置清单重写必然丢 %s（这正是它不能随便跑的原因）" % sorted(ZHAOYUN_CARD_ONLY)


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
    （赵云线上 17 条但模板/技能包仍是 16、诸葛亮 10 条能力 + 3 张既有卡）；改为断言当前真实口径：
    赵云模板与盘上卡都等于 ZHAOYUN_INJECTOR_CAPS；诸葛亮模板等于 INJECTED_ZHONGE_CARDS。
    条数全部由集合推导 —— 2026-11-25 T6 把这里的写死数字一并去掉。
    """
    assert len(M.SKILL_CARDS["zhaoyun"]) == len(ZHAOYUN_INJECTOR_CAPS)
    assert len(_disk_card_names("zhaoyun")) == len(ZHAOYUN_INJECTOR_CAPS)
    assert set(M.SKILL_CARDS["zhuge"]) == ZHONGE_TEMPLATE_CARDS, \
        "诸葛亮模板应与 ZHONGE_TEMPLATE_CARDS 一致（%s）" % sorted(ZHONGE_TEMPLATE_CARDS)


# ---------------- 运行态探测刷新（2026-11-25 T2：擦掉过期的 blocked_pending_restart） ----------------

class _FakeResp:
    """假 urllib 响应：只实现探测用到的 status / read / 上下文协议。"""

    def __init__(self, payload=None, status=200, raw=None):
        self.status = status
        self._raw = raw if raw is not None else json.dumps(payload, ensure_ascii=False).encode("utf-8")

    def read(self):
        return self._raw

    def getcode(self):
        return self.status

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _probe_ok():
    return {"probe": "zhuge_brief_link", "ok": True, "endpoint": "http://x/api/zhuge/brief",
            "http": 200, "n_suggestions": 28, "n_with_link": 28,
            "checked_at": "2026-11-25T02:00:00+08:00",
            "detail": "http://x/api/zhuge/brief HTTP 200；suggestions=28，带 link=28"}


def _probe_fail():
    return {"probe": "zhuge_brief_link", "ok": False, "endpoint": "http://x/api/zhuge/brief",
            "http": 200, "n_suggestions": 28, "n_with_link": 0,
            "checked_at": "2026-11-25T02:00:00+08:00",
            "detail": "http://x/api/zhuge/brief HTTP 200；suggestions=28，带 link=0"}


def test_probe_zhuge_brief_link_ok_requires_link_on_every_suggestion(monkeypatch):
    payload = {"suggestions": [{"link": "/notify-command?sid=a"}, {"link": "/dev?sid=b"}]}
    monkeypatch.setattr(M.urllib.request, "urlopen", lambda *a, **k: _FakeResp(payload))
    res = M.probe_zhuge_brief_link()
    assert res["ok"] is True, res
    assert res["http"] == 200 and res["n_suggestions"] == 2 and res["n_with_link"] == 2, res
    assert "带 link=2" in res["detail"], res


def test_probe_zhuge_brief_link_fails_when_any_suggestion_lacks_link(monkeypatch):
    payload = {"suggestions": [{"link": "/dev?sid=a"}, {"link": ""}]}
    monkeypatch.setattr(M.urllib.request, "urlopen", lambda *a, **k: _FakeResp(payload))
    res = M.probe_zhuge_brief_link()
    assert res["ok"] is False, res
    assert res["n_suggestions"] == 2 and res["n_with_link"] == 1, res


def test_probe_zhuge_brief_link_unreachable_is_honest(monkeypatch):
    def _boom(*a, **k):
        raise OSError("connection refused")

    monkeypatch.setattr(M.urllib.request, "urlopen", _boom)
    res = M.probe_zhuge_brief_link(urls=("http://127.0.0.1:1/none",), timeout=0.2)
    assert res["ok"] is False, res
    assert "不可达" in res["detail"], res


def _write_seat_card(tmp_path, monkeypatch, caps):
    home = tmp_path / "zhuge"
    (home / "skills").mkdir(parents=True)
    cap = home / "skills" / "CAPABILITIES.json"
    cap.write_text(json.dumps({
        "schema": "seat_capabilities/v1", "seat": "zhuge",
        "generated_at": "2026-10-27T05:43:28+08:00",
        "total": len(caps), "ready": 0, "degraded_relay": 0, "degraded_rule": 0,
        "pending_wiring": 0, "pending_key": 1, "paper": 0,
        "capabilities": caps,
        "reorg": {"keep": "unknown-top-level-key"},
    }, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setitem(M.HOMES, "zhuge", str(home))
    return cap


def _blocked_caps():
    return [
        {"name": "zhuge-brief", "what": "w", "how": "h", "boundary": "b", "status": "ready"},
        {"name": "brief-trend", "what": "w", "how": "h", "boundary": "b",
         "status": "blocked_pending_restart", "verified_scope": "code_fixed_runtime_pending",
         "evidence": "deliverables/x.md", "drill_map": {"通知": "/notify-command"}},
        {"name": "council-advise", "what": "w", "how": "h", "boundary": "b",
         "status": "degraded_rule"},
    ]


def test_refresh_runtime_flips_blocked_to_ready_and_keeps_others(tmp_path, monkeypatch):
    """探测通过 → brief-trend 改 ready 并落证据；其它条目一字不动；generated_at 刷成今天。"""
    cap = _write_seat_card(tmp_path, monkeypatch, _blocked_caps())
    before = json.loads(cap.read_text(encoding="utf-8"))

    rc = M.refresh_runtime(["zhuge"], probes={"zhuge": {"brief-trend": _probe_ok}})
    assert rc == 0
    after = json.loads(cap.read_text(encoding="utf-8"))

    bt = [c for c in after["capabilities"] if c["name"] == "brief-trend"][0]
    assert bt["status"] == "ready", bt
    assert bt["verified_scope"] == M.RUNTIME_PROBE_SCOPE, bt
    assert bt["verified_at"] == "2026-11-25T02:00:00+08:00", bt
    assert bt["runtime_probe"]["n_with_link"] == bt["runtime_probe"]["n_suggestions"], bt
    assert "运行态探测通过" in bt["note"], bt
    assert bt["drill_map"] == {"通知": "/notify-command"}, "条目级未知字段必须保留"
    assert bt["evidence"] == "deliverables/x.md", "条目级未知字段必须保留"

    bmap = {c["name"]: c for c in before["capabilities"]}
    amap = {c["name"]: c for c in after["capabilities"]}
    assert list(bmap) == list(amap), "能力顺序与条目集合不得变"
    for name in ("zhuge-brief", "council-advise"):
        assert bmap[name] == amap[name], "非探测项不得被顺手改动：%s" % name

    assert after["generated_at"] != before["generated_at"]
    assert not after["generated_at"].startswith("2026-10-27"), after["generated_at"]
    assert after["ready"] == 2 and after["pending_key"] == 0, after
    assert after["reorg"] == {"keep": "unknown-top-level-key"}, "未知顶层字段必须保留"
    assert list(cap.parent.glob("CAPABILITIES.json.bak-*")), "写盘前必须备份"


def test_refresh_runtime_probe_fail_keeps_blocked_and_records_reason(tmp_path, monkeypatch):
    """探测失败 → 仍 blocked，但 note 写清失败原因与时刻（不虚报 ready）。"""
    cap = _write_seat_card(tmp_path, monkeypatch, _blocked_caps())
    M.refresh_runtime(["zhuge"], probes={"zhuge": {"brief-trend": _probe_fail}})
    after = json.loads(cap.read_text(encoding="utf-8"))
    bt = [c for c in after["capabilities"] if c["name"] == "brief-trend"][0]
    assert bt["status"] == "blocked_pending_restart", bt
    assert bt["runtime_probe"]["ok"] is False, bt
    assert "探测失败" in bt["note"] and "带 link=0" in bt["note"], bt
    assert not after["generated_at"].startswith("2026-10-27"), after["generated_at"]


def test_refresh_runtime_downgrades_probe_ready_when_probe_now_fails(tmp_path, monkeypatch):
    """ready 的唯一证据是探测 → 探测转失败必须改判 blocked（状态跟着运行态走）。"""
    caps = [{"name": "brief-trend", "what": "w", "how": "h", "boundary": "b",
             "status": "ready", "verified_scope": M.RUNTIME_PROBE_SCOPE,
             "runtime_probe": {"ok": True}}]
    cap = _write_seat_card(tmp_path, monkeypatch, caps)
    M.refresh_runtime(["zhuge"], probes={"zhuge": {"brief-trend": _probe_fail}})
    after = json.loads(cap.read_text(encoding="utf-8"))
    bt = after["capabilities"][0]
    assert bt["status"] == "blocked_pending_restart", bt
    assert bt["verified_scope"] == "runtime_probe_failed", bt
    assert after["ready"] == 0, after


def test_refresh_runtime_dry_run_does_not_write(tmp_path, monkeypatch):
    cap = _write_seat_card(tmp_path, monkeypatch, _blocked_caps())
    before = cap.read_text(encoding="utf-8")
    M.refresh_runtime(["zhuge"], dry_run=True, probes={"zhuge": {"brief-trend": _probe_ok}})
    assert cap.read_text(encoding="utf-8") == before, "dry-run 不得写盘"
    assert not list(cap.parent.glob("CAPABILITIES.json.bak-*")), "dry-run 不得产生备份"


def test_dry_run_reports_disk_state_not_template(tmp_path, monkeypatch, capsys):
    """2026-11-25 审计修：dry-run 被拒时必须报**磁盘现状**，不能报内置模板的分布。

    修前：一律打 payload（模板 `CAPABILITIES[seat]`）的分布。但卡已存在时
          `blocked=True` 会拒绝覆盖，那句「将写入 ready 7 / wiring 1」
          既不发生、又与磁盘 ready 8 / wiring 0 不符 —— 预览失去意义。
    修后：blocked 时读磁盘卡，打「磁盘现有 N 项：…」。

    这条用例构造一个与模板分布**故意不同**的磁盘卡（10 项全 ready），
    如果实现回退到打模板分布（ready 7 / wiring 1），断言会红。
    """
    home = tmp_path / "zhuge"
    (home / "skills").mkdir(parents=True)
    cap = home / "skills" / "CAPABILITIES.json"

    # 磁盘卡：10 项**全部 ready**（模板里是 ready 7 / degraded_relay 1 /
    # degraded_rule 1 / pending_wiring 1，分布明显不同）
    disk_items = [{"name": "cap-%d" % i, "what": "w", "how": "h", "boundary": "b",
                   "status": "ready"} for i in range(10)]
    cap.write_text(json.dumps({
        "schema": "seat_capabilities/v1", "seat": "zhuge",
        "generated_at": "2026-11-25T00:00:00+08:00",
        "total": 10, "ready": 10, "degraded_relay": 0, "degraded_rule": 0,
        "pending_wiring": 0, "pending_key": 0, "paper": 0,
        "capabilities": disk_items,
    }, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setitem(M.HOMES, "zhuge", str(home))

    before = cap.read_text(encoding="utf-8")
    rc = M.inject(True, ["zhuge"])          # dry_run=True
    out = capsys.readouterr().out

    assert rc == 0
    assert cap.read_text(encoding="utf-8") == before, "dry-run 不得改被审的卡"
    # 核心断言：报的是磁盘现状
    assert "磁盘现有 10 项" in out, (
        "dry-run 被拒时必须报磁盘现有条数，实际输出：%r" % out)
    assert "ready 10" in out, (
        "dry-run 被拒时必须报磁盘的 ready 数（10），实际输出：%r" % out)
    # 反向断言：不能出现模板分布
    assert "将写入" not in out, (
        "被拒时不应说『将写入』（它不会写），实际输出：%r" % out)
