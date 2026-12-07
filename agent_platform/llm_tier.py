#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""llm_tier — 本地模型分级调用封装（9b/35b 快判 → 32B 复核）。

背景（2026-11-22 实测）：
  32B R1（远端节点）  3/3 判对   13.5s / 410 tok   走 /v1/chat/completions
  qwen3.5:9b（本机）   2/3 判对    1.3s /  36 tok   走 /api/chat + think:false
  qwen3.6:35b（本机）  2/3 判对    1.0s /  31 tok   走 /api/chat + think:false

  判对率只差一题，但耗时差 10-13 倍。
  治理岗多是批量判断 → 直接全换 32B 会让总时长涨 10 倍。

策略（三层）：
  第 1 层  快判     本机 9b 或 35b（/api/chat + think:false），约 1s
  第 2 层  复核     第 1 层不确定时送 32B（/v1），约 13s
  第 3 层  人工     两层结论冲突 → 返回 escalated=True

★ 端点差异是硬事实，不能混：
  - qwen3 系列在 /v1 端点 content 永远为空（token 打满但两边都空，HTTP 200 不报错）
  - 32B R1 是推理模型：num_predict < 600 时 thinking 会吃光 token 导致 content 空
    （2026-11-22 修正：之前记成「/api/chat 只出 thinking」是误判，实际是 token 不够），必须走 /v1

用法：
    from llm_tier import quick_judge, tiered_judge

    # 只要快判
    r = quick_judge("判断下面这条数据有没有断点：...")
    print(r.answer, r.elapsed, r.model)

    # 快判 + 必要时复核
    r = tiered_judge("判断断点在哪一环：...")
    print(r.answer, r.escalated, r.layer, r.reason)

    # 强制走 32B
    r = tiered_judge("...", force_strong=True)

CLI：
    python -X utf8 llm_tier.py --prompt "..." [--force-strong] [--json]
    python -X utf8 llm_tier.py --selftest
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field, asdict

# ══════════════════════════════════════════════════════════════════
# 埋点（2026-12-07）：LLM 调用台账
#   本模块的每次真实调用都进 PG 台账 v2_llm_call_ledger，
#   让「调用量 / token / 延迟」变成可查事实而不是估算。
#   关键约束：埋点失败绝不阻断业务 —— 门面自带熔断与异常吞没。
# ══════════════════════════════════════════════════════════════════


def _telemetry():
    """惰性加载埋点门面；加载失败返回 None（跳过埋点，不阻断）。"""
    try:
        import importlib.util
        from pathlib import Path

        tools_dir = Path(__file__).resolve().parent.parent / "tools"
        mod_path = tools_dir / "llm_telemetry.py"
        if not mod_path.exists():
            return None
        key = "llm_telemetry_agent_platform"
        if key in sys.modules:
            return sys.modules[key]
        spec = importlib.util.spec_from_file_location(key, str(mod_path))
        if spec is None or spec.loader is None:
            return None
        mod = importlib.util.module_from_spec(spec)
        sys.modules[key] = mod          # ★ 先注册再 exec（dataclass 反查 sys.modules）
        spec.loader.exec_module(mod)
        return mod
    except Exception:  # noqa: BLE001 — 埋点模块本身出问题也不能影响主流程
        return None


def _record_call(model: str, endpoint: str, prompt_tokens: int, response_tokens: int,
                 latency_ms: int, status: str, caller: str,
                 error_type: str = "", note: str = "") -> None:
    """写一条调用台账。任何失败都静默跳过（观测不该拖垮业务）。"""
    tel = _telemetry()
    if tel is None:
        return
    try:
        tel.record_llm_call(
            model=model, endpoint=endpoint,
            prompt_tokens=prompt_tokens, response_tokens=response_tokens,
            latency_ms=latency_ms, status=status, caller=caller,
            error_type=error_type, note=note,
        )
    except Exception:  # noqa: BLE001 — 埋点异常绝不外泄到业务路径
        pass

# ══════════════════════════════════════════════════════════════════
# 端点定义（与 config/llm_endpoint.json 保持一致，但独立成常量
#   避免本模块依赖那个配置文件 —— 它含运维说明不适合运行时解析）
# ══════════════════════════════════════════════════════════════════

FAST_ENDPOINTS = [
    # (标签, url, model, 说明)
    ("qwen3.6:35b-a3b", "http://127.0.0.1:11434/api/chat", "qwen3.6:35b-a3b",
     "本机 MoE，最快（1.0s）"),
    ("qwen3.5:9b", "http://127.0.0.1:11434/api/chat", "qwen3.5:9b",
     "本机 Dense 9b（1.3s），业务负载下可能被抢占"),
]

