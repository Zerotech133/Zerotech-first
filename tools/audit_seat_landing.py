# -*- coding: utf-8 -*-
"""盘一盘：org.json 全编制 × 运行载体 × 任务承接 × 能力卡（只读）。

判据（每席四问）：
  1 有 hr/<ID>/resume.yaml            —— 人事在册
  2 有 hermes profile（可被 gateway 服务）—— 能跑
  3 有 legion_agents/<seat>/workspace —— 有身份工作区
  4 tasks.json 里接过任务             —— 真干过活
"""
import json
import os
from pathlib import Path

HOME = Path(os.path.expanduser("~"))
REPO = Path(r'C:\项目\老田的AI助手')
AP = REPO / 'agent_platform'
ORG = AP / 'registry' / 'org.json'
HR = AP / 'hr'
LEGION = REPO / 'legion_agents'
HERMES = HOME / '.hermes' / 'profiles'


def main():
    org = json.loads(ORG.read_text(encoding='utf-8'))
    seats = []
    for d in org.get('departments', []):
        for p in d.get('agent_profiles', []):
            seats.append({
                'agent_id': p.get('agent_id'),
                'cn_name': p.get('cn_name') or '',
                'dept': d.get('name') or d.get('dept_id') or '',
                'reports_to': p.get('reports_to') or '',
                'status': p.get('status') or '',
                'profile_decl': p.get('profile') or '',
                'grade': p.get('grade') or '',
            })

    hr_dirs = {x.name for x in HR.iterdir() if x.is_dir()} if HR.is_dir() else set()
    legion_dirs = {x.name for x in LEGION.iterdir() if x.is_dir()} if LEGION.is_dir() else set()
    hermes_dirs = {x.name for x in HERMES.iterdir() if x.is_dir()} if HERMES.is_dir() else set()

    tasks = json.loads((REPO / '.worktrees' / 'tasks.json').read_text(encoding='utf-8'))
    owners = {}
    for t in tasks.values():
        if not isinstance(t, dict):
            continue
        for k in ('owner', 'seat_owner'):
            v = (t.get(k) or '').strip()
            if v:
                owners[v] = owners.get(v, 0) + 1

    rows = []
    for s in seats:
        aid = s['agent_id']
        cands = [s['profile_decl'], aid.lower(), aid]
        prof = next((c for c in cands if c and c in hermes_dirs), '')
        has_resume = (HR / aid / 'resume.yaml').is_file()
        has_legion = aid.lower() in legion_dirs or aid in legion_dirs
        env_ok = False
        if prof:
            e = HERMES / prof / '.env'
            try:
                env_ok = e.is_file() and e.stat().st_size > 0
            except OSError:
                env_ok = False
        cap = None
        for cand in (LEGION / aid.lower() / 'workspace' / 'skills' / 'CAPABILITIES.json',
                     LEGION / aid / 'workspace' / 'skills' / 'CAPABILITIES.json'):
            if cand.is_file():
                try:
                    cap = json.loads(cand.read_text(encoding='utf-8')).get('total')
                except Exception:
                    cap = -1
                break
        rows.append({**s, 'profile': prof, 'resume': has_resume, 'legion': has_legion,
                     'hermes': bool(prof), 'env': env_ok, 'cap': cap,
                     'tasks': owners.get(aid, 0)})

    n = len(rows)
    print('编制席位 = %d 席 / %d 个部门' % (n, len(org.get('departments', []))))
    print('hermes profile 目录总数 =', len(hermes_dirs))
    print('  有 resume.yaml        = %d' % sum(r['resume'] for r in rows))
    print('  有 hermes profile     = %d' % sum(r['hermes'] for r in rows))
    print('  └ .env 非空（可服务） = %d' % sum(r['env'] for r in rows))
    print('  有 legion workspace   = %d' % sum(r['legion'] for r in rows))
    print('  有能力卡              = %d' % sum(1 for r in rows if r['cap'] is not None))
    print('  接过任务              = %d' % sum(1 for r in rows if r['tasks']))
    print('  四齐（resume+profile+env+tasks）= %d' % sum(
        1 for r in rows if r['resume'] and r['env'] and r['tasks']))
    print('  能跑但不能干（有 env、无任务） = %d' % sum(
        1 for r in rows if r['env'] and not r['tasks']))

    print('\n--- A. 有 profile 但 .env 空（gateway 拉不起来）---')
    bad = [r for r in rows if r['hermes'] and not r['env']]
    for r in bad:
        print('  %-20s %-8s %-12s profile=%s' % (r['agent_id'], r['cn_name'] or '-', r['dept'][:12], r['profile']))
    print('  小计 =', len(bad))

    print('\n--- B. 连 profile 都没有（编制在册、完全无载体）---')
    dead = [r for r in rows if not r['hermes']]
    for r in dead:
        print('  %-20s %-8s %-12s' % (r['agent_id'], r['cn_name'] or '-', r['dept'][:12]))
    print('  小计 =', len(dead))

    print('\n--- C. 有载体但从没接过任务（能跑但空转）---')
    idle = [r for r in rows if r['env'] and r['tasks'] == 0]
    for r in idle:
        print('  %-20s %-8s %-12s cap=%s' % (r['agent_id'], r['cn_name'] or '-', r['dept'][:12], r['cap']))
    print('  小计 =', len(idle))

    out = REPO / 'work' / 'p1' / 'seat_landing.json'
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding='utf-8')
    print('\n明细 →', out)


if __name__ == '__main__':
    main()
