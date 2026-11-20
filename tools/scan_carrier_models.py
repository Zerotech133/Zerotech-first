# -*- coding: utf-8 -*-
"""载体模型快照：把 ~/.hermes/profiles/*/config.yaml 的 model.default 落成仓内可评审文件。

为什么需要它：校验器是仓内工具、要能在 tmp fixture 里跑，不能直接读 ~/.hermes；
而 R11 carrier_bound 恰恰需要"载体实际在跑什么"。所以把运行态**物化**成
`agent_platform/registry/carrier_models.json`（schema carrier_models/v1），
让"载体事实"进 git、可 diff、可评审——而不是藏在本机目录里。

用法：
    python -X utf8 tools/scan_carrier_models.py            # 打印将写入的内容（dry-run）
    python -X utf8 tools/scan_carrier_models.py --apply    # 写盘

席位映射（按优先级）：载体 config.yaml 的 `org_ref: …agent_id=XXX` → `.env` 的
`HERMES_PROFILE_SEAT` → profile 目录名大写（须在 org 内）→ ALIAS 别名表。
映射不到的载体记进 `unmapped`，不静默丢弃。
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "agent_platform" / "registry" / "carrier_models.json"
ORG = ROOT / "agent_platform" / "registry" / "org.json"
DEFAULT_HOME = Path(os.environ.get("HERMES_PROFILES_DIR")
                    or (Path.home() / ".hermes" / "profiles"))
ALIAS = {
    "kanze": "LUSU1", "tianfeng": "A0", "zhangsong": "DATA1", "zhaoyun": "ZHAOYUN",
    "factor-screener": "FACTOR_SCREENER", "factor-validator": "FACTOR_VALIDATOR",
    "factor-crosscheck": "FACTOR_CROSSCHECK", "factor-executor": "FACTOR_EXECUTOR",
}


def _org_seats() -> set:
    try:
        data = json.loads(ORG.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return set()
    seats = set()
    for dept in data.get("departments") or []:
        for prof in dept.get("agent_profiles") or []:
            if isinstance(prof, dict) and prof.get("agent_id"):
                seats.add(str(prof["agent_id"]).upper())
    return seats


def _model_block(text: str) -> dict:
    blk = re.search(r"^model:\s*$\n(.*?)(?=^\S|\Z)", text, re.M | re.S)
    body = blk.group(1) if blk else ""
    default = re.search(r"^\s+default:\s*(\S+)", body, re.M)
    provider = re.search(r"^\s+provider:\s*(\S+)", body, re.M)
    base = re.search(r"^\s+base_url:\s*(\S+)", body, re.M)
    lf = re.search(r"local_fallback:\s*\n(.*?)(?=^\s{0,2}\S|\Z)", text, re.S | re.M)
    lf_default = re.search(r"^\s+default:\s*(\S+)", lf.group(1), re.M) if lf else None
    return {
        "model_default": (default.group(1).strip('"') if default else ""),
        "provider": (provider.group(1).strip('"') if provider else ""),
        "base_url": (base.group(1).strip('"') if base else ""),
        "local_fallback": (lf_default.group(1).strip('"') if lf_default else ""),
    }


def _seat_of(profile: str, text: str, env_path: Path, org_seats: set) -> tuple:
    m = re.search(r"org_ref:\s*(\S+)", text)
    if m:
        am = re.search(r"agent_id=([A-Za-z0-9_]+)", m.group(1))
        if am:
            return am.group(1).upper(), "org_ref"
    if env_path.is_file():
        try:
            for line in env_path.read_text(encoding="utf-8", errors="ignore").splitlines():
                if line.strip().startswith("HERMES_PROFILE_SEAT="):
                    val = line.split("=", 1)[1].strip().upper()
                    if val:
                        return val, "env"
        except OSError:
            pass
    up = profile.upper()
    if up in org_seats:
        return up, "profile_name"
    if profile in ALIAS:
        return ALIAS[profile], "alias"
    return "", ""


def scan(home: Path) -> dict:
    org_seats = _org_seats()
    seats, unmapped = {}, []
    for prof_dir in sorted(p for p in home.iterdir() if p.is_dir()) if home.is_dir() else []:
        cfg = prof_dir / "config.yaml"
        if not cfg.is_file():
            continue
        try:
            text = cfg.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        info = _model_block(text)
        if not info["model_default"]:
            continue
        seat, how = _seat_of(prof_dir.name, text, prof_dir / ".env", org_seats)
        mtime = datetime.datetime.fromtimestamp(cfg.stat().st_mtime).strftime("%Y-%m-%d %H:%M")
        if not seat or seat not in org_seats:
            unmapped.append({"profile": prof_dir.name, "model_default": info["model_default"],
                             "cfg_mtime": mtime, "guessed_seat": seat or None})
            continue
        seats[seat] = {
            "profile": prof_dir.name,
            "model_default": info["model_default"],
            "local_fallback": info["local_fallback"],
            "provider": info["provider"],
            "base_url": info["base_url"],
            "cfg_mtime": mtime,
            "mapped_by": how,
        }
    return {
        "schema": "carrier_models/v1",
        "_note": ("载体模型快照（运行态物化）。由 tools/scan_carrier_models.py 生成，"
                  "供 tools/org_model_consistency.py 的 R11 carrier_bound 使用；"
                  "改了载体 config.yaml 就重跑本工具并提交，别手改。"),
        "scanned_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
        "home": str(home),
        "seat_count": len(seats),
        "seats": dict(sorted(seats.items())),
        "unmapped": unmapped,
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="扫描载体 config.yaml → carrier_models.json")
    ap.add_argument("--apply", action="store_true", help="写盘（默认只打印）")
    ap.add_argument("--home", default=str(DEFAULT_HOME), help="profiles 根目录")
    args = ap.parse_args(argv)
    payload = scan(Path(args.home))
    text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    if args.apply:
        OUT.write_text(text, encoding="utf-8", newline="\n")
        print("已写入 %s（%d 席 / 未映射 %d 个载体）" % (
            OUT, payload["seat_count"], len(payload["unmapped"])))
    else:
        print("DRY-RUN：将写入 %s（%d 席 / 未映射 %d 个）" % (
            OUT, payload["seat_count"], len(payload["unmapped"])))
        print(text[:1200])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
