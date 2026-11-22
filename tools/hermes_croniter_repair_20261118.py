#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""hermes 内置 Python 运行时 croniter 后置修复（幂等）
================================================================================
为什么需要它
------------
hermes 的 cron 面（`hermes cron create/list/...`）依赖 croniter。hermes 自带两个
内置 Python 运行时，它们不是 venv，`hermes update` 会整目录替换：

    C:\\Users\\t\\.hermes\\tools\\python-3.14.9+20261021-win32-x64\\python.exe
    C:\\Users\\t\\.hermes\\tools\\python-3.14.7+20260901-win32-x64\\python.exe

替换后 croniter 丢失，症状：
    hermes cron create ...  ->  ValueError: Cron expressions require 'croniter' package

hermes 没有“更新后执行用户脚本”的公开 hook：
  * `hermes_cli/post_update.py` 的 HOME_STEPS 是代码内步骤，改它等于改 hermes
    源码，下一次 update 就被覆盖——不能用来防 update。
  * `~/.hermes/hooks/` 是 shell hook 目录，但 shell hook 的 allow-list 只覆盖
    agent 生命周期事件（on_session_start 等），且需改 config.yaml 放开
    HERMES_ACCEPT_HOOKS，而 config.yaml 属于禁改范围。
所以正确形态就是本脚本：独立、幂等、可重复跑，更新后跑一次即复位。

调用方式（任选其一，效果相同）
------------------------------
  1) 推荐——用 py312 跑（py312 不随 hermes 更新，pip 由它驱动装到目标运行时）：
     C:\\项目\\py312\\python.exe "C:\\项目\\老田的AI助手\\tools\\hermes_croniter_repair_20261118.py"

  2) 只看不装（体检）：
     C:\\项目\\py312\\python.exe "C:\\项目\\老田的AI助手\\tools\\hermes_croniter_repair_20261118.py" --dry-run

  3) 只修指定运行时：
     ... hermes_croniter_repair_20261118.py --target "C:\\Users\\t\\.hermes\\tools\\python-3.14.7+20260901-win32-x64\\python.exe"

  4) 让它在每次开机后自动复位一次（需要老田批准 L2 后才执行；默认不要自动注册）：
     schtasks /Create /TN "Hermes-CroniterRepair" /SC ONLOGON /RL LIMITED ^
       /TR "\"C:\\项目\\py312\\python.exe\" \"C:\\项目\\老田的AI助手\\tools\\hermes_croniter_repair_20261118.py\" --quiet"

     （PowerShell 等价写法见脚本末尾 --print-task-cmd 的输出。）

行为
----
* 自动发现 `~/.hermes/tools/python-*/python.exe` 全部运行时（update 换了版本号也覆盖）。
* 额外探测 `~/AppData/Local/hermes/bin/hermes.exe` / `hermes.cmd` 实际指向哪个运行时，
  并标记它为 ACTIVE —— 它是 `hermes cron ...` 真正用的那一个。
* 每个运行时：`import croniter` → 失败则 `<该运行时> -m pip install croniter==7.0.0`
  → 再 `import croniter` 验证。安装前把该运行时的 `pip freeze` 与路径记进日志。
* 幂等：已装则跳过（不联网、不写盘）。重复跑安全。
* 退出码：0 = 全部运行时最终可用；1 = 至少一个仍不可用（需人工看日志）。

日志：C:\\Temp\\hermes_croniter_repair_<YYYYMMDD_HHMMSS>.log
作者：ops-reliability · 2026-11-18 · 智策数据仓运维
================================================================================
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path

# 本机控制台代码页是 936（GBK），但调用方（DSH / 日志采集）按 UTF-8 解码。
# 不强制 UTF-8 就会出现中文乱码，所以先把 stdout/stderr 钉到 utf-8。
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

# pythonw.exe / 无控制台的计划任务里 sys.stdout 是 None —— 直接 print() 会抛
# AttributeError 把脚本打死（这是 ONLOGON 计划任务用 pythonw 时的真实形态）。
# 换成 /dev/null：全程仍完整落盘到 C:\Temp 的日志文件，只是不再打到“屏幕”。
if sys.stdout is None:
    sys.stdout = open(os.devnull, "w", encoding="utf-8")
