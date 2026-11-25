# -*- coding: utf-8 -*-
"""结案/答复的断言矩阵（2026-11-25）—— 第二个"授权类功能"的护栏固化。

结案是人对 AI 工作的签字（accepted/rejected/superseded），
这些卡一旦被放开就会「未响应也静默结案」，所以每道都要能验。

跑法：
  python -X utf8 tools\\z_verify_close.py           # 9 行矩阵
  python -X utf8 tools\\z_verify_close.py --json
全部走临时账本 + --dry-run，不碰 work/zhuge_challenge/cards.jsonl。
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path

TOOLS = Path(__file__).resolve().parent
REPO = TOOLS.parent
CLI = TOOLS / "zhuge_challenge.py"
PY = sys.executable


def make_ledger() -> Path:
    """三张卡：open / answered / 已 closed。"""
    def created(cid, task, owner, date, q):
        return {"event": "created", "card_id": cid, "at": date + "T09:00:00+08:00",
                "card": {"card_id": cid, "date": date, "level": "L2", "target_task": task,
                         "owner": owner, "audience": "internal",
                         "ref_questions": [{"q_id": "Q1", "question": q}]}}

    rows = [
        created("C-OPEN", "T-OPEN", "DEV1", "2026-11-25", "完成判据是什么？"),
        created("C-ANS", "T-ANS", "DEV2", "2026-11-25", "回滚预案是什么？"),
        {"event": "answered", "card_id": "C-ANS", "at": "2026-11-25T10:00:00+08:00",
         "by": "DEV2", "note": "有具体回滚步骤与命令", "verdict": "respond"},
        created("C-CLOSED", "T-CLOSED", "DEV3", "2026-11-24", "预算来源？"),
        {"event": "answered", "card_id": "C-CLOSED", "at": "2026-11-24T10:00:00+08:00",
         "by": "DEV3", "note": "预算来自 Q4 计划", "verdict": "respond"},
        {"event": "closed", "card_id": "C-CLOSED", "at": "2026-11-24T11:00:00+08:00",
         "by": "A0", "outcome": "accepted", "note": "已核"},
    ]
    fd = tempfile.NamedTemporaryFile(prefix="z_close_", suffix=".jsonl", delete=False,
                                     mode="w", encoding="utf-8")
    for r in rows:
        fd.write(json.dumps(r, ensure_ascii=False) + "\n")
    fd.close()
    return Path(fd.name)


def run_cli(argv):
    p = subprocess.run([PY, "-X", "utf8", str(CLI)] + argv, cwd=str(REPO),
                       capture_output=True, text=True, encoding="utf-8", errors="replace",
                       stdin=subprocess.DEVNULL, timeout=120)
    return p.returncode, (p.stdout or "") + (p.stderr or "")


CASES = []


def case(name, expect_rc, expect_in, build_argv, expect_zero=None):
    """build_argv(ledger) -> argv；expect_zero=True 表示 rc 必须为 0。"""
    ledger = make_ledger()
    try:
        # --ledger/--dry-run 是全局参数，必须放在子命令之前
        # 只前置 --ledger（全局）；该 CLI 没有全局 --dry-run，
        # 隔离靠每情形一份全新临时账本，写入也只落在临时文件里。
        argv = ["--ledger", str(ledger)] + build_argv(ledger)
        rc, out = run_cli(argv)
        ok = (rc == 0) if expect_zero else (rc != 0)
        if expect_in:
            ok = ok and (expect_in in out)
        last = ""
        for line in (out or "").splitlines():
            line = line.strip()
            if line:
                last = line
        CASES.append({"case": name, "rc": rc, "expect": "rc=0" if expect_zero else "rc≠0",
                      "reason": last[:100], "pass": ok})
    finally:
        try:
            ledger.unlink()
        except OSError:
            pass


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="结案/答复断言矩阵")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    CASES.clear()   # 同一进程内多次调用必须重置：否则情形数累积（实测 7→14→21），
                    # 恢复后仍红——矩阵自己成了假失败源。

    # ① 通过：answered 卡 accepted
    case("P1 answered 卡结案 accepted", 0, None,
         lambda L: ["close", "--card-id", "C-ANS", "--by", "A0",
                    "--outcome", "accepted", "--note", "答复有证据"], expect_zero=True)

    # ② 拒绝：非法 outcome
    case("R1 outcome 非法取值", 0, "outcome", 
         lambda L: ["close", "--card-id", "C-ANS", "--by", "A0",
                    "--outcome", "bogus", "--note", "x"])

    # ③ 拒绝：缺 outcome
    case("R2 缺 --outcome", 0, "outcome",
         lambda L: ["close", "--card-id", "C-ANS", "--by", "A0", "--note", "x"])

    # ④ 拒绝：缺 by
    case("R3 缺 --by（不得静默）", 0, "by",
         lambda L: ["close", "--card-id", "C-ANS", "--outcome", "accepted",
                    "--note", "x"])

    # ⑤ 拒绝：open 卡直接 accepted（未响应不得静默结案）
    case("R4 open 卡 accepted → 拒绝", 0, "open",
         lambda L: ["close", "--card-id", "C-OPEN", "--by", "A0",
                    "--outcome", "accepted", "--note", "x"])

    # ⑥ 拒绝：卡不存在
    case("R5 卡不存在", 0, "C-NONE",
         lambda L: ["close", "--card-id", "C-NONE", "--by", "A0",
                    "--outcome", "accepted", "--note", "x"])

    # ⑦ 拒绝：已 closed 再结案
    case("R6 已 closed 再结案", 0, "closed",
         lambda L: ["close", "--card-id", "C-CLOSED", "--by", "A0",
                    "--outcome", "accepted", "--note", "x"])

    # ⑧ 拒绝：respond 缺 --note
    case("R7 respond 缺 --note", 0, "note",
         lambda L: ["respond", "--card-id", "C-OPEN", "--by", "DEV1"])

    # ⑨ 拒绝：respond 非 open 卡
    case("R8 respond 已答卡 → 拒绝", 0, "answered 不可 respond",
         lambda L: ["respond", "--card-id", "C-ANS", "--by", "DEV1",
                    "--note", "再补一条"])

    bad = [c for c in CASES if not c["pass"]]
    if args.json:
        print(json.dumps({"cases": CASES, "failed": len(bad)}, ensure_ascii=False, indent=1))
    else:
        print('%-30s %-4s %-7s %s' % ('情形', 'rc', '期望', '结果 / 末行'))
        print('-' * 96)
        for c in CASES:
            print('%-30s %-4s %-7s %s ｜ %s' % (
                c["case"], c["rc"], c["expect"],
                'PASS' if c["pass"] else '**FAIL**', c["reason"]))
        print('-' * 96)
        print('共 %d 种情形，%d 通过' % (len(CASES), len(CASES) - len(bad)))
    return 0 if not bad else 1


if __name__ == "__main__":
    raise SystemExit(main())
