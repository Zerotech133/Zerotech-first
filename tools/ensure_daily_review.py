# -*- coding: utf-8 -*-
"""ensure_daily_review —— 晚间复盘「缺失即重排」的外部看护（不碰 hermes 核心）。

为什么需要它（2026-11-30 事故）：
  关羽晚会复盘 `C2晚会·复盘·每日20:45` 因
  `RuntimeError: Hermes can't reach the model provider` 失败一次，当晚再无机会 →
  work/council/review_20261130.md 没产出 → 21:10 的 MeetingToDispatch-1750 拿空输入
  exit 3 → 整条派单链空转一天。
  hermes 自己有重试阶梯（cron/unreachable_retry.py），但它的瞬态错误分类器
  （cron/scheduler_preflight.py::_is_transient_provider_resolve_error）特征词表里没有
  Hermes 自己包装的那句文本，所以那条阶梯对这次错误不生效。老田批准 B 方案：
  **不改 hermes 源码**，做外部看护。

做法（源码实证的前提：cron/web_server_cron.py 注明 provider 每 tick 重读 jobs.json）：
  20:56 检查当天复盘是否产出；没产出就把 guanyu 的「复盘」job 的 next_run_at 推到
  now+60s、state 置回 scheduled、清掉 unreachable_retry（避免与内置阶梯打架）。
  其余字段一个不动 —— jobs.json 是该 profile 的真源，写坏一行可能连带打挂整个 cron。

安全闸（任一命中就只报告、不动文件）：
  enabled is False / state == "paused" / paused_reason 非空 → exit 4
  当日重试已达 --max-retries（默认 2）→ exit 5
  job 找不到 → exit 6

退出码：0 = 正常（noop / rearmed / dry-run）｜2 = 参数错｜4 = 安全闸｜5 = 重试上限
        ｜6 = job 不存在｜7 = jobs.json 读不了/不是合法 JSON｜8 = 写入失败
任何异常路径都保证**不留下半截文件**（临时文件 + os.replace 原子替换）。

用法：
  python -X utf8 tools/ensure_daily_review.py                  # dry-run（只报告）
  python -X utf8 tools/ensure_daily_review.py --apply           # 真重排
  python -X utf8 tools/ensure_daily_review.py --date 20261130 --apply
"""
from __future__ import annotations

import argparse
import io
import json
import os
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
BEIJING = timezone(timedelta(hours=8))
HERMES_HOME = Path(os.environ.get("HERMES_HOME") or (Path.home() / ".hermes"))
DEFAULT_LOG = Path(r"C:\Temp\ensure_daily_review.log")
DEFAULT_LOCK_ROOT = Path(r"C:\Temp")
JOB_NAME_PAT = "复盘"
REARM_DELAY_SEC = 60
# 与 hermes cron/constants.py 对齐（2026-12-01 实读）：
#   FIRE_CLAIM_TTL_SECONDS = 300，心跳 60s；
#   "A fire_claim younger than this is a live run (heartbeat cadence is 60 s)"。
# 只读、不写 —— 我们只是借这个字段判断"该 job 此刻是否正在执行"，绝不自己发心跳。
FIRE_CLAIM_TTL_SECONDS = 300


# ---------------------------------------------------------------- 基础设施
def now_bj() -> datetime:
    return datetime.now(BEIJING)


def _scheduled_time_today(job: dict, now: datetime):
    """从 job 的 cron 表达式算出「今天该跑的时刻」（本地时区）；算不出返回 None。

    为什么需要：没有这道闸，白天手动跑一次 --apply 就会把复盘提前几小时拉起
    （2026-12-01 17:37 演练实测确认：next_run_at 会从 20:45 被改成 17:38）。
    只支持本仓实际在用的 `M H * * *`（分 时 每天）；解析失败返回 None = 不加限制，
    让调用方按原有逻辑走，而不是因为解析不了就永久拒绝工作。
    """
    expr = ""
    sched = job.get("schedule")
    if isinstance(sched, dict):
        expr = str(sched.get("expr") or "")
    expr = expr or str(job.get("schedule_display") or "")
    parts = expr.split()
    if len(parts) < 5:
        return None
    try:
        minute, hour = int(parts[0]), int(parts[1])
    except (TypeError, ValueError):
        return None
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        return None
    return now.replace(hour=hour, minute=minute, second=0, microsecond=0)


