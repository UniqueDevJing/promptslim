"""P1 测试：累计前缀缓存分析、保护区校验、dup_line、content-parts/Responses patch。"""

from __future__ import annotations

import json

import pytest

from promptslim.cache import analyze, detect_volatile, min_cache_tokens_for
from promptslim.compressor import (
    _find_balanced,
    compress,
    protect_regions,
    quick_slim,
    restore_regions,
    strip_text,
    verify_regions,
)

_LONG = ("You are a knowledgeable assistant with deep expertise in software "
         "engineering, data science and system design. ") * 200


# ============================================================
# cache.py 累计前缀
# ============================================================

def test_cache_cumulative_prefix_tools_system_messages():
    messages = [
        {"role": "system", "content": _LONG},
        {"role": "user", "content": _LONG},
        {"role": "assistant", "content": _LONG},
        {"role": "user", "content": "new question"},
    ]
    tools = [{"type": "function", "function": {"name": "f", "description": _LONG}}]
    report = analyze(messages, "claude-sonnet-4-5", tools=tools)
    kinds = [b["kind"] for b in report.blocks]
    assert kinds[0] == "tools" and kinds[1] == "system"
    cumulative = [b["cumulative_tokens"] for b in report.blocks]
    assert cumulative == sorted(cumulative)
    assert report.cacheable_tokens == report.suggested_breakpoints[-1]["cumulative_tokens"]
    assert report.cacheable_tokens < report.total_tokens
    assert 1 <= report.breakpoints <= 4
    assert report.min_cache_tokens == 2048


def test_cache_min_tokens_by_model_and_override():
    assert min_cache_tokens_for("claude-opus-4-7") == 4096
    assert min_cache_tokens_for("claude-haiku-4-5") == 2048
    assert min_cache_tokens_for("unknown-model") == 1024
    messages = [
        {"role": "system", "content": "short system"},
        {"role": "user", "content": "hi"},
    ]
    assert analyze(messages, "claude-opus-4-7").cacheable_tokens == 0
    report = analyze(messages, "claude-opus-4-7", min_cache_tokens=1)
    assert report.cacheable_tokens > 0


def test_cache_volatile_prefix_blocks_breakpoints():
    messages = [
        {"role": "system", "content": _LONG + " request id 550e8400-e29b-41d4-a716-446655440000"},
        {"role": "user", "content": _LONG},
        {"role": "user", "content": "new"},
    ]
    report = analyze(messages, "claude-sonnet-4-5")
    assert report.cacheable_tokens == 0
    assert any("易变" in w for w in report.warnings)
    assert detect_volatile("at 2026-12-19T10:00:00Z") == ["iso_datetime"]
    assert detect_volatile("plain text") == []


def test_cache_ttl_tiers():
    messages = [
        {"role": "system", "content": _LONG},
        {"role": "user", "content": "hi"},
    ]
    r5 = analyze(messages, "claude-sonnet-4-5", ttl="5m")
    r1 = analyze(messages, "claude-sonnet-4-5", ttl="1h")
    assert r5.ttl_seconds == 300 and r1.ttl_seconds == 3600
    assert r1.cost_first_call > r5.cost_first_call  # 1h 写入 2x > 5m 1.25x
    assert r1.cost_cached_call == r5.cost_cached_call
    with pytest.raises(ValueError):
        analyze(messages, ttl="2h")


# ============================================================
# 保护区校验与 _find_balanced
# ============================================================

def test_find_balanced_string_and_escape_aware():
    text = '前 {"a": "} 不是结束", "b": [1, {"c": 2}]} 后'
    spans = _find_balanced(text)
    assert len(spans) == 1
    assert text[spans[0][0]:spans[0][1]] == '{"a": "} 不是结束", "b": [1, {"c": 2}]}'
    text2 = r'{"x": "\"}"} tail'
    spans2 = _find_balanced(text2)
    assert text2[spans2[0][0]:spans2[0][1]] == r'{"x": "\"}"}'
    # 错配括号整段放弃
    assert _find_balanced("{[}]") == []
    # 只返回最外层
    assert len(_find_balanced('{"a": {"b": [1, 2]}}')) == 1


def test_protect_restore_roundtrip_with_braces_in_string():
    text = '配置 {"a": "} 不是结束"}，嗯，其实这个非常非常好用。'
    masked, regions = protect_regions(text)
    assert restore_regions(masked, regions) == text
    assert verify_regions(masked, regions) == 1.0
    result = compress(text)
    assert '{"a": "} 不是结束"}' in result.compressed


