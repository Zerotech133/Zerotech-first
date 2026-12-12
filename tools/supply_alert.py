#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""kanban 工作供给断流告警（R4）。

判据（三条件同时成立 = 供给断流）：
    ready == 0                        # 当下无可派
    AND created_24h == 0              # 过去 24h 没建过卡（供给停了）
    AND (blocked + todo) >= 1         # 板子在用（有活压着），不是空库/未启用

去重状态机（形态的关键）：
    首次满足 → 发告警（latched）
    之后 → 抑制，直到状态解除（ready > 0 或 created_24h > 0）才复位

为什么不用 `completed_24h > 0`（初版判据）：
    事故期 12-04~12-08 的 completed_24h 每天都是 0。把它设成必要条件，
    等于要求「断流必须发生在干活的当天」——恰好漏掉它要抓的那次事故。

为什么必须做 archived/cancelled 修正：
    归档/取消**不写 task_events**（实测本库 44 张 archived 里 8 张无 archived 事件）。
    不修正会把归档卡算成 ready，凭空造出「N 张 ready 没派」的假警报。

只读保证：kanban.db 一律 `file:...?mode=ro`；运行前后比对 mtime + size，不一致即报错。

用法：
    python supply_alert.py --asof "2026-12-04 10:00"        # 单次求值（会推进状态文件）
    python supply_alert.py --history 2026-11-20 2026-12-12  # 逐日回放（默认用临时状态）
    python supply_alert.py --self-test                      # 四条反例 + 全窗口基准
    python supply_alert.py --dump-state / --reset-state
    python supply_alert.py --dry-run                        # 只求值不改状态文件

退出码：
    0   已求值，无新告警（健康 或 抑制中）
    10  已求值，**新发告警**（告警语义，不是失败；见 issue-243 同类口径）
    3   关闭开关生效，跳过（已留痕）
    1   出错
