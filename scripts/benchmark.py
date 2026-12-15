"""可复现基准：压缩率 vs 关键词 / 数字 / 否定词 / 代码保留率

用法：
    python scripts/benchmark.py                # 固定种子，内置语料，无需任何外部下载
    python scripts/benchmark.py --json         # 机器可读输出
    python scripts/benchmark.py --seed 7 -n 40

说明：
- 语料完全内置（下方 _POOLS / _SAMPLES），用固定种子随机组装，重复运行结果一致。
- 保留率用**独立于 promptslim 的正则**从压缩结果里重新提取后比对，
  不复用库内部的保护区逻辑，避免自己给自己打分。
"""

from __future__ import annotations

import argparse
import json
import random
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from promptslim.compressor import compress  # noqa: E402
from promptslim.tokenizer import is_native  # noqa: E402

DEFAULT_SEED = 20260612
DEFAULT_N = 24

# ── 独立提取器（不依赖 promptslim 的保护区实现）──────────────────
_RE_NUMBER = re.compile(r"\d+(?:[.,]\d+)*%?")
_RE_NEGATION = re.compile(
    # 「非常」「无比」里的「非」「无」是程度副词的组成部分，不是否定词，显式排除
    r"不|没|无(?!比)|非(?!常)|未|别"
    r"|\b(?:not|no|never|without|neither|nor|cannot|can't|won't|don't)\b",
    re.IGNORECASE,
)
_RE_CODE = re.compile(r"```[\s\S]*?```|`[^`\n]+`")

# ── 语料池 ─────────────────────────────────────────────────
_ZH_VERBOSE = [
    "嗯，那个我想说的是，这个功能非常非常好用，对吧？",
    "希望以上内容对你有所帮助，如果有任何问题，请随时联系我。",
    "感谢你的阅读，欢迎提出宝贵意见。",
    "那个，我其实想说的是，这个模块极其稳定，真的。",
    "说白了就是，嗯，我们十分需要把这个接口改一下。",
]
_EN_VERBOSE = [
    "I would like to basically say that this is really very important.",
    "In order to make this work, due to the fact that it is important to note that we need tests.",
    "It is worth noting that, at the end of the day, a large number of users are affected.",
    "Um, I just wanted to say that this is extremely helpful, actually.",
    "Please note that the majority of requests have the ability to be cached.",
]
_ZH_CORE = [
    "捕获异常并处理异常情况，返回值在100以上才算成功。",
    "三个参数分别是 timeout、retries 和 backoff，不要修改默认值。",
    "这个接口未做鉴权，绝对不能暴露到公网。",
    "订单金额超过 1000 元时必须走人工审核，不允许自动放行。",
    "请不要删除 src/core/engine.py 里的 fallback 分支。",
]
_EN_CORE = [
    "Do not remove the fallback branch in src/core/engine.py.",
    "The retry limit is 3 and it must never exceed 10 requests per minute.",
    "This endpoint is not authenticated and cannot be exposed publicly.",
    "Values above 100 are rejected without any warning.",
    "The word 'like' must be preserved verbatim in the output.",
]
_CODE = [
    "```python\ndef fetch(url, timeout=30):\n    if not url:\n        raise ValueError(\"url required\")\n    return requests.get(url, timeout=timeout)\n```",
    "```js\nconst parse = (raw) => {\n  if (!raw) return null;\n  return JSON.parse(raw);\n};\n```",
    "调用 `client.chat.completions.create()` 时不要覆盖 `messages` 字段。",
]
_JSON = [
    '{"model": "gpt-4o", "temperature": 0.1, "max_tokens": 2048}',
    '{"id": 42, "tags": ["a", "b"], "nested": {"ok": true}}',
    "[1, 2, 3, 4, 5]",
]
_TEMPLATES = [
    "请帮我分析 {core} 相关的这段代码：\n{code}\n配置如下：{json}\n{verbose}",
    "Context: {core}\n\n{verbose}\n\nHere is the snippet:\n{code}\n\nPayload: {json}",
    "{verbose}\n{core}\n参考 {url} 的说明，模板变量 {var} 不要动。",
    "{core}\n{verbose}",
]
_URLS = ["https://example.com/docs/api?v=2", "https://internal.local/a/b/c?x=1"]
_VARS = ["{user_name}", "{{order_id}}"]
_KEYWORDS = ["异常", "参数", "timeout", "retries", "fallback", "engine.py", "authenticated", "verbatim"]


def build_corpus(seed: int = DEFAULT_SEED, n: int = DEFAULT_N) -> list[dict]:
    """固定种子组装语料：每次运行完全一致"""
    rng = random.Random(seed)
    samples: list[dict] = []
    for i in range(n):
        template = _TEMPLATES[i % len(_TEMPLATES)]
        text = template.format(
            core=rng.choice(_ZH_CORE if i % 2 == 0 else _EN_CORE),
            verbose=rng.choice(_ZH_VERBOSE if i % 2 == 0 else _EN_VERBOSE),
            code=rng.choice(_CODE),
            json=rng.choice(_JSON),
            url=rng.choice(_URLS),
            var=rng.choice(_VARS),
        )
        samples.append({"id": i, "text": text})
    return samples


