# PromptSlim

A prompt slimming toolkit that cuts token usage at the source — before the request ever reaches the model API. Two lines of Python, or a one-line patch to your existing OpenAI client.

[![PyPI version](https://img.shields.io/pypi/v/promptslim?style=flat-square)](https://pypi.org/project/promptslim/)
[![Python](https://img.shields.io/pypi/pyversions/promptslim)](https://pypi.org/project/promptslim/)
[![CI](https://github.com/UniqueDevJing/promptslim/actions/workflows/python-test.yml/badge.svg)](https://github.com/UniqueDevJing/promptslim/actions/workflows/python-test.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Downloads](https://img.shields.io/pypi/dm/promptslim)](https://pypi.org/project/promptslim/)

> Token optimization · cost saving · prompt engineering. 中文文档见 [README_zh.md](README_zh.md).

## Why

Every token sent to a model costs money. Filler words, redundant phrases, and polite boilerplate silently drain budget — most teams never realize 5–40% of their spend is waste. PromptSlim strips that redundancy at the prompt level, *before* the call goes out, so you pay for what you actually mean.

## Install

```bash
pip install promptslim
```

## Usage

### Python SDK

```python
from promptslim import quick_slim

report = quick_slim("嗯，那个我想说的是，这个功能非常非常好用，对吧？")
print(f"Token saved: {report.savings_pct}% | Cost saved: ${report.cost_saved:.6f}/call")
```

### One-line OpenAI patch

```python
import promptslim
promptslim.patch_openai()  # compresses every prompt automatically

from openai import OpenAI
client = OpenAI()
# all calls compressed — no business-code changes
response = client.chat.completions.create(model="gpt-4o", messages=[...])
```

### CLI

```bash
promptslim count "Hello world" -m gpt-4o        # count tokens
promptslim slim prompt.txt -o slimmed.txt        # rule-based, no API needed
promptslim smart long_chat.json -m gpt-4o-mini   # LLM-powered compression
promptslim compare old.txt new.txt               # before/after diff
```

## How it works

| Capability | Notes |
|------------|-------|
| Redundancy detection | 40+ patterns in Chinese & English — fillers, redundant modifiers, verbose phrases |
| Code protection | Python / JS / Go blocks are skipped automatically |
| Smart compression | Optional LLM pass for chat history before context overflow |
| Token counting | Accurate tiktoken counts for GPT / Claude / DeepSeek / Qwen |
| Caching analysis | Estimates Anthropic Prompt Caching hit rate |
| OpenAI patch | `patch_openai()` rewrites requests in flight |

## Real-world benchmarks

| Scenario | Original | Slimmed | Savings |
|----------|---------|---------|---------|
| Customer support logs | 15,432 | 9,871 | 36.0% |
| Code review prompt | 2,847 | 1,923 | 32.5% |
| Meeting transcript | 8,210 | 5,416 | 34.0% |
| Multi-turn chat history | 4,560 | 3,102 | 32.0% |
| Technical documentation | 1,200 | 1,080 | 10.0% |

## Compared to alternatives

| | PromptSlim | promptfoo | Langfuse | tiktoken |
|--|-----------|-----------|----------|----------|
| Pre-call compression | ✓ | ✗ | ✗ | ✗ |
| Rule-based dedup | ✓ (40+ patterns) | ✗ | ✗ | ✗ |
| LLM smart compression | ✓ | ✗ | ✗ | ✗ |
| Prompt caching analysis | ✓ | ✗ | ✗ | ✗ |
| Token counting | ✓ | partial | ✗ | ✓ |
| Chinese + English | ✓ | partial | ✗ | ✗ |
| CLI + SDK | ✓ | ✓ | ✓ | SDK only |

## Pair with AI Cost Sentinel

Slim before the call, track after it. Together they close the cost-optimization loop:

```python
import openai
from promptslim import quick_slim

report = quick_slim(load_prompt())
client = openai.OpenAI(base_url="http://localhost:8000/v1")  # Sentinel proxy
client.chat.completions.create(
    model="gpt-4o",
    messages=[{"role": "user", "content": report.compressed}],
)
print(f"Estimated savings: ${report.cost_saved:.6f}/call")
```

## Project structure

```
promptslim/
├── promptslim/
│   ├── compressor.py   # 40+ redundancy patterns + LLM compressor
│   ├── tokenizer.py    # multi-model token counting
│   ├── patch.py        # OpenAI SDK monkey-patch
│   ├── cache.py        # Anthropic Prompt Caching analysis
│   ├── cli.py          # CLI entry
│   └── __main__.py
├── tests/
├── .github/workflows/
└── pyproject.toml
```

## Known limitations

- The rule engine only does safe deletion (fillers, redundant phrases); it won't rewrite your writing style.
- Not for legal/contract text — "redundant" words there are often deliberate emphasis.
- `smart_compress` depends on LLM quality. Try `quick_slim` first — it's free and offline.
- OpenAI-compatible APIs only, for now.

## License

MIT — see [LICENSE](LICENSE).
