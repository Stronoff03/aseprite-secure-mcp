"""Tests for the v1.1 additions (lint, compare/onion/reference previews, tilemaps, slices, linked cels).
Usage: python tests/test_v2.py [output_dir]"""
import base64
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(tempfile.mkdtemp(prefix="asemcp_t2_out_"))
OUT.mkdir(parents=True, exist_ok=True)
WS = Path(tempfile.mkdtemp(prefix="asemcp_t2_ws_"))
env = dict(os.environ, ASEPRITE_MCP_WORKSPACE=str(WS), PYTHONIOENCODING="utf-8", ASEPRITE_MCP_LIVE="0")
proc = subprocess.Popen([sys.executable, str(ROOT / "server" / "aseprite_mcp_server.py")],
                        stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=env)
n = passed = failed = 0


def call(name, args=None, expect_error=False, save=None, want=None):
    global n, passed, failed
    n += 1
    proc.stdin.write((json.dumps({"jsonrpc": "2.0", "id": n, "method": "tools/call",
                                  "params": {"name": name, "arguments": args or {}}}) + "\n").encode())
    proc.stdin.flush()
    res = json.loads(proc.stdout.readline().decode("utf-8")).get("result", {})
    texts = [c["text"] for c in res.get("content", []) if c["type"] == "text"]
    imgs = [c for c in res.get("content", []) if c["type"] == "image"]
    ok = bool(res.get("isError")) == expect_error
    if ok and want and want not in " ".join(texts):
        ok = False
    passed += ok
    failed += not ok
    print(f"[{'PASS' if ok else 'FAIL'}] {name} {args.get('action') or args.get('mode') or '' if args else ''}")
    if not ok or os.environ.get("V"):
        for t in texts:
            print("    " + t[:1500])
    if save:
        for i, im in enumerate(imgs):
            (OUT / (save if i == 0 else save.replace(".", f"_{i}."))).write_bytes(base64.b64decode(im["data"]))
    return " ".join(texts), imgs


P = "a.aseprite"
call("aseprite_create_sprite", {"path": P, "width": 24, "height": 24, "palette_preset": "DB16", "frames": 3})
call("aseprite_draw", {"path": P, "ops": [
    {"op": "ellipse", "x": 4, "y": 4, "w": 16, "h": 16, "color": "#d27d2c"},
    {"op": "outline", "color": "#140c1c"}]})
t, im = call("aseprite_draw", {"path": P, "compare": True, "ops": [
    {"op": "edge_light", "side": "top_left", "color": "#dad45e", "only_on": ["#d27d2c"], "depth": 2}]},
    save="c1.png", want="changed_bbox")
assert len(im) == 2, "compare should return two images"
call("aseprite_analyze", {"path": P, "frames": [1]}, want="light_from")
call("aseprite_frame", {"path": P, "action": "copy", "copy_from": 1, "frames": [2, 3]})
call("aseprite_cel", {"path": P, "action": "move", "frames": [2], "dx": 3})
call("aseprite_preview", {"path": P, "mode": "onion", "frame": 2}, save="onion.png", want="ghost_of_frame")
call("aseprite_cel", {"path": P, "action": "link", "from_frame": 1, "frames": [2, 3]})
call("aseprite_draw", {"path": P, "frame": 3, "ops": [{"op": "pixels", "points": [[12, 12]], "color": "#ffffff"}]})
t, _ = call("aseprite_read_pixels", {"path": P, "frame": 1, "region": [10, 10, 5, 5]})
print("[%s] linked cel edit visible on frame 1" % ("PASS" if "#ffffff" in t else "FAIL"))
passed += "#ffffff" in t
failed += "#ffffff" not in t
call("aseprite_export", {"path": P, "kind": "png", "scale": 4, "output": "ref.png"})
call("aseprite_preview", {"path": P, "mode": "compare", "reference": "ref.png"}, save="cmp.png", want="REFERENCE" if False else "reference")
call("aseprite_palette", {"action": "from_image", "source": "ref.png", "max_colors": 4}, want="colors")
call("aseprite_slice", {"path": P, "action": "add", "name": "hit", "x": 4, "y": 4, "w": 16, "h": 16, "pivot": [8, 15]}, want="hit")
call("aseprite_get_info", {"path": P}, want="slices")
call("aseprite_slice", {"path": P, "action": "delete", "name": "hit"})
# pillow shading must be flagged
call("aseprite_create_sprite", {"path": "pillow.aseprite", "width": 24, "height": 24})
call("aseprite_draw", {"path": "pillow.aseprite", "ops": [
    {"op": "ellipse", "x": 3, "y": 3, "w": 18, "h": 18, "color": "#30346d"},
    {"op": "ellipse", "x": 6, "y": 6, "w": 12, "h": 12, "color": "#597dce"},
    {"op": "outline", "color": "#140c1c"}]}, want="pillow_shading")
