#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""三方对账：org.json / five_roles 台账 / 载体 config.yaml 的 llm_binding（只读）。

## 为什么要有这个工具

`tools/validate_five_roles.py` 只比 **台账 ↔ org.json**。于是有两类问题分不出来：

  · 单边漂移（GUANYU 型）：台账 A、org B、实际 C —— 两份登记不等，两方校验能抓到；
  · 两侧同旧（HUANGZHONG 型）：台账 A、org A、**实际 B** —— 两份互相印证，永远绿，
    但它们都跟载体实际在跑的模型不符。

「两个数据源一致」经常被当成「数据是对的」。本工具把第三个源（载体 config.yaml 的
`model.default`，也就是真正发请求用的那个值）拉进来，把这个假设拆掉。

## 三个源

1. `agent_platform/registry/org.json` → `departments[].agent_profiles[].llm_binding`
   （同一 agent_id 可能在 liaison_agents 等简版记录里再出现一次，按「非空补空」合并，
     与 validate_five_roles._profiles 同口径）
2. `agent_platform/registry/five_roles_onboard.json` → `roles[].llm_binding`（只有五角色）
3. `~/.hermes/profiles/<seat>/config.yaml` → `model.default`（+ `model.provider`）

## 比对口径（关键，别改成按 provider 猜厂商）

登记值形如 `provider/model`：`glm/glm-5.3`、`deepseek/deepseek-v4-pro`、`openai/gpt-6.0`；
载体 config 是 `provider: custom`（天枢中转）+ `default: glm-5.3`。

  · **模型名比法**：取登记值**最后一个 `/` 之后**的部分当模型名，与 `config.model.default` 比。
    `custom` 是中转商不是厂商，按 provider 推断厂商必错。
  · **provider 差异**单独报，一律 warn 不 fail（中转口径下 provider 本就不同）。

## 分类（一个席位一行）

    consistent       三方模型名一致
    ledger_drift     台账是 outliers（org == config）
    org_drift        org 是 outliers（台账 == config）
    two_sided_stale  org == 台账，但两者都跟 config 不符 ← 本工具存在的理由
    three_way_split  三个值互不相等
    by_design        无 profile 目录 / 无 config.yaml / 绑定为 none（纯 Python 运行体、observer）
    warn             config 存在但缺 model.default，或 provider 差异

`--two-way-only` 会把第三个源关掉、只比 org↔台账（等价旧口径），
专用于反向验证「两侧同旧」在本工具下被报出、在旧口径下被放过。

## 退出码

    0  默认口径：只报不拦（有异常也 0）
    1  --strict 且存在 ledger_drift / org_drift / two_sided_stale / three_way_split
    2  注册表不可读

## 用法（仓库根）

    python -X utf8 tools/check_llm_binding_three_way.py                # 全席位盘点（人读）
    python -X utf8 tools/check_llm_binding_three_way.py --json         # 机器可读
    python -X utf8 tools/check_llm_binding_three_way.py --strict       # 有异常则 rc=1
    python -X utf8 tools/check_llm_binding_three_way.py --seats GUANYU,HUANGZHONG --all
    python -X utf8 tools/check_llm_binding_three_way.py --two-way-only --seats HUANGZHONG

只读：不写任何 registry / config，不打印 api_key（config 里除 model 段外一律不读）。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
REGISTRY = Path("agent_platform") / "registry"
ORG_FILE = "org.json"
LEDGER_FILE = "five_roles_onboard.json"
PROFILES_ROOT = Path(os.path.expanduser("~")) / ".hermes" / "profiles"

UNBOUND_VALUES = frozenset({"none", "null", "-", "n/a", "无", ""})
# 这些分类算「真异常」，strict 会因此 rc=1
BAD_KINDS = ("ledger_drift", "org_drift", "two_sided_stale", "three_way_split")
LABELS = {
    "consistent": "OK",
    "consistent_triple": "OK",
    "consistent_pair": "OK",
    "ledger_drift": "❌ ledger漂移",
    "org_drift": "❌ org漂移",
    "two_sided_stale": "❌ 两侧同旧",
    "three_way_split": "❌ 三方互异",
    "unbound_configured": "⚠ 登记none但载体有模型",
    "config_no_default": "⚠ config缺default",
    "by_design": "by_design",
}


