# -*- coding: utf-8 -*-
"""test_push_challenge_cards.py — push_challenge_cards 的机检断言（2026-11-25）。

只读账本、不发网络。覆盖验收：
  1) dry-run 的 N == open 卡 owner 去重数；M == open 卡数
  2) 推送文本里每张卡都能对应到 cards.jsonl 的 card_id（恰好一条，不重不漏）
  3) 跑完 cards.jsonl 不变、sent_log 不新增（dry-run 不乱写）
  4) 静默窗：窗内默认 rc=4 不发、窗外默认 rc=0、--force-now 必须带二次确认口令
  5) 段末必须写「本段由 X 代收，请转达给 <owner>」

跑法：python -X utf8 -m pytest tools/test_push_challenge_cards.py -q
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
from datetime import datetime

import pytest

TOOLS = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(TOOLS)
if TOOLS not in sys.path:
    sys.path.insert(0, TOOLS)

import push_challenge_cards as P  # noqa: E402

IN_WINDOW = "2026-11-25T02:00:00+08:00"   # 静默窗内（22:00-07:30）
OUT_WINDOW = "2026-11-25T08:00:00+08:00"  # 窗外


def sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        h.update(fh.read())
    return h.hexdigest()


def open_cards():
    cards, _events, _zc = P.load_cards(P.CARDS)
    return {cid: c for cid, c in cards.items() if c.get("status") == "open"}


pytestmark = pytest.mark.skipif(not os.path.isfile(P.CARDS),
                                reason="账本不存在：%s" % P.CARDS)


def test_owner_count_matches_ledger():
    groups, meta = P.collect()
    cards = open_cards()
    owners = {P.resolve_owner(c)[0] for c in cards.values()}
    assert meta["open_cards"] == len(cards) > 0
    assert len(groups) == len(owners), (
        "N=%d 与 owner 去重数 %d 不一致" % (len(groups), len(owners)))
    assert sum(len(v) for _o, v in groups) == meta["open_cards"], "owner 分组重复计数"
    assert set(o for o, _v in groups) == owners


def test_every_open_card_in_exactly_one_block():
    groups, meta = P.collect()
    rendered = {o: P.render_owner_block(o, items, meta["at"], "个人")
                for o, items in groups}
    for cid in open_cards():
        hits = [o for o, text in rendered.items() if cid in text]
        assert len(hits) == 1, "card %s 出现在 %d 个责任人段落：%s" % (cid, len(hits), hits)
    # 每张卡必须带答复入口，且入口里写着它自己的 card_id
    for cid in open_cards():
        owner = next(o for o, items in groups
                     if cid in [it["card"]["card_id"] for it in items])
        text = rendered[owner]
        assert ("respond --card-id %s" % cid) in text


def test_card_block_has_five_elements():
    groups, meta = P.collect()
    for owner, items in groups:
        for it in items:
            block = P.render_card(1, it["card"], owner, it["owner_src"],
                                  it["zc"], meta["at"])
            cid = it["card"]["card_id"]
            assert cid in block
            assert "任务：" in block
            assert "到期" in block
            assert "答复入口：" in block
            assert block.count("①") >= 1


def test_chunk_keeps_every_card_id():
    groups, meta = P.collect()
    for owner, items in groups:
        text = P.render_owner_block(owner, items, meta["at"], "个人")
        parts = P.chunk_text(text, 600)
        assert all(len(p) <= 600 for p in parts)
        joined = "".join(parts)
        for it in items:
            assert it["card"]["card_id"] in joined


def test_dry_run_does_not_touch_ledger_or_sent_log(tmp_path):
    before_cards = sha(P.CARDS)
    before_log = (os.path.getsize(P.SENT_LOG)
                  if os.path.isfile(P.SENT_LOG) else 0)
    rc = P.main(["--dry-run", "--no-write-md", "--out-dir", str(tmp_path),
                 "--now", OUT_WINDOW, "--json"])
    assert rc == 0
    assert sha(P.CARDS) == before_cards, "dry-run 改动了 cards.jsonl"
    after_log = (os.path.getsize(P.SENT_LOG)
                 if os.path.isfile(P.SENT_LOG) else 0)
    assert after_log == before_log, "dry-run 往 sent_log 写了记录"


def test_quiet_window_boundaries():
    """22:00-07:30 跨午夜窗：21:59 窗内否、22:00 是、07:29 是、07:30 否。"""
    def t(hh, mm):
        return datetime(2026, 11, 25, hh, mm, tzinfo=P.BEIJING)
    assert P.in_quiet_window(t(21, 59)) is False
    assert P.in_quiet_window(t(22, 0)) is True
    assert P.in_quiet_window(t(23, 59)) is True
    assert P.in_quiet_window(t(0, 0)) is True
    assert P.in_quiet_window(t(6, 30)) is True   # 06:30 仍在窗内（窗到 07:30）
    assert P.in_quiet_window(t(7, 29)) is True
    assert P.in_quiet_window(t(7, 30)) is False
    assert P.in_quiet_window(t(12, 0)) is False


def test_dry_run_in_quiet_window_returns_4(tmp_path, capsys):
    """静默窗内不带 --force-now：不发、提示语正确、rc=4。"""
    before_cards, before_log = sha(P.CARDS), (
        os.path.getsize(P.SENT_LOG) if os.path.isfile(P.SENT_LOG) else 0)
    rc = P.main(["--dry-run", "--no-write-md", "--out-dir", str(tmp_path),
                 "--now", IN_WINDOW])
    out = capsys.readouterr().out
    assert rc == 4, "静默窗内应 rc=4，实际 %d" % rc
    assert "当前在静默窗内" in out
    assert "未发送" in out
    assert sha(P.CARDS) == before_cards
    assert (os.path.getsize(P.SENT_LOG) if os.path.isfile(P.SENT_LOG) else 0) == before_log


def test_quiet_window_force_now_needs_confirm(tmp_path):
    """--force-now 没有二次确认口令 → rc=2，一步都不走。"""
    rc = P.main(["--dry-run", "--no-write-md", "--out-dir", str(tmp_path),
                 "--now", IN_WINDOW, "--force-now", "--confirm", "yes"])
    assert rc == 2
    rc2 = P.main(["--dry-run", "--no-write-md", "--out-dir", str(tmp_path),
                  "--now", IN_WINDOW, "--force-now", "--confirm", P.FORCE_CONFIRM])
    assert rc2 == 0, "--force-now 带正确口令应放行（dry-run 仍不实际发送）"


def test_dry_run_after_window_ok(tmp_path):
    """07:30 之后默认就能发（dry-run 走正常出口 rc=0）。"""
    rc = P.main(["--dry-run", "--no-write-md", "--out-dir", str(tmp_path),
                 "--now", "2026-11-25T07:31:00+08:00"])
    assert rc == 0


def test_block_footer_has_handoff_line():
    """段末必须写「本段由 X 代收，请转达给 <owner>」（减少漏转）。"""
    groups, meta = P.collect(at=P._parse_now(OUT_WINDOW))
    for owner, items in groups:
        text = P.render_owner_block(owner, items, meta["at"], "个人",
                                    collector="老田")
        assert "请转达给 %s" % owner in text
        assert text.rstrip().splitlines()[-1].startswith("转达时请连 card_id")


def test_owner_sources_have_no_unowned():
    """补 owner 之后不应再有 UNOWNED 卡（ZQ-20261027-02 已按前缀判 GUANYU）。"""
    _groups, meta = P.collect(at=P._parse_now(OUT_WINDOW))
    assert meta["owner_src"].get("none", 0) == 0, \
        "仍有 UNOWNED 卡：%d" % meta["owner_src"].get("none", 0)
    assert "UNOWNED" not in meta["owners"]


def test_person_group_expands_multi():
    groups, meta = P.collect()
    persons = P.expand_person(groups)
    tokens = set()
    for owner, _items in groups:
        if owner.startswith("MULTI:"):
            tokens.update(t.strip() for t in owner.split(":", 1)[1].split(","))
        else:
            tokens.add(owner)
    assert {p for p, _v in persons} == tokens
    assert sum(len(v) for _p, v in persons) >= meta["open_cards"], \
        "person 视图把 MULTI 卡拆到多人名下，条数应 >= open 卡数"
