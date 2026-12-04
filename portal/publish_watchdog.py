# -*- coding: utf-8 -*-
"""
publish_watchdog.py — picks 公网发布看门狗（本地定时兜底）

定位（2026-10-13 事故复盘后的兜底层）：
    平台自动化 4cbbeed8 每天 16:40 跑 sync+条件发布；同日更晚的快照刷新
    （如 22:53）不在其覆盖窗内，且 WorkBuddy 站点 deploy 只能由 agent 侧
    触发、automation 工具不可用。本脚本由 Windows 计划任务每日 23:30 拉起
    （或手动跑），做三件事：
      1. 跑 publish_picks.py --check-online（sync + hash + 多文件线上比对）
      2. 退出码 0（且 stdout 含正常结论佐证）→ 安静记日志；
         若此前有 DEPLOY_PENDING 旗标则清除（清除失败不发绿卡，留待重试）
      3. 退出码 2 且 stdout 含"[滞后]"佐证 → 线上滞后：原子写 DEPLOY_PENDING
         旗标 + 飞书卡片告警（提示对 agent 说"重新发布 picks"）
      其他（含 argparse 退出码 2 但无佐证）→ 链路异常：记日志 + 橙色告警

v1.1（2026-10-14，团队审计后修复）：
    - 子进程 stderr 落日志并在橙卡中带最后一行（P1-3）
    - rc==2 需 stdout"[滞后]"佐证才发红卡，防 argparse 退出码撞车（P2-3）
    - clear_flag 失败不再谎报"已恢复"（P1-4）
    - 旗标原子写；告警 hash 从 state 的 online_hashes 多文件取（P1-1 配套）
    - 子进程强制 UTF-8 管道（P2-1）；schtasks 输出按 GBK 解码（中文 Windows）

用法：
    python publish_watchdog.py              # 正常巡检
    python publish_watchdog.py --install    # 注册每日 23:30 计划任务（幂等，/F 覆盖）
    python publish_watchdog.py --uninstall  # 删除计划任务
零第三方依赖（feishu_card_v2 为项目内模块）。
"""

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

WORK = os.path.join(HERE, "work")
LOG_PATH = os.path.join(WORK, "publish_watchdog.log")
FLAG_PATH = os.path.join(WORK, "DEPLOY_PENDING.json")
CHAIN = os.path.join(HERE, "publish_picks.py")
# 方案 A（甲案 2026-12-04 老田批）：主目录/公开面同源守卫路径
MAIN_PICKS = os.path.join(HERE, "data", "todays_picks.json")
PUBLIC_PICKS = os.path.join(HERE, "picks_public", "data", "todays_picks.json")

TASK_NAME = "x5-picks-publish-check"
TASK_TIME = "23:30"

LINK = "https://quant-picks-board.app.workbuddy.host/"

CHILD_ENV = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1")