"""
from __future__ import annotations

import argparse
import datetime as _dt
import json
import os
import re
import sqlite3
import subprocess
import sys
from collections import Counter

KANBAN_DB = r'C:\Users\t\.hermes\kanban.db'
STATE_FILE = r'C:\Users\t\.hermes\kanban\supply_alert_state.json'
ALERT_LOG = r'C:\Users\t\.hermes\logs\supply_alert.log'
CONFIG_YAML = r'C:\Users\t\.hermes\config.yaml'

# R4-b：告警的收件处（老田的飞书私聊）。lark-cli 已全量授权。
LARK_CLI = r'C:\Users\t\.local\bin\lark-cli.cmd'
# open_id 是**按应用**发号的：本机默认应用 cli_aa74f6de54badccd 下，田峰 =
# ou_bac7941f41fe6df87ede4f153bf7e55c。用另一个应用的 ou_（如 ou_50a95455…）
# 会报 99992361 open_id cross app —— 2026-12-12 实测。
ALERT_OPEN_ID = 'ou_bac7941f41fe6df87ede4f153bf7e55c'
NOTIFY_TIMEOUT_S = 40

DAY = 86400
# 归档修正的静默门槛：卡的最后一条事件若比评估时刻早 ≥12h，才允许用 tasks.status 覆盖
#ifndef TERMINAL_SILENCE_GUARD
TERMINAL_SILENCE_GUARD = 12 * 3600
#endif

EXIT_OK, EXIT_ALERT, EXIT_DISABLED, EXIT_ERROR = 0, 10, 3, 1


# ---------------------------------------------------------------- 求值
def _db_fingerprint(path):
    st = os.stat(path)
    return (st.st_size, int(st.st_mtime_ns))


class Evaluator:
    """一次性把事件读进内存，反复在任意时刻求值（回放用）。"""

    def __init__(self, db_path=KANBAN_DB):
        self.db_path = db_path
        self.before = _db_fingerprint(db_path)
        uri = 'file:%s?mode=ro' % db_path.replace('\\', '/')
        con = sqlite3.connect(uri, uri=True)
        con.row_factory = sqlite3.Row
        self.actual = {r['id']: r['status'] for r in con.execute("SELECT id,status FROM tasks")}
        self.links = con.execute("SELECT parent_id, child_id FROM task_links").fetchall()
        self.titles = {r['id']: (r['assignee'], r['block_kind'], r['title'])
                       for r in con.execute("SELECT id,assignee,block_kind,title FROM tasks")}
        self.events = []
        for r in con.execute("SELECT task_id,kind,payload,created_at FROM task_events ORDER BY id"):
            try:
                p = json.loads(r['payload']) if r['payload'] else {}
            except Exception:
                p = {}
            self.events.append((int(r['created_at']), r['task_id'], r['kind'], p))
        con.close()
        self.after = _db_fingerprint(db_path)
        if self.before != self.after:
            raise RuntimeError('kanban.db 在读取期间发生变化（mtime/size 不一致）；只读保证被破坏')

    # -- 事件 -> 状态映射
    def snapshot(self, cut):
        state = {}
        last_ev = {}
        for t, tid, k, p in self.events:
            if t >= cut:
                break
            last_ev[tid] = t
            if k == 'created':
                state[tid] = p.get('status') or 'ready'
            elif k in ('claimed', 'spawned', 'worker_bound', 'heartbeat', 'owner_admitted'):
                # 必须**赋值**而不是 setdefault：卡可以从 ready 变成 claimed，
                # setdefault 会让它永远停在 ready（t37 实测：2 张 running 被算成 ready）。
                if state.get(tid) not in ('done', 'archived', 'cancelled'):
                    state[tid] = 'running'
            elif k == 'completed':
                state[tid] = 'done'
            elif k in ('archived', 'cancelled'):
                state[tid] = k
            elif k in ('blocked', 'gave_up'):
                state[tid] = 'blocked'
            elif k == 'promoted':
                state[tid] = 'ready'
            elif k == 'dependency_wait':
                state[tid] = 'todo'
            elif k == 'review_requested':
                state[tid] = 'review'
            elif k in ('crashed', 'timed_out', 'reclaimed', 'stale', 'spawn_failed', 'rate_limited'):
                state[tid] = p.get('retry_status') or 'ready'
            elif k == 'unblocked':
                state[tid] = p.get('status') or 'ready'
            elif k == 'status' and p.get('status'):
                state[tid] = p['status']
            elif k in ('changes_requested', 'review_reopened'):
                state[tid] = p.get('status') or 'ready'
        # archived/cancelled 修正（这两个终止态不写事件）
        for tid, st in list(state.items()):
            real = self.actual.get(tid)
            if real in ('archived', 'cancelled') and st not in ('archived', 'cancelled'):
                if cut - last_ev.get(tid, 0) >= TERMINAL_SILENCE_GUARD:
                    state[tid] = real
        return state

    def created_24h(self, cut):
        lo = cut - DAY
        return sum(1 for t, _, k, _ in self.events if k == 'created' and lo <= t < cut)

    def gate_cards(self, state, limit=3):
        """按「闸住的子卡数」降序返回 blocked 卡（把 R4 与 R1 合成一步）。"""
        n_child = Counter()
        for row in self.links:
            n_child[row['parent_id']] += 1
        out = []
        for tid, st in state.items():
            if st != 'blocked':
                continue
            n = n_child.get(tid, 0)
            if n <= 0:
                continue
            assignee, block_kind, title = self.titles.get(tid, (None, None, None))
            out.append(dict(task_id=tid, gated=n, assignee=assignee,
                            block_kind=block_kind, title=(title or '')[:60]))
        out.sort(key=lambda x: (-x['gated'], x['task_id']))
        return out[:limit]

    def evaluate(self, cut):
        state = self.snapshot(cut)
        # 近实时求值：以 tasks.status 为准。
        # 事件回放只能近似历史（t37 实测两处失真：①setdefault 不回写 running；
        # ②有些卡被标 done 却没有 completed 事件）。当前时刻的权威事实是状态列本身，
        # 回放只用于历史 cut（--history / --asof 过去时刻）。
        if abs(_now() - cut) <= 600:
            for tid, real in self.actual.items():
                state[tid] = real
        c = Counter(state.values())
        ready, blocked, todo = c.get('ready', 0), c.get('blocked', 0), c.get('todo', 0)
        created24 = self.created_24h(cut)
        fired = (ready == 0) and (created24 == 0) and ((blocked + todo) >= 1)
        return dict(
            asof=_fmt(cut), ready=ready, blocked=blocked, todo=todo,
            created_24h=created24, fired=fired,
            distribution=dict(sorted(c.items(), key=lambda x: -x[1])),
            gates=self.gate_cards(state) if fired else [],
        )


def _fmt(epoch):
    return _dt.datetime.fromtimestamp(int(epoch)).strftime('%Y-%m-%d %H:%M')


def _now():
    return int(_dt.datetime.now().timestamp())


# ---------------------------------------------------------------- 状态机
def load_state(path):
    if not os.path.isfile(path):
        return dict(v='supply_alert_state/v1', latched=False, since=None,
                    last_eval_at=None, last_alert_at=None, alerts=0, resets=0)
    # utf-8-sig：PowerShell 的 `Set-Content -Encoding utf8` 会写 BOM，
    # 带 BOM 的 JSON 会让 json.load 直接抛异常、整次求值崩掉（2026-12-12 t44 实测：
    # 「手工改 state 造一个 latched=true 来验复位」这个最自然的验证手法第一个就踩到它）。
    with open(path, encoding='utf-8-sig') as f:
        st = json.load(f)
    st.setdefault('latched', False)
    st.setdefault('alerts', 0)
    st.setdefault('resets', 0)
    return st


def save_state(path, st):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(st, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def step(state, ev):
    """推进状态机，返回 (action, state)。action ∈ emit / suppress / reset / idle。"""
    state = dict(state)
    state['last_eval_at'] = ev['asof']
    if ev['fired']:
        if state['latched']:
            return 'suppress', state
        state.update(latched=True, since=ev['asof'], last_alert_at=ev['asof'],
                     alerts=state.get('alerts', 0) + 1)
        return 'emit', state
    if state['latched']:
        state.update(latched=False, since=None, resets=state.get('resets', 0) + 1)
        return 'reset', state
    return 'idle', state


# ---------------------------------------------------------------- 告警体
def build_alert(ev):
    lines = [
        '【kanban 工作供给断流】',
        '',
        '判据：ready=0 ∧ created_24h=0 ∧ (blocked+todo)≥1',
        '实测：ready=%d  blocked=%d  todo=%d  created_24h=%d    asof=%s'
        % (ev['ready'], ev['blocked'], ev['todo'], ev['created_24h'], ev['asof']),
        '',
    ]
    if ev['gates']:
        g = ev['gates'][0]
        lines.append('先解：%s（%s，%s）闸住 %d 张 · %s'
                     % (g['task_id'], g['assignee'], g['block_kind'], g['gated'], g['title']))
        for x in ev['gates'][1:]:
            lines.append('次选：%s（%s，%s）闸住 %d 张 · %s'
                         % (x['task_id'], x['assignee'], x['block_kind'], x['gated'], x['title']))
    else:
        lines.append('先解：当前没有「闸住 ≥1 张」的 blocked 卡 —— 断流不是单卡闸门造成，需人判供给。')
    lines += [
        '',
        '说明：**这不是误报。** 空板本身就是断流；解开上面的闸门卡（或补建新卡）后，'
        '下一次求值会自动复位并停止告警。',
        '状态分布：%s' % json.dumps(ev['distribution'], ensure_ascii=False),
    ]
    return '\n'.join(lines)


def _ensure_streams():
    """pythonw.exe（计划任务用）没有控制台：sys.stdout/stderr 可能是 None。

    print() 在这种情况下会失败或静默丢字，而本脚本的 `NOTIFY message_id=` /
    `ERROR notify:` 都走 print —— 那正好是"告警有没有送达"的唯一线索。
    所以宁可把两条流接到告警日志上，也不能让 print 在发送前把流程打断。
    """
    if sys.stdout is not None and sys.stderr is not None:
        return
    try:
        os.makedirs(os.path.dirname(ALERT_LOG), exist_ok=True)
        fh = open(ALERT_LOG, 'a', encoding='utf-8', buffering=1)
    except Exception:
        fh = open(os.devnull, 'w', encoding='utf-8')
    if sys.stdout is None:
        sys.stdout = fh
    if sys.stderr is None:
        sys.stderr = fh


def _append_log(text):
    try:
        os.makedirs(os.path.dirname(ALERT_LOG), exist_ok=True)
        with open(ALERT_LOG, 'a', encoding='utf-8') as f:
            f.write(text.rstrip() + '\n')
    except Exception:
        pass


def _send_feishu(body, timeout=NOTIFY_TIMEOUT_S):
    """R4-b：把告警体**原样**发到老田的飞书私聊。

    返回 message_id（成功）或 None（失败）。**失败只打 ERROR 行，绝不改退出码** ——
    否则「通知失败」会被看板记成「告警失败」，把两种故障混成一种。
    """
    try:
        p = subprocess.run(
            [LARK_CLI, 'im', '+messages-send', '--as', 'bot',
             '--user-id', ALERT_OPEN_ID, '--text', body],
            capture_output=True, text=True, encoding='utf-8', errors='replace',
            timeout=timeout, stdin=subprocess.DEVNULL,
        )
    except Exception as exc:
        print(f'ERROR notify: {type(exc).__name__}: {exc}', file=sys.stderr)
        return None
    if p.returncode != 0:
        print(f'ERROR notify: lark-cli rc={p.returncode} '
              f'{(p.stderr or "").strip()[:300]}', file=sys.stderr)
        return None
    try:
        d = json.loads(p.stdout or '{}')
    except Exception:
        print('ERROR notify: lark-cli 返回非 JSON', file=sys.stderr)
        return None
    if not d.get('ok'):
        print(f'ERROR notify: ok=false {json.dumps(d, ensure_ascii=False)[:300]}', file=sys.stderr)
        return None
    mid = (d.get('data') or {}).get('message_id')
    print(f'NOTIFY message_id={mid}')
    return mid


# ---------------------------------------------------------------- 关闭开关
def switch_enabled(config_path=CONFIG_YAML):
    """读 kanban.supply_alert.enabled，缺省 True。无法解析时 fail-open 并留痕。"""
    if not os.path.isfile(config_path):
        return True, 'config 不存在 → 缺省启用'
    try:
        with open(config_path, encoding='utf-8', errors='replace') as f:
            txt = f.read()
    except OSError as e:
        return True, 'config 读取失败(%s) → fail-open' % e
    # 只做最小解析：在 kanban: 段落里找 supply_alert.enabled
    m = re.search(r'^\s*supply_alert\s*:\s*$(?P<body>(?:\n\s+.*)*)', txt, re.M)
    if m:
        e = re.search(r'^\s+enabled\s*:\s*(\S+)', m.group('body'), re.M)
        if e:
            val = e.group(1).strip().lower()
            return (val not in ('false', 'no', '0')), 'config: kanban.supply_alert.enabled=%s' % val
    e = re.search(r'^\s*supply_alert_enabled\s*:\s*(\S+)', txt, re.M)
    if e:
        val = e.group(1).strip().lower()
        return (val not in ('false', 'no', '0')), 'config: kanban.supply_alert_enabled=%s' % val
    return True, 'config 未配置 → 缺省启用'


# ---------------------------------------------------------------- 命令
def _parse_asof(s, default_hour=10):
    s = s.strip()
    for fmt in ('%Y-%m-%d %H:%M', '%Y-%m-%dT%H:%M', '%Y-%m-%d'):
        try:
            d = _dt.datetime.strptime(s, fmt)
            if fmt == '%Y-%m-%d':
                d = d.replace(hour=default_hour, minute=0)
            return int(d.timestamp())
        except ValueError:
            continue
    raise SystemExit('无法解析时间：%r（试 "2026-12-04 10:00" 或 "2026-12-04"）' % s)


def cmd_asof(args, ev_obj):
    cut = _parse_asof(args.asof)
    ev = ev_obj.evaluate(cut)
    state_path = args.state or STATE_FILE          # 单次求值默认写生产状态
    st = load_state(state_path)
    action, st = step(st, ev)
    notify = getattr(args, 'notify', False)

    print(json.dumps(dict(action=action, **{k: v for k, v in ev.items() if k != 'distribution'}),
                     ensure_ascii=False, indent=1))

    body = build_alert(ev) if action == 'emit' else None
    if body:
        print('\n' + body)

    delivered = True
    if action == 'emit' and not args.dry_run:
        _append_log('[%s] EMIT\n%s' % (ev['asof'], body))
        if notify:
            delivered = _send_feishu(body) is not None
            if not delivered:
                # 关键：发送失败 **不 latch**。否则一次通知故障就把这条事故永久
                # 静默掉 —— 那正是 R4 要消灭的「零信号」。退出码仍是 10（告警语义）。
                print('ERROR notify: 未送达 ⇒ 不 latch，下次求值会重发（退出码仍 10）',
                      file=sys.stderr)

    if not args.dry_run and delivered:
        save_state(state_path, st)

    if action == 'emit':
        return EXIT_ALERT
    if action == 'reset':
        print('\n（状态复位：ready>0 或 created_24h>0，停止告警）')
    return EXIT_OK


def cmd_history(args, ev_obj):
    start = _dt.datetime.strptime(args.history[0], '%Y-%m-%d').date()
    end = _dt.datetime.strptime(args.history[1], '%Y-%m-%d').date()
    # 回放默认用临时状态：绝不能踩生产状态文件，否则回放算出来的 alerts 计数
    # 会被未来的定时任务当成「已经告过了」而永久抑制。要写生产必须显式加
    # --allow-prod-state，这是刻意的摩擦。
    state_path = args.state or os.path.join(os.environ.get('TEMP', '.'), 'supply_alert_hist.json')
    if (os.path.abspath(state_path) == os.path.abspath(STATE_FILE)) and not args.allow_prod_state:
        print('拒绝：--history 指向生产状态文件 %s；这是回放，不能改生产状态。'
              '确需如此请加 --allow-prod-state。' % STATE_FILE)
        return EXIT_ERROR
    if os.path.isfile(state_path) and not args.keep_state:
        os.remove(state_path)
    st = load_state(state_path)
    d = start
    fired_days = []
    print('%-12s %-4s %6s %7s %5s %11s  %-28s' %
          ('日期', '星期', 'ready', 'blocked', 'todo', 'created24h', '决定'))
    while d <= end:
        cut = int(_dt.datetime(d.year, d.month, d.day, args.hour, 0).timestamp())
        ev = ev_obj.evaluate(cut)
        action, st = step(st, ev)
        if action == 'emit':
            fired_days.append(d.isoformat())
        wd = ['周一', '周二', '周三', '周四', '周五', '周六', '周日'][d.weekday()]
        mark = {'emit': '★ 发告警', 'suppress': '（抑制）', 'reset': '→ 复位', 'idle': ''}[action]
        print('%-12s %-4s %6d %7d %5d %11d  %-28s' %
              (d.isoformat(), wd, ev['ready'], ev['blocked'], ev['todo'], ev['created_24h'], mark))
        d += _dt.timedelta(days=1)
    save_state(state_path, st)
    print('\n报警天数 = %d  %s' % (len(fired_days), fired_days))
    return EXIT_ALERT if fired_days else EXIT_OK


BENCHMARKS = [
    # (asof, expect_fired, expect_ready, expect_blocked, expect_todo, expect_created24, note)
    ('2026-12-04 10:00', True, 0, 16, 4, 0, '事故期首日：必须报'),
    ('2026-12-06 10:00', True, 0, 16, 4, 0, '条件仍成立（当日不报是「抑制」，不是条件不成立）'),
    ('2026-11-23 10:00', False, 0, 0, 0, 0, '空库：blocked=0 todo=0 → 不报'),
    # 2026-12-12 t37：ready 期望由 1 改为 0 —— 旧值是 setdefault 缺陷下的假读数（claimed 不回写 running）。
    # 「不报」的结论不变，且现在由 created24h=42 单独立住。
    ('2026-12-02 10:00', False, 0, 16, 4, 42, '当天还在补货（created24h=42）→ 不报'),
]


def cmd_self_test(args, ev_obj):
    ok = True
    print('=== 反例基准（逐条：条件求值）===')
    for asof, exp_fire, er, eb, et, ec, note in BENCHMARKS:
        ev = ev_obj.evaluate(_parse_asof(asof))
        got = (ev['fired'], ev['ready'], ev['blocked'], ev['todo'], ev['created_24h'])
        want = (exp_fire, er, eb, et, ec)
        good = got == want
        ok &= good
        print('%s %-18s fired=%-5s ready=%-2d blocked=%-2d todo=%-2d created24h=%-2d   %s'
              % ('PASS' if good else 'FAIL', asof, ev['fired'], ev['ready'],
                 ev['blocked'], ev['todo'], ev['created_24h'], note))
        if not good:
            print('     期望 %s 实得 %s' % (want, got))

    # 第 5 条：把「12-06 不报」做成**动作**断言（不是条件断言）
    print()
    print('=== 反例基准（动作断言）：12-04~12-06 连跑三天的实际决定 ===')
    p = os.path.join(os.environ.get('TEMP', '.'), 'supply_alert_action.json')
    if os.path.isfile(p):
        os.remove(p)
    st = load_state(p)
    acts = {}
    for day in ('2026-12-04', '2026-12-05', '2026-12-06'):
        cut = _parse_asof(day + ' 10:00')
        a, st = step(st, ev_obj.evaluate(cut))
        acts[day] = a
    want_acts = {'2026-12-04': 'emit', '2026-12-05': 'suppress', '2026-12-06': 'suppress'}
    good5 = acts == want_acts
    ok &= good5
    print('%s %s   （要求 12-06 决定=suppress，而非 emit）'
          % ('PASS' if good5 else 'FAIL', acts))
    if not good5:
        print('     期望 %s' % want_acts)

    print()
    print('=== 全窗口 11-20~12-12 逐日回放（去重状态机）===')
    state_path = os.path.join(os.environ.get('TEMP', '.'), 'supply_alert_selftest.json')
    if os.path.isfile(state_path):
        os.remove(state_path)
    st = load_state(state_path)
    d = _dt.date(2026, 11, 20)
    fired = []
    while d <= _dt.date(2026, 12, 12):
        cut = int(_dt.datetime(d.year, d.month, d.day, 10, 0).timestamp())
        ev = ev_obj.evaluate(cut)
        action, st = step(st, ev)
        if action == 'emit':
            fired.append(d.isoformat())
        d += _dt.timedelta(days=1)
    want = ['2026-12-04', '2026-12-10', '2026-12-12']
    good = fired == want
    ok &= good
    print('%s 报警天数=%d  %s' % ('PASS' if good else 'FAIL', len(fired), fired))
    if not good:
        print('     期望 %s' % want)

    print()
    print('=== 告警体：最大闸门卡（R4 与 R1 的合成点）===')
    ev12_04 = ev_obj.evaluate(_parse_asof('2026-12-04 10:00'))
    g0 = ev12_04['gates'][0] if ev12_04['gates'] else None
    good7 = bool(g0) and g0['task_id'] == 't_7cc1ece8' and g0['gated'] == 4 and g0['assignee'] == 'acad1'
    ok &= good7
    print('%s 12-04 的 top1 闸门卡：%s' % ('PASS' if good7 else 'FAIL',
          ('%s gated=%s assignee=%s' % (g0['task_id'], g0['gated'], g0['assignee'])) if g0 else 'None'))
    if not good7:
        print('     期望 t_7cc1ece8 gated=4 assignee=acad1')
    # 非断流日不应产出 gates（避免「沉默地空 top3」）
    ev12_02 = ev_obj.evaluate(_parse_asof('2026-12-02 10:00'))
    good8 = (not ev12_02['fired']) and ev12_02['gates'] == []
    ok &= good8
    print('%s 12-02（不报的日子）gates=%s（应为空）' % ('PASS' if good8 else 'FAIL', ev12_02['gates']))

    print()
    print('=== 关闭开关解析 ===')
    for label, txt, exp in [
        ('未配置 → 启用', 'kanban:\n  max_spawn: 2\n', True),
        ('supply_alert.enabled: false → 关闭', 'kanban:\n  supply_alert:\n    enabled: false\n', False),
        ('supply_alert.enabled: true → 启用', 'kanban:\n  supply_alert:\n    enabled: true\n', True),
    ]:
        p2 = os.path.join(os.environ.get('TEMP', '.'), 'supply_alert_cfg.yml')
        with open(p2, 'w', encoding='utf-8') as f:
            f.write(txt)
        got, why = switch_enabled(p2)
        good6 = got == exp
        ok &= good6
        print('%s %-38s → enabled=%-5s (%s)' % ('PASS' if good6 else 'FAIL', label, got, why))

    print()
    print('=== 只读保证 ===')
    ro = ev_obj.before == ev_obj.after
    ok &= ro
    print('%s kanban.db mtime/size 前后一致：%s' % ('PASS' if ro else 'FAIL', ev_obj.before))
    print()
    print('总计：%s' % ('PASS 全部通过' if ok else 'FAIL 有未通过项'))
    return EXIT_OK if ok else EXIT_ERROR


def main(argv=None):
    _ensure_streams()      # pythonw：先把 stdout/stderr 接住，否则 NOTIFY 行会丢
    ap = argparse.ArgumentParser(description='kanban 工作供给断流告警（R4）')
    ap.add_argument('--db', default=KANBAN_DB)
    ap.add_argument('--state', default=None,
                    help='状态文件路径；--asof 缺省写生产路径，--history 缺省写临时文件')
    ap.add_argument('--asof', help='"2026-12-04 10:00" 或 "2026-12-04"')
    ap.add_argument('--history', nargs=2, metavar=('START', 'END'))
    ap.add_argument('--hour', type=int, default=10, help='回放取时点（默认 10 点）')
    ap.add_argument('--keep-state', action='store_true', help='回放时保留既有临时状态')
    ap.add_argument('--allow-prod-state', action='store_true',
                    help='允许 --history 写生产状态文件（危险，刻意加摩擦）')
    ap.add_argument('--self-test', action='store_true')
    ap.add_argument('--dry-run', action='store_true', help='求值但不写状态文件')
    ap.add_argument('--dump-state', action='store_true')
    ap.add_argument('--reset-state', action='store_true')
    ap.add_argument('--notify', action='store_true',
                    help='告警时把告警体原样发到飞书私聊（不加则只打印+落日志）')
    ap.add_argument('--ignore-switch', action='store_true', help='自测/回放时忽略关闭开关')
    args = ap.parse_args(argv)

    if args.dump_state:
        print(json.dumps(load_state(args.state), ensure_ascii=False, indent=1))
        return EXIT_OK
    if args.reset_state:
        if os.path.isfile(args.state):
            os.remove(args.state)
            print('已删除状态文件：%s' % args.state)
        else:
            print('状态文件不存在，无需删除：%s' % args.state)
        return EXIT_OK

    enabled, why = switch_enabled()
    if not enabled and not args.ignore_switch and not args.self_test:
        msg = '[%s] SKIP：关闭开关生效（%s）' % (_fmt(_dt.datetime.now().timestamp()), why)
        print(msg)
        _append_log(msg)          # 关闭必须留痕
        return EXIT_DISABLED
    if not enabled and args.self_test and not args.ignore_switch:
        print('（自测：检测到关闭开关 %s，但自测仍执行，不触碰生产状态）' % why)

    ev_obj = Evaluator(args.db)
    if args.self_test:
        return cmd_self_test(args, ev_obj)
    if args.history:
        return cmd_history(args, ev_obj)
    if args.asof:
        return cmd_asof(args, ev_obj)
    ap.print_help()
    return EXIT_ERROR


if __name__ == '__main__':
    sys.exit(main())
