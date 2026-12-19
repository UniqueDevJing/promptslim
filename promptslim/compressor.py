"""文本压缩器 — 结构化保护区 + 中英文冗余检测 + LLM 深度压缩

安全模型（v0.5.0 起）：
1. **保护区**：压缩前把不可压缩内容替换成占位符，压缩后原样还原。
   保护区包括：围栏代码块、行内代码、JSON 对象/数组、`{var}` / `{{var}}` 模板占位符、
   引号内字符串、URL、文件路径、数字、否定词（不/没/无/非/未/别 + not/no/never/without）。
2. **词边界**：中文规则不再用字符类逐字删除，只在词/分句边界上删除。
3. **净收益闸门**：压缩后 token 数没有变少、或保护区保留率低于阈值时，直接回退原文。
"""

from __future__ import annotations

import json
import logging
import os
import re
from dataclasses import dataclass, field

from .tokenizer import cost, count

logger = logging.getLogger(__name__)

# ═══════════════════════════════════════════════════
# 代码检测（分段判断）
# ═══════════════════════════════════════════════════
_CODE_SIGNS = [
    re.compile(r"^\s*(def |class |import |from |return |func |var |let |const )", re.M),
    re.compile(r"[{}\[\]]"),
    re.compile(r"->\s*\w"),
]
_FENCE = re.compile(r"```[\s\S]*?```|~~~[\s\S]*?~~~")


def _segment_looks_like_code(seg: str) -> bool:
    """判断单个片段（不含围栏块）是否像代码"""
    if not seg.strip():
        return False
    zh = sum(1 for c in seg if "\u4e00" <= c <= "\u9fff")
    # 片段内部仍然按中英文比例判断，但不会因为"整段中文多"而放弃其它片段的保护
    if len(seg) > 0 and zh / len(seg) > 0.3:
        return False
    lines = seg.strip().split("\n")
    if len(lines) < 2:
        return False
    code_lines = sum(1 for line in lines if any(p.search(line) for p in _CODE_SIGNS))
    if code_lines / len(lines) > 0.5:
        return True
    non_empty = [line for line in lines if line.strip()]
    if len(non_empty) >= 3:
        indented = sum(1 for line in non_empty if line.startswith(("    ", "\t")))
        if indented / len(non_empty) > 0.4:
            return True
    return False


def looks_like_code(text: str) -> bool:
    """分段判断：任何一个围栏块或段落像代码即返回 True。

    旧实现是整段判断，且中文占比 >30% 直接放弃保护，导致「中文说明 + 代码块」
    的 prompt 完全不受保护。现在逐个围栏块 / 段落判断。
    """
    if not text or not text.strip():
        return False
    if _FENCE.search(text):
        return True
    # 逐段落判断（空行分段）
    return any(_segment_looks_like_code(para) for para in re.split(r"\n\s*\n", text))


# ═══════════════════════════════════════════════════
# 保护区
# ═══════════════════════════════════════════════════
PLACEHOLDER_FMT = "__PSLIM_KEEP_{i}__"
_PLACEHOLDER_RE = re.compile(r"__PSLIM_KEEP_(\d+)__")
_MAX_JSON_SPAN = 4000

_ZH_NEG_CHARS = "不|没|无|非(?!常)|未|别"
_EN_NEG_WORDS = (
    r"not|no|never|without|neither|nor|none|nobody|nothing|nowhere|cannot"
    r"|can't|won't|don't|doesn't|didn't|isn't|aren't|wasn't|weren't"
    r"|shouldn't|wouldn't|couldn't|mustn't|haven't|hasn't|hadn't"
)

