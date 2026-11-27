# -*- coding: utf-8 -*-
"""bridge_inbox/prod_dispatch.py —— 生产派单器：把 inbox 待办卡接到 kanban（闭环 ①②）。

背景（AI1 军师 2026-11-27 发现）：系统「③派单 ④执行 ⑤验收 ⑥归档」都在，
缺最前两步「①发现该干什么 ②判断派给谁」。零件都在，本工具是那一根线：
  扫 bridge_inbox/inbox/lg-*.json → 按 target 映射 profile → 查席位可用性 →
  hermes kanban create 建卡派单 → 原卡留 inbox 等回执 → 回执回写 processed/。

三条命令（默认 dry-run，什么也不写）::

    python prod_dispatch.py                          # dry-run：只打印将派/将回写清单
    python prod_dispatch.py --dry-run --limit 5      # dry-run 并显示 limit 生效位
    python prod_dispatch.py --apply --limit 5        # 真派：本轮最多建 5 张 kanban 卡
    python prod_dispatch.py --receipt                # 回执回写：done→processed，failed→escalated
    python prod_dispatch.py --apply --receipt        # 派单 + 回执一轮同跑

与 osleg_consumer.py 的边界（硬约束 1）
---------------------------------------
osleg_consumer 是**测试态消费者**（ELIGIBLE_SOURCES={"e2e","synthetic","probe"}，
--run 前硬闸拒绝真实 bridge_inbox）。本工具是**生产派单方**，两个方向相反：
它把真实 inbox 卡**派出去**（写 kanban），不消费卡片内容；**不改 osleg_consumer
一行**，也不扩它的白名单（扩了会一次性推出 211 张卡，禁）。

派单语义（①）
-------------
- 读 ``inbox/lg-*.json``，过滤：``state=inbox`` 且 ``payload.target`` 有值 且
  ``kind ∈ {task_request, question}`` 且龄期 ≥ 阈值（默认 24h，--min-age-hours 可调）。
- target 席位 → profile 映射：A0→tianfeng，其余默认小写（d1/data1/arch1/…）。
- 派单前查席位可用性（硬约束 4）：profile 目录存在 且 config.yaml 存在 且
  .env 非空 且 model 块非空（model.default 有值）。不满足 → 卡打 ``no_seat``
  标、不派（编制决策报 A0，不是派单器的事）。
- ``hermes kanban create --assignee <profile> --workspace dir:<repo>
  --idempotency-key pd-<卡id> --created-by prod_dispatch``。
- 成功 → 原卡留 inbox，写 ``dispatched_to=<task_id>`` / ``dispatch_status=dispatched``。
- ``--limit N``：本轮**实际派单**不超过 N 张（no_seat/已派不占名额，首上线按 5 放量）。
- 幂等（验收 #4）：已派卡（有 dispatched_to）跳过；即便标记丢失，kanban 侧
  idempotency_key 命中也只会返回原 task_id，不建重卡。

回执回写（②）
-------------
- 扫 inbox 中已派出的卡（有 dispatched_to），逐个 ``hermes kanban show <id> --json``：
  * status=done → 卡移入 processed/（走 inbox_gateway.consume 原子迁移，幂等首次
    获胜），并写 ``outcome=answered`` 与 ``task_id``（硬约束 3：只移动、不删除，
    processed/ 438 张同格式先例）。
  * status=blocked 或末次 run outcome ∈ {failed, timed_out} → 卡打 ``escalated``
    标，并向上一级（profile config.yaml 的 reports_to，缺省 A0）投一张
    kind=feedback 通知卡（notify_only，kind 不在自动派发词表内，不会二次升级循环）。
  * 其余状态（running/ready/todo/review/scheduled/triage）→ 在途，不动。

纪律
----
- dry-run 零写：不建目录、不落临时文件、不调 kanban、不碰 inbox_gateway。
- 所有卡片改写走 tmp+os.replace 原子写（与 inbox_gateway 同风格）。
- 历史真单（osleg_consumer.PROTECTED_MSG_IDS）永不自动派发。
- 失败关闭：hermes 不可用 / 输出不可解析 → 记 failed，不伪装成功，留待下轮。

退出码：0=无失败（含无事可做）；1=存在失败条目；2=配置错误（hermes 找不到等）。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

__all__ = ["main", "dispatch_pass", "receipt_pass", "plan"]

_PLATFORM = Path(__file__).resolve().parents[1]  # agent_platform/
if str(_PLATFORM) not in sys.path:
    sys.path.insert(0, str(_PLATFORM))

from gateway import inbox_gateway  # noqa: E402  （真实回执迁移走 gateway 既有语义，不新造）
from gateway import osleg_consumer  # noqa: E402  （只读借用 PROTECTED_MSG_IDS 真源）

# ---------------------------------------------------------------- 常量
# 自动派发 kind 词表（body 题面：task_request / question；feedback 是回执通知用的，不派）。
ELIGIBLE_KINDS = ("task_request", "question")

# 席位 → profile 映射。默认规则=席位名小写；特殊席位显式覆盖。
SEAT_PROFILE_OVERRIDES = {
    "A0": "tianfeng",  # 田丰是 A0 的运行载体（2026-11-16 起）
}

# 失败升级判定：任务被 block（熔断）或末次 run 结果属终态失败。
# rate_limited / interrupted 属「重新排队」，不算终态，不升级。
FAILED_RUN_OUTCOMES = frozenset({"failed", "timed_out"})

_CARD_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")

DEFAULT_MIN_AGE_HOURS = 24.0
DEFAULT_WORKSPACE = "dir:C:/项目/老田的AI助手"  # 题面硬约束 5：scratch 实测 spawn 后失败
CREATED_BY = "prod_dispatch"
ESCALATION_SOURCE = "prod_dispatch"
ESC_PAYLOAD_SCHEMA = "hq/escalation/v1"

_PROFILES_DIR_OVERRIDE = "PROD_DISPATCH_PROFILES_DIR"
_STORE_ROOT_OVERRIDE = "PROD_DISPATCH_STORE_ROOT"
_HERMES_BIN_OVERRIDE = "PROD_DISPATCH_HERMES_BIN"


class ConfigError(RuntimeError):
    """配置/环境错误：hermes 找不到、路径非法等。退出码 2。"""


def _now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime())


# ---------------------------------------------------------------- 路径解析
def _profiles_dir() -> Path:
    override = os.environ.get(_PROFILES_DIR_OVERRIDE)
    if override:
        p = Path(override).expanduser()
        if not p.is_dir():
            raise ConfigError(f"PROFILES_DIR 非法（不存在）：%s" % p)
        return p
    p = Path.home() / ".hermes" / "profiles"
    if not p.is_dir():
        raise ConfigError(f"profiles 目录不存在：{p}（可用 {_PROFILES_DIR_OVERRIDE} 指定）")
    return p


def _store_root() -> Path:
    override = os.environ.get(_STORE_ROOT_OVERRIDE)
    if override:
        p = Path(override).expanduser()
        if not p.is_dir():
            raise ConfigError(f"store root 非法（不存在）：%s" % p)
        return p
    p = _PLATFORM / "bridge_inbox"
    if not p.is_dir():
        raise ConfigError(f"bridge_inbox 目录不存在：{p}")
    return p


def _hermes_bin() -> list[str]:
    """解析 hermes 可执行命令（返回 argv[0] 片段列表）。

    顺序：PROD_DISPATCH_HERMES_BIN（可含参数，如 "python fake_hermes.py"，
    测试注入用）→ PATH 上的 hermes → 本机默认安装位置。
    """
    override = os.environ.get(_HERMES_BIN_OVERRIDE)
    if override:
        parts = shlex.split(override)
        if not parts:
            raise ConfigError(f"{_HERMES_BIN_OVERRIDE} 为空")
        return parts
    for cand in (shutil.which("hermes"), shutil.which("hermes.exe")):
        if cand:
            return [cand]
    for cand in (
        Path.home() / ".hermes" / "hermes-agent" / ".hermes" / "bin" / "hermes.EXE",
        Path.home() / ".hermes" / "hermes-agent" / ".hermes" / "bin" / "hermes.exe",
    ):
        if cand.is_file():
            return [str(cand)]
    raise ConfigError("hermes 可执行文件找不到（PATH 与默认安装位置均无）")


# ---------------------------------------------------------------- 小工具
def _atomic_write_json(path: Path, record: dict) -> None:
    """tmp + os.replace 原子落盘（与 inbox_gateway._atomic_write 同款）。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(".%s.tmp-%s" % (path.name, uuid.uuid4().hex[:8]))
    try:
        tmp.write_text(
            json.dumps(record, ensure_ascii=False, indent=1), encoding="utf-8"
        )
        os.replace(tmp, path)
    except BaseException:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise


