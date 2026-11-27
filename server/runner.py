"""Runs jobs inside Aseprite (batch mode, no window) and returns the result.

A job is a list of steps. The job is serialised to a Lua table literal and
prepended to runtime.lua, so no data is ever interpolated into Lua code.
"""
from __future__ import annotations

import json
import math
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
_RUNTIME_CACHE = None
_EXE_CACHE = None


class AsepriteError(RuntimeError):
    pass


# ------------------------------------------------------------------ Lua literal
def _lua_str(s: str) -> str:
    out = ['"']
    for b in s.encode("utf-8"):
        if b == 0x22:
            out.append('\\"')
        elif b == 0x5C:
            out.append("\\\\")
        elif 0x20 <= b < 0x7F:
            out.append(chr(b))
        else:
            out.append("\\%03d" % b)
    out.append('"')
    return "".join(out)


def to_lua(v) -> str:
    if v is None:
        return "nil"
    if v is True:
        return "true"
    if v is False:
        return "false"
    if isinstance(v, int):
        return str(v)
    if isinstance(v, float):
        if math.isnan(v) or math.isinf(v):
            raise AsepriteError("numbers must be finite")
        if v == int(v) and abs(v) < 1e15:
            return str(int(v))
        return repr(v)
    if isinstance(v, str):
        return _lua_str(v)
    if isinstance(v, (list, tuple)):
        return "{" + ",".join(to_lua(x) for x in v) + "}"
    if isinstance(v, dict):
        parts = []
        for k, x in v.items():
            if x is None:
                continue
            parts.append("[" + _lua_str(str(k)) + "]=" + to_lua(x))
        return "{" + ",".join(parts) + "}"
    raise AsepriteError(f"cannot serialise value of type {type(v).__name__}")


# ------------------------------------------------------------------ executable
def _registry_install_dirs():
    dirs = []
    try:
        import winreg
    except ImportError:
        return dirs
    roots = [
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
    ]
    for hive, key in roots:
        try:
            with winreg.OpenKey(hive, key) as k:
                for i in range(winreg.QueryInfoKey(k)[0]):
                    try:
                        with winreg.OpenKey(k, winreg.EnumKey(k, i)) as sub:
                            name = winreg.QueryValueEx(sub, "DisplayName")[0]
                            if isinstance(name, str) and name.strip().lower().startswith("aseprite"):
                                loc = winreg.QueryValueEx(sub, "InstallLocation")[0]
                                if loc:
                                    dirs.append(loc)
                    except OSError:
                        continue
        except OSError:
            continue
    return dirs


def find_exe() -> Path:
    global _EXE_CACHE
    if _EXE_CACHE and _EXE_CACHE.is_file():
        return _EXE_CACHE
    cands = []
    env = os.environ.get("ASEPRITE_EXE", "").strip().strip('"')
    if env:
        cands.append(Path(env))
    for d in _registry_install_dirs():
        cands.append(Path(d) / "Aseprite.exe")
    for base in (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)")):
        if base:
            cands.append(Path(base) / "Aseprite" / "Aseprite.exe")
            cands.append(Path(base) / "Steam" / "steamapps" / "common" / "Aseprite" / "Aseprite.exe")
    which = shutil.which("aseprite")
    if which:
        cands.append(Path(which))
    for c in cands:
        if c.is_file() and c.name.lower() in ("aseprite.exe", "aseprite"):
            _EXE_CACHE = c
            return c
    raise AsepriteError(
        "Aseprite executable not found. Set the ASEPRITE_EXE environment variable in the MCP "
        "server config to the full path of Aseprite.exe."
    )


def version() -> str:
    exe = find_exe()
    try:
        r = subprocess.run([str(exe), "--version"], capture_output=True, timeout=30,
                           stdin=subprocess.DEVNULL, creationflags=_flags())
        return r.stdout.decode("utf-8", "replace").strip() or "unknown"
    except Exception as e:  # noqa: BLE001
        return f"unknown ({e})"


def _flags() -> int:
    return getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _runtime() -> str:
    global _RUNTIME_CACHE
    if _RUNTIME_CACHE is None:
        _RUNTIME_CACHE = (HERE / "runtime.lua").read_text(encoding="utf-8")
    return _RUNTIME_CACHE


class Job:
    """A temp dir + list of steps executed in one Aseprite launch."""

    def __init__(self):
        self.dir = Path(tempfile.mkdtemp(prefix="asemcp_"))
        self.steps = []

    def add(self, kind: str, /, **kw):
        step = {"kind": kind}
        step.update({k: v for k, v in kw.items() if v is not None})
        self.steps.append(step)
        return len(self.steps) - 1

    def tmp(self, name: str) -> str:
        return str(self.dir / name)

    def run(self, timeout: float = 120.0) -> dict:
        exe = find_exe()
        result_path = self.dir / "result.json"
        job = {"result_path": str(result_path), "steps": self.steps}
        script = self.dir / "job.lua"
        script.write_text("local JOB = " + to_lua(job) + "\n" + _runtime(), encoding="utf-8", newline="\n")
        try:
            proc = subprocess.run(
                [str(exe), "-b", "--script", str(script)],
                capture_output=True, timeout=timeout, stdin=subprocess.DEVNULL,
                creationflags=_flags(), cwd=str(self.dir),
            )
        except subprocess.TimeoutExpired:
            raise AsepriteError(
                f"Aseprite did not finish within {int(timeout)} s and was stopped. "
                "If a 'script' op is involved, check it for an infinite loop."
            )
        except OSError as e:
            raise AsepriteError(f"could not start Aseprite: {e}")
        stdout = proc.stdout.decode("utf-8", "replace").strip()
        if result_path.is_file():
            try:
                res = json.loads(result_path.read_text(encoding="utf-8"))
            except ValueError as e:
                raise AsepriteError(f"could not parse Aseprite result: {e}")
        else:
            for line in stdout.splitlines():
                if line.startswith("MCPRESULT:"):
                    res = json.loads(line[len("MCPRESULT:"):])
                    break
            else:
                tail = stdout[-600:] if stdout else "(no output)"
                raise AsepriteError(f"Aseprite produced no result (exit code {proc.returncode}). Output: {tail}")
        if not isinstance(res, dict):
            raise AsepriteError("unexpected result from Aseprite")
        if not isinstance(res.get("steps"), list):
            res["steps"] = []
        if not isinstance(res.get("warnings"), list):
            res["warnings"] = []
        if not res.get("ok"):
            raise AsepriteError(str(res.get("error") or "unknown Aseprite error"))
        return res

    def cleanup(self):
        shutil.rmtree(self.dir, ignore_errors=True)
