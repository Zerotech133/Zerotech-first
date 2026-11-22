# -*- coding: utf-8 -*-
"""jev_exam.py --replace 重交能力回归测试。

全部隔离在 tmp_path，不接触生产 data/jev_exam，不代交任何答卷。
重点钉死：默认 append 语义不变；--replace 严格校验 + 覆盖写；脏源失败关闭；
覆盖前旧卷原始字节归档（失败关闭零备份、绝不覆盖既有备份、时间戳撞车加序号）；
重交后门控 check_answers_a 能由 unparseable/duplicate_ids 转为 pass。
"""
import hashlib
import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
JEV = ROOT / "tools" / "jev_exam.py"
GATE = ROOT / "agent_platform" / "tools" / "analyst1_dual_model_gate.py"

NL = chr(10)
IDS = ("sina:aaa", "sina:bbb", "sina:ccc")


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _fixture(tmp):
    jev = _load("jev_exam_under_test_" + str(id(tmp)), JEV)
    jev.EXAM_DIR = tmp
    exam = {
        "schema": "jev-exam/v1",
        "items": [{"id": i, "question": "q-" + i,
                   "answer_key": {"bias": "neutral", "conf": 0.5}}
                  for i in IDS],
    }
    (tmp / "exam_test.json").write_text(
        json.dumps(exam, ensure_ascii=False), encoding="utf-8")
    return jev


def _clean_rows():
    return [{"id": i, "bias": "neutral", "event_type": "policy",
             "conf": 0.7} for i in IDS]


def _write_jsonl(path, rows):
    path.write_text(
        "".join(json.dumps(r, ensure_ascii=False) + NL for r in rows),
        encoding="utf-8")


