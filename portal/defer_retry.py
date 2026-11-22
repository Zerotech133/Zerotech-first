# -*- coding: utf-8 -*-
"""延迟队列的重试策略与死信判定（2026-11-22）。

背景：`_defer_summary` 原来对失败项无限重试 —— 一条 `open_id cross app`
      （确定性错误）每 5 分钟撞一次墙，8 次全失败，污染流水且永不停止。

策略（B+C）：
  - **确定性错误**：重试无用，**1 次即死信 + 告警**
  - **临时错误**  ：重试 3 次后死信 + 告警
  - 死信落 `work/deferred_dead.jsonl`（保留原始条目 + 失败原因 + 尝试次数）

飞书错误码分类依据（实测 + 官方文档）：
  确定性：99992361 open_id cross app / 99991672 无权限 / 230001 invalid receive_id /
          230002 bot 不在群 / 230013 用户不在会话 / 99991663 参数非法 / 230011 撤回失败
  临时  ：99991400 限流 / 230020 频控 / timed out / ConnectionError / HTTP 5xx
"""
import io
import json
import os
import re
import time

__all__ = [
    "DETERMINISTIC_CODES",
    "TRANSIENT_CODES",
    "MAX_TRANSIENT_ATTEMPTS",
    "classify",
    "should_drop",
    "dead_path",
    "append_dead",
]

# ── 确定性错误码（重试无用）──────────────────────────────────
DETERMINISTIC_CODES = {
    "99992361": "open_id cross app（open_id 属于另一个 app）",
    "99991672": "no permission（应用无该资源权限）",
    "99991663": "invalid param（参数非法）",
    "230001": "invalid receive_id（收件人 ID 非法）",
    "230002": "bot not in chat（机器人不在该群）",
    "230013": "user not in chat（用户不在该会话）",
    "230011": "message recall error（撤回失败/超时）",
    "230006": "message not found（消息不存在）",
}

# ── 临时错误码（可重试）──────────────────────────────────────
TRANSIENT_CODES = {
    "99991400": "rate limited（触发限流）",
    "230020": "frequency limit（频控）",
    "11232": "expired（token 过期）",
}

MAX_TRANSIENT_ATTEMPTS = 3

_CODE_RE = re.compile(r'"code"\s*:\s*(\d+)')
_TIMEOUT_RE = re.compile(r"timed? ?out|TimeoutError|ConnectionError|ConnectionReset", re.I)
_5XX_RE = re.compile(r"\bHTTP 5\d\d\b|\b5\d\d\b.*(?:Internal|Bad Gateway|Unavailable)", re.I)


def classify(why):
    """把 send_msg_tracked 返回的 why 分类。

    返回 (kind, code, detail)：
      kind = "deterministic" | "transient" | "unknown"
    """
    w = str(why or "")
    m = _CODE_RE.search(w)
    code = m.group(1) if m else ""

    if code and code in DETERMINISTIC_CODES:
        return "deterministic", code, DETERMINISTIC_CODES[code]
    if code and code in TRANSIENT_CODES:
        return "transient", code, TRANSIENT_CODES[code]
    if _TIMEOUT_RE.search(w):
        return "transient", code, "timeout/connection"
    if _5XX_RE.search(w):
        return "transient", code, "HTTP 5xx"
    # 有明确 4xx 但不在表里 → 按确定性处理（保守：重试也多半无用）
    if re.search(r"HTTP 4\d\d", w):
        return "deterministic", code, "HTTP 4xx（未登记，按确定性处理）"
    return "unknown", code, "未识别"


def should_drop(attempts, why):
    """是否应转死信。

    attempts: 本次失败后的累计次数（含本次）
    返回 (drop: bool, reason: str)
    """
    kind, code, detail = classify(why)
    if kind == "deterministic":
        return True, "[确定性] %s %s" % (code or "-", detail)
    if kind == "transient":
        if attempts >= MAX_TRANSIENT_ATTEMPTS:
            return True, "[临时×%d] %s %s" % (attempts, code or "-", detail)
        return False, "[临时×%d/%d] %s" % (attempts, MAX_TRANSIENT_ATTEMPTS, detail)
    # unknown 按临时处理，但更保守（同样 3 次）
    if attempts >= MAX_TRANSIENT_ATTEMPTS:
        return True, "[未识别×%d] %s" % (attempts, detail)
    return False, "[未识别×%d/%d] %s" % (attempts, MAX_TRANSIENT_ATTEMPTS, detail)


def dead_path(work_dir):
    return os.path.join(work_dir, "deferred_dead.jsonl")


def append_dead(work_dir, item, why, attempts):
    """追加一条死信记录（不掉主链，失败静默）。"""
    try:
        rec = dict(item or {})
        rec["_dead_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
        rec["_why"] = str(why or "")[:500]
        rec["_attempts"] = int(attempts)
        kind, code, detail = classify(why)
        rec["_err_kind"] = kind
        rec["_err_code"] = code
        rec["_err_detail"] = detail
        with io.open(dead_path(work_dir), "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        return True
    except OSError:
        return False
