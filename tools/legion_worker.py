# -*- coding: utf-8 -*-
"""数字军团 Agent Worker（K-ORG-123）。

只执行显式标记 ``legion_worker=true`` 的工单，避免把传统 devtask 产码单
误交给模型。闭环：queued -> claimed -> doing -> review/done 或 failed。
每个状态变化都写入 tasks.json 和 observe 心跳账本；产出统一落到
agent_platform/data/worker_outputs/<tid>.md。

用法：
  python tools/legion_worker.py --once --dry-run
  python tools/legion_worker.py --once
  python tools/legion_worker.py --loop --interval 30
"""
import argparse
import fnmatch
import json
import os
import re
import shlex
import subprocess
import sys
import time
import uuid
import hashlib
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TASKS = ROOT / ".worktrees" / "tasks.json"
OUT = ROOT / "agent_platform" / "data" / "worker_outputs"
HR = ROOT / "agent_platform" / "hr"
DEFAULT_LEASE_SECONDS = 15 * 60
# 保持旧任务的单次执行语义；任务显式设置 max_attempts 后才启用自动重试。
DEFAULT_MAX_ATTEMPTS = 1
RETRYABLE_FAILURE_CODES = {"model_error", "empty_output", "output_write_error", "acceptance_failed"}

# CodeExecError.code → failure_code 归类（t22）。env_error / policy_error 不在
# RETRYABLE_FAILURE_CODES 里 → 不重试：重试无意义（前置条件不会自己变好），
# 若是攻击更不该给第二次机会。
CODE_EXEC_CLASS = {
    # 环境/前置条件
    "worktree_missing": "env_error",
    "worktree_path_invalid": "env_error",
    "worktree_not_git": "env_error",
    "git_failed": "env_error",
    "git_add_failed": "env_error",
    "commit_failed": "env_error",
    # 策略拒绝
    "deny_path": "policy_error",
    "out_of_scope": "policy_error",
    "no_allowed_paths": "policy_error",
    "path_escape": "policy_error",
    "abs_path": "policy_error",
    "git_forbidden": "policy_error",
    # 模型/产出
    "bad_patch": "model_error",
    "old_not_unique": "model_error",
    "file_missing": "model_error",
    "empty_output": "empty_output",
}
TERMINAL_EXECUTION_STATUSES = {"done", "blocked", "cancelled"}

# ---- t22：终态集合（按账本实测写全，2026-11-30，2316 条）----
# status 实测分布：done 2069 / aborted 151 / doing 59 / review 26 / parked 9 / explore 2
# execution_status 实测分布：None 2284 / done 27 / failed 4 / queued 1
# `aborted` 是 devtask.py drop 落的（实测 GRAYSCALE-*-aborted-*），原来既不在终态判断里、
# 也不在 _claim_one 的 ("blocked","cancelled") 里 → 僵尸单被反复领、反复失败，且按 tid
# 字母序排在真实单前面，把真实单饿死。
TERMINAL_STATUS = {"done", "aborted", "blocked", "cancelled", "merged", "rejected", "failed",
                   "closed"}
# parked＝人工挂起：不是终态，但同样不该被自动领走（否则「先放一放」会被 worker 当活干）。
PARKED_STATUS = {"parked"}
TERMINAL_EXEC = {"done", "failed", "blocked", "cancelled"}
sys.path.insert(0, str(ROOT / "tools"))
from legion_pulse import heartbeat  # noqa: E402


