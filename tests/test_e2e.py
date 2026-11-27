"""End-to-end test: talks to the server over stdio exactly like an MCP client and
drives the real Aseprite. Usage:  python tests/test_e2e.py [output_dir]
Uses a throw-away workspace so it never touches the user's sprites."""
import base64
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SERVER = ROOT / "server" / "aseprite_mcp_server.py"
OUT = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(tempfile.mkdtemp(prefix="asemcp_test_out_"))
OUT.mkdir(parents=True, exist_ok=True)
WS = Path(tempfile.mkdtemp(prefix="asemcp_test_ws_"))

env = dict(os.environ, ASEPRITE_MCP_WORKSPACE=str(WS), PYTHONIOENCODING="utf-8")
proc = subprocess.Popen([sys.executable, str(SERVER)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=env)
_id = 0
passed = failed = 0


def rpc(method, params=None, notify=False):
    global _id
    msg = {"jsonrpc": "2.0", "method": method}
    if params is not None:
        msg["params"] = params
    if not notify:
        _id += 1
        msg["id"] = _id
    proc.stdin.write((json.dumps(msg) + "\n").encode())
    proc.stdin.flush()
    if notify:
        return None
    return json.loads(proc.stdout.readline().decode("utf-8"))


def call(name, args=None, expect_error=False, save=None, show=True):
    global passed, failed
    r = rpc("tools/call", {"name": name, "arguments": args or {}})
    res = r.get("result", {})
    texts = [c["text"] for c in res.get("content", []) if c["type"] == "text"]
    imgs = [c for c in res.get("content", []) if c["type"] == "image"]
    is_err = bool(res.get("isError")) or "error" in r
    ok = (is_err == expect_error)
    passed += ok
    failed += (not ok)
    tag = "PASS" if ok else "FAIL"
    if show or not ok:
        print(f"[{tag}] {name} {'(expected error)' if expect_error else ''}")
        for t in texts:
            print("    " + t[:900].replace("\n", "\n    "))
    if save and imgs:
        (OUT / save).write_bytes(base64.b64decode(imgs[0]["data"]))
        print(f"    image -> {OUT / save}")
    return texts, imgs


def check(cond, label):
    global passed, failed
    passed += bool(cond)
    failed += (not cond)
    print(f"[{'PASS' if cond else 'FAIL'}] {label}")


init = rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "0"}})
check(init["result"]["serverInfo"]["name"] == "aseprite-mcp", "initialize")
rpc("notifications/initialized", notify=True)
tl = rpc("tools/list")["result"]["tools"]
check(len(tl) >= 18, f"tools/list -> {len(tl)} tools")
check(rpc("ping")["result"] == {}, "ping")

call("aseprite_status")
call("aseprite_guide", {"topic": "index"})
t, _ = call("aseprite_palette", {"action": "list_presets"}, show=False)
check("DB32" in t[0], "presets include DB32")
call("aseprite_palette", {"action": "generate_ramp", "base": "#c0392b,#3b7dd8", "steps": 5})

# ---- security
call("aseprite_create_sprite", {"path": "../evil.aseprite", "width": 8, "height": 8}, expect_error=True)
call("aseprite_create_sprite", {"path": "C:/Windows/evil.aseprite", "width": 8, "height": 8}, expect_error=True)
call("aseprite_create_sprite", {"path": "x.exe", "width": 8, "height": 8}, expect_error=True)
call("aseprite_get_info", {"path": "missing.aseprite"}, expect_error=True)

# ---- create + draw a small character
call("aseprite_create_sprite", {"path": "hero.aseprite", "width": 32, "height": 32, "palette_preset": "DB32",
                                "layers": ["shadow", "body", "details"]})
call("aseprite_draw", {"path": "hero.aseprite", "ops": [{"op": "rect", "x": 1, "y": 1, "w": 2, "h": 2, "color": "#fff"}]},
     expect_error=True)  # layer required
call("aseprite_draw", {"path": "hero.aseprite", "layer": "body", "ops": [{"op": "rect", "x": 1, "y": 1, "w": 2, "bogus": 1, "h": 2, "color": "#fff"}]},
     expect_error=True)