# 顺序即优先级：先匹配的保护区不会被后匹配的覆盖
_REGION_PATTERNS: list[tuple[str, re.Pattern]] = [
    ("fenced_code", re.compile(r"```[\s\S]*?```|~~~[\s\S]*?~~~")),
    ("inline_code", re.compile(r"`[^`\n]+`")),
    ("url", re.compile(r"(?:https?|ftp)://[^\s<>\"'`]+|www\.[^\s<>\"'`]+")),
    ("json", re.compile(r"@@JSON@@")),  # 占位，实际由 _find_balanced 扫描
    ("template", re.compile(r"\{\{?[^{}\n]{1,80}\}?\}")),
    (
        "file_path",
        re.compile(
            r"[A-Za-z]:[\\/][\w.\-]+(?:[\\/][\w.\-]+)*"
            r"|(?<![\w/])\.{0,2}/[\w.\-]+(?:/[\w.\-]+)*"
            r"|\b[\w.\-]+(?:/[\w.\-]+)+\b"
        ),
    ),
    (
        "quoted",
        re.compile(
            r"\"[^\"\n]{0,300}\""
            r"|“[^”\n]{0,300}”"
            r"|‘[^’\n]{0,300}’"
            r"|「[^」\n]{0,300}」"
            r"|(?<![\w\\])'[^'\n]{1,300}'(?![\w])"
        ),
    ),
    ("number", re.compile(r"\d+(?:[.,:]\d+)*%?")),
    ("negation", re.compile(rf"{_ZH_NEG_CHARS}|\b(?:{_EN_NEG_WORDS})\b", re.IGNORECASE)),
]


def _find_balanced(text: str) -> list[tuple[int, int]]:
    """扫描平衡的 {...} / [...] 片段（JSON 对象/数组、模板占位符）。

    字符串感知：引号内的括号不计深度，反斜杠转义不误判引号结束
    （如 {"a": "} 不是结束"}、{"a": "\\"}"}）。括号类型必须配对，
    错配（如 {[}]）整段放弃。只返回最外层片段，内层不重复返回。
    """
    spans: list[tuple[int, int]] = []
    pairs = {"{": "}", "[": "]"}
    closers = set(pairs.values())
    i = 0
    n = len(text)
    while i < n:
        if text[i] not in pairs:
            i += 1
            continue
        stack: list[str] = []
        j = i
        in_string = False
        quote = ""
        escaped = False
        matched_end = -1
        while j < n and j - i <= _MAX_JSON_SPAN:
            c = text[j]
            if in_string:
                if escaped:
                    escaped = False
                elif c == "\\":
                    escaped = True
                elif c == quote:
                    in_string = False
            elif c in ('"', "'"):
                in_string = True
                quote = c
            elif c in pairs:
                stack.append(pairs[c])
            elif c in closers:
                if not stack or stack[-1] != c:
                    break  # 错配：放弃本段
                stack.pop()
                if not stack:
                    matched_end = j + 1
                    break
            j += 1
        if matched_end > i + 2:
            spans.append((i, matched_end))
            i = matched_end
        else:
            i += 1
    return spans


@dataclass
class Region:
    kind: str
    text: str
    placeholder: str
    prefix: str = "__PSLIM_KEEP_"


def _pick_prefix(text: str) -> str:
    """避免原文本身已含占位符时发生还原冲突"""
    prefix = "__PSLIM_KEEP_"
    while re.search(re.escape(prefix) + r"\d+__", text):
        prefix += "X"
    return prefix


def protect_regions(text: str) -> tuple[str, list[Region]]:
    """把不可压缩内容替换成占位符，返回 (掩码文本, 保护区列表)"""
    if not text:
        return text, []
    prefix = _pick_prefix(text)
    spans: list[tuple[int, int, str]] = []

    def claim(start: int, end: int, kind: str) -> None:
        for s, e, _ in spans:
            if start < e and s < end:  # 与更高优先级保护区重叠
                return
        spans.append((start, end, kind))

    json_spans = _find_balanced(text)
    for kind, pattern in _REGION_PATTERNS:
        if kind == "json":
            for s, e in json_spans:
                claim(s, e, "json")
            continue
        for m in pattern.finditer(text):
            claim(m.start(), m.end(), kind)

    spans.sort()
    out: list[str] = []
    regions: list[Region] = []
    last = 0
    for idx, (s, e, kind) in enumerate(spans):
        ph = f"{prefix}{idx}__"
        out.append(text[last:s])
        out.append(ph)
        regions.append(Region(kind=kind, text=text[s:e], placeholder=ph, prefix=prefix))
        last = e
    out.append(text[last:])
    return "".join(out), regions