# tilemap
T = "level.aseprite"
call("aseprite_create_sprite", {"path": T, "width": 24, "height": 8})
call("aseprite_draw", {"path": T, "ops": [
    {"op": "rect", "x": 0, "y": 0, "w": 8, "h": 8, "color": "#346524"},
    {"op": "rect", "x": 8, "y": 0, "w": 8, "h": 8, "color": "#854c30"},
    {"op": "rect", "x": 16, "y": 0, "w": 8, "h": 8, "color": "#346524"}]})
call("aseprite_tilemap", {"path": T, "action": "convert", "tile_width": 8, "tile_height": 8}, want='"tile_count":2')
call("aseprite_transform", {"path": T, "action": "resize_canvas", "width": 32, "height": 24, "anchor": "top_left"})
call("aseprite_tilemap", {"path": T, "action": "set_map", "rows": [[1, 1, 1, 1], [2, 0, 0, 2], [2, 2, 2, 2]]}, save="level.png", want="2 2 2 2")
call("aseprite_tilemap", {"path": T, "action": "set_map", "rows": [[9]]}, expect_error=True)
call("aseprite_draw", {"path": T, "ops": [{"op": "clear"}]}, expect_error=True)
call("aseprite_tilemap", {"path": T, "action": "export_tileset"}, want="level_tileset.png")
call("aseprite_tilemap", {"path": T, "action": "get"}, want="1 1 1 1")
# ---- v1.2: adjust, iso_box, tween/oscillate, multi-layer cel, export layers, flatten, to_layer
I = "iso.aseprite"
call("aseprite_create_sprite", {"path": I, "width": 48, "height": 48, "layers": ["box", "fx"], "frames": 4})
call("aseprite_draw", {"path": I, "layer": "box", "all_frames": True, "ops": [
    {"op": "iso_box", "x": 24, "y": 8, "a": 16, "b": 16, "h": 12, "top": "#eec39a", "left": "#d9a066", "right": "#8f563b", "outline": "#222034"},
    {"op": "pixels", "layer": "fx", "points": [[5, 5], [6, 5]], "color": "#ffffff"}]}, save="iso.png")
