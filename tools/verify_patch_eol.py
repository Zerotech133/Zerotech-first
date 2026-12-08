# -*- coding: utf-8 -*-
"""patch 落地后的行尾纯度验收（2026-12-08 军师席）

问题
----
tools/legion_worker.py `_patch_bytes()` 把模型的 old/new 落到字节层时：

    new_b = new.replace("\\r\\n", "\\n").replace("\\n", e.decode()).encode("utf-8")

只处理了 CRLF，**孤立 \\r（CR 后不跟 LF）会原样存活**。结果文件变成 mixed 行尾，
pre-commit 的 wb-eol 直接拒单：

    提交被拒绝：1 个文件的行尾与 .gitattributes 声明不一致
      agent_platform/a0_agent.py   期望 LF（attr: text eol=lf），实际 w/mixed
    [wb-eol] 已阻断。

对照：**同文件的 create 路径（L908）是处理了的**
    lf = content.replace("\\r\\n", "\\n").replace("\\r", "\\n")
即 patch 路径与 create 路径不一致 —— 少了一步。

实测代价：D-20261208-003（route_chat）连续 4 次 commit_failed，
直到 D-20261208-004 把 commit_failed 的 detail 从 [:200] 放宽到 [:800]，
才露出真因是 wb-eol 而不是钩子崩溃。

判据
----
E1  new 含孤立 \\r 时，落地结果里**不得出现任何孤立 \\r**（每个 \\r 必须紧跟 \\n）
E2  LF 目标文件 + 任意 new → 结果里完全不含 \\r
E3  CRLF 目标文件 + 任意 new → 结果里不含孤立 \\r（允许 CRLF）
E4  正常用例（new 无 \\r）结果与目标文件主行尾一致（回归，不许改坏）

用法
----
    python -X utf8 tools/verify_patch_eol.py
    python -X utf8 tools/verify_patch_eol.py --repo <worktree 根>

退出码：0 通过 / 1 有孤立 CR / 2 前置失败
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


def _lone_cr(b: bytes) -> int:
    """统计「不紧跟 LF 的 CR」个数。"""
    n = 0
    for i, ch in enumerate(b):
        if ch == 0x0D and (i + 1 >= len(b) or b[i + 1] != 0x0A):
            n += 1
    return n


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="patch 落地后的行尾纯度验收")
    ap.add_argument("--repo", default=str(REPO))
    a = ap.parse_args(argv)

    repo = Path(a.repo)
    sys.path.insert(0, str(repo / "tools"))
    try:
        import legion_worker as LW  # noqa: PLC0415
    except Exception as e:  # noqa: BLE001
        print("[前置失败] 导入 legion_worker 失败：%s: %s" % (type(e).__name__, e))
        return 2
    if not hasattr(LW, "_patch_bytes"):
        print("[前置失败] legion_worker 没有 _patch_bytes")
        return 2

    OK_OLD = "return OllamaLLM().chat(persona, user, model=model)\n"
    fails, notes = [], []

    # ---- E1 / E2：LF 目标文件 + new 里带孤立 CR ----
    lf_raw = ("def f():\n    if model.startswith(\"ollama/\"):\n        model = model.split(\"/\", 1)[1]\n"
              "    return OllamaLLM().chat(persona, user, model=model)\n    return None\n").encode()
    new_lone = ("    if model and \"/\" in model:\r        raise LLMError\r"
                "    return OllamaLLM().chat(persona, user, model=model)\n")
    try:
        _old_b, new_b = LW._patch_bytes(lf_raw, OK_OLD, new_lone, "probe.py")
    except Exception as e:  # noqa: BLE001
        fails.append("E1 _patch_bytes 抛错：%s: %s（不应因行尾问题拒绝）" % (type(e).__name__, e))
        new_b = b""
    if new_b:
        n_lone = _lone_cr(new_b)
        n_cr = new_b.count(b"\r")
        if n_lone:
            fails.append("E1 new 含孤立 \\r 时，落地结果仍有 %d 个孤立 CR（mixed 行尾的根源）" % n_lone)
        else:
            notes.append("E1 new 含孤立 \\r → 落地结果无孤立 CR ✓")
        if n_cr:
            fails.append("E2 LF 目标文件的结果里仍含 %d 个 CR（应全 LF）" % n_cr)
        else:
            notes.append("E2 LF 目标文件 → 结果全 LF ✓")

    # ---- E3：CRLF 目标文件 ----
    crlf_raw = lf_raw.replace(b"\n", b"\r\n")
    try:
        _o, new_b2 = LW._patch_bytes(crlf_raw, OK_OLD, new_lone, "probe.py")
        n_lone2 = _lone_cr(new_b2)
        if n_lone2:
            fails.append("E3 CRLF 目标文件的结果里仍有 %d 个孤立 CR" % n_lone2)
        else:
            notes.append("E3 CRLF 目标文件 → 无孤立 CR（允许 CRLF）✓")
    except Exception as e:  # noqa: BLE001
        fails.append("E3 CRLF 用例抛错：%s: %s" % (type(e).__name__, e))

    # ---- E4：正常用例回归 ----
    try:
        _o, new_b3 = LW._patch_bytes(lf_raw, OK_OLD,
                                     "    return OllamaLLM().chat(persona, user, model=model)\n",
                                     "probe.py")
        if new_b3.count(b"\r") == 0 and b"\n" in new_b3:
            notes.append("E4 正常用例（无 \\r）结果仍为 LF ✓")
        else:
            fails.append("E4 正常用例被改坏：CR=%d" % new_b3.count(b"\r"))
    except Exception as e:  # noqa: BLE001
        fails.append("E4 正常用例抛错：%s: %s" % (type(e).__name__, e))

    for x in notes:
        print("  [OK]   %s" % x)
    for x in fails:
        print("  [FAIL] %s" % x)
    print()
    if fails:
        print("行尾不纯：%d 条不满足。落地前应把 CRLF 与孤立 CR 一并归一为目标文件主行尾。" % len(fails))
        return 1
    print("全部通过：patch 落地后不留孤立 CR，LF/CRLF 各自归一，正常用例无回归")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
