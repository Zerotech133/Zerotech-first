# -*- coding: utf-8 -*-
"""收敛看板 · 每天回答五个问题，任一指标连续 3 天恶化就报警。

设计原则（2026-12-01 阚泽）：
  本机这套系统的问题不是「查不到」，是「记录了但从不收敛到零」。
  死信积压 45 天、出口审计挂 36 天、进程一月重启 202 次，
  全都因为没有人每天问一句「今天比昨天好还是坏」。

五个指标（每个都从「只记录」变成「每天算一次趋势」）：
  ① egress_bypass    出口绕过项（direct + sdk，exempt=false）
  ② dead_letters     死信积压 + 当日新增 + 当日清掉
  ③ touch_rate       触达率 = receiver_verified / 总记录
  ④ restarts         进程重启次数 + 最长连续运行
  ⑤ stale_audits     未执行审计项（exempt=false 且超 7 天）

用法：
    python convergence_dashboard.py              # 打印报告 + 追加历史
    python convergence_dashboard.py --no-save    # 只打印，不写历史
    python convergence_dashboard.py --json       # 输出 JSON

退出码：
    0  全部正常
    1  有指标连续 3 天恶化（需人工介入）
    2  数据源缺失导致无法判定（不是故障，是「不知道」）

历史文件：C:\\Temp\\convergence_history.jsonl（每天一条，保留全部）
"""
import argparse
import io
import json
import os
import sys
import time
from datetime import datetime, timedelta

WORK = r"C:\项目\老田的AI助手\portal\work"
HISTORY = r"C:\Temp\convergence_history.jsonl"

# 阈值（可改）
STALE_AUDIT_DAYS = 7          # 审计超期天数
DEGRADE_STREAK = 3            # 连续几天恶化算报警
TOUCH_RATE_FLOOR = 0.30       # 触达率低于此值算恶化
RESTART_WARN = 5              # 单日重启超过此数算恶化


def _read_jsonl(path):
    out = []
    if not os.path.exists(path):
        return out
    try:
        for line in io.open(path, encoding="utf-8", errors="replace"):
            line = line.strip()
            if not line:
                continue
            try:
                out.append(json.loads(line))
            except Exception:
                pass
    except OSError:
        pass
    return out


def _today():
    return datetime.now().strftime("%Y-%m-%d")


def _days_ago(n):
    return (datetime.now() - timedelta(days=n)).strftime("%Y-%m-%d")


