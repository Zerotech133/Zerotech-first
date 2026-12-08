# -*- coding: utf-8 -*-
"""会议决议 → D 单 → 批准 → 建单（meeting_to_dispatch.py）

会议系统的实际数据落点（2026-11-27 实测）：
  · agent_platform/data/meetings/YYYY-MM-DD_<dept>_晨会.md
      其「四、决议与教训」的 decisions 目前恒为「（待填）」，无货
  · work/council/review_YYYYMMDD.md
      其「四、建议动作」是标准 markdown 表格：
        | # | 动作 | 负责席位 | 验收判据 | 回滚点 |
       这才是决议的真身

用法：
  # 1 看某份复盘里有哪些可派动作（默认 dry-run，不写盘；会逐条预演 approve/dispatch 计划）
  python -X utf8 tools/meeting_to_dispatch.py --review work/council/review_20261129.md

  # 2 真派：建卡 → 批 → 建单（三步透传）
  python -X utf8 tools/meeting_to_dispatch.py --review work/council/review_20261129.md --apply

  # 3 只派第 N 条 / 只批不建单 / 换队列
  python -X utf8 tools/meeting_to_dispatch.py --review ... --only 2 --apply
  python -X utf8 tools/meeting_to_dispatch.py --review ... --no-devtask --apply
  python -X utf8 tools/meeting_to_dispatch.py --review ... --queue <临时文件> --apply

2026-11-30（P1-a，根因修复）：
  在此之前本脚本只调 `dispatch_task --desc/--assignee/--meeting`，既不 approve 也不
  dispatch，产出的卡永远停在 proposed（33 张卡 31 张 ref_task 为空、LegionWorker30
  扫不到活 = 「接了单未开工」）。现在建完卡立刻走两步：
    ① approve：只对「定级在 --only-level（默认 L1,L2）**且** 审批人正好是 A0」的卡
       用 A0 署名批准。**L3 永不自动批**（审批人是老田，谁都不能代签）；定级够但审批人
       是别的席位（如部门主官 INTEL0）也不代签，只输出「待 <审批人> 署批」。
    ② dispatch --devtask：真建生产任务单。

  两条硬护栏（都是 2026-11-30 实测出来的坑，缺一条就会把卡写坏）：
    · **项目线闸**（2026-11-30 收口后已收窄）：`dispatch_task --dispatch --devtask`
      现在只在「project 非空且不是 general/General」时才把 `--project X` 交给
      `devtask.py new`（dispatch_task.py:854-855 由 t6 修）；devtask 侧缺省即归
      general、只 warn 不拒收（devtask.py:1542-1554）。所以 `general` 是**合法缺省
      路径**，本脚本放行；只有「非空、非 general、且未在 registry/projects.json
      登记（或已归档）」才拦下来不调 dispatch，只报原因、卡停 approved —— 防的是
      真错配（例如手写了个不存在的项目线）。
      历史：t6 之前 dispatch_task 会无条件拼 `--project general`，devtask 的
      `_resolve_project` 会 SystemExit，dispatch_task 随即写 **rejected** 把卡打成
      驳回；那段时间一律拦是对的，现在前提变了。
    · **归因闸**：`devtask.py new` 在 AGENT_NAME / DEVTOOL_AGENT 都为空时直接拒建单
      （rc=2，同样会写 rejected）。所以 dispatch 子进程显式带 AGENT_NAME，默认取该卡
      承接席码（TIANFENG 在 owner_domain 里不合法，映射为 A0，否则账本 owner 会被打
      [UNOWNED] 标签）。

设计纪律：
  · 默认 dry-run；--apply 才写队列 / 才建单
  · dry-run 也逐条预演「将会 approve / 将会 dispatch / 将会跳过（原因）」，不只是 parse
  · assignee 从「负责席位」列提取（括号内席码 / 小写 profile 名）；
    提取不到就留空并明确报出来，绝不猜
  · meeting_id = REVIEW-<YYYYMMDD>（从文件名推），写进 D 单事件，供双向反查
  · 队列写入一律委托给 dispatch_task.py（单一真源），本脚本不自己拼事件
  · --dispatch-script 只给隔离测试/演练用，指过去后会打印 [隔离模式]，不产生真单
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TOOLS = ROOT / "tools"
BEIJING = timezone(timedelta(hours=8))

# 项目线注册表（devtask.py:_resolve_project 的同一份真源，只读复用，不另立口径）
PROJECTS_JSON = ROOT / "agent_platform" / "registry" / "projects.json"

# 自动批准：只认 A0 署名（dispatch_task --approve 会校验 --by == 该卡 approver）
AUTO_APPROVE_BY = "A0"
AUTO_LEVELS = ("L1", "L2")
NEVER_AUTO_LEVELS = ("L3",)      # 资金/重大，必须老田署批

# devtask 账本 owner：owner_domain.json 里没有 TIANFENG（田丰的合法席码是 A0），
# 直接拿 profile 名大写去当 owner 会被打 [UNOWNED]。
OWNER_ALIAS = {"TIANFENG": "A0"}

# 已知席码 → hermes profile 名（小写）
SEAT_ALIASES = {
    'ARCH1': 'arch1', 'DEV1': 'dev1', 'DEV2': 'dev2', 'DEV3': 'dev3', 'DEV4': 'dev4',
    'DEV5': 'dev5', 'DEV6': 'dev6', 'DEV7': 'dev7', 'DEV8': 'dev8',
    'DATA1': 'data1', 'DATA2': 'data2', 'DATA3': 'data3',
    'INTEL0': 'intel0', 'INTEL1': 'intel1', 'OSINT1': 'osint1',
    'A0': 'tianfeng', 'TIANFENG': 'tianfeng', 'D1': 'd1', 'LUSU1': 'lusu1',
    'AI1': 'ai1', 'ZHAOYUN': 'zhaoyun', 'GUANYU': 'guanyu', 'HUANGZHONG': 'huangzhong',
    'DOC1': 'doc1', 'OPS1': 'ops1', 'QA1': 'qa1', 'PM1': 'pm1',
    'ACAD1': 'acad1', 'MKT1': 'mkt1', 'LEG1': 'leg1', 'STRAT1': 'strat1',
    'STRAT2': 'strat2', 'VID1': 'vid1', 'KGMAP1': 'kgmap1',
}


def say(*args, **kwargs):
    """诊断/叙述输出（**必须 stderr**）。

    2026-12-01 t45：`--json` 模式下 stdout **只允许有 JSON**。这些中文叙述行原来打 stdout，
    把 `meeting_to_dispatch --json` 的输出污染成「会议来源: …\n{…}」，下游 json.loads 直接
    `Expecting value: line 1 column 1`（run_meeting_dispatch_daily 为此写了「从末段第一个 { 解析」
    的绕法，已一并改回正常解析）。人看终端时 stderr 一样可见。
    """
    kwargs.pop("file", None)
    print(*args, file=sys.stderr, **kwargs)


def _read_section(path: Path, heading_pat: str) -> str:
    t = path.read_text(encoding='utf-8', errors='replace')
    m = re.search(heading_pat + r'[^\n]*\n(.*?)(?=\n## |\Z)', t, re.S)
    return m.group(1) if m else ''


FILE_EXT_RE = re.compile(
    r'`([^`]+?\.(?:py|ps1|sh|json|yaml|yml|toml|md|sql|js|ts|html))`', re.I)
ACCEPT_CMD_RE = re.compile(r'`((?:python|pytest)[^`]*)`', re.I)
# 扫仓时排除的目录/前缀：这些地方的同名文件不算「仓内真实路径」候选
SCAN_EXCLUDE_DIRS = {'.git', '.worktrees', 'node_modules', '__pycache__', '.venvs',
                     '.pytest_cache', '.mypy_cache', 'backups', '_tmp', 'tmp'}
SCAN_EXCLUDE_PREFIX = ('_tmp_',)
_FILE_INDEX = None


def _file_index() -> dict:
    """仓内文件名 → [相对路径] 索引（一次构建，缓存）。

    用 `git ls-files` 而不是 os.walk：本仓 2 万+ 文件、含大量历史产物目录，
    walk 一遍要几十秒（实测直接卡住）；ls-files 只看**跟踪中的文件**，毫秒级，
    语义上也更对（我们要找的是「仓里真实存在的源码文件」）。
    git 不可用时退化为受限 walk。
    """
    global _FILE_INDEX
    if _FILE_INDEX is not None:
        return _FILE_INDEX
    names = []
    try:
        r = subprocess.run(["git", "-C", str(ROOT), "ls-files", "-z"],
                           capture_output=True, timeout=120, stdin=subprocess.DEVNULL)
        if r.returncode == 0:
            names = [x for x in r.stdout.decode("utf-8", "replace").split("\0") if x]
    except Exception:  # noqa: BLE001
        names = []
    if not names:
        for dirpath, dirnames, filenames in os.walk(ROOT):
            dirnames[:] = [d for d in dirnames
                           if d not in SCAN_EXCLUDE_DIRS and not d.startswith(SCAN_EXCLUDE_PREFIX)]
            for fn in filenames:
                names.append(os.path.relpath(os.path.join(dirpath, fn), ROOT).replace('\\', '/'))
    idx = {}
    for rel in names:
        parts = rel.split('/')
        if any(p in SCAN_EXCLUDE_DIRS or p.startswith(SCAN_EXCLUDE_PREFIX) for p in parts[:-1]):
            continue
        idx.setdefault(parts[-1], []).append(rel)
    _FILE_INDEX = idx
    return idx


def resolve_repo_path(raw: str) -> tuple:
    """把「动作里写的文件名」解析成仓内相对路径。→ (rel|None, 说明, 状态)。

    状态：ok / unresolved（0 个匹配）/ ambiguous（≥2 个匹配，不许猜）/ not_a_path（不像文件）。
    · 含 `/` 或 `\\` → 规范化成正斜杠直接用（不校验存在性：可能是将要新建的路径）
    · 只有 basename → 在仓里找；唯一命中才用，多命中一律丢弃（这是核心难点：
      动作里常写 `flow_upsert.py`，真实位置是 `tools/flow_upsert.py`）。
    """
    s = str(raw or '').strip()
    if not s:
        return None, '空片段', 'not_a_path'
    for bad in (' ', '<', '>', '*', '='):
        if bad in s:
            return None, '含 %r，不像文件路径' % bad, 'not_a_path'
    s = s.replace('\\', '/')
    if '/' in s:
        s = s.lstrip('./') if s.startswith('./') else s
        return s, '显式路径', 'ok'
    hits = _file_index().get(s) or []
    if len(hits) == 1:
        return hits[0], 'basename 唯一命中', 'ok'
    if not hits:
        return None, '仓里找不到同名文件', 'unresolved'
    return None, '仓里有 %d 个同名文件（%s），不猜' % (len(hits), ', '.join(hits[:4])), 'ambiguous'


def extract_file_scope(act: str) -> tuple:
    """从「动作」列提取反引号里的文件 → 解析成仓内相对路径。→ (paths, notes)。

    只认人明确写在反引号里的名字；不推导、不补全。ambiguous / unresolved 一律丢弃并记 note。
    """
    paths, notes, seen_note = [], [], set()
    for m in FILE_EXT_RE.finditer(str(act or '')):
        raw = m.group(1).strip()
        rel, note, status = resolve_repo_path(raw)
        if status == 'ok':
            if rel not in paths:
                paths.append(rel)
        else:
            line = '%s → %s（%s）' % (raw, note, status)
            if line not in seen_note:
                seen_note.add(line)
                notes.append(line)
    return paths, notes


def extract_acceptance(acc: str) -> str:
    """从「验收判据」列提取可执行命令：只认**唯一一个**反引号包裹、python/pytest 开头的片段。

    散文式判据（如「不带 --as dry-run rc=0」）**不硬造命令** —— 找不到就返回空，
    此时 validate_code_output 只判 diff 非空。
    """
    hits = [m.group(1).strip() for m in ACCEPT_CMD_RE.finditer(str(acc or ''))]
    hits = [h for h in hits if h and ' ' not in h.split()[0]]
    uniq = []
    for h in hits:
        if h not in uniq:
            uniq.append(h)
    return uniq[0] if len(uniq) == 1 else ''


# 2026-12-08 老田定（A 案）：只有验收判据里含**可执行命令**的卡，才追加代批标记。
# 为什么收窄：dispatch_task.proxy_eligible 只认 desc 里有没有「完成后审计」这个字符串，
# 而散文式判据（「人为置 error → 1 巡检周期告警留痕」）同样是「验收判据」，
# 却根本不是一条能机器跑的命令 —— 若只做措辞对齐，这类模糊卡会一并混进代批。
# 所以判据是「extract_acceptance 能抽出唯一一条 python/pytest 命令」，不是「有验收判据字样」。
PROXY_MARK_SUFFIX = '（完成后审计 %s 应为 0）'


def compose_desc(act: str, acc: str, limit: int = 300) -> str:
    """拼 desc，保证代批标记不会被 300 字截断吃掉。

    顺序：动作 → **代批标记** → 验收判据散文（按剩余空间截）。
    标记必须在前：dispatch_task.propose 会 `desc[:300]`，
    会议动作行通常 80~150 字，散文判据再长就可能把标记挤出 300 之外。
    """
    act = str(act or '')
    acc = str(acc or '')
    cmd = extract_acceptance(acc)
    tail = ('（验收判据：%s）' % acc) if acc else ''
    if not cmd:
        return act + tail
    mark = PROXY_MARK_SUFFIX % cmd
    head = act + mark
    if len(head) > limit:
        # 动作行本身太长时，**压动作、保标记**。
        # 反例：act 280 字 + mark 40 字 = 320，若直接 head[:300] 会把标记整段切掉，
        # 那张卡就又变成「批不了」——这正是本次要修的病，不能在新代码里重犯。
        room = max(0, limit - len(mark) - 1)
        head = (act[:room] + '…' if room else '') + mark
    room = limit - len(head)
    if room <= 10:
        return head[:limit]
    return head + tail[:room]


def parse_action_table(seg: str) -> list[dict]:
    """从 markdown 表格解析动作行。表头必须是含「动作」与「负责席位」。"""
    rows = [l.strip() for l in seg.split('\n') if l.strip().startswith('|')]
    if len(rows) < 3:
        return []
    header = [c.strip() for c in rows[0].strip('|').split('|')]
    try:
        i_act = next(i for i, h in enumerate(header) if '动作' in h)
    except StopIteration:
        return []
    i_who = next((i for i, h in enumerate(header) if '负责' in h or '席位' in h), None)
    i_acc = next((i for i, h in enumerate(header) if '验收' in h or '判据' in h), None)

    out = []
    for line in rows[2:]:     # 跳过表头与分隔行
        cells = [c.strip() for c in line.strip('|').split('|')]
        if len(cells) <= i_act:
            continue
        act = cells[i_act]
        if not act or act in ('-', '—'):
            continue
        who_raw = cells[i_who] if (i_who is not None and len(cells) > i_who) else ''
        acc = cells[i_acc] if (i_acc is not None and len(cells) > i_acc) else ''
        files, files_notes = extract_file_scope(act)
        out.append({'act': act, 'who_raw': who_raw, 'acc': acc,
                    'files': files, 'files_notes': files_notes,
                    'acceptance': extract_acceptance(acc)})
    return out


def resolve_assignee(who_raw: str) -> tuple[str, str]:
    """从「负责席位」文本提取 (profile名, 说明)。提取不到返回 ('', 原因)。"""
    s = who_raw or ''
    if not s:
        return '', '负责席位列为空'
    # 1 括号里的全大写席码
    for m in re.finditer(r'[（(]\s*([A-Z][A-Z0-9_]{1,15})\s*[)）]', s):
        code = m.group(1)
        if code in SEAT_ALIASES:
            return SEAT_ALIASES[code], '席码 %s' % code
    # 2 独立出现的大写席码
    for m in re.finditer(r'\b([A-Z][A-Z0-9_]{1,15})\b', s):
        code = m.group(1)
        if code in SEAT_ALIASES:
            return SEAT_ALIASES[code], '席码 %s' % code
    # 3 小写 profile 名（ops1 / doc1 等）
    for m in re.finditer(r'\b([a-z]{2,10}[0-9]?)\b', s):
        cand = m.group(1)
        if cand in SEAT_ALIASES.values():
            return cand, 'profile %s' % cand
    # 4 中文名反查
    for cn, prof in (('田丰', 'tianfeng'), ('赵云', 'zhaoyun'), ('诸葛亮', 'ai1'),
                     ('关羽', 'guanyu'), ('黄忠', 'huangzhong'), ('张松', 'data1'),
                     ('马超', 'intel0'), ('曹操', 'arch1'), ('鲁肃', 'd1')):
        if cn in s:
            return prof, '中文名 %s' % cn
    return '', '无法从「%s」提取席码' % s[:40]


# ---------------------------------------------------------------- 派单决策（纯函数）
def project_supported(pid: str) -> tuple[bool, str]:
    """该卡的项目线现在能不能派 —— 三分判定（2026-11-30 收口，前提已变）。

    背景：t2 时这里一律「未登记就不派」，因为当时 dispatch_task.py 会**无条件**把
    卡上的 project 拼成 `--project general` 传给 devtask，而 devtask 的
    `_resolve_project` 只认 registry/projects.json 里登记过的线 → general 被拒收、
    卡被打成 rejected。所以那时拦下来是对的。

    t6 已把 dispatch_task.py 改成「非空且不是 general/General 才拼 --project」
    （dispatch_task.py:854-855），devtask 侧缺省即归 general 且只 warn 不拒收
    （devtask.py:1542-1554）。general 于是成了**合法缺省路径**，上一版的闸一旦
    不放行，会议卡（project 恒为 general）就会天天停在 approved、永远建不出单。

    现在的三分：
      · 空 / general / General        → 放行（devtask 缺省路径）
      · 已在 registry/projects.json 登记且 active → 放行
      · 非空、非 general、且未登记（或已归档）    → 拦住（防真错配，这条保护保留）
      · 注册表读不到                  → 拦住（无法判定就不猜）
    返回 (可派, 原因)。
    """
    pid = (pid or '').strip()
    if not pid or pid.lower() == 'general':
        return True, ''
    try:
        data = json.loads(PROJECTS_JSON.read_text(encoding='utf-8'))
    except Exception as e:  # noqa: BLE001
        return False, '项目线注册表读不到（%s）：%s' % (PROJECTS_JSON.name, e)
    for pr in (data.get('projects') or []):
        if not isinstance(pr, dict):
            continue
        if pr.get('project_id') == pid:
            if pr.get('status', 'active') != 'active':
                return False, '项目线 %s 已归档，devtask 拒收新单' % pid
            return True, ''
    known = ', '.join(p.get('project_id', '?') for p in (data.get('projects') or [])
                      if isinstance(p, dict)) or '（无）'
    return False, ('项目线 %s 未在 registry/projects.json 登记（已登记：%s）——'
                   'devtask.py:_resolve_project 会拒收，dispatch_task 会写 rejected'
                   % (pid, known))


def dispatch_agent(assignee: str, override: str = '') -> str:
    """devtask 账本 owner（AGENT_NAME）取谁：显式覆盖 > 承接席码 > A0 别名。"""
    if (override or '').strip():
        return override.strip()
    code = (assignee or '').strip().upper()
    return OWNER_ALIAS.get(code, code)


def decide(level: str, approver: str, only_levels=AUTO_LEVELS, devtask=True,
           project_ok=True, project_note='') -> dict:
    """纯函数：给定卡定级/审批人，判断能不能自动批、能不能自动建单。

    返回 {'approve','approve_why','dispatch','dispatch_why'}。
    L3 一律不批（哪怕 --only-level 显式写了 L3）。
    """
    lv = (level or '').strip().upper()
    ap = (approver or '').strip()
    out = {'approve': False, 'approve_why': '', 'dispatch': False, 'dispatch_why': ''}
    if lv in NEVER_AUTO_LEVELS:
        out['approve_why'] = '%s 需老田署批，绝不自动批' % (lv or '?')
        out['dispatch_why'] = '未批准，不建单'
        return out
    if lv not in tuple(only_levels):
        out['approve_why'] = '定级 %s 不在自动推进范围（%s）' % (lv or '?', ','.join(only_levels))
        out['dispatch_why'] = '未批准，不建单'
        return out
    if ap != AUTO_APPROVE_BY:
        out['approve_why'] = '审批人是 %s（不是 %s），不代签' % (ap or '空', AUTO_APPROVE_BY)
        out['dispatch_why'] = '未批准，不建单'
        return out
    out['approve'] = True
    out['approve_why'] = '%s 由 %s 署名批准' % (lv, AUTO_APPROVE_BY)
    if not devtask:
        out['dispatch_why'] = '--no-devtask：只批不建单'
        return out
    if not project_ok:
        out['dispatch_why'] = project_note or '项目线未登记，devtask 会拒收'
        return out
    out['dispatch'] = True
    out['dispatch_why'] = 'dispatch --devtask 建生产任务单'
    return out


# ---------------------------------------------------------------------- 子进程
def _run(script: Path, argv: list[str], agent: str = '') -> subprocess.CompletedProcess:
    """跑一次 dispatch_task（单一队列真源）。stdin 必须 DEVNULL。

    2026-11-30 记：Windows 上 pytest 捕获期 stdin 句柄已关，子进程继承会
    `OSError: [WinError 6] 句柄无效`（本仓反复踩过），这里显式断开。
    """
    env = dict(os.environ)
    if agent:
        env['AGENT_NAME'] = agent
    return subprocess.run([sys.executable, '-X', 'utf8', str(script)] + argv,
                          cwd=str(ROOT), capture_output=True, text=True,
                          encoding='utf-8', errors='replace', timeout=180,
                          stdin=subprocess.DEVNULL, env=env)


def _first_line(r: subprocess.CompletedProcess) -> str:
    return ((r.stdout or r.stderr or '').strip().split('\n') or [''])[0][:160]


LAST_PARSE_ERROR = ""     # t39：最近一次 --json 解析失败的原因（含原始输出前 200 字）


def _parse_propose_json(r: subprocess.CompletedProcess) -> dict | None:
    """解析 dispatch_task --json 的输出。

    2026-12-01 t39：解析失败原来只返回 None，上层只会说「预演失败 rc=0」，
    连是「stdout 被诊断行污染」还是「真空输出」都分不清。现在失败时把**原始输出前 200 字**
    挂到 last_parse_error 上（模块级，供上层打印），并写 stderr 一行。
    """
    global LAST_PARSE_ERROR
    LAST_PARSE_ERROR = ""
    raw = r.stdout or ""
    try:
        data = json.loads(raw)
    except ValueError as exc:
        LAST_PARSE_ERROR = ("JSON 解析失败（%s）｜原始输出前 200 字：%r"
                            % (exc, raw[:200]))
        say("[parse] %s" % LAST_PARSE_ERROR, file=sys.stderr)
        return None
    if isinstance(data, list) and data and isinstance(data[0], dict):
        return data[0]
    LAST_PARSE_ERROR = ("JSON 顶层不是非空数组｜原始输出前 200 字：%r" % raw[:200])
    say("[parse] %s" % LAST_PARSE_ERROR, file=sys.stderr)
    return None


# ---------------- 动词判据（2026-11-30 t24）----------------
# 为什么要有：`extract_file_scope()` 只看「有没有反引号文件」，不看「这句话要干什么」。
#   「查 `flow_upsert.py` 为什么慢」「核实 `devtask.py` 的 cap 逻辑」「评估 `paper_book.py`
#   要不要拆分」—— 这三行都会抽出文件，若直接落代码单，模型会真的去改它。
#   那是把「自动改代码」变成「自动改错代码」。
#
# 判定顺序（照抄规格，别自作聪明的分词）：
#   ① 没有反引号文件 → report（在 code_card_args 里判，保持 t23 现状）
#   ② 只命中调查动词 → report，原因 inspect_only
#   ③ 调查 + 修改同时命中（「查并修」「排查…并修复」）→ **code**，原因 mixed_verbs
#      —— 保守方向：人写了「修」，就认为要改；宁可多改也别把该改的降级。
#   ④ 只命中修改动词 → code，原因 modify_verb
#   ⑤ 都没命中 → report，原因 no_modify_verb
#
# 中文子串陷阱（有意用「子串包含」而非分词，顺序匹配）：
#   「改」命中「改成/改掉/改写」；「修」命中「修复/修正」；「删」命中「删除」；
#   「查」命中「调查/排查/核查」—— 所以「排查 `x.py` 并修复」会同时命中两边 → 走 ③。
#   「改写」未必是改代码（可能是改文档），但这里仍算修改动词：文件类型 + 人写的内容兜底。
MODIFY_VERBS = (
    "修复", "修正", "补齐", "补上", "加上", "删除", "移除", "去掉", "替换",
    "改成", "改为", "改掉", "新增",
    "修", "改", "补", "加", "删", "换", "实现", "落地", "重构", "迁移", "覆盖",
)
INSPECT_VERBS = (
    "查一下", "看一下", "调查", "排查", "核实", "验证", "确认", "评估", "分析",
    "定案", "判断", "核对", "复核", "梳理", "盘点", "复现", "审", "查",
)


def classify_intent(act: str) -> tuple:
    """→ (verdict, reason, evidence)。verdict ∈ {'code','report'}。

    只判「这句话是改还是查」，不考虑文件（文件由 extract_file_scope 负责）。
    """
    text = str(act or "")
    hit_mod = next((v for v in MODIFY_VERBS if v in text), "")
    hit_ins = next((v for v in INSPECT_VERBS if v in text), "")
    if hit_ins and not hit_mod:
        return "report", "inspect_only", hit_ins
    if hit_ins and hit_mod:
        return "code", "mixed_verbs", "%s+%s" % (hit_ins, hit_mod)
    if hit_mod:
        return "code", "modify_verb", hit_mod
    return "report", "no_modify_verb", ""


def code_card_args(p: dict, enabled: bool) -> tuple:
    """→ (额外 argv, 说明)。

    enabled=False（默认）→ 永远返回空：行为与 t23 之前完全一致，所有卡都是 report。
    enabled=True → 用「动作」列反引号里解析出的真实路径落代码单；
    解析为空则退 report，并把 unresolved / ambiguous 计数写进说明（不猜、不硬造）。
    """
    if not enabled:
        return [], ''
    files = p.get('files') or []
    if not files:
        notes = p.get('files_notes') or []
        unresolved = sum(1 for n in notes if 'unresolved' in n)
        ambiguous = sum(1 for n in notes if 'ambiguous' in n)
        if not notes:
            return [], '文件范围解析为空（动作里没有反引号文件），退 report'
        return [], ('文件范围解析为空，退 report（unresolved=%d/ambiguous=%d）'
                    % (unresolved, ambiguous))
    verdict, reason, ev = classify_intent(p.get('act'))
    if verdict != 'code':
        why = ('动作是调查' if reason == 'inspect_only'
               else '动作里没有修改动词')
        return [], ('文件范围=%s 但%s（%s%s），退 report'
                    % (','.join(files), why, reason,
                       ('｜命中：%s' % ev) if ev else ''))
    extra = ['--kind', 'code', '--allowed-paths', ','.join(files)]
    detail = '代码单：allowed_paths=%s｜意图=%s%s' % (
        ','.join(files), reason, ('（%s）' % ev) if ev else '')
    if p.get('acceptance'):
        extra += ['--acceptance', p['acceptance']]
        detail += '｜acceptance=%s' % p['acceptance']
    return extra, detail


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description='会议决议（复盘「四、建议动作」表）→ D 单 → 批 → 建单')
    ap.add_argument('--review', required=True, help='复盘文件路径（work/council/review_YYYYMMDD.md）')
    ap.add_argument('--apply', action='store_true', help='真写队列/真建单（默认 dry-run）')
    ap.add_argument('--only', default='', help='只派第 N 条（逗号分隔，如 1,3）')
    ap.add_argument('--meeting', default='', help='会议 id；缺省从文件名推 REVIEW-YYYYMMDD')
    ap.add_argument('--queue', default='', help='队列文件（验收/隔离用）')
    ap.add_argument('--project', default='', help='建卡时挂的项目线（缺省 general；见 project_supported）')
    ap.add_argument('--only-level', default=','.join(AUTO_LEVELS),
                    help='自动批准/建单的定级范围，默认 L1,L2（L3 恒定不批）')
    ap.add_argument('--devtask', dest='devtask', action='store_true', default=True,
                    help='建完卡自动 dispatch --devtask（默认开）')
    ap.add_argument('--no-devtask', dest='devtask', action='store_false',
                    help='只批准、不建单（dry-run 与隔离测试用）')
    ap.add_argument('--agent', default='',
                    help='devtask 建单的 AGENT_NAME（默认取该卡承接席码，见 dispatch_agent）')
    ap.add_argument('--dispatch-script', default='',
                    help='隔离专用：把 dispatch_task.py 换成替身脚本（不建真单），慎用')
    ap.add_argument('--code-cards', action='store_true',
                    help='把「动作」列里反引号文件解析成 allowed_paths，落代码单（默认关）')
    ap.add_argument('--json', action='store_true')
    args = ap.parse_args(argv)

    rv = Path(args.review)
    if not rv.is_absolute():
        rv = ROOT / rv
    if not rv.exists():
        say('复盘文件不存在: %s' % rv)
        return 2

    script = Path(args.dispatch_script) if args.dispatch_script else (TOOLS / 'dispatch_task.py')
    if not script.is_file():
        say('dispatch 脚本不存在: %s' % script)
        return 2
    isolated = script.resolve() != (TOOLS / 'dispatch_task.py').resolve()

    levels = tuple(x.strip().upper() for x in args.only_level.split(',') if x.strip())
    if not levels:
        levels = AUTO_LEVELS
    if any(lv in NEVER_AUTO_LEVELS for lv in levels):
        say('注意：L3 恒定不自动批准（老田署批），--only-level 里的 L3 会被忽略')

    proj = (args.project or '').strip() or 'general'
    proj_ok, proj_note = project_supported(proj)
    proj_tag = '' if proj_ok else '（非 general 且未登记，dispatch 将跳过）'
    if proj_ok and proj.lower() == 'general':
        proj_tag = '（devtask 缺省路径，放行）'

    seg = _read_section(rv, r'## 四、建议动作')
    if not seg:
        seg = _read_section(rv, r'## 四、')
    rows = parse_action_table(seg)
    if not rows:
        say('未从「四、建议动作」解析到动作行（表头需含「动作」与「负责席位」）')
        return 3

    meeting_id = args.meeting or ('REVIEW-' + re.sub(r'\D', '', rv.stem)[:8])
    only = set(x.strip() for x in args.only.split(',') if x.strip())

    say('会议来源: %s' % meeting_id)
    say('解析到 %d 条动作；%s\n' % (len(rows), '只派 %s' % sorted(only) if only else '全部'))
    say('推进策略: approve=%s（仅审批人 %s）｜dispatch --devtask=%s｜项目线=%s%s'
          % (','.join(levels), AUTO_APPROVE_BY, 'on' if args.devtask else 'off',
             proj, proj_tag))
    if isolated:
        say('[隔离模式] dispatch 走替身脚本 %s —— 不产生真实任务单' % script)

    plan = []
    for i, r in enumerate(rows, 1):
        if only and str(i) not in only:
            continue
        prof, note = resolve_assignee(r['who_raw'])
        files = r.get('files') or []
        plan.append({'idx': i, 'act': r['act'], 'who_raw': r['who_raw'],
                     'acc': r['acc'], 'assignee': prof, 'note': note,
                     'files': files, 'files_notes': r.get('files_notes') or [],
                     'acceptance': r.get('acceptance') or '',
                     'intent': classify_intent(r['act'])})

    for p in plan:
        flag = '✓' if p['assignee'] else '✗'
        say('%s #%d  %s' % (flag, p['idx'], p['act'][:90]))
        say('     负责: %s  → assignee=%s（%s）' % (p['who_raw'][:60] or '-',
                                                   p['assignee'] or '?', p['note']))
        if p['acc']:
            say('     验收: %s' % p['acc'][:90])
        if p.get('files') or p.get('files_notes'):
            say('     文件范围: %s%s' % (
                ', '.join(p.get('files') or []) or '（空）',
                ('  ｜ 丢弃: ' + '；'.join(p['files_notes'])) if p.get('files_notes') else ''))
        if p.get('acceptance'):
            say('     验收命令: %s' % p['acceptance'][:90])
        _v, _r, _e = p.get('intent') or ('report', 'no_modify_verb', '')
        say('     意图判定: %s（%s%s）' % (_v, _r, ('｜命中：%s' % _e) if _e else ''))
    ok_n = sum(1 for p in plan if p['assignee'])
    say('\n可派 %d 条，不可派 %d 条' % (ok_n, len(plan) - ok_n))

    # ---------------- dry-run：逐条预演 approve / dispatch 计划 ----------------
    if not args.apply:
        say('\n=== 预演（dry-run，不写盘） ===')
        preview = []
        for p in plan[:]:
            if not p['assignee']:
                say('  ⊘ #%d 跳过（缺 assignee）' % p['idx'])
                continue
            desc = compose_desc(p['act'], p['acc'])
            argv = ['--desc', desc[:500], '--assignee', p['assignee'].upper(),
                    '--meeting', meeting_id, '--json']
            extra, extra_note = code_card_args(p, args.code_cards)
            if extra_note:
                say('       %s' % extra_note)
            argv += extra
            if args.project:
                argv += ['--project', args.project]
            argv += ['--dry-run']
            if args.queue:
                argv += ['--queue', args.queue]
            r = _run(script, argv, dispatch_agent(p['assignee'], args.agent))
            rec = _parse_propose_json(r)
            if not rec:
                _why = LAST_PARSE_ERROR or _first_line(r)
                say('  ✗ #%d 预演失败 rc=%d %s' % (p['idx'], r.returncode, _why))
                preview.append({'idx': p['idx'], 'error': _first_line(r)})
                continue
            if 'skipped' in rec:      # 去重命中
                say('  ⊘ #%d 重复单 %s（当前 %s）' % (p['idx'], rec.get('tid'), rec.get('status')))
                preview.append({'idx': p['idx'], 'tid': rec.get('tid'), 'skipped': rec['skipped']})
                continue
            tid, lv, apv = rec.get('tid'), rec.get('level'), rec.get('approver')
            dec = decide(lv, apv, levels, args.devtask, proj_ok, proj_note)
            say('  #%d 拟 %s（%s/审批 %s）'
                  % (p['idx'], tid, lv or '?', apv or '?'))
            say('       将会 approve : %s（%s）'
                  % ('是' if dec['approve'] else '否', dec['approve_why']))
            say('       将会 dispatch: %s（%s）'
                  % ('是' if dec['dispatch'] else '否', dec['dispatch_why']))
            preview.append({'idx': p['idx'], 'tid': tid, 'level': lv, 'approver': apv,
                            'approve': dec['approve'], 'dispatch': dec['dispatch'],
                            'approve_why': dec['approve_why'], 'dispatch_why': dec['dispatch_why']})
        say('\n[dry] 未写盘。真派请加 --apply（注：dry 的单号是该队列当前下一个号，'
              '逐条预演不会递增，真派才递增）')
        if args.json:
            print(json.dumps({'meeting_id': meeting_id, 'apply': False, 'plan': preview},
                             ensure_ascii=False, indent=1))
        return 0

    if ok_n == 0:
        say('\n没有可派的条目（全部缺 assignee），不写盘')
        return 4

    # ---------------- 真派：建卡 → 批 → 建单 ----------------
    say('\n=== 真派（建卡 → 批 → 建单） ===')
    made = []
    for p in plan:
        if not p['assignee']:
            say('  ⊘ #%d 跳过（缺 assignee）' % p['idx'])
            made.append({'idx': p['idx'], 'skipped': '缺 assignee'})
            continue
        desc = compose_desc(p['act'], p['acc'])
        argv = ['--desc', desc[:500], '--assignee', p['assignee'].upper(),
                '--meeting', meeting_id, '--json']
        extra, extra_note = code_card_args(p, args.code_cards)
        if extra_note:
            say('       %s' % extra_note)
        argv += extra
        if args.project:
            argv += ['--project', args.project]
        if args.queue:
            argv += ['--queue', args.queue]
        agent = dispatch_agent(p['assignee'], args.agent)
        r = _run(script, argv, agent)
        rec = _parse_propose_json(r)
        if not rec:
            say('  ✗ #%d 建卡失败 rc=%d %s' % (p['idx'], r.returncode, _first_line(r)))
            made.append({'idx': p['idx'], 'rc': r.returncode, 'out': _first_line(r)})
            continue
        if 'skipped' in rec:
            say('  ⊘ #%d 重复单 %s（%s，当前 %s）'
                  % (p['idx'], rec.get('tid'), rec['skipped'], rec.get('status')))
            made.append({'idx': p['idx'], 'tid': rec.get('tid'), 'skipped': rec['skipped']})
            continue

        tid, lv, apv = rec.get('tid'), rec.get('level'), rec.get('approver')
        dec = decide(lv, apv, levels, args.devtask, proj_ok, proj_note)
        row = {'idx': p['idx'], 'tid': tid, 'level': lv, 'approver': apv,
               'approve': False, 'dispatch': False}
        say('  + #%d %s（%s/审批 %s）' % (p['idx'], tid, lv or '?', apv or '?'))

        # ① approve
        if dec['approve']:
            a = ['--approve', tid, '--by', AUTO_APPROVE_BY,
                 '--why', '会议自动推进（%s）：%s 由 %s 署名' % (meeting_id, lv, AUTO_APPROVE_BY)]
            if args.queue:
                a += ['--queue', args.queue]
            ra = _run(script, a, agent)
            row['approve'], row['approve_rc'] = ra.returncode == 0, ra.returncode
            say('    approve  rc=%d  %s' % (ra.returncode, _first_line(ra)))
            if ra.returncode != 0:
                row['dispatch_why'] = 'approve 失败，未建单'
        else:
            row['approve_why'] = dec['approve_why']
            say('    ⊘ 不批：%s' % dec['approve_why'])

        # ② dispatch --devtask
        if dec['dispatch'] and row['approve']:
            d = ['--dispatch', tid, '--devtask', '--apply']
            if args.queue:
                d += ['--queue', args.queue]
            rd = _run(script, d, agent)
            row['dispatch'], row['dispatch_rc'] = rd.returncode == 0, rd.returncode
            row['dispatch_out'] = _first_line(rd)
            say('    dispatch rc=%d  %s' % (rd.returncode, _first_line(rd)))
        else:
            # dec['dispatch'] 为真但 approve 失败时，原因已在上面写好，别覆盖
            row['dispatch_why'] = row.get('dispatch_why') or dec['dispatch_why']
            say('    ⊘ 不建单：%s' % row['dispatch_why'])
        made.append(row)

    done_a = sum(1 for m in made if m.get('approve'))
    done_d = sum(1 for m in made if m.get('dispatch'))
    say('\n完成 %d 条：已批 %d ｜ 已建单 %d ｜ 跳过 %d'
          % (len(made), done_a, done_d,
             sum(1 for m in made if m.get('skipped'))))
    if args.json:
        print(json.dumps({'meeting_id': meeting_id, 'apply': True, 'made': made,
                          'skipped': [p['idx'] for p in plan if not p['assignee']]},
                         ensure_ascii=False, indent=1))
    return 0


if __name__ == '__main__':
    sys.exit(main())
