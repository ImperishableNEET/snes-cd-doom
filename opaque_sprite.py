"""Submit standard opaque campaign sprite posts to the indexed queue."""
from raster import edit

DECL = """void PTS_DrawOpaqueSprite(const patch_t *patch, int first, int last,
                          fixed_t frac, fixed_t xstep, fixed_t ystep,
                          fixed_t scale, fixed_t topscreen, fixed_t texturemid,
                          const short *floorclip, const short *ceilingclip,
                          const lighttable_t *colormap)"""

DRAW = """
#include "m_swap.h"

""" + DECL + """ {
  const fixed_t origin = texturemid - centery * ystep;
  for (int x = first; x <= last; ++x, frac += xstep) {
    const int texturecolumn = frac >> FRACBITS;
#ifdef RANGECHECK
    if (texturecolumn < 0 || texturecolumn >= SHORT(patch->width))
      I_Error("R_DrawSpriteRange: bad texturecolumn");
#endif
    const column_t *post =
        (const column_t *)((const byte *)patch + LONG(patch->columnofs[texturecolumn]));
    const int min_y = ceilingclip[x] + 1;
    const int max_y = floorclip[x] - 1;
    const int x_offset = columnofs[x];

    for (; post->topdelta != 0xff;
         post = (const column_t *)((const byte *)post + post->length + 4)) {
      const fixed_t top_offset = scale * post->topdelta;
      const fixed_t top = topscreen + top_offset;
      const fixed_t bottom = top + scale * post->length;
      int yl = (top + FRACUNIT - 1) >> FRACBITS;
      int yh = (bottom - 1) >> FRACBITS;
      if (yh > max_y) yh = max_y;
      if (yl < min_y) yl = min_y;
      if (yl > yh) continue;
#ifdef RANGECHECK
      if ((unsigned)x >= SCREENWIDTH || yl < 0 || yh >= SCREENHEIGHT)
        I_Error("R_DrawColumn: %i to %i at %i", yl, yh, x);
#endif
      // The fixed-point add/subtract rearrangement is exact under -fwrapv.
      // Do not combine adjacent jobs or move them across a queue flush.
      const fixed_t sample = origin + yl * ystep - (post->topdelta << FRACBITS);
      PTS_QueueIndexed((pts_indexed_job){
        0, (uintptr_t)(ylookup[yl] + x_offset), (uintptr_t)((const byte *)post + 3),
        (uintptr_t)colormap, yh - yl + 1, sample, 0, ystep, 0
      });
    }
  }
}

"""

def patch(source):
    things = source / 'r_things.c'
    draw = source / 'r_draw.c'
    edit(draw, '// UNUSED.\n// Loop unrolled.', DRAW + '// UNUSED.\n// Loop unrolled.')
    edit(things, 'void R_DrawVisSprite(vissprite_t *vis, int x1, int x2) {',
         DECL + ';\n\nvoid R_DrawVisSprite(vissprite_t *vis, int x1, int x2) {')
    marker = '  for (dc_x = vis->x1; dc_x <= vis->x2; dc_x++, frac += vis->xiscale) {'
    edit(things, marker, """  if (colfunc == R_DrawColumn) {
    PTS_DrawOpaqueSprite(patch, vis->x1, vis->x2, frac, vis->xiscale, dc_iscale,
                         spryscale, sprtopscreen, dc_texturemid, mfloorclip,
                         mceilingclip, dc_colormap);
    dc_x = vis->x2 + 1;
    colfunc = basecolfunc;
    return;
  }

""" + marker)
