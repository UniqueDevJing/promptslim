"""测试 Prefix-Safe 前缀缓存保护与 Tool JSON 紧凑压缩器。"""

import json

import pytest

from promptslim import compact_tool_json, compress, expand_tool_json, strip_text


def test_prefix_safe_preserves_static_header_byte_for_byte():
    static_prefix = (
        "请你作为资深专家，非常认真地严格按照以下规范回答：\n"
        "1. 必须保持输出格式完全一致。\n"
    )
    dynamic_tail = "请帮我非常详细地认真分析一下这个其实比较简单的接口报错问题，谢谢！\n"
    full = static_prefix + dynamic_tail

    res = compress(full, preserve_prefix_lines=2)
    assert res.compressed.startswith(static_prefix)
    assert res.tokens_saved > 0
    assert strip_text(full, preserve_prefix_lines=2).startswith(static_prefix)


def test_prefix_safe_skips_when_all_lines_in_prefix():
    text = "请帮我非常详细地看一下这段话。\n"
    res = compress(text, preserve_prefix_lines=5)
    assert res.fallback is True
    assert res.compressed == text


def test_compact_tool_json_drops_empty_and_packs_rows():
    # 旧有损行为：必须显式 lossless=False 才删空字段
    raw = json.dumps(
        {
            "status": "ok",
            "debug_trace": None,
            "warnings": [],
            "items": [
                {"department_id": 1, "name": "呼吸内科", "note": "", "remain_num": 5},
                {"department_id": 2, "name": "神经内科", "note": None, "remain_num": 3},
                {"department_id": 3, "name": "消化内科", "note": "", "remain_num": 4},
            ],
        },
        ensure_ascii=False,
        indent=2,
    )
    compacted = compact_tool_json(raw, lossless=False)
    parsed = json.loads(compacted)
    assert "debug_trace" not in parsed
    assert "warnings" not in parsed
    assert parsed["items"]["_schema"] == ["department_id", "name", "remain_num"]
    assert len(parsed["items"]["rows"]) == 3
    assert len(compacted) < len(raw)


def test_compact_tool_json_returns_non_json_unchanged():
    plain = "plain text tool output"
    assert compact_tool_json(plain) == plain


def _uniform_items():
    return {
        "status": "ok",
        "debug_trace": None,
        "warnings": [],
        "items": [
            {"department_id": 1, "name": "呼吸内科", "note": "", "remain_num": 5},
            {"department_id": 2, "name": "神经内科", "note": None, "remain_num": 3},
            {"department_id": 3, "name": "消化内科", "note": "", "remain_num": 4},
        ],
    }


def test_compact_tool_json_lossless_roundtrip_preserves_empties():
    data = _uniform_items()
    raw = json.dumps(data, ensure_ascii=False, indent=2)
    compacted = compact_tool_json(raw)  # 默认真无损
    parsed = json.loads(compacted)
    assert parsed["debug_trace"] is None
    assert parsed["warnings"] == []
    assert parsed["items"]["_pslim_packed"] == 1
    assert parsed["items"]["_n"] == 3
    assert expand_tool_json(compacted) == data


def test_compact_tool_json_lossless_keeps_list_elements_and_heterogeneous_unpacked():
    data = {
        "vals": [1, None, "", [], {}],
        "items": [
            {"a": 1, "b": 2},
            {"a": 3},
            {"a": 4, "b": None},
        ],
    }
    raw = json.dumps(data, ensure_ascii=False, indent=2)
    compacted = compact_tool_json(raw)
    parsed = json.loads(compacted)
    assert parsed["vals"] == [1, None, "", [], {}]
    assert isinstance(parsed["items"], list)  # 键集不同，不打包
    assert expand_tool_json(compacted) == data


def test_compact_tool_json_lossless_drop_empty_conflict():
    with pytest.raises(ValueError):
        compact_tool_json('{"a": null}', lossless=True, drop_empty=True)


def test_compact_tool_json_token_gate_returns_original_when_no_benefit():
    raw = '{"a":1}'
    assert compact_tool_json(raw) == raw
    assert compact_tool_json(raw, model="gpt-4o-mini") == raw


