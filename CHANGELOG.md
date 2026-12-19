# Changelog

## [Unreleased]

### Fixed
- CLI file inputs are capped at 10 MiB; explicit `file:` paths and legacy
  direct paths now reject missing/unreadable/oversized files with exit code 1
  and a friendly stderr message instead of a traceback.
- `promptslim compare` now shows the correct sign when the second text has
  more characters or tokens than the first.
- `tokenizer.cost()` now resolves dated/versioned and `provider/model` names
  to the longest matching `COST` key instead of charging `default` pricing.
- CLI rich markup is no longer printed literally for slim fallback and smart
  dry-run messages; `promptslim smart` uses the guarded compressor, reports
  fallback reasons, and exits cleanly when the API key/config is missing.
- README test matrix and badges synced with the actual collected suite counts.

## [0.7.0] - 2026-12-19

### Added
- Content routing: `classify_content` / `route_compress` (JSON → lossless
  compaction, log → repeat collapse with markers, code → whitespace tidy
  only, prose → rule compression); no-gain routes fall back to original.
- Budget API: `compress_to_budget(target_tokens=|rate=)` ladder
  (routing → dedupe-all → extractive → marked truncation), lossy stages
  labelled in `strategy`, `achieved` flag, untouched when within budget.
- `smart_compress_guarded` returning `SmartResult`: protected-region
  masking + placeholder verification, injection isolation, budget check,
  marked fallback to rule compression on any failure.
- `promptslim.evals.run_evals()`: offline deterministic three-tier eval
  (none/rules/budget70) with annotated key facts — a local proxy metric,
  explicitly not downstream LLM accuracy. Rules tier: 100% fact retention
  at 0.86 token ratio; budget70: 66.7% at 0.59 (lossy, measured).

## [0.6.0] - 2026-12-19

### Changed
- **`cache.analyze()` rewritten on cumulative-prefix semantics**:
  tools → system → messages order, per-model minimum cacheable length
  table (overridable), 5m/1h TTL write multipliers (1.25x/2x),
  volatile-content detection (UUID / ISO datetime / date / timestamp /
  current-time phrases) that invalidates downstream breakpoints, and
  suggested breakpoints (max 4). `cacheable_tokens` is now the
  cumulative prefix at the last suggested breakpoint.
- **`dup_line` now removes only consecutive duplicate lines by default**;
  non-consecutive repeats are usually structural. `dedupe_lines="all"`
  restores the old behaviour, `"off"` disables it (on `compress` /
  `strip_text` / `quick_slim`).
- **Patch covers content-parts and the Responses API**: text parts are
  compressed (non-text parts untouched, static roles still exempt);
  Responses `input` is compressed, `instructions` never, and
  `function_call_output` goes through lossless tool-JSON compaction.

### Fixed
- Protected-region verification is now count + order based
  (`verify_regions`): a dropped duplicate region or a reordered
  placeholder no longer passes as preserved.
- `_find_balanced` is string/escape aware: braces inside JSON strings
  and escaped quotes no longer break span detection; mismatched
  brackets abandon the span; only outermost spans are returned.
- `quick_slim()` exposes `preserve_prefix_lines` like `compress()`.

## [0.5.0] - 2026-12-19

### Fixed
- **`compact_tool_json()` is now truly lossless by default** (`lossless=True`):
  null / empty string / empty array / empty object and list elements are
  preserved; uniform dict lists pack only when key sets are identical, with a
  `_pslim_packed` marker and `_n` row count; new `expand_tool_json()`
  round-trips marked structures (plain `_schema`/`rows` data is untouched).
  The net-benefit gate now compares token counts, not character length.
  The old empty-pruning behaviour is explicit opt-in via `lossless=False`
  (lossy); `lossless=True` + `drop_empty=True` raises `ValueError`.
- **Patch cache-safety**: `system`/`developer` messages are never compressed;
  `user`/`tool` compression is deterministic, so identical messages produce
  byte-identical output every turn and history re-compression keeps prompt/KV
  cache prefixes stable. `model` is passed through for counting, positional
  `messages` are handled, content-parts pass through untouched,
  `aggressive=True` maps to lossy tool compaction (default lossless), and
  `patch_openai()` raises `ImportError` when openai is not installed instead
  of silently pretending to install.

