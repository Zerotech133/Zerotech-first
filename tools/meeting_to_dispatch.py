# -*- coding: utf-8 -*-
"""会议决议 → D 单（meeting_to_dispatch.py）

会议系统的实际数据落点（2026-11-27 实测）：
  · agent_platform/data/meetings/YYYY-MM-DD_<dept>_晨会.md
      其「四、决议与教训」的 decisions 目前恒为「（待填）」，无货
  · work/council/review_YYYYMMDD.md
      其「四、建议动作」是标准 markdown 表格：
        | # | 动作 | 负责席位 | 验收判据 | 回滚点 |
      这才是决议的真身

用法：
  # 1 看某份复盘里有哪些可派动作（默认 dry-run，不写盘）
  python -X utf8 tools/meeting_to_dispatch.py --review work/council/review_20261126.md

  # 2 真派（逐条建 D 单，带 --meeting 标注来源）
  python -X utf8 tools/meeting_to_dispatch.py --review work/council/review_20261126.md --apply

  # 3 只派第 N 条
  python -X utf8 tools/meeting_to_dispatch.py --review ... --only 2 --apply

设计纪律：
  · 默认 dry-run；--apply 才写队列
  · assignee 从「负责席位」列提取（括号内席码 / 小写 profile 名）；
    提取不到就留空并明确报出来，绝不猜
  · meeting_id = REVIEW-<YYYYMMDD>（从文件名推），写进 D 单事件，供双向反查
  · 只写本席队列 work/p1/dispatch_queue.jsonl，不碰 tasks.json / kanban
"""
from __future__ import annotations

import argparse
import re
import subprocess
import sys
from datetime import datetime, timezone, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TOOLS = ROOT / "tools"
BEIJING = timezone(timedelta(hours=8))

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


def _read_section(path: Path, heading_pat: str) -> str:
    t = path.read_text(encoding='utf-8', errors='replace')
    m = re.search(heading_pat + r'[^\n]*\n(.*?)(?=\n## |\Z)', t, re.S)
    return m.group(1) if m else ''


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
        out.append({'act': act, 'who_raw': who_raw, 'acc': acc})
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


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description='会议决议（复盘「四、建议动作」表）→ D 单')
    ap.add_argument('--review', required=True, help='复盘文件路径（work/council/review_YYYYMMDD.md）')
    ap.add_argument('--apply', action='store_true', help='真写队列（默认 dry-run）')
    ap.add_argument('--only', default='', help='只派第 N 条（逗号分隔，如 1,3）')
    ap.add_argument('--meeting', default='', help='会议 id；缺省从文件名推 REVIEW-YYYYMMDD')
    ap.add_argument('--queue', default='', help='队列文件（验收/隔离用）')
    ap.add_argument('--json', action='store_true')
    args = ap.parse_args(argv)

    rv = Path(args.review)
    if not rv.is_absolute():
        rv = ROOT / rv
    if not rv.exists():
        print('复盘文件不存在: %s' % rv)
        return 2

    seg = _read_section(rv, r'## 四、建议动作')
    if not seg:
        seg = _read_section(rv, r'## 四、')
    rows = parse_action_table(seg)
    if not rows:
        print('未从「四、建议动作」解析到动作行（表头需含「动作」与「负责席位」）')
        return 3

    meeting_id = args.meeting or ('REVIEW-' + re.sub(r'\D', '', rv.stem)[:8])
    only = set(x.strip() for x in args.only.split(',') if x.strip())

    print('会议来源: %s' % meeting_id)
    print('解析到 %d 条动作；%s\n' % (len(rows), '只派 %s' % sorted(only) if only else '全部'))

    plan = []
    for i, r in enumerate(rows, 1):
        if only and str(i) not in only:
            continue
        prof, note = resolve_assignee(r['who_raw'])
        plan.append({'idx': i, 'act': r['act'], 'who_raw': r['who_raw'],
                     'acc': r['acc'], 'assignee': prof, 'note': note})

    for p in plan:
        flag = '✓' if p['assignee'] else '✗'
        print('%s #%d  %s' % (flag, p['idx'], p['act'][:90]))
        print('     负责: %s  → assignee=%s（%s）' % (p['who_raw'][:60] or '-',
                                                   p['assignee'] or '?', p['note']))
        if p['acc']:
            print('     验收: %s' % p['acc'][:90])
    ok_n = sum(1 for p in plan if p['assignee'])
    print('\n可派 %d 条，不可派 %d 条' % (ok_n, len(plan) - ok_n))

    if not args.apply:
        print('\n[dry] 未写盘。真派请加 --apply')
        return 0

    if ok_n == 0:
        print('\n没有可派的条目（全部缺 assignee），不写盘')
        return 4

    print('\n=== 真派 ===')
    made = []
    for p in plan:
        if not p['assignee']:
            print('  ⊘ #%d 跳过（缺 assignee）' % p['idx'])
            continue
        desc = p['act']
        if p['acc']:
            desc = '%s（验收判据：%s）' % (desc, p['acc'])
        cmd = [sys.executable, '-X', 'utf8', str(TOOLS / 'dispatch_task.py'),
               '--desc', desc[:500],
               '--assignee', p['assignee'].upper(),
               '--meeting', meeting_id]
        if args.queue:
            cmd += ['--queue', args.queue]
        r = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True,
                           encoding='utf-8', errors='replace', timeout=120,
                           stdin=subprocess.DEVNULL)
        line = (r.stdout or r.stderr or '').strip().split('\n')[0][:120]
        print('  #%d → rc=%d  %s' % (p['idx'], r.returncode, line))
        made.append({'idx': p['idx'], 'rc': r.returncode, 'out': line})

    print('\n完成 %d 条' % len(made))
    if args.json:
        import json
        print(json.dumps({'meeting_id': meeting_id, 'made': made,
                          'skipped': [p['idx'] for p in plan if not p['assignee']]},
                         ensure_ascii=False, indent=1))
    return 0


if __name__ == '__main__':
    sys.exit(main())
