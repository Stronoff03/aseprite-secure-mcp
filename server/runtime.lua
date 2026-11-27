-- Aseprite MCP runtime (runs inside Aseprite in batch mode).
-- The Python server prepends:  local JOB = { ... }
-- JOB = { result_path = "...", steps = { {kind="open", ...}, ... } }
-- Written from scratch for this MCP server; uses only the Aseprite Lua API.

local pc = app.pixelColor
local floor, abs, min, max, ceil = math.floor, math.abs, math.min, math.max, math.ceil

local OUT = { ok = true, warnings = {}, steps = {} }
local spr = nil
local slice_list
local MODE = "rgb"
local TR = 0
local enc_cache, pal_cache = {}, {}

local function warn(s)
  if #OUT.warnings < 40 then OUT.warnings[#OUT.warnings + 1] = tostring(s) end
end
local function fail(s) error("MCPERR:" .. tostring(s), 0) end
local function need_sprite() if not spr then fail("no sprite is open") end end

-- ---------------------------------------------------------------- colour codec
local function refresh()
  enc_cache, pal_cache = {}, {}
  if spr.colorMode == ColorMode.RGB then MODE = "rgb"; TR = 0
  elseif spr.colorMode == ColorMode.INDEXED then MODE = "indexed"; TR = spr.transparentColor
  else MODE = "gray"; TR = 0 end
end

local function nearest_pal(r, g, b)
  local key = r * 65536 + g * 256 + b
  local hit = pal_cache[key]
  if hit then return hit end
  local pal = spr.palettes[1]
  local best, bestd = 0, math.huge
  for i = 0, #pal - 1 do
    if not (MODE == "indexed" and i == TR) then
      local c = pal:getColor(i)
      if c.alpha > 0 then
        local dr, dg, db = c.red - r, c.green - g, c.blue - b
        local d = 2 * dr * dr + 4 * dg * dg + 3 * db * db
        if d < bestd then best, bestd = i, d end
      end
    end
  end
  pal_cache[key] = best
  return best
end

local function enc(r, g, b, a)
  if MODE == "rgb" then
    if a <= 0 then return 0 end
    return pc.rgba(r, g, b, a)
  elseif MODE == "gray" then
    if a <= 0 then return 0 end
    return pc.graya(floor((r * 299 + g * 587 + b * 114) / 1000 + 0.5), a)
  end
  if a < 128 then return TR end
  return nearest_pal(r, g, b)
end

local function dec(v)
  if MODE == "rgb" then
    return pc.rgbaR(v), pc.rgbaG(v), pc.rgbaB(v), pc.rgbaA(v)
  elseif MODE == "gray" then
    local g = pc.grayaV(v)
    return g, g, g, pc.grayaA(v)
  end
  if v == TR then return 0, 0, 0, 0 end
  local c = spr.palettes[1]:getColor(v)
  return c.red, c.green, c.blue, c.alpha
end

local function is_tr(v)
  if MODE == "rgb" then return pc.rgbaA(v) == 0
  elseif MODE == "gray" then return pc.grayaA(v) == 0 end
  return v == TR
end