### Changed
- Dependencies split into extras: core requires only `tiktoken`;
  `promptslim[smart]` adds `httpx`, `promptslim[cli]` adds `rich`
  (both lazily imported with install hints).
- README test counts corrected to the measured 86 passed.

### Fixed (preserve-regions, previously unreleased)
- **Semantic damage**: content words, numbers and negations are no longer deleted
  (`捕获异常` / `100以上` / `三个参数` / `not very good` / `the word 'like'` all survive).
- Protected regions: fenced & inline code, JSON objects/arrays, `{var}` / `{{var}}`,
  quoted strings, URLs, file paths, numbers and negations are masked before
  compression and restored verbatim.
- Chinese rules now match on word / clause boundaries instead of deleting single
  characters; entries that change meaning (`异常`, `以上`, `个`, `like/right/so/okay/well`,
  duplicated-character folding) were removed.
- `looks_like_code()` is now evaluated per fenced block / paragraph, so a Chinese
  prompt containing code is no longer left unprotected.
- `unpatch_openai()` is no longer a no-op (missing `global` declarations for the
  sync and async paths); patch/unpatch now work as a pair.
- Net-benefit gate: falls back to the original text when the token count does not
  drop, or when the protected-region retention ratio is below the threshold
  (`min_keep_ratio` / `PROMPTSLIM_MIN_KEEP_RATIO` / `--min-keep-ratio`).
- Token counting: no longer claims to be exact for Claude / DeepSeek / Qwen;
  `TIKTOKEN_CACHE_DIR` offline use and `PROMPTSLIM_OFFLINE=1` fallback documented;
  `count_message()` / `count_messages()` account for role/separator overhead.

### Added
- `promptslim slim --diff` / `--dry-run` (per-rule report) and `smart --dry-run`.
- `scripts/benchmark.py`: reproducible benchmark (fixed seed, built-in corpus).
- README / demo GIF numbers now come from the benchmark instead of hardcoded figures.

## [0.4.1] - 2026-06-25

### Fixed
- Restored 40+ Chinese & English redundancy patterns lost in 0.4.0 merge
- Version unified across pyproject.toml and __init__.py
- Test file renamed: test_prompslim.py → test_promptslim.py
- README code examples fixed (report.slimmed → report.compressed, cost_per_call_saved → cost_saved)
- CI workflow fixed for promptslim repo structure

## [0.4.0] - 2026-06-19

### Changed
- Merged redundancy engine into compressor (`strip_text`)
- Replaced SlimReport with CompressReport dataclass
- Simplified tokenizer API: `count`, `count_batch`, `est_zh`, `cost`
- Renamed cache API: `analyze`/`CacheReport`
- Removed redundancy.py and reporter.py modules
- Pre-compiled regex patterns at module level

## [0.3.0] - 2026-06-17

### Added
- 40+ Chinese + English redundancy patterns (V2)
- Code block protection (`_is_code_like()` auto-detection)
- Anthropic Prompt Caching analysis module (`cache.py`)
- `--cache` CLI flag for cache breakpoint analysis
- `quick_slim()` cache_messages parameter for one-line cache savings estimate
- README_zh.md Chinese documentation
- Context-aware English filler removal (sentence-start only)

### Changed
- Refactored redundancy engine with context-aware rules
- More aggressive Chinese redundancy patterns while maintaining code safety
- Improved mixed Chinese-English text handling

## [0.2.0] - 2026-06-16

### Added
- Basic Chinese redundancy detection
- Multi-model token counting (GPT / Claude / DeepSeek / Qwen)
- CLI `count`, `slim`, `smart`, `compare` subcommands
- Python SDK public API exports

### Fixed
- Mixed Chinese-English redundancy detection
- Chinese whitespace removal edge cases
- Rich console encoding on Windows

## [0.1.0] - 2026-06-15

### Added
- Initial release
- English redundancy pattern detection
- Rule-based compression engine
- Token counting with tiktoken
- SlimReport with savings metrics