# ---------------------------------------------------------------------------
# 基础工具
# ---------------------------------------------------------------------------
def _read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def _binding_str(value) -> str:
    """llm_binding 归一为字符串（兼容 {"model": ...} 写法；None/缺失 → 空串）。"""
    if isinstance(value, dict):
        for key in ("model", "binding", "name"):
            if value.get(key):
                return str(value[key]).strip()
        return ""
    return str(value or "").strip()


def is_unbound(binding: str) -> bool:
    return _binding_str(binding).lower() in UNBOUND_VALUES


def model_of(binding: str) -> str:
    """登记值 → 模型名：取**最后一个** `/` 之后的片段。

    `glm/glm-5.3` → `glm-5.3`；`openai/gpt-6.0` → `gpt-6.0`；
    没有 `/` 的原样返回（老写法直接写模型名）。
    """
    b = _binding_str(binding)
    if not b or is_unbound(b):
        return ""
    return b.rsplit("/", 1)[-1].strip()


def provider_of(binding: str) -> str:
    """登记值 → provider 前缀（第一个 `/` 之前）；没有 `/` 返回空串。"""
    b = _binding_str(binding)
    if not b or "/" not in b:
        return ""
    return b.split("/", 1)[0].strip()


def _profiles_by_agent(org: dict) -> dict:
    """agent_id → 合并后的档案（非空补空，与 validate_five_roles._profiles 同口径）。"""
    out: dict = {}

    def walk(node):
        if isinstance(node, dict):
            aid = node.get("agent_id")
            if aid:
                if aid not in out:
                    out[aid] = dict(node)
                else:
                    cur = out[aid]
                    for k, v in node.items():
                        if cur.get(k) is None and v is not None:
                            cur[k] = v
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)

    walk(org)
    return out


def read_carrier_config(profile_dir: Path) -> dict:
    """读载体 config.yaml 的 model 段（只取 provider/default，绝不读 api_key）。

    返回 {"exists": bool, "provider": str, "default": str, "error": str}。
    """
    cfg = profile_dir / "config.yaml"
    res = {"exists": cfg.is_file(), "provider": "", "default": "", "error": ""}
    if not res["exists"]:
        return res
    try:
        text = cfg.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        res["error"] = "%s: %s" % (type(exc).__name__, str(exc)[:120])
        return res
    model = None
    try:  # 优先 PyYAML（本机 6.0.3）
        import yaml  # noqa: WPS433

        data = yaml.safe_load(text) or {}
        if isinstance(data, dict):
            model = data.get("model")
    except Exception:  # noqa: BLE001 — 回落到缩进解析
        model = None
    if not isinstance(model, dict):
        # 缩进解析：model: 下两空格层的 provider:/default:（够用且零依赖）
        model = {}
        in_model = False
        for line in text.splitlines():
            if not line.strip() or line.lstrip().startswith("#"):
                continue
            if not line.startswith((" ", "\t")):
                in_model = line.strip().startswith("model:")
                continue
            if not in_model:
                continue
            key, _, val = line.strip().partition(":")
            if key in ("provider", "default"):
                model[key] = val.strip().strip('"').strip("'")
    res["provider"] = str(model.get("provider") or "").strip()
    res["default"] = str(model.get("default") or "").strip()
    return res


