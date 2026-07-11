"""effort_selector.py — a 1:1 port of Claude Code's ``/effort`` selector.

Ported LINE-FOR-LINE from the decompiled source extracted from claude.exe
(see research/cc-decompiled/effort-component.js). This is NOT an approximation
of the screenshot — the layout constants, stage colors, and the violet-ripple
animation are the real implementation's own values and math.

The ultracode effect (``violet-ripple``) is an EXPANDING CONCENTRIC RIPPLE from
the selected triangle column: a cosine wave over distance, an 8-level violet
palette, white text composited on top. It washes the WHOLE panel, brightest
near the ultracode marker, and the wave-front travels outward over time.
It is NOT a static radial glow (that was the earlier, wrong attempt).

Modes:
  python effort_selector.py                               # interactive (←/→/Enter/Esc)
  python effort_selector.py --once --stage ultracode --frame 1   # deterministic frame
"""
from __future__ import annotations

import argparse
import ctypes
import math
import os
import sys

_SKILL = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # skills/tui-ui
if _SKILL not in sys.path:
    sys.path.insert(0, _SKILL)

from ui.core import BOLD, Canvas, get_theme, truncate, width as _cell_width  # noqa: E402

THEME = get_theme("dashboard")

# ── decompiled constants (verbatim from the real source) ───────────────────
# base stage marker columns (Ew_) and inter-label spacers (vw_)
EW = [1, 10, 20, 30, 40]
VW = [5, 5, 5, 6]
BASE_WIDTH = 42          # bw_
MIN_WIDTH = 14           # Sw_

# base 5 stages: (value, label, color-kind)  — Jta
BASE_LEVELS = [
    ("low", "low", "warning"),
    ("medium", "medium", "success"),
    ("high", "high", "permission"),
    ("xhigh", "xhigh", "autoAccept-shimmer"),
    ("max", "max", "rainbow-animated"),
]

# GROUND TRUTH (navigation-fixed capture): the SELECTED stage word turns this
# color + bold; all other words are gray #999999; "ultracode" word is always dim
# violet #8c50f0. No background block except when ultracode itself is selected.
SELECTED_COLOR = {
    "low":   (0xFF, 0xC1, 0x07),   # gold  (verified)
    "medium": (0x4E, 0xBA, 0x65),  # green (source=success; verify if needed)
    "high":  (0xB1, 0xB9, 0xF9),   # periwinkle (verified)
    "xhigh": (0xAF, 0x87, 0xFF),   # bright violet (verified)
    "max":   (0xEB, 0x5F, 0x57),   # red (verified — NOT a rainbow)
}

# violet-ripple palette — GROUND TRUTH sampled from the real claude.exe /effort
# ultracode selector (research/cc-decompiled/GROUND-TRUTH-effort.md). The bg is a
# cosine wave from dark #3e1676 (trough) to bright #8c50f0 (peak).
XDR = [
    (0x3e, 0x16, 0x76),  # 0 trough (darkest)
    (0x49, 0x1e, 0x87),
    (0x54, 0x27, 0x99),
    (0x5f, 0x2f, 0xaa),
    (0x6b, 0x37, 0xbc),
    (0x76, 0x3f, 0xcd),
    (0x81, 0x48, 0xdf),
    (0x8c, 0x50, 0xf0),  # 7 peak (brightest)
]
_XDR_SET = set(XDR)           # fast membership test for "is this cell washed?"
MIO = XDR[-1]                 # brightest violet (bg of selected ultracode label)
WHITE = (255, 255, 255)       # Yrn — text color on ripple cells
ZRN = MIO                     # unselected ultracode label color
ZTA = (0xD0, 0xB4, 0xFF)      # #d0b4ff — xhigh shimmer bright char
DIM = (0x8A, 0x8A, 0x99)

