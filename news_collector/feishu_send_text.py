# -*- coding: utf-8 -*-
"""feishu_send_text.py —— 统一文本发送 CLI（2026-11-20）

给 PowerShell / 外部脚本 / 计划任务用的薄封装：把「目标 chat_id + 文本」
交给 feishu_client，由它**按目标登记的 app 自动选 sender**——量化群登
记的是零界·通知 bot（cli_aa469ee72af85bc9），因此不再出现「指令 bot 不在群
→ 230002」；同时统一落 push_flow 流水，失败进死信体系（不再是裸 lark-cli
把错误吞在脚本日志里）。

用法：
  python feishu_send_text.py --chat-id oc_xxx --file msg.txt [--kind K] [--critical]
  python feishu_send_text.py --chat-id oc_xxx --text "一段话"
  Get-Content x.txt -Raw | python feishu_send_text.py --chat-id oc_xxx --stdin

调用方约定（**重要**）：
  Windows/PowerShell 5.1 下 `$o = & python ...` 捕获本进程 stdout 会拿到空串
  （实测：python 的 stdout 被 PowerShell 赋值语法吞掉，管道 | Out-String 才可见）。
  因此调用方应当：
    1) 用进程**退出码**判成败（0=成功，1=失败）；
    2) 需要 message_id 时传 --result-file，从文件读，不要依赖 stdout。

输出（stdout 单行，尽力而为）：
  OK <message_id>     退出码 0
  FAIL <why>          退出码 1
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))


def _emit(s: str, result_file: str | None = None) -> None:
    """输出结果：stdout（尽力）+ 可选结果文件（可靠）。

    2026-11-20 踩坑：PowerShell 5.1 把 python stdout 全缓冲，赋值捕获为空；
    stream 编码在收尾 flush 还可能抛 OSError [Errno 22]。所以这里全部输出
    走 ASCII（中文 why 用 backslashreplace 转义），并保证文件通道可用。
    """
    line = str(s).encode("ascii", "backslashreplace").decode("ascii")
    if result_file:
        try:
            Path(result_file).write_text(line + "\n", encoding="utf-8")
        except OSError:
            pass
    try:
        sys.stdout.write(line + "\n")
        sys.stdout.flush()
    except Exception:  # noqa: BLE001
        pass


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="统一文本发送（按目标自动选 bot）")
    ap.add_argument("--chat-id", required=True, help="目标群 chat_id（oc_ 开头）")
    ap.add_argument("--file", help="UTF-8 文本文件路径")
    ap.add_argument("--text", help="直接给文本")
    ap.add_argument("--stdin", action="store_true", help="从 stdin 读")
    ap.add_argument("--kind", default="script:push", help="流水 kind（审计用）")
    ap.add_argument("--critical", action="store_true", help="豁免静默窗")
    ap.add_argument("--result-file", help="把结果行写入该文件（规避 PowerShell 捕获问题）")
    args = ap.parse_args(argv)

    rf = args.result_file

    if args.text is not None:
        text = args.text
    elif args.file:
        try:
            text = Path(args.file).read_text(encoding="utf-8-sig", errors="replace")
        except OSError as exc:
            _emit("FAIL read_file: %s" % exc, rf)
            return 1
    elif args.stdin:
        text = sys.stdin.read()
    else:
        _emit("FAIL missing_text: need --text / --file / --stdin", rf)
        return 1

    text = (text or "").strip()
    if not text:
        _emit("FAIL empty_text", rf)
        return 1

    import feishu_client  # noqa: WPS433

    ok, why, mid = feishu_client.send_msg_tracked(
        text[:4000],
        "text",
        args.chat_id,
        receive_id_type="chat_id",
        kind=args.kind,
        critical=bool(args.critical),
    )
    if ok:
        _emit("OK %s" % (mid or ""), rf)
        return 0
    _emit("FAIL %s" % str(why or "unknown")[:300], rf)
    return 1


if __name__ == "__main__":
    sys.exit(main())
