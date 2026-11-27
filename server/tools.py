"""Tool schemas and handlers for the Aseprite MCP server."""
from __future__ import annotations

import base64
import json
import os
import shutil
import subprocess
import time
from pathlib import Path

import colors as C
import font as F
import guide
import live
import pathjail as J
import raster as R
from runner import AsepriteError, Job, find_exe, version

SERVER_VERSION = "1.4.0"
MAX_SIDE = 2048
HISTORY_KEEP = 40
REQ = object()


class ToolError(Exception):
    pass


# ============================================================ small helpers
def _txt(obj):
    if isinstance(obj, str):
        return {"type": "text", "text": obj}
    return {"type": "text", "text": json.dumps(obj, ensure_ascii=False, separators=(",", ":"))}


def _img(png):
    return {"type": "image", "data": base64.b64encode(png).decode("ascii"), "mimeType": "image/png"}


def _lst(x):
    return x if isinstance(x, list) else []


def _int(a, k, default=REQ, lo=None, hi=None):
    v = a.get(k)
    if v is None:
        if default is REQ:
            raise ToolError(f"missing required parameter '{k}'")
        return default
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        if isinstance(v, str) and v.strip().lstrip("-").isdigit():
            v = int(v.strip())
        else:
            raise ToolError(f"'{k}' must be an integer, got {v!r}")
    v = int(round(v))
    if lo is not None and v < lo:
        raise ToolError(f"'{k}' must be >= {lo}, got {v}")
    if hi is not None and v > hi:
        raise ToolError(f"'{k}' must be <= {hi}, got {v}")
    return v


def _num(a, k, default=REQ, lo=None, hi=None):
    v = a.get(k)
    if v is None:
        if default is REQ:
            raise ToolError(f"missing required parameter '{k}'")
        return default
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise ToolError(f"'{k}' must be a number, got {v!r}")
    if lo is not None and v < lo or hi is not None and v > hi:
        raise ToolError(f"'{k}' must be between {lo} and {hi}, got {v}")
    return v


def _bool(a, k, default=None):
    v = a.get(k)
    if v is None:
        return default
    if isinstance(v, bool):
        return v
    if isinstance(v, str) and v.lower() in ("true", "false"):
        return v.lower() == "true"
    raise ToolError(f"'{k}' must be true or false, got {v!r}")


def _str(a, k, default=REQ, maxlen=200):
    v = a.get(k)
    if v is None or v == "":
        if default is REQ:
            raise ToolError(f"missing required parameter '{k}'")
        return default
    if not isinstance(v, str):
        raise ToolError(f"'{k}' must be a string, got {v!r}")
    if len(v) > maxlen:
        raise ToolError(f"'{k}' is too long (max {maxlen} characters)")
    return v


def _enum(a, k, choices, default=REQ):
    v = a.get(k)
    if v is None:
        if default is REQ:
            raise ToolError(f"missing required parameter '{k}'. Options: {', '.join(choices)}")
        return default
    if not isinstance(v, str) or v.lower() not in choices:
        raise ToolError(f"'{k}' must be one of: {', '.join(choices)} (got {v!r})")
    return v.lower()


def _int_list(a, k, default=None, lo=None, n=None):
    v = a.get(k)
    if v is None:
        return default
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        v = [v]
    if not isinstance(v, (list, tuple)) or not all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in v):
        raise ToolError(f"'{k}' must be a list of integers, got {v!r}")
    out = [int(round(x)) for x in v]
    if n is not None and len(out) != n:
        raise ToolError(f"'{k}' must have exactly {n} numbers, got {len(out)}")
    if lo is not None and any(x < lo for x in out):
        raise ToolError(f"every value in '{k}' must be >= {lo}")
    return out


def _str_list(a, k, default=None):
    v = a.get(k)
    if v is None:
        return default
    if isinstance(v, str):
        v = [v]
    if not isinstance(v, (list, tuple)) or not all(isinstance(x, str) and x for x in v):
        raise ToolError(f"'{k}' must be a list of strings, got {v!r}")
    return list(v)


def _color(v, what):
    try:
        return C.parse(v, what)
    except C.ColorError as e:
        raise ToolError(str(e))


def _colors(v, what, allow_index=True):
    try:
        return C.parse_list(v, what, allow_index)
    except C.ColorError as e:
        raise ToolError(str(e))


def _path(a, key="path", *, exts=J.OPENABLE_EXTS, must_exist=True):
    try:
        return J.resolve(a.get(key), exts=exts, must_exist=must_exist, what=key)
    except J.JailError as e:
        raise ToolError(str(e))


def _frames_arg(a):
    if _bool(a, "all_frames"):
        return "all"
    fl = _int_list(a, "frames", lo=1)
    if fl:
        return fl
    return [_int(a, "frame", 1, lo=1)]


def _bg(a):
    v = a.get("background")
    if v is None or (isinstance(v, str) and v.lower() == "checker"):
        return None
    c = _color(v, "background")
    if isinstance(c, dict):
        raise ToolError("'background' must be 'checker' or a '#RRGGBB' color")
    return tuple(c[:3])


def _one_frame(p: Path):
    return p.suffix.lower() not in (J.SPRITE_EXTS | {".gif"})


# ============================================================ undo history
def _hist_dir(p: Path) -> Path:
    key = J.rel(p).replace("/", "__")
    return J.workspace() / J.INTERNAL_DIR / "history" / key


def _snapshots(p: Path):
    d = _hist_dir(p)
    if not d.is_dir():
        return []
    return sorted(f for f in d.iterdir() if f.is_file() and f.stem.isdigit())


def _snapshot(p: Path):
    if not p.is_file():
        return None
    d = _hist_dir(p)
    d.mkdir(parents=True, exist_ok=True)
    snaps = _snapshots(p)
    n = (int(snaps[-1].stem) + 1) if snaps else 1
    dst = d / f"{n:06d}{p.suffix.lower()}"
    shutil.copy2(p, dst)
    for old in snaps[:max(0, len(snaps) + 1 - HISTORY_KEEP)]:
        try:
            old.unlink()
        except OSError:
            pass
    return dst


def _drop(snap):
    if snap:
        try:
            Path(snap).unlink()
        except OSError:
            pass


# ============================================================ job execution
class Run:
    def __init__(self, res, job, idx):
        self.res = res
        self.steps = res["steps"]
        self.warnings = list(_lst(res.get("warnings")))
        self.idx = idx
        self.info = self._step("info")
        self.frames = self._read(job, "render", "f")
        self.before = self._read(job, "before", "b")

    def _read(self, job, kind, prefix):
        out = []
        rs = self._step(kind)
        if rs:
            for n in _lst(rs.get("frames")):
                out.append((n, R.read_frame(job.tmp(f"{prefix}{n}.rgba"), rs["width"], rs["height"])))
        return out

    def _step(self, kind):
        i = self.idx.get(kind)
        if i is None or i >= len(self.steps):
            return None
        s = self.steps[i]
        return s if isinstance(s, dict) else {}

    def step(self, i):
        s = self.steps[i] if i < len(self.steps) else {}
        return s if isinstance(s, dict) else {}


def execute(p: Path, steps, *, mutate, render=None, create=False, save_to=None, timeout=120.0, before=None):
    """Open p (unless create), run steps, optionally save, then info + render. Returns Run."""
    job = Job()
    snap = None
    try:
        if not create:
            job.add("open", path=str(p), one_frame=_one_frame(p))
        idx = {}
        if before is not None:
            idx["before"] = job.add("render", frames=before.get("frames", [1]), prefix=job.tmp("b"))
        for kind, kw in steps:
            job.add(kind, **kw)
        target = save_to or p
        if mutate:
            job.add("save", path=str(target))
        idx["info"] = job.add("info")
        if render is not None:
            idx["render"] = job.add("render", frames=render.get("frames", [1]),
                                    layers=render.get("layers"), prefix=job.tmp("f"))
        if mutate:
            target.parent.mkdir(parents=True, exist_ok=True)
            snap = _snapshot(target)
        try:
            res = job.run(timeout=timeout)
        except AsepriteError as e:
            _drop(snap)
            raise ToolError(str(e))
        run = Run(res, job, idx)
        if mutate:
            live.signal(target)
        run.first_user_step = (0 if create else 1) + (1 if before is not None else 0)
        return run
    finally:
        job.cleanup()


def _translucent(info):
    return [l.get("name") for l in _lst((info or {}).get("layers"))
            if l.get("kind") != "group" and l.get("visible") and (l.get("opacity") or 255) < 255]


def _info_public(info, palette=True):
    if not info:
        return {}
    out = {
        "size": [info.get("width"), info.get("height")],
        "color_mode": info.get("color_mode"),
        "frame_count": info.get("frame_count"),
        "frame_durations_ms": _lst(info.get("frames")),
        "layers_bottom_to_top": [],
        "tags": _lst(info.get("tags")),
    }
    for l in _lst(info.get("layers")):
        item = {"name": l.get("name"), "kind": l.get("kind"), "visible": l.get("visible")}
        if l.get("kind") != "group":
            item["opacity"] = l.get("opacity")
            if l.get("blend_mode") not in (None, "normal"):
                item["blend_mode"] = l.get("blend_mode")
            item["frames_with_content"] = _lst(l.get("cel_frames"))
        out["layers_bottom_to_top"].append(item)
    if _lst(info.get("slices")):
        out["slices"] = info["slices"]
    if palette:
        pal = _lst(info.get("palette"))
        out["palette_size"] = info.get("palette_size", len(pal))
        out["palette"] = pal[:64]
        if len(pal) > 64:
            out["palette_note"] = f"showing first 64 of {len(pal)} colors"
    if info.get("transparent_index") is not None:
        out["transparent_index"] = info["transparent_index"]
    return out


def _preview_content(run, *, scale=None, region=None, grid=True, bg=None, title=None):
    if not run.frames:
        return None, None
    n, fr = run.frames[0]
    if region:
        x, y, w, h = region
        if x < 0 or y < 0 or w < 1 or h < 1 or x + w > fr.w or y + h > fr.h:
            raise ToolError(f"region {region} does not fit inside the {fr.w}x{fr.h} canvas")
    png, pinfo = R.preview_frame(fr, scale=scale, region=region, grid=grid, bg=bg, title=title)
    pinfo["frame"] = n
    pinfo["legend"] = "zoomed view; rulers show pixel coordinates; thin lines = pixel grid, strong lines every 8 px; bottom strip = real size (1X) and 2X."
    return png, pinfo


# ============================================================ draw op normalisation
class Op:
    def __init__(self, d, i):
        if not isinstance(d, dict):
            raise ToolError(f"ops[{i}] must be an object like {{\"op\":\"rect\",...}}")
        self.d, self.i = d, i
        self.name = d.get("op")
        self.used = {"op"}

    def err(self, msg):
        raise ToolError(f"ops[{self.i}] ({self.name}): {msg}")

    def _get(self, k, default):
        self.used.add(k)
        v = self.d.get(k)
        if v is None:
            if default is REQ:
                self.err(f"missing required field '{k}'")
            return None
        return v

    def int(self, k, default=REQ, lo=None, hi=None):
        v = self._get(k, default)
        if v is None:
            return default
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            self.err(f"'{k}' must be an integer, got {v!r}")
        v = int(round(v))
        if (lo is not None and v < lo) or (hi is not None and v > hi):
            self.err(f"'{k}' must be between {lo} and {hi}, got {v}")
        return v

    def num(self, k, default=REQ, lo=None, hi=None):
        v = self._get(k, default)
        if v is None:
            return default
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            self.err(f"'{k}' must be a number, got {v!r}")
        if (lo is not None and v < lo) or (hi is not None and v > hi):
            self.err(f"'{k}' must be between {lo} and {hi}, got {v}")
        return v

    def bool(self, k, default=None):
        v = self._get(k, default)
        if v is None:
            return default
        if not isinstance(v, bool):
            self.err(f"'{k}' must be true or false, got {v!r}")
        return v

    def enum(self, k, choices, default=REQ, aliases=None):
        v = self._get(k, default)
        if v is None:
            return default
        if isinstance(v, str):
            v = v.lower()
            if aliases and v in aliases:
                v = aliases[v]
        if v not in choices:
            self.err(f"'{k}' must be one of: {', '.join(choices)} (got {v!r})")
        return v

    def color(self, k, default=REQ):
        v = self._get(k, default)
        if v is None:
            return default
        try:
            return C.parse(v, k)
        except C.ColorError as e:
            self.err(str(e))

    def colors(self, k, default=REQ, minlen=1):
        v = self._get(k, default)
        if v is None:
            return default
        try:
            out = C.parse_list(v, k)
        except C.ColorError as e:
            self.err(str(e))
        if len(out) < minlen:
            self.err(f"'{k}' needs at least {minlen} colors")
        return out

    def points(self, k, minlen=1):
        v = self._get(k, REQ)
        if not isinstance(v, (list, tuple)) or len(v) < minlen:
            self.err(f"'{k}' must be a list of at least {minlen} [x,y] points")
        out = []
        for j, p in enumerate(v):
            if (not isinstance(p, (list, tuple)) or len(p) != 2
                    or not all(isinstance(c, (int, float)) and not isinstance(c, bool) for c in p)):
                self.err(f"'{k}[{j}]' must be [x,y], got {p!r}")
            out.append([int(round(p[0])), int(round(p[1]))])
        if len(out) > 20000:
            self.err(f"'{k}' has too many points (max 20000)")
        return out

    def ints(self, k, n, default=REQ):
        v = self._get(k, default)
        if v is None:
            return default
        if (not isinstance(v, (list, tuple)) or len(v) != n
                or not all(isinstance(c, (int, float)) and not isinstance(c, bool) for c in v)):
            self.err(f"'{k}' must be a list of {n} integers, got {v!r}")
        return [int(round(c)) for c in v]

    def str(self, k, default=REQ, maxlen=200):
        v = self._get(k, default)
        if v is None:
            return default
        if not isinstance(v, str):
            self.err(f"'{k}' must be a string")
        if len(v) > maxlen:
            self.err(f"'{k}' is too long (max {maxlen} characters)")
        return v

    def region(self, out):
        for k in ("x", "y"):
            v = self.int(k, None)
            if v is not None:
                out[k] = v
        for k in ("w", "h"):
            v = self.int(k, None, lo=1)
            if v is not None:
                out[k] = v

    def common(self, out):
        v = self.str("layer", None)
        if v:
            out["layer"] = v
        v = self.int("frame", None, lo=1)
        if v:
            out["frame"] = v
        v = self.enum("mask", ("inside", "outside", "all"), None)
        if v and v != "all":
            out["mask"] = v
        v = self.colors("only_on", None)
        if v:
            out["only_on"] = v
        v = self.ints("clip", 4, None)
        if v:
            if v[2] < 1 or v[3] < 1:
                self.err("'clip' is [x,y,w,h] with w,h >= 1")
            out["clip"] = v
        if self.bool("blend"):
            out["blend"] = True

    def finish(self, out):
        unknown = sorted(set(self.d) - self.used)
        if unknown:
            self.err(f"unknown field(s) {unknown}. Valid fields for '{self.name}': {sorted(self.used - {'op'})}")
        return out


