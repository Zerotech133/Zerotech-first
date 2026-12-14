# -*- coding: utf-8 -*-
"""黄忠 · 验收守门官 v1（观察模式，**不阻断 merge**）。

输入：一个 commit（默认 HEAD）+ 证据（测试基线、红队报告）。
输出：PASS / REJECT / OBSERVE 验收单（work/huangzhong/acceptance_<sha8>.json/md）。

证据口径（2026-10-30 老田 D3/A 拍板，对应决策包 R2-A）：
  · 来源：默认读「全局最新」证据；可用 --baseline <path> / --redteam <file|dir>
    显式指定 commit 级证据（验收单 evidence_scope = explicit / default_latest / mixed）；
  · 年龄：以证据 generated_at 计龄；生成时间缺失/不可解析时回退文件 mtime 计龄
    （age_source 标记），年龄 > --max-evidence-age-hours（默认 48h）即「超龄」；
  · 判定：基线 failed 出现「未登记的新增」、红队 pass_rate<0.8 → REJECT（只报告，不阻断）；
    证据缺失/不可读/超龄/基线收集失败 → OBSERVE（不拿旧证据判 PASS）；全部满足且证据新鲜 → PASS；
    commit 不可读 → OBSERVE；可读证据出现硬失败信号时 REJECT 优先于 OBSERVE。
  · 2026-11-20 修一处设计缺陷：pytest 的 error（收集/导入失败，测试根本没跑起来）曾被
    与 failed（测试跑了且失败）混成一个判据，导致 test_jev_ammo.py 一条 import 错误
    （failed=0, error=1）连出 33 条 REJECT。「无法判定」≠「判定为不合格」：error>0 但
    failed 无未登记新增 → OBSERVE（blocked=true，需先修基线）；只有 failed 有未登记新增
    才是 REJECT。failed 与 error 同时存在时，已观测到的 failed 仍是硬信号（REJECT）。
边界：只读；不写业务代码、不改 org/bundle、不代批；最终准入由老田/merge 门决定。
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASELINE = ROOT / "agent_platform" / "data" / "test_baseline" / "latest.json"
# 2026-11-19：基线存量失败分类登记。判定从「基线有没有失败」改为「本次有没有新增失败」。
# 理由：基线里 12 条长期失败，会让任何提交都被 REJECT —— 全红等于全绿，守门失效。
KNOWN_FAILURES = ROOT / "agent_platform" / "data" / "test_baseline" / "known_failures.json"


def _known_registry(path=None) -> dict:
    """读 known_failures.json 的登记。缺失/不可读 → ok=False，判定退回旧行为（不静默放水）。

    B 规则（2026-12-14）起返回 nodes 集合：categories 各列表的条目（str 或 dict.node）
    收进集合，供 _registry_applies 做失败 node 集合比对。
    """
    p = Path(path) if path else KNOWN_FAILURES
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return {"ok": False, "count": None, "reason": f"{type(exc).__name__}: {exc}"}
    cats = data.get("categories")
    if not isinstance(cats, dict):
        return {"ok": False, "count": None, "reason": "categories 字段缺失或非对象"}
    count = sum(len(v) for v in cats.values() if isinstance(v, list))
    nodes = set()
    for v in cats.values():
        if not isinstance(v, list):
            continue
        for item in v:
            if isinstance(item, str) and item:
                nodes.add(item)
            elif isinstance(item, dict) and isinstance(item.get("node"), str) and item["node"]:
                nodes.add(item["node"])
    return {"ok": True, "count": int(count), "categories": cats,
            "nodes": nodes, "sync_rule": data.get("sync_rule"),
            "snapshot": data.get("baseline_snapshot") or {}}


def _registry_applies(base: dict, reg: dict) -> bool:
    """登记是否对「当前基线」生效。

    B 规则（2026-12-14，t_ff537ae3 落地 t_89e7ddf7 声称未落地的语义）：
      基线失败 node 集合 ⊆ 登记册 node 集合 → 登记生效（抵扣）。
      不比较 generated_at / failed 计数 —— 基线自动更新后时间戳/计数必变，
      A 规则会因此误拒「失败集合根本没变」的提交（12-12→12-13 同为 13 条）。
    回退：任一侧没有 node 集合数据（旧登记册/旧基线无 failure_lines）时，
      退回 A 规则（generated_at 与 failed 都对上才生效），宁可保守也不放水。
    """
    base_nodes = base.get("failure_nodes")
    reg_nodes = reg.get("nodes")
    if isinstance(base_nodes, set) and isinstance(reg_nodes, set):
        # 登记册一个 node 都没登记：空集合 ⊆ 任何集合，会静默放水 —— 必须显式不生效
        if not reg_nodes:
            return False
        return base_nodes.issubset(reg_nodes)
    # 旧格式回退：快照双条件
    snap = reg.get("snapshot") or {}
    try:
        return (str(base.get("generated_at") or "") == str(snap.get("generated_at") or "")
                and int(base.get("failed") or -1) == int(snap.get("failed") or -2))
    except (TypeError, ValueError):
        return False

REDTEAM_DIR = ROOT / "work" / "p1" / "redteam"
OUT = ROOT / "work" / "huangzhong"
MIN_REDTEAM_RATE = 0.8
MAX_EVIDENCE_AGE_HOURS = 48.0


def _run(cmd: list[str], cwd: Path | None = None, runner=None) -> dict:
    fn = runner or subprocess.run
    try:
        r = fn(cmd, cwd=str(cwd or ROOT), capture_output=True, text=True,
               encoding="utf-8", errors="replace", timeout=60)
        return {"ok": getattr(r, "returncode", 1) == 0,
                "stdout": getattr(r, "stdout", "") or "",
                "stderr": getattr(r, "stderr", "") or ""}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "stdout": "", "stderr": "%s: %s" % (type(e).__name__, e)}


def _commit_info(sha: str, runner=None) -> dict:
    r = _run(["git", "show", "-s", "--format=%H%n%an%n%ci%n%s", sha], runner=runner)
    if not r["ok"]:
        return {"ok": False, "error": "git_show_failed", "detail": r["stderr"][-200:]}
    lines = r["stdout"].strip().splitlines()
    return {"ok": True, "sha": lines[0], "author": lines[1] if len(lines) > 1 else "",
            "date": lines[2] if len(lines) > 2 else "",
            "subject": lines[3] if len(lines) > 3 else ""}


def _now() -> dt.datetime:
    """当前时间（UTC，带时区）；测试可 monkeypatch 以获得确定年龄。"""
    return dt.datetime.now(dt.timezone.utc)


def _parse_ts(raw) -> dt.datetime | None:
    """解析证据 generated_at：ISO8601（含 Z/偏移）、常见空格格式、epoch 秒。"""
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        try:
            return dt.datetime.fromtimestamp(float(raw), tz=dt.timezone.utc)
        except (OverflowError, OSError, ValueError):
            return None
    if not isinstance(raw, str):
        return None
    s = raw.strip()
    if not s:
        return None
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    parsed = None
    try:
        parsed = dt.datetime.fromisoformat(s)
    except ValueError:
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S",
                    "%Y-%m-%d %H:%M", "%Y-%m-%d"):
            try:
                parsed = dt.datetime.strptime(s, fmt)
                break
            except ValueError:
                continue
    if parsed is None:
        return None
    if parsed.tzinfo is None:  # 无时区按本机时区（仓库环境为 Asia/Shanghai）解释
        parsed = parsed.astimezone()
    return parsed


def _freshness(path: str | Path, generated_at_raw, max_age_hours: float,
               now: dt.datetime | None = None) -> dict:
    """证据新鲜度：返回 generated_at/age_hours/age_source/stale/max_age_hours。

    generated_at 不可解析时回退文件 mtime 计龄（age_source=mtime）；两者都取不到
    → age_hours=None、stale=None（年龄不可判定，由判定层转 OBSERVE）。
    """
    now = now or _now()
    parsed = _parse_ts(generated_at_raw)
    age_source = "generated_at"
    if parsed is None:
        try:
            parsed = dt.datetime.fromtimestamp(Path(path).stat().st_mtime,
                                               tz=dt.timezone.utc)
            age_source = "mtime"
        except OSError:
            return {"generated_at": generated_at_raw, "age_hours": None,
                    "age_source": None, "stale": None,
                    "max_age_hours": float(max_age_hours)}
    age = round((now - parsed).total_seconds() / 3600.0, 2)
    if age < 0:  # 证据生成时间晚于本机时钟（时钟漂移）→ 按 0 处理，不误判超龄
        age = 0.0
    return {"generated_at": generated_at_raw,
            "generated_at_parsed": parsed.isoformat(timespec="seconds"),
            "age_hours": age, "age_source": age_source,
            "stale": age > float(max_age_hours),
            "max_age_hours": float(max_age_hours)}


def _failure_nodes_from(failure_lines) -> set:
    """把基线 failure_lines（'FAILED <node>'）解析为 node 集合；兼容裸 node 行。"""
    if not isinstance(failure_lines, list):
        return set()
    nodes = set()
    for line in failure_lines:
        if not isinstance(line, str):
            continue
        s = line.strip()
        if s.startswith("FAILED "):
            s = s[len("FAILED "):].strip()
        if s:
            nodes.add(s)
    return nodes


def _load_evidence(kind: str, path: str | Path, source: str,
                   max_age_hours: float, now: dt.datetime | None = None) -> dict:
    """读一份证据（baseline/redteam）→ 证据对象（含来源/年龄/超龄标记）。

    ok=False 时 error 为错误码（*_missing / *_unreadable）；ok=True 时 baseline 的
    error 字段沿用旧口径 = 基线 error 数，redteam 的 failed 同理。
    """
    p = Path(path)
    ev: dict = {"ok": False, "kind": kind, "path": str(p), "source": source,
                "generated_at": None, "age_hours": None, "age_source": None,
                "stale": None, "max_age_hours": float(max_age_hours),
                "error": None}
    if kind == "redteam" and p.is_dir():
        try:
            files = sorted(p.glob("redteam_*.json"),
                           key=lambda x: x.stat().st_mtime)
        except OSError as e:
            ev["error"] = "redteam_unreadable"
            ev["detail"] = "%s: %s" % (type(e).__name__, e)
            return ev
        if not files:
            ev["error"] = "redteam_missing"
            ev["detail"] = "目录下无 redteam_*.json"
            return ev
        p = files[-1]
        ev["path"] = str(p)
    try:
        text = p.read_text(encoding="utf-8")
    except FileNotFoundError:
        ev["error"] = "baseline_missing" if kind == "baseline" else "redteam_missing"
        return ev
    except OSError as e:
        ev["error"] = "baseline_unreadable" if kind == "baseline" else "redteam_unreadable"
        ev["detail"] = "%s: %s" % (type(e).__name__, e)
        return ev
    try:
        data = json.loads(text)
    except ValueError as e:
        ev["error"] = "baseline_unreadable" if kind == "baseline" else "redteam_unreadable"
        ev["detail"] = "JSON 解析失败: %s" % e
        return ev
    if not isinstance(data, dict):
        ev["error"] = "baseline_unreadable" if kind == "baseline" else "redteam_unreadable"
        ev["detail"] = "JSON 顶层不是对象"
        return ev
    ev.update(_freshness(ev["path"], data.get("generated_at"), max_age_hours, now=now))
    if kind == "baseline":
        summary = data.get("summary")
        if not isinstance(summary, dict):
            ev["error"] = "baseline_unreadable"
            ev["detail"] = "缺少 summary 字段"
            return ev
        ev.update({"ok": True, "passed": summary.get("passed"),
                   "failed": summary.get("failed"),
                   "error": summary.get("error"),
                   "summary": summary})
        # B 规则（2026-12-14，t_ff537ae3）：失败 node 集合比对。
        # 基线 failure_lines（'FAILED <node>'）→ 集合；登记册 categories → node 集合。
        # 登记只对「基线失败集合 ⊆ 登记册 node 集合」生效（不再比时间戳/计数）。
        # 无 failure_lines（旧基线只记计数）→ 回退 A 规则文案（时间戳/计数比对）。
        fl = data.get("failure_lines")
        ev["failure_nodes"] = _failure_nodes_from(fl) if fl else None
        has_node_detail = isinstance(ev.get("failure_nodes"), set)
        # 跨提交漂移判定：同目录 latest_prev.json 记录「上一份基线」失败集合。
        # 仅时间变、失败集合不变（12-12→12-13 同为 13 条）→ 不是本提交新增，不得误拒。
        prev_nodes = set()
        prev_path = Path(path).with_name("latest_prev.json") if path else None
        if prev_path and prev_path.is_file():
            try:
                prev_data = json.loads(prev_path.read_text(encoding="utf-8"))
                prev_nodes = _failure_nodes_from(prev_data.get("failure_lines"))
            except (OSError, ValueError):
                prev_nodes = set()
        ev["prev_failure_nodes"] = prev_nodes
        # 附上存量失败登记数，供 _verdict 算「新增失败 = failed − 已登记」。
        reg = _known_registry()
        applies = bool(reg.get("ok")) and _registry_applies(ev, reg)
        ev["known_registered"] = reg.get("count") if applies else None
        ev["known_registry_ok"] = bool(reg.get("ok"))
        ev["known_registry_applies"] = applies
        if reg.get("ok"):
            ev["known_categories"] = {k: len(v) for k, v in (reg.get("categories") or {}).items()
                                      if isinstance(v, list)}
            ev["known_nodes"] = reg.get("nodes") or set()
            ev["known_sync_rule"] = reg.get("sync_rule")
            if not applies:
                snap = reg.get("snapshot") or {}
                base_gen = str(ev.get("generated_at") or "")
                reg_gen = str(snap.get("generated_at") or "")
                base_failed, reg_failed = ev.get("failed"), snap.get("failed")
                ev["known_registry_mismatch"] = {
                    "baseline_generated_at": base_gen,
                    "baseline_failed": base_failed,
                    "registry_generated_at": reg_gen,
                    "registry_failed": reg_failed,
                }
                if has_node_detail:
                    # B 规则：有 failure_lines 时按 node 集合口径说失效原因。
                    ev["known_registry_reason"] = (
                        "登记册与当前基线失败 node 集合不匹配（B 规则：基线失败集合 ⊄ 登记册集合），"
                        "抵扣失效（按未登记失败处理）：基线失败 %s 条 / 登记册登记 %s 条。"
                        "请先逐条实测并同步 known_failures.json 的 categories。"
                        % (len(ev.get("failure_nodes") or set()), reg.get("count")))
                else:
                    # 旧基线无 failure_lines → 保留快照口径（时间戳/计数都对不上才算失效）。
                    ev["known_registry_reason"] = (
                        "登记册快照与本基线不匹配，抵扣失效（按全部为新增处理）："
                        "基线 generated_at=%s / failed=%s；登记 generated_at=%s / failed=%s。"
                        "请先判断本轮 failed 变化是「新增红」还是「已修好」，再同步 "
                        "known_failures.json 的 baseline_snapshot。"
                        % (base_gen or "-", _fmt_int(base_failed),
                           reg_gen or "-", _fmt_int(reg_failed)))
        else:
            ev["known_registry_reason"] = reg.get("reason")
    else:
        rate = data.get("pass_rate")
        total, passed = data.get("total"), data.get("passed")
        derived = False
        if rate is None and isinstance(total, (int, float)) and total:
            rate, derived = (passed or 0) / float(total), True
        ev.update({"ok": True, "total": total, "passed": passed,
                   "failed": data.get("failed"), "pass_rate": rate,
                   "pass_rate_derived": derived})
    return ev


def _baseline(path=None, max_age_hours: float | None = None,
              now: dt.datetime | None = None) -> dict:
    """测试基线证据；path 缺省读全局最新（保持旧默认行为）。"""
    max_age = MAX_EVIDENCE_AGE_HOURS if max_age_hours is None else float(max_age_hours)
    explicit = path is not None and str(path).strip() != ""
    return _load_evidence("baseline", path if explicit else BASELINE,
                          "explicit" if explicit else "default", max_age, now=now)


def _redteam(path=None, max_age_hours: float | None = None,
             now: dt.datetime | None = None) -> dict:
    """红队证据；path 可为 JSON 文件或目录（目录取最新 one）。

    缺省读 REDTEAM_DIR（保持旧默认行为）。
    """
    max_age = MAX_EVIDENCE_AGE_HOURS if max_age_hours is None else float(max_age_hours)
    explicit = path is not None and str(path).strip() != ""
    return _load_evidence("redteam", path if explicit else REDTEAM_DIR,
                          "explicit" if explicit else "default", max_age, now=now)


def _latest_redteam(max_age_hours: float | None = None,
                    now: dt.datetime | None = None) -> dict:
    """兼容旧入口：读默认红队目录下最新报告。"""
    return _redteam(None, max_age_hours=max_age_hours, now=now)


def _is_stale(ev: dict, max_age_hours: float) -> bool:
    """超龄判定：有 age_hours 时按本次上限重算（支持显式放宽/收紧）；否则看 stale 标记。"""
    age = ev.get("age_hours")
    if isinstance(age, (int, float)):
        return age > float(max_age_hours)
    return ev.get("stale") is True


def _stale_reason(label: str, ev: dict, max_age_hours: float) -> str:
    gen = ev.get("generated_at")
    gen = gen if gen not in (None, "") else "-"
    age = ev.get("age_hours")
    if isinstance(age, (int, float)):
        return ("%s证据超龄 %.1f h > 上限 %.1f h（generated_at=%s）"
                % (label, age, max_age_hours, gen))
    return ("%s证据超龄（年龄不可判定）> 上限 %.1f h（generated_at=%s）"
            % (label, max_age_hours, gen))


def _count(v) -> int:
    """把证据里的计数容错取成非负整数（缺字段/脏值按 0，不抛异常）。"""
    try:
        return max(0, int(v or 0))
    except (TypeError, ValueError):
        return 0


def _baseline_blocked(base: dict) -> str | None:
    """基线的「证据不可用」错误码；None = 基线可用于判失败。

    区分两件事（2026-11-20 修）：
      · error>0 = pytest 收集/导入失败，被测模块根本没跑起来 → 数量证据不可用，无法判定；
      · failed>0 = 测试跑了并且失败 → 可据「是否已登记」判定新增失败。
    """
    if not base.get("ok"):
        return "baseline_unavailable"
    if _count(base.get("error")) > 0:
        return "baseline_collect_error"
    return None


def _collect_error_reason(base: dict) -> str:
    """收集失败 → OBSERVE 的理由原文（写明「无法判定」与「需先修基线」）。"""
    return ("基线生成失败（error=%s：pytest 收集/导入失败，测试没跑起来），无法判定，"
            "需先修基线；failed=%s 只覆盖已执行部分"
            % (_count(base.get("error")), _count(base.get("failed"))))


def _cross_commit_drift(base: dict) -> dict:
    """跨提交漂移判定（B 规则，2026-12-14 t_ff537ae3）。

    登记册未同步（基线失败 ⊄ 登记册 node 集合）时，若失败集合 ⊆ 上一基线
    （latest_prev.json）失败集合 → 是跨提交漂移（如 12-12→12-13 同为 13 条），
    非本提交新增 → 挂起（SUSPEND/OBSERVE），不得按「本提交新增」REJECT。
    返回 {"suspended": bool, "reason": str}。
    """
    base_nodes = base.get("failure_nodes")
    if not isinstance(base_nodes, set):
        return {"suspended": False, "reason": ""}
    prev_nodes = base.get("prev_failure_nodes")
    if not isinstance(prev_nodes, set) or not prev_nodes:
        return {"suspended": False, "reason": ""}
    if base_nodes and base_nodes.issubset(prev_nodes):
        extra = base_nodes - prev_nodes
        return {"suspended": True,
                "reason": (
                    "基线失败 %s 条（error=%s）：登记册未同步（基线失败集合 ⊄ 登记册集合），"
                    "但失败集合 ⊆ 上一基线（跨提交漂移：与 12-12 基线相同，新增 %s 条），"
                    "非本提交新增 → 机制不可判定，挂起；需先逐条实测这 %s 条并同步 "
                    "known_failures.json categories 后再复验。"
                    % (len(base_nodes), _count(base.get("error")), len(extra),
                       len(base_nodes)))}
    return {"suspended": False, "reason": ""}


def _verdict(base: dict, rt: dict,
             max_age_hours: float | None = None) -> tuple[str, list[str]]:
    """判定：硬失败信号 → REJECT；证据不可用/超龄 → OBSERVE；否则 PASS。

    纯函数，不读盘（测试可直接传构造的证据对象）。

    判据分层（互不混用）：
      · REJECT 只由「已观测到的新增失败」或「红队通过率不足」触发：
        新增失败 = failed − 已登记存量，且必须 > 0；
      · OBSERVE = 证据不可用/无法判定：基线 ok=false、基线 error>0（收集失败）、
        证据超龄、红队缺失；error>0 本身永不构成 REJECT；
      · 两者同时存在（failed 有新增 且 error>0）时 REJECT：已观测到的失败是真信号，
        收集失败只影响「未执行部分」的结论，写进理由但不降级。
    """
    max_age = MAX_EVIDENCE_AGE_HOURS if max_age_hours is None else float(max_age_hours)
    hard: list[str] = []   # REJECT（可读证据显示质量失败）
    soft: list[str] = []   # OBSERVE（证据缺失/不可读/超龄/收集失败）
    if not base.get("ok"):
        soft.append("测试基线缺失/不可读（%s），无法判定" % (base.get("error") or "unknown"))
    else:
        if _is_stale(base, max_age):
            soft.append(_stale_reason("基线", base, max_age))
        failed = _count(base.get("failed"))
        err = _count(base.get("error"))
        registered = base.get("known_registered")
        # 新增失败 = 本次 failed − 已登记存量。登记文件缺失（None）时退回旧行为，不放水。
        #
        # 2026-11-21（t13 排查）：下面 `effective > 0` 的**「新增 N」分支目前是死路径**——
        # _registry_applies 要求 failed == snapshot.failed，
        # 所以 registered（登记条数）与 snapshot.failed 恒等，
        # effective = failed − registered 只可能 ≤ 0，进不来。
        # 保留是因为：若将来放宽 _registry_applies（比如允许 failed 小幅漂移），
        # 这里会重新生效；那时要重新审视 registered 该取 count 还是 snapshot.failed。
        # 所以报告里实际只会看到「按全部为新增处理」（快照不匹配 或 无登记）这两种措辞。
        effective = failed if registered is None else max(0, failed - _count(registered))
        if failed > 0 and effective > 0:
            if registered is None:
                # B 规则（2026-12-14 t_ff537ae3）：登记册未同步 ≠ 本提交新增。
                # 失败集合 ⊆ 上一基线（latest_prev.json）→ 跨提交漂移 → 挂起，不 REJECT。
                drift = _cross_commit_drift(base)
                if drift.get("suspended"):
                    soft.append(drift["reason"])
                else:
                    mm = base.get("known_registry_mismatch")
                    has_detail = isinstance(base.get("failure_nodes"), set)
                    if mm and has_detail:
                        hard.append(
                            "基线失败：failed=%s error=%s；登记册未含这些失败 node"
                            "（基线失败集合 ⊄ 登记册集合），且不在上一基线 → 按未登记新增处理"
                            % (failed, err))
                    elif mm:
                        # 旧基线无 failure_lines（回退 A 快照口径）：说清时间戳不匹配。
                        hard.append(
                            "基线失败：failed=%s error=%s；**登记册快照与本基线不匹配 → 抵扣失效，"
                            "按全部为新增处理**（基线 generated_at=%s / failed=%s；"
                            "登记 generated_at=%s / failed=%s）"
                            % (failed, err,
                               mm.get("baseline_generated_at") or "-",
                               _fmt_int(mm.get("baseline_failed")),
                               mm.get("registry_generated_at") or "-",
                               _fmt_int(mm.get("registry_failed"))))
                    else:
                        hard.append("基线失败：failed=%s error=%s（无 known_failures 登记，按全部为新增处理）"
                                    % (failed, err))
            else:
                hard.append("基线失败（新增）：failed=%s − 已登记 %s = 新增 %s；error=%s"
                            % (failed, registered, effective, err))
            if err > 0:  # 收集失败同时存在：不改变硬信号，但要写清覆盖范围
                soft.append("同时存在基线收集失败（error=%s：部分测试未执行），"
                            "新增失败计数只覆盖已执行部分" % err)
        elif err > 0:
            # 没有未登记的新增失败，但这次基线本身没跑起来 → 证据不可用，无法判定。
            soft.append(_collect_error_reason(base))
    if not rt.get("ok"):
        soft.append("红队报告缺失/不可读（%s）" % (rt.get("error") or "unknown"))
    else:
        if _is_stale(rt, max_age):
            soft.append(_stale_reason("红队", rt, max_age))
        rate = rt.get("pass_rate")
        if rate is None:
            soft.append("红队报告缺 pass_rate，无法判定")
        elif rate < MIN_REDTEAM_RATE:
            hard.append("红队通过率 %.0f%% < %.0f%%"
                        % (rate * 100, MIN_REDTEAM_RATE * 100))
    if hard:  # 硬失败不因证据过期失效；过期只影响「能否判 PASS」
        return "REJECT", hard + soft
    if soft:
        return "OBSERVE", soft
    return "PASS", []


def _scope(base: dict, rt: dict) -> tuple[str, dict]:
    detail = {"baseline": base.get("source") or "default",
              "redteam": rt.get("source") or "default"}
    n_explicit = sum(1 for v in detail.values() if v == "explicit")
    if n_explicit == 2:
        return "explicit", detail
    if n_explicit == 0:
        return "default_latest", detail
    return "mixed", detail


def _fmt_int(v) -> str:
    return "?" if v is None else str(v)


def _evidence_line(label: str, ev: dict) -> str:
    if not ev.get("ok"):
        return "- %s：不可用（%s；来源：%s；path=%s）" % (
            label, ev.get("error") or "unknown",
            ev.get("source") or "?", ev.get("path") or "-")
    if ev.get("kind") == "baseline":
        head = "%s passed / %s failed / %s error" % (
            _fmt_int(ev.get("passed")), _fmt_int(ev.get("failed")),
            _fmt_int(ev.get("error")))
    else:
        rate = ev.get("pass_rate")
        head = "%.1f%%" % (rate * 100) if isinstance(rate, (int, float)) else "pass_rate=?"
        if ev.get("total") is not None:
            head += "（%s/%s）" % (_fmt_int(ev.get("passed")), _fmt_int(ev.get("total")))
    gen = ev.get("generated_at")
    gen_txt = gen if gen not in (None, "") else "-"
    if ev.get("age_source") == "mtime":
        gen_txt += "（不可解析，按文件 mtime 计龄）"
    age = ev.get("age_hours")
    age_txt = "不可判定" if age is None else "%.1f h" % age
    if ev.get("stale") is True:
        fresh_txt = "**超龄**（> %.1f h 上限）" % ev.get("max_age_hours", 0)
    elif ev.get("stale") is False:
        fresh_txt = "新鲜"
    else:
        fresh_txt = "年龄不可判定"
    line = ("- %s：%s；来源：%s（%s）；生成于：%s；年龄：%s；%s"
            % (label, head, ev.get("source") or "?", ev.get("path") or "-",
               gen_txt, age_txt, fresh_txt))
    # 2026-11-21：登记抵扣失效要在**报告正文**里看得见（不是只躺在 evidence dict 里）。
    # 只追加文字，不改变 verdict 语义。2026-12-14：B 规则下失效=node 集合不匹配（不再是快照时间戳）；
    # 无 failure_lines 的旧基线仍按快照口径显示（兼容 2026-11-21 契约测试）。
    mm = ev.get("known_registry_mismatch")
    if ev.get("kind") == "baseline" and mm:
        if isinstance(ev.get("failure_nodes"), set):
            line += "；**登记抵扣失效**（失败 node 集合不匹配：基线失败 %s 条 / 登记册 %s 条）" % (
                len(ev.get("failure_nodes") or set()),
                _fmt_int(ev.get("known_registered")))
        else:
            line += "；**登记抵扣失效**（快照不匹配：基线 %s / 登记 %s）" % (
                mm.get("baseline_generated_at") or "-", mm.get("registry_generated_at") or "-")
    return line


def _json_safe(obj):
    """验收单输出前把 set 转 sorted list（B 规则新增的 node 集合字段）。"""
    if isinstance(obj, set):
        return sorted(obj)
    if isinstance(obj, dict):
        return {k: _json_safe(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_json_safe(v) for v in obj]
    return obj


def accept(commit: str = "HEAD", out_dir: Path | None = None, runner=None,
           baseline=None, redteam=None,
           max_age_hours: float | None = None,
           now: dt.datetime | None = None) -> dict:
    """出验收单：commit + 证据（显式/默认最新）+ 年龄门 → PASS/REJECT/OBSERVE。"""
    max_age = (MAX_EVIDENCE_AGE_HOURS if max_age_hours is None
               else float(max_age_hours))
    now = now or _now()
    info = _commit_info(commit, runner=runner)
    base = _baseline(baseline, max_age_hours=max_age, now=now)
    rt = _redteam(redteam, max_age_hours=max_age, now=now)
    if not info.get("ok"):
        verdict, reasons = "OBSERVE", ["commit 无法读取"]
    else:
        verdict, reasons = _verdict(base, rt, max_age)
    blocked_code = _baseline_blocked(base)
    # blocked=true 只说明「证据不可用、无法判定」，不是「判定为不合格」：
    # 只在结论确实是 OBSERVE 且成因是基线不可用时为真（REJECT 时它是被采纳的硬信号，不算阻断）。
    blocked = bool(blocked_code) and verdict == "OBSERVE"
    # 2026-12-14（t_ff537ae3，B 规则）：跨提交漂移挂起 = SUSPEND 语义，但机器计数仍走三值
    # 白名单（PASS/REJECT/OBSERVE），挂起信息走附加字段 suspended/suspend_reason（skill 纪律）。
    suspended_reason = next((r for r in reasons
                             if "跨提交漂移" in r and "挂起" in r), None)
    suspended = bool(suspended_reason)
    evidence_scope, scope_detail = _scope(base, rt)
    scope_note = {"explicit": "commit 级显式证据",
                  "default_latest": "全局最新证据",
                  "mixed": "混合：显式证据 + 全局最新"}[evidence_scope]
    rep = {
        "ok": True,
        "acceptance_id": "HZ-%s-%s" % (
            (info.get("sha") or "unknown")[:8],
            dt.datetime.now().strftime("%Y%m%d%H%M%S")),
        "generated_at": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
        "mode": "observe",
        "blocking": False,
        "commit": info,
        "evidence": {"baseline": base, "redteam": rt},
        "evidence_scope": evidence_scope,
        "evidence_scope_detail": scope_detail,
        "evidence_scope_note": "explicit=--baseline/--redteam 显式 commit 级证据；"
                               "default_latest=全局最新证据；mixed=两者混合",
        "max_evidence_age_hours": max_age,
        "evidence_age": {"baseline": base.get("age_hours"),
                         "redteam": rt.get("age_hours"),
                         "max_age_hours": max_age,
                         "unit": "hours",
                         "stale": {"baseline": base.get("stale"),
                                   "redteam": rt.get("stale")}},
        "verdict": verdict,
        "reasons": reasons,
        "blocked": blocked,
        "blocked_reason_code": blocked_code if blocked else None,
        "blocked_note": ("blocked=true 表示「证据不可用、无法判定」，不是「判定为不合格」；"
                         "需先修基线（让 pytest 能收集并跑完）再重新验收"
                         if blocked else ""),
        "suspended": suspended,
        "suspend_reason": suspended_reason or "",
        "rollback_point": ("git revert %s" % info["sha"][:12]
                           if info.get("ok") else "无（commit 不可读）"),
        "closed_by": "老田（人工）",
        "read_only": True,
        "note": "观察模式 v1：只出验收单，不阻断 merge；证据口径=显式/最新证据 + "
                "年龄门（D3/A，2026-10-30）",
    }
    out = Path(out_dir) if out_dir else OUT
    out.mkdir(parents=True, exist_ok=True)
    tag = (info.get("sha") or "unknown")[:8]
    jp = out / ("acceptance_%s.json" % tag)
    jp.write_text(json.dumps(_json_safe(rep), ensure_ascii=False, indent=1), encoding="utf-8")
    md = ["# 黄忠验收单（观察模式 v1）", "",
          "- 验收号：%s" % rep["acceptance_id"],
          "- Commit：%s %s" % (info.get("sha", "")[:12] if info.get("ok") else "?",
                               info.get("subject", "") if info.get("ok") else ""),
          "- 结论：**%s**（blocking=%s）" % (verdict, rep["blocking"]),
          *(["- 阻断：证据不可用（%s）→ 无法判定，需先修基线后再验" % blocked_code]
            if blocked else []),
          "- 证据口径：%s（%s）；证据年龄上限：%.1f h"
          % (evidence_scope, scope_note, max_age),
          _evidence_line("基线", base),
          _evidence_line("红队", rt),
          "",
          "## 理由", *(["- " + x for x in reasons] or ["- 全部证据满足且新鲜（PASS）"]),
          "", "## 回滚点", "- " + rep["rollback_point"],
          "",
          "> 观察模式：不阻断 merge；最终准入由老田人工决定。"
          "证据口径 D3/A（2026-10-30）：显式/最新证据 + 年龄门。"]
    mp = out / ("acceptance_%s.md" % tag)
    mp.write_text("\n".join(md), encoding="utf-8")
    rep["report_json"] = str(jp)
    rep["report_md"] = str(mp)
    return rep


def _nonneg_hours(text: str) -> float:
    try:
        v = float(text)
    except (TypeError, ValueError):
        raise argparse.ArgumentTypeError("需要数字（小时），如 48")
    if v < 0:
        raise argparse.ArgumentTypeError("证据年龄上限不能为负")
    return v


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="黄忠验收守门 v1（观察模式）")
    ap.add_argument("--commit", default="HEAD", help="待验 commit（默认 HEAD）")
    ap.add_argument("--out-dir", default="", help="验收单输出目录（默认 work/huangzhong）")
    ap.add_argument("--baseline", default="",
                    help="测试基线 JSON 路径（commit 级显式证据；缺省读全局最新）")
    ap.add_argument("--redteam", "--redteam-dir", dest="redteam", default="",
                    help="红队报告 JSON 文件或目录（显式证据；缺省读全局最新）")
    ap.add_argument("--max-evidence-age-hours", type=_nonneg_hours,
                    default=MAX_EVIDENCE_AGE_HOURS,
                    help="证据年龄上限（小时，默认 48）；超龄即 OBSERVE")
    ap.add_argument("--json", action="store_true", help="输出完整验收单 JSON")
    args = ap.parse_args(argv)
    rep = accept(args.commit, Path(args.out_dir) if args.out_dir else None,
                 baseline=args.baseline or None,
                 redteam=args.redteam or None,
                 max_age_hours=args.max_evidence_age_hours)
    print(json.dumps(_json_safe(rep), ensure_ascii=False, indent=1) if args.json
          else "验收：%s（%s）→ %s" % (rep["verdict"], rep["commit"].get("sha", "")[:8],
                                       rep["report_md"]))
    return 0 if rep["verdict"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
