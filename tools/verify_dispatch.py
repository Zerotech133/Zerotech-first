# -*- coding: utf-8 -*-
"""verify_dispatch.py — 派单闭环的六项验收，一条命令可复跑（2026-11-25）。

验收项（对应老田 2026-11-25 给定的验收清单）：
  V1 入队与逐条定级        L1 主官 / L2 参谋长线 / L3 人
  V2 越权评审返回非零并说明原因
  V3 未批准不能建单 / 不能接单 / 不能完成
  V4 dry（不带 --devtask）不触发建单
  V5 trace 有停留小时与 SLA，超时能识别
  V6 台面投影（/api/data 的 dispatch 字段）与队列一致

全部走**临时队列**，不碰 work/p1/dispatch_queue.jsonl；只读台面接口。
退出码 0=全过，1=有失败。

用法：
  python -X utf8 tools/verify_dispatch.py
  python -X utf8 tools/verify_dispatch.py --json
"""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
TOOLS = REPO / "tools"
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

import dispatch_task as D  # noqa: E402
import grade_approvals as G  # noqa: E402

CONSOLE = "http://127.0.0.1:8099/api/data"

# 生产数据：验收前后必须逐字节不变（行数相同还不够，要看 hash）
PROD_FILES = [REPO / "work" / "p1" / "dispatch_queue.jsonl"]


def _sha(p: Path) -> str:
    import hashlib
    try:
        return hashlib.sha256(p.read_bytes()).hexdigest()
    except OSError:
        return "absent"


def prod_snapshot() -> dict:
    return {p.name: _sha(p) for p in PROD_FILES}