def restore_regions(masked: str, regions: list[Region]) -> str:
    """把占位符还原成原始保护区内容"""
    if not regions:
        return masked
    pattern = re.compile(re.escape(regions[0].prefix) + r"(\d+)__")

    def _sub(m: re.Match) -> str:
        idx = int(m.group(1))
        return regions[idx].text if idx < len(regions) else m.group(0)

    return pattern.sub(_sub, masked)


def verify_regions(masked: str, regions: list[Region]) -> float:
    """保护区保留率校验（计数 + 顺序），返回 0~1。

    旧口径用子串包含判断：重复文本的保护区即使丢了一个也会因另一份
    相同文本存在而误报保留，且不查顺序。新口径要求每个占位符在掩码
    文本中恰好出现一次且按原顺序出现；任一不满足即不计入保留。
    """
    if not regions:
        return 1.0
    kept = 0
    cursor = 0
    for region in regions:
        if masked.count(region.placeholder) != 1:
            continue
        pos = masked.find(region.placeholder, cursor)
        if pos < 0:
            continue
        kept += 1
        cursor = pos + len(region.placeholder)
    return round(kept / len(regions), 4)


# ═══════════════════════════════════════════════════
# 英文冗余模式
# ═══════════════════════════════════════════════════
# 注意：like / right / so / okay / well 会改变句意（如 "the word 'like'"），已移除
_FILLERS_EN = re.compile(
    r'\b(um|uh|hmm|er|ah|eh|basically|literally|actually|you\s+know|i\s+mean)\b[,\s]*',
    re.IGNORECASE,
)
_MODIFIERS_EN = re.compile(
    r'\b(very|really|extremely|absolutely|quite|rather|highly|totally|completely|definitely|certainly|obviously)\s+',
    re.IGNORECASE,
)
_VERBOSE_EN = [
    (re.compile(r'\bin order to\b', re.IGNORECASE), 'to'),
    (re.compile(r'\bdue to the fact that\b', re.IGNORECASE), 'because'),
    (re.compile(r'\bat this point in time\b', re.IGNORECASE), 'now'),
    (re.compile(r'\bat the present time\b', re.IGNORECASE), 'now'),
    (re.compile(r'\bin the event that\b', re.IGNORECASE), 'if'),
    (re.compile(r'\bon a daily basis\b', re.IGNORECASE), 'daily'),
    (re.compile(r'\bin the near future\b', re.IGNORECASE), 'soon'),
    (re.compile(r'\bthe majority of\b', re.IGNORECASE), 'most'),
    (re.compile(r'\ba large number of\b', re.IGNORECASE), 'many'),
    (re.compile(r'\ba lot of\b', re.IGNORECASE), 'many'),
    (re.compile(r'\bhas the ability to\b', re.IGNORECASE), 'can'),
    (re.compile(r'\bis able to\b', re.IGNORECASE), 'can'),
    (re.compile(r'\bwith regard to\b', re.IGNORECASE), 'about'),
    (re.compile(r'\bin regards to\b', re.IGNORECASE), 'about'),
    (re.compile(r'\bfor the purpose of\b', re.IGNORECASE), 'for'),
    (re.compile(r'\bin the process of\b', re.IGNORECASE), ''),
    (re.compile(r'\bit is important to note that\b', re.IGNORECASE), 'note:'),
    (re.compile(r'\bplease note that\b', re.IGNORECASE), 'note:'),
    (re.compile(r'\bit should be noted that\b', re.IGNORECASE), 'note:'),
    (re.compile(r'\bit is worth noting that\b', re.IGNORECASE), 'note:'),
    (re.compile(r'\bI would like to\b', re.IGNORECASE), 'I will'),
    (re.compile(r'\bI wanted to\b', re.IGNORECASE), 'I will'),
    (re.compile(r'\bjust wanted to\b', re.IGNORECASE), ''),
    (re.compile(r'\bas a matter of fact\b', re.IGNORECASE), ''),
    (re.compile(r'\bneedless to say\b', re.IGNORECASE), ''),
    (re.compile(r'\bit goes without saying that\b', re.IGNORECASE), ''),
    (re.compile(r'\ball things considered\b', re.IGNORECASE), ''),
    (re.compile(r'\bat the end of the day\b', re.IGNORECASE), 'ultimately'),
    (re.compile(r'\bwhen all is said and done\b', re.IGNORECASE), ''),
]