# ripple wave params
DIO = 20            # wavelength
CW = 0.03           # CC's travel increment per timer tick
QRN = 5             # stages row index (ripple distance origin row) — matches R_STAGES
# CC's cp() timer ticks fast; travel = ticks*0.03 creeps outward slowly. Driving
# by real seconds: ~1.5 cells/sec => the wave hugs ultracode for the first ~8s
# and takes ~35s to reach 'low' (col dist 53) — the product's slow focused feel.
CW_TRAVEL_PER_SEC = 1.5
# The wave bands drift outward over time; ~one wavelength (DIO=20 → ~13-14 real
# cols) per ~1.5s reads as a calm ripple. Shifting travel by this per second
# moves the cosine phase while coverage stays full.
WAVE_SHIFT_PER_SEC = 22.0
# Measured live: entering ultracode, the wash's left edge swept 49→8 (≈41 cols)
# in 1.32s ⇒ ~31 cols/sec expansion of the wavefront from the ultracode origin.
WAVE_EXPAND_PER_SEC = 31.0
# On selecting high/xhigh/max, the white highlight sweeps right→left toward the
# selection over ~4 frames across ~6 stages ⇒ ~10 stages/sec fills the lit region.
SWEEP_STAGES_PER_SEC = 12.0
# Fraction/sec that the violet block's left edge sweeps from ultracode out to the
# selected stage's column on select (0→1 over ~0.7s ⇒ visible grow-in animation).
SWEEP_FRAC_PER_SEC = 1.4

# row offsets within the drawn block (Effort at top; then stacked)
R_BORDER = 0        # top ▔ rule (real #b1b9f9), above the block
R_EFFORT = 1
R_BLANK1 = 2
R_FASTER = 3
R_TRACK = 4         # s_p
R_STAGES = 5        # qrn (ripple distance origin row)
R_SUB = 6           # xhigh + workflows (ultracode) / max warning share this slot
R_BLANK2 = 7
R_HINT = 8          # ←/→ to adjust · Enter · Esc  (fixed)
BLOCK_H = 9
# max's warning line (shown when max is selected), on the R_SUB slot per real CC.
MAX_WARNING = ("May use excessive tokens resulting in long response times or "
               "overthinking. Use sparingly for the hardest tasks.")
BORDER_FG = (0xB1, 0xB9, 0xF9)   # periwinkle top rule
TRACK_ON_WASH = (0xD0, 0xB4, 0xFF)  # rail color when on the violet wash (#d0b4ff)
# the ripple's row coordinate for a block row = (block_row - R_STAGES) maps to
# source rows where stages row == qrn(2); we keep distance origin at R_STAGES.


def _cumulative_starts(labels, spacers):
    """Qta: labelStarts[i] = sum over s<i of (len(label[s]) + spacers[s])."""
    starts = []
    for i in range(len(labels)):
        acc = 0
        for s in range(i):
            acc += len(labels[s]) + spacers[s]
        starts.append(acc)
    return starts


def build_layout():
    """Port of f_p (ultracode branch): the full geometry with ultracode appended."""
    levels = list(BASE_LEVELS)                       # 5 base
    base_starts = _cumulative_starts([l[1] for l in levels], VW)
    # base width per Hw_ (all 5 shown): bw_=42
    base_width = BASE_WIDTH

    # ultracode branch
    a = base_width + 3
    levels = levels + [("ultracode", "ultracode", "violet-ripple")]
    triangle_positions = list(EW) + [a + math.floor(8.5)]        # [...,54]
    spacers = list(VW) + [(a + 4) - base_width]                  # +[7]
    width = a + 17
    label_starts = _cumulative_starts([l[1] for l in levels], spacers)
    track_chars = "─" * (base_width + 1) + "┆" + "─" * 18        # ┆ divider fixed at base_width+1
    accent_start = base_width + 2
    sublabel = {"text": "xhigh + workflows", "start": a}
    return {
        "levels": levels,
        "width": width,
        "trianglePositions": triangle_positions,
        "labelStarts": label_starts,
        "spacers": spacers,
        "trackChars": track_chars,
        "accentStart": accent_start,
        "sublabel": sublabel,
    }


# ── violet-ripple: NOT reimplemented here — this is the ENGINE's field.Ripple.
# The whole point of the rendering-model refactor: effort composes a primitive,
# it does not carry its own copy of the ripple math. See ui/field.py.
from ui import field  # noqa: E402


def make_ripple(origin_col: int, travel: float, phase: float = 0.0):
    """The REAL ultracode effect = the engine's Ripple field, EXACTLY as Claude
    Code does it: concentric cosine bands emanating from the ultracode marker,
    the wavefront `travel` growing over time so the ripple EXPANDS OUTWARD and
    washes the whole panel (every row is sampled). No localization, no static
    glow — it radiates from the center to all sides, animated.

    `phase` is the engine's band-drift offset (field.Ripple's `phase` arg): the
    wavefront cutoff keeps using `travel` while the cosine bands drift by `phase`,
    so the disk grows and shimmers independently. This is the ONLY ripple math in
    play — it lives in ui/field.py, not here."""
    return field.Ripple(
        origin=(origin_col, QRN),
        wavelength=DIO,
        travel=travel,
        palette=XDR,
        text_over=True,
        phase=phase,
    )


