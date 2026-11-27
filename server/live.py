"""Live view: a tiny Aseprite extension reloads sprites in the open Aseprite window
whenever the MCP server changes them. Communication is file based (no network):
the server drops an empty signal file whose NAME carries the sprite path; the
extension polls the folder listing. Nothing is read or executed from file contents."""
from __future__ import annotations

import os
import shutil
import time
from pathlib import Path

EXT_NAME = "aseprite-mcp-live"

PACKAGE_JSON = """{
  "name": "aseprite-mcp-live",
  "displayName": "MCP Live View",
  "description": "Reloads sprites in this window when the Aseprite MCP server edits them.",
  "version": "1.0.0",
  "author": { "name": "local" },
  "contributes": { "scripts": [ { "path": "./live.lua" } ] }
}
"""

LIVE_LUA = r'''-- Aseprite MCP live view. Polls a signal folder; file NAMES carry "<seq>_<encoded path>.sig".
local fs = app.fs
local dir = fs.joinPath(fs.userConfigPath, "mcp_live")
local alive = fs.joinPath(dir, "alive")
local timer = nil
local last = ""
local ticks = 0
local errlogged = false
local OK_EXT = { aseprite = true, ase = true, png = true, gif = true }

local function decode(s)
  return (s:gsub("~(%x%x)", function(h) return string.char(tonumber(h, 16)) end))
end

local function norm(p) return string.lower((p:gsub("/", "\\"))) end

local function reload(path)
  local ext = string.lower(path:match("%.([%w]+)$") or "")
  if not OK_EXT[ext] or not fs.isFile(path) then return end
  local target = nil
  for _, s in ipairs(app.sprites) do
    if norm(s.filename) == norm(path) then target = s end
  end
  if target then
    if target.isModified then return end -- never discard the user's unsaved edits
    local fr = 1
    if app.sprite == target and app.frame then fr = app.frame.frameNumber end
    target:close()
    local s = app.open(path)
    if s and fr <= #s.frames then app.frame = s.frames[fr] end
  else
    app.open(path)
  end
  app.refresh()
end

local function tick()
  ticks = ticks + 1
  if ticks % 5 == 1 then
    pcall(function() fs.removeDirectory(alive) end)
    pcall(function() fs.makeDirectory(alive) end)
  end
  local names = {}
  for _, n in ipairs(fs.listFiles(dir)) do
    if n:match("^%d+_.+%.sig$") then names[#names + 1] = n end
  end
  table.sort(names)
  local newest = {}
  local order = {}
  for _, n in ipairs(names) do
    local seq, enc = n:match("^(%d+)_(.+)%.sig$")
    if seq > last then
      if not newest[enc] then order[#order + 1] = enc end
      newest[enc] = seq
      last = seq
    end
  end
  for _, enc in ipairs(order) do
    local ok = pcall(reload, decode(enc))
    pcall(function() fs.makeDirectory(fs.joinPath(dir, "ack_" .. newest[enc] .. (ok and "" or "_err"))) end)
  end
end

function init(plugin)
  pcall(function() fs.makeAllDirectories(dir) end)
  for _, n in ipairs(fs.listFiles(dir)) do
    local seq = n:match("^(%d+)_.+%.sig$")
    if seq and seq > last then last = seq end
  end
  timer = Timer { interval = 0.4, ontick = function()
    local ok, e = pcall(tick)
    if not ok and not errlogged then
      errlogged = true
      pcall(function() fs.makeDirectory(fs.joinPath(dir, "err_" .. tostring(e):gsub("[^%w]", "_"):sub(-120))) end)
    end
  end }
  timer:start()
end

function exit(plugin)
  if timer then timer:stop() end
  pcall(function() fs.removeDirectory(alive) end)
end
'''


def _config_dir() -> Path | None:
    base = os.environ.get("APPDATA")
    if not base:
        return None
    d = Path(base) / "Aseprite"
    return d if d.is_dir() else None


def ext_dir():
    c = _config_dir()
    return c / "extensions" / EXT_NAME if c else None


def signal_dir():
    c = _config_dir()
    return c / "mcp_live" if c else None


def installed() -> bool:
    d = ext_dir()
    return bool(d and (d / "package.json").is_file() and (d / "live.lua").is_file())


def enabled() -> bool:
    return os.environ.get("ASEPRITE_MCP_LIVE", "1") != "0" and installed()


def connected() -> bool:
    d = signal_dir()
    if not d:
        return False
    try:
        return time.time() - (d / "alive").stat().st_mtime < 6.0
    except OSError:
        return False


def install():
    d = ext_dir()
    if d is None:
        raise RuntimeError("Aseprite's settings folder (%APPDATA%\\Aseprite) was not found; start Aseprite once first")
    d.mkdir(parents=True, exist_ok=True)
    (d / "package.json").write_text(PACKAGE_JSON, encoding="utf-8", newline="\n")
    (d / "live.lua").write_text(LIVE_LUA, encoding="utf-8", newline="\n")
    signal_dir().mkdir(parents=True, exist_ok=True)
    return d


def uninstall():
    d = ext_dir()
    if d and d.is_dir():
        shutil.rmtree(d, ignore_errors=True)
    s = signal_dir()
    if s and s.is_dir():
        shutil.rmtree(s, ignore_errors=True)


def _encode(path: str) -> str:
    out = []
    for b in path.encode("utf-8"):
        ch = chr(b)
        out.append(ch if (ch.isascii() and ch.isalnum()) else "~%02X" % b)
    return "".join(out)


def signal(path) -> str | None:
    """Ask the open Aseprite window to (re)load `path`. Returns the sequence id or None."""
    if not enabled():
        return None
    d = signal_dir()
    try:
        d.mkdir(parents=True, exist_ok=True)
        now = time.time()
        for f in d.iterdir():
            try:
                if now - f.stat().st_mtime > 30 and (f.name.endswith(".sig") or f.name.startswith("ack_")):
                    f.unlink() if f.is_file() else f.rmdir()
            except OSError:
                pass
        seq = "%015d" % int(now * 1000)
        name = f"{seq}_{_encode(str(path))}.sig"
        if len(name) > 240:
            return None
        (d / name).write_bytes(b"")
        return seq
    except OSError:
        return None


def acked(seq: str, wait: float = 0.0) -> bool:
    d = signal_dir()
    end = time.time() + wait
    while True:
        if d and (d / f"ack_{seq}").is_dir():
            return True
        if time.time() >= end:
            return False
        time.sleep(0.1)