# ═══════════════════════════════════════════════════
# 中文冗余模式（词/分句边界匹配，不再逐字删除）
# ═══════════════════════════════════════════════════
_CJK = r"\u4e00-\u9fff"
# 独立语气词：前面不能是汉字（避免删掉「好啊」「你呢」里的字）
_ZH_INTERJ = r"嗯|啊|哦|噢|呃|哼|嘿|呵|哈|呐|唔"
# 句末语气词：必须位于分句末尾（后面是标点/空白/结尾），且前面是汉字
_ZH_FINAL = r"呀|啦|嘛|吧|呐"
_FILLERS_ZH = re.compile(
    rf"(?<![{_CJK}])(?:{_ZH_INTERJ})+[,，、]?"
    rf"|(?<=[{_CJK}])(?:{_ZH_FINAL})(?=[，。！？、；：,.!?;:\s]|$)"
)
# 「异常」「无比」会改变语义（异常=exception/异常情况），已移除；
# 「十分」后接「钟」（十分钟）、「相当」后接「于」（相当于）、「特别」后接「是」时保留
_MODIFIERS_ZH = re.compile(
    r"(?:非常|特别(?!是)|极其|十分(?!钟)|超级|相当(?!于)|格外|万分|极度)+"
)
_POLITE_ZH = re.compile(
    r'(希望对你有所帮助[。！]?|感谢你的阅读[。！]?|谢谢你的关注[。！]?'
    r'|如果[你有]?任何问题[，,]请[随时]?联系[我我们][。！]?'
    r'|希望以上[内容信息]?对[你有]?所帮助[。！]?'
    r'|以上[就是是]?[我对关于][^。！？\n]{0,20}的[一些]?(回答|解答|回复|想法|建议|分析)[。！]?'
    r'|欢迎[大家]?[提出]?([宝贵]?意见|指正|交流|讨论)[。！]?'
    r'|希望能够?帮到[你您][。！]?)'
)
# 「那个」只在明确的填充用法下删除：位于分句开头，且后接「啥/么」、逗号或人称代词。
# 这样「三个参数」「那个人」不会被破坏。
_MARKER_ZH = re.compile(rf"(?<![{_CJK}])那个(?:[啥么][,，]?|[,，]|(?=[我你他她它咱您]))")
# 只折叠重复标点；不再折叠重复汉字（妈妈/看看/刚刚 会被破坏）
_DUP_PUNCT_ZH = re.compile(r"([，。！？；：、])\1+")

# 基础清理
_BLANK = re.compile(r"\n{3,}")
# 只压缩行内多余空格，行首缩进（4 空格 / Tab）必须保留
_SPACE = re.compile(r"(?<=\S) {2,}")
_DUP_PUNCT = re.compile(r"([！!？?。,，])\1+")
_REPEAT_SENT = re.compile(r"(.{10,})\1{1,}")

# 否定词上下文守卫：否定词前后不删除修饰词（"not very good" ≠ "not good"）
_RAW_NEG_TAIL = re.compile(r"(?:\bnot|\bno|\bnever|\bwithout|\bhardly|\bbarely|\bn't)\s*$", re.IGNORECASE)
_RAW_NEG_HEAD = re.compile(r"^\s*(?:\bnot\b|\bno\b|\bnever\b|\bwithout\b)", re.IGNORECASE)


def _ends_with_negation(prefix: str, neg_placeholders: set[str]) -> bool:
    tail = prefix[-40:]
    if _RAW_NEG_TAIL.search(tail):
        return True
    stripped = tail.rstrip()
    return any(stripped.endswith(p) for p in neg_placeholders)


def _starts_with_negation(rest: str, neg_placeholders: set[str]) -> bool:
    if _RAW_NEG_HEAD.match(rest):
        return True
    stripped = rest.lstrip()
    return any(stripped.startswith(p) for p in neg_placeholders)


# ═══════════════════════════════════════════════════
# 压缩结果
# ═══════════════════════════════════════════════════
def _default_min_keep_ratio() -> float:
    raw = os.getenv("PROMPTSLIM_MIN_KEEP_RATIO", "")
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return 1.0
    return min(max(value, 0.0), 1.0)