def _read_json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, UnicodeDecodeError):
        return None


def _parse_ts(ts: str):
    if not isinstance(ts, str) or not ts.strip():
        return None
    try:
        dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def _card_age_hours(card: dict) -> float | None:
    dt = _parse_ts(str(card.get("submitted_at") or ""))
    if dt is None:
        return None
    age = (datetime.now(timezone.utc) - dt).total_seconds() / 3600.0
    return max(age, 0.0)


# ---------------------------------------------------------------- 席位可用性（硬约束 4）
def _model_nonempty(cfg_text: str) -> bool:
    """判 config.yaml 顶层 model 块是否非空（model.default 有值即真）。

    不依赖 PyYAML（本机解释器无该包）：只认顶层（零缩进）``model:``，
    取其缩进块内的非注释 ``default:`` 值。
    """
    lines = cfg_text.splitlines()
    n = len(lines)
    for i, line in enumerate(lines):
        if line[:1].isspace() or not line.strip():
            continue
        if not line.strip().startswith("model:"):
            continue
        j = i + 1
        saw_default = False
        while j < n:
            l2 = lines[j]
            if not l2.strip():
                j += 1
                continue
            if not l2[:1].isspace():
                break  # 下一个顶层键 → model 块结束
            s = l2.strip()
            if not s.startswith("#") and ":" in s:
                k, _, v = s.partition(":")
                if k.strip() == "default":
                    vv = v.strip().strip('"').strip("'")
                    if vv:
                        saw_default = True
                        break
            j += 1
        return saw_default
    return False


