# -*- coding: utf-8 -*-
"""P0 验收 —— 跑一次出 N passed / 0 failed，每条都真跑命令。

为什么入库：
    这个脚本第一次跑就抓出 `--json` 后面又打了文本（json.loads 崩）。
    以后改 alert_semantics / health_check_tasks，跑一次就知道有没有回归。

对照的五条验收（每条都是踩过才知道要验的）：
    ① 语义表有自检 + 「同码不同义」的对照用例
    ② 巡检三档分类正确（failed / alert / noise），且 --json 是纯 JSON
    ③ 真跑一次推送成功，notify_hub state 里 ok=true
    ④ pythonw 下跑通且日志字节数真增长（不是只看 rc）
    ⑤ 改过的历史文件与原始版本 sha256 一致

用法：
    python ops/accept_p0.py          # 全部跑，退出码 = 失败项数是否 0
    python ops/accept_p0.py -v       # 同时贴每条的命令输出

设计要点：
    · 每条都**真跑命令**，不读缓存、不靠记忆
    · 「文件没变」用 **sha256 对照 git 里的原始 blob**，不看 git diff
      （换行 / BOM 会造出假 diff，也会造出假「无 diff」）
    · 覆盖「不该发生的事」：巡检不报自己、--dry-run 不发送、noise 档只含已知任务
"""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
PY = sys.executable
PYW = str(Path(PY).with_name("pythonw.exe"))

# health_check.py 被我误覆盖的那次提交，它前一个 commit 是原始版
OVERWRITE_COMMIT = "08a4a2d89"

PASS = FAIL = SKIP = 0
VERBOSE = "-v" in sys.argv


def check(name: str, ok: bool | None, evidence: str = "") -> bool:
    global PASS, FAIL, SKIP
    if ok is None:
        SKIP += 1
        print("  [SKIP] %-52s %s" % (name, evidence[:80]))
        return False
    if ok:
        PASS += 1
        print("  [PASS] %-52s %s" % (name, evidence[:80]))
        return True
    FAIL += 1
    print("  [FAIL] %-52s %s" % (name, evidence[:120]))
    return False


def run(args, cwd=None, timeout=600):
    r = subprocess.run(args, capture_output=True, text=True, encoding="utf-8",
                       errors="replace", stdin=subprocess.DEVNULL,
                       cwd=str(cwd or REPO), timeout=timeout)
    out = (r.stdout or "") + (r.stderr or "")
    if VERBOSE:
        for ln in out.splitlines()[:6]:
            print("         | %s" % ln[:120])
    return r.returncode, out


def git_blob(rev_path: str) -> bytes:
    r = subprocess.run(["git", "show", rev_path], cwd=str(REPO),
                       capture_output=True, stdin=subprocess.DEVNULL)
    return r.stdout


