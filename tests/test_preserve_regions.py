"""语义安全 / 保护区 / 净收益闸门 / patch 修复 / CLI --diff 回归测试"""

import json
import re
import sys
from pathlib import Path

import pytest

from promptslim.compressor import looks_like_code, quick_slim, strip_text


# ═══════════════════════════════════════════════════
# 语义安全回归（修复前会删掉实义词 / 改变语义）
# ═══════════════════════════════════════════════════
class TestSemanticRegressions:
    @pytest.mark.parametrize("text", [
        "捕获异常并处理异常情况",   # _MODIFIERS_ZH 曾含「异常」
        "返回值在100以上",          # _POLITE_ZH 末项曾含「以上」
        "三个参数",                 # _MARKER_ZH 字符类曾逐字删除「个」
        "This is not very good",    # 否定词后的修饰词不能删
        "the word 'like'",          # _FILLERS_EN 曾含 like/right/so/okay/well
    ])
    def test_no_semantic_damage(self, text):
        assert strip_text(text) == text

    def test_quantifier_and_content_words_kept(self):
        text = "三个参数分别是 timeout、retries 和 backoff，异常情况必须捕获。"
        assert strip_text(text) == text

    def test_reduplicated_words_kept(self):
        # 旧 _DUP_CHAR_ZH 会把「妈妈」「看看」「刚刚」压成单字
        for text in ("妈妈看看刚刚的结果", "人人都有责任"):
            assert strip_text(text) == text


class TestProtectedRegions:
    def test_fenced_code_in_chinese_prompt(self):
        block = "```python\ndef foo():\n    if a != b:   # 非常 重要\n        return {\"k\": 1}\n```"
        text = f"请分析这段代码：\n{block}\n谢谢。"
        assert block in strip_text(text)

    def test_inline_code_preserved(self):
        text = "调用 `client.chat.completions.create()` 时不要覆盖字段。"
        assert "`client.chat.completions.create()`" in strip_text(text)

    def test_json_preserved(self):
        text = '配置如下：{"model": "gpt-4o", "temperature": 0.1}，嗯，就这样。'
        assert '{"model": "gpt-4o", "temperature": 0.1}' in strip_text(text)

    def test_template_placeholder_preserved(self):
        text = "模板变量 {user_name} 和 {{order_id}} 不要动，嗯。"
        out = strip_text(text)
        assert "{user_name}" in out and "{{order_id}}" in out

    def test_quoted_string_preserved(self):
        text = "请保留 \"like\" 和 'right' 这两个词，嗯。"
        out = strip_text(text)
        assert '"like"' in out and "'right'" in out

    def test_url_and_path_preserved(self):
        text = "参考 https://example.com/docs/api?v=2 与 src/core/engine.py，嗯。"
        out = strip_text(text)
        assert "https://example.com/docs/api?v=2" in out
        assert "src/core/engine.py" in out

    def test_numbers_preserved(self):
        text = "嗯，那个，订单金额超过 1000 元，3.14 和 1,000 都要保留。"
        out = strip_text(text)
        for num in ("1000", "3.14", "1,000"):
            assert num in out

    def test_negations_preserved(self):
        text = "这个接口未做鉴权，绝对不能暴露，not allowed，without any warning。"
        out = strip_text(text)
        for neg in ("未", "不", "not", "without"):
            assert neg in out

    def test_indentation_preserved(self):
        text = "说明：\n    缩进必须保留\n    第二行"
        assert strip_text(text) == text

    def test_protect_restore_roundtrip(self):
        from promptslim.compressor import protect_regions, restore_regions
        text = '代码 `x=1`，JSON {"a": 1}，URL https://a.b/c，数字 42，否定 not。'
        masked, regions = protect_regions(text)
        assert "__PSLIM_KEEP_" in masked
        assert restore_regions(masked, regions) == text

    def test_placeholder_collision_safe(self):
        from promptslim.compressor import protect_regions, restore_regions
        text = "原文里已经有 __PSLIM_KEEP_0__ 这个串，还有数字 42。"
        masked, regions = protect_regions(text)
        assert restore_regions(masked, regions) == text


class TestSegmentedCodeDetection:
    def test_chinese_prompt_with_code_block(self):
        text = "这是一段很长的中文说明文字，占比很高。\n\n```python\ndef foo():\n    return 1\n```"
        assert looks_like_code(text)

    def test_plain_chinese_is_not_code(self):
        assert not looks_like_code("这是一段中文文本用于测试")

    def test_code_paragraph_detected(self):
        assert looks_like_code("说明文字\n\ndef foo():\n    return 1\n    x = [1, 2]")


class TestNetBenefitGate:
    def test_fallback_when_no_gain(self):
        from promptslim.compressor import compress
        res = compress("返回值在100以上，捕获异常并处理异常情况")
        assert res.fallback is True
        assert res.compressed == res.original
        assert res.tokens_after == res.tokens_before

    def test_no_negative_savings(self):
        text = "嗯，那个我想说的是，这个功能非常非常好用，对吧？"
        report = quick_slim(text, "gpt-4o")
        assert report.tokens_saved >= 0

    def test_fallback_when_region_destroyed(self, monkeypatch):
        from promptslim import compressor
        text = "配置 timeout=30，嗯，那个其实吧。"

        def _broken(masked, neg_placeholders, model, **kwargs):
            return re.sub(r"__PSLIM_KEEP_\d+__", "", masked), []

        monkeypatch.setattr(compressor, "_apply_rules", _broken)
        res = compressor.compress(text)
        assert res.fallback is True
        assert res.preserved_ratio < 1.0
        assert res.compressed == text

    def test_threshold_is_configurable(self, monkeypatch):
        from promptslim import compressor
        text = "配置 timeout=30，嗯，那个其实吧。"

        def _broken(masked, neg_placeholders, model, **kwargs):
            return re.sub(r"__PSLIM_KEEP_\d+__", "", masked), []

        monkeypatch.setattr(compressor, "_apply_rules", _broken)
        res = compressor.compress(text, min_keep_ratio=0.0)
        assert res.fallback is False
        assert res.compressed != text

    def test_report_exposes_rule_hits(self):
        from promptslim.compressor import compress
        res = compress("嗯，那个我想说的是，这个功能非常非常好用，对吧？")
        assert res.fallback is False
        assert "zh_modifier" in {h.rule for h in res.hits}
        assert all(h.tokens_removed >= 0 for h in res.hits)


