# Aseprite Secure MCP

A zero-dependency local Model Context Protocol (MCP) server that lets AI assistants create, edit, animate, inspect, and export pixel art in **Aseprite** safely. Built purely with the Python standard library and Aseprite's built-in Lua API — no `pip install`, no third-party packages, and no network access.

This project was created with support from AI tools during design, coding, security review, and documentation.

## Why This Exists

Giving an AI assistant direct access to Aseprite speeds up sprite sheets, tilesets, and frame-by-frame animation dramatically, while unrestricted Lua execution or arbitrary filesystem access introduces real security risks. Aseprite Secure MCP drives Aseprite in headless batch mode (`-b`) with strict workspace isolation, sandboxed Lua drawing, automated pixel-art quality linting, and visual feedback after every edit.

## Security Model

1. **Workspace path jail (`server/pathjail.py`)**: Every read, write, import, and export is confined to a single workspace directory (`ASEPRITE_MCP_WORKSPACE`). Relative traversal (`..`), absolute paths outside the workspace, UNC paths, symlinks/junction escapes, Windows reserved device names, and disallowed file extensions are blocked before Aseprite runs.
2. **No code injection**: Structured tool data is never interpolated into Lua code strings; it is serialized as an escaped Lua table literal (`server/runner.py`) prepended to `server/runtime.lua`.
3. **Sandboxed `script` op**: Procedural drawing scripts run inside a restricted Lua sandbox with no access to `io`, `os`, `app`, `require`, or `load`, bytecode loading disabled, and strict instruction/timeout budgets.
4. **Zero network footprint**: The server never opens sockets or downloads external resources. Optional Live View (`server/live.py`) communicates strictly through empty signal filenames in Aseprite's local settings folder without modifying unsaved user files.

## Key Features

- **23 MCP tools & 25 drawing ops**: `grid` (character-map pixel painting), `pixels`, `text` (hand-crafted proportional 5×7 & 3×5 pixel font with Unicode/Turkish support), `line`, `polyline`, `polygon`, `rect`, `ellipse`, `circle`, `fill`, `replace_color`, `clear`, `gradient`, `dither`, `ramp_shift`, `outline`, `edge_light`, `shift`, `flip`, `rotate`, `mirror`, `copy`, `adjust`, `iso_box`, and sandboxed `script`.
- **Visual feedback & pixel-art linting**: Every draw call returns a zoomed preview (pixel grid, coordinate rulers, 1×/2× thumbnails) plus automated lint warnings for orphan pixels, pillow shading, banding, jaggies, off-palette colors, and animation flicker.
- **Animation & sprite workflows**: Layers, frames, tags, linked cels, `oscillate` / `tween` helpers, onion-skin and sprite-sheet previews, multi-sprite comparison (`mode=set`), tilemaps, 9-slice/hitbox slices, project style profiles (`aseprite_style`), and per-file undo history (40 steps).
- **Exports**: PNG, upscaled GIF, sprite sheets (+ JSON hash/array metadata), numbered frames, and per-layer PNGs.
- **Live View (`aseprite_live`)**: Optional local Aseprite extension that automatically reloads edited sprites in your open Aseprite window without touching unsaved edits.

## Requirements

1. Python 3.10 or newer
2. Aseprite installed locally

## Environment Variables

| Variable | Description |
|---|---|
| `ASEPRITE_EXE` | Full path to your `Aseprite` executable (optional; auto-detected from standard install locations and PATH) |
| `ASEPRITE_MCP_WORKSPACE` | Dedicated workspace folder for sprite files (default: `~/Documents/AsepriteMCP`) |
| `ASEPRITE_MCP_LIVE` | Set to `0` to disable Live View signaling (default: `1` when extension is installed) |

## Connecting Your MCP Client

Point your MCP client configuration to `server/aseprite_mcp_server.py` using standard stdio transport. Replace the placeholder paths below with your own local paths:

```json
{
  "mcpServers": {
    "aseprite": {
      "command": "python",
      "args": ["/path/to/aseprite-secure-mcp/server/aseprite_mcp_server.py"],
      "env": {
        "ASEPRITE_EXE": "/path/to/Aseprite",
        "ASEPRITE_MCP_WORKSPACE": "/path/to/your/workspace",
        "PYTHONIOENCODING": "utf-8"
      }
    }
  }
}
```

## Running Tests

Tests run against Aseprite in an isolated temporary directory without touching your workspace files:

```bash
python tests/test_e2e.py
python tests/test_v2.py
```

## Project Layout

1. `server/aseprite_mcp_server.py`: Stdio JSON-RPC 2.0 MCP server.
2. `server/tools.py`: Schemas and handlers for all 23 Aseprite tools.
3. `server/runtime.lua`: In-Aseprite drawing, animation, and sandboxed script engine.
4. `server/runner.py`: Batch-mode Aseprite launcher and safe Lua table serializer.
5. `server/pathjail.py`: Workspace path jail and filename/extension validator.
6. `server/raster.py`: Pure-Python PNG encoder, gridded previews, and pixel-art linter.
7. `server/colors.py`: Color parsing, built-in palettes, and hue-shifted ramp generator.
8. `server/font.py`: Hand-drawn proportional 5×7 and compact 3×5 pixel bitmap fonts.
9. `server/live.py`: File-based Live View extension installer and signal emitter.
10. `server/guide.py`: Built-in pixel-art workflow and shading reference for agents.
11. `tests/`: End-to-end Aseprite integration tests.

## Showcase (AI-Generated Pixel Art Examples)

| Character | Idle | Attack | Multi-Death Loop (12 Variants) |
|---|:---:|:---:|:---:|
| **Dread Knight** *(64×48 Elite)* | <img src="assets/showcase/44_dread_knight_idle.gif" width="160" alt="Dread Knight Idle" /> | <img src="assets/showcase/44_dread_knight_attack.gif" width="160" alt="Dread Knight Attack" /> | <img src="assets/showcase/44_dread_knight_hero_deaths_preview.gif" width="160" alt="Dread Knight Multi-Death Loop" /> |
| **Crimson Dragon Ignis** *(96×64 Boss)* | <img src="assets/showcase/47_boss_ignis_dragon_idle.gif" width="192" alt="Crimson Dragon Ignis Idle" /> | <img src="assets/showcase/47_boss_ignis_dragon_attack.gif" width="192" alt="Crimson Dragon Ignis Attack" /> | <img src="assets/showcase/47_boss_ignis_dragon_hero_deaths_preview.gif" width="192" alt="Crimson Dragon Ignis Multi-Death Loop" /> |
| **Lich King Malakor** *(96×64 Boss)* | <img src="assets/showcase/48_boss_lich_king_idle.gif" width="192" alt="Lich King Malakor Idle" /> | <img src="assets/showcase/48_boss_lich_king_attack.gif" width="192" alt="Lich King Malakor Attack" /> | <img src="assets/showcase/48_boss_lich_king_hero_deaths_preview.gif" width="192" alt="Lich King Malakor Multi-Death Loop" /> |

> *All pixel art characters, attack animations, and looping 12-variant death animations above were created through this MCP server using the **Gemini 4 Neo** model.*
