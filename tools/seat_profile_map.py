# -*- coding: utf-8 -*-
"""agent_id ↔ hermes profile 目录 的权威映射（2026-11-26）。

为什么需要这个文件：
2026-11-26 查席位载体时，我用「agent_id / agent_id.lower() / 中文名」三种变换去匹配
~/.hermes/profiles/ 下的目录，结果 7 席被判"无 profile"，其中 A0(田丰) 的误判还写进了
交付报告。真实规律是三条，我当时只覆盖了一条：

  1 原样或仅大小写：DEV1 → dev1
  2 下划线转连字符：FACTOR_SCREENER → factor-screener，HOUFENG_PREOPEN → houfeng-preopen
  3 中文名拼音：    A0 → tianfeng，DATA1 → zhangsong

用法：
  from seat_profile_map import profile_for, EXCEPTIONS
  profile_for('A0')            # → 'tianfeng'
  profile_for('DEV1')          # → 'dev1'（自动 base 命中）
  profile_for('UNKNOWN_ID')    # → None（真的没有载体）
"""
from __future__ import annotations

import os
from pathlib import Path

PROFILES_DIR = Path(os.path.expanduser(r'~\.hermes\profiles'))

# 显式特例：agent_id → profile 目录（三条规律覆盖不到的，或需要钉死的）
EXCEPTIONS = {
    'A0': 'tianfeng',                    # 田丰：中文名拼音，非 agent_id
    'DATA1': 'zhangsong',                # 张松
    'STOCK1': 'stock-analyst',           # 费祎：英文职位名（推测对应，需人工确认）
    'FACTOR_SCREENER': 'factor-screener',   # 魏延：下划线→连字符
    'FACTOR_VALIDATOR': 'factor-validator',  # 典韦
    'FACTOR_CROSSCHECK': 'factor-crosscheck',  # 庞德
    'HOUFENG_PREOPEN': 'houfeng-preopen',   # 糜竺
}

# 目录里存在但未在 org.json 登记的（2026-11-26 实测）：
#   kanze（阚泽）、factor-executor（因子执行）
UNREGISTERED_DIRS = ['kanze', 'factor-executor']


def _candidates(agent_id: str) -> list[str]:
    """按三条规律生成候选目录名，顺序即优先级。"""
    a = (agent_id or '').strip()
    if not a:
        return []
    out = []
    if a in EXCEPTIONS:
        out.append(EXCEPTIONS[a])
    out.append(a)                          # 原样
    out.append(a.lower())                  # 小写
    out.append(a.upper())                  # 大写
    out.append(a.lower().replace('_', '-'))   # 下划线→连字符（漏这条导致 7 席误判）
    out.append(a.lower().replace('-', '_'))
    # 去重保序
    seen, uniq = set(), []
    for c in out:
        if c and c not in seen:
            seen.add(c)
            uniq.append(c)
    return uniq


def profile_for(agent_id: str) -> str | None:
    """返回该席位实际存在的 profile 目录名；都没有则 None。"""
    for c in _candidates(agent_id):
        if (PROFILES_DIR / c).is_dir():
            return c
    return None


def unresolved(agent_ids) -> list[str]:
    """返回在 profiles 目录里找不到载体的席位列表。"""
    return [a for a in agent_ids if profile_for(a) is None]


def audit_org(org_json_path: str | Path) -> dict:
    """对 org.json 全席做一次映射体检，返回结构化结果。"""
    import json

    d = json.loads(Path(org_json_path).read_text(encoding='utf-8'))
    rows = []
    for dep in d.get('departments') or []:
        for p in dep.get('agent_profiles') or []:
            aid = str(p.get('agent_id') or '').strip()
            if not aid:
                continue
            rows.append({
                'agent_id': aid,
                'cn_name': p.get('cn_name') or '',
                'dept': dep.get('name') or dep.get('dept') or '',
                'profile': profile_for(aid),
                'via_exception': aid in EXCEPTIONS,
            })
    return {
        'total': len(rows),
        'resolved': sum(1 for r in rows if r['profile']),
        'unresolved': [r for r in rows if not r['profile']],
        'via_exception': [r for r in rows if r['via_exception']],
        'rows': rows,
    }


if __name__ == '__main__':
    import json
    import sys

    org = r'C:\项目\老田的AI助手\agent_platform\registry\org.json'
    res = audit_org(org)
    print('席位总数: %d' % res['total'])
    print('有载体:   %d' % res['resolved'])
    print('无载体:   %d' % len(res['unresolved']))
    for r in res['unresolved']:
        print('  ✗ %-18s cn=%-6s dept=%s' % (r['agent_id'], r['cn_name'], r['dept']))
    print('\n靠特例表解析的 %d 席:' % len(res['via_exception']))
    for r in res['via_exception']:
        print('  %-18s → %-18s (cn=%s)' % (r['agent_id'], r['profile'], r['cn_name']))