def check_seat(profile: str, profiles_dir: Path) -> tuple[bool, str]:
    """席位可用性四查：目录存在 / config.yaml 存在 / .env 非空 / model 非空。"""
    d = profiles_dir / profile
    if not d.is_dir():
        return False, "profile_dir_missing"
    cfg = d / "config.yaml"
    if not cfg.is_file():
        return False, "config_yaml_missing"
    env = d / ".env"
    if not env.is_file():
        return False, "env_missing"
    try:
        env_text = env.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False, "env_unreadable"
    if not env_text.strip():
        return False, "env_empty"
    try:
        cfg_text = cfg.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False, "config_unreadable"
    if not _model_nonempty(cfg_text):
        return False, "model_empty"
    return True, "ok"


def _reports_to(profile: str, profiles_dir: Path) -> str:
    """上一级：profile config.yaml 顶层 reports_to；缺省兜底 A0。"""
    cfg = profiles_dir / profile / "config.yaml"
    try:
        for line in cfg.read_text(encoding="utf-8", errors="replace").splitlines():
            s = line.strip()
            if s.startswith("reports_to:"):
                v = s.partition(":")[2].strip().strip('"').strip("'")
                if v:
                    return v
    except OSError:
        pass
    return "A0"


# ---------------------------------------------------------------- 席位映射
def seat_to_profile(seat: str) -> str:
    s = (seat or "").strip()
    if not s:
        return ""
    return SEAT_PROFILE_OVERRIDES.get(s.upper(), s.lower())


# ---------------------------------------------------------------- 扫描 + 分类
def _scan_inbox(store_root: Path):
    """读 inbox/lg-*.json → (cards, malformed)。只读。"""
    cards, malformed = [], []
    inbox_dir = store_root / "inbox"
    if not inbox_dir.is_dir():
        return cards, malformed
    for path in sorted(inbox_dir.glob("lg-*.json")):
        rec = _read_json(path)
        if rec is None or not isinstance(rec, dict):
            malformed.append({"file": path.name, "reason": "bad_json_or_unreadable"})
            continue
        cards.append((path, rec))
    return cards, malformed


