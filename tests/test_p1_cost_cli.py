"""P1 测试：版本化模型成本解析与 CLI 富文本/护栏输出。"""

from __future__ import annotations

import sys

import pytest

from promptslim.compressor import SmartResult
from promptslim.tokenizer import cost, resolve_cost_model


def test_cost_dated_and_provider_models():
    assert resolve_cost_model("gpt-4o") == "gpt-4o"
    assert resolve_cost_model("gpt-4o-2024-08-06") == "gpt-4o"
    assert resolve_cost_model("openai/gpt-4o") == "gpt-4o"
    assert resolve_cost_model("gpt-4o-mini-2024-07-18") == "gpt-4o-mini"
    assert resolve_cost_model("anthropic/claude-sonnet-4-6") == "claude-sonnet-4-6"
    assert resolve_cost_model("claude-sonnet-4-6-20260101") == "claude-sonnet-4-6"
    assert resolve_cost_model("GPT-4O-2024-08-06") == "gpt-4o"
    assert resolve_cost_model("unknown-model") == "default"
    assert resolve_cost_model("") == "default"


def test_cost_uses_resolved_model_price():
    assert cost("gpt-4o-2024-08-06", 1_000_000, 0) == pytest.approx(2.5)
    assert cost("gpt-4o-mini-2024-07-18", 1_000_000, 0) == pytest.approx(0.15)
    assert cost("gpt-4o-mini-2024-07-18", 0, 1_000_000) == pytest.approx(0.60)
    assert cost("openai/gpt-4o", 1_000_000, 0) == pytest.approx(2.5)
    # 未知模型仍走 default，不被错误前缀吞掉
    assert cost("gpt-4oz", 1_000_000, 0) == pytest.approx(1.0)


def _run_cli(monkeypatch, capsys, argv):
    from promptslim.cli import main

    monkeypatch.setattr(sys, "argv", ["promptslim", *argv])
    main()
    return capsys.readouterr()


def test_cli_slim_fallback_prints_real_text_not_rich_markup(monkeypatch, capsys):
    out = _run_cli(monkeypatch, capsys, ["slim", "短文本"]).out
    assert "[yellow]" not in out
    assert "已回退原文" in out


def test_cli_smart_dry_run_uses_rich_not_markup(monkeypatch, capsys):
    out = _run_cli(
        monkeypatch, capsys,
        ["smart", "嗯，那个我想说的是，这个功能非常非常好用。", "--dry-run"],
    ).out
    assert "[yellow]" not in out
    assert "dry-run：未调用 LLM" in out


def test_cli_smart_without_key_exits_cleanly(monkeypatch, capsys):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    with pytest.raises(SystemExit) as exc:
        _run_cli(monkeypatch, capsys, ["smart", "需要压缩的文本"])
    assert exc.value.code == 1
    err = capsys.readouterr().err
    assert "smart 压缩失败" in err
    assert "需要 API 密钥" in err
    assert "Traceback" not in err


def test_cli_smart_reports_guard_fallback_reason(monkeypatch, capsys):
    import promptslim.compressor as comp

    def fake_guarded(text, model, max_tokens, base_url="", api_key=""):
        return SmartResult(text=text, ok=False, fallback=True, reason="llm_http_500",
                           tokens_before=3, tokens_after=3)

    monkeypatch.setattr(comp, "smart_compress_guarded", fake_guarded)
    out = _run_cli(monkeypatch, capsys, ["smart", "一段普通文本"]).out
    assert "[yellow]" not in out
    assert "已回退规则压缩" in out
    assert "llm_http_500" in out
