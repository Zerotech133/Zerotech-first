# -*- coding: utf-8 -*-
"""代批断言矩阵（2026-11-25）：把五种拒绝 + 一种通过固化成可复跑脚本。

跑法：
  python -X utf8 tools\\z_verify_proxy.py          # 打 7 行矩阵，rc=0 表示全部符合预期

为什么要这个：代批是「机器代替主官签字」，改一行代码就可能把某道卡放过去。
每次动 dispatch_task 都跑一遍这张表，比看 diff 可靠。
"""
from __future__ import annotations

import argparse
import contextlib
import importlib
import io
import json
import sys
import tempfile
from pathlib import Path

TOOLS = Path(__file__).resolve().parent
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

D = importlib.import_module("dispatch_task")

CASES = []


def _tmp_queue():
    fd = tempfile.NamedTemporaryFile(prefix="z_proxy_", suffix=".jsonl", delete=False)
    fd.close()
    return Path(fd.name)


def _push(tid, desc, level="L1", approver="ARCH1", status="proposed"):
    ev = {"event": "proposed", "tid": tid, "desc": desc, "desc_key": D.desc_key(desc),
          "project": "verify", "assignee": "DOC1", "dept": "研发部", "level": level,
          "approver": approver, "reasons": ["verify"],
          "created_at": "2026-11-25T18:00:00+08:00"}
    D.append(ev)
    if status != "proposed":
        D.append({"event": status, "tid": tid, "by": approver,
                  "at": "2026-11-25T18:01:00+08:00"})


def run_case(name, expect_rc, expect_in, setup, call):
    """setup(q) 建单；call() 执行；比对 rc 与原因关键词。"""
    q = _tmp_queue()
    old = D.QUEUE
    D.QUEUE = q
    try:
        setup()
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc, msg = call()
        out = buf.getvalue()
        blob = msg + out
        ok = (rc == expect_rc) and (expect_in in blob if expect_in else True)
        CASES.append({"case": name, "rc": rc, "expect_rc": expect_rc,
                      "reason": blob.strip().splitlines()[-1][:90] if blob.strip() else "",
                      "pass": ok})
    finally:
        D.QUEUE = old
        try:
            q.unlink()
        except OSError:
            pass


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="代批断言矩阵")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    CASES.clear()   # 同一进程内多次调用必须重置：否则情形数累积（实测 7→14→21），
                    # 恢复后仍红——矩阵自己成了假失败源。

    GOOD = "清理空字段；完成后审计 A 段应为 0。"

    # ① 通过：L1 + 判据 + 本人 + --apply
    run_case("P1 L1+判据+本人 → 通过", 0, "已由 ARCH1 代批",
             lambda: _push("D-V-1", GOOD, approver="ARCH1"),
             lambda: D.proxy_approve("D-V-1", "ARCH1", D.fold()))

    # ② 拒绝：越权（他人代批）
    run_case("R1 他人代批 → 拒绝", 3, "必须是该单审批人",
             lambda: _push("D-V-2", GOOD, approver="ARCH1"),
             lambda: D.proxy_approve("D-V-2", "INTEL0", D.fold()))

    # ③ 拒绝：缺可机检判据
    run_case("R2 缺可机检判据 → 拒绝", 3, "缺可机检验收判据",
             lambda: _push("D-V-3", "把这批数据整理一下就行", approver="ARCH1"),
             lambda: D.proxy_approve("D-V-3", "ARCH1", D.fold()))

    # ④ 拒绝：L2
    run_case("R3 L2 永不代批 → 拒绝", 3, "只有 L1 可代批",
             lambda: _push("D-V-4", GOOD, level="L2", approver="A0"),
             lambda: D.proxy_approve("D-V-4", "A0", D.fold()))

    # ⑤ 拒绝：L3
    run_case("R4 L3 永不代批 → 拒绝", 3, "只有 L1 可代批",
             lambda: _push("D-V-5", GOOD, level="L3", approver="老田"),
             lambda: D.proxy_approve("D-V-5", "老田", D.fold()))

    # ⑥ 拒绝：已批再批（状态机）
    run_case("R5 已批再批 → 拒绝", 3, "只有 proposed 能批",
             lambda: _push("D-V-6", GOOD, approver="ARCH1", status="approved"),
             lambda: D.proxy_approve("D-V-6", "ARCH1", D.fold()))

    # ⑦ 拒绝：超单次上限（走 CLI all，超过 PROXY_MAX_PER_RUN）
    def setup_cap():
        for i in range(D.PROXY_MAX_PER_RUN + 1):
            _push("D-V-C%d" % i, GOOD, approver="ARCH1")

    def call_cap():
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = D.main(["--proxy-approve", "all", "--by", "ARCH1", "--apply"])
        return rc, buf.getvalue()
    run_case("R6 超单次上限 → 拒绝", 4, "超过单次上限", setup_cap, call_cap)

    bad = [c for c in CASES if not c["pass"]]
    if args.json:
        print(json.dumps({"cases": CASES, "failed": len(bad)}, ensure_ascii=False, indent=1))
    else:
        print('%-26s %-4s %-6s %s' % ('情形', 'rc', '期望', '结果 / 原因'))
        print('-' * 92)
        for c in CASES:
            print('%-26s %-4s %-6s %s ｜ %s' % (
                c["case"], c["rc"], c["expect_rc"],
                'PASS' if c["pass"] else '**FAIL**', c["reason"]))
        print('-' * 92)
        print('共 %d 种情形，%d 通过' % (len(CASES), len(CASES) - len(bad)))
    return 0 if not bad else 1


if __name__ == "__main__":
    raise SystemExit(main())