DEFAULT_MIN_KEEP_RATIO = _default_min_keep_ratio()


@dataclass
class RuleHit:
    """单条规则的命中记录（用于 --diff / --dry-run 报告）"""
    rule: str
    count: int = 0
    removed: list[str] = field(default_factory=list)
    tokens_removed: int = 0

    def to_dict(self) -> dict:
        return {
            "rule": self.rule,
            "count": self.count,
            "removed": self.removed,
            "tokens_removed": self.tokens_removed,
        }


@dataclass
class SlimResult:
    original: str
    compressed: str
    model: str = "gpt-4o"
    regions: list[Region] = field(default_factory=list)
    hits: list[RuleHit] = field(default_factory=list)
    preserved_ratio: float = 1.0
    tokens_before: int = 0
    tokens_after: int = 0
    fallback: bool = False
    reason: str = ""

    @property
    def tokens_saved(self) -> int:
        return self.tokens_before - self.tokens_after

    def to_dict(self) -> dict:
        return {
            "original_tokens": self.tokens_before,
            "compressed_tokens": self.tokens_after,
            "tokens_saved": self.tokens_saved,
            "protected_regions": len(self.regions),
            "preserved_ratio": self.preserved_ratio,
            "fallback": self.fallback,
            "reason": self.reason,
            "rules": [h.to_dict() for h in self.hits],
        }


def _apply_rules(
    masked: str, neg_placeholders: set[str], model: str, dedupe_lines: str = "consecutive"
) -> tuple[str, list[RuleHit]]:
    hits: list[RuleHit] = []

    def record(rule: str, before: str, after: str, snippets: list[str]) -> None:
        if before == after:
            return
        hit = RuleHit(rule=rule, count=len(snippets), removed=snippets[:5])
        hit.tokens_removed = max(count(before, model) - count(after, model), 0)
        hits.append(hit)

    def sub_with_guards(rule: str, pattern: re.Pattern, replacement: str) -> None:
        nonlocal masked
        before = masked
        snippets: list[str] = []

        def _repl(m: re.Match) -> str:
            snippets.append(m.group(0))
            if _ends_with_negation(m.string[:m.start()], neg_placeholders):
                return m.group(0)
            if _starts_with_negation(m.string[m.end():], neg_placeholders):
                return m.group(0)
            return replacement

        masked = pattern.sub(_repl, masked)
        record(rule, before, masked, snippets)

    # --- 英文模式 ---
    sub_with_guards("en_filler", _FILLERS_EN, "")
    sub_with_guards("en_modifier", _MODIFIERS_EN, "")
    for pattern, replacement in _VERBOSE_EN:
        sub_with_guards("en_verbose", pattern, replacement)

    # --- 中文模式 ---
    sub_with_guards("zh_filler", _FILLERS_ZH, "")
    sub_with_guards("zh_modifier", _MODIFIERS_ZH, "")
    sub_with_guards("zh_polite", _POLITE_ZH, "")
    sub_with_guards("zh_marker", _MARKER_ZH, "")

    # --- 通用清理 ---
    # dup_line 默认仅删连续重复行：非连续的相同行常是结构分隔/列表项/
    # 对照表行，误删会改语义。dedupe_lines="all" 恢复旧的全量去重，
    # "off" 完全关闭。
    if dedupe_lines != "off":
        before = masked
        seen: set[str] = set()
        lines: list[str] = []
        dropped: list[str] = []
        prev_kept = None
        for line in masked.split("\n"):
            stripped = line.strip()
            is_dup = bool(stripped) and (
                stripped in seen if dedupe_lines == "all" else stripped == prev_kept
            )
            if is_dup:
                dropped.append(line)
                continue
            if stripped:
                seen.add(stripped)
                prev_kept = stripped
            lines.append(line)
        masked = "\n".join(lines)
        record("dup_line", before, masked, dropped)

    sub_with_guards("blank_lines", _BLANK, "\n\n")
    sub_with_guards("inline_spaces", _SPACE, " ")
    sub_with_guards("dup_punct", _DUP_PUNCT, r"\1")
    sub_with_guards("dup_punct_zh", _DUP_PUNCT_ZH, r"\1")

    before = masked
    # 只去掉首尾换行与尾部空白；首行缩进必须保留
    masked = masked.strip("\r\n").rstrip()
    record("trim", before, masked, [])

    return masked, hits