def classify(card: dict, *, min_age_hours: float,
             profiles_dir: Path):
    """单卡分类 → (category, item)。category ∈
    ok_dispatch / already_dispatched / no_seat / too_young / kind_not_eligible /
    no_target / not_inbox_state / no_submitted_at / protected / malformed_meta。
    """
    msg_id = card.get("id")
    item = {
        "msg_id": msg_id if isinstance(msg_id, str) else "",
        "target": str((card.get("payload") or {}).get("target") or ""),
        "kind": str(card.get("kind") or ""),
        "source": str(card.get("source") or ""),
    }
    if not isinstance(msg_id, str) or not _CARD_ID_RE.match(msg_id):
        return "malformed_meta", item
    if msg_id in osleg_consumer.PROTECTED_MSG_IDS:
        item["reason"] = "historical_real_order"
        return "protected", item
    if card.get("state", "inbox") != "inbox":
        item["reason"] = f"state={card.get('state')}"
        return "not_inbox_state", item
    if card.get("kind") not in ELIGIBLE_KINDS:
        item["reason"] = f"kind={card.get('kind')}"
        return "kind_not_eligible", item
    target = (card.get("payload") or {}).get("target")
    if not isinstance(target, str) or not target.strip():
        return "no_target", item
    item["target"] = target.strip()
    age = _card_age_hours(card)
    if age is None:
        return "no_submitted_at", item
    item["age_hours"] = round(age, 1)
    if age < min_age_hours:
        item["reason"] = f"age_hours={item['age_hours']}<{min_age_hours}"
        return "too_young", item
    if card.get("dispatched_to"):
        item["dispatched_to"] = str(card["dispatched_to"])
        return "already_dispatched", item
    profile = seat_to_profile(item["target"])
    item["profile"] = profile
    ok, reason = check_seat(profile, profiles_dir)
    if not ok:
        item["no_seat_reason"] = reason
        return "no_seat", item
    return "ok_dispatch", item


def plan(store_root: Path, profiles_dir: Path, *,
         min_age_hours: float, limit: int | None) -> dict:
    """全量分类（只读）。ok_dispatch 按投递交代排序，limit 内才标记 would_dispatch。"""
    cards, malformed = _scan_inbox(store_root)
    entries = []
    for path, card in cards:
        category, item = classify(card, min_age_hours=min_age_hours,
                                  profiles_dir=profiles_dir)
        item["category"] = category
        item["file"] = path.name  # 真身文件名：id 可能与文件名不一致，写盘一律按文件路径
        entries.append(item)
    # 待派清单：投递最老优先（等待最久先出清），id 兜底排序保证确定性。
    dispatchable = [e for e in entries if e["category"] == "ok_dispatch"]
    cards_by_id = {c["id"]: c for _p, c in cards if isinstance(c.get("id"), str)}
    def _age_key(e):
        cid = e.get("msg_id", "")
        st = str(cards_by_id.get(cid, {}).get("submitted_at") or "")
        return (st, cid)
    dispatchable.sort(key=_age_key)
    for i, e in enumerate(dispatchable):
        if limit is None or i < limit:
            e["would_dispatch"] = True
        else:
            e["would_dispatch"] = False
            e["reason"] = "queued_beyond_limit"
    # 回执待办：已 dispatched 的卡（等 done/failed 判定）。
    pending_receipt = [e for e in entries if e["category"] == "already_dispatched"]
    return {
        "schema": "prod-dispatch-plan/v1",
        "mode": "dry-run",
        "ok": True,
        "read_only": True,
        "store_root": str(store_root),
        "generated_at": _now_iso(),
        "min_age_hours": min_age_hours,
        "limit": limit,
        "entries": entries,
        "ok_dispatch": [e["msg_id"] for e in dispatchable if e.get("would_dispatch")],
        "no_seat": [e["msg_id"] for e in entries if e["category"] == "no_seat"],
        "already_dispatched": [e["msg_id"] for e in pending_receipt],
        "pending_receipt": [e["msg_id"] for e in pending_receipt],
        "counts": {
            "total_cards": len(cards),
            "malformed": len(malformed),
            "ok_dispatch": sum(1 for e in entries if e["category"] == "ok_dispatch"),
            "would_dispatch": sum(1 for e in entries if e.get("would_dispatch")),
            "no_seat": sum(1 for e in entries if e["category"] == "no_seat"),
            "already_dispatched": len(pending_receipt),
            "protected": sum(1 for e in entries if e["category"] == "protected"),
            "too_young": sum(1 for e in entries if e["category"] == "too_young"),
            "kind_not_eligible": sum(1 for e in entries if e["category"] == "kind_not_eligible"),
            "no_target": sum(1 for e in entries if e["category"] == "no_target"),
            "not_inbox_state": sum(1 for e in entries if e["category"] == "not_inbox_state"),
        },
        "malformed": malformed,
    }


