"""Built-in guidance returned by aseprite_guide. Written for the agent using the tools."""

INSTRUCTIONS = """Aseprite MCP: create and edit pixel art (.aseprite) by driving the user's local Aseprite.
Coordinates are pixels, origin top-left, x right, y down. Frames are numbered from 1. All paths are relative to the workspace folder.
Colors: '#RRGGBB', '#RRGGBBAA', 'transparent', or 'pal:N' (palette index).

WORKFLOW (follow it; it is what makes results look good):
1. PLAN  - call aseprite_guide topic='workflow' once per session, and aseprite_style action=get: if the project has a style profile, use its palette, outline color and light direction. Pick a canvas size and a SMALL palette first (aseprite_palette action=list_presets / generate_ramp).
2. CREATE - aseprite_create_sprite with named layers (e.g. ['shadow','body','details','outline']).
3. DRAW  - aseprite_draw runs many ops in ONE call and returns a zoomed preview with a pixel grid and coordinate rulers. Block in the silhouette first, then base colors, then shading, then details/outline. The 'grid' op (rows of characters + legend) is the most precise way to place pixels.
4. LOOK  - always inspect the returned preview before continuing. Use aseprite_read_pixels for an exact text map, aseprite_preview for other views (sheet / tiled / region zoom).
5. CHECK - aseprite_analyze lints the art (stray pixels, near-duplicate colors, off-palette colors, animation jitter). Fix warnings via the tool named in each 'fix'.
6. EXPORT - aseprite_export (png / gif / spritesheet), usually with scale 4-8 for sharing.
When refining existing art pass compare=true to aseprite_draw (BEFORE | AFTER image). Animation: aseprite_preview mode='onion'. Matching a reference: aseprite_preview mode='compare', aseprite_palette action=from_image. Levels: aseprite_tilemap. If the user wants to watch live in Aseprite: aseprite_live.
Every change can be reverted with aseprite_undo. Do not guess parameters: aseprite_guide topic='draw_ops' lists every op with its fields. Error messages contain the fix; apply it."""

TOPICS = {}

TOPICS["workflow"] = """PIXEL ART WORKFLOW

1. Decide before drawing
   - Canvas: 16x16 icons/items/small tiles, 32x32 characters/items with detail, 48-64 heroes/portraits/bosses, 128+ scenes. Smaller is easier to make look good. If unsure choose 32x32.
   - Palette: 4-16 colors total. Choose a preset (aseprite_palette action=list_presets; good all-rounders: 'DB32', 'EDG32', 'PICO-8', 'AAP-64', 'ARNE16') or build ramps (action=generate_ramp) - one 3-5 step ramp per material (skin, cloth, metal...) plus an outline color that is a very dark, slightly colored tone (not pure black).
   - Light: pick ONE direction (top-left is the convention) and keep it for every sprite in the set.
   - Layers: one per concern, bottom to top e.g. 'shadow', 'body', 'clothes', 'details', 'outline'. Editing stays easy and ops with mask='inside' can shade one layer without touching others.

2. Silhouette first
   Fill the whole shape with one flat color and preview. If the silhouette is not readable as the subject, fix proportions now. Use ellipse/rect/polygon ops for big masses and a 'grid' op for anything that needs exact pixels. For symmetric subjects draw the left half and finish with a 'mirror' op.

3. Base colors, then shading
   Split the silhouette into flat color regions. Then add ONE shadow tone and ONE highlight tone per region:
   - shadow on the side away from the light, highlight on the side facing it; follow the form, not the outline (no 'pillow shading').
   - ops that help: 'edge_light' (rim highlight/shadow along a side), 'gradient' with mask='inside' and stepped 'colors', 'ramp_shift' (darken/lighten a region one ramp step), 'fill' / 'replace_color'.
   - keep clusters of 2+ pixels; avoid single-pixel noise.

4. Outline and details
   'outline' op (mode outer) on a separate layer drawn over a merged copy, or draw the outline by hand in the grid. Colored/selective outlines (color='auto') look softer than pure black. Add eyes, buckles, glints last - these are the only places lone pixels belong.

5. Verify
   Look at the 1x/2x thumbnails under the preview: the sprite must read at real size. Run aseprite_analyze and fix warnings. For tiles check aseprite_preview mode='tiled'. For animation check mode='sheet'.

6. Export
   aseprite_export kind='png' scale=8 for a shareable image, kind='gif' for animation, kind='sheet' (+ data JSON) for game engines.

Efficient use: put 5-30 ops in one aseprite_draw call; each call costs ~1 s of Aseprite start-up. Use aseprite_undo if a call made things worse rather than painting over mistakes."""

