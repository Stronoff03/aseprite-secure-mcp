"""Pure-Python raster helpers: PNG encoding, zoomed previews with grid and rulers,
text-grid read-back, and pixel-art quality analysis. No third-party packages."""
from __future__ import annotations

import math
import struct
import zlib
from array import array
from collections import Counter

BG = (34, 34, 40)
PANEL = (58, 58, 68)
INK = (214, 214, 224)
DIM = (140, 140, 152)
CHK = ((176, 176, 184), (136, 136, 146))


class Frame:
    """RGBA image, 4 bytes per pixel, row-major."""

    __slots__ = ("w", "h", "data")

    def __init__(self, w, h, data):
        if len(data) != w * h * 4:
            raise ValueError(f"render buffer has {len(data)} bytes, expected {w * h * 4}")
        self.w, self.h, self.data = w, h, bytes(data)

    def crop(self, x, y, w, h):
        rows = []
        for j in range(y, y + h):
            s = 4 * (j * self.w + x)
            rows.append(self.data[s:s + 4 * w])
        return Frame(w, h, b"".join(rows))

    def downsample(self, step):
        if step <= 1:
            return self
        nw, nh = (self.w + step - 1) // step, (self.h + step - 1) // step
        out = bytearray()
        for j in range(0, self.h, step):
            base = 4 * j * self.w
            for i in range(0, self.w, step):
                out += self.data[base + 4 * i: base + 4 * i + 4]
        return Frame(nw, nh, bytes(out))

    def u32(self):
        a = array("I")
        if a.itemsize != 4:
            a = array("L")
        a.frombytes(self.data)
        return a  # little-endian: R | G<<8 | B<<16 | A<<24


def read_frame(path, w, h):
    with open(path, "rb") as f:
        return Frame(w, h, f.read())


# ------------------------------------------------------------------ PNG
def png_encode(w, h, rows):
    """rows: iterable of h bytes objects, each w*3 bytes (RGB)."""
    raw = bytearray()
    for r in rows:
        raw.append(0)
        raw += r

    def chunk(tag, data):
        c = struct.pack(">I", len(data)) + tag + data
        return c + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(bytes(raw), 6)) + chunk(b"IEND", b""))


# ------------------------------------------------------------------ font (3x5)
_GLYPHS = {
    "0": "111101101101111", "1": "010110010010111", "2": "111001111100111", "3": "111001111001111",
    "4": "101101111001001", "5": "111100111001111", "6": "111100111101111", "7": "111001001001001",
    "8": "111101111101111", "9": "111101111001111",
    "A": "111101111101101", "B": "110101110101110", "C": "111100100100111", "D": "110101101101110",
    "E": "111100111100111", "F": "111100111100100", "G": "111100101101111", "H": "101101111101101",
    "I": "111010010010111", "J": "001001001101111", "K": "101101110101101", "L": "100100100100111",
    "M": "101111111101101", "N": "110101101101101", "O": "111101101101111", "P": "111101111100100",
    "Q": "111101101111001", "R": "111101110101101", "S": "011100010001110", "T": "111010010010010",
    "U": "101101101101111", "V": "101101101101010", "W": "101101111111101", "X": "101101010101101",
    "Y": "101101010010010", "Z": "111001010100111",
    " ": "000000000000000", "-": "000000111000000", ".": "000000000000010", ":": "000010000010000",
    "!": "010010010000010", "?": "111001010000010", "/": "001001010100100", "+": "000010111010000",
    "#": "101111101111101", "%": "101001010100101", "(": "010100100100010", ")": "010001001001010",
    "=": "000111000111000", "_": "000000000000111", ",": "000000000010100", "'": "010010000000000",
    "<": "001010100010001", ">": "100010001010100", "*": "000101010101000",
}


def glyph_rows(ch):
    g = _GLYPHS.get(ch.upper(), _GLYPHS["?"])
    return [g[i:i + 3] for i in range(0, 15, 3)]


def text_rows(s):
    """Text as 5 strings of '#'/'.' (3x5 font, 1px spacing) for the draw 'text' op."""
    rows = ["", "", "", "", ""]
    for n, ch in enumerate(s):
        g = glyph_rows(ch)
        for i in range(5):
            rows[i] += ("" if n == 0 else ".") + g[i].replace("1", "#").replace("0", ".")
    return rows


