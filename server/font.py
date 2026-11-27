"""Hand-drawn bitmap fonts for the draw 'text' op.

'normal': proportional 5x7 font with upper/lower case, digits, punctuation, Turkish
letters and a few game symbols. 'tiny': the 3x5 uppercase font used on preview rulers.
Text is laid out here (alignment, wrapping, bold, outline, drop shadow) and handed to
the runtime as an ordinary 'grid' op, so no font data ever reaches Lua.
"""
from __future__ import annotations

import raster

# body = 7 rows (cap height); glyphs with 9 rows have a 2-row descender.
_N = {
    "A": ".###.|#...#|#...#|#####|#...#|#...#|#...#", "B": "####.|#...#|#...#|####.|#...#|#...#|####.",
    "C": ".###.|#...#|#....|#....|#....|#...#|.###.", "D": "####.|#...#|#...#|#...#|#...#|#...#|####.",
    "E": "#####|#....|#....|####.|#....|#....|#####", "F": "#####|#....|#....|####.|#....|#....|#....",
    "G": ".###.|#...#|#....|#.###|#...#|#...#|.###.", "H": "#...#|#...#|#...#|#####|#...#|#...#|#...#",
    "I": "###|.#.|.#.|.#.|.#.|.#.|###", "J": "..###|...#.|...#.|...#.|...#.|#..#.|.##..",
    "K": "#...#|#..#.|#.#..|##...|#.#..|#..#.|#...#", "L": "#....|#....|#....|#....|#....|#....|#####",
    "M": "#...#|##.##|#.#.#|#.#.#|#...#|#...#|#...#", "N": "#...#|##..#|#.#.#|#..##|#...#|#...#|#...#",
    "O": ".###.|#...#|#...#|#...#|#...#|#...#|.###.", "P": "####.|#...#|#...#|####.|#....|#....|#....",
    "Q": ".###.|#...#|#...#|#...#|#.#.#|#..#.|.##.#", "R": "####.|#...#|#...#|####.|#.#..|#..#.|#...#",
    "S": ".####|#....|#....|.###.|....#|....#|####.", "T": "#####|..#..|..#..|..#..|..#..|..#..|..#..",
    "U": "#...#|#...#|#...#|#...#|#...#|#...#|.###.", "V": "#...#|#...#|#...#|#...#|#...#|.#.#.|..#..",
    "W": "#...#|#...#|#...#|#.#.#|#.#.#|##.##|#...#", "X": "#...#|#...#|.#.#.|..#..|.#.#.|#...#|#...#",
    "Y": "#...#|#...#|.#.#.|..#..|..#..|..#..|..#..", "Z": "#####|....#|...#.|..#..|.#...|#....|#####",
    "0": ".###.|#...#|#..##|#.#.#|##..#|#...#|.###.", "1": ".#.|##.|.#.|.#.|.#.|.#.|###",
    "2": ".###.|#...#|....#|...#.|..#..|.#...|#####", "3": ".###.|#...#|....#|..##.|....#|#...#|.###.",
    "4": "...#.|..##.|.#.#.|#..#.|#####|...#.|...#.", "5": "#####|#....|####.|....#|....#|#...#|.###.",
    "6": "..##.|.#...|#....|####.|#...#|#...#|.###.", "7": "#####|....#|...#.|..#..|.#...|.#...|.#...",
    "8": ".###.|#...#|#...#|.###.|#...#|#...#|.###.", "9": ".###.|#...#|#...#|.####|....#|...#.|.##..",
    "a": ".....|.....|.###.|....#|.####|#...#|.####", "b": "#....|#....|####.|#...#|#...#|#...#|####.",
    "c": "....|....|.###|#...|#...|#...|.###", "d": "....#|....#|.####|#...#|#...#|#...#|.####",
    "e": ".....|.....|.###.|#...#|#####|#....|.###.", "f": "..##|.#..|###.|.#..|.#..|.#..|.#..",
    "g": ".....|.....|.####|#...#|#...#|#...#|.####|....#|.###.", "h": "#....|#....|####.|#...#|#...#|#...#|#...#",
    "i": "#|.|#|#|#|#|#", "j": "..#|...|..#|..#|..#|..#|..#|#.#|.#.",
    "k": "#...|#...|#..#|#.#.|##..|#.#.|#..#", "l": "#.|#.|#.|#.|#.|#.|.#",
    "m": ".....|.....|##.#.|#.#.#|#.#.#|#.#.#|#.#.#", "n": ".....|.....|####.|#...#|#...#|#...#|#...#",
    "o": ".....|.....|.###.|#...#|#...#|#...#|.###.", "p": ".....|.....|####.|#...#|#...#|#...#|####.|#....|#....",
    "q": ".....|.....|.####|#...#|#...#|#...#|.####|....#|....#", "r": "....|....|#.##|##..|#...|#...|#...",
    "s": "....|....|.###|#...|.##.|...#|###.", "t": ".#..|.#..|###.|.#..|.#..|.#..|..##",
    "u": ".....|.....|#...#|#...#|#...#|#...#|.####", "v": ".....|.....|#...#|#...#|#...#|.#.#.|..#..",
    "w": ".....|.....|#...#|#...#|#.#.#|#.#.#|.#.#.", "x": ".....|.....|#...#|.#.#.|..#..|.#.#.|#...#",
    "y": ".....|.....|#...#|#...#|#...#|#...#|.####|....#|.###.", "z": ".....|.....|#####|...#.|..#..|.#...|#####",
    " ": "...|...|...|...|...|...|...", ".": ".|.|.|.|.|.|#", ",": "..|..|..|..|..|..|.#|#.",
    "!": "#|#|#|#|#|.|#", "?": ".###.|#...#|....#|...#.|..#..|.....|..#..", ":": ".|.|#|.|.|#|.",
    ";": "..|..|.#|..|..|..|.#|#.", "-": "...|...|...|###|...|...|...", "+": ".....|..#..|..#..|#####|..#..|..#..|.....",
    "=": "....|....|####|....|####|....|....", "/": "....#|....#|...#.|..#..|.#...|#....|#....",
    "\\": "#....|#....|.#...|..#..|...#.|....#|....#", "(": ".#|#.|#.|#.|#.|#.|.#", ")": "#.|.#|.#|.#|.#|.#|#.",
    "[": "##|#.|#.|#.|#.|#.|##", "]": "##|.#|.#|.#|.#|.#|##", "'": "#|#|.|.|.|.|.", '"': "#.#|#.#|...|...|...|...|...",
    "_": "....|....|....|....|....|....|####", "*": "...|#.#|.#.|#.#|...|...|...",
    "#": ".#.#.|.#.#.|#####|.#.#.|#####|.#.#.|.#.#.", "%": "##..#|##.#.|...#.|..#..|.#...|.#.##|#..##",
    "&": ".##..|#..#.|#.#..|.#...|#.#.#|#..#.|.##.#", "<": "...#|..#.|.#..|#...|.#..|..#.|...#",
    ">": "#...|.#..|..#.|...#|..#.|.#..|#...", "@": ".###.|#...#|#.###|#.#.#|#.###|#....|.###.",
    "$": "..#..|.####|#.#..|.###.|..#.#|####.|..#..", "|": "#|#|#|#|#|#|#",
    "♥": ".....|.#.#.|#####|#####|.###.|..#..|.....", "★": ".....|..#..|#####|.###.|.#.#.|#...#|.....",
    "→": ".....|..#..|...#.|#####|...#.|..#..|.....", "←": ".....|..#..|.#...|#####|.#...|..#..|.....",
    "↑": "..#..|.###.|#.#.#|..#..|..#..|..#..|.....", "↓": ".....|..#..|..#..|..#..|#.#.#|.###.|..#..",
}
# accented letters: (base, mark above, mark below)
_ACC = {
    "Ö": ("O", "dots", None), "Ü": ("U", "dots", None), "İ": ("I", "dot", None),
    "Ğ": ("G", "breve", None), "Ç": ("C", None, "cedilla"), "Ş": ("S", None, "cedilla"),
    "Â": ("A", "hat", None), "Î": ("I", "hat", None), "Û": ("U", "hat", None),
    "ö": ("o", "dots", None), "ü": ("u", "dots", None), "ğ": ("g", "breve", None),
    "ç": ("c", None, "cedilla"), "ş": ("s", None, "cedilla"), "ı": ("i", "nodot", None),
    "â": ("a", "hat", None), "î": ("i", "hat", None), "û": ("u", "hat", None),
    "é": ("e", "dot", None), "ä": ("a", "dots", None), "ß": ("B", None, None), "ñ": ("n", "hat", None),
}
_TINY_MAP = str.maketrans("çÇğĞıİöÖşŞüÜ", "CCGGIIOOSSUU")
FONTS = ("normal", "tiny")