STRONG_ENDPOINT = (
    "DeepSeek-R1-32B",
    "http://10.8.0.5:11434/v1/chat/completions",
    "hengwen/DeepSeek-R1-Distill-Qwen-32B:q4_k_m",
    "10.8.0.5 的 32B 推理模型（13.5s），判对率最高",
)

# 不确定信号：出现这些词说明第 1 层拿不准，该送复核
HESITATION_MARKERS = [
    "不确定", "可能", "也许", "倾向", "似乎", "有待", "无法确定",
    "取决于", "视情况", "大概率", "应该是", "不太确定",
    "not sure", "unclear", "maybe", "depends",
]


@dataclass
class Result:
    """统一的返回结构。"""
    ok: bool
    answer: str
    model: str
    layer: int              # 1=快判 2=复核 0=失败
    elapsed: float
    tokens: int = 0
    escalated: bool = False  # 是否升级到第 2 层
    conflict: bool = False   # 两层结论是否冲突
    reason: str = ""         # 为什么升级 / 为什么冲突
    fast_answer: str = ""    # 第 1 层的原始答案（升级时保留）
    error: str = ""
    reasoning_chars: int = 0

    def to_dict(self) -> dict:
        return asdict(self)


# ══════════════════════════════════════════════════════════════════
# 底层调用：两个端点的请求/响应形态不同，必须分开
# ══════════════════════════════════════════════════════════════════

def _post(url: str, payload: dict, timeout: int) -> tuple[dict | None, float, str]:
    req = urllib.request.Request(
        url, data=json.dumps(payload).encode("utf-8"), method="POST",
        headers={"Content-Type": "application/json"})
    t0 = time.monotonic()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read()), time.monotonic() - t0, ""
    except urllib.error.HTTPError as e:
        return None, time.monotonic() - t0, f"HTTP {e.code}: {e.read()[:200]}"
    except Exception as e:
        return None, time.monotonic() - t0, f"{type(e).__name__}: {str(e)[:140]}"


def _call_fast(url: str, model: str, prompt: str, *,
               temperature: float = 0.1, max_tokens: int = 1500,
               timeout: int = 180) -> tuple[str, int, int, float, str]:
    """本机 Ollama 原生端点：走 /api/chat + think:false。

    返回 (content, tokens, reasoning_chars, elapsed, error)
    """
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "options": {"temperature": temperature, "num_predict": max_tokens},
        "think": False,          # ★ 关键：qwen3 默认开 thinking 会吃光 token
        "stream": False,
    }
    d, el, err = _post(url, payload, timeout)
    if err or d is None:
        _record_call(model, "/api/chat", 0, 0, int(el * 1000), "error",
                     "llm_tier.fast", error_type=(err or "empty_response")[:80])
        return "", 0, 0, el, err or "空响应"
    msg = d.get("message") or {}
    content = (msg.get("content") or "").strip()
    thinking = (msg.get("thinking") or "").strip()
    tok = d.get("eval_count") or 0
    p_tok = d.get("prompt_eval_count") or 0
    _record_call(model, "/api/chat", p_tok, tok, int(el * 1000), "ok", "llm_tier.fast")
    if not content and thinking:
        return "", tok, len(thinking), el, "只出 thinking 不出 content"
    return content, tok, len(thinking), el, ""


def _call_strong(url: str, model: str, prompt: str, *,
                 temperature: float = 0.1, max_tokens: int = 2000,
                 timeout: int = 400) -> tuple[str, int, int, float, str]:
    """远端 OpenAI 兼容端点：走 /v1/chat/completions。

    返回 (content, tokens, reasoning_chars, elapsed, error)
    """
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "temperature": temperature,
        "max_tokens": max_tokens,
        "stream": False,
    }
    d, el, err = _post(url, payload, timeout)
    if err or d is None:
        _record_call(model, "/v1/chat/completions", 0, 0, int(el * 1000), "error",
                     "llm_tier.strong", error_type=(err or "empty_response")[:80])
        return "", 0, 0, el, err or "空响应"
    ch = (d.get("choices") or [{}])[0]
    msg = ch.get("message") or {}
    content = (msg.get("content") or "").strip()
    reasoning = (msg.get("reasoning_content") or "").strip()
    usage = d.get("usage") or {}
    tok = usage.get("completion_tokens") or 0
    p_tok = usage.get("prompt_tokens") or 0
    _record_call(model, "/v1/chat/completions", p_tok, tok, int(el * 1000), "ok",
                 "llm_tier.strong")
    if not content and reasoning:
        return "", tok, len(reasoning), el, "只出 reasoning 不出 content"
    return content, tok, len(reasoning), el, ""