def log(msg: str, path: Path = None) -> None:
    line = "[%s] %s" % (now_bj().strftime("%Y-%m-%d %H:%M:%S"), msg)
    print(line)
    target = Path(path) if path else DEFAULT_LOG
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("a", encoding="utf-8", newline="\n") as fh:
            fh.write(line + "\n")
    except Exception as e:  # noqa: BLE001  日志失败不许挡住主流程
        print("[warn] 日志落盘失败：%s" % e)


def atomic_write_text(path: Path, text: str) -> None:
    """临时文件 + os.replace：要么整份新内容，要么保持原样，绝不留半截文件。"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".tmp-", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def dump_json(data) -> str:
    """中文不转义 + indent=2 + 结尾换行（换行由 newline='\\n' 保证 LF）。"""
    return json.dumps(data, ensure_ascii=False, indent=2) + "\n"


def load_state(path: Path) -> dict:
    try:
        d = json.loads(Path(path).read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except Exception:  # noqa: BLE001  坏状态文件当没重试过
        return {}


def find_review_job(data: dict):
    jobs = data.get("jobs")
    if not isinstance(jobs, list):
        return None
    for j in jobs:
        if isinstance(j, dict) and JOB_NAME_PAT in str(j.get("name") or ""):
            return j
    return None


def review_path(repo: Path, date_str: str) -> Path:
    return Path(repo) / "work" / "council" / ("review_%s.md" % date_str)


def summarize(result: str, date_str: str, retries: int, next_run: str = "") -> str:
    return "结果=%s date=%s retries=%d next_run=%s" % (result, date_str, retries, next_run or "-")


# ---------------------------------------------------------------- 主流程
def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="晚间复盘缺失看护（重排 guanyu cron）")
    ap.add_argument("--apply", action="store_true", help="真写 jobs.json（缺省 dry-run）")
    ap.add_argument("--date", default="", help="复盘日期 YYYYMMDD（缺省今天，北京时区）")
    ap.add_argument("--profile", default="guanyu", help="hermes profile 名（缺省 guanyu）")
    ap.add_argument("--max-retries", type=int, default=2, help="当日最多重排次数（缺省 2）")
    ap.add_argument("--lock-root", default=str(DEFAULT_LOCK_ROOT),
                    help="状态文件根目录（缺省 C:\\Temp）")
    ap.add_argument("--repo", default="", help="仓根（用例/演练用；缺省本脚本所在仓）")
    ap.add_argument("--jobs", default="", help="jobs.json 路径（用例/演练用；缺省按 profile 推）")
    ap.add_argument("--state", default="", help="状态文件路径（用例/演练用）")
    ap.add_argument("--log", default="", help="日志路径（缺省 C:\\Temp\\ensure_daily_review.log）")
    a = ap.parse_args(argv)

    lp = Path(a.log) if a.log else DEFAULT_LOG
    date_str = (a.date or "").strip() or now_bj().strftime("%Y%m%d")
    if not (len(date_str) == 8 and date_str.isdigit()):
        log("参数错误：--date 必须是 8 位 YYYYMMDD，收到 %r → 退出 2" % date_str, lp)
        return 2
    try:
        datetime.strptime(date_str, "%Y%m%d")
    except ValueError:
        log("参数错误：--date 不是合法日期（%s）→ 退出 2" % date_str, lp)
        return 2

    repo = Path(a.repo) if a.repo else REPO
    jobs_path = Path(a.jobs) if a.jobs else (
        HERMES_HOME / "profiles" / a.profile / "cron" / "jobs.json")
    state_path = Path(a.state) if a.state else (
        Path(a.lock_root) / "ensure_daily_review_state.json")

    log("=" * 72, lp)
    log("ensure_daily_review 启动｜date=%s｜profile=%s｜模式=%s｜jobs=%s"
        % (date_str, a.profile, "APPLY（真写）" if a.apply else "DRY-RUN",
           jobs_path), lp)

    # ---- 1) 复盘已产出 → 什么都不做 ----
    rv = review_path(repo, date_str)
    if rv.is_file():
        log("已有复盘，无需干预（%s）" % rv, lp)
        log(summarize("noop:review_exists", date_str, _retries_of(state_path, date_str)), lp)
        return 0

    # ---- 2) 读 jobs.json，找「复盘」job ----
    if not jobs_path.is_file():
        log("jobs.json 不存在（%s）→ 退出 7" % jobs_path, lp)
        log(summarize("skipped:jobs_missing", date_str, 0), lp)
        return 7
    try:
        raw = jobs_path.read_text(encoding="utf-8-sig")
        data = json.loads(raw)
    except Exception as e:  # noqa: BLE001
        log("jobs.json 读不了/不是合法 JSON（%s）→ 退出 7" % e, lp)
        log(summarize("skipped:jobs_unreadable", date_str, 0), lp)
        return 7
    job = find_review_job(data)
    if job is None:
        log("jobs.json 里找不到名字含「%s」的 job → 退出 6" % JOB_NAME_PAT, lp)
        log(summarize("skipped:job_not_found", date_str, 0), lp)
        return 6

    jid = job.get("id")
    old_next = str(job.get("next_run_at") or "")

    # ---- 3) 安全闸：停用 / 暂停 / 有暂停原因 → 一律不动 ----
    if job.get("enabled") is False:
        log("job %s 被停用（enabled=False）→ 不自动干预，退出 4" % jid, lp)
        log(summarize("skipped:disabled", date_str, _retries_of(state_path, date_str)), lp)
        return 4
    if str(job.get("state") or "").strip().lower() == "paused":
        log("job %s 处于 paused → 不自动干预，退出 4" % jid, lp)
        log(summarize("skipped:paused", date_str, _retries_of(state_path, date_str)), lp)
        return 4
    if str(job.get("paused_reason") or "").strip():
        log("job %s 带 paused_reason=%r → 不自动干预，退出 4"
            % (jid, str(job.get("paused_reason"))[:80]), lp)
        log(summarize("skipped:paused_reason", date_str, _retries_of(state_path, date_str)), lp)
        return 4

    # ---- 3b) 在跑守卫：fire_claim 未过期 = 该 job 正在执行，绝不能重排 ----
    # 2026-12-01 实读 cron/constants.py：FIRE_CLAIM_TTL_SECONDS=300，心跳 60s；
    # "A fire_claim younger than this is a live run"。
    # 为什么必须加：本脚本 20:56 检查，复盘 20:45 启动、正常 2-6 分钟。若某次跑得慢
    # （>11 分钟），到 20:56 文件还没落盘 → 会被判"缺失"→ 重排 → 第二个实例与第一个
    # 并发跑，产生两份产物 / 互相覆盖。这不是理论风险，是排程与执行时长重叠的必然。
    _claim = job.get("fire_claim")
    if isinstance(_claim, dict) and str(_claim.get("at") or "").strip():
        try:
            _at = datetime.fromisoformat(str(_claim["at"]).replace("Z", "+00:00"))
            if _at.tzinfo is None:
                _at = _at.replace(tzinfo=BEIJING)
            _age = (now_bj() - _at).total_seconds()
        except Exception:  # noqa: BLE001 — 解析不了就按"不确定"处理，宁可不动
            log("job %s 有 fire_claim 但时间无法解析(%r) → 保守不干预，退出 4"
                % (jid, str(_claim.get("at"))[:40]), lp)
            log(summarize("skipped:claim_unparsable", date_str, _retries_of(state_path, date_str)), lp)
            return 4
        if _age < FIRE_CLAIM_TTL_SECONDS:
            log("job %s 正在执行（fire_claim 距今 %.0fs < %ds）→ 不重排，退出 4"
                % (jid, _age, FIRE_CLAIM_TTL_SECONDS), lp)
            log(summarize("skipped:running", date_str, _retries_of(state_path, date_str)), lp)
            return 4

    # ---- 3c) 窗口守卫：该 job 今天的计划时刻还没到，不得提前触发 ----
    # 没有这道闸，白天手动跑一次 --apply 就会把复盘提前几小时拉起（今天 17:37 演练确认）。
    _due = _scheduled_time_today(job, now_bj())
    if _due is not None and now_bj() < _due:
        log("尚未到该 job 今日计划时刻（%s < %s）→ 不重排，退出 4"
            % (now_bj().strftime("%H:%M"), _due.strftime("%H:%M")), lp)
        log(summarize("skipped:before_window", date_str, _retries_of(state_path, date_str)), lp)
        return 4

    # ---- 4) 当日重试计数 ----
    state = load_state(state_path)
    bucket = state.get(date_str) if isinstance(state.get(date_str), dict) else {}
    retries = int(bucket.get("retries") or 0)
    if retries >= a.max_retries:
        log("今日重试已达上限（%d/%d）→ 退出 5" % (retries, a.max_retries), lp)
        log(summarize("skipped:retry_cap", date_str, retries), lp)
        return 5

    # ---- 5) 目标 next_run_at ----
    new_next = (now_bj() + timedelta(seconds=REARM_DELAY_SEC)).replace(microsecond=0).isoformat()
    log("job=%s name=%s" % (jid, job.get("name")), lp)
    log("next_run_at：%s → %s" % (old_next or "（空）", new_next), lp)
    log("当日已重试 %d/%d" % (retries, a.max_retries), lp)

    if not a.apply:
        log("DRY-RUN：未改任何文件。要真重排请加 --apply", lp)
        log(summarize("dry_run", date_str, retries, new_next), lp)
        return 0

    # ---- 6) 备份 ----
    ts = now_bj().strftime("%Y%m%d-%H%M%S")
    bak = jobs_path.with_name(jobs_path.name + ".bak-ensurereview-" + ts)
    try:
        bak.write_bytes(jobs_path.read_bytes())
        log("已备份 → %s" % bak, lp)
    except Exception as e:  # noqa: BLE001
        log("备份失败（%s）→ 不动原文件，退出 8" % e, lp)
        log(summarize("skipped:backup_failed", date_str, retries), lp)
        return 8

    # ---- 7) 只改三个字段（键集合不许丢）----
    keys_before = set(job.keys())
    popped = "unreachable_retry" in job
    if popped:
        job.pop("unreachable_retry", None)
    job["next_run_at"] = new_next
    job["state"] = "scheduled"
    keys_after = set(job.keys())
    expect_after = keys_before - ({"unreachable_retry"} if popped else set())
    if keys_after != expect_after:
        log("字段集合异常：写前后键集合不一致 %r → 中止，不动原文件"
            % (sorted(keys_after ^ expect_after),), lp)
        log(summarize("skipped:field_drift", date_str, retries), lp)
        return 8

    try:
        atomic_write_text(jobs_path, dump_json(data))
    except Exception as e:  # noqa: BLE001
        log("写 jobs.json 失败（%s）→ 原文件未被替换，退出 8" % e, lp)
        log(summarize("skipped:write_failed", date_str, retries), lp)
        return 8

    # 复核：读回来确认真的生效（不是只写了就算）
    try:
        back = json.loads(jobs_path.read_text(encoding="utf-8-sig"))
        back_job = find_review_job(back) or {}
        if str(back_job.get("next_run_at")) != new_next:
            log("回读校验失败：next_run_at=%r 期望 %r" % (back_job.get("next_run_at"), new_next), lp)
            return 8
    except Exception as e:  # noqa: BLE001
        log("回读校验异常（%s）→ 退出 8" % e, lp)
        return 8

    # ---- 8) 重试计数 +1 ----
    bucket["retries"] = retries + 1
    bucket["last_rearm_at"] = now_bj().isoformat(timespec="seconds")
    bucket["last_old_next"] = old_next
    bucket["last_new_next"] = new_next
    bucket["job_id"] = jid
    state[date_str] = bucket
    try:
        atomic_write_text(state_path, dump_json(state))
    except Exception as e:  # noqa: BLE001  计数写不进不影响本次重排，但要留痕
        log("[warn] 状态文件写入失败（%s）；本次重排已生效，但计数可能不准" % e, lp)

    log("已重排：job %s next_run_at=%s（当日第 %d/%d 次）"
        % (jid, new_next, retries + 1, a.max_retries), lp)
    log(summarize("rearmed", date_str, retries + 1, new_next), lp)
    return 0


def _retries_of(state_path: Path, date_str: str) -> int:
    st = load_state(state_path)
    b = st.get(date_str)
    return int(b.get("retries") or 0) if isinstance(b, dict) else 0


if __name__ == "__main__":
    raise SystemExit(main())
