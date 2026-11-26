# -*- coding: utf-8 -*-
"""知识库只读查询服务（kb_api）v2

数据源：2 号机 D:\\zeroq\\data\\kb\\kb.db 的本地副本（134.5 MB）
落地：C:\\项目\\老田的AI助手\\data\\kb\\kb.db
端口：8113（只读，仅 loopback）

v2 修正（2026-11-27）：
  1 kb_relation 的列是 src_id / dst_id / rel_type（v1 误写成 a_concept_id/b_concept_id → 500）
  2 中文场景 FTS5(unicode61) 不分词，实测 `做T` FTS=0 / LIKE=105，`智能体` FTS=1 / LIKE=236
    → 默认走 LIKE；需要 FTS 时显式 ?mode=fts
  3 所有 JSON 响应 ensure_ascii=False，避免中文被双重编码
"""
from __future__ import annotations

import json
import os
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import JSONResponse

DB = Path(os.environ.get('KB_DB', r'C:\项目\老田的AI助手\data\kb\kb.db'))
PORT = int(os.environ.get('KB_API_PORT', '8113'))

app = FastAPI(title='零界知识库只读 API', version='2.0.0')


def J(obj: Any, status: int = 200) -> JSONResponse:
    return JSONResponse(content=obj, status_code=status,
                        media_type='application/json; charset=utf-8')


def conn() -> sqlite3.Connection:
    if not DB.exists():
        raise HTTPException(503, 'kb.db 不存在：%s' % DB)
    c = sqlite3.connect('file:%s?mode=ro' % DB.as_posix(), uri=True)
    c.row_factory = sqlite3.Row
    return c


def rows(cur) -> list[dict[str, Any]]:
    return [dict(r) for r in cur.fetchall()]


@app.get('/health')
def health():
    if not DB.exists():
        return J({'ok': False, 'error': 'kb.db 不存在', 'path': str(DB)}, 503)
    st = DB.stat()
    c = conn()
    try:
        n_concept = c.execute("select count(*) from kb_concept").fetchone()[0]
        n_stmt = c.execute("select count(*) from kb_statement").fetchone()[0]
        n_active = c.execute("select count(*) from kb_concept where status='active'").fetchone()[0]
    finally:
        c.close()
    return J({
        'ok': True, 'db': str(DB),
        'size_mb': round(st.st_size / 1e6, 1),
        'mtime': datetime.fromtimestamp(st.st_mtime).isoformat(timespec='seconds'),
        'concepts': n_concept, 'concepts_active': n_active,
        'statements': n_stmt, 'read_only': True,
    })


@app.get('/domains')
def domains():
    c = conn()
    try:
        d = rows(c.execute("""
            select d.domain, d.description,
                   count(kc.concept_id) concepts,
                   sum(case when kc.status='active' then 1 else 0 end) active,
                   sum(coalesce(kc.n_videos,0)) videos
            from kb_domain d left join kb_concept kc on kc.domain = d.domain
            group by d.domain order by concepts desc
        """))
    finally:
        c.close()
    return J({'ok': True, 'count': len(d), 'domains': d})


@app.get('/stats')
def stats():
    c = conn()
    try:
        s = rows(c.execute("""
            select domain, count(*) n,
                   sum(case when status='active' then 1 else 0 end) active,
                   sum(coalesce(n_videos,0)) videos,
                   sum(coalesce(n_accounts,0)) accounts,
                   sum(coalesce(n_cards,0)) cards
            from kb_concept group by domain order by n desc
        """))
        tot = rows(c.execute("""
            select count(*) concepts,
                   sum(case when coalesce(n_videos,0)>0 then 1 else 0 end) with_videos,
                   sum(coalesce(n_videos,0)) total_videos,
                   sum(coalesce(n_accounts,0)) total_accounts,
                   sum(coalesce(n_cards,0)) total_cards
            from kb_concept
        """))[0]
        n_stmt = c.execute("select count(*) from kb_statement").fetchone()[0]
    finally:
        c.close()
    return J({'ok': True, 'total': tot, 'statements': n_stmt, 'by_domain': s})


