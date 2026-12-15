"""
Generate a terminal-style demo GIF for promptslim.
Uses Pillow — no external recording tools needed.

所有数字都在生成时**实时调用 promptslim / scripts/benchmark.py 计算**，
不再硬编码宣传数字；库不可用时显示中性提示而不是假数据。
"""
from __future__ import annotations

import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

# ── Configuration ──────────────────────────────────────────
W, H = 720, 480
BG = "#1e1e2e"
FG = "#cdd6f4"
GREEN = "#a6e3a1"
CYAN = "#89dceb"
YELLOW = "#f9e2af"
RED = "#f38ba8"
MAGENTA = "#cba6f7"
TITLE_BG = "#181825"
PROMPT_COLOR = GREEN
CMD_COLOR = CYAN
DIALOG_BG = "#313244"
FONT_PATH = None  # auto-detect

OUTPUT = Path(__file__).resolve().parent.parent / "demo.gif"

# Frame timing (ms)
FAST = 500
NORMAL = 1200
SLOW = 2000
PAUSE = 3000

# ── Font detection ─────────────────────────────────────────
def _get_font(size: int) -> ImageFont.FreeTypeFont:
    candidates = [
        "C:/Windows/Fonts/consola.ttf",
        "C:/Windows/Fonts/Cour.ttf",
        "C:/Windows/Fonts/DejaVuSansMono.ttf",
        "C:/Windows/Fonts/JetBrainsMono-Regular.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
        "/usr/share/fonts/TTF/DejaVuSansMono.ttf",
    ]
    for p in candidates:
        if Path(p).exists():
            return ImageFont.truetype(p, size)
    return ImageFont.load_default()


# ── Helpers ────────────────────────────────────────────────
def new_frame() -> tuple[Image.Image, ImageDraw.Draw]:
    img = Image.new("RGB", (W, H), BG)
    draw = ImageDraw.Draw(img)
    # Title bar
    draw.rectangle([0, 0, W, 28], fill=TITLE_BG)
    font_sm = _get_font(13)
    draw.text((12, 5), "Terminal — promptslim demo", fill=GREEN, font=font_sm)
    # Window controls
    for i, color in enumerate(["#f38ba8", "#f9e2af", "#a6e3a1"]):
        draw.ellipse([W - 60 + i * 18, 7, W - 48 + i * 18, 21], fill=color)
    return img, draw


def draw_text(draw, x, y, text, color=FG, size=14):
    font = _get_font(size)
    draw.text((x, y), text, fill=color, font=font)


def draw_prompt(draw, x, y, text, size=14):
    """Draw a shell prompt line"""
    font = _get_font(size)
    draw.text((x, y), "$ ", fill=GREEN, font=font)
    w = font.getlength("$ ")
    draw.text((x + w, y), text, fill=CMD_COLOR, font=font)


def draw_output(draw, x, y, lines, color=FG, size=13):
    """Draw multi-line output"""
    font = _get_font(size)
    for i, line in enumerate(lines):
        draw.text((x, y + i * 19), line, fill=color, font=font)


# ── Live numbers (no hardcoded marketing figures) ───────
DEMO_SLIM_TEXT = (
    "I would like to kindly request that you please help me to analyze "
    "the performance bottlenecks in this code..."
)
DEMO_COMPARE_A = "I would like to kindly request that you please help me to analyze this code..."
DEMO_COMPARE_B = "Analyze this code."


def _slim_stats(text: str):
    """返回 (original_tokens, slimmed_tokens, chars_removed, pct) 或 None"""
    try:
        from promptslim import quick_slim
    except Exception:
        return None
    report = quick_slim(text, "gpt-4o")
    return (
        report.original_tokens,
        report.compressed_tokens,
        len(text) - len(report.compressed),
        report.savings_pct,
    )


def _token_count(text: str):
    try:
        from promptslim.tokenizer import count
    except Exception:
        return None
    return count(text, "gpt-4o")


def _bench_summary():
    try:
        import benchmark
    except Exception:
        return None
    try:
        return benchmark.run(seed=benchmark.DEFAULT_SEED, n=benchmark.DEFAULT_N)
    except Exception:
        return None