def load_tasks():
    try:
        data = json.loads(TASKS.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_tasks(tasks):
    TASKS.parent.mkdir(parents=True, exist_ok=True)
    tmp = TASKS.with_suffix(".worker.tmp")
    tmp.write_text(json.dumps(tasks, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    os.replace(tmp, TASKS)


def _now():
    return time.strftime("%Y-%m-%dT%H:%M:%S")


def _parse_time(value):
    if not value:
        return None
    try:
        return datetime.strptime(str(value), "%Y-%m-%dT%H:%M:%S")
    except ValueError:
        return None


def _lease_expired(task, now=None):
    lease_until = _parse_time(task.get("lease_until"))
    if lease_until is None:
        return False
    return lease_until <= (now or datetime.now())


def _lease_until(now=None, seconds=DEFAULT_LEASE_SECONDS):
    current = now or datetime.now()
    return (current + timedelta(seconds=max(1, int(seconds)))).strftime("%Y-%m-%dT%H:%M:%S")


def _trace_id(task, tid):
    return str(task.get("trace_id") or ("worker-%s-%s" % (tid, uuid.uuid4().hex[:12])))


def _failure(exc):
    """异常 → (failure_code, detail)。

    2026-11-30 t22：原来一律 "model_error"，于是 `worktree_missing`（环境缺失）也被记成
    模型的问题 —— 看日志的人会一直去查模型，而真实原因是前置条件没满足。
    现在按 CodeExecError.code 分四类：
      model_error    模型给的产出不合格（bad_patch / old_not_unique / file_missing）
      empty_output   模型返回空
      env_error      环境/前置条件缺失（worktree_missing / git_add_failed / commit_failed …）
      policy_error   策略拒绝（deny_path / out_of_scope / no_allowed_paths / git_forbidden …）
      validation_error acceptance 未通过（词表里的 acceptance_failed）
    重试策略见 RETRYABLE_FAILURE_CODES：env_error / policy_error **不重试**。
    """
    if isinstance(exc, CodeExecError):
        code = CODE_EXEC_CLASS.get(exc.code, "model_error")
        return code, ("%s: %s" % (exc.code, exc.detail))[:300]
    if isinstance(exc, TimeoutError):
        code = "timeout"
    elif "空产出" in str(exc):
        code = "empty_output"
    elif isinstance(exc, OSError):
        code = "output_write_error"
    elif isinstance(exc, (ImportError, KeyError)):
        code = "worker_configuration"
    else:
        code = "model_error"
    return code, str(exc)[:300]


def _failure_record(code, detail, now=None):
    return {"failure_code": str(code), "failure_detail": str(detail)[:300],
            "failed_at": now or _now()}


def _max_attempts(task):
    try:
        return max(1, int(task.get("max_attempts", DEFAULT_MAX_ATTEMPTS)))
    except (TypeError, ValueError):
        return DEFAULT_MAX_ATTEMPTS


def _attempts(task):
    try:
        return max(0, int(task.get("execution_attempts", task.get("attempt", 0)) or 0))
    except (TypeError, ValueError):
        return 0


def _retry_status(task, failure_code):
    if failure_code in RETRYABLE_FAILURE_CODES and _attempts(task) < _max_attempts(task):
        return "retry"
    return "failed"


def _output_ref(path):
    file_path = Path(path)
    digest = hashlib.sha256(file_path.read_bytes()).hexdigest()
    return {"path": str(file_path), "sha256": digest, "size": file_path.stat().st_size}


def _hr_context(agent):
    """只读取岗位档案中的必要字段，不把整份 HR 档案注入模型。"""
    f = HR / agent / "resume.yaml"
    if not f.exists():
        return "（无 HR 档案）"
    text = f.read_text(encoding="utf-8", errors="replace")
    wanted = []
    for line in text.splitlines():
        s = line.strip()
        if s.startswith(("name:", "cn_name:", "role_profile:", "grade:", "skills:", "charter:")):
            wanted.append(s[:500])
    return "\n".join(wanted)[:2500] or "（HR 档案未登记摘要字段）"


CTX_MAX_FILES = 8
CTX_MAX_BYTES_PER_FILE = 64 * 1024
CTX_MAX_TOTAL_CHARS = 20000
CTX_BLOCKED = ("vault", "secret", "token", "credential", ".key", ".pfx", ".env")


def _load_context(task):
    """把工单 context_files 指定的文件内容读进 prompt。

    只读、有界：单文件 64 KiB 上限、总量 20000 字符上限、最多 8 个文件；
    路径含 vault/secret/token/credential 等字样一律跳过。
    返回 (拼好的文本, 说明列表)。任何读取失败都记说明而不是抛异常。
    """
    paths = task.get("context_files") or []
    if not isinstance(paths, (list, tuple)):
        return "", ["context_files 不是数组，已忽略"]
    notes, chunks, total = [], [], 0
    for raw in list(paths)[:CTX_MAX_FILES]:
        p = str(raw or "").strip()
        if not p:
            continue
        low = p.lower()
        if any(b in low for b in CTX_BLOCKED):
            notes.append("跳过（敏感路径关键字）: %s" % p)
            continue
        try:
            fp = Path(p)
            if not fp.is_file():
                notes.append("不存在: %s" % p)
                continue
            size = fp.stat().st_size
            data = fp.read_bytes()[:CTX_MAX_BYTES_PER_FILE]
            text = data.decode("utf-8", errors="replace")
        except Exception as exc:  # noqa: BLE001
            notes.append("读取失败 %s: %s" % (p, type(exc).__name__))
            continue
        if total + len(text) > CTX_MAX_TOTAL_CHARS:
            text = text[: max(0, CTX_MAX_TOTAL_CHARS - total)]
            notes.append("截断: %s（超出总量上限）" % p)
        total += len(text)
        chunks.append("--- 文件: %s (%d B) ---\n%s" % (p, size, text))
        if total >= CTX_MAX_TOTAL_CHARS:
            notes.append("已达总量上限 %d 字符，后续文件不再读入" % CTX_MAX_TOTAL_CHARS)
            break
    body = "\n\n".join(chunks)
    if notes:
        body += "\n\n（上下文读取说明：%s）" % "；".join(notes)
    return body, notes


DEFAULT_ACCEPTANCE = ["产出文件存在且非空", "结论引用输入事实", "列出限制和后续动作"]


def acceptance_criteria(value) -> list[str]:
    """把工单里的 acceptance 归一成**判据列表**（t61 修 t56 前发现的形状缺陷）。

    为什么需要：devtask 建单把 `--acceptance "<命令串>"` 原样存成 **字符串**
    （devtask.py `rec["acceptance"] = acceptance`）。而 worker 侧两处都写成
    `for x in task.get("acceptance")`：

      · `_prompt()` 里 `"\n- ".join(str(x) for x in acceptance)` → 字符串被**逐字符**遍历，
        提示词里出现 `- p / - y / - t / - h …` 十几个单字母条目，验收标准等于没写；
      · `validate_output()` 里按别名比对 `aliases.get(c)` → c 是单个字符，别名永不命中，
        卡面写的验收判据**一条都不会被执行**（静默跳过，比报错更危险）。

    归一规则（只做形状归一，不改语义）：
      · None / 空串 → []；
      · str → **整串算一条判据**（命令里的空格、分号、参数都是它的一部分，不切分）；
        仅按换行切（多行验收文本才是一个 list）；
      · list/tuple/set → 逐项 str().strip()，丢弃空项；
      · 其它类型 → [str(value)]。
    """
    if value is None:
        return []
    if isinstance(value, str):
        raw = value.strip()
        if not raw:
            return []
        lines = [ln.strip() for ln in raw.splitlines() if ln.strip()]
        return lines or [raw]
    if isinstance(value, (list, tuple, set)):
        out = []
        for item in value:
            text = str(item).strip()
            if text:
                out.append(text)
        return out
    text = str(value).strip()
    return [text] if text else []


UNKNOWN_EXECUTOR = "UNKNOWN"


def exec_identity(task) -> tuple:
    """→ (执行席身份, 字段来源)。来源 ∈ assignee / agent / unknown。

    2026-12-13 t56（依据 t48）：devtask 的 `owner` 是**开单人**（AGENT_NAME），
    队列里的 `assignee` 才是**承接人**。原实现 `task.get("agent") or task.get("owner")`
    把开单人当执行人 → 3 张 12-08 卡（owner=AI1 / assignee=ARCH1）会由 AI1 的身份与
    HR 档案去干活。现在只认 assignee（新字段）、其次 agent（历史显式字段）；
    **两者都没有就返回 UNKNOWN —— 不拿 owner 猜**。
    """
    t = task if isinstance(task, dict) else {}
    for key in ("assignee", "agent"):
        val = str(t.get(key) or "").strip()
        if val:
            return val.upper(), key
    return UNKNOWN_EXECUTOR, "unknown"


def exec_identity_note(task) -> str:
    """旧卡缺 assignee/agent 时的显式披露（空串 = 无需披露）。

    「不猜」不等于「不说」：开单人仍作为留痕写出来，但明确标注它**不是**承接人。
    """
    _ident, src = exec_identity(task)
    if src != "unknown":
        return ""
    owner = str((task or {}).get("owner") or "").strip()
    return ("承接人未落账（assignee/agent 均缺）→ 按 %s 处理；开单人=%s 仅作留痕，不作为承接人"
            % (UNKNOWN_EXECUTOR, owner or "未知"))


def _prompt(tid, task):
    # t56：执行席只认 assignee / agent；缺则 UNKNOWN（不再拿 owner 当承接人）
    agent, _ident_src = exec_identity(task)
    _ident_note = exec_identity_note(task)
    # t61：不再直接迭代原值（字符串会被逐字符拆成十几个单字母条目）
    acceptance = acceptance_criteria(task.get("acceptance")) or list(DEFAULT_ACCEPTANCE)
    ctx, _notes = _load_context(task)
    ctx_block = ""
    if ctx:
        ctx_block = (
            "\n以下是工单附带的上下文材料（真实文件内容，可直接引用；"
            "引用时注明来源文件路径）：\n"
            "<<<CONTEXT\n%s\nCONTEXT>>>\n" % ctx
        )
    return (
        "你是数字军团成员 %s。你正在执行工单 %s。\n"
        "%s"
        "岗位档案摘要：\n%s\n\n"
        "工单要求：\n%s\n"
        "%s\n"
        "请只输出可交付的中文工作产出，必须包含：\n"
        "1. 执行结论；2. 证据或依据；3. 风险/限制；4. 后续动作。\n"
        "验收标准：\n- %s\n"
        "不要声称调用了不存在的数据或接口，不要编造已完成的外部动作。"
    ) % (agent, tid,
         ("（%s）\n" % _ident_note) if _ident_note else "",
         _hr_context(agent), task.get("desc", ""), ctx_block,
         "\n- ".join(str(x) for x in acceptance))


def deliverable_kind(task) -> str:
    """交付物类型：显式 deliverable_kind 优先；否则按执行体标记推断。

    缺省必须是 **report** —— 历史 27 条 legion_worker 产出都是 md，且仓里既有的
    手工构造工单（老单、测试用例）没有这个字段；把它们默认当代码单去 patch 会
    直接把老路径打回红。新卡由 devtask 显式写 deliverable_kind，不存在歧义。
    """
    k = str(task.get("deliverable_kind") or "").strip().lower()
    if k in ("report", "code"):
        return k
    if task.get("code_worker"):
        return "code"
    return "report"


# ---------------- report 产出「硬证据」闸（2026-11-30 t30）----------------
# 为什么：validate_output 原来只查「执行结论/证据/风险/后续」四个词 —— 写满就能过。
# D-20261130-002 要求落门禁代码，实际产出 7161B 设计稿 md，四词齐全、worktree 零改动，
# 卡片照样 done。t29 只加了 produced=md-only 的可见性，没有拦截。
#
# 判据不是「必须有文件路径」（调查/裁定类报告本来就没有路径），而是
# **至少命中一类可核验的具体证据**。四类（常量可调）：
#   ① repo_file  ：反引号包裹、带扩展名、**在仓里真实存在**的文件
#   ② file_line  ：`path.ext:123` 形式（文件+行号）
#   ③ exec_trace ：命令执行痕迹（rc=/exit=/→N条/耗时秒表）
#   ④ quantity   ：定量断言（0/5、61 条、commit hash）
# 收紧点（实测今天那份假 md 踩中过，必须收）：
#   · commit hash 必须是**含字母**的十六进制，否则 `20261130` 这种日期会冒充 hash；
#   · `rc = 0`（带空格的规范句式）不算执行痕迹，除非同一行出现执行动词（实测/运行/执行/
#     跑/输出/结果/复现/返回）。真实的粘贴痕迹通常写成 `rc=3` 紧凑形式。
REPORT_EVIDENCE_ENV = "LEGION_REPORT_EVIDENCE"
REPORT_EVIDENCE_DEFAULT = "1"
REPORT_EXEC_VERBS = ("实测", "运行", "执行", "跑", "输出", "结果", "复现", "返回", "验证")
FILE_LINE_RE = re.compile(
    r"[\w/\.\-]+\.(?:py|ps1|sh|json|yaml|yml|md|sql|js|ts|html):\d+")
EXEC_COMPACT_RE = re.compile(r"\b(?:rc|exit)=-?\d+")                   # rc=3 / exit=0（无空格=贴的痕迹）
EXEC_SPACED_RE = re.compile(r"\b(?:rc|exit)\s+=\s*-?\d+")           # rc = 0（可能是规范句）
EXEC_ARROW_RE = re.compile(r"→\s*\d+\s*(?:条|个|张|次|行)")
EXEC_TIMING_RE = re.compile(r"\b\d+\.\d+\s*(?:s|ms|h)\b")
QUANT_RATIO_RE = re.compile(r"\b\d+\s*/\s*\d+\b")
QUANT_COUNT_RE = re.compile(r"\b\d+\s*(?:条|个|张|次|行)")   # 汉字无词边界，尾部不能加 \b
HASH_RE = re.compile(r"\b(?=[0-9a-f]{7,40}\b)(?=[0-9a-f]*[a-f])[0-9a-f]{7,40}\b")
BACKTICK_PATH_RE = re.compile(r"`([^`\s]+\.(?:py|ps1|sh|json|yaml|yml|md|sql|js|ts|html))`")
_REPO_FILES = None


def _repo_file_index() -> set:
    """仓内跟踪文件集合（一次构建，缓存）。"""
    global _REPO_FILES
    if _REPO_FILES is not None:
        return _REPO_FILES
    names = set()
    try:
        r = subprocess.run(["git", "-C", str(ROOT), "ls-files", "-z"],
                           capture_output=True, timeout=120, stdin=subprocess.DEVNULL)
        if r.returncode == 0:
            names = {x.replace("\\", "/") for x in r.stdout.decode("utf-8", "replace")
                     .split("\0") if x}
    except Exception:  # noqa: BLE001
        names = set()
    _REPO_FILES = names
    return names


def report_evidence_hits(text: str, output: str = "", tid: str = "") -> list:
    """→ [(类别, 命中样例, 是否强证据)]。空列表 = 没有任何硬证据。

    repo_file 只有在本卡**自己产出的文件**（basename 等于 output，或路径含 tid）时才算强；
    单纯「我参考过 `tools/adr.py`」这种引用不算 —— 今天那份假闭环 md 正是靠它过闸的。
    """
    hits = []
    body = str(text or "")
    tracked = _repo_file_index()
    out_name = Path(output).name if output else ""
    for m in BACKTICK_PATH_RE.finditer(body):
        rel = m.group(1).replace("\\", "/")
        if rel in tracked or (ROOT / rel).exists():
            own = bool((out_name and Path(rel).name == out_name)
                       or (tid and tid in rel))
            hits.append(("repo_file", rel, own))
            break
    m = FILE_LINE_RE.search(body)
    if m:
        hits.append(("file_line", m.group(0), True))
    for line in body.splitlines():
        if EXEC_COMPACT_RE.search(line) or EXEC_ARROW_RE.search(line) or EXEC_TIMING_RE.search(line):
            hits.append(("exec_trace", line.strip()[:80], True))
            break
        if EXEC_SPACED_RE.search(line) and any(v in line for v in REPORT_EXEC_VERBS):
            hits.append(("exec_trace", line.strip()[:80], True))
            break
    m = QUANT_RATIO_RE.search(body) or QUANT_COUNT_RE.search(body)
    if m:
        hits.append(("quantity", m.group(0), True))
    else:
        m = HASH_RE.search(body)
        if m:
            hits.append(("quantity", m.group(0), True))
    return hits


# ---------------- 「未完成自述」闸（2026-11-30 t31）----------------
# 洞 1：D-20261130-003 的产出命中 `quantity:49d87d5c4` → 按 t30 判据过闸，但正文写着
# 「本席**未实跑** git 元数据命令（状态标注：不可达）」「会话归属：**待实跑取证定案**」。
# 它交的是「我该怎么查」的计划，不是调查结果 —— 诚实的产出，但工作没做，过闸就是假闭环。
# 所以这条判据**优先级高于四类证据**：命中就不看证据条数。
INCOMPLETE_PHRASES = (
    "未实跑", "未执行", "不可达", "待实跑", "待取证", "待定案", "无法执行",
    "无权限执行", "本席未", "未能验证", "未能确认", "需实跑", "尚未核实",
    "留待后续取证", "取证未完成", "证据不足",
    # 2026-12-01 t46：D-20261201-005 用「无实跑记录可引」「未调用 events/devtask/
    # 质量门等工具拉取当日留痕数据」表达同一件事 —— 都是"我没干活"，但一个词都没命中，
    # 于是 status=done/produced=md-only 过了闸（且它声称"已补生成 work/council/
    # review_20261130.md"，而文件根本不存在）。补这几条同义表述。
    "无实跑记录", "无实跑数据", "未见实跑", "未实际执行", "未实际运行",
    "未调用", "未能拉取", "无留痕可引", "无可引记录",
)
# 「我其实没做但话没说到点子上」的补充判据（2026-12-01 t46）：
# 结论小节里出现"未调用…工具/数据/接口"这类**行为自述**，等价于未实跑，
# 但它不会命中上面任何一个固定短语（中间隔着具体工具名）。
INCOMPLETE_PATTERNS = (
    re.compile(r"未\s*调用.{0,30}?(工具|数据|接口|接口拉取|留痕)"),
    re.compile(r"未\s*读取.{0,20}?(数据|留痕|记录)"),
    re.compile(r"无.{0,10}?(实跑|留痕|记录).{0,6}?可\s*引"),
)
# 简繁/全半角变体：同一字的常见异体互换
_VARIANTS = {"实": "实實", "证": "证證", "验": "验驗", "达": "达達", "认": "认認",
             "确": "确確", "执": "执執", "后": "后後", "据": "据據", "断": "断斷"}
# 结论/交付主体的小节（只在这些小节里查自述，避免「后续动作」里写「下一步需实跑」被误拦）
CONCLUSION_SECTIONS = ("执行结论", "结论", "交付", "结果")
HEADING_RE = re.compile(r"^(#{1,4})\s*(.+?)\s*$", re.M)


def _compile_phrase(phrase: str) -> str:
    out = []
    for ch in phrase:
        chars = _VARIANTS.get(ch, ch)
        out.append("[%s]" % chars if len(chars) > 1 else re.escape(ch))
    return r"\s*".join(out)          # 允许「未 实 跑」这种被空格拆开的写法


INCOMPLETE_DISCLAIMER = re.compile("|".join(_compile_phrase(p) for p in INCOMPLETE_PHRASES))
# 逐条编译：合并成一个交替式时，靠前的短词（「本席未」）会吞掉靠后的长词（「未实跑」），
# finditer 又是非重叠扫描 —— 于是永远只能看到「本席未」。逐条 search 再取最长才对。
_PHRASE_RES = tuple(re.compile(_compile_phrase(p)) for p in INCOMPLETE_PHRASES)


def conclusion_sections(text: str) -> str:
    """抽出「结论/交付/结果」小节正文；没有这类小节 → 全文（宁严不宽）。"""
    body = str(text or "")
    marks = list(HEADING_RE.finditer(body))
    if not marks:
        return body
    chunks, found = [], False
    for i, m in enumerate(marks):
        title = m.group(2)
        end = marks[i + 1].start() if i + 1 < len(marks) else len(body)
        if any(k in title for k in CONCLUSION_SECTIONS):
            found = True
            chunks.append(body[m.end():end])
    return "\n".join(chunks) if found else body


def incomplete_disclaimer_hit(text: str) -> str:
    """→ 命中的自述字样（空串 = 没有）。只在结论/交付小节里查。

    取**最长**命中：`本席未` 会遮蔽更有信息量的 `未实跑`/`不可达`，findings 要让人一眼
    看出到底哪件事没做。
    """
    scope = conclusion_sections(text)
    hits = []
    for rx in _PHRASE_RES:
        m = rx.search(scope)
        if m:
            hits.append(m.group(0))
    # 2026-12-01 t46：固定短语之外的「行为自述」也算（未调用…工具 / 无…可引）
    for rx in INCOMPLETE_PATTERNS:
        m = rx.search(scope)
        if m:
            hits.append(m.group(0))
    return max(hits, key=len) if hits else ""


def report_evidence_enabled() -> bool:
    raw = os.environ.get(REPORT_EVIDENCE_ENV)
    if raw is None:
        return REPORT_EVIDENCE_DEFAULT == "1"
    return str(raw).strip() not in ("0", "false", "False", "")


def validate_output(task, result):
    """自动验收：code 单看 diff+acceptance，report 单看文本结构（互斥，不叠加）。"""
    if deliverable_kind(task) == "code":
        return validate_code_output(task, result)
    if not result.get("output"):
        return False, ["缺少产出路径"]
    path = Path(result["output"])
    if not path.is_file():
        return False, ["产出文件不存在"]
    text = path.read_text(encoding="utf-8", errors="replace").strip()
    findings = []
    if len(text) < 120:
        findings.append("产出少于120字符")
    required = ("执行结论", "证据", "风险", "后续")
    for word in required:
        if word not in text:
            findings.append("缺少结构段: %s" % word)
    # t61：原写法对字符串是逐字符遍历 → 别名永不命中 → 卡面验收判据静默失效
    for criterion in acceptance_criteria(task.get("acceptance")):
        c = str(criterion).strip()
        if not c:
            continue
        aliases = {
            "产出文件存在且非空": lambda: bool(text),
            "执行过程有 heartbeat 记录": lambda: True,
            "结论引用输入事实": lambda: any(x in text for x in ("依据", "数据", "事实", "证据")),
            "列出限制和后续动作": lambda: (("限制" in text or "风险" in text) and "后续" in text),
        }
        check = aliases.get(c)
        if check and not check():
            findings.append("验收未通过: %s" % c)
    # t30：四个结构词齐了也可能一个字都没查（7161B 设计稿冒充实现）。要求至少一类硬证据。
    # 用 needs_evidence: 前缀区分于「直接失败」——调用方据此把卡停在 review 而不是 failed。
    if not findings and result.get("produced") != "code-diff":
        if not report_evidence_enabled():
            print("[warn] report 证据闸已关闭（LEGION_REPORT_EVIDENCE=0），仅按四词结构判定")
        elif incomplete_disclaimer_hit(text):
            # 自述「未实跑/待取证」→ 工作没做，证据条数再多也没意义
            hit = incomplete_disclaimer_hit(text)
            result["incomplete_hit"] = hit
            findings.append(
                "needs_evidence_incomplete:产出自述未完成：%s（交的是计划/承诺，不是结果）" % hit)
        else:
            hits = report_evidence_hits(text, str(result.get("output") or ""),
                                        str(task.get("tid") or ""))
            result["evidence_hits"] = [h[0] for h in hits]
            # 收紧（实测结论）：**只引用了一个真实文件路径不算证据** —— 今天那份假闭环 md
            # 就靠 `tools/adr.py` 这种「我参考过这个文件」的引用过了闸。证据必须是
            # 「能指到位置」（file:line）/「有执行痕迹」/「有定量断言」，或者路径之外
            # 另有上述任一类。
            strong = [h for h in hits if h[2]]
            if not strong:
                findings.append(
                    "needs_evidence:report 产出无硬证据：四个结构词齐全，但没有可核验的具体证据"
                    "（需要 文件:行号 / 命令执行痕迹 rc=／→N条／耗时 / 定量断言 0-N、N条、commit hash；"
                    "只引用一个文件路径不算）｜命中：%s"
                    % (",".join(h[0] for h in hits) or "无"))
    return not findings, findings


def claim_blocker(task) -> str | None:
    """**唯一**的领取判据：可领 → None；不可领 → 原因码。

    2026-12-13 t52：原来「粗筛」`is_claimable()` 与「候选收集」`_collect_candidates()`
    各写一套规则，实测出现 `is_claimable=True` 但候选数 = 0 的分歧（t48：两张卡粗筛通过、
    被 L643 的 review_retries 上限拦掉）—— 同一条规则两份实现，必然漂移。
    现在两边都只调本函数，候选收集只额外处理「租约过期 / next_retry_at」这类时间闸。

    判据顺序（先卡级、再执行级、再类型）：
      1. 卡级 status 终态（done/aborted/blocked/cancelled/merged/rejected/failed）或 parked → 不领；
      2. 类型闸：code 单须有 code_worker + allowed_paths；report 单须有 legion_worker；
      3. 执行级终态（blocked/cancelled/done）→ 不领；
      4. 执行级失败类：只有「卡在 review 桶 + code 单 + 重试额度未用尽」才可重试；
         **reopen 不再靠这里的特例**——devtask.reopen 会把执行侧复位成 queued/额度清零
         （见 devtask.reopen_reset_fields），所以重领仍走同一条 fresh 租约路径；
      5. **report 审核卡不自动重领**：status=review 的 report 单是等人判的，不是等机器再跑。
    """
    if not isinstance(task, dict):
        return "not_dict"
    card_status = str(task.get("status") or "").strip().lower()
    if card_status in (TERMINAL_STATUS | PARKED_STATUS):
        return "terminal_card"
    kind = deliverable_kind(task)
    if kind == "code":
        if not (task.get("code_worker") and task.get("allowed_paths")):
            return "code_missing_scope"
    elif not task.get("legion_worker"):
        return "not_legion_worker"
    exec_status = str(task.get("execution_status") or "").strip().lower()
    if exec_status in ("blocked", "cancelled", "done"):
        return "exec_terminal"
    if card_status == "review" and kind != "code":
        return "review_report_waiting_human"
    # 2026-12-13 t64（修 t54 F1，阻断级）：**额度闸不以 exec 终态为前提**。
    # 原写法只在 `exec_status in TERMINAL_EXEC` 时才检查 review_retries，于是
    # `review + code + exec=review/queued/retry + rr=2` 会一路放行 → 每轮都领、每轮都
    # 加一次 review_retries，但**没有任何闸拦住它** → 真卡 002/003 无限重试。
    # 现在：只要「卡在 review 桶 + code 单」，一律要求 rr < LIMIT，与 exec 取值无关。
    if card_status == "review" and kind == "code":
        if _review_retries(task) >= REVIEW_RETRY_LIMIT:
            return "review_retries_exhausted"
        return None
    if exec_status in TERMINAL_EXEC:
        return "exec_terminal_without_lease"
    return None


def is_claimable(task) -> bool:
    """这张单该不该被 Legion Worker 领。

    2026-11-30 t21：
      · 报告单（deliverable_kind=report，或历史无字段但 legion_worker=true）→ 领；
      · 代码单（deliverable_kind=code）→ **必须同时有 code_worker 与 allowed_paths 才领**。
        为什么：t16 给代码单打 code_worker 但不置 legion_worker（防被文本路径抢走），
        代码单原本没人领；这里补认领，但没写域白名单时 execute_code_one 会立刻
        no_allowed_paths 拒绝 —— 白占一轮租约、还把重试次数耗掉。
        注意这里比「legion_worker or (code_worker and allowed_paths)」更严：
        账本里实测有 3 张 **同时**带 legion_worker+code_worker、kind=code、allowed_paths=None
        的单（legion-1130090009/0109/0209），按字面公式它们是 claimable，会被领走后
        必然失败（其中 1 张已 failed、1 张还 queued 着等下一轮）。判据用 deliverable_kind
        才能把这类挡住，所以按「code 单必须有写域」执行。
    """
    # 2026-12-13 t52：实体逻辑全部搬到 claim_blocker（唯一判据），这里只留一行，
    # 防止「粗筛」与「候选收集」再次各写一套、再次漂移。
    return claim_blocker(task) is None


def audit_kinds(tasks) -> dict:
    """只读体检：列出分类可疑的单（供人工决定，不自动改数据）。"""
    no_paths, both = [], []
    for tid, t in sorted((tasks or {}).items()):
        if not isinstance(t, dict):
            continue
        if t.get("code_worker") and not t.get("allowed_paths"):
            no_paths.append(tid)
        if t.get("code_worker") and t.get("legion_worker"):
            both.append(tid)
    return {"code_worker_without_allowed_paths": no_paths,
            "code_worker_and_legion_worker": both,
            "total": len(tasks or {})}


# ---------------- 领取优先级（2026-11-30 t32）----------------
# 原来 _claim_one 用 sorted(tasks.items()) 按 tid 字母序领，且每轮只领 1 张。
# 实测：D-20261130-003/004（report）排在 D-20261130-006（code）前面 —— 唯一真改代码的卡
# 要等三轮（约 90 分钟）。卡的重要性与字母序无关，code 卡更该早验证。
# 但只加优先级会让 report 卡饿死，所以配套「跳过轮次」计数器：连续被跳过 N 轮就强制优先。
CLAIM_PRIORITY_ENV = "LEGION_CLAIM_PRIORITY"
CLAIM_PRIORITY_DEFAULT = "code_first"
CLAIM_STARVE_ROUNDS = 6          # report 连续被跳过 6 轮（约 3 小时）→ 强制优先

# 2026-12-02：code 卡在 review 上给有限次自动重试。
# 为什么需要：`review` 原来是死状态（_collect_candidates 只放行 queued/retry），
# 验收一不过就永远躺在那儿 —— D-20261202-002 04:36 落到 review 后近 2 小时无人再碰，
# 只能人工 reject + 重建。而它的失败原因（模块返回值错、少建文件）是完全可重试的。
# 边界：
#   · 只对 code 卡生效。report 卡停在 review 是「等人判」，自动重试只会重复产出文档。
#   · 有上限，避免验收恒不过时每 30 分钟烧一次。
#   · 计数只在真正被领取时 +1（在 _claim_one 里），不在筛选里加 —— 否则候选里没被选中的
#     卡也会被扣次数。
REVIEW_RETRY_LIMIT = 2


def _review_retries(task) -> int:
    try:
        return max(0, int(task.get("review_retries") or 0))
    except (TypeError, ValueError):
        return 0


def claim_priority_mode() -> str:
    raw = os.environ.get(CLAIM_PRIORITY_ENV)
    mode = str(raw or CLAIM_PRIORITY_DEFAULT).strip().lower()
    return mode if mode in ("code_first", "fifo") else CLAIM_PRIORITY_DEFAULT


def _claim_order(tid, task) -> tuple:
    """code 卡优先（真改代码，需要更早验证），同类内仍按 tid 字母序。"""
    priority = 0 if deliverable_kind(task) == "code" else 1
    return (priority, str(tid))


def _skipped_rounds(task) -> int:
    try:
        return max(0, int(task.get("skipped_rounds") or 0))
    except (TypeError, ValueError):
        return 0


def _collect_candidates(tasks, now):
    """按原有判据收集「这一轮可领」的卡（不改行为，只把筛选抽出来）。"""
    candidates = []
    for tid, task in sorted(tasks.items()):
        # 唯一判据（t52）：终态/类型/执行终态/额度 全在 claim_blocker 里，这里不再重写。
        if claim_blocker(task) is not None:
            continue
        status = task.get("execution_status", "queued")
        if status in ("claimed", "doing"):
            if not _lease_expired(task, now):
                continue          # 租约还在，别人占着
            status = "retry"
            task["execution_status"] = status
            task["recovery_reason"] = "lease_expired"
        # 2026-12-08：review 桶的判据要看**卡级 status**，不能只看 execution_status。
        # 实测两种形态：status=review + exec=review（3 张）、status=review + exec=failed（11 张）。
        # 后者是「这一轮失败了，但卡还在 review 等人判」——exec=failed 让它永远进不了
        # 原来的 `status == "review"` 分支（那个 status 取自 execution_status）。
        # 现在统一：卡在 review 桶 + code 卡 + 额度未用尽 → 允许重试。
        card_status = str(task.get("status") or "").strip().lower()
        in_review_bucket = (card_status == "review") or (status == "review")
        if in_review_bucket:
            # t52：类型与额度判定已收敛到 claim_blocker（report 审核卡在那里就返回
            # review_report_waiting_human）。这里只保留「reopen 后已是 queued 也放行」。
            if claim_blocker(task) is not None:
                continue
            # 2026-12-08（二）：**筛选函数不写 execution_status**。
            # 上一版在这里 `task["execution_status"] = "retry"`，结果 _claim_one 里
            # `_was_review = (exec == "review")` 永远为 False →
            # 重试计数永不增长 → code 卡无限重试、低 tid 的卡饿死后面的 002。
            # 实测：10:35 那轮扫过后 002 的 exec 变 retry 但 review_retries 仍是 None。
            # 计数改为在 _claim_one 里按**卡级 status**判定，筛选只放行不改状态。
        elif status not in ("queued", "retry"):
            continue
        next_retry = _parse_time(task.get("next_retry_at"))
        if next_retry and next_retry > now:
            continue
        candidates.append((tid, task))
    return candidates


def _pick_candidate(candidates) -> tuple:
    """→ (tid, task, reason)。code 优先 + 防饿死 + fifo 开关。"""
    n_code = sum(1 for _t, k in candidates if deliverable_kind(k) == "code")
    n_report = len(candidates) - n_code
    mode = claim_priority_mode()
    reason = "常规"
    if mode == "fifo":
        # 应急开关：恢复纯字母序
        return candidates[0][0], candidates[0][1], "fifo（纯字母序）", n_code, n_report
    ordered = sorted(candidates, key=lambda x: _claim_order(x[0], x[1]))
    starved = [c for c in candidates
               if deliverable_kind(c[1]) != "code"
               and _skipped_rounds(c[1]) >= CLAIM_STARVE_ROUNDS]
    if starved:
        sid, stask = max(starved, key=lambda x: _skipped_rounds(x[1]))
        return sid, stask, "防饿死（skipped_rounds>=%d）" % CLAIM_STARVE_ROUNDS, n_code, n_report
    if n_code:
        reason = "code优先"
    return ordered[0][0], ordered[0][1], reason, n_code, n_report


def _claim_one(tasks, now=None, lease_seconds=DEFAULT_LEASE_SECONDS):
    now = now or datetime.now()
    now_text = now.strftime("%Y-%m-%dT%H:%M:%S")
    candidates = _collect_candidates(tasks, now)
    if not candidates:
        return None, None
    tid, task, reason, n_code, n_report = _pick_candidate(candidates)
    # 没被选中的可领卡：累加 skipped_rounds（run_once 领完会 save_tasks，计数跨轮存活）
    for other_tid, other in candidates:
        if other_tid == tid:
            other["skipped_rounds"] = 0
        else:
            other["skipped_rounds"] = _skipped_rounds(other) + 1
    print("本轮候选 code=%d report=%d 选中=%s（原因：%s）"
          % (n_code, n_report, tid, reason))
    attempts = _attempts(task) + 1
    token = uuid.uuid4().hex
    lease = {"token": token, "claimed_at": now_text,
             "lease_until": _lease_until(now, lease_seconds)}
    # 2026-12-02：review 重试只在这里计数 —— 被真正领走才算用掉一次。
    # 放在筛选里会让「候选但没被选中」的卡也被扣次数，几轮下来就白白耗尽。
    # 2026-12-08（二）：判据从 exec=="review" 改为**卡级 status=="review"**。
    # 原判据漏掉了 exec=failed 那种形态（review 桶里 11 张），且会被筛选阶段
    # 改写 exec 的行为打断 —— 详见 _collect_candidates 里的同一段注释。
    _was_review = str(task.get("status") or "").strip().lower() == "review"
    if _was_review:
        task["review_retries"] = _review_retries(task) + 1
        task["recovery_reason"] = "review_retry"
    task["execution_status"] = "claimed"
    task["execution_attempts"] = attempts
    task["attempt"] = attempts
    task["claim_lease"] = lease
    task["claim_token"] = token
    task["claimed_at"] = now_text
    task["lease_until"] = lease["lease_until"]
    task["trace_id"] = _trace_id(task, tid)
    task["execution_started"] = now_text
    task["updated"] = now_text
    return tid, task


def recover_task(task, execution_status="retry", detail=""):
    """返回可人工恢复的副本，不直接写盘或触发执行。"""
    if execution_status not in ("retry", "blocked", "cancelled", "queued"):
        raise ValueError("不支持的恢复状态: %s" % execution_status)
    recovered = dict(task)
    recovered["execution_status"] = execution_status
    if execution_status in ("retry", "queued"):
        recovered.pop("claim_lease", None)
        recovered.pop("claim_token", None)
        recovered.pop("claimed_at", None)
        recovered.pop("lease_until", None)
        recovered["next_retry_at"] = _now()
    if detail:
        recovered["recovery_detail"] = str(detail)[:300]
    recovered["updated"] = _now()
    return recovered


# ==================== code 执行路径（2026-11-30 t16）====================
# 为什么需要：原来的 worker 只会让模型写一份 md，validate 只查文本里有没有
# 「执行结论/证据/风险/后续」四个词 —— 代码一行不改也能判 done（账本里 27 条
# legion_worker 产出全是这种 md）。claude_glm 那条带工具环的路是死路（claude CLI
# 没装），所以改成：**模型只出 patch，落地/提交/验收全由本脚本受控执行**。
#
# 硬禁止（运行时可判，不只是注释）：
#   · 不许 git push / git reset --hard / git branch -D（_git 里白名单硬拦）
#   · 不许碰 worktree 之外的任何文件（_assert_worktree + 每次写前路径归属校验）
#   · 不许自己创建 worktree（不存在就 fail，worktree 由 devtask 建）
WORKTREES = ROOT / ".worktrees"
CODE_DENY_PREFIX = (".git/", "agent_platform/data/", ".worktrees/")
GIT_DENY = {"push", "reset", "branch", "clean"}   # 下面 _git 里再按子参数细化


class CodeExecError(RuntimeError):
    """代码路径的可分类失败（code 会进 tasks.json 的 failure_code）。"""

    def __init__(self, code, detail=""):
        super().__init__("%s: %s" % (code, detail))
        self.code, self.detail = code, detail


GIT_LOCATING_VARS = ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY",
                     "GIT_COMMON_DIR", "GIT_PREFIX", "GIT_NAMESPACE", "GIT_ALTERNATE_OBJECT_DIRECTORIES")


def _git_env() -> dict:
    """给 worktree 里的 git 调用一份干净环境。

    为什么必须清：git 执行 hook / 或从任何 git 上下文里被拉起时，会把 GIT_DIR、
    GIT_WORK_TREE 等「仓库定位变量」透传给子进程。带着它们去 worktree 里跑
    git commit，操作对象会变成外层那个仓 —— 轻则报错，重则把改动提交到错误的库。
    （2026-11-30 实测：pre-commit 钩子里跑本模块的用例，子 git 直接被 GIT_DIR 污染。）
    """
    env = dict(os.environ)
    for k in GIT_LOCATING_VARS:
        env.pop(k, None)
    env["GIT_TERMINAL_PROMPT"] = "0"
    return env


def _git(wt, *args, timeout=120):
    """在 worktree 内跑 git。危险子命令在这里硬拦，不靠调用方自觉。"""
    a = [str(x) for x in args]
    if a and a[0] in GIT_DENY:
        bad = False
        if a[0] == "push":
            bad = True
        elif a[0] == "reset" and "--hard" in a:
            bad = True
        elif a[0] == "branch" and any(x.startswith("-D") or x == "--delete" for x in a):
            bad = True
        elif a[0] == "clean" and any(x.startswith("-fd") or x == "-fdx" for x in a):
            bad = False   # clean -fd 是允许的复原手段
        if bad:
            raise CodeExecError("git_forbidden", "禁止的 git 操作：git %s" % " ".join(a))
    return subprocess.run(["git"] + a, cwd=str(wt), capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=timeout,
                          stdin=subprocess.DEVNULL, env=_git_env())


def worktree_for(tid) -> Path:
    return WORKTREES / str(tid)


def _assert_worktree(wt: Path, tid: str) -> Path:
    """cwd 必须正好是 .worktrees/<tid>，且已存在、是 git 工作区。"""
    wt = Path(wt).resolve()
    if wt.parent != WORKTREES.resolve() or wt.name != str(tid):
        raise CodeExecError("worktree_path_invalid",
                            "只允许在 .worktrees/<tid> 内执行，实际 %s" % wt)
    if not wt.is_dir():
        raise CodeExecError("worktree_missing",
                            "worktree 不存在（本脚本不创建，由 devtask 建）：%s" % wt)
    if not (wt / ".git").exists():
        raise CodeExecError("worktree_not_git", "不是 git 工作区：%s" % wt)
    return wt


def _inside(wt: Path, rel: str) -> Path:
    """把相对路径解析成 worktree 内的绝对路径，并确保没跑出去。"""
    rel = str(rel or "").replace("\\", "/")
    fp = (wt / rel).resolve()
    if fp != wt and wt not in fp.parents:
        raise CodeExecError("path_escape", "路径逃出 worktree：%s" % rel)
    return fp


# ---------------- 新建文件能力（2026-11-30 t33）----------------
# 为什么需要：D-20261130-003（查 49d87d5c4 直改 master 来源）走 report 路径做不完 ——
# 模型没有工具环、跑不了 git 命令，只能交「我该怎么查」的计划。让它产出一个取证脚本
# （跑 git log --all）才做得完。但原来 file_missing 拒绝新建，这条路堵着。
#
# **风险比「改已有文件」高一档**：新路径没有既有内容兜底，配合 acceptance 的
# `python <脚本>` 白名单，等于「模型造一个脚本，系统立刻执行它」。所以：
#   · 逐单显式开关（卡片 allow_new_files，默认关，缺省即拒）；
#   · 8 条硬闸缺一条都不许落盘；白名单校验**不放宽**；不自动 mkdir。
CREATE_MAX_BYTES = 64 * 1024
CREATE_MIN_BYTES = 20        # 防「写了个空壳」；0 字节脚本会让 rc=0 变成假闭环
CREATE_ALLOWED_EXTS = {".py", ".ps1", ".sh", ".sql", ".md", ".json", ".yaml", ".yml",
                       ".txt", ".ts", ".js", ".html"}
CREATE_DENY_EXTS = {".exe", ".dll", ".bat", ".cmd", ".vbs", ".lnk", ".com", ".scr", ".msi"}


# ---------------- 新建文件的行尾归一（2026-11-30 t34）----------------
# t33 新建文件走 `write_bytes(new.encode())` 原样落盘：模型写 CRLF，而仓里
# `.gitattributes` 声明 `*.py text eol=lf` → pre-commit 的 wb-eol 直接拒单（整单失败）。
# 与 t19 同类坑，但那次是**改已有文件**（可按目标文件主行尾归一），新建文件没有可参照的
# 主行尾 —— 所以这里按 `.gitattributes` 的声明决定，不猜。
#
# 只作用于 create；普通 patch 仍走 t19 的「按目标文件主行尾」，一行不改。
ATTRS_FILE = ".gitattributes"
DEFAULT_CREATE_EOL = "\n"        # 未声明时默认 LF（Linux 语义，也最安全）


def _attr_lines(wt: Path) -> list:
    """读 worktree 根的 .gitattributes → [(pattern, eol|None, raw)]。

    匹配语义按 git 的常用子集：含 `/` 的模式对**全路径** fnmatch（去掉开头 `/` 的锚定语义
    仍按全路径处理），否则对**basename** fnmatch；后出现的规则覆盖先出现的（git 同义）。
    """
    fp = wt / ATTRS_FILE
    out = []
    try:
        text = fp.read_text(encoding="utf-8", errors="replace")
    except (OSError, UnicodeDecodeError):
        return out
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split()
        if len(parts) < 2:
            continue
        pattern, attrs = parts[0], parts[1:]
        eol = None
        for a in attrs:
            if a == "eol=lf":
                eol = "lf"
            elif a == "eol=crlf":
                eol = "crlf"
            elif a == "text" and eol is None:
                eol = "lf"      # `text` 不带 eol：git 语义是归一为 LF 存储
        out.append((pattern, eol, line))
    return out


def create_eol_for(wt: Path, rel: str) -> tuple:
    """→ (行尾字节, 依据说明)。未命中 → LF + 「默认」说明。"""
    rel = str(rel or "").replace("\\", "/").lstrip("./")
    base = rel.rsplit("/", 1)[-1]
    decided = None
    for pattern, eol, raw in _attr_lines(wt):
        pat = pattern.lstrip("/")
        hit = (fnmatch.fnmatch(rel, pat) if "/" in pat else fnmatch.fnmatch(base, pat))
        if hit:
            decided = (eol, raw)          # 后出现的覆盖先出现的
    if not decided or not decided[0]:
        return DEFAULT_CREATE_EOL.encode(), "默认 LF（.gitattributes 未声明 %s）" % rel
    eol_kind, raw = decided
    if eol_kind == "crlf":
        return b"\r\n", "依据 .gitattributes：%s" % raw
    return b"\n", "依据 .gitattributes：%s" % raw


def normalize_new_content(content: str, eol: bytes) -> tuple:
    """把内容统一成目标行尾 → (bytes, 是否发生了行尾变化)。"""
    lf = str(content or "").replace("\r\n", "\n").replace("\r", "\n")
    out = lf.replace("\n", "\r\n") if eol == b"\r\n" else lf
    return out.encode("utf-8"), (lf != str(content or ""))


def check_create(wt: Path, rel: str, content: str, allowed: list) -> dict:
    """新建文件的 8 条硬闸。任何一条不过 → CodeExecError（一个字节都不写）。"""
    f = str(rel or "").strip().replace("\\", "/")
    if not isinstance(content, str):
        raise CodeExecError("bad_patch", "create.new 必须是字符串")
    # t36：新建文件不许空/纯空白 —— 0 字节脚本会让「跑得通 rc=0」变成假闭环
    if not content.strip():
        raise CodeExecError("empty_content",
                            "create.new 为空（新建文件必须有内容）：%s" % f)
    # ① 白名单：与普通 patch **同一套**校验，不因新建而放宽
    _check_allowed(f, allowed)
    # ② 不出 worktree、不落禁区
    fp = _inside(wt, f)
    # ③ 必须不存在（已存在改用普通 patch）
    if fp.exists():
        raise CodeExecError("file_exists",
                            "文件已存在，请改用普通 patch（old/new）：%s" % f)
    # ④ 父目录必须已存在 —— 不自动 mkdir，防路径猜错造出一堆空目录
    if not fp.parent.is_dir():
        raise CodeExecError("parent_missing",
                            "父目录不存在（不会自动创建）：%s" % f)
    # ⑤ 扩展名白名单（可执行/脚本宿主类一律拒绝）
    ext = fp.suffix.lower()
    if ext in CREATE_DENY_EXTS or ext not in CREATE_ALLOWED_EXTS:
        raise CodeExecError("ext_not_allowed",
                            "不允许新建该扩展名 %r（允许：%s）"
                            % (ext or "(无)", " ".join(sorted(CREATE_ALLOWED_EXTS))))
    # ⑥ 内容必须是合法 UTF-8 文本，且不含 NUL
    try:
        data = content.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise CodeExecError("bad_content", "内容不是合法 UTF-8：%s" % exc)
    if b"\x00" in data:
        raise CodeExecError("bad_content", "内容含 NUL 字节，拒绝写入二进制")
    # ⑦ 归一后字节数的上下限（下限防「写了个空壳」）
    if len(data) < CREATE_MIN_BYTES:
        raise CodeExecError("create_too_small",
                            "新建文件归一行尾后只有 %d 字节（下限 %d）：%s"
                            % (len(data), CREATE_MIN_BYTES, f))
    if len(data) > CREATE_MAX_BYTES:
        raise CodeExecError("create_too_large",
                            "新建文件 %d 字节，超过上限 %d（拆单或缩小）"
                            % (len(data), CREATE_MAX_BYTES))
    eol, why = create_eol_for(wt, f)
    norm, changed = normalize_new_content(content, eol)
    return {"file": f, "bytes": len(norm), "raw_bytes": len(data), "path": fp,
            "eol": eol, "eol_why": why, "eol_changed": changed}


def _check_allowed(rel: str, allowed: list) -> None:
    """白名单硬闸：相对路径、不含 ..、不落禁区、必须落在 allowed_paths 内。"""
    raw = str(rel or "").strip()
    f = raw.replace("\\", "/")
    if not f:
        raise CodeExecError("bad_patch", "patch.file 为空")
    if os.path.isabs(f) or re.match(r"^[A-Za-z]:", f):
        raise CodeExecError("abs_path", "必须是相对路径：%s" % raw)
    if ".." in Path(f).parts:
        raise CodeExecError("path_escape", "路径里不许有 ..：%s" % raw)
    for pre in CODE_DENY_PREFIX:
        if f == pre.rstrip("/") or f.startswith(pre):
            raise CodeExecError("deny_path", "禁区路径：%s" % raw)
    for a in allowed:
        a = str(a or "").strip().replace("\\", "/").rstrip("/")
        if not a:
            continue
        if f == a or f.startswith(a + "/"):
            return
    raise CodeExecError("out_of_scope",
                        "%s 不在 allowed_paths %r 内" % (raw, list(allowed)))


CTX_FILE_MAX = 8 * 1024          # 单文件最多 8KB
CTX_TOTAL_MAX = 32 * 1024        # 合计最多 32KB
CTX_MAX_FILES = 20               # 目录展开上限（防一个 allowed_paths=仓库根把 prompt 撑爆）


def _iter_allowed_files(wt: Path, allowed: list):
    """把 allowed_paths 展开成「相对路径 + 绝对路径」，只收 worktree 内的普通文件。"""
    seen, out = set(), []
    for a in allowed:
        rel = str(a or "").strip().replace("\\", "/").rstrip("/")
        if not rel:
            continue
        try:
            p = _inside(wt, rel)
        except CodeExecError:
            continue
        if p.is_file():
            cand = [(rel, p)]
        elif p.is_dir():
            cand = []
            for f in sorted(p.rglob("*")):
                if len(cand) >= CTX_MAX_FILES:
                    break
                if f.is_file():
                    cand.append((f.relative_to(wt).as_posix(), f))
        else:
            continue
        for r, f in cand:
            key = str(f).lower()
            if key not in seen:
                seen.add(key)
                out.append((r, f))
    return out


def _file_context(wt: Path, allowed: list) -> tuple:
    """把白名单内文件的**内容**读进 prompt（2026-11-30 t20）。

    为什么：code_prompt 以前只给路径，模型看不到原文，`old` 只能靠 desc 里恰好写了原文
    才碰得中；desc 一换就必然 old_not_unique 或猜错。这是「B 只能碰巧成功」的根因。
    只读不写；单文件 8KB / 合计 32KB 上限；二进制（含 \\x00）跳过并标注。
    """
    blocks, notes, total = [], [], 0
    for rel, fp in _iter_allowed_files(wt, allowed):
        try:
            raw = fp.read_bytes()
        except Exception as exc:  # noqa: BLE001
            notes.append("%s：读取失败（%s）" % (rel, type(exc).__name__))
            continue
        if b"\x00" in raw:
            notes.append("%s：非文本跳过（含 \\x00，%d 字节）" % (rel, len(raw)))
            continue
        size = len(raw)
        data = raw[:CTX_FILE_MAX]
        truncated = size > CTX_FILE_MAX
        if total + len(data) > CTX_TOTAL_MAX:
            data = data[: max(0, CTX_TOTAL_MAX - total)]
            truncated = True
        total += len(data)
        text = data.decode("utf-8", errors="replace")
        block = "<<<FILE %s>>>\n%s%s\n<<<END>>>" % (
            rel, text,
            ("\n…（已截断，共 %d 字节）" % size) if truncated else "")
        blocks.append(block)
        if total >= CTX_TOTAL_MAX:
            notes.append("已达合计上限 %d 字节，后续文件不再嵌入" % CTX_TOTAL_MAX)
            break
    if not blocks and not notes:
        notes.append("白名单里没有可嵌入的文件（文件不存在或为空）")
    body = "\n\n".join(blocks)
    if notes:
        body += "\n\n（文件读取说明：%s）" % "；".join(notes)
    return body, notes


def create_hint(task) -> str:
    """给模型的能力边界提示（新建文件只在卡片显式开白时可用）。"""
    if task.get("allow_new_files"):
        return ('- 本单**允许新建**白名单内的文件：用 {"create":true,"file":"相对路径","new":"整个文件内容"} '
                '（不要给 old）；不要新建已存在的文件；单个新文件 ≤64KB；'
                '扩展名限 .py .ps1 .sh .sql .md .json .yaml .yml .txt .ts .js .html；'
                '父目录必须已存在。')
    return "- 只能修改**已存在**的文件，不得新建（本单未开 allow_new_files）。"


def code_prompt(tid, task, wt: Path, allowed: list) -> str:
    """结构化 patch 的 prompt。给事实、边界，以及**白名单文件的内容**。"""
    # t56：执行席只认 assignee / agent（缺则 UNKNOWN，不拿 owner 猜）
    agent, _ident_src = exec_identity(task)
    files, _notes = _file_context(wt, allowed)
    return (
        "你是数字军团成员 %s，正在执行代码工单 %s。\n"
        "worktree 根目录：%s\n"
        "允许修改的路径白名单（只能改这些）：%s\n"
        "工单要求：\n%s\n\n"
        "以下是白名单内文件的真实内容（只读参考，脚本不会拿它去提交）：\n"
        "%s\n\n"
        "输出格式（**只输出 JSON，不要解释，不要 markdown 代码围栏**）：\n"
        '{"patches":[{"file":"相对路径","old":"原文片段","new":"替换后"}],"summary":"一句话"}\n'
        "约束：\n"
        "- file 必须是相对 worktree 根的路径，不含 ..，必须落在白名单内；\n"
        "- **old 必须从上面 FILE 段里逐字复制**（连空格、缩进、标点都要一致），不许自己改写；\n"
        "%s\n"
        "- old 必须在目标文件里**唯一出现**（脚本按字面替换一次，出现 0 次或多次整单作废）；\n"
        "- 不要改 .git/、agent_platform/data/、.worktrees/；不要提议执行任何命令。"
    ) % (agent, tid, wt, list(allowed), task.get("desc", ""), files,
         create_hint(task))


def _model_call(agent, label, prompt):
    """模型调用接缝（测试替身注入点）。返回 (content, channel)。"""
    import agent_coder
    meta = agent_coder.chat_auto_meta(agent, {"label": label, "prompt": prompt})
    return (meta.content or ""), getattr(meta, "channel", "unknown")


def _dup_aware_hook(collector: list):
    """object_pairs_hook：收集重复 key（任意嵌套层级），供 parse_patch_json 拒绝歧义输出。"""
    def hook(pairs):
        keys = [k for k, _ in pairs]
        seen = set()
        for k in keys:
            if k in seen:
                collector.append(k)
            seen.add(k)
        return dict(pairs)
    return hook


def parse_patch_json(text: str):
    """→ (patches, summary)。格式不对一律 CodeExecError（不猜、不修补）。"""
    raw = (text or "").strip()
    if raw.startswith("```"):
        raw = re.sub(r"^```[a-zA-Z]*\s*", "", raw)
        raw = re.sub(r"\s*```$", "", raw).strip()
    dup_keys = []
    try:
        data = json.loads(raw, object_pairs_hook=_dup_aware_hook(dup_keys))
    except ValueError as exc:
        raise CodeExecError("bad_patch", "不是合法 JSON：%s" % exc)
    # 2026-11-30 t36（真实现场 D-20261130-007 attempt2）：模型吐出的 JSON 里同一个 key 出现
    # 两次 —— `"new":"<5123 字符完整脚本>","new":""`。`json.loads` 对重复 key **静默取最后
    # 一个**，于是 new 变成空串，落出一个 0 字节脚本，而验收跑空脚本 rc=0 → done。
    # 这里直接拒：不许"取第一个"也不许"取最长的"，那都是猜。
    if dup_keys:
        raise CodeExecError(
            "ambiguous_output",
            "JSON 含重复 key: %s（模型输出歧义，拒绝猜测取哪个）" % sorted(set(dup_keys)))
    if not isinstance(data, dict):
        raise CodeExecError("bad_patch", "顶层必须是对象")
    patches = data.get("patches")
    if not isinstance(patches, list) or not patches:
        # 2026-11-30 诸葛亮：把模型原始输出带进错误里。
        # 没有它，失败只剩一句「patches 必须是非空数组」，连模型到底返回了什么都查不到
        # ——第四轮灰度就卡在这，只能重跑一次才知道。
        raise CodeExecError("bad_patch",
                            "patches 必须是非空数组；模型原始输出(%d 字符): %r"
                            % (len(text or ""), (text or "")[:300]))
    out = []
    for i, p in enumerate(patches):
        if not isinstance(p, dict):
            raise CodeExecError("bad_patch", "patches[%d] 不是对象" % i)
        f, old, new = p.get("file"), p.get("old"), p.get("new")
        if not isinstance(f, str) or not f.strip():
            raise CodeExecError("bad_patch", "patches[%d].file 缺失" % i)
        if not isinstance(new, str):
            raise CodeExecError("bad_patch", "patches[%d].new 必须是字符串" % i)
        if p.get("create"):
            # create 形态：整文件内容写在 new 里，**不许再给 old**（两种语义混着写没法判）
            if isinstance(old, str) and old.strip():
                raise CodeExecError("bad_patch",
                                    "patches[%d] create=true 时不要给 old（语义冲突）" % i)
            out.append({"create": True, "file": f.strip(), "new": new})
            continue
        if not isinstance(old, str) or not old:
            raise CodeExecError("bad_patch", "patches[%d].old 必须是非空字符串" % i)
        out.append({"file": f.strip(), "old": old, "new": new})
    return out, str(data.get("summary") or "")


def _restore(wt: Path) -> None:
    """回到执行前状态：reset(仅索引) + checkout + clean -fd，不碰 reset --hard。

    2026-11-30 t19（灰度抓到）：原来的顺序是 checkout -- . && clean -fd，但此前已经
    `git add -A` 过 —— checkout 是「从**索引**恢复工作区」，索引里存的就是改过的版本，
    所以什么都没退（实测 commit 失败后 status 仍是 `M  probe_grayscale.py`，VALUE 还是 2）。
    先把索引重置回 HEAD（`reset HEAD -- .` 只动索引，不是 reset --hard，符合原纪律），
    再 checkout 才是真正的「回到 HEAD」，最后 clean 吃掉新增的未跟踪文件。
    """
    _git(wt, "reset", "-q", "HEAD", "--", ".")
    _git(wt, "checkout", "--", ".")
    _git(wt, "clean", "-fdq")


def apply_patches(wt: Path, patches: list, allowed: list,
                  allow_new_files: bool = False) -> list:
    """逐条落地（改已有 / 新建）。**先全量校验再一次写**；任何一条失败 → 整单回滚。"""
    plans = []
    for p in patches:                      # ③ 硬闸：任一条不合规，一个字节都不写
        if p.get("create"):
            if not allow_new_files:
                raise CodeExecError(
                    "create_not_allowed",
                    "该工单没有开 allow_new_files，不许新建文件：%s" % p["file"])
            plans.append(check_create(wt, p["file"], p["new"], allowed))
        else:
            _check_allowed(p["file"], allowed)
            plans.append(None)
    applied = []
    try:
        for p, plan in zip(patches, plans):
            if plan is not None:            # 新建分支
                fp = plan["path"]
                data, _ = normalize_new_content(p["new"], plan["eol"])
                fp.write_bytes(data)
                if plan["eol_changed"]:
                    print("[create] 行尾归一：CRLF→%s（%s）"
                          % ("CRLF" if plan["eol"] == b"\r\n" else "LF", plan["eol_why"]))
                else:
                    print("[create] 行尾：%s（%s）"
                          % ("CRLF" if plan["eol"] == b"\r\n" else "LF", plan["eol_why"]))
                print("[create] %s (+%d B)" % (plan["file"], len(data)))
                applied.append({"file": plan["file"], "created": True,
                                "bytes": len(data),
                                "eol": "crlf" if plan["eol"] == b"\r\n" else "lf"})
                continue
            fp = _inside(wt, p["file"])
            if not fp.is_file():
                raise CodeExecError("file_missing", "目标文件不存在：%s" % p["file"])
            # 2026-11-30 t19（灰度抓到）：以前用 fp.read_text/write_text 走文本模式，
            # Windows 上 write_text 会把 `\n` 转成 `\r\n` —— 落地后整文件变 CRLF，
            # 仓里 `*.py text eol=lf` 的 pre-commit 钩子直接拒单，等于所有 .py 代码单
            # 100% 失败（实测 probe 文件 CRLF=6 / 裸LF=0）。
            # 现在按**字节**替换：未触及的行 EOL 一个字节都不动。
            raw = fp.read_bytes()
            old_b, new_b = _patch_bytes(raw, p["old"], p["new"], p["file"])
            if raw.count(old_b) != 1:      # ④ old 必须唯一（按目标行尾口径计）
                raise CodeExecError(
                    "old_not_unique", "%s 里 old 出现 %d 次（必须恰好 1 次）"
                    % (p["file"], raw.count(old_b)))
            fp.write_bytes(raw.replace(old_b, new_b, 1))
            entry = {"file": p["file"], "old_chars": len(p["old"]),
                     "new_chars": len(p["new"])}
            if p["new"] == "":
                entry["deleted"] = True      # t36：new 为空 = 删除意图，显式标出来
            applied.append(entry)
    except Exception:                      # ⑥ 任何失败都复原
        _restore(wt)
        raise
    return applied


def _dominant_eol(raw: bytes) -> bytes:
    """目标文件的主行尾：CRLF 多就是 CRLF，否则 LF（保持文件原样，不强写 LF）。"""
    crlf = raw.count(b"\r\n")
    lf = raw.count(b"\n") - crlf
    return b"\r\n" if crlf > lf else b"\n"


def _patch_bytes(raw: bytes, old: str, new: str, name: str = "") -> tuple:
    """把 patch 的 old/new（文本）落到字节层：行尾按**目标文件**的主行尾归一。

    模型给的片段通常用 `\\n`，而目标文件可能是 CRLF（仓里确有 eol=crlf 的例外）。
    两种行尾各试一次，只有「恰好一种在文件里唯一命中」才接受 —— 两种都命中或都不命中
    都按歧义/未命中报错，不猜。
    """
    eol = _dominant_eol(raw)
    variants = {}                      # 字节 → 该字节写法对应的行尾
    for e in (b"\r\n", b"\n"):
        ob = old.replace("\r\n", "\n").replace("\r", "\n").replace("\n", e.decode()).encode("utf-8")
        variants.setdefault(ob, e)     # 单行片段两种写法字节相同，去重（否则永远「歧义」）
    hits = [(e, ob, raw.count(ob)) for ob, e in variants.items()]
    uniq = [(e, ob) for e, ob, c in hits if c == 1]
    if len(uniq) != 1:
        raise CodeExecError(
            "old_not_unique",
            "%s 里 old 出现 %s（必须恰好 1 次，不猜改哪一处）"
            % (name or "?", "；".join(
                "%s×%d" % (e.decode().replace("\r", "\\r").replace("\n", "\\n"), c)
                for e, _ob, c in hits)))
    e, old_b = uniq[0]
    new_b = new.replace("\r\n", "\n").replace("\r", "\n").replace("\n", e.decode()).encode("utf-8")
    return old_b, new_b


def _commit(wt: Path, tid: str, agent: str, summary: str) -> str:
    add = _git(wt, "add", "-A")
    if add.returncode != 0:
        raise CodeExecError("git_add_failed", (add.stderr or "")[:200])
    # 2026-11-30 诸葛亮：必须带 Seat: trailer。仓里 .git/hooks/commit-msg 要求提交署名
    # （ENTRY.md §1.2），worktree 的 user.name 是 t，不满足它的 author fallback，
    # 所以没有 trailer 就被拒。第一/二轮灰度都栽在这里，而 commit_failed 的 detail
    # 只留 200 字符（全是 pre-commit 输出），看不到 commit-msg 的那段。
    msg = ("feat(legion): %s\n\n工单 %s｜产出席位 %s｜summary: %s\n\nSeat: %s"
           % (summary or tid, tid, agent, summary or "-", agent))
    c = _git(wt, "commit", "-m", msg)
    if c.returncode != 0:
        _restore(wt)
        raise CodeExecError("commit_failed", (c.stdout or c.stderr or "")[:800])
    return _git(wt, "rev-parse", "--short", "HEAD").stdout.strip()


# ---------------- acceptance 命令白名单（2026-11-30 t17）----------------
# 为什么：validate_code_output 曾经用 shell=True 直接跑工单里的 acceptance 字符串，
# 等于「工单写得出来什么命令，机器就在 worktree 里自动跑什么命令」。这不是理论风险：
# 这条路径一夜跑几十张单，没人逐张看命令。
# 现在两条一起收：① 先过命令白名单（首词），② 再过 shell 元字符闸，③ 用
# shlex.split + shell=False 执行（元字符天然失效，比黑名单可靠）。
# 白名单可用环境变量 LEGION_ACCEPTANCE_ALLOW 覆盖（逗号/冒号分隔），
# **空值不放宽**（回落默认组）——绝不出现「配空了等于全放开」。
ACCEPTANCE_ALLOW_DEFAULT = ("python", "python3", "py", "pytest", "node", "npm", "npx", "git")
ACCEPTANCE_ALLOW_ENV = "LEGION_ACCEPTANCE_ALLOW"
ACCEPTANCE_SHELL_META = ("|", ">", "<", "&", ";", "`", "$(", "\n", "\r")
GIT_READONLY_SUB = {"diff", "status", "log", "rev-parse", "show", "ls-files"}
# `python -c "<任意代码>"` 不含任何 shell 元字符，却能跑任意 Python —— 白名单只拦
# 「可执行文件是谁」，拦不住「把代码当参数」。所以对 python/py 再加两条：
#   · 不许 -c / 裸 -（内联代码、从 stdin 读代码）
#   · -m 只认测试/编译这几类模块（挡掉 `-m pip install`、`-m http.server` 之类）
PY_MODULE_ALLOW = {"pytest", "py_compile", "unittest", "compileall", "sysconfig"}
# 解释器的合法别名：本机同时存在 python.exe / pythonw.exe / python_console.exe /
# python3.11.exe，工单里写 %s（sys.executable）时会带出这些名字。归一后再查白名单，
# 否则「同一台机器换个子系统解释器」就会被判成白名单外（实测 pre-commit 钩子里
# sys.executable 就是 bin\python_console.exe）。
PY_PROG_ALIASES = {"python", "python3", "pythonw", "python_console", "python_d", "py"}


def acceptance_allowlist() -> tuple:
    raw = os.environ.get(ACCEPTANCE_ALLOW_ENV)
    if raw is None:
        return ACCEPTANCE_ALLOW_DEFAULT
    items = tuple(x.strip().lower() for x in re.split(r"[,:;]", raw) if x.strip())
    return items or ACCEPTANCE_ALLOW_DEFAULT


def _norm_prog(name: str) -> str:
    """可执行文件名的归一：去目录、去 .exe、去版本号，解释器别名统一成 python。"""
    p = os.path.basename(str(name or "").replace("\\", "/")).lower()
    if p.endswith(".exe"):
        p = p[:-4]
    if p in PY_PROG_ALIASES:
        return "python" if p != "py" else "py"
    if re.match(r"^python\d+(\.\d+)?$", p):      # python3.11 / python38
        return "python"
    return p


def _tokenize(cmd: str) -> list:
    """按「引号 + 空白」拆词（Windows 习惯：双引号可包住含空格的路径）。

    不用 shlex：posix 模式会把 `\\` 当转义符，`C:\\Program Files\\...` 既被吃反斜杠、
    又被空格切碎（实测首词变成 'C:/Program' → 归一成 'program' → 误判出白名单）。
    """
    tokens, cur, quote, has = [], [], None, False
    for ch in cmd:
        if quote:
            if ch == quote:
                quote = None
            else:
                cur.append(ch)
        elif ch in ('"', "'"):
            quote = ch
            has = True
        elif ch.isspace():
            if has:
                tokens.append("".join(cur))
                cur, has = [], False
        else:
            cur.append(ch)
            has = True
    if has:
        tokens.append("".join(cur))
    return tokens


def _looks_like_path(tok: str) -> bool:
    """判断首词像不像「路径」而不是「命令名」（盘符/UNC/根斜杠/含分隔符）。"""
    t = str(tok or "")
    return bool(re.match(r"^([A-Za-z]:[\\/]|\\\\|/)", t)) or ("\\" in t) or ("/" in t)


def split_acceptance(raw) -> list:
    """按 Windows 规则拆 argv：含空格的绝对路径必须合成**一个** token。

    规则：
      1) 引号包住的片段天然是一个 token（`"C:\\Program Files\\x.exe" -m pytest`）；
      2) 没引号时对**首词**做贪心重组：从第一段开始逐段向后拼接，拼到
         `os.path.isfile(候选)` 命中就取它做首 token —— 这是「路径里有空格」的正解；
      3) 全都拼不出存在的文件 → 原样返回首段（下游会报「首词不是可执行文件」/不在白名单，
         保持既有拒绝行为，不因为猜不出就放行）。
    """
    cmd = str(raw or "").strip()
    if not cmd:
        return []
    toks = _tokenize(cmd)
    if not toks:
        return []
    head = toks[0]
    if _looks_like_path(head) and not os.path.isfile(head):
        for k in range(2, len(toks) + 1):
            cand = " ".join(toks[:k])
            if os.path.isfile(cand):
                return [cand] + toks[k:]
    return toks


def check_acceptance(cmd, task=None):
    """→ (ok, reason)。白名单是「单条命令」，不是管道/表达式。

    显式开关：task["allow_custom_acceptance"]=True（建单 --allow-custom-acceptance）
    才放行任意命令，并在执行处打印显著提示；默认不给。
    """
    task = task or {}
    raw = str(cmd or "").strip()
    if not raw:
        return False, "acceptance 为空"
    if task.get("allow_custom_acceptance"):
        return True, "本单使用自定义命令（显式开关）"
    for m in ACCEPTANCE_SHELL_META:
        if m in raw:
            return False, "含 shell 元字符 %r（白名单只收单条命令）" % m
    try:
        argv = split_acceptance(raw)
    except ValueError as exc:
        return False, "命令无法解析（%s）" % exc
    if not argv:
        return False, "acceptance 为空"
    # 首词像路径但文件不存在 → 报真原因（不是「不在白名单」那种误导信息）
    if _looks_like_path(argv[0]) and not os.path.isfile(argv[0]):
        return False, ("首词不是可执行文件（%s 不存在；含空格的路径请用双引号包住）"
                       % str(argv[0])[:80])
    prog = _norm_prog(argv[0])
    allow = acceptance_allowlist()
    if prog not in allow:
        return False, "首词 %r 不在白名单 %s" % (prog, ",".join(allow))
    if prog == "git":
        sub = next((a for a in argv[1:] if not str(a).startswith("-")), "")
        if str(sub).lower() not in GIT_READONLY_SUB:
            return False, "git 子命令 %r 不在只读白名单 %s" % (
                sub, ",".join(sorted(GIT_READONLY_SUB)))
    if prog in ("python", "python3", "py"):
        rest = [str(a) for a in argv[1:]]
        if "-c" in rest or "-" in rest:
            return False, "python -c / - 是内联代码执行（绕开白名单），不接受"
        if "-m" in rest:
            i = rest.index("-m")
            mod = rest[i + 1] if i + 1 < len(rest) else ""
            if mod.lower() not in PY_MODULE_ALLOW:
                return False, "python -m %r 不在允许模块 %s" % (
                    mod, ",".join(sorted(PY_MODULE_ALLOW)))
    return True, ""


def validate_code_output(task, result):
    """code 单的验收（**替换**文本判据，绝不叠加）：
       ① worktree 内 HEAD~1..HEAD 真有文件改动
       ② 若有 acceptance 命令（字符串），在 worktree 内跑，rc 必须为 0
    """
    wt_raw = result.get("worktree") or ""
    wt = Path(wt_raw)
    findings = []
    if not wt_raw or not wt.is_dir():
        return False, ["结果里没有可用的 worktree 路径（未执行代码路径？）"]
    st = _git(wt, "diff", "--stat", "HEAD~1", "HEAD")
    if st.returncode != 0 or not (st.stdout or "").strip():
        findings.append("HEAD~1..HEAD 没有任何文件改动（代码单不许以文字产出结项）")
    acc = task.get("acceptance")
    if isinstance(acc, str) and acc.strip():
        # 2026-11-30 t17：acceptance 以前是 shell=True 直接跑 —— 「工单里写得出来什么
        # 命令，就在 worktree 里跑什么命令」，而这条路径是自动执行的（一晚上几十张单，
        # 没人逐张看命令）。现在：先过命令白名单，再 shlex.split + shell=False。
        ok, why = check_acceptance(acc, task)
        if not ok:
            findings.append("acceptance 命令不在白名单: %s（%s）" % (acc.strip()[:60], why))
            return False, findings          # 不执行、不跑，整单不通过
        if task.get("allow_custom_acceptance"):
            print("[legion] 注意：本单使用自定义 acceptance 命令（--allow-custom-acceptance）：%s"
                  % acc.strip()[:120])
        try:
            argv = split_acceptance(acc)
            ra = subprocess.run(argv, shell=False, cwd=str(wt), capture_output=True, text=True,
                                encoding="utf-8", errors="replace", timeout=600,
                                stdin=subprocess.DEVNULL, env=_git_env())
            if ra.returncode != 0:
                findings.append("acceptance rc=%d: %s"
                                % (ra.returncode, ((ra.stdout or "") + (ra.stderr or ""))[:200]))
            # 2026-11-30 t36（真实现场 007）：新建的脚本是 0 字节 → `python <空文件>` rc=0
            # → 验收"通过"。空脚本什么都没证明。所以：本单若新建了文件、且 acceptance 就在跑
            # 它，则要求 stdout 非空（启发式；卡上 allow_silent_script 可关）。
            created = [str(x).replace("\\", "/") for x in (result.get("created") or [])]
            if (ra.returncode == 0 and created
                    and not task.get("allow_silent_script")):
                acc_norm = acc.replace("\\", "/")
                hits = [c for c in created if c in acc_norm]
                if hits and not (ra.stdout or "").strip():
                    findings.append(
                        "验收命令对新建脚本无输出（%s）：空/哑脚本跑起来 rc=0，但没有任何结论"
                        "（要静默脚本请显式 allow_silent_script）" % hits[0])
        except Exception as exc:  # noqa: BLE001
            findings.append("acceptance 执行异常：%s" % exc)
    return (not findings), findings


CODE_MAX_ATTEMPTS = 3
# 只有「换个说法/再想一次就可能对」的失败才重试。策略拒绝不重试：重试无意义，
# 而且如果是攻击，重试等于给它三次机会。
# t36：ambiguous_output（模型自己吐了重复 key）属于「再想一次就可能对」，可重试。
# 策略拒绝类（out_of_scope/deny_path/...）仍不在这里。
CODE_RETRYABLE = {"bad_patch", "old_not_unique", "empty_output", "ambiguous_output"}


def _attempt_log_path(tid, attempt: int) -> Path:
    safe = re.sub(r"[^A-Za-z0-9_.-]", "_", str(tid))
    return OUT / ("%s.attempt%d.txt" % (safe, attempt))


def _dump_attempt(tid, attempt: int, content: str, channel: str, err: str = "") -> Path:
    """每次尝试的**原始输出**落盘：灰度里没有它，就只剩一句「解析失败」。"""
    path = _attempt_log_path(tid, attempt)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            "# 工单 %s 第 %d 次尝试原始输出\n- channel: %s\n- 字符数: %d\n- 解析/执行错误: %s\n\n%s\n"
            % (tid, attempt, channel or "?", len(content or ""), err or "（无）", content or ""),
            encoding="utf-8")
    except Exception:  # noqa: BLE001  日志失败不许影响主流程
        pass
    return path


def execute_code_one(tid, task, dry_run=False):
    """code 路径：定位 worktree → 读文件进 prompt → 模型出 patch → 校验 → 落地 → commit。

    失败重试（最多 CODE_MAX_ATTEMPTS 次）：只对 CODE_RETRYABLE 里的错误重试，
    每次把上次失败原因写回 prompt，并把原始输出落盘。
    """
    # t56：执行席只认 assignee / agent（缺则 UNKNOWN，不拿 owner 猜）
    agent, _ident_src = exec_identity(task)
    wt = _assert_worktree(worktree_for(tid), tid)      # ① 不存在就 fail，不创建
    allowed = task.get("allowed_paths") or []
    if not isinstance(allowed, (list, tuple)) or not [a for a in allowed if str(a).strip()]:
        raise CodeExecError("no_allowed_paths",      # ③ 白名单为空 → 拒绝，不猜
                            "工单没有声明 allowed_paths —— 拒绝执行代码路径")
    base_prompt = code_prompt(tid, task, wt, allowed)
    if dry_run:
        return {"ok": True, "dry_run": True, "agent": agent, "kind": "code",
                "produced": "code-diff", "worktree": str(wt),
                "prompt_chars": len(base_prompt)}

    last_err, last_path = None, None
    for attempt in range(1, CODE_MAX_ATTEMPTS + 1):
        prompt = base_prompt
        if last_err is not None:
            prompt = ("%s\n\n上次尝试失败：%s。请严格只输出 JSON，且 old 必须从 FILE 段逐字复制。"
                      % (base_prompt, str(last_err.detail or last_err)[:300]))
        content, channel = _model_call(agent, "worker:%s" % tid, prompt)
        try:
            if not content.strip():
                raise CodeExecError("empty_output", "模型返回空产出")
            patches, summary = parse_patch_json(content)
            applied = apply_patches(wt, patches, allowed,       # ③④⑥
                                    allow_new_files=bool(task.get("allow_new_files")))
            commit = _commit(wt, tid, agent, summary)          # ⑤
        except CodeExecError as exc:
            last_path = _dump_attempt(tid, attempt, content, channel, str(exc))
            if exc.code not in CODE_RETRYABLE:
                raise                                          # 策略拒绝：一次就停
            last_err = exc
            continue
        _dump_attempt(tid, attempt, content, channel, "")
        created = [a["file"] for a in applied if a.get("created")]
        return {"ok": True, "agent": agent, "kind": "code", "produced": "code-diff",
                "created": created, "worktree": str(wt),
                "channel": channel, "patches": applied, "summary": summary,
                "commit": commit, "attempts": attempt, "prompt_chars": len(base_prompt),
                "attempt_log": str(_attempt_log_path(tid, attempt)),
                "diff_stat": _git(wt, "diff", "--stat", "HEAD~1", "HEAD").stdout.strip(),
                "trace_id": task.get("trace_id")}

    raise CodeExecError(last_err.code if last_err else "bad_patch",
                        "共尝试 %d 次，最后一次原始输出见 %s；最后错误：%s"
                        % (CODE_MAX_ATTEMPTS, last_path,
                           str((last_err or {}).detail if isinstance(last_err, CodeExecError) else last_err)[:300]))


def execute_one(tid, task, dry_run=False):
    """按交付物类型分流：report=文本产出（原路径）；code=模型出 patch + 脚本落地。"""
    # t56：执行席只认 assignee / agent（缺则 UNKNOWN，不拿 owner 猜）
    agent, _ident_src = exec_identity(task)
    heartbeat(agent, "worker_claimed", "%s 已接单" % tid, {"tid": tid})
    if deliverable_kind(task) == "code":
        return execute_code_one(tid, task, dry_run=dry_run)
    if dry_run:
        return {"ok": True, "dry_run": True, "agent": agent, "prompt_chars": len(_prompt(tid, task))}
    content, channel = _model_call(agent, "worker:%s" % tid, _prompt(tid, task))
    if not content.strip():
        raise RuntimeError("模型返回空产出")
    OUT.mkdir(parents=True, exist_ok=True)
    safe = re.sub(r"[^A-Za-z0-9_.-]", "_", tid)
    path = OUT / (safe + ".md")
    path.write_text(
        "# 工单产出：%s\n\n- 执行成员：%s\n- 实际通道：%s\n- 生成时间：%s\n\n%s\n"
        % (tid, agent, channel, _now(), content.strip()), encoding="utf-8")
    return {"ok": True, "agent": agent, "kind": "report", "produced": "md-only",
            "output": str(path),
            "output_ref": _output_ref(path), "channel": channel,
            "chars": len(content), "trace_id": task.get("trace_id")}


def run_once(dry_run=False):
    tasks = load_tasks()
    # t21：历史误标单（code_worker=true 但没 allowed_paths）不会被领，但每天要报一行数量，
    # 否则「明明有单却没人干」永远查不出来。不改数据，只提示。
    audit = audit_kinds(tasks)
    if audit["code_worker_without_allowed_paths"]:
        print("[warn] 有 %d 张 code_worker=true 但 allowed_paths 为空（不会被认领）：%s"
              % (len(audit["code_worker_without_allowed_paths"]),
                 ", ".join(audit["code_worker_without_allowed_paths"][:10])))
    tid, task = _claim_one(tasks)
    if not tid:
        return {"ok": True, "claimed": False, "message": "没有待执行的 Legion Worker 工单"}
    save_tasks(tasks)
    try:
        result = execute_one(tid, task, dry_run=dry_run)
        tasks = load_tasks()
        current = tasks.get(tid, task)
        if dry_run:
            current["execution_status"] = "queued"
            current.pop("claim_lease", None)
            current.pop("claim_token", None)
            current.pop("claimed_at", None)
            current.pop("lease_until", None)
        else:
            passed, findings = validate_output(current, result)
            current["output"] = result.get("output")
            current["output_ref"] = result.get("output_ref")
            current["output_meta"] = {k: v for k, v in result.items() if k not in ("output", "output_ref")}
            # 2026-11-30 t29：产出类型必须落成**任务记录顶层字段**。
            # 之前只有 output 指向一份 md，账本上「写了文档」和「改好了代码」长得一模一样
            # —— D-20261130-002 就是这么假闭环的（md 7161B，worktree HEAD 未变、脏文件 0）。
            current["produced"] = (result.get("produced")
                                   or ("code-diff" if deliverable_kind(current) == "code"
                                       else "md-only"))
            current["acceptance_result"] = {"passed": passed, "findings": findings, "checked_at": _now()}
            # t30：无硬证据不是「跑挂了」，也不是「做完了」—— 停在 needs_evidence 等人看。
            # 标 failed 会让人以为模型/环境出问题；标 done 就是今天那个假闭环。
            needs_evidence = any(str(f).startswith("needs_evidence") for f in findings)
            incomplete = any(str(f).startswith("needs_evidence_incomplete:") for f in findings)
            if passed:
                current["execution_status"] = "done"
                current["status"] = "done"
            elif needs_evidence:
                current["produced"] = ("md-only-incomplete" if incomplete
                                       else "md-only-unverified")
                current["execution_status"] = "needs_evidence"
                current["status"] = "review"
                current["needs_evidence"] = True
                current["findings"] = [
                    str(f).replace("needs_evidence_incomplete:", "", 1)
                           .replace("needs_evidence:", "", 1) for f in findings]
                current["incomplete_hit"] = result.get("incomplete_hit") or ""
                heartbeat(current.get("agent", "A0A"), "worker_needs_evidence",
                          "%s 报告产出无硬证据，待人核" % tid,
                          {"tid": tid, "findings": current["findings"]})
            else:
                current["execution_status"] = "review"
                current["status"] = "review"
                current.update(_failure_record("acceptance_failed", "; ".join(findings)))
            current["execution_finished"] = _now()
        current["updated"] = _now()
        tasks[tid] = current
        save_tasks(tasks)
        heartbeat(current.get("agent", "A0A"), "worker_finished", "%s 产出完成" % tid,
                   {"tid": tid, "trace_id": current.get("trace_id"),
                    "execution_status": current["execution_status"],
                    "accepted": current.get("acceptance_result", {}).get("passed")})
        return {"ok": True, "tid": tid, "result": result, "status": current["execution_status"]}
    except Exception as exc:
        tasks = load_tasks()
        current = tasks.get(tid, task)
        code, detail = _failure(exc)
        status = _retry_status(current, code)
        current.update(_failure_record(code, detail))
        current["execution_error"] = "%s: %s" % (type(exc).__name__, detail)
        current["execution_status"] = status
        current["status"] = "review" if status == "failed" else current.get("status", "doing")
        current["execution_finished"] = _now()
        current["updated"] = _now()
        current.pop("claim_lease", None)
        current.pop("claim_token", None)
        current.pop("claimed_at", None)
        current.pop("lease_until", None)
        if status == "retry":
            current["next_retry_at"] = _now()
        tasks[tid] = current
        save_tasks(tasks)
        heartbeat(current.get("agent", "A0A"), "worker_failed", "%s 执行失败" % tid,
                   {"tid": tid, "trace_id": current.get("trace_id"),
                    "failure_code": code, "error": current["execution_error"],
                    "execution_status": status})
        return {"ok": False, "tid": tid, "error": current["execution_error"],
                "failure_code": code, "status": status}


def main():
    ap = argparse.ArgumentParser(description="数字军团 Agent Worker")
    ap.add_argument("--once", action="store_true", help="只执行一单")
    ap.add_argument("--loop", action="store_true", help="持续轮询")
    ap.add_argument("--interval", type=int, default=30)
    ap.add_argument("--dry-run", action="store_true", help="只验证接单和提示词，不调用模型")
    ap.add_argument("--audit-kinds", action="store_true",
                    help="只读体检：列出 code_worker=true 但 allowed_paths 为空（以及同时带两个标记）的单")
    args = ap.parse_args()
    if args.audit_kinds:
        # 只读：不领单、不写 tasks.json。历史误标单由人决定怎么处置（t21 不批量改数据）。
        a = audit_kinds(load_tasks())
        print(json.dumps(a, ensure_ascii=False, indent=1))
        print("疑似误标（code_worker 但无 allowed_paths）%d 张 → 这些单不会被 worker 认领"
              % len(a["code_worker_without_allowed_paths"]))
        return 0
    if not args.once and not args.loop:
        args.once = True
    while True:
        print(json.dumps(run_once(args.dry_run), ensure_ascii=False))
        if not args.loop:
            return 0
        time.sleep(max(5, args.interval))


if __name__ == "__main__":
    raise SystemExit(main())
