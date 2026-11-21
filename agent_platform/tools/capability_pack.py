# -*- coding: utf-8 -*-
"""能力包工具（capability_pack）——「一次性打包、喂给 Agent 学完成为角色」的载体。

四命令：
  build   <SEAT>              校验五层齐全 + 生成合并单包（LEARN.md），交付可学习的完整包
  verify  <SEAT>              验真：ready 项引用真实 / 五层齐全 / 字段完整 / 状态合法；禁纸面能力
  add     <SEAT> --name ...   增量追加一条能力（含 boundary + status），幂等，不改五层骨架
  learn   <SEAT> [--compact]  输出一次性喂给 Agent 的学习指令（完整版写文件 / compact 版出 stdout）

设计纪律：
  - 能力清单真源 = <pack>/CAPABILITIES.json（schema=seat_capabilities/v1），不另起炉灶
  - 五层骨架 = manifest.layers，add 只追加能力项 + changelog，不重写层文件
  - 远端工具状态 pending_wiring / manual 不算纸面能力——verify 只验 ready 项的本地引用
  - 只读真源（org.json / prompt / HR 档案）不被本工具改写
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path

PLATFORM = Path(__file__).resolve().parents[1]   # agent_platform/
PACK_ROOT = PLATFORM / "hr"
VALID_STATUS = {"ready", "pending_wiring", "pending_key", "degraded_relay",
                "degraded_rule", "manual", "paper"}
REQUIRED_CAP_FIELDS = ("name", "what", "how", "boundary", "status")


def pack_dir(seat: str) -> Path:
    return PACK_ROOT / seat / "capability_pack"


def now() -> str:
    return dt.datetime.now().astimezone().strftime("%Y-%m-%dT%H:%M:%S%z")


def load_json(p: Path):
    return json.loads(p.read_text(encoding="utf-8"))


def fail(msg: str) -> None:
    print("[FAIL] " + msg)
    sys.exit(1)


def _structure(seat: str) -> tuple[Path, dict, dict]:
    d = pack_dir(seat)
    if not d.exists():
        fail("能力包不存在: " + str(d))
    mf = d / "manifest.json"
    cf = d / "CAPABILITIES.json"
    if not mf.exists() or not cf.exists():
        fail("缺 manifest.json 或 CAPABILITIES.json")
    return d, load_json(mf), load_json(cf)


def cmd_verify(seat: str, max_age_hours: int) -> None:
    d, mf, cf = _structure(seat)
    drift, warn = [], []

    # 1) 五层文件齐全
    layers = mf.get("layers") or []
    if len(layers) != 5:
        drift.append({"kind": "layer_count", "detail": "层数=" + str(len(layers)) + "，应为 5"})
    for layer in layers:
        f = d / layer.get("file", "")
        if not f.exists():
            drift.append({"kind": "missing_layer", "detail": layer.get("id", "?") + " 缺文件 " + str(f)})

    # 2) 能力字段完整 + 状态合法
    caps = cf.get("capabilities") or []
    if not caps:
        drift.append({"kind": "no_capabilities", "detail": "能力清单为空"})
    names = set()
    for c in caps:
        nm = c.get("name") or ""
        if not nm:
            drift.append({"kind": "bad_entry", "detail": "空能力名"})
            continue
        if nm in names:
            drift.append({"kind": "duplicate", "detail": "重复能力 " + nm})
        names.add(nm)
        missing = [k for k in REQUIRED_CAP_FIELDS if k not in c]
        if missing:
            drift.append({"kind": "missing_field", "capability": nm, "detail": ",".join(missing)})
        if c.get("status") not in VALID_STATUS:
            drift.append({"kind": "bad_status", "capability": nm, "detail": str(c.get("status"))})
        # 3) ready 项的本地脚本引用真实性（只验 ready，不误报远端项）
        if c.get("status") == "ready":
            how = str(c.get("how") or "")
            for token in how.split():
                if token.endswith(".py") and not token.startswith("http"):
                    ref = Path(token)
                    if not ref.is_absolute():
                        ref = (Path(__file__).resolve().parents[2] / token)
                    if not ref.exists():
                        drift.append({"kind": "missing_ref", "capability": nm, "detail": token})

    # 4) 新鲜度
    ts = str(cf.get("generated_at") or "")
    try:
        t = dt.datetime.fromisoformat(ts)
        if t.tzinfo is None:
            t = t.astimezone()
        age = (dt.datetime.now().astimezone() - t).total_seconds() / 3600.0
        if age > max_age_hours:
            drift.append({"kind": "stale", "detail": "generated_at 年龄 %.1fh > %dh" % (age, max_age_hours)})
    except ValueError:
        drift.append({"kind": "bad_timestamp", "detail": ts[:40]})

    # 5) manifest 计数与能力清单一致
    if mf.get("capabilities_count") != len(caps):
        warn.append({"kind": "count_mismatch", "detail": "manifest=%s / caps=%d" % (mf.get("capabilities_count"), len(caps))})
    # 6) add 增量后必须 rebuild——LEARN.md 落后于能力清单则该包不可交付学习
    learn = d / "LEARN.md"
    if learn.exists():
        learn_text = learn.read_text(encoding="utf-8")
        stale_caps = [c.get("name") for c in caps if ("| " + c.get("name", "") + " |") not in learn_text]
        if stale_caps:
            drift.append({"kind": "learn_stale", "detail": "LEARN.md 落后，缺 " + str(len(stale_caps)) + " 项: " + ",".join(stale_caps[:3])})

    ok = not drift
    print("[VERIFY] seat=" + seat + " ok=" + str(ok) + " caps=" + str(len(caps)) +
          " layers=" + str(len(layers)) + " drift=" + str(len(drift)) + " warn=" + str(len(warn)))
    for x in drift:
        print("  DRIFT", json.dumps(x, ensure_ascii=False))
    for x in warn:
        print("  WARN ", json.dumps(x, ensure_ascii=False))
    sys.exit(0 if ok else 1)


def cmd_build(seat: str) -> None:
    d, mf, cf = _structure(seat)
    # build 前先验骨架（不验新鲜度，构建当下即新鲜）
    cmd_verify_quiet(seat, d, mf, cf)
    parts = ["# " + seat + " 能力包 · 一次性学习指令（" + mf.get("version", "?") + "）", ""]
    parts.append("你是 **" + mf.get("cn_name", seat) + "**。学完本包后，你就是这个角色——按下面的身份、纪律、能力与剧本研究和行动。")
    parts.append("")
    for layer in mf.get("layers") or []:
        f = d / layer.get("file", "")
        parts.append("## " + layer.get("id", "") + " · " + layer.get("name", "") + "（" + layer.get("role", "") + "）")
        parts.append("")
        parts.append(f.read_text(encoding="utf-8"))
        parts.append("")
    # 能力清单摘要表（机器可读真源附在末尾）
    parts.append("## 能力清单（真源 CAPABILITIES.json）")
    parts.append("")
    parts.append("| 能力 | 做什么 | 边界 | 状态 |")
    parts.append("|---|---|---|---|")
    for c in cf.get("capabilities") or []:
        parts.append("| " + c.get("name", "") + " | " + str(c.get("what", "")).replace("|", "/") +
                     " | " + str(c.get("boundary", "")).replace("|", "/") + " | " + c.get("status", "") + " |")
    parts.append("")
    parts.append("> 纪律：状态 pending_wiring/manual 表示机制在册但接入待测，不冒充 ready；只产件不判读；金融域不构成投资建议。")
    # v1.1：study/ 学习域材料编入单包——「一次性打包」必须带走知识，不只是能力名
    studies = mf.get("study") or []
    if studies:
        parts.append("")
        parts.append("## 必学材料（study/ · 三大知识域，学完才成为本角色）")
        parts.append("")
        for s in studies:
            f = d / s.get("file", "")
            parts.append("### " + s.get("domain", s.get("file", "")))
            if f.exists():
                parts.append(f.read_text(encoding="utf-8"))
            else:
                parts.append("> [缺失] " + str(f))
            parts.append("")
    out = d / "LEARN.md"
    out.write_text("\n".join(parts), encoding="utf-8")
    print("[BUILD] " + str(out) + " (" + str(out.stat().st_size) + " bytes, study=" + str(len(studies)) + ")")


def cmd_verify_quiet(seat, d, mf, cf):
    layers = mf.get("layers") or []
    missing = [l.get("id") for l in layers if not (d / l.get("file", "")).exists()]
    if len(layers) != 5 or missing:
        fail("骨架不全: 层数=" + str(len(layers)) + " 缺=" + str(missing))


def cmd_add(seat: str, name: str, what: str, how: str, boundary: str,
            status: str, layer: str) -> None:
    d, mf, cf = _structure(seat)
    if status not in VALID_STATUS:
        fail("status 非法: " + status + "，可用: " + ",".join(sorted(VALID_STATUS)))
    caps = cf.setdefault("capabilities", [])
    if any(c.get("name") == name for c in caps):
        fail("能力已存在: " + name + "（幂等拒绝；更新请改 CAPABILITIES.json 并 bump version）")
    caps.append({"name": name, "what": what, "how": how, "boundary": boundary,
                 "status": status, "verified_scope": "增量追加，待验证", "verified_at": ""})
    cf["total"] = len(caps)
    for k in ("ready", "pending_wiring", "manual", "pending_key", "degraded_relay", "degraded_rule", "paper"):
        cf[k] = sum(1 for c in caps if c.get("status") == k)
    cf["generated_at"] = now()
    (d / "CAPABILITIES.json").write_text(json.dumps(cf, ensure_ascii=False, indent=2), encoding="utf-8")
    mf["capabilities_count"] = len(caps)
    mf.setdefault("changelog", []).append({"at": now(), "action": "add",
                                            "detail": "增量能力 " + name + " (" + layer + "/" + status + ")"})
    (d / "manifest.json").write_text(json.dumps(mf, ensure_ascii=False, indent=2), encoding="utf-8")
    print("[ADD] " + name + " -> " + layer + "/" + status + "（骨架未动，count=" + str(len(caps)) + "）")


def cmd_learn(seat: str, compact: bool) -> None:
    d, mf, cf = _structure(seat)
    learn = d / "LEARN.md"
    if not learn.exists():
        fail("未 build，先跑: capability_pack.py build " + seat)
    text = learn.read_text(encoding="utf-8")
    if compact:
        # 云端 persona 长问会被推理 token 吃光——压缩版保留灵魂 + 上行路 + 能力表 + 红线。
        # 判例 2026-11-21：曾截掉「上行路 INTEL0」导致学包 Agent 拒答时不知上行，必须保留。
        keep = []
        in_study = False
        for line in text.splitlines():
            if line.startswith("## 必学材料"):
                in_study = True
            if in_study:
                # study 段：域标题 + 自检题 + 带「必背/准确表述/机构缩写」的关键行；
                # 剔除普通真源表格（那些是给人查路径的，不是给 Agent 背的）
                import re as _re
                if line.startswith("### ") or line.startswith("## 五、自检题") or \
                   _re.match(r"^\d+\.\s", line) or \
                   ("机构缩写" in line and "ACPO" in line):
                    keep.append(line)
                continue
            if line.startswith("## L0") or line.startswith("### ") or line.startswith("## 我是谁") or \
               line.startswith("## 五条红线") or line.startswith("## 能力清单") or \
               line.startswith("| ") or line.startswith("> 纪律") or \
               line.startswith("# " + seat) or line.startswith("你是 ") or \
               ("上行路" in line) or ("不是什么" in line) or ("汇报线" in line) or \
               ("身份锚定" in line) or ("三大领域" in line):
                keep.append(line)
        text = "\n".join(keep)
        print(text)
    else:
        print("[LEARN] " + str(len(text)) + " chars / " + str(learn))


def main():
    ap = argparse.ArgumentParser(description="能力包工具（一次性打包学习 / 验真 / 增量）")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for cmd in ("build", "verify", "learn", "add"):
        p = sub.add_parser(cmd)
        p.add_argument("seat")
        if cmd == "verify":
            p.add_argument("--max-age-hours", type=int, default=720)
        if cmd == "learn":
            p.add_argument("--compact", action="store_true")
        if cmd == "add":
            for opt in ("name", "what", "how", "boundary", "status", "layer"):
                p.add_argument("--" + opt, required=True)
    a = ap.parse_args()
    if a.cmd == "build":
        cmd_build(a.seat)
    elif a.cmd == "verify":
        cmd_verify(a.seat, a.max_age_hours)
    elif a.cmd == "learn":
        cmd_learn(a.seat, a.compact)
    elif a.cmd == "add":
        cmd_add(a.seat, a.name, a.what, a.how, a.boundary, a.status, a.layer)


if __name__ == "__main__":
    main()
