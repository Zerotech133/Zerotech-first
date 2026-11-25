# -*- coding: utf-8 -*-
"""为「答复无实质内容」的质询卡生成补答催办稿（只出稿，不发送，2026-11-25）。

判据来自 build_console_data.reply_quality：garbled / thin / template 三种需要重答。
"""
import json
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(r'C:\项目\老田的AI助手')
DATA = REPO / 'portal' / 'static' / 'console' / 'data.json'
OUT_DIR = REPO / 'work' / 'p1' / 'reply_fix'

BAD = {'garbled': '答复是乱码，等同没答', 'thin': '答复过短，没有信息量',
       'template': '模板套话，无法据此判断是否做过'}


def main():
    d = json.loads(DATA.read_text(encoding='utf-8'))
    items = (d.get('cards') or {}).get('items') or []
    bad = [c for c in items if (c.get('reply_quality') or 'none') in BAD]
    bad.sort(key=lambda c: str(c.get('date') or ''))

    lines = []
    lines.append('# 质询卡补答催办稿（2026-11-25）')
    lines.append('')
    lines.append('生成时间：%s　｜　来源：`work/zhuge_challenge/cards.jsonl`'
                 '　｜　判据：`tools/build_console_data.py: reply_quality()`'
                 % time.strftime('%Y-%m-%d %H:%M'))
    lines.append('')
    lines.append('## 为什么要补答')
    lines.append('')
    lines.append('这 %d 张卡在账上已经是 `answered`，但答复内容是乱码 / 过短 / 模板套话，'
                 '**没有任何可核事实**。按现行闭环判据「每条问题有书面答复 + 明确整改动作」'
                 '它们不构成有效闭环，因此在台面上标红并要求重答。' % len(bad))
    lines.append('')
    lines.append('## 需要补答的卡')
    lines.append('')
    for i, c in enumerate(bad, 1):
        q = c.get('reply_quality')
        lines.append('### %d. %s　`%s`' % (i, c.get('card_id'), q))
        lines.append('')
        lines.append('- 建卡日期：%s' % (c.get('date') or '—'))
        lines.append('- 责任人：%s' % (((c.get('sla') or {}).get('owner')) or c.get('owner') or 'UNOWNED'))
        if (c.get('sla') or {}).get('overdue_days'):
            lines.append('- 超期：+%s 天' % c['sla']['overdue_days'])
        lines.append('- 现答复（by %s）：`%s`' % (c.get('responded_by') or '—',
                                                str(c.get('response_note') or '').strip()[:120]))
        lines.append('- 为什么不算数：%s' % BAD.get(q, q))
        qs = c.get('ref_questions') or []
        if qs:
            lines.append('- 原问题（共 %d 条）：' % len(qs))
            lines.append('')
            for j, x in enumerate(qs, 1):
                if isinstance(x, dict):
                    txt = x.get('question') or x.get('text') or x.get('q') or str(x)
                else:
                    txt = x
                lines.append('  %d. %s' % (j, str(txt).strip()))
        lines.append('')
    lines.append('## 补答要求（逐条满足才算通过）')
    lines.append('')
    lines.append('1. 每条原问题都要有书面答复，**不得合并成一句「按计划实施」**；')
    lines.append('2. 答复里必须带**可核证据**：文件路径 / 命令 / 任务号 / 时间戳，至少一项；')
    lines.append('3. 写明**整改动作与责任人**（谁在什么时候做完什么）；')
    lines.append('4. 若确认该问题已不适用，写明理由并要求作废（`superseded`），不得静默结案。')
    lines.append('')
    lines.append('## 补答方式')
    lines.append('')
    lines.append('```powershell')
    lines.append('# 台面：决策参谋舱 → 待办卡 → 对应卡点「答复这张卡」')
    lines.append('# 或命令行：')
    lines.append('python -X utf8 tools\\zhuge_challenge.py respond <card_id> --by <席位> --note "<带证据的答复>"')
    lines.append('```')
    lines.append('')
    lines.append('> 本文件只是催办稿，**未发送**。发送给人属 L2，需另行批准。')
    lines.append('')

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out = OUT_DIR / ('2026-11-25_补答催办_%d张.md' % len(bad))
    out.write_text('\n'.join(lines), encoding='utf-8')
    print('cards needing re-answer =', len(bad))
    for c in bad:
        print('  %-16s %-9s by=%-10s %s' % (c.get('card_id'), c.get('reply_quality'),
                                            str(c.get('responded_by'))[:10],
                                            str(c.get('response_note'))[:40]))
    print('draft ->', out, '(%d B)' % out.stat().st_size)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
