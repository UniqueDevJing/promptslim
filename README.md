<div align="center">

# PromptSlim

**A prompt slimming toolkit that cuts token usage at the source — before the request ever reaches the model API.**
Two lines of Python, or a one-line patch to your existing OpenAI client.

[![PyPI version](https://img.shields.io/pypi/v/promptslim?style=flat-square)](https://pypi.org/project/promptslim/)
[![Python](https://img.shields.io/pypi/pyversions/promptslim)](https://pypi.org/project/promptslim/)
[![CI](https://github.com/UniqueDevJing/promptslim/actions/workflows/python-test.yml/badge.svg)](https://github.com/UniqueDevJing/promptslim/actions/workflows/python-test.yml)
[![Tests](https://img.shields.io/badge/tests-120%20passed-brightgreen.svg)](#tests--quality)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Downloads](https://img.shields.io/pypi/dm/promptslim)](https://pypi.org/project/promptslim/)

Token optimization · cost saving · prompt engineering · 中文文档见 [README_zh.md](README_zh.md)

<img src="docs/assets/pipeline.svg" alt="PromptSlim pipeline: mask protected regions, strip redundancy, restore protected regions, net-benefit gate, then output compressed text or fall back to the original" width="1000">

</div>

## Contents

- [Why](#why)
- [Install](#install)
- [Usage](#usage)
- [How it works](#how-it-works)
- [Reproducible benchmark](#reproducible-benchmark)
- [Token counting](#token-counting)
- [Compared to alternatives](#compared-to-alternatives)
- [Pair with AI Cost Sentinel](#pair-with-ai-cost-sentinel)
- [Project structure](#project-structure)
- [Known limitations](#known-limitations)

## Why

Every token sent to a model costs money. Filler words, redundant phrases, and polite boilerplate silently drain budget. PromptSlim strips that redundancy at the prompt level, *before* the call goes out, so you pay for what you actually mean.

It is deliberately conservative: anything that carries meaning — code, JSON, template placeholders, quoted strings, URLs, file paths, numbers, and negations — is protected and restored byte-for-byte, and if compression does not reduce the token count, the original text is returned unchanged.

| Problem | PromptSlim's answer |
|---|---|
| "um / basically / very very" fillers inflate every call | Rule-based redundancy stripping, zero API cost, fully offline |
| Compression might break code, JSON, numbers, negations | Protected regions masked before compression and restored verbatim |
| "Compressed" output sometimes ends up longer | Net-benefit gate: fall back to the original unless tokens drop and protected regions survive |
| Long chat histories overflow the context window | Optional LLM pass (`smart_compress`) to condense history |
| Unknown spend before and after the call | `report.savings_pct` / `report.cost_saved` per call + tiktoken counting |
| Compressing static prompts breaks KV / Prompt Caching | Prefix-Safe mode (`preserve_prefix_lines=N`) keeps leading static lines byte-identical |
| Agent tools return bloated JSON with repeated keys | `compact_tool_json()` losslessly packs uniform object lists into `_pslim_packed` + `_schema` + `rows` (empty values preserved, `expand_tool_json()` round-trips); `lossless=False` opts into lossy empty-field pruning |

## Install

```bash
pip install promptslim            # core (tiktoken only)
pip install "promptslim[cli]"     # + rich for CLI tables
pip install "promptslim[smart]"   # + httpx for smart_compress
```

Requires Python >= 3.10. Core dependency: `tiktoken` only; `httpx` / `rich` are optional extras.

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

Cache-safe by determinism: `system`/`developer` messages are never compressed, and `user`/`tool` compression is a deterministic pure function — the same messages produce byte-identical output every turn, so re-compressing history does not break prompt/KV-cache prefix stability. `patch_openai(aggressive=True)` switches tool-message compaction to the lossy mode (empty-field pruning); the default is lossless. Text parts inside content-parts are compressed (non-text parts untouched), and the Responses API is patched too (`input` compressed, `instructions` static prefix untouched, `function_call_output` via lossless tool-JSON compaction).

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

File inputs can use the explicit `file:` prefix (`promptslim slim file:prompt.txt`); passing an existing file path directly is still supported for backward compatibility. Input files are capped at 10 MiB, and missing/unreadable/oversized files exit with code 1 and a friendly stderr message.

### Actual output

```
Original: In order to basically say that this is really very important
          and actually I think we should definitely consider it.
Slimmed:  to say that this is important and I think we should consider it.
Saved:    33.3% tokens (21 → 14)

Original: 嗯，那个我想说的是，这个功能非常非常非常好用，对吧？你知道吗？
Slimmed:  我想说的是，这个功能好用，对？你知道吗？
Saved:    31.8% tokens (22 → 15)
```

![PromptSlim CLI demo](demo.gif)

## How it works

| Capability | Notes |
|------------|-------|
| Redundancy detection | Conservative Chinese & English patterns — fillers, redundant modifiers, verbose phrases (word-boundary matched) |
| Protected regions | Fenced/inline code, JSON objects & arrays, `{var}` / `{{var}}` placeholders, quoted strings, URLs, file paths, numbers, negations — replaced with `__PSLIM_KEEP_N__` tokens before compression and restored verbatim |
| Net-benefit gate | Falls back to the original text when the token count does not drop, or when a protected region is damaged (threshold configurable via `min_keep_ratio` / `PROMPTSLIM_MIN_KEEP_RATIO` / `--min-keep-ratio`, default 100%) |
| Smart compression | Optional LLM pass for chat history before context overflow |
| Token counting | tiktoken-based; **exact only for OpenAI models**, approximate for Claude / DeepSeek / Qwen (see below) |
| Caching analysis | Estimates Anthropic Prompt Caching hit rate |
| OpenAI patch | `patch_openai()` / `unpatch_openai()` rewrite Chat Completions and Responses requests in flight; static roles/`instructions` untouched, deterministic output keeps cache prefixes stable |
| Cache analysis | `analyze(messages, model, tools=..., ttl='5m'|'1h')` evaluates the cumulative tools → system → messages prefix, per-model minimum cacheable length, volatile-content (UUID/timestamp) detection, and suggested breakpoints (max 4) |
| Tool JSON compaction | `compact_tool_json()` lossless by default (marked `_pslim_packed` tables, `expand_tool_json()` round-trip, token-count gate); `lossless=False` is the explicit lossy mode |

```mermaid
flowchart LR
    subgraph Entry["接入方式"]
        S["Python SDK<br/>quick_slim()"]
        P["patch_openai()<br/>拦截 OpenAI SDK"]
        C["CLI<br/>promptslim slim / smart / count"]
    end

    subgraph Core["promptslim 核心模块"]
        CP["compressor.py<br/>保护区 + 冗余模式 + 净收益闸门"]
        LC["smart_compress<br/>LLM 语义压缩（可选）"]
        TK["tokenizer.py<br/>多模型 tiktoken 计数"]
        CA["cache.py<br/>Anthropic Prompt Caching 分析"]
    end

    S --> CP
    P --> CP
    C --> CP
    C --> LC
    C --> TK
    C --> CA
    CP -->|"token 下降且保护区完好"| OUT["压缩后 Prompt"]
    CP -->|"否则"| ORIG["原文返回"]
    OUT --> API["LLM API"]
    ORIG --> API
```

### Protected regions & redundancy coverage

| Kind | Examples |
|------|----------|
| English fillers | `um, uh, hmm, basically, literally, actually` |
| English modifiers | `very, really, extremely, absolutely` (kept next to negations) |
| English verbose phrases | `in order to → to`, `due to the fact that → because` |
| Chinese fillers | standalone sentence-initial particles `嗯/啊/哦/呃`, clause-final `呀/啦/嘛/吧` |
| Chinese modifiers | `非常, 特别, 极其, 十分, 超级, 相当` |
| Polite boilerplate | `希望对你有所帮助, 如有问题请随时联系` |
| Repeated punctuation | `！！→！`, `？？→？` (repeated Chinese characters are no longer collapsed) |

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

```
Token total (gpt-4o, 24 samples)

before  ████████████████████████████████████████  1589
after   █████████████████████████████████████      1455   -8.4%

Per-sample savings distribution (min 0% / mean 11.2% / max 35.3%)

0%      ███████████████████  (fallback / already concise)
~10%    ██████████████████
~20%    ███████████
~30%+   ██████
```

Savings depend entirely on how redundant your prompts are; the range above is what this corpus produces, not a promise about your traffic. Retention is measured with regexes independent of the library's own protection logic.

## Content routing, budget API & guarded smart compression (v0.7.0)

- `classify_content(text)` / `route_compress(text)`: deterministic routing —
  JSON → lossless tool-JSON compaction, logs → consecutive-repeat collapse
  with explicit `[repeated xN]` markers, code → whitespace tidy only
  (no prose rules), prose → rule compression with protected regions.
  No net gain on a route falls back to the original text.
- `compress_to_budget(text, target_tokens=... | rate=...)`: ladder of
  routing → full dedupe → extractive clause/line dropping (number/negation
  lines kept longest) → marked tail truncation. Extractive/truncate stages
  are lossy and labelled in `strategy`; `achieved` reports whether the
  target was met. Already within budget returns the text untouched.
- `smart_compress_guarded(...)` returns `SmartResult`: protected regions are
  masked before the LLM call and placeholder count/order is verified in the
  output, the payload is wrapped as data (injection isolation), output is
  budget-checked, and every failure falls back to rule compression with an
  explicit `reason` marker. `smart_compress()` keeps its string signature.
- `promptslim.evals.run_evals()`: offline three-tier eval (none / rules /
  budget70) over built-in samples with annotated key facts. Current local
  numbers: rules tier fact retention 100% at token ratio 0.86; budget70
  fact retention 66.7% at ratio 0.59 — budget forcing is lossy, by design
  and measured. This is a local deterministic proxy, **not** downstream
  LLM task accuracy; real downstream evals need an API key and a public set.

## Tests & quality

| Suite | Cases | Focus |
|---|:---:|---|
| `tests/test_promptslim.py` | 36 | core compression, tokenizer, cache analysis, CLI, patch/unpatch |
| `tests/test_preserve_regions.py` | 38 | protected regions, net-benefit gate, fallback behaviour |
| `tests/test_prefix_and_json.py` | 12 | Prefix-Safe, lossless/lossy tool JSON, patch cache-safety |
| `tests/test_p1_cache_protection.py` | 10 | cumulative-prefix cache analysis, region verification, dup-line modes, content-parts/Responses patch |
| `tests/test_p1_cost_cli.py` | 6 | dated/provider cost resolution, CLI rich output and smart guard fallback |
| `tests/test_p2_routing_budget_evals.py` | 12 | content routing, budget API, guarded smart compression, offline evals |
| `tests/test_p2_cli_input.py` | 6 | CLI file input size cap, friendly errors, compare delta signs |
| Total (`pytest` run) | **120 passed** | collected cases across the seven suites; CI matrix: Python 3.10 / 3.11 / 3.12 |

```bash
pip install -e ".[dev]"
python -m pytest tests/ -v
```

## Token counting

- `count(text, model)` counts **content tokens only**.
- `count_message()` / `count_messages()` add the chat-format overhead: +3 tokens per message (role + separators) and +3 tokens of reply priming per conversation. This follows the publicly documented OpenAI chat accounting and is an **estimate** for other providers.
- Only OpenAI models use their native BPE encoding (`o200k_base` for gpt-4o/o1/o3, `cl100k_base` for gpt-4/gpt-3.5). Claude, DeepSeek and Qwen have no publicly available offline tokenizer, so they are approximated with `cl100k_base` — **not exact**. Use `promptslim.tokenizer.is_native(model)` to check.
- Offline use: tiktoken downloads BPE files on first use. Point `TIKTOKEN_CACHE_DIR` at a pre-populated cache directory to run fully offline; set `PROMPTSLIM_OFFLINE=1` to make an unavailable encoder fall back to a character-based estimate instead of retrying downloads.
- `cost(model, input_t, output_t)` resolves exact names, `provider/model` forms, and dated/versioned variants (longest boundary match, e.g. `gpt-4o-mini-2024-07-18`) to the `COST` table; unknown models fall back to `default`.

## Compared to alternatives

| | PromptSlim | promptfoo | Langfuse | tiktoken |
|--|:---:|:---:|:---:|:---:|
| Pre-call compression | ✓ | ✗ | ✗ | ✗ |
| Rule-based dedup | ✓ (conservative, protected regions) | ✗ | ✗ | ✗ |
| LLM smart compression | ✓ | ✗ | ✗ | ✗ |
| Prompt caching analysis | ✓ | ✗ | ✗ | ✗ |
| Token counting | ✓ | partial | ✗ | ✓ |
| Chinese + English | ✓ | partial | ✗ | ✗ |
| CLI + SDK | ✓ | ✓ | ✓ | SDK only |

## Pair with AI Cost Sentinel

Slim before the call, track after it. Together they close the cost-optimization loop:

```mermaid
flowchart LR
    A["Prompt<br/>（含冗余）"] --> B["PromptSlim<br/>quick_slim / patch_openai"]
    B -->|"压缩后 prompt"| C["AI Cost Sentinel<br/>:8000 代理"]
    C -->|"转发"| D["上游 LLM API"]
    D -->|"usage"| C
    C --> E["SQLite<br/>调用与费用"]
    E --> F["仪表盘 / 预算告警"]
```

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

More on [ai-cost-sentinel](https://github.com/UniqueDevJing/ai-cost-sentinel).

## Project structure

```
promptslim/
├── promptslim/
│   ├── compressor.py   # protected regions + redundancy patterns + net-benefit gate + LLM compressor
│   ├── tokenizer.py    # multi-model token counting
│   ├── patch.py        # OpenAI SDK monkey-patch
│   ├── cache.py        # Anthropic Prompt Caching analysis
│   ├── cli.py          # CLI entry
│   └── __main__.py
├── scripts/
│   ├── benchmark.py        # reproducible benchmark (fixed seed, built-in corpus)
│   └── generate_demo_gif.py
├── tests/                  # 120 tests (core + protected regions + prefix/JSON + P1 + P2)
├── docs/assets/pipeline.svg  # animated pipeline diagram
├── demo.gif / demo-new.png   # CLI demo
├── .github/workflows/        # CI: test matrix + PyPI publish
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

Released under the MIT License — see [LICENSE](LICENSE) for details.
