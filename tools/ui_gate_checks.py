# -*- coding: utf-8 -*-
"""ui_gate_checks.py — standalone UI 门禁聚合器（工单 UI-GATECHECK-20261104）。

背景
----
仓内既有的 5 道 UI 门（各自脚本的 docstring 是真源：
check_tokens_drift / page_manifest / page_shell_gen / ui_ux_audit / ui_visual_gate）
与 3 个候选挂载点（devtask.py::GATES / test_gate.ps1 / merge_preflight），
但接线属于 K8 内核变更，须先过 ADR。本工具先提供 **standalone 聚合入口**：
一条命令跑完 5 门、统一 JSON 契约、统一失败语义，供 CI / 巡检 / 手工验收
先行使用；它本身**不挂任何合并链**，接 devtask/test_gate 需另行 ADR。

五道门（工具全部相对被检查树的根解析：<root>/tools/<tool>）
-------------------------------------------------------------
1) tokens_drift    tools/check_tokens_drift.py --json --root <root>
   rc0 = tokens.css 单一真源一致；rc1 = 漂移/缺失/未声明副本（硬违规）。
2) page_manifest   tools/page_manifest.py --check --json --root <root>
   rc0 = 页面清单一致；rc1 = 清单不一致（硬违规）；
   rc2 = manifest 缺失/解析失败（fail-closed，硬失败，不允许假绿）。
3) page_shell_gen  tools/page_shell_gen.py --check --json --pages <changed portal html>
   **只校验 changed 页**（changed-pages 模式）；无 changed portal HTML 页时 SKIP。
   禁止用 --all 做全局阻断：master/树上的存量缺失会误伤所有单（方案 §3.4）。
4) ui_ux_audit     tools/ui_ux_audit.py <changed portal html> --json
   按页 warn 预算（默认 3 warn/页，--warn-budget 或 env
   UI_GATE_AUDIT_WARN_BUDGET 覆盖）；超预算只记 WARN，**不阻断**
   （存量改造债，转阻断需 tracked budget baseline + ratchet，见方案 §3.5）。
5) ui_visual_gate  tools/ui_visual_gate.py --check --json
   changed-only：changed-files 命中 UI Kit 资产（ui.css/ui.js/ui_kit.html/基线截图）
   且基线不一致 = 硬违规；未改 UI Kit 时基线不一致只记 WARN（方案 §3.6）。

fail-open / fail-closed 策略（方案 §4.1）
----------------------------------------
- 工具缺失：SKIP 且**显式可见**——输出 owner 工单 + 翻转期限；这是唯一允许的
  过渡态 fail-open（本仓 5 个工具当前均已落地，正常树不会出现）。
- 工具存在但执行异常（超时/非预期 rc/JSON 解析失败/rc 与 JSON 契约矛盾）：
  **fail-closed**，该门 status=fail、detail 前缀「执行异常（fail-closed）」，
  同时写入顶层 errors[]；ok=false、进程 rc=1。
- 工具明确判定失败（硬违规）：status=fail，写入 checks[].detail，不写 errors[]
  （「error」专指执行/解析异常；硬违规是确定性结论）。
- rc=1 当且仅当存在 errors[] 条目或任一 check.status==fail；只有 warn/skip/pass
  时 rc=0（warn 不阻断）。

用法
----
  python tools/ui_gate_checks.py --check                      # 全量模式（无 changed）
  python tools/ui_gate_checks.py --check --json               # 机器可读（CI 消费）
  python tools/ui_gate_checks.py --check --quiet              # 静默，只看退出码
  python tools/ui_gate_checks.py --check --changed-files portal/a.html,portal/static/ui/ui.css
  python tools/ui_gate_checks.py --check --changed-files "..." --warn-budget 5
  python tools/ui_gate_checks.py --check --root <另一棵 worktree> --json   # 跨树证据

JSON 契约（字段名/集合稳定，供 CI 断言）
---------------------------------------
  {
    "ok": bool,                    # 无 errors 且无硬违规
    "changed_files": [str],        # 归一化后的 changed 文件（posix 分隔）
    "checks": [                    # 固定顺序 5 条，name 见五道门
      {"name": str, "status": "pass"|"fail"|"warn"|"skip",
       "rc": int|null,             # 子进程退出码（skip=null；执行异常=实际值或 null）
       "detail": str,              # 单行摘要
       "skipped_reason": str|null} # 仅 status=skip 非空
    ],
    "warnings": [str],             # 非阻断提示（预算超限/容忍缺失/视觉未改等）
    "errors": [str]                # fail-closed 执行异常（rc=1 的充要条件之一）
  }

退出码：0 通过（允许 warn/skip）/ 1 有 error 或硬违规 / 2 参数错误。

说明
----
- 本工具只读：不改任何页面/主题/门禁脚本，不写基线；`--warn-budget` 只影响预算口径。
- changed-files 支持逗号分隔（`--changed-files a.html,b.html`）、反斜杠自动归一、
  去重；未提供 = 全量模式（tokens/manifest 全树检查，shell/audit 按 changed-pages
  口径 SKIP 并说明，visual 退化为 warn-only 观察）。
- 与接线方案的关系：本工具是「Step 0 工具落地」后的 standalone 验收入口；
  真正挂到 devtask.py::GATES 仍须独立接线单 + K8 内核 ADR（本单不接）。
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

try:  # Windows 控制台/重定向默认 GBK，中文与符号会 UnicodeEncodeError
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, OSError):  # pragma: no cover - 受限环境
    pass

REPO = Path(__file__).resolve().parents[1]

# 门名 → 工具相对路径（相对被检查树根）
TOOLS = {
    "tokens_drift": "tools/check_tokens_drift.py",
    "page_manifest": "tools/page_manifest.py",
    "page_shell_gen": "tools/page_shell_gen.py",
    "ui_ux_audit": "tools/ui_ux_audit.py",
    "ui_visual_gate": "tools/ui_visual_gate.py",
}

# 工具缺失时的 owner（SKIP 必须可见：owner + 翻转期限；方案 §4.1）
TOOL_OWNERS = {
    "tokens_drift": "UI-UNIFY-TOKENS-20261103（owner=ui-tokens）",
    "page_manifest": "UI-UNIFY-MANIFEST-20261103（owner=ui-manifest）",
    "page_shell_gen": "UI 批次 task/UI-UNIFY-BATCH-20261103（owner=ui-shell）",
    "ui_ux_audit": "UI 批次 task/UI-UNIFY-BATCH-20261103（owner=ARCH1/Lead）",
    "ui_visual_gate": "UI-UNIFY-VISUAL-20261103（owner=ui-visual）",
}
FLIP_DEADLINE = "工具合入后 D+1 合并窗口（当前约定 2026-11-05 16:30）"

# ui_ux_audit 每页 warn 预算（仅 warn，不阻断）。参数/环境变量可覆盖。
DEFAULT_AUDIT_WARN_BUDGET = 3
AUDIT_WARN_BUDGET_ENV = "UI_GATE_AUDIT_WARN_BUDGET"

# 单门子进程超时（正常 5 门合计 < 3s；超时即 fail-closed）
GATE_TIMEOUT = 120

STATUS_PASS = "pass"
STATUS_FAIL = "fail"
STATUS_WARN = "warn"
STATUS_SKIP = "skip"
VALID_STATUSES = (STATUS_PASS, STATUS_FAIL, STATUS_WARN, STATUS_SKIP)

# 视觉门的 changed-only 判定资产（与 tools/ui_visual_gate.py 的 ASSETS+SHOTS 对齐）
VISUAL_CHANGED_RELS = frozenset(
    {
        "portal/static/ui/ui.css",
        "portal/static/ui/ui.js",
        "portal/ui_kit.html",
        "docs/visual_baseline/2026-10-30_ui_kit/ui_kit_1440.png",
        "docs/visual_baseline/2026-10-30_ui_kit/ui_kit_390.png",
    }
)

# changed 页过滤：只认 portal/ 下的生产 HTML；模板/发布回滚目录不是生产页
PAGE_EXCLUDE_PREFIXES = ("portal/_templates/", "portal/work/")

_DETAIL_LIMIT = 300


class ToolResult:
    """一次子进程执行结果（error 非空 = 无法执行/超时，rc 可能为 None）。"""

    __slots__ = ("rc", "stdout", "stderr", "error")

    def __init__(self, rc, stdout="", stderr="", error=None):
        self.rc = rc
        self.stdout = stdout
        self.stderr = stderr
        self.error = error


def _short(text, limit=_DETAIL_LIMIT):
    """detail 单行化 + 截断（guard 日志可读；方案 §4.2 第 10 条）。"""
    one_line = " ".join(str(text).split())
    if len(one_line) > limit:
        return one_line[: limit - 3] + "..."
    return one_line


def _join(items, limit=3):
    """「a、b、c…（共 N）」的单行列表摘要。"""
    items = [str(x) for x in items]
    if not items:
        return "-"
    head = "、".join(items[:limit])
    if len(items) > limit:
        head += "…（共 %d 项）" % len(items)
    return head


def normalize_changed(raw):
    """归一化 --changed-files：逗号分隔/反斜杠/./ 前缀/去重，返回 posix 相对路径。"""
    if isinstance(raw, str):
        raw = [raw]
    out = []
    for chunk in raw or ():
        for item in str(chunk).split(","):
            rel = item.strip().replace("\\", "/")
            while rel.startswith("./"):
                rel = rel[2:]
            if rel and rel not in out:
                out.append(rel)
    return out


def _run_tool(root, tool_rel, args, timeout=GATE_TIMEOUT):
    """执行被检查树内的门禁工具（-X utf8 防 GBK 管道编码崩）。"""
    cmd = [sys.executable, "-X", "utf8", str(Path(root) / tool_rel), *args]
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            env=env,
        )
    except subprocess.TimeoutExpired:
        return ToolResult(None, error="执行超时（>%ss）" % timeout)
    except OSError as exc:
        return ToolResult(None, error="无法执行：%s" % exc)
    return ToolResult(proc.returncode, proc.stdout or "", proc.stderr or "", None)


def _load_json(text):
    """严格 JSON 解析；任何异常返回 None（由调用方 fail-closed 为 error）。"""
    try:
        return json.loads(text.strip())
    except (ValueError, TypeError):
        return None


def _first_line(text, limit=160):
    for line in str(text or "").splitlines():
        line = line.strip()
        if line:
            return line[:limit]
    return ""


def _check(name, status, rc, detail, skipped_reason=None):
    """组装一条 check 契约对象（字段集合与方案/工单约定一致）。"""
    if status not in VALID_STATUSES:  # pragma: no cover - 内部防御
        raise ValueError("非法门禁状态：%s" % status)
    return {
        "name": name,
        "status": status,
        "rc": rc,
        "detail": _short(detail),
        "skipped_reason": skipped_reason,
    }


def _skip(name, tool_rel, reason):
    """显式 SKIP（skipped_reason 必须非空：可见的 fail-open，禁止静默）。"""
    detail = "SKIP：%s（工具=%s）" % (reason, tool_rel)
    return _check(name, STATUS_SKIP, None, detail, skipped_reason=reason), [], []


def _skip_missing_tool(name, tool_rel):
    reason = (
        "工具缺失：%s；owner=%s；翻转期限=%s；仅过渡态 fail-open（工具落地后必须立即翻转）"
        % (tool_rel, TOOL_OWNERS[name], FLIP_DEADLINE)
    )
    return _skip(name, tool_rel, reason)


def _exec_fail(name, tool_rel, detail, rc=None):
    """fail-closed：工具存在但执行异常/解析失败 → status=fail + errors[]。"""
    msg = "执行异常（fail-closed）：%s（工具=%s）" % (detail, tool_rel)
    errors = ["%s: %s" % (name, detail)]
    return _check(name, STATUS_FAIL, rc, msg), [], errors


def _changed_pages(root, changed):
    """changed 中真实存在的 portal 生产 HTML 页（删除页不要求补壳/审计）。"""
    pages = []
    for rel in changed:
        low = rel.lower()
        if not low.endswith((".html", ".htm")) or not low.startswith("portal/"):
            continue
        if low.startswith(PAGE_EXCLUDE_PREFIXES):
            continue
        if (Path(root) / rel).is_file():
            pages.append(rel)
    return pages


def _changed_ui_assets(changed):
    return [rel for rel in changed if rel in VISUAL_CHANGED_RELS]


# ---------------------------------------------------------------------------
# 门①：tokens 漂移（check_tokens_drift --json --root）
# ---------------------------------------------------------------------------
def gate_tokens(root, changed, ctx):
    name, tool_rel = "tokens_drift", TOOLS["tokens_drift"]
    if not (Path(root) / tool_rel).is_file():
        return _skip_missing_tool(name, tool_rel)
    res = ctx["runner"](root, tool_rel, ["--json", "--root", str(root)], ctx["timeout"])
    if res.error:
        return _exec_fail(name, tool_rel, res.error, rc=res.rc)
    if res.rc not in (0, 1):
        return _exec_fail(
            name, tool_rel,
            "非预期退出码 rc=%s（期望 0/1）；stderr=%s" % (res.rc, _first_line(res.stderr)),
            rc=res.rc,
        )
    payload = _load_json(res.stdout)
    if not isinstance(payload, dict) or "ok" not in payload:
        return _exec_fail(
            name, tool_rel,
            "JSON 解析失败或契约不符（rc=%s）；stderr=%s" % (res.rc, _first_line(res.stderr)),
            rc=res.rc,
        )
    ok = bool(payload.get("ok"))
    if (res.rc == 0) != ok:
        return _exec_fail(
            name, tool_rel,
            "rc=%s 与 JSON ok=%s 矛盾" % (res.rc, ok),
            rc=res.rc,
        )
    warnings = []
    for warn in payload.get("warnings") or []:
        if isinstance(warn, dict):
            warnings.append(
                "tokens 容忍缺失 %s（%s）" % (warn.get("path", "?"), _short(warn.get("reason", ""), 120))
            )
    summary = payload.get("summary") if isinstance(payload.get("summary"), dict) else {}
    if res.rc == 0:
        detail = (
            "tokens 单一真源一致：真源=%s；扫描 %s 个，漂移 0/缺失 0/多余副本 0"
            % (payload.get("canonical", "portal/static/tokens.css"), summary.get("scanned", "-"))
        )
        return _check(name, STATUS_PASS, 0, detail), warnings, []
    drift = payload.get("drift") or []
    missing = payload.get("missing") or []
    unexpected = payload.get("unexpected") or []
    bits = []
    if drift:
        bits.append("漂移=%s" % _join(drift))
    if missing:
        bits.append("缺失=%s" % _join(missing))
    if unexpected:
        bits.append("未声明副本=%s" % _join(unexpected))
    if not bits:
        bits.append("rc=1（工具未给出具体漂移项）")
    detail = "tokens 单一真源漂移（硬违规）：%s" % "；".join(bits)
    return _check(name, STATUS_FAIL, 1, detail), warnings, []


# ---------------------------------------------------------------------------
# 门②：页面清单（page_manifest --check --json --root）
# ---------------------------------------------------------------------------
def gate_manifest(root, changed, ctx):
    name, tool_rel = "page_manifest", TOOLS["page_manifest"]
    if not (Path(root) / tool_rel).is_file():
        return _skip_missing_tool(name, tool_rel)
    res = ctx["runner"](
        root, tool_rel, ["--check", "--json", "--root", str(root)], ctx["timeout"]
    )
    if res.error:
        return _exec_fail(name, tool_rel, res.error, rc=res.rc)
    if res.rc == 2:
        # manifest 缺失/解析失败：确定性 fail-closed（方案 §3.3），不解析 stdout
        tail = _first_line(res.stderr) or _first_line(res.stdout)
        return _check(
            name, STATUS_FAIL, 2,
            "页面清单缺失/解析失败（rc=2，fail-closed 硬失败）：%s" % (tail or "无 stderr 详情"),
        ), [], []
    if res.rc not in (0, 1):
        return _exec_fail(
            name, tool_rel,
            "非预期退出码 rc=%s（期望 0/1/2）；stderr=%s" % (res.rc, _first_line(res.stderr)),
            rc=res.rc,
        )
    payload = _load_json(res.stdout)
    if not isinstance(payload, dict) or "ok" not in payload:
        return _exec_fail(
            name, tool_rel,
            "JSON 解析失败或契约不符（rc=%s）；stderr=%s" % (res.rc, _first_line(res.stderr)),
            rc=res.rc,
        )
    ok = bool(payload.get("ok"))
    if (res.rc == 0) != ok:
        return _exec_fail(
            name, tool_rel,
            "rc=%s 与 JSON ok=%s 矛盾" % (res.rc, ok),
            rc=res.rc,
        )
    counts = payload.get("counts") if isinstance(payload.get("counts"), dict) else {}
    by_status = counts.get("by_status") if isinstance(counts.get("by_status"), dict) else {}
    pages_total = payload.get("pages_total", counts.get("total", "-"))
    head = "pages=%s active=%s legacy=%s review=%s" % (
        pages_total,
        by_status.get("active", "-"),
        by_status.get("legacy", "-"),
        by_status.get("review", "-"),
    )
    if res.rc == 0:
        return _check(name, STATUS_PASS, 0, "页面清单一致：%s" % head), [], []
    violations = [v for v in (payload.get("violations") or []) if isinstance(v, dict)]
    refs = ["%s(%s)" % (v.get("code", "?"), v.get("ref", "?")) for v in violations]
    detail = "页面清单不一致（硬违规）：%s；violations=%d 首条=%s" % (
        head, len(violations), _join(refs),
    )
    return _check(name, STATUS_FAIL, 1, detail), [], []


# ---------------------------------------------------------------------------
# 门③：页面壳（page_shell_gen --check --pages，changed-pages 模式）
# ---------------------------------------------------------------------------
def gate_shell(root, changed, ctx):
    name, tool_rel = "page_shell_gen", TOOLS["page_shell_gen"]
    if not (Path(root) / tool_rel).is_file():
        return _skip_missing_tool(name, tool_rel)
    pages = _changed_pages(root, changed)
    if not pages:
        reason = (
            "无 changed portal HTML 页：本门只按 changed-pages 模式校验（禁止 --all 全局阻断，"
            "存量缺失不追溯）；如需检查请传 --changed-files <页列表>"
        )
        return _skip(name, tool_rel, reason)
    res = ctx["runner"](
        root, tool_rel, ["--check", "--json", "--pages", *pages], ctx["timeout"]
    )
    if res.error:
        return _exec_fail(name, tool_rel, res.error, rc=res.rc)
    if res.rc not in (0, 1):
        return _exec_fail(
            name, tool_rel,
            "非预期退出码 rc=%s（期望 0/1）；stderr=%s" % (res.rc, _first_line(res.stderr)),
            rc=res.rc,
        )
    payload = _load_json(res.stdout)
    if not isinstance(payload, dict) or "ok" not in payload:
        return _exec_fail(
            name, tool_rel,
            "JSON 解析失败或契约不符（rc=%s）；stderr=%s" % (res.rc, _first_line(res.stderr)),
            rc=res.rc,
        )
    missing = payload.get("missing_files") or []
    duplicate_items = payload.get("duplicate_items") or []
    tool_errors = payload.get("errors") or []
    if res.rc == 0 and not missing and not duplicate_items and not tool_errors:
        detail = "页面壳 changed-pages 通过：%d 个 changed 页三件套齐全（targets=%s）" % (
            len(pages), payload.get("targets", len(pages)),
        )
        return _check(name, STATUS_PASS, 0, detail), [], []
    # 硬违规：缺壳 / 重复引用 / 工具 errors（rc0 但 JSON 有异常也按硬违规处理，防假绿）
    bits = ["targets=%s" % payload.get("targets", len(pages))]
    if missing:
        bits.append("缺资产=%s" % _join(missing))
    if duplicate_items:
        dup_txt = [
            "%s(%s x%s)" % (d.get("file", "?"), d.get("asset", "?"), d.get("count", "?"))
            for d in duplicate_items if isinstance(d, dict)
        ]
        bits.append("重复引用=%s" % _join(dup_txt))
    if tool_errors:
        err_txt = [
            "%s:%s" % (e.get("file", "?"), e.get("error", "?"))
            for e in tool_errors if isinstance(e, dict)
        ]
        bits.append("errors=%s" % _join(err_txt))
    detail = "页面壳缺失/重复（硬违规）：%s" % "；".join(bits)
    return _check(name, STATUS_FAIL, res.rc, detail), [], []


# ---------------------------------------------------------------------------
# 门④：ui_ux_audit warn 预算（changed 页，仅 warn 不阻断）
# ---------------------------------------------------------------------------
def gate_audit(root, changed, ctx):
    name, tool_rel = "ui_ux_audit", TOOLS["ui_ux_audit"]
    if not (Path(root) / tool_rel).is_file():
        return _skip_missing_tool(name, tool_rel)
    pages = _changed_pages(root, changed)
    if not pages:
        reason = (
            "无 changed portal HTML 页：warn 预算按 changed-pages 口径计算"
            "（全量模式不追溯存量页，避免存量债误报）"
        )
        return _skip(name, tool_rel, reason)
    res = ctx["runner"](root, tool_rel, [*pages, "--json"], ctx["timeout"])
    if res.error:
        return _exec_fail(name, tool_rel, res.error, rc=res.rc)
    if res.rc != 0:
        return _exec_fail(
            name, tool_rel,
            "非预期退出码 rc=%s（该工具只出报告，期望 rc=0）；stderr=%s"
            % (res.rc, _first_line(res.stderr)),
            rc=res.rc,
        )
    payload = _load_json(res.stdout)
    if not isinstance(payload, list):
        return _exec_fail(
            name, tool_rel,
            "JSON 解析失败或契约不符（期望 list，rc=0）；stderr=%s" % _first_line(res.stderr),
            rc=res.rc,
        )
    budget = int(ctx["warn_budget"])
    over, warnings, total_warn, max_warn = [], [], 0, 0
    for item in payload:
        if not isinstance(item, dict):
            return _exec_fail(name, tool_rel, "结果项不是对象：%r" % (item,), rc=res.rc)
        # ui_ux_audit 正常结果把路径放在 metrics.path（仅扫描失败时才有顶层 path）
        page_path = item.get("path") or (item.get("metrics") or {}).get("path") or "?"
        page_path = str(page_path).replace("\\", "/")
        if item.get("error"):
            warnings.append(
                "ui_ux_audit: %s 扫描失败（%s）" % (page_path, item.get("error"))
            )
            continue
        warn_n = int(item.get("warn") or 0)
        total_warn += warn_n
        max_warn = max(max_warn, warn_n)
        if warn_n > budget:
            over.append((page_path, warn_n))
    if over:
        over_txt = ["%s(warn=%d)" % (path, warn_n) for path, warn_n in over]
        warnings.extend(
            "ui_ux_audit: %s warn=%d 超预算 %d/页（仅 WARN 不阻断；可用 --warn-budget 或 %s 调整）"
            % (path, warn_n, budget, AUDIT_WARN_BUDGET_ENV)
            for path, warn_n in over
        )
        detail = "warn 预算超限（仅 WARN，不阻断）：%d/%d 页超预算 %d/页；%s" % (
            len(over), len(payload), budget, _join(over_txt),
        )
        return _check(name, STATUS_WARN, 0, detail), warnings, []
    detail = (
        "warn 预算通过（仅 warn 门）：%d 页合计 warn=%d，单页最大 warn=%d（预算 %d/页）"
        % (len(payload), total_warn, max_warn, budget)
    )
    return _check(name, STATUS_PASS, 0, detail), warnings, []


# ---------------------------------------------------------------------------
# 门⑤：视觉基线（ui_visual_gate --check，changed-only）
# ---------------------------------------------------------------------------
def gate_visual(root, changed, ctx):
    name, tool_rel = "ui_visual_gate", TOOLS["ui_visual_gate"]
    if not (Path(root) / tool_rel).is_file():
        return _skip_missing_tool(name, tool_rel)
    res = ctx["runner"](root, tool_rel, ["--check", "--json"], ctx["timeout"])
    if res.error:
        return _exec_fail(name, tool_rel, res.error, rc=res.rc)
    if res.rc not in (0, 1):
        return _exec_fail(
            name, tool_rel,
            "非预期退出码 rc=%s（期望 0/1）；stderr=%s" % (res.rc, _first_line(res.stderr)),
            rc=res.rc,
        )
    payload = _load_json(res.stdout)
    if not isinstance(payload, dict) or "ok" not in payload:
        return _exec_fail(
            name, tool_rel,
            "JSON 解析失败或契约不符（rc=%s）；stderr=%s" % (res.rc, _first_line(res.stderr)),
            rc=res.rc,
        )
    tool_ok = bool(payload.get("ok"))
    if (res.rc == 0) != tool_ok:
        return _exec_fail(
            name, tool_rel,
            "rc=%s 与 JSON ok=%s 矛盾" % (res.rc, tool_ok),
            rc=res.rc,
        )
    tool_warnings = [str(w) for w in (payload.get("warnings") or [])]
    changed_ui = _changed_ui_assets(changed)
    tool_changed = [str(x) for x in (payload.get("changed") or [])]
    effective_changed = changed_ui or tool_changed
    warnings = ["ui_visual_gate: %s" % w for w in tool_warnings]
    if tool_ok:
        detail = "视觉基线一致：UI Kit 资产 sha256 与基线 manifest 对齐（changed=%d）" % (
            len(effective_changed)
        )
        return _check(name, STATUS_PASS, 0, detail), [], []
    first = _join(tool_warnings, limit=2) if tool_warnings else "-"
    if effective_changed:
        detail = (
            "UI Kit 资产变更但视觉基线不一致（硬违规，changed-only）：%s；"
            "先运行 python tools/ui_visual_gate.py --update 后同批提交 manifest/截图"
            % first
        )
        return _check(name, STATUS_FAIL, res.rc, detail), warnings, []
    detail = (
        "视觉基线不一致但本次未改 UI Kit（changed-only：仅 WARN 不阻断）：%s；"
        "改 portal/static/ui/ui.css|ui.js|ui_kit.html 或基线截图时本门会转阻断" % first
    )
    return _check(name, STATUS_WARN, 0, detail), warnings, []


GATES = (
    ("tokens_drift", gate_tokens),
    ("page_manifest", gate_manifest),
    ("page_shell_gen", gate_shell),
    ("ui_ux_audit", gate_audit),
    ("ui_visual_gate", gate_visual),
)


def resolve_warn_budget(value=None, env=None):
    """预算解析：参数 > 环境变量 > 默认 3；非法值回退默认并发 WARN 到 stderr。"""
    if value is not None:
        if int(value) < 0:
            raise ValueError("--warn-budget 必须 >= 0（得到 %s）" % value)
        return int(value)
    raw = (os.environ if env is None else env).get(AUDIT_WARN_BUDGET_ENV)
    if raw is None or not str(raw).strip():
        return DEFAULT_AUDIT_WARN_BUDGET
    try:
        budget = int(str(raw).strip())
    except (TypeError, ValueError):
        print(
            "[ui-gate] WARN 环境变量 %s=%r 不是整数，回退默认 %d"
            % (AUDIT_WARN_BUDGET_ENV, raw, DEFAULT_AUDIT_WARN_BUDGET),
            file=sys.stderr,
        )
        return DEFAULT_AUDIT_WARN_BUDGET
    if budget < 0:
        print(
            "[ui-gate] WARN 环境变量 %s=%r 为负数，回退默认 %d"
            % (AUDIT_WARN_BUDGET_ENV, raw, DEFAULT_AUDIT_WARN_BUDGET),
            file=sys.stderr,
        )
        return DEFAULT_AUDIT_WARN_BUDGET
    return budget


def run_checks(root=None, changed_files=(), warn_budget=DEFAULT_AUDIT_WARN_BUDGET,
               runner=None, timeout=GATE_TIMEOUT):
    """聚合执行 5 门，返回统一 JSON 契约 dict（不抛业务异常）。"""
    root = Path(root).expanduser().resolve() if root is not None else REPO
    changed = normalize_changed(changed_files)
    runner = runner or _run_tool
    ctx = {"runner": runner, "warn_budget": int(warn_budget), "timeout": timeout}
    checks, warnings, errors = [], [], []
    root_problem = None if root.is_dir() else "根目录不存在或不是目录：%s" % root
    for name, gate in GATES:
        if root_problem is not None:
            entry, warn_list, err_list = _exec_fail(
                name, TOOLS[name], root_problem, rc=None
            )
        else:
            try:
                entry, warn_list, err_list = gate(root, changed, ctx)
            except Exception as exc:  # noqa: BLE001 - 聚合器自身异常也必须 fail-closed
                entry, warn_list, err_list = _exec_fail(
                    name, TOOLS[name],
                    "聚合器内部异常 %s: %s" % (type(exc).__name__, exc),
                )
        checks.append(entry)
        warnings.extend(warn_list)
        errors.extend(err_list)
    ok = not errors and all(c["status"] != STATUS_FAIL for c in checks)
    return {
        "ok": ok,
        "changed_files": changed,
        "checks": checks,
        "warnings": warnings,
        "errors": errors,
    }


_TAG = {
    STATUS_PASS: "PASS",
    STATUS_FAIL: "FAIL",
    STATUS_WARN: "WARN",
    STATUS_SKIP: "SKIP",
}


def render_human(payload):
    """人类可读摘要（--quiet 时不打印；JSON 模式不打印）。"""
    changed = payload.get("changed_files") or []
    mode = "changed-files（%d 个）" % len(changed) if changed else "全量（未提供 changed-files）"
    lines = [
        "[ui-gate] standalone UI 门禁聚合（不接合并链）：模式=%s；门=%d"
        % (mode, len(payload.get("checks") or []))
    ]
    for check in payload.get("checks") or []:
        tail = check.get("skipped_reason") if check["status"] == STATUS_SKIP else check["detail"]
        lines.append(
            "[ui-gate] %-4s %-16s %s" % (_TAG[check["status"]], check["name"], tail)
        )
    warnings = payload.get("warnings") or []
    for warn in warnings[:10]:
        lines.append("[ui-gate] WARN 提示：%s" % warn)
    if len(warnings) > 10:
        lines.append("[ui-gate] …其余 %d 条警告（用 --json 查看完整）" % (len(warnings) - 10))
    for error in payload.get("errors") or []:
        lines.append("[ui-gate] ERROR %s" % error)
    counts = {s: 0 for s in VALID_STATUSES}
    for check in payload.get("checks") or []:
        counts[check["status"]] = counts.get(check["status"], 0) + 1
    lines.append(
        "[ui-gate] RESULT: %s（pass=%d fail=%d warn=%d skip=%d；errors=%d）"
        % (
            "PASS" if payload.get("ok") else "FAIL",
            counts[STATUS_PASS], counts[STATUS_FAIL], counts[STATUS_WARN],
            counts[STATUS_SKIP], len(payload.get("errors") or []),
        )
    )
    return "\n".join(lines)


def build_parser():
    parser = argparse.ArgumentParser(
        description="standalone UI 门禁聚合器：一次跑完 tokens/manifest/shell/audit/visual 五门"
    )
    parser.add_argument(
        "--check", action="store_true", required=True,
        help="执行聚合检查（必选；本工具不提供写/修复动作）",
    )
    parser.add_argument(
        "--changed-files", action="append", default=None, metavar="f1,f2",
        help="变更文件（逗号分隔，可重复；反斜杠自动归一）。不传=全量模式",
    )
    parser.add_argument("--json", action="store_true", help="输出机器可读 JSON（rc 语义不变）")
    parser.add_argument("--quiet", action="store_true", help="静默：不输出人类文本，只留退出码")
    parser.add_argument(
        "--warn-budget", type=int, default=None, metavar="N",
        help="ui_ux_audit 每页 warn 预算（默认 %d；env %s 可覆盖；仅 warn 不阻断）"
             % (DEFAULT_AUDIT_WARN_BUDGET, AUDIT_WARN_BUDGET_ENV),
    )
    parser.add_argument(
        "--root", default=None,
        help="被检查树根（默认本工具所在仓库/worktree；跨树证据/测试用，只读）",
    )
    return parser


def main(argv=None):
    parser = build_parser()
    # --check 为必选：缺失时 argparse 自行 rc=2
    args = parser.parse_args(argv)
    try:
        budget = resolve_warn_budget(args.warn_budget)
    except ValueError as exc:
        print("[ui-gate] 参数错误：%s" % exc, file=sys.stderr)
        return 2
    root = Path(args.root) if args.root else REPO
    payload = run_checks(root, args.changed_files or (), warn_budget=budget)
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    elif not args.quiet:
        print(render_human(payload))
    return 0 if payload.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