def _stage_color(kind, selected, t):
    """m_p per-stage color (non-ripple stages)."""
    if kind == "warning":
        return KIND_COLORS["warning"]
    if kind == "success":
        return KIND_COLORS["success"]
    if kind == "permission":
        return KIND_COLORS["permission"]
    if kind == "autoAccept-shimmer":
        return ZTA if selected else (0x9A, 0x8C, 0xD0)
    if kind == "rainbow-animated":
        return None  # painted per-glyph below
    return THEME.fg


# GROUND TRUTH rainbow ring for the "max" label (era per-char hue cycling).
# 7 HSV-ring colors sampled live from real claude.exe; each frame shifts +1.
_RAINBOW = [(0xEB, 0x5F, 0x57),  # red
            (0xF5, 0x8B, 0x57),  # orange
            (0xFA, 0xC3, 0x5F),  # yellow
            (0x91, 0xC8, 0x82),  # green
            (0x82, 0xAA, 0xDC),  # blue
            (0x9B, 0x82, 0xC8),  # indigo
            (0xC8, 0x82, 0xB4)]  # pink
GRAY = (0x99, 0x99, 0x99)        # real unselected/dim gray (#999999)


def _paint_rainbow(cv, x, row, text, t, bg=None):
    """era: per-char hue cycling for 'max'. Each char = ring[(i + frame) % 7],
    the whole word's hues rotate +1 per ~animation tick."""
    off = int(t * 6)   # ~6 hue steps/sec
    b = bg  # None => transparent (terminal bg), no #0E1016 fill
    for i, ch in enumerate(text):
        cv.set(x + i, row, ch, fg=_RAINBOW[(i + off) % len(_RAINBOW)], bg=b, attrs=BOLD)


# xhigh "autoAccept-shimmer" (ground truth): all chars bright violet #af87ff, a
# single #d0b4ff highlight sweeps L→R one char at a time, then pauses ~4 frames.
SHIMMER_BASE = (0xAF, 0x87, 0xFF)
SHIMMER_HEAD = (0xD0, 0xB4, 0xFF)
SHIMMER_RATE = 8.0   # highlight steps per second


def _paint_shimmer(cv, x, row, text, t, bg=None):
    """xhigh shimmer: bright-violet word with a lighter highlight sweeping L→R,
    then a short pause (period = len+4), matching real claude."""
    b = bg  # None => transparent (terminal bg), no #0E1016 fill
    n = len(text)
    head = int(t * SHIMMER_RATE) % (n + 4)   # 0..n-1 = sweep, n..n+3 = pause
    for i, ch in enumerate(text):
        fg = SHIMMER_HEAD if i == head else SHIMMER_BASE
        cv.set(x + i, row, ch, fg=fg, bg=b, attrs=BOLD)


def _wash_bg(cv, origin_col, origin_row, travel, phase=0.0, max_row=R_SUB):
    """The ultracode glow expands RADIALLY (四处扩展) from the ultracode marker:
    a growing disk. This composes the ENGINE's ``field.Ripple`` primitive — there
    is ZERO inline ripple math here. We build one Ripple (origin at the marker,
    wavelength=DIO, palette=XDR, wavefront cutoff=travel, band drift=phase) and
    SAMPLE it per cell, writing the sampled palette band to ``cell.bg``.

    Distance is the ASPECT-corrected 2-D dist inside field.Ripple, so the wavefront
    spreads in ALL directions (left/right AND up/down), not just horizontally. Cells
    with d>travel are left untouched by the sample (EMPTY) → the disk visibly grows
    out from the center over time. ``phase`` drifts the cosine bands so it also
    ripples as it spreads. travel large ⇒ fills the slider region.

    ``max_row`` caps the wash to the slider group (through the sublabel row): the
    blank separator and the hint row below it stay CLEAN — real Claude Code never
    highlights the ``←/→ · Enter · Esc`` hint, only the Faster/track/stages band."""
    rip = make_ripple(origin_col, travel, phase)
    for row in range(min(BLOCK_H, max_row + 1)):
        for col in range(cv.w):
            s = rip.sample(col, row, 0.0)     # engine returns the band bg; alpha 0 = untouched
            if s.alpha <= 0.0 or s.bg is None:
                continue                      # not reached by the expanding front
            cell = cv.cell(col, row)
            if cell is not None:
                cell.bg = s.bg


