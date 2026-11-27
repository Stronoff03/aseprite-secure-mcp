"""Workspace path jail.

Every file the MCP server reads or writes must live inside one workspace
folder. Paths are resolved (symlinks/junctions included) before the check so
'..' tricks and links pointing outside the workspace are rejected.
"""
from __future__ import annotations

import os
import re
from pathlib import Path

SPRITE_EXTS = {".aseprite", ".ase"}
IMAGE_EXTS = {".png", ".gif", ".bmp", ".jpg", ".jpeg", ".webp", ".tga", ".pcx"}
OPENABLE_EXTS = SPRITE_EXTS | IMAGE_EXTS
RESERVED_FILES = {"aseprite_style.json"}
INTERNAL_DIR = ".aseprite_mcp"

_RESERVED = {"con", "prn", "aux", "nul"} | {f"com{i}" for i in range(1, 10)} | {f"lpt{i}" for i in range(1, 10)}
_BAD_CHARS = re.compile(r'[<>"|?*\x00-\x1f]')


class JailError(ValueError):
    pass


def workspace() -> Path:
    raw = os.environ.get("ASEPRITE_MCP_WORKSPACE", "").strip()
    root = Path(raw) if raw else Path.home() / "Documents" / "AsepriteMCP"
    root.mkdir(parents=True, exist_ok=True)
    return Path(os.path.realpath(root))


def _inside(child: str, root: str) -> bool:
    c = os.path.normcase(child)
    r = os.path.normcase(root)
    try:
        return os.path.commonpath([c, r]) == r
    except ValueError:
        return False


def resolve(rel, *, exts=None, must_exist=False, allow_internal=False, what="path") -> Path:
    """Return an absolute path inside the workspace or raise JailError."""
    if not isinstance(rel, str) or not rel.strip():
        raise JailError(f"'{what}' must be a non-empty string (a file path relative to the workspace)")
    rel = rel.strip()
    if len(rel) > 240:
        raise JailError(f"'{what}' is too long")
    if rel.startswith("\\\\") or rel.startswith("//"):
        raise JailError("network (UNC) paths are not allowed")
    body = rel[2:] if re.match(r"^[A-Za-z]:", rel) else rel
    if ":" in body:
        raise JailError(f"'{what}' contains ':' which is not allowed")
    if _BAD_CHARS.search(body):
        raise JailError(f"'{what}' contains characters that are not allowed in file names")

    root = workspace()
    p = Path(rel)
    full = Path(os.path.realpath(p if p.is_absolute() else root / p))
    if not _inside(str(full), str(root)) or str(full) == str(root):
        raise JailError(
            f"'{rel}' is outside the workspace. Use a path relative to the workspace folder "
            f"({root}), e.g. 'hero.aseprite' or 'characters/hero.aseprite'."
        )
    for part in full.relative_to(root).parts:
        stem = part.split(".")[0].lower()
        if stem in _RESERVED or part.endswith((" ", ".")):
            raise JailError(f"'{part}' is not a valid file name on Windows")
        if part.lower() == INTERNAL_DIR and not allow_internal:
            raise JailError(f"'{INTERNAL_DIR}' is reserved for the server's undo history")
    if exts is not None and full.suffix.lower() not in exts:
        raise JailError(
            f"'{rel}' has extension '{full.suffix}'; expected one of: {', '.join(sorted(exts))}"
        )
    if must_exist and not full.is_file():
        near = sorted(
            str(f.relative_to(root)).replace("\\", "/")
            for f in root.rglob("*")
            if f.is_file() and INTERNAL_DIR not in f.parts and f.suffix.lower() in OPENABLE_EXTS
        )[:20]
        hint = ("Files in the workspace: " + ", ".join(near)) if near else "The workspace has no sprite files yet; create one with aseprite_create_sprite."
        raise JailError(f"file '{rel}' does not exist. {hint}")
    return full


def rel(path: Path) -> str:
    try:
        return str(Path(path).relative_to(workspace())).replace("\\", "/")
    except ValueError:
        return str(path)