def compress(
    text: str,
    model: str = "gpt-4o",
    min_keep_ratio: float | None = None,
    preserve_prefix_lines: int = 0,
    dedupe_lines: str = "consecutive",
) -> SlimResult:
    """规则压缩 + 保护区 + 净收益闸门，返回完整结果（支持 Prefix-Safe 前缀冻结）

    dedupe_lines: "consecutive"（默认，仅删连续重复行）/ "all"（全量去重，
    旧行为）/ "off"（不删重复行）。
    """
    if dedupe_lines not in ("consecutive", "all", "off"):
        raise ValueError(f"dedupe_lines 必须是 consecutive/all/off，收到 {dedupe_lines!r}")
    threshold = DEFAULT_MIN_KEEP_RATIO if min_keep_ratio is None else min_keep_ratio
    result = SlimResult(original=text, compressed=text, model=model)
    if not text or not text.strip():
        return result

    if preserve_prefix_lines > 0:
        lines = text.splitlines(keepends=True)
        if preserve_prefix_lines >= len(lines):
            result.tokens_before = count(text, model)
            result.tokens_after = result.tokens_before
            result.fallback = True
            result.reason = "全部内容均在静态前缀保护区内，跳过压缩以保持 Prompt Caching 命中"
            return result
        prefix = "".join(lines[:preserve_prefix_lines])
        tail = "".join(lines[preserve_prefix_lines:])
        tail_res = compress(
            tail, model=model, min_keep_ratio=min_keep_ratio,
            preserve_prefix_lines=0, dedupe_lines=dedupe_lines,
        )
        combined = prefix + tail_res.compressed
        result.regions = tail_res.regions
        result.hits = tail_res.hits
        result.preserved_ratio = tail_res.preserved_ratio
        result.tokens_before = count(text, model)
        result.tokens_after = count(combined, model)
        if result.tokens_after >= result.tokens_before:
            result.fallback = True
            result.reason = "压缩后 token 数没有减少，回退原文"
            result.compressed = text
            result.tokens_after = result.tokens_before
            return result
        result.compressed = combined
        return result

    masked, regions = protect_regions(text)
    result.regions = regions
    neg_placeholders = {r.placeholder for r in regions if r.kind == "negation"}

    compressed_masked, hits = _apply_rules(masked, neg_placeholders, model, dedupe_lines=dedupe_lines)
    result.hits = hits
    restored = restore_regions(compressed_masked, regions)

    # 保护区保留率校验：占位符计数 + 顺序（见 verify_regions）
    result.preserved_ratio = verify_regions(compressed_masked, regions)

    result.tokens_before = count(text, model)
    result.tokens_after = count(restored, model)

    if result.preserved_ratio < threshold:
        result.fallback = True
        result.reason = f"保护区保留率 {result.preserved_ratio} 低于阈值 {threshold}"
        result.compressed = text
        result.tokens_after = result.tokens_before
        return result

    if result.tokens_after >= result.tokens_before:
        result.fallback = True
        result.reason = "压缩后 token 数没有减少，回退原文"
        result.compressed = text
        result.tokens_after = result.tokens_before
        return result

    result.compressed = restored
    return result


def strip_text(
    text: str,
    model: str = "gpt-4o",
    min_keep_ratio: float | None = None,
    preserve_prefix_lines: int = 0,
    dedupe_lines: str = "consecutive",
) -> str:
    """应用冗余检测模式，在保留语义的前提下精简文本（支持 preserve_prefix_lines 保护 KV Cache）。"""
    if not text:
        return text
    return compress(
        text,
        model=model,
        min_keep_ratio=min_keep_ratio,
        preserve_prefix_lines=preserve_prefix_lines,
        dedupe_lines=dedupe_lines,
    ).compressed


def _prune_empty(value):
    if isinstance(value, dict):
        cleaned = {}
        for k, v in value.items():
            pv = _prune_empty(v)
            if pv is None or pv == "" or pv == [] or pv == {}:
                continue
            cleaned[k] = pv
        return cleaned
    if isinstance(value, list):
        items = [_prune_empty(v) for v in value]
        return [v for v in items if v is not None and v != "" and v != [] and v != {}]
    return value


