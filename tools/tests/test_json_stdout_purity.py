# -*- coding: utf-8 -*-
"""--json 工具 stdout 纯净性护栏（2026-12-01 t42）。

为什么有这条：一天内踩了两次同类坑 ——
  · t39 `dispatch_task.py` 把 `[warn] 工单含修改动词…` 打到 stdout → `--json` 变成
    「warn 行 + JSON」→ 下游 `json.loads` 失败 → 含修改动词的卡静默不建，rc 还是 0；
  · t40 `reconcile_dispatch_ledgers.py` 的 `log()` 把「对账完成…」追加在 JSON 之后 →
    `json.loads` 报 Extra data。
判据：**带 `--json` 的工具，stdout 必须整段能被 json 解析**（诊断/日志一律走 stderr）。

下面两组：
  PURE_CASES       已确认纯净的工具 + 只读调用方式 → 必须一直是纯 JSON
  KNOWN_POLLUTED   已确证会把非 JSON 行写到 stdout 的工具（复现已贴在 reason 里）→ xfail；
                   strict=True：哪天有人把它们修好了会变 XPASS 直接红，逼着来改成 PURE_CASES
其它工具没有列进来：它们缺少「不产生副作用」的调用方式（要 db/凭据/会写盘/会调模型），
硬跑会污染生产数据，因此交给人按 docs/audit/2026-12-01_stdout污染扫描_v1.md 里的清单逐条确认。
"""
from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(os.environ.get("DSH_REPO", r"C:\项目\老田的AI助手"))
PY = sys.executable

PURE_CASES = [
    ("tools/dispatch_task.py", ["--list", "--json"]),
    ("tools/agent_census.py", ["--json", "--top", "3"]),
    ("tools/reconcile_dispatch_ledgers.py", ["--json"]),
    ("tools/audit/check_link_relpath.py", ["--json", "--max-show", "1"]),
]

KNOWN_POLLUTED = [
    ("tools/meeting_to_dispatch.py",
     ["--review", "work/council/review_20261129.md", "--json"],
     "人工叙述（会议来源/解析到 N 条…）写在 stdout，JSON 追加在末尾 → json.loads 失败。"
     "其既有用例用 capsys.out 断言这些叙述行，改流必须同步改用例，本任务明令禁止改既有断言"),
    ("tools/grade_approvals.py",
     ["--desc", "补全判据：测试", "--json"],
     "定级说明行（L1 → 审批人 …）打在 stdout，JSON 在末尾 → json.loads 失败；同上受既有断言约束"),
]


def _run(rel: str, argv: list):
    return subprocess.run([PY, "-X", "utf8", str(REPO / rel)] + argv, cwd=str(REPO),
                          capture_output=True, text=True, encoding="utf-8", errors="replace",
                          stdin=subprocess.DEVNULL, timeout=900)


def _assert_pure(stdout: str, rel: str):
    dec = json.JSONDecoder()
    obj, end = dec.raw_decode(stdout.lstrip())
    rest = stdout.lstrip()[end:]
    assert rest.strip() == "", "%s：JSON 之后还有 %d 字符非空白输出：%r" % (
        rel, len(rest.strip()), rest.strip()[:120])
    assert obj is not None


@pytest.mark.parametrize("rel,argv", PURE_CASES, ids=[c[0] for c in PURE_CASES])
def test_stdout_is_pure_json(rel, argv):
    r = _run(rel, argv)
    assert r.returncode == 0, "%s rc=%d stderr=%s" % (rel, r.returncode, (r.stderr or "")[:300])
    _assert_pure(r.stdout, rel)


@pytest.mark.parametrize("rel,argv,why", KNOWN_POLLUTED,
                         ids=[c[0] for c in KNOWN_POLLUTED])
@pytest.mark.xfail(strict=True, reason="已确证污染（见用例 reason / 审计文档），待单独修")
def test_known_polluted_tools(rel, argv, why):
    r = _run(rel, argv)
    _assert_pure(r.stdout, rel)      # 修好之后这里会通过 → XPASS → strict 直接红


# ---- 已修项回归：崩溃信息必须走 stderr（check_link_relpath.py）----
def _load_module(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, str(path))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_check_link_relpath_crash_goes_to_stderr(monkeypatch, capsys):
    """崩溃信息不许进 stdout：--json 下 stdout 只允许有 JSON（t42 修的这条）。

    崩溃处理在 `if __name__ == "__main__":` 的 except 分支里，直接 import 调 main() 不会经过它，
    所以这里分两步验：
      ① 行为：main() 在 --json 下抛异常时，自己**一个字节都不往 stdout 写**；
      ② 结构：那段 except 的 print 必须带 file=sys.stderr（少了就等于把崩溃信息塞进 JSON 流）。
    """
    mod = _load_module(REPO / "tools" / "audit" / "check_link_relpath.py", "clr_t42")

    def boom(*a, **kw):
        raise RuntimeError("故意炸")

    monkeypatch.setattr(mod, "scan", boom)
    with pytest.raises(RuntimeError):
        mod.main(["--json"])
    out, _err = capsys.readouterr()
    assert out == "", "main() 在 --json 下抛异常时不许往 stdout 写：%r" % out[:120]

    src = (REPO / "tools" / "audit" / "check_link_relpath.py").read_text(encoding="utf-8")
    crash = [ln for ln in src.splitlines() if "LNK: CRASH" in ln and "print(" in ln]
    assert crash, "找不到 LNK: CRASH 的打印行（代码结构变了？请同步本用例）"
    assert "file=sys.stderr" in crash[0], "崩溃信息必须走 stderr：%s" % crash[0].strip()