# ══════════════════════════════════════════════════════════════════
# 对外接口
# ══════════════════════════════════════════════════════════════════

def quick_judge(prompt: str, *, prefer: str = "auto", **kw) -> Result:
    """第 1 层：本机快判。失败时自动换下一个快档模型。"""
    order = FAST_ENDPOINTS
    if prefer != "auto":
        order = sorted(FAST_ENDPOINTS, key=lambda x: 0 if x[0] == prefer else 1)

    errors = []
    for label, url, model, note in order:
        content, tok, rchars, el, err = _call_fast(url, model, prompt, **kw)
        if content:
            return Result(ok=True, answer=content, model=label, layer=1,
                          elapsed=round(el, 2), tokens=tok,
                          reasoning_chars=rchars)
        errors.append(f"{label}: {err}")

    return Result(ok=False, answer="", model="", layer=0, elapsed=0.0,
                  error="; ".join(errors) or "所有快档模型都失败")


def strong_judge(prompt: str, **kw) -> Result:
    """第 2 层：32B 复核。"""
    label, url, model, note = STRONG_ENDPOINT
    content, tok, rchars, el, err = _call_strong(url, model, prompt, **kw)
    if content:
        return Result(ok=True, answer=content, model=label, layer=2,
                      elapsed=round(el, 2), tokens=tok,
                      reasoning_chars=rchars)
    return Result(ok=False, answer="", model=label, layer=0,
                  elapsed=round(el, 2), error=err)


def _needs_escalation(fast: Result) -> tuple[bool, str]:
    """判断第 1 层结果是否该送复核。"""
    if not fast.ok:
        return True, f"第 1 层失败：{fast.error[:60]}"
    ans = fast.answer.strip()
    # 2026-11-22 修：原阈值 8 字符太严，"环节1" / "信号B" / "你好" 这类
    # 正确但简短的答案会被误升级。改为：
    #   1 编号类答案（环节N / 信号X / 数字）只要非空就算有效
    #   2 其它答案降到 4 字符
    import re as _re
    if not ans:
        return True, "答案为空"
    is_code_like = bool(_re.fullmatch(
        r"(环节|信号|选项|方案|层级|步骤)?\s*[A-Za-z0-9一二三四五六七八九十]{1,3}[。.]?",
        ans))
    if is_code_like:
        return False, ""          # 编号类：短也有效
    if len(ans) < 4:
        return True, f"答案过短（{len(ans)} 字符）"
    low = ans.lower()
    hit = [m for m in HESITATION_MARKERS if m.lower() in low]
    if hit:
        return True, f"含不确定措辞：{'/'.join(hit[:3])}"
    if fast.tokens and fast.tokens > 1200:
        return True, f"token 用量偏高（{fast.tokens}），可能没收敛"
    return False, ""