class TestPatchFix:
    def test_unpatch_restores_original_function(self):
        from openai.resources.chat.completions import AsyncCompletions, Completions

        from promptslim.patch import patch_openai, unpatch_openai

        orig = Completions.create
        orig_async = AsyncCompletions.create
        try:
            patch_openai()
            assert Completions.create is not orig
            unpatch_openai()
            assert Completions.create is orig
            assert AsyncCompletions.create is orig_async
        finally:
            unpatch_openai()

    def test_patch_unpatch_cycle(self):
        from openai.resources.chat.completions import Completions

        from promptslim.patch import patch_openai, unpatch_openai

        orig = Completions.create
        try:
            for _ in range(3):
                patch_openai()
                assert Completions.create is not orig
                unpatch_openai()
                assert Completions.create is orig
        finally:
            unpatch_openai()


class TestTokenizerHonesty:
    def test_count_messages_adds_overhead(self):
        from promptslim.tokenizer import (
            MESSAGE_OVERHEAD_TOKENS,
            REPLY_PRIMING_TOKENS,
            count_message,
            count_messages,
        )
        from promptslim.tokenizer import count as count_text

        messages = [{"role": "user", "content": "hello world"}]
        raw = count_text("hello world", "gpt-4o")
        assert count_message(messages[0], "gpt-4o") == raw + MESSAGE_OVERHEAD_TOKENS
        assert count_messages(messages, "gpt-4o") == raw + MESSAGE_OVERHEAD_TOKENS + REPLY_PRIMING_TOKENS

    def test_count_messages_empty(self):
        from promptslim.tokenizer import count_messages
        assert count_messages([], "gpt-4o") == 0

    def test_native_encoding_flags(self):
        from promptslim.tokenizer import encoding_for, is_native
        assert is_native("gpt-4o")
        assert encoding_for("gpt-4o")[0] == "o200k_base"
        # Claude / DeepSeek / Qwen 没有原生编码，只能近似
        assert not is_native("claude-sonnet-4-6")
        assert not is_native("deepseek-chat")
        assert not is_native("qwen-plus")

    def test_offline_fallback(self, monkeypatch):
        import promptslim.tokenizer as tk

        monkeypatch.setenv("PROMPTSLIM_OFFLINE", "1")
        monkeypatch.setattr(tk, "_enc_cache", {})

        def _boom(name):
            raise RuntimeError("no network")

        monkeypatch.setattr(tk.tiktoken, "get_encoding", _boom)
        n = tk.count("你好世界 hello", "gpt-4o")
        assert n == tk.est_zh("你好世界 hello")


class TestCliDiff:
    def _run(self, monkeypatch, capsys, argv):
        from promptslim.cli import main
        monkeypatch.setattr(sys, "argv", ["promptslim", *argv])
        main()
        return capsys.readouterr().out

    def test_slim_diff_report(self, monkeypatch, capsys):
        out = self._run(monkeypatch, capsys, [
            "slim", "嗯，那个我想说的是，这个功能非常非常好用，对吧？", "--diff",
        ])
        assert "规则命中报告" in out
        assert "zh_modifier" in out

    def test_slim_dry_run_writes_nothing(self, monkeypatch, capsys, tmp_path):
        target = tmp_path / "out.txt"
        self._run(monkeypatch, capsys, [
            "slim", "嗯，那个我想说的是，这个功能非常非常好用，对吧？",
            "-o", str(target), "--dry-run",
        ])
        assert not target.exists()

    def test_slim_writes_output(self, monkeypatch, capsys, tmp_path):
        target = tmp_path / "out.txt"
        self._run(monkeypatch, capsys, [
            "slim", "嗯，那个我想说的是，这个功能非常非常好用，对吧？", "-o", str(target),
        ])
        assert target.exists()

    def test_slim_json_includes_rules(self, monkeypatch, capsys):
        out = self._run(monkeypatch, capsys, [
            "slim", "嗯，那个我想说的是，这个功能非常非常好用，对吧？", "--json",
        ])
        data = json.loads(out)
        assert "rules" in data
        assert data["tokens_saved"] >= 0


class TestBenchmarkScript:
    @staticmethod
    def _bench():
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
        import benchmark
        return benchmark

    def test_benchmark_is_deterministic(self):
        benchmark = self._bench()
        a = benchmark.run(seed=20260612, n=8)
        b = benchmark.run(seed=20260612, n=8)
        assert a["tokens_after"] == b["tokens_after"]
        assert a["overall_savings_pct"] == b["overall_savings_pct"]

    def test_benchmark_retention_is_full(self):
        benchmark = self._bench()
        s = benchmark.run(seed=20260612, n=12)
        assert s["keyword_retention_pct"] == 100.0
        assert s["number_retention_pct"] == 100.0
        assert s["negation_retention_pct"] == 100.0
        assert s["code_retention_pct"] == 100.0