# ------------------------------------------------------------------ canvas
class Canvas:
    def __init__(self, w, h, bg=BG):
        self.w, self.h = w, h
        self.rows = [bytearray(bytes(bg) * w) for _ in range(h)]

    def rect(self, x, y, w, h, color):
        x0, y0 = max(0, x), max(0, y)
        x1, y1 = min(self.w, x + w), min(self.h, y + h)
        if x1 <= x0 or y1 <= y0:
            return
        seg = bytes(color) * (x1 - x0)
        for j in range(y0, y1):
            self.rows[j][3 * x0:3 * x1] = seg

    def blit_row(self, x, y, seg):
        if 0 <= y < self.h:
            n = min(len(seg), 3 * (self.w - x))
            if n > 0:
                self.rows[y][3 * x:3 * x + n] = seg[:n]

    def text(self, x, y, s, color=INK, scale=1):
        cx = x
        for ch in str(s):
            for j, row in enumerate(glyph_rows(ch)):
                for i, bit in enumerate(row):
                    if bit == "1":
                        self.rect(cx + i * scale, y + j * scale, scale, scale, color)
            cx += 4 * scale
        return cx

    def png(self):
        return png_encode(self.w, self.h, self.rows)


def text_width(s, scale=1):
    return max(0, len(str(s)) * 4 * scale - scale)


def _gridmix(r, g, b, k):
    t = 0 if (r * 299 + g * 587 + b * 114) > 120000 else 255
    return (int(r + (t - r) * k), int(g + (t - g) * k), int(b + (t - b) * k))


