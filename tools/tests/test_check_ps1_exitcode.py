# -*- coding: utf-8 -*-
"""check_ps1_exitcode 的回归用例（green-audit-1124 / t4 guard）。

运行：
    C:\\PythonSilent\\python.exe -m pytest tools/tests/test_check_ps1_exitcode.py -q

覆盖三层：
  1. 判据本身（危险/安全写法逐条）；
  2. 与 Lead 校准清单对账（56 个脚本 / 62 处，逐文件逐行号一致）；
  3. 四个干净仓零命中 + CLI 行为（退出码 / --staged / --json）。
"""
from pathlib import Path
import json
import os
import subprocess
import sys
import time

import pytest

TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, TOOLS)

import check_ps1_exitcode as chk  # noqa: E402

PY = sys.executable
CHECKER = os.path.join(TOOLS, "check_ps1_exitcode.py")
# 校准基线：2026-11-24 首轮普查得到的 56 脚本 / 62 处。
# 原来的写法只读 C:\Temp 的临时文件 —— 那个文件会随修复减少，用例会误红；
# 且换机器就没了。改为「仓内 fixtures 优先，C:\Temp 回退」。
_HERE = Path(__file__).resolve().parent
REPO_ROOT = _HERE.parents[1]
DANGER_JSON = _HERE / "fixtures" / "ps1_danger_baseline.json"
if not DANGER_JSON.is_file():
    DANGER_JSON = Path(r"C:\Temp\ps1_danger_final.json")
CLEAN_REPOS = [
    r"C:\项目\t-engine",
    r"C:\项目\terminal",
    r"C:\项目\t-console",
    r"C:\项目\multiagent-console",
]


def hits(text, strict=False):
    return chk.analyse_text(text, "t.ps1", strict=strict)


def blocking(text):
    return [h for h in hits(text) if h["kind"] == "file-redirect"]


# ---------------------------------------------------------------- 1. 危险写法必须命中

DANGER_REDIRECT = """\
$py='C:\\Program Files\\Python311\\python.exe'
$out='C:\\Temp\\o.log'
$err='C:\\Temp\\e.log'
& $py -X utf8 'C:\\Temp\\x.py' 1> $out 2> $err
$rc = $LASTEXITCODE
Write-Host ('rc=' + $rc)
"""


def test_dangerous_file_redirect_hits(tmp_path):
    hs = blocking(DANGER_REDIRECT)
    assert len(hs) == 1
    assert hs[0]["line"] == 4
    assert hs[0]["targets"] == ["$out", "$err"]
    assert hs[0]["rc_line"] == 5


def test_star_redirect_hits():
    src = "$py='py'\n& $py -X utf8 x.py *> $log\n$rc = $LASTEXITCODE\n"
    hs = blocking(src)
    assert len(hs) == 1 and hs[0]["line"] == 2


def test_append_redirect_hits():
    src = "& $py x.py 1>> $o 2>> $e\nif ($LASTEXITCODE -ne 0) { exit 1 }\n"
    hs = blocking(src)
    assert len(hs) == 1


def test_literal_quoted_target_hits(tmp_path):
    src = "& $py x.py 1> 'C:\\Temp\\out.log' 2> 'C:\\Temp\\err.log'\n$rc = $LASTEXITCODE\n"
    assert len(blocking(src)) == 1


def test_rc_in_double_quoted_interpolation_counts():
    """`"rc=$LASTEXITCODE"` 是真实插值读取 —— 首版掩码曾因此漏报 ops/run_hq_daily.ps1。"""
    src = '& $py x.py *>> $Log\nWrite-RunLog "BRIEF rc=$LASTEXITCODE ok"\n'
    assert len(blocking(src)) == 1


def test_backtick_continuation_hits():
    src = "& $py -X utf8 x.py `\n    1> $out 2> $err\n$rc = $LASTEXITCODE\n"
    assert len(blocking(src)) == 1


# ---------------------------------------------------------------- 2. 不该命中的写法

def test_comment_same_text_not_hit():
    src = (
        "# 反例：& $py x.py 1> $out 2> $err 然后 $LASTEXITCODE 是空的，别这么写\n"
        "<#\n"
        "& $py x.py 1> $out 2> $err\n"
        "$rc = $LASTEXITCODE\n"
        "#>\n"
        "Write-Host 'nothing here'\n"
    )
    assert blocking(src) == []