# ── Scene generators ───────────────────────────────────────
def scene_help() -> list[Image.Image]:
    """Scene: promptslim --help"""
    frames = []
    help_lines = [
        "usage: promptslim [-h] {count,slim,smart,compare} ...",
        "",
        "AI Prompt Slimmer — Reduce Token Costs at the Source",
        "",
        "positional arguments:",
        "  {count,slim,smart,compare}",
        "    count        Count tokens in text",
        "    slim         Rule-based redundancy removal",
        "    smart        LLM-powered intelligent compression (needs API key)",
        "    compare      Compare token counts between texts",
        "",
        "options:",
        "  -h, --help     show this help message and exit",
        "  --version      show program's version number and exit",
        "",
        "slim options:",
        "  --diff         Per-rule report: what was removed, how many tokens",
        "  --dry-run      Analyse only, write nothing",
    ]

    img, draw = new_frame()
    draw_prompt(draw, 12, 36, "promptslim --help")
    draw_output(draw, 12, 62, help_lines)
    frames.append(img)
    return frames


def scene_slim_typing() -> list[Image.Image]:
    """Scene: typing the slim command"""
    frames = []
    cmd = f'promptslim slim "{DEMO_SLIM_TEXT}"'

    # Frame 1: just the prompt, no command
    img, draw = new_frame()
    draw_prompt(draw, 12, 36, "")
    frames.append(img)

    # Frame 2: partial command
    img, draw = new_frame()
    draw_prompt(draw, 12, 36, cmd[:40])
    frames.append(img)

    # Frame 3: full command
    img, draw = new_frame()
    draw_prompt(draw, 12, 36, cmd)
    frames.append(img)

    return frames


def scene_slim_result() -> list[Image.Image]:
    """Scene: slim results（数字实时计算）"""
    frames = []
    img, draw = new_frame()
    cmd = f'promptslim slim "{DEMO_SLIM_TEXT[:60]}..."'
    draw_prompt(draw, 12, 36, cmd)

    stats = _slim_stats(DEMO_SLIM_TEXT)
    if stats is None:
        result_lines = [
            "",
            "  promptslim not importable — numbers not shown.",
            "  Install the package, then re-run this script.",
        ]
    else:
        before, after, chars_removed, pct = stats
        result_lines = [
            "",
            f"  Original : {before:>4} tokens  ({len(DEMO_SLIM_TEXT)} chars)",
            f"  Slimmed  : {after:>4} tokens",
            "  ──────────────────────────────────",
            f"  Saved    : {before - after:>4} tokens  ({pct}% reduction)",
            f"  Chars    : {chars_removed:>4} chars removed",
            "",
            "  Protected: code / JSON / numbers / negations restored verbatim",
        ]
    draw_output(draw, 12, 62, result_lines)
    for i, line in enumerate(result_lines):
        if "Saved" in line:
            draw.text((12, 62 + i * 19), line, fill=YELLOW, font=_get_font(13))
        elif "Slimmed" in line:
            draw.text((12, 62 + i * 19), line, fill=GREEN, font=_get_font(13))
    frames.append(img)
    return frames


def scene_python_api() -> list[Image.Image]:
    """Scene: Python API usage（数字实时计算）"""
    frames = []
    img, draw = new_frame()

    stats = _slim_stats(DEMO_SLIM_TEXT)
    saved = f"Saved {stats[0] - stats[1]} tokens!" if stats else "Saved ? tokens!"
    pct = f"Cost reduced by {stats[3]:.1f}%" if stats else "Cost reduced by ?%"

    py_lines = [
        "$ python",
        ">>> from promptslim import quick_slim",
        ">>> report = quick_slim(my_long_prompt)",
        '>>> print(f"Saved {report.tokens_saved} tokens!")',
        saved,
        '>>> print(f"Cost reduced by {report.savings_pct:.1f}%")',
        pct,
        ">>>",
    ]
    for i, line in enumerate(py_lines):
        if line.startswith("$"):
            draw.text((12, 36 + i * 19), line, fill=GREEN, font=_get_font(14))
        elif line.startswith(">>>"):
            draw.text((12, 36 + i * 19), line, fill=CMD_COLOR, font=_get_font(14))
        elif line.startswith("Saved") or line.startswith("Cost"):
            draw.text((12, 36 + i * 19), line, fill=YELLOW, font=_get_font(14))
        else:
            draw.text((12, 36 + i * 19), line, fill=FG, font=_get_font(14))
    frames.append(img)
    return frames