def _lines(path):
    return [x for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


def test_default_submit_still_appends(tmp_path):
    """兼容钉死：不带 --replace 时为原 append 语义，连续提交产生重复行。"""
    jev = _fixture(tmp_path)
    src = tmp_path / "draft.jsonl"
    _write_jsonl(src, _clean_rows())
    assert not jev.main(["--submit", "A", str(src)])
    assert not jev.main(["--submit", "A", str(src)])
    out = tmp_path / "answers_A.jsonl"
    assert len(_lines(out)) == len(IDS) + len(IDS)
    assert len({json.loads(x)["id"] for x in _lines(out)}) == len(IDS)


def test_replace_overwrites_dirty_volume(tmp_path, capsys):
    """重交：先制造脏卷，--replace 后只剩干净的一遍。"""
    jev = _fixture(tmp_path)
    src = tmp_path / "draft.jsonl"
    _write_jsonl(src, _clean_rows())
    out = tmp_path / "answers_A.jsonl"
    _write_jsonl(out, _clean_rows() + _clean_rows())
    assert not jev.main(["--submit", "A", str(src), "--replace"])
    payload = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert payload["mode"] == "replace" and payload["written"] is True
    assert payload["submitted"] == len(IDS)
    rows = [json.loads(x) for x in _lines(out)]
    assert len(rows) == len(IDS)
    assert len({r["id"] for r in rows}) == len(IDS)


def test_replace_rejects_glued_json_and_writes_nothing(tmp_path, capsys):
    """失败关闭：源卷含两条 JSON 粘连行时拒绝写入，目标卷字节不变。"""
    jev = _fixture(tmp_path)
    src = tmp_path / "draft.jsonl"
    joined = "".join(json.dumps(r, ensure_ascii=False) for r in _clean_rows()[:2])
    src.write_text(joined + NL + json.dumps(_clean_rows()[-1], ensure_ascii=False) + NL,
                   encoding="utf-8")
    out = tmp_path / "answers_A.jsonl"
    sentinel = b"SENTINEL-DO-NOT-TOUCH"
    out.write_bytes(sentinel)
    assert jev.main(["--submit", "A", str(src), "--replace"])
    payload = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert payload["error"] == "dirty_source_rejected"
    assert payload["written"] is False
    assert any(p.startswith("unparseable_line") for p in payload["problems"])
    assert out.read_bytes() == sentinel


@pytest.mark.parametrize("mutate,expected", [
    (lambda rows: rows + [dict(rows[0])], "duplicate_ids"),
    (lambda rows: rows[:len(rows) - 1], "row_count_mismatch"),
    (lambda rows: [dict(r, id="sina:unknown") if i == 0 else r
                   for i, r in enumerate(rows)], "unknown_ids"),
    (lambda rows: [dict(r, bias="moon") if i == 0 else r
                   for i, r in enumerate(rows)], "illegal_bias"),
    (lambda rows: [dict(r, conf="nan?") if i == 0 else r
                   for i, r in enumerate(rows)], "illegal_conf"),
])
def test_replace_rejects_dirty_source(tmp_path, capsys, mutate, expected):
    jev = _fixture(tmp_path)
    src = tmp_path / "draft.jsonl"
    _write_jsonl(src, mutate(_clean_rows()))
    out = tmp_path / "answers_A.jsonl"
    sentinel = b"SENTINEL-UNCHANGED"
    out.write_bytes(sentinel)
    assert jev.main(["--submit", "A", str(src), "--replace"])
    payload = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert expected in payload["problems"], payload
    assert out.read_bytes() == sentinel


def test_replace_requires_submit(tmp_path):
    jev = _fixture(tmp_path)
    with pytest.raises(SystemExit):
        jev.main(["--replace"])


def test_gate_check_answers_a_passes_after_replace(tmp_path):
    """跨模块：重交后门控由重复/粘连判据转为 pass（该门可解）。"""
    jev = _fixture(tmp_path)
    src = tmp_path / "draft.jsonl"
    _write_jsonl(src, _clean_rows())
    out = tmp_path / "answers_A.jsonl"
    _write_jsonl(out, _clean_rows() + _clean_rows())
    gate = _load("gate_under_test_" + str(id(tmp_path)), GATE)
    before = gate.check_answers_a(tmp_path)
    assert before["pass"] is False
    assert "duplicate_ids" in before["problems"]
    assert not jev.main(["--submit", "A", str(src), "--replace"])
    after = gate.check_answers_a(tmp_path)
    assert after["pass"] is True, after["problems"]
    assert after["rows"] == len(IDS)


def test_replace_archives_old_volume_byte_for_byte(tmp_path, capsys):
    """覆盖前归档：备份字节与旧脏卷完全一致，输出指纹与回读 sha 自洽。"""
    jev = _fixture(tmp_path)
    src = tmp_path / "draft.jsonl"
    _write_jsonl(src, _clean_rows())
    out = tmp_path / "answers_A.jsonl"
    old_bytes = b"GLUED" + b'{"id":"x"}{"id":"y"}' + NL.encode() + b"TAIL"
    out.write_bytes(old_bytes)
    assert not jev.main(["--submit", "A", str(src), "--replace"])
    payload = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    bak = Path(payload["backup"])
    assert payload["written"] is True
    assert bak.exists() and bak.read_bytes() == old_bytes
    assert bak.name.startswith("answers_A.jsonl.bak.")
    assert payload["old_sha256"] == hashlib.sha256(old_bytes).hexdigest()
    assert payload["backup_sha256"] == payload["old_sha256"]
    assert out.read_bytes() != old_bytes


def test_replace_dirty_source_creates_no_backup(tmp_path, capsys):
    """失败关闭零副作用：脏源被拒时不写目标卷、不留任何归档文件。"""
    jev = _fixture(tmp_path)
    src = tmp_path / "draft.jsonl"
    _write_jsonl(src, _clean_rows() + _clean_rows())
    out = tmp_path / "answers_A.jsonl"
    sentinel = b"SENTINEL-NO-ARCHIVE"
    out.write_bytes(sentinel)
    assert jev.main(["--submit", "A", str(src), "--replace"])
    payload = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert payload["error"] == "dirty_source_rejected"
    assert "backup" not in payload
    assert out.read_bytes() == sentinel
    assert list(tmp_path.glob("*.bak.*")) == []


def test_default_append_creates_no_backup(tmp_path):
    """兼容钉死：默认 append 语义不产生任何归档副作用。"""
    jev = _fixture(tmp_path)
    src = tmp_path / "draft.jsonl"
    _write_jsonl(src, _clean_rows())
    assert not jev.main(["--submit", "A", str(src)])
    assert list(tmp_path.glob("*.bak.*")) == []


def test_replace_first_submit_has_null_backup(tmp_path, capsys):
    """首次交卷无旧卷可归档：backup=None、verified=True、仍正常写卷。"""
    jev = _fixture(tmp_path)
    src = tmp_path / "draft.jsonl"
    _write_jsonl(src, _clean_rows())
    assert not jev.main(["--submit", "A", str(src), "--replace"])
    payload = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert payload["backup"] is None
    assert payload["written"] is True
    assert len(_lines(tmp_path / "answers_A.jsonl")) == len(IDS)
    assert list(tmp_path.glob("*.bak.*")) == []


def test_replace_consecutive_retries_never_overwrite_backups(tmp_path, capsys):
    """连续两次重交：两份备份共存，各自内容对应各自的旧卷。"""
    jev = _fixture(tmp_path)
    src = tmp_path / "draft.jsonl"
    _write_jsonl(src, _clean_rows())
    out = tmp_path / "answers_A.jsonl"
    first_old = b"FIRST-DIRTY-VOLUME"
    out.write_bytes(first_old)
    assert not jev.main(["--submit", "A", str(src), "--replace"])
    p1 = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    second_old = b"SECOND-DIRTY-VOLUME"
    out.write_bytes(second_old)
    assert not jev.main(["--submit", "A", str(src), "--replace"])
    p2 = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    b1, b2 = Path(p1["backup"]), Path(p2["backup"])
    assert b1 != b2 and b1.exists() and b2.exists()
    assert b1.read_bytes() == first_old
    assert b2.read_bytes() == second_old
    assert len(list(tmp_path.glob("*.bak.*"))) == 2


def test_archive_volume_never_overwrites_when_ns_fixed(tmp_path, monkeypatch):
    """固定时间片（模拟纳秒撞车）时仍不覆盖既有备份：追加序号，两份都留存。"""
    jev = _fixture(tmp_path)
    monkeypatch.setattr(jev, "_ns", lambda: "FIXED-NS")
    out = tmp_path / "answers_A.jsonl"
    old = b"SAME-OLD-BYTES-EVERY-TIME"
    out.write_bytes(old)
    r1 = jev._archive_volume(out)
    out.write_bytes(old)  # 复原同一份旧卷，使 base 文件名完全一致
    r2 = jev._archive_volume(out)
    assert r1["verified"] is True and r2["verified"] is True
    assert r1["backup"] != r2["backup"]
    assert Path(r1["backup"]).read_bytes() == old
    assert Path(r2["backup"]).read_bytes() == old
    assert len(list(tmp_path.glob("*.bak.*"))) == 2
