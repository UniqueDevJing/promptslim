"""
PromptSlim — AI 提示词瘦身工具包
从源头减少 Token 消耗，支持多模型、中英文、Prompt Caching。
"""

__version__ = "0.6.0"

from .cache import CacheReport, analyze, detect_volatile  # noqa: F401
from .compressor import (  # noqa: F401
    CompressReport,
    SlimResult,
    compact_tool_json,
    compress,
    expand_tool_json,
    looks_like_code,
    protect_regions,
    quick_slim,
    restore_regions,
    smart_compress,
    strip_text,
    verify_regions,
)
from .patch import patch_openai, unpatch_openai  # noqa: F401
from .tokenizer import (  # noqa: F401
    COST,
    cost,
    count,
    count_batch,
    count_message,
    count_messages,
    est_zh,
    is_native,
)