call("aseprite_draw", {"path": "hero.aseprite", "layer": "body", "ops": [
    {"op": "ellipse", "x": 10, "y": 4, "w": 12, "h": 11, "color": "#d9a066"},
    {"op": "rect", "x": 11, "y": 14, "w": 10, "h": 9, "color": "#5b6ee1", "corner": 2},
    {"op": "rect", "x": 12, "y": 23, "w": 3, "h": 5, "color": "#3f3f74"},
    {"op": "rect", "x": 17, "y": 23, "w": 3, "h": 5, "color": "#3f3f74"},
    {"op": "edge_light", "side": "top_left", "color": "#eec39a", "only_on": ["#d9a066"]},
    {"op": "edge_light", "side": "bottom_right", "color": "#8f563b", "only_on": ["#d9a066"], "depth": 2},
    {"op": "gradient", "direction": "vertical", "colors": ["#639bff", "#5b6ee1", "#3f3f74"], "mask": "inside",
     "only_on": ["#5b6ee1"], "y": 14, "h": 9, "dither": "bayer4"},
    {"op": "outline", "color": "#222034"},
]}, save="01_body.png")
call("aseprite_draw", {"path": "hero.aseprite", "layer": "details", "ops": [
    {"op": "grid", "x": 13, "y": 8, "legend": {"#": "#222034", "w": "#ffffff"}, "rows": ["#w..#w"]},
    {"op": "line", "x1": 14, "y1": 12, "x2": 17, "y2": 12, "color": "#ac3232"},
    {"op": "pixels", "points": [[40, 40]], "color": "#ffffff"},
    {"op": "text", "x": 1, "y": 1, "text": "HI", "color": "#fbf236"},
]}, save="02_details.png")
call("aseprite_draw", {"path": "hero.aseprite", "layer": "shadow", "ops": [
    {"op": "ellipse", "x": 9, "y": 27, "w": 14, "h": 4, "color": "#000000"},
    {"op": "script", "code": "for i=1,6 do px(rand(0,W-1), rand(0,5), '#cbdbfc') end print('stars', W, H)", "seed": 3},
]}, show=True)
call("aseprite_layer", {"path": "hero.aseprite", "action": "set", "name": "shadow", "opacity": 110})
call("aseprite_draw", {"path": "hero.aseprite", "layer": "body", "ops": [{"op": "script", "code": "os.exit()"}]}, expect_error=True)
call("aseprite_draw", {"path": "hero.aseprite", "layer": "body", "ops": [{"op": "script", "code": "io.open('x','w')"}]}, expect_error=True)

t, _ = call("aseprite_read_pixels", {"path": "hero.aseprite", "region": [8, 2, 16, 14]})
call("aseprite_analyze", {"path": "hero.aseprite"})
call("aseprite_get_info", {"path": "hero.aseprite"})

# ---- undo
call("aseprite_draw", {"path": "hero.aseprite", "layer": "body", "ops": [{"op": "clear"}]}, show=False)
call("aseprite_undo", {"path": "hero.aseprite"}, save="03_after_undo.png")

# ---- layers
call("aseprite_layer", {"path": "hero.aseprite", "action": "add", "name": "fx", "above": "body", "blend_mode": "addition"})
call("aseprite_layer", {"path": "hero.aseprite", "action": "duplicate", "name": "details", "new_name": "details2"}, show=False)
call("aseprite_layer", {"path": "hero.aseprite", "action": "merge_down", "name": "details2"}, show=False)
call("aseprite_layer", {"path": "hero.aseprite", "action": "rename", "name": "fx", "new_name": "glow"}, show=False)
call("aseprite_layer", {"path": "hero.aseprite", "action": "delete", "name": "glow"})

# ---- animation
call("aseprite_frame", {"path": "hero.aseprite", "action": "add", "count": 3, "copy_from": 1})
call("aseprite_cel", {"path": "hero.aseprite", "action": "move", "layer": "body", "frames": [2, 4], "dy": 1})
call("aseprite_cel", {"path": "hero.aseprite", "action": "move", "layer": "details", "frames": [2, 4], "dy": 1}, show=False)
call("aseprite_frame", {"path": "hero.aseprite", "action": "set_duration", "duration_ms": 180})
call("aseprite_tag", {"path": "hero.aseprite", "action": "add", "name": "idle", "from_frame": 1, "to_frame": 4, "direction": "forward"})
call("aseprite_draw", {"path": "hero.aseprite", "layer": "details", "frames": [3], "ops": [
    {"op": "replace_color", "from": "#ffffff", "to": "#222034"}]}, show=False)
call("aseprite_preview", {"path": "hero.aseprite", "mode": "sheet"}, save="04_sheet.png")
call("aseprite_analyze", {"path": "hero.aseprite"})
call("aseprite_frame", {"path": "hero.aseprite", "action": "delete", "frames": [4]}, show=False)
call("aseprite_frame", {"path": "hero.aseprite", "action": "copy", "copy_from": 1, "frames": [3]}, show=False)

# ---- palette ops
call("aseprite_palette", {"action": "get", "path": "hero.aseprite"}, show=False)
call("aseprite_palette", {"action": "add", "path": "hero.aseprite", "colors": ["#123456", "#abcdef"]})
call("aseprite_palette", {"action": "snap_to_palette", "path": "hero.aseprite"}, show=False)
call("aseprite_palette", {"action": "from_sprite", "path": "hero.aseprite"})
call("aseprite_palette", {"action": "save", "path": "hero.aseprite", "output": "hero.gpl"})
check((WS / "hero.gpl").is_file(), "palette file saved")

