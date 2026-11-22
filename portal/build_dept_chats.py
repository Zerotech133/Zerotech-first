# -*- coding: utf-8 -*-
"""按组织架构批量建部门群 + 拉 5 个监督席 + 部门全员（2026-11-22）。

前提：田丰的 app（cli_aa74f03475399d29）需已开通
      im:chat / im:chat.members:write_only（建群 + 拉人）

用法：
  python build_dept_chats.py                 # dry-run，只打印计划
  python build_dept_chats.py --apply         # 真建群 + 拉人
  python build_dept_chats.py --apply --dept 情报部   # 只建一个部门

幂等：已存在同名群 → 跳过建群，仅尝试补齐成员。
"""
import io
import json
import os
import re
import sys
import time

import requests

ORG = r"C:\aios\agent_platform\registry\org.json"
BASE = r"C:\Users\t\.hermes\profiles"
HR = r"C:\aios\agent_platform\hr"
RECORD = r"C:\aios\portal\work\dept_chats.json"

BUILDER = "tianfeng"   # 用田丰的 bot 建群
OWNER_OPEN_ID = "ou_63212de36f19cf67404d29ba9dbfd450"   # 老田（张嶷 app 下）
# 注：老田在每个 app 下的 open_id 不同，tianfeng app 下的需单独换

SUPERVISORS = ["tianfeng", "zhaoyun", "guanyu", "huangzhong", "ai1"]


def read(p):
    try:
        return io.open(p, encoding="utf-8", errors="replace").read()
    except OSError:
        return ""


def profile_of(agent_id):
    """agent_id -> profile 名（从 hr/<ID>/resume.yaml 的 profile: 行）。"""
    t = read(os.path.join(HR, agent_id, "resume.yaml"))
    m = re.search(r"(?m)^profile:\s*(\S+)", t)
    return m.group(1) if m else None


def creds(prof):
    e = read(os.path.join(BASE, prof, ".env"))
    a = re.search(r"(?m)^FEISHU_APP_ID=(\S+)", e)
    s = re.search(r"(?m)^FEISHU_APP_SECRET=(\S+)", e)
    return (a.group(1) if a else None), (s.group(1) if s else None)


def bot_open_id(prof):
    e = read(os.path.join(BASE, prof, ".env"))
    m = re.search(r"(?m)^FEISHU_BOT_OPEN_ID=(\S+)", e)
    return m.group(1) if m else None


def tat(prof):
    a, s = creds(prof)
    if not (a and s):
        return None
    return requests.post(
        "https://open.feishu.cn/open-apis/auth/v3/tenant_access_token/internal",
        json={"app_id": a, "app_secret": s}, timeout=15).json().get("tenant_access_token")


def load_org():
    d = json.load(io.open(ORG, encoding="utf-8"))
    depts = []
    for dep in d.get("departments") or []:
        name = dep.get("name") or ""
        profs = dep.get("agent_profiles") or []
        if not profs:
            continue    # 空壳部门不建群
        ids = [p.get("agent_id") for p in profs if p.get("agent_id")]
        depts.append({"name": name, "lead": dep.get("lead"), "agent_ids": ids})
    return depts


def list_chats(tok):
    """现有群名 → chat_id（分页拿全）。"""
    out = {}
    page = None
    while True:
        params = {"page_size": 50}
        if page:
            params["page_token"] = page
        r = requests.get("https://open.feishu.cn/open-apis/im/v1/chats",
                         params=params,
                         headers={"Authorization": "Bearer " + tok}, timeout=20)
        d = r.json()
        if d.get("code") != 0:
            break
        data = d.get("data") or {}
        for it in data.get("items") or []:
            out[it.get("name") or ""] = it.get("chat_id")
        page = data.get("page_token")
        if not data.get("has_more"):
            break
    return out


def create_chat(tok, name, desc):
    r = requests.post(
        "https://open.feishu.cn/open-apis/im/v1/chats",
        params={"user_id_type": "open_id"},
        headers={"Authorization": "Bearer " + tok,
                 "Content-Type": "application/json"},
        json={"name": name, "description": desc,
              "chat_mode": "group", "chat_type": "private"},
        timeout=20)
    return r.json()


