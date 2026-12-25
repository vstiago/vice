"""Generate crisp, reproducible README usage GIFs from LIVE vice-core output.

Zero third-party dependencies (Python 3.11+ stdlib only):
- Runs real ``vice_core.registry.compile_source`` & ``vice_core.diff.semantic_diff``
- Renders authentic TokyoNight Vim/Neovim split panes with bidirectional line highlights
  and ``+``/``-``/``~`` semantic diff gutter cues using a crisp 5x7->10x14 pixel font
- Encodes compact, infinite-loop GIF89a animations under ``docs/assets/``

Usage:
    python scripts/demos/generate_gifs.py
"""

from __future__ import annotations

import struct
import sys
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from vice_core.cfg import compute_cfg_layout  # noqa: E402
from vice_core.diff import semantic_diff  # noqa: E402
from vice_core.opt_pipeline import run_opt_pipeline  # noqa: E402
from vice_core.parsers.llvm_mca import parse_llvm_mca_metrics  # noqa: E402
from vice_core.parsers.ptx import parse_ptx_assembly, parse_ptxas_info  # noqa: E402
from vice_core.registry import CompilerRegistry, compile_source  # noqa: E402
from vice_core.schema import CompilationResult, CompileRequest  # noqa: E402

ASSETS_DIR = REPO_ROOT / "docs" / "assets"

# ---------------------------------------------------------------------------
# 16-color TokyoNight Dark Palette (4-bit GIF color table -> ultra-compact!)
# ---------------------------------------------------------------------------
PALETTE: list[tuple[int, int, int]] = [
    (26, 27, 38),  # 0: BG (#1a1b26)
    (36, 40, 59),  # 1: BAR_BG (#24283b) - titlebar / statusline
    (47, 53, 73),  # 2: HL_A (#2f3549) - mapped highlight band A (blue-gray)
    (52, 69, 98),  # 3: HL_CUR (#344562) - active cursor / sync highlight
    (46, 61, 56),  # 4: HL_B (#2e3d38) - mapped highlight band B (green-tint)
    (61, 53, 79),  # 5: HL_C (#3d354f) - mapped highlight band C (purple-tint)
    (192, 202, 245),  # 6: FG (#c0caf5) - primary text
    (86, 95, 137),  # 7: DIM (#565f89) - line numbers / borders / comments
    (122, 162, 247),  # 8: BLUE (#7aa2f7) - labels / functions / status accent
    (187, 154, 247),  # 9: PURPLE (#bb9af7) - keywords / opcodes
    (158, 206, 106),  # 10: GREEN (#9ece6a) - diff '+' / strings / dot
    (247, 118, 142),  # 11: RED (#f7768e) - diff '-' / dot
    (224, 175, 104),  # 12: YELLOW (#e0af68) - diff '~' / numbers / dot
    (125, 207, 255),  # 13: CYAN (#7dcfff) - registers / types
    (65, 72, 104),  # 14: BORDER (#414868) - split divider
    (255, 255, 255),  # 15: WHITE (#ffffff) - command cursor / bright accent
]

BG = 0
BAR_BG = 1
HL_A = 2
HL_CUR = 3
HL_B = 4
HL_C = 5
FG = 6
DIM = 7
BLUE = 8
PURPLE = 9
GREEN = 10
RED = 11
YELLOW = 12
CYAN = 13
BORDER = 14
WHITE = 15

# ---------------------------------------------------------------------------
# Crisp 5x7 Pixel Monospace Font (ASCII 32..126), each glyph = 7 rows of 5 bits
# ---------------------------------------------------------------------------
FONT_5X7: dict[str, tuple[int, ...]] = {
    " ": (0, 0, 0, 0, 0, 0, 0),
    "!": (0x04, 0x04, 0x04, 0x04, 0x04, 0x00, 0x04),
    '"': (0x0A, 0x0A, 0x0A, 0x00, 0x00, 0x00, 0x00),
    "#": (0x0A, 0x0A, 0x1F, 0x0A, 0x1F, 0x0A, 0x0A),
    "$": (0x04, 0x0F, 0x14, 0x0E, 0x05, 0x1E, 0x04),
    "%": (0x18, 0x19, 0x02, 0x04, 0x08, 0x13, 0x03),
    "&": (0x0C, 0x12, 0x14, 0x08, 0x15, 0x12, 0x0D),
    "'": (0x04, 0x04, 0x08, 0x00, 0x00, 0x00, 0x00),
    "(": (0x02, 0x04, 0x08, 0x08, 0x08, 0x04, 0x02),
    ")": (0x08, 0x04, 0x02, 0x02, 0x02, 0x04, 0x08),
    "*": (0x00, 0x04, 0x15, 0x0E, 0x15, 0x04, 0x00),
    "+": (0x00, 0x04, 0x04, 0x1F, 0x04, 0x04, 0x00),
    ",": (0x00, 0x00, 0x00, 0x00, 0x04, 0x04, 0x08),
    "-": (0x00, 0x00, 0x00, 0x1F, 0x00, 0x00, 0x00),
    ".": (0x00, 0x00, 0x00, 0x00, 0x00, 0x0C, 0x0C),
    "/": (0x01, 0x02, 0x02, 0x04, 0x08, 0x08, 0x10),
    "0": (0x0E, 0x11, 0x13, 0x15, 0x19, 0x11, 0x0E),
    "1": (0x04, 0x0C, 0x04, 0x04, 0x04, 0x04, 0x0E),
    "2": (0x0E, 0x11, 0x01, 0x06, 0x08, 0x10, 0x1F),
    "3": (0x1F, 0x02, 0x04, 0x06, 0x01, 0x11, 0x0E),
    "4": (0x02, 0x06, 0x0A, 0x12, 0x1F, 0x02, 0x02),
    "5": (0x1F, 0x10, 0x1E, 0x01, 0x01, 0x11, 0x0E),
    "6": (0x06, 0x08, 0x10, 0x1E, 0x11, 0x11, 0x0E),
    "7": (0x1F, 0x01, 0x02, 0x04, 0x08, 0x08, 0x08),
    "8": (0x0E, 0x11, 0x11, 0x0E, 0x11, 0x11, 0x0E),
    "9": (0x0E, 0x11, 0x11, 0x0F, 0x01, 0x02, 0x0C),
    ":": (0x00, 0x0C, 0x0C, 0x00, 0x0C, 0x0C, 0x00),
    ";": (0x00, 0x0C, 0x0C, 0x00, 0x0C, 0x04, 0x08),
    "<": (0x02, 0x04, 0x08, 0x10, 0x08, 0x04, 0x02),
    "=": (0x00, 0x00, 0x1F, 0x00, 0x1F, 0x00, 0x00),
    ">": (0x08, 0x04, 0x02, 0x01, 0x02, 0x04, 0x08),
    "?": (0x0E, 0x11, 0x01, 0x06, 0x04, 0x00, 0x04),
    "@": (0x0E, 0x11, 0x17, 0x15, 0x17, 0x10, 0x0E),
    "A": (0x0E, 0x11, 0x11, 0x1F, 0x11, 0x11, 0x11),
    "B": (0x1E, 0x11, 0x11, 0x1E, 0x11, 0x11, 0x1E),
    "C": (0x0E, 0x11, 0x10, 0x10, 0x10, 0x11, 0x0E),
    "D": (0x1C, 0x12, 0x11, 0x11, 0x11, 0x12, 0x1C),
    "E": (0x1F, 0x10, 0x10, 0x1E, 0x10, 0x10, 0x1F),
    "F": (0x1F, 0x10, 0x10, 0x1E, 0x10, 0x10, 0x10),
    "G": (0x0E, 0x11, 0x10, 0x17, 0x11, 0x11, 0x0F),
    "H": (0x11, 0x11, 0x11, 0x1F, 0x11, 0x11, 0x11),
    "I": (0x0E, 0x04, 0x04, 0x04, 0x04, 0x04, 0x0E),
    "J": (0x07, 0x02, 0x02, 0x02, 0x02, 0x12, 0x0C),
    "K": (0x11, 0x12, 0x14, 0x18, 0x14, 0x12, 0x11),
    "L": (0x10, 0x10, 0x10, 0x10, 0x10, 0x10, 0x1F),
    "M": (0x11, 0x1B, 0x15, 0x15, 0x11, 0x11, 0x11),
    "N": (0x11, 0x11, 0x19, 0x15, 0x13, 0x11, 0x11),
    "O": (0x0E, 0x11, 0x11, 0x11, 0x11, 0x11, 0x0E),
    "P": (0x1E, 0x11, 0x11, 0x1E, 0x10, 0x10, 0x10),
    "Q": (0x0E, 0x11, 0x11, 0x11, 0x15, 0x12, 0x0D),
    "R": (0x1E, 0x11, 0x11, 0x1E, 0x14, 0x12, 0x11),
    "S": (0x0F, 0x10, 0x10, 0x0E, 0x01, 0x01, 0x1E),
    "T": (0x1F, 0x04, 0x04, 0x04, 0x04, 0x04, 0x04),
    "U": (0x11, 0x11, 0x11, 0x11, 0x11, 0x11, 0x0E),
    "V": (0x11, 0x11, 0x11, 0x11, 0x11, 0x0A, 0x04),
    "W": (0x11, 0x11, 0x11, 0x15, 0x15, 0x1B, 0x11),
    "X": (0x11, 0x11, 0x0A, 0x04, 0x0A, 0x11, 0x11),
    "Y": (0x11, 0x11, 0x0A, 0x04, 0x04, 0x04, 0x04),
    "Z": (0x1F, 0x01, 0x02, 0x04, 0x08, 0x10, 0x1F),
    "[": (0x0E, 0x08, 0x08, 0x08, 0x08, 0x08, 0x0E),
    "\\": (0x10, 0x08, 0x08, 0x04, 0x02, 0x02, 0x01),
    "]": (0x0E, 0x02, 0x02, 0x02, 0x02, 0x02, 0x0E),
    "^": (0x04, 0x0A, 0x11, 0x00, 0x00, 0x00, 0x00),
    "_": (0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x1F),
    "`": (0x08, 0x04, 0x02, 0x00, 0x00, 0x00, 0x00),
    "a": (0x00, 0x00, 0x0E, 0x01, 0x0F, 0x11, 0x0F),
    "b": (0x10, 0x10, 0x16, 0x19, 0x11, 0x11, 0x1E),
    "c": (0x00, 0x00, 0x0E, 0x10, 0x10, 0x11, 0x0E),
    "d": (0x01, 0x01, 0x0D, 0x13, 0x11, 0x11, 0x0F),
    "e": (0x00, 0x00, 0x0E, 0x11, 0x1F, 0x10, 0x0E),
    "f": (0x06, 0x09, 0x08, 0x1C, 0x08, 0x08, 0x08),
    "g": (0x00, 0x00, 0x0F, 0x11, 0x0F, 0x01, 0x0E),
    "h": (0x10, 0x10, 0x16, 0x19, 0x11, 0x11, 0x11),
    "i": (0x04, 0x00, 0x0C, 0x04, 0x04, 0x04, 0x0E),
    "j": (0x02, 0x00, 0x06, 0x02, 0x02, 0x12, 0x0C),
    "k": (0x10, 0x10, 0x12, 0x14, 0x18, 0x14, 0x12),
    "l": (0x0C, 0x04, 0x04, 0x04, 0x04, 0x04, 0x0E),
    "m": (0x00, 0x00, 0x1A, 0x15, 0x15, 0x11, 0x11),
    "n": (0x00, 0x00, 0x16, 0x19, 0x11, 0x11, 0x11),
    "o": (0x00, 0x00, 0x0E, 0x11, 0x11, 0x11, 0x0E),
    "p": (0x00, 0x00, 0x1E, 0x11, 0x1E, 0x10, 0x10),
    "q": (0x00, 0x00, 0x0F, 0x11, 0x0F, 0x01, 0x01),
    "r": (0x00, 0x00, 0x16, 0x19, 0x10, 0x10, 0x10),
    "s": (0x00, 0x00, 0x0F, 0x10, 0x0E, 0x01, 0x1E),
    "t": (0x08, 0x08, 0x1C, 0x08, 0x08, 0x09, 0x06),
    "u": (0x00, 0x00, 0x11, 0x11, 0x11, 0x13, 0x0D),
    "v": (0x00, 0x00, 0x11, 0x11, 0x11, 0x0A, 0x04),
    "w": (0x00, 0x00, 0x11, 0x11, 0x15, 0x15, 0x0A),
    "x": (0x00, 0x00, 0x11, 0x0A, 0x04, 0x0A, 0x11),
    "y": (0x00, 0x00, 0x11, 0x11, 0x0F, 0x01, 0x0E),
    "z": (0x00, 0x00, 0x1F, 0x02, 0x04, 0x08, 0x1F),
    "{": (0x02, 0x04, 0x04, 0x08, 0x04, 0x04, 0x02),
    "|": (0x04, 0x04, 0x04, 0x04, 0x04, 0x04, 0x04),
    "}": (0x08, 0x04, 0x04, 0x02, 0x04, 0x04, 0x08),
    "~": (0x00, 0x00, 0x08, 0x15, 0x02, 0x00, 0x00),
    "—": (0x00, 0x00, 0x00, 0x1F, 0x00, 0x00, 0x00),
    "┌": (0x00, 0x00, 0x00, 0x07, 0x04, 0x04, 0x04),
    "└": (0x04, 0x04, 0x04, 0x07, 0x00, 0x00, 0x00),
    "│": (0x04, 0x04, 0x04, 0x04, 0x04, 0x04, 0x04),
    "─": (0x00, 0x00, 0x00, 0x1F, 0x00, 0x00, 0x00),
    "►": (0x10, 0x18, 0x1C, 0x1E, 0x1C, 0x18, 0x10),
    "·": (0x00, 0x00, 0x00, 0x04, 0x00, 0x00, 0x00),
    "→": (0x00, 0x04, 0x02, 0x1F, 0x02, 0x04, 0x00),
    "┼": (0x04, 0x04, 0x04, 0x1F, 0x04, 0x04, 0x04),
}