TOPICS["principles"] = """PIXEL ART QUALITY PRINCIPLES (what separates good from amateur)

- Limited palette. Every color must earn its place. Reuse colors across materials. Near-identical colors are a mistake (analyze reports them).
- Hue shifting. Do not darken by adding black. Shadows shift toward blue/purple and gain saturation; highlights shift toward yellow and lose saturation. generate_ramp does this for you.
- Value contrast. Squint test: the form should read in grayscale. Adjacent ramp steps need a visible brightness gap.
- Clean lines. A line should step in a regular pattern (1,1,1 or 2,2,2 or 3,3,2...). Avoid 'jaggies' (irregular steps like 1,3,1) and 'doubles' (L-shaped corners on thin curves). Lines produced by the line/ellipse/outline ops are already pixel-perfect.
- No pillow shading. Shading that just follows the outline inward looks like a pillow. Shade from a light direction.
- No banding. Do not stack parallel bands of ramp colors that hug each other exactly; offset them.
- Avoid orphan pixels. Single isolated pixels read as noise unless they are a deliberate glint/eye.
- Readable silhouette. Fill the sprite with one color - is it still recognisable? Exaggerate key features (head, weapon, ears).
- Anti-aliasing is manual and sparing: an in-between color on the inside of a curve step. Never use semi-transparent pixels for it.
- Dithering is a texture choice (checker/bayer). Use it for large gradients (sky, metal), not on small sprites.
- Outlines: full dark outline = bold/cartoony; selective outline (darker shade of the adjacent color, lighter where light hits) = softer; no outline = needs strong contrast with the background.
- Symmetry: use the 'mirror' op only to finish a symmetric SILHOUETTE; draw shading and details afterwards without mirroring (light comes from one side), otherwise sprites look flat and artificial.
- Project consistency: aseprite_style stores the shared palette/outline/light; aseprite_preview mode='set' shows several sprites together at one scale.
- Consistency across a set: same pixel density (do not mix scaled and unscaled art), same palette, same light, same outline style.
- Character proportions are a STYLE CHOICE, not a rule. Decide from the request and the game's tone, and vary them between characters (a giant, a child and a wizard should not share one body). Reference points on a 32 px tall figure: chibi/cute = head about 40% of the height; balanced/adventure = head about 30%; tall/realistic = head 20-25% with long legs. Body shape (wide, thin, hunched, top-heavy) and the silhouette's key feature (hat, weapon, hair, tail) say more about a character than detail does. Leave 1-2 px margin around the art."""

TOPICS["shading"] = """SHADING RECIPES

Light from top-left (default). For a region with ramp [dark, base, light]:

A) Rim method (fast, reliable on small sprites)
   {"op":"edge_light","side":"top_left","color":LIGHT,"only_on":[BASE]}
   {"op":"edge_light","side":"bottom_right","color":DARK,"only_on":[BASE],"depth":2}
   If the layer has an outline, pass "outside":[OUTLINE_COLOR] so the rim hugs the outline's inner side.

B) Banded gradient inside a shape (spheres, pillars, large forms)
   {"op":"gradient","direction":"diagonal","colors":[LIGHT,BASE,BASE,DARK],"mask":"inside","only_on":[BASE]}
   direction 'radial' with cx/cy placed toward the light gives a ball. Add "dither":"bayer4" only on big areas.

C) Ramp shift (darken/lighten whatever is there by one ramp step, keeps existing detail)
   {"op":"ramp_shift","ramp":[DARK,BASE,LIGHT],"steps":-1,"x":..,"y":..,"w":..,"h":..}

D) By hand with a grid op - best control for faces and small details.

Cast shadow under a character: an ellipse on a 'shadow' layer under everything, dark color at ~40% layer opacity (aseprite_layer action=set opacity=100).
Metal: high contrast, hard highlight band next to a dark band. Cloth: soft, 2-3 steps. Skin: warm shadow (toward red), small highlight.
Masks: mask='inside' paints only on existing pixels of that layer (keeps the silhouette); mask='outside' only on empty pixels; only_on=[colors] restricts to those exact colors."""