def add_members(tok, chat_id, open_ids):
    if not open_ids:
        return {"code": 0, "msg": "no members"}
    r = requests.post(
        "https://open.feishu.cn/open-apis/im/v1/chats/%s/members" % chat_id,
        params={"member_id_type": "open_id"},
        headers={"Authorization": "Bearer " + tok,
                 "Content-Type": "application/json"},
        json={"id_list": open_ids[:50]}, timeout=25)
    return r.json()


def main():
    apply = "--apply" in sys.argv
    only = None
    if "--dept" in sys.argv:
        i = sys.argv.index("--dept")
        only = sys.argv[i + 1] if i + 1 < len(sys.argv) else None

    print("=== 模式: %s ===" % ("APPLY（真建）" if apply else "DRY-RUN（只打印）"))

    tok = tat(BUILDER)
    if not tok:
        print("!! 拿不到 %s 的 token" % BUILDER)
        return 1
    H = {"Authorization": "Bearer " + tok}

    depts = load_org()
    if only:
        depts = [d for d in depts if d["name"] == only]
    print("待建部门 = %d（有席位的）" % len(depts))

    # 监督席 bot open_id
    sup_ids = {}
    for prof in SUPERVISORS:
        oid = bot_open_id(prof)
        if oid:
            sup_ids[prof] = oid
    print("监督席 bot = %d 个" % len(sup_ids))

    existing = list_chats(tok)
    print("现有群 = %d 个" % len(existing))
    print()

    plan = []
    for d in depts:
        chat_name = "【%s】" % d["name"]
        # 部门席位的 profile → bot open_id
        member_ids = []
        missing = []
        for aid in d["agent_ids"]:
            prof = profile_of(aid)
            if not prof:
                missing.append(aid + "(无profile)")
                continue
            oid = bot_open_id(prof)
            if not oid:
                # 可能是空壳 profile（无 app_id）
                missing.append(aid + "(无bot)")
                continue
            member_ids.append(oid)
        # 加 5 个监督席（去重）
        for oid in sup_ids.values():
            if oid not in member_ids:
                member_ids.append(oid)

        plan.append({"name": d["name"], "chat_name": chat_name,
                     "lead": d["lead"], "members": member_ids,
                     "missing": missing,
                     "exists": existing.get(chat_name)})

    print("=== 计划 ===")
    for p in plan:
        print("  %-18s 群名=%-20s 成员=%-3d 缺=%s %s" % (
            p["name"], p["chat_name"], len(p["members"]),
            len(p["missing"]), "(已存在，跳过建群)" if p["exists"] else ""))

    if not apply:
        print()
        print("dry-run 结束。加 --apply 真建。")
        return 0

    print()
    print("=== 执行 ===")
    rec = {}
    if os.path.exists(RECORD):
        try:
            rec = json.load(io.open(RECORD, encoding="utf-8"))
        except ValueError:
            rec = {}

    for p in plan:
        cid = p["exists"]
        if cid:
            print("  %-18s 已存在 %s，只补成员" % (p["name"], cid[-10:]))
        else:
            d = create_chat(tok, p["chat_name"], "按组织架构自动创建")
            if d.get("code") != 0:
                print("  %-18s !! 建群失败 code=%s %s" % (
                    p["name"], d.get("code"), str(d.get("msg"))[:70]))
                continue
            cid = (d.get("data") or {}).get("chat_id")
            print("  %-18s ✓ 建群 %s" % (p["name"], cid[-10:]))
            time.sleep(1)

        if p["members"]:
            d2 = add_members(tok, cid, p["members"])
            if d2.get("code") == 0:
                print("      成员已加 %d 个" % len(p["members"]))
            else:
                print("      !! 加成员失败 code=%s %s" % (
                    d2.get("code"), str(d2.get("msg"))[:80]))
        if p["missing"]:
            print("      缺 bot：%s" % ", ".join(p["missing"][:6]))

        rec[p["name"]] = {"chat_id": cid, "chat_name": p["chat_name"],
                          "members": len(p["members"])}
        time.sleep(1)

    os.makedirs(os.path.dirname(RECORD), exist_ok=True)
    io.open(RECORD, "w", encoding="utf-8").write(
        json.dumps(rec, ensure_ascii=False, indent=2))
    print("\n记录已写 %s" % RECORD)
    return 0


if __name__ == "__main__":
    sys.exit(main())