# ---------------------------------------------------------------------------
# Pure-Python GIF89a LZW Encoder (4-bit palette, infinite loop)
# ---------------------------------------------------------------------------
def _lzw_encode(indices: bytes, min_code_size: int = 4) -> bytes:
    clear_code = 1 << min_code_size
    eoi_code = clear_code + 1
    code_size = min_code_size + 1
    next_code = eoi_code + 1
    dictionary: dict[tuple[int, ...], int] = {(i,): i for i in range(clear_code)}

    out = bytearray()
    bit_buf = 0
    bit_count = 0

    def emit(code: int) -> None:
        nonlocal bit_buf, bit_count
        bit_buf |= code << bit_count
        bit_count += code_size
        while bit_count >= 8:
            out.append(bit_buf & 0xFF)
            bit_buf >>= 8
            bit_count -= 8

    emit(clear_code)
    if indices:
        prefix: tuple[int, ...] = (indices[0],)
        for px in indices[1:]:
            cand = (*prefix, px)
            if cand in dictionary:
                prefix = cand
            else:
                emit(dictionary[prefix])
                if next_code < 4096:
                    dictionary[cand] = next_code
                    next_code += 1
                    if next_code > (1 << code_size) and code_size < 12:
                        code_size += 1
                else:
                    emit(clear_code)
                    dictionary = {(i,): i for i in range(clear_code)}
                    code_size = min_code_size + 1
                    next_code = eoi_code + 1
                prefix = (px,)
        emit(dictionary[prefix])
    emit(eoi_code)
    if bit_count > 0:
        out.append(bit_buf & 0xFF)
    return bytes(out)


def _sub_blocks(data: bytes) -> bytes:
    chunks = bytearray()
    for i in range(0, len(data), 255):
        block = data[i : i + 255]
        chunks.append(len(block))
        chunks.extend(block)
    chunks.append(0)
    return bytes(chunks)


def write_gif(
    path: Path,
    width: int,
    height: int,
    frames: list[tuple[bytes, int]],
) -> None:
    """Write an animated GIF89a (frames = [(pixel_indices, delay_cs), ...])."""
    buf = bytearray()
    buf.extend(b"GIF89a")
    # Global color table: 16 colors -> packed 0xF3 (GCT=1, color_res=7, sort=0, size=3 -> 2^(3+1)=16)
    buf.extend(struct.pack("<HHBBB", width, height, 0xF3, 0, 0))
    for r, g, b in PALETTE:
        buf.extend((r, g, b))
    # NETSCAPE2.0 infinite loop extension
    buf.extend(b"\x21\xff\x0bNETSCAPE2.0\x03\x01\x00\x00\x00")

    for pixels, delay_cs in frames:
        # Graphic Control Extension (disposal=1 keep, no transparency)
        buf.extend(struct.pack("<BBBBHBB", 0x21, 0xF9, 4, 0x04, delay_cs, 0, 0))
        # Image Descriptor
        buf.extend(struct.pack("<BHHHHB", 0x2C, 0, 0, width, height, 0))
        # LZW Minimum Code Size = 4
        buf.append(4)
        buf.extend(_sub_blocks(_lzw_encode(pixels, min_code_size=4)))

    buf.append(0x3B)  # Trailer
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(bytes(buf))


# ---------------------------------------------------------------------------
# Crisp Terminal Canvas Renderer
# ---------------------------------------------------------------------------
SCALE = 2
CHAR_W = 6 * SCALE  # 12 px per character
CHAR_H = 10 * SCALE  # 20 px per line
PAD_X = 14
TITLE_H = 34


