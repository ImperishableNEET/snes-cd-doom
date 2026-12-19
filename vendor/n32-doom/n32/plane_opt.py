"""Exact full-detail plane drawing for the N32 Doom build."""


def optimize_planes(source_dir):
    draw = source_dir / "r_draw.c"
    source = draw.read_text(encoding="utf-8")
    start = source.index("  xfrac = ds_xfrac;", source.index("void R_DrawSpan(void) {"))
    end = source.index("\n}", start)
    source = source[:start] + """  const byte *const texture = ds_source;
  const byte *const light = ds_colormap;
  const uint32_t xstep = (uint32_t)ds_xstep << 10, ystep = (uint32_t)ds_ystep << 10;
  uint32_t u = (uint32_t)ds_xfrac << 10, v = (uint32_t)ds_yfrac << 10;
  dest = ylookup[ds_y] + columnofs[ds_x1];
  count = ds_x2 - ds_x1 + 1;

  // Shift the 22 relevant coordinate bits to the top of each accumulator.
  // This preserves every fractional bit and wraps at the 64-texel boundary.
  // Interleave four texture reads so independent instructions can fill
  // the MIPS I load-delay slots.
  while (count >= 4) {
    unsigned a = ((v >> 26) << 6) | (u >> 26);
    unsigned b = (((v + ystep) >> 26) << 6) | ((u + xstep) >> 26);
    unsigned c = (((v + ystep * 2) >> 26) << 6) | ((u + xstep * 2) >> 26);
    unsigned d = (((v + ystep * 3) >> 26) << 6) | ((u + xstep * 3) >> 26);
    byte p0 = texture[a], p1 = texture[b], p2 = texture[c], p3 = texture[d];
    dest[0] = light[p0];
    dest[1] = light[p1];
    dest[2] = light[p2];
    dest[3] = light[p3];
    u += xstep * 4;
    v += ystep * 4;
    dest += 4;
    count -= 4;
  }
  while (count-- > 0) {
    unsigned spot = ((v >> 26) << 6) | (u >> 26);
    *dest++ = light[texture[spot]];
    u += xstep;
    v += ystep;
  }""" + source[end:]
    draw.write_text(source, encoding="utf-8")
    plane = source_dir / "r_plane.c"
    source = plane.read_text(encoding="utf-8").replace(
        '#include "w_wad.h"', '#include "w_wad.h"\n#include "wasmdoom.h"'
    )
    cache = """    ds_source =
        W_CacheLumpNum(firstflat + flattranslation[pl->picnum], PU_STATIC);"""
    if source.count(cache) != 1:
        raise ValueError("Cannot locate the immutable flat lookup")
    source = source.replace(cache, """    int lump = firstflat + flattranslation[pl->picnum];
    ds_source = (byte *)(wd_wad_data() + lumpinfo[lump].position);""")
    source = source.replace("\n    Z_ChangeTag(ds_source, PU_CACHE);", "")
    plane.write_text(source, encoding="utf-8")


def fuse_plane_spans(source_dir):
    """Keep full-detail span parameters local to the plane renderer."""
    draw = (source_dir / "r_draw.c").read_text(encoding="utf-8")
    start = draw.index("  const byte *const texture = ds_source;", draw.index("void R_DrawSpan(void)"))
    end = draw.index("\n}", start)
    body = draw[start:end]
    start = body.index("  // Shift")
    body = body[start:]
    plane = source_dir / "r_plane.c"
    source = plane.read_text(encoding="utf-8")
    marker = "void R_MapPlane(int y, int x1, int x2) {"
    source = source.replace(marker, """extern byte *ylookup[];
extern int columnofs[];

static inline __attribute__((always_inline)) void N32_DrawPlaneSpan(
    byte *dest, const byte *texture, const byte *light, int count,
    uint32_t u, uint32_t v, uint32_t xstep, uint32_t ystep)
{
  u <<= 10;
  v <<= 10;
  xstep <<= 10;
  ystep <<= 10;
""" + body + """
}

""" + marker)

    start = source.index(marker)
    end = source.index("\n}", start)
    section = source[start:end]
    section = section.replace("  unsigned index;", "  unsigned index;\n  fixed_t xstep, ystep, u, v;\n  byte *light;")
    section = section.replace("ds_xstep =", "xstep =").replace("ds_ystep =", "ystep =")
    section = section.replace("ds_xfrac =", "u =").replace("ds_yfrac =", "v =")
    section = section.replace("ds_colormap =", "light =")
    section = section.replace("  ds_y = y;", """  if (!detailshift) {
    N32_DrawPlaneSpan(ylookup[y] + columnofs[x1], ds_source, light,
                      x2 - x1 + 1, u, v, xstep, ystep);
    return;
  }
  ds_xstep = xstep;
  ds_ystep = ystep;
  ds_xfrac = u;
  ds_yfrac = v;
  ds_colormap = light;
  ds_y = y;""")
    source = source[:start] + section + source[end:]
    plane.write_text(source, encoding="utf-8")
