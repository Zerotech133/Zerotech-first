# -*- coding: utf-8 -*-
"""--json 的 stdout 只允许有 JSON（2026-12-01 t39）。

t31 给 propose() 加的 `[warn] …intent=modify…` 打到了 stdout，把
`dispatch_task.py --desc … --json` 的输出污染成 `[warn]…\n[…]`；
上游 meeting_to_dispatch._parse_propose_json 解析失败 → 卡片静默不建、rc 仍是 0。
影响面：动作含修改动词但没写反引号文件 → code_card_args 退回 report → 命中 warn → 丢卡。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys

import pytest

REPO = os.path.join(os.environ.get("DSH_REPO", r"C:\项目\老田的AI助手"))
TOOLS = os.path.join(REPO, "tools")
if TOOLS not in sys.path:
    sys.path.insert(0, TOOLS)

TOOL = os.path.join(TOOLS, "dispatch_task.py")


def run_tool(*args):
    return subprocess.run([sys.executable, "-X", "utf8", TOOL] + list(args),
                          cwd=REPO, capture_output=True, text=True, encoding="utf-8",
                          errors="replace", stdin=subprocess.DEVNULL)


# ---------------------------------------------------------------- 1 主锚点
def test_json_stdout_clean_when_intent_modify_report(tmp_path):
    q = tmp_path / "q.jsonl"
    r = run_tool("--desc", "修复某个逻辑", "--assignee", "GUANYU",
                 "--json", "--dry-run", "--queue", str(q))
    assert r.returncode == 0
    data = json.loads(r.stdout)          # 不抛异常 = stdout 纯 JSON
    assert isinstance(data, list) and data and data[0].get("tid"), data
    assert r.stdout.lstrip().startswith("["), "stdout 首个非空字符必须是 JSON 起点"
    assert "[warn]" in r.stderr, "warn 必须还在（只是改到 stderr）"
    assert "intent=modify" in r.stderr


# ---------------------------------------------------------------- 2 code 卡无 warn
def test_json_stdout_clean_for_code_card(tmp_path):
    q = tmp_path / "q.jsonl"
    r = run_tool("--desc", "修 tools/a.py 的一行", "--assignee", "GUANYU",
                 "--kind", "code", "--allowed-paths", "tools/a.py",
                 "--json", "--dry-run", "--queue", str(q))
    assert r.returncode == 0
    json.loads(r.stdout)
    assert "intent=modify" not in r.stdout


def test_report_with_paths_warn_on_stderr(tmp_path):
    q = tmp_path / "q.jsonl"
    r = run_tool("--desc", "写份说明", "--assignee", "GUANYU", "--kind", "report",
                 "--allowed-paths", "a.py", "--json", "--dry-run", "--queue", str(q))
    assert r.returncode == 0
    json.loads(r.stdout)
    assert "不使用 allowed_paths" in r.stderr


# ---------------------------------------------------------------- 3 会议预演不再假失败
def test_meeting_preview_no_fake_failure(tmp_path):
    q = tmp_path / "q.jsonl"
    r = subprocess.run([sys.executable, "-X", "utf8",
                        os.path.join(TOOLS, "meeting_to_dispatch.py"),
                        "--review", "work/council/review_20261129.md",
                        "--no-devtask", "--queue", str(q)],
                       cwd=REPO, capture_output=True, text=True, encoding="utf-8",
                       errors="replace", stdin=subprocess.DEVNULL)
    # 2026-12-01 t45：叙述行已从 stdout 改到 stderr（--json 的 stdout 只允许有 JSON）。
    # 合并两流：L75 的反向断言（不得出现"预演失败 rc=0"）因此变得更严，不是更松。
    out = r.stdout + r.stderr
    assert "预演失败 rc=0" not in out, out[:600]
    assert "拟 D-" in out, out[:600]


# ---------------------------------------------------------------- 4 解析护栏
def test_parse_propose_json_reports_raw_prefix(capsys):
    import meeting_to_dispatch as M

    class R:
        stdout = '[warn] 工单含修改动词 \'修\' 但声明为 report（intent=modify）\n[{"tid": "D-1"}]'
        stderr = ""
        returncode = 0

    assert M._parse_propose_json(R()) is None
    err = capsys.readouterr().err
    assert "JSON 解析失败" in err
    assert "[warn] 工单含修改动词" in err, "必须带原始输出前 200 字"
    assert M.LAST_PARSE_ERROR and "原始输出前 200 字" in M.LAST_PARSE_ERROR


def test_parse_propose_json_ok_has_no_error(capsys):
    import meeting_to_dispatch as M

    class R:
        stdout = json.dumps([{"tid": "D-1", "level": "L1"}], ensure_ascii=False)
        stderr = ""
        returncode = 0

    assert M._parse_propose_json(R()) == {"tid": "D-1", "level": "L1"}
    assert M.LAST_PARSE_ERROR == ""


# ---------------------------------------------------------------- 7 人读模式 warn 仍可见
def test_human_mode_still_shows_warn(tmp_path):
    q = tmp_path / "q.jsonl"
    r = run_tool("--desc", "修复某个逻辑", "--assignee", "GUANYU",
                 "--dry-run", "--queue", str(q))
    assert r.returncode == 0
    merged = (r.stdout or "") + (r.stderr or "")
    assert "[warn]" in merged and "intent=modify" in merged
    assert "入队 1 条" in r.stdout, "人读摘要仍在 stdout"


# ---------------------------------------------------------------- 5 锚点（真实用例在别处，这里再跑一遍同场景）
def test_real_review_dry_run_all_rows_preview(tmp_path):
    """真实复盘预演：4 行都应正常预演（不再有 rc=0 的假失败）。"""
    q = tmp_path / "q.jsonl"
    r = subprocess.run([sys.executable, "-X", "utf8",
                        os.path.join(TOOLS, "meeting_to_dispatch.py"),
                        "--review", "work/council/review_20261129.md",
                        "--queue", str(q)],
                       cwd=REPO, capture_output=True, text=True, encoding="utf-8",
                       errors="replace", stdin=subprocess.DEVNULL)
    assert "预演失败" not in r.stdout, r.stdout[:800]