def _new_queue():
    fd = tempfile.NamedTemporaryFile(prefix="verify_dispatch_", suffix=".jsonl", delete=False)
    fd.close()
    return Path(fd.name)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="派单闭环验收（用临时队列）")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    org = G.load_org()
    seats, heads = G.build_matrix(org)
    q = _new_queue()
    D.QUEUE = q                      # 只替换本进程的队列路径
    results = []
    prod_before = prod_snapshot()    # V0：验收前生产文件指纹

    def check(name, ok, detail=""):
        results.append({"id": name, "ok": bool(ok), "detail": str(detail)[:220]})

    # V1 入队与逐条定级
    r1 = D.propose("补全实体消歧判据", "quant", "KGMAP1", seats, heads, D.fold())
    r2 = D.propose("跨部门协同：研发与情报联调图谱", "quant", "KGMAP1", seats, heads, D.fold())
    r3 = D.propose("改 org.json 编制新增 3 席", "", "AI1", seats, heads, D.fold())
    check("V1 入队条数", len(D.fold()) == 3, "fold=%d" % len(D.fold()))
    check("V1 L1→部门主官", r1.get("level") == "L1" and r1.get("approver") == "INTEL0",
          "%s/%s" % (r1.get("level"), r1.get("approver")))
    check("V1 L2→参谋长线", r2.get("level") == "L2" and r2.get("approver") == "A0",
          "%s/%s" % (r2.get("level"), r2.get("approver")))
    check("V1 L3→人", r3.get("level") == "L3" and r3.get("approver") == "老田",
          "%s/%s" % (r3.get("level"), r3.get("approver")))
    dup = D.propose("补全实体消歧判据", "quant", "KGMAP1", seats, heads, D.fold())
    check("V1 重复描述跳过", "skipped" in dup, dup.get("skipped", ""))

    # V2 越权评审
    import io
    import contextlib
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc_wrong = D.main(["--approve", r1["tid"], "--by", "ARCH1", "--queue", str(q)])
    out_wrong = buf.getvalue()
    check("V2 越权 rc≠0", rc_wrong != 0, "rc=%d" % rc_wrong)
    check("V2 越权说明原因", "审批人不符" in out_wrong and "INTEL0" in out_wrong,
          out_wrong.strip()[:120])

    # V3 未批准不能建单/接单/完成
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc_disp = D.main(["--dispatch", r1["tid"], "--queue", str(q)])
        rc_acc = D.main(["--accept", r1["tid"], "--by", "KGMAP1", "--queue", str(q)])
        rc_done = D.main(["--done", r1["tid"], "--by", "KGMAP1", "--queue", str(q)])
    check("V3 未批准不能建单", rc_disp == 3, "rc=%d" % rc_disp)
    check("V3 未批准不能接单", rc_acc == 3, "rc=%d" % rc_acc)
    check("V3 未批准不能完成", rc_done == 3, "rc=%d" % rc_done)

    # V4 dry 不触发建单
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        D.main(["--approve", r1["tid"], "--by", r1["approver"], "--queue", str(q)])
        rc_dry = D.main(["--dispatch", r1["tid"], "--queue", str(q)])
    out_dry = buf.getvalue()
    check("V4 dry rc=0", rc_dry == 0, "rc=%d" % rc_dry)
    # 2026-11-29 修：原断言 "--devtask in out" 是 11-27 前写的；11-27 A 方案后默认走 kanban。
    check("V4 dry 只打印不建单", "[dry]" in out_dry and "新建成功" not in out_dry,
          out_dry.strip().replace("\n", " ")[:140])

    # V5 trace 停留与 SLA、超时识别
    # 2026-11-29 裁定 A：approved 不能直跳 accepted——验收脚本先补 dispatched 事件
    # （测试环境不真建 kanban 卡，只模拟「已建单」步骤）
    D.append({"event": "dispatched", "tid": r1["tid"], "by": "dispatch_task/kanban",
              "kanban_id": "t_verify", "at": "2026-11-29T10:00:00+08:00"})
    D.main(["--accept", r1["tid"], "--by", r1["approver"], "--queue", str(q)])
    D.main(["--done", r1["tid"], "--by", r1["approver"], "--why", "验收跑通", "--queue", str(q)])
    t = D.trace(D.fold(), r1["tid"])
    step = (t or {}).get("steps", [{}])[0]
    check("V5 trace 有停留", isinstance(step.get("dwell_h"), (int, float)),
          "dwell_h=%s" % step.get("dwell_h"))
    check("V5 trace 有 SLA", step.get("sla_h") == 24, "sla_h=%s" % step.get("sla_h"))
    check("V5 全链走到 done", (t or {}).get("status") == "done", (t or {}).get("status"))
    old = "2026-01-01T00:00:00+08:00"
    D.append({"event": "proposed", "tid": "D-20260101-999", "desc": "陈旧单",
              "desc_key": D.desc_key("陈旧单"), "project": "quant", "assignee": "KGMAP1",
              "dept": "情报部", "level": "L1", "approver": "INTEL0",
              "reasons": ["v5"], "created_at": old, "at": old})
    od = D.overdue_list(D.fold())
    check("V5 超时能识别", any(x["tid"] == "D-20260101-999" for x in od),
          "overdue=%d" % len(od))

    # V6 台面投影一致
    try:
        d = json.loads(urllib.request.urlopen(CONSOLE, timeout=60).read().decode("utf-8"))
        g = d.get("dispatch") or {}
        check("V6 台面有 dispatch 字段", bool(g), "keys=%s" % list(g.keys())[:5])
        check("V6 台面 tally 齐全", set(["proposed", "approved"]) <= set((g.get("tally") or {})),
              json.dumps(g.get("tally"), ensure_ascii=False)[:120])
    except Exception as exc:  # noqa: BLE001
        check("V6 台面可读", False, "%s: %s" % (type(exc).__name__, str(exc)[:120]))

    try:
        q.unlink()
    except OSError:
        pass

    # V0 生产数据未被污染（行数相同不够，逐字节比对 hash）
    prod_after = prod_snapshot()
    same = prod_before == prod_after
    name = PROD_FILES[0].name
    check("V0 生产文件 hash 不变", same,
          "%s %s → %s" % (name, prod_before.get(name, "?")[:12], prod_after.get(name, "?")[:12]))

    fails = [r for r in results if not r["ok"]]
    if args.json:
        print(json.dumps({"results": results, "passed": len(results) - len(fails),
                          "failed": len(fails), "prod_before": prod_before,
                          "prod_after": prod_after}, ensure_ascii=False, indent=1))
    else:
        for r in results:
            print("  %s %-24s %s" % ("PASS" if r["ok"] else "FAIL", r["id"], r["detail"]))
        print("\n%d/%d 通过" % (len(results) - len(fails), len(results)))
        print("生产文件 %s：%s → %s" % (
            name, prod_before.get(name, "?")[:12], prod_after.get(name, "?")[:12]))
    return 0 if not fails else 1


if __name__ == "__main__":
    raise SystemExit(main())