-- c = {r,g,b,a} or {p=index}
local function colv(c)
  if c == nil then fail("missing color") end
  if c.p ~= nil then
    local pal = spr.palettes[1]
    if c.p < 0 or c.p >= #pal then
      fail("palette index " .. c.p .. " is out of range (palette has " .. #pal .. " colors, indices 0.." .. (#pal - 1) .. ")")
    end
    if MODE == "indexed" then return c.p end
    local k = pal:getColor(c.p)
    return enc(k.red, k.green, k.blue, k.alpha)
  end
  return enc(c[1], c[2], c[3], c[4])
end

local function hex_of(v)
  local r, g, b, a = dec(v)
  if a == 0 then return nil end
  if a == 255 then return string.format("#%02x%02x%02x", r, g, b) end
  return string.format("#%02x%02x%02x%02x", r, g, b, a)
end

-- ---------------------------------------------------------------- layers / frames
local function all_layers(parent, acc, prefix)
  for _, l in ipairs(parent.layers) do
    local path = prefix .. l.name
    acc[#acc + 1] = { layer = l, path = path }
    if l.isGroup then all_layers(l, acc, path .. "/") end
  end
  return acc
end

local function layer_names()
  local names = {}
  for _, e in ipairs(all_layers(spr, {}, "")) do names[#names + 1] = "'" .. e.path .. "'" end
  return table.concat(names, ", ")
end

local function find_layer(name, allow_group)
  need_sprite()
  local ls = all_layers(spr, {}, "")
  if name == nil or name == "" then
    local found, n = nil, 0
    for _, e in ipairs(ls) do
      if e.layer.isImage then found = e; n = n + 1 end
    end
    if n == 1 then return found.layer, found.path end
    fail("this sprite has " .. n .. " image layers, so 'layer' is required. Layers: " .. layer_names())
  end
  local hit = nil
  for _, e in ipairs(ls) do if e.path == name then hit = e break end end
  if not hit then
    for _, e in ipairs(ls) do if e.layer.name == name then hit = e break end end
  end
  if not hit then fail("layer '" .. name .. "' not found. Existing layers: " .. layer_names()) end
  if hit.layer.isGroup and not allow_group then
    fail("'" .. name .. "' is a group layer; choose an image layer inside it")
  end
  return hit.layer, hit.path
end

local function chk_frame(n)
  need_sprite()
  if type(n) ~= "number" or n < 1 or n > #spr.frames or n ~= floor(n) then
    fail("frame " .. tostring(n) .. " does not exist (sprite has " .. #spr.frames .. " frame(s), numbered from 1)")
  end
  return n
end

local function frame_list(v)
  need_sprite()
  local t = {}
  if v == nil then return { 1 } end
  if v == "all" then
    for i = 1, #spr.frames do t[i] = i end
    return t
  end
  if type(v) == "number" then return { chk_frame(v) } end
  for _, f in ipairs(v) do t[#t + 1] = chk_frame(f) end
  return t
end

-- ---------------------------------------------------------------- canvases
-- Each (layer, frame) is edited on a full-canvas scratch image, then trimmed
-- and written back to the cel on flush.
local canvases = {}

local function blank_image()
  local img = Image(spr.width, spr.height, spr.colorMode)
  if TR ~= 0 then img:clear(TR) end
  return img
end

local function get_canvas(layer, path, fr)
  local key = path .. "@" .. fr
  local c = canvases[key]
  if c then return c end
  if layer.isTilemap then
    fail("layer '" .. path .. "' is a tilemap layer and cannot be painted directly; place tiles with aseprite_tilemap action=set_map")
  end
  local img = blank_image()
  local cel = layer:cel(fr)
  if cel then
    local src = cel.image
    local ox, oy = cel.position.x, cel.position.y
    for it in src:pixels() do
      local x, y = it.x + ox, it.y + oy
      if x >= 0 and y >= 0 and x < spr.width and y < spr.height then
        img:drawPixel(x, y, it())
      end
    end
  end
  c = { img = img, layer = layer, frame = fr, dirty = false, path = path }
  canvases[key] = c
  return c
end

local function flush()
  for _, c in pairs(canvases) do
    if c.dirty then
      local cel = c.layer:cel(c.frame)
      if c.layer.isBackground then
        if cel then cel.image = c.img; cel.position = Point(0, 0)
        else spr:newCel(c.layer, c.frame, c.img, Point(0, 0)) end
      else
        local rect = c.img:shrinkBounds(TR)
        if rect.isEmpty then
          if cel then spr:deleteCel(cel) end
        else
          local sub = Image(c.img, rect)
          if cel then
            cel.image = sub
            cel.position = Point(rect.x, rect.y)
          else
            spr:newCel(c.layer, c.frame, sub, Point(rect.x, rect.y))
          end
        end
      end
    end
  end
  canvases = {}
end

-- ---------------------------------------------------------------- drawing core
local cur, W, H, CHG = nil, 0, 0, 0
local mask_mode, only_on, clip, do_blend = 0, nil, nil, false

local function put(x, y, v)
  if x < 0 or y < 0 or x >= W or y >= H then return end
  if clip and (x < clip[1] or y < clip[2] or x > clip[3] or y > clip[4]) then return end
  local o = cur:getPixel(x, y)
  local otr = is_tr(o)
  if mask_mode == 1 then if otr then return end
  elseif mask_mode == 2 then if not otr then return end end
  if only_on and not only_on[otr and TR or o] then return end
  if do_blend then
    local r, g, b, a = dec(v)
    if a > 0 and a < 255 and not otr then
      local r0, g0, b0, a0 = dec(o)
      local fa = a / 255
      local ba = a0 / 255 * (1 - fa)
      local oa = fa + ba
      v = enc(floor((r * fa + r0 * ba) / oa + 0.5), floor((g * fa + g0 * ba) / oa + 0.5),
        floor((b * fa + b0 * ba) / oa + 0.5), floor(oa * 255 + 0.5))
    end
  end
  if o ~= v and not (otr and is_tr(v)) then
    cur:drawPixel(x, y, v)
    CHG = CHG + 1
  end
end

-- raw write: ignores mask/only_on/blend (used by region transforms)
local function rawput(x, y, v)
  if x < 0 or y < 0 or x >= W or y >= H then return end
  if clip and (x < clip[1] or y < clip[2] or x > clip[3] or y > clip[4]) then return end
  local o = cur:getPixel(x, y)
  if o ~= v and not (is_tr(o) and is_tr(v)) then
    cur:drawPixel(x, y, v)
    CHG = CHG + 1
  end
end

local function brush(x, y, v, th)
  if not th or th <= 1 then put(x, y, v) return end
  local o = floor((th - 1) / 2)
  for j = 0, th - 1 do for i = 0, th - 1 do put(x - o + i, y - o + j, v) end end
end

local function line(x0, y0, x1, y1, v, th)
  local dx, dy = abs(x1 - x0), -abs(y1 - y0)
  local sx = x0 < x1 and 1 or -1
  local sy = y0 < y1 and 1 or -1
  local err = dx + dy
  local guard = 0
  while true do
    brush(x0, y0, v, th)
    if x0 == x1 and y0 == y1 then break end
    local e2 = 2 * err
    if e2 >= dy then err = err + dy; x0 = x0 + sx end
    if e2 <= dx then err = err + dx; y0 = y0 + sy end
    guard = guard + 1
    if guard > 100000 then break end
  end
end

-- Generic shape rasteriser. An "edge" pixel is a shape pixel with a 4-neighbour
-- outside the shape, which yields thin, pixel-perfect (8-connected) outlines.
local function shape(pred, bx, by, bw, bh, fillv, linev)
  for y = by, by + bh - 1 do
    for x = bx, bx + bw - 1 do
      if pred(x, y) then
        local edge = not (pred(x - 1, y) and pred(x + 1, y) and pred(x, y - 1) and pred(x, y + 1))
        if edge and linev then put(x, y, linev)
        elseif fillv then put(x, y, fillv) end
      end
    end
  end
end

local function rect_pred(x, y, w, h, r)
  r = min(r or 0, floor(min(w, h) / 2))
  return function(px, py)
    if px < x or py < y or px >= x + w or py >= y + h then return false end
    if r <= 0 then return true end
    local cx, cy
    if px < x + r then cx = x + r - 0.5 elseif px >= x + w - r then cx = x + w - r - 0.5 else return true end
    if py < y + r then cy = y + r - 0.5 elseif py >= y + h - r then cy = y + h - r - 0.5 else return true end
    if r == 1 then return false end
    local dx, dy = px - cx, py - cy
    return dx * dx + dy * dy <= r * r
  end
end

local function ellipse_pred(x, y, w, h)
  local cx, cy = x + (w - 1) / 2, y + (h - 1) / 2
  local rx, ry = w / 2, h / 2
  return function(px, py)
    if px < x or py < y or px >= x + w or py >= y + h then return false end
    local dx, dy = (px - cx) / rx, (py - cy) / ry
    return dx * dx + dy * dy <= 1
  end
end

local function poly_fill(pts, v)
  local miny, maxy = math.huge, -math.huge
  for _, p in ipairs(pts) do miny = min(miny, p[2]); maxy = max(maxy, p[2]) end
  miny = max(miny, 0); maxy = min(maxy, H - 1)
  local n = #pts
  for y = miny, maxy do
    local xs = {}
    for i = 1, n do
      local a, b = pts[i], pts[i % n + 1]
      local y0, y1 = a[2], b[2]
      if (y0 <= y and y1 > y) or (y1 <= y and y0 > y) then
        xs[#xs + 1] = a[1] + (y - y0) / (y1 - y0) * (b[1] - a[1])
      end
    end
    table.sort(xs)
    for i = 1, #xs - 1, 2 do
      for x = ceil(xs[i]), floor(xs[i + 1]) do put(x, y, v) end
    end
  end
end

local function flood(x, y, v, tol, diag)
  if x < 0 or y < 0 or x >= W or y >= H then fail("fill start (" .. x .. "," .. y .. ") is outside the canvas " .. W .. "x" .. H) end
  local target = cur:getPixel(x, y)
  local ttr = is_tr(target)
  local tr, tg, tb, ta = dec(target)
  local function match(o)
    if o == target then return true end
    if ttr and is_tr(o) then return true end
    if tol <= 0 then return false end
    local r, g, b, a = dec(o)
    return abs(r - tr) <= tol and abs(g - tg) <= tol and abs(b - tb) <= tol and abs(a - ta) <= tol
  end
  local seen = {}
  local stack = { x, y }
  local sp = 2
  while sp > 0 do
    local cy = stack[sp]; local cx = stack[sp - 1]; sp = sp - 2
    if cx >= 0 and cy >= 0 and cx < W and cy < H
      and not (clip and (cx < clip[1] or cy < clip[2] or cx > clip[3] or cy > clip[4])) then
      local k = cy * W + cx
      if not seen[k] then
        seen[k] = true
        if match(cur:getPixel(cx, cy)) then
          put(cx, cy, v)
          stack[sp + 1] = cx + 1; stack[sp + 2] = cy
          stack[sp + 3] = cx - 1; stack[sp + 4] = cy
          stack[sp + 5] = cx; stack[sp + 6] = cy + 1
          stack[sp + 7] = cx; stack[sp + 8] = cy - 1
          sp = sp + 8
          if diag then
            stack[sp + 1] = cx + 1; stack[sp + 2] = cy + 1
            stack[sp + 3] = cx - 1; stack[sp + 4] = cy + 1
            stack[sp + 5] = cx + 1; stack[sp + 6] = cy - 1
            stack[sp + 7] = cx - 1; stack[sp + 8] = cy - 1
            sp = sp + 8
          end
        end
      end
    end
  end
end

-- ---------------------------------------------------------------- dithering
local B2 = { { 0, 2 }, { 3, 1 } }
local B4 = { { 0, 8, 2, 10 }, { 12, 4, 14, 6 }, { 3, 11, 1, 9 }, { 15, 7, 13, 5 } }
local B8 = {}
for y = 0, 7 do
  B8[y + 1] = {}
  for x = 0, 7 do
    B8[y + 1][x + 1] = 4 * B4[(y % 4) + 1][(x % 4) + 1] + B2[(y // 4) + 1][(x // 4) + 1]
  end
end

local function hash01(x, y, s)
  local h = (x * 374761393 + y * 668265263 + s * 2246822519) & 0xffffffff
  h = ((h ~ (h >> 13)) * 1274126177) & 0xffffffff
  h = h ~ (h >> 16)
  return (h & 0xffffff) / 0x1000000
end

local function thr(kind, x, y)
  if kind == "bayer2" then return (B2[(y % 2) + 1][(x % 2) + 1] + 0.5) / 4
  elseif kind == "bayer4" then return (B4[(y % 4) + 1][(x % 4) + 1] + 0.5) / 16
  elseif kind == "bayer8" then return (B8[(y % 8) + 1][(x % 8) + 1] + 0.5) / 64
  elseif kind == "checker" then return ((x + y) % 2 == 0) and 0.25 or 0.75
  elseif kind == "noise" then return hash01(x, y, 7)
  end
  return 0.5
end

-- ---------------------------------------------------------------- draw ops
local OPS = {}

function OPS.pixels(o)
  local v = colv(o.color)
  for _, p in ipairs(o.points) do put(p[1], p[2], v) end
end

function OPS.grid(o)
  local map = {}
  for ch, c in pairs(o.legend) do
    if c == "skip" then map[string.byte(ch)] = false else map[string.byte(ch)] = colv(c) end
  end
  local s = o.scale or 1
  for j, row in ipairs(o.rows) do
    for i = 1, #row do
      local v = map[string.byte(row, i)]
      if v then
        local X, Y = o.x + (i - 1) * s, o.y + (j - 1) * s
        if s == 1 then put(X, Y, v)
        else for b = 0, s - 1 do for a = 0, s - 1 do put(X + a, Y + b, v) end end end
      end
    end
  end
end

function OPS.line(o)
  line(o.x1, o.y1, o.x2, o.y2, colv(o.color), o.thickness)
end

function OPS.polyline(o)
  local v = colv(o.color)
  local pts = o.points
  for i = 1, #pts - 1 do line(pts[i][1], pts[i][2], pts[i + 1][1], pts[i + 1][2], v, o.thickness) end
  if o.closed and #pts > 2 then line(pts[#pts][1], pts[#pts][2], pts[1][1], pts[1][2], v, o.thickness) end
end

function OPS.polygon(o)
  local pts = o.points
  local fillv = o.fillc and colv(o.fillc) or nil
  local linev = o.linec and colv(o.linec) or nil
  if fillv then poly_fill(pts, fillv) end
  local ev = linev or fillv
  for i = 1, #pts do
    local a, b = pts[i], pts[i % #pts + 1]
    line(a[1], a[2], b[1], b[2], ev, 1)
  end
end

function OPS.rect(o)
  shape(rect_pred(o.x, o.y, o.w, o.h, o.corner), o.x, o.y, o.w, o.h,
    o.fillc and colv(o.fillc) or nil, o.linec and colv(o.linec) or nil)
end

function OPS.ellipse(o)
  shape(ellipse_pred(o.x, o.y, o.w, o.h), o.x, o.y, o.w, o.h,
    o.fillc and colv(o.fillc) or nil, o.linec and colv(o.linec) or nil)
end

function OPS.fill(o)
  if o.contiguous == false then
    local target = cur:getPixel(o.x, o.y)
    local v = colv(o.color)
    local src = cur:clone()
    for y = 0, H - 1 do for x = 0, W - 1 do
      local p = src:getPixel(x, y)
      if p == target or (is_tr(p) and is_tr(target)) then put(x, y, v) end
    end end
  else
    flood(o.x, o.y, colv(o.color), o.tolerance or 0, o.diagonal)
  end
end

function OPS.replace_color(o)
  local from, to = colv(o.from), colv(o.to)
  local ftr = is_tr(from)
  local fr, fg, fb, fa = dec(from)
  local tol = o.tolerance or 0
  for y = 0, H - 1 do for x = 0, W - 1 do
    local p = cur:getPixel(x, y)
    local hit = (p == from) or (ftr and is_tr(p))
    if not hit and tol > 0 and not is_tr(p) and not ftr then
      local r, g, b, a = dec(p)
      hit = abs(r - fr) <= tol and abs(g - fg) <= tol and abs(b - fb) <= tol and abs(a - fa) <= tol
    end
    if hit then put(x, y, to) end
  end end
end

function OPS.clear(o)
  local x, y, w, h = o.x or 0, o.y or 0, o.w or W, o.h or H
  for j = y, y + h - 1 do for i = x, x + w - 1 do put(i, j, TR) end end
end

function OPS.gradient(o)
  local cols = {}
  for i, c in ipairs(o.colors) do cols[i] = colv(c) end
  local n = #cols
  local x, y, w, h = o.x or 0, o.y or 0, o.w or W, o.h or H
  local dir = o.direction or "vertical"
  local kind = o.dither or "none"
  local dw = o.dither_width or 0.6
  local cx = o.cx or (x + (w - 1) / 2)
  local cy = o.cy or (y + (h - 1) / 2)
  local rad = o.radius or (max(w, h) / 2)
  for j = y, y + h - 1 do
    for i = x, x + w - 1 do
      local t
      if dir == "vertical" then t = (j - y + 0.5) / h
      elseif dir == "horizontal" then t = (i - x + 0.5) / w
      elseif dir == "diagonal" then t = ((i - x) + (j - y) + 1) / (w + h)
      elseif dir == "diagonal_up" then t = ((i - x) + (y + h - 1 - j) + 1) / (w + h)
      else
        local dx, dy = i - cx, j - cy
        t = math.sqrt(dx * dx + dy * dy) / rad
      end
      if t < 0 then t = 0 elseif t > 0.99999 then t = 0.99999 end
      local u = t * n
      local idx = floor(u)
      local fr = u - idx
      if kind ~= "none" and dw > 0 then
        local th = thr(kind, i, j)
        if fr > 1 - dw / 2 and idx < n - 1 then
          if (fr - (1 - dw / 2)) / dw > th then idx = idx + 1 end
        elseif fr < dw / 2 and idx > 0 then
          if 0.5 - fr / dw > th then idx = idx - 1 end
        end
      end
      put(i, j, cols[idx + 1])
    end
  end
end

function OPS.dither(o)
  local v = colv(o.color)
  local x, y, w, h = o.x or 0, o.y or 0, o.w or W, o.h or H
  local kind = o.pattern or "checker"
  local dens = o.density or 0.5
  for j = y, y + h - 1 do for i = x, x + w - 1 do
    if thr(kind, i, j) < dens then put(i, j, v) end
  end end
end

local N4 = { { 1, 0 }, { -1, 0 }, { 0, 1 }, { 0, -1 } }
local N8 = { { 1, 0 }, { -1, 0 }, { 0, 1 }, { 0, -1 }, { 1, 1 }, { -1, 1 }, { 1, -1 }, { -1, -1 } }

function OPS.outline(o)
  local src = cur:clone()
  local function solid(x, y)
    if x < 0 or y < 0 or x >= W or y >= H then return false end
    return not is_tr(src:getPixel(x, y))
  end
  local nb = o.corners and N8 or N4
  local auto = (o.color == "auto")
  local v = (not auto) and colv(o.color) or nil
  local f = o.darken or 0.5
  local touched = false
  for y = 0, H - 1 do
    for x = 0, W - 1 do
      local s = solid(x, y)
      if o.mode == "inner" then
        if s then
          for _, d in ipairs(nb) do
            if not solid(x + d[1], y + d[2]) then
              if auto then
                local r, g, b, a = dec(src:getPixel(x, y))
                local pv = enc(floor(r * f * 0.9), floor(g * f * 0.9), floor(min(255, b * f * 1.1)), 255)
                if o.snap then pv = colv({ p = nearest_pal(dec(pv)) }) end
                put(x, y, pv)
              else put(x, y, v) end
              break
            end
          end
        end
      else
        if s then
          if x == 0 or y == 0 or x == W - 1 or y == H - 1 then touched = true end
        else
          local n, sr, sg, sb = 0, 0, 0, 0
          for _, d in ipairs(nb) do
            if solid(x + d[1], y + d[2]) then
              n = n + 1
              if auto then
                local r, g, b = dec(src:getPixel(x + d[1], y + d[2]))
                sr = sr + r; sg = sg + g; sb = sb + b
              else break end
            end
          end
          if n > 0 then
            if auto then
              local pv = enc(floor(sr / n * f * 0.9), floor(sg / n * f * 0.9), floor(min(255, sb / n * f * 1.1)), 255)
              if o.snap then pv = colv({ p = nearest_pal(dec(pv)) }) end
              put(x, y, pv)
            else put(x, y, v) end
          end
        end
      end
    end
  end
  if touched and o.mode ~= "inner" then
    warn("outline: artwork touches the canvas edge, so the outer outline is cut off there. Shift the art inward (op 'shift') or enlarge the canvas (aseprite_transform resize_canvas).")
  end
end

local DIRS = {
  top = { { 0, -1 } }, bottom = { { 0, 1 } }, left = { { -1, 0 } }, right = { { 1, 0 } },
  top_left = { { 0, -1 }, { -1, 0 } }, top_right = { { 0, -1 }, { 1, 0 } },
  bottom_left = { { 0, 1 }, { -1, 0 } }, bottom_right = { { 0, 1 }, { 1, 0 } },
}

function OPS.edge_light(o)
  local src = cur:clone()
  local outside = {}
  if o.outside then for _, c in ipairs(o.outside) do outside[colv(c)] = true end end
  local function out(x, y)
    if x < 0 or y < 0 or x >= W or y >= H then return true end
    local p = src:getPixel(x, y)
    if is_tr(p) then return true end
    return outside[p] == true
  end
  local dirs = DIRS[o.side]
  local depth = o.depth or 1
  local v = colv(o.color)
  for y = 0, H - 1 do for x = 0, W - 1 do
    if not out(x, y) then
      local hit = false
      for _, d in ipairs(dirs) do
        for k = 1, depth do
          if out(x + d[1] * k, y + d[2] * k) then hit = true break end
        end
        if hit then break end
      end
      if hit then put(x, y, v) end
    end
  end end
end

local function region_of(o)
  local x, y = o.x or 0, o.y or 0
  local w, h = o.w or (W - x), o.h or (H - y)
  return x, y, w, h
end

function OPS.shift(o)
  local x, y, w, h = region_of(o)
  local src = cur:clone()
  for j = y, y + h - 1 do for i = x, x + w - 1 do rawput(i, j, TR) end end
  for j = y, y + h - 1 do for i = x, x + w - 1 do
    local p = src:getPixel(i, j)
    if not is_tr(p) then
      local nx, ny = i + o.dx, j + o.dy
      if o.wrap then
        nx = x + ((nx - x) % w); ny = y + ((ny - y) % h)
        rawput(nx, ny, p)
      elseif nx >= x and ny >= y and nx < x + w and ny < y + h then
        rawput(nx, ny, p)
      end
    end
  end end
end

function OPS.flip(o)
  local x, y, w, h = region_of(o)
  local src = cur:clone()
  for j = 0, h - 1 do for i = 0, w - 1 do
    local sx, sy = i, j
    if o.axis == "horizontal" then sx = w - 1 - i else sy = h - 1 - j end
    rawput(x + i, y + j, src:getPixel(x + sx, y + sy))
  end end
end

function OPS.rotate(o)
  local x, y, w, h = region_of(o)
  local src = cur:clone()
  local t = o.turns % 4
  if t == 0 then return end
  for j = y, y + h - 1 do for i = x, x + w - 1 do rawput(i, j, TR) end end
  for j = 0, h - 1 do for i = 0, w - 1 do
    local p = src:getPixel(x + i, y + j)
    if not is_tr(p) then
      local nx, ny
      if t == 1 then nx, ny = h - 1 - j, i
      elseif t == 2 then nx, ny = w - 1 - i, h - 1 - j
      else nx, ny = j, w - 1 - i end
      rawput(x + nx, y + ny, p)
    end
  end end
end

function OPS.mirror(o)
  local src = cur:clone()
  if o.axis == "vertical" then
    local c2 = o.center2 or (W - 1)
    for y = 0, H - 1 do
      for x = 0, W - 1 do
        local tx = c2 - x
        local take = (o.from == "left" and x * 2 < c2) or (o.from == "right" and x * 2 > c2)
        if take and tx >= 0 and tx < W then rawput(tx, y, src:getPixel(x, y)) end
      end
    end
  else
    local c2 = o.center2 or (H - 1)
    for y = 0, H - 1 do
      local ty = c2 - y
      local take = (o.from == "top" and y * 2 < c2) or (o.from == "bottom" and y * 2 > c2)
      if take and ty >= 0 and ty < H then
        for x = 0, W - 1 do rawput(x, ty, src:getPixel(x, y)) end
      end
    end
  end
end

function OPS.copy(o, ctx)
  local srcimg
  if o.from_layer or o.from_frame then
    local l, p = find_layer(o.from_layer or ctx.path)
    srcimg = get_canvas(l, p, chk_frame(o.from_frame or ctx.frame)).img
    if srcimg == cur then srcimg = cur:clone() end
  else
    srcimg = cur:clone()
  end
  local keep = (o.skip_transparent ~= false)
  for j = 0, o.sh - 1 do for i = 0, o.sw - 1 do
    local sx, sy = o.sx + i, o.sy + j
    if sx >= 0 and sy >= 0 and sx < W and sy < H then
      local p = srcimg:getPixel(sx, sy)
      local di, dj = i, j
      if o.flip_h then di = o.sw - 1 - i end
      if o.flip_v then dj = o.sh - 1 - j end
      if is_tr(p) then
        if not keep then put(o.dx + di, o.dy + dj, TR) end
      else
        put(o.dx + di, o.dy + dj, p)
      end
    end
  end end
end

local function rgb2hsl(r, g, b)
  r, g, b = r / 255, g / 255, b / 255
  local mx, mn = max(r, g, b), min(r, g, b)
  local l = (mx + mn) / 2
  if mx == mn then return 0, 0, l end
  local d = mx - mn
  local s = (l > 0.5) and d / (2 - mx - mn) or d / (mx + mn)
  local h
  if mx == r then h = (g - b) / d + (g < b and 6 or 0)
  elseif mx == g then h = (b - r) / d + 2
  else h = (r - g) / d + 4 end
  return h / 6, s, l
end

local function hsl2rgb(h, s, l)
  if s <= 0 then local v = floor(l * 255 + 0.5); return v, v, v end
  local q = (l < 0.5) and l * (1 + s) or l + s - l * s
  local p = 2 * l - q
  local function f(t)
    t = t % 1
    if t < 1 / 6 then return p + (q - p) * 6 * t end
    if t < 1 / 2 then return q end
    if t < 2 / 3 then return p + (q - p) * (2 / 3 - t) * 6 end
    return p
  end
  return floor(f(h + 1 / 3) * 255 + 0.5), floor(f(h) * 255 + 0.5), floor(f(h - 1 / 3) * 255 + 0.5)
end

local function clamp255(v) v = floor(v + 0.5); if v < 0 then return 0 elseif v > 255 then return 255 end; return v end

function OPS.adjust(o)
  local x, y, w, h = region_of(o)
  local memo = {}
  for j = y, y + h - 1 do for i = x, x + w - 1 do
    if i >= 0 and j >= 0 and i < W and j < H then
      local p = cur:getPixel(i, j)
      if not is_tr(p) then
        local nv = memo[p]
        if nv == nil then
          local r, g, b, a = dec(p)
          if o.invert then r, g, b = 255 - r, 255 - g, 255 - b end
          if o.contrast ~= 0 then
            local f = (100 + o.contrast) / 100
            f = f * f
            r, g, b = clamp255((r - 128) * f + 128), clamp255((g - 128) * f + 128), clamp255((b - 128) * f + 128)
          end
          if o.hue ~= 0 or o.saturation ~= 0 or o.lightness ~= 0 then
            local hh, s, l = rgb2hsl(r, g, b)
            hh = (hh + o.hue / 360) % 1
            s = max(0, min(1, s * (1 + o.saturation / 100)))
            if o.lightness > 0 then l = l + (1 - l) * o.lightness / 100 else l = l * (1 + o.lightness / 100) end
            r, g, b = hsl2rgb(hh, s, max(0, min(1, l)))
          end
          nv = enc(r, g, b, a)
          if o.snap then nv = colv({ p = nearest_pal(r, g, b) }) end
          memo[p] = nv
        end
        put(i, j, nv)
      end
    end
  end end
end

-- 2:1 isometric box. (x,y) = top vertex; a / b = x-extent of the right / left top edges; h = wall height.
function OPS.iso_box(o)
  local a, b, hh = o.a, o.b, o.h
  local function face(px, py)
    local xs, ys = px - o.x + 0.5, py - o.y + 0.5
    local al, be = xs / 2 + ys, -xs / 2 + ys
    if al >= 0 and al < a and be >= 0 and be < b then return 1 end
    local t = al - a
    if t >= 0 and t < hh and be - t >= 0 and be - t < b then return 3 end
    t = be - b
    if t >= 0 and t < hh and al - t >= 0 and al - t < a then return 2 end
    return 0
  end
  local cols = { colv(o.top), colv(o.left), colv(o.right) }
  local ol = o.outline and colv(o.outline) or nil
  for py = o.y, o.y + (a + b) // 2 + hh do
    for px = o.x - b, o.x + a do
      local f = face(px, py)
      if f ~= 0 then
        if ol and (face(px - 1, py) == 0 or face(px + 1, py) == 0 or face(px, py - 1) == 0 or face(px, py + 1) == 0) then
          put(px, py, ol)
        else
          put(px, py, cols[f])
        end
      end
    end
  end
end

function OPS.ramp_shift(o)
  local idx, vals = {}, {}
  for i, c in ipairs(o.ramp) do vals[i] = colv(c); idx[vals[i]] = i end
  local n = #vals
  local x, y, w, h = region_of(o)
  for j = y, y + h - 1 do for i = x, x + w - 1 do
    if i >= 0 and j >= 0 and i < W and j < H then
      local k = idx[cur:getPixel(i, j)]
      if k then
        local t = k + o.steps
        if t < 1 then t = 1 elseif t > n then t = n end
        if t ~= k then put(i, j, vals[t]) end
      end
    end
  end end
end

-- ---- sandboxed procedural script -------------------------------------------
local function parse_script_color(c, cache)
  if c == nil or c == false or c == "transparent" then return TR end
  local hit = cache[c]
  if hit then return hit end
  local v
  if type(c) == "number" then
    v = colv({ p = floor(c) })
  elseif type(c) == "string" then
    local h = c:gsub("^#", "")
    if not h:match("^%x+$") or (#h ~= 6 and #h ~= 8 and #h ~= 3) then
      fail("script: bad color '" .. c .. "' (use '#rrggbb', '#rrggbbaa', a palette index number, or nil for transparent)")
    end
    if #h == 3 then h = h:sub(1, 1):rep(2) .. h:sub(2, 2):rep(2) .. h:sub(3, 3):rep(2) end
    local r, g, b = tonumber(h:sub(1, 2), 16), tonumber(h:sub(3, 4), 16), tonumber(h:sub(5, 6), 16)
    local a = (#h == 8) and tonumber(h:sub(7, 8), 16) or 255
    v = enc(r, g, b, a)
  else
    fail("script: bad color value of type " .. type(c))
  end
  cache[c] = v
  return v
end

local function copy_table(t, skip)
  local r = {}
  for k, v in pairs(t) do if not (skip and skip[k]) then r[k] = v end end
  return r
end

function OPS.script(o, ctx)
  local cache = {}
  local function C(c) return parse_script_color(c, cache) end
  local function I(n)
    if type(n) ~= "number" or n ~= n then fail("script: coordinate must be a number") end
    return floor(n + 0.5)
  end
  local function tohex(r, g, b, a)
    local function cl(n) n = floor(n + 0.5); if n < 0 then return 0 elseif n > 255 then return 255 end; return n end
    if a == nil or a >= 255 then return string.format("#%02x%02x%02x", cl(r), cl(g), cl(b)) end
    return string.format("#%02x%02x%02x%02x", cl(r), cl(g), cl(b), cl(a))
  end
  local function rgba_of(c)
    local v = C(c)
    return dec(v)
  end
  local seed = o.seed or 1
  local rng = (seed * 2654435761) & 0x7fffffff
  local logs = {}
  local env = {
    W = W, H = H, frame = ctx.frame, frames = #spr.frames,
    math = copy_table(math), table = copy_table(table), string = copy_table(string, { dump = true }),
    pairs = pairs, ipairs = ipairs, tostring = tostring, tonumber = tonumber, type = type,
    select = select, unpack = table.unpack, error = error, assert = assert, pcall = pcall,
  }
  env.px = function(x, y, c) put(I(x), I(y), C(c)) end
  env.get = function(x, y)
    x, y = I(x), I(y)
    if x < 0 or y < 0 or x >= W or y >= H then return nil end
    return hex_of(cur:getPixel(x, y))
  end
  env.solid = function(x, y)
    x, y = I(x), I(y)
    if x < 0 or y < 0 or x >= W or y >= H then return false end
    return not is_tr(cur:getPixel(x, y))
  end
  env.rgb = function(r, g, b, a) return tohex(r, g, b, a) end
  env.hsv = function(h, s, v)
    h = (h % 360) / 60
    local i = floor(h)
    local f = h - i
    local p, q, t = v * (1 - s), v * (1 - s * f), v * (1 - s * (1 - f))
    local r, g, b
    if i == 0 then r, g, b = v, t, p elseif i == 1 then r, g, b = q, v, p
    elseif i == 2 then r, g, b = p, v, t elseif i == 3 then r, g, b = p, q, v
    elseif i == 4 then r, g, b = t, p, v else r, g, b = v, p, q end
    return tohex(r * 255, g * 255, b * 255)
  end
  env.mix = function(c1, c2, t)
    local r1, g1, b1, a1 = rgba_of(c1)
    local r2, g2, b2, a2 = rgba_of(c2)
    return tohex(r1 + (r2 - r1) * t, g1 + (g2 - g1) * t, b1 + (b2 - b1) * t, a1 + (a2 - a1) * t)
  end
  env.nearest = function(c)
    local r, g, b, a = rgba_of(c)
    if a == 0 then return nil end
    local k = spr.palettes[1]:getColor(nearest_pal(r, g, b))
    return tohex(k.red, k.green, k.blue)
  end
  env.line = function(x0, y0, x1, y1, c) line(I(x0), I(y0), I(x1), I(y1), C(c), 1) end
  env.rect = function(x, y, w, h, c, filled)
    x, y, w, h = I(x), I(y), I(w), I(h)
    local v = C(c)
    if filled == false then shape(rect_pred(x, y, w, h, 0), x, y, w, h, nil, v)
    else shape(rect_pred(x, y, w, h, 0), x, y, w, h, v, nil) end
  end
  env.ellipse = function(x, y, w, h, c, filled)
    x, y, w, h = I(x), I(y), I(w), I(h)
    local v = C(c)
    if filled == false then shape(ellipse_pred(x, y, w, h), x, y, w, h, nil, v)
    else shape(ellipse_pred(x, y, w, h), x, y, w, h, v, nil) end
  end
  env.circle = function(cx, cy, r, c, filled)
    env.ellipse(I(cx) - I(r), I(cy) - I(r), 2 * I(r) + 1, 2 * I(r) + 1, c, filled)
  end
  env.noise = function(x, y, s) return hash01(I(x), I(y), I(s or seed)) end
  env.vnoise = function(x, y, scale, s)
    scale = scale or 4; s = I(s or seed)
    local fx, fy = x / scale, y / scale
    local x0, y0 = floor(fx), floor(fy)
    local tx, ty = fx - x0, fy - y0
    tx = tx * tx * (3 - 2 * tx); ty = ty * ty * (3 - 2 * ty)
    local a, b = hash01(x0, y0, s), hash01(x0 + 1, y0, s)
    local c, d = hash01(x0, y0 + 1, s), hash01(x0 + 1, y0 + 1, s)
    return (a + (b - a) * tx) * (1 - ty) + (c + (d - c) * tx) * ty
  end
  env.rand = function(a, b)
    rng = (rng * 1103515245 + 12345) & 0x7fffffff
    local f = rng / 0x80000000
    if a == nil then return f end
    if b == nil then return 1 + floor(f * a) end
    return a + floor(f * (b - a + 1))
  end
  env.print = function(...)
    if #logs < 30 then
      local parts = {}
      for i = 1, select("#", ...) do parts[#parts + 1] = tostring((select(i, ...))) end
      logs[#logs + 1] = table.concat(parts, " ")
    end
  end
  local pal = {}
  local p = spr.palettes[1]
  for i = 0, min(#p, 256) - 1 do
    local k = p:getColor(i)
    pal[i + 1] = tohex(k.red, k.green, k.blue, k.alpha)
  end
  env.pal = pal

  local fn, err = load(o.code, "=script", "t", env)
  if not fn then fail("script syntax error: " .. tostring(err)) end
  local hooked = false
  if debug and debug.sethook then
    debug.sethook(function() error("script exceeded the instruction budget (infinite loop?)", 0) end, "", 300000000)
    hooked = true
  end
  local ok, e = pcall(fn)
  if hooked then debug.sethook() end
  if not ok then
    if type(e) == "string" and e:sub(1, 7) == "MCPERR:" then error(e, 0) end
    fail("script runtime error: " .. tostring(e))
  end
  if #logs > 0 then ctx.logs = logs end
end

-- ---------------------------------------------------------------- steps
local STEP = {}

function STEP.open(o)
  local ok, s = pcall(function()
    if o.one_frame then return Sprite { fromFile = o.path, oneFrame = true } end
    return Sprite { fromFile = o.path }
  end)
  if not ok or not s then fail("could not open '" .. tostring(o.path) .. "': " .. tostring(s)) end
  spr = s
  refresh()
  return {}
end

local function set_palette(colors)
  local list = {}
  for _, c in ipairs(colors) do list[#list + 1] = c end
  if spr.colorMode == ColorMode.INDEXED and (#list == 0 or list[1][4] ~= 0) then
    table.insert(list, 1, { 0, 0, 0, 0 })
  end
  if #list > 256 then fail("a palette can hold at most 256 colors") end
  local pal = Palette(#list)
  for i, c in ipairs(list) do
    pal:setColor(i - 1, Color { r = c[1], g = c[2], b = c[3], a = c[4] })
  end
  spr:setPalette(pal)
  refresh()
end

local function palette_hex()
  local pal = spr.palettes[1]
  local t = {}
  for i = 0, min(#pal, 256) - 1 do
    local c = pal:getColor(i)
    if c.alpha == 255 then t[#t + 1] = string.format("#%02x%02x%02x", c.red, c.green, c.blue)
    else t[#t + 1] = string.format("#%02x%02x%02x%02x", c.red, c.green, c.blue, c.alpha) end
  end
  return t
end

function STEP.create(o)
  local cm = ColorMode.RGB
  if o.color_mode == "indexed" then cm = ColorMode.INDEXED elseif o.color_mode == "gray" then cm = ColorMode.GRAY end
  spr = Sprite(o.width, o.height, cm)
  refresh()
  if o.palette then set_palette(o.palette) end
  local names = o.layers
  spr.layers[1].name = names[1]
  for i = 2, #names do
    local l = spr:newLayer()
    l.name = names[i]
  end
  for i = 2, o.frames do spr:newEmptyFrame(i) end
  for i = 1, #spr.frames do spr.frames[i].duration = o.duration_ms / 1000 end
  return {}
end

function STEP.info(o)
  need_sprite()
  local r = {
    width = spr.width, height = spr.height, color_mode = MODE,
    frame_count = #spr.frames, frames = {}, layers = {}, tags = {},
  }
  for i, f in ipairs(spr.frames) do r.frames[i] = floor(f.duration * 1000 + 0.5) end
  for _, e in ipairs(all_layers(spr, {}, "")) do
    local l = e.layer
    local item = {
      name = e.path, kind = l.isGroup and "group" or (l.isTilemap and "tilemap" or (l.isBackground and "background" or "image")),
      visible = l.isVisible,
    }
    if not l.isGroup then
      item.opacity = l.opacity
      local bm = "normal"
      if l.blendMode ~= BlendMode.NORMAL then
        for k, v in pairs(BlendMode) do if v == l.blendMode then bm = string.lower(k) end end
      end
      item.blend_mode = bm
      local cels = {}
      for i = 1, #spr.frames do if l:cel(i) then cels[#cels + 1] = i end end
      item.cel_frames = cels
      item.cel_count = #cels
    end
    r.layers[#r.layers + 1] = item
  end
  for _, t in ipairs(spr.tags) do
    local dir = "forward"
    if t.aniDir == AniDir.REVERSE then dir = "reverse"
    elseif t.aniDir == AniDir.PING_PONG then dir = "pingpong"
    elseif AniDir.PING_PONG_REVERSE and t.aniDir == AniDir.PING_PONG_REVERSE then dir = "pingpong_reverse" end
    r.tags[#r.tags + 1] = { name = t.name, from = t.fromFrame.frameNumber, to = t.toFrame.frameNumber, direction = dir }
  end
  r.palette = palette_hex()
  r.slices = slice_list()
  r.palette_size = #spr.palettes[1]
  if MODE == "indexed" then r.transparent_index = TR end
  return r
end

function STEP.draw(o)
  need_sprite()
  local frames = frame_list(o.frames)
  local report = {}
  for _, fr in ipairs(frames) do
    for i, op in ipairs(o.ops) do
      local layer, path = find_layer(op.layer or o.layer)
      local f = op.frame and chk_frame(op.frame) or fr
      if not (op.frame and fr ~= frames[1]) then
        local c = get_canvas(layer, path, f)
        cur, W, H, CHG = c.img, spr.width, spr.height, 0
        mask_mode = (op.mask == "inside") and 1 or ((op.mask == "outside") and 2 or 0)
        only_on = nil
        if op.only_on then
          only_on = {}
          for _, col in ipairs(op.only_on) do
            local v = colv(col)
            only_on[is_tr(v) and TR or v] = true
          end
        end
        clip = nil
        if op.clip then
          clip = { op.clip[1], op.clip[2], op.clip[1] + op.clip[3] - 1, op.clip[2] + op.clip[4] - 1 }
        end
        do_blend = (op.blend == true)
        local fn = OPS[op.op]
        if not fn then fail("unknown draw op '" .. tostring(op.op) .. "'") end
        local ctx = { frame = f, path = path }
        local ok, err = pcall(fn, op, ctx)
        if not ok then
          local msg = tostring(err)
          if msg:sub(1, 7) == "MCPERR:" then msg = msg:sub(8) end
          fail("ops[" .. (i - 1) .. "] (" .. op.op .. "): " .. msg)
        end
        if CHG > 0 then c.dirty = true end
        local item = { i = i - 1, op = op.op, changed = CHG, frame = f, layer = path }
        if ctx.logs then item.print = ctx.logs end
        report[#report + 1] = item
      end
    end
  end
  flush()
  return { ops = report }
end

function STEP.layer(o)
  need_sprite()
  local a = o.action
  local function apply_props(l)
    if o.opacity ~= nil then l.opacity = o.opacity end
    if o.visible ~= nil then l.isVisible = o.visible end
    if o.blend_mode then
      local bm = BlendMode[string.upper(o.blend_mode)]
      if bm == nil then fail("unknown blend_mode '" .. o.blend_mode .. "'") end
      l.blendMode = bm
    end
  end
  local function place(l)
    if o.parent then
      local g = find_layer(o.parent, true)
      if not g.isGroup then fail("parent '" .. o.parent .. "' is not a group layer") end
      l.parent = g
    end
    if o.above then
      local ref = find_layer(o.above, true)
      l.parent = ref.parent
      l.stackIndex = ref.stackIndex + 1
    elseif o.below then
      local ref = find_layer(o.below, true)
      l.parent = ref.parent
      l.stackIndex = ref.stackIndex
    end
  end
  if a == "add" or a == "add_group" then
    for _, e in ipairs(all_layers(spr, {}, "")) do
      if e.layer.name == o.name then fail("a layer named '" .. o.name .. "' already exists; layer names must be unique") end
    end
    local l = (a == "add") and spr:newLayer() or spr:newGroup()
    l.name = o.name
    if a == "add" then apply_props(l) end
    place(l)
  elseif a == "delete" then
    local l = find_layer(o.name, true)
    spr:deleteLayer(l)
  elseif a == "rename" then
    local l = find_layer(o.name, true)
    l.name = o.new_name
  elseif a == "set" then
    local l = find_layer(o.name, true)
    if l.isGroup then
      if o.visible ~= nil then l.isVisible = o.visible end
    else apply_props(l) end
  elseif a == "move" then
    local l = find_layer(o.name, true)
    if o.above or o.below or o.parent then place(l)
    elseif o.index then l.stackIndex = o.index
    else fail("move needs 'above', 'below', 'parent' or 'index'") end
  elseif a == "duplicate" then
    local src = find_layer(o.name)
    local l = spr:newLayer()
    l.name = o.new_name or (src.name .. " copy")
    l.opacity = src.opacity
    l.blendMode = src.blendMode
    for i = 1, #spr.frames do
      local cel = src:cel(i)
      if cel then spr:newCel(l, i, cel.image:clone(), cel.position) end
    end
    l.parent = src.parent
    l.stackIndex = src.stackIndex + 1
  elseif a == "merge_down" then
    local l = find_layer(o.name)
    if l.stackIndex <= 1 then fail("'" .. o.name .. "' is the bottom layer; nothing to merge into") end
    app.sprite = spr
    app.layer = l
    app.command.MergeDownLayer()
  elseif a == "flatten" then
    spr:flatten()
  else
    fail("unknown layer action '" .. tostring(a) .. "'")
  end
  return {}
end

local function copy_frame_cels(src, dst)
  for _, e in ipairs(all_layers(spr, {}, "")) do
    if e.layer.isImage then
      local cel = e.layer:cel(src)
      local old = e.layer:cel(dst)
      if old then spr:deleteCel(old) end
      if cel then
        local nc = spr:newCel(e.layer, dst, cel.image:clone(), cel.position)
        nc.opacity = cel.opacity
      end
    end
  end
  spr.frames[dst].duration = spr.frames[src].duration
end

function STEP.frame(o)
  need_sprite()
  local a = o.action
  if a == "add" then
    local after = o.after or #spr.frames
    if after < 0 or after > #spr.frames then fail("'after' must be between 0 and " .. #spr.frames) end
    local count = o.count or 1
    local src = o.copy_from
    if src then chk_frame(src) end
    local dur = src and spr.frames[src].duration or spr.frames[max(1, after)].duration
    local added = {}
    for i = 1, count do
      local pos = after + i
      spr:newEmptyFrame(pos)
      local s = src
      if s and s >= pos then s = s + i end
      if s then copy_frame_cels(s, pos) else spr.frames[pos].duration = dur end
      if o.duration_ms then spr.frames[pos].duration = o.duration_ms / 1000 end
      added[#added + 1] = pos
    end
    return { added = added, frame_count = #spr.frames }
  elseif a == "delete" then
    local fl = frame_list(o.frames)
    table.sort(fl, function(x, y) return x > y end)
    if #fl >= #spr.frames then fail("cannot delete every frame; a sprite needs at least one") end
    local last = nil
    for _, f in ipairs(fl) do
      if f ~= last then spr:deleteFrame(f) end
      last = f
    end
    return { frame_count = #spr.frames }
  elseif a == "set_duration" then
    for _, f in ipairs(frame_list(o.frames or "all")) do spr.frames[f].duration = o.duration_ms / 1000 end
  elseif a == "copy" then
    chk_frame(o.from)
    for _, f in ipairs(frame_list(o.frames)) do
      if f ~= o.from then copy_frame_cels(o.from, f) end
    end
  else
    fail("unknown frame action '" .. tostring(a) .. "'")
  end
  return { frame_count = #spr.frames }
end

local function cel_one(o)
  need_sprite()
  local a = o.action
  local layer = find_layer(o.layer)
  if a == "copy" then
    local src = layer:cel(chk_frame(o.from_frame))
    local dstl = o.to_layer and find_layer(o.to_layer) or layer
    for _, f in ipairs(frame_list(o.frames)) do
      if not (dstl == layer and f == o.from_frame) then
        local old = dstl:cel(f)
        if old then spr:deleteCel(old) end
        if src then
          local nc = spr:newCel(dstl, f, src.image:clone(),
            Point(src.position.x + (o.dx or 0), src.position.y + (o.dy or 0)))
          nc.opacity = src.opacity
        end
      end
    end
    if not src then warn("cel copy: source cel (layer '" .. o.layer .. "', frame " .. o.from_frame .. ") is empty, so the targets were cleared") end
  elseif a == "clear" then
    for _, f in ipairs(frame_list(o.frames)) do
      local c = layer:cel(f)
      if c then spr:deleteCel(c) end
    end
  elseif a == "move" then
    local n = 0
    for _, f in ipairs(frame_list(o.frames)) do
      local c = layer:cel(f)
      if c then
        c.position = Point(c.position.x + (o.dx or 0), c.position.y + (o.dy or 0))
        n = n + 1
      end
    end
    if n == 0 then warn("cel move: no cels found on the given frames") end
  elseif a == "set_opacity" then
    for _, f in ipairs(frame_list(o.frames)) do
      local c = layer:cel(f)
      if c then c.opacity = o.opacity end
    end
  elseif a == "link" then
    if not layer:cel(chk_frame(o.from_frame)) then fail("source cel (frame " .. o.from_frame .. ") is empty; nothing to link") end
    local fl = { o.from_frame }
    for _, f in ipairs(frame_list(o.frames)) do if f ~= o.from_frame then fl[#fl + 1] = f end end
    table.sort(fl)
    if fl[1] ~= o.from_frame then fail("link: from_frame must be the lowest frame of the set (targets come after it)") end
    app.sprite = spr
    app.layer = layer
    app.range.layers = { layer }
    app.range.frames = fl
    app.command.LinkCels()
  elseif a == "oscillate" or a == "tween" then
    local fl = frame_list(o.frames)
    local n = #fl
    local moved = 0
    for i, f in ipairs(fl) do
      local c = layer:cel(f)
      if c then
        local ox, oy = 0, 0
        if a == "oscillate" then
          local sv = math.sin(2 * math.pi * ((i - 1) / o.period + (o.phase or 0)))
          ox = floor((o.ax or 0) * sv + 0.5)
          oy = floor((o.ay or 0) * sv + 0.5)
        else
          local t = (n > 1) and (i - 1) / (n - 1) or 1
          if o.easing == "ease_in" then t = t * t
          elseif o.easing == "ease_out" then t = 1 - (1 - t) * (1 - t)
          elseif o.easing == "ease_in_out" then t = t * t * (3 - 2 * t) end
          ox = floor((o.dx or 0) * t + 0.5)
          oy = floor((o.dy or 0) * t + 0.5)
          if o.opacity_from then c.opacity = floor(o.opacity_from + (o.opacity_to - o.opacity_from) * t + 0.5) end
        end
        c.position = Point(c.position.x + ox, c.position.y + oy)
        moved = moved + 1
      end
    end
    if moved == 0 then warn("cel " .. a .. ": layer '" .. layer.name .. "' has no content on those frames") end
  else
    fail("unknown cel action '" .. tostring(a) .. "'")
  end
  return {}
end

function STEP.cel(o)
  need_sprite()
  if o.all_layers then
    for _, e in ipairs(all_layers(spr, {}, "")) do
      if e.layer.isImage and not e.layer.isTilemap then o.layer = e.path; cel_one(o) end
    end
  elseif o.layers then
    for _, nme in ipairs(o.layers) do o.layer = nme; cel_one(o) end
  else
    cel_one(o)
  end
  return {}
end

function STEP.tag(o)
  need_sprite()
  local a = o.action
  local function find_tag(name)
    for _, t in ipairs(spr.tags) do if t.name == name then return t end end
    local names = {}
    for _, t in ipairs(spr.tags) do names[#names + 1] = "'" .. t.name .. "'" end
    fail("tag '" .. tostring(name) .. "' not found. Existing tags: " .. table.concat(names, ", "))
  end
  local function props(t)
    if o.direction then
      local map = { forward = AniDir.FORWARD, reverse = AniDir.REVERSE, pingpong = AniDir.PING_PONG,
        pingpong_reverse = AniDir.PING_PONG_REVERSE }
      if map[o.direction] == nil then fail("unknown direction '" .. o.direction .. "'") end
      t.aniDir = map[o.direction]
    end
    if o.repeats ~= nil then pcall(function() t.repeats = o.repeats end) end
    if o.color then t.color = Color { r = o.color[1], g = o.color[2], b = o.color[3], a = 255 } end
  end
  if a == "add" then
    for _, t in ipairs(spr.tags) do
      if t.name == o.name then fail("a tag named '" .. o.name .. "' already exists") end
    end
    chk_frame(o.from); chk_frame(o.to)
    if o.to < o.from then fail("'to' must be >= 'from'") end
    local t = spr:newTag(o.from, o.to)
    t.name = o.name
    props(t)
  elseif a == "delete" then
    spr:deleteTag(find_tag(o.name))
  elseif a == "set" then
    local t = find_tag(o.name)
    if o.from then t.fromFrame = spr.frames[chk_frame(o.from)] end
    if o.to then t.toFrame = spr.frames[chk_frame(o.to)] end
    if o.new_name then t.name = o.new_name end
    props(t)
  else
    fail("unknown tag action '" .. tostring(a) .. "'")
  end
  return {}
end

local function each_cel_pixel(fn)
  for _, cel in ipairs(spr.cels) do
    local img = cel.image
    for it in img:pixels() do
      local nv = fn(it())
      if nv ~= nil then it(nv) end
    end
  end
end

function STEP.palette(o)
  need_sprite()
  local a = o.action
  if a == "set" then
    set_palette(o.colors)
  elseif a == "add" then
    local pal = spr.palettes[1]
    local have = {}
    for i = 0, #pal - 1 do
      local c = pal:getColor(i)
      have[c.red * 16777216 + c.green * 65536 + c.blue * 256 + c.alpha] = true
    end
    local added = 0
    for _, c in ipairs(o.colors) do
      local key = c[1] * 16777216 + c[2] * 65536 + c[3] * 256 + c[4]
      if not have[key] then
        if #pal >= 256 then fail("palette is full (256 colors)") end
        pal:resize(#pal + 1)
        pal:setColor(#pal - 1, Color { r = c[1], g = c[2], b = c[3], a = c[4] })
        have[key] = true
        added = added + 1
      end
    end
    refresh()
    return { added = added, palette = palette_hex() }
  elseif a == "from_sprite" then
    if MODE ~= "rgb" then fail("from_sprite only works on RGB sprites") end
    local seen, list = {}, {}
    for _, cel in ipairs(spr.cels) do
      for it in cel.image:pixels() do
        local v = it()
        if pc.rgbaA(v) == 255 and not seen[v] then
          seen[v] = true
          list[#list + 1] = { pc.rgbaR(v), pc.rgbaG(v), pc.rgbaB(v), 255 }
          if #list > 256 then fail("the sprite uses more than 256 opaque colors; use action 'reduce_colors' first") end
        end
      end
    end
    table.sort(list, function(p, q)
      local lp = p[1] * 299 + p[2] * 587 + p[3] * 114
      local lq = q[1] * 299 + q[2] * 587 + q[3] * 114
      return lp < lq
    end)
    if #list == 0 then fail("the sprite has no opaque pixels yet") end
    set_palette(list)
  elseif a == "snap_to_palette" then
    if MODE ~= "rgb" then fail("snap_to_palette only works on RGB sprites (indexed sprites are always on-palette)") end
    local changed = 0
    local memo = {}
    each_cel_pixel(function(v)
      local al = pc.rgbaA(v)
      if al == 0 then return nil end
      local nv = memo[v]
      if nv == nil then
        local k = spr.palettes[1]:getColor(nearest_pal(pc.rgbaR(v), pc.rgbaG(v), pc.rgbaB(v)))
        nv = pc.rgba(k.red, k.green, k.blue, o.keep_alpha and al or 255)
        memo[v] = nv
      end
      if nv ~= v then changed = changed + 1; return nv end
      return nil
    end)
    return { pixels_changed = changed, palette = palette_hex() }
  elseif a == "reduce_colors" then
    app.sprite = spr
    local was = MODE
    if was ~= "rgb" then app.command.ChangePixelFormat { format = "rgb" } end
    app.command.ColorQuantization { ui = false, maxColors = o.max_colors, withAlpha = false }
    app.command.ChangePixelFormat { format = "indexed", dithering = "none" }
    if was ~= "indexed" then app.command.ChangePixelFormat { format = "rgb" } end
    refresh()
  elseif a == "save" then
    spr.palettes[1]:saveAs(o.out)
    return { saved = o.out_rel }
  else
    fail("unknown palette action '" .. tostring(a) .. "'")
  end
  return { palette = palette_hex() }
end

function STEP.transform(o)
  need_sprite()
  app.sprite = spr
  local a = o.action
  if a == "resize_canvas" then
    local w, h = o.width or spr.width, o.height or spr.height
    local ax, ay = o.ax or 0.5, o.ay or 0.5
    local x = -floor((w - spr.width) * ax + 0.5)
    local y = -floor((h - spr.height) * ay + 0.5)
    spr:crop(x, y, w, h)
  elseif a == "crop" then
    spr:crop(o.x, o.y, o.width, o.height)
  elseif a == "trim" then
    local x0, y0, x1, y1 = math.huge, math.huge, -math.huge, -math.huge
    for _, cel in ipairs(spr.cels) do
      local b = cel.bounds
      x0 = min(x0, b.x); y0 = min(y0, b.y)
      x1 = max(x1, b.x + b.width); y1 = max(y1, b.y + b.height)
    end
    if x1 < x0 then fail("nothing to trim: the sprite is empty") end
    local pad = o.padding or 0
    x0 = max(0, x0) - pad; y0 = max(0, y0) - pad
    x1 = min(spr.width, x1) + pad; y1 = min(spr.height, y1) + pad
    spr:crop(x0, y0, x1 - x0, y1 - y0)
  elseif a == "scale" then
    app.command.SpriteSize { ui = false, width = spr.width * o.factor, height = spr.height * o.factor,
      method = "nearest", lockRatio = true }
  elseif a == "flip" then
    app.command.Flip { target = "canvas", orientation = o.axis }
  elseif a == "rotate" then
    app.command.Rotate { target = "canvas", angle = tostring(o.angle) }
  elseif a == "color_mode" then
    if o.color_mode == "indexed" then
      app.command.ChangePixelFormat { format = "indexed", dithering = "none" }
    elseif o.color_mode == "gray" then
      app.command.ChangePixelFormat { format = "gray" }
    else
      app.command.ChangePixelFormat { format = "rgb" }
    end
  else
    fail("unknown transform action '" .. tostring(a) .. "'")
  end
  refresh()
  return { width = spr.width, height = spr.height, color_mode = MODE }
end

-- temporarily show only the given layers; returns a restore function
local function filter_layers(names)
  if not names then return function() end end
  local want = {}
  for _, n in ipairs(names) do
    local _, p = find_layer(n, true)
    want[p] = true
  end
  local saved = {}
  for _, e in ipairs(all_layers(spr, {}, "")) do
    saved[#saved + 1] = { e.layer, e.layer.isVisible }
    local on = false
    for p, _ in pairs(want) do
      if e.path == p or e.path:sub(1, #p + 1) == p .. "/" or p:sub(1, #e.path + 1) == e.path .. "/" then on = true end
    end
    e.layer.isVisible = on
  end
  return function()
    for _, s in ipairs(saved) do s[1].isVisible = s[2] end
  end
end

local function render_frame(f)
  local img = Image(spr.width, spr.height, ColorMode.RGB)
  img:drawSprite(spr, f)
  return img
end

function STEP.render(o)
  need_sprite()
  local restore = filter_layers(o.layers)
  local done = {}
  for _, f in ipairs(frame_list(o.frames)) do
    local img = render_frame(f)
    local fh, err = io.open(o.prefix .. f .. ".rgba", "wb")
    if not fh then restore(); fail("cannot write render buffer: " .. tostring(err)) end
    fh:write(img.bytes)
    fh:close()
    done[#done + 1] = f
  end
  restore()
  return { frames = done, width = spr.width, height = spr.height }
end

local function upscale(img, s)
  if s <= 1 then return img end
  local out = Image(img.width * s, img.height * s, img.colorMode)
  for it in img:pixels() do
    local v = it()
    if pc.rgbaA(v) ~= 0 then
      local X, Y = it.x * s, it.y * s
      for j = 0, s - 1 do for i = 0, s - 1 do out:drawPixel(X + i, Y + j, v) end end
    end
  end
  return out
end

function STEP.export(o)
  need_sprite()
  local restore = filter_layers(o.layers)
  local files = {}
  local ok, err = pcall(function()
    local from, to = o.from or 1, o.to or #spr.frames
    if o.tag then
      local found = false
      for _, t in ipairs(spr.tags) do
        if t.name == o.tag then from, to = t.fromFrame.frameNumber, t.toFrame.frameNumber; found = true end
      end
      if not found then fail("tag '" .. o.tag .. "' not found") end
    end
    chk_frame(from); chk_frame(to)
    local scale = o.scale or 1
    if o.fmt == "png" then
      upscale(render_frame(chk_frame(o.frame or 1)), scale):saveAs(o.out)
      files[#files + 1] = o.out
    elseif o.fmt == "layers" then
      local f = chk_frame(o.frame or 1)
      for _, e in ipairs(all_layers(spr, {}, "")) do
        if e.layer.isImage and e.layer:cel(f) then
          local undo = filter_layers({ e.path })
          local p = o.out_prefix .. e.path:gsub("[^%w%-_]", "_") .. ".png"
          upscale(render_frame(f), scale):saveAs(p)
          undo()
          files[#files + 1] = p
        end
      end
    elseif o.fmt == "frames" then
      for f = from, to do
        local p = o.out_prefix .. string.format("%03d", f) .. ".png"
        upscale(render_frame(f), scale):saveAs(p)
        files[#files + 1] = p
      end
    else
      local dup = Sprite(spr)
      for f = #dup.frames, 1, -1 do
        if (f < from or f > to) and #dup.frames > 1 then dup:deleteFrame(f) end
      end
      if scale > 1 then
        app.sprite = dup
        app.command.SpriteSize { ui = false, width = dup.width * scale, height = dup.height * scale,
          method = "nearest", lockRatio = true }
      end
      if o.fmt == "gif" then
        dup:saveCopyAs(o.out)
        files[#files + 1] = o.out
      else
        app.sprite = dup
        local types = { horizontal = SpriteSheetType.HORIZONTAL, vertical = SpriteSheetType.VERTICAL,
          rows = SpriteSheetType.ROWS, columns = SpriteSheetType.COLUMNS, packed = SpriteSheetType.PACKED }
        local args = {
          ui = false, askOverwrite = false, type = types[o.sheet_type or "horizontal"],
          textureFilename = o.out, borderPadding = o.border_padding or 0,
          shapePadding = o.shape_padding or 0, listTags = true, listLayers = false, listSlices = true,
        }
        if o.columns then args.columns = o.columns end
        if o.data_out then
          args.dataFilename = o.data_out
          args.dataFormat = (o.data_format == "json_array") and SpriteSheetDataFormat.JSON_ARRAY
            or SpriteSheetDataFormat.JSON_HASH
        end
        app.command.ExportSpriteSheet(args)
        files[#files + 1] = o.out
        if o.data_out then files[#files + 1] = o.data_out end
      end
      dup:close()
    end
  end)
  restore()
  if not ok then error(err, 0) end
  return { files = files }
end

function STEP.import_frames(o)
  -- split a sprite sheet image into frames of the current sprite's layer
  need_sprite()
  local src = Image { fromFile = o.source }
  if not src then fail("could not read image '" .. tostring(o.source) .. "'") end
  if src.colorMode ~= ColorMode.RGB then fail("the sheet image must be RGB(A)") end
  local tw, th = o.tile_w, o.tile_h
  local cols, rows = src.width // tw, src.height // th
  if cols < 1 or rows < 1 then fail("tile size " .. tw .. "x" .. th .. " is larger than the image " .. src.width .. "x" .. src.height) end
  local layer = find_layer(o.layer)
  local n = 0
  for r = 0, rows - 1 do
    for c = 0, cols - 1 do
      if not o.max_frames or n < o.max_frames then
        local sub = Image(src, Rectangle(c * tw, r * th, tw, th))
        local rect = sub:shrinkBounds()
        if not (rect.isEmpty and o.skip_empty) then
          n = n + 1
          if n > #spr.frames then spr:newEmptyFrame(n) end
          local old = layer:cel(n)
          if old then spr:deleteCel(old) end
          if not rect.isEmpty then
            local trimmed = Image(sub, rect)
            local out = trimmed
            if MODE ~= "rgb" then
              out = Image(rect.width, rect.height, spr.colorMode)
              if TR ~= 0 then out:clear(TR) end
              for it in trimmed:pixels() do
                local v = it()
                out:drawPixel(it.x, it.y, enc(pc.rgbaR(v), pc.rgbaG(v), pc.rgbaB(v), pc.rgbaA(v)))
              end
            end
            spr:newCel(layer, n, out, Point(rect.x, rect.y))
          end
        end
      end
    end
  end
  return { frames_imported = n, frame_count = #spr.frames }
end

function STEP.import_layer(o)
  need_sprite()
  local src = Image { fromFile = o.source }
  if not src then fail("could not read image '" .. tostring(o.source) .. "'") end
  if src.colorMode ~= ColorMode.RGB then fail("the image must be RGB(A)") end
  for _, e in ipairs(all_layers(spr, {}, "")) do
    if e.layer.name == o.name then fail("a layer named '" .. o.name .. "' already exists") end
  end
  local l = spr:newLayer()
  l.name = o.name
  local c = get_canvas(l, o.name, chk_frame(o.frame or 1))
  for it in src:pixels() do
    local v = it()
    local x, y = it.x + (o.x or 0), it.y + (o.y or 0)
    if pc.rgbaA(v) ~= 0 and x >= 0 and y >= 0 and x < spr.width and y < spr.height then
      c.img:drawPixel(x, y, enc(pc.rgbaR(v), pc.rgbaG(v), pc.rgbaB(v), pc.rgbaA(v)))
      c.dirty = true
    end
  end
  flush()
  if o.opacity then l.opacity = o.opacity end
  return { width = src.width, height = src.height }
end

slice_list = function()
  local t = {}
  for _, s in ipairs(spr.slices) do
    local b = s.bounds
    local item = { name = s.name, bounds = { b.x, b.y, b.width, b.height } }
    if s.center then item.center = { s.center.x, s.center.y, s.center.width, s.center.height } end
    if s.pivot then item.pivot = { s.pivot.x, s.pivot.y } end
    t[#t + 1] = item
  end
  return t
end

function STEP.slice(o)
  need_sprite()
  local function find(name)
    for _, s in ipairs(spr.slices) do if s.name == name then return s end end
    return nil
  end
  if o.action == "add" then
    if find(o.name) then fail("a slice named '" .. o.name .. "' already exists") end
    local s = spr:newSlice(Rectangle(o.x, o.y, o.w, o.h))
    s.name = o.name
    if o.center then s.center = Rectangle(o.center[1], o.center[2], o.center[3], o.center[4]) end
    if o.pivot then s.pivot = Point(o.pivot[1], o.pivot[2]) end
    if o.color then s.color = Color { r = o.color[1], g = o.color[2], b = o.color[3], a = 255 } end
  elseif o.action == "delete" then
    local s = find(o.name)
    if not s then fail("slice '" .. tostring(o.name) .. "' not found") end
    spr:deleteSlice(s)
  end
  return { slices = slice_list() }
end

function STEP.tilemap(o)
  need_sprite()
  app.sprite = spr
  local a = o.action
  if a == "convert" then
    local l0 = find_layer(o.layer)
    if l0.isTilemap then fail("layer '" .. l0.name .. "' is already a tilemap") end
    if spr.width % o.tile_w ~= 0 or spr.height % o.tile_h ~= 0 then
      warn("the canvas " .. spr.width .. "x" .. spr.height .. " is not a multiple of the tile size " .. o.tile_w .. "x" .. o.tile_h .. "; edge tiles are partial")
    end
    spr.gridBounds = Rectangle(0, 0, o.tile_w, o.tile_h)
    app.layer = l0
    app.command.ConvertLayer { to = "tilemap" }
  end
  if a == "to_layer" then
    local l0 = find_layer(o.layer)
    if not l0.isTilemap then fail("layer '" .. l0.name .. "' is not a tilemap layer") end
    app.layer = l0
    app.command.ConvertLayer { to = "layer" }
    return { converted = true }
  end
  local l = find_layer(o.layer)
  if not l.isTilemap then fail("layer '" .. l.name .. "' is not a tilemap layer; run aseprite_tilemap action=convert on it first") end
  local ts = l.tileset
  local tw, th = ts.grid.tileSize.width, ts.grid.tileSize.height
  local cols, rows = ceil(spr.width / tw), ceil(spr.height / th)
  local fr = chk_frame(o.frame or 1)
  local function read_map()
    local m = {}
    for y = 1, rows do m[y] = {}; for x = 1, cols do m[y][x] = 0 end end
    local c = l:cel(fr)
    if c then
      local ox, oy = c.position.x // tw, c.position.y // th
      for it in c.image:pixels() do
        local x, y = it.x + ox + 1, it.y + oy + 1
        if x >= 1 and y >= 1 and x <= cols and y <= rows then m[y][x] = pc.tileI(it()) end
      end
    end
    return m
  end
  if a == "set_map" then
    local m = read_map()
    local placed = 0
    for j, row in ipairs(o.rows) do
      for i, v in ipairs(row) do
        local x, y = (o.x or 0) + i, (o.y or 0) + j
        if v >= 0 then
          if v >= #ts then fail("tile index " .. v .. " does not exist (valid: 0.." .. (#ts - 1) .. ", 0 = empty)") end
          if x >= 1 and y >= 1 and x <= cols and y <= rows then m[y][x] = v; placed = placed + 1 end
        end
      end
    end
    if placed == 0 then warn("set_map placed no tiles: the rows fall outside the " .. cols .. "x" .. rows .. " tile grid") end
    local im = Image(cols, rows, ColorMode.TILEMAP)
    for y = 1, rows do for x = 1, cols do im:drawPixel(x - 1, y - 1, m[y][x]) end end
    local c = l:cel(fr)
    if c then c.image = im; c.position = Point(0, 0) else spr:newCel(l, fr, im, Point(0, 0)) end
  elseif a == "export_tileset" then
    if #ts < 2 then fail("the tileset is empty") end
    local out = Image(tw * (#ts - 1), th, spr.colorMode)
    for i = 1, #ts - 1 do out:drawImage(ts:getTile(i), Point((i - 1) * tw, 0)) end
    out:saveAs(o.out)
  end
  return { tile_size = { tw, th }, tile_count = #ts - 1, grid = { cols, rows }, map = read_map() }
end

function STEP.save(o)
  need_sprite()
  spr:saveAs(o.path)
  return {}
end

-- ---------------------------------------------------------------- main
local function main()
  for i, st in ipairs(JOB.steps) do
    local fn = STEP[st.kind]
    if not fn then fail("internal: unknown step '" .. tostring(st.kind) .. "'") end
    local r = fn(st) or {}
    r.kind = st.kind
    OUT.steps[i] = r
  end
end

local ok, err = pcall(main)
if not ok then
  OUT.ok = false
  local msg = tostring(err)
  if msg:sub(1, 7) == "MCPERR:" then msg = msg:sub(8) else OUT.internal = true end
  OUT.error = msg
end
if #OUT.warnings == 0 then OUT.warnings = nil end

local fh = io.open(JOB.result_path, "w")
if fh then
  fh:write(json.encode(OUT))
  fh:close()
else
  print("MCPRESULT:" .. json.encode(OUT))
end