def _shape_colors(o, out):
    col = o.color("color")
    fill = o.bool("fill", True)
    outline = o.color("outline", None)
    if fill:
        out["fillc"] = col
        if outline is not None:
            out["linec"] = outline
    else:
        out["linec"] = col


DIRS = ("top", "bottom", "left", "right", "top_left", "top_right", "bottom_left", "bottom_right")
DITHERS = ("none", "checker", "bayer2", "bayer4", "bayer8", "noise")
OP_NAMES = ("grid", "pixels", "text", "line", "polyline", "rect", "ellipse", "circle", "polygon", "fill",
            "replace_color", "clear", "gradient", "dither", "ramp_shift", "outline", "edge_light",
            "shift", "flip", "rotate", "mirror", "copy", "script", "adjust", "iso_box")


def _norm_grid(o, out):
    out["x"] = o.int("x", 0)
    out["y"] = o.int("y", 0)
    rows = o._get("rows", REQ)
    if isinstance(rows, str):
        rows = rows.split("\n")
    if not isinstance(rows, (list, tuple)) or not rows or not all(isinstance(r, str) for r in rows):
        o.err("'rows' must be a non-empty list of strings (one string per pixel row)")
    if len(rows) > MAX_SIDE or any(len(r) > MAX_SIDE for r in rows):
        o.err("'rows' is too large")
    legend = o._get("legend", REQ)
    if isinstance(legend, str):
        parsed = {}
        for part in legend.replace(";", ",").split(","):
            if "=" in part:
                k, v = part.split("=", 1)
                parsed[k.strip() or " "] = v.strip()
        legend = parsed
    if not isinstance(legend, dict) or not legend:
        o.err("'legend' must map single characters to colors, e.g. {\"#\":\"#1a1c2c\",\"o\":\"#f4b41b\"}")
    lg = {}
    for k, v in legend.items():
        if not isinstance(k, str) or len(k) != 1 or not (32 <= ord(k) < 127):
            o.err(f"legend key {k!r} must be exactly one printable ASCII character")
        if isinstance(v, str) and v.lower() in ("skip", "keep", "ignore"):
            lg[k] = "skip"
        else:
            try:
                lg[k] = C.parse(v, f"legend[{k!r}]")
            except C.ColorError as e:
                o.err(str(e))
    for ch in (".", " "):
        lg.setdefault(ch, "skip")
    for j, r in enumerate(rows):
        for i, ch in enumerate(r):
            if ch not in lg:
                o.err(f"rows[{j}] column {i} uses character {ch!r} which is not in the legend "
                      f"(legend has: {' '.join(sorted(k for k in lg if k != ' '))})")
    widths = {len(r) for r in rows}
    out["rows"] = list(rows)
    out["legend"] = lg
    s = o.int("scale", 1, lo=1, hi=16)
    if s > 1:
        out["scale"] = s
    out["_size"] = [max(widths), len(rows)]
    if len(widths) > 1:
        out["_ragged"] = sorted(widths)


