# -*- coding: utf-8 -*-
"""OSINT1 -> INTEL0 上行提案投递脚本（老田本人执行最后一步）。

通道：bridge_inbox（军团现成席位消息总线），target=INTEL0。
依据：2026-11-22 08:57 INTEL0 下发的《情报快速流转标准 v1》——
  · received != ack != decided（受理不等于授权）
  · 重大/不可逆/对外可见 -> 签字闸（凭据链过闸），不逐次请示
  · 不越权：不动治理真源与生产配置

用法：
  python deliver_to_intel0.py            # 默认预览，不投递、不写任何文件
  python deliver_to_intel0.py --send     # 真正投递（不可逆，仅老田本人执行）
  python deliver_to_intel0.py --receipt  # 查询该提案回执状态

AI 未自行执行 --send。本脚本由老田拍板后自行运行。
"""
import sys
import os

_PLATFORM = 'C:/项目/老田的AI助手/agent_platform'
_IDEM = 'osint1-correctpath-proposal-20261122-INTEL0'
sys.path.insert(0, _PLATFORM)

# 码点构造器：关键编号按 chr 构造，避免传输通道把数字串味
def _cp(*xs):
    return ''.join(chr(x) for x in xs)

_DATE = _cp(50, 48, 50, 54, 45, 49, 49, 45, 50, 50)          # 2026-11-22
_CODE = _cp(48, 48, 48, 51, 51, 51)                            # 000333
_CONF = _cp(48, 46, 54, 57)                                    # 0.69
_SELFTEST = _cp(49, 49) + '/' + _cp(49, 49)                    # 11/11
_SRC_XQ = _cp(51)                                              # 3
_SRC_TGB = _cp(50)                                             # 2

_TITLE = ('【上行提案·待裁决】AI群 + 评分制 + 自信度 -> 一条正确的路'
          '（三席探讨 + C阶段实证 + 000333切片）')

_BODY = '\n'.join([
    '呈：INTEL0/马超（受理）→ A0/老田（裁决）。本件为提案待裁决，非授权、非执行。',
    '',
    '一、要解决的问题',
    '老田不懂财务、不懂代码，训练了 75 个 AI 席位，目的是让 AI 替他把专业活干了：'
    '海量抓取 -> 拼接 -> AI 群补齐 -> 用评分制 + 自信度逐步核实 -> 给出一条正确的路。'
    '底座（置信引擎、评分权重、席位分工）已存在，缺的是串成能自转的链 + 一条人定的线。',
    '',
    '二、三席探讨结论（参谋/机制/风控）',
    '· 机制席：项目里是两套评分 + 两套置信，口径不一致；须以 confidence.py 血缘传播为唯一准绳，'
    '停用 scoring.py「偏离50分」代理。设计了二维门槛与状态机，点名 7 个缺口函数。',
    '· 参谋席：六段流水线席位分工（采集马良→拼接张松/马岱→补齐→评分ANALYST1→核实BACK1/ST1→'
    'STRAT1出路径→人终裁）+ 最小第一步窄切片。',
    '· 风控席：AI 可自主跑到「建议/待裁决」为止；用 AI 的自信度给 AI 自己发放行权是自证循环，禁止。',
    '',
    '三、已完成的实证（B、C 阶段，隔离区，未碰生产）',
    '· 阶段0 窄切片：标的 ' + _CODE + ' 美的集团，as_of ' + _DATE + '，双源覆盖、非持仓。',
    '· 决策卡改成白话版：老田可指着任一条说「这条我不信」——A 阶段验收通过。',
    '· C 阶段连接件 evidence_fusion_connector.py：多源聚合（按源配额、不让单源霸榜）+ '
    '双源强制（增益只认证据链真含两源）；自测 ' + _SELFTEST + ' PASS。',
    '· 重跑结果：证据链 雪球' + _SRC_XQ + '条 + 淘股吧' + _SRC_TGB + '条（真双源），'
    '自信度 ' + _CONF + '（真互证增益，非首版偷换），价值分 3.57。',
    '· 当场抓到并修正一处 P1 失真：首版拿「两源都有数据」冒充「两源互证」，已回退并留痕。',
    '',
    '四、请老田拍板（AI 留空，填空式）',
    '1) 提案是否受理并进入裁决？ □ 受理 □ 不受理 □ 先归档',
    '2) 通道：本件走 bridge_inbox（osint1/report -> INTEL0），不改脚本、不写 intel_inbox ledger。'
    ' □ 认可 □ 另定',
    '3) 阶段0 切片标的/日：' + _CODE + ' / ' + _DATE + '。 □ 认可 □ 另选',
    '4) 置信口径：以 confidence.py 血缘传播为准，停用旧代理。 □ 认可 □ 另定校准',
    '',
    '五、红线声明',
    '本件未写任何 verdict_manual、未并 stage、未推台账、未改主图、未动因子出口。'
    '四批人判表仍全空（模式0/4、逐条0/754、round6 0/51、v21diff 0/166）。'
    '撤回/改派/阈值/上线等不可逆动作一律待老田裁决。',
    '',
    'received != ack != decided：投递成功只证明 INTEL0 收到，不证明同意、不证明授权。',
    '—— OSINT1/马良（提案人，未代填、未代裁、未自行投递）',
])

