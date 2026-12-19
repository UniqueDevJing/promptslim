"""P2 测试：CLI 文件输入大小上限、友好错误与 compare 差值符号。"""

from __future__ import annotations

import sys

import pytest

import promptslim.cli as cli
from promptslim.cli import _read_input, _signed_delta


def _run_cli(monkeypatch, capsys, argv):
    monkeypatch.setattr(sys, "argv", ["promptslim", *argv])
    cli.main()
    return capsys.readouterr()


def test_file_prefix_and_implicit_path_supported(tmp_path):
    p = tmp_path / "prompt.txt"
    p.write_text("嗯，这个功能非常好用。", encoding="utf-8")
    assert _read_input(f"file:{p}") == "嗯，这个功能非常好用。"
    assert _read_input(str(p)) == "嗯，这个功能非常好用。"


def test_explicit_missing_file_exits_cleanly(monkeypatch, capsys):
    with pytest.raises(SystemExit) as exc:
        _run_cli(monkeypatch, capsys, ["count", "file:does-not-exist-xyz.txt"])
    assert exc.value.code == 1
    err = capsys.readouterr().err
    assert "输入读取失败" in err
    assert "Traceback" not in err


def test_oversized_file_rejected(monkeypatch, capsys, tmp_path):
    monkeypatch.setattr(cli, "MAX_INPUT_BYTES", 8)
    p = tmp_path / "big.txt"
    p.write_text("1234567890", encoding="utf-8")
    with pytest.raises(SystemExit) as exc:
        _run_cli(monkeypatch, capsys, ["slim", f"file:{p}"])
    assert exc.value.code == 1
    err = capsys.readouterr().err
    assert "输入文件过大" in err
    assert "Traceback" not in err


def test_oversized_implicit_path_rejected_not_treated_as_text(monkeypatch, capsys, tmp_path):
    monkeypatch.setattr(cli, "MAX_INPUT_BYTES", 8)
    p = tmp_path / "big.txt"
    p.write_text("1234567890", encoding="utf-8")
    with pytest.raises(SystemExit) as exc:
        _run_cli(monkeypatch, capsys, ["count", str(p)])
    assert exc.value.code == 1
    assert "输入文件过大" in capsys.readouterr().err


def test_explicit_directory_rejected(monkeypatch, capsys, tmp_path):
    with pytest.raises(SystemExit) as exc:
        _run_cli(monkeypatch, capsys, ["count", f"file:{tmp_path}"])
    assert exc.value.code == 1
    assert "不是普通文件" in capsys.readouterr().err


def test_signed_delta():
    assert _signed_delta(5) == "-5"
    assert _signed_delta(-3) == "+3"
    assert _signed_delta(0) == "0"