def normalize_ops(ops):
    if isinstance(ops, dict):
        ops = [ops]
    if not isinstance(ops, list) or not ops:
        raise ToolError("'ops' must be a non-empty list of drawing operations. See aseprite_guide topic='draw_ops'.")
    if len(ops) > 400:
        raise ToolError("too many ops in one call (max 400); split the work across calls")
    out_ops, notes = [], []
    for i, d in enumerate(ops):
        o = Op(d, i)
        name = o.name
        if name not in OP_NAMES:
            raise ToolError(f"ops[{i}]: unknown op {name!r}. Valid ops: {', '.join(OP_NAMES)}")
        out = {"op": name}
        o.common(out)
        if name == "pixels":
            out["points"] = o.points("points")
            out["color"] = o.color("color")
        elif name == "grid":
            _norm_grid(o, out)
            if out.pop("_ragged", None):
                notes.append(f"ops[{i}] (grid): rows have different lengths; shorter rows leave the remaining pixels untouched.")
            out.pop("_size", None)
        elif name == "text":
            t = o.str("text", maxlen=400)
            fnt = o.enum("font", F.FONTS, "normal")
            ol, sh = o.color("outline", None), o.color("shadow", None)
            s = o.int("scale", 1, lo=1, hi=8)
            mw = o.int("max_width", None, lo=4, hi=MAX_SIDE)
            rows, dx, dy, tinfo = F.layout(
                t, font=fnt, spacing=o.int("spacing", 1, lo=0, hi=16), line_spacing=o.int("line_spacing", 1, lo=0, hi=32),
                max_width=(mw // s) if mw else None, bold=bool(o.bool("bold", False)),
                align=o.enum("align", ("left", "center", "right"), "left"), outline=ol is not None, shadow=sh is not None)
            if not rows:
                o.err("'text' has nothing to draw")
            out["op"] = "grid"
            out["x"] = o.int("x", 0) + dx * s
            out["y"] = o.int("y", 0) + dy * s
            out["rows"] = rows
            out["legend"] = {"#": o.color("color"), ".": "skip"}
            if ol is not None:
                out["legend"]["o"] = ol
            if sh is not None:
                out["legend"]["s"] = sh
            if s > 1:
                out["scale"] = s
            notes.append(f"ops[{i}] (text): drawn at x={out['x']}..{out['x'] + tinfo['width'] * s - 1}, "
                         f"y={out['y']}..{out['y'] + tinfo['height'] * s - 1} ({tinfo['width'] * s}x{tinfo['height'] * s} px, {tinfo['lines']} line(s)).")
        elif name == "line":
            for k in ("x1", "y1", "x2", "y2"):
                out[k] = o.int(k)
            out["color"] = o.color("color")
            out["thickness"] = o.int("thickness", 1, lo=1, hi=32)
        elif name == "polyline":
            out["points"] = o.points("points", 2)
            out["color"] = o.color("color")
            out["closed"] = o.bool("closed", False)
            out["thickness"] = o.int("thickness", 1, lo=1, hi=32)
        elif name == "polygon":
            out["points"] = o.points("points", 3)
            _shape_colors(o, out)
        elif name == "rect":
            out["x"], out["y"] = o.int("x"), o.int("y")
            out["w"], out["h"] = o.int("w", lo=1, hi=MAX_SIDE), o.int("h", lo=1, hi=MAX_SIDE)
            out["corner"] = o.int("corner", 0, lo=0, hi=256)
            _shape_colors(o, out)
        elif name == "ellipse":
            out["x"], out["y"] = o.int("x"), o.int("y")
            out["w"], out["h"] = o.int("w", lo=1, hi=MAX_SIDE), o.int("h", lo=1, hi=MAX_SIDE)
            _shape_colors(o, out)
        elif name == "circle":
            cx, cy, r = o.int("cx"), o.int("cy"), o.int("r", lo=0, hi=MAX_SIDE)
            out["op"] = "ellipse"
            out["x"], out["y"], out["w"], out["h"] = cx - r, cy - r, 2 * r + 1, 2 * r + 1
            _shape_colors(o, out)
        elif name == "fill":
            out["x"], out["y"] = o.int("x", lo=0), o.int("y", lo=0)
            out["color"] = o.color("color")
            out["tolerance"] = o.int("tolerance", 0, lo=0, hi=255)
            out["contiguous"] = o.bool("contiguous", True)
            out["diagonal"] = o.bool("diagonal", False)
        elif name == "replace_color":
            out["from"] = o.color("from")
            out["to"] = o.color("to")
            out["tolerance"] = o.int("tolerance", 0, lo=0, hi=255)
        elif name == "clear":
            o.region(out)
        elif name == "gradient":
            out["colors"] = o.colors("colors", minlen=2)
            out["direction"] = o.enum("direction", ("vertical", "horizontal", "diagonal", "diagonal_up", "radial"), "vertical")
            out["dither"] = o.enum("dither", DITHERS, "none")
            out["dither_width"] = o.num("dither_width", 0.6, lo=0, hi=1)
            for k in ("cx", "cy"):
                v = o.num(k, None)
                if v is not None:
                    out[k] = v
            v = o.num("radius", None, lo=0.5)
            if v is not None:
                out["radius"] = v
            o.region(out)
        elif name == "dither":
            out["color"] = o.color("color")
            out["pattern"] = o.enum("pattern", DITHERS[1:], "checker")
            out["density"] = o.num("density", 0.5, lo=0, hi=1)
            o.region(out)
        elif name == "ramp_shift":
            out["ramp"] = o.colors("ramp", minlen=2)
            out["steps"] = o.int("steps", lo=-16, hi=16)
            o.region(out)
        elif name == "outline":
            raw = o.d.get("color")
            if isinstance(raw, str) and raw.lower() == "auto":
                o.used.add("color")
                out["color"] = "auto"
            else:
                out["color"] = o.color("color")
            out["mode"] = o.enum("mode", ("outer", "inner"), "outer", aliases={"outside": "outer", "inside": "inner"})
            out["corners"] = o.bool("corners", False)
            out["darken"] = o.num("darken", 0.5, lo=0, hi=1)
            out["snap"] = o.bool("snap", False)
        elif name == "edge_light":
            out["side"] = o.enum("side", DIRS)
            out["color"] = o.color("color")
            out["depth"] = o.int("depth", 1, lo=1, hi=64)
            v = o.colors("outside", None)
            if v:
                out["outside"] = v
        elif name == "shift":
            out["dx"], out["dy"] = o.int("dx", 0), o.int("dy", 0)
            out["wrap"] = o.bool("wrap", False)
            o.region(out)
        elif name == "flip":
            out["axis"] = o.enum("axis", ("horizontal", "vertical"), aliases={"h": "horizontal", "v": "vertical", "x": "horizontal", "y": "vertical"})
            o.region(out)
        elif name == "rotate":
            out["turns"] = o.int("turns", 1, lo=1, hi=3)
            o.region(out)
        elif name == "mirror":
            axis = o.enum("axis", ("vertical", "horizontal"), "vertical", aliases={"x": "vertical", "y": "horizontal"})
            out["axis"] = axis
            if axis == "vertical":
                out["from"] = o.enum("from", ("left", "right"), "left")
            else:
                out["from"] = o.enum("from", ("top", "bottom"), "top")
            c = o.num("center", None, lo=0)
            if c is not None:
                c2 = c * 2
                if abs(c2 - round(c2)) > 1e-6:
                    o.err("'center' must be a whole or half number (e.g. 16 or 15.5)")
                out["center2"] = int(round(c2))
        elif name == "copy":
            s = o.ints("src", 4)
            t = o.ints("dst", 2)
            if s[2] < 1 or s[3] < 1:
                o.err("'src' is [x,y,w,h] with w,h >= 1")
            out["sx"], out["sy"], out["sw"], out["sh"] = s
            out["dx"], out["dy"] = t
            v = o.str("from_layer", None)
            if v:
                out["from_layer"] = v
            v = o.int("from_frame", None, lo=1)
            if v:
                out["from_frame"] = v
            out["flip_h"] = o.bool("flip_h", False)
            out["flip_v"] = o.bool("flip_v", False)
            out["skip_transparent"] = o.bool("skip_transparent", True)
        elif name == "adjust":
            out["hue"] = o.num("hue", 0, lo=-360, hi=360)
            out["saturation"] = o.num("saturation", 0, lo=-100, hi=100)
            out["lightness"] = o.num("lightness", 0, lo=-100, hi=100)
            out["contrast"] = o.num("contrast", 0, lo=-100, hi=100)
            out["invert"] = o.bool("invert", False)
            out["snap"] = o.bool("snap", False)
            if not (out["hue"] or out["saturation"] or out["lightness"] or out["contrast"] or out["invert"] or out["snap"]):
                o.err("give at least one of: hue, saturation, lightness, contrast, invert, snap")
            o.region(out)
        elif name == "iso_box":
            out["x"], out["y"] = o.int("x"), o.int("y")
            out["a"], out["b"] = o.int("a", lo=2, hi=1024), o.int("b", lo=2, hi=1024)
            if out["a"] % 2 or out["b"] % 2:
                o.err("'a' and 'b' must be even numbers (2:1 isometric edges advance 2 px per row)")
            out["h"] = o.int("h", 0, lo=0, hi=1024)
            out["top"], out["left"], out["right"] = o.color("top"), o.color("left"), o.color("right")
            v = o.color("outline", None)
            if v is not None:
                out["outline"] = v
        elif name == "script":
            out["code"] = o.str("code", maxlen=20000)
            out["seed"] = o.int("seed", 1, lo=0, hi=2 ** 31 - 1)
        out_ops.append(o.finish(out))
    return out_ops, notes


STYLE_FILE = "aseprite_style.json"


def _style_load():
    f = J.workspace() / STYLE_FILE
    if not f.is_file():
        return None
    try:
        d = json.loads(f.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else None
    except (OSError, ValueError):
        return None


def _style_save(d):
    (J.workspace() / STYLE_FILE).write_text(json.dumps(d, indent=2, ensure_ascii=False), encoding="utf-8")


def _style_for(relpath):
    st = _style_load()
    if not st or relpath in _lst(st.get("exempt")):
        return None
    return st


def _style_issues(summary, relpath):
    st = _style_for(relpath)
    if not st:
        return []
    out = []
    pal = {str(c).lower()[:7] for c in _lst(st.get("palette"))}
    if pal:
        off = [c["hex"] for c in summary.get("colors", []) if len(c["hex"]) == 7 and c["hex"] not in pal]
        if off:
            out.append({"severity": "warning" if st.get("strict_palette") else "info", "code": "style_palette",
                        "message": f"{len(off)} color(s) are not in the project style palette: {', '.join(off[:8])}.",
                        "fix": "Use the style palette (aseprite_style action=get), run aseprite_palette action=snap_to_palette, or if the new colors are wanted add them with aseprite_style action=add_colors."})
    ol = st.get("outline")
    if ol and summary.get("outline") and summary["outline"] != str(ol).lower():
        out.append({"severity": "info", "code": "style_outline",
                    "message": f"outline color {summary['outline']} differs from the project style outline {ol}.",
                    "fix": f"draw op replace_color from {summary['outline']} to {ol}, unless this sprite is meant to differ."})
    lf = st.get("light_from")
    if lf and summary.get("light_from") == "bottom_right" and str(lf).startswith("top"):
        out.append({"severity": "warning", "code": "style_light",
                    "message": f"the project style lights sprites from the {lf}, but this one looks lit from the bottom right.",
                    "fix": "Swap highlights and shadows (draw op edge_light: highlight on the side facing the light, shadow opposite)."})
    return out


def _op_colors(ops):
    for op in ops:
        for k in ("color", "fillc", "linec", "from", "to", "top", "left", "right", "outline"):
            v = op.get(k)
            if isinstance(v, list) and len(v) == 4 and v[3] == 255:
                yield v
        for k in ("colors", "ramp"):
            for v in op.get(k) or []:
                if isinstance(v, list) and len(v) == 4 and v[3] == 255:
                    yield v
        for v in (op.get("legend") or {}).values():
            if isinstance(v, list) and len(v) == 4 and v[3] == 255:
                yield v


def h_style(a):
    action = _enum(a, "action", ("get", "set", "add_colors", "exempt", "clear"), "get")
    st = _style_load()
    if action == "get":
        if not st:
            return [_txt({"style": None, "note": "No project style yet. aseprite_style action=set stores a shared palette, outline color, light direction and default canvas so every sprite of the project stays consistent."})]
        return [_txt({"style": st, "file": STYLE_FILE})]
    if action == "clear":
        f = J.workspace() / STYLE_FILE
        if f.is_file():
            f.unlink()
        return [_txt({"cleared": True})]
    st = st or {}
    out = {}
    if action == "set":
        pal, pal_name = _palette_arg(a)
        if pal:
            st["palette"] = [C.to_hex(*c[:3]) for c in pal]
            if pal_name:
                st["palette_name"] = pal_name
            else:
                st.pop("palette_name", None)
        if a.get("outline") is not None:
            st["outline"] = C.to_hex(*C.parse_rgba(a["outline"], "outline")[:3]) if isinstance(a["outline"], str) else None
        if a.get("light_from") is not None:
            st["light_from"] = _enum(a, "light_from", ("top_left", "top_right", "top"))
        w, h = _int(a, "width", None, lo=1, hi=MAX_SIDE), _int(a, "height", None, lo=1, hi=MAX_SIDE)
        if w and h:
            st["canvas"] = [w, h]
        if a.get("strict_palette") is not None:
            st["strict_palette"] = bool(_bool(a, "strict_palette"))
        if a.get("notes") is not None:
            st["notes"] = _str(a, "notes", "", maxlen=600)
        if not st:
            raise ToolError("set needs at least one of: preset/colors, outline, light_from, width+height, strict_palette, notes")
    elif action == "add_colors":
        cols = [C.to_hex(*c[:3]) for c in _colors(a.get("colors"), "colors", allow_index=False)]
        cur = _lst(st.get("palette"))
        st["palette"] = cur + [c for c in cols if c not in cur]
        st.pop("palette_name", None)
    else:
        p = _path(a)
        ex = _lst(st.get("exempt"))
        if J.rel(p) not in ex:
            ex.append(J.rel(p))
        st["exempt"] = ex
    n = len(_lst(st.get("palette")))
    if 0 < n < 16:
        out["warning"] = f"The style palette has only {n} colors. That suits one sprite; for a whole game it is narrow and everything may look alike. 24-48 colors organised as ramps per material/biome is a safer range (aseprite_style action=add_colors)."
    _style_save(st)
    out.update({"style": st, "file": STYLE_FILE,
                "effect": "New sprites get this palette by default; aseprite_analyze and aseprite_draw report deviations. Nothing is blocked: strict_palette only raises the off-palette report from note to warning."})
    return [_txt(out)]


# ============================================================ handlers
def h_status(a):
    out = {"server": "aseprite-mcp", "server_version": SERVER_VERSION}
    try:
        exe = find_exe()
        out["aseprite_exe"] = str(exe)
        out["aseprite_version"] = version()
        out["palette_presets"] = len(C.presets(exe))
        out["ready"] = True
    except AsepriteError as e:
        out["ready"] = False
        out["error"] = str(e)
    ws = J.workspace()
    out["workspace"] = str(ws)
    out["live_view"] = ("connected: edits appear in the open Aseprite window" if live.connected()
                        else ("installed, Aseprite not open" if live.installed() else "not installed (aseprite_live action=install)"))
    files = [f for f in ws.rglob("*") if f.is_file() and J.INTERNAL_DIR not in f.parts and f.suffix.lower() in J.OPENABLE_EXTS]
    out["workspace_sprite_files"] = len(files)
    out["next"] = "aseprite_guide topic='workflow', then aseprite_create_sprite or aseprite_list_workspace."
    return [_txt(out)]


def h_guide(a):
    return [_txt(guide.get(a.get("topic") or "workflow"))]


def h_list_workspace(a):
    ws = J.workspace()
    items = []
    for f in sorted(ws.rglob("*")):
        if not f.is_file() or J.INTERNAL_DIR in f.parts:
            continue
        st = f.stat()
        items.append({
            "path": J.rel(f), "bytes": st.st_size,
            "modified": time.strftime("%Y-%m-%d %H:%M", time.localtime(st.st_mtime)),
            "undo_steps": len(_snapshots(f)) if f.suffix.lower() in J.OPENABLE_EXTS else 0,
        })
        if len(items) >= 300:
            break
    return [_txt({"workspace": str(ws), "files": items, "count": len(items)})]


def _palette_arg(a, exe=None):
    """Returns list of [r,g,b,a] or None from 'palette_preset' / 'palette_colors'."""
    preset = a.get("palette_preset") or a.get("preset")
    cols = a.get("palette_colors") or a.get("colors")
    if preset and cols:
        raise ToolError("give either a preset name or a list of colors, not both")
    if preset:
        if not isinstance(preset, str):
            raise ToolError("preset must be a palette name string")
        try:
            exe = exe or find_exe()
        except AsepriteError as e:
            raise ToolError(str(e))
        name, hexes = C.find_preset(preset, exe)
        if not hexes:
            names = ", ".join(sorted(C.presets(exe)))
            raise ToolError(f"palette preset '{preset}' not found. Available: {names}")
        return [C.parse_rgba(h) for h in hexes], name
    if cols:
        parsed = _colors(cols, "colors", allow_index=False)
        if len(parsed) > 256:
            raise ToolError("a palette can hold at most 256 colors")
        return parsed, None
    return None, None


def h_create_sprite(a):
    p = _path(a, exts=J.SPRITE_EXTS, must_exist=False)
    if p.exists() and not _bool(a, "overwrite", False):
        raise ToolError(f"'{J.rel(p)}' already exists. Pass overwrite=true to replace it (the old version stays in undo history), or choose another name.")
    w = _int(a, "width", lo=1, hi=MAX_SIDE)
    h = _int(a, "height", lo=1, hi=MAX_SIDE)
    mode = _enum(a, "color_mode", ("rgb", "indexed", "gray"), "rgb")
    pal, pal_name = _palette_arg(a)
    style = _style_load()
    if not pal and style and _lst(style.get("palette")):
        pal, pal_name = [C.parse_rgba(c) for c in style["palette"]], "project style"
    layers = _str_list(a, "layers") or ["Layer 1"]
    if len(set(layers)) != len(layers):
        raise ToolError("layer names must be unique")
    if len(layers) > 64:
        raise ToolError("too many layers (max 64)")
    frames = _int(a, "frames", 1, lo=1, hi=256)
    dur = _int(a, "frame_duration_ms", 100, lo=10, hi=60000)
    if mode == "indexed" and not pal:
        raise ToolError("color_mode 'indexed' needs a palette: pass palette_preset or palette_colors")
    run = execute(p, [("create", dict(width=w, height=h, color_mode=mode, palette=pal, layers=layers,
                                      frames=frames, duration_ms=dur))], mutate=True, create=True)
    out = {"created": J.rel(p), "info": _info_public(run.info)}
    if pal_name:
        out["palette_preset"] = pal_name
    if style:
        out["project_style"] = {k: style[k] for k in ("outline", "light_from", "canvas", "notes") if style.get(k)}
        if style.get("canvas") and style["canvas"] != [w, h]:
            out["project_style"]["size_note"] = f"the project's usual canvas is {style['canvas'][0]}x{style['canvas'][1]}; this sprite is {w}x{h}"
    if not pal:
        out["tip"] = "No palette chosen: Aseprite's default palette is attached. Choosing a small palette first (palette_preset or palette_colors) gives better art."
    out["next"] = "aseprite_draw with ops; layers listed bottom to top."
    if run.warnings:
        out["warnings"] = run.warnings
    return [_txt(out)]


def h_get_info(a):
    p = _path(a)
    run = execute(p, [], mutate=False)
    out = {"path": J.rel(p), **_info_public(run.info), "undo_steps_available": len(_snapshots(p))}
    return [_txt(out)]


def h_draw(a):
    p = _path(a)
    ops, notes = normalize_ops(a.get("ops"))
    layer = _str(a, "layer", None)
    frames = _frames_arg(a)
    first = 1 if frames == "all" else frames[0]
    want_preview = _bool(a, "preview", True)
    region = _int_list(a, "preview_region", n=4)
    scale = _int(a, "preview_scale", None, lo=1, hi=32)
    render = {"frames": [first]} if (want_preview or _bool(a, "lint", True)) else None
    style = _style_for(J.rel(p))
    if style and _lst(style.get("palette")):
        spal = {str(c).lower()[:7] for c in style["palette"]}
        offc = sorted({C.to_hex(*c[:3]) for c in _op_colors(ops)} - spal)
        if offc:
            notes.append(f"{len(offc)} color(s) in this call are not in the project style palette: {', '.join(offc[:8])}. "
                         + ("Strict palette is on: prefer style colors (aseprite_style action=get) or add them deliberately with aseprite_style action=add_colors."
                            if style.get("strict_palette") else "Fine if intended; aseprite_style action=add_colors makes them part of the project."))
    compare = _bool(a, "compare", False)
    run = execute(p, [("draw", dict(ops=ops, layer=layer, frames=frames))], mutate=True, render=render,
                  before={"frames": [first]} if compare else None)
    rep = run.step(run.first_user_step)
    per_op = _lst(rep.get("ops"))
    total = sum(int(x.get("changed", 0)) for x in per_op)
    out = {"path": J.rel(p), "pixels_changed": total}
    summary, prints = [], []
    for x in per_op:
        orig = a["ops"][x["i"]]["op"] if isinstance(a.get("ops"), list) else x.get("op")
        summary.append(f"{x['i']}:{orig}={x.get('changed', 0)}" + (f"@f{x['frame']}" if frames == "all" or len(frames) > 1 else ""))
        if x.get("changed", 0) == 0:
            run.warnings.append(
                f"ops[{x['i']}] ({orig}) changed 0 pixels on layer '{x.get('layer')}' frame {x.get('frame')}. "
                "Check coordinates against the canvas size, the mask/only_on filters and the target layer.")
        if x.get("print"):
            prints.extend(_lst(x["print"]))
    out["ops"] = " ".join(summary)
    if prints:
        out["script_output"] = prints[:30]
    layout_notes = [n for n in notes if "(text): drawn at" in n]
    if layout_notes:
        out["text_layout"] = layout_notes
    warnings = [n for n in notes if n not in layout_notes] + run.warnings
    if warnings:
        out["warnings"] = warnings[:20]
    content = []
    if run.frames and _bool(a, "lint", True):
        res = R.analyze([run.frames[0][1]], [first], palette=_lst(run.info.get("palette")) if run.info else None,
                        translucent_layers=_translucent(run.info))
        res["issues"].extend(_style_issues(res["summary"], J.rel(p)))
        lint = R.brief_lint(res)
        s = res["summary"]
        out["art"] = {k: s[k] for k in ("color_count", "content_bbox", "margins", "orphan_pixels") if k in s}
        if lint:
            out["lint"] = lint
    if want_preview and run.frames:
        png, pinfo = _preview_content(run, scale=scale, region=region)
        out["preview"] = pinfo
        content.append(_img(png))
    if compare and run.before and run.frames:
        png2, cinfo = R.preview_pair(run.before[0][1], run.frames[0][1])
        cinfo["note"] = "second image: BEFORE | AFTER, magenta box = changed area"
        out["compare"] = cinfo
        content.append(_img(png2))
    out["undo"] = "aseprite_undo reverts this call."
    return [_txt(out)] + content


def h_preview(a):
    p = _path(a)
    mode = _enum(a, "mode", ("frame", "sheet", "tiled", "onion", "compare", "set"), "frame")
    if mode == "set":
        names = [a.get("path")] + (_str_list(a, "paths") or [])
        if len(names) < 2 or len(names) > 12:
            raise ToolError("mode='set' shows 2-12 sprites together: give 'path' plus 'paths' (the other sprite files)")
        frs, rows = [], []
        for nm in names:
            try:
                q = J.resolve(nm, exts=J.OPENABLE_EXTS, must_exist=True, what="paths")
            except J.JailError as e:
                raise ToolError(str(e))
            r = execute(q, [], mutate=False, render={"frames": [1]})
            fr = r.frames[0][1]
            an = R.analyze([fr], [1])["summary"]
            frs.append(fr)
            rows.append({"path": J.rel(q), "canvas": [fr.w, fr.h], "content_size": (an.get("content_bbox") or [0, 0, 0, 0])[2:],
                         "colors": an.get("color_count"), "outline": an.get("outline"), "light_from": an.get("light_from"),
                         "_cols": {c["hex"] for c in an.get("colors", [])}})
        shared = set.intersection(*[r["_cols"] for r in rows]) if rows else set()
        union = set.union(*[r["_cols"] for r in rows]) if rows else set()
        for r in rows:
            r["colors_not_used_by_any_other"] = len(r["_cols"] - set.union(*[o["_cols"] for o in rows if o is not r]))
        for r in rows:
            del r["_cols"]
        png, pinfo = R.preview_set(frs, [Path(r["path"]).stem for r in rows], bg=_bg(a))
        return [_txt({"mode": "set", "preview": pinfo, "sprites": rows, "total_colors_in_set": len(union),
                      "colors_shared_by_all": len(shared),
                      "check": "Same pixel scale for all. Compare: relative sizes, outline colors, light direction, contrast against the backdrop, and whether the palettes belong together (many unshared colors = drifting style)."}),
                _img(png)]
    layers = _str_list(a, "layers")
    bg = _bg(a)
    if mode in ("sheet", "onion"):
        frames = _int_list(a, "frames", lo=1) or "all"
    else:
        frames = [_int(a, "frame", 1, lo=1)]
    ref = None
    if mode == "compare":
        try:
            ref = J.resolve(a.get("reference"), exts=J.OPENABLE_EXTS, must_exist=True, what="reference")
        except J.JailError as e:
            raise ToolError("mode='compare' needs 'reference' (another image/sprite in the workspace). " + str(e))
    run = execute(p, [], mutate=False, render={"frames": frames, "layers": layers})
    if not run.frames:
        raise ToolError("nothing was rendered")
    info = run.info or {}
    out = {"path": J.rel(p), "size": [info.get("width"), info.get("height")], "mode": mode}
    if layers:
        out["layers_shown"] = layers
    if mode == "frame":
        png, pinfo = _preview_content(run, scale=_int(a, "scale", None, lo=1, hi=32),
                                      region=_int_list(a, "region", n=4), grid=_bool(a, "grid", True), bg=bg)
        out["preview"] = pinfo
    elif mode == "sheet":
        frs = run.frames[:48]
        durs = _lst(info.get("frames"))
        labels = [f"F{n}" + (f" {durs[n - 1]}MS" if n - 1 < len(durs) and frs[0][1].w >= 24 else "") for n, _ in frs]
        png, pinfo = R.preview_sheet([f for _, f in frs], labels, bg=bg)
        out["preview"] = pinfo
        out["frames_shown"] = [n for n, _ in frs]
        out["tags"] = _lst(info.get("tags"))
    elif mode == "tiled":
        png, pinfo = R.preview_tiled(run.frames[0][1], bg=bg)
        out["preview"] = pinfo
        out["note"] = "3x3 repetition of the frame; look for visible seams and distracting repeats."
    elif mode == "onion":
        byn = dict(run.frames)
        n = _int(a, "frame", 2 if len(byn) > 1 else 1, lo=1)
        if n not in byn:
            raise ToolError(f"frame {n} does not exist (sprite has {len(byn)} frame(s))")
        prev = n - 1 if n > 1 else max(byn)
        if prev == n:
            raise ToolError("onion skin needs at least 2 frames")
        png, pinfo = R.preview_frame(R.onion_frame(byn[prev], byn[n]), scale=_int(a, "scale", None, lo=1, hi=32),
                                     region=_int_list(a, "region", n=4), bg=bg, thumbs=False)
        st = R.diff_stats(byn[prev], byn[n])
        out["preview"] = pinfo
        out["frame"], out["ghost_of_frame"] = n, prev
        out["pixels_different_from_previous"] = st[0] if st else None
        out["moved_area"] = st[1] if st else None
        out["note"] = "red ghost = where the previous frame had pixels that this frame no longer has."
    else:
        rrun = execute(ref, [], mutate=False, render={"frames": [_int(a, "reference_frame", 1, lo=1)]})
        if not rrun.frames:
            raise ToolError("could not render the reference")
        png, pinfo = R.preview_pair(rrun.frames[0][1], run.frames[0][1], "REFERENCE", "SPRITE", bg=bg)
        out["preview"] = pinfo
        out["reference"] = J.rel(ref)
        out["reference_size"] = [rrun.frames[0][1].w, rrun.frames[0][1].h]
    return [_txt(out), _img(png)]


def h_read_pixels(a):
    p = _path(a)
    frame = _int(a, "frame", 1, lo=1)
    layer = _str(a, "layer", None)
    region = _int_list(a, "region", n=4)
    run = execute(p, [], mutate=False, render={"frames": [frame], "layers": [layer] if layer else None})
    fr = run.frames[0][1]
    ox = oy = 0
    if region:
        ox, oy, w, h = region
        if ox < 0 or oy < 0 or w < 1 or h < 1 or ox + w > fr.w or oy + h > fr.h:
            raise ToolError(f"region {region} does not fit inside the {fr.w}x{fr.h} canvas")
        fr = fr.crop(ox, oy, w, h)
    if fr.w * fr.h > 16384 or fr.w > 200:
        raise ToolError(f"the area to read is {fr.w}x{fr.h}; pass region=[x,y,w,h] with at most 16384 pixels and width <= 200")
    try:
        grid, legend, counts = R.text_grid(fr, ox, oy)
    except ValueError as e:
        raise ToolError(str(e))
    head = {
        "path": J.rel(p), "frame": frame, "layer": layer or "(all visible layers, flattened)",
        "origin": [ox, oy], "size": [fr.w, fr.h],
        "legend": legend, "pixel_counts": counts,
        "note": "'.' = transparent. First lines are x coordinates (tens, then ones); each row starts with its y. "
                "The rows (without the y prefix) and legend can be reused in a draw 'grid' op at x,y = origin.",
    }
    return [_txt(head), _txt(grid)]


def h_analyze(a):
    p = _path(a)
    frames = _int_list(a, "frames", lo=1) or "all"
    layers = _str_list(a, "layers")
    run = execute(p, [], mutate=False, render={"frames": frames, "layers": layers})
    frs = run.frames[:64]
    if not frs:
        raise ToolError("nothing to analyze")
    res = R.analyze([f for _, f in frs], [n for n, _ in frs], palette=_lst((run.info or {}).get("palette")),
                    translucent_layers=_translucent(run.info))
    info = run.info or {}
    res["issues"].extend(_style_issues(res["summary"], J.rel(p)))
    res["summary"]["palette_size"] = info.get("palette_size")
    res["summary"]["color_mode"] = info.get("color_mode")
    n_warn = sum(1 for i in res["issues"] if i["severity"] == "warning")
    res["verdict"] = ("clean: no warnings" if n_warn == 0 else f"{n_warn} warning(s) to fix") + \
        f", {len(res['issues']) - n_warn} note(s)"
    res["reminder"] = "Lint cannot judge appeal. Also look at the preview: readable silhouette at 1X, consistent light direction, clear value contrast."
    return [_txt({"path": J.rel(p), **res})]


def _simple_mutation(a, kind, kw, *, preview_frame=None):
    p = _path(a)
    render = {"frames": [preview_frame]} if preview_frame else None
    run = execute(p, [(kind, kw)], mutate=True, render=render)
    return p, run


BLENDS = ("normal", "multiply", "screen", "overlay", "darken", "lighten", "color_dodge", "color_burn",
          "hard_light", "soft_light", "difference", "exclusion", "hsl_hue", "hsl_saturation", "hsl_color",
          "hsl_luminosity", "addition", "subtract", "divide")


def h_layer(a):
    action = _enum(a, "action", ("add", "add_group", "delete", "rename", "set", "move", "duplicate", "merge_down", "flatten"))
    kw = {"action": action, "name": _str(a, "name", "(all)" if action == "flatten" else REQ)}
    if "/" in kw["name"] and action in ("add", "add_group"):
        raise ToolError("layer names cannot contain '/'; use 'parent' to put a layer inside a group")
    if action == "rename":
        kw["new_name"] = _str(a, "new_name")
    elif action == "duplicate":
        kw["new_name"] = _str(a, "new_name", None)
    if action in ("add", "set"):
        kw["opacity"] = _int(a, "opacity", None, lo=0, hi=255)
        kw["visible"] = _bool(a, "visible")
        kw["blend_mode"] = _enum(a, "blend_mode", BLENDS, None)
    if action in ("add", "add_group", "move"):
        kw["above"] = _str(a, "above", None)
        kw["below"] = _str(a, "below", None)
        kw["parent"] = _str(a, "parent", None)
        kw["index"] = _int(a, "index", None, lo=1)
    p, run = _simple_mutation(a, "layer", kw)
    out = {"path": J.rel(p), "done": f"layer {action}: {kw['name']}",
           "layers_bottom_to_top": _info_public(run.info, palette=False)["layers_bottom_to_top"]}
    if run.warnings:
        out["warnings"] = run.warnings
    return [_txt(out)]


def h_frame(a):
    action = _enum(a, "action", ("add", "delete", "set_duration", "copy"))
    kw = {"action": action}
    if action == "add":
        kw["count"] = _int(a, "count", 1, lo=1, hi=128)
        kw["after"] = _int(a, "after", None, lo=0)
        kw["copy_from"] = _int(a, "copy_from", None, lo=1)
        kw["duration_ms"] = _int(a, "duration_ms", None, lo=10, hi=60000)
    elif action == "delete":
        kw["frames"] = _int_list(a, "frames", lo=1)
        if not kw["frames"]:
            raise ToolError("delete needs 'frames' (list of frame numbers)")
    elif action == "set_duration":
        kw["duration_ms"] = _int(a, "duration_ms", lo=10, hi=60000)
        kw["frames"] = _int_list(a, "frames", lo=1) or "all"
    else:
        kw["from"] = _int(a, "copy_from", lo=1)
        kw["frames"] = _int_list(a, "frames", lo=1)
        if not kw["frames"]:
            raise ToolError("copy needs 'frames' (target frame numbers) and 'copy_from' (source frame)")
    p, run = _simple_mutation(a, "frame", kw)
    info = _info_public(run.info, palette=False)
    out = {"path": J.rel(p), "done": f"frame {action}", "frame_count": info["frame_count"],
           "frame_durations_ms": info["frame_durations_ms"]}
    st = run.step(run.first_user_step)
    if st.get("added"):
        out["added_frames"] = st["added"]
    if info["tags"]:
        out["tags"] = info["tags"]
    if run.warnings:
        out["warnings"] = run.warnings
    return [_txt(out)]


def h_cel(a):
    action = _enum(a, "action", ("copy", "clear", "move", "set_opacity", "link", "tween", "oscillate"))
    kw = {"action": action, "layer": _str(a, "layer", None), "layers": _str_list(a, "layers"),
          "all_layers": True if _bool(a, "all_layers") else None}
    if action == "oscillate":
        kw["ax"], kw["ay"] = _num(a, "amplitude_x", 0, lo=-256, hi=256), _num(a, "amplitude_y", 0, lo=-256, hi=256)
        if not kw["ax"] and not kw["ay"]:
            raise ToolError("oscillate needs amplitude_x and/or amplitude_y (pixels)")
        kw["period"] = _num(a, "period", None, lo=2, hi=1000)
        kw["phase"] = _num(a, "phase", 0, lo=0, hi=1)
    if action == "tween":
        kw["dx"], kw["dy"] = _int(a, "dx", 0), _int(a, "dy", 0)
        kw["easing"] = _enum(a, "easing", ("linear", "ease_in", "ease_out", "ease_in_out"), "linear")
        kw["opacity_from"] = _int(a, "opacity_from", None, lo=0, hi=255)
        kw["opacity_to"] = _int(a, "opacity_to", None, lo=0, hi=255)
        if (kw["opacity_from"] is None) != (kw["opacity_to"] is None):
            raise ToolError("give both opacity_from and opacity_to, or neither")
        if not kw["dx"] and not kw["dy"] and kw["opacity_from"] is None:
            raise ToolError("tween needs dx/dy (total offset reached on the last frame) and/or opacity_from+opacity_to")
    frames = _int_list(a, "frames", lo=1)
    if _bool(a, "all_frames"):
        frames = "all"
    if not frames:
        raise ToolError("'frames' is required (list of target frame numbers) or all_frames=true")
    kw["frames"] = frames
    if action == "oscillate" and kw["period"] is None:
        kw["period"] = len(frames) if isinstance(frames, list) else None
        if kw["period"] is None:
            raise ToolError("oscillate with all_frames=true needs 'period' (frames per full cycle; usually the frame count)")
    if action == "link":
        kw["from_frame"] = _int(a, "from_frame", lo=1)
    if action == "copy":
        kw["from_frame"] = _int(a, "from_frame", lo=1)
        kw["to_layer"] = _str(a, "to_layer", None)
    if action in ("copy", "move"):
        kw["dx"] = _int(a, "dx", 0)
        kw["dy"] = _int(a, "dy", 0)
        if action == "move" and kw["dx"] == 0 and kw["dy"] == 0:
            raise ToolError("move needs dx and/or dy")
    if action == "set_opacity":
        kw["opacity"] = _int(a, "opacity", lo=0, hi=255)
    p, run = _simple_mutation(a, "cel", kw)
    out = {"path": J.rel(p), "done": f"cel {action}",
           "layers_bottom_to_top": _info_public(run.info, palette=False)["layers_bottom_to_top"],
           "next": "aseprite_preview mode='sheet' shows all frames side by side."}
    if run.warnings:
        out["warnings"] = run.warnings
    return [_txt(out)]


def h_tag(a):
    action = _enum(a, "action", ("add", "delete", "set"))
    kw = {"action": action, "name": _str(a, "name", maxlen=64)}
    if action == "add":
        kw["from"] = _int(a, "from_frame", lo=1)
        kw["to"] = _int(a, "to_frame", lo=1)
    elif action == "set":
        kw["from"] = _int(a, "from_frame", None, lo=1)
        kw["to"] = _int(a, "to_frame", None, lo=1)
        kw["new_name"] = _str(a, "new_name", None, maxlen=64)
    if action != "delete":
        kw["direction"] = _enum(a, "direction", ("forward", "reverse", "pingpong", "pingpong_reverse"), None)
        kw["repeats"] = _int(a, "repeats", None, lo=0, hi=1000)
        if a.get("color") is not None:
            c = _color(a["color"], "color")
            if isinstance(c, dict):
                raise ToolError("tag color must be '#RRGGBB'")
            kw["color"] = c
    p, run = _simple_mutation(a, "tag", kw)
    return [_txt({"path": J.rel(p), "done": f"tag {action}: {kw['name']}", "tags": _lst((run.info or {}).get("tags"))})]


def h_palette(a):
    action = _enum(a, "action", ("list_presets", "get_preset", "generate_ramp", "get", "set", "add",
                                 "from_sprite", "snap_to_palette", "reduce_colors", "save", "from_image"))
    if action == "from_image":
        try:
            src = J.resolve(a.get("source"), exts=J.OPENABLE_EXTS, must_exist=True, what="source")
        except J.JailError as e:
            raise ToolError(str(e))
        n = _int(a, "max_colors", 16, lo=2, hi=64)
        srun = execute(src, [("palette", {"action": "reduce_colors", "max_colors": n})], mutate=False)
        cols = [c for c in _lst((srun.info or {}).get("palette")) if len(c) == 7][:n]
        out = {"source": J.rel(src), "colors": cols, "count": len(cols)}
        if a.get("path"):
            p = _path(a)
            execute(p, [("palette", {"action": "set", "colors": [C.parse_rgba(c) for c in cols]})], mutate=True)
            out["applied_to"] = J.rel(p)
        else:
            out["use"] = "pass 'path' to apply it to a sprite, or use these as palette_colors in aseprite_create_sprite."
        return [_txt(out)]
    if action in ("list_presets", "get_preset"):
        try:
            exe = find_exe()
        except AsepriteError as e:
            raise ToolError(str(e))
        ps = C.presets(exe)
        if action == "list_presets":
            items = sorted(({"name": k, "colors": len(v)} for k, v in ps.items()), key=lambda x: (x["colors"], x["name"]))
            return [_txt({"presets": items,
                          "recommended": ["DB16", "DB32", "EDG32", "PICO-8", "AAP-64", "ARNE16", "Zughy-32", "mail24"],
                          "use": "aseprite_create_sprite palette_preset=NAME, or aseprite_palette action=set preset=NAME. action=get_preset shows the colors."})]
        name, hexes = C.find_preset(_str(a, "preset"), exe)
        if not hexes:
            raise ToolError(f"preset '{a.get('preset')}' not found. Available: {', '.join(sorted(ps))}")
        return [_txt({"preset": name, "count": len(hexes), "colors": hexes})]
    if action == "generate_ramp":
        bases = a.get("base")
        if isinstance(bases, str):
            bases = [b for b in bases.replace(";", ",").split(",") if b.strip()]
        if not isinstance(bases, list) or not bases:
            raise ToolError("generate_ramp needs 'base': a color like '#c0392b' (or several, comma separated)")
        steps = _int(a, "steps", 5, lo=2, hi=12)
        shift = _num(a, "hue_shift", 18, lo=0, hi=90)
        ramps = {}
        try:
            for b in bases[:16]:
                ramps[b.strip()] = C.ramp(b.strip(), steps, shift)
        except C.ColorError as e:
            raise ToolError(str(e))
        flat = []
        for r in ramps.values():
            for c in r:
                if c not in flat:
                    flat.append(c)
        return [_txt({"ramps_dark_to_light": ramps, "all_colors": flat,
                      "use": "Pass all_colors (plus an outline color) as palette_colors to aseprite_create_sprite, or aseprite_palette action=set colors=[...]. Use a ramp directly in draw ops 'gradient' / 'ramp_shift'."})]

    p = _path(a)
    if action == "get":
        run = execute(p, [], mutate=False)
        info = run.info or {}
        return [_txt({"path": J.rel(p), "color_mode": info.get("color_mode"), "palette_size": info.get("palette_size"),
                      "palette_index_to_color": {str(i): c for i, c in enumerate(_lst(info.get("palette")))}})]
    kw = {"action": action}
    mutate = True
    if action in ("set", "add"):
        pal, pal_name = _palette_arg(a)
        if not pal:
            raise ToolError(f"palette {action} needs 'preset' (name) or 'colors' (list of '#RRGGBB')")
        kw["colors"] = pal
    elif action == "reduce_colors":
        kw["max_colors"] = _int(a, "max_colors", lo=2, hi=256)
    elif action == "snap_to_palette":
        kw["keep_alpha"] = _bool(a, "keep_alpha", False)
    elif action == "save":
        try:
            outp = J.resolve(a.get("output"), exts={".gpl", ".pal", ".png", ".aseprite"}, what="output")
        except J.JailError as e:
            raise ToolError(str(e))
        outp.parent.mkdir(parents=True, exist_ok=True)
        kw["out"] = str(outp)
        kw["out_rel"] = J.rel(outp)
        mutate = False
    run = execute(p, [("palette", kw)], mutate=mutate, render={"frames": [1]} if mutate else None)
    st = run.step(run.first_user_step)
    out = {"path": J.rel(p), "done": f"palette {action}"}
    for k in ("added", "pixels_changed", "saved"):
        if st.get(k) is not None:
            out[k] = st[k]
    pal = _lst((run.info or {}).get("palette"))
    out["palette_size"] = len(pal)
    out["palette"] = pal[:64]
    content = [_txt(out)]
    if action in ("snap_to_palette", "reduce_colors") and run.frames:
        png, pinfo = _preview_content(run)
        content.append(_img(png))
    return content


ANCHORS = {
    "top_left": (0, 0), "top": (0.5, 0), "top_right": (1, 0), "left": (0, 0.5), "center": (0.5, 0.5),
    "right": (1, 0.5), "bottom_left": (0, 1), "bottom": (0.5, 1), "bottom_right": (1, 1),
}


def h_transform(a):
    action = _enum(a, "action", ("resize_canvas", "crop", "trim", "scale", "flip", "rotate", "color_mode"))
    kw = {"action": action}
    if action == "resize_canvas":
        kw["width"] = _int(a, "width", None, lo=1, hi=MAX_SIDE)
        kw["height"] = _int(a, "height", None, lo=1, hi=MAX_SIDE)
        if kw["width"] is None and kw["height"] is None:
            raise ToolError("resize_canvas needs 'width' and/or 'height'")
        anchor = _enum(a, "anchor", tuple(ANCHORS), "center")
        kw["ax"], kw["ay"] = ANCHORS[anchor]
    elif action == "crop":
        kw["x"], kw["y"] = _int(a, "x"), _int(a, "y")
        kw["width"], kw["height"] = _int(a, "width", lo=1, hi=MAX_SIDE), _int(a, "height", lo=1, hi=MAX_SIDE)
    elif action == "trim":
        kw["padding"] = _int(a, "padding", 0, lo=0, hi=64)
    elif action == "scale":
        kw["factor"] = _int(a, "factor", lo=2, hi=16)
    elif action == "flip":
        kw["axis"] = _enum(a, "axis", ("horizontal", "vertical"))
    elif action == "rotate":
        ang = _int(a, "angle")
        if ang not in (90, 180, 270, -90):
            raise ToolError("'angle' must be 90, 180, 270 or -90 (clockwise degrees)")
        kw["angle"] = ang
    else:
        kw["color_mode"] = _enum(a, "color_mode", ("rgb", "indexed", "gray"))
    p, run = _simple_mutation(a, "transform", kw, preview_frame=1)
    st = run.step(run.first_user_step)
    if (st.get("width") or 0) > MAX_SIDE * 2 or (st.get("height") or 0) > MAX_SIDE * 2:
        run.warnings.append("the sprite is now very large; previews will be downsampled")
    out = {"path": J.rel(p), "done": f"transform {action}", "size": [st.get("width"), st.get("height")],
           "color_mode": st.get("color_mode")}
    if run.warnings:
        out["warnings"] = run.warnings
    content = [_txt(out)]
    if run.frames:
        png, pinfo = _preview_content(run)
        content.append(_img(png))
    return content


def h_export(a):
    p = _path(a)
    kind = _enum(a, "kind", ("png", "gif", "sheet", "frames", "layers"))
    scale = _int(a, "scale", 1, lo=1, hi=32)
    stem = p.with_suffix("")
    default_out = {"png": f"{stem.name}.png" if p.suffix.lower() != ".png" else f"{stem.name}_export.png",
                   "gif": f"{stem.name}.gif", "sheet": f"{stem.name}_sheet.png", "frames": f"{stem.name}_", "layers": f"{stem.name}_"}[kind]
    out_raw = a.get("output") or str(Path(J.rel(p)).parent / default_out)
    kw = {"fmt": kind, "scale": scale, "layers": _str_list(a, "layers"), "tag": _str(a, "tag", None),
          "from": _int(a, "from_frame", None, lo=1), "to": _int(a, "to_frame", None, lo=1)}
    try:
        if kind in ("frames", "layers"):
            base = J.resolve(str(out_raw) + "000.png", exts={".png"}, what="output")
            kw["out_prefix"] = str(base)[:-7]
            base.parent.mkdir(parents=True, exist_ok=True)
        else:
            ext = {".gif"} if kind == "gif" else {".png"}
            outp = J.resolve(out_raw, exts=ext, what="output")
            if outp == p:
                raise ToolError("'output' must differ from the source file")
            outp.parent.mkdir(parents=True, exist_ok=True)
            kw["out"] = str(outp)
    except J.JailError as e:
        raise ToolError(str(e))
    if kind in ("png", "layers"):
        kw["frame"] = _int(a, "frame", 1, lo=1)
    if kind == "sheet":
        kw["sheet_type"] = _enum(a, "sheet_type", ("horizontal", "vertical", "rows", "columns", "packed"), "horizontal")
        kw["columns"] = _int(a, "columns", None, lo=1, hi=256)
        kw["border_padding"] = _int(a, "padding", 0, lo=0, hi=64)
        kw["shape_padding"] = kw["border_padding"]
        if _bool(a, "data", False):
            kw["data_out"] = str(Path(kw["out"]).with_suffix(".json"))
            kw["data_format"] = _enum(a, "data_format", ("json_hash", "json_array"), "json_hash")
    run = execute(p, [("export", kw)], mutate=False, timeout=180.0)
    files = []
    for f in _lst(run.step(run.first_user_step).get("files")):
        fp = Path(f)
        files.append({"path": J.rel(fp), "bytes": fp.stat().st_size if fp.is_file() else None})
    missing = [f["path"] for f in files if f["bytes"] is None]
    if missing or not files:
        raise ToolError(f"Aseprite reported the export but these files are missing: {missing or '(none listed)'}")
    out = {"source": J.rel(p), "kind": kind, "scale": scale, "files": files, "workspace": str(J.workspace())}
    if scale == 1 and kind in ("png", "gif"):
        out["tip"] = "scale=1 is tiny on modern screens; scale 4-8 is usual for sharing."
    return [_txt(out)]


def h_import_image(a):
    try:
        src = J.resolve(a.get("source"), exts=J.IMAGE_EXTS, must_exist=True, what="source")
    except J.JailError as e:
        raise ToolError(str(e))
    mode = _enum(a, "mode", ("new_sprite", "layer", "frames"))
    if mode == "new_sprite":
        p = _path(a, exts=J.SPRITE_EXTS, must_exist=False)
        if p.exists() and not _bool(a, "overwrite", False):
            raise ToolError(f"'{J.rel(p)}' already exists; pass overwrite=true or another path")
        job_steps = [("open", dict(path=str(src), one_frame=_one_frame(src)))]
        run = execute(p, job_steps, mutate=True, create=True, render={"frames": [1]})
    elif mode == "layer":
        p = _path(a)
        kw = dict(source=str(src), name=_str(a, "layer", "reference"), x=_int(a, "x", 0), y=_int(a, "y", 0),
                  frame=_int(a, "frame", 1, lo=1), opacity=_int(a, "opacity", None, lo=0, hi=255))
        run = execute(p, [("import_layer", kw)], mutate=True, render={"frames": [kw["frame"]]})
    else:
        p = _path(a, exts=J.SPRITE_EXTS, must_exist=False)
        if p.exists() and not _bool(a, "overwrite", False):
            raise ToolError(f"'{J.rel(p)}' already exists; pass overwrite=true or another path")
        tw, th = _int(a, "tile_width", lo=1, hi=MAX_SIDE), _int(a, "tile_height", lo=1, hi=MAX_SIDE)
        steps = [("create", dict(width=tw, height=th, color_mode="rgb", layers=[_str(a, "layer", "Layer 1")],
                                 frames=1, duration_ms=_int(a, "frame_duration_ms", 100, lo=10, hi=60000))),
                 ("import_frames", dict(source=str(src), tile_w=tw, tile_h=th, layer=None,
                                        skip_empty=_bool(a, "skip_empty", True))),
                 ("palette", dict(action="from_sprite"))]
        run = execute(p, steps, mutate=True, create=True, render={"frames": [1]})
    out = {"path": J.rel(p), "imported_from": J.rel(src), "info": _info_public(run.info)}
    if run.warnings:
        out["warnings"] = run.warnings
    content = [_txt(out)]
    if run.frames:
        png, _ = _preview_content(run)
        content.append(_img(png))
    return content


def h_undo(a):
    p = _path(a, must_exist=False)
    steps = _int(a, "steps", 1, lo=1, hi=HISTORY_KEEP)
    snaps = _snapshots(p)
    if not snaps:
        raise ToolError(f"no undo history for '{J.rel(p)}'")
    if steps > len(snaps):
        raise ToolError(f"only {len(snaps)} undo step(s) are available for '{J.rel(p)}'")
    target = snaps[-steps]
    shutil.copy2(target, p)
    live.signal(p)
    for s in snaps[-steps:]:
        _drop(s)
    out = {"path": J.rel(p), "reverted_steps": steps, "undo_steps_left": len(snaps) - steps}
    content = [_txt(out)]
    if _bool(a, "preview", True):
        try:
            run = execute(p, [], mutate=False, render={"frames": [1]})
            png, _ = _preview_content(run)
            if png:
                content.append(_img(png))
        except ToolError:
            pass
    return content


def h_open_in_app(a):
    p = _path(a)
    try:
        exe = find_exe()
    except AsepriteError as e:
        raise ToolError(str(e))
    if live.enabled() and live.connected():
        seq = live.signal(p)
        if seq and live.acked(seq, wait=3.0):
            return [_txt({"opened": J.rel(p), "note": "Shown in the already open Aseprite window (live view)."})]
    flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    try:
        subprocess.Popen([str(exe), str(p)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, creationflags=flags, close_fds=True, cwd=str(p.parent))
    except OSError as e:
        raise ToolError(f"could not start Aseprite: {e}")
    return [_txt({"opened": J.rel(p), "note": "Aseprite is opening the file for the user. Later tool edits are written to disk; the open window does not reload automatically (File > Open again, or call this tool again)."})]


def h_tilemap(a):
    action = _enum(a, "action", ("convert", "get", "set_map", "export_tileset", "to_layer"))
    kw = {"action": action, "layer": _str(a, "layer", None), "frame": _int(a, "frame", 1, lo=1)}
    mutate = action in ("convert", "set_map", "to_layer")
    if action == "convert":
        kw["tile_w"] = _int(a, "tile_width", lo=1, hi=512)
        kw["tile_h"] = _int(a, "tile_height", lo=1, hi=512)
    elif action == "set_map":
        rows = a.get("rows")
        if (not isinstance(rows, list) or not rows or not all(
                isinstance(r, list) and r and all(isinstance(v, int) and not isinstance(v, bool) for v in r) for r in rows)):
            raise ToolError("set_map needs 'rows': a list of rows, each a list of tile indices (0 = empty, -1 = leave unchanged), e.g. [[1,1,2],[3,0,3]]")
        kw["rows"] = rows
        kw["x"], kw["y"] = _int(a, "x", 0, lo=0), _int(a, "y", 0, lo=0)
    elif action == "export_tileset":
        p0 = _path(a)
        try:
            outp = J.resolve(a.get("output") or (str(Path(J.rel(p0)).with_suffix("")) + "_tileset.png"), exts={".png"}, what="output")
        except J.JailError as e:
            raise ToolError(str(e))
        outp.parent.mkdir(parents=True, exist_ok=True)
        kw["out"] = str(outp)
    p = _path(a)
    run = execute(p, [("tilemap", kw)], mutate=mutate, render={"frames": [kw["frame"]]} if mutate else None)
    st = run.step(run.first_user_step)
    out = {"path": J.rel(p), "done": f"tilemap {action}", "tile_size": st.get("tile_size"),
           "tile_count": st.get("tile_count"), "grid_cols_rows": st.get("grid"),
           "map": [" ".join(str(v) for v in _lst(r)) for r in _lst(st.get("map"))],
           "note": "map rows list tile indices left to right; 0 = empty. Tile N is the Nth unique tile found (reading order) when the layer was converted."}
    if action == "export_tileset":
        out["file"] = J.rel(Path(kw["out"]))
    if run.warnings:
        out["warnings"] = run.warnings
    content = [_txt(out)]
    if run.frames:
        png, _ = _preview_content(run)
        content.append(_img(png))
    return content


def h_slice(a):
    action = _enum(a, "action", ("add", "delete", "list"))
    kw = {"action": action}
    if action != "list":
        kw["name"] = _str(a, "name", maxlen=64)
    if action == "add":
        kw["x"], kw["y"] = _int(a, "x"), _int(a, "y")
        kw["w"], kw["h"] = _int(a, "w", lo=1), _int(a, "h", lo=1)
        kw["center"] = _int_list(a, "center", n=4)
        kw["pivot"] = _int_list(a, "pivot", n=2)
        if a.get("color") is not None:
            kw["color"] = C.parse_rgba(a["color"]) if isinstance(a["color"], str) else None
    p = _path(a)
    run = execute(p, [("slice", kw)], mutate=action != "list")
    return [_txt({"path": J.rel(p), "done": f"slice {action}", "slices": _lst(run.step(run.first_user_step).get("slices"))})]


def h_live(a):
    action = _enum(a, "action", ("status", "install", "uninstall"), "status")
    if action == "install":
        try:
            d = live.install()
        except (RuntimeError, OSError) as e:
            raise ToolError(str(e))
        return [_txt({"installed": str(d), "next": "The user must restart Aseprite once (close and reopen it). After that every change made by these tools shows up in the open Aseprite window automatically.",
                      "connected": live.connected()})]
    if action == "uninstall":
        live.uninstall()
        return [_txt({"uninstalled": True, "note": "Takes effect the next time Aseprite starts."})]
    return [_txt({"installed": live.installed(), "connected_to_open_aseprite": live.connected(),
                  "how_it_works": "When installed and Aseprite is open, sprites changed by these tools are reloaded in the Aseprite window automatically (files with unsaved manual edits are left alone).",
                  "next": None if live.installed() else "aseprite_live action=install, then the user restarts Aseprite."})]


# ============================================================ schemas
def _schema(props, required=()):
    return {"type": "object", "properties": props, "required": list(required), "additionalProperties": False}


P_PATH = {"type": "string", "description": "Sprite file, relative to the workspace (e.g. 'hero.aseprite' or 'tiles/grass.aseprite')."}
P_FRAME = {"type": "integer", "description": "Frame number, starting at 1. Default 1.", "minimum": 1}
P_FRAMES = {"type": "array", "items": {"type": "integer", "minimum": 1}, "description": "Frame numbers (1-based)."}
P_LAYERS = {"type": "array", "items": {"type": "string"}, "description": "Only show these layers (default: all visible layers)."}
P_COLOR_LIST = {"type": "array", "items": {"type": "string"}, "description": "Colors as '#RRGGBB'."}
P_BG = {"type": "string", "description": "'checker' (default, shows transparency) or a '#RRGGBB' backdrop to judge the art against a game background."}

_OP_ITEM = {
    "type": "object",
    "description": "One drawing operation. 'op' selects it; the other fields depend on the op (see tool description).",
    "properties": {
        "op": {"type": "string", "enum": list(OP_NAMES)},
        "x": {"type": "integer"}, "y": {"type": "integer"}, "w": {"type": "integer"}, "h": {"type": "integer"},
        "x1": {"type": "integer"}, "y1": {"type": "integer"}, "x2": {"type": "integer"}, "y2": {"type": "integer"},
        "cx": {"type": "number"}, "cy": {"type": "number"}, "r": {"type": "integer"},
        "dx": {"type": "integer"}, "dy": {"type": "integer"},
        "color": {"type": "string", "description": "'#RRGGBB', '#RRGGBBAA', 'transparent', 'pal:N'; 'auto' for outline."},
        "outline": {"type": "string"}, "from": {"type": "string"}, "to": {"type": "string"},
        "dst": {"type": "array", "items": {"type": "integer"}, "description": "copy: destination [x,y]"},
        "fill": {"type": "boolean"},
        "rows": {"type": "array", "items": {"type": "string"}, "description": "grid: one string per pixel row."},
        "legend": {"type": "object", "additionalProperties": {"type": "string"}, "description": "grid: character -> color."},
        "points": {"type": "array", "items": {"type": "array", "items": {"type": "integer"}}, "description": "[[x,y],...]"},
        "colors": {"type": "array", "items": {"type": "string"}}, "ramp": {"type": "array", "items": {"type": "string"}},
        "only_on": {"type": "array", "items": {"type": "string"}}, "outside": {"type": "array", "items": {"type": "string"}},
        "mask": {"type": "string", "enum": ["inside", "outside", "all"]},
        "clip": {"type": "array", "items": {"type": "integer"}, "description": "[x,y,w,h]"},
        "src": {"type": "array", "items": {"type": "integer"}, "description": "copy: [x,y,w,h]"},
        "blend": {"type": "boolean"}, "layer": {"type": "string"}, "frame": {"type": "integer"},
        "thickness": {"type": "integer"}, "corner": {"type": "integer"}, "closed": {"type": "boolean"},
        "tolerance": {"type": "integer"}, "contiguous": {"type": "boolean"}, "diagonal": {"type": "boolean"},
        "direction": {"type": "string"}, "dither": {"type": "string"}, "dither_width": {"type": "number"},
        "radius": {"type": "number"}, "pattern": {"type": "string"}, "density": {"type": "number"},
        "steps": {"type": "integer"}, "mode": {"type": "string"}, "corners": {"type": "boolean"},
        "darken": {"type": "number"}, "snap": {"type": "boolean"}, "side": {"type": "string"},
        "depth": {"type": "integer"}, "wrap": {"type": "boolean"}, "axis": {"type": "string"},
        "turns": {"type": "integer"}, "center": {"type": "number"},
        "from_layer": {"type": "string"}, "from_frame": {"type": "integer"},
        "flip_h": {"type": "boolean"}, "flip_v": {"type": "boolean"}, "skip_transparent": {"type": "boolean"},
        "hue": {"type": "number"}, "saturation": {"type": "number"}, "lightness": {"type": "number"},
        "contrast": {"type": "number"}, "invert": {"type": "boolean"},
        "a": {"type": "integer"}, "b": {"type": "integer"}, "top": {"type": "string"}, "left": {"type": "string"}, "right": {"type": "string"},
        "font": {"type": "string", "enum": ["normal", "tiny"]}, "align": {"type": "string", "enum": ["left", "center", "right"]},
        "spacing": {"type": "integer"}, "line_spacing": {"type": "integer"}, "max_width": {"type": "integer"},
        "bold": {"type": "boolean"}, "shadow": {"type": "string"},
        "code": {"type": "string"}, "seed": {"type": "integer"}, "text": {"type": "string"}, "scale": {"type": "integer"},
    },
    "required": ["op"],
}

DRAW_DESC = """Draw on one layer of a sprite. Runs a list of ops in order in ONE call, saves, and returns a zoomed preview (pixel grid + coordinate rulers + real-size thumbnails) plus a lint digest. Batch many ops per call.
Coordinates: pixels, origin top-left. Colors: '#RRGGBB', '#RRGGBBAA', 'transparent', 'pal:N'.
Ops (fields; ? = optional):
- grid {x,y,rows[],legend{char:color},scale?} - rows of characters, one char per pixel; '.' and ' ' are skipped. Most precise way to draw. Example: {"op":"grid","x":4,"y":2,"legend":{"#":"#1a1c2c","o":"#f4b41b"},"rows":[".##.","#oo#","#oo#",".##."]}
- pixels {points[[x,y]],color} | text {x,y,text,color,font?,align?,outline?,shadow?,bold?,max_width?,scale?} pixel font with lower case and Turkish letters
- line {x1,y1,x2,y2,color,thickness?} | polyline {points,color,closed?} | polygon {points,color,fill?,outline?}
- rect {x,y,w,h,color,fill?,outline?,corner?} | ellipse {x,y,w,h,color,fill?,outline?} | circle {cx,cy,r,color,fill?,outline?}
- fill {x,y,color,tolerance?,contiguous?} | replace_color {from,to,tolerance?} | clear {x?,y?,w?,h?}
- gradient {colors[],direction,dither?,x?,y?,w?,h?} (stepped bands) | dither {color,pattern,density} | ramp_shift {ramp[],steps}
- outline {color|'auto',mode?,corners?} | edge_light {side,color,depth?,outside?[]} (rim highlight/shadow)
- shift {dx,dy,wrap?} | flip {axis} | rotate {turns} | mirror {axis,from,center?} | copy {src[x,y,w,h],dst[x,y],from_layer?,from_frame?,flip_h?}
- adjust {hue?,saturation?,lightness?,contrast?,invert?,snap?} recolor existing pixels (palette swaps, night/damage variants; snap=true keeps it on the palette)
- iso_box {x,y,a,b,h,top,left,right,outline?} clean 2:1 isometric box (x,y = top vertex; a/b = widths of the right/left top edges, even; h = wall height)
- script {code,seed?} sandboxed Lua for procedural textures
Every op also accepts: layer, frame, mask ('inside' = only on painted pixels, 'outside' = only on empty), only_on [colors], clip [x,y,w,h], blend.
Full reference with recipes: aseprite_guide topic='draw_ops' / 'shading' / 'script'."""

TOOLS = [
    ("aseprite_status", "Check that Aseprite is reachable and show the workspace folder. Call first in a session.",
     _schema({}), h_status),
    ("aseprite_guide",
     "Pixel-art know-how and tool reference. Read topic='workflow' before the first drawing of a session. Topics: workflow, principles, shading, palettes, animation, tiles, draw_ops, script, sizes, troubleshooting.",
     _schema({"topic": {"type": "string", "enum": sorted(guide.TOPICS) + ["index"], "description": "Default 'workflow'."}}), h_guide),
    ("aseprite_list_workspace", "List files in the workspace folder (sprites, exports) with sizes and available undo steps.",
     _schema({}), h_list_workspace),
    ("aseprite_create_sprite",
     "Create a new .aseprite file. Choose a small palette up front (palette_preset from aseprite_palette action=list_presets, or palette_colors) and name the layers bottom-to-top.",
     _schema({
         "path": {"type": "string", "description": "New file, relative to the workspace, ending in .aseprite."},
         "width": {"type": "integer", "minimum": 1, "maximum": MAX_SIDE, "description": "Canvas width in pixels (typical: 16, 32, 48, 64)."},
         "height": {"type": "integer", "minimum": 1, "maximum": MAX_SIDE},
         "color_mode": {"type": "string", "enum": ["rgb", "indexed", "gray"], "description": "Default 'rgb' (recommended). 'indexed' forces every color onto the palette."},
         "palette_preset": {"type": "string", "description": "Name of a palette shipped with Aseprite, e.g. 'DB32', 'PICO-8', 'EDG32'."},
         "palette_colors": {**P_COLOR_LIST, "description": "Custom palette as '#RRGGBB' strings (alternative to palette_preset)."},
         "layers": {"type": "array", "items": {"type": "string"}, "description": "Layer names from bottom to top, e.g. ['shadow','body','details','outline']. Default ['Layer 1']."},
         "frames": {"type": "integer", "minimum": 1, "maximum": 256, "description": "Number of animation frames. Default 1."},
         "frame_duration_ms": {"type": "integer", "description": "Duration of each frame. Default 100."},
         "overwrite": {"type": "boolean", "description": "Replace an existing file. Default false."},
     }, ["path", "width", "height"]), h_create_sprite),
    ("aseprite_get_info", "Sprite structure: size, color mode, layers (bottom to top) with the frames that have content, frame durations, tags, palette.",
     _schema({"path": P_PATH}, ["path"]), h_get_info),
    ("aseprite_draw", DRAW_DESC,
     _schema({
         "path": P_PATH,
         "ops": {"type": "array", "items": _OP_ITEM, "description": "Drawing operations, executed in order."},
         "layer": {"type": "string", "description": "Target layer name. Required when the sprite has more than one image layer."},
         "frame": P_FRAME,
         "frames": {**P_FRAMES, "description": "Apply the same ops to several frames."},
         "all_frames": {"type": "boolean", "description": "Apply the ops to every frame."},
         "preview": {"type": "boolean", "description": "Return a preview image. Default true."},
         "preview_region": {"type": "array", "items": {"type": "integer"}, "description": "[x,y,w,h] zoom the preview into this area."},
         "preview_scale": {"type": "integer", "description": "Zoom factor for the preview (default: auto)."},
         "lint": {"type": "boolean", "description": "Include the quality digest. Default true."},
         "compare": {"type": "boolean", "description": "Also return a BEFORE | AFTER image with the changed area boxed. Use when refining existing art."},
     }, ["path", "ops"]), h_draw),
    ("aseprite_preview",
     "Render the sprite to an image you can look at. mode='frame': one frame zoomed with pixel grid, coordinate rulers and 1X/2X real-size thumbnails. mode='sheet': all frames side by side (animation check). mode='tiled': 3x3 repetition (seamless tile check). mode='onion': a frame with the previous frame as a red ghost (check motion between frames). mode='compare': a reference image next to the sprite. mode='set': several sprites (path + paths) at one scale on one backdrop with per-sprite stats - check that characters, enemies and items look like they belong to the same game.",
     _schema({
         "path": P_PATH, "mode": {"type": "string", "enum": ["frame", "sheet", "tiled", "onion", "compare", "set"], "description": "Default 'frame'."},
         "paths": {"type": "array", "items": {"type": "string"}, "description": "set mode: the other sprites to show next to 'path' (up to 11)."},
         "reference": {"type": "string", "description": "compare mode: image or sprite in the workspace to show next to this sprite."},
         "reference_frame": {"type": "integer"},
         "frame": P_FRAME, "frames": {**P_FRAMES, "description": "sheet mode: which frames (default all)."},
         "layers": P_LAYERS,
         "region": {"type": "array", "items": {"type": "integer"}, "description": "frame mode: [x,y,w,h] to zoom into."},
         "scale": {"type": "integer", "description": "frame mode: zoom factor (default auto)."},
         "grid": {"type": "boolean", "description": "frame mode: draw the pixel grid. Default true."},
         "background": P_BG,
     }, ["path"]), h_preview),
    ("aseprite_read_pixels",
     "Exact pixel read-back as a text grid: one character per pixel with a legend (char -> color) and x/y coordinates. Use it to locate features precisely before editing; rows + legend can be fed back into a draw 'grid' op.",
     _schema({
         "path": P_PATH, "frame": P_FRAME,
         "layer": {"type": "string", "description": "Read only this layer (default: all visible layers flattened)."},
         "region": {"type": "array", "items": {"type": "integer"}, "description": "[x,y,w,h]; required for canvases larger than ~128x128."},
     }, ["path"]), h_read_pixels),
    ("aseprite_analyze",
     "Pixel-art lint: color count and usage, near-duplicate colors, off-palette colors, semi-transparent pixels, orphan pixels (with coordinates), content bounds/margins, contrast; for animations also empty/identical frames and baseline jitter. Each issue names its fix. Run before declaring the art finished.",
     _schema({"path": P_PATH, "frames": {**P_FRAMES, "description": "Default: all frames."}, "layers": P_LAYERS}, ["path"]), h_analyze),
    ("aseprite_layer",
     "Manage layers. actions: add, add_group, delete, rename, set (opacity/visible/blend_mode), move (above/below/parent/index), duplicate, merge_down, flatten (merge every layer into one; no name needed).",
     _schema({
         "path": P_PATH,
         "action": {"type": "string", "enum": ["add", "add_group", "delete", "rename", "set", "move", "duplicate", "merge_down", "flatten"]},
         "name": {"type": "string", "description": "Layer to act on (or the new layer's name for add)."},
         "new_name": {"type": "string"},
         "opacity": {"type": "integer", "minimum": 0, "maximum": 255},
         "visible": {"type": "boolean"},
         "blend_mode": {"type": "string", "enum": list(BLENDS)},
         "above": {"type": "string", "description": "Place directly above this layer."},
         "below": {"type": "string", "description": "Place directly below this layer."},
         "parent": {"type": "string", "description": "Group layer to put it in."},
         "index": {"type": "integer", "description": "move: stack position, 1 = bottom."},
     }, ["path", "action"]), h_layer),
    ("aseprite_frame",
     "Manage animation frames. add (count, after, copy_from = duplicate that frame's content), delete (frames), set_duration (duration_ms, frames or all), copy (copy_from -> frames, overwriting them).",
     _schema({
         "path": P_PATH, "action": {"type": "string", "enum": ["add", "delete", "set_duration", "copy"]},
         "count": {"type": "integer", "description": "add: how many frames. Default 1."},
         "after": {"type": "integer", "description": "add: insert after this frame (default: at the end; 0 = at the start)."},
         "copy_from": {"type": "integer", "description": "add/copy: source frame whose content is copied."},
         "frames": P_FRAMES, "duration_ms": {"type": "integer", "description": "Frame duration in milliseconds."},
     }, ["path", "action"]), h_frame),
    ("aseprite_cel",
     "Per-layer, per-frame content (cels). copy (layer, from_frame -> frames, optional to_layer and dx/dy offset), clear, move (dx, dy: nudge the layer's content on those frames - cheap way to animate bobbing), set_opacity, link (from_frame -> later frames share ONE image, so editing one edits all; ideal for parts that never change). oscillate (amplitude_x/y, period, phase: sine bobbing/hovering/breathing over the frames, added to current positions), tween (dx, dy reached on the last frame, easing; optional opacity_from/opacity_to: slides, jumps, fades). Use layers=[...] or all_layers=true to act on several layers in one call.",
     _schema({
         "path": P_PATH, "action": {"type": "string", "enum": ["copy", "clear", "move", "set_opacity", "link", "tween", "oscillate"]},
         "layers": {"type": "array", "items": {"type": "string"}, "description": "Act on several layers at once (instead of 'layer')."},
         "all_layers": {"type": "boolean", "description": "Act on every image layer."},
         "amplitude_x": {"type": "number"}, "amplitude_y": {"type": "number", "description": "oscillate: pixels of sine motion."},
         "period": {"type": "number", "description": "oscillate: frames per full cycle (default: number of frames given)."},
         "phase": {"type": "number", "description": "oscillate: 0-1 fraction of a cycle to start at (offset layers for follow-through)."},
         "easing": {"type": "string", "enum": ["linear", "ease_in", "ease_out", "ease_in_out"]},
         "opacity_from": {"type": "integer"}, "opacity_to": {"type": "integer"},
         "layer": {"type": "string"}, "frames": P_FRAMES, "all_frames": {"type": "boolean"},
         "from_frame": {"type": "integer"}, "to_layer": {"type": "string"},
         "dx": {"type": "integer"}, "dy": {"type": "integer"}, "opacity": {"type": "integer", "minimum": 0, "maximum": 255},
     }, ["path", "action"]), h_cel),
    ("aseprite_tag", "Named animation ranges (idle, walk...). actions: add (name, from_frame, to_frame, direction), set, delete.",
     _schema({
         "path": P_PATH, "action": {"type": "string", "enum": ["add", "delete", "set"]}, "name": {"type": "string"},
         "new_name": {"type": "string"}, "from_frame": {"type": "integer"}, "to_frame": {"type": "integer"},
         "direction": {"type": "string", "enum": ["forward", "reverse", "pingpong", "pingpong_reverse"]},
         "repeats": {"type": "integer", "description": "0 = loop forever."}, "color": {"type": "string"},
     }, ["path", "action", "name"]), h_tag),
    ("aseprite_palette",
     "Palettes. Without a file: list_presets, get_preset (preset), generate_ramp (base color(s), steps, hue_shift -> hue-shifted dark-to-light ramps). With path: get, set (preset or colors), add (colors), from_sprite (palette = colors used), snap_to_palette (force every pixel onto the palette), reduce_colors (max_colors), save (output .gpl). from_image (source, max_colors, optional path): extract a palette from a reference image.",
     _schema({
         "action": {"type": "string", "enum": ["list_presets", "get_preset", "generate_ramp", "get", "set", "add", "from_sprite", "snap_to_palette", "reduce_colors", "save", "from_image"]},
         "source": {"type": "string", "description": "from_image: image in the workspace to extract a palette from (max_colors, default 16)."},
         "path": P_PATH, "preset": {"type": "string", "description": "Preset palette name, e.g. 'DB32'."},
         "colors": P_COLOR_LIST,
         "base": {"type": "string", "description": "generate_ramp: base color '#RRGGBB' (several allowed, comma separated)."},
         "steps": {"type": "integer", "description": "generate_ramp: colors per ramp, 2-12. Default 5."},
         "hue_shift": {"type": "number", "description": "generate_ramp: degrees of hue shift at the ends. Default 18."},
         "max_colors": {"type": "integer"}, "keep_alpha": {"type": "boolean"},
         "output": {"type": "string", "description": "save: output file (.gpl) relative to the workspace."},
     }, ["action"]), h_palette),
    ("aseprite_transform",
     "Whole-sprite transforms. resize_canvas (width/height + anchor; adds or removes margin without scaling the art), crop (x,y,width,height), trim (padding), scale (integer factor, nearest-neighbour), flip (axis), rotate (angle 90/180/270), color_mode (rgb/indexed/gray).",
     _schema({
         "path": P_PATH, "action": {"type": "string", "enum": ["resize_canvas", "crop", "trim", "scale", "flip", "rotate", "color_mode"]},
         "width": {"type": "integer"}, "height": {"type": "integer"}, "x": {"type": "integer"}, "y": {"type": "integer"},
         "anchor": {"type": "string", "enum": list(ANCHORS), "description": "resize_canvas: where the existing art stays. Default center."},
         "padding": {"type": "integer"}, "factor": {"type": "integer"},
         "axis": {"type": "string", "enum": ["horizontal", "vertical"]}, "angle": {"type": "integer"},
         "color_mode": {"type": "string", "enum": ["rgb", "indexed", "gray"]},
     }, ["path", "action"]), h_transform),
    ("aseprite_export",
     "Export for sharing or game engines. kind: png (one frame), gif (animation), sheet (sprite sheet PNG, data=true adds JSON with frame rects/durations/tags), frames (numbered PNGs), layers (one PNG per layer of a frame, for engines that assemble parts). Use scale 4-8 for images meant to be viewed.",
     _schema({
         "path": P_PATH, "kind": {"type": "string", "enum": ["png", "gif", "sheet", "frames", "layers"]},
         "output": {"type": "string", "description": "Output file relative to the workspace (default: next to the source). For kind='frames' this is a name prefix."},
         "scale": {"type": "integer", "minimum": 1, "maximum": 32, "description": "Integer upscale. Default 1."},
         "frame": P_FRAME, "tag": {"type": "string", "description": "Only the frames of this tag."},
         "from_frame": {"type": "integer"}, "to_frame": {"type": "integer"}, "layers": P_LAYERS,
         "sheet_type": {"type": "string", "enum": ["horizontal", "vertical", "rows", "columns", "packed"]},
         "columns": {"type": "integer"}, "padding": {"type": "integer"},
         "data": {"type": "boolean", "description": "sheet: also write a .json next to the PNG."},
         "data_format": {"type": "string", "enum": ["json_hash", "json_array"]},
     }, ["path", "kind"]), h_export),
    ("aseprite_import_image",
     "Bring an existing image from the workspace into Aseprite. mode: new_sprite (image -> .aseprite), layer (add the image as a new layer of an existing sprite, e.g. a reference), frames (cut a sprite sheet into animation frames using tile_width/tile_height).",
     _schema({
         "source": {"type": "string", "description": "Image file in the workspace (.png, .gif, .bmp, .jpg...)."},
         "mode": {"type": "string", "enum": ["new_sprite", "layer", "frames"]},
         "path": {"type": "string", "description": "Target .aseprite file (created for new_sprite/frames, existing for layer)."},
         "layer": {"type": "string", "description": "Name for the new layer."},
         "x": {"type": "integer"}, "y": {"type": "integer"}, "frame": P_FRAME,
         "opacity": {"type": "integer", "minimum": 0, "maximum": 255},
         "tile_width": {"type": "integer"}, "tile_height": {"type": "integer"},
         "skip_empty": {"type": "boolean"}, "frame_duration_ms": {"type": "integer"}, "overwrite": {"type": "boolean"},
     }, ["source", "mode", "path"]), h_import_image),
    ("aseprite_tilemap",
     "Tilemaps for level/tile work. Workflow: draw tiles on a normal layer laid out on a grid -> action=convert (layer, tile_width, tile_height) turns that layer into a tilemap and builds a tileset from the unique tiles -> action=get shows the map as tile indices -> aseprite_transform resize_canvas for a bigger level -> action=set_map (rows of tile indices at tile offset x,y) composes it -> action=export_tileset writes the tiles as a PNG strip. To repaint tiles: action=to_layer turns the tilemap back into a normal layer, draw, then convert again.",
     _schema({
         "path": P_PATH, "action": {"type": "string", "enum": ["convert", "get", "set_map", "export_tileset", "to_layer"]},
         "layer": {"type": "string"}, "frame": P_FRAME,
         "tile_width": {"type": "integer"}, "tile_height": {"type": "integer"},
         "rows": {"type": "array", "items": {"type": "array", "items": {"type": "integer"}},
                  "description": "set_map: rows of tile indices; 0 = empty, -1 = keep."},
         "x": {"type": "integer", "description": "set_map: column offset in tiles."},
         "y": {"type": "integer", "description": "set_map: row offset in tiles."},
         "output": {"type": "string"},
     }, ["path", "action"]), h_tilemap),
    ("aseprite_slice",
     "Named rectangles stored in the sprite (hitboxes, UI 9-slice regions, pivots); exported in the sprite-sheet JSON. actions: add (name,x,y,w,h, optional center [x,y,w,h] for 9-slice and pivot [x,y]), delete, list.",
     _schema({
         "path": P_PATH, "action": {"type": "string", "enum": ["add", "delete", "list"]}, "name": {"type": "string"},
         "x": {"type": "integer"}, "y": {"type": "integer"}, "w": {"type": "integer"}, "h": {"type": "integer"},
         "center": {"type": "array", "items": {"type": "integer"}}, "pivot": {"type": "array", "items": {"type": "integer"}},
         "color": {"type": "string"},
     }, ["path", "action"]), h_slice),
    ("aseprite_live",
     "Live view in the user's open Aseprite window. action=install adds a small local extension to Aseprite (user restarts Aseprite once); from then on every edit made by these tools is reloaded in the open window automatically. action=status tells whether it is installed/connected. action=uninstall removes it. Offer this when the user wants to watch the drawing happen.",
     _schema({"action": {"type": "string", "enum": ["status", "install", "uninstall"]}}), h_live),
    ("aseprite_style",
     "Project style profile shared by every sprite in the workspace: palette, outline color, light direction, usual canvas size, notes. action=get (read it before starting a new sprite of an existing project), set (preset or colors, outline, light_from, width+height, strict_palette, notes), add_colors (grow the palette when a new biome/character needs it), exempt (path: a sprite that may ignore the style), clear. New sprites get the style palette by default and lint reports deviations; nothing is blocked. Keep the palette roomy (24-48 colors) so the game does not look monotonous.",
     _schema({
         "action": {"type": "string", "enum": ["get", "set", "add_colors", "exempt", "clear"]},
         "preset": {"type": "string", "description": "Palette preset name, e.g. 'DB32'."}, "colors": P_COLOR_LIST,
         "outline": {"type": "string"}, "light_from": {"type": "string", "enum": ["top_left", "top_right", "top"]},
         "width": {"type": "integer"}, "height": {"type": "integer"},
         "strict_palette": {"type": "boolean", "description": "Report off-palette colors as warnings instead of notes. Default false."},
         "notes": {"type": "string", "description": "Free text style notes (proportions, mood) for future sessions."},
         "path": {"type": "string", "description": "exempt: sprite file that may ignore the style."},
     }), h_style),
    ("aseprite_undo",
     "Revert the last change(s) made to a file by these tools (each modifying call is one step; up to 40 are kept). Returns a preview of the restored state.",
     _schema({"path": P_PATH, "steps": {"type": "integer", "minimum": 1, "description": "How many calls to revert. Default 1."},
              "preview": {"type": "boolean"}}, ["path"]), h_undo),
    ("aseprite_open_in_app",
     "Open the file in the Aseprite window so the user can look at it or edit by hand. Only use when the user asks to see/open it.",
     _schema({"path": P_PATH}, ["path"]), h_open_in_app),
]

HANDLERS = {name: fn for name, _d, _s, fn in TOOLS}
SCHEMAS = {name: sch for name, _d, sch, _f in TOOLS}

READ_ONLY = {"aseprite_status", "aseprite_guide", "aseprite_list_workspace", "aseprite_get_info",
             "aseprite_preview", "aseprite_read_pixels", "aseprite_analyze"}



def list_tools():
    out = []
    for name, desc, schema, _fn in TOOLS:
        out.append({"name": name, "description": desc, "inputSchema": schema,
                    "annotations": {"readOnlyHint": name in READ_ONLY, "openWorldHint": False}})
    return out


def call(name, args):
    fn = HANDLERS.get(name)
    if fn is None:
        raise ToolError(f"unknown tool '{name}'. Tools: {', '.join(HANDLERS)}")
    if args is None:
        args = {}
    if not isinstance(args, dict):
        raise ToolError("tool arguments must be an object")
    allowed = set(SCHEMAS[name]["properties"])
    unknown = sorted(set(args) - allowed)
    if unknown:
        raise ToolError(f"unknown parameter(s) {unknown} for {name}. Valid parameters: {sorted(allowed)}")
    return fn(args)
