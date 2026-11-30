# -*- coding: utf-8 -*-
"""tools/run_meeting_dispatch_daily.py 单测（t11 重写，t12 加防伪造护栏）。

锁住六类判据：

  1. 当天复盘缺失 → exit 3（红），日志「当天复盘缺失，可能是复盘生产者未跑」
  2. --allow-missing 显式放行 → exit 0（非工作日手动跑），日志留痕
  3. 补跑：7 天内最近一份未处理复盘；已处理过的不重跑；窗口有界
  4. **防伪造**：文件名是当天、内容自述日期是昨天 → exit 5 拒绝（2026-11-30 事故形态：
     把 review_20261129.md 拷贝成 review_20261130.md，一次 APPLY 会造出 4 张伪造卡）
  5. 自检：general 卡「已批未建单」= 异常 → exit 1；非 general → 不算异常
  6. 归因闸兜底 + dry-run 不写盘

**单向写禁**：本模块所有用例只通过 --review-dir 指向临时目录，并用 autouse fixture
对生产复盘目录 work/council 做「文件清单 + mtime + size」前后快照比对，任何写入都会让
整组测试失败。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

_TOOLS = os.path.join(os.environ.get("DSH_REPO", r"C:\项目\老田的AI助手"), "tools")
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)

import run_meeting_dispatch_daily as R  # noqa: E402

REAL_COUNCIL = Path(_TOOLS).resolve().parent / "work" / "council"


# --------------------------------------------------- 生产复盘目录「单向写禁」快照
def _snap(p: Path) -> dict:
    if not p.is_dir():
        return {}
    return {f.name: (f.stat().st_mtime_ns, f.stat().st_size)
            for f in sorted(p.iterdir()) if f.is_file()}


@pytest.fixture(autouse=True, scope="module")
def council_untouched():
    """整个模块跑完，生产复盘目录必须一个字节都没变。"""
    before = _snap(REAL_COUNCIL)
    yield
    after = _snap(REAL_COUNCIL)
    diff = {k: (before.get(k), after.get(k)) for k in set(before) | set(after)
            if before.get(k) != after.get(k)}
    assert not diff, "测试过程改动了生产复盘目录 work/council：%r" % diff


class _CP:
    def __init__(self, rc=0, out="", err=""):
        self.returncode = rc
        self.stdout = out
        self.stderr = err


def _mt_payload(rows):
    return json.dumps({"meeting_id": "REVIEW-20261130", "apply": True,
                       "made": rows, "skipped": []}, ensure_ascii=False, indent=1)


def _wire(monkeypatch, made_rows, card_rows=None, mt_rc=0):
    calls = []

    def fake_run(cmd, env_extra=None, timeout=900):
        calls.append({"cmd": list(cmd), "env": dict(env_extra or {})})
        if any("meeting_to_dispatch.py" in str(c) for c in cmd):
            return _CP(mt_rc, "完成 N 条\n" + _mt_payload(made_rows))
        if "--list" in cmd:
            return _CP(0, json.dumps(card_rows or [], ensure_ascii=False))
        return _CP(0, "")

    monkeypatch.setattr(R, "_run", fake_run)
    return calls


@pytest.fixture
def council(tmp_path):
    """临时复盘目录（唯一允许读写的地方）。"""
    d = tmp_path / "council"
    d.mkdir()
    return d


def _review_text(declared: str) -> str:
    y, mo, d = declared[:4], declared[4:6], declared[6:]
    return ("# 复盘 %s-%s-%s\n\n"
            "> 关羽晚会复盘 · 生成 %s-%s-%s 20:51 CST（测试夹具）\n"
            % (y, mo, d, y, mo, d))


def _mk(dir_path: Path, file_date: str, declared: str = "") -> Path:
    f = dir_path / ("review_%s.md" % file_date)
    f.write_text(_review_text(declared or file_date), encoding="utf-8")
    return f


def _argv(council: Path, date_str: str, *extra):
    return ["--date", date_str, "--review-dir", str(council)] + list(extra)


# ---------------------------------------------------------------- 1) 缺失 = 红
def test_missing_review_returns_3(tmp_path, council):
    log = tmp_path / "run.log"
    rc = R.main(_argv(council, "20261130", "--state", str(tmp_path / "st.json"),
                      "--log", str(log)))
    assert rc == 3
    text = log.read_text(encoding="utf-8")
    assert "当天复盘缺失，可能是复盘生产者未跑" in text
    assert "--allow-missing" in text


def test_bad_date_rejected(tmp_path, council):
    log = tmp_path / "run.log"
    assert R.main(["--date", "2026-11-30", "--review-dir", str(council), "--log", str(log),
                   "--state", str(tmp_path / "st.json")]) == 2
    assert R.main(["--date", "20260231", "--review-dir", str(council), "--log", str(log),
                   "--state", str(tmp_path / "st.json")]) == 2
    assert "参数错误" in log.read_text(encoding="utf-8")


# ------------------------------------------------------ 2) --allow-missing 放行
def test_allow_missing_returns_0(tmp_path, council):
    log = tmp_path / "run.log"
    rc = R.main(_argv(council, "20261130", "--allow-missing", "--log", str(log),
                      "--state", str(tmp_path / "st.json")))
    assert rc == 0
    text = log.read_text(encoding="utf-8")
    assert "当天复盘缺失" in text and "放行" in text


# ------------------------------------------------------------------- 3) 补跑
def test_catchup_uses_newest_unprocessed(tmp_path, council, monkeypatch):
    _mk(council, "20261127")
    _mk(council, "20261129")
    st = tmp_path / "st.json"
    st.write_text(json.dumps({"last_processed": "20261127"}), encoding="utf-8")
    calls = _wire(monkeypatch, [{"idx": 1, "tid": "D-X", "level": "L1", "approver": "A0",
                                 "approve": True, "dispatch": True}])
    log = tmp_path / "run.log"

    rc = R.main(_argv(council, "20261130", "--state", str(st), "--log", str(log)))

    assert rc == 0
    text = log.read_text(encoding="utf-8")
    assert "[catchup] 处理历史复盘 20261129" in text      # t38 起补跑的日志单独标注
    mt = [c for c in calls if any("meeting_to_dispatch.py" in str(x) for x in c["cmd"])]
    assert "review_20261129.md" in " ".join(mt[0]["cmd"])
    assert json.loads(st.read_text(encoding="utf-8"))["last_processed"] == "20261129"


def test_no_catchup_when_already_processed(tmp_path, council):
    _mk(council, "20261129")
    st = tmp_path / "st.json"
    st.write_text(json.dumps({"last_processed": "20261129"}), encoding="utf-8")
    log = tmp_path / "run.log"
    assert R.main(_argv(council, "20261130", "--state", str(st), "--log", str(log))) == 3


def test_catchup_window_is_bounded(tmp_path, council):
    _mk(council, "20261120")
    log = tmp_path / "run.log"
    assert R.main(_argv(council, "20261130", "--state", str(tmp_path / "st.json"),
                        "--log", str(log))) == 3


# --------------------------------------------------- 4) 防伪造：内容日期必须匹配
def test_stale_copy_is_rejected(tmp_path, council, monkeypatch):
    """事故形态：review_20261130.md 里装的是 11-29 的内容 → 必须拒绝。"""
    _mk(council, "20261130", declared="20261129")

    def boom(*a, **kw):   # 被拒时根本不该调子进程（否则已经建出伪造卡）
        raise AssertionError("内容日期不符也去调了子进程：%r" % (a,))

    monkeypatch.setattr(R, "_run", boom)
    log = tmp_path / "run.log"
    rc = R.main(_argv(council, "20261130", "--state", str(tmp_path / "st.json"),
                      "--log", str(log)))
    assert rc == 5
    text = log.read_text(encoding="utf-8")
    assert "复盘文件内容日期与请求日期不符，疑似测试拷贝误入" in text
    assert "文件内自述=20261129" in text and "请求=20261130" in text


def test_matching_content_date_passes(tmp_path, council, monkeypatch):
    _mk(council, "20261130")
    calls = _wire(monkeypatch, [{"idx": 1, "tid": "D-OK", "level": "L1", "approver": "A0",
                                 "approve": True, "dispatch": True}])
    log = tmp_path / "run.log"
    rc = R.main(_argv(council, "20261130", "--state", str(tmp_path / "st.json"),
                      "--log", str(log)))
    assert rc == 0
    assert "内容日期校验通过" in log.read_text(encoding="utf-8")
    assert [c for c in calls if any("meeting_to_dispatch.py" in str(x) for x in c["cmd"])]


def test_content_without_date_is_rejected(tmp_path, council):
    (council / "review_20261130.md").write_text("## 没有日期头的复盘\n| 动作 |\n",
                                                encoding="utf-8")
    log = tmp_path / "run.log"
    assert R.main(_argv(council, "20261130", "--state", str(tmp_path / "st.json"),
                        "--log", str(log))) == 5
    assert "没有自述日期" in log.read_text(encoding="utf-8")


def test_skip_date_check_allows_mismatch(tmp_path, council, monkeypatch):
    """人工救急开关：显式 --skip-date-check 才放行，并在日志留痕。"""
    _mk(council, "20261130", declared="20261129")
    _wire(monkeypatch, [{"idx": 1, "tid": "D-SK", "level": "L1", "approver": "A0",
                         "approve": True, "dispatch": True}])
    log = tmp_path / "run.log"
    rc = R.main(_argv(council, "20261130", "--skip-date-check",
                      "--state", str(tmp_path / "st.json"), "--log", str(log)))
    assert rc == 0
    assert "已显式 --skip-date-check" in log.read_text(encoding="utf-8")


@pytest.mark.parametrize("head,expect", [
    ("# 复盘 2026-11-29\n", "20261129"),
    ("# 复盘 2026-11-29\n\n> 关羽晚会复盘 · 生成 2026-11-29 20:51 CST\n", "20261129"),
    ("> 关羽（研太学）晚会复盘 · 2026-11-28 20:45 CST 实测\n", "20261128"),
    ("# 复盘\n\n日期 20261201 手动补记\n", "20261201"),
    ("## 没有日期\n", ""),
    ("", ""),
])
def test_extract_declared_date(head, expect):
    assert R.extract_declared_date(head) == expect


# ------------------------------------------------------------- 5) 自检（不补单）
def test_selftest_flags_general_approved_not_dispatched(tmp_path, council, monkeypatch):
    _mk(council, "20261130")
    _wire(monkeypatch,
          [{"idx": 1, "tid": "D-T-001", "level": "L1", "approver": "A0",
            "approve": True, "dispatch": False}],
          [{"tid": "D-T-001", "assignee": "guanyu", "project": "general"}])
    log = tmp_path / "run.log"
    rc = R.main(_argv(council, "20261130", "--state", str(tmp_path / "st.json"),
                      "--log", str(log)))
    assert rc == 1
    text = log.read_text(encoding="utf-8")
    assert "已批但未建单" in text and "自检失败" in text


def test_selftest_ignores_non_general(tmp_path, council, monkeypatch):
    _mk(council, "20261130")
    _wire(monkeypatch,
          [{"idx": 1, "tid": "D-T-002", "level": "L1", "approver": "A0",
            "approve": True, "dispatch": False}],
          [{"tid": "D-T-002", "assignee": "A0", "project": "portal"}])
    log = tmp_path / "run.log"
    assert R.main(_argv(council, "20261130", "--state", str(tmp_path / "st.json"),
                        "--log", str(log))) == 0
    assert "预期行为" in log.read_text(encoding="utf-8")


def test_selftest_ok_when_all_dispatched(tmp_path, council, monkeypatch):
    _mk(council, "20261130")
    _wire(monkeypatch,
          [{"idx": 1, "tid": "D-T-003", "level": "L1", "approver": "A0",
            "approve": True, "dispatch": True}])
    log = tmp_path / "run.log"
    assert R.main(_argv(council, "20261130", "--state", str(tmp_path / "st.json"),
                        "--log", str(log))) == 0
    assert "自检通过" in log.read_text(encoding="utf-8")


def test_state_not_recorded_on_failure(tmp_path, council, monkeypatch):
    _mk(council, "20261130")
    _wire(monkeypatch,
          [{"idx": 1, "tid": "D-T-004", "level": "L1", "approver": "A0",
            "approve": True, "dispatch": False}],
          [{"tid": "D-T-004", "assignee": "A0", "project": "general"}])
    st = tmp_path / "st.json"
    assert R.main(_argv(council, "20261130", "--state", str(st),
                        "--log", str(tmp_path / "run.log"))) == 1
    assert not st.exists() or "last_processed" not in json.loads(st.read_text(encoding="utf-8"))


def test_upstream_rc_propagates(tmp_path, council, monkeypatch):
    _mk(council, "20261130")
    _wire(monkeypatch, [], mt_rc=4)
    log = tmp_path / "run.log"
    assert R.main(_argv(council, "20261130", "--state", str(tmp_path / "st.json"),
                        "--log", str(log))) == 4
    assert "meeting_to_dispatch rc=4" in log.read_text(encoding="utf-8")


# ------------------------------------------------------------- 6) 归因闸兜底
def test_ensure_agent_env_fills_A0(monkeypatch):
    monkeypatch.delenv("AGENT_NAME", raising=False)
    monkeypatch.delenv("DEVTOOL_AGENT", raising=False)
    note = R.ensure_agent_env()
    assert os.environ["AGENT_NAME"] == "A0"
    assert "补" in note


def test_ensure_agent_env_inherits(monkeypatch):
    monkeypatch.setenv("AGENT_NAME", "GUANYU")
    assert "继承" in R.ensure_agent_env()
    assert os.environ["AGENT_NAME"] == "GUANYU"


def test_ensure_agent_env_uses_devtool_alias(monkeypatch):
    """DEVTOOL_AGENT 也算已给（devtask 两者取其一即可）。"""
    monkeypatch.delenv("AGENT_NAME", raising=False)
    monkeypatch.setenv("DEVTOOL_AGENT", "A0")
    assert "继承" in R.ensure_agent_env()
    assert "AGENT_NAME" not in os.environ


# ------------------------------------------------------------------- 7) dry-run
def test_dry_run_never_applies(tmp_path, council, monkeypatch):
    _mk(council, "20261130")
    calls = _wire(monkeypatch, [])
    log = tmp_path / "run.log"
    assert R.main(_argv(council, "20261130", "--dry", "--state", str(tmp_path / "st.json"),
                        "--log", str(log))) == 0
    mt = [c for c in calls if any("meeting_to_dispatch.py" in str(x) for x in c["cmd"])]
    assert mt and "--apply" not in mt[0]["cmd"]
    assert "DRY-RUN 结束" in log.read_text(encoding="utf-8")


# --------------------------------------------------- 8) 目录隔离（不碰生产目录）
def test_review_dir_default_is_production():
    assert R.DEFAULT_REVIEW_DIR == REAL_COUNCIL
    assert R.review_path_for("20261130").parent == REAL_COUNCIL


def test_test_dir_is_isolated(council):
    """--review-dir 生效：路径落在临时目录，不在 work/council。"""
    p = R.review_path_for("20261130", council)
    assert p.parent == council
    assert p.parent != REAL_COUNCIL


# ------------------------------------------------- 9) --code-cards 透传（t25）
def _meeting_cmd(calls):
    return [c for c in calls if any("meeting_to_dispatch.py" in str(x) for x in c["cmd"])][0]["cmd"]


def test_code_cards_off_by_default(tmp_path, council, monkeypatch):
    """未给 --code-cards → 传给 meeting_to_dispatch 的 argv 不含它（行为与旧版一字不差）。"""
    _mk(council, "20261130")
    calls = _wire(monkeypatch, [])
    log = tmp_path / "run.log"
    assert R.main(_argv(council, "20261130", "--state", str(tmp_path / "st.json"),
                        "--log", str(log))) == 0
    assert "--code-cards" not in _meeting_cmd(calls)
    assert "[mode] code-cards=off" in log.read_text(encoding="utf-8")


def test_code_cards_passthrough(tmp_path, council, monkeypatch):
    """给了 --code-cards → argv 含它，日志写 on。"""
    _mk(council, "20261130")
    calls = _wire(monkeypatch, [])
    log = tmp_path / "run.log"
    assert R.main(_argv(council, "20261130", "--code-cards",
                        "--state", str(tmp_path / "st.json"), "--log", str(log))) == 0
    cmd = _meeting_cmd(calls)
    assert "--code-cards" in cmd
    assert "--apply" in cmd          # 只加了开关，真派行为不变
    assert "[mode] code-cards=on" in log.read_text(encoding="utf-8")


def test_code_cards_mode_logged_even_when_review_missing(tmp_path, council):
    """复盘缺失 exit 3 时，[mode] 那行也必须在——否则看不出当晚是什么模式。"""
    log = tmp_path / "run.log"
    rc = R.main(_argv(council, "20261130", "--code-cards", "--state", str(tmp_path / "st.json"),
                      "--log", str(log)))
    assert rc == 3
    assert "[mode] code-cards=on" in log.read_text(encoding="utf-8")


# --------------------------------------------- 10) 注册器 dry-run 的开关可见性
PS_EXE = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
REG_PS1 = Path(_TOOLS) / "register_meeting_dispatch_1750.ps1"


def _reg_dry_run(*extra):
    """跑注册器 dry-run，返回 (rc, 参数行)。UTF-8 输出编码由 -Command 先设好。"""
    if not PS_EXE.is_file() or not REG_PS1.is_file():
        pytest.skip("无 powershell.exe 或注册器不存在")
    tail = " ".join(extra)
    cmd = [str(PS_EXE), "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command",
           "[Console]::OutputEncoding=[System.Text.Encoding]::UTF8; & '%s' %s" % (REG_PS1, tail)]
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                       errors="replace", stdin=subprocess.DEVNULL, timeout=180)
    line = ""
    for l in (r.stdout or "").splitlines():
        if "参数" in l and ":" in l:
            line = l.split(":", 1)[1].strip()
            break
    return r.returncode, line


def test_register_dry_run_without_code_cards():
    rc, args = _reg_dry_run()
    assert rc == 0
    assert args.endswith("run_meeting_dispatch_daily.py\"")   # 到脚本路径为止
    assert "--code-cards" not in args


def test_register_dry_run_with_code_cards():
    rc, args = _reg_dry_run("-CodeCards")
    assert rc == 0
    assert args.endswith("--code-cards")


# ======================================================================
# 11) 当日窗口（2026-12-01 t38：修「半夜补跑必然假红」）
#     判据：现在 < 当日计划触发时刻时，当天复盘物理上不可能存在 → 缺文件不是故障（exit 0）；
#           已到/过了窗口才 exit 3。显式 --date / --review 不做窗口判断。
# ======================================================================
def _freeze(monkeypatch, hhmm: str, date: str = "20261201"):
    dt = datetime.strptime(date + " " + hhmm, "%Y%m%d %H:%M").replace(tzinfo=R.BEIJING)
    monkeypatch.setattr(R, "now_bj", lambda: dt)
    return dt


def _argv_now(council: Path, tmp_path: Path, *extra):
    """不带 --date：让「今天」由冻结时钟决定，窗口判断才会生效。"""
    return ["--review-dir", str(council), "--state", str(tmp_path / "st.json"),
            "--log", str(tmp_path / "run.log")] + list(extra)


def test_before_window_missing_is_green(tmp_path, council, monkeypatch):
    """凌晨 03:19 补跑、当天复盘不可能存在、也无历史可补 → exit 0（不再假红）。"""
    _freeze(monkeypatch, "03:19")
    rc = R.main(_argv_now(council, tmp_path))
    assert rc == 0
    text = (tmp_path / "run.log").read_text(encoding="utf-8")
    assert "未到当日窗口（现在 03:19 < 21:10）" in text
    assert "退出 0" in text


def test_after_window_missing_is_red(tmp_path, council, monkeypatch):
    """22:00 仍未产出 → 真故障，exit 3 必须保留。"""
    _freeze(monkeypatch, "22:00")
    assert R.main(_argv_now(council, tmp_path)) == 3
    assert "当天复盘缺失，可能是复盘生产者未跑" in (tmp_path / "run.log").read_text(encoding="utf-8")


@pytest.mark.parametrize("hhmm,expect", [("21:09", 0), ("21:10", 3), ("21:11", 3)])
def test_window_boundary(tmp_path, council, monkeypatch, hhmm, expect):
    """21:10 整算「已到窗口」（>=），21:09 仍算未到。"""
    _freeze(monkeypatch, hhmm)
    assert R.main(_argv_now(council, tmp_path)) == expect


def test_before_window_catchup_history(tmp_path, council, monkeypatch):
    """凌晨补跑时若回看 7 天有未处理复盘 → 处理它，并在日志里标 [catchup] + 当日窗口未到。"""
    _freeze(monkeypatch, "03:19")
    _mk(council, "20261130")
    _wire(monkeypatch, [{"idx": 1, "tid": "D-C1", "level": "L1", "approver": "A0",
                         "approve": True, "dispatch": True}])
    rc = R.main(_argv_now(council, tmp_path))
    assert rc == 0
    text = (tmp_path / "run.log").read_text(encoding="utf-8")
    assert "[catchup] 处理历史复盘 20261130（当日窗口未到" in text
    assert "20261201" in text            # 请求日期仍是今天
    assert json.loads((tmp_path / "st.json").read_text(encoding="utf-8"))["last_processed"] == "20261130"


def test_after_window_today_exists_processed(tmp_path, council, monkeypatch):
    """22:00 + 当天复盘在 → 正常处理（回归）。"""
    _freeze(monkeypatch, "22:00")
    _mk(council, "20261201")
    _wire(monkeypatch, [{"idx": 1, "tid": "D-T1", "level": "L1", "approver": "A0",
                         "approve": True, "dispatch": True}])
    assert R.main(_argv_now(council, tmp_path)) == 0
    text = (tmp_path / "run.log").read_text(encoding="utf-8")
    assert "内容日期校验通过" in text and "已到窗口" in text


def test_allow_missing_unchanged(tmp_path, council, monkeypatch):
    """--allow-missing 行为不变：未到窗口也照样放行。"""
    _freeze(monkeypatch, "03:19")
    assert R.main(_argv_now(council, tmp_path, "--allow-missing")) == 0
    text = (tmp_path / "run.log").read_text(encoding="utf-8")
    assert "--allow-missing" in text and "放行" in text


def test_explicit_date_ignores_window(tmp_path, council, monkeypatch):
    """显式 --date 时不看窗口：人工补跑某天缺文件，仍按原逻辑 exit 3。

    取舍：人工指定日期意味着「我认为这份文件现在就该在」，那时用「今天几点」去判断
    只会把问题掩盖掉；宁可红，让人知道补跑没跑成。
    """
    _freeze(monkeypatch, "03:19")
    rc = R.main(["--date", "20261130", "--review-dir", str(council),
                 "--state", str(tmp_path / "st.json"), "--log", str(tmp_path / "run.log")])
    assert rc == 3
    text = (tmp_path / "run.log").read_text(encoding="utf-8")
    assert "不做窗口判断" in text
    assert "未到当日窗口" not in text


def test_window_override_by_arg(tmp_path, council, monkeypatch):
    """--window-hhmm 覆盖常量：06:00 跑、窗口设 05:00 → 视为已到窗口 → exit 3。"""
    _freeze(monkeypatch, "06:00")
    assert R.main(_argv_now(council, tmp_path, "--window-hhmm", "05:00")) == 3
    assert "窗口=05:00" in (tmp_path / "run.log").read_text(encoding="utf-8")


def test_bad_window_hhmm_rejected(tmp_path, council, monkeypatch):
    _freeze(monkeypatch, "06:00")
    assert R.main(_argv_now(council, tmp_path, "--window-hhmm", "25:99")) == 2
    assert "参数错误：--window-hhmm" in (tmp_path / "run.log").read_text(encoding="utf-8")


def test_window_constant_and_env(monkeypatch):
    """常量缺省 21:10，可被 MEETING_DISPATCH_SCHEDULED 覆盖（模块重载后生效）。"""
    assert R.SCHEDULED_HHMM == "21:10" or R.SCHEDULED_HHMM.count(":") == 1
    assert R.parse_hhmm("21:10").hour == 21 and R.parse_hhmm("21:10").minute == 10
    assert R.window_reached(datetime(2026, 12, 1, 21, 10, tzinfo=R.BEIJING), "21:10") is True
    assert R.window_reached(datetime(2026, 12, 1, 21, 9, tzinfo=R.BEIJING), "21:10") is False