def _pack_uniform_dicts(value, *, lossless: bool):
    """将同构字典列表 (>=3 条) 列式打包，消除重复 key 名消耗。

    lossless=True 时仅当所有 dict 键集完全相同才打包（缺失键与 null 不可混淆），
    打包结构带 ``_pslim_packed`` 标记与 ``_n`` 行数，可用 expand_tool_json() 还原；
    lossless=False 时沿用旧行为：键取并集、缺失键补 null（有损）。
    """
    if isinstance(value, list) and len(value) >= 3 and all(isinstance(x, dict) for x in value):
        if lossless:
            keys = list(value[0])
            uniform = all(set(item) == set(keys) for item in value)
        else:
            keys = []
            for item in value:
                for k in item:
                    if k not in keys:
                        keys.append(k)
            uniform = True
        if uniform and len(keys) >= 2:
            rows = [
                [_pack_uniform_dicts(item.get(k), lossless=lossless) for k in keys]
                for item in value
            ]
            if lossless:
                return {"_pslim_packed": 1, "_schema": keys, "rows": rows, "_n": len(rows)}
            return {"_schema": keys, "rows": rows}
    if isinstance(value, dict):
        return {k: _pack_uniform_dicts(v, lossless=lossless) for k, v in value.items()}
    if isinstance(value, list):
        return [_pack_uniform_dicts(v, lossless=lossless) for v in value]
    return value


def compact_tool_json(
    raw: str | dict | list,
    *,
    lossless: bool = True,
    drop_empty: bool | None = None,
    pack_tables: bool = True,
    model: str = "gpt-4o",
) -> str:
    """针对 Agent Tool 返回的 JSON 做紧凑化（列式打包 + 去空白）。

    默认 lossless=True 为真无损：不删 null / 空串 / 空数组 / 空对象、不删列表
    元素，同构列表打包带 ``_pslim_packed`` 标记，可用 expand_tool_json() 往返
    还原。lossless=False 为旧有损行为：drop_empty 默认 True，会删空字段与空
    元素、异构 dict 缺失键补 null——仅在确认空值无语义时使用。

    净收益闸门按 token 计数（count(..., model)）：压缩后 token 数未减少时
    返回原文。非 JSON 字符串原样返回。
    """
    if lossless and drop_empty:
        raise ValueError(
            "lossless=True 与 drop_empty=True 冲突：删空值是有损操作，"
            "请改用 lossless=False 显式启用有损模式"
        )
    if isinstance(raw, str):
        try:
            data = json.loads(raw)
        except (json.JSONDecodeError, TypeError):
            return raw
        original_str = raw
    else:
        data = raw
        original_str = json.dumps(raw, ensure_ascii=False, separators=(",", ":"))

    # 无损模式永不删空值；有损模式 drop_empty 默认 True
    cleaned = data if lossless or drop_empty is False else _prune_empty(data)
    packed = _pack_uniform_dicts(cleaned, lossless=lossless) if pack_tables else cleaned
    compact = json.dumps(packed, ensure_ascii=False, separators=(",", ":"))
    return compact if count(compact, model) < count(original_str, model) else original_str


def _is_packed(value) -> bool:
    """是否为 compact_tool_json 无损打包结构（带标记且行列自洽）。"""
    if not isinstance(value, dict) or set(value) != {"_pslim_packed", "_schema", "rows", "_n"}:
        return False
    schema, rows, n = value["_schema"], value["rows"], value["_n"]
    return (
        value["_pslim_packed"] == 1
        and isinstance(schema, list)
        and all(isinstance(k, str) for k in schema)
        and len(set(schema)) == len(schema)
        and isinstance(rows, list)
        and n == len(rows)
        and all(isinstance(row, list) and len(row) == len(schema) for row in rows)
    )