# ---- exports
call("aseprite_export", {"path": "hero.aseprite", "kind": "png", "scale": 8})
call("aseprite_export", {"path": "hero.aseprite", "kind": "gif", "scale": 4, "tag": "idle"})
call("aseprite_export", {"path": "hero.aseprite", "kind": "sheet", "data": True, "scale": 2})
call("aseprite_export", {"path": "hero.aseprite", "kind": "frames", "output": "frames/hero_"})
for f in ("hero.png", "hero.gif", "hero_sheet.png", "hero_sheet.json", "frames/hero_001.png"):
    check((WS / f).is_file() and (WS / f).stat().st_size > 0, f"export exists: {f}")
check(not (WS.parent / "evil.aseprite").exists(), "nothing written outside workspace")

# ---- transforms
call("aseprite_transform", {"path": "hero.aseprite", "action": "resize_canvas", "width": 40, "height": 40, "anchor": "bottom"}, save="05_resized.png")
call("aseprite_transform", {"path": "hero.aseprite", "action": "flip", "axis": "horizontal"}, show=False)
call("aseprite_transform", {"path": "hero.aseprite", "action": "rotate", "angle": 90}, show=False)
call("aseprite_transform", {"path": "hero.aseprite", "action": "trim", "padding": 1})
call("aseprite_transform", {"path": "hero.aseprite", "action": "scale", "factor": 2}, show=False)
call("aseprite_transform", {"path": "hero.aseprite", "action": "color_mode", "color_mode": "indexed"})
call("aseprite_draw", {"path": "hero.aseprite", "layer": "body", "ops": [
    {"op": "rect", "x": 0, "y": 0, "w": 4, "h": 4, "color": "#ff0000"}, {"op": "rect", "x": 4, "y": 0, "w": 4, "h": 4, "color": "pal:3"}]},
    save="06_indexed.png")

# ---- tile + transforms inside a layer + import
call("aseprite_create_sprite", {"path": "tiles/grass.aseprite", "width": 16, "height": 16,
                                "palette_colors": ["#2f6b3a", "#3f8f4a", "#5fb85a", "#1a1c2c"]})
call("aseprite_draw", {"path": "tiles/grass.aseprite", "ops": [
    {"op": "script", "code": "for y=0,H-1 do for x=0,W-1 do local n=vnoise(x,y,3)*0.7+noise(x,y)*0.3 px(x,y, n<0.35 and '#2f6b3a' or (n<0.8 and '#3f8f4a' or '#5fb85a')) end end"},
    {"op": "shift", "dx": 8, "dy": 8, "wrap": True},
    {"op": "polygon", "points": [[2, 2], [6, 2], [4, 6]], "color": "#1a1c2c", "fill": False},
    {"op": "mirror", "axis": "vertical", "from": "left"},
    {"op": "copy", "src": [0, 0, 4, 4], "dst": [12, 12], "flip_h": True},
    {"op": "flip", "axis": "vertical", "x": 0, "y": 0, "w": 8, "h": 8},
    {"op": "rotate", "turns": 1, "x": 8, "y": 0, "w": 8, "h": 8},
    {"op": "dither", "color": "#1a1c2c", "pattern": "bayer4", "density": 0.2, "x": 0, "y": 12, "w": 8, "h": 4},
    {"op": "ramp_shift", "ramp": ["#2f6b3a", "#3f8f4a", "#5fb85a"], "steps": -1, "x": 0, "y": 0, "w": 16, "h": 3},
    {"op": "fill", "x": 0, "y": 0, "color": "#5fb85a"},
    {"op": "polyline", "points": [[0, 15], [5, 10], [10, 15]], "color": "pal:3"},
    {"op": "circle", "cx": 11, "cy": 5, "r": 3, "color": "#5fb85a", "outline": "#1a1c2c"},
]}, save="07_tile.png")
call("aseprite_preview", {"path": "tiles/grass.aseprite", "mode": "tiled"}, save="08_tiled.png")
call("aseprite_preview", {"path": "hero.png", "region": [64, 32, 96, 96], "background": "#203040"}, save="09_png_region.png")
call("aseprite_import_image", {"source": "hero_sheet.png", "mode": "frames", "path": "imported.aseprite",
                               "tile_width": 64, "tile_height": 64}, save="10_imported.png")
call("aseprite_import_image", {"source": "hero.png", "mode": "layer", "path": "tiles/grass.aseprite", "layer": "ref", "opacity": 128}, show=False)
call("aseprite_import_image", {"source": "hero.png", "mode": "new_sprite", "path": "from_png.aseprite"}, show=False)
call("aseprite_list_workspace")

proc.stdin.close()
proc.wait(timeout=10)
print(f"\n{passed} passed, {failed} failed. Images: {OUT}")
sys.exit(1 if failed else 0)
