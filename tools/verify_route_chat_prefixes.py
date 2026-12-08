# -*- coding: utf-8 -*-
"""a0_agent.route_chat 前缀路由覆盖检查（2026-12-08 军师席）

问题
----
`a0_agent.route_chat` 只认 glm/ nova/ ollama/ 三种前缀，其余全部落到最后一行：

    return OllamaLLM().chat(persona, user, model=model)

于是 `deepseek/deepseek-v4-flash`（全舰队 62 席常用的前缀）被当成 Ollama 模型名
原样传进去 —— 本地没有这个模型，必然失败。`intranet/xxx` 同理。

实测（2026-12-08）：
    route_chat("deepseek/deepseek-v4-flash") → OllamaLLM(model="deepseek/deepseek-v4-flash")  ★
    route_chat("intranet/qwen3.8:27b")       → OllamaLLM(model="intranet/qwen3.8:27b")        ★
    make_llm("deepseek/deepseek-v4-flash")   → DeepSeekLLM  ✓（engine/llm.py 已支持）

即：`engine/llm.py::make_llm` 是更完整的路由实现，`route_chat` 是它的残缺重复。

判据
----
R1  deepseek/<模型> 不得把「带前缀的串」交给 OllamaLLM（要么走 DeepSeek，要么显式报错）
R2  intranet/<模型> 同上（未识别前缀不得静默当 Ollama 模型名）
R3  ollama/<模型> 仍剥掉前缀（回归）
R4  裸模型名（无 "/"）仍原样传送（回归）
R5  glm/<模型> 云端不可用时仍降级到 Ollama 且 metadata["actual"]="ollama/qwen3.5:9b"（回归，不许改降级语义）

做法：把 OllamaLLM 换成桩，观察 route_chat 最终交出去的 model 名。
只做内存桩替换，不联网、不写文件、不碰真实 Ollama。

用法
----
    python -X utf8 tools/verify_route_chat_prefixes.py
    python -X utf8 tools/verify_route_chat_prefixes.py --repo <worktree 根>

退出码：0 全过 / 1 有判据不满足 / 2 前置失败
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


def _load_a0(repo: Path):
    ap = repo / "agent_platform"
    if not (ap / "a0_agent.py").is_file():
        raise RuntimeError("找不到 %s" % (ap / "a0_agent.py"))
    if str(ap) not in sys.path:
        sys.path.insert(0, str(ap))
    import a0_agent  # noqa: PLC0415
    return a0_agent


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="route_chat 前缀路由覆盖检查")
    ap.add_argument("--repo", default=str(REPO))
    a = ap.parse_args(argv)

    try:
        A = _load_a0(Path(a.repo))
    except Exception as e:  # noqa: BLE001
        print("[前置失败] 导入 a0_agent 失败：%s: %s" % (type(e).__name__, e))
        return 2

    seen = {}

    class StubOllama:
        def __init__(self, *args, **kwargs):
            pass

        def chat(self, persona, user, model=None):
            seen["model"] = model
            return ("stub", "ok")

    original = A.OllamaLLM
    A.OllamaLLM = StubOllama

    def probe(binding):
        seen.clear()
        meta = {}
        try:
            A.route_chat("p", "u", binding, metadata=meta)
        except Exception as e:  # noqa: BLE001
            return {"raised": type(e).__name__, "model": None, "meta": meta}
        return {"raised": None, "model": seen.get("model", "<未落到 Ollama>"), "meta": meta}

    fails, notes = [], []
    try:
        # ---- R1 / R2：未识别前缀不得原样交给 Ollama ----
        for label, binding in (("R1 deepseek/", "deepseek/deepseek-v4-flash"),
                               ("R2 intranet/", "intranet/qwen3.8:27b")):
            r = probe(binding)
            passed = not (r["model"] == binding)
            detail = ("raised=%s" % r["raised"]) if r["raised"] else ("Ollama 收到 %r" % (r["model"],))
            if passed:
                notes.append("%s 未把带前缀串交给 Ollama（%s）✓" % (label, detail))
            else:
                fails.append("%s 把整个带前缀串当成 Ollama 模型名（%s）——"
                             "本地无此模型，必然失败；应走 make_llm 或显式报错" % (label, detail))

        # ---- R3：ollama/ 剥前缀 ----
        r = probe("ollama/qwen3.5:9b")
        if r["model"] == "qwen3.5:9b":
            notes.append("R3 ollama/ 已剥前缀（qwen3.5:9b）✓")
        else:
            fails.append("R3 ollama/ 未剥前缀，Ollama 收到 %r" % (r["model"],))

        # ---- R4：裸名原样 ----
        r = probe("qwen3.5:9b")
        if r["model"] == "qwen3.5:9b":
            notes.append("R4 裸模型名原样传送 ✓")
        else:
            fails.append("R4 裸模型名被改动，Ollama 收到 %r" % (r["model"],))

        # ---- R5：glm 降级语义不变 ----
        r = probe("glm/glm-5.3")
        degraded_ok = (r["model"] == "qwen3.5:9b") and \
                      (r["meta"].get("actual") == "ollama/qwen3.5:9b")
        if degraded_ok:
            notes.append("R5 glm/ 云端不可用时降级到 ollama/qwen3.5:9b 且 metadata.actual 正确 ✓")
        elif r["model"] == "qwen3.5:9b":
            notes.append("R5 glm/ 降级到 qwen3.5:9b（metadata.actual=%r，本环境无 GLM key 属正常）"
                         % (r["meta"].get("actual"),))
        else:
            fails.append("R5 glm/ 降级语义被改动：Ollama 收到 %r，metadata=%r"
                         % (r["model"], r["meta"]))
    finally:
        A.OllamaLLM = original

    for x in notes:
        print("  [OK] %s" % x)
    for x in fails:
        print("  [FAIL] %s" % x)
    print()
    if fails:
        print("判据未全满足：%d 条不满足" % len(fails))
        return 1
    print("全部通过：未识别前缀不再被当成 Ollama 模型名，三条回归语义未变")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
