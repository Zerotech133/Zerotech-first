# -*- coding: utf-8 -*-
"""对账：台面投影值 vs 源账本真值（只读，2026-11-25）。

每个指标三列：投影值（data.json）/ 源真值（直接读账本）/ 差异。
差异非空就是"台面在骗人"，先修数据再谈产出。
"""
import json
import os
import time
from pathlib import Path

REPO = Path(r'C:\项目\老田的AI助手')
DATA = REPO / 'portal' / 'static' / 'console' / 'data.json'
ORG = REPO / 'agent_platform' / 'registry' / 'org.json'
TASKS = REPO / '.worktrees' / 'tasks.json'
CARDS = REPO / 'work' / 'zhuge_challenge' / 'cards.jsonl'
QUEUE = REPO / 'work' / 'p1' / 'dispatch_queue.jsonl'

rows = []


def row(name, proj, real, note=''):
    """proj == '-' 表示「仅参考」项（源侧独有计数，投影不承诺），不参与不一致判定。

    2026-11-25 踩过：这类项以前被算成「不一致」，让对账表虚报 4 项差异。
    """
    if str(proj) == '-':
        rows.append((name, proj, real, '参考', note))
        return
    same = (str(proj) == str(real))
    rows.append((name, proj, real, '一致' if same else '**不一致**', note))


def main():
    d = json.loads(DATA.read_text(encoding='utf-8'))
    print('data.json generated_at =', d.get('generated_at'),
          ' 文件 mtime =', time.strftime('%H:%M:%S', time.localtime(DATA.stat().st_mtime)))

    # ---------- 1 编制 ----------
    org = json.loads(ORG.read_text(encoding='utf-8'))
    ids = []
    for dep in org.get('departments') or []:
        for p in dep.get('agent_profiles') or []:
            a = str(p.get('agent_id') or '').strip()
            if a:
                ids.append(a)
    uniq = set(ids)
    row('编制席位数', (d.get('seats_all') or {}).get('total'), len(uniq),
        '去重后 %d；重复 %d' % (len(uniq), len(ids) - len(uniq)))
    dup = [a for a in uniq if ids.count(a) > 1]
    if dup:
        rows.append(('  重复席位', '-', ','.join(dup[:5]), '**需查**', ''))

    # ---------- 2 任务 ----------
    tasks = json.loads(TASKS.read_text(encoding='utf-8'))
    n_total = len(tasks)
    dicts = {k: v for k, v in tasks.items() if isinstance(v, dict)}
    non_dict = [k for k, v in tasks.items() if not isinstance(v, dict)]
    row('任务总数', (d.get('tasks') or {}).get('total'), n_total)
    row('可聚合任务数（dict）', '-', len(dicts), '跳过 %d 条非 dict' % len(non_dict))
    if non_dict:
        rows.append(('  非 dict 任务样例', '-', ','.join(non_dict[:3]), '**需查**', ''))

    st = {}
    for v in dicts.values():
        s = str(v.get('status') or 'None')
        st[s] = st.get(s, 0) + 1
    proj_st = (d.get('tasks') or {}).get('by_status') or {}
    for k in sorted(set(list(st) + list(proj_st)), key=lambda x: -st.get(x, 0)):
        row('  状态 %s' % k, proj_st.get(k, 0), st.get(k, 0))

    # ---------- 3 质询卡 ----------
    events = [json.loads(x) for x in CARDS.read_text(encoding='utf-8').splitlines() if x.strip()]
    created = {e['card_id'] for e in events if e.get('event') == 'created'}
    fold = {}
    for e in events:
        cid = e.get('card_id')
        if not cid:
            continue
        if e.get('event') == 'created':
            fold[cid] = 'open'
        elif e.get('event') == 'answered':
            fold[cid] = 'answered'
        elif e.get('event') == 'closed':
            fold[cid] = 'closed'
    cnt = {}
    for s in fold.values():
        cnt[s] = cnt.get(s, 0) + 1
    c = d.get('cards') or {}
    row('质询卡总数', c.get('total'), len(fold), 'created 事件 %d' % len(created))
    for k in ('open', 'answered', 'closed'):
        row('  卡 %s' % k, c.get(k, 0), cnt.get(k, 0))
    row('  事件行数', '-', len(events))

    # ---------- 4 派单队列 ----------
    if QUEUE.is_file():
        qev = [json.loads(x) for x in QUEUE.read_text(encoding='utf-8').splitlines() if x.strip()]
        qstate = {}
        for e in qev:
            t = e.get('tid')
            if t:
                qstate[t] = e.get('event')
        q = d.get('dispatch') or {}
        row('派单条数', q.get('total'), len(qstate))
        row('  派单事件行数', '-', len(qev))
    else:
        row('派单条数', (d.get('dispatch') or {}).get('total'), 0, '队列文件不存在')

    # ---------- 5 运转面 ----------
    surf = d.get('surface') or {}
    srows = surf.get('rows') or []
    tally = surf.get('tally') or {}
    real_tally = {}
    for r in srows:
        s = r.get('state')
        real_tally[s] = real_tally.get(s, 0) + 1
    for k in sorted(set(list(tally) + list(real_tally))):
        row('  运转 %s' % k, tally.get(k, 0), real_tally.get(k, 0))

    # ---------- 6 组织树 ----------
    t = d.get('org_tree') or {}
    flat = []

    def walk(l):
        for x in l or []:
            flat.append(x)
            walk(x.get('children'))
    walk(t.get('roots'))
    row('组织树节点', len(flat), len(uniq))
    row('组织树悬空', len(t.get('dangling') or []), 0, 'reports_to 指不到')
    ids_in_tree = {x.get('agent_id') for x in flat}
    missing = uniq - ids_in_tree
    row('  树缺的席位', len(missing), 0, ','.join(sorted(missing)[:5]) or '无')

    # ---------- 7 资产 ----------
    counts = d.get('counts') or {}
    for k, v in counts.items():
        row('资产 %s' % k, v, len((d.get('assets') or {}).get(k) or []))

    # ---------- 输出 ----------
    print()
    print('%-26s %-10s %-10s %-10s %s' % ('指标', '投影', '源真值', '判定', '备注'))
    print('-' * 96)
    bad = 0
    for name, proj, real, verdict, note in rows:
        if verdict.startswith('**'):
            bad += 1
        print('%-26s %-10s %-10s %-10s %s' % (name, proj, real, verdict, note))
    print('-' * 96)
    print('共 %d 项，不一致 %d 项' % (len(rows), bad))
    return bad


if __name__ == '__main__':
    raise SystemExit(0 if main() == 0 else 1)