_PAYLOAD = {
    'schema': 'bridge.message.v1',
    'target': 'INTEL0',
    'title': _TITLE,
    'body': _BODY,
    'actor': 'OSINT1/马良',
    'origin_kind': 'upstream_proposal',
    'notify_only': False,
    'created_at': _DATE + 'T12:30:00+0800',
    'ref_proposal': 'deliverables/2026-11-22_上行提案_AI群评分自信度一条正确的路_待裁决_马良.md',
    'ref_card': 'deliverables/_sandbox_slice_000333_20261122/decision_card_000333.md',
}


def _submit():
    from gateway.inbox_gateway import submit
    return submit(kind='question', payload=_PAYLOAD, source='osint1/report',
                  idempotency_key=_IDEM)


def _preview():
    print('=== PREVIEW (no write / no send) ===')
    print('channel   : bridge_inbox -> INTEL0')
    print('kind      : question')
    print('source    : osint1/report')
    print('idempotent: ' + _IDEM)
    print('title     : ' + _TITLE)
    print('body chars: ' + str(len(_BODY)))
    print('--- body ---')
    print(_BODY)
    print('--- use --send to actually deliver (irreversible, laotian only) ---')


def main():
    args = set(sys.argv[1:])
    if '--receipt' in args:
        from gateway.inbox_gateway import receipt
        import json
        # receipt 按 msg_id 查；先按幂等键在 inbox/processed 里找到真实 id
        import glob
        found = None
        for d in ('inbox', 'processed'):
            for f in glob.glob(_PLATFORM + '/bridge_inbox/' + d + '/lg-*.json'):
                try:
                    rec = json.load(open(f, encoding='utf-8'))
                except Exception:
                    continue
                if rec.get('idempotency_key') == _IDEM:
                    found = rec['id']
                    break
            if found:
                break
        if not found:
            print('NOT_DELIVERED: 幂等键 ' + _IDEM + ' 尚未出现在生产收件箱（未投递）。')
            return
        print(json.dumps(receipt(found), ensure_ascii=False, indent=1))
        return
    if '--send' not in args:
        _preview()
        return
    # 真投递：幂等键去重，重复运行不会双份
    env = _submit()
    import json
    print(json.dumps(env, ensure_ascii=False, indent=1))
    if env.get('ok'):
        print('DELIVERED id=%s replayed=%s state=%s' % (
            env['data']['id'], env['data']['replayed'], env['data']['state']))
        print('check receipt: python deliver_to_intel0.py --receipt')


if __name__ == '__main__':
    main()
