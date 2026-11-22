# -*- coding: utf-8 -*-
"""OSINT1 兴趣卡互动指令工具 —— 主公在对话里说指令，本席或此 CLI 改 interests.json 即跑即得。

指令集（中文别名 + 英文动作二选一）：
    python interest_cli.py list                      # 列出全部卡与状态
    python interest_cli.py 关注 <卡名> [--kw 词组...] # 建卡（默认 ON 力度5，30天TTL）
    python interest_cli.py 力度 <卡名> <1-10>        # 调力度
    python interest_cli.py 开 <卡名> | 关 <卡名>     # 启停
    python interest_cli.py 撤 <卡名>                 # 停用并移除
    python interest_cli.py 专项 <卡名> [--hours 24]  # 只留该卡，即时出专项简报

词族规则：--kw 传入的词组含 '+' 为 AND 组合（如 "游戏+版号"）；裸单词宽词有噪音风险，
建卡后建议由席位侧补产业链节点词族。改动即写回 interests.json，并打印本次动作。
"""
import argparse
import copy
import datetime
import json
import pathlib
import subprocess
import sys

# Windows 控制台编码加固（同 pipeline.py）
for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8", errors="replace")

BASE = pathlib.Path(__file__).resolve().parent
CFG = BASE / "interests.json"
PIPE = BASE / "pipeline.py"

ALIAS = {"list": "list", "关注": "follow", "力度": "strength", "开": "on",
         "关": "off", "撤": "remove", "专项": "special"}


def find_card(cfg: dict, name: str):
    """按 id 或 name 精确匹配，找不到返回 None（不做模糊，防误改）。"""
    for c in cfg["cards"]:
        if name in (c["id"], c["name"]):
            return c
    return None


def save(cfg: dict, note: str) -> None:
    cfg["as_of"] = datetime.datetime.now().astimezone().isoformat(timespec="seconds")
    CFG.write_text(json.dumps(cfg, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"SAVED | {note}")


def cmd_list(cfg: dict, _) -> None:
    print(f"{'卡名':<8}{'id':<8}{'状态':<6}{'力度':<4}  节点")
    for c in cfg["cards"]:
        nodes = ", ".join(f"{n}({nd['weight']})" for n, nd in c["nodes"].items())
        print(f"{c['name']:<8}{c['id']:<8}{'ON' if c['on'] else 'OFF':<6}{c['strength']:<4}  {nodes}")


def cmd_follow(cfg: dict, a) -> None:
    if find_card(cfg, a.name):
        sys.exit(f"已存在同名卡「{a.name}」——用 力度/开/关/撤 修改，不重复建卡")
    nodes = {"核心": {"kws": list(a.kw) if a.kw else [a.name], "weight": 1.0}}
    card = {
        "id": "c" + datetime.datetime.now().strftime("%m%d%H%M%S"),
        "name": a.name, "on": True, "strength": 5, "ttl_days": 30,
        "created": datetime.date.today().isoformat(),
        "desc": a.desc or "指令建卡：裸词节点，建议席位侧补产业链词族",
        "nodes": nodes,
    }
    cfg["cards"].append(card)
    save(cfg, f"建卡「{a.name}」ON/5 节点={list(a.kw) or [a.name]}")


def cmd_strength(cfg: dict, a) -> None:
    c = find_card(cfg, a.name) or sys.exit(f"无卡「{a.name}」——先 list 查看")
    if not 1 <= a.value <= 10:
        sys.exit("力度取值 1-10")
    old = c["strength"]
    c["strength"] = a.value
    save(cfg, f"「{c['name']}」力度 {old} → {a.value}")


def _switch(cfg: dict, name: str, on: bool, verb: str) -> None:
    c = find_card(cfg, name) or sys.exit(f"无卡「{name}」")
    c["on"] = on
    save(cfg, f"「{c['name']}」{verb}（{'ON' if on else 'OFF'}）")


def cmd_on(cfg, a):
    _switch(cfg, a.name, True, "启用")


def cmd_off(cfg, a):
    _switch(cfg, a.name, False, "停用")


def cmd_remove(cfg: dict, a) -> None:
    c = find_card(cfg, a.name) or sys.exit(f"无卡「{a.name}」")
    cfg["cards"].remove(c)
    save(cfg, f"销卡「{c['name']}」")


def cmd_special(cfg: dict, a) -> None:
    c = find_card(cfg, a.name) or sys.exit(f"无卡「{a.name}」")
    tmp = copy.deepcopy(cfg)
    for x in tmp["cards"]:
        x["on"] = x["id"] == c["id"]
    x = find_card(tmp, a.name)
    x["on"] = True
    if a.strength:
        x["strength"] = a.strength
    tpath = BASE / "_interests_special.json"
    tpath.write_text(json.dumps(tmp, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"专项「{c['name']}」力度={x['strength']} 窗口={a.hours}h，只跑此卡：")
    r = subprocess.run([sys.executable, "-X", "utf8", str(PIPE),
                        "--hours", str(a.hours), "--interests", str(tpath)])
    if r.returncode != 0:
        sys.exit(f"pipeline 退出码 {r.returncode}——见上方 stderr，故障须通报不得静默")


def main() -> None:
    ap = argparse.ArgumentParser(description="OSINT1 兴趣卡指令工具")
    ap.add_argument("action", help=" | ".join(ALIAS))
    ap.add_argument("name", nargs="?")
    ap.add_argument("value", nargs="?", type=int)
    ap.add_argument("--kw", nargs="+", action="extend", help="节点词族（可重复传、可空格分隔），含'+'为AND组合")
    ap.add_argument("--desc")
    ap.add_argument("--hours", type=int, default=24)
    ap.add_argument("--strength", type=int, help="专项时临时力度")
    a = ap.parse_args()
    verb = ALIAS.get(a.action) or sys.exit(f"未知指令「{a.action}」——可用: {', '.join(ALIAS)}")
    cfg = json.loads(CFG.read_text(encoding="utf-8"))
    {"list": cmd_list, "follow": cmd_follow, "strength": cmd_strength,
     "on": cmd_on, "off": cmd_off, "remove": cmd_remove,
     "special": cmd_special}[verb](cfg, a)


if __name__ == "__main__":
    main()