def _mark(kind, w):
    def row(cols):
        return "".join("#" if i in cols else "." for i in range(w))
    mid = (w - 1) // 2
    if kind == "dots":
        return [row({1, w - 2} if w >= 4 else {0, w - 1}), "." * w]
    if kind == "dot":
        return [row({mid}), "." * w]
    if kind == "breve":
        return [row({mid - 1, mid + 1}), row({mid})]
    if kind == "hat":
        return [row({mid}), row({mid - 1, mid + 1})]
    if kind == "cedilla":
        return [row({mid}), row({max(0, mid - 1)})]
    return ["." * w, "." * w]


def _cell(ch):
    """Glyph as 11 rows: 2 accent rows, 7 body rows, 2 descender rows."""
    above = below = None
    base = ch
    if ch in _ACC:
        base, above, below = _ACC[ch]
    rows = (_N.get(base) or _N["?"]).split("|")
    w = len(rows[0])
    body, down = rows[:7], rows[7:9] or ["." * w] * 2
    up = ["." * w] * 2
    if above == "nodot":
        body = ["." * w, "." * w] + body[2:]
    elif above:
        m = _mark(above, w)
        if base.islower() and body[0].strip(".") == "" and body[1].strip(".") == "":
            body = m + body[2:]
        elif base == "i":
            body = _mark(above, w)[:1] + body[1:]
        else:
            up = m
    if below:
        down = _mark(below, w)
    return up + body + down