def _answers_conflict(a: str, b: str) -> tuple[bool | None, str]:
    """粗判两条答案是否冲突。

    ★ 2026-11-22 分级修正：判据强度不同，不能一律二分。
      返回 (状态, 说明)：
        False    明确不冲突（有强证据一致）
        True     明确冲突（有强证据对立）
        None     不确定（只有弱信号，不该倒向任何边 —— 交人看）

    强判据：
      1 一条是另一条的子串
      2 提取出的「编号/选项」一致 → 不冲突；不一致 → 冲突
    弱判据：
      3 关键词重合度（中文 bigram / 英文术语）—— 高则倾向不冲突，低则「不确定」
    """
    if not a or not b:
        return False, ""
    a2, b2 = a.strip(), b.strip()
    if a2 in b2 or b2 in a2:
        return False, "子串关系"

    import re

    # 强判据 1：编号（先归一化空格，"环节 4" 与 "环节4" 等价）
    def codes(text: str) -> set[str]:
        norm = re.sub(r"\s+", "", text)
        pat = re.compile(r"(环节|信号|选项|方案|层级|步骤)"
                         r"([A-Za-z0-9一二三四五六七八九十])")
        return {m.group(0).lower() for m in pat.finditer(norm)}

    ca, cb = codes(a2), codes(b2)
    if ca and cb:
        if ca & cb:
            return False, f"编号一致（{list(ca & cb)[:2]}）"
        return True, f"编号冲突（{sorted(ca)[:2]} vs {sorted(cb)[:2]}）"

    # 弱判据：关键词重合
    def bigrams(s: str) -> set[str]:
        chars = re.sub(r"[^\u4e00-\u9fa5]", "", s)
        return {chars[i:i + 2] for i in range(len(chars) - 1)}

    def words(s: str) -> set[str]:
        ws = {w.lower() for w in re.findall(r"[A-Za-z_]{4,}", s)}
        ws |= {p.lower() for w in re.findall(r"[A-Za-z_]{4,}", s)
               for p in w.split("_") if len(p) >= 4}
        return ws

    wa, wb = bigrams(a2), bigrams(b2)
    ea, eb = words(a2), words(b2)

    def ratio(x: set[str], y: set[str]) -> float:
        return len(x & y) / max(len(x), len(y), 1) if (x and y) else 0.0

    r_cn = ratio(wa, wb)
    en_meaningful = bool(ea) and bool(eb)
    r_en = ratio(ea, eb) if en_meaningful else 0.0

    # 一侧有英文、另一侧没有 → 看英文是否出现在对方文本里
    if ea and not eb:
        if any(w in b2.lower() for w in ea):
            return False, f"英文术语出现在对方文本（{list(ea)[:2]}）"
    if eb and not ea:
        if any(w in a2.lower() for w in eb):
            return False, f"英文术语出现在对方文本（{list(eb)[:2]}）"

    if r_cn >= 0.5 or (en_meaningful and r_en >= 0.5):
        return False, f"关键词重合（中文 {r_cn:.0%} / 英文 {r_en:.0%}）"

    # ★ 弱信号：重合低但不是零 —— 判 None（不确定），不武断说冲突
    if r_cn >= 0.15 or (en_meaningful and r_en >= 0.15):
        return None, f"重合度偏低但非零（中文 {r_cn:.0%} / 英文 {r_en:.0%}）—— 不确定"

    return None, f"重合度极低（中文 {r_cn:.0%} / 英文 {r_en:.0%}）—— 可能换了说法"


def tiered_judge(prompt: str, *, force_strong: bool = False,
                 prefer: str = "auto", **kw) -> Result:
    """三层判断：快判 →（必要时）32B 复核 →（冲突时）标记人工。"""
    if force_strong:
        r = strong_judge(prompt, **kw)
        r.reason = "force_strong"
        return r

    fast = quick_judge(prompt, prefer=prefer, **kw)
    need, why = _needs_escalation(fast)
    if not need:
        return fast

    # 升级
    strong = strong_judge(prompt, **kw)
    if not strong.ok:
        fast.escalated = True
        fast.reason = f"{why}；但复核也失败：{strong.error[:60]}"
        return fast

    conflict, detail = _answers_conflict(fast.answer if fast.ok else "", strong.answer)
    strong.escalated = True
    strong.fast_answer = fast.answer if fast.ok else ""
    strong.reason = why + ("；" + detail if detail else "")
    # conflict 三态：True 明确冲突 / False 明确一致 / None 不确定
    strong.conflict = bool(conflict) if conflict is not None else None

    # 2026-11-22 修：两层都不确定时，不能默认采信 32B ——
    #   实测出现过 32B 答 "3" 而快判答 "环节1" 的情况，采信 32B 反而更差。
    #   此时把两边都保留，answer 取「信息量更大」的那个，并标 reason 让人看。
    if conflict is None or conflict is True:
        fast_ans = fast.answer.strip() if fast.ok else ""
        strong_ans = strong.answer.strip()
        # 信息量：字符数（中文一个字算 1，够用）
        if fast_ans and len(fast_ans) > len(strong_ans) * 1.5:
            strong.answer = fast_ans
            strong.reason += "  ★复核答案反而更短，已回退到快判答案"
        if conflict is True:
            strong.reason += "  ★两层明确冲突，建议人工复核"
        else:
            strong.reason += "  ★两层关系不确定，建议人工抽查"
    return strong


# ══════════════════════════════════════════════════════════════════
# CLI
# ══════════════════════════════════════════════════════════════════