# ---------------------------------------------------------------- hermes 调用
def _run_hermes(argv_tail: list[str], timeout: float = 120.0) -> tuple[int, str, str]:
    base = _hermes_bin()
    cmd = base + argv_tail
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                          env=_hermes_env())
    except FileNotFoundError as exc:
        raise ConfigError(f"无法执行 hermes：{exc}") from exc
    except Exception as exc:  # timeout 等：失败关闭，交给上层记 failed
        return (124, "", f"{type(exc).__name__}: {exc}")
    return (proc.returncode, proc.stdout or "", proc.stderr or "")


def _hermes_env() -> dict:
    """hermes CLI 必须显式带 HERMES_HOME，否则会写 %LOCALAPPDATA%\\hermes\\kanban.db
    （与 gateway 使用的 ~/.hermes/kanban.db 是两个库，卡建了 gateway 也看不到）。
    2026-11-27 实测：不加这个，`kanban create rc=0` 但库里按 idempotency_key 查不到。
    """
    env = dict(os.environ)
    if not env.get("HERMES_HOME"):
        env["HERMES_HOME"] = str(Path.home() / ".hermes")
    return env


def _kanban_db_path():
    """kanban.db 的真实位置。与 _hermes_env() 保持完全一致，
    否则会出现「卡建成功了但查不到」的双库错位。"""
    return Path(_hermes_env()["HERMES_HOME"]) / "kanban.db"


def kanban_task_by_key(idempotency_key: str):
    """按 idempotency_key 直读 kanban.db 查 task_id。查不到 / 库不存在 → None。

    2026-11-27：hermes CLI 的 stdout 不可靠（实测常为 0 字节，
    导致 json.loads 抛 "Expecting value: line 1 column 1 (char 0)"）。
    改为直读库确认，CLI 输出变不变都不影响。
    """
    db = _kanban_db_path()
    if not db.exists():
        return None
    try:
        import sqlite3
        con = sqlite3.connect("file:%s?mode=ro" % db.as_posix(), uri=True)
        try:
            row = con.execute(
                "SELECT id FROM tasks WHERE idempotency_key = ? LIMIT 1",
                (idempotency_key,),
            ).fetchone()
            return row[0] if row else None
        finally:
            con.close()
    except Exception:
        return None


def kanban_create(assignee: str, title: str, body: str, idempotency_key: str,
                  workspace: str) -> str:
    """建 kanban 卡 → 返回 task_id。

    建完**直读 kanban.db 按 idempotency_key 确认**，不解析 CLI 输出。
    幂等：建之前先按 key 查一次，已存在就直接复用。
    """
    exist = kanban_task_by_key(idempotency_key)
    if exist:
        return exist

    body_file = None
    try:
        fd, body_file = tempfile.mkstemp(prefix=".pd_body_", suffix=".md")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(body)
        rc, out, err = _run_hermes([
            "kanban", "create",
            "--assignee", assignee,
            "--workspace", workspace,
            "--idempotency-key", idempotency_key,
            "--created-by", CREATED_BY,
            "--body-file", body_file,
            title,
        ])
        # stdout 不可信：无论 rc 多少，都以库里查得到为准
        tid = kanban_task_by_key(idempotency_key)
        if tid:
            return tid
        raise ValueError(
            f"hermes kanban create rc={rc}，且库里按 idempotency_key 查不到："
            f"{(err or out).strip()[:300]}"
        )
    finally:
        if body_file:
            try:
                os.unlink(body_file)
            except OSError:
                pass


def kanban_show(task_id: str) -> dict:
    """show --json → {"task": {...}, "runs": [...]}。不可解析 → 抛 ValueError。"""
    rc, out, err = _run_hermes(["kanban", "show", task_id, "--json"])
    if rc != 0:
        raise ValueError(f"hermes kanban show rc={rc}：{(err or out).strip()[:300]}")
    data = json.loads(out)
    if not isinstance(data, dict) or not isinstance(data.get("task"), dict):
        raise ValueError(f"show 输出无 task 对象：{out.strip()[:300]}")
    return data