def _expand_packed(value):
    if _is_packed(value):
        schema = value["_schema"]
        return [
            {k: _expand_packed(cell) for k, cell in zip(schema, row, strict=True)}
            for row in value["rows"]
        ]
    if isinstance(value, dict):
        return {k: _expand_packed(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_expand_packed(v) for v in value]
    return value


def expand_tool_json(raw: str | dict | list):
    """还原 compact_tool_json(lossless=True) 的打包结构，返回解析后的 Python 对象。

    只还原带 ``_pslim_packed`` 标记且行列自洽的结构；普通含 ``_schema``/``rows``
    的业务数据原样返回。非 JSON 字符串原样返回。
    """
    if isinstance(raw, str):
        try:
            data = json.loads(raw)
        except (json.JSONDecodeError, TypeError):
            return raw
    else:
        data = raw
    return _expand_packed(data)


def smart_compress(
    text: str,
    model: str = "gpt-4o-mini",
    max_tokens: int = 2048,
    base_url: str = "",
    api_key: str = "",
) -> str:
    api_key = api_key or os.getenv("OPENAI_API_KEY", "")
    base_url = base_url or os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1")
    if not api_key:
        raise ValueError("需要 API 密钥")
    try:
        import httpx
    except ImportError as exc:
        raise ImportError(
            "smart_compress 需要 httpx，请安装：pip install promptslim[smart]"
        ) from exc
    cleaned = strip_text(text, model=model)
    try:
        if looks_like_code(cleaned):
            sys_prompt = "你是代码摘要助手。保留关键逻辑、API 接口，删除冗余注释和示例。"
        else:
            sys_prompt = "你是文本压缩助手。保留所有关键信息，删除冗余表达。"
        resp = httpx.post(
            f"{base_url.rstrip('/')}/chat/completions",
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            json={
                "model": model,
                "messages": [
                    {"role": "system", "content": sys_prompt},
                    {"role": "user", "content": f"压缩以下文本到{max_tokens} tokens以内：\n\n{cleaned}"},
                ],
                "max_tokens": max_tokens,
                "temperature": 0.1,
            },
            timeout=60,
        )
        if resp.status_code == 200:
            compressed = resp.json()["choices"][0]["message"]["content"].strip()
            if len(compressed) < len(cleaned):
                return compressed
        return cleaned
    except Exception as e:
        logger.warning(f"LLM 压缩失败: {e}")
        return cleaned


@dataclass
class CompressReport:
    original: str
    compressed: str
    model: str
    metadata: dict = field(default_factory=dict)

    @property
    def original_tokens(self) -> int:
        return count(self.original, self.model)

    @property
    def compressed_tokens(self) -> int:
        return count(self.compressed, self.model)

    @property
    def tokens_saved(self) -> int:
        return self.original_tokens - self.compressed_tokens

    @property
    def savings_pct(self) -> float:
        if self.original_tokens == 0:
            return 0.0
        return round(self.tokens_saved / self.original_tokens * 100, 1)

    @property
    def cost_saved(self) -> float:
        return cost(self.model, self.tokens_saved, 0)

    def to_dict(self) -> dict:
        return {
            "original_chars": len(self.original),
            "compressed_chars": len(self.compressed),
            "original_tokens": self.original_tokens,
            "compressed_tokens": self.compressed_tokens,
            "tokens_saved": self.tokens_saved,
            "savings_pct": self.savings_pct,
            "cost_saved_usd": round(self.cost_saved, 6),
            "model": self.model,
            "metadata": self.metadata,
        }


def quick_slim(
    text: str,
    model: str = "gpt-4o",
    min_keep_ratio: float | None = None,
    preserve_prefix_lines: int = 0,
    dedupe_lines: str = "consecutive",
) -> CompressReport:
    """快速瘦身：仅规则去冗余，离线执行无需 API。

    preserve_prefix_lines 冻结前 N 行静态前缀（Prompt/KV Cache 友好），
    与 compress/strip_text 口径一致。
    """
    result = compress(
        text,
        model=model,
        min_keep_ratio=min_keep_ratio,
        preserve_prefix_lines=preserve_prefix_lines,
        dedupe_lines=dedupe_lines,
    )
    return CompressReport(
        original=text,
        compressed=result.compressed,
        model=model,
        metadata={
            "fallback": result.fallback,
            "reason": result.reason,
            "protected_regions": len(result.regions),
            "preserved_ratio": result.preserved_ratio,
            "rules": [h.to_dict() for h in result.hits],
        },
    )