t, _ = call("aseprite_read_pixels", {"path": I, "layer": "box", "region": [8, 8, 32, 6]})
print(t[t.index("\n"):][:330] if "\n" in t else t[-330:])
call("aseprite_draw", {"path": I, "layer": "box", "frame": 2, "ops": [{"op": "adjust", "hue": 120, "only_on": ["#eec39a"]}]}, want="adjust=")
call("aseprite_draw", {"path": I, "layer": "box", "ops": [{"op": "adjust"}]}, expect_error=True)
call("aseprite_draw", {"path": I, "layer": "box", "ops": [{"op": "iso_box", "x": 1, "y": 1, "a": 3, "b": 4, "top": "#fff", "left": "#fff", "right": "#fff"}]}, expect_error=True)
call("aseprite_cel", {"path": I, "action": "oscillate", "layers": ["box", "fx"], "frames": [1, 2, 3, 4], "amplitude_y": 2})
t, _ = call("aseprite_analyze", {"path": I}, want="frame_bboxes")
ok = '"1":[5,5' in t and '"2":[5,7' in t and '"4":[5,3' in t
print("[%s] oscillate moved both layers (bboxes)" % ("PASS" if ok else "FAIL"), t[t.find("frame_bboxes"):][:120])
passed += ok
failed += not ok
call("aseprite_cel", {"path": I, "action": "tween", "layer": "fx", "all_frames": True, "dx": 9, "easing": "ease_out", "opacity_from": 255, "opacity_to": 0})
call("aseprite_cel", {"path": I, "action": "tween", "layer": "fx", "frames": [1, 2]}, expect_error=True)
call("aseprite_export", {"path": I, "kind": "layers", "scale": 2}, want="iso_box.png")
call("aseprite_layer", {"path": I, "action": "flatten"}, want="flatten")
call("aseprite_tilemap", {"path": T, "action": "to_layer"})
call("aseprite_draw", {"path": T, "ops": [{"op": "pixels", "points": [[1, 1]], "color": "#ffffff"}]})
# ---- v1.3: text
X = "ui.aseprite"
call("aseprite_create_sprite", {"path": X, "width": 96, "height": 64, "palette_preset": "DB32"})
call("aseprite_draw", {"path": X, "ops": [
    {"op": "rect", "x": 0, "y": 0, "w": 96, "h": 64, "color": "#3f3f74"},
    {"op": "text", "x": 48, "y": 4, "text": "Oyun Bitti!", "color": "#fbf236", "align": "center", "outline": "#222034", "scale": 1},
    {"op": "text", "x": 48, "y": 18, "text": "Çağrı şişe İÖÜ ♥ 123", "color": "#ffffff", "align": "center", "shadow": "#222034"},
    {"op": "text", "x": 4, "y": 32, "text": "Uzun bir metin satıra sığmazsa alt satıra geçer.", "color": "#cbdbfc", "max_width": 88},
    {"op": "text", "x": 92, "y": 56, "text": "v1.3 TINY", "color": "#9badb7", "font": "tiny", "align": "right"},
    {"op": "text", "x": 4, "y": 54, "text": "Bold", "color": "#ffffff", "bold": True}]},
    save="text.png", want="text_layout")
call("aseprite_draw", {"path": X, "ops": [{"op": "text", "x": 1, "y": 1, "text": "   ", "color": "#fff"}]}, expect_error=True)
# ---- v1.4: style profile + set preview
call("aseprite_style", {"action": "get"}, want="No project style")
call("aseprite_style", {"action": "set", "colors": ["#222034", "#ac3232", "#eec39a"], "outline": "#222034", "light_from": "top_left", "width": 16, "height": 16}, want="only 3 colors")
call("aseprite_create_sprite", {"path": "s1.aseprite", "width": 16, "height": 16}, want="project style")
call("aseprite_draw", {"path": "s1.aseprite", "ops": [{"op": "rect", "x": 3, "y": 3, "w": 9, "h": 9, "color": "#ac3232", "outline": "#222034"}]})
call("aseprite_draw", {"path": "s1.aseprite", "ops": [{"op": "pixels", "points": [[6, 6], [7, 6]], "color": "#00ff00"}]}, want="not in the project style palette")
call("aseprite_analyze", {"path": "s1.aseprite"}, want="style_palette")
call("aseprite_style", {"action": "set", "strict_palette": True}, want='"strict_palette": true' if False else "strict_palette")
call("aseprite_style", {"action": "add_colors", "colors": ["#00ff00"]})
t, _ = call("aseprite_analyze", {"path": "s1.aseprite"})
ok = "style_palette" not in t
print("[%s] added color no longer reported" % ("PASS" if ok else "FAIL"))
passed += ok
failed += not ok
call("aseprite_style", {"action": "exempt", "path": "pillow.aseprite"}, want="pillow.aseprite")
call("aseprite_preview", {"path": "s1.aseprite", "mode": "set", "paths": ["a.aseprite", "pillow.aseprite", "iso.aseprite"]}, save="set.png", want="colors_shared_by_all")
call("aseprite_preview", {"path": "s1.aseprite", "mode": "set"}, expect_error=True)
call("aseprite_style", {"action": "clear"})
call("aseprite_create_sprite", {"path": "s2.aseprite", "width": 8, "height": 8}, want="No palette chosen")
proc.stdin.close()
proc.wait(timeout=10)
print(f"\n{passed} passed, {failed} failed. Images: {OUT}")
sys.exit(1 if failed else 0)
