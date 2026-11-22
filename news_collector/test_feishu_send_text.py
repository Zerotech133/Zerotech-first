# -*- coding: utf-8 -*-
"""feishu_send_text.py 单元测试（2026-11-20）。

被测对象：news_collector/feishu_send_text.py —— 统一文本发送 CLI。
被多个 t-engine 计划任务调用，调用方只认「退出码 + --result-file」两件事，
所以本测试把这两件事当作契约来锁。

隔离原则（硬要求）：
  - 全程 monkeypatch 打桩 feishu_client.send_msg_tracked，**不发起任何网络请求、
    不投递任何真实消息**；
  - 被测 CLI 只在 main() 内部 `import feishu_client`，与测试拿到的是
    sys.modules 里的同一个模块对象，因此打桩必然生效；
  - 所有文件读写都落在 pytest 的 tmp_path，不碰真实产物目录。

覆盖场景（对应任务 t3 的 8 条）：
  1. 成功路径：退出码 0 + result-file 写 'OK <message_id>'
  2. 失败路径：退出码 1 + result-file 以 FAIL 开头
  3. 三种文本来源：--text / --file(UTF-8 with BOM) / --stdin
  4. 空文本：--text '' 或空文件 → 退出码 1 + FAIL empty_text
  5. 缺参数：三源全无 → 退出码 1（FAIL missing_text）
  6. 超长截断：正文 > 4000 字符时传给 send_msg_tracked 的第一参数 <= 4000
  7. result-file 不可写（父目录不存在）：不抛异常，退出码仍正确
  8. result-file 纯 ASCII：中文被转义成 \\uXXXX，文件可 ascii 解码
"""

from __future__ import annotations

import ast
import io
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:  # 与 CLI 自身行为一致：把脚本目录放进 sys.path
    sys.path.insert(0, str(HERE))

import feishu_client  # noqa: E402  （仅导入，不触网）
import feishu_send_text  # noqa: E402

CHAT = "oc_test_chat"
OK_RESULT = (True, "ok", "om_test1")
FAIL_RESULT = (False, "err 230002", None)

# 含中文/非 ASCII，用来验证 ASCII 转义与 UTF-8 读取
CJK_TEXT = "零界测试：涨幅 3.5%，成交额放大 20%"


class StubSend:
    """feishu_client.send_msg_tracked 的替身：记录入参、返回预设三元组。"""

    def __init__(self, result=OK_RESULT):
        self.result = result
        self.calls: list[dict] = []

    def __call__(self, content, msg_type, receive_id, **kwargs):
        self.calls.append(
            {
                "content": content,
                "msg_type": msg_type,
                "receive_id": receive_id,
                "kwargs": kwargs,
            }
        )
        return self.result

    # --- 断言辅助 ---
    @property
    def called(self) -> bool:
        return bool(self.calls)

    @property
    def last(self) -> dict:
        assert self.calls, "send_msg_tracked 未被调用，无法取入参"
        return self.calls[-1]

    @property
    def content(self) -> str:
        return self.last["content"]


@pytest.fixture
def stub(monkeypatch) -> StubSend:
    """默认（成功）打桩；失败路径由测试自行覆盖 result。"""
    s = StubSend()
    monkeypatch.setattr(feishu_client, "send_msg_tracked", s)
    return s


@pytest.fixture
def rf(tmp_path) -> Path:
    """result-file 目标路径（可写）。"""
    return tmp_path / "send_result.txt"


def run(argv: list[str], result_file: Path | None = None) -> int:
    """直接调 main(argv)，避免真实进程与子进程开销。"""
    args = list(argv)
    if result_file is not None:
        args += ["--result-file", str(result_file)]
    return feishu_send_text.main(args)


def read_raw(result_file: Path) -> bytes:
    assert result_file.exists(), "result-file 未落盘：%s" % result_file
    return result_file.read_bytes()


def read_line(result_file: Path) -> str:
    return read_raw(result_file).decode("utf-8").strip()


# --------------------------------------------------------------------------
# 1. 成功路径
# --------------------------------------------------------------------------
def test_success_exit0_and_result_file_ok(stub, rf):
    rc = run(["--chat-id", CHAT, "--text", "hello"], rf)

    assert rc == 0, "成功应返回退出码 0"
    assert read_line(rf) == "OK om_test1"
    assert stub.called


def test_success_stdout_matches_result_file(stub, rf, capsys):
    rc = run(["--chat-id", CHAT, "--text", "hello"], rf)
    out = capsys.readouterr().out.strip()

    assert rc == 0
    assert out == "OK om_test1", "stdout 单行应为 OK <message_id>"
    assert out == read_line(rf), "stdout 与 result-file 必须一致"


def test_success_passes_contract_kwargs(stub, rf):
    rc = run(["--chat-id", CHAT, "--text", "hello"], rf)

    assert rc == 0
    call = stub.last
    assert call["msg_type"] == "text"
    assert call["receive_id"] == CHAT
    assert call["kwargs"]["receive_id_type"] == "chat_id"
    assert call["kwargs"]["kind"] == "script:push", "kind 默认 script:push"
    assert call["kwargs"]["critical"] is False, "critical 默认 False"