# ---------------------------------------------------------------- ① 出口绕过项
def metric_egress_bypass():
    """→ (值, 详情, 是否可用)"""
    p = os.path.join(WORK, "egress_audit.json")
    if not os.path.exists(p):
        return None, {"error": "egress_audit.json 不存在"}, False
    try:
        d = json.loads(io.open(p, encoding="utf-8", errors="replace").read())
    except Exception as exc:
        return None, {"error": "解析失败: %s" % str(exc)[:80]}, False

    hits = d.get("hits") or []
    bypass = [h for h in hits
              if not h.get("exempt") and h.get("kind") in ("direct", "sdk")]
    mtime = os.path.getmtime(p)
    age_days = int((time.time() - mtime) // 86400)

    # 从命中里区分「真发送」与「误报」（详见 outbound-path-audit 判据）
    real = []
    for h in bypass:
        code = (h.get("code") or "").lower()
        f = (h.get("file") or "").replace("\\", "/")
        # 常量定义 / 取 token / 被动回复 / 卡片 PATCH / 审计脚本自身 不算
        if "open-apis\"" in code and "im/v1" not in code:
            continue
        if "auth/v3/tenant_access_token" in code:
            continue
        if "message.reply" in code:
            continue
        if "push_egress_audit" in f or "feishu_target_audit" in f or "feishu_target_recollect" in f:
            continue
        if "lark_card_handler" in f:
            continue
        real.append(h)

    return len(real), {
        "raw_direct_sdk": len(bypass),
        "real_bypass": len(real),
        "audit_file_age_days": age_days,
        "audit_mtime": datetime.fromtimestamp(mtime).strftime("%Y-%m-%d %H:%M"),
        "files": sorted({(h.get("file") or "").split("\\")[-1] for h in real})[:10],
    }, True


# ---------------------------------------------------------------- ② 死信
def metric_dead_letters():
    dl_path = os.path.join(WORK, "dead_letters.jsonl")
    pf_path = os.path.join(WORK, "push_flow.jsonl")
    if not os.path.exists(dl_path):
        return None, {"error": "dead_letters.jsonl 不存在"}, False

    dl = _read_jsonl(dl_path)
    today = _today()
    yesterday = _days_ago(1)

    total = len(dl)
    # 当日新增（按 ts 前缀）
    new_today = sum(1 for r in dl if (r.get("ts") or "").startswith(today))
    new_yest = sum(1 for r in dl if (r.get("ts") or "").startswith(yesterday))

    # 当日清掉：从 push_flow 里数 action=redelivery 且 ok=true
    pf = _read_jsonl(pf_path)
    cleared_today = 0
    for r in pf:
        if not (r.get("ts") or "").startswith(today):
            continue
        if "dead_letter_redelivery" in str(r.get("kind") or "") and r.get("ok") is True:
            cleared_today += 1

    # known_gap 数量（不该重投的）
    gap = sum(1 for r in dl if r.get("known_gap"))

    return total, {
        "total": total,
        "new_today": new_today,
        "new_yesterday": new_yest,
        "cleared_today": cleared_today,
        "known_gap": gap,
        "net_change_today": new_today - cleared_today,
    }, True


# ---------------------------------------------------------------- ③ 触达率
def metric_touch_rate():
    pf_path = os.path.join(WORK, "push_flow.jsonl")
    if not os.path.exists(pf_path):
        return None, {"error": "push_flow.jsonl 不存在"}, False

    pf = _read_jsonl(pf_path)
    today = _today()
    today_recs = [r for r in pf if (r.get("ts") or "").startswith(today)]

    if not today_recs:
        return None, {"error": "今天还没有发送记录"}, False

    verified = sum(1 for r in today_recs if r.get("evidence") == "receiver_verified")
    accepted = sum(1 for r in today_recs if r.get("evidence") == "api_accepted")
    dead = sum(1 for r in today_recs if r.get("evidence") == "dead_letter")
    no_ev = sum(1 for r in today_recs if not r.get("evidence"))
    total = len(today_recs)
    rate = verified * 1.0 / total

    return round(rate, 4), {
        "total_today": total,
        "receiver_verified": verified,
        "api_accepted": accepted,
        "dead_letter": dead,
        "no_evidence": no_ev,
        "touch_rate": round(rate, 4),
    }, True


# ---------------------------------------------------------------- ④ 进程稳定性
def metric_restarts():
    lg = r"C:\aios\portal\logs\feishu_bot_task.log"
    if not os.path.exists(lg):
        return None, {"error": "feishu_bot_task.log 不存在"}, False

    lines = io.open(lg, encoding="utf-8", errors="replace").read().splitlines()
    starts = []
    for ln in lines:
        if "STARTED pid=" in ln:
            # 格式 "12-01 19:14:11 STARTED pid=27184"
            try:
                ts = ln.strip()[:14]        # "12-01 19:14:11"
                t = time.mktime(time.strptime("2026-" + ts, "%Y-%m-%d %H:%M:%S"))
                pid = ln.split("pid=")[-1].strip()
                starts.append((t, pid))
            except Exception:
                pass

    if not starts:
        return None, {"error": "日志里没有 STARTED 记录"}, False

    today = _today()
    restarts_today = sum(1 for t, _ in starts
                         if datetime.fromtimestamp(t).strftime("%Y-%m-%d") == today)
    restarts_yest = sum(1 for t, _ in starts
                        if datetime.fromtimestamp(t).strftime("%Y-%m-%d") == _days_ago(1))

    # 最长连续运行（相邻两次 STARTED 的间隔）
    gaps = [starts[i+1][0] - starts[i][0] for i in range(len(starts)-1)]
    longest = max(gaps) if gaps else 0
    # 当前这次运行了多久
    now_run = time.time() - starts[-1][0] if starts else 0

    return restarts_today, {
        "restarts_today": restarts_today,
        "restarts_yesterday": restarts_yest,
        "total_starts_in_log": len(starts),
        "longest_run_hours": round(longest / 3600.0, 1),
        "current_run_hours": round(now_run / 3600.0, 1),
        "last_start": datetime.fromtimestamp(starts[-1][0]).strftime("%Y-%m-%d %H:%M:%S"),
        "last_pid": starts[-1][1],
    }, True


# ---------------------------------------------------------------- ⑤ 未执行审计
def metric_stale_audits():
    p = os.path.join(WORK, "egress_audit.json")
    if not os.path.exists(p):
        return None, {"error": "egress_audit.json 不存在"}, False

    try:
        d = json.loads(io.open(p, encoding="utf-8", errors="replace").read())
    except Exception:
        return None, {"error": "解析失败"}, False

    mtime = os.path.getmtime(p)
    age_days = int((time.time() - mtime) // 86400)
    hits = d.get("hits") or []
    unhandled = [h for h in hits
                 if not h.get("exempt") and h.get("kind") in ("direct", "sdk")]

    stale = age_days > STALE_AUDIT_DAYS
    return len(unhandled) if stale else 0, {
        "unhandled_count": len(unhandled),
        "audit_age_days": age_days,
        "is_stale": stale,
        "note": ("审计已 %d 天未重跑，%d 条未处理项全部超期" % (age_days, len(unhandled)))
                if stale else "审计在 %d 天内，不算超期" % STALE_AUDIT_DAYS,
    }, True


# ---------------------------------------------------------------- 历史与趋势
def load_history():
    return _read_jsonl(HISTORY)


def save_history(record, no_save=False):
    if no_save:
        return
    os.makedirs(os.path.dirname(HISTORY), exist_ok=True)
    with io.open(HISTORY, "a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")


def check_degradation(current, history):
    """返回 [(指标名, 恶化原因)]，空列表表示全部正常。

    2026-12-01 阚泽修：原实现在开头就 `if len(history) < DEGRADE_STREAK: return []`，
    导致首次运行（历史 0 条）时连「单日超阈值」也不检查 —— 实测当日重启 6 次
    超过阈值 5，却报「五个指标均无恶化」。
    正确做法：单日绝对阈值（触达率地板 / 重启阈值 / 审计超期）与历史
    趋势（连续 3 天上升）分开判：前者不需要历史，后者才需要。
    """
    problems = []

    # ---- 第一段：单日绝对阈值（不依赖历史）----

    if current.get("touch_rate") is not None and current["touch_rate"] < TOUCH_RATE_FLOOR:
        problems.append(("touch_rate", "低于地板 %.0f%%（当前 %.1f%%）" %
                         (TOUCH_RATE_FLOOR * 100, current["touch_rate"] * 100)))

    if current.get("restarts") is not None and current["restarts"] > RESTART_WARN:
        problems.append(("restarts", "单日 %d 次 > 阈值 %d" % (current["restarts"], RESTART_WARN)))

    if current.get("stale_audits"):
        problems.append(("stale_audits", "%d 条未处理审计超期" % current["stale_audits"]))

    # ---- 第二段：连续 N 天趋势（需要历史）----

    if len(history) < DEGRADE_STREAK:
        return problems

    # 取最近 N 天（不含今天）的值
    recent = history[-DEGRADE_STREAK:]

    def series(key):
        vals = []
        for h in recent:
            v = (h.get("metrics") or {}).get(key)
            if isinstance(v, (int, float)):
                vals.append(v)
        return vals

    # ① 出口绕过项：连续 3 天上升
    v = series("egress_bypass")
    if len(v) >= DEGRADE_STREAK and all(v[i] < v[i+1] for i in range(len(v)-1)):
        if current.get("egress_bypass") is not None and current["egress_bypass"] > v[-1]:
            problems.append(("egress_bypass", "连续 3 天上升: %s → %s" % (v, current["egress_bypass"])))

    # ② 死信：连续 3 天上升
    v = series("dead_letters")
    if len(v) >= DEGRADE_STREAK and all(v[i] < v[i+1] for i in range(len(v)-1)):
        if current.get("dead_letters") is not None and current["dead_letters"] > v[-1]:
            problems.append(("dead_letters", "连续 3 天净增: %s → %s" % (v, current["dead_letters"])))

    # ③ 触达率：连续 3 天下降
    v = series("touch_rate")
    if len(v) >= DEGRADE_STREAK and all(v[i] > v[i+1] for i in range(len(v)-1)):
        if current.get("touch_rate") is not None and current["touch_rate"] < v[-1]:
            problems.append(("touch_rate", "连续 3 天下降: %s → %s" % (v, current["touch_rate"])))

    # ④ 重启：连续 3 天上升
    v = series("restarts")
    if len(v) >= DEGRADE_STREAK and all(v[i] < v[i+1] for i in range(len(v)-1)):
        if current.get("restarts") is not None and current["restarts"] > v[-1]:
            problems.append(("restarts", "连续 3 天上升: %s → %s" % (v, current["restarts"])))

    return problems


# ---------------------------------------------------------------- 主流程
def main(argv=None):
    ap = argparse.ArgumentParser(description="收敛看板：每天回答五个问题")
    ap.add_argument("--no-save", action="store_true", help="只打印，不写历史")
    ap.add_argument("--json", action="store_true", help="输出 JSON")
    args = ap.parse_args(argv)

    now = datetime.now()
    metrics = {}
    details = {}
    available = {}

    for name, fn in (
        ("egress_bypass", metric_egress_bypass),
        ("dead_letters", metric_dead_letters),
        ("touch_rate", metric_touch_rate),
        ("restarts", metric_restarts),
        ("stale_audits", metric_stale_audits),
    ):
        try:
            v, det, ok = fn()
            metrics[name] = v
            details[name] = det
            available[name] = ok
        except Exception as exc:
            metrics[name] = None
            details[name] = {"error": "指标计算异常: %s" % str(exc)[:120]}
            available[name] = False

    history = load_history()
    problems = check_degradation(metrics, history)

    record = {
        "date": now.strftime("%Y-%m-%d"),
        "ts": now.strftime("%Y-%m-%dT%H:%M:%S"),
        "metrics": metrics,
        "details": details,
        "available": available,
        "problems": [{"metric": p[0], "reason": p[1]} for p in problems],
    }

    if args.json:
        print(json.dumps(record, ensure_ascii=False, indent=2))
    else:
        print("=" * 72)
        print("收敛看板  %s" % now.strftime("%Y-%m-%d %H:%M:%S"))
        print("=" * 72)

        # ①
        v = metrics.get("egress_bypass")
        d = details.get("egress_bypass") or {}
        print("\n① 出口绕过项")
        if v is None:
            print("   ✗ 无法判定：%s" % d.get("error"))
        else:
            print("   %d 条真绕过（原始 direct+sdk %s 条）" % (v, d.get("raw_direct_sdk")))
            print("   审计文件：%s（%d 天前）" % (d.get("audit_mtime"), d.get("audit_file_age_days")))
            if d.get("files"):
                print("   涉及文件：%s" % ", ".join(d["files"][:6]))

        # ②
        v = metrics.get("dead_letters")
        d = details.get("dead_letters") or {}
        print("\n② 死信")
        if v is None:
            print("   ✗ 无法判定：%s" % d.get("error"))
        else:
            print("   积压 %d 条（其中 known_gap %d 条不该重投）" % (v, d.get("known_gap", 0)))
            print("   今日新增 %d / 清掉 %d → 净变化 %+d" %
                  (d.get("new_today", 0), d.get("cleared_today", 0), d.get("net_change_today", 0)))
            print("   昨日新增 %d（对比用）" % d.get("new_yesterday", 0))

        # ③
        v = metrics.get("touch_rate")
        d = details.get("touch_rate") or {}
        print("\n③ 触达率")
        if v is None:
            print("   ✗ 无法判定：%s" % d.get("error"))
        else:
            print("   %.1f%%（receiver_verified %d / 总计 %d）" %
                  (v*100, d.get("receiver_verified", 0), d.get("total_today", 0)))
            print("   构成：verified %d / api_accepted %d / dead_letter %d / 无证据 %d" %
                  (d.get("receiver_verified",0), d.get("api_accepted",0),
                   d.get("dead_letter",0), d.get("no_evidence",0)))
            if v < TOUCH_RATE_FLOOR:
                print("   ⚠ 低于地板 %.0f%%" % (TOUCH_RATE_FLOOR*100))

        # ④
        v = metrics.get("restarts")
        d = details.get("restarts") or {}
        print("\n④ 进程稳定性")
        if v is None:
            print("   ✗ 无法判定：%s" % d.get("error"))
        else:
            print("   今日重启 %d 次（昨日 %d 次）" % (v, d.get("restarts_yesterday", 0)))
            print("   当前已运行 %.1f 小时（pid=%s）" % (d.get("current_run_hours", 0), d.get("last_pid")))
            print("   历史最长连续 %.1f 小时，日志累计启动 %d 次" %
                  (d.get("longest_run_hours", 0), d.get("total_starts_in_log", 0)))
            if v > RESTART_WARN:
                print("   ⚠ 超过阈值 %d 次/天" % RESTART_WARN)

        # ⑤
        v = metrics.get("stale_audits")
        d = details.get("stale_audits") or {}
        print("\n⑤ 未执行审计")
        if v is None:
            print("   ✗ 无法判定：%s" % d.get("error"))
        elif v == 0:
            print("   ✓ 无超期项（%s）" % d.get("note"))
        else:
            print("   ⚠ %d 条超期（%s）" % (v, d.get("note")))

        # 报警
        print("\n" + "=" * 72)
        if problems:
            print("⚠ 报警：%d 个指标有问题" % len(problems))
            for m, reason in problems:
                print("   · %-16s %s" % (m, reason))
        else:
            print("✓ 五个指标均无恶化（历史 %d 条）" % len(history))
        print("=" * 72)

    save_history(record, no_save=args.no_save)

    # 退出码
    if problems:
        return 1
    if not all(available.values()):
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