# ---------------------------------------------------------------------------
# 判定
# ---------------------------------------------------------------------------
def classify(org_v: str, ledger_v: str, cfg: dict | None,
             effective_v: str = "") -> tuple:
    """三方判定，返回 (kind, detail)。

    cfg=None 表示「不引入第三个源」（--two-way-only 的反向验证口径）。

    2026-11-25 T33 新增 declared / effective 区分：
      `llm_binding` 的语义**不总是**「实际在跑什么」。AI1（诸葛亮）的 `llm_binding` 记的是
      **declared target**（声明目标 GPT-6），实际由 `llm_effective` 记（中转模型）。
      因此：有 `llm_effective` 的席位，用 **effective 与载体比**，`llm_binding` 只作 declared 展示；
      没有该字段的席位，按 `llm_binding` 比（其余 80 席行为不变）。

    标签语义：
      consistent(_triple/_pair)  可比源全部一致（2 源或 3 源）
      ledger_drift               台账与其它源不符
      org_drift                  org 与载体不符（台账缺或与载体一致）
      two_sided_stale            org == 台账 ≠ 载体 ← 只有三方对账才抓得到
      three_way_split            三个源互不相等（必须三个源都在场）
      unbound_configured         登记 none/空，但载体配了模型
      config_no_default          config 在但缺 model.default
      by_design                  无 profile/config，或三方都未声明模型
    """
    eff_used = str(effective_v or "").strip()
    org_m = model_of(eff_used) if eff_used else model_of(org_v)
    led_m = model_of(ledger_v)
    cfg_m = (cfg or {}).get("default", "") if cfg is not None else ""

    if cfg is None:
        # 旧口径：只比 org ↔ 台账（同样尊重 declared/effective）
        if not org_m and not led_m:
            return "by_design", "org 与台账均未声明模型"
        if org_m and led_m and org_m != led_m:
            return "ledger_drift", "仅比 org↔台账：两者不等（%r vs %r）" % (
                eff_used or org_v, ledger_v)
        return "consistent_pair", "仅比 org↔台账：相等（%r）" % (org_m or led_m)

    if not cfg.get("exists"):
        if not org_m and not led_m:
            return "by_design", "无 LLM 绑定且无 profile（规则执行体）"
        return "by_design", "无 profile 目录或 config.yaml（纯 Python 运行体/observer）"
    if not cfg_m:
        return "config_no_default", "config.yaml 存在但缺 model.default（%s）" % (
            cfg.get("error") or "无法解析")

    values = {}
    if org_m:
        values["org"] = org_m
    if led_m:
        values["ledger"] = led_m
    values["config"] = cfg_m

    if not org_m and not led_m:
        # 登记 none，但载体确实配了模型：不算错，但要说出来
        return "unbound_configured", "登记值为 none/空，载体 config=%(c)s" % {"c": cfg_m}

    distinct = set(values.values())
    if len(distinct) == 1:
        return ("consistent_triple" if len(values) == 3 else "consistent_pair",
                "可比源一致（%d 源）：%s" % (len(values), cfg_m))
    if len(values) == 3 and len(distinct) == 3:
        return "three_way_split", "三方互异：org=%r ledger=%r config=%r" % (
            org_m or "-", led_m or "-", cfg_m)
    # 两源不等，或三源里恰有两源相等 → 找出 outlier
    if len(values) == 2:
        if "ledger" in values and "config" in values:
            return "ledger_drift", "台账与载体不符：ledger=%r config=%r" % (led_m, cfg_m)
        return "org_drift", "org 与载体不符：org=%r config=%r" % (org_m, cfg_m)
    outlier = [k for k in ("org", "ledger", "config")
               if sum(1 for v in values.values() if v == values[k]) == 1]
    who = outlier[0] if outlier else ""
    detail = "org=%r ledger=%r config=%r" % (org_m or "-", led_m or "-", cfg_m)
    if who == "ledger":
        return "ledger_drift", "台账是 outlier（org 与载体一致）：" + detail
    if who == "org":
        return "org_drift", "org 是 outlier（台账与载体一致）：" + detail
    if who == "config":
        return "two_sided_stale", "org 与台账一致但都跟载体不符（两侧同旧）：" + detail
    return "three_way_split", detail