class Canvas:
    def __init__(self, cols: int, rows: int) -> None:
        self.cols = cols
        self.rows = rows
        self.width = PAD_X * 2 + cols * CHAR_W
        self.height = TITLE_H + rows * CHAR_H + 10
        self.pixels = bytearray(self.width * self.height)

    def fill_rect(self, x: int, y: int, w: int, h: int, color: int) -> None:
        x0 = max(0, x)
        y0 = max(0, y)
        x1 = min(self.width, x + w)
        y1 = min(self.height, y + h)
        row_bytes = bytes([color]) * max(0, x1 - x0)
        for yy in range(y0, y1):
            base = yy * self.width
            self.pixels[base + x0 : base + x1] = row_bytes

    def draw_titlebar(self, title: str) -> None:
        self.fill_rect(0, 0, self.width, TITLE_H, BAR_BG)
        self.fill_rect(0, TITLE_H - 1, self.width, 1, BORDER)
        # Window dots
        for idx, col in enumerate((RED, YELLOW, GREEN)):
            self.fill_rect(14 + idx * 18, 11, 10, 10, col)
        self._draw_text_px(80, 10, title, FG)

    def _draw_char_px(self, x: int, y: int, ch: str, color: int) -> None:
        glyph = FONT_5X7.get(ch)
        if glyph is None:
            glyph = FONT_5X7.get("?", (0,) * 7)
        for ry, bits in enumerate(glyph):
            if not bits:
                continue
            py = y + ry * SCALE
            for rx in range(5):
                if bits & (1 << (4 - rx)):
                    px = x + rx * SCALE
                    for dy in range(SCALE):
                        base = (py + dy) * self.width + px
                        for dx in range(SCALE):
                            if 0 <= px + dx < self.width and 0 <= py + dy < self.height:
                                self.pixels[base + dx] = color

    def _draw_text_px(self, x: int, y: int, text: str, color: int) -> None:
        cx = x
        for ch in text:
            if cx + CHAR_W > self.width - 4:
                break
            self._draw_char_px(cx, y, ch, color)
            cx += CHAR_W

    def draw_cell_row(
        self,
        row: int,
        col_start: int,
        col_width: int,
        text: str,
        *,
        fg: int = FG,
        bg: int = BG,
        segments: list[tuple[str, int]] | None = None,
    ) -> None:
        x0 = PAD_X + col_start * CHAR_W
        y0 = TITLE_H + 4 + row * CHAR_H
        self.fill_rect(x0, y0, col_width * CHAR_W, CHAR_H, bg)
        if segments is not None:
            col = col_start
            max_col = col_start + col_width
            for seg_text, seg_fg in segments:
                for ch in seg_text:
                    if col >= max_col:
                        break
                    self._draw_char_px(PAD_X + col * CHAR_W, y0 + 3, ch, seg_fg)
                    col += 1
        else:
            trimmed = text[:col_width]
            self._draw_text_px(x0, y0 + 3, trimmed, fg)

    def draw_vsplit(self, col: int, top_row: int, bottom_row: int) -> None:
        x = PAD_X + col * CHAR_W + (CHAR_W // 2)
        y0 = TITLE_H + 4 + top_row * CHAR_H
        y1 = TITLE_H + 4 + bottom_row * CHAR_H
        self.fill_rect(x, y0, 2, y1 - y0, BORDER)

    def to_bytes(self) -> bytes:
        return bytes(self.pixels)


@dataclass
class PaneSpec:
    title: str
    lines: list[tuple[str, int | None]]  # (text, source_line)
    kind_by_row: list[str]
    diff_cues: dict[int, str] | None = None
    is_source: bool = False
    prefixes: dict[int, tuple[str, int]] | None = None
    badges: dict[int, tuple[str, int]] | None = None
    active_row: int | None = None


def _colorize_code_line(text: str, *, is_python: bool = False) -> list[tuple[str, int]]:
    kw_set = (
        {"def", "return", "assert", "class", "for", "in", "if", "else", "import"}
        if is_python
        else {"int", "return", "if", "else", "for", "const", "void", "struct", "auto"}
    )
    out: list[tuple[str, int]] = []
    token = ""
    for ch in text:
        if ch.isalnum() or ch == "_":
            token += ch
        else:
            if token:
                if token in kw_set:
                    out.append((token, PURPLE))
                elif token.isdigit():
                    out.append((token, YELLOW))
                else:
                    out.append((token, FG))
                token = ""
            if ch in "\"'":
                out.append((ch, GREEN))
            elif ch in "(){}[];,:":
                out.append((ch, DIM))
            elif ch in "+-*/=<>!":
                out.append((ch, CYAN))
            else:
                out.append((ch, FG))
    if token:
        out.append((token, PURPLE if token in kw_set else (YELLOW if token.isdigit() else FG)))
    return out


def _colorize_asm_line(text: str, kind: str) -> list[tuple[str, int]]:
    if kind == "label":
        return [(text, BLUE)]
    stripped = text.lstrip()
    indent = text[: len(text) - len(stripped)]
    parts = stripped.split(None, 1)
    if not parts:
        return [(text, FG)]
    # Python bytecode starts with optional '>>' + offset + OPCODE
    if parts[0].isdigit() or parts[0] == ">>":
        tokens = stripped.split()
        segs: list[tuple[str, int]] = [(indent, FG)]
        pos = len(indent)
        for idx, tok in enumerate(tokens):
            found = text.find(tok, pos)
            if found > pos:
                segs.append((text[pos:found], FG))
            if tok == ">>":
                color = YELLOW
            elif tok.isdigit() and idx <= 1:
                color = DIM
            elif (tok.isupper() and "_" in tok) or tok in {"RESUME", "NOP", "POP_TOP", "CALL"}:
                color = PURPLE
            else:
                color = CYAN if tok.startswith("(") else FG
            segs.append((tok, color))
            pos = found + len(tok)
        if pos < len(text):
            segs.append((text[pos:], FG))
        return segs

    opcode = parts[0]
    rest = stripped[len(opcode) :]
    return [(indent, FG), (opcode, PURPLE), (rest, CYAN)]


def render_editor_frame(
    cols: int,
    rows: int,
    window_title: str,
    panes: list[PaneSpec],
    *,
    active_src_line: int | None,
    cmdline: str = "",
    is_python: bool = False,
    status_hint: str = " vice - local-first Compiler Explorer (Vim & Neovim)",
) -> bytes:
    canvas = Canvas(cols, rows)
    canvas.draw_titlebar(window_title)

    content_rows = rows - 2  # reserve statusline + cmdline
    n_panes = len(panes)
    # Compute column widths cleanly
    usable = cols - (n_panes - 1)
    if n_panes == 1:
        widths = [usable]
    elif n_panes == 2:
        w0 = int(usable * 0.43)
        widths = [w0, usable - w0]
    else:
        w0 = int(usable * 0.30)
        w_rem = usable - w0
        w1 = w_rem // 2
        widths = [w0, w1, w_rem - w1]

    # Build a deterministic band color map for visible mapped source lines
    band_colors = [HL_A, HL_B, HL_C]
    mapped_lines: list[int] = []
    for p in panes:
        if not p.is_source:
            for _, sl in p.lines:
                if sl is not None and sl not in mapped_lines:
                    mapped_lines.append(sl)
    line_to_band = {sl: band_colors[i % len(band_colors)] for i, sl in enumerate(mapped_lines)}

    col_offset = 0
    for p_idx, (pane, pw) in enumerate(zip(panes, widths, strict=True)):
        if p_idx > 0:
            canvas.draw_vsplit(col_offset - 1, 0, content_rows + 1)

        for r in range(content_rows):
            if r < len(pane.lines):
                text, sline = pane.lines[r]
                kind = pane.kind_by_row[r] if r < len(pane.kind_by_row) else "instruction"
                row_bg = BG
                if (pane.active_row is not None and (r + 1) == pane.active_row) or (
                    active_src_line is not None and sline == active_src_line
                ):
                    row_bg = HL_CUR
                elif sline is not None and sline in line_to_band:
                    row_bg = line_to_band[sline]

                segs: list[tuple[str, int]] = []
                if pane.is_source:
                    lnum = f"{r + 1:2d} "
                    segs.append((lnum, YELLOW if sline == active_src_line else DIM))
                    segs.extend(_colorize_code_line(text, is_python=is_python))
                else:
                    cue = (pane.diff_cues or {}).get(r + 1, " ")
                    cue_color = GREEN if cue == "+" else (RED if cue == "-" else YELLOW)
                    segs.append((f"{cue} ", cue_color if cue != " " else DIM))
                    if pane.prefixes and (r + 1) in pane.prefixes:
                        pref_txt, pref_fg = pane.prefixes[r + 1]
                        segs.append((pref_txt, pref_fg))
                    segs.extend(_colorize_asm_line(text, kind))
                    if pane.badges and (r + 1) in pane.badges:
                        badge_txt, badge_fg = pane.badges[r + 1]
                        segs.append((f"  {badge_txt}", badge_fg))

                canvas.draw_cell_row(r, col_offset, pw, "", bg=row_bg, segments=segs)
            else:
                canvas.draw_cell_row(r, col_offset, pw, "~", fg=DIM, bg=BG)

        # Statusline per pane
        mode_tag = " NORMAL " if p_idx == 0 else " VICE "
        mode_color = BLUE if p_idx == 0 else GREEN
        st_segs: list[tuple[str, int]] = [
            (mode_tag, mode_color),
            (f" {pane.title}", FG),
        ]
        canvas.draw_cell_row(content_rows, col_offset, pw, "", bg=BAR_BG, segments=st_segs)
        col_offset += pw + 1

    # Bottom command line
    if cmdline:
        cmd_segs = [(cmdline, WHITE), ("_", BLUE)]
        canvas.draw_cell_row(rows - 1, 0, cols, "", bg=BG, segments=cmd_segs)
    else:
        canvas.draw_cell_row(rows - 1, 0, cols, status_hint, fg=DIM, bg=BG)

    return canvas.to_bytes()


def _asm_pane_from_result(
    title: str,
    res: CompilationResult,
    *,
    diff_cues: dict[int, str] | None = None,
    max_rows: int = 18,
) -> PaneSpec:
    lines: list[tuple[str, int | None]] = []
    kinds: list[str] = []
    for ln in res.lines[:max_rows]:
        clean = ln.text.replace("\t", " ")
        lines.append((clean, ln.source_line))
        kinds.append(ln.kind)
    return PaneSpec(title=title, lines=lines, kind_by_row=kinds, diff_cues=diff_cues)


def _source_pane(title: str, src: str) -> PaneSpec:
    src_lines = src.splitlines()
    return PaneSpec(
        title=title,
        lines=[(ln, idx) for idx, ln in enumerate(src_lines, start=1)],
        kind_by_row=["code"] * len(src_lines),
        is_source=True,
    )


def generate_live_sync_gif(reg: CompilerRegistry) -> None:
    src_v1 = (
        "int square(int x) {\n"
        "    return x * x;\n"
        "}\n"
        "\n"
        "int choose(int a, int b) {\n"
        "    if (a > b) {\n"
        "        return a * a + b;\n"
        "    }\n"
        "    return b * b - a;\n"
        "}\n"
    )
    src_v2 = src_v1.replace("return x * x;", "return x * x * x;")

    res_v1 = compile_source(
        CompileRequest(
            source_text=src_v1,
            source_path="math_cpp.cpp",
            filetype="cpp",
            compiler_id="clang",
            extra_args=("-O2",),
            timeout_ms=25_000,
        ),
        registry=reg,
    )
    res_v2 = compile_source(
        CompileRequest(
            source_text=src_v2,
            source_path="math_cpp.cpp",
            filetype="cpp",
            compiler_id="clang",
            extra_args=("-O2",),
            timeout_ms=25_000,
        ),
        registry=reg,
    )
    assert res_v1.ok and res_v2.ok, f"Clang compile failed: {res_v1.raw_stderr} {res_v2.raw_stderr}"

    cols, rows = 84, 20
    frames: list[tuple[bytes, int]] = []
    src_pane_1 = _source_pane("math_cpp.cpp", src_v1)
    asm_pane_1 = _asm_pane_from_result("vice://clang -O2", res_v1, max_rows=rows - 2)

    # 1. Start with source buffer, type :ViceOpen clang -O2
    cmd = ":ViceOpen clang -O2"
    frames.append(
        (render_editor_frame(cols, rows, "nvim math_cpp.cpp", [src_pane_1], active_src_line=2), 90)
    )
    for end in (5, 9, 15, len(cmd)):
        frames.append(
            (
                render_editor_frame(
                    cols,
                    rows,
                    "nvim math_cpp.cpp",
                    [src_pane_1],
                    active_src_line=2,
                    cmdline=cmd[:end],
                ),
                18,
            )
        )

    # 2. Assembly pane opens with live bidirectional highlight sync
    for active_ln, delay in ((2, 130), (6, 110), (7, 110), (9, 110)):
        frames.append(
            (
                render_editor_frame(
                    cols,
                    rows,
                    "nvim math_cpp.cpp — vice live sync",
                    [src_pane_1, asm_pane_1],
                    active_src_line=active_ln,
                ),
                delay,
            )
        )

    # 3. Live edit: x * x -> x * x * x triggers debounced recompile!
    src_pane_2 = _source_pane("math_cpp.cpp [+]", src_v2)
    asm_pane_2 = _asm_pane_from_result("vice://clang -O2 (updated)", res_v2, max_rows=rows - 2)
    frames.append(
        (
            render_editor_frame(
                cols,
                rows,
                "nvim math_cpp.cpp — live edit (recompiling...)",
                [src_pane_2, asm_pane_1],
                active_src_line=2,
            ),
            45,
        )
    )
    frames.append(
        (
            render_editor_frame(
                cols,
                rows,
                "nvim math_cpp.cpp — vice live sync",
                [src_pane_2, asm_pane_2],
                active_src_line=2,
            ),
            180,
        )
    )

    c_probe = Canvas(cols, rows)
    write_gif(ASSETS_DIR / "demo-live-sync.gif", c_probe.width, c_probe.height, frames)


def generate_compare_gif(reg: CompilerRegistry) -> None:
    src = (
        "int square(int x) {\n"
        "    return x * x;\n"
        "}\n"
        "\n"
        "int choose(int a, int b) {\n"
        "    if (a > b)\n"
        "        return a * a + b;\n"
        "    return b * b - a;\n"
        "}\n"
    )
    res_o0 = compile_source(
        CompileRequest(
            source_text=src,
            source_path="math_cpp.cpp",
            filetype="cpp",
            compiler_id="clang",
            extra_args=("-O0",),
            timeout_ms=25_000,
        ),
        registry=reg,
    )
    res_o2 = compile_source(
        CompileRequest(
            source_text=src,
            source_path="math_cpp.cpp",
            filetype="cpp",
            compiler_id="clang",
            extra_args=("-O2",),
            timeout_ms=25_000,
        ),
        registry=reg,
    )
    assert res_o0.ok and res_o2.ok
    diff = semantic_diff([ln.text for ln in res_o0.lines], [ln.text for ln in res_o2.lines])
    sign_map = {"added": "+", "removed": "-", "changed": "~"}
    cues_left = {ln: sign_map[k] for ln, k in diff.left_cues.items()}
    cues_right = {ln: sign_map[k] for ln, k in diff.right_cues.items()}

    cols, rows = 106, 20
    src_pane = _source_pane("math_cpp.cpp", src)
    pane_o0 = _asm_pane_from_result(
        "vice://clang -O0", res_o0, diff_cues=cues_left, max_rows=rows - 2
    )
    pane_o2 = _asm_pane_from_result(
        "vice://clang -O2", res_o2, diff_cues=cues_right, max_rows=rows - 2
    )

    frames: list[tuple[bytes, int]] = []
    cmd = ":ViceCompare clang -O0 vs clang -O2"
    for end in (12, 23, len(cmd)):
        frames.append(
            (
                render_editor_frame(
                    cols,
                    rows,
                    "nvim math_cpp.cpp",
                    [src_pane],
                    active_src_line=2,
                    cmdline=cmd[:end],
                ),
                22,
            )
        )

    for active_ln, delay in ((2, 140), (6, 130), (7, 130), (8, 150)):
        frames.append(
            (
                render_editor_frame(
                    cols,
                    rows,
                    "nvim math_cpp.cpp — :ViceCompare (+/-/~ semantic diff)",
                    [src_pane, pane_o0, pane_o2],
                    active_src_line=active_ln,
                ),
                delay,
            )
        )

    c_probe = Canvas(cols, rows)
    write_gif(ASSETS_DIR / "demo-compare.gif", c_probe.width, c_probe.height, frames)


def generate_bytecode_gif(reg: CompilerRegistry) -> None:
    src = (
        "def square(x: int) -> int:\n"
        '    """Return x squared."""\n'
        "    assert x >= 0\n"
        "    return x * x\n"
    )
    res_o0 = compile_source(
        CompileRequest(
            source_text=src,
            source_path="math_py.py",
            filetype="python",
            compiler_id="auto",
            extra_args=("-O0",),
        ),
        registry=reg,
    )
    res_o1 = compile_source(
        CompileRequest(
            source_text=src,
            source_path="math_py.py",
            filetype="python",
            compiler_id="auto",
            extra_args=("-O1",),
        ),
        registry=reg,
    )
    assert res_o0.ok and res_o1.ok
    # Filter to show the 'square:' function section cleanly
    sq_idx_0 = next(i for i, ln in enumerate(res_o0.lines) if ln.text == "square:")
    sq_idx_1 = next(i for i, ln in enumerate(res_o1.lines) if ln.text == "square:")
    sq_lines_0 = res_o0.lines[sq_idx_0:]
    sq_lines_1 = res_o1.lines[sq_idx_1:]
    diff = semantic_diff([ln.text for ln in sq_lines_0], [ln.text for ln in sq_lines_1])
    sign_map = {"added": "+", "removed": "-", "changed": "~"}
    cues_0 = {ln: sign_map[k] for ln, k in diff.left_cues.items()}
    cues_1 = {ln: sign_map[k] for ln, k in diff.right_cues.items()}

    cols, rows = 102, 18
    src_pane = _source_pane("math_py.py", src)
    pane_o0 = PaneSpec(
        title="vice://python-dis -O0",
        lines=[(ln.text, ln.source_line) for ln in sq_lines_0[: rows - 2]],
        kind_by_row=[ln.kind for ln in sq_lines_0[: rows - 2]],
        diff_cues=None,
    )
    pane_o0_diff = PaneSpec(
        title="vice://python-dis -O0",
        lines=pane_o0.lines,
        kind_by_row=pane_o0.kind_by_row,
        diff_cues=cues_0,
    )
    pane_o1_diff = PaneSpec(
        title="vice://python-dis -O1",
        lines=[(ln.text, ln.source_line) for ln in sq_lines_1[: rows - 2]],
        kind_by_row=[ln.kind for ln in sq_lines_1[: rows - 2]],
        diff_cues=cues_1,
    )

    frames: list[tuple[bytes, int]] = []
    for cmd_slice in (":Vice", ":ViceOpen"):
        frames.append(
            (
                render_editor_frame(
                    cols,
                    rows,
                    "nvim math_py.py",
                    [src_pane],
                    active_src_line=3,
                    cmdline=cmd_slice,
                    is_python=True,
                ),
                28,
            )
        )

    for active_ln, delay in ((3, 130), (4, 130)):
        frames.append(
            (
                render_editor_frame(
                    cols,
                    rows,
                    "nvim math_py.py — auto-routed to python-dis (zero installs!)",
                    [src_pane, pane_o0],
                    active_src_line=active_ln,
                    is_python=True,
                ),
                delay,
            )
        )

    frames.append(
        (
            render_editor_frame(
                cols,
                rows,
                "nvim math_py.py — :ViceCompare python-dis -O0 vs python-dis -O1",
                [src_pane, pane_o0],
                active_src_line=3,
                cmdline=":ViceCompare python-dis -O0 vs python-dis -O1",
                is_python=True,
            ),
            55,
        )
    )
    for active_ln, delay in ((3, 160), (4, 150)):
        frames.append(
            (
                render_editor_frame(
                    cols,
                    rows,
                    "nvim math_py.py — -O1 strips assert bytecode (-)",
                    [src_pane, pane_o0_diff, pane_o1_diff],
                    active_src_line=active_ln,
                    is_python=True,
                ),
                delay,
            )
        )

    c_probe = Canvas(cols, rows)
    write_gif(ASSETS_DIR / "demo-bytecode.gif", c_probe.width, c_probe.height, frames)


def generate_cfg_heatmap_gif(reg: CompilerRegistry) -> None:
    """Demo :ViceToggleJumps (CFG arrows) + :ViceMcaHeatmap (llvm-mca badges)."""
    src = (
        "int sum_pos(const int* a, int n) {\n"
        "    int total = 0;\n"
        "    for (int i = 0; i < n; ++i) {\n"
        "        if (a[i] > 0) {\n"
        "            total += a[i] * 3;\n"
        "        }\n"
        "    }\n"
        "    return total;\n"
        "}\n"
    )
    res_asm = compile_source(
        CompileRequest(
            source_text=src,
            source_path="loop.cpp",
            filetype="cpp",
            compiler_id="clang",
            extra_args=("-O2", "-fno-vectorize", "-fno-unroll-loops"),
            timeout_ms=25_000,
        ),
        registry=reg,
    )
    res_mca = compile_source(
        CompileRequest(
            source_text=src,
            source_path="loop.cpp",
            filetype="cpp",
            compiler_id="llvm-mca",
            extra_args=("-O2", "-fno-vectorize", "-fno-unroll-loops"),
            timeout_ms=25_000,
        ),
        registry=reg,
    )
    assert res_asm.ok

    asm_texts = [ln.text for ln in res_asm.lines]
    cfg = compute_cfg_layout(asm_texts, max_lanes=4)
    lane_colors = (BLUE, PURPLE, CYAN, YELLOW)

    cols, rows = 104, 20
    max_rows = rows - 2
    src_pane = _source_pane("loop.cpp", src)

    prefixes: dict[int, tuple[str, int]] = {}
    for row_idx in range(1, min(len(res_asm.lines), max_rows) + 1):
        gutter = cfg.gutter.get(row_idx, "")
        if gutter:
            # Pick color from first non-space edge lane
            color = BLUE
            for i, ch in enumerate(gutter):
                if ch != " ":
                    color = lane_colors[i % len(lane_colors)]
                    break
            prefixes[row_idx] = (f"{gutter} ", color)

    badges: dict[int, tuple[str, int]] = {}
    if res_mca.ok:
        mca_raw = "\n".join(ln.text for ln in res_mca.lines)
        metrics = parse_llvm_mca_metrics(mca_raw)
        inst_rows = [
            idx + 1 for idx, ln in enumerate(res_asm.lines[:max_rows]) if ln.kind == "instruction"
        ]
        for row_idx, m in zip(inst_rows, metrics, strict=False):
            heat_fg = RED if m.heat == "hot" else (YELLOW if m.heat == "warm" else GREEN)
            badges[row_idx] = (f"[{m.latency}c · {m.rthroughput:.2g} RT]", heat_fg)

    pane_plain = _asm_pane_from_result("vice://clang -O2", res_asm, max_rows=max_rows)
    pane_jumps = PaneSpec(
        title="vice://clang -O2 [CFG]",
        lines=pane_plain.lines,
        kind_by_row=pane_plain.kind_by_row,
        prefixes=prefixes,
    )
    pane_both = PaneSpec(
        title="vice://clang -O2 [CFG + MCA]",
        lines=pane_plain.lines,
        kind_by_row=pane_plain.kind_by_row,
        prefixes=prefixes,
        badges=badges,
    )

    frames: list[tuple[bytes, int]] = []
    frames.append(
        (
            render_editor_frame(
                cols,
                rows,
                "nvim loop.cpp — :ViceOpen clang -O2",
                [src_pane, pane_plain],
                active_src_line=3,
            ),
            90,
        )
    )
    for cmd_slice in (":ViceToggle", ":ViceToggleJumps"):
        frames.append(
            (
                render_editor_frame(
                    cols,
                    rows,
                    "nvim loop.cpp",
                    [src_pane, pane_plain],
                    active_src_line=3,
                    cmdline=cmd_slice,
                ),
                26,
            )
        )
    for active_ln, delay in ((3, 120), (4, 110)):
        frames.append(
            (
                render_editor_frame(
                    cols,
                    rows,
                    "nvim loop.cpp — :ViceToggleJumps (CFG jump arrows)",
                    [src_pane, pane_jumps],
                    active_src_line=active_ln,
                ),
                delay,
            )
        )
    for cmd_slice in (":ViceMca", ":ViceMcaHeatmap"):
        frames.append(
            (
                render_editor_frame(
                    cols,
                    rows,
                    "nvim loop.cpp",
                    [src_pane, pane_jumps],
                    active_src_line=5,
                    cmdline=cmd_slice,
                ),
                26,
            )
        )
    for active_ln, delay in ((5, 140), (3, 130), (8, 130)):
        frames.append(
            (
                render_editor_frame(
                    cols,
                    rows,
                    "nvim loop.cpp — CFG arrows + llvm-mca latency heatmap",
                    [src_pane, pane_both],
                    active_src_line=active_ln,
                    status_hint=" [1c · 0.25 RT] cool | [3c · 1 RT] warm | [4c+] hot",
                ),
                delay,
            )
        )

    c_probe = Canvas(cols, rows)
    write_gif(ASSETS_DIR / "demo-cfg-heatmap.gif", c_probe.width, c_probe.height, frames)


def generate_cuda_ptx_gif(_reg: CompilerRegistry) -> None:
    """Demo CUDA .cu -> PTX line sync, CFG arrows, and ptxas -v register metrics."""
    src = (
        "__global__ void saxpy(\n"
        "    int n, float a, const float* x, float* y) {\n"
        "    int i = blockIdx.x * blockDim.x + threadIdx.x;\n"
        "    if (i < n) {\n"
        "        y[i] = a * x[i] + y[i];\n"
        "    }\n"
        "}\n"
    )
    ptx_path = REPO_ROOT / "tests" / "fixtures" / "cuda" / "saxpy.ptx"
    ptx_raw = ptx_path.read_text(encoding="utf-8")
    parsed = parse_ptx_assembly(ptx_raw, source_path="saxpy.cu", demangle=True)
    ptxas_diags = parse_ptxas_info(
        "ptxas info    : Compiling entry function '_Z5saxpyifPKfPf' for 'sm_80'\n"
        "ptxas info    : Used 14 registers, 0 bytes spill stores, 0 bytes spill loads\n",
        source_path="saxpy.cu",
        demangle=True,
    )
    ptxas_note = ptxas_diags[0].message if ptxas_diags else "Used 14 registers, 0 spills (sm_80)"

    cols, rows = 104, 20
    max_rows = rows - 2
    src_pane = _source_pane("saxpy.cu", src)
    cfg = compute_cfg_layout([ln.text for ln in parsed.lines], max_lanes=3)
    prefixes: dict[int, tuple[str, int]] = {}
    for row_idx in range(1, min(len(parsed.lines), max_rows) + 1):
        gutter = cfg.gutter.get(row_idx, "")
        if gutter:
            prefixes[row_idx] = (f"{gutter} ", PURPLE)

    ptx_pane = PaneSpec(
        title="vice://cuda-ptx -O3 --gpu-architecture=sm_80",
        lines=[(ln.text.replace("\t", " "), ln.source_line) for ln in parsed.lines[:max_rows]],
        kind_by_row=[ln.kind for ln in parsed.lines[:max_rows]],
        prefixes=prefixes,
    )

    frames: list[tuple[bytes, int]] = []
    for cmd_slice in (":ViceOpen", ":ViceOpen cuda-ptx -O3"):
        frames.append(
            (
                render_editor_frame(
                    cols,
                    rows,
                    "nvim saxpy.cu",
                    [src_pane],
                    active_src_line=3,
                    cmdline=cmd_slice,
                ),
                28,
            )
        )
    for active_ln, delay in ((3, 130), (4, 130), (5, 160), (6, 110)):
        frames.append(
            (
                render_editor_frame(
                    cols,
                    rows,
                    "nvim saxpy.cu — CUDA PTX (sm_80) + ptxas -v metrics",
                    [src_pane, ptx_pane],
                    active_src_line=active_ln,
                    status_hint=f" ptxas: {ptxas_note}",
                ),
                delay,
            )
        )

    c_probe = Canvas(cols, rows)
    write_gif(ASSETS_DIR / "demo-cuda-ptx.gif", c_probe.width, c_probe.height, frames)


def generate_passes_gif(_reg: CompilerRegistry) -> None:
    """Demo :VicePasses interactive LLVM optimization pipeline explorer."""
    src = (
        "int sum_sq(int n) {\n"
        "    int s = 0;\n"
        "    for (int i = 0; i < n; ++i) {\n"
        "        s += i * i;\n"
        "    }\n"
        "    return s;\n"
        "}\n"
    )
    pipe = run_opt_pipeline(
        source_text=src,
        source_path="sum_sq.cpp",
        filetype="cpp",
        extra_args=("-O2",),
        changed_only=True,
        max_passes=40,
        timeout_ms=25_000,
    )
    assert pipe.ok and len(pipe.passes) >= 3

    cols, rows = 104, 20
    max_rows = rows - 2
    src_pane = _source_pane("sum_sq.cpp", src)

    # Build the pass list lines (index + name + +A/-R/~M summary)
    pass_list_lines: list[tuple[str, int | None]] = []
    pass_list_kinds: list[str] = []
    for idx, p in enumerate(pipe.passes[:max_rows], start=1):
        short_name = p.name[:24]
        entry = f"{idx:2d} {short_name:<24s} +{p.added}/-{p.removed}"
        pass_list_lines.append((entry, None))
        pass_list_kinds.append("label" if idx == 1 else "instruction")

    # Pick 4 interesting passes to step through
    step_indices = [
        0,
        min(2, len(pipe.passes) - 1),
        min(5, len(pipe.passes) - 1),
        len(pipe.passes) - 1,
    ]
    seen: list[int] = []
    for idx in step_indices:
        if idx not in seen and idx < max_rows:
            seen.append(idx)

    sign_map = {"added": "+", "removed": "-", "changed": "~"}
    frames: list[tuple[bytes, int]] = []
    for cmd_slice in (":Vice", ":VicePasses -O2"):
        frames.append(
            (
                render_editor_frame(
                    cols,
                    rows,
                    "nvim sum_sq.cpp",
                    [src_pane],
                    active_src_line=3,
                    cmdline=cmd_slice,
                ),
                28,
            )
        )

    for step_num, p_idx in enumerate(seen):
        p = pipe.passes[p_idx]
        list_pane = PaneSpec(
            title=f"vice://passes/list ({len(pipe.passes)} changed)",
            lines=pass_list_lines,
            kind_by_row=pass_list_kinds,
            active_row=p_idx + 1,
        )
        ir_lines = p.ir_lines[:max_rows]
        cues = {ln: sign_map[k] for ln, k in p.diff_cues.items() if ln <= max_rows}
        ir_pane = PaneSpec(
            title=f"vice://passes/ir — {p.name}",
            lines=[(ln.replace("\t", " "), None) for ln in ir_lines],
            kind_by_row=[
                "label" if ln.rstrip().endswith(":") else "instruction" for ln in ir_lines
            ],
            diff_cues=cues,
        )
        hint = " ]p / [p step passes  |  <CR> focus IR  |  q close"
        if step_num > 0:
            hint = f" ]p -> pass #{p_idx + 1}: {p.name} (+{p.added}/-{p.removed}/~{p.changed})"
        frames.append(
            (
                render_editor_frame(
                    cols,
                    rows,
                    f"nvim sum_sq.cpp — :VicePasses ({p.name})",
                    [list_pane, ir_pane],
                    active_src_line=None,
                    status_hint=hint,
                ),
                145,
            )
        )

    c_probe = Canvas(cols, rows)
    write_gif(ASSETS_DIR / "demo-passes.gif", c_probe.width, c_probe.height, frames)


def generate_remarks_gif() -> None:
    """Demo :ViceRemarks inline optimization remarks using offline fixtures."""
    import json

    fx_dir = REPO_ROOT / "tests" / "fixtures" / "remarks"
    src_text = (fx_dir / "loops.c").read_text(encoding="utf-8")
    result = CompilationResult.from_dict(
        json.loads((fx_dir / "compile_result_loops.json").read_text(encoding="utf-8"))
    )
    cols, rows = 104, 18
    max_rows = rows - 2
    color_map = {"missed": RED, "passed": GREEN, "analysis": YELLOW}
    badges: dict[int, tuple[str, int]] = {}
    for rem in result.remarks:
        if rem.line is not None and rem.line <= max_rows and rem.line not in badges:
            msg = rem.message if len(rem.message) <= 32 else rem.message[:29] + "..."
            badges[rem.line] = (f"[{rem.kind}] {rem.pass_name}: {msg}", color_map[rem.kind])

    src_lines = src_text.splitlines()
    src_pane = PaneSpec(
        title="loops.c (:ViceRemarks all)",
        lines=[(ln.replace("\t", " "), i + 1) for i, ln in enumerate(src_lines[:max_rows])],
        kind_by_row=["code"] * min(len(src_lines), max_rows),
        is_source=True,
        badges=badges,
    )
    asm_pane = PaneSpec(
        title="vice://clang -O2",
        lines=[(ln.text.replace("\t", " "), ln.source_line) for ln in result.lines[:max_rows]],
        kind_by_row=[ln.kind for ln in result.lines[:max_rows]],
    )
    frames: list[tuple[bytes, int]] = [
        (
            render_editor_frame(
                cols,
                rows,
                "nvim loops.c",
                [_source_pane("loops.c", src_text), asm_pane],
                active_src_line=5,
                cmdline=":ViceRemarks all",
            ),
            40,
        ),
        (
            render_editor_frame(
                cols,
                rows,
                "nvim loops.c — :ViceRemarks (missed/passed/analysis)",
                [src_pane, asm_pane],
                active_src_line=5,
                status_hint=" ]r / [r jump remarks  |  :copen quickfix  |  :ViceRemarks off",
            ),
            160,
        ),
    ]
    c_probe = Canvas(cols, rows)
    write_gif(ASSETS_DIR / "demo-remarks.gif", c_probe.width, c_probe.height, frames)


def generate_source_heat_gif() -> None:
    """Demo :ViceSourceHeat source-side cost heatmap using offline fixtures."""
    import json

    from vice_core.source_cost import compute_source_cost

    fx_dir = REPO_ROOT / "tests" / "fixtures" / "remarks"
    src_text = (fx_dir / "loops.c").read_text(encoding="utf-8")
    result = CompilationResult.from_dict(
        json.loads((fx_dir / "compile_result_loops.json").read_text(encoding="utf-8"))
    )
    report = compute_source_cost(result)
    heat_colors = {"cool": CYAN, "warm": YELLOW, "hot": RED}
    prefixes: dict[int, tuple[str, int]] = {}
    badges: dict[int, tuple[str, int]] = {}
    for entry in report.lines:
        color = heat_colors.get(entry.heat, DIM)
        prefixes[entry.line] = ("| ", color)
        unit = "insn" if entry.instruction_count == 1 else "insns"
        badges[entry.line] = (f"[{entry.instruction_count} {unit}]", color)

    cols, rows = 104, 18
    max_rows = rows - 2
    src_lines = src_text.splitlines()
    src_pane = PaneSpec(
        title="loops.c (:ViceSourceHeat)",
        lines=[(ln.replace("\t", " "), i + 1) for i, ln in enumerate(src_lines[:max_rows])],
        kind_by_row=["code"] * min(len(src_lines), max_rows),
        is_source=True,
        prefixes=prefixes,
        badges=badges,
    )
    asm_pane = PaneSpec(
        title=f"vice://clang -O2 [cost: {report.total_instructions} insns]",
        lines=[(ln.text.replace("\t", " "), ln.source_line) for ln in result.lines[:max_rows]],
        kind_by_row=[ln.kind for ln in result.lines[:max_rows]],
    )
    frames: list[tuple[bytes, int]] = [
        (
            render_editor_frame(
                cols,
                rows,
                "nvim loops.c",
                [_source_pane("loops.c", src_text), asm_pane],
                active_src_line=5,
                cmdline=":ViceSourceHeat",
            ),
            40,
        ),
        (
            render_editor_frame(
                cols,
                rows,
                "nvim loops.c — :ViceSourceHeat (per-line cost)",
                [src_pane, asm_pane],
                active_src_line=5,
                status_hint=f" [cost: {report.total_instructions} insns]  |  :ViceSourceHeat off",
            ),
            160,
        ),
    ]
    c_probe = Canvas(cols, rows)
    write_gif(ASSETS_DIR / "demo-source-heat.gif", c_probe.width, c_probe.height, frames)


def generate_matrix_gif() -> None:
    """Demo :ViceMatrix parallel compiler comparison summary pane."""
    from vice_core.codegen_diff import CodegenMetrics
    from vice_core.matrix import (
        MatrixEntryResult,
        MatrixReport,
        format_matrix_text,
    )

    report = MatrixReport(
        ok=True,
        entries=(
            MatrixEntryResult(
                label="gcc-13 -O2",
                compiler_id="gcc-13",
                extra_args=("-O2",),
                ok=True,
                compile_ms=34,
                metrics=CodegenMetrics(
                    instruction_count=18,
                    branch_count=2,
                    call_count=0,
                    simd_count=1,
                    memory_op_count=4,
                    label_count=2,
                ),
            ),
            MatrixEntryResult(
                label="clang-18 -O3",
                compiler_id="clang-18",
                extra_args=("-O3",),
                ok=True,
                compile_ms=41,
                metrics=CodegenMetrics(
                    instruction_count=10,
                    branch_count=0,
                    call_count=0,
                    simd_count=4,
                    memory_op_count=2,
                    label_count=1,
                ),
            ),
        ),
        best_index=1,
        worst_index=0,
        elapsed_ms=42,
    )
    table_lines = format_matrix_text(report).splitlines()
    table_lines.extend(["", "; Press <CR> on a compiler row to open its mirror pane, q to close."])
    cols, rows = 104, 16
    pane = PaneSpec(
        title="vice://matrix/1 (:ViceMatrix gcc-13 clang-18 -O2/-O3)",
        lines=[(ln, None) for ln in table_lines],
        kind_by_row=["comment" if ln.startswith(";") else "instruction" for ln in table_lines],
        diff_cues={3: "-", 4: "+"},
        active_row=4,
    )
    frames: list[tuple[bytes, int]] = [
        (
            render_editor_frame(
                cols,
                rows,
                "nvim dot.cpp",
                [pane],
                active_src_line=None,
                cmdline=":ViceMatrix gcc-13 clang-18 -O3",
            ),
            40,
        ),
        (
            render_editor_frame(
                cols,
                rows,
                "nvim dot.cpp — :ViceMatrix summary",
                [pane],
                active_src_line=None,
                status_hint=" * best: clang-18 -O3 (10 insns)  |  <CR> open mirror  |  q close",
            ),
            160,
        ),
    ]
    c_probe = Canvas(cols, rows)
    write_gif(ASSETS_DIR / "demo-matrix.gif", c_probe.width, c_probe.height, frames)


def generate_profile_gif() -> None:
    """Render :ViceProfile read-only hotspot overlay & quickfix summary (offline, stdlib-only)."""
    src_lines = [
        "int dot(const int* a, const int* b, int n) {",
        "  int acc = 0;",
        "  for (int i = 0; i < n; ++i) {",
        "    acc += a[i] * b[i];",
        "  }",
        "  return acc;",
        "}",
    ]
    asm_lines = [
        ("dot:", "label", None),
        ("  xor   eax, eax", "instruction", 1),
        ("  test  edx, edx", "instruction", 2),
        ("  jle   .L_done", "instruction", 2),
        (".L_loop:", "label", None),
        ("  mov   r8d, [rdi + rcx*4]", "instruction", 3),
        ("  imul  r8d, [rsi + rcx*4]", "instruction", 3),
        ("  add   eax, r8d", "instruction", 3),
        ("  inc   rcx", "instruction", 2),
        ("  cmp   rcx, rdx", "instruction", 2),
        ("  jl    .L_loop", "instruction", 2),
        (".L_done:", "label", None),
        ("  ret", "instruction", 5),
    ]
    src_pane = PaneSpec(
        title="dot.cpp — :ViceProfile perf.data dot",
        lines=[(ln, i + 1) for i, ln in enumerate(src_lines)],
        kind_by_row=["src"] * len(src_lines),
        is_source=True,
        badges={3: ("  [18.2%]", YELLOW), 4: ("  [74.5% hot]", RED), 6: ("  [7.3%]", GREEN)},
        active_row=4,
    )
    asm_pane = PaneSpec(
        title="vice://inspect/app (dot — mapped)",
        lines=[(txt, ln) for txt, _, ln in asm_lines],
        kind_by_row=[k for _, k, _ in asm_lines],
        badges={6: ("  [19.1%]", YELLOW), 7: ("  [36.4% hot]", RED), 8: ("  [19.0%]", YELLOW)},
        active_row=7,
    )
    cols, rows = 104, 17
    frames: list[tuple[bytes, int]] = [
        (
            render_editor_frame(
                cols,
                rows,
                "nvim dot.cpp",
                [src_pane, asm_pane],
                active_src_line=4,
                cmdline=":ViceProfile perf.data dot",
            ),
            45,
        ),
        (
            render_editor_frame(
                cols,
                rows,
                "nvim dot.cpp — :ViceProfile (read-only)",
                [src_pane, asm_pane],
                active_src_line=4,
                status_hint=" vice profile: 1204 samples | hot: dot.cpp:4 (74.5%) | quickfix ready",
            ),
            165,
        ),
    ]
    c_probe = Canvas(cols, rows)
    write_gif(ASSETS_DIR / "demo-profile.gif", c_probe.width, c_probe.height, frames)


def generate_size_gif() -> None:
    """Render :ViceSize foldable Section -> Namespace -> Symbol tree (offline, stdlib-only)."""
    tree_lines = [
        "; vice size: app.elf (sections: 18.4K, symbols: 6.2K)",
        "; Press za to fold/unfold, <CR> on a symbol to inspect, q to close.",
        "",
        "== Sections (3)",
        "  12.2K  .text",
        "   4.1K  .rodata",
        "   2.1K  .data",
        "== Symbols by Namespace (4)",
        "  [3.9K] std::vector<T> (2)",
        "     2.4K  std::vector<int>::push_back(int const&)",
        "     1.5K  std::vector<double>::push_back(double const&)",
        "  [2.3K] app::engine (2)",
        "     1.6K  app::engine::run()",
        "     720B  app::engine::init()",
    ]
    pane = PaneSpec(
        title="vice://size/app.elf [a3f19c2] (:ViceSize app.elf)",
        lines=[(ln, None) for ln in tree_lines],
        kind_by_row=[
            "comment" if ln.startswith(";") else ("label" if ln.startswith("==") else "instruction")
            for ln in tree_lines
        ],
        active_row=13,
    )
    cols, rows = 104, 17
    frames: list[tuple[bytes, int]] = [
        (
            render_editor_frame(
                cols,
                rows,
                "nvim app.elf",
                [pane],
                active_src_line=None,
                cmdline=":ViceSize build/app.elf",
            ),
            45,
        ),
        (
            render_editor_frame(
                cols,
                rows,
                "nvim app.elf — :ViceSize tree",
                [pane],
                active_src_line=None,
                status_hint=" fold: za  |  <CR> inspect _ZN3app6engine3runEv  |  q close",
            ),
            165,
        ),
    ]
    c_probe = Canvas(cols, rows)
    write_gif(ASSETS_DIR / "demo-size.gif", c_probe.width, c_probe.height, frames)


def generate_inspect_mapped_gif() -> None:
    """Render DWARF/PDB source-mapped :ViceInspectBin split pane (offline, stdlib-only)."""
    src_lines = [
        "int compute(int x, int y) {",
        "  int t = x * 3 + 1;",
        "  return t ^ (y << 2);",
        "}",
    ]
    asm_lines = [
        ("; DWARF v5 line table mapped (primary: compute.cpp)", "comment", None),
        ("compute(int, int):", "label", None),
        ("  401000: lea  eax, [rdi + rdi*2 + 1]", "instruction", 2),
        ("  401004: shl  esi, 2", "instruction", 3),
        ("  401007: xor  eax, esi", "instruction", 3),
        ("  401009: ret", "instruction", 4),
    ]
    src_pane = PaneSpec(
        title="compute.cpp",
        lines=[(ln, i + 1) for i, ln in enumerate(src_lines)],
        kind_by_row=["src"] * len(src_lines),
        is_source=True,
        active_row=3,
    )
    asm_pane = PaneSpec(
        title="vice://inspect/app:compute (DWARF v5)",
        lines=[(txt, ln) for txt, _, ln in asm_lines],
        kind_by_row=[k for _, k, _ in asm_lines],
        active_row=4,
    )
    cols, rows = 104, 15
    frames: list[tuple[bytes, int]] = [
        (
            render_editor_frame(
                cols,
                rows,
                "nvim compute.cpp",
                [src_pane, asm_pane],
                active_src_line=3,
                cmdline=":ViceInspectBin build/app compute",
            ),
            45,
        ),
        (
            render_editor_frame(
                cols,
                rows,
                "nvim compute.cpp — :ViceInspectBin (source-mapped)",
                [src_pane, asm_pane],
                active_src_line=3,
                status_hint=" inspect-bin:app:compute  |  DWARF v5 / PDB line mapping active",
            ),
            165,
        ),
    ]
    c_probe = Canvas(cols, rows)
    write_gif(ASSETS_DIR / "demo-inspect-mapped.gif", c_probe.width, c_probe.height, frames)


def generate_action_comment_gif() -> None:
    """Render composite GitHub Action PR sticky comment output (offline, stdlib-only)."""
    ci_toml = [
        "# .vice-ci.toml",
        "[[diff]]",
        'name = "hot-loop"',
        'compiler = "clang"',
        'file = "src/dot.cpp"',
        'flags = ["-O3", "-march=x86-64-v3"]',
        "fail_on_regression_pct = 5.0",
    ]
    report = [
        ("<!-- vice-ci-report -->", "comment", None),
        ("## vice Codegen Report", "label", None),
        ("  hot-loop: 14 -> 11 insns (-21.4%) PASS", "instruction", 3),
        ("  branches:  2 ->  1  (-1)", "instruction", 5),
        ("  SIMD ops:  4 ->  6  (+2 vfmadd)", "instruction", 6),
        ("  Status: no regressions above 5.0%", "comment", 7),
    ]
    left = PaneSpec(
        title=".vice-ci.toml",
        lines=[(ln, i + 1) for i, ln in enumerate(ci_toml)],
        kind_by_row=["src"] * len(ci_toml),
        is_source=True,
        active_row=7,
    )
    right = PaneSpec(
        title="GitHub PR #42 — sticky bot comment",
        lines=[(txt, ln) for txt, _, ln in report],
        kind_by_row=[k for _, k, _ in report],
        active_row=3,
    )
    cols, rows = 104, 15
    frames: list[tuple[bytes, int]] = [
        (
            render_editor_frame(
                cols,
                rows,
                "gh-action: vstiago/vice@v0.8.0 (vice ci-check)",
                [left, right],
                active_src_line=7,
                cmdline=":!vice ci-check --manifest .vice-ci.toml --base origin/main",
            ),
            45,
        ),
        (
            render_editor_frame(
                cols,
                rows,
                "PR #42 — vice Codegen Check (PASS)",
                [left, right],
                active_src_line=3,
                status_hint=" action.yml  |  sticky bot comment updated  |  exit 0",
            ),
            165,
        ),
    ]
    c_probe = Canvas(cols, rows)
    write_gif(ASSETS_DIR / "demo-action-comment.gif", c_probe.width, c_probe.height, frames)


def generate_gpu_spirv_gif() -> None:
    """Render AMDGPU GCN/RDNA + SPIR-V side-by-side pane (offline, stdlib-only)."""
    hip_src = [
        "__global__ void saxpy(float a, const float* x,",
        "                      float* y, int i) {",
        "  y[i] = a * x[i] + y[i];",
        "}",
    ]
    spv_lines = [
        ("; SPIR-V (spirv-dis) — OpLine mapped", "comment", None),
        ("%main:", "label", None),
        ("  %10 = OpLoad %float %x_ptr", "instruction", 3),
        ("  %11 = OpFMul %float %a %10", "instruction", 3),
        ("  %12 = OpFAdd %float %11 %y_val", "instruction", 3),
        ("  OpStore %y_ptr %12", "instruction", 3),
    ]
    amd_lines = [
        ("; AMDGPU gfx1100 (clang -x hip --cuda-device-only)", "comment", None),
        ("saxpy(float, float const*, float*, int):", "label", None),
        ("  global_load_b32 v1, v[2:3], off", "instruction", 3),
        ("  s_waitcnt vmcnt(0)", "instruction", 3),
        ("  v_fma_f32 v1, s1, v1, v4", "instruction", 3),
        ("  s_endpgm", "instruction", 4),
    ]
    p_src = PaneSpec(
        title="saxpy.hip",
        lines=[(ln, i + 1) for i, ln in enumerate(hip_src)],
        kind_by_row=["src"] * len(hip_src),
        is_source=True,
        active_row=3,
    )
    p_spv = PaneSpec(
        title="vice://spirv (OpLine)",
        lines=[(txt, ln) for txt, _, ln in spv_lines],
        kind_by_row=[k for _, k, _ in spv_lines],
        active_row=4,
    )
    p_amd = PaneSpec(
        title="vice://amdgpu (gfx1100)",
        lines=[(txt, ln) for txt, _, ln in amd_lines],
        kind_by_row=[k for _, k, _ in amd_lines],
        active_row=5,
    )
    cols, rows = 112, 15
    frames: list[tuple[bytes, int]] = [
        (
            render_editor_frame(
                cols,
                rows,
                "nvim saxpy.hip — :ViceCompare spirv vs amdgpu",
                [p_src, p_spv, p_amd],
                active_src_line=3,
                cmdline=":ViceExplain v_fma_f32",
            ),
            50,
        ),
        (
            render_editor_frame(
                cols,
                rows,
                "nvim saxpy.hip — GPU ISA & SPIR-V (326 opcodes / 9 ISAs)",
                [p_src, p_spv, p_amd],
                active_src_line=3,
                status_hint=" v_fma_f32 [amdgpu/vector-alu]: vdst[i] <- fma(src0, src1, src2)",
            ),
            165,
        ),
    ]
    c_probe = Canvas(cols, rows)
    write_gif(ASSETS_DIR / "demo-gpu-spirv.gif", c_probe.width, c_probe.height, frames)


def generate_emacs_gif() -> None:
    """Render thin Emacs vice.el client side-by-side sync overlays (offline, stdlib-only)."""
    src = [
        "int add3(int a, int b, int c) {",
        "  int t = a + b;",
        "  return t + c;",
        "}",
    ]
    asm = [
        ("add3(int, int, int):", "label", None),
        ("  lea eax, [rdi + rsi]", "instruction", 2),
        ("  add eax, edx", "instruction", 3),
        ("  ret", "instruction", 4),
    ]
    p_src = PaneSpec(
        title="add3.c (C-mode)",
        lines=[(ln, i + 1) for i, ln in enumerate(src)],
        kind_by_row=["src"] * len(src),
        is_source=True,
        active_row=2,
    )
    p_asm = PaneSpec(
        title="*vice: add3.c* (vice-asm-mode)",
        lines=[(txt, ln) for txt, _, ln in asm],
        kind_by_row=[k for _, k, _ in asm],
        active_row=2,
    )
    cols, rows = 104, 14
    frames: list[tuple[bytes, int]] = [
        (
            render_editor_frame(
                cols,
                rows,
                "GNU Emacs 29.3 — vice.el (NDJSON JSON-RPC 2.0)",
                [p_src, p_asm],
                active_src_line=2,
                cmdline="M-x vice-open RET clang RET",
            ),
            45,
        ),
        (
            render_editor_frame(
                cols,
                rows,
                "GNU Emacs 29.3 — vice.el (16-color sync overlays)",
                [p_src, p_asm],
                active_src_line=3,
                status_hint=" vice-serve  |  idle-debounced  |  M-x vice-explain-opcode",
            ),
            165,
        ),
    ]
    c_probe = Canvas(cols, rows)
    write_gif(ASSETS_DIR / "demo-emacs.gif", c_probe.width, c_probe.height, frames)


def main() -> None:
    reg = CompilerRegistry()
    generate_live_sync_gif(reg)
    generate_compare_gif(reg)
    generate_bytecode_gif(reg)
    generate_cfg_heatmap_gif(reg)
    generate_cuda_ptx_gif(reg)
    generate_passes_gif(reg)
    generate_remarks_gif()
    generate_source_heat_gif()
    generate_matrix_gif()
    generate_profile_gif()
    generate_size_gif()
    generate_inspect_mapped_gif()
    generate_action_comment_gif()
    generate_gpu_spirv_gif()
    generate_emacs_gif()
    for name in (
        "demo-live-sync.gif",
        "demo-compare.gif",
        "demo-bytecode.gif",
        "demo-cfg-heatmap.gif",
        "demo-cuda-ptx.gif",
        "demo-passes.gif",
        "demo-remarks.gif",
        "demo-source-heat.gif",
        "demo-matrix.gif",
        "demo-profile.gif",
        "demo-size.gif",
        "demo-inspect-mapped.gif",
        "demo-action-comment.gif",
        "demo-gpu-spirv.gif",
        "demo-emacs.gif",
    ):
        p = ASSETS_DIR / name
        print(f"Generated {p.relative_to(REPO_ROOT)} ({p.stat().st_size / 1024:.1f} KB)")


if __name__ == "__main__":
    main()