def test_verify_regions_counts_duplicates_and_order():
    masked, regions = protect_regions("`code` 和 `code` 两处")
    assert len(regions) == 2
    assert verify_regions(masked, regions) == 1.0
    # 丢一个重复保护区：旧子串口径会误报 1.0，新口径 0.5
    dropped = masked.replace(regions[1].placeholder, "", 1)
    assert verify_regions(dropped, regions) == 0.5
    # 顺序颠倒
    swapped = masked.replace(regions[0].placeholder, "@@").replace(
        regions[1].placeholder, regions[0].placeholder
    ).replace("@@", regions[1].placeholder)
    assert verify_regions(swapped, regions) == 0.5
    # 占位符重复出现
    duplicated = masked + regions[0].placeholder
    assert verify_regions(duplicated, regions) == 0.5


# ============================================================
# dup_line 与 quick_slim 前缀
# ============================================================

def test_dup_line_default_only_consecutive():
    text = "甲行内容说明文字\n乙行内容说明文字\n甲行内容说明文字\n"
    assert strip_text(text).count("甲行内容说明文字") == 2
    assert strip_text(text, dedupe_lines="all").count("甲行内容说明文字") == 1
    consecutive = "甲行内容说明文字\n甲行内容说明文字\n甲行内容说明文字\n乙行说明文字内容\n"
    assert strip_text(consecutive).count("甲行内容说明文字") == 1
    assert strip_text(consecutive, dedupe_lines="off").count("甲行内容说明文字") == 3
    with pytest.raises(ValueError):
        compress(text, dedupe_lines="bogus")


def test_quick_slim_preserve_prefix_lines():
    prefix = "静态前缀第一行，基本上非常非常重要。\n静态前缀第二行，其实也非常非常重要。\n"
    tail = "嗯，这个功能非常非常好用，基本上请详细说明一下使用方法。\n"
    report = quick_slim(prefix + tail, preserve_prefix_lines=2)
    assert report.compressed.startswith(prefix)
    assert report.tokens_saved >= 0


# ============================================================
# patch content-parts 与 Responses API
# ============================================================

def test_patch_content_parts_and_responses(monkeypatch):
    from openai.resources.chat.completions import Completions
    from openai.resources.responses import Responses

    from promptslim.patch import patch_openai, unpatch_openai

    chat_calls, resp_calls = [], []

    def fake_chat(self, *args, **kwargs):
        chat_calls.append(kwargs)
        return "ok"

    def fake_resp(self, *args, **kwargs):
        resp_calls.append(kwargs)
        return "ok"

    monkeypatch.setattr(Completions, "create", fake_chat)
    monkeypatch.setattr(Responses, "create", fake_resp)
    patch_openai()
    try:
        Completions.create(
            object(),
            model="gpt-4o",
            messages=[
                {"role": "system", "content": [{"type": "text", "text": "嗯，基本上非常非常重要。"}]},
                {"role": "user", "content": [
                    {"type": "text", "text": "嗯，这个功能非常非常好用，基本上请详细说明。"},
                    {"type": "image_url", "image_url": {"url": "https://example.com/a.png"}},
                ]},
            ],
        )
        Responses.create(
            object(),
            model="gpt-4o",
            instructions="嗯，基本上非常非常重要，不要压缩我。",
            input=[
                {"role": "user", "content": [
                    {"type": "input_text", "text": "嗯，这个功能非常非常好用，基本上请详细说明。"},
                ]},
                {"type": "function_call_output", "call_id": "c1",
                 "output": json.dumps([{"a": 1, "b": None}, {"a": 2, "b": None}], indent=2)},
            ],
        )
        Responses.create(object(), model="gpt-4o", input="嗯，这个功能非常非常好用，基本上请详细说明。")
    finally:
        unpatch_openai()

    sent = chat_calls[0]["messages"]
    assert sent[0]["content"][0]["text"] == "嗯，基本上非常非常重要。"  # system 不压缩
    assert "非常非常" not in sent[1]["content"][0]["text"]
    assert sent[1]["content"][1]["type"] == "image_url"

    resp = resp_calls[0]
    assert resp["instructions"] == "嗯，基本上非常非常重要，不要压缩我。"
    assert "非常非常" not in resp["input"][0]["content"][0]["text"]
    # function_call_output 无损打包可往返
    from promptslim import expand_tool_json
    assert expand_tool_json(resp["input"][1]["output"]) == [
        {"a": 1, "b": None}, {"a": 2, "b": None}
    ]
    assert "非常非常" not in resp_calls[1]["input"]