def _retention(original: str, compressed: str, pattern: re.Pattern) -> tuple[int, int]:
    """返回 (保留数, 总数)"""
    items = pattern.findall(original)
    if not items:
        return 0, 0
    kept = sum(1 for item in items if item in compressed)
    return kept, len(items)


def evaluate(sample: dict, model: str) -> dict:
    text = sample["text"]
    result = compress(text, model=model)
    out = result.compressed

    kw_total = [k for k in _KEYWORDS if k in text]
    kw_kept = [k for k in kw_total if k in out]
    num_kept, num_total = _retention(text, out, _RE_NUMBER)
    neg_kept, neg_total = _retention(text, out, _RE_NEGATION)
    code_kept, code_total = _retention(text, out, _RE_CODE)

    return {
        "id": sample["id"],
        "tokens_before": result.tokens_before,
        "tokens_after": result.tokens_after,
        "savings_pct": round(
            (result.tokens_before - result.tokens_after) / result.tokens_before * 100, 1
        ) if result.tokens_before else 0.0,
        "fallback": result.fallback,
        "keywords": [len(kw_kept), len(kw_total)],
        "numbers": [num_kept, num_total],
        "negations": [neg_kept, neg_total],
        "code": [code_kept, code_total],
        "protected_regions": len(result.regions),
    }


def _pct(kept: int, total: int) -> float:
    return round(kept / total * 100, 1) if total else 100.0


def run(seed: int = DEFAULT_SEED, n: int = DEFAULT_N, model: str = "gpt-4o") -> dict:
    samples = build_corpus(seed, n)
    rows = [evaluate(s, model) for s in samples]

    def total(key: str) -> tuple[int, int]:
        k = sum(r[key][0] for r in rows)
        t = sum(r[key][1] for r in rows)
        return k, t

    tok_before = sum(r["tokens_before"] for r in rows)
    tok_after = sum(r["tokens_after"] for r in rows)
    kw, num, neg, code = total("keywords"), total("numbers"), total("negations"), total("code")
    pcts = [r["savings_pct"] for r in rows]

    return {
        "seed": seed,
        "samples": n,
        "model": model,
        "token_counting": "native" if is_native(model) else "approximate",
        "tokens_before": tok_before,
        "tokens_after": tok_after,
        "overall_savings_pct": round((tok_before - tok_after) / tok_before * 100, 1) if tok_before else 0.0,
        "savings_pct_min": min(pcts),
        "savings_pct_max": max(pcts),
        "savings_pct_mean": round(sum(pcts) / len(pcts), 1),
        "keyword_retention_pct": _pct(*kw),
        "number_retention_pct": _pct(*num),
        "negation_retention_pct": _pct(*neg),
        "code_retention_pct": _pct(*code),
        "fallbacks": sum(1 for r in rows if r["fallback"]),
        "rows": rows,
    }


def _print(summary: dict) -> None:
    print(f"promptslim benchmark — seed={summary['seed']} samples={summary['samples']} model={summary['model']}")
    print(f"token 计数口径: {'原生编码' if summary['token_counting'] == 'native' else '近似估算（cl100k_base）'}")
    print("-" * 78)
    print(f"{'样本':>4} {'原始':>8} {'压缩后':>8} {'节省%':>8} {'关键词':>8} {'数字':>8} {'否定词':>8} {'代码':>8}")
    for r in summary["rows"]:
        print(
            f"{r['id']:>4} {r['tokens_before']:>8} {r['tokens_after']:>8} {r['savings_pct']:>8}"
            f" {r['keywords'][0]}/{r['keywords'][1]:<6} {r['numbers'][0]}/{r['numbers'][1]:<6}"
            f" {r['negations'][0]}/{r['negations'][1]:<6} {r['code'][0]}/{r['code'][1]:<6}"
            + ("  [回退]" if r["fallback"] else "")
        )
    print("-" * 78)
    print(f"总 token: {summary['tokens_before']} -> {summary['tokens_after']}"
          f"  (总体节省 {summary['overall_savings_pct']}%)")
    print(f"单样本节省率: min {summary['savings_pct_min']}% / mean {summary['savings_pct_mean']}%"
          f" / max {summary['savings_pct_max']}%")
    print(f"关键词保留率: {summary['keyword_retention_pct']}%")
    print(f"数字保留率:   {summary['number_retention_pct']}%")
    print(f"否定词保留率: {summary['negation_retention_pct']}%")
    print(f"代码保留率:   {summary['code_retention_pct']}%")
    print(f"回退原文样本数: {summary['fallbacks']} / {summary['samples']}")


def main() -> int:
    p = argparse.ArgumentParser(description="promptslim 可复现基准")
    p.add_argument("--seed", type=int, default=DEFAULT_SEED)
    p.add_argument("-n", "--samples", type=int, default=DEFAULT_N)
    p.add_argument("-m", "--model", default="gpt-4o")
    p.add_argument("--json", action="store_true", help="JSON 输出")
    args = p.parse_args()

    summary = run(seed=args.seed, n=args.samples, model=args.model)
    if args.json:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    else:
        _print(summary)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
