# -*- coding: utf-8 -*-
"""账本质量审计（2026-11-25）：投影对账已全过，这一层查源数据本身可不可信。

四本账各查一种"数字好看但没意义"的病：
  A 任务：done 但没产出 / desc 为空 / aborted 里的僵尸
  B 质询卡：answered 但是乱码、测试文本、模板套话
  C 建议：29 条里有多少是同一件事拆成三条
  D 席位：空转判据是否冤枉了"活干完了"的席
"""
import json
import re
from collections import Counter
from pathlib import Path

REPO = Path(r'C:\项目\老田的AI助手')
TASKS = REPO / '.worktrees' / 'tasks.json'
CARDS = REPO / 'work' / 'zhuge_challenge' / 'cards.jsonl'
DATA = REPO / 'portal' / 'static' / 'console' / 'data.json'


def sec(title):
    print('\n' + '=' * 78)
    print(title)
    print('=' * 78)


def main():
    stats = {}
    d = json.loads(DATA.read_text(encoding='utf-8'))

    # ---------- A 任务账本 ----------
    sec('A 任务账本（2287 条）')
    tasks = {k: v for k, v in json.loads(TASKS.read_text(encoding='utf-8')).items()
             if isinstance(v, dict)}
    done = {k: v for k, v in tasks.items() if v.get('status') == 'done'}
    print('done =', len(done))
    no_desc = [k for k, v in done.items() if not str(v.get('desc') or '').strip()]
    print('  done 但 desc 为空 =', len(no_desc))
    no_wt = [k for k, v in done.items() if not str(v.get('worktree') or '').strip()]
    print('  done 但没有 worktree 字段 =', len(no_wt))
    wt_missing = []
    for k, v in done.items():
        w = str(v.get('worktree') or '').strip()
        if w and not Path(w).is_dir():
            wt_missing.append(k)
    print('  done 且 worktree 字段指向的目录已不存在 =', len(wt_missing),
          '（回收属正常，但也可能是"没真做"）')
    no_owner = [k for k, v in done.items() if not str(v.get('owner') or '').strip()]
    print('  done 但 owner 为空 =', len(no_owner))
    ab = {k: v for k, v in tasks.items() if v.get('status') == 'aborted'}
    ab_short = [k for k, v in ab.items() if len(str(v.get('desc') or '')) < 10]
    print('aborted =', len(ab), '；其中 desc <10 字 =', len(ab_short))
    # 同日建同日废（僵尸）
    same_day = 0
    for k, v in ab.items():
        c = str(v.get('created') or '')[:10]
        u = str(v.get('aborted_at') or v.get('updated') or '')[:10]
        if c and u and c == u:
            same_day += 1
    print('  aborted 里建单当天就废 =', same_day)
    stats.update(done_desc_empty=len(no_desc), done_no_worktree=len(no_wt),
                 done_owner_empty=len(no_owner), aborted_short=len(ab_short),
                 aborted_same_day=same_day, tasks_total=len(tasks))

    # ---------- B 质询卡答复质量 ----------
    sec('B 质询卡答复质量（35 张，answered 7）')
    events = [json.loads(x) for x in CARDS.read_text(encoding='utf-8').splitlines() if x.strip()]
    ans = [e for e in events if e.get('event') == 'answered']
    bucket = {}
    print('answered 事件 =', len(ans))
    for e in ans:
        note = str(e.get('note') or '')
        q_marks = note.count('?') + note.count('？')
        garbled = q_marks > max(3, len(note) * 0.2)
        if garbled:
            verdict = '乱码/解码失败'
        elif len(note) < 8:
            verdict = '过短'
        elif re.fullmatch(r'[按照考已完做]{0,6}(计划实施|办|成|好)?', note.strip()):
            verdict = '模板套话'
        elif '按计划' in note or '按原计划' in note:
            verdict = '模板套话'
        else:
            verdict = '有实质内容'
        bucket[verdict] = bucket.get(verdict, 0) + 1
        print('  %-16s by=%-10s len=%-4d %-14s %s' % (
            e.get('card_id'), str(e.get('by'))[:10], len(note), verdict, note[:40]))
    stats['answer_quality'] = dict(bucket)
    stats['answers_total'] = len(ans)

    # ---------- C 建议重复度 ----------
    sec('C 建议（29 条）是否同一件事拆多条')
    sig = (d.get('assets') or {}).get('signal') or []
    print('建议总数 =', len(sig))
    key = Counter()
    for s in sig:
        det = str(s.get('detail') or '')
        m = re.search(r'锚\s*(\w+)\s*状态', det)
        if m:
            key['锚 stale：' + m.group(1)] += 1
        else:
            key[str(s.get('topic') or '?') + '｜' + det[:24]] += 1
    for k, v in key.most_common(8):
        flag = ' ← 同一件事拆多条' if v > 1 else ''
        print('  %-40s x%d%s' % (k[:40], v, flag))
    dup_groups = sum(1 for v in key.values() if v > 1)
    print('  重复组数 =', dup_groups, '；去重后约为', len(key), '件')
    stats.update(signals_raw=len(sig), signals_merged=len(key), signal_dup_groups=dup_groups)

    # ---------- D 空转判据 ----------
    sec('D 席位「空转」判据：新旧口径对照')
    rows = (d.get('seats_all') or {}).get('rows') or []
    has_carrier = [r for r in rows if (r.get('carrier') or 'none') in ('profile', 'script')]
    # 旧口径：有载体 + 零在办 = 空转（不区分干过没干过）
    old_idle = [r for r in has_carrier if (r.get('doing') or 0) == 0]
    # 新口径：再拆成「从未接单」与「已完结待新单」
    never = [r for r in old_idle if (r.get('tasks') or 0) == 0]
    finished = [r for r in old_idle if (r.get('tasks') or 0) > 0]
    print('  旧口径 空转 =', len(old_idle), '（有载体 + 零在办，不区分是否干过活）')
    print('  新口径 未接单 =', len(never), '｜ 已完结 =', len(finished))
    print('  → 旧口径虚报空转 =', len(finished), '席（这些是干完活在等新单）')
    print('  被冤枉样例：', '、'.join('%s(累计%d)' % (r['cn'] or r['agent_id'], r['tasks'])
                                  for r in sorted(finished, key=lambda x: -(x.get('tasks') or 0))[:8]))
    print('  真空转样例：', '、'.join('%s(%s)' % (r['cn'] or r['agent_id'], r['agent_id'])
                                  for r in never[:8]))
    stats.update(idle_old=len(old_idle), idle_new=len(never), finished=len(finished))
    return stats


if __name__ == '__main__':
    main()
