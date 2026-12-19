"""Batch magnified sprites with identical per-column clipping."""

from pathlib import Path


def batch_sky(src, profile):
    plane = src / "r_plane.c"
    text = plane.read_text(encoding="utf-8")
    marker = "void R_DrawPlanes(void) {"
    text = text.replace(marker, Path(__file__).with_name("sky_batch.inc").read_text(encoding="utf-8") + "\n" + marker, 1)
    start = "    if (pl->picnum == skyflatnum) {"
    if text.count(start) != 1:
        raise ValueError("cannot locate the sky pass")
    marks = ("N32_PROFILE_BEGIN(N32_PROFILE_SKY);", "N32_PROFILE_END();") if profile else ("", "")
    text = text.replace(start, start + f"""
      if (n32_rgb_active) {{
        {marks[0]}
        N32_DrawSky(pl, pspriteiscale >> detailshift);
        {marks[1]}
        continue;
      }}""", 1)
    plane.write_text(text, encoding="utf-8")


def simplify_projection(src):
    main = src / "r_main.c"
    text = main.read_text(encoding="utf-8")
    start = text.index("fixed_t R_PointToDist(")
    end = text.index("\n}", start)
    distance = text[start:end]
    old = "  angle = (tantoangle[FixedDiv(dy, dx) >> DBITS]"
    if distance.count(old) != 1:
        raise ValueError("cannot locate renderer distance projection")
    distance = distance.replace(old, """  // Use a cartridge reciprocal when the normalized divisor fits.
  // This distance is used exclusively by the renderer.
  extern const unsigned n32_inverse[];
  unsigned divisor = (unsigned)dx >> 10;
  unsigned slope;
  if (dx >= 16 * FRACUNIT && divisor < 262144u) {
    slope = dy == dx ? 2048 : ((uint64_t)((unsigned)dy >> 10) * n32_inverse[divisor]) >> 21;
  } else if (dx >= 16 * FRACUNIT) {
    slope = (((unsigned)dy >> 10) << 11) / divisor;
  } else {
    slope = (unsigned)FixedDiv(dy, dx) >> DBITS;
  }
  angle = (tantoangle[slope]""")
    distance = distance.replace("  dist = FixedDiv(dx, finesine[angle]);", """  extern const unsigned n32_inverse[];
  unsigned cosine = finesine[angle];
  dist = ((uint64_t)(unsigned)dx * n32_inverse[cosine]) >> 16;""")
    text = text[:start] + distance + text[end:]
    old = "    scale = FixedDiv(num, den);"
    if text.count(old) != 1:
        raise ValueError("cannot locate renderer scale projection")
    text = text.replace(old, """    // Keep both operands aligned at the same precision before shifting
    // the numerator up to Q16.16. Close walls retain the full division.
    extern const unsigned n32_inverse[];
    unsigned divisor = (unsigned)den >> 8;
    if (den >= 8 * FRACUNIT && (unsigned)num < (1u << 24)) {
      unsigned numerator = (unsigned)num >> 8;
      scale = divisor < 262144u ? ((uint64_t)numerator * n32_inverse[divisor]) >> 16 :
                                   (numerator << 16) / divisor;
    } else {
      scale = FixedDiv(num, den);
    }""")
    main.write_text(text, encoding="utf-8")


def simplify_plane_lighting(src):
    plane = src / "r_plane.c"
    text = plane.read_text(encoding="utf-8")
    before = """            while (stop < end && stop + 1 < viewheight &&
                   abs(stop + 1 - centery) >= 4 &&
                   N32_RowLight(N32_Row(stop)) == light)
                ++stop;"""
    if text.count(before) != 1:
        raise ValueError("cannot locate the perspective floor lighting loop")
    after = """            // Hold one light level across up to eight adjacent screen rows.
            int limit = first < centery ? centery - 5 : viewheight - 2;
            stop = end < limit ? end : limit;
            if (stop > first + 8)
                stop = first + 8;"""
    plane.write_text(text.replace(before, after), encoding="utf-8")


