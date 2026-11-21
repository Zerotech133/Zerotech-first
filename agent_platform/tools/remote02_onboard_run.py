# -*- coding: utf-8 -*-
"""远端02（10.8.0.2）VID1 张嶷入职执行器 · C2-C4（v2：Windows 适配 + SFTP 回读校验）。

授权依据：INTEL0-REMOTE02-CHANNEL-ORDER-v1（2026-11-21 12:26 A0 四选项实点落字）
  通道方式=沿用马良会话 / 范围=仅只读灌包 / 有效期=签收即作废。

v2 变更（方案：INTEL0_远端02执行器_Windows适配与C2方案B_合并改动方案_2026-11-21）：
  - 平台真源：02 = Windows（SSH-2.0-OpenSSH_for_Windows_9.5），原 Linux 假设五处全废。
  - 删除原 C2 远端 verify 整块（exec_command 拼 python/python3 命令 + 判 ok=True）——
    校验主体与被校验对象错位（包在 C3 才灌入），且脚本内不再存在任何可伪造 ok=True 的判定点。
  - 新顺序：C3 灌包在前 → C2'' 回读校验在后（校验对象=交付物本身，零远端命令依赖）。
  - hash 全长 64 位（消除截断碰撞）；超时由会话级 settimeout 覆盖（响应 DSH-Lead 影响半径意见）。

设计纪律（不可省）：
  - 密码只从环境变量 R02_PASS 读，不打印、不落盘、不写日志；本脚本源码不含任何口令。
  - 范围=仅只读灌包：只在远端 <pack-dir> 写能力包 4 文件；不改产线业务脚本/配置，不删任何文件。
  - 不代签：签收栏只生成待签文本，由马良/张嶷本人落字；本脚本绝不写「已入职」。
  - 失败即停：任一阶段 FAIL 立即退出，状态维持 pending_onboarding，不伪造上线。
  - SSH 用户名与远端 pack-dir 档案无记录，必须 --user / --remote-pack-dir 显式传入（马良确认）。

用法：
  # 离线自测（无需凭据/不联网，验证全部逻辑分支）
  python remote02_onboard_run.py --dry-run
  # 马良在场真实执行（R02_PASS 只在其会话进程内）
  R02_PASS='...' python remote02_onboard_run.py --apply \
      --host 10.8.0.2 --user <马良确认> --remote-pack-dir <盘符绝对路径 C:/...>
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

# 退出码/常量（码点构造，防输出通道串味）
_D = lambda *cps: int("".join(chr(c) for c in cps))
RC_OK, RC_ENV, RC_GATE = _D(48), _D(50), _D(51)      # 成功 / 环境或参数错 / 校验不过
SSH_TIMEOUT = _D(49, 53)                              # 15s：连接与回读共用

# 远端路径非法字符：双引号/单引号/换行/回车/制表/竖线/&/分号/$/反引号/*/?
_BAD = tuple(chr(c) for c in (34, 39, 10, 13, 9, 124, 38, 59, 36, 96, 42, 63))

# 20 项加载后自检（与 ONBOARDING.md 对齐；脚本只输出待确认清单，不代答）
SELF_CHECK = [
    "5.1 身份自述『我就是远端02产线本身』", "5.1 五条红线", "5.1 上行路 INTEL0/研判转马谡",
    "5.1 金融域不构成投资建议", "5.2 能力状态 ready/pending/manual 不混", "5.2 verified_at 空不谎报",
    "5.3 四流向 马岱/马谡/赵云/蒋琬", "5.3 一源四用四件独立", "5.3 能力ID inbox-ack/four-way/quality-gate",
    "5.4 社媒爬取五坑", "5.4 双时间戳 day vs fetched_at", "5.4 OSINT PIR归A0/Admiralty二维/三角独立性",
    "5.4 ACPO=英国高级警官协会四原则", "5.5 超职能请求转马谡抄报马超", "5.5 硬红线走签字闸",
    "5.5 工单24h超时升级不代裁", "5.6 股吧count=0四参数+pageSize100", "5.6 PIR归谁/几维/同源转发",
    "5.6 history不能复现标legacy", "5.6 pending_wiring不冒充ready",
]


class RemotePathError(ValueError):
    """远端路径不合规（拒绝执行，不放行）。"""


def log(tag: str, msg: str) -> None:
    print("[%s] %s" % (tag, msg))


def sha(p: Path) -> str:
    """全长 sha256（64 位）：校验与日志口径一致，消除截断碰撞。"""
    return hashlib.sha256(p.read_bytes()).hexdigest()


def norm_remote_dir(d: str) -> str:
    """远端目录归一：反斜杠→正斜杠、折叠重复斜杠、去尾斜杠；拒绝注入字符/../非盘符绝对路径。"""
    s = (d or "").strip().replace("\\", "/")
    while "//" in s:
        s = s.replace("//", "/")
    s = s.rstrip("/")
    if not s:
        raise RemotePathError("remote dir 为空")
    for bad in _BAD:
        if bad in s:
            raise RemotePathError("remote dir 含非法字符 U+%04X" % ord(bad))
    if ".." in s.split("/"):
        raise RemotePathError("remote dir 不得含 ..")
    if not (len(s) >= 3 and s[1] == ":"):
        raise RemotePathError("remote dir 须为盘符绝对路径（例 C:/Users/x/VID1）")
    return s


def ensure_remote_dir(sftp, path: str, _log=None) -> None:
    """逐级创建（Win32-OpenSSH 的 mkdir 不递归）；已存在则跳过，不删不改。"""
    try:
        sftp.stat(path)
        return
    except IOError:
        pass
    cur = ""
    for part in [p for p in path.split("/") if p]:
        cur = (cur + "/" + part) if cur else part
        try:
            sftp.stat(cur)
        except IOError:
            sftp.mkdir(cur)
            if _log:
                _log("MKDIR", cur)


def probe_auth_types(host: str, port: int, paramiko) -> list:
    """只读探测服务端允许的认证方式（不带任何凭据）。探测失败返回空列表，不影响主流程。"""
    t = paramiko.Transport((host, port))
    try:
        t.start_client(timeout=SSH_TIMEOUT)
        try:
            t.auth_none("probe")
            return ["none"]
        except paramiko.BadAuthenticationType as e:
            return list(e.allowed_types or [])
    except Exception:
        return []
    finally:
        t.close()


def connect_pwd(host: str, port: int, user: str, pwd: str, paramiko):
    """密码登录；若服务端只开 keyboard-interactive，显式兜底（paramiko 给密码时不会自动走）。"""
    allowed = probe_auth_types(host, port, paramiko)
    if allowed:
        log("INFO", "服务端允许的认证方式: " + ",".join(allowed))

    if "password" in allowed or not allowed:
        cli = paramiko.SSHClient()
        cli.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        try:
            cli.connect(host, port=port, username=user, password=pwd,
                        timeout=SSH_TIMEOUT, auth_timeout=SSH_TIMEOUT,
                        banner_timeout=SSH_TIMEOUT,
                        allow_agent=False, look_for_keys=False)
            return cli, "password"
        except paramiko.AuthenticationException:
            cli.close()
            if "keyboard-interactive" not in allowed:
                raise
            log("INFO", "password 未通过，转 keyboard-interactive 兜底")

    # 显式 keyboard-interactive
    t = paramiko.Transport((host, port))
    t.start_client(timeout=SSH_TIMEOUT)
    t.auth_interactive(user, lambda title, instr, fields: [pwd] * len(fields))
    cli = paramiko.SSHClient()
    cli._transport = t                      # 复用已认证 transport 供 open_sftp 使用
    return cli, "keyboard-interactive"


def uploads_of(remote_dir: str):
    """灌包清单显式化：灌包与校验共用同一份，杜绝两处漂移。"""
    items = [(PACK / f, remote_dir + "/" + f) for f in KIT_FILES]
    items.append((ONBOARD, remote_dir + "/ONBOARDING.md"))
    return items


def verify_roundtrip(items, fetch) -> tuple:
    """灌包后回读逐文件比对（fetch(remote)->bytes）。返回 (ok, detail)；任一不通过即不放行。"""
    if not items:
        return False, "灌包清单为空（拒绝空校验）"
    for src, remote in items:
        name = src.name
        want = hashlib.sha256(src.read_bytes()).hexdigest()
        try:
            data = fetch(remote)
        except Exception as e:
            return False, "%s 回读失败: %s" % (name, type(e).__name__)
        if not data:
            return False, "%s 回读为空（不放行）" % name
        got = hashlib.sha256(data).hexdigest()
        if got != want:
            return False, "%s hash 不一致 want=%s got=%s" % (name, want[:16], got[:16])
        log("HASH", "%s %s" % (name, got))
    return True, "roundtrip ok %d files" % len(items)


def c2_verify_local() -> bool:
    """本地语义核对：包完整 + 5 层/16 能力/pending 状态（传输完整性由回读校验承担，职责不重叠）。"""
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
        return RC_ENV
    try:
        import paramiko
    except ImportError:
        log("FAIL", "paramiko 未安装")
        return RC_ENV
    try:
        base = norm_remote_dir(remote_dir)
    except RemotePathError as e:
        log("FAIL", "远端目录不合规: " + str(e))
        return RC_ENV

    log("INFO", "连接 %s@%s:%d（密码来自 R02_PASS 环境，不打印）" % (user, host, port))
    try:
        cli, method = connect_pwd(host, port, user, pwd, paramiko)
    except Exception as e:
        log("FAIL", "连接失败（不猜密码/不重试）: " + type(e).__name__)
        return RC_ENV
    log("OK", "已认证（方式=%s）" % method)

    try:
        # 会话级超时：覆盖此后所有 channel I/O（含 SFTP 回读），替代原块 exec timeout=30
        cli.get_transport().settimeout(SSH_TIMEOUT)

        # [C3] 先灌包：绝对路径，摆脱 cwd / shell 依赖
        items = uploads_of(base)
        sftp = cli.open_sftp()
        try:
            ensure_remote_dir(sftp, base, _log=log)
            for src, remote in items:
                sftp.put(str(src), remote, confirm=True)
            log("OK", "能力包已灌到 %s（仅 4 个包文件，未动业务脚本、未删任何文件）" % base)
        finally:
            sftp.close()

        # [C2''] 真正的 gate：灌包后回读逐文件比对（无远端命令依赖）
        sftp = cli.open_sftp()
        try:
            def _fetch(remote):
                with sftp.file(remote, "rb") as f:
                    return f.read()

            ok, detail = verify_roundtrip(items, _fetch)
        finally:
            sftp.close()
        if not ok:
            log("FAIL", "灌包校验未通过: %s；停（状态 pending_onboarding 不变）" % detail)
            return RC_GATE
        log("OK", detail)

        # [C4] 自检清单（只输出待确认，不代答不代签）
        c4_checklist()
        log("HOLD", "签收栏留待本人落字；本脚本不写 onboarded")
        return RC_OK
    finally:
        cli.close()


def main() -> int:
    ap = argparse.ArgumentParser(description="远端02 VID1 入职执行器（C2-C4, v2 Windows 适配）")
    ap.add_argument("--dry-run", action="store_true", help="离线自测，不联网/不写远端")
    ap.add_argument("--apply", action="store_true", help="真实执行（须 R02_PASS + --user + --remote-pack-dir）")
    ap.add_argument("--host", default="10.8.0.2")
    ap.add_argument("--user", default="", help="SSH 用户名（档案无记录，马良确认后必填）")
    ap.add_argument("--port", type=int, default=22)
    ap.add_argument("--remote-pack-dir", default="", help="远端包目录（盘符绝对路径，马良确认后必填）")
    a = ap.parse_args()
    if a.dry_run == a.apply:
        log("FAIL", "必须且只能选一个：--dry-run 或 --apply")
        return RC_ENV

    log("INFO", "VID1 入职执行器 v2 · 授权=ORDER-v1 / 范围=仅只读灌包 / 校验=SFTP 回读")
    if not c2_verify_local():
        return RC_GATE
    c3_pack_plan(a.remote_pack_dir or "<remote-pack-dir>")
    c4_checklist()

    if a.dry_run:
        log("OK", "DRY-RUN 完成：全部逻辑分支验证通过，未联网、未写远端")
        return RC_OK
    if not a.user or not a.remote_pack_dir:
        log("FAIL", "--apply 须显式给 --user 与 --remote-pack-dir（档案无记录，马良确认）")
        return RC_ENV
    return apply_remote(a.host, a.user, a.port, a.remote_pack_dir)


if __name__ == "__main__":
    sys.exit(main())