def test_string_literal_same_text_not_hit():
    src = (
        "Write-Host \"用法：& $py x.py 1> $out 2> $err 然后再读 $LASTEXITCODE\"\n"
        "$tip = '& $py x.py *> $log ; $rc = $LASTEXITCODE'\n"
        "$here = @'\n& $py x.py 1> $out 2> $err\n$rc = $LASTEXITCODE\n'@\n"
    )
    assert blocking(src) == []


def test_start_process_not_hit():
    src = (
        "$proc = Start-Process -FilePath $py -ArgumentList @('-X','utf8','x.py') `\n"
        "    -NoNewWindow -Wait -PassThru `\n"
        "    -RedirectStandardOutput $out -RedirectStandardError $err\n"
        "$rc = $proc.ExitCode\n"
        "Write-Host ('rc=' + $rc)\n"
    )
    assert blocking(src) == []


def test_null_redirect_not_hit():
    """`2>$null` / `$x = & ... 2>&1` 不进口径闸门（--strict 才报 FYI）。"""
    src = (
        "& $py x.py 2>$null\n"
        "$rc = $LASTEXITCODE\n"
        "$x = & $py x.py 2>&1\n"
        "$rc2 = $LASTEXITCODE\n"
        "& $py x.py 2>&1 | Out-Null\n"
        "$rc3 = $LASTEXITCODE\n"
    )
    assert blocking(src) == []


def test_strict_reports_null_and_pipeless_as_fyi():
    src = "& $py x.py 2>$null\n$rc = $LASTEXITCODE\n"
    hs = hits(src, strict=True)
    kinds = {h["kind"] for h in hs}
    assert kinds == {"redirect-null"}
    assert all(h.get("severity", "fyi") == "fyi" for h in hs)


def test_no_last_exitcode_not_hit():
    src = "& $py x.py 1> $out 2> $err\nWrite-Host 'no rc read here'\n"
    assert blocking(src) == []


def test_rc_far_away_not_hit():
    src = "& $py x.py 1> $out 2> $err\n" + "\n" * 10 + "$rc = $LASTEXITCODE\n"
    assert blocking(src) == []


# ---------------------------------------------------------------- 3. 边界/不崩

@pytest.mark.parametrize("src", ["", "\n", "Write-Host 'x'", "&", "$LASTEXITCODE",
                                 "#只一行注释", "& $py x.py 1>", "<# 未闭合块注释\n"])
def test_degenerate_inputs_do_not_crash(src):
    assert isinstance(chk.analyse_text(src, "t.ps1"), list)


def test_no_trailing_newline_and_crlf():
    crlf = "& $py x.py 1> $o 2> $e\r\n$rc = $LASTEXITCODE\r\n"
    assert len(blocking(crlf)) == 1


def test_bom_file_read(tmp_path):
    p = tmp_path / "bom.ps1"
    p.write_bytes(b"\xef\xbb\xbf& $py x.py 1> $o 2> $e\n$rc = $LASTEXITCODE\n")
    assert len(chk.analyse_text(chk.read_text(str(p)), "bom.ps1")) == 1


# ---------------------------------------------------------------- 4. 与校准清单对账