TOPICS["palettes"] = """PALETTES

- aseprite_palette action=list_presets shows the palettes installed with Aseprite (DB16, DB32, EDG32, PICO-8, AAP-64, ARNE16, NES, Game Boy, ...). Pass the name as 'palette' in aseprite_create_sprite, or action=set preset=NAME later.
- aseprite_palette action=generate_ramp base='#c0392b' steps=5 returns a hue-shifted ramp (dark -> light). Build one per material and combine them in aseprite_create_sprite palette=[...].
- Working to a strict palette: draw with 'pal:N' indices or exact hex values from the palette; aseprite_analyze reports off-palette colors; aseprite_palette action=snap_to_palette forces every pixel to the nearest palette color.
- action=from_sprite rebuilds the palette from the colors actually used. action=reduce_colors max_colors=N quantises the art.
- RGB sprites with a disciplined palette are the default and easiest. color_mode='indexed' enforces the palette (every color snaps to the nearest entry; index 0 is transparent).
- Good defaults: outline = darkest ramp step shifted to blue/purple (e.g. '#1a1c2c'), never '#000000'; whites slightly tinted ('#f4f4f4' / '#fff1e8')."""

TOPICS["animation"] = """ANIMATION

Build: draw frame 1 fully -> aseprite_frame action=add count=N copy_from=1 (copies of frame 1) -> edit each frame with aseprite_draw frames=K (ops 'shift', 'copy', 'grid', 'clear') -> aseprite_tag action=add to name loops -> aseprite_preview mode='sheet' -> aseprite_export kind='gif'.
Motion without redrawing: aseprite_cel action=oscillate amplitude_y=1 (breathing/hover; phase=0.25 on a cape or weapon layer makes it lag behind the body), action=tween dx/dy with easing (slides, jumps, recoil; ease_out for a hit, ease_in for falling) and opacity_from/opacity_to (fades). layers=[...] moves several layers together.
Tools: aseprite_cel action=move dx/dy nudges a whole layer on some frames (bobbing) without redrawing; aseprite_cel action=copy reuses a cel on other frames; per-op 'frame' in aseprite_draw targets other frames in the same call.

Timing (duration per frame): idle/breathing 2-4 frames at 150-300 ms; walk 4-8 frames at 80-120 ms; run 6-8 at 60-90 ms; attack 3-6 frames with a short anticipation (100 ms), fast strike (40-60 ms) and a longer recovery (120-200 ms); blink 1 frame 60-100 ms.
Principles: keep feet on one baseline for ground cycles (analyze reports 'baseline_moves'); move things by at least 1 px or they will not read; bob the torso 1 px down on contact frames; use squash and stretch sparingly (1 px); secondary motion (hair, cape) lags one frame; loops must return to frame 1 smoothly (direction='pingpong' doubles a short cycle).
Keep the same palette and outline on every frame. Check mode='sheet', mode='onion' (previous frame as a red ghost, plus how many pixels moved) and the exported GIF.
Parts that never change between frames (e.g. a background layer): aseprite_cel action=link so one edit updates every frame."""

TOPICS["tiles"] = """TILES AND BACKGROUNDS

- Tile sizes: 16x16 or 32x32. Draw the base texture with a 'script' op (noise-driven variation between 2-3 close ramp colors) or 'dither', then hand-place a few larger features.
- Seamless check: aseprite_preview mode='tiled' repeats the tile 3x3. Visible seams or a too-obvious repeating feature = fix. The 'shift' op with wrap=true dx=W/2 dy=H/2 moves the seams to the centre where you can paint over them, then shift back.
- Building a level: draw each tile on a grid in one layer -> aseprite_tilemap action=convert -> resize_canvas -> action=set_map with rows of tile indices -> export_tileset. aseprite_slice marks hitboxes / 9-slice regions.
- Avoid strong unique features in a tile that repeats a lot; keep contrast lower than characters so sprites stand out.
- Example grass texture script:
  for y=0,H-1 do for x=0,W-1 do
    local n = vnoise(x, y, 3) * 0.7 + noise(x, y) * 0.3
    px(x, y, n < 0.35 and '#2f6b3a' or (n < 0.8 and '#3f8f4a' or '#5fb85a'))
  end end
  (use coordinates modulo W/H in your own noise if you need exact wrap-around.)"""

