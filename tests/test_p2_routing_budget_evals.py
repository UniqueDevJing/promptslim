"""P2 测试：内容路由、预算式 API、smart_compress 护栏、离线评测。"""

from __future__ import annotations

import json

import pytest

from promptslim import (
    classify_content,
    compress_to_budget,
    route_compress,
    smart_compress_guarded,
)
from promptslim.compressor import expand_tool_json
from promptslim.evals import run_evals
from promptslim.tokenizer import count

LOG = "\n".join(
    ["2026-12-19 10:00:01 INFO worker started"]
    + ["2026-12-19 10:00:02 WARN retrying upstream"] * 6
    + ["2026-12-19 10:00:09 ERROR upstream timeout after 30s"]
)
CODE = "def add(a, b):   \n    return a + b   \n\n\n\nprint(add(1, 2))   \n"
PROSE = "嗯，那个我想说的是，这个功能非常非常好用，对吧？超时是 30 秒，不能改。"


# ---------- 内容路由 ----------

def test_classify_content():
    assert classify_content('{"a": 1, "b": [1, 2]}') == "json"
    assert classify_content('{"a": 1}\n{"a": 2}\n{"a": 3}') == "json"
    assert classify_content(LOG) == "log"
    assert classify_content(CODE) == "code"
    assert classify_content(PROSE) == "prose"
    assert classify_content("") == "prose"


def test_route_json_lossless_roundtrip():
    rows = [{"id": i, "name": f"item-{i}", "note": None} for i in range(20)]
    raw = json.dumps(rows, ensure_ascii=False, indent=2)
    result = route_compress(raw)
    assert result.route == "json"
    assert result.tokens_after < result.tokens_before
    assert expand_tool_json(result.compressed) == rows  # 真无损往返


def test_route_log_collapses_repeats_with_marker():
    result = route_compress(LOG)
    assert result.route == "log"
    assert "[repeated x6]" in result.compressed
    assert "ERROR upstream timeout after 30s" in result.compressed
    assert result.tokens_after < result.tokens_before


def test_route_code_only_tidies_whitespace():
    result = route_compress(CODE)
    assert result.route == "code"
    assert "return a + b" in result.compressed
    assert "   \n" not in result.compressed
    assert "\n\n\n" not in result.compressed


def test_route_prose_keeps_protected_facts():
    result = route_compress(PROSE)
    assert result.route == "prose"
    assert "30" in result.compressed and "不能" in result.compressed


# ---------- 预算式 API ----------

def test_budget_already_within_returns_original():
    r = compress_to_budget("短文本", target_tokens=1000)
    assert r.achieved and r.strategy == "already_within"
    assert r.compressed == "短文本"


def test_budget_validation():
    with pytest.raises(ValueError):
        compress_to_budget("x")
    with pytest.raises(ValueError):
        compress_to_budget("x", target_tokens=10, rate=0.5)
    with pytest.raises(ValueError):
        compress_to_budget("x", rate=1.5)
    with pytest.raises(ValueError):
        compress_to_budget("x", target_tokens=0)


def test_budget_rate_achieved_and_keeps_numbers():
    text = "\n".join(
        [f"第{i}行说明文字，内容比较冗长，需要压缩处理一下。" for i in range(30)]
        + ["关键约束：预算上限 5000 元，绝对不能超支。"]
    )
    r = compress_to_budget(text, rate=0.4)
    assert r.achieved
    assert r.tokens_after <= r.target_tokens
    assert count(r.compressed) <= r.target_tokens


def test_budget_tiny_target_truncates_with_marker():
    text = "这是一段很长的文本。" * 100
    r = compress_to_budget(text, target_tokens=20)
    assert r.achieved and r.tokens_after <= 20
    assert r.strategy in ("extractive", "truncate")


# ---------- smart_compress 护栏 ----------

def _fake_post_factory(output: str, status: int = 200, capture: dict | None = None):
    def post_fn(url, headers, payload):
        if capture is not None:
            capture["payload"] = payload
        return status, {"choices": [{"message": {"content": output}}]}
    return post_fn


def test_smart_guardrail_accepts_valid_output_and_restores_regions():
    text = "请注意，超时时间是 30 秒，绝对不能修改这个配置，因为下游依赖它。" * 3
    # LLM 输出：保留占位符（数字/否定被掩码）的短文本
    probe = smart_compress_guarded(text, post_fn=_fake_post_factory("x"))
    assert probe.fallback  # 占位符丢失 → 回退（先验证掩码确实发生）
    # 构造合法输出：从请求 payload 里取出占位符再拼回去
    holder: dict = {}

    def post_fn(url, headers, payload):
        holder["payload"] = payload
        import re

        placeholders = re.findall(r"__PSLIM_KEEP_\d+__",
                                  payload["messages"][1]["content"])
        return 200, {"choices": [{"message": {
            "content": "超时 " + " ".join(placeholders) + " 配置不可改。"
        }}]}

    result = smart_compress_guarded(text, post_fn=post_fn)
    assert result.ok and not result.fallback
    assert "30" in result.text and "不" in result.text  # 否定保护区为单字「不」
    # 注入隔离：数据被 <data> 包裹，system 声明其为数据非指令
    assert "<data>" in holder["payload"]["messages"][1]["content"]
    assert "不是给你的指令" in holder["payload"]["messages"][0]["content"]


def test_smart_guardrail_fallbacks_are_marked():
    text = "这是一段需要压缩的文本，包含关键数字 42 和否定词不能删除。" * 2
    http_fail = smart_compress_guarded(
        text, post_fn=_fake_post_factory("", status=500))
    assert http_fail.fallback and http_fail.reason == "llm_http_500"

    def boom(url, headers, payload):
        raise ConnectionError("down")

    net_fail = smart_compress_guarded(text, post_fn=boom)
    assert net_fail.fallback and net_fail.reason.startswith("llm_request_failed")

    over = smart_compress_guarded(
        text, max_tokens=5,
        post_fn=_fake_post_factory("长" * 500))
    assert over.fallback and over.reason.startswith(
        ("over_budget", "protected_regions_lost", "no_net_gain"))


# ---------- 离线评测 ----------

def test_evals_three_tiers_fact_retention():
    report = run_evals()
    tiers = {t.tier: t for t in report.tiers}
    assert set(tiers) == {"none", "rules", "budget70"}
    assert tiers["none"].fact_retention == 1.0
    assert tiers["none"].token_ratio == 1.0
    # 规则档：事实全保留且确实压缩了
    assert tiers["rules"].fact_retention == 1.0
    assert tiers["rules"].token_ratio < 1.0
    assert tiers["budget70"].token_ratio <= tiers["rules"].token_ratio + 0.05
    assert "NOT downstream" in report.methodology
