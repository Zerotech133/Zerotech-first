# -*- coding: utf-8 -*-
"""测试失败基线工具 v0：跑核心套件、记录基线、对比上次（不修改测试）。

基线落 `agent_platform/data/test_baseline/latest.json` + `latest.md`。
已知 live-state/flaky 用例默认 deselect（清单可维护），避免把环境波动当回归。
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]          # 仓库根（tools/ 的上一级）
OUT = ROOT / "agent_platform" / "data" / "test_baseline"
REPO = ROOT

# 核心套件（与 QualityGate tests 检一致的近似集；可按需扩）
SUITES = [
    "agent_platform/tests",
]
# 已知 live-state/flaky（默认排除；与 ROADMAP v3 失败基线清单同步维护）
#
# 2026-11-21 t13 补注（captain 要求：每条写清「理由 + 出处 commit」）：
#   · 前 5 条由 164116f97「WO-INFRA-2WK-20261027 测试失败基线工具」引入，commit message 的原话
#     只有一句「deselect 5个 live-state flaky」——**没有逐条理由**，属建立基线时的批量排除；
#   · 第 6 条由 231a98925「WO-BASELINE-DIAG4-20261027」追加，带注释「单跑通过，全量顺序污染」。
#   · 2026-11-21 复测（同一套参数：-o addopts= -p no:cacheprovider --timeout=90）：
#       6 条 node-id 单独选中 → 6 passed；test_legion_command.py 单文件整跑 → 49 passed；
#       「legion_command + monday_drill / sign_tools / devtask_owner_domain」三组两两组合全过；
#       四文件 basket 连跑 2 次 + 并发跑 2 份 → 每次 121 passed。
#       **曾出现过 1 次「5 failed」的 basket，之后 4 次未复现**，未找到稳定的状态污染源，
#       因此不能据此断言「某条测试坏了」；这批更可能是低频 flaky。
#   · 撤出条件（沿用 tools/test_baseline.json 既有治理规则，不另立口径）：
#       「连续 7 轮（或 2 周）0 复现 → 移出基线」。单轮绿不足以撤。
DESELECT = [
    # 164116f97 引入；live-state（依赖真实 tasks.json 的 doing 清单，随任务移动而漂）
    "agent_platform/tests/test_legion_command.py::test_activity_mapping_covers_real_tasks",
    # 164116f97 引入；同上（前缀映射依赖真实数据，无 docstring）
    "agent_platform/tests/test_legion_command.py::test_activity_maps_known_prefixes",
    # 164116f97 引入；本应是纯 unit（超 512KB 请求体 → 400），当初归入 live-state 无记录。
    # 2026-11-21：隔离过、单文件整跑也过；只在那次未复现的 basket 里红过 → 疑似低频顺序相关
    "agent_platform/tests/test_legion_command.py::test_minutes_bad_length_rejected",
    # 164116f97 引入；在隔离副本上跑 CLI 比快照，历史上对并发/残留文件敏感
    "agent_platform/tests/test_monday_drill.py::test_read_only_no_side_effects",
    # 164116f97 引入；签名往返依赖本机密钥材料（无 docstring）
    "agent_platform/tests/test_sign_tools.py::test_sign_verify_roundtrip",
    # 231a98925 追加，原注释保留：单跑通过、全量顺序污染（2026-10-28 实测）
    "agent_platform/tests/test_devtask_owner_domain.py::TestIllegalOwnerDegraded::test_空owner判非法并降级",
]

_SUMMARY_RE = re.compile(
    r"(\d+) passed(?:, (\d+) skipped)?(?:, (\d+) failed)?(?:, (\d+) error)?")


def build_cmd(py: str, suites: list[str] | None = None,
              timeout: str = "90") -> list[str]:
    suites = suites or SUITES
    cmd = [py, "-m", "pytest", *suites, "-q", "-p", "no:cacheprovider",
           "-o", "addopts=", "--timeout=%s" % timeout]
    for d in DESELECT:
        cmd += ["--deselect", d]
    return cmd


def parse_summary(stdout: str) -> dict:
    """pytest 汇总行顺序不固定（如 "3 failed, 2204 passed"），逐项独立匹配。

    2026-11-21（captain 口径）：把「没跑但不算红」的几类也记下来——skipped / xfailed /
    deselected 与 failed 同属「分母的一部分」。否则 `failed=N` 的分母是多少没人知道。

    `collected` 是**计算值**（pytest 汇总行里没有这个数），故带 `collected_source="computed"`：
        collected = passed + failed + error + skipped + xfailed + xpassed + deselected
    将来 pytest 输出格式变了、或有人改了 DESELECT 条数，这个数会悄悄偏离真实收集数——
    留标记比留数字重要，读的人才知道它是推算出来的。
    """
    tail = stdout[-4000:]

    def _n(pat: str) -> int:
        m = re.search(pat, tail)
        return int(m.group(1)) if m else 0

    out = {"passed": _n(r"(\d+) passed"),
           "skipped": _n(r"(\d+) skipped"),
           "failed": _n(r"(\d+) failed"),
           "error": _n(r"(\d+) error"),
           "xfailed": _n(r"(\d+) xfailed"),
           "xpassed": _n(r"(\d+) xpassed"),
           "deselected": _n(r"(\d+) deselected")}
    out["collected"] = sum(out[k] for k in ("passed", "failed", "error", "skipped",
                                            "xfailed", "xpassed", "deselected"))
    out["collected_source"] = "computed"
    return out


def run_baseline(py: str | None = None, suites: list[str] | None = None,
                 out_dir: Path | None = None, runner=None,
                 timeout: str = "90") -> dict:
    py = py or sys.executable
    cmd = build_cmd(py, suites, timeout)
    fn = runner or subprocess.run
    started = dt.datetime.now().astimezone()
    r = fn(cmd, cwd=str(REPO), capture_output=True, text=True,
           encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL, timeout=1200)
    summary = parse_summary(getattr(r, "stdout", "") or "")
    rec = {"ok": getattr(r, "returncode", 1) == 0,
           "generated_at": started.isoformat(timespec="seconds"),
           "command": cmd, "returncode": getattr(r, "returncode", None),
           "summary": summary,
           "stdout_tail": (getattr(r, "stdout", "") or "")[-3000:],
           "failure_lines": [ln for ln in (getattr(r, "stdout", "") or "").splitlines()
                              if ln.startswith(("FAILED", "ERROR"))][-20:],
           "stderr_tail": (getattr(r, "stderr", "") or "")[-600:],
           "deselected": list(DESELECT)}
    out = Path(out_dir) if out_dir else OUT
    out.mkdir(parents=True, exist_ok=True)
    prev_path = out / "latest.json"
    prev = None
    if prev_path.exists():
        try:
            prev = json.loads(prev_path.read_text(encoding="utf-8"))
        except ValueError:
            prev = None
    rec["delta"] = _delta(prev, rec) if prev else None
    prev_path.write_text(json.dumps(rec, ensure_ascii=False, indent=1),
                         encoding="utf-8")
    md = ["# 测试失败基线", "",
          "- 时间：%s" % rec["generated_at"],
          "- 结果：passed=%s failed=%s error=%s" % (
              summary["passed"], summary["failed"], summary["error"]),
          "- 分母：skipped=%s xfailed=%s xpassed=%s deselected=%s → collected=%s（%s）" % (
              summary["skipped"], summary["xfailed"], summary["xpassed"],
              summary["deselected"], summary["collected"],
              summary["collected_source"]),
          "- 退出码：%s" % rec["returncode"]]
    if rec["delta"]:
        md.append("- 对比上次：%s" % json.dumps(rec["delta"], ensure_ascii=False))
    (out / "latest.md").write_text("\n".join(md), encoding="utf-8")
    return rec


def _delta(prev: dict, cur: dict) -> dict:
    ps = prev.get("summary") or {}
    cs = cur.get("summary") or {}
    return {k: (cs.get(k) - ps.get(k)) if isinstance(cs.get(k), int)
            and isinstance(ps.get(k), int) else None
            for k in ("passed", "failed", "error", "skipped", "xfailed",
                      "deselected", "collected")}


def collect_only(py: str | None = None, runner=None) -> dict:
    """testpaths 实测：仓库根 `pytest --collect-only -q` 收集数量。"""
    py = py or sys.executable
    cmd = [py, "-m", "pytest", "--collect-only", "-q", "-p",
           "no:cacheprovider", "-o", "addopts=",
           "--ignore=.worktrees", "--ignore=.venvs"]
    fn = runner or subprocess.run
    r = fn(cmd, cwd=str(REPO), capture_output=True, text=True,
           encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL, timeout=600)
    lines = (getattr(r, "stdout", "") or "").strip().splitlines()
    nodeids = [x for x in lines if "::" in x]
    return {"returncode": getattr(r, "returncode", None),
            "collected": len(nodeids),
            "sample": nodeids[:5],
            "note": "仅收集不执行；用于评估 testpaths 收口影响面"}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="测试失败基线")
    ap.add_argument("--run", action="store_true", help="实际跑核心套件")
    ap.add_argument("--collect", action="store_true", help="testpaths 实测")
    ap.add_argument("--timeout", default="90")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    if args.collect:
        rep = collect_only()
    elif args.run:
        rep = run_baseline(timeout=args.timeout)
    else:
        p = OUT / "latest.json"
        rep = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {
            "ok": False, "error": "no_baseline_yet"}
    print(json.dumps(rep, ensure_ascii=False, indent=1) if args.json
          else json.dumps(rep, ensure_ascii=False)[:1000])
    return 0 if rep.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