def collect(org: dict, ledger: dict, profiles_root: Path, only_seats=None,
            two_way_only: bool = False) -> list:
    """逐席位汇总三方值并判定，返回 rows。"""
    led_roles = {}
    for role in ledger.get("roles") or []:
        if isinstance(role, dict) and role.get("agent_id"):
            led_roles[str(role["agent_id"])] = _binding_str(role.get("llm_binding"))
    org_profiles = _profiles_by_agent(org)

    seat_ids = list(org_profiles)
    for aid in led_roles:
        if aid not in org_profiles:
            seat_ids.append(aid)
    only = {s.strip().upper() for s in (only_seats or []) if s.strip()}
    if only:
        seat_ids = [s for s in seat_ids if str(s).upper() in only]

    rows = []
    for aid in sorted(seat_ids):
        profile = org_profiles.get(aid) or {}
        org_v = _binding_str(profile.get("llm_binding"))
        eff_v = _binding_str(profile.get("llm_effective"))
        led_v = led_roles.get(aid, "")
        # 载体：profiles/<aid 小写>/config.yaml（本机实测只有精确同名目录可信）
        prof_dir = profiles_root / str(aid).lower()
        cfg = None if two_way_only else read_carrier_config(prof_dir)
        kind, detail = classify(org_v, led_v, cfg, effective_v=eff_v)
        warn = ""
        if cfg is not None and cfg["exists"] and cfg["default"]:
            org_prov = provider_of(eff_v or org_v or led_v)
            cfg_prov = cfg["provider"]
            if org_prov and cfg_prov and org_prov != cfg_prov:
                warn = "provider 差异：登记=%s / 载体=%s（中转口径，不计错）" % (
                    org_prov, cfg_prov)
        rows.append({
            "agent_id": aid,
            "dept": str(profile.get("dept") or ""),
            "org": org_v,
            "declared": org_v,
            "effective": eff_v,
            "effective_source": _binding_str(profile.get("llm_effective_source")),
            "effective_tier": _binding_str(profile.get("llm_effective_tier")),
            "compared": eff_v or org_v,
            "ledger": led_v,
            "config_default": (cfg or {}).get("default", ""),
            "config_provider": (cfg or {}).get("provider", ""),
            "profile_dir": str(prof_dir) if prof_dir.is_dir() else "",
            "kind": kind,
            "detail": detail,
            "warn": warn,
        })
    return rows


def summarize(rows: list) -> dict:
    counts: dict = {}
    for row in rows:
        counts[row["kind"]] = counts.get(row["kind"], 0) + 1
    summary = {
        "seats": len(rows),
        "consistent": counts.get("consistent_triple", 0) + counts.get("consistent_pair", 0),
        "consistent_triple": counts.get("consistent_triple", 0),
        "consistent_pair": counts.get("consistent_pair", 0),
        "ledger_drift": counts.get("ledger_drift", 0),
        "org_drift": counts.get("org_drift", 0),
        "two_sided_stale": counts.get("two_sided_stale", 0),
        "three_way_split": counts.get("three_way_split", 0),
        "by_design": counts.get("by_design", 0),
        "unbound_configured": counts.get("unbound_configured", 0),
        "config_no_default": counts.get("config_no_default", 0),
        "provider_warns": sum(1 for row in rows if row.get("warn")),
        # 使用 declared/effective 双字段的席位（llm_binding=声明目标，llm_effective=载体实际）
        "declared_effective_split": sum(1 for row in rows if row.get("effective")),
    }
    summary["bad"] = sum(summary[k] for k in BAD_KINDS)
    summary["warn"] = summary["unbound_configured"] + summary["config_no_default"]
    return summary


def check(org: dict, ledger: dict, profiles_root: Path, only_seats=None,
          two_way_only: bool = False) -> dict:
    rows = collect(org, ledger, profiles_root, only_seats, two_way_only)
    summary = summarize(rows)
    return {
        "schema": "hq/llm_binding_three_way/v1",
        "ok": summary["bad"] == 0,
        "two_way_only": bool(two_way_only),
        "summary": summary,
        "rows": rows,
    }