# ---------------------------------------------------------------- 派单正文
def _build_body(card: dict, seat: str, profile: str) -> str:
    payload = card.get("payload") or {}
    title = str(payload.get("title") or "").strip()
    body = str(payload.get("body") or "").strip()
    link = str(payload.get("link") or "").strip()
    lines = [
        "【prod_dispatch 自动派单】",
        f"来源工单: {card.get('id')}（agent_platform/bridge_inbox/inbox/{card.get('id')}.json）",
        f"收件席位: {seat}（profile: {profile}）",
        f"原始类型: {card.get('kind')}，来源: {card.get('source')}，投递时间: {card.get('submitted_at')}",
        f"原始标题: {title or '（无）'}",
        "",
        "回执说明: 完成后正常 complete 本 kanban 任务即可；bridge_inbox 回执由",
        "prod_dispatch --receipt 自动回写（卡移入 processed/，outcome=answered）。",
        "任务失败/被 block 会被自动升级为 escalated 并通知上一级。",
        "",
        "================ 原始内容开始 ================",
        body or "（空）",
    ]
    if link:
        lines.append(f"[link: {link}]")
    lines.append("================ 原始内容结束 ================")
    return "\n".join(lines) + "\n"


def _card_title(card: dict) -> str:
    payload = card.get("payload") or {}
    title = str(payload.get("title") or "").strip()
    if not title:
        title = f"[bridge] {card.get('id')}"
    return title[:100]


# ---------------------------------------------------------------- ① 派单
def dispatch_pass(store_root: Path, profiles_dir: Path, *,
                  limit: int | None = None,
                  min_age_hours: float = DEFAULT_MIN_AGE_HOURS,
                  workspace: str = DEFAULT_WORKSPACE,
                  apply: bool = True) -> dict:
    """派单轮。apply=False 时仅出计划（等价 dry-run）。"""
    p = plan(store_root, profiles_dir, min_age_hours=min_age_hours, limit=limit)
    result = {
        "schema": "prod-dispatch-run/v1",
        "mode": "dry-run" if not apply else "apply",
        "plan": p,
        "dispatched": [],
        "no_seat_marked": [],
        "failed": [],
        "skipped": p["already_dispatched"],
    }
    if not apply:
        result["counts"] = {
            "dispatched": 0, "no_seat_marked": 0, "failed": 0,
            "queued_beyond_limit": sum(1 for e in p["entries"]
                                       if e.get("reason") == "queued_beyond_limit"),
        }
        result["ok"] = True
        return result

    inbox_dir = store_root / "inbox"
    for e in p["entries"]:
        if e["category"] != "ok_dispatch":
            continue
        if not e.get("would_dispatch"):
            continue  # 超出 limit 的排队卡：本轮不动
        msg_id = e["msg_id"]
        path = inbox_dir / (e.get("file") or (f"{msg_id}.json"))
        card = _read_json(path)
        if card is None:
            result["failed"].append({"msg_id": msg_id, "error": "card_unreadable_at_dispatch"})
            continue
        seat = e["target"]
        profile = e["profile"]
        try:
            task_id = kanban_create(
                assignee=profile,
                title=_card_title(card),
                body=_build_body(card, seat, profile),
                idempotency_key="pd-" + msg_id,
                workspace=workspace,
            )
        except (ConfigError, ValueError) as exc:
            result["failed"].append({"msg_id": msg_id, "error": str(exc)})
            continue
        # 建卡成功 → 原卡留 inbox，打派单标记（幂等锚点；标记丢失时靠 kanban 侧 idem 兜底）。
        card["dispatch_status"] = "dispatched"
        card["dispatched_to"] = task_id
        card["dispatched_seat"] = seat
        card["dispatched_profile"] = profile
        card["dispatched_at"] = _now_iso()
        _atomic_write_json(path, card)
        result["dispatched"].append({
            "msg_id": msg_id, "task_id": task_id, "seat": seat, "profile": profile,
        })

    # no_seat 标记：每轮重判（席位修好后下轮自动可派），标记只写不派。
    for e in p["entries"]:
        if e["category"] != "no_seat":
            continue
        msg_id = e["msg_id"]
        path = inbox_dir / (e.get("file") or (f"{msg_id}.json"))
        card = _read_json(path)
        if card is None:
            result["failed"].append({"msg_id": msg_id, "error": "card_unreadable_at_mark"})
            continue
        card["dispatch_status"] = "no_seat"
        card["no_seat_reason"] = e.get("no_seat_reason", "unknown")
        card["no_seat_at"] = _now_iso()
        card["dispatch_no_profile"] = e.get("profile", "")
        _atomic_write_json(path, card)
        result["no_seat_marked"].append(
            {"msg_id": msg_id, "profile": e.get("profile", ""), "reason": e.get("no_seat_reason")}
        )

    result["counts"] = {
        "dispatched": len(result["dispatched"]),
        "no_seat_marked": len(result["no_seat_marked"]),
        "failed": len(result["failed"]),
        "queued_beyond_limit": sum(1 for e in p["entries"]
                                   if e.get("reason") == "queued_beyond_limit"),
    }
    result["ok"] = not result["failed"]
    return result