def _line_bitmap(text, font, spacing):
    if font == "tiny":
        cells = [[r.replace("1", "#").replace("0", ".") for r in raster.glyph_rows(c)] for c in text.translate(_TINY_MAP).upper()]
        h = 5
    else:
        cells = [_cell(c) for c in text]
        h = 11
    rows = [""] * h
    for n, cell in enumerate(cells):
        gap = "." * spacing if n else ""
        for i in range(h):
            rows[i] += gap + cell[i]
    return rows


def _width(text, font, spacing, bold):
    r = _line_bitmap(text, font, spacing)
    return len(r[0]) + (1 if bold and text else 0)


def _wrap(text, font, spacing, bold, max_width):
    out = []
    for para in text.split("\n"):
        if not max_width:
            out.append(para)
            continue
        cur = ""
        for word in para.split(" "):
            trial = word if not cur else cur + " " + word
            if cur and _width(trial, font, spacing, bold) > max_width:
                out.append(cur)
                cur = word
            else:
                cur = trial
        out.append(cur)
    return out


def layout(text, *, font="normal", spacing=1, line_spacing=1, max_width=None, bold=False,
           align="left", outline=False, shadow=False):
    """Returns (rows, dx, dy, info). rows use '#' text, 'o' outline, 's' shadow, '.' empty.
    Place the grid at (x + dx, y + dy) where x is the anchor column (left edge, centre or right
    edge according to align) and y is the top of the capital letters of the first line."""
    lines = _wrap(text, font, spacing, bold, max_width)
    top = 0 if font == "tiny" else 2
    pitch = (6 if font == "tiny" else 10) + line_spacing - 1
    bitmaps = []
    for ln in lines:
        rows = _line_bitmap(ln, font, spacing)
        if bold:
            rows = ["".join("#" if (r[i] == "#" or (i > 0 and r[i - 1] == "#")) else "." for i in range(len(r)))
                    for r in (rr + "." for rr in rows)]
        bitmaps.append(rows)
    tw = max((len(b[0]) for b in bitmaps), default=0)
    line_h = len(bitmaps[0]) if bitmaps else 0
    P = 2
    W = tw + 2 * P + 1
    H = line_h + pitch * (len(bitmaps) - 1) + 2 * P + 1
    m = [["."] * W for _ in range(H)]
    for li, b in enumerate(bitmaps):
        lw = len(b[0])
        off = 0 if align == "left" else ((tw - lw) // 2 if align == "center" else tw - lw)
        for j, r in enumerate(b):
            for i, c in enumerate(r):
                if c == "#":
                    m[P + li * pitch + j][P + off + i] = "#"
    if outline:
        ink = [(x, y) for y in range(H) for x in range(W) if m[y][x] == "#"]
        for x, y in ink:
            for dy in (-1, 0, 1):
                for dx in (-1, 0, 1):
                    if 0 <= y + dy < H and 0 <= x + dx < W and m[y + dy][x + dx] == ".":
                        m[y + dy][x + dx] = "o"
    if shadow:
        ink = [(x, y) for y in range(H) for x in range(W) if m[y][x] in "#o"]
        for x, y in ink:
            if y + 1 < H and x + 1 < W and m[y + 1][x + 1] == ".":
                m[y + 1][x + 1] = "s"
    ys = [y for y in range(H) if any(c != "." for c in m[y])]
    xs = [x for x in range(W) if any(m[y][x] != "." for y in range(H))]
    if not ys:
        return [], 0, 0, {"width": 0, "height": 0, "lines": len(lines)}
    x0, x1, y0, y1 = xs[0], xs[-1], ys[0], ys[-1]
    rows = ["".join(m[y][x0:x1 + 1]) for y in range(y0, y1 + 1)]
    anchor = 0 if align == "left" else (tw // 2 if align == "center" else tw - 1)
    dx = (x0 - P) - anchor
    dy = (y0 - P) - top
    return rows, dx, dy, {"width": x1 - x0 + 1, "height": y1 - y0 + 1, "lines": len(lines),
                          "text_width": tw, "line_pitch": pitch}