if sys.stderr is None:
    sys.stderr = sys.stdout

HERMES_HOME = Path(os.environ.get("HERMES_HOME") or (Path.home() / ".hermes"))
PIN = "croniter==7.0.0"
PROBE_TIMEOUT = 60
PIP_TIMEOUT = 300


# --------------------------------------------------------------------------- 日志
def _log_dir() -> Path:
    for cand in (Path(r"C:\Temp"), Path(tempfile.gettempdir())):
        try:
            cand.mkdir(parents=True, exist_ok=True)
            return cand
        except OSError:
            continue
    return Path(tempfile.gettempdir())


class Log:
    def __init__(self) -> None:
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        self.path = _log_dir() / f"hermes_croniter_repair_{stamp}.log"
        self._fh = open(self.path, "w", encoding="utf-8", newline="\n")

    def __call__(self, msg: str = "") -> None:
        print(msg)
        self._fh.write(msg + "\n")
        self._fh.flush()

    def close(self) -> None:
        self._fh.close()


# ------------------------------------------------------------------ 运行时发现
def _bin_runtimes() -> dict[str, str]:
    """hermes.exe / hermes.cmd 里硬编码的 python 路径 → 与 tools 下实际存在的对齐。"""
    found: dict[str, str] = {}
    bin_dir = HERMES_HOME.parent / "AppData" / "Local" / "hermes" / "bin"
    for name in ("hermes.cmd", "hermes.exe"):
        p = bin_dir / name
        if not p.is_file():
            continue
        try:
            raw = p.read_bytes()
        except OSError:
            continue
        for m in re.finditer(rb"python-3\.\d+\.\d+[+0-9a-z]*-win32-x64\\python\.exe", raw):
            rel = m.group(0).decode("ascii", "replace").replace("\\\\", "\\")
            full = HERMES_HOME / "tools" / rel
            found.setdefault(str(full), f"{name} 声明")
    return found


def discover_runtimes() -> tuple[list[Path], set[Path]]:
    """返回 (全部运行时列表, ACTIVE 运行时集合)。"""
    declared = _bin_runtimes()
    paths: dict[str, Path] = {}
    for p in sorted((HERMES_HOME / "tools").glob("python-*/python.exe")):
        paths[str(p)] = p
    for k in declared:
        kp = Path(k)
        if kp.is_file():
            paths.setdefault(str(kp), kp)
    active = {Path(k) for k in declared if Path(k).is_file()}
    return [paths[k] for k in sorted(paths)], active


# ---------------------------------------------------------------------- 探测/安装
def probe(py: Path) -> dict:
    """探测一个运行时。

    返回 {"import_ok": bool, "detail": str, "need_install": bool}
    need_install 只在「import croniter / from croniter import croniter 失败」时为 True；
    冒烟表达式跑不通属于包内部问题，不该靠重装解决，只记录。
    """
    code = (
        "import sys, json\n"
        "r = {'py': sys.version.split()[0]}\n"
        "try:\n"
        "    import croniter\n"
        "    from croniter import croniter as _C\n"
        "    r['import_ok'] = True\n"
        "except Exception as e:\n"
        "    r['import_ok'] = False\n"
        "    r['import_err'] = '%s: %s' % (type(e).__name__, e)\n"
        "    print(json.dumps(r)); sys.exit(0)\n"
        "try:\n"
        "    from importlib.metadata import version as _v\n"
        "    r['version'] = _v('croniter')\n"
        "except Exception:\n"
        "    r['version'] = getattr(croniter, '__version__', '?')\n"
        "try:\n"
        "    import datetime as _dt\n"
        "    r['smoke'] = _C('30 6 * * *', _dt.datetime(2026, 11, 18, 6, 0)).get_next(_dt.datetime).isoformat()\n"
        "except Exception as e:\n"
        "    r['smoke_err'] = '%s: %s' % (type(e).__name__, e)\n"
        "print(json.dumps(r))\n"
    )
    try:
        r = subprocess.run(
            [str(py), "-c", code],
            capture_output=True, text=True, timeout=PROBE_TIMEOUT,
            stdin=subprocess.DEVNULL,  # Windows pytest/管道下的 WinError 6 防护
        )
    except Exception as exc:  # noqa: BLE001
        return {"import_ok": False, "need_install": True,
                "detail": f"无法执行: {type(exc).__name__}: {exc}"}
    line = ((r.stdout or "").strip().splitlines() or [""])[-1]
    try:
        info = json.loads(line)
    except ValueError:
        return {"import_ok": False, "need_install": True,
                "detail": (line or (r.stderr or "").strip() or f"exit={r.returncode}")}
    if not info.get("import_ok"):
        return {"import_ok": False, "need_install": True,
                "detail": f"python {info.get('py')} / {info.get('import_err')} / 需安装"}
    detail = f"python {info.get('py')} / croniter {info.get('version')}"
    if info.get("smoke"):
        detail += f" / 冒烟 next={info['smoke']}"
    elif info.get("smoke_err"):
        detail += f" / 冒烟失败({info['smoke_err']})"
    return {"import_ok": True, "need_install": False, "detail": detail}


