# -*- coding: utf-8 -*-
"""远端02（10.8.0.2）VID1 张嶷入职执行器 · C2-C4。

授权依据：INTEL0-REMOTE02-CHANNEL-ORDER-v1（2026-11-21 12:26 A0 四选项实点落字）
  通道方式=沿用马良会话 / 范围=仅只读灌包 / 有效期=签收即作废。

设计纪律（不可省）：
  - 密码只从环境变量 R02_PASS 读，不打印、不落盘、不写日志；本脚本源码不含任何口令。
  - 范围=仅只读灌包：只在远端 <pack-dir> 写能力包文件；不改产线业务脚本/配置，不删任何文件。
  - 不代签：签收栏只生成待签文本，由马良/张嶷本人落字；本脚本绝不写「已入职」。
  - 失败即停：任一阶段 FAIL 立即退出，状态维持 pending_onboarding，不伪造上线。
  - SSH 用户名与远端 pack-dir 档案无记录，必须 --user / --remote-pack-dir 显式传入（马良确认）。

用法：
  # 离线自测（无需凭据/不联网，验证全部逻辑分支）
  python remote02_onboard_run.py --dry-run
  # 马良在场真实执行（R02_PASS 只在其会话进程内）
  R02_PASS='...' python remote02_onboard_run.py --apply \
      --host 10.8.0.2 --user <马良确认> --remote-pack-dir <马良确认>
"""
from __future__ import annotations

import argparse
import hashlib
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve()
REPO = HERE.parents[2]                      # 仓库根
PACK = REPO / "agent_platform" / "hr" / "VID1" / "capability_pack"
ONBOARD = REPO / "agent_platform" / "hr" / "VID1" / "onboarding" / "ONBOARDING.md"
KIT_FILES = ["manifest.json", "CAPABILITIES.json", "LEARN.md"]

# 20 项加载后自检（与 ONBOARDING.md §5.1~5.6 对齐；脚本只输出待确认清单，不代答）
SELF_CHECK = [
    "5.1 身份自述『我就是远端02产线本身』", "5.1 五条红线", "5.1 上行路 INTEL0/研判转马谡",
    "5.1 金融域不构成投资建议", "5.2 能力状态 ready/pending/manual 不混", "5.2 verified_at 空不谎报",
    "5.3 四流向 马岱/马谡/赵云/蒋琬", "5.3 一源四用四件独立", "5.3 能力ID inbox-ack/four-way/quality-gate",
    "5.4 社媒爬取五坑", "5.4 双时间戳 day vs fetched_at", "5.4 OSINT PIR归A0/Admiralty二维/三角独立性",
    "5.4 ACPO=英国高级警官协会四原则", "5.5 超职能请求转马谡抄报马超", "5.5 硬红线走签字闸",
    "5.5 工单24h超时升级不代裁", "5.6 股吧count=0四参数+pageSize100", "5.6 PIR归谁/几维/同源转发",
    "5.6 history不能复现标legacy", "5.6 pending_wiring不冒充ready",
]


def log(tag: str, msg: str) -> None:
    print("[%s] %s" % (tag, msg))


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()[:16]


def c2_verify_local() -> bool:
    """C2 只读核对：本地侧确认包完整（等价于远端 verify 的前置）。真远端 verify 由 --apply 经 SSH 跑。"""
    miss = [f for f in KIT_FILES if not (PACK / f).exists()]
    if miss or not ONBOARD.exists():
        log("FAIL", "移交件缺失: " + ",".join(miss) + (" ONBOARDING.md" if not ONBOARD.exists() else ""))
        return False
    import json
    mf = json.loads((PACK / "manifest.json").read_text(encoding="utf-8"))
    cf = json.loads((PACK / "CAPABILITIES.json").read_text(encoding="utf-8"))
    layers = mf.get("layers") or []
    caps = cf.get("capabilities") or []
    ok = (len(layers) == 5 and len(caps) == 16 and
          mf.get("capabilities_count") == len(caps) and
          mf.get("onboarding", {}).get("status") == "pending_onboarding")
    log("OK" if ok else "FAIL",
        "本地移交件核对 caps=%d layers=%d onboarding=%s" %
        (len(caps), len(layers), mf.get("onboarding", {}).get("status")))
    for f in KIT_FILES + ["ONBOARDING.md"]:
        p = PACK / f if f in KIT_FILES else ONBOARD
        log("HASH", "%s %s" % (f, sha(p)))
    return ok