def log(msg):
    os.makedirs(WORK, exist_ok=True)
    with open(LOG_PATH, "a", encoding="utf-8") as f:
        f.write("%s %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg))


def atomic_write_json(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd, tmp = tempfile.mkstemp(
        dir=os.path.dirname(path), prefix=os.path.basename(path) + ".", suffix=".tmp"
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise


def run_chain():
    """跑一键链；返回 (退出码, stdout尾部, stderr尾部)。stderr 不再丢弃（P1-3）。"""
    proc = subprocess.run(
        [sys.executable, CHAIN, "--check-online"],
        cwd=HERE,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=CHILD_ENV,
    )
    out_tail = [ln for ln in (proc.stdout or "").splitlines() if ln.strip()][-8:]
    err_tail = [ln for ln in (proc.stderr or "").splitlines() if ln.strip()][-5:]
    return proc.returncode, out_tail, err_tail


def read_state_compare():
    """从 publish_state.json 取本地/线上 hash（多文件），供告警文案。"""
    try:
        with open(os.path.join(WORK, "publish_state.json"), encoding="utf-8") as f:
            s = json.load(f)
        return s.get("hashes") or {}, s.get("online_hashes") or {}
    except (OSError, ValueError):
        return {}, {}


def compare_md(hashes, online_hashes):
    lines = []
    for rel, oh in online_hashes.items():
        lh = hashes.get(rel, "?")
        mark = "一致" if oh == lh else "**不一致**"
        lines.append(
            "- %s：%s（本地 `%s...` / 线上 `%s...`）" % (rel, mark, lh[:16], oh[:16])
        )
    return "\n".join(lines) or "（无比对数据）"


def _codes_md5(stocks):
    """名单 codes 的 md5（排序后 join），与主目录/公开面两份产物同源判据。"""
    import hashlib
    codes = sorted(str(s.get("code")) for s in stocks)
    return hashlib.md5("|".join(codes).encode("utf-8")).hexdigest()


def check_source_alignment():
    """方案 A 甲案：只读比较主目录/公开面名单是否同源。

    返回 (state, detail)：state ∈ {'sync','drift','error'}；
    detail 为可直接落日志的单行功能行。绝不自动重发（对外发布需老田批）。
    """
    try:
        with open(MAIN_PICKS, encoding="utf-8") as f:
            m = json.load(f)
        with open(PUBLIC_PICKS, encoding="utf-8") as f:
            p = json.load(f)
        ms, ps = m.get("stocks") or [], p.get("stocks") or []
        md_m, md_p = _codes_md5(ms), _codes_md5(ps)
        dt_m, dt_p = m.get("scan_run_date"), p.get("scan_run_date")
        same = (md_m == md_p and dt_m == dt_p)
        detail = (
            "PUB_SYNC: date=%s md5=%s total=%s"
            if same
            else "PUB_DRIFT: main(date=%s,md5=%s,total=%s) public(date=%s,md5=%s,total=%s)"
        )
        if same:
            return "sync", detail % (dt_m, md_m[:12], m.get("counts", {}).get("total"))
        return "drift", detail % (
            dt_m, md_m[:12], m.get("counts", {}).get("total"),
            dt_p, md_p[:12], p.get("counts", {}).get("total"),
        )
    except Exception as e:  # noqa: BLE001
        return "error", "PUB_ERR: 同源校验读取失败 reason=%r" % (e,)


def _wxchk_date():
    """功能行数据日：取主目录产物的 scan_run_date（≠ 执行时刻 ts，判据⑭）。"""
    try:
        with open(MAIN_PICKS, encoding="utf-8") as f:
            return (json.load(f) or {}).get("scan_run_date") or "?"
    except (OSError, ValueError):
        return "?"


def _wxchk_published():
    """发布是否落盘成功：第 3 步状态留痕实证（publish_state 含 picks.html hash）。"""
    hashes, _ = read_state_compare()
    return "y" if hashes.get("picks.html") else "n"


def build_wxchk_line(align_state, rc, out_tail, err_tail, data_date, published):
    """甲案功能行：把 rc=1 拆成 发布成功 / 线上比对受限 / 同源漂移 三维度。

    纯函数便于变异检验；不读外部状态、不发告警、不改 rc。
    online_cmp ∈ {ok, blocked, lag, err}：
      - blocked = 线上拉取失败/HTTP Error（含 403：站点策略收紧，产物其实落盘成功）
      - lag     = stdout 含 [滞后]（真·线上滞后，需重新 deploy）
      - ok      = rc==0 且无滞后
      - err     = 其余（真异常，不该被 403 假象掩盖）
    """
    errs = " ".join(err_tail or [])
    outs = " ".join(out_tail or [])
    if "线上拉取失败" in errs or "HTTP Error" in errs or "HTTP 403" in errs:
        cmp_state = "blocked"
    elif "[滞后]" in outs:
        cmp_state = "lag"
    elif rc == 0:
        cmp_state = "ok"
    else:
        cmp_state = "err"
    return (
        "WXCHK: date=%s chain_rc=%s online_cmp=%s published=%s align=%s"
        % (data_date, rc, cmp_state, published, align_state)
    )


def send_feishu(title, template, md, critical=False):
    """发飞书卡片给老田；返回 (ok, msg)，失败不抛（2026-10-28 OS-FIX-L1-AUDIT）。"""
    try:
        from feishu_card_v2 import send_card
    except Exception as e:  # noqa: BLE001
        msg = "feishu_card_v2 导入失败: %s" % e
        log("[warn] " + msg)
        return False, msg
    body = {
        "schema": "2.0",
        "config": {"update_multi": True},
        "header": {
            "title": {"tag": "plain_text", "content": title},
            "template": template,
        },
        "body": {"elements": [{"tag": "markdown", "content": md}]},
    }
    try:
        ok, msg = send_card(body, critical=critical)
        log("[feishu] ok=%s msg=%s" % (ok, msg))
        return bool(ok), str(msg)
    except Exception as e:  # noqa: BLE001
        msg = "飞书发送异常: %s" % e
        log("[warn] " + msg)
        return False, msg


def write_flag(hashes, online_hashes, mismatched):
    atomic_write_json(
        FLAG_PATH,
        {
            "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
            "mismatched": mismatched,
            "hashes": hashes,
            "online_hashes": online_hashes,
        },
    )


def clear_flag():
    try:
        os.remove(FLAG_PATH)
        return True
    except FileNotFoundError:
        return True
    except OSError:
        return False


def inspect():
    rc, out_tail, err_tail = run_chain()
    for ln in out_tail:
        log("[chain] " + ln)
    for ln in err_tail:
        log("[chain-err] " + ln)

    # 方案 A 甲案（2026-12-04 老田批）：同源守卫**必须在 run_chain 之后**。
    # run_chain 第 1 步 sync_publish 会把主目录 todays_picks.json 刷到公开面；
    # 若前置校验，读到的必然是「同步前旧态」，把正常的每日同步误报为 PUB_DRIFT
    # （2026-12-04 23:30 实测：main=12-04/public=12-03，run_chain 后即同源）。
    # 后置才回答正确问题：同步完成之后，主目录与公开面是否仍不同源。
    # 漂移只落功能行 + 橙卡告警，绝不自动重发（对外发布需老田批）；不改 rc 三出口。
    align_state, align_detail = check_source_alignment()
    log("[align] " + align_detail)
    if align_state == "drift":
        send_feishu(
            "⚠️ picks 公开面同源漂移告警",
            "orange",
            "主目录与公开面名单不同源（已完成本轮同步后仍不同源），公开面可能挂旧票面。\n\n"
            "本告警**不自动重发**；需人工确认后按发布流程处置。\n\n"
            "`%s`\n\n链接：%s" % (align_detail, LINK),
            critical=True,  # 预警类豁免静默窗（对齐红卡，否则 23:30 被吞——知识库审计 2026-10-28 同族）
        )
    elif align_state == "error":
        send_feishu(
            "⚠️ picks 同源校验异常",
            "orange",
            "同源守卫读取产物失败，请人工查看。\n\n`%s`" % align_detail,
            critical=True,  # 同上：23:30 触发必须豁免静默窗
        )

    # 甲案（2026-12-04 老田批）：链后统一落 WXCHK 功能行，拆开
    # 「发布落盘成功 / 线上比对受限(403) / 同源漂移」，消除假异常混淆。
    # 纯函数生成，不读外部状态、不改下述三出口 rc 语义。
    log(build_wxchk_line(align_state, rc, out_tail, err_tail,
                         _wxchk_date(), _wxchk_published()))

    # rc==2 需 stdout "[滞后]" 佐证，防 argparse 退出码撞车（P2-3）
    lag_confirmed = rc == 2 and any("[滞后]" in ln for ln in out_tail)

    if rc == 0 and not any("[滞后]" in ln for ln in out_tail):
        if os.path.exists(FLAG_PATH):
            if clear_flag():
                log("[恢复] 线上已追平，清除 DEPLOY_PENDING 旗标")
                send_feishu(
                    "picks 发布已恢复",
                    "green",
                    "线上比对文件已全部与本地快照一致，DEPLOY_PENDING 已清除。\n%s"
                    % LINK,
                )
            else:
                # P1-4：清除失败不发绿卡，留待下次重试
                log("[warn] 旗标清除失败（可能被占用），保留待下次重试，本次不发恢复卡")
        else:
            log("[ok] 线上已是最新")
        return 0

    if lag_confirmed:
        hashes, online_hashes = read_state_compare()
        mismatched = [rel for rel, oh in online_hashes.items() if hashes.get(rel) != oh]
        write_flag(hashes, online_hashes, mismatched)
        ok, msg = send_feishu(
            "⚠️ picks 线上滞后告警",
            "red",
            "本地快照与线上不一致，需要重新 deploy。\n\n"
            "**处置**：对 WorkBuddy agent 说「**重新发布 picks**」即可"
            "（目录/入口/appId 不变，链接不变）。\n\n"
            + compare_md(hashes, online_hashes)
            + "\n\n链接：%s" % LINK,
            critical=True,  # 预警类豁免静默窗（修复连续三晚被吞）
        )
        if ok:
            log("[滞后] 线上滞后，已落旗标并发送红卡")
        else:
            log("[FAIL] 线上滞后红卡未送达：%s" % msg)
            atomic_write_json(
                os.path.join(WORK, "PUBLISH_ALERT_FAILED.json"),
                {"ts": time.strftime("%Y-%m-%d %H:%M:%S"),
                 "mismatched": mismatched, "error": msg},
            )
        return 2

    # 其余一律按链路异常处理（含 rc==2 无佐证）
    reason = err_tail[-1] if err_tail else (out_tail[-1] if out_tail else "无输出")
    log("[异常] 一键链退出码 %d" % rc)
    send_feishu(
        "⚠️ picks 发布链异常",
        "orange",
        "publish_picks.py 退出码 %d（非确认滞后、非正常），请人工查看\n"
        "portal/work/publish_watchdog.log。\n\n最后一行错误：`%s`" % (rc, reason),
        critical=True,  # 预警类豁免静默窗（与漂移/滞后红卡同族，否则 23:30 被吞）
    )
    return rc if rc != 2 else 1


def install():
    """注册每日计划任务（幂等）。用 schtasks + unicode 安全的参数列表。
    注意（审计 P2-5）：该路径被安全中心黑名单拦截、尚未实测，放行后需
    schtasks /Query /TN x5-picks-publish-check /V 核对 /TR 完整命令行。"""
    action = '"%s" "%s"' % (sys.executable, os.path.abspath(__file__))
    cmd = [
        "schtasks",
        "/Create",
        "/F",
        "/TN",
        TASK_NAME,
        "/SC",
        "DAILY",
        "/ST",
        TASK_TIME,
        "/TR",
        action,
    ]
    proc = subprocess.run(
        cmd, capture_output=True, text=True, encoding="gbk", errors="replace"
    )
    print(proc.stdout or "")
    if proc.returncode != 0:
        print(proc.stderr or "", file=sys.stderr)
        print("[失败] 计划任务注册退出码 %d" % proc.returncode, file=sys.stderr)
        return proc.returncode
    print("[ok] 计划任务 %s 已注册：每日 %s 运行 %s" % (TASK_NAME, TASK_TIME, action))
    return 0


def uninstall():
    proc = subprocess.run(
        ["schtasks", "/Delete", "/F", "/TN", TASK_NAME],
        capture_output=True,
        text=True,
        encoding="gbk",
        errors="replace",
    )
    print(proc.stdout or proc.stderr or "")
    return proc.returncode


def main():
    parser = argparse.ArgumentParser(description="picks 公网发布看门狗")
    parser.add_argument(
        "--install", action="store_true", help="注册每日 %s 计划任务" % TASK_TIME
    )
    parser.add_argument("--uninstall", action="store_true", help="删除计划任务")
    args = parser.parse_args()
    if args.install:
        return install()
    if args.uninstall:
        return uninstall()
    return inspect()


if __name__ == "__main__":
    sys.exit(main())

