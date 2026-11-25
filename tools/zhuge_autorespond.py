# -*- coding: utf-8 -*-
"""zhuge_autorespond.py — 质询卡的「AI 答复生成器」（2026-11-25）。

一句话：质询卡不该由人手填。本工具读卡 → 取证 → 调本地模型逐问作答 → 出草稿；
默认 **dry-run 只出稿不写账本**，`--apply --by AI:<seat>` 才写回质询账本。

设计纪律：
- **证据优先**：只把可验证的事实（任务账本状态、产出文件 mtime、账本计数）放进 prompt；
  模型被明确要求「证据里没有就写未取得」，不得编造路径/数字。
- **不自动结案**：本工具只写 `respond`（answered）；结案仍由人或有明确授权的调用方决定。
- **不改别人的账本**：只读 tasks.json / deliverables，只写 work/p1/autorespond/ 与
  （--apply 时）work/zhuge_challenge/cards.jsonl 的 answered 事件。
- **模型可切换**：默认本地 qwen3.5:9b（快）；复杂卡用 qwen3.6:35b-a3b；
  也可 `--provider cloud` 交给既有 OpenClaw 载体。

用法：
  python -X utf8 tools/zhuge_autorespond.py --card-id ZQ-20261107-01            # 出稿
  python -X utf8 tools/zhuge_autorespond.py --status answered --limit 3          # 批量出稿
  python -X utf8 tools/zhuge_autorespond.py --card-id ZQ-... --apply --by AI:DEV2 # 写回账本
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import re
import subprocess
import sys
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
TOOLS = REPO / "tools"
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

import zhuge_challenge as Z  # noqa: E402

BEIJING = timezone(__import__("datetime").timedelta(hours=8))
OLLAMA = "http://127.0.0.1:11434/api/chat"
OUT_DIR = REPO / "work" / "p1" / "autorespond"
DEFAULT_MODEL = "qwen3.5:9b"
COMPLEX_MODEL = "qwen3.6:35b-a3b"

SYS_PROMPT = (
    "你是数字军团的答复生成器，替被质询的执行席位回答质询卡。"
    "铁律：①只能用我给出的「证据」字段；证据里没有的事实一律写「未取得」，"
    "禁止推测、禁止编造文件路径或数字；②每条答复必须引用至少一个证据编号（如 E1）；"
    "③语气是执行者向监督者汇报，不辩解、不客套。"
)

ANSWER_FORMAT = """对下面每个问题各回答三行，严格用这个格式（不要编号以外的说明）：