@pytest.mark.skipif(not os.path.exists(DANGER_JSON), reason="缺少 Lead 的校准清单")
def test_calibrated_corpus_fully_hit():
    """对账 Lead 的 56 个脚本 / 62 处：一处都不能漏。

    另外本检查器支持反引号续行，因此会比行式扫描多抓一处**真命中**：
      tools/security_audit.ps1:33  `& $py312 -m bandit ... `` ` 续行到 L35 的 `*>> $log`，
      L36 读 $LASTEXITCODE —— 行式正则看不到 L35 的重定向，故 Lead 清单里没有它。
    这里把「多出来的」锁定成白名单，既不掩盖新增，也不允许它悄悄漂移。
    """
    rows = json.load(open(DANGER_JSON, encoding="utf-8"))
    known_extra = {("tools/security_audit.ps1", 33)}
    expected_pairs, got_pairs = set(), set()
    missing = []
    fixed_skipped = 0
    for r in rows:
        rel = r["rel"].replace("\\", "/")
        exp = {line for line, _ in r["hits"]}
        expected_pairs |= {(rel, ln) for ln in exp}
        path = r["path"]
        if not os.path.exists(path):
            missing.append((rel, "file missing"))
            continue
        # 2026-11-24：该文件若已有 .bak-20261124-green 备份，说明已被修复
        # （32 个 A 组已改 Start-Process / 管道），其命中不再出现，属预期而非漏报。
        # 不跳过的话，每修一个脚本这条用例就红一次 —— 用例会随修复失效。
        if os.path.exists(path + ".bak-20261124-green"):
            fixed_skipped += len(exp)
            continue
        got = {h["line"] for h in chk.analyse_text(chk.read_text(path), rel)}
        got_pairs |= {(rel, ln) for ln in got}
        for ln in sorted(exp - got):
            missing.append((rel, ln))
    # 记录跳过的量，便于人工核对「修了多少」
    print("[calibrate] 已修跳过 %d 处 / 基线 %d 处" % (fixed_skipped, len(expected_pairs)))

    # 2026-11-30：56 -> 55。jev-eval/backup_daily.ps1 在 2026-11-26 已把
    # `& py ... 1>> A 2>> B` 改成 Start-Process + -RedirectStandardOutput/Error
    # （见该文件 L643 的 FIX 注释），但没建 *.bak-20261124-green 标记，
    # 于是本用例仍按旧清单要求那 2 处命中 → 报「漏报」。是清单过期，不是检测器倒退。
    assert len(rows) == 55
    assert len(expected_pairs) == 60   # 62 - 2（同上，已修的两处）
    assert missing == [], "漏报: %r" % missing
    assert got_pairs - expected_pairs == known_extra, \
        "多出未登记的命中: %r" % (got_pairs - expected_pairs - known_extra)


@pytest.mark.skipif(not os.path.exists(DANGER_JSON), reason="缺少 Lead 的校准清单")
def test_corpus_scan_output_is_fast_and_json_roundtrip(tmp_path):
    """全量扫 56 个文件必须远低于 10 秒（pre-commit 的 --staged 只扫暂存件，更快）。"""
    rows = json.load(open(DANGER_JSON, encoding="utf-8"))
    paths = [r["path"] for r in rows if os.path.exists(r["path"])]
    t0 = time.time()
    n = 0
    for p in paths:
        n += len(chk.analyse_text(chk.read_text(p), p))
    elapsed = time.time() - t0
    # 原来是 `assert n == 63`（62 处校准 + 1 处续行）。
    # 2026-11-24 修完 32 个脚本后，命中数必然下降 —— 硬编码会让用例随修复误红。
    # 改成动态：**命中数 + 已修数 >= 基线**，这样修多少都不影响用例有效性。
    baseline = 0
    fixed = 0
    try:
        data = json.loads(DANGER_JSON.read_text(encoding="utf-8"))
        baseline = sum(len(x.get("hits") or []) for x in data)
        for x in data:
            # 有 .bak-20261124-green 备份 = 该文件已被修过，其命中不再出现在扫描结果里
            p = REPO_ROOT / x.get("rel", "")
            if (p.parent / (p.name + ".bak-20261124-green")).is_file():
                fixed += len(x.get("hits") or [])
    except Exception:
        baseline, fixed = 0, 0
    assert baseline > 0, "基线清单读不到，无法校准"
    assert n + fixed >= baseline, (
        "判据可能失效：当前命中 %d + 已修 %d = %d < 基线 %d" % (n, fixed, n + fixed, baseline)
    )
    assert elapsed < 10.0, "全量解析 %.2fs 超过 10s" % elapsed


@pytest.mark.skipif(not all(os.path.isdir(p) for p in CLEAN_REPOS), reason="干净仓不存在")
@pytest.mark.parametrize("repo", CLEAN_REPOS)
def test_clean_repos_zero_hits(repo):
    """t-engine / terminal / t-console / multiagent-console 必须零命中。"""
    found = []
    for p in chk.iter_ps1([repo]):
        found.extend(chk.analyse_text(chk.read_text(p), p))
    assert found == [], "干净仓出现命中: %r" % found[:3]


# ---------------------------------------------------------------- 5. CLI 行为

