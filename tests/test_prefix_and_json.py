"""测试 Prefix-Safe 前缀缓存保护与 Tool JSON 紧凑压缩器。"""

import json

from promptslim import compact_tool_json, compress, strip_text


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
    compacted = compact_tool_json(raw)
    parsed = json.loads(compacted)
    assert "debug_trace" not in parsed
    assert "warnings" not in parsed
    assert parsed["items"]["_schema"] == ["department_id", "name", "remain_num"]
    assert len(parsed["items"]["rows"]) == 3
    assert len(compacted) < len(raw)


def test_compact_tool_json_returns_non_json_unchanged():
    plain = "plain text tool output"
    assert compact_tool_json(plain) == plain