def scene_compare() -> list[Image.Image]:
    """Scene: compare command（数字实时计算）"""
    frames = []
    img, draw = new_frame()

    draw_prompt(draw, 12, 36, 'promptslim compare "verbose text here" "concise text here"')

    ta = _token_count(DEMO_COMPARE_A)
    tb = _token_count(DEMO_COMPARE_B)
    if ta is None or tb is None:
        lines = [
            "",
            "  promptslim not importable — numbers not shown.",
        ]
    else:
        delta = ta - tb
        pct = round(delta / ta * 100, 1) if ta else 0.0
        ratio = round(ta / tb, 1) if tb else 0.0
        lines = [
            "",
            f"  Text A : {ta:>4} tokens  ({len(DEMO_COMPARE_A)} chars)",
            f"  Text B : {tb:>4} tokens  ({len(DEMO_COMPARE_B)} chars)",
            "  ──────────────────────────────────",
            f"  Delta  : {delta:>4} tokens  ({pct}% fewer)",
            f"  B uses only {round(tb / ta * 100, 1) if ta else 0}% of A's tokens!",
            "",
            f"  Text A is {ratio}x more expensive than Text B.",
        ]
    draw_output(draw, 12, 62, lines)
    for i, line in enumerate(lines):
        if "Delta" in line:
            draw.text((12, 62 + i * 19), line, fill=YELLOW, font=_get_font(13))
        elif "fewer" in line:
            draw.text((12, 62 + i * 19), line, fill=GREEN, font=_get_font(13))
    frames.append(img)
    return frames


def scene_summary() -> list[Image.Image]:
    """Scene: summary with key takeaways（数字来自 scripts/benchmark.py）"""
    frames = []
    img, draw = new_frame()

    draw_prompt(draw, 12, 36, "promptslim --summary  # Demo complete!")

    bench = _bench_summary()
    if bench is None:
        bench_lines = [
            "  ║   ✓  Run: python scripts/benchmark.py  ║",
        ]
    else:
        bench_lines = [
            f"  ║   ✓  Benchmark: {bench['overall_savings_pct']}% saved (seed {bench['seed']})  ║",
            f"  ║   ✓  Retention: {bench['keyword_retention_pct']:.0f}% kw / numbers / negations  ║",
        ]

    summary = [
        "",
        "  ╔══════════════════════════════════════╗",
        "  ║     promptslim — Token Cost Killer   ║",
        "  ╠══════════════════════════════════════╣",
        "  ║                                      ║",
        "  ║   pip install promptslim             ║",
        "  ║   github.com/UniqueDevJing/promptslim ║",
        "  ║                                      ║",
        "  ║   ✓  Rule-based slim (no API key)   ║",
        "  ║   ✓  LLM-powered smart compression   ║",
        "  ║   ✓  Python API / CLI                ║",
        *bench_lines,
        "  ║   ✓  Falls back if no token savings  ║",
        "  ║                                      ║",
        "  ╚══════════════════════════════════════╝",
    ]
    draw_output(draw, 12, 62, summary, color=GREEN, size=13)
    frames.append(img)
    return frames


# ── GIF Assembly ───────────────────────────────────────────
def generate():
    all_frames = []

    # Timing: each scene gets a number of frames based on desired display time
    def add_scene(frames, display_ms=NORMAL):
        """Add frames with proper duration"""
        # Repeat frames to achieve desired display time
        n_copies = max(1, display_ms // FAST)
        for f in frames:
            for _ in range(n_copies):
                all_frames.append(f.copy())

    # Scene 1: Help (0-3s)
    add_scene(scene_help(), 3000)

    # Scene 2: Typing slim command (3-5s)
    add_scene(scene_slim_typing(), 2000)

    # Scene 3: Slim result (5-10s)
    add_scene(scene_slim_result(), 5000)

    # Scene 4: Python API (10-16s)
    add_scene(scene_python_api(), 6000)

    # Scene 5: Compare (16-22s)
    add_scene(scene_compare(), 6000)

    # Scene 6: Summary (22-28s)
    add_scene(scene_summary(), 6000)

    # Save
    if all_frames:
        all_frames[0].save(
            str(OUTPUT),
            save_all=True,
            append_images=all_frames[1:],
            duration=FAST,
            loop=0,
            optimize=False,
            quality=85,
        )
        print(f"Demo GIF saved to: {OUTPUT}")
        print(f"Frames: {len(all_frames)}, Duration: ~{len(all_frames) * FAST / 1000:.0f}s")
    else:
        print("ERROR: No frames generated!")


if __name__ == "__main__":
    generate()