问题{n}
做了没有：<已做|部分|未做|未取得>
做到哪：<一句话，必须带 [E#] 引用；未取得就写「未取得」>
不同意见：<若无写「无」；有则说清分歧点>
"""


# ---------------- 取证 ----------------
def load_tasks():
    p = REPO / ".worktrees" / "tasks.json"
    if not p.is_file():
        return {}
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _recent_files(root, limit=3, cap=4000):
    """worktree 里最近改动的文件（跳过 .git），给「做了没有」提供硬证据。"""
    hits = []
    try:
        for base, dirs, files in os.walk(root):
            dirs[:] = [d for d in dirs if d not in (".git", "__pycache__", "node_modules")]
            for f in files:
                p = os.path.join(base, f)
                try:
                    hits.append((os.path.getmtime(p), p))
                except OSError:
                    continue
            if len(hits) > cap:
                break
    except OSError:
        return []
    hits.sort(reverse=True)
    return [(m, p) for m, p in hits[:limit]]


def _git(args, cwd, timeout=15):
    try:
        r = subprocess.run(["git"] + args, cwd=cwd, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=timeout,
                           stdin=subprocess.DEVNULL)
        return (r.stdout or "").strip() if r.returncode == 0 else ""
    except Exception:  # noqa: BLE001
        return ""


def collect_evidence(card: dict, tasks: dict) -> list:
    """把一张卡需要的可验证事实收成证据清单（E1..En）。

    证据分四类：任务账本字段 / worktree 真实改动 / 分支 git 记录 / 卡自身 SLA。
    这些全部可复跑核对；模型只允许引用它们。
    """
    ev = []

    def add(kind, ref, text):
        ev.append({"id": "E%d" % (len(ev) + 1), "kind": kind, "ref": ref,
                   "text": text})

    seen = set()
    for q in (card.get("ref_questions") or []):
        tid = str(q.get("target_task") or "").strip()
        if not tid or tid in seen:
            continue
        seen.add(tid)
        t = tasks.get(tid) if isinstance(tasks, dict) else None
        if not isinstance(t, dict):
            add("task", tid, "任务 %s：任务账本中查无此条（未取得）" % tid)
            continue
        add("task", tid, "任务 %s：status=%s owner=%s reviewer=%s 建单=%s due=%s｜desc=%s" % (
            tid, t.get("status") or "?", t.get("owner") or "?",
            t.get("reviewer") or "?", t.get("created") or "?", t.get("due") or "?",
            str(t.get("desc") or t.get("title") or "")[:150]))

        wt = t.get("worktree") or ""
        if wt and os.path.isdir(wt):
            rec = _recent_files(wt, limit=3)
            if rec:
                add("worktree", wt, "该任务 worktree 存在，最近改动文件：%s" % "; ".join(
                    "%s(%s)" % (os.path.relpath(p, wt).replace(os.sep, "/")[:70],
                                datetime.fromtimestamp(m).strftime("%m-%d %H:%M"))
                    for m, p in rec))
            log = _git(["log", "-3", "--pretty=%h %ad %s", "--date=format:%m-%d %H:%M"], wt)
            if log:
                add("git", wt, "该任务分支最近提交：%s" % log.replace("\n", " ／ ")[:320])
            dirty = _git(["status", "--porcelain"], wt)
            n_dirty = len([x for x in dirty.splitlines() if x.strip()]) if dirty else 0
            add("git", wt, "该任务 worktree 未提交改动 %d 个" % n_dirty)
        else:
            add("worktree", wt or "", "该任务 worktree 目录不存在（未取得）")

    sla = Z.card_sla(card)
    add("card", card.get("card_id"),
        "质询卡 %s：创建 %s，责任人 %s，SLA %d 天，超期 %s" % (
            card.get("card_id"), str(card.get("created_at"))[:10],
            sla.get("owner"), sla.get("sla_days"),
            ("+%.1f 天" % sla["overdue_days"]) if sla.get("overdue_days") else "否"))
    return ev


# ---------------- 模型 ----------------
def call_ollama(model, system, user, temperature=0.2, num_predict=900, timeout=300):
    body = json.dumps({
        "model": model,
        "messages": [{"role": "system", "content": system},
                     {"role": "user", "content": user}],
        "stream": False,
        # think=false 是硬要求：qwen3.5 默认会先把 num_predict 全用在 thinking 上，
        # content 返回空（2026-11-25 实测：默认 eval=200 done_reason=length content=''）。
        "think": False,
        "options": {"temperature": temperature, "num_predict": num_predict},
    }, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(OLLAMA, data=body,
                                 headers={"Content-Type": "application/json"})
    t0 = time.time()
    with urllib.request.urlopen(req, timeout=timeout) as r:
        d = json.loads(r.read().decode("utf-8"))
    return (d.get("message") or {}).get("content") or "", time.time() - t0, d


def call_cloud(prompt, timeout=180):
    """复用既有 OpenClaw 载体（与 L5 同一通道），失败返回空串。"""
    try:
        import zhuge_challenge_model as M
        text, err = M.oc_run("zhuge", prompt, timeout=timeout)
        return (text or ""), (err or "")
    except Exception as exc:  # noqa: BLE001
        return "", "%s: %s" % (type(exc).__name__, str(exc)[:160])


def build_user_prompt(card, ev, questions):
    lines = ["证据（只能引用这些）："]
    for e in ev:
        lines.append("[%s] %s" % (e["id"], e["text"]))
    lines.append("")
    lines.append("质询卡 %s（%s），共 %d 个问题：" % (
        card.get("card_id"), str(card.get("date") or "")[:10], len(questions)))
    for i, q in enumerate(questions, 1):
        lines.append("问题%d：%s" % (i, str(q.get("question") or "")[:400]))
    lines.append("")
    lines.append(ANSWER_FORMAT.format(n="<序号>"))
    return "\n".join(lines)


# ---------------- 解析 ----------------
_BLOCK_RE = re.compile(r"问题\s*(\d+)\s*[\r\n]+(.*?)(?=问题\s*\d+|$)", re.S)


def parse_answers(text, n_questions):
    """把模型输出切成 [{q, did, where, dissent}]；解析不到的位置补空块。"""
    out = {}
    for m in _BLOCK_RE.finditer(text or ""):
        idx = int(m.group(1))
        body = m.group(2)
        did = re.search(r"做了没有[:：]\s*(.+)", body)
        where = re.search(r"做到哪[:：]\s*(.+)", body)
        dissent = re.search(r"不同意见[:：]\s*(.+)", body)
        out[idx] = {
            "did": (did.group(1).strip() if did else "")[:40],
            "where": (where.group(1).strip() if where else "")[:400],
            "dissent": (dissent.group(1).strip() if dissent else "")[:300],
        }
    return [out.get(i, {"did": "", "where": "", "dissent": ""})
            for i in range(1, n_questions + 1)]


DID_SET = ("已做", "部分", "未做", "未取得")


def normalize_did(v):
    v = (v or "").strip()
    for k in DID_SET:
        if v.startswith(k):
            return k
    return "未取得"


def suggest_outcome(card, answers, tasks):
    """给建议（不代签）。

    判据顺序：
    1) 目标任务全部已收尾（done/aborted/parked/cancelled）→ superseded：这张卡没意义了；
    2) 全部已做且有证据 → accepted 候选（仍要人核）；
    3) 有未取得 / 未做 → fix（补证据或补动作）。
    """
    tids = {str(q.get("target_task") or "") for q in (card.get("ref_questions") or [])}
    statuses = []
    for tid in tids:
        t = tasks.get(tid) if isinstance(tasks, dict) else None
        statuses.append(str((t or {}).get("status") or "unknown"))
    closed_states = ("aborted", "cancelled", "parked", "done")
    if statuses and all(s in closed_states for s in statuses):
        if all(s in ("aborted", "cancelled", "parked") for s in statuses):
            return "superseded", "目标任任务均已作废/挂起，本卡不需要再答"
        return "superseded", "目标任任务均已收尾（%s），本卡不需要再答" % "/".join(sorted(set(statuses)))
    dids = [normalize_did(a["did"]) for a in answers]
    if not dids:
        return "fix", "没有解析到任何答复"
    if all(d == "已做" for d in dids):
        return "accepted", "全部问题有答复且证据可追（仍需人核）"
    if any(d == "未取得" for d in dids):
        return "fix", "存在「未取得」：需要补充证据或由责任人确认"
    return "fix", "存在未完成项，需要落地动作"


# ---------------- 主流程 ----------------
def resolve_by(card, by):
    """答复署名：--by auto 时按卡片责任人推导 AI:<seat>。

    AI 之间的流转里，答复主体就是这张卡的承接席位；人只在定夺时出现，
    所以默认署名带 AI: 前缀，账本上一眼能区分「AI 自答」与「人答」。
    """
    if by and by.strip().lower() != "auto":
        return by.strip()
    owner = str((card.get("owner") or (card.get("sla") or {}).get("owner") or "")).strip()
    if owner.startswith("MULTI:"):
        parts = [p.strip() for p in owner[6:].split(",") if p.strip()]
        owner = parts[0] if parts else ""
    if not owner or owner in ("UNOWNED", "unknown-agent"):
        return "AI:UNASSIGNED"
    return "AI:%s" % owner


def one_card(card, tasks, model, provider, apply, by, out_dir):
    questions = card.get("ref_questions") or []
    ev = collect_evidence(card, tasks)
    prompt = build_user_prompt(card, ev, questions)
    signer = resolve_by(card, by)
    t0 = time.time()
    if provider == "cloud":
        text, err = call_cloud(prompt)
        used = "cloud:openclaw"
        elapsed = time.time() - t0
    else:
        text, elapsed, raw = call_ollama(model, SYS_PROMPT, prompt)
        used = model
        err = "" if text else "empty_output done_reason=%s" % (raw or {}).get("done_reason")
    answers = parse_answers(text, len(questions))
    outcome, reason = suggest_outcome(card, answers, tasks)

    lines = ["# AI 答复草稿 · %s" % card.get("card_id"), ""]
    lines.append("- 生成：%s｜模型：%s｜耗时 %.1fs｜证据 %d 条" % (
        datetime.now(BEIJING).strftime("%Y-%m-%dT%H:%M:%S%z"), used, elapsed, len(ev)))
    lines.append("- 建议：**%s**（%s）" % (outcome, reason))
    if err:
        lines.append("- ⚠ 模型返回异常：%s" % err)
    lines += ["", "## 证据", ""]
    for e in ev:
        lines.append("- [%s] %s" % (e["id"], e["text"]))
    lines += ["", "## 逐问答复", ""]
    for i, q in enumerate(questions, 1):
        a = answers[i - 1]
        lines.append("**问题%d**（%s｜target=%s）" % (
            i, q.get("dimension") or "?", q.get("target_task") or "?"))
        lines.append("> %s" % str(q.get("question") or "")[:300])
        lines.append("")
        lines.append("- 做了没有：%s" % normalize_did(a["did"]))
        lines.append("- 做到哪：%s" % (a["where"] or "未取得"))
        lines.append("- 不同意见：%s" % (a["dissent"] or "无"))
        lines.append("")
    lines += ["## 模型原文（可核对）", "", "```", (text or "").strip()[:4000], "```", ""]
    md = "\n".join(lines)

    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(BEIJING).strftime("%Y%m%d-%H%M%S")
    md_path = out_dir / ("%s-%s.md" % (card.get("card_id"), stamp))
    js_path = out_dir / ("%s-%s.json" % (card.get("card_id"), stamp))
    md_path.write_text(md, encoding="utf-8")
    js_path.write_text(json.dumps({
        "card_id": card.get("card_id"), "model": used, "elapsed_s": round(elapsed, 1),
        "evidence": ev, "answers": answers,
        "suggested_outcome": outcome, "suggested_reason": reason,
        "raw": (text or "")[:8000], "generated_at": datetime.now(BEIJING).isoformat(),
    }, ensure_ascii=False, indent=1), encoding="utf-8")

    applied = None
    if apply:
        status = card.get("status")
        if not signer:
            applied = "skipped: 无法确定署名（--by auto 或显式 AI:<seat>）"
        elif status == "answered":
            applied = "skipped: 该卡已答复；要结案请用 zhuge_challenge.py close"
        elif status != "open":
            applied = "skipped: status=%s" % status
        else:
            note = build_note(answers, outcome, reason)
            # 走 CLI 而不是直接 append_events：复用它的白名单/状态机/幂等校验
            cmd = [sys.executable, "-X", "utf8", str(TOOLS / "zhuge_challenge.py"),
                   "respond", "--card-id", card.get("card_id"), "--by", signer,
                   "--note", note, "--verdict", "respond", "--json"]
            pr = subprocess.run(cmd, cwd=str(REPO), capture_output=True, text=True,
                                encoding="utf-8", errors="replace", timeout=120,
                                stdin=subprocess.DEVNULL)
            applied = {"exit": pr.returncode,
                       "stdout": (pr.stdout or "").strip()[:500],
                       "stderr": (pr.stderr or "").strip()[:300]}
    return {"card_id": card.get("card_id"), "md": str(md_path), "json": str(js_path),
            "model": used, "elapsed_s": round(elapsed, 1), "evidence": len(ev),
            "suggested_outcome": outcome, "applied": applied}


def build_note(answers, outcome, reason):
    parts = []
    for i, a in enumerate(answers, 1):
        parts.append("Q%d %s：%s" % (i, normalize_did(a["did"]), a["where"] or "未取得"))
    parts.append("（AI 生成，建议 %s：%s）" % (outcome, reason))
    return "；".join(parts)[:1800]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="质询卡 AI 答复生成器（默认 dry-run）")
    ap.add_argument("--card-id", default="")
    ap.add_argument("--status", default="open", help="批量模式：open / answered / 空=全部")
    ap.add_argument("--limit", type=int, default=3)
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--provider", choices=("local", "cloud"), default="local")
    ap.add_argument("--apply", action="store_true", help="写回质询账本（默认只出稿）")
    ap.add_argument("--by", default="auto", help="答复署名；auto=按卡责任人推导 AI:<seat>")
    ap.add_argument("--out-dir", default=str(OUT_DIR))
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    ledger = REPO / "work" / "zhuge_challenge" / "cards.jsonl"
    cards, _events = Z.load_ledger(ledger)
    tasks = load_tasks()
    out_dir = Path(args.out_dir)

    if args.card_id:
        card = cards.get(args.card_id)
        if not card:
            print("[autorespond] 卡不存在：%s" % args.card_id)
            return 2
        targets = [card]
    else:
        pool = list(cards.values())
        if args.status:
            pool = [c for c in pool if c.get("status") == args.status]
        pool.sort(key=lambda c: str(c.get("created_at") or ""))
        targets = pool[:max(1, args.limit)]

    results = []
    for card in targets:
        r = one_card(card, tasks, args.model, args.provider, args.apply, args.by, out_dir)
        results.append(r)
        print("[%s] 模型=%s 耗时=%.1fs 证据=%d 建议=%s → %s" % (
            r["card_id"], r["model"], r["elapsed_s"], r["evidence"],
            r["suggested_outcome"], r["md"]))
        if r["applied"]:
            print("    写回：%s" % r["applied"])
    if args.json:
        print(json.dumps(results, ensure_ascii=False, indent=1))
    print("\n汇总：%d 张卡出稿 → %s（--apply 才写账本）" % (len(results), out_dir))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