@app.get('/search')
def search(q: str = Query(..., min_length=1),
           limit: int = Query(10, ge=1, le=50),
           domain: str | None = Query(None),
           mode: str = Query('like', pattern='^(like|fts)$')):
    """概念 + 陈述双路搜索。默认 LIKE（中文词不分词，实测更准）；mode=fts 走 FTS5。"""
    c = conn()
    out: dict[str, Any] = {'ok': True, 'q': q, 'mode': mode, 'concepts': [], 'statements': []}
    try:
        if mode == 'fts':
            try:
                esc = '"%s"' % q.replace('"', '""')
                sql = """
                    select kc.name, kc.domain, kc.topic, kc.n_videos, kc.engagement,
                           substr(coalesce(kc.definition,''),1,300) definition
                    from fts_concept f join kb_concept kc on kc.rowid = f.rowid
                    where fts_concept match ? and kc.status='active'
                    %s
                    order by kc.engagement desc limit ?
                """ % ('and kc.domain = ?' if domain else '')
                params = [esc] + ([domain] if domain else []) + [limit]
                out['concepts'] = rows(c.execute(sql, params))
            except sqlite3.OperationalError:
                out['mode'] = 'like(fallback)'
                mode = 'like'
        if mode == 'like':
            like = '%%%s%%' % q
            sql = """
                select name, domain, topic, n_videos, engagement,
                       substr(coalesce(definition,''),1,300) definition
                from kb_concept
                where (name like ? or definition like ? or aliases_json like ?)
                  and status='active' and definition is not null
                %s
                order by (case when name like ? then 0 else 1 end), engagement desc
                limit ?
            """ % ('and domain = ?' if domain else '')
            params = [like, like, like] + ([domain] if domain else []) + [like, limit]
            out['concepts'] = rows(c.execute(sql, params))

        # 陈述：也用 LIKE（同理由）
        like = '%%%s%%' % q
        out['statements'] = rows(c.execute("""
            select ks.claim, ks.claim_type, ks.conditions, ks.action, ks.confidence,
                   kc.name concept, kc.domain
            from kb_statement ks
            left join kb_concept kc on kc.concept_id = ks.concept_id
            where ks.claim like ? or ks.conditions like ? or ks.action like ?
            order by length(ks.claim) desc limit ?
        """, (like, like, like, limit)))
    finally:
        c.close()
    out['concept_hits'] = len(out['concepts'])
    out['statement_hits'] = len(out['statements'])
    return J(out)


def _has_table(c: sqlite3.Connection, name: str) -> bool:
    return c.execute(
        "select count(*) from sqlite_master where type='table' and name=?", (name,)
    ).fetchone()[0] > 0


@app.get('/concept/{name}')
def concept(name: str, stmt_limit: int = Query(10, ge=1, le=50)):
    c = conn()
    try:
        r = c.execute("""
            select concept_id, name, aliases_json, domain, topic, definition,
                   n_cards, n_accounts, n_videos, engagement, status,
                   first_seen, last_seen, web_status
            from kb_concept where name = ? and status='active'
            order by engagement desc limit 1
        """, (name,)).fetchone()
        if not r:
            # 退一步：模糊匹配，给出候选
            cands = rows(c.execute("""
                select name, domain, topic, n_videos, engagement
                from kb_concept where name like ? and status='active'
                order by engagement desc limit 10
            """, ('%%%s%%' % name,)))
            return J({'ok': False, 'error': 'concept_not_found', 'query': name,
                      'suggestions': cands}, 404)
        d = dict(r)
        cid = d['concept_id']
        try:
            d['aliases'] = json.loads(d.pop('aliases_json') or '[]')
        except Exception:
            d['aliases'] = []
            d.pop('aliases_json', None)
        d['statements'] = rows(c.execute("""
            select claim, claim_type, conditions, action, confidence,
                   substr(coalesce(provenance,''),1,120) provenance
            from kb_statement where concept_id = ?
            order by length(claim) desc limit ?
        """, (cid, stmt_limit)))
        # 关系：列名是 src_id / dst_id / rel_type（不是 a_/b_）
        if _has_table(c, 'kb_relation'):
            d['relations'] = rows(c.execute("""
                select r.rel_type, kc.name other, r.note
                from kb_relation r join kb_concept kc on kc.concept_id = r.dst_id
                where r.src_id = ? limit 10
            """, (cid,)))
            d['relations_in'] = rows(c.execute("""
                select r.rel_type, kc.name other, r.note
                from kb_relation r join kb_concept kc on kc.concept_id = r.src_id
                where r.dst_id = ? limit 10
            """, (cid,)))
        else:
            d['relations'] = []
            d['relations_in'] = []
    finally:
        c.close()
    return J({'ok': True, 'concept': d})


@app.get('/')
def root():
    return J({
        'name': '零界知识库只读 API', 'version': '2.0.0',
        'endpoints': ['/health', '/domains', '/stats',
                      '/search?q=&limit=&mode=like|fts', '/concept/{name}', '/docs'],
        'read_only': True,
        'note': '数据源：2 号机 D:\\zeroq\\data\\kb\\kb.db 的本地副本；中文搜索默认 LIKE（FTS5 不分中文词）',
    })


if __name__ == '__main__':
    import uvicorn
    if not DB.exists():
        print('✗ 数据库不存在: %s' % DB)
        print('  先拉取：python -X utf8 tools/kb_api/pull_kb.py')
        raise SystemExit(2)
    print('知识库只读 API → http://127.0.0.1:%d' % PORT)
    print('  数据: %s (%.1f MB)' % (DB, DB.stat().st_size / 1e6))
    uvicorn.run(app, host='127.0.0.1', port=PORT, log_level='info')