# ---------------------------------------------------------------------------
# 输出
# ---------------------------------------------------------------------------
def _print_table(rep: dict) -> None:
    order = {k: i for i, k in enumerate(
        ("ledger_drift", "org_drift", "two_sided_stale", "three_way_split",
         "unbound_configured", "config_no_default", "by_design",
         "consistent_triple", "consistent_pair"))}
    rows = sorted(rep["rows"], key=lambda r: (order.get(r["kind"], 9), r["agent_id"]))
    print("三方对账 llm_binding（org ↔ 台账 ↔ 载体 config）| 口径=%s" % (
        "仅 org↔台账（反向验证）" if rep["two_way_only"] else "三方"))
    print("  注：有 llm_effective 的席位，比较用 effective（载体实际），llm_binding 只作 declared（声明目标）展示")
    print("  %-14s %-24s %-24s %-22s %-8s %s" % (
        "SEAT", "declared(llm_binding)", "effective(llm_effective)", "config", "ledger", "判定"))
    for row in rows:
        print("  %-14s %-24s %-24s %-22s %-8s %s" % (
            row["agent_id"],
            row["declared"] or "-",
            row["effective"] or "-",
            (row["config_default"] or "-") + (
                "(%s)" % row["config_provider"] if row["config_provider"] else ""),
            row["ledger"] or "-",
            LABELS.get(row["kind"], row["kind"]),
        ))
        if row["kind"] in BAD_KINDS:
            print("  %-14s   ↳ %s" % ("", row["detail"]))
    warns = [r for r in rows if r.get("warn")]
    if warns:
        print()
        print("provider 差异 %d 席（中转口径，只报不计错，不逐条展开）：%s" % (
            len(warns), ", ".join(r["agent_id"] for r in warns[:12])
            + (" …" if len(warns) > 12 else "")))
    summary = rep["summary"]
    print()
    print("汇总: 席位=%d | 三方一致=%d（三源 %d / 两源 %d） | 单边漂移 ledger=%d org=%d | "
          "两侧同旧=%d | 三方互异=%d | by_design=%d | 登记none但载体有模型=%d | config缺default=%d" % (
              summary["seats"], summary["consistent"], summary["consistent_triple"],
              summary["consistent_pair"], summary["ledger_drift"], summary["org_drift"],
              summary["two_sided_stale"], summary["three_way_split"], summary["by_design"],
              summary["unbound_configured"], summary["config_no_default"]))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="三方对账：org / 五角色台账 / 载体 config 的 llm_binding")
    ap.add_argument("--root", default=str(REPO), help="仓库根（默认工具所在仓库）")
    ap.add_argument("--org", default=None, help="org.json 路径（默认 <root>/agent_platform/registry/org.json）")
    ap.add_argument("--ledger", default=None, help="five_roles_onboard.json 路径")
    ap.add_argument("--profiles-root", default=str(PROFILES_ROOT), help="载体 profiles 根目录")
    ap.add_argument("--seats", default="", help="只对账指定席位（逗号分隔，如 GUANYU,HUANGZHONG）")
    ap.add_argument("--json", action="store_true", help="输出机器可读 JSON")
    ap.add_argument("--strict", action="store_true",
                    help="存在 ledger_drift/org_drift/two_sided_stale/three_way_split 时 rc=1")
    ap.add_argument("--two-way-only", action="store_true",
                    help="反向验证用：关掉第三个源，只比 org↔台账（模拟旧口径）")
    args = ap.parse_args(argv)

    root = Path(args.root)
    org_path = Path(args.org) if args.org else root / REGISTRY / ORG_FILE
    led_path = Path(args.ledger) if args.ledger else root / REGISTRY / LEDGER_FILE
    try:
        org = _read_json(org_path)
        ledger = _read_json(led_path)
    except (OSError, ValueError) as exc:
        detail = "%s: %s" % (type(exc).__name__, str(exc)[:200])
        if args.json:
            print(json.dumps({"ok": False, "error": "registry_unreadable", "detail": detail,
                              "expected": [str(org_path), str(led_path)]},
                             ensure_ascii=False, indent=1))
        else:
            print("[错误] 注册表读取失败：%s" % detail, file=sys.stderr)
            print("       期望路径：%s / %s" % (org_path, led_path), file=sys.stderr)
        return 2

    seats = [s for s in str(args.seats or "").replace("，", ",").split(",") if s.strip()]
    rep = check(org, ledger, Path(args.profiles_root), seats, args.two_way_only)
    rep.update({
        "root": str(root.resolve()),
        "org": str(org_path),
        "ledger": str(led_path),
        "profiles_root": str(Path(args.profiles_root)),
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "strict": bool(args.strict),
    })
    if args.json:
        print(json.dumps(rep, ensure_ascii=False, indent=1))
    else:
        _print_table(rep)
    if args.strict and rep["summary"]["bad"]:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