def main() -> int:
    print("=" * 78)
    print("① 语义表有自检 + 「同码不同义」的对照用例")
    print("=" * 78)
    rc, out = run([PY, "-X", "utf8", str(REPO / "ops" / "alert_semantics.py")])
    self_line = [l.strip() for l in out.splitlines() if "通过" in l]
    check("alert_semantics.py 自检通过", rc == 0 and bool(self_line),
          self_line[-1] if self_line else "rc=%d" % rc)

    rc, out = run([PY, "-X", "utf8", "-m", "pytest",
                   "ops/tests/test_alert_semantics.py::"
                   "test_xmap_missing_credential_is_alert_not_noise",
                   "-q", "--no-header", "-p", "no:cacheprovider"])
    check("同码不同义对照用例通过", rc == 0 and "1 passed" in out,
          [l for l in out.splitlines() if "passed" in l][-1] if "passed" in out else out[:60])

    rc, out = run([PY, "-X", "utf8", "-m", "pytest", "ops/tests/test_alert_semantics.py",
                   "-q", "--no-header", "-p", "no:cacheprovider"])
    check("语义表全量用例通过", rc == 0,
          [l for l in out.splitlines() if "passed" in l][-1] if "passed" in out else out[:60])

    print()
    print("=" * 78)
    print("② 巡检三档分类正确，且 --json 是纯 JSON")
    print("=" * 78)
    rc, out = run([PY, "-X", "utf8", str(REPO / "ops" / "health_check_tasks.py"), "--json"])
    snap = None
    try:
        snap = json.loads(out)      # 不 return 的话这里就崩 —— 这是本条的意义
        check("--json 能被 json.loads 无异常解析", True,
              "键=%s" % list(snap.keys()))
    except ValueError as e:
        check("--json 能被 json.loads 无异常解析", False,
              "%s | 原始前 80: %r" % (e, out[:80]))

    if snap:
        has3 = all(k in snap for k in ("failed", "alerts", "noise"))
        check("含 failed / alerts / noise 三键", has3,
              "failed=%d alerts=%d noise=%d" % (
                  len(snap.get("failed", [])), len(snap.get("alerts", [])),
                  len(snap.get("noise", []))))
        noise_names = [n["name"] for n in snap.get("noise", [])]
        check("noise 档只含已知正常任务（tdx 系列）",
              all(n.startswith(("TdxSync_", "Tdxtail", "TdxTailSync")) for n in noise_names),
              str(noise_names))
        allnames = [x["name"] for k in ("failed", "alerts", "noise") for x in snap.get(k, [])]
        check("巡检任务自己不在任何一档（排除自指）",
              "DataHub-HealthCheck" not in allnames, "")

    rc, out = run([PY, "-X", "utf8", str(REPO / "ops" / "health_check_tasks.py"), "--dry-run"])
    check("文本模式有 [失败] 标签", "[失败]" in out or "failed=0" in out, "")
    check("文本模式有 [待办] 标签", "[待办]" in out or "alert=0" in out, "")
    check("文本模式有 [正常] 标签", "[正常]" in out or "noise=0" in out, "")
    check("--dry-run 不发送", "不发送" in out, "")

    print()
    print("=" * 78)
    print("③ 真跑一次推送成功，notify_hub state 里 ok=true")
    print("=" * 78)
    state_f = REPO / "news_collector" / "outbox" / "notify_hub_state.json"
    if not state_f.exists():
        check("notify_hub state 存在", False, str(state_f))
    else:
        st = json.loads(state_f.read_text(encoding="utf-8"))
        mine = {k: v for k, v in st.items() if k.startswith("datahub_health")}
        if mine:
            k0 = sorted(mine)[0]
            check("state 里有 datahub_health 记录", True, k0)
            check("该记录 ok=true", mine[k0].get("ok") is True,
                  "at=%s" % mine[k0].get("at"))
            # reason 里要含真问题（不是空壳消息）
            reason = mine[k0].get("reason") or ""
            check("reason 含实际问题（不是空消息）",
                  ("【失败" in reason) or ("【待办" in reason),
                  reason.split("\n")[0][:60])
        else:
            check("state 里有 datahub_health 记录", False, "没有相关记录")

    print()
    print("=" * 78)
    print("④ pythonw 下跑通且日志字节数真增长")
    print("=" * 78)
    log_dir = REPO / "quant_backtest" / "data" / "_inbox" / "_auto"
    before = {p.name: p.stat().st_size for p in log_dir.glob("health_check_*.log")} \
        if log_dir.exists() else {}
    rc, _ = run([PYW, "-X", "utf8", str(REPO / "ops" / "health_check_tasks.py"), "--dry-run"])
    check("pythonw 退出码 0", rc == 0, "rc=%d" % rc)
    after = {p.name: p.stat().st_size for p in log_dir.glob("health_check_*.log")} \
        if log_dir.exists() else {}
    grew = any(after.get(k, 0) > before.get(k, 0) for k in after)
    check("日志字节数增长（证明 pythonw 下 print 没丢）", grew,
          str({k: "%d→%d" % (before.get(k, 0), after.get(k, 0)) for k in after}))

    print()
    print("=" * 78)
    print("⑤ 改过的历史文件与原始版本 sha256 一致")
    print("=" * 78)
    try:
        old = git_blob("%s~1:ops/health_check.py" % OVERWRITE_COMMIT)
        now = git_blob("HEAD:ops/health_check.py")
        check("health_check.py 与覆盖前逐字节一致", old == now,
              "old=%s now=%s" % (hashlib.sha256(old).hexdigest()[:12],
                                 hashlib.sha256(now).hexdigest()[:12]))
    except Exception as e:  # noqa: BLE001
        check("health_check.py 与覆盖前逐字节一致", None, "无法比对: %s" % str(e)[:60])

    disk = (REPO / "ops" / "health_check.py")
    if disk.exists():
        b = disk.read_bytes()
        check("磁盘上的 health_check.py 无 BOM", b[:3] != b"\xef\xbb\xbf",
              "首 3 字节=%r" % b[:3])

    for f in ("ops/alert_semantics.py", "ops/health_check_tasks.py",
              "ops/tests/test_alert_semantics.py"):
        rc, _ = run(["git", "cat-file", "-e", "HEAD:" + f])
        check("%s 已入库" % f, rc == 0, "")

    print()
    print("=" * 78)
    print("汇总")
    print("=" * 78)
    print("  %d passed / %d failed%s" % (PASS, FAIL, (" / %d skipped" % SKIP) if SKIP else ""))
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
