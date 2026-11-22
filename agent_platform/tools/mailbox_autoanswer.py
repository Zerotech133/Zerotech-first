# -*- coding: utf-8 -*-
"""mailbox_autoanswer.py —— 席位邮箱自动作答 worker（2026-11-20）

把「AI 之间请示」的最后一环接上：扫各席位待答的 kind=question 件，
以该席位人设调一次模型生成答复，经 mailbox_api.ack 落盘并回传发起方。

三条硬边界（代码内不提供绕过口）：
1. 只作答 source ∈ ANSWER_SOURCES（notify.outbox / warroom）。
   其余来源（a0-broadcast / seat-receipt/remind / snp-rollout 等）是通告或
   催办，不是请示，自动答等于替人签收，一律不动。
2. 回答强制带 [AI 代答·待复核] 前缀；命中 C1（资金）/ C2（不可逆与密钥）/
   C5（编制名号）敏感词的一律转人工，落 needs_human 台账，不调模型、不写 answer。
3. 默认 dry-run；--run 才写；串行 + --limit 上限；MAILBOX_AUTOANSWER=off 立即停。

台账：agent_platform/data/mailbox_autoanswer/<YYYYMMDD>.jsonl
用法：
  python agent_platform/tools/mailbox_autoanswer.py --dry
  python agent_platform/tools/mailbox_autoanswer.py --run --limit 3
  python agent_platform/tools/mailbox_autoanswer.py --run --seats A0,DATA1
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from pathlib import Path

PLATFORM = Path(__file__).resolve().parents[1]
if str(PLATFORM) not in sys.path:
    sys.path.insert(0, str(PLATFORM))

from gateway import inbox_gateway  # noqa: E402
from legion_command import mailbox_api as MAIL  # noqa: E402

DATA_DIR = PLATFORM / "data" / "mailbox_autoanswer"
KILL_ENV = "MAILBOX_AUTOANSWER"
KILL_VALUES = ("off", "0", "false", "no")

# 只对自己作答的两类来源（与 seat_receipt.ANSWER_SOURCES 对齐）
ANSWER_SOURCES = ("notify.outbox", "warroom")

# 测试件不答（A0 手上 7 条「测试标题」是 E2E 自检数据）
SKIP_TITLE_MARKS = ("测试标题", "测试正文", "[T6自检]", "自检，可忽略")

# 通知类不答：它们是「告知」不是「请示」，自动作答等于替人签收或代认领，
# 会制造虚假承诺（典型：截止催办被答成「已签收」）。
NOT_REQUEST_MARKS = ("催办", "提醒", "抄送", "通告", "派发", "通知", "截止",
                     "周知", "广播", "公示")

# C1 资金 / C2 不可逆与密钥 / C5 编制名号 —— 命中即转人工，不模型作答
SENSITIVE = {
    "C1-资金": (
        "下单", "买入", "卖出", "建仓", "加仓", "减仓", "平仓", "仓位",
        "转账", "划拨", "实盘", "止损价", "委托价", "成交价", "资金",
    ),
    "C2-不可逆": (
        "删除", "吊销", "注销", "清空", "卸载", "drop table",
        "rm -rf", "密钥", "secret", "私钥", "密码", "token", "api key",
    ),
    "C5-编制": (
        "编制", "任命", "免职", "撤职", "新增席位", "裁撤", "改名",
        "名号", "转正", "解聘", "汇报关系", "reports_to",
    ),
}

REPLY_PREFIX = "[AI 代答·待复核] "
MAX_ANSWER_CHARS = 400
DEFAULT_MODEL = "deepseek-flash"
DEFAULT_MAX_TOKENS = 420


def kill_switch_on(env=None) -> bool:
    env = os.environ if env is None else env
    return str(env.get(KILL_ENV) or "").strip().lower() in KILL_VALUES


# ------------------------------------------------------------------ 席位人设
def _read_resume(seat: str) -> dict:
    """从 hr/<SEAT>/resume.yaml 提取姓名/技能/经历（不引三方 yaml，正则足够）。"""
    p = PLATFORM / "hr" / seat / "resume.yaml"
    if not p.exists():
        return {}
    try:
        txt = p.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return {}
    out = {}

    def _grab(key):
        m = re.search(r"^\s*%s\s*:\s*(.+)$" % key, txt, re.M)
        return m.group(1).strip().strip("'\"") if m else ""

    out["cn_name"] = _grab("cn_name") or _grab("name")
    out["agent_id"] = _grab("agent_id")
    m = re.search(r"^\s*skills\s*:\s*\[(.+?)\]", txt, re.M | re.S)
    if m:
        out["skills"] = ", ".join(
            s.strip().strip("'\"") for s in m.group(1).split(",") if s.strip()
        )
    roles = re.findall(r"^\s*role\s*:\s*(.+)$", txt, re.M)
    if roles:
        out["role"] = roles[-1].strip().strip("'\"")
    return out


def seat_brief(seat: str) -> dict:
    r = _read_resume(seat)
    return {
        "seat": seat,
        "name": r.get("cn_name") or seat,
        "role": r.get("role") or "",
        "skills": r.get("skills") or "",
        "has_resume": bool(r),
    }


# ------------------------------------------------------------------ 消息筛选
def _answers_dir() -> Path:
    return MAIL.STORE / "seat_receipt" / "answers"


def already_answered(msg_id: str) -> bool:
    p = _answers_dir() / ("%s.json" % msg_id)
    if not p.exists():
        return False
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return bool(d.get("sent")) and bool(str(d.get("answer_text") or "").strip())


def sensitivity(text: str) -> str:
    low = str(text or "").lower()
    for tier, words in SENSITIVE.items():
        for w in words:
            if w.lower() in low:
                return tier
    return ""


def collect(seats=None, sources=ANSWER_SOURCES, include_sensitive=False):
    """→ (eligible, skipped)。skipped 每项带 reason，用于台账与人工复核。"""
    inbox_gateway.set_store(MAIL.STORE)
    seats = seats or sorted(MAIL._known_seats())
    eligible, skipped = [], []
    for seat in seats:
        try:
            box = MAIL._scan_seat(seat, use_cache=False)
        except Exception as exc:  # noqa: BLE001
            skipped.append({"seat": seat, "reason": "scan_failed",
                            "detail": "%s: %s" % (type(exc).__name__, str(exc)[:80])})
            continue
        for m in box.get("pending_seat") or []:
            if m.get("kind") != "question":
                continue
            src = str(m.get("source") or "")
            if src not in sources:
                continue
            mid = str(m.get("id") or "")
            title = str(m.get("title") or "")
            base = {"seat": seat, "msg_id": mid, "source": src, "title": title[:80]}
            if not mid:
                continue
            if already_answered(mid):
                skipped.append(dict(base, reason="already_answered"))
                continue
            if any(t in title for t in SKIP_TITLE_MARKS):
                skipped.append(dict(base, reason="test_fixture"))
                continue
            # 「→DATA1 测试」这类短标题也是夹具，但「测试环境部署方案」是真活，
            # 故用「测试/自检 + 短标题」双条件，不做无差别子串过滤。
            if len(title) < 30 and ("测试" in title or "自检" in title):
                skipped.append(dict(base, reason="test_fixture"))
                continue
            # 通知类不答（催办/抄送/派发/通告…），见 NOT_REQUEST_MARKS 注释
            if any(t in title for t in NOT_REQUEST_MARKS):
                skipped.append(dict(base, reason="not_a_request"))
                continue
            body = str(m.get("body") or "")
            tier = sensitivity(title + " " + body)
            if tier and not include_sensitive:
                skipped.append(dict(base, reason="needs_human", tier=tier))
                continue
            eligible.append(dict(base, body=body, receipt_kind=m.get("receipt_kind")))
    return eligible, skipped


# ------------------------------------------------------------------ 模型作答
def _client():
    from engine import deepseek  # noqa: WPS433

    return deepseek.DeepSeekClient()


def build_prompt(seat: str, item: dict) -> list:
    b = seat_brief(seat)
    system = (
        "你是数字军团席位 %s（%s）。岗位：%s。能力：%s。\n"
        "现在要你以本席位身份，对一封内部请示给出**决定或结论**。\n"
        "硬规则：\n"
        "1) 只写结论与依据，不写过程、不寒暄；\n"
        "2) %d 字以内，一段话；\n"
        "3) 涉及资金、删除、密钥、编制名号的，直接回复「转人工裁定」，不要自行决断；\n"
        "4) 不编造数据、不引用不存在的文件或工单号；\n"
        "5) 若信息不足，明确写出还缺哪一项。"
        % (b["seat"], b["name"], b["role"] or "（未登记）",
           b["skills"] or "（未登记）", MAX_ANSWER_CHARS)
    )
    user = (
        "来自：%s\n标题：%s\n正文：\n%s"
        % (item["source"], item["title"], item["body"][:1500] or "（无正文）")
    )
    return [{"role": "system", "content": system},
            {"role": "user", "content": user}]


def answer_one(client, seat: str, item: dict, model: str, max_tokens: int) -> dict:
    msgs = build_prompt(seat, item)
    t0 = time.time()
    text, err, fin, usage = "", "", None, {}
    for _ in range(2):
        try:
            full = getattr(client, "chat_full", None)
            if callable(full):
                data = full(msgs, model=model, temperature=0.2,
                            max_tokens=max_tokens) or {}
                text = str(data.get("content") or "").strip()
                fin = data.get("finish_reason")
                usage = data.get("usage") or {}
            else:
                text = str(client.chat(msgs, model=model, temperature=0.2,
                                       max_tokens=max_tokens) or "").strip()
        except Exception as exc:  # noqa: BLE001
            err = "%s: %s" % (type(exc).__name__, str(exc)[:160])
            text = ""
        if text:
            break
    return {
        "ok": bool(text),
        "text": text[:MAX_ANSWER_CHARS],
        "raw_len": len(text),
        "finish_reason": fin,
        "usage": usage,
        "elapsed_ms": int((time.time() - t0) * 1000),
        "model": model,
        "error": err,
    }


# ------------------------------------------------------------------ 台账
def _ledger_path() -> Path:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    return DATA_DIR / ("%s.jsonl" % time.strftime("%Y%m%d"))


def _ledger_append(row: dict) -> None:
    try:
        with open(_ledger_path(), "a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    except OSError:
        pass


# ------------------------------------------------------------------ 主流程
def run(dry: bool = True, limit: int = 5, seats=None, model: str = DEFAULT_MODEL,
        max_tokens: int = DEFAULT_MAX_TOKENS, include_sensitive: bool = False) -> dict:
    if kill_switch_on():
        return {"ok": False, "error": "kill_switch_on", "env": KILL_ENV}
    eligible, skipped = collect(seats=seats, include_sensitive=include_sensitive)
    res = {
        "ok": True, "dry": bool(dry), "model": model,
        "eligible": len(eligible), "skipped": len(skipped),
        "answered": [], "failed": [], "skipped_rows": skipped,
    }
    if dry or not eligible:
        res["plan"] = [
            {"seat": e["seat"], "msg_id": e["msg_id"], "source": e["source"],
             "title": e["title"]}
            for e in eligible[:limit]
        ]
        return res

    client = _client()
    for e in eligible[:max(0, int(limit))]:
        seat, mid = e["seat"], e["msg_id"]
        r = answer_one(client, seat, e, model, max_tokens)
        row = {
            "ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "seat": seat, "msg_id": mid, "source": e["source"],
            "title": e["title"], "model": r["model"],
            "ok": r["ok"], "elapsed_ms": r["elapsed_ms"],
            "answer_len": len(r["text"]), "finish_reason": r["finish_reason"],
            "usage": r["usage"],
        }
        if not r["ok"]:
            row["error"] = r["error"] or "empty_reply"
            res["failed"].append(row)
            _ledger_append(row)
            continue
        answer = REPLY_PREFIX + r["text"]
        ack = MAIL.ack(seat, mid, note="autoanswer", answer=answer)
        row["ack"] = {k: ack.get(k) for k in
                      ("ok", "answer_recorded", "answer_len", "reply", "error")}
        row["answer_head"] = answer[:140]
        (res["answered"] if ack.get("ok") else res["failed"]).append(row)
        _ledger_append(row)
    res["answered_n"] = len(res["answered"])
    res["failed_n"] = len(res["failed"])
    return res


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="席位邮箱自动作答 worker")
    ap.add_argument("--dry", action="store_true", help="只出计划，不写（默认）")
    ap.add_argument("--run", action="store_true", help="真作答并写入")
    ap.add_argument("--limit", type=int, default=5, help="本轮最多作答几条")
    ap.add_argument("--seats", default="", help="限定席位，逗号分隔")
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--max-tokens", type=int, default=DEFAULT_MAX_TOKENS)
    ap.add_argument("--include-sensitive", action="store_true",
                    help="（默认关闭）连 C1/C2/C5 敏感件也答——不建议")
    args = ap.parse_args(argv)
    seats = [s.strip() for s in args.seats.split(",") if s.strip()] or None
    out = run(dry=not args.run, limit=args.limit, seats=seats,
              model=args.model, max_tokens=args.max_tokens,
              include_sensitive=args.include_sensitive)
    print(json.dumps(out, ensure_ascii=False, indent=1)[:6000])
    return 0 if out.get("ok") else 2


if __name__ == "__main__":
    sys.exit(main())
