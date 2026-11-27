"""Colour parsing, palette presets (read from the local Aseprite install) and ramp generation."""
from __future__ import annotations

import colorsys
import json
import re
from pathlib import Path

NAMED = {
    "black": (0, 0, 0, 255), "white": (255, 255, 255, 255), "red": (255, 0, 0, 255),
    "green": (0, 255, 0, 255), "blue": (0, 0, 255, 255), "yellow": (255, 255, 0, 255),
    "cyan": (0, 255, 255, 255), "magenta": (255, 0, 255, 255), "gray": (128, 128, 128, 255),
    "grey": (128, 128, 128, 255), "transparent": (0, 0, 0, 0), "none": (0, 0, 0, 0),
    "erase": (0, 0, 0, 0),
}
_HEX = re.compile(r"^#?([0-9a-fA-F]{3}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})$")
_PAL = re.compile(r"^(?:pal|palette|index|idx)\s*[:=]?\s*(\d{1,3})$", re.I)

COLOR_HELP = "Colors: '#RRGGBB', '#RRGGBBAA', 'transparent', or 'pal:N' (palette index N)."


class ColorError(ValueError):
    pass


def parse(c, what="color"):
    """Return [r,g,b,a] or {'p': index} (palette reference) for the Lua runtime."""
    if isinstance(c, bool):
        raise ColorError(f"'{what}': {c!r} is not a color. {COLOR_HELP}")
    if isinstance(c, int):
        if 0 <= c <= 255:
            return {"p": c}
        raise ColorError(f"'{what}': palette index {c} out of range 0..255")
    if isinstance(c, (list, tuple)) and len(c) in (3, 4) and all(isinstance(x, (int, float)) for x in c):
        vals = [max(0, min(255, int(round(x)))) for x in c]
        if len(vals) == 3:
            vals.append(255)
        return vals
    if isinstance(c, dict) and "index" in c:
        return parse(c["index"], what)
    if isinstance(c, str):
        s = c.strip()
        low = s.lower()
        if low in NAMED:
            return list(NAMED[low])
        m = _PAL.match(s)
        if m:
            return parse(int(m.group(1)), what)
        m = _HEX.match(s)
        if m:
            h = m.group(1)
            if len(h) == 3:
                h = "".join(ch * 2 for ch in h)
            vals = [int(h[i:i + 2], 16) for i in range(0, len(h), 2)]
            if len(vals) == 3:
                vals.append(255)
            return vals
    raise ColorError(f"'{what}': {c!r} is not a valid color. {COLOR_HELP}")


def parse_rgba(c, what="color"):
    v = parse(c, what)
    if isinstance(v, dict):
        raise ColorError(f"'{what}': a palette index is not allowed here; use '#RRGGBB'")
    return v


def parse_list(lst, what="colors", allow_index=True):
    if isinstance(lst, str):
        lst = [x for x in re.split(r"[\s,;]+", lst.strip()) if x]
    if not isinstance(lst, (list, tuple)) or not lst:
        raise ColorError(f"'{what}' must be a non-empty list of colors. {COLOR_HELP}")
    return [(parse if allow_index else parse_rgba)(c, f"{what}[{i}]") for i, c in enumerate(lst)]


def to_hex(r, g, b, a=255):
    if a == 255:
        return "#%02x%02x%02x" % (r, g, b)
    return "#%02x%02x%02x%02x" % (r, g, b, a)


# ------------------------------------------------------------------ presets
_PRESETS = None


def _parse_gpl(path: Path):
    cols = []
    try:
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            m = re.match(r"^\s*(\d{1,3})\s+(\d{1,3})\s+(\d{1,3})(?:\s+(\d{1,3}))?\b", line)
            if m:
                r, g, b = (min(255, int(m.group(i))) for i in (1, 2, 3))
                cols.append(to_hex(r, g, b))
    except OSError:
        return []
    return cols


def presets(exe: Path | None):
    """Palettes shipped with the local Aseprite install: {name: [hex,...]}."""
    global _PRESETS
    if _PRESETS is not None:
        return _PRESETS
    found = {}
    if exe is not None:
        ext_dir = Path(exe).parent / "data" / "extensions"
        if ext_dir.is_dir():
            for pkg in sorted(ext_dir.glob("*/package.json")):
                try:
                    data = json.loads(pkg.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue
                for item in (data.get("contributes") or {}).get("palettes") or []:
                    pid, rel = item.get("id"), item.get("path")
                    if not isinstance(pid, str) or not isinstance(rel, str):
                        continue
                    f = (pkg.parent / rel).resolve()
                    if f.suffix.lower() == ".gpl" and f.is_file() and pkg.parent.resolve() in f.parents:
                        cols = _parse_gpl(f)
                        if cols:
                            found[pid] = cols
    _PRESETS = found
    return found


def find_preset(name: str, exe):
    ps = presets(exe)
    key = re.sub(r"[^a-z0-9]", "", name.lower())
    for k, v in ps.items():
        if re.sub(r"[^a-z0-9]", "", k.lower()) == key:
            return k, v
    return None, None


# ------------------------------------------------------------------ ramps
def _shift_hue(h, target, amount):
    """Move hue h (0..1) toward target (0..1) by amount (0..1 of a full turn), shortest way."""
    d = ((target - h + 0.5) % 1.0) - 0.5
    if abs(d) < amount:
        return target % 1.0
    return (h + (amount if d > 0 else -amount)) % 1.0


def ramp(base, steps=5, hue_shift=18.0, contrast=1.0):
    """Hue-shifted colour ramp, darkest -> lightest, with the base colour in the middle.

    Shadows drift toward blue/purple and get a bit more saturated; highlights drift toward
    yellow and desaturate. That is what makes pixel-art ramps look lively instead of muddy.
    """
    r, g, b, _ = parse_rgba(base, "base")
    h, s, v = colorsys.rgb_to_hsv(r / 255, g / 255, b / 255)
    steps = max(2, min(12, int(steps)))
    out = []
    mid = (steps - 1) / 2
    for i in range(steps):
        t = (i - mid) / mid if mid else 0.0  # -1 .. 1
        if t < 0:
            k = -t
            nv = v * (1 - 0.68 * k * contrast)
            ns = min(1.0, s + 0.18 * k * (1 - s) + 0.06 * k)
            nh = _shift_hue(h, 250 / 360, hue_shift / 360 * k) if s > 0.04 else h
        else:
            k = t
            nv = v + (1 - v) * 0.85 * k * contrast
            ns = s * (1 - 0.55 * k)
            nh = _shift_hue(h, 55 / 360, hue_shift / 360 * k) if s > 0.04 else h
        nv = max(0.04, min(1.0, nv))
        ns = max(0.0, min(1.0, ns))
        rr, gg, bb = colorsys.hsv_to_rgb(nh, ns, nv)
        out.append(to_hex(int(round(rr * 255)), int(round(gg * 255)), int(round(bb * 255))))
    # drop accidental duplicates while keeping order
    seen, uniq = set(), []
    for c in out:
        if c not in seen:
            seen.add(c)
            uniq.append(c)
    return uniq