def _blit_sprite(cv, fr, X, Y, scale, bg=None, grid=False, major=8, ox=0, oy=0):
    """Draw frame fr at canvas (X,Y) scaled by `scale` (nearest neighbour)."""
    w, h, d = fr.w, fr.h, fr.data
    cell = 1 if scale >= 8 else max(1, 8 // scale)
    for y in range(h):
        seg = bytearray()
        segline = bytearray() if grid else None
        base = 4 * y * w
        ymaj = grid and major and ((y + oy + 1) % major == 0)
        for x in range(w):
            i = base + 4 * x
            r, g, b, a = d[i], d[i + 1], d[i + 2], d[i + 3]
            if a != 255:
                br, bgc, bb = bg if bg is not None else CHK[((x + ox) // cell + (y + oy) // cell) & 1]
                if a == 0:
                    r, g, b = br, bgc, bb
                else:
                    r = (r * a + br * (255 - a)) // 255
                    g = (g * a + bgc * (255 - a)) // 255
                    b = (b * a + bb * (255 - a)) // 255
            px = bytes((r, g, b))
            if grid:
                xmaj = major and ((x + ox + 1) % major == 0)
                seg += px * (scale - 1) + bytes(_gridmix(r, g, b, 0.55 if xmaj else 0.2))
                segline += bytes(_gridmix(r, g, b, 0.55 if ymaj else 0.2)) * scale
            else:
                seg += px * scale
        for k in range(scale):
            line = segline if (grid and k == scale - 1) else seg
            cv.blit_row(X, Y + y * scale + k, line)


def _label_step(scale, digits):
    need = digits * 4 + 3
    for s in (1, 2, 4, 5, 8, 10, 16, 20, 32, 50, 64, 100, 128, 200, 256):
        if s * scale >= need:
            return s
    return 256


def preview_frame(fr, *, scale=None, grid=True, rulers=True, bg=None, region=None,
                  thumbs=True, max_side=704, major=8, title=None):
    """Zoomed view of one frame with pixel grid, coordinate rulers and real-size thumbnails.
    Returns (png_bytes, info_dict)."""
    ox = oy = 0
    full = fr
    if region:
        ox, oy, rw, rh = region
        fr = fr.crop(ox, oy, rw, rh)
    step = 1
    longest = max(fr.w, fr.h)
    if longest > max_side:
        step = math.ceil(longest / max_side)
        fr = fr.downsample(step)
        grid = False
    if scale is None:
        scale = max(1, min(24, max_side // max(fr.w, fr.h)))
    scale = max(1, min(32, int(scale)))
    while scale > 1 and max(fr.w, fr.h) * scale > 1400:
        scale -= 1
    use_grid = grid and scale >= 4
    fs = 2 if scale >= 10 else 1
    digits = len(str(max(ox + full.w, oy + full.h)))
    ml = (digits * 4 * fs + 4) if rulers else 0
    mt = (5 * fs + 5) if rulers else 0
    head = 11 if title else 0
    sw, sh = fr.w * scale, fr.h * scale

    show_thumbs = thumbs and scale >= 4 and step == 1 and max(fr.w, fr.h) <= 160
    th_h = 0
    th_scales = []
    if show_thumbs:
        th_scales = [1, 2] + ([3] if max(fr.w, fr.h) <= 48 else [])
        th_h = fr.h * th_scales[-1] + 14

    cw = max(ml + sw + 4, 120)
    ch = head + mt + sh + 4 + th_h
    cv = Canvas(cw, ch)
    if title:
        cv.text(3, 3, title, INK, 1)
    X, Y = ml, head + mt
    _blit_sprite(cv, fr, X, Y, scale, bg=bg, grid=use_grid, major=major, ox=ox, oy=oy)

    if rulers:
        st = _label_step(scale, digits) if step == 1 else None
        if st:
            for x in range(fr.w):
                gx = x + ox
                if gx % st == 0:
                    cv.rect(X + x * scale, Y - 2, 1, 2, DIM)
                    cv.text(X + x * scale + 1, head + 1, gx, INK, fs)
            for y in range(fr.h):
                gy = y + oy
                if gy % st == 0:
                    cv.rect(X - 2, Y + y * scale, 2, 1, DIM)
                    cv.text(1, Y + y * scale + 1, gy, INK, fs)

    if show_thumbs:
        ty = Y + sh + 4
        cv.rect(0, ty, cw, th_h, PANEL)
        tx = 4
        for s in th_scales:
            cv.text(tx, ty + 2, f"{s}X", DIM, 1)
            if tx + fr.w * s + 4 <= cw:
                _blit_sprite(cv, fr, tx, ty + 10, s, bg=PANEL)
            tx += fr.w * s + 10

    info = {"scale": scale, "image_size": [cw, ch]}
    if step > 1:
        info["downsampled_by"] = step
        info["note"] = "Image is larger than the preview limit so it was downsampled; pass 'region' to zoom into an area at full detail."
    return cv.png(), info


def preview_sheet(frames, labels, *, bg=None, max_width=1040):
    """All frames side by side (contact sheet) for judging animation."""
    n = len(frames)
    w, h = frames[0].w, frames[0].h
    pad, lab = 6, 9
    scale = max(1, min(8, (max_width // min(n, 8) - pad) // max(1, w)))
    while scale > 1 and h * scale > 420:
        scale -= 1
    cols = max(1, min(n, (max_width - pad) // (w * scale + pad)))
    rows = math.ceil(n / cols)
    cw = pad + cols * (w * scale + pad)
    ch = pad + rows * (h * scale + lab + pad)
    cv = Canvas(cw, ch)
    for i, fr in enumerate(frames):
        cx = pad + (i % cols) * (w * scale + pad)
        cy = pad + (i // cols) * (h * scale + lab + pad)
        cv.text(cx, cy, labels[i], INK, 1)
        _blit_sprite(cv, fr, cx, cy + lab, scale, bg=bg)
    return cv.png(), {"scale": scale, "columns": cols, "image_size": [cw, ch]}


def preview_tiled(fr, *, bg=None, reps=3, max_side=720):
    """The frame repeated reps x reps, to check that a tile repeats seamlessly."""
    scale = max(1, min(12, max_side // (max(fr.w, fr.h) * reps)))
    cw, ch = fr.w * scale * reps, fr.h * scale * reps
    cv = Canvas(cw, ch)
    for j in range(reps):
        for i in range(reps):
            _blit_sprite(cv, fr, i * fr.w * scale, j * fr.h * scale, scale, bg=bg)
    return cv.png(), {"scale": scale, "image_size": [cw, ch]}


def diff_stats(a, b):
    """(count, bbox) of pixels that differ between two same-sized frames, else None."""
    if a.w != b.w or a.h != b.h:
        return None
    x0, y0, x1, y1, n = a.w, a.h, -1, -1, 0
    for i, (u, v) in enumerate(zip(a.u32(), b.u32())):
        if u != v and ((u >> 24) or (v >> 24)):
            n += 1
            x, y = i % a.w, i // a.w
            x0, y0, x1, y1 = min(x0, x), min(y0, y), max(x1, x), max(y1, y)
    return n, ([x0, y0, x1 - x0 + 1, y1 - y0 + 1] if n else None)


def preview_pair(a, b, la="BEFORE", lb="AFTER", bg=None, max_width=1040):
    """Two frames side by side; when they have the same size the changed area is boxed on the right one."""
    scale = max(1, min(16, (max_width // 2 - 12) // max(a.w, b.w), 560 // max(a.h, b.h)))
    pad, lab = 6, 9
    cw = pad * 3 + (a.w + b.w) * scale
    ch = pad * 2 + lab + max(a.h, b.h) * scale
    cv = Canvas(cw, ch)
    cv.text(pad, pad, la)
    _blit_sprite(cv, a, pad, pad + lab, scale, bg=bg, grid=scale >= 6)
    x2 = pad * 2 + a.w * scale
    cv.text(x2, pad, lb)
    _blit_sprite(cv, b, x2, pad + lab, scale, bg=bg, grid=scale >= 6)
    info = {"scale": scale, "image_size": [cw, ch]}
    st = diff_stats(a, b)
    if st:
        info["pixels_different"] = st[0]
        if st[1]:
            info["changed_bbox"] = st[1]
            bx, by, bw, bh = st[1]
            X, Y, Wp, Hp = x2 + bx * scale, pad + lab + by * scale, bw * scale, bh * scale
            m = (255, 0, 255)
            cv.rect(X - 1, Y - 1, Wp + 2, 1, m)
            cv.rect(X - 1, Y + Hp, Wp + 2, 1, m)
            cv.rect(X - 1, Y - 1, 1, Hp + 2, m)
            cv.rect(X + Wp, Y - 1, 1, Hp + 2, m)
    return cv.png(), info


def onion_frame(prev, cur):
    """cur with the previous frame showing through as a red ghost where cur is empty."""
    out = bytearray(cur.data)
    pd = prev.data
    for i in range(0, len(out), 4):
        if out[i + 3] == 0 and pd[i + 3]:
            out[i] = (pd[i] + 255) // 2
            out[i + 1] = pd[i + 1] // 2
            out[i + 2] = pd[i + 2] // 2
            out[i + 3] = 120
    return Frame(cur.w, cur.h, bytes(out))


def preview_set(frames, labels, bg=None, max_width=1040):
    """Several sprites at ONE scale on one backdrop, bottoms aligned - for judging a set together."""
    n = len(frames)
    pad, lab = 8, 8
    maxh = max(f.h for f in frames)
    totw = sum(f.w for f in frames)
    scale = max(1, min(8, (max_width - pad * (n + 1)) // max(1, totw), 420 // maxh))
    back = bg or PANEL
    cw = pad + sum(f.w * scale + pad for f in frames)
    ch = pad + lab + maxh * scale + pad
    cv = Canvas(cw, ch, back)
    x = pad
    for f, name in zip(frames, labels):
        cv.text(x, pad - 2, name[:max(1, (f.w * scale) // 4)], INK if sum(back) < 380 else (30, 30, 36), 1)
        _blit_sprite(cv, f, x, pad + lab + (maxh - f.h) * scale, scale, bg=back)
        x += f.w * scale + pad
    return cv.png(), {"scale": scale, "image_size": [cw, ch]}


# ------------------------------------------------------------------ text grid
_POOL = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789@$%&*+=?~^"


def _hex32(v):
    r, g, b, a = v & 255, (v >> 8) & 255, (v >> 16) & 255, (v >> 24) & 255
    if a == 255:
        return "#%02x%02x%02x" % (r, g, b)
    return "#%02x%02x%02x%02x" % (r, g, b, a)


def text_grid(fr, ox=0, oy=0):
    """Returns (text, legend) where legend maps char -> hex and '.' is transparent."""
    px = fr.u32()
    counts = Counter(v for v in px if (v >> 24) != 0)
    if len(counts) > len(_POOL):
        raise ValueError(
            f"this region uses {len(counts)} colors, more than the {len(_POOL)} a text grid can label. "
            "Read a smaller region, or reduce colors first (aseprite_palette reduce_colors)."
        )
    chars = {}
    legend = {}
    for i, (v, _n) in enumerate(counts.most_common()):
        chars[v] = _POOL[i]
        legend[_POOL[i]] = _hex32(v)
    w, h = fr.w, fr.h
    lw = len(str(oy + h - 1))
    lines = []
    if w > 1:
        tens = "".join(str(((x + ox) // 10) % 10) if (x + ox) % 10 == 0 else " " for x in range(w))
        lines.append(" " * (lw + 1) + tens)
    lines.append(" " * (lw + 1) + "".join(str((x + ox) % 10) for x in range(w)))
    for y in range(h):
        row = px[y * w:(y + 1) * w]
        lines.append(str(y + oy).rjust(lw) + " " + "".join("." if (v >> 24) == 0 else chars[v] for v in row))
    return "\n".join(lines), legend, {c: counts[v] for v, c in chars.items()}


# ------------------------------------------------------------------ analysis
def _lum(v):
    return ((v & 255) * 299 + ((v >> 8) & 255) * 587 + ((v >> 16) & 255) * 114) // 1000


def _bbox(px, w, h):
    x0, y0, x1, y1 = w, h, -1, -1
    for y in range(h):
        row = px[y * w:(y + 1) * w]
        if any((v >> 24) for v in row):
            if y < y0:
                y0 = y
            y1 = y
            for x in range(w):
                if row[x] >> 24:
                    if x < x0:
                        x0 = x
                    break
            for x in range(w - 1, -1, -1):
                if row[x] >> 24:
                    if x > x1:
                        x1 = x
                    break
    if x1 < 0:
        return None
    return [x0, y0, x1 - x0 + 1, y1 - y0 + 1]


def _depth_map(px, w, h, cap=6):
    """4-neighbour distance from transparency / the canvas edge (1 = touches outside, 255 = deeper than cap)."""
    n = w * h
    d = bytearray(b"\xff" * n)
    frontier = []
    for y in range(h):
        for x in range(w):
            i = y * w + x
            if (px[i] >> 24) == 0:
                d[i] = 0
            elif (x == 0 or y == 0 or x == w - 1 or y == h - 1 or (px[i - 1] >> 24) == 0
                  or (px[i + 1] >> 24) == 0 or (px[i - w] >> 24) == 0 or (px[i + w] >> 24) == 0):
                d[i] = 1
                frontier.append(i)
    lvl = 1
    while frontier and lvl < cap:
        nxt = []
        for i in frontier:
            x = i % w
            for j in (i - 1 if x > 0 else -1, i + 1 if x < w - 1 else -1, i - w, i + w):
                if 0 <= j < n and d[j] == 255:
                    d[j] = lvl + 1
                    nxt.append(j)
        frontier = nxt
        lvl += 1
    return d


def _orphans(px, w, h, bbox):
    out = []
    bx, by, bw, bh = bbox
    for y in range(by, by + bh):
        base = y * w
        for x in range(bx, bx + bw):
            v = px[base + x]
            if (v >> 24) == 0:
                continue
            same = False
            for dy in (-1, 0, 1):
                yy = y + dy
                if yy < 0 or yy >= h:
                    continue
                for dx in (-1, 0, 1):
                    if (dx or dy) and 0 <= x + dx < w and px[yy * w + x + dx] == v:
                        same = True
                        break
                if same:
                    break
            if not same:
                out.append([x, y])
    return out


def _doubles(px, w, h):
    """L-shaped corners on 1px-wide lines ('doubles'): the extra pixel that makes curves look jagged."""
    def at(xx, yy):
        return px[yy * w + xx] if 0 <= xx < w and 0 <= yy < h else 0

    out = []
    for y in range(h):
        for x in range(w):
            c = px[y * w + x]
            if (c >> 24) == 0:
                continue
            nb = (at(x - 1, y) == c, at(x + 1, y) == c, at(x, y - 1) == c, at(x, y + 1) == c)
            if nb[0] + nb[1] + nb[2] + nb[3] != 2:
                continue
            for dx, hi in ((-1, nb[0]), (1, nb[1])):
                for dy, vi in ((-1, nb[2]), (1, nb[3])):
                    if hi and vi and at(x + dx, y + dy) != c:
                        rh, xx = 1, x + dx
                        while at(xx, y) == c:
                            rh += 1
                            xx += dx
                        rv, yy = 1, y + dy
                        while at(x, yy) == c:
                            rv += 1
                            yy += dy
                        if min(rh, rv) == 2:
                            out.append([x, y])
    return out


def _components(px, w, h):
    """8-connected opaque regions as (pixel_count, [x,y,w,h])."""
    seen = bytearray(w * h)
    out = []
    for i in range(w * h):
        if (px[i] >> 24) and not seen[i]:
            stack = [i]
            seen[i] = 1
            n, x0, y0, x1, y1 = 0, w, h, -1, -1
            while stack:
                k = stack.pop()
                n += 1
                x, y = k % w, k // w
                x0, y0, x1, y1 = min(x0, x), min(y0, y), max(x1, x), max(y1, y)
                for dy in (-1, 0, 1):
                    yy = y + dy
                    if 0 <= yy < h:
                        for dx in (-1, 0, 1):
                            xx = x + dx
                            if 0 <= xx < w:
                                j = yy * w + xx
                                if (px[j] >> 24) and not seen[j]:
                                    seen[j] = 1
                                    stack.append(j)
            out.append((n, [x0, y0, x1 - x0 + 1, y1 - y0 + 1]))
    return out


def _banding(px, w, h, skip):
    """Longest 1px-wide colour strip squeezed between two other colours (classic banding)."""
    best, where = 0, None
    for orient in (0, 1):
        L, M = (h, w) if orient == 0 else (w, h)
        prev = {}
        for b in range(L):
            cur = {}
            for a in range(1, M - 1):
                if orient == 0:
                    A, Cc, B = px[b * w + a], px[b * w + a - 1], px[b * w + a + 1]
                else:
                    A, Cc, B = px[a * w + b], px[(a - 1) * w + b], px[(a + 1) * w + b]
                if (A >> 24) and (Cc >> 24) and (B >> 24) and A != Cc and A != B and B != Cc \
                        and A not in skip and B not in skip and Cc not in skip:
                    t = (Cc, A, B)
                    n = 1 + max(prev.get((a - 1, t), 0), prev.get((a, t), 0), prev.get((a + 1, t), 0))
                    cur[(a, t)] = n
                    if n > best:
                        best, where = n, ([a, b] if orient == 0 else [b, a])
            prev = cur
    return best, where


def _shape_checks(px, w, h, opaque, add, summary, max_items):
    d = _depth_map(px, w, h)
    n = w * h
    edge_cols = Counter(px[i] for i in range(n) if d[i] == 1)
    if not edge_cols:
        return
    oc, ocn = edge_cols.most_common(1)[0]
    has_outline = ocn >= 0.6 * sum(edge_cols.values()) and _lum(oc) < 90
    summary["outline"] = _hex32(oc) if has_outline else None
    rim = 2 if has_outline else 1
    tl, br, deep = [], [], []
    for y in range(1, h - 1):
        for x in range(1, w - 1):
            i = y * w + x
            di = d[i]
            if di == rim and not (has_outline and px[i] == oc):
                a = d[i - 1] < di or d[i - w] < di
                b = d[i + 1] < di or d[i + w] < di
                if a and not b:
                    tl.append(_lum(px[i]))
                elif b and not a:
                    br.append(_lum(px[i]))
            elif di >= rim + 2:
                deep.append(_lum(px[i]))
    if len(tl) >= 6 and len(br) >= 6:
        mt, mb = sum(tl) / len(tl), sum(br) / len(br)
        if abs(mt - mb) >= 10:
            summary["light_from"] = "top_left" if mt > mb else "bottom_right"
        elif len(deep) >= 12:
            md = sum(deep) / len(deep)
            rimm = (mt + mb) / 2
            if abs(md - rimm) >= 14:
                add("warning", "pillow_shading",
                    f"the rim is {'darker' if rimm < md else 'lighter'} than the centre equally on all sides, so the shading follows the outline instead of a light direction.",
                    "Pick a light direction: lighten the side facing it and darken the opposite side (draw op edge_light with side=top_left for highlights and side=bottom_right for shadows; see aseprite_guide topic='shading').")
            elif opaque >= 150 and abs(md - rimm) < 5:
                add("info", "flat_shading", "larger shapes show no light/shadow difference between their lit and unlit sides.",
                    "Add one highlight and one shadow tone per material (aseprite_guide topic='shading').")
    if n <= 65536:
        dbl = [q for q in _doubles(px, w, h) if px[q[1] * w + q[0]] == oc] if has_outline else []
        summary["outline_doubles"] = len(dbl)
        comps = _components(px, w, h)
        summary["separate_pieces"] = len(comps)
        if len(comps) > 1:
            comps.sort(key=lambda c: -c[0])
            small = [c[1] for c in comps[1:] if c[0] <= max(3, opaque * 0.03)]
            if small:
                add("info", "detached_pieces",
                    f"{len(small)} small piece(s) float apart from the main shape (bounding boxes x,y,w,h: {small[:max_items]}).",
                    "Intended for sparks/dust; otherwise connect them to the body or erase them (draw op clear with that region).")
        if dbl:
            add("info", "outline_doubles",
                f"{len(dbl)} L-shaped corner pixel(s) on the outline ('doubles'). A chunky outline is a valid style; on curves and diagonals they read as jagged.",
                "On curves and diagonals remove the corner pixel so the line steps diagonally; real right-angle corners are fine.",
                at=dbl[:max_items])
        blen, bat = _banding(px, w, h, {oc} if has_outline else set())
        if blen >= 6:
            add("info", "banding", f"a 1px-wide colour band runs parallel to its neighbours for {blen} px (near {bat}).",
                "Bands that hug each other flatten the form: widen the band, break it up, or vary its edge.")



def analyze(frames, frame_numbers, palette=None, max_issue_items=10, translucent_layers=None):
    """Pixel-art lint. frames: list[Frame]; palette: list of hex strings or None."""
    issues = []

    def add(sev, code, msg, fix=None, **extra):
        it = {"severity": sev, "code": code, "message": msg}
        if fix:
            it["fix"] = fix
        it.update(extra)
        issues.append(it)

    w, h = frames[0].w, frames[0].h
    total_counts = Counter()
    per_frame = []
    semi = 0
    for fr in frames:
        px = fr.u32()
        cnt = Counter(px)
        opaque = Counter()
        for v, n in cnt.items():
            a = v >> 24
            if a == 255:
                opaque[v] += n
            elif a != 0:
                semi += n
                opaque[v] += n
        total_counts.update(opaque)
        per_frame.append({"px": px, "opaque": sum(opaque.values()), "bbox": _bbox(px, w, h)})

    colors = [v for v, _ in total_counts.most_common()]
    n_colors = len(colors)
    summary = {
        "canvas": [w, h],
        "frames_analyzed": frame_numbers,
        "color_count": n_colors,
        "colors": [{"hex": _hex32(v), "pixels": n} for v, n in total_counts.most_common(24)],
    }

    first = per_frame[0]
    if first["bbox"]:
        bx, by, bw, bh = first["bbox"]
        summary["content_bbox"] = first["bbox"]
        summary["margins"] = {"left": bx, "top": by, "right": w - bx - bw, "bottom": h - by - bh}
        summary["coverage_pct"] = round(100 * first["opaque"] / (w * h), 1)

    empties = [frame_numbers[i] for i, pf in enumerate(per_frame) if pf["bbox"] is None]
    if empties:
        add("warning", "empty_frame", f"frame(s) {empties} are completely empty.",
            "Draw on them, copy another frame (aseprite_frame action=copy) or delete them.")
    if len(empties) == len(frames):
        return {"summary": summary, "issues": issues}

    if semi and translucent_layers:
        add("info", "semi_transparent", f"{semi} pixel(s) appear semi-transparent, most likely because layer(s) {translucent_layers} have opacity below 255.",
            "Fine for shadows/glows. If unintended: aseprite_layer action=set opacity=255.")
    elif semi:
        add("warning", "semi_transparent", f"{semi} pixel(s) are semi-transparent (alpha between 1 and 254).",
            "Crisp pixel art uses fully opaque pixels. Redraw them with opaque colors, or run aseprite_palette action=snap_to_palette.")

    limit = 32 if max(w, h) <= 128 else 64
    if n_colors > limit:
        add("warning", "too_many_colors", f"{n_colors} colors are used; pixel art this size usually reads best with <= {limit} (often 8-16).",
            "Merge similar colors with draw op replace_color, or run aseprite_palette action=reduce_colors.")

    if 1 < n_colors <= 160:
        pairs = []
        for i in range(n_colors):
            a = colors[i]
            for j in range(i + 1, n_colors):
                b = colors[j]
                if (abs((a & 255) - (b & 255)) <= 9 and abs(((a >> 8) & 255) - ((b >> 8) & 255)) <= 9
                        and abs(((a >> 16) & 255) - ((b >> 16) & 255)) <= 9):
                    pairs.append([_hex32(a), _hex32(b)])
        if pairs:
            add("warning", "near_duplicate_colors",
                f"{len(pairs)} pair(s) of colors are almost identical and waste palette slots.",
                "Unify each pair with draw op replace_color (from -> to).", pairs=pairs[:max_issue_items])

    if palette:
        pal = set()
        for hx in palette:
            s = hx.lstrip("#")
            if len(s) >= 6:
                pal.add(s[:6].lower())
        off = [_hex32(v) for v in colors if ("%02x%02x%02x" % (v & 255, (v >> 8) & 255, (v >> 16) & 255)) not in pal]
        summary["off_palette_colors"] = len(off)
        if off and len(pal) >= 2:
            add("info", "off_palette", f"{len(off)} used color(s) are not in the sprite palette: {', '.join(off[:8])}{' ...' if len(off) > 8 else ''}",
                "If you are working to a fixed palette run aseprite_palette action=snap_to_palette; otherwise action=from_sprite syncs the palette to the art.")

    lums = [_lum(v) for v in colors]
    if lums:
        rng = max(lums) - min(lums)
        summary["value_range"] = rng
        if n_colors >= 3 and rng < 70:
            add("info", "low_contrast", f"the darkest and lightest colors differ by only {rng}/255 in brightness, so forms may look flat.",
                "Push shadows darker and highlights lighter (aseprite_palette action=generate_ramp gives a well-spread ramp).")

    # orphan pixels + edge contact on the first analysed frame
    px = first["px"]
    if w * h <= 300000 and first["bbox"]:
        bx, by, bw, bh = first["bbox"]
        orphans = _orphans(px, w, h, first["bbox"])
        summary["orphan_pixels"] = len(orphans)
        if orphans:
            many = len(orphans) > max(8, first["opaque"] // 25)
            add("warning" if many else "info", "orphan_pixels",
                f"{len(orphans)} single pixel(s) have no neighbour of the same color (frame {frame_numbers[0]}). "
                "A few are fine (eye glints, sparkles); many read as noise.",
                "Remove stray ones or grow them into 2+ pixel clusters.", at=orphans[:max_issue_items])
        touching = [s for s, t in (("left", bx == 0), ("top", by == 0), ("right", bx + bw == w), ("bottom", by + bh == h)) if t]
        if touching and first["opaque"] < w * h * 0.9:
            add("info", "touches_edge", f"artwork touches the canvas edge(s): {', '.join(touching)}.",
                "Fine for tiles/backgrounds. For a sprite, leave >= 1px margin so outlines are not cut off (draw op shift, or aseprite_transform resize_canvas).")
        if first["opaque"] < w * h * 0.12 and (bw < w * 0.5 and bh < h * 0.5):
            add("info", "small_content", f"the artwork only occupies {bw}x{bh} of the {w}x{h} canvas.",
                "Use more of the canvas for detail, or aseprite_transform action=trim to fit the canvas to the art.")

    if w * h <= 65536 and first["bbox"]:
        _shape_checks(px, w, h, first["opaque"], add, summary, max_issue_items)

    if len(frames) > 1 and w * h * len(frames) <= 1200000:
        per = {}
        for i, pf in enumerate(per_frame[1:], 1):
            if pf["bbox"]:
                per[str(frame_numbers[i])] = len(_orphans(pf["px"], w, h, pf["bbox"]))
        base_n = summary.get("orphan_pixels", 0)
        worse = {k: v for k, v in per.items() if v > base_n + 2}
        if worse:
            add("info", "orphans_in_frames", f"some frames have more stray single pixels than frame {frame_numbers[0]}: {worse} (frame: count).",
                "Check those frames with aseprite_preview / aseprite_read_pixels and clean up leftovers from editing.")

    if len(frames) > 1:
        same = []
        for i in range(1, len(frames)):
            if frames[i].data == frames[i - 1].data:
                same.append([frame_numbers[i - 1], frame_numbers[i]])
        if same:
            add("info", "identical_frames", f"consecutive frames are identical: {same[:max_issue_items]}.",
                "Intentional holds are better done with a longer duration (aseprite_frame set_duration); otherwise change the pose.")
        bottoms = [pf["bbox"][1] + pf["bbox"][3] for pf in per_frame if pf["bbox"]]
        if bottoms and max(bottoms) - min(bottoms) > 0:
            summary["baseline_range"] = [min(bottoms), max(bottoms)]
            add("info", "baseline_moves", f"the lowest pixel row of the art moves between y={min(bottoms) - 1} and y={max(bottoms) - 1} across frames.",
                "Expected for jumps; for idle/walk cycles keep the feet on one baseline so the sprite does not jitter.")
        summary["frame_bboxes"] = {str(frame_numbers[i]): pf["bbox"] for i, pf in enumerate(per_frame)}

    return {"summary": summary, "issues": issues}


def brief_lint(result):
    """One-line-per-issue digest appended to draw results."""
    return [f"[{it['severity']}] {it['code']}: {it['message']}" + (f" At {it['at'][:6]}." if it.get("at") else "")
            + (f" Fix: {it['fix']}" if it.get("fix") else "")
            for it in result["issues"] if it["severity"] != "info" or it["code"] in ("touches_edge", "detached_pieces")]