TOPICS["draw_ops"] = """aseprite_draw OPS REFERENCE

Call: aseprite_draw(path, layer, frames, ops=[...]). Ops run in order in a single Aseprite launch.
Common optional fields on EVERY op:
  layer, frame      override the call's target for this op
  mask              'inside' = only on already-painted pixels of the layer, 'outside' = only on empty pixels
  only_on           list of colors; only pixels currently exactly one of these are changed ('transparent' allowed)
  clip              [x,y,w,h] restrict the op to this rectangle
  blend             true = alpha-blend semi-transparent colors over existing pixels (default: replace)

PLACING PIXELS
  grid      {x,y,rows:[...],legend:{char:color}}  each row is a string, one char per pixel. '.' and ' ' are skipped (left untouched) unless you map them in the legend. Map a char to 'transparent' to erase. Optional scale:N draws each char as an NxN block. This is the workhorse for precise art.
            e.g. {"op":"grid","x":4,"y":2,"legend":{"#":"#1a1c2c","o":"#f4b41b"},"rows":[".##.","#oo#","#oo#",".##."]}
  pixels    {points:[[x,y],...], color}
  text      {x,y,text,color, font?, align?, outline?, shadow?, bold?, spacing?, line_spacing?, max_width?, scale?}
            Hand-drawn pixel fonts. font 'normal' (default): proportional 5x7 with lower case, digits, punctuation, Turkish letters and the symbols ♥ ★ ← ↑ → ↓; 'tiny': 3x5 capitals for very small labels.
            y = top of the capital letters; accents sit up to 2 px above and descenders (g j p q y) 2 px below. A line of normal text needs 7 px (9 with descenders); lines are 10 px apart.
            align left/center/right makes x the left edge / centre / right edge of the text - use center with x = canvas_width/2 for titles and buttons.
            outline=color adds a 1px border and shadow=color a 1px drop shadow (both make text readable on busy art). max_width wraps at spaces; '\n' forces a new line. scale=2 for headings.
            The result reports the exact pixel box the text occupied (text_layout), so panels and buttons can be sized around it.

SHAPES (all pixel-perfect, no anti-aliasing)
  line      {x1,y1,x2,y2,color, thickness?}
  polyline  {points, color, closed?, thickness?}
  rect      {x,y,w,h,color, fill?(default true), outline?(color), corner?(radius px)}
  ellipse   {x,y,w,h,color, fill?, outline?}      x,y,w,h = bounding box
  circle    {cx,cy,r,color, fill?, outline?}      diameter is 2r+1
  polygon   {points, color, fill?, outline?}
  (fill=false draws only the border in 'color'; with fill=true, 'outline' adds a border in another color)

REGIONS AND COLOR
  fill           {x,y,color, tolerance?, contiguous?(default true), diagonal?}   paint bucket
  replace_color  {from,to, tolerance?}
  clear          {x?,y?,w?,h?}   erase a rectangle (whole layer when omitted)
  gradient       {colors:[c1,c2,...], direction: vertical|horizontal|diagonal|diagonal_up|radial, x?,y?,w?,h?, dither?: none|checker|bayer2|bayer4|bayer8|noise, dither_width?(0-1), cx?,cy?,radius? (radial)}
                 hard-stepped color bands; combine with mask='inside' to shade a shape
  dither         {color, pattern: checker|bayer2|bayer4|bayer8|noise, density(0-1), x?,y?,w?,h?}
  ramp_shift     {ramp:[dark..light], steps:int, x?,y?,w?,h?}  move pixels along a ramp (negative = darker)

SHAPE-AWARE HELPERS
  outline     {color | "auto", mode: outer|inner (default outer), corners?(bool, also diagonal neighbours), darken?(0-1, for auto), snap?(bool, snap auto colors to palette)}
  edge_light  {side: top|bottom|left|right|top_left|top_right|bottom_left|bottom_right, color, depth?(default 1), outside?:[colors treated as outside, e.g. the outline color]}
              paints the pixels of the shape that face 'side' - rim highlights and shadows

TRANSFORMS (within the layer; optional region x,y,w,h)
  shift    {dx,dy, wrap?}
  flip     {axis: horizontal|vertical}
  rotate   {turns: 1|2|3}   quarter turns clockwise; the region should be square
  mirror   {axis: vertical|horizontal, from: left|right|top|bottom, center?}  copy one half onto the other. axis 'vertical' = left/right symmetry. center defaults to the canvas middle; e.g. center 15.5 on a 32px canvas, or 16 to mirror around pixel column 16.
  copy     {src:[x,y,w,h], dst:[x,y], from_layer?, from_frame?, flip_h?, flip_v?, skip_transparent?(default true)}

RECOLOR / ISOMETRIC
  adjust   {hue?(deg), saturation?(-100..100), lightness?(-100..100), contrast?(-100..100), invert?, snap?, x?,y?,w?,h?}  recolor existing pixels; with only_on=[colors] it retints one material. snap=true maps results back onto the palette. Use for enemy colour variants, night versions, hit flashes (lightness 60).
  iso_box  {x,y,a,b,h,top,left,right,outline?}  2:1 isometric box. x,y = top vertex; a = x-extent of the top edge going right-down, b = of the edge going left-down (both even); h = wall height. Light from the left: top lightest, left mid, right darkest. Stack boxes for furniture, crates, buildings.

PROCEDURAL
  script   {code, seed?}  sandboxed Lua, see aseprite_guide topic='script'

The result lists pixels changed per op. An op that changed 0 pixels is flagged - usually wrong coordinates, a mask that excluded everything, or the wrong layer."""

