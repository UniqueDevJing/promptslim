# PromptSlim

A prompt slimming toolkit that cuts token usage at the source — before the request ever reaches the model API. Two lines of Python, or a one-line patch to your existing OpenAI client.

[![PyPI version](https://img.shields.io/pypi/v/promptslim?style=flat-square)](https://pypi.org/project/promptslim/)
[![Python](https://img.shields.io/pypi/pyversions/promptslim)](https://pypi.org/project/promptslim/)
[![CI](https://github.com/UniqueDevJing/promptslim/actions/workflows/python-test.yml/badge.svg)](https://github.com/UniqueDevJing/promptslim/actions/workflows/python-test.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Downloads](https://img.shields.io/pypi/dm/promptslim)](https://pypi.org/project/promptslim/)

> Token optimization · cost saving · prompt engineering. 中文文档见 [README_zh.md](README_zh.md).

## Why

Every token sent to a model costs money. Filler words, redundant phrases, and polite boilerplate silently drain budget. PromptSlim strips that redundancy at the prompt level, *before* the call goes out, so you pay for what you actually mean.

It is deliberately conservative: anything that carries meaning — code, JSON, template placeholders, quoted strings, URLs, file paths, numbers, and negations — is protected and restored byte-for-byte, and if compression does not reduce the token count, the original text is returned unchanged.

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

promptslim.unpatch_openai()  # restores the original SDK methods
```

> **Warning — versions before this fix must not enable `patch_openai()` on production prompts.**
> In those versions `unpatch_openai()` was a no-op (the module-level originals were never bound), so the patch could not be removed, and the rule engine had no protected regions — it could delete content words, numbers and negations from live prompts. Upgrade first, then patch.

### CLI

```bash
promptslim count "Hello world" -m gpt-4o        # count tokens
promptslim slim prompt.txt -o slimmed.txt        # rule-based, no API needed
promptslim slim prompt.txt --diff                # per-rule report: what was removed, how many tokens
promptslim slim prompt.txt -o out.txt --dry-run  # analyse only, write nothing
promptslim smart long_chat.json -m gpt-4o-mini   # LLM-powered compression
promptslim compare old.txt new.txt               # before/after diff
```

## How it works

| Capability | Notes |
|------------|-------|
| Redundancy detection | Conservative Chinese & English patterns — fillers, redundant modifiers, verbose phrases (word-boundary matched) |
| Protected regions | Fenced/inline code, JSON objects & arrays, `{var}` / `{{var}}` placeholders, quoted strings, URLs, file paths, numbers, negations — masked before compression and restored verbatim |
| Net-benefit gate | Falls back to the original text when the token count does not drop, or when a protected region is damaged (threshold configurable via `min_keep_ratio` / `PROMPTSLIM_MIN_KEEP_RATIO` / `--min-keep-ratio`, default 100%) |
| Smart compression | Optional LLM pass for chat history before context overflow |
| Token counting | tiktoken-based; **exact only for OpenAI models**, approximate for Claude / DeepSeek / Qwen (see below) |
| Caching analysis | Estimates Anthropic Prompt Caching hit rate |
| OpenAI patch | `patch_openai()` / `unpatch_openai()` rewrite requests in flight |

## Reproducible benchmark

```bash
python scripts/benchmark.py            # fixed seed, built-in corpus, no downloads
python scripts/benchmark.py --json
```

Latest run on the built-in corpus (`--seed 20260612 -n 24 -m gpt-4o`):

| Metric | Result |
|--------|--------|
| Tokens | 1589 → 1455 (8.4% overall) |
| Per-sample savings | min 0.0% / mean 11.2% / max 35.3% |
| Keyword retention | 100% |
| Number retention | 100% |
| Negation retention | 100% |
| Code retention | 100% |
| Samples that fell back to the original | 2 / 24 |

Savings depend entirely on how redundant your prompts are; the range above is what this corpus produces, not a promise about your traffic. Retention is measured with regexes independent of the library's own protection logic.

## Token counting

- `count(text, model)` counts **content tokens only**.
- `count_message()` / `count_messages()` add the chat-format overhead: +3 tokens per message (role + separators) and +3 tokens of reply priming per conversation. This follows the publicly documented OpenAI chat accounting and is an **estimate** for other providers.
- Only OpenAI models use their native BPE encoding (`o200k_base` for gpt-4o/o1/o3, `cl100k_base` for gpt-4/gpt-3.5). Claude, DeepSeek and Qwen have no publicly available offline tokenizer, so they are approximated with `cl100k_base` — **not exact**. Use `promptslim.tokenizer.is_native(model)` to check.
- Offline use: tiktoken downloads BPE files on first use. Point `TIKTOKEN_CACHE_DIR` at a pre-populated cache directory to run fully offline; set `PROMPTSLIM_OFFLINE=1` to make an unavailable encoder fall back to a character-based estimate instead of retrying downloads.

## Compared to alternatives

| | PromptSlim | promptfoo | Langfuse | tiktoken |
|--|-----------|-----------|----------|----------|
| Pre-call compression | ✓ | ✗ | ✗ | ✗ |
| Rule-based dedup | ✓ (conservative, protected regions) | ✗ | ✗ | ✗ |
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
│   ├── compressor.py   # protected regions + redundancy patterns + LLM compressor
│   ├── tokenizer.py    # multi-model token counting
│   ├── patch.py        # OpenAI SDK monkey-patch
│   ├── cache.py        # Anthropic Prompt Caching analysis
│   ├── cli.py          # CLI entry
│   └── __main__.py
├── scripts/
│   ├── benchmark.py        # reproducible benchmark (fixed seed, built-in corpus)
│   └── generate_demo_gif.py
├── tests/
├── .github/workflows/
└── pyproject.toml
```

## Known limitations

- The rule engine only does safe deletion (fillers, redundant phrases); it won't rewrite your writing style.
- Protected regions are restored verbatim, but text *around* them is still edited — review `--diff` output before enabling `patch_openai()` on production traffic.
- Not for legal/contract text — "redundant" words there are often deliberate emphasis.
- `smart_compress` depends on LLM quality. Try `quick_slim` first — it's free and offline.
- Token counts for non-OpenAI models are approximations (see above).
- OpenAI-compatible APIs only, for now.

## License

MIT — see [LICENSE](LICENSE).