# ---------------------------------------------------------------- ② 回执
def _backfill_done(card: dict, card_path: Path, msg_id: str, task_id: str) -> None:
    """done → 移 processed：先补 outcome=answered + task_id，再走 gateway consume
    原子迁移（consume 连字段一并搬到 processed/，幂等首次获胜，不动他人戳记）。
    硬约束 3：卡只移动不删除（processed/ 已有同格式先例）。"""
    card["outcome"] = "answered"
    card["task_id"] = task_id
    _atomic_write_json(card_path, card)  # 先补字段再迁移，consume 一并搬走
    env = inbox_gateway.consume(
        msg_id,
        answered_by=CREATED_BY,
        answer_ref=f"kanban:{task_id}",
    )
    if not env.get("ok"):
        code = (env.get("error") or {}).get("code", "consume_failed")
        raise ValueError(f"consume 失败：{code}")
    if (env.get("data") or {}).get("state") != "processed":
        raise ValueError(f"consume 后状态异常：{(env.get('data') or {}).get('state')}")


def _escalate(card: dict, card_path: Path, msg_id: str, task_id: str,
              seat: str, profile: str, reason: str, profiles_dir: Path) -> str:
    """failed/超时 → 卡打 escalated 标 + 向上一级投 feedback 通知卡（幂等）。"""
    superior = _reports_to(profile, profiles_dir)
    if seat.upper() == "A0" and superior.upper() in ("", "A0"):
        superior = "LAOTIAN"  # A0 自己没上一级 → 上达老田
    card["dispatch_status"] = "escalated"
    card["escalated_to"] = superior
    card["escalated_at"] = _now_iso()
    card["escalated_reason"] = reason
    _atomic_write_json(card_path, card)
    payload = {
        "schema": ESC_PAYLOAD_SCHEMA,
        "target": superior,
        "title": f"[prod_dispatch 升级] 工单 {msg_id}（席位 {seat}）kanban 任务 {task_id} 失败",
        "body": (
            f"prod_dispatch 自动派单闭环：inbox 卡 {msg_id}（席位 {seat}/profile {profile}）\n"
            f"已派 kanban 任务 {task_id}，现判失败：{reason}。\n"
            f"请上一级处置（改派 / 驳回 / 升级老田）。\n"
            f"原卡已打 escalated 标，留 inbox 待处理。"
        ),
        "origin_kind": "prod_dispatch_escalation",
        "notify_only": True,
        "source_card": msg_id,
        "kanban_task_id": task_id,
    }
    env = inbox_gateway.submit(
        kind="feedback",
        payload=payload,
        source=ESCALATION_SOURCE,
        idempotency_key="pd-esc-" + msg_id,
    )
    if not env.get("ok"):
        code = (env.get("error") or {}).get("code", "submit_failed")
        raise ValueError(f"escalation submit 失败：{code}")
    return str(env["data"].get("id", ""))


