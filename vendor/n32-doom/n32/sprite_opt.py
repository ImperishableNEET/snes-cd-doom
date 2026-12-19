"""Sample immutable Doom sprite posts directly from the mapped IWAD."""


def optimize_sprite_projection(src):
    things = src / "r_things.c"
    text = things.read_text(encoding="utf-8")
    divide = "  xscale = FixedDiv(projection, tz);\n\n"
    after_reject = "  // decide which patch to use for sprite relative to player"
    inverse = "  iscale = FixedDiv(FRACUNIT, xscale);"
    if any(text.count(marker) != 1 for marker in (divide, after_reject, inverse)):
        raise ValueError("Cannot locate sprite projection arithmetic")
    text = text.replace(divide, "").replace(after_reject, divide + after_reject)
    text = text.replace(inverse, """  extern const unsigned n32_inverse[];
  if (xscale > 4 && xscale < 262144) {
    unsigned scale = xscale;
    // 2^32 / scale differs from (2^32 - 1) / scale only on powers of two.
    iscale = n32_inverse[scale] + !(scale & (scale - 1));
  } else {
    iscale = FixedDiv(FRACUNIT, xscale);
  }""")
    things.write_text(text, encoding="utf-8")

    tables = src / "tables.c"
    text = tables.read_text(encoding="utf-8")
    slope = "  ans = (num << 3) / (den >> 8);"
    if text.count(slope) != 1:
        raise ValueError("Cannot locate the fixed-point slope division")
    tables.write_text(text.replace(slope, "  extern unsigned N32_UnsignedQuotient(unsigned n, unsigned d);\n"
                                  "  ans = N32_UnsignedQuotient(num << 3, den >> 8);"), encoding="utf-8")


def optimize_sprite_source(source_dir):
    things = source_dir / "r_things.c"
    source = things.read_text(encoding="utf-8")
    start = source.index("  patch_t *patch;\n\n  patch = W_CacheLumpNum(vis->patch + firstspritelump")
    end = source.index("  dc_colormap = vis->colormap;", start)
    source = source[:start] + """  const byte *const patch = wd_wad_data() + lumpinfo[vis->patch + firstspritelump].position;

""" + source[end:]
    source = source.replace('#include "w_wad.h"', '#include "w_wad.h"\n#include "wasmdoom.h"')
    source = source.replace("    if (texturecolumn < 0 || texturecolumn >= SHORT(patch->width)) {",
                             "    int width = patch[0] | (patch[1] << 8);\n"
                             "    if (texturecolumn < 0 || texturecolumn >= width) {")
    source = source.replace(
        """    column =
        (column_t *)((byte *)patch + LONG(patch->columnofs[texturecolumn]));""",
        """    uint32_t offset;
    // WAD entries need only byte alignment. Column offsets are little-endian.
    __builtin_memcpy(&offset, patch + 8 + sizeof(offset) * texturecolumn, sizeof(offset));
    column = (column_t *)(patch + offset);"""
    )
    if "void N32_DrawColumnRun(" in source:
        # The normal sprite path can keep projection and lighting locals
        # through every post. Fuzz and translated columns still use Doom's
        # stateful drawing callbacks.
        entry = "void R_DrawVisSprite(vissprite_t *vis, int x1, int x2) {"
        source = source.replace(entry, """\
static void N32_DrawRegularSprite(const vissprite_t *vis, const byte *patch,
                                  unsigned inverse) {
  fixed_t scale = vis->scale;
  int mid = vis->texturemid;
  int top = centeryfrac - FixedMul(mid, scale);
  const short *floor = mfloorclip;
  const short *ceiling = mceilingclip;
  const byte *light = vis->colormap;
  fixed_t frac = vis->startfrac;

  for (int x = vis->x1; x <= vis->x2; ++x, frac += vis->xiscale) {
    int first = ceiling[x] + 1;
    int last = floor[x] - 1;
    if (first > last)
      continue;
    int texturecolumn = frac >> FRACBITS;
#ifdef RANGECHECK
    int width = patch[0] | (patch[1] << 8);
    if (texturecolumn < 0 || texturecolumn >= width)
      I_Error("R_DrawSpriteRange: bad texturecolumn");
#endif
    uint32_t offset;
    __builtin_memcpy(&offset, patch + 8 + sizeof(offset) * texturecolumn, sizeof(offset));
    N32_DrawRegularPosts(patch + offset, columnofs[x], first, last,
                         top, scale, mid, inverse, light);
  }
}

""" + entry)
        source = source.replace(
            "  dc_colormap = vis->colormap;",
            """\
  if (vis->colormap && !(vis->mobjflags & MF_TRANSLATION) &&
      basecolfunc == R_DrawColumn && !detailshift) {
    N32_DrawRegularSprite(vis, patch, abs(vis->xiscale));
    colfunc = basecolfunc;
    return;
  }

  dc_colormap = vis->colormap;""",
        )
    things.write_text(source, encoding="utf-8")