SELFTEST_ITEMS = [
    # (题, 问法, 期望快判 / 复核 的判定是否一致)
    ("数据治理",
     "判断断点在哪一环。用「环节N + 一句理由」的格式回答，不要只给数字。\n"
     "环节1 采集 环节2 清洗 环节3 落库 环节4 下游按今天()查询。\n"
     "事实：今天周日，表里最新上周五，脚本报无数据。"),
    ("安全审计",
     # ★ 2026-11-22：原来这里写了真实的飞书 APP_SECRET（与 portal/vid1_poll.py
     #   里那个同一个），被 pre-commit 的凭据扫描抓到 —— 是真命中不是误报。
     #   改用明显假的占位串：形状像真密钥（足够触发"硬编码"这个审计主题），
     #   但不对应任何真实凭据。
     "指出最严重问题并给一句修法。\nAPP_SECRET = \"abc123\"\n"
     "def get_token(): return post(url, json={'app_secret': APP_SECRET})"),
]


def _selftest() -> int:
    print("=" * 96)
    print("selftest：三层调用链路")
    print("=" * 96)

    # 1 快判
    print("\n【1】quick_judge")
    r = quick_judge(SELFTEST_ITEMS[0][1])
    print(f"  ok={r.ok}  model={r.model}  {r.elapsed}s  {r.tokens} tok")
    print(f"  答：{r.answer[:150]}")
    if not r.ok:
        print(f"  error: {r.error}")
        return 1

    # 2 强判
    print("\n【2】strong_judge")
    r2 = strong_judge(SELFTEST_ITEMS[0][1])
    print(f"  ok={r2.ok}  model={r2.model}  {r2.elapsed}s  {r2.tokens} tok")
    print(f"  答：{r2.answer[:150]}")
    if not r2.ok:
        print(f"  error: {r2.error}")
        return 1

    # 3 分级（force_strong）
    print("\n【3】tiered_judge(force_strong=True)")
    r3 = tiered_judge(SELFTEST_ITEMS[0][1], force_strong=True)
    print(f"  ok={r3.ok}  layer={r3.layer}  model={r3.model}  {r3.elapsed}s")
    print(f"  reason={r3.reason}")

    # 4 冲突检测
    print("\n【4】_answers_conflict 单测")
    # 2026-11-22：_answers_conflict 已改成三态（True/False/None），
    # 这里同步更新期望值 —— None 表示「只有弱信号，不确定」。
    cases = [
        ("环节4", "环节 4，因为周日无数据", False),
        ("环节4", "环节1，因为采集不到", True),
        ("信号B", "信号B，减持利空", False),
        ("信号A", "信号B，减持利空", True),
        ("硬编码密钥", "APP_SECRET 硬编码在代码里", None),   # 中英混排 → 不确定
        ("环节4：今天()无数据", "环节 4，下游未适配", False),
        ("采信信号A", "采信信号B", True),
    ]
    fails = 0
    for a, b, expect in cases:
        got, detail = _answers_conflict(a, b)
        ok = got == expect
        print(f"  {'✓' if ok else '✗'} conflict({a!r}, {b!r}) = {got} "
              f"（期望 {expect}）{detail}")
        if not ok:
            fails += 1

    print()
    print("=" * 96)
    print(f"  selftest {'全过' if fails == 0 else f'{fails} 项失败'}")
    print("=" * 96)
    return 0 if fails == 0 else 1


def main() -> int:
    ap = argparse.ArgumentParser(description="本地模型分级调用（快判 → 复核）")
    ap.add_argument("--prompt", "-p", default="", help="要判断的内容")
    ap.add_argument("--force-strong", action="store_true", help="直接走 32B")
    ap.add_argument("--prefer", default="auto",
                    help="偏好哪个快档模型（qwen3.6:35b-a3b / qwen3.5:9b）")
    ap.add_argument("--json", action="store_true", help="以 JSON 输出")
    ap.add_argument("--selftest", action="store_true", help="自测")
    a = ap.parse_args()

    if a.selftest:
        return _selftest()
    if not a.prompt:
        ap.print_help()
        return 2

    r = tiered_judge(a.prompt, force_strong=a.force_strong, prefer=a.prefer)
    if a.json:
        print(json.dumps(r.to_dict(), ensure_ascii=False, indent=2))
    else:
        print(f"ok={r.ok}  layer={r.layer}  model={r.model}  "
              f"{r.elapsed}s  {r.tokens} tok")
        if r.escalated:
            print(f"escalated=True  conflict={r.conflict}")
            print(f"reason: {r.reason}")
            if r.fast_answer:
                print(f"快判答案: {r.fast_answer[:140]}")
        print(f"\n{r.answer}")
        if r.error:
            print(f"\n[error] {r.error}")
    return 0 if r.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