TOPICS["script"] = """SCRIPT OP (sandboxed Lua 5.4, for textures, noise, patterns, math-driven shapes)

{"op":"script","code":"...","seed":1}

Available inside the script (nothing else - no files, no OS, no Aseprite API):
  W, H                    canvas size
  frame, frames           current frame number and frame count (animate with t = (frame-1)/frames)
  px(x, y, color)         set a pixel (respects mask/only_on/clip of the op)
  get(x, y)               -> '#rrggbb' / '#rrggbbaa' or nil when transparent
  solid(x, y)             -> true when the pixel is not transparent
  rect(x,y,w,h,color,filled?)  ellipse(x,y,w,h,color,filled?)  circle(cx,cy,r,color,filled?)  line(x0,y0,x1,y1,color)
  rgb(r,g,b[,a])  hsv(h,s,v)  mix(c1,c2,t)   -> color strings   (h 0-360, s/v 0-1)
  nearest(color)          -> closest palette color
  pal                     -> array of palette colors (pal[1] is index 0)
  noise(x,y[,seed])       -> white noise 0..1, deterministic
  vnoise(x,y,scale[,seed])-> smooth value noise 0..1
  rand() / rand(n) / rand(a,b)   seeded random
  math, string, table, pairs, ipairs, print (output is returned)
Colors are '#rrggbb' strings, palette index numbers, or nil for transparent.

Example - starfield:
  for i=1,40 do local x,y=rand(0,W-1),rand(0,H-1); px(x,y, rand()<0.2 and '#ffffff' or '#8b9bb4') end
Example - shade a ball by distance from a light point, snapped to 3 colors:
  for y=0,H-1 do for x=0,W-1 do if solid(x,y) then
    local d = math.sqrt((x-10)^2+(y-9)^2)
    px(x,y, d<5 and '#ffe08a' or (d<11 and '#f2a33c' or '#b5651d'))
  end end end"""

TOPICS["sizes"] = """SIZES AND EXPORT

Canvas conventions: 8x8 micro, 16x16 classic tiles/items, 24x24 & 32x32 characters, 48x48 / 64x64 detailed characters and portraits, 96-128 bosses, 160x90 / 320x180 / 480x270 full scenes (16:9 that scale cleanly to 1080p).
Always export with an INTEGER scale (2,3,4,8...) - aseprite_export scale. Never resize pixel art by non-integer factors.
aseprite_transform: resize_canvas (add margin, anchor controls which side grows), trim, scale (integer upscaling of the source file - rarely wanted; prefer export scale), flip, rotate, color_mode.
Game engines: aseprite_export kind='sheet' with data=true writes a PNG sheet + JSON (frame rects, durations, tags)."""

TOPICS["troubleshooting"] = """TROUBLESHOOTING

- "layer ... not found" / "'layer' is required": call aseprite_get_info to list layers; names are case-sensitive.
- An op reports changed=0: coordinates outside the canvas, mask/only_on excluded every pixel, or the color equals what is already there. Check with aseprite_read_pixels.
- Colors look different from what was asked: the sprite is 'indexed' and colors snap to the nearest palette entry. Add colors with aseprite_palette action=add or work in RGB.
- Preview looks blurry/too small: pass scale, or region=[x,y,w,h] to zoom in.
- Outline cut off at the border: the art touches the canvas edge; aseprite_transform action=resize_canvas with a larger size.
- Lint codes: pillow_shading (shade from a light direction instead), line_doubles (remove L-corner pixels on curves), banding (1px bands hugging each other), orphan_pixels, near_duplicate_colors.
- Live view not updating: aseprite_live action=status; Aseprite must have been restarted after install, and files with unsaved manual edits are never reloaded.
- Made things worse: aseprite_undo (steps=N). History keeps the last 40 states per file.
- "outside the workspace": all files live in the workspace folder shown by aseprite_status; use relative paths.
- Aseprite not found: set ASEPRITE_EXE in the MCP server config.
- The user wants to see or hand-edit the file: aseprite_open_in_app opens it in the Aseprite window. An already open copy does not auto-reload after later tool calls; reopen it."""


def get(topic: str) -> str:
    key = (topic or "workflow").strip().lower()
    if key in ("index", "topics", "help"):
        return "Topics: " + ", ".join(sorted(TOPICS)) + ". Start with 'workflow'."
    if key not in TOPICS:
        return f"Unknown topic '{topic}'. Topics: " + ", ".join(sorted(TOPICS))
    return TOPICS[key]