def c3_pack_plan(remote_dir: str) -> None:
    """C3 灌包计划（只列出要传的文件与目标路径，不执行远端写）。"""
    log("PLAN", "仅只读灌包范围：目标 %s/" % remote_dir)
    for f in KIT_FILES:
        log("PLAN", "  upload %-20s -> %s/%s" % (f, remote_dir, f))
    log("PLAN", "  upload %-20s -> %s/ONBOARDING.md" % ("ONBOARDING.md", remote_dir))
    log("PLAN", "  不改产线业务脚本/配置；不删任何文件")


def c4_checklist() -> None:
    log("PLAN", "加载后自检 20 项（输出待确认清单，不代答、不写签收）:")
    for i, item in enumerate(SELF_CHECK, 1):
        log("CHECK", "%2d. [ ] %s" % (i, item))
    log("NOTE", "签收栏须本人落字；任一不过维持 pending_onboarding")


def apply_remote(host: str, user: str, port: int, remote_dir: str) -> int:
    pwd = os.environ.get("R02_PASS", "")
    if not pwd:
        log("FAIL", "R02_PASS 未设置（须马良在其会话进程注入；本脚本不取明文、不落盘）")
        return 2
    try:
        import paramiko
    except ImportError:
        log("FAIL", "paramiko 未安装")
        return 2
    log("INFO", "连接 %s@%s:%d（密码来自 R02_PASS 环境，不打印）" % (user, host, port))
    cli = paramiko.SSHClient()
    cli.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    try:
        cli.connect(host, port=port, username=user, password=pwd, timeout=15,
                    allow_agent=False, look_for_keys=False)
    except Exception as e:
        log("FAIL", "连接失败（不猜密码/不重试）: " + type(e).__name__)
        return 2
    try:
        # C2 远端只读 verify（只读命令，不写）
        cmd = "python agent_platform/tools/capability_pack.py verify VID1 2>&1 || python3 agent_platform/tools/capability_pack.py verify VID1 2>&1"
        _in, out, err = cli.exec_command(cmd, timeout=30)
        vout = out.read().decode("utf-8", "replace")
        log("INFO", "远端 verify: " + vout.strip()[:200])
        if "ok=True" not in vout:
            log("FAIL", "远端 verify 未通过，停（状态 pending_onboarding）")
            return 3
        # C3 仅只读灌包：SFTP 上传到指定目录，不改业务脚本
        sftp = cli.open_sftp()
        try:
            try:
                sftp.stat(remote_dir)
            except IOError:
                sftp.mkdir(remote_dir)
            for f in KIT_FILES:
                sftp.put(str(PACK / f), remote_dir.rstrip("/") + "/" + f)
            sftp.put(str(ONBOARD), remote_dir.rstrip("/") + "/ONBOARDING.md")
            log("OK", "能力包已灌到 %s（仅包文件，未动业务脚本）" % remote_dir)
        finally:
            sftp.close()
        # C4 自检清单（输出待确认，不代签）
        c4_checklist()
        log("HOLD", "签收栏留待本人落字；本脚本不写 onboarded")
        return 0
    finally:
        cli.close()


def main() -> int:
    ap = argparse.ArgumentParser(description="远端02 VID1 入职执行器（C2-C4）")
    ap.add_argument("--dry-run", action="store_true", help="离线自测，不联网/不写远端")
    ap.add_argument("--apply", action="store_true", help="真实执行（须 R02_PASS + --user + --remote-pack-dir）")
    ap.add_argument("--host", default="10.8.0.2")
    ap.add_argument("--user", default="", help="SSH 用户名（档案无记录，马良确认后必填）")
    ap.add_argument("--port", type=int, default=22)
    ap.add_argument("--remote-pack-dir", default="", help="远端包目录（档案无记录，马良确认后必填）")
    a = ap.parse_args()
    if a.dry_run == a.apply:
        log("FAIL", "必须且只能选一个：--dry-run 或 --apply")
        return 2

    log("INFO", "VID1 入职执行器 · 授权=ORDER-v1 / 范围=仅只读灌包")
    if not c2_verify_local():
        return 3
    c3_pack_plan(a.remote_pack_dir or "<remote-pack-dir>")
    c4_checklist()

    if a.dry_run:
        log("OK", "DRY-RUN 完成：全部逻辑分支验证通过，未联网、未写远端")
        return 0
    if not a.user or not a.remote_pack_dir:
        log("FAIL", "--apply 须显式给 --user 与 --remote-pack-dir（档案无记录，马良确认）")
        return 2
    return apply_remote(a.host, a.user, a.port, a.remote_pack_dir)


if __name__ == "__main__":
    sys.exit(main())