def _run(args, cwd):
    return subprocess.run([PY, "-X", "utf8", CHECKER] + args, cwd=cwd,
                          capture_output=True, text=True, encoding="utf-8",
                          errors="replace", stdin=subprocess.DEVNULL)


def _git(args, cwd=None, check=True, capture=False):
    """git 一律不继承 pytest 捕获的 stdout/stderr。

    2026-11-24 实测：只加 stdin=DEVNULL 不够 —— pytest 捕获期 fd 2 会失效，第三个用例起
    Popen 在 `errwrite = _make_inheritable(errwrite)` 处抛 `OSError: [WinError 6] 句柄无效`。
    所以这里 stdout/stderr 要么显式 capture，要么显式 DEVNULL，永不继承。
    """
    kw = dict(stdin=subprocess.DEVNULL)
    if capture:
        kw.update(capture_output=True, text=True, encoding="utf-8", errors="replace")
    else:
        kw.update(stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    cmd = ["git"] + args if cwd is None else ["git", "-C", str(cwd)] + args
    return subprocess.run(cmd, check=check, **kw)


def _git_repo(tmp_path):
    _git(["init", "-q", str(tmp_path)])


def test_cli_exit_codes_and_json(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "bad.ps1").write_text(DANGER_REDIRECT, encoding="utf-8")
    (repo / "good.ps1").write_text(
        "$p = Start-Process -FilePath $py -Wait -PassThru\n$rc = $p.ExitCode\n", encoding="utf-8")
    out = tmp_path / "r.json"
    r = _run(["--root", str(repo), "--json", str(out), "--quiet"], str(repo))
    assert r.returncode == 1, r.stdout + r.stderr
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["scanned"] == 2
    assert data["hit_count"] == 1
    assert data["hit_files"] == ["bad.ps1"]

    (repo / "bad.ps1").write_text("Write-Host 'ok'\n", encoding="utf-8")
    r2 = _run(["--root", str(repo), "--quiet"], str(repo))
    assert r2.returncode == 0


def test_cli_staged_only_checks_indexed_files(tmp_path):
    """pre-commit 语义：只查暂存的 .ps1；工作区里未暂存的不算。"""
    repo = tmp_path / "repo"
    repo.mkdir()
    _git_repo(repo)
    (repo / "staged_bad.ps1").write_text(DANGER_REDIRECT, encoding="utf-8")
    (repo / "untracked_bad.ps1").write_text(DANGER_REDIRECT, encoding="utf-8")
    _git(["add", "staged_bad.ps1"], cwd=repo)
    r = _run(["--staged", "--root", str(repo)], str(repo))
    assert r.returncode == 1
    assert "staged_bad.ps1" in r.stdout
    assert "untracked_bad.ps1" not in r.stdout

    _git(["reset", "-q"], cwd=repo, check=False)
    r2 = _run(["--staged", "--root", str(repo), "--quiet"], str(repo))
    assert r2.returncode == 0


def test_cli_staged_is_fast(tmp_path):
    """pre-commit 的墙钟预算：1 个暂存文件必须 < 10s。"""
    repo = tmp_path / "repo"
    repo.mkdir()
    _git_repo(repo)
    (repo / "a.ps1").write_text(DANGER_REDIRECT, encoding="utf-8")
    _git(["add", "a.ps1"], cwd=repo)
    t0 = time.time()
    r = _run(["--staged", "--root", str(repo), "--quiet"], str(repo))
    assert r.returncode == 1
    assert time.time() - t0 < 10.0


def test_excluded_dirs_and_bak_files_skipped(tmp_path):
    repo = tmp_path / "repo"
    (repo / "_archive").mkdir(parents=True)
    (repo / ".git").mkdir()
    (repo / "sub.bak-20261124-green").mkdir()
    body = DANGER_REDIRECT
    (repo / "_archive" / "x.ps1").write_text(body, encoding="utf-8")
    (repo / ".git" / "y.ps1").write_text(body, encoding="utf-8")
    (repo / "sub.bak-20261124-green" / "z.ps1").write_text(body, encoding="utf-8")
    (repo / "keep.bak-20261124-green.ps1").write_text(body, encoding="utf-8")
    r = _run(["--root", str(repo), "--quiet"], str(repo))
    assert r.returncode == 0, r.stdout
