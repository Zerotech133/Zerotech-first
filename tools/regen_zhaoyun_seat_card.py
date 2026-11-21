# -*- coding: utf-8 -*-
"""regen_zhaoyun_seat_card.py — 只重生成**赵云一张** SEAT_CARD（L2 席位卡）。

为什么不直接用 seat_memory_sync.py --apply：
    它的三席（tianfeng/zhaoyun/zhuge）会一起重写；日常能力卡刷新只需要赵云这张跟随
    CAPABILITIES.generated_at 与计数，不该顺带改另外两席的卡。

用法：
    python tools/regen_zhaoyun_seat_card.py            # dry-run：只比对，不写盘
    python tools/regen_zhaoyun_seat_card.py --apply    # 写盘（先备份 .bak-<ts>）

判据：
    · 能力卡缺失 → exit 1（无法生成）；
    · 写盘后回读校验：total/ready/paper 与能力卡一致、source_generated_at == 能力卡 generated_at；
    · 幂等：内容不变时也可安全重跑（只会刷新 generated_at）。
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import seat_memory_sync as sms  # noqa: E402

SEAT = "zhaoyun"


def _cap_path() -> str:
    return os.path.join(sms.SEATS[SEAT]["home"], "skills", "CAPABILITIES.json")


def _load(p: str) -> dict:
    with open(p, encoding="utf-8-sig") as f:
        return json.load(f)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="只重生成赵云 SEAT_CARD（跟随能力卡）")
    ap.add_argument("--apply", action="store_true", help="落盘（默认 dry-run）")
    args = ap.parse_args(argv)

    cap_p = _cap_path()
    if not os.path.isfile(cap_p):
        print("[regen] 能力卡不存在：%s" % cap_p)
        return 1
    cap = _load(cap_p)

    card = sms.build_card(SEAT)
    card_p = os.path.join(sms.SEATS[SEAT]["home"], "SEAT_CARD.json")
    old = _load(card_p) if os.path.isfile(card_p) else {}

    def _summ(c: dict) -> tuple:
        cs = c.get("capabilities_summary") or {}
        if not isinstance(cs, dict):
            return (None, None, None, None)
        return (cs.get("total"), cs.get("ready"), cs.get("paper"), cs.get("source_generated_at"))

    new_s = _summ(card)
    old_s = _summ(old)
    print("[regen] 能力卡 generated_at = %s（total=%s ready=%s paper=%s）"
          % (cap.get("generated_at"), cap.get("total"), cap.get("ready"), cap.get("paper")))
    print("[regen] 旧卡 (total, ready, paper, source_at) = %r" % (old_s,))
    print("[regen] 新卡 (total, ready, paper, source_at) = %r" % (new_s,))

    if not args.apply:
        print("[regen] DRY-RUN：未写盘（加 --apply 落盘）")
        return 0

    if os.path.isfile(card_p):
        backup = card_p + ".bak-" + dt.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        shutil.copy2(card_p, backup)
        print("[regen] 备份 %s" % backup)

    tmp = card_p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(card, f, ensure_ascii=False, indent=2)
    os.replace(tmp, card_p)
    print("[regen] 已写入 %s" % card_p)

    # 回读校验：卡上的摘要必须与能力卡同源同值
    back = _load(card_p)
    bs = _summ(back)
    ok = (bs[0] == cap.get("total")
          and bs[1] == cap.get("ready")
          and bs[2] == cap.get("paper", 0)
          and bs[3] == cap.get("generated_at"))
    print("[regen] 回读校验 ok=%s" % ok)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