def memoize_plane_lookup(src):
    plane = src / "r_plane.c"
    text = plane.read_text(encoding="utf-8")
    clear = "  lastvisplane = visplanes;"
    begin = text.index("visplane_t *R_FindPlane(")
    end = text.index("\n}", begin)
    find = text[begin:end]
    find = find.replace("  for (check = visplanes;", """  unsigned slot = (((unsigned)height >> 16) ^ ((unsigned)height >> 22) ^
                   (unsigned)(picnum * 17) ^ (unsigned)lightlevel) & 63;
  check = n32_plane_lookup[slot];
  if (check && height == check->height && picnum == check->picnum &&
      lightlevel == check->lightlevel)
    return check;

  for (check = visplanes;""")
    find = find.replace("  if (check < lastvisplane) {\n    return check;",
                        "  if (check < lastvisplane) {\n    n32_plane_lookup[slot] = check;\n    return check;")
    find = find.replace("  lastvisplane++;", "  lastvisplane++;\n  n32_plane_lookup[slot] = check;")
    text = text[:begin] + find + text[end:]
    decl = "static visplane_t *n32_plane_lookup[64];\n\n"
    pos = text.index("void R_ClearPlanes(void) {")
    text = text[:pos] + decl + text[pos:]
    text = text.replace(clear, clear + "\n  memset(n32_plane_lookup, 0, sizeof(n32_plane_lookup));", 1)
    plane.write_text(text, encoding="utf-8")


def prepare_fast_raster(src):
    things = src / "r_things.c"
    text = things.read_text(encoding="utf-8")
    marker = "static inline void N32_DrawRegularPosts"
    text = text.replace(marker, Path(__file__).with_name("fast_sprite.inc").read_text(encoding="utf-8") + "\n" + marker, 1)
    text = text.replace("int mid, unsigned inverse, const byte *light) {",
                        "int mid, unsigned inverse, const byte *light,\n"
                        "                                        const uint16_t *clut, int width) {", 1)
    start = text.index("      N32_Column", text.index(marker))
    end = text.index(";", start) + 1
    opacity = "n32_sprite_opacity" if "static unsigned n32_sprite_opacity" in text else "255"
    text = text[:start] + f"""      N32_SpriteRun(horizontal, yl + viewwindowy, width,
                    mid - (offset << FRACBITS) + (yl - centery) * inverse,
                    inverse, yh - yl + 1, post + 3, light, clut, {opacity});""" + text[end:]
    text = text.replace("top, scale, basetexturemid, dc_iscale, dc_colormap);",
                        "top, scale, basetexturemid, dc_iscale, dc_colormap,\n"
                        "                         n32_rgb_active ? N32_Light(dc_colormap) : 0, 1);", 1)
    start = text.index("static void N32_DrawRegularSprite(")
    stop = text.index("\n}", start)
    sprite = text[start:stop]
    sprite = sprite.replace("  fixed_t frac = vis->startfrac;", """  const uint16_t *clut = n32_rgb_active ? N32_Light(light) : 0;
  fixed_t frac = vis->startfrac;
  const int can_batch = clut && inverse < FRACUNIT;""")
    sprite = sprite.replace("    uint32_t offset;", """    int run_width = 1;
    if (can_batch) {
      fixed_t next = frac + vis->xiscale;
      while (x + run_width <= vis->x2 && (next >> FRACBITS) == texturecolumn &&
             ceiling[x + run_width] + 1 == first && floor[x + run_width] - 1 == last) {
        ++run_width;
        next += vis->xiscale;
      }
    }
    uint32_t offset;""")
    sprite = sprite.replace("top, scale, mid, inverse, light);", """top, scale, mid, inverse, light, clut, run_width);
    x += run_width - 1;
    frac += (run_width - 1) * vis->xiscale;""")
    things.write_text(text[:start] + sprite + text[stop:], encoding="utf-8")
