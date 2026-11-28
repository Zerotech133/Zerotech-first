# -*- coding: utf-8 -*-
"""seat_ask.py — 席位对话（2026-11-28）。

老田原话：「我认为这里是给对话框更好，可以直接和AI对话找到问题点」

设计：
  与「AI 派单路由」的区别 —— 那个是"该派给谁"，这个是"问这个席位它现在什么情况"。
  关键不是聊天，是**让它的回答有据可查**：
  1) 人设来自 org.json（cn / dept / grade / post / charter_detail）
  2) 工作状态来自平台账本（派单 / 在办任务 / 未闭质询卡），不是让它自己编
  3) 明确约束「账本里没有的就说没有」，避免看起来合理的假汇报

  模型：本地 qwen3.5:9b（与 L5 consult 同一个），拿不到就如实报错，不伪造回答。

用法（由 console_server 调用，不做 CLI）。
"""
from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request

# ---------------------------------------------------------------- 模型注册表
# 2026-11-28：原来只会调 qwen3.5:9b。老田要「可切换的模型」——
# 本机 4 个对话模型 + 天枢 11 个云端模型，统一用 id 路由。
MODELS = [
    # 2026-11-28：reasoning=True 的模型先输出思维链，token 预算必须放大 ——
    # 实测 glm-5.3-flash 在 max_tokens=900 时 reasoning 吃掉全部 900，content=0 字符。
    # 本机 ollama（快、免费、不出网）
    {"id": "ollama/qwen3.5:4b",      "label": "qwen3.5:4b · 本机极速",     "kind": "local", "size": "4.2B",    "reasoning": False},
    {"id": "ollama/qwen3.5:9b",      "label": "qwen3.5:9b · 本机默认",     "kind": "local", "size": "9B",      "reasoning": False},
    {"id": "ollama/qwen3.6:35b-a3b", "label": "qwen3.6:35b-a3b · 本机强", "kind": "local", "size": "35.5B MoE", "reasoning": False},
    {"id": "ollama/qwen3-coder:30b", "label": "qwen3-coder:30b · 本机代码", "kind": "local", "size": "30.5B",  "reasoning": False},
    # 天枢云端（强、需网络、按量）
    {"id": "ts/deepseek-v4-flash",   "label": "deepseek-v4-flash · 云端快", "kind": "cloud", "reasoning": True},
    {"id": "ts/deepseek-v4-pro",     "label": "deepseek-v4-pro · 云端强",   "kind": "cloud", "reasoning": True},
    {"id": "ts/deepseek-v4.1-flash", "label": "deepseek-v4.1-flash · 云端新", "kind": "cloud", "reasoning": True},
    {"id": "ts/glm-5.3",             "label": "glm-5.3 · 云端",              "kind": "cloud", "reasoning": True},
    {"id": "ts/glm-5.3-flash",       "label": "glm-5.3-flash · 云端快",      "kind": "cloud", "reasoning": True},
    {"id": "ts/kimi-k3.1-pro",       "label": "kimi-k3.1-pro · 云端长文",    "kind": "cloud", "reasoning": True},
    {"id": "ts/minimax-m3",          "label": "minimax-m3 · 云端",           "kind": "cloud", "reasoning": True},
    {"id": "ts/qwen3.8-max",         "label": "qwen3.8-max · 云端强",        "kind": "cloud", "reasoning": True},
]
DEFAULT_MODEL = "ollama/qwen3.5:9b"
TIANSHU_BASE = os.environ.get("TIANSHU_BASE", "https://www.tianshullm.cn:13083/v1")


def model_list():
    """给前端用的模型清单（带是否可用）。"""
    out = []
    for m in MODELS:
        d = dict(m)
        if m["kind"] == "cloud":
            d["available"] = bool(_tianshu_key())
            if not d["available"]:
                d["note"] = "未配置 TIANSHU_API_KEY"
        else:
            d["available"] = True
        out.append(d)
    return out


def _tianshu_key():
    """天枢凭据：先环境变量，再读 guanyu profile（本机唯一配好的地方）。"""
    k = os.environ.get("TIANSHU_API_KEY") or ""
    if k:
        return k
    try:
        p = os.path.join(os.path.expanduser("~"), ".hermes", "profiles", "guanyu", "config.yaml")
        t = open(p, encoding="utf-8", errors="replace").read()
        m = re.search(r'api_key:\s*"?(sk-[A-Za-z0-9\-_]+)"?', t)
        return m.group(1) if m else ""
    except OSError:
        return ""


def _call_local(name: str, prompt: str, timeout: float) -> str:
    r = _post("/api/generate", {"model": name, "prompt": prompt, "stream": False,
                                "think": False,
                                "options": {"temperature": 0.2, "num_predict": 700}},
              timeout, base=OLLAMA)
    return (r.get("response") or "").strip()