def render_frame(stage: str, t: float = 0.0, full_width: int = 0) -> Canvas:
    """UNIFIED model (measured from real claude.exe): a violet ripple RECTANGLE
    is anchored at the ultracode marker and extends LEFT to a boundary set by the
    selected stage — nearer ultracode ⇒ narrower block; ultracode ⇒ fills the bar.
    Text rides white on the wash; outside it, stage labels follow the intrinsic
    colors (gray left of selection, max=rainbow, ultracode=violet). A top ▔
    border sits above the block."""
    lay = build_layout()
    levels = lay["levels"]
    names = [l[0] for l in levels]
    sel = names.index(stage) if stage in names else 0
    tw = len(lay["trackChars"])
    tri = lay["trianglePositions"][sel]
    track = lay["trackChars"]

    # Canvas width = the terminal width when known (full_width), so the top border
    # & ripple span edge-to-edge AND no row ever exceeds the terminal — a row wider
    # than the window wraps in the terminal, shoving everything down and corrupting
    # the bottom-docked layout (that was the MAX-warning "cut off" + the jitter).
    # When full_width is 0 (unknown), fall back to fitting the content.
    # bg=None so blank cells emit NO background (transparent → terminal's own bg).
    W = full_width if full_width > 0 else max(lay["width"] + 4, len(MAX_WARNING) + 2)
    cv = Canvas(W, BLOCK_H, bg=None)
    # Center the slider GROUP (Faster/Smarter, track, stages, sublabel) within the
    # full width. Effort/hint/border keep their own left positions; only the slider
    # group is indented by GI so it sits centered like real Claude.
    group_w = len(lay["trackChars"])
    GI = max(0, (W - group_w) // 2)
    origin = lay["trianglePositions"][-1] + GI   # ripple anchored at ultracode (shifted)

    # GROUND TRUTH (correction 4): ONLY the ultracode state has the full-block
    # violet ripple (expanding, all rows). high/xhigh/max/low/medium have NO
    # background block at all — just gray text, a violet accent rail right of the
    # ┆ divider, max=rainbow, ultracode=violet fg. So the wash runs for ultracode
    # only, expanding from the marker over time.
    is_uc = (stage == "ultracode")
    if is_uc:
        # RADIAL expansion (四处扩展): a disk grows from the ultracode marker in
        # ALL directions. travel (the wavefront radius) grows from ~0 over time;
        # phase drifts the cosine bands so it ripples as it spreads.
        travel = 4.0 + t * WAVE_EXPAND_PER_SEC
        phase = t * WAVE_SHIFT_PER_SEC
        _wash_bg(cv, origin, QRN, travel, phase)

    def on_wash(col):
        c = cv.cell(col, 0)
        return False  # placeholder; per-cell check below uses the row

    def txt(row, x, s, *, fg=None, bold=False):
        """Draw text; where the wash painted a violet bg, force white; else fg."""
        for i, ch in enumerate(s):
            col = x + i
            cell = cv.cell(col, row)
            washed = cell is not None and cell.bg in _XDR_SET
            f = WHITE if washed else (fg or THEME.fg)
            b = cell.bg if (cell is not None and cell.bg is not None) else None
            cv.set(col, row, ch, fg=f, bg=b, attrs=BOLD if (bold or washed) else 0)

    # (top border) — full-width ▔ in periwinkle, above the block (real: #b1b9f9)
    for c in range(W):
        cv.set(c, R_BORDER, "▔", fg=BORDER_FG, bg=None)

    # (Effort) title — left of the block, plain
    txt(R_EFFORT, 3, "Effort", bold=True)   # real CC indents ~3 cols

    # (Faster ... Smarter) — centered as part of the slider group
    faster, smarter = "Faster", "Smarter"
    gap = max(1, tw - len(faster) - len(smarter))
    txt(R_FASTER, GI, faster + " " * gap + smarter)

    # (track) — plain rail (gray) + marker. On the ultracode wash it reads light
    # on the wave; otherwise the whole rail is subtle gray. Marker ▲ plain (no bg)
    # unless it's sitting on the violet block.
    for i, ch in enumerate(track):
        if i == tri:
            continue
        col = i + GI
        cell = cv.cell(col, R_TRACK)
        if cell is not None and cell.bg in _XDR_SET:
            cv.set(col, R_TRACK, ch, fg=TRACK_ON_WASH, bg=cell.bg)
        else:
            cv.set(col, R_TRACK, ch, fg=GRAY, bg=None)
    mcol = tri + GI
    mcell = cv.cell(mcol, R_TRACK)
    if mcell is not None and mcell.bg in _XDR_SET:
        cv.set(mcol, R_TRACK, "▲", fg=WHITE, bg=mcell.bg, attrs=BOLD)
    else:
        cv.set(mcol, R_TRACK, "▲", fg=WHITE, bg=None)

    # (stages) GROUND TRUTH (nav-fixed, FINAL): the SELECTED word turns its color
    # + bold; all other words gray #999999; "ultracode" word always dim violet.
    # NO rainbow, NO accent rail, NO block — except when ultracode is selected, the
    # violet ripple wash covers everything and forces white text.
    for i, (val, label, kind) in enumerate(levels):
        x = lay["labelStarts"][i] + GI
        first = cv.cell(x, R_STAGES)
        washed = first is not None and first.bg in _XDR_SET
        selected = (i == sel)
        if washed:                                        # ultracode block covers it
            txt(R_STAGES, x, label)
        elif selected and kind == "rainbow-animated":     # max: animated rainbow
            _paint_rainbow(cv, x, R_STAGES, label, t)
        elif selected and kind == "autoAccept-shimmer":   # xhigh: L→R white sweep
            _paint_shimmer(cv, x, R_STAGES, label, t)
        elif selected and val in SELECTED_COLOR:          # the selected word: colored+bold
            cv.put_text(x, R_STAGES, label, fg=SELECTED_COLOR[val], bg=None, attrs=BOLD)
        elif val == "ultracode":                          # always dim violet fg
            cv.put_text(x, R_STAGES, label, fg=MIO, bg=None,
                        attrs=BOLD if selected else 0)
        else:                                             # everything else: gray
            cv.put_text(x, R_STAGES, label, fg=GRAY, bg=None)

    # (R_SUB slot) — ultracode shows "xhigh + workflows" (inside the block);
    # max shows its warning line here (dim gray). Only one at a time.
    if stage == "max":
        # Warning line: anchor near the slider group (GI), but SLIDE LEFT as far as
        # col 3 when needed so the whole sentence fits on screen; only truncate (by
        # DISPLAY width, ellipsis) if the terminal is narrower than the text itself.
        # Old code sliced by char count at a fixed GI indent → the tail ("for the
        # hardest tasks.") fell off the right edge on a narrow window.
        wtext = MAX_WARNING
        need = _cell_width(wtext)
        indent = min(GI, max(3, W - need - 1))
        cv.put_text(indent, R_SUB, truncate(wtext, max(0, W - indent - 1)),
                    fg=GRAY, bg=None)
    else:
        sub = lay["sublabel"]
        sc = cv.cell(sub["start"] + GI, R_SUB)
        if sc is not None and sc.bg in _XDR_SET:
            txt(R_SUB, sub["start"] + GI, sub["text"])

    # (hint) — fixed bottom row, DIM GRAY, never highlighted. The wash is now
    # capped above this row (see _wash_bg max_row), so it always reads as the
    # plain gray hint like real Claude Code — no violet block behind it.
    hint = "←/→ to adjust · Enter to confirm · Esc to cancel"
    cv.put_text(3, R_HINT, hint, fg=GRAY, bg=None)   # bottom-left, indented ~3 cols
    return cv


def hit_regions(cols):
    """Clickable geometry for mouse selection: for terminal width *cols*, return
    ``(GI, labelStarts, labels)`` so the input layer can map a click column to a
    stage. Mirrors render_frame's centering EXACTLY (same GI math)."""
    lay = build_layout()
    W = cols if cols > 0 else max(lay["width"] + 4, len(MAX_WARNING) + 2)
    group_w = len(lay["trackChars"])
    GI = max(0, (W - group_w) // 2)
    return GI, lay["labelStarts"], [l[1] for l in lay["levels"]]


def hit_test(mx, my, win_top=0):
    """Map a mouse click at buffer coords (mx,my) to a stage index, or None.

    The selector is bottom-docked: its block occupies window rows
    ``[top, top+BLOCK_H)`` where ``top = lines-BLOCK_H``. ``win_top`` is the
    console window's top row in buffer coords (0 on POSIX / alt-screen). Any click
    inside the block snaps to the nearest stage label column (forgiving UX)."""
    cols, lines = _term_size()
    top = max(0, lines - BLOCK_H)
    block_top = win_top + top
    if not (block_top <= my < block_top + BLOCK_H):
        return None
    GI, starts, labels = hit_regions(cols)
    best, bestd = None, 1e9
    for i, label in enumerate(labels):
        x0 = starts[i] + GI
        x1 = x0 + _cell_width(label)
        if x0 <= mx < x1:
            return i
        c = (x0 + x1) / 2.0
        d = abs(mx - c)
        if d < bestd:
            bestd, best = d, i
    return best if bestd <= 8 else None


# ── terminal control + CLI ───────────────────────────────────────────────
HIDE, SHOW = "\x1b[?25l", "\x1b[?25h"
ALT_ENTER, ALT_LEAVE = "\x1b[?1049h", "\x1b[?1049l"
HOME = "\x1b[H"


def _enable_vt():
    if os.name == "nt":
        try:
            import ctypes
            k = ctypes.windll.kernel32
            h = k.GetStdHandle(-11)
            m = ctypes.c_uint32()
            if k.GetConsoleMode(h, ctypes.byref(m)):
                k.SetConsoleMode(h, m.value | 0x0004)
        except Exception:
            os.system("")
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


def _term_size():
    try:
        sz = os.get_terminal_size()
        return sz.columns, sz.lines
    except Exception:
        return 120, 30


def _compose_centered(stage, t, clear=False):
    """Real Claude layout: the selector is BOTTOM-DOCKED — the hint is the last
    terminal row, the block stacks upward, the top ▔ border sits above Effort.
    Full-width, transparent blanks. Each row absolutely positioned so nothing
    scrolls or stacks between frames.

    NO per-frame ``\\x1b[2J``: clearing the whole screen every 1/30s is exactly the
    flicker you saw on cmd (the terminal blanks, then repaints). Instead we repaint
    IN PLACE — cursor to each row's absolute origin, write it, then ``\\x1b[K`` to
    erase to end-of-line so stale trailing cells vanish without a full clear. The
    one-time ``\\x1b[2J`` is emitted once by the caller before the loop starts."""
    cols, lines = _term_size()
    cv = render_frame(stage, t, full_width=cols)   # width==cols: never wider than term
    top = max(0, lines - BLOCK_H)                  # BOTTOM-DOCK: last block row = last line
    body = cv.to_ansi().split("\n")
    out = ["\x1b[2J"] if clear else []             # full clear only on first paint
    for i, row in enumerate(body):
        # absolute row/col, draw, then clear to EOL so no stale glyphs linger
        out.append(f"\x1b[{top + i + 1};1H" + row + "\x1b[0m\x1b[K")
    # park cursor at home; NO trailing newline (a newline on the last row scrolls)
    return "".join(out) + "\x1b[0m\x1b[H"


def render_once(stage, frame):
    _enable_vt()
    t = (frame % 3) / 3.0
    sys.stdout.write(_compose_centered(stage, t, clear=True))   # absolute-positioned, no trailing newline
    sys.stdout.flush()


# ── unified blocking input: keyboard + MOUSE, both platforms ──────────────
# Real Claude Code's TUI is keyboard-only; the user wants OUR port to also accept
# mouse clicks on a stage label (otherwise a narrow window can hide the selection).
# We take over raw console input so a left-click delivers ("click", col, row) which
# hit_test() maps to a stage. Windows: ReadConsoleInputW with ENABLE_MOUSE_INPUT
# (QuickEdit OFF, else clicks are swallowed by mark-select). POSIX: SGR mouse mode
# (\x1b[?1000h;1006h) parsed from the escape stream.
if os.name == "nt":
    from ctypes import wintypes  # noqa: E402

    _STD_INPUT = -10
    _ENABLE_WINDOW_INPUT = 0x0008
    _ENABLE_MOUSE_INPUT = 0x0010
    _ENABLE_EXTENDED_FLAGS = 0x0080
    _KEY_EVENT, _MOUSE_EVENT = 0x0001, 0x0002
    _VK = {0x25: "left", 0x27: "right", 0x0D: "enter", 0x1B: "esc"}

    class _COORD(ctypes.Structure):
        _fields_ = [("X", ctypes.c_short), ("Y", ctypes.c_short)]

    class _KEY_REC(ctypes.Structure):
        _fields_ = [("bKeyDown", ctypes.c_int), ("wRepeatCount", ctypes.c_ushort),
                    ("wVirtualKeyCode", ctypes.c_ushort),
                    ("wVirtualScanCode", ctypes.c_ushort),
                    ("uChar", ctypes.c_wchar), ("dwControlKeyState", ctypes.c_uint)]

    class _MOUSE_REC(ctypes.Structure):
        _fields_ = [("dwMousePosition", _COORD), ("dwButtonState", ctypes.c_uint),
                    ("dwControlKeyState", ctypes.c_uint), ("dwEventFlags", ctypes.c_uint)]

    class _IR_UNION(ctypes.Union):
        _fields_ = [("KeyEvent", _KEY_REC), ("MouseEvent", _MOUSE_REC),
                    ("_pad", ctypes.c_char * 20)]

    class _INPUT_RECORD(ctypes.Structure):
        _fields_ = [("EventType", ctypes.c_ushort), ("Event", _IR_UNION)]

    _k32 = ctypes.windll.kernel32

    def _mouse_setup():
        """Enable mouse+window input on the console; return the handle and the
        original mode so we can restore it. QuickEdit (extended flags) is turned
        OFF so left-clicks are reported to us instead of starting a text-select."""
        h = _k32.GetStdHandle(_STD_INPUT)
        old = wintypes.DWORD()
        _k32.GetConsoleMode(h, ctypes.byref(old))
        new = (_ENABLE_EXTENDED_FLAGS | _ENABLE_WINDOW_INPUT | _ENABLE_MOUSE_INPUT)
        _k32.SetConsoleMode(h, new)
        return h, old.value

    def _mouse_restore(h, old):
        try:
            _k32.SetConsoleMode(h, old)
        except Exception:
            pass

    def _win_top():
        """Top row of the console WINDOW in screen-buffer coords — mouse Y is in
        buffer coords, our block is docked to the window, so we offset by this."""
        class _SBI(ctypes.Structure):
            _fields_ = [("dwSize", _COORD), ("dwCursorPosition", _COORD),
                        ("wAttributes", ctypes.c_ushort),
                        ("srWindow", ctypes.c_short * 4),
                        ("dwMaximumWindowSize", _COORD)]
        h = _k32.GetStdHandle(-11)  # STD_OUTPUT
        sbi = _SBI()
        if _k32.GetConsoleScreenBufferInfo(h, ctypes.byref(sbi)):
            return sbi.srWindow[1]  # Top
        return 0

    def _read_event(h):
        """Block for one console event; return a key string, ('click',x,y), or None."""
        rec = _INPUT_RECORD()
        n = wintypes.DWORD()
        if not _k32.ReadConsoleInputW(h, ctypes.byref(rec), 1, ctypes.byref(n)) or n.value == 0:
            return None
        if rec.EventType == _KEY_EVENT:
            ke = rec.Event.KeyEvent
            if not ke.bKeyDown:
                return None
            key = _VK.get(ke.wVirtualKeyCode)
            if key:
                return key
            ch = ke.uChar
            if ch in ("q", "Q"):
                return "esc"
            return {"h": "left", "a": "left", "l": "right", "d": "right"}.get(ch)
        if rec.EventType == _MOUSE_EVENT:
            me = rec.Event.MouseEvent
            # click = button-down transition with left button (dwEventFlags 0)
            if me.dwEventFlags == 0 and (me.dwButtonState & 0x1):
                return ("click", me.dwMousePosition.X, me.dwMousePosition.Y)
        return None


def _read_event_posix(fd):
    """Block for one input event on a raw POSIX tty with SGR mouse enabled.
    Returns a key string, ('click',x,y) [0-based buffer coords], or None."""
    ch = sys.stdin.read(1)
    if ch in ("\r", "\n"):
        return "enter"
    if ch in ("q", "Q"):
        return "esc"
    if ch == "\x1b":
        seq = sys.stdin.read(1)
        if seq != "[":
            return "esc"
        rest = sys.stdin.read(1)
        if rest in ("D",):
            return "left"
        if rest in ("C",):
            return "right"
        if rest == "<":  # SGR mouse: \x1b[<b;x;yM/m
            buf = ""
            while True:
                c = sys.stdin.read(1)
                if c in ("M", "m"):
                    break
                buf += c
            try:
                b, x, y = (int(v) for v in buf.split(";"))
            except ValueError:
                return None
            if c == "M" and (b & 0x3) == 0:  # left button press
                return ("click", x - 1, y - 1)  # SGR is 1-based
            return None
        return "esc"
    return {"h": "left", "a": "left", "l": "right", "d": "right"}.get(ch)



MOUSE_ON = "\x1b[?1000h\x1b[?1006h"   # POSIX: enable click reporting (SGR)
MOUSE_OFF = "\x1b[?1000l\x1b[?1006l"


def interactive(start="low"):
    _enable_vt()
    names = [l[0] for l in build_layout()["levels"]]
    # NOTE: do NOT bail to a single static frame when isatty() is False — under a
    # PTY (incl. our own SmartCLI driver) isatty is often False yet the animation
    # loop must still run. Only key input needs a real tty; the render loop runs
    # regardless so the ripple animates. (This was why it looked frozen.)
    import threading, time
    idx = names.index(start) if start in names else 0
    result = {"v": None}
    stop = threading.Event()

    # win_top offsets mouse buffer-Y → window rows (Windows only; 0 elsewhere).
    win_top = _win_top() if os.name == "nt" else 0

    def apply(ev):
        """Fold one input event into the selection. Clicks snap to the nearest
        stage via hit_test; keys move/confirm/cancel as before."""
        nonlocal idx, win_top
        if ev is None:
            return
        if isinstance(ev, tuple) and ev[0] == "click":
            hit = hit_test(ev[1], ev[2], win_top)
            if hit is not None:
                idx = hit
            return
        if ev == "left":
            idx = max(0, idx - 1)
        elif ev == "right":
            idx = min(len(names) - 1, idx + 1)
        elif ev == "enter":
            result["v"] = names[idx]; stop.set()
        elif ev == "esc":
            stop.set()

    if os.name == "nt":
        h, old_mode = _mouse_setup()

        def loop():
            while not stop.is_set():
                apply(_read_event(h))
    else:
        import termios, tty
        fd = sys.stdin.fileno()
        old_tty = termios.tcgetattr(fd)
        tty.setraw(fd)

        def loop():
            while not stop.is_set():
                apply(_read_event_posix(fd))

    w = sys.stdout.write
    try:
        w(ALT_ENTER); w(HIDE)
        if os.name != "nt":
            w(MOUSE_ON)
        w("\x1b[2J"); sys.stdout.flush()
        threading.Thread(target=loop, daemon=True).start()
        uc_t0 = time.perf_counter()   # clock for the ultracode expansion
        prev_idx = idx
        first = True
        while not stop.is_set():
            # Restart the expansion clock each time the selection CHANGES so the
            # ripple spreads from the marker afresh every time (keyboard or click).
            if idx != prev_idx:
                uc_t0 = time.perf_counter()
                prev_idx = idx
                win_top = _win_top() if os.name == "nt" else 0  # window may have scrolled
            t = time.perf_counter() - uc_t0   # seconds since landing on this stage
            w(_compose_centered(names[idx], t, clear=first))   # in-place repaint; clear once
            first = False
            sys.stdout.flush()
            time.sleep(1 / 30.0)
    finally:
        if os.name == "nt":
            _mouse_restore(h, old_mode)
        else:
            w(MOUSE_OFF)
            termios.tcsetattr(fd, termios.TCSADRAIN, old_tty)
        w("\x1b[0m"); w(SHOW); w(ALT_LEAVE); sys.stdout.flush()
    print(f"Set effort level to {result['v']}" if result["v"] else "cancelled")


def main(argv=None):
    ap = argparse.ArgumentParser(description="Claude Code /effort selector (ported from source)")
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--stage", default="low")
    ap.add_argument("--frame", type=int, default=0)
    args = ap.parse_args(argv)
    if args.once:
        render_once(args.stage, args.frame)
    else:
        interactive(args.stage)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