def test_kind_and_critical_flags_forwarded(stub, rf):
    rc = run(["--chat-id", CHAT, "--text", "x", "--kind", "t-engine:close", "--critical"], rf)

    assert rc == 0
    assert stub.last["kwargs"]["kind"] == "t-engine:close"
    assert stub.last["kwargs"]["critical"] is True


def test_missing_message_id_still_ok(stub, rf):
    """message_id 为 None 时仍算成功，result-file 为 'OK '（尾部空 id）。"""
    stub.result = (True, "ok", None)
    rc = run(["--chat-id", CHAT, "--text", "x"], rf)

    assert rc == 0
    assert read_line(rf).startswith("OK")


# --------------------------------------------------------------------------
# 2. 失败路径
# --------------------------------------------------------------------------
def test_failure_exit1_and_result_file_fail(stub, rf):
    stub.result = FAIL_RESULT
    rc = run(["--chat-id", CHAT, "--text", "hello"], rf)

    assert rc == 1, "发送失败应返回退出码 1"
    line = read_line(rf)
    assert line.startswith("FAIL"), line
    assert "err 230002" in line


def test_failure_without_why_uses_unknown(stub, rf):
    stub.result = (False, "", None)
    rc = run(["--chat-id", CHAT, "--text", "x"], rf)

    assert rc == 1
    assert read_line(rf) == "FAIL unknown"


def test_failure_why_truncated_to_300_chars(stub, rf):
    stub.result = (False, "E" * 1000, None)
    rc = run(["--chat-id", CHAT, "--text", "x"], rf)

    assert rc == 1
    line = read_line(rf)
    assert line.startswith("FAIL ")
    assert len(line[len("FAIL "):]) == 300, "why 超过 300 字符应被截断"


# --------------------------------------------------------------------------
# 3. 三种文本来源
# --------------------------------------------------------------------------
def test_source_text_argument(stub, rf):
    rc = run(["--chat-id", CHAT, "--text", CJK_TEXT], rf)

    assert rc == 0
    assert stub.content == CJK_TEXT


def test_source_file_utf8_with_bom(stub, rf, tmp_path):
    src = tmp_path / "msg.txt"
    src.write_text(CJK_TEXT + "\n", encoding="utf-8-sig")  # 带 BOM
    assert src.read_bytes()[:3] == b"\xef\xbb\xbf", "前置条件：文件确实带 BOM"

    rc = run(["--chat-id", CHAT, "--file", str(src)], rf)

    assert rc == 0
    assert stub.content == CJK_TEXT, "BOM 必须被剥掉，正文不应含 \\ufeff"


def test_source_stdin(stub, rf, monkeypatch):
    monkeypatch.setattr(sys, "stdin", io.StringIO(CJK_TEXT + "\n"))

    rc = run(["--chat-id", CHAT, "--stdin"], rf)

    assert rc == 0
    assert stub.content == CJK_TEXT, "stdin 内容应 strip 后原样发出"


def test_text_takes_precedence_over_file(stub, rf, tmp_path):
    """三源同时给时按 --text > --file > --stdin 的判定顺序取。"""
    src = tmp_path / "msg.txt"
    src.write_text("from-file", encoding="utf-8")

    rc = run(["--chat-id", CHAT, "--text", "from-text", "--file", str(src)], rf)

    assert rc == 0
    assert stub.content == "from-text"


def test_file_missing_returns_fail_read_file(stub, rf, tmp_path):
    rc = run(["--chat-id", CHAT, "--file", str(tmp_path / "nope.txt")], rf)

    assert rc == 1
    line = read_line(rf)
    assert line.startswith("FAIL read_file"), line
    assert not stub.called, "读文件失败不应调用发送"


# --------------------------------------------------------------------------
# 4. 空文本
# --------------------------------------------------------------------------
def test_empty_text_argument(stub, rf):
    rc = run(["--chat-id", CHAT, "--text", ""], rf)

    assert rc == 1
    assert read_line(rf) == "FAIL empty_text"
    assert not stub.called


def test_whitespace_only_text_treated_as_empty(stub, rf):
    rc = run(["--chat-id", CHAT, "--text", "   \n\t "], rf)

    assert rc == 1
    assert read_line(rf) == "FAIL empty_text"
    assert not stub.called


def test_empty_file(stub, rf, tmp_path):
    src = tmp_path / "empty.txt"
    src.write_text("", encoding="utf-8")

    rc = run(["--chat-id", CHAT, "--file", str(src)], rf)

    assert rc == 1
    assert read_line(rf) == "FAIL empty_text"
    assert not stub.called


def test_empty_stdin(stub, rf, monkeypatch):
    monkeypatch.setattr(sys, "stdin", io.StringIO(""))

    rc = run(["--chat-id", CHAT, "--stdin"], rf)

    assert rc == 1
    assert read_line(rf) == "FAIL empty_text"
    assert not stub.called