def pip_freeze(py: Path) -> list[str]:
    try:
        r = subprocess.run(
            [str(py), "-m", "pip", "freeze", "--disable-pip-version-check"],
            capture_output=True, text=True, timeout=PIP_TIMEOUT,
            stdin=subprocess.DEVNULL,
        )
        return [ln for ln in (r.stdout or "").splitlines() if ln.strip()]
    except Exception as exc:  # noqa: BLE001
        return [f"<pip freeze 失败: {exc}>"]


def pip_install(py: Path, log: Log) -> tuple[bool, str]:
    cmd = [str(py), "-m", "pip", "install", "--disable-pip-version-check", PIN]
    log(f"      $ {' '.join(cmd)}")
    try:
        r = subprocess.run(
            cmd, capture_output=True, text=True, timeout=PIP_TIMEOUT,
            stdin=subprocess.DEVNULL,
        )
    except Exception as exc:  # noqa: BLE001
        return False, f"pip 调用异常: {type(exc).__name__}: {exc}"
    tail = ((r.stdout or "") + (r.stderr or "")).strip().splitlines()
    for ln in tail[-6:]:
        log(f"        | {ln}")
    return r.returncode == 0, f"pip exit={r.returncode}"


# ------------------------------------------------------------------------ main
def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="hermes 内置 Python 运行时 croniter 幂等修复")
    ap.add_argument("--target", action="append", default=[], help="额外/指定运行时 python.exe，可重复")
    ap.add_argument("--dry-run", action="store_true", help="只体检不安装")
    ap.add_argument("--quiet", action="store_true", help="少打印（给计划任务用）")
    ap.add_argument("--print-task-cmd", action="store_true", help="打印开机自启注册命令后退出")
    args = ap.parse_args(argv)

    if args.print_task_cmd:
        # 固定用 py312（不随 hermes 更新被替换），不要 shutil.which("python")——
        # 本机 PATH 里的 python 可能解析到 C:\PythonSilent\python.exe，不是我们要的。
        cand = Path(r"C:\项目\py312\pythonw.exe")
        if not cand.is_file():
            cand = Path(r"C:\项目\py312\python.exe")
        if not cand.is_file():
            cand = Path(sys.executable)
        print(
            'schtasks /Create /TN "Hermes-CroniterRepair" /SC ONLOGON /RL LIMITED '
            f'/TR "\\"{cand}\\" \\"{Path(__file__).resolve()}\\"" /F'
        )
        print("# 提示：pythonw.exe 无控制台窗口；脚本日志仍写 C:\\Temp\\hermes_croniter_repair_*.log")
        print("# 如要每 30 分钟兜底，再追加一条 /SC MINUTE /MO 30 的任务（同 /TR）")
        return 0

    log = Log()
    log(f"=== hermes croniter 后置修复 === {datetime.now():%Y-%m-%d %H:%M:%S}")
    log(f"日志: {log.path}")
    log(f"HERMES_HOME: {HERMES_HOME}")
    log(f"目标包: {PIN}   dry_run={args.dry_run}")

    runtimes, active = discover_runtimes()
    for extra in args.target:
        p = Path(extra)
        if p.is_file() and p not in runtimes:
            runtimes.append(p)
    if not runtimes:
        log("[FATAL] 未发现任何 hermes 内置 Python 运行时（~/.hermes/tools/python-*/python.exe）")
        log.close()
        return 1

    log(f"发现 {len(runtimes)} 个运行时，{len(active)} 个被 hermes launcher 声明为 ACTIVE:")
    for p in runtimes:
        log(f"  - {p}   {'[ACTIVE]' if p in active else ''}".rstrip())

    results: dict[str, dict] = {}
    for py in runtimes:
        tag = py.parent.name
        log("")
        log(f"--- {tag} {'[ACTIVE]' if py in active else ''} ---")
        log(f"    路径: {py}")

        before = pip_freeze(py)
        log(f"    安装前包清单({len(before)} 项): {', '.join(before) if before else '<空>'}")

        res1 = probe(py)
        ok, detail = res1["import_ok"], res1["detail"]
        if ok:
            log(f"    现状: 已具备 -> {detail}  (无需处理)")
            results[tag] = {"path": str(py), "active": py in active, "action": "skip",
                            "before": before, "after": before, "detail": detail}
            continue

        log(f"    现状: 缺失或缺依赖 -> {detail}")
        if args.dry_run:
            log("    处理: --dry-run，跳过安装")
            results[tag] = {"path": str(py), "active": py in active, "action": "dry-run-missing",
                            "before": before, "after": before, "detail": detail}
            continue

        log("    处理: pip install")
        inst_ok, inst_detail = pip_install(py, log)
        if not inst_ok and "==" in PIN:
            log(f"    {inst_detail} —— 退回不锁版本重试一次")
            cmd_fallback = [str(py), "-m", "pip", "install", "--disable-pip-version-check", "croniter"]
            log(f"      $ {' '.join(cmd_fallback)}")
            r = subprocess.run(cmd_fallback, capture_output=True, text=True,
                               timeout=PIP_TIMEOUT, stdin=subprocess.DEVNULL)
            for ln in ((r.stdout or "") + (r.stderr or "")).strip().splitlines()[-6:]:
                log(f"        | {ln}")
            inst_detail = f"fallback pip exit={r.returncode}"

        after = pip_freeze(py)
        res2 = probe(py)
        ok2, detail2 = res2["import_ok"], res2["detail"]
        log(f"    验证: {'PASS' if ok2 else 'FAIL'} -> {detail2}   ({inst_detail})")
        log(f"    安装后包清单({len(after)} 项): {', '.join(after) if after else '<空>'}")
        results[tag] = {"path": str(py), "active": py in active,
                        "action": "installed" if ok2 else "install-failed",
                        "before": before, "after": after, "detail": detail2}

    broken = [t for t, r in results.items() if r["action"] == "install-failed"]
    active_broken = [
        str(p) for p in active
        if results.get(p.parent.name, {}).get("action") == "install-failed"
    ]

    log("")
    log("=== 汇总 ===")
    for tag, r in results.items():
        flag = "OK  " if r["action"] in ("skip", "installed") else ("DRY " if r["action"] == "dry-run-missing" else "FAIL")
        log(f"  [{flag}] {tag:<40} {r['action']:<16} {'ACTIVE' if r['active'] else '':<7} {r['detail']}")
    if active_broken:
        log("  [!!] ACTIVE 运行时仍缺 croniter —— hermes cron create 会报 ValueError")
        for p in active_broken:
            log(f"       {p}")
    summary = json.dumps({"generated_at": datetime.now().isoformat(timespec="seconds"),
                          "pin": PIN, "results": results}, ensure_ascii=False, indent=2)
    side = log.path.with_suffix(".json")
    side.write_text(summary, encoding="utf-8")
    log(f"机读结果: {side}")

    log.close()
    return 1 if broken or (active_broken and not args.dry_run) else 0


if __name__ == "__main__":
    sys.exit(main())