def test_expand_tool_json_ignores_plain_schema_rows():
    data = {"_schema": ["a", "b"], "rows": [[1, 2], [3, 4]]}
    assert expand_tool_json(json.dumps(data)) == data
    assert expand_tool_json(data) == data
    assert expand_tool_json("not json") == "not json"


def _capture_patch(monkeypatch, aggressive=False):
    """用 fake create 捕获 patch 后实际发出的 messages/model。"""
    from openai.resources.chat.completions import Completions

    from promptslim.patch import patch_openai, unpatch_openai

    calls = []

    def fake_create(self, *args, **kwargs):
        calls.append((args, kwargs))
        return "ok"

    monkeypatch.setattr(Completions, "create", fake_create)
    patch_openai(aggressive=aggressive)
    return Completions, calls, unpatch_openai


def test_patch_cache_safe_deterministic_and_static_roles_untouched(monkeypatch):
    Completions, calls, unpatch_openai = _capture_patch(monkeypatch)
    messages = [
        {"role": "system", "content": "你是非常非常专业的助手，基本上必须严格回答。"},
        {"role": "developer", "content": "其实请非常认真地遵守格式。"},
        {"role": "user", "content": "嗯，这个功能非常非常好用，基本上请详细说明。"},
        {"role": "tool", "content": json.dumps(_uniform_items(), ensure_ascii=False, indent=2)},
        {"role": "user", "content": [{"type": "text", "text": "嗯，这个功能非常非常好用，基本上请详细说明。"}, {"type": "image_url", "image_url": {"url": "https://example.com/a.png"}}]},
    ]
    try:
        Completions.create(object(), model="gpt-4o", messages=messages)
        Completions.create(object(), model="gpt-4o", messages=messages)
    finally:
        unpatch_openai()
    sent1 = calls[0][1]["messages"]
    sent2 = calls[1][1]["messages"]
    # 同一 messages 两次压缩字节一致（前缀缓存稳定）
    assert json.dumps(sent1, ensure_ascii=False) == json.dumps(sent2, ensure_ascii=False)
    assert sent1[0] == messages[0]  # system 不压缩
    assert sent1[1] == messages[1]  # developer 不压缩
    # content-parts 文本 part 被压缩，非文本 part 原样透传
    assert sent1[4]["content"][0]["text"] != messages[4]["content"][0]["text"]
    assert sent1[4]["content"][1] == messages[4]["content"][1]
    # tool 默认无损：空值保留且可往返
    assert expand_tool_json(sent1[3]["content"]) == _uniform_items()


def test_patch_positional_messages_and_model_passthrough(monkeypatch):
    import promptslim.compressor as compressor

    seen = {}
    real_strip = compressor.strip_text

    def spy_strip(text, model="gpt-4o", **kwargs):
        seen["model"] = model
        return real_strip(text, model=model, **kwargs)

    monkeypatch.setattr(compressor, "strip_text", spy_strip)
    Completions, calls, unpatch_openai = _capture_patch(monkeypatch)
    messages = [{"role": "user", "content": "嗯，这个功能非常非常好用，请详细说明一下。"}]
    try:
        Completions.create(object(), messages, "gpt-4o-mini")
    finally:
        unpatch_openai()
    assert seen["model"] == "gpt-4o-mini"
    assert calls[0][0][0][0]["content"] != messages[0]["content"]


def test_patch_aggressive_maps_to_lossy_tool_compact(monkeypatch):
    Completions, calls, unpatch_openai = _capture_patch(monkeypatch, aggressive=True)
    messages = [
        {"role": "tool", "content": json.dumps(_uniform_items(), ensure_ascii=False, indent=2)}
    ]
    try:
        Completions.create(object(), model="gpt-4o", messages=messages)
    finally:
        unpatch_openai()
    parsed = json.loads(calls[0][1]["messages"][0]["content"])
    assert "debug_trace" not in parsed  # 有损模式删空字段
