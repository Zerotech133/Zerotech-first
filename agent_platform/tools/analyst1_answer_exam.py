# -*- coding: utf-8 -*-
"""analyst1_answer_exam.py —— JEV-4 双模型对照考卷 B 侧（马谡）真实答卷。

纪律：
  * 真调本地 Ollama 原生 /api/chat（think:false / stream:false / format:json），
    不手写答案、不用占位值凑数；失败如实记入 failures，不进答卷。
  * 模型口径三层如实登记：resume.yaml 声明 / profile config 当前声明 /
    本次实际调用；profile 声明档若本地不存在，绝不冒充。
  * 不读取、不打印任何 API key / Secret；只读 profile config 的模型字段。
  * 只读考卷；产物仅写 agent_platform/data/jev_exam/ 下的答卷与元数据。

用法：
  python tools/jev_exam.py --export
  python agent_platform/tools/analyst1_answer_exam.py --workers 4
  python tools/jev_exam.py --submit B agent_platform/data/jev_exam/answers_B_draft.jsonl
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
EXAM_DIR = ROOT / "agent_platform" / "data" / "jev_exam"
HERMES_HOME = Path.home() / ".hermes" / "profiles"
OLLAMA_BASE = "http://127.0.0.1:11434"
DEFAULT_MODEL = "qwen3.5:9b"  # 本地 /api/tags 实证存在；非 profile 声明档
BIAS_VALUES = ("bull", "bear", "neutral")

PROMPT = """你是 A 股事件研判助手。请对下面这条新闻标题做三分类判断，只输出一行 JSON，不要解释、不要 Markdown：
{{"bias":"bull|bear|neutral","event_type":"简短事件类型","conf":0.7}}
bias 指该消息对相关标的的偏多/偏空/中性影响；conf 是你对判断的置信度。
标题：{title}"""


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _opener():
    # 绕开系统代理，确保只连本地回环，不外发题目
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _get_tags(base: str, timeout: float) -> list:
    try:
        with _opener().open(base + "/api/tags", timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        return [str(m.get("name")) for m in data.get("models", [])]
    except Exception as exc:  # noqa: BLE001
        return ["<unavailable:" + type(exc).__name__ + ">"]


def _chat(base: str, model: str, prompt: str, timeout: float) -> dict:
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "think": False,
        "stream": False,
        "format": "json",
        "options": {"temperature": 0, "num_predict": 96},
    }
    req = urllib.request.Request(
        base + "/api/chat",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json"}, method="POST")
    with _opener().open(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _parse_response(res: dict) -> dict:
    if not isinstance(res, dict):
        raise ValueError("响应非对象")
    if res.get("done_reason") == "length" or res.get("finish") == "length":
        raise ValueError("输出被 num_predict 截断")
    content = ((res.get("message") or {}).get("content")
               or res.get("response") or "").strip()
    if not content:
        raise ValueError("正文为空（思考占满或未作答）")
    match = re.search(r"\{.*\}", content, re.S)
    if not match:
        raise ValueError("正文无 JSON 对象")
    obj = json.loads(match.group(0))
    bias = str(obj.get("bias", "")).strip().lower()
    if bias not in BIAS_VALUES:
        raise ValueError("bias 非法: " + bias)
    conf = float(obj.get("conf"))
    if not 0.0 <= conf <= 1.0:
        raise ValueError("conf 越界")
    event_type = str(obj.get("event_type") or "unspecified").strip()[:40]
    return {"bias": bias, "event_type": event_type, "conf": round(conf, 3)}


def answer_one(index: int, item: dict, base: str, model: str,
               timeout: float, retries: int) -> tuple:
    prompt = PROMPT.format(title=str(item.get("question") or ""))
    last = ""
    for attempt in range(retries + 1):
        try:
            parsed = _parse_response(_chat(base, model, prompt, timeout))
            return index, {"id": item["id"], **parsed}, None
        except Exception as exc:  # noqa: BLE001
            last = "%s: %s" % (type(exc).__name__, str(exc)[:160])
    return index, None, {"id": item["id"], "reason": last,
                         "attempts": retries + 1}


def _profile_model(seat: str) -> dict:
    path = HERMES_HOME / seat / "config.yaml"
    out = {"path": str(path), "exists": path.exists()}
    if not path.exists():
        return out
    try:
        import yaml
        cfg = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        m = cfg.get("model") or {}
        out.update({
            "mtime": datetime.fromtimestamp(
                path.stat().st_mtime, timezone.utc).isoformat(),
            "provider": m.get("provider"),
            "default": m.get("default"),
            "base_url": m.get("base_url"),
        })
    except Exception as exc:  # noqa: BLE001
        out["read_error"] = type(exc).__name__
    return out


def build_meta(*, exam_file: str, questions: int, answered: int,
               failures: list, model: str, base: str, tags: list,
               elapsed: float) -> dict:
    profile_b = _profile_model("analyst1")
    profile_a = _profile_model("intel0")
    declared = str(profile_b.get("default") or "")
    return {
        "schema": "analyst1-exam-answer-meta/v1",
        "side": "B",
        "seat": "ANALYST1 马谡·军情司",
        "as_of": _now_iso(),
        "exam_file": exam_file,
        "questions": questions,
        "answered": answered,
        "failed": len(failures),
        "elapsed_seconds": round(elapsed, 2),
        "model_caliber": {
            "resume_yaml_declares": "glm/glm-5.3（旧口径，非当前实配）",
            "profile_config_current": profile_b,
            "profile_model_available_locally": declared in tags,
            "actually_used": {
                "provider": "ollama",
                "model": model,
                "endpoint": base + "/api/chat",
                "think": False,
                "stream": False,
                "format": "json",
            },
            "selection_reason": (
                "profile 声明档在本地 /api/tags 中不存在，按可用的本地降级档实跑；"
                "不把降级档冒充 profile 声明档，也不沿用 resume.yaml 旧口径"),
            "peer_A_profile_config": profile_a,
            "peer_A_note": "A 侧（马超）答卷未提交，不能出对照结论",
        },
        "local_models": tags,
        "failures": failures,
        "redlines": {
            "status": "draft",
            "verification_status_written": False,
            "trading_permitted": False,
            "strategy_advice_prohibited": True,
        },
        "note": "答卷每行仅 id/bias/event_type/conf；模型口径以本元数据为准",
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="JEV-4 B 侧真实答卷")
    ap.add_argument("--blind", default=str(EXAM_DIR / "exam_blind.jsonl"))
    ap.add_argument("--out", default=str(EXAM_DIR / "answers_B_draft.jsonl"))
    ap.add_argument("--meta", default=str(EXAM_DIR / "answers_B_meta.json"))
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--base", default=OLLAMA_BASE)
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--timeout", type=float, default=40.0)
    ap.add_argument("--retries", type=int, default=1)
    ap.add_argument("--limit", type=int, default=None)
    a = ap.parse_args(argv)

    blind_path = Path(a.blind)
    if not blind_path.exists():
        print(json.dumps({"ok": False, "error": "blind_missing",
                          "path": str(blind_path)}, ensure_ascii=False))
        return 1
    items = [json.loads(x) for x in blind_path.read_text(
        encoding="utf-8").splitlines() if x.strip()]
    if a.limit is not None:
        items = items[:a.limit]
    tags = _get_tags(a.base, min(a.timeout, 10.0))
    if not any(t == a.model for t in tags):
        print(json.dumps({"ok": False, "error": "model_not_available",
                          "model": a.model, "tags": tags}, ensure_ascii=False))
        return 2

    started = time.time()
    results, failures = {}, []
    with ThreadPoolExecutor(max_workers=a.workers) as pool:
        futures = [pool.submit(answer_one, i, it, a.base, a.model,
                               a.timeout, a.retries)
                   for i, it in enumerate(items)]
        for fut in as_completed(futures):
            idx, ans, err = fut.result()
            if ans:
                results[idx] = ans
            else:
                failures.append(err)

    out_path = Path(a.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("\n".join(
        json.dumps(results[i], ensure_ascii=False)
        for i in sorted(results)) + ("\n" if results else ""), encoding="utf-8")
    meta = build_meta(exam_file=blind_path.name, questions=len(items),
                      answered=len(results), failures=failures,
                      model=a.model, base=a.base, tags=tags,
                      elapsed=time.time() - started)
    Path(a.meta).write_text(json.dumps(meta, ensure_ascii=False, indent=1),
                            encoding="utf-8")
    summary = {
        "ok": True, "questions": len(items), "answered": len(results),
        "failed": len(failures), "elapsed_seconds": meta["elapsed_seconds"],
        "model": a.model, "endpoint": a.base + "/api/chat",
        "profile_declared": meta["model_caliber"]["profile_config_current"].get("default"),
        "profile_available": meta["model_caliber"]["profile_model_available_locally"],
        "out": str(out_path), "meta": str(a.meta),
    }
    print(json.dumps(summary, ensure_ascii=False))
    return 0 if not failures else 3


if __name__ == "__main__":
    raise SystemExit(main())