def receipt_pass(store_root: Path, profiles_dir: Path, *, apply: bool = True) -> dict:
    """回执回写轮：done→processed（outcome=answered+task_id）；failed→escalated。"""
    cards, _malformed = _scan_inbox(store_root)
    result = {
        "schema": "prod-dispatch-receipt/v1",
        "mode": "dry-run" if not apply else "apply",
        "ok": True,
        "pending": [],
        "backfilled": [],
        "escalated": [],
        "in_flight": [],
        "failed": [],
    }
    for path, card in cards:
        msg_id = card.get("id")
        task_id = card.get("dispatched_to")
        if not isinstance(msg_id, str) or not _CARD_ID_RE.match(msg_id):
            continue
        if not isinstance(task_id, str) or not task_id:
            continue
        seat = str(card.get("dispatched_seat")
                   or (card.get("payload") or {}).get("target") or "")
        profile = str(card.get("dispatched_profile") or seat_to_profile(seat))
        if not apply:
            # dry-run 严格零副作用：不调 hermes、不写文件，只列将检查的卡。
            result["pending"].append({
                "msg_id": msg_id, "task_id": task_id, "seat": seat,
                "profile": profile,
            })
            continue
        try:
            shown = kanban_show(task_id)
        except (ConfigError, ValueError) as exc:
            result["failed"].append({
                "msg_id": msg_id, "task_id": task_id,
                "error": f"kanban_show_failed: {exc}",
            })
            continue
        task = shown.get("task") or {}
        status = str(task.get("status") or "unknown")
        runs = [r for r in (shown.get("runs") or []) if isinstance(r, dict)]
        last_outcome = str(runs[-1].get("outcome") or "") if runs else ""
        if status == "done":
            try:
                _backfill_done(card, path, msg_id, task_id)
            except (ConfigError, ValueError) as exc:
                result["failed"].append({
                    "msg_id": msg_id, "task_id": task_id,
                    "error": f"backfill_failed: {exc}",
                })
                continue
            result["backfilled"].append({
                "msg_id": msg_id, "task_id": task_id, "outcome": "answered",
            })
            continue
        failed = (status == "blocked") or (last_outcome in FAILED_RUN_OUTCOMES)
        if failed:
            reason = f"kanban status={status}, last_run_outcome={last_outcome or 'n/a'}"
            try:
                esc_id = _escalate(card, path, msg_id, task_id, seat, profile,
                                   reason, profiles_dir)
            except (ConfigError, ValueError) as exc:
                result["failed"].append({
                    "msg_id": msg_id, "task_id": task_id,
                    "error": f"escalate_failed: {exc}",
                })
                continue
            result["escalated"].append({
                "msg_id": msg_id, "task_id": task_id,
                "escalated_to": (card.get("escalated_to") or ""),
                "escalation_card": esc_id,
            })
            continue
        result["in_flight"].append({
            "msg_id": msg_id, "task_id": task_id, "kanban_status": status,
        })
    result["counts"] = {
        "pending": len(result["pending"]),
        "backfilled": len(result["backfilled"]),
        "escalated": len(result["escalated"]),
        "in_flight": len(result["in_flight"]),
        "failed": len(result["failed"]),
    }
    result["ok"] = not result["failed"]
    return result


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        prog="prod_dispatch",
        description="bridge_inbox 生产派单器：inbox→kanban 派单 + kanban→inbox 回执（默认 dry-run）",
    )
    parser.add_argument("--dry-run", action="store_true",
                        help="只打印将派/将回写清单，不写任何文件（默认行为）")
    parser.add_argument("--apply", action="store_true",
                        help="真执行派单（需配合收件卡实际存在；默认只 dry-run）")
    parser.add_argument("--limit", type=int, default=None, metavar="N",
                        help="本轮最多真派 N 张（no_seat/已派不占名额；默认不限制）")
    parser.add_argument("--min-age-hours", type=float, default=DEFAULT_MIN_AGE_HOURS,
                        metavar="H", help="卡片龄期阈值，默认 24 小时")
    parser.add_argument("--receipt", action="store_true",
                        help="跑回执轮：done→processed（outcome=answered），failed→escalated")
    parser.add_argument("--workspace", default=DEFAULT_WORKSPACE,
                        help="kanban 工作区（默认 dir:%s）" % DEFAULT_WORKSPACE.split(":", 1)[1])
    args = parser.parse_args(argv)

    if args.limit is not None and args.limit < 1:
        parser.error("--limit 必须是 >=1 的整数")
    if args.min_age_hours < 0:
        parser.error("--min-age-hours 必须 >= 0")

    try:
        profiles_dir = _profiles_dir()
        store_root = _store_root()
        # 生产路径校验 hermes 存在（dry-run 也校：配置错早暴露，但 dry-run 不写文件）。
        _hermes_bin()
    except ConfigError as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False, indent=1))
        return 2

    # 语义（可预期、互不牵连）：
    #   --apply     → 派单真执行；--receipt → 回执真执行；缺省 = 两路都只 dry-run。
    #   --receipt 单独使用即真回执（这是「跑回写」的入口命令，验收 #5）。
    d = dispatch_pass(store_root, profiles_dir,
                      limit=args.limit, min_age_hours=args.min_age_hours,
                      workspace=args.workspace, apply=bool(args.apply))
    r = receipt_pass(store_root, profiles_dir, apply=bool(args.receipt))
    results = {"dispatch": d, "receipt": r}

    out = {
        "schema": "prod-dispatch-main/v1",
        "mode": "apply" if (args.apply or args.receipt) else "dry-run",
        "ok": all(bool(res.get("ok")) for res in results.values()),
        "results": results,
    }
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return 0 if out["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