def _call_tianshu(name: str, prompt: str, timeout: float, maxtok: int = 1200) -> str:
    key = _tianshu_key()
    if not key:
        raise RuntimeError("tianshu_key_missing")
    last = ""
    # 两轮：空答案且 finish_reason=length 说明预算被思维链吃光，翻倍再试一次。
    for budget in (maxtok, maxtok * 2 + 600):
        payload = {"model": name, "messages": [{"role": "user", "content": prompt}],
                   "temperature": 0.2, "max_tokens": budget, "stream": False}
        req = urllib.request.Request(
            TIANSHU_BASE.rstrip("/") + "/chat/completions",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json", "Authorization": "Bearer " + key})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            d = json.loads(r.read().decode("utf-8"))
        ch = (d.get("choices") or [{}])[0]
        ans = ((ch.get("message") or {}).get("content") or "").strip()
        if ans:
            return ans
        last = "finish=%s budget=%d" % (ch.get("finish_reason"), budget)
        if ch.get("finish_reason") != "length":
            break
    raise RuntimeError("empty_after_retry: " + last)


OLLAMA = os.environ.get("OLLAMA_BASE", "http://127.0.0.1:11434")
MODEL = os.environ.get("ZHUGE_SEAT_ASK_MODEL", "qwen3.5:9b")
TIMEOUT = float(os.environ.get("ZHUGE_SEAT_ASK_TIMEOUT", "120"))
MAX_CTX_CHARS = 4000


def _post(path: str, payload: dict, timeout: float, base: str = "") -> dict:
    req = urllib.request.Request(
        (base or OLLAMA) + path,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def build_prompt(seat: dict, work: dict, question: str, history: list | None = None) -> str:
    """把「这个席位是谁」+「账本里它现在什么状态」拼进系统提示，再放问题。"""
    cn = seat.get("cn") or seat.get("agent_id") or "该席位"
    head = (
        f"你是 {cn}（{seat.get('agent_id')}），{seat.get('dept') or '未归属部门'}"
        f"{('·' + seat['post']) if seat.get('post') else ''}，职级 {seat.get('grade') or '未定'}。\n"
        f"你的职责：{seat.get('charter') or seat.get('post') or '（org.json 未写职责）'}\n"
    )

    lines = []
    ds = work.get("dispatches") or []
    if ds:
        lines.append("【接的派单】（来自派单队列账本）")
        lines.append("【口径说明】下面每张单的「任务内容」字段就是这张单要做什么，")
        lines.append("  用户问「这个任务是干什么的」时必须引用该字段原文，不得回答「未记录」。")
        for d in ds[:10]:
            extra = ""
            if d.get("approver"):
                extra += " 审批人=%s" % d.get("approver")
            if d.get("assignee"):
                extra += " 承接=%s" % d.get("assignee")
            if d.get("urge_count"):
                extra += " 已催%d次" % d.get("urge_count")
            if d.get("escalated_to"):
                extra += " 已升级→%s" % d.get("escalated_to")
            lines.append("  - %s 状态=%s%s 已停留=%sh SLA=%sh%s 任务内容：%s" % (
                d.get("tid"), d.get("status"), extra, d.get("dwell_h"), d.get("sla_h"),
                "（已超期）" if d.get("overdue") else "",
                str(d.get("desc") or "")[:200]))
    else:
        lines.append("【接的派单】无")

    ts = work.get("tasks") or []
    if ts:
        lines.append("【在办任务】（来自 devtask 账本）")
        for t in ts[:10]:
            lines.append("  - %s 状态=%s 已挂=%s 天" % (
                str(t.get("topic") or "")[:70], t.get("status"), t.get("age_days")))
    else:
        lines.append("【在办任务】无")

    cs = work.get("cards") or []
    if cs:
        lines.append("【未闭质询卡】" + "、".join(
            "%s(%s)" % (c.get("card_id"), c.get("status")) for c in cs[:8]))
    else:
        lines.append("【未闭质询卡】无")

    body = "\n".join(lines)
    rule = (
        "\n状态语义（判断卡点必须用）:\n"
        "  proposed=等审批；approved=已批待接单；dispatched=已建卡待接；\n"
        "  accepted=已接单，**此时应当正在执行**；done=已完成；rejected=已驳回。\n"
        "\n【卡点定义 · 必须严格按此判】\n"
        "  卡点 = 任何让这张单无法推进、或推进受阻的因素。以下四条任一成立就是有卡点：\n"
        "  1) 单停在 proposed/approved 且没人批/没人接；\n"
        "  2) 单是 accepted 但你没有对应的在办任务 → 叫「接了单未开工」，**算卡点**，\n"
        "     不能因为「未超 SLA」就说无卡点（未超期只说明还没违约，不说明在推进）；\n"
        "  3) 单已超期 → 必须点明超期多少小时；\n"
        "  4) 有未闭质询卡。\n"
        "  只有在「无任何未闭单 + 无在办任务 + 无未闭卡」三者同时成立时，才可以说「无卡点」。\n"
        "\n结论与依据必须一致：若依据里出现了「需立即执行 / 有风险 / 未开工 / 卡住」，\n"
        "结论就不能写「无卡点」—— 这是自相矛盾，必须统一。\n"
        "\n回答要求：\n"
        "1. 只依据上面这份账本事实回答，不要编造账本里没有的数据。\n"
        "2. 账本里查不到的，直接说「账本里没有这一项」，不要用推测填。\n"
        "3. 先给结论（在干什么 / 卡在哪 / 下一步），再给依据（引用上面的具体行）。\n"
        "4. 用中文，不超过 200 字，不要客套。\n"
        "5. 【铁律】你只能汇报账本事实与给出建议，**不得声称自己已执行任何动作**：\n           不许说「已对接」「已通知」「已推进」「已审批」「我已安排」这类话。\n           账本里没有的动作，你一件也没做；你只是读账本、回答问题。\n           用户让你去找谁，你只能回答「该由 X 做 Y，怎么做」，不能回答「我已经做了」。\n"
    )
    hist = ""
    for h in (history or [])[-4:]:
        role = "问" if h.get("role") == "user" else "答"
        hist += "%s：%s\n" % (role, str(h.get("content") or "")[:300])

    return head + "\n" + body + "\n" + rule + (("\n追问上下文：\n" + hist) if hist else "") + "\n问题：" + question


def ask(seat: dict, work: dict, question: str, history: list | None = None,
        model: str = "") -> dict:
    q = (question or "").strip()
    if not q:
        return {"ok": False, "error": "empty_question"}
    if len(q) > 500:
        q = q[:500]
    mid = (model or DEFAULT_MODEL).strip()
    meta = next((m for m in MODELS if m["id"] == mid), None)
    if not meta:
        return {"ok": False, "error": "unknown_model", "model": mid,
                "hint": "可用模型见 GET /api/models"}
    prompt = build_prompt(seat, work, q, history)[:MAX_CTX_CHARS * 2]
    try:
        if meta["kind"] == "cloud":
            budget = 3000 if meta.get("reasoning") else 1200
            ans = _call_tianshu(mid.split("/", 1)[1], prompt, TIMEOUT, maxtok=budget)
        else:
            ans = _call_local(mid.split("/", 1)[1], prompt, TIMEOUT)
    except RuntimeError as exc:
        if "tianshu_key_missing" in str(exc):
            return {"ok": False, "error": "tianshu_key_missing", "model": mid,
                    "hint": "云端需要 TIANSHU_API_KEY（或 guanyu profile 里配好）"}
        if "empty_after_retry" in str(exc):
            return {"ok": False, "error": "empty_after_retry", "model": mid,
                    "hint": "该模型把预算全用在思维链上，已自动加倍仍为空，换一个模型试试"}
        return {"ok": False, "error": str(exc)[:150], "model": mid}
    except (urllib.error.URLError, OSError, ValueError) as exc:
        return {"ok": False, "error": "model_unavailable: %s" % str(exc)[:150], "model": mid,
                "hint": "模型不可达或超时；账本数据不受影响"}
    if not ans:
        return {"ok": False, "error": "empty_answer", "model": mid,
                "hint": "模型返回空（可能命中过滤或超 token 上限）"}
    return {"ok": True, "answer": ans, "model": mid, "model_label": meta["label"],
            "model_kind": meta["kind"],
            "context": {"dispatches": len(work.get("dispatches") or []),
                        "tasks": len(work.get("tasks") or []),
                        "cards": len(work.get("cards") or [])}}


# ---------------------------------------------------------------- 多 AI 博弈
from concurrent.futures import ThreadPoolExecutor, as_completed  # 并行调用用

DEBATE_MODELS_DEFAULT = ["ollama/qwen3.5:9b", "ts/deepseek-v4-flash", "ts/glm-5.3-flash"]


def _extract_evidence(text: str) -> list:
    """从答案里抓账本证据标识（单号/任务号），用于判断这条答案有没有依据。

    2026-11-28：「如果我不在场」的判断依据是认知编号 C-XXXX，同一套「谁引了什么」
    的统计逻辑对认知编号同样成立，所以把 C-\\d{4} 也收进来，让 debate 的
    consensus/unique/no_evidence 三个字段对分身判断直接可用（账本单号不会长成 C-0001）。
    """
    ids = set()
    for pat in (r"D-\d{8}-\d{3}", r"K-[A-Z0-9\-]{6,}", r"WO-[A-Z0-9\-]{6,}",
                r"ZQ-\d{8}-\d{2}", r"C-\d{4}"):
        ids.update(re.findall(pat, text or ""))
    return sorted(ids)


def _ask_raw(prompt: str, mid: str) -> dict:
    """裸调用一个模型：不注入席位/账本上下文，只把 prompt 送过去（2026-11-28）。

    给 council（五角色议事）用 —— 角色 prompt 已经自带职责与问题，不需要再加席位上下文。
    """
    meta = next((m for m in MODELS if m["id"] == mid), None)
    if not meta:
        return {"model": mid, "ok": False, "error": "unknown_model"}
    try:
        if meta["kind"] == "cloud":
            budget = 3000 if meta.get("reasoning") else 1200
            ans = _call_tianshu(mid.split("/", 1)[1], prompt, TIMEOUT, maxtok=budget)
        else:
            ans = _call_local(mid.split("/", 1)[1], prompt, TIMEOUT)
    except Exception as exc:  # noqa: BLE001
        return {"model": mid, "label": meta["label"], "ok": False,
                "error": "%s: %s" % (type(exc).__name__, str(exc)[:120])}
    return {"model": mid, "label": meta["label"], "ok": bool(ans),
            "answer": ans or "", "error": "" if ans else "empty_answer"}


def _ask_one(seat: dict, work: dict, q: str, mid: str, history=None,
             prompt_fn=None) -> dict:
    """单个模型作答（独立、互不可见）。

    prompt_fn(q, history) 可选：换掉 build_prompt（「如果我不在场」用它注入认知池，
    而不用席位账本），并行/失败处理逻辑完全复用。
    """
    meta = next((m for m in MODELS if m["id"] == mid), None)
    if not meta:
        return {"model": mid, "ok": False, "error": "unknown_model"}
    prompt = (prompt_fn(q, history) if prompt_fn
              else build_prompt(seat, work, q, history))[:MAX_CTX_CHARS * 2]
    try:
        if meta["kind"] == "cloud":
            budget = 3000 if meta.get("reasoning") else 1200
            ans = _call_tianshu(mid.split("/", 1)[1], prompt, TIMEOUT, maxtok=budget)
        else:
            ans = _call_local(mid.split("/", 1)[1], prompt, TIMEOUT)
    except Exception as exc:  # noqa: BLE001
        return {"model": mid, "label": meta["label"], "ok": False,
                "error": "%s: %s" % (type(exc).__name__, str(exc)[:120])}
    if not ans:
        return {"model": mid, "label": meta["label"], "ok": False, "error": "empty_answer"}
    return {"model": mid, "label": meta["label"], "ok": True, "answer": ans,
            "evidence": _extract_evidence(ans), "chars": len(ans)}


def _parse_cross_exam(text: str) -> dict:
    """把质证的四行输出解析成结构化总结（2026-11-28）。

    为什么要结构化：三个模型各说一套时，用户要的是「所以结论是什么」，
    不是三段论述。解析失败时各字段留空，由调用方决定是否展示原文。
    """
    out = {"verdict": "", "disagreement": "", "trusted": "", "next_action": "",
           "decision": ""}
    if not text:
        return out
    pat = {
        "verdict": r"结论[：:]\s*(.+)",
        "disagreement": r"分歧[：:]\s*(.+)",
        "trusted": r"可信[：:]\s*(.+)",
        "next_action": r"下一步[：:]\s*(.+)",
        "decision": r"主公决策[：:]\s*(.+)",
    }
    for k, p in pat.items():
        m = re.search(p, text)
        if m:
            out[k] = m.group(1).strip()
    return out


def _cross_examine(seat: dict, work: dict, q: str, firsts: list,
                   prompt_fn=None, cog_block="") -> dict:
    """第二轮：把别人的答案给每个模型看，让它判断谁对、自己哪里可能错。

    只对**说得不一样的**情况才做（全部一致就没有质证的必要）。
    prompt_fn 给定时（分身判断），评审问题改成「哪个结论更符合上面列出的判断标准」，
    不再提「账本事实」——分身判断的裁判依据是认知编号，不是派单账本。
    """
    ok_ans = [a for a in firsts if a.get("ok")]
    if len(ok_ans) < 2:
        return {}
    panel = "\n\n".join("【%s 的回答】\n%s" % (a["label"], a["answer"][:600]) for a in ok_ans)
    if prompt_fn is None:
        crit_q = ("同一个问题，几个不同的 AI 分别作答如下。请你作为收敛者，"
                  "把它们的说法收成一个可执行的结论。\n"
                  "只能依据账本，不许猜；不许编造账本里没有的内容。\n"
                  "严格用四行回答，每行以字段名开头，不要别的话：\n"
                  "结论：<一句话，到底有没有问题、是什么问题>\n"
                  "分歧：<谁和谁不一致，谁错了、错在哪>\n"
                  "可信：<哪个模型的答案最吻合账本，一句话理由>\n"
                  "下一步：<具体动作，谁在什么时候做什么>")
    else:
        crit_q = ("这是同一位决策者的分身场景。几个不同的 AI 按他的判断标准对同一场景分别给出判断。"
                  "请你作为收敛者，收成一个**他能直接照着做的决策**。\n"
                  "只能引用上面标准里的编号，不许引入标准之外的依据。\n"
                  "严格用五行回答，每行以字段名开头：\n"
                  "主公决策：<按他的标准，他会怎么判——一句话，用第一人称「他会…」>\n"
                  "结论：<一句话，客观事实层面是什么状况>\n"
                  "分歧：<谁和谁不一致，谁引用了不存在的编号>\n"
                  "可信：<哪个结论更符合标准，一句话理由>\n"
                  "下一步：<按这位决策者的做法，谁在什么时候做什么>")
    if cog_block:
        crit_q = crit_q + "\n\n【他的判断标准（只能引用编号，不许引入标准之外的依据）】\n" + cog_block
    prompts = "原问题：" + q + "\n\n" + panel
    mid = ok_ans[0]["model"]  # 用其中最快那个做评审即可（省时省钱）
    meta = next((m for m in MODELS if m["id"] == mid), None)
    if not meta:
        return {}
    try:
        if prompt_fn is None or cog_block:
            full = build_prompt(seat, work, crit_q + "\n\n" + prompts, None)[:MAX_CTX_CHARS * 2]
        # 2026-11-28：有 cog_block 时必须走 build_prompt —— 若走 prompt_fn，它会把 crit_q 当成「场景」传给 build_judge_prompt，模型就去判断场景而不是回答五行。
        else:
            full = prompt_fn(crit_q + "\n\n" + prompts, None)[:MAX_CTX_CHARS * 2]
        if meta["kind"] == "cloud":
            ans = _call_tianshu(mid.split("/", 1)[1], full, TIMEOUT,
                                maxtok=3000 if meta.get("reasoning") else 1200)
        else:
            ans = _call_local(mid.split("/", 1)[1], full, TIMEOUT)
    except Exception as exc:  # noqa: BLE001
        return {"error": "%s: %s" % (type(exc).__name__, str(exc)[:120])}
    _sum = _parse_cross_exam(ans)
    return {"by": mid, "text": ans, "evidence": _extract_evidence(ans),
            "summary": _sum}


def debate(seat: dict, work: dict, q: str, models=None, history=None,
           prompt_fn=None, persona_cognitions=None) -> dict:
    """多模型独立作答 + 交叉质证。

    prompt_fn 可选：替换 build_prompt（供 judge_by_persona 注入认知池）。
    persona_cognitions 可选（2026-11-28）：直接传认知列表，内部自动构造 prompt_fn，
    让三个模型都按「这个人的判断标准」作答，质证里多一行「主公决策」。
    """
    _cog_block = ""
    if persona_cognitions and prompt_fn is None:
        _kept, _ = judge_verified(persona_cognitions)
        if _kept:
            def prompt_fn(q_text, _history=None):  # noqa: F811  局部覆盖
                return build_judge_prompt(_kept, q_text)
            _cog_block = "\n".join(
                "%d. [%s] %s" % (i, c["cid"], c["claim"])
                for i, c in enumerate(_kept, 1))
    q = (q or "").strip()
    if not q:
        return {"ok": False, "error": "empty_question"}
    mids = [m for m in (models or DEBATE_MODELS_DEFAULT) if m]
    mids = mids[:4]  # 最多 4 个，再多没有边际收益
    outs = []
    # 并行：串行三个云端模型要 4 分钟，并行只要最慢那个的时间
    with ThreadPoolExecutor(max_workers=len(mids)) as ex:
        futs = {ex.submit(_ask_one, seat, work, q, m, history, prompt_fn): m for m in mids}
        for f in as_completed(futs):
            outs.append(f.result())
    outs.sort(key=lambda x: mids.index(x["model"]) if x["model"] in mids else 9)

    ok = [o for o in outs if o.get("ok")]
    res = {"ok": bool(ok), "question": q, "answers": outs,
           "models": mids, "answered": len(ok)}
    if not ok:
        res["error"] = "all_models_failed"
        return res

    # 独立算共识/分歧：按"提到的证据集合"和"关键词"粗对齐
    # 2026-11-28：共识原定义是「所有模型都提到」（交集），实际太严 ——
    # 3 个模型里 2 个引了同一个单号、第 3 个只说"D 单"没写全号，交集就空了，
    # 但事实上有共识。改成「≥2 个模型提到」即为共识，只 1 个提到的单列待查。
    ev_sets = {o["model"]: set(o.get("evidence") or []) for o in ok}
    ev_cnt = {}
    for _m, _s in ev_sets.items():
        for _e in _s:
            ev_cnt[_e] = ev_cnt.get(_e, 0) + 1
    common = {e for e, n in ev_cnt.items() if n >= 2}
    only_one = {m: sorted(s - common) for m, s in ev_sets.items() if s - common}

    res["consensus_evidence"] = sorted(common)          # 所有模型都提到的证据 = 可信
    res["unique_evidence"] = only_one                   # 只有某个模型提到的 = 要查
    res["no_evidence"] = [o["model"] for o in ok if not o.get("evidence")]  # 没引证据的

    # 交叉质证（只在不同说法时做）
    if len(ok) >= 2:
        res["cross_exam"] = _cross_examine(seat, work, q, ok, prompt_fn=prompt_fn,
                                           cog_block=_cog_block)
    return res


# ---------------------------------------------------------- 「如果我不在场」判断
# 2026-11-28 第 9 个 tab persona。老田要的是「我不在场时，分身按我验证过的标准怎么判」。
#
# 三条硬规则（契约第六节 + 第八节禁区）：
#   1) 只用 status=verified 的认知。draft / deprecated **一律不进 prompt** ——
#      这条在 build_judge_prompt 里再过滤一次，不信任调用方（哪怕有人把 draft 混进来，
#      prompt 里也不会出现它的编号和内容）。
#   2) 纯函数：不读账本、不落盘、不 import build_persona。认知由调用方传进来，
#      所以这一层可以单测、可以重放，也不会因为账本坏了而给出假判断。
#   3) 判断本身也走博弈：复用 debate() 让 N 个模型各自判 + 交叉收敛，再合成一个结论，
#      避免「一个模型说了算」。
JUDGE_MODELS_DEFAULT = list(DEBATE_MODELS_DEFAULT)
JUDGE_MAX_SCENARIO = 500          # 与 API 层校验同值（HTTP 层先拦，这里再兜一次）
_CID_RE = re.compile(r"C-\d{4}")

JUDGE_ASK = (
    "请判断：这位决策者遇到这个场景会怎么做？\n"
    "要求：\n"
    "1. 结论一句话（他的第一反应）\n"
    "2. 依据：必须引用上面认知的编号，至少 1 条，最多 3 条\n"
    "3. 风险：这个判断在什么情况下可能不适用\n"
    "输出严格三行，不要额外解释：\n"
    "结论：<一句话>\n"
    # 2026-11-28 实测踩到：这里原来写「（如 C-0003）」当格式示例，结果账本里
    # C-0003 正好是一条 draft —— prompt 里出现了一个未核验认知的编号，模型照
    # 示例抄 C-0003 当依据，等于让 draft 混进了判断。示例里不许写真实格式的编号。
    "依据：C-00NN、C-00MM（换成上面真实存在的编号）\n"
    "风险：<一句话>"
)

_LABEL_PATTERNS = [
    (re.compile(r"^(?:结论|判断|第一反应)\s*[:：]\s*(.+)$"), "verdict"),
    (re.compile(r"^(?:依据|依据编号|引用编号|引用)\s*[:：]\s*(.+)$"), "basis_text"),
    (re.compile(r"^(?:风险|不适用|边界例外|边界)\s*[:：]\s*(.+)$"), "risk"),
]


def _cids_in(text: str) -> list:
    """答案里出现的认知编号（去重、保持首次出现顺序）。"""
    out = []
    for c in _CID_RE.findall(text or ""):
        if c not in out:
            out.append(c)
    return out


def _labels(text: str) -> dict:
    """把「结论：/依据：/风险：」三行拆出来；模型不按格式时用首行兜底。"""
    res = {"verdict": "", "basis_text": "", "risk": ""}
    for raw in (text or "").splitlines():
        s = raw.replace("**", "").strip().lstrip("-*·># ").strip()
        if not s:
            continue
        # 去掉行首编号："1. " / "1) " / "① " / "（1）"
        s = re.sub(r"^[（(]?\s*(?:\d{1,2}|[一二三四五六])\s*[）).、]\s*", "", s).strip()
        for pat, fld in _LABEL_PATTERNS:
            m = pat.match(s)
            if m and not res[fld]:
                res[fld] = m.group(1).strip()
                break
    if not res["verdict"]:
        for raw in (text or "").splitlines():
            s = raw.replace("**", "").strip()
            if s and not re.match(r"^(?:依据|风险)", s):
                res["verdict"] = s
                break
    return res


def judge_verified(cognitions) -> tuple:
    """过滤 + 归一：只留 status=verified **且 source=user**，去掉缺 cid/claim 的，按 cid 升序去重。

    2026-11-28：加 source 维度后，agent 来源的认知（从 code 反推的工程原则）
    不参与"他会怎么判" —— 那是 AI 的习惯，不是他的判断。

    返回 (kept, dropped)。dropped 用来向调用方交代「哪些为什么没进判断」——
    契约要求 draft 不参与判断，但没说可以悄悄丢掉，所以调用方能看到被排除了几条。
    """
    kept, dropped, seen = [], [], set()
    for c in (cognitions or []):
        if not isinstance(c, dict):
            dropped.append({"cid": "", "why": "not_object"})
            continue
        cid = str(c.get("cid") or "").strip()
        claim = str(c.get("claim") or "").strip()
        st = str(c.get("status") or "").strip()
        if st != "verified":
            dropped.append({"cid": cid, "why": "status=%s" % (st or "missing")})
            continue
        # 2026-11-28：来源过滤 —— agent 来源是 AI 从 code 反推的原则，不算他的判断
        src = str(c.get("source") or "user").strip().lower()
        if src != "user":
            dropped.append({"cid": cid, "why": "source=%s（AI 反推的原则，不参与他的判断）" % src})
            continue
        if not cid or not claim:
            dropped.append({"cid": cid, "why": "missing_cid_or_claim"})
            continue
        if cid in seen:
            continue
        seen.add(cid)
        # status 必须带上：judge_verified 对「已归一的 kept」再跑一次时要幂等
        # （2026-11-28 自测踩到：不带 status 时二次过滤把三条 verified 全丢了，
        #   prompt 里变成「暂无已核验的判断标准」，模型只能按格式示例瞎编依据）
        kept.append({"cid": cid, "claim": claim, "status": "verified",
                     "risk": str(c.get("risk") or ""), "dim": str(c.get("dim") or ""),
                     # 2026-11-28：带上适用条件，否则模型会拿 A 条套 B 场景
                     "applies_when": str(c.get("applies_when") or "")})
    kept.sort(key=lambda x: x["cid"])
    return kept, dropped


def build_judge_prompt(cognitions, scenario: str, ask: str = "") -> str:
    """把「已验证的判断标准」+ 场景拼成判断 prompt。

    cognitions 这里会再过一次 verified 过滤（硬规则不依赖调用方自觉）。
    """
    kept, _dropped = judge_verified(cognitions)
    _lines = []
    for i, c in enumerate(kept, 1):
        _ln = "%d. [%s] %s" % (i, c["cid"], c["claim"])
        _aw = str(c.get("applies_when") or "").strip()
        if _aw:
            _ln += "\n   适用：%s" % _aw
        _lines.append(_ln)
    base = (
        "你正在扮演一位决策者的判断方式。以下是他已验证的判断标准（每条带编号与适用条件）：\n"
        + ("\n".join(_lines) if _lines else "（暂无已核验的判断标准）")
        + "\n\n【重要】先判断哪几条的「适用」与当前场景吻合，只用吻合的；\n"
        "不适用的条目即使字面相关也不要引用 —— 例如「单还在审批」的场景\n"
        "不能用「单已到执行人」那条。\n"
        + "\n现在有一个场景：" + (scenario or "").strip() + "\n"
    )
    return base + "\n" + (ask or JUDGE_ASK)


def judge_by_persona(cognitions, scenario: str, models=None) -> dict:
    """「如果我不在场」：按已验证认知判断一个假设场景。

    输出（契约第六节）：
        {"ok": true, "verdict": "...", "basis": ["C-0003"], "risk": "...", "debate": {...}}

    basis 的取法：各模型答案里正则抓 C-XXXX 收集 → 按「被几个模型引用」排序 →
    只保留认知池里真实存在的编号（模型编出来的编号不算依据，单列 basis_unknown）→ 取前 3。
    """
    sc = (scenario or "").strip()
    if not sc:
        return {"ok": False, "error": "empty_scenario", "hint": "场景不能为空"}
    if len(sc) > JUDGE_MAX_SCENARIO:
        return {"ok": False, "error": "scenario_too_long",
                "hint": "场景不超过 %d 字（当前 %d 字）" % (JUDGE_MAX_SCENARIO, len(sc))}

    kept, dropped = judge_verified(cognitions)
    pool = {c["cid"] for c in kept}
    if not kept:
        return {"ok": False, "error": "no_verified_cognitions",
                "hint": "池里没有已核验认知，分身无法判断（draft 不参与判断）",
                "excluded": dropped, "excluded_count": len(dropped)}

    base_prompt = build_judge_prompt(kept, sc)

    def _prompt_fn(q_text, _history=None):
        """debate 每轮问的 q：首轮是本场景 → 用标准判断要求；评审轮是它自己的评审问题。"""
        qt = (q_text or "").strip()
        if not qt or qt == sc:
            return base_prompt
        return build_judge_prompt(kept, sc, ask=qt)

    mids = [m for m in (models or JUDGE_MODELS_DEFAULT) if m][:4]
    deb = debate({"agent_id": "PERSONA", "cn": "决策者分身"}, {}, sc,
                 models=mids, prompt_fn=_prompt_fn)

    ans = [a for a in (deb.get("answers") or []) if a.get("ok")]
    if not ans:
        return {"ok": False, "error": "all_models_failed",
                "hint": "三个模型都没答上来（模型不可达/超时），判断不可得，不伪造结论",
                "scenario": sc, "debate": deb,
                "pool": {"verified": len(kept), "cids": sorted(pool),
                         "excluded": dropped, "excluded_count": len(dropped)}}

    # 逐模型解析 + 编号投票
    votes = {}
    for a in ans:
        j = _labels(a.get("answer") or "")
        a["judgement"] = j
        a["basis"] = _cids_in(j.get("basis_text") or "") or _cids_in(a.get("answer") or "")
        for c in a["basis"]:
            votes[c] = votes.get(c, 0) + 1
    known = sorted((c for c in votes if c in pool), key=lambda c: (-votes[c], c))
    unknown = sorted(c for c in votes if c not in pool)

    # 收敛：取「与共识依据重合最多」的那个模型的说法当正文（同分取排在前面的模型）
    rep, best_ov = ans[0], -1
    for a in ans:
        ov = len(set(a["basis"]) & set(known))
        if ov > best_ov:
            rep, best_ov = a, ov
    verdict = (rep["judgement"].get("verdict") or "").strip()
    risk = (rep["judgement"].get("risk") or "").strip()
    if not risk:
        risk = next(((a["judgement"].get("risk") or "").strip()
                     for a in ans if (a["judgement"].get("risk") or "").strip()), "")
    if not verdict:
        first = (rep.get("answer") or "").strip().splitlines()
        verdict = first[0][:200] if first else ""

    deb_out = dict(deb)
    deb_out["unknown_basis"] = unknown
    deb_out["judgements"] = [{
        "model": a["model"], "label": a.get("label"),
        "verdict": a["judgement"].get("verdict"),
        "basis": a["basis"],
        "risk": a["judgement"].get("risk"),
    } for a in ans]

    return {
        "ok": True,
        "verdict": verdict,
        "basis": known[:3],          # 与 prompt 要求一致：最多 3 条
        "risk": risk,
        "debate": deb_out,
        "scenario": sc,
        "pool": {"verified": len(kept), "cids": sorted(pool),
                 "excluded": dropped, "excluded_count": len(dropped)},
        "agreement": {
            "answered": len(ans), "of": len(mids),
            "basis_votes": votes,
            "basis_unknown": unknown,
            "unanimous": len({tuple(a["basis"]) for a in ans}) == 1,
            "picked_model": rep["model"],
        },
    }


# ---------------------------------------------------------------- 五角色议事
COUNCIL_ROLES = [
    {"agent_id": "A0", "name": "田丰", "post": "幕府参谋长",
     "duty": "统筹全局、定优先级、决定谁来做、什么时候做。你看的是整盘棋。"},
    {"agent_id": "AI1", "name": "诸葛亮", "post": "军师（方法论）",
     "duty": "给方法论与判据：这件事该用什么标准判断，题面怎么出，怎么验证。"
             "你不写业务实现。"},
    {"agent_id": "ZHAOYUN", "name": "赵云", "post": "治理官",
     "duty": "管边界与风险：这么做会不会越权、会不会动到不该动的东西、"
             "有没有合规或不可逆风险。"},
    {"agent_id": "GUANYU", "name": "关羽", "post": "整治官（代码审计/技术债）",
     "duty": "管质量与技术债：现有实现有没有缺陷、要不要重构、会不会留坑。"},
    {"agent_id": "HUANGZHONG", "name": "黄忠", "post": "验收官",
     "duty": "管验收：怎么算做完了，用什么证据证明，谁签字。没有验收标准就不算交付。"},
]


def _role_prompt(role: dict, q: str, context: str = "") -> str:
    return (
        "你是%s，%s。\n你的职责：%s\n\n"
        "现在有一个问题需要指挥部决定：\n%s\n"
        "%s"
        "\n请只回答三点，严格用字段名开头，不要别的话：\n"
        "方案：<你认为该怎么干，具体动作，不要空话套话>\n"
        "执行人：<谁去干，写席位名或角色；如果该你干就写你自己>\n"
        "理由：<为什么这么干，一句话>"
        % (role["name"], role["post"], role["duty"], q,
           ("\n背景：\n" + context + "\n") if context else "")
    )


def _parse_role_answer(ans: str) -> dict:
    import re as _re
    out = {"plan": "", "who": "", "reason": ""}
    for k, p in (("plan", r"方案[：:]\s*(.+)"),
                 ("who", r"执行人[：:]\s*(.+)"),
                 ("reason", r"理由[：:]\s*(.+)")):
        m = _re.search(p, ans or "")
        if m:
            out[k] = m.group(1).strip()
    if not out["plan"]:
        first = next((l.strip() for l in (ans or "").split("\n") if l.strip()), "")
        out["plan"] = first[:200]
    return out


SYNTH_ASK = """五角色对同一个问题的意见如下。请你作为汇总者，把它们收成**一条可以直接照做的命令**。

%s

严格用六行回答，每行以字段名开头：
命令：<一句话，说清楚做什么，能直接被执行的>
执行人：<谁是第一责任人>
步骤：<1) … 2) … 3) …，不超过三步>
分歧：<哪个角色和别人不一样，差在哪>
风险：<最可能出问题的地方>
需裁决：<是/否> —— <如果是，说明人类必须拍板的是哪一点；如果否，说明为什么五方已一致>"""


def council(q: str, context: str = "", models=None, model_for_role=None) -> dict:
    """五角色各出方案 + 汇总成可执行命令。不改任何账本，纯咨询。"""
    q = (q or "").strip()
    if not q:
        return {"ok": False, "error": "empty_question"}
    # 2026-11-28：默认用云端快模型 —— 5 个角色并行打本机 ollama 会排队（实测 600s 超时），
    # 云端并发能力好得多。可用 models 覆盖。
    if models:
        mid = models[0]
    else:
        mid = next((m for m in DEBATE_MODELS_DEFAULT
                    if m.startswith("ts/") or "flash" in m), DEBATE_MODELS_DEFAULT[0])
    if not mid:
        return {"ok": False, "error": "no_model"}

    from concurrent.futures import ThreadPoolExecutor, as_completed

    def _one(role):
        r = _ask_raw(_role_prompt(role, q, context), mid)
        if not r.get("ok"):
            return {"agent_id": role["agent_id"], "name": role["name"], "post": role["post"],
                    "ok": False, "error": r.get("error")}
        parsed = _parse_role_answer(r.get("answer") or "")
        return {"agent_id": role["agent_id"], "name": role["name"], "post": role["post"],
                "ok": True, "raw": r.get("answer"), **parsed}

    outs = []
    with ThreadPoolExecutor(max_workers=len(COUNCIL_ROLES)) as ex:
        futs = [ex.submit(_one, role) for role in COUNCIL_ROLES]
        for f in as_completed(futs):
            outs.append(f.result())
    order = {r["agent_id"]: i for i, r in enumerate(COUNCIL_ROLES)}
    outs.sort(key=lambda x: order.get(x["agent_id"], 9))

    ok_roles = [o for o in outs if o.get("ok")]
    res = {"ok": bool(ok_roles), "question": q, "roles": outs,
           "answered": len(ok_roles), "total_roles": len(COUNCIL_ROLES)}
    if not ok_roles:
        res["error"] = "all_roles_failed"
        return res

    # 汇总
    panel = "\n\n".join(
        "【%s（%s）】\n方案：%s\n执行人：%s\n理由：%s"
        % (o["name"], o["post"], o["plan"], o["who"], o["reason"])
        for o in ok_roles)
    synth = _ask_raw(SYNTH_ASK % panel, mid)
    if synth.get("ok"):
        res["synthesis"] = _parse_synthesis(synth.get("answer") or "")
        res["synthesis_raw"] = synth.get("answer")
    else:
        res["synthesis"] = {}
        res["synthesis_error"] = synth.get("error")
    return res


def _parse_synthesis(ans: str) -> dict:
    import re as _re
    out = {"command": "", "owner": "", "steps": "", "disagreement": "",
           "risk": "", "needs_human": ""}
    for k, p in (("command", r"命令[：:]\s*(.+)"),
                 ("owner", r"执行人[：:]\s*(.+)"),
                 ("steps", r"步骤[：:]\s*(.+)"),
                 ("disagreement", r"分歧[：:]\s*(.+)"),
                 ("risk", r"风险[：:]\s*(.+)"),
                 ("needs_human", r"需裁决[：:]\s*(.+)")):
        m = _re.search(p, ans or "")
        if m:
            out[k] = m.group(1).strip()
    if not out["command"]:
        first = next((l.strip() for l in (ans or "").split("\n") if l.strip()), "")
        out["command"] = first[:200]
    return out