# --------------------------------------------------------------------------
# 5. 缺参数
# --------------------------------------------------------------------------
def test_no_text_source_returns_fail_missing_text(stub, rf):
    rc = run(["--chat-id", CHAT], rf)

    assert rc == 1
    line = read_line(rf)
    assert line.startswith("FAIL missing_text"), line
    assert not stub.called


def test_missing_chat_id_exits_nonzero_no_send(stub, capsys):
    """--chat-id 是必填：argparse 直接 SystemExit(2)，绝不发送。"""
    with pytest.raises(SystemExit) as exc:
        feishu_send_text.main(["--text", "x"])

    assert exc.value.code != 0
    assert not stub.called


# --------------------------------------------------------------------------
# 6. 超长截断
# --------------------------------------------------------------------------
def test_long_text_truncated_to_4000(stub, rf):
    long_text = "标" * 4500
    rc = run(["--chat-id", CHAT, "--text", long_text], rf)

    assert rc == 0
    sent = stub.content
    assert len(sent) <= 4000, "传给 send_msg_tracked 的正文不得超过 4000 字符"
    assert len(sent) == 4000, "超长时应截到 4000（不是不发/不截）"
    assert sent == long_text[:4000]


def test_long_file_truncated_to_4000(stub, rf, tmp_path):
    src = tmp_path / "long.txt"
    src.write_text("A" * 5000, encoding="utf-8")

    rc = run(["--chat-id", CHAT, "--file", str(src)], rf)

    assert rc == 0
    assert len(stub.content) == 4000


def test_text_at_exact_limit_untouched(stub, rf):
    exact = "B" * 4000
    rc = run(["--chat-id", CHAT, "--text", exact], rf)

    assert rc == 0
    assert stub.content == exact


# --------------------------------------------------------------------------
# 7. result-file 不可写
# --------------------------------------------------------------------------
def test_result_file_in_missing_dir_does_not_raise_on_success(stub, tmp_path):
    bad = tmp_path / "no_such_dir" / "deep" / "result.txt"
    assert not bad.parent.exists()

    rc = run(["--chat-id", CHAT, "--text", "hello"], bad)

    assert rc == 0, "result-file 不可写不应改变退出码"
    assert not bad.exists()


def test_result_file_in_missing_dir_does_not_raise_on_failure(stub, tmp_path):
    stub.result = FAIL_RESULT
    bad = tmp_path / "no_such_dir" / "result.txt"

    rc = run(["--chat-id", CHAT, "--text", "hello"], bad)

    assert rc == 1, "result-file 不可写不应改变退出码"
    assert not bad.exists()


def test_result_file_is_a_directory_does_not_raise(stub, tmp_path):
    """result-file 指向已存在的目录 → 写入抛 OSError，同样被吞掉。"""
    rc = run(["--chat-id", CHAT, "--text", "hello"], tmp_path)

    assert rc == 0


def test_no_result_file_still_works(stub, capsys):
    rc = feishu_send_text.main(["--chat-id", CHAT, "--text", "hello"])

    assert rc == 0
    assert capsys.readouterr().out.strip() == "OK om_test1"


# --------------------------------------------------------------------------
# 8. 输出纯 ASCII（中文转义 \uXXXX）
# --------------------------------------------------------------------------
def test_result_file_ascii_escaped_for_cjk_why(stub, rf):
    stub.result = (False, "发送失败：机器人不在群(230002)", None)
    rc = run(["--chat-id", CHAT, "--text", "hello"], rf)

    assert rc == 1
    raw = read_raw(rf)
    line = raw.decode("ascii")  # 能 ascii 解码 = 全文纯 ASCII
    assert line.startswith("FAIL ")
    assert "\\u" in line, "中文必须被转义成 \\uXXXX"
    assert "发送失败" not in line, "不得残留原始中文"


def test_result_file_ascii_for_every_emitted_line(stub, rf):
    """成功/失败/空文本三条路径产出的 result-file 都必须是纯 ASCII。"""
    for result, argv in (
        (OK_RESULT, ["--chat-id", CHAT, "--text", CJK_TEXT]),
        ((False, "中文原因", None), ["--chat-id", CHAT, "--text", CJK_TEXT]),
        (OK_RESULT, ["--chat-id", CHAT, "--text", "  "]),
    ):
        stub.result = result
        stub.calls.clear()
        run(argv, rf)
        rf.read_bytes().decode("ascii")  # 任何非 ASCII 都会抛 UnicodeDecodeError
        rf.unlink()


def test_stdout_is_ascii_escaped_too(stub, capsys):
    stub.result = (False, "中文原因", None)
    feishu_send_text.main(["--chat-id", CHAT, "--text", "x"])

    out = capsys.readouterr().out
    out.encode("ascii")  # 不得抛
    assert "\\u" in out


def test_source_has_no_stdout_print_bypass():
    """静态守卫：模块里不得出现裸 print()（输出必须走 _emit 的 ASCII 通道）。"""
    tree = ast.parse((HERE / "feishu_send_text.py").read_text(encoding="utf-8-sig"))
    prints = [
        node.lineno
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "print"
    ]
    assert prints == [], "feishu_send_text.py 第 %s 行出现 print()，会绕过 ASCII 输出通道" % prints
