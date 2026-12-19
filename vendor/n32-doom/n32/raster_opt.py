"""Stage the RGB renderer without changing the upstream engine archive."""


def prepare_raster(src, perspective=False, translucent_projectiles=False):
    def edit(name, before, after):
        path = src / name
        text = path.read_text(encoding='utf-8')
        if text.count(before) != 1:
            raise ValueError(f"Missing raster hook in {name}: {before}")
        path.write_text(text.replace(before, after), encoding='utf-8')

    from pathlib import Path
    header = Path(__file__).with_name("n32_raster.h")
    (src / header.name).write_bytes(header.read_bytes())
    decl = '\n#include "n32_raster.h"\n'
    edit('i_video.c', 'void I_SetPalette(byte *palette) { memcpy(doom_palette, palette, 768); }',
         '''unsigned n32_palette_revision;
void I_SetPalette(byte *palette) {
  memcpy(doom_palette, palette, sizeof(doom_palette));
  ++n32_palette_revision;
}''')
    edit('v_video.c', 'screenbuf[4 * SCREENWIDTH * SCREENHEIGHT]',
         'screenbuf[SCREENWIDTH * SCREENHEIGHT]')
    edit('v_video.c', '''  for (int i = 0; i < 4; i++) {
    screens[i] = screenbuf + i * SCREENWIDTH * SCREENHEIGHT;
  }''', '''  // Screen 0 must be in work RAM for triangle texture reads. Indexed
  // sheets are unused by RGB scanout and keep the border and wipe buffers.
  screens[0] = screenbuf;
  screens[1] = (byte *)0x1f050000;
  screens[2] = (byte *)0x1f063000;
  screens[3] = (byte *)0x1f076000;''')
    edit('r_plane.c', 'short openings[MAXOPENINGS];',
         'static short *const openings = (short *)0x1f089000;')
    edit('d_main.c', '    R_RenderPlayerView(&players[displayplayer]);', """
    extern void N32_StartView(void);
    if (!wipe && !menuactive && !menuactivestate && !paused && oldgamestate == GS_LEVEL)
      N32_StartView();
    R_RenderPlayerView(&players[displayplayer]);""")
    edit('r_plane.c', 'void R_MapPlane(int y, int x1, int x2) {',
         decl + 'void R_MapPlane(int y, int x1, int x2) {')
    edit('r_plane.c', '    N32_DrawPlaneSpan(ylookup[y]', '''    if (n32_rgb_active) {
      N32_Flat(x1 + viewwindowx, y + viewwindowy, x2 - x1 + 1, u, v, xstep, ystep, light);
      return;
    }
    N32_DrawPlaneSpan(ylookup[y]''')
    edit('r_plane.c', '      dc_iscale = pspriteiscale >> detailshift;',
         '''      if (n32_rgb_active)
        N32_ColumnTexture();
      dc_iscale = pspriteiscale >> detailshift;''')
    edit('r_plane.c', '    planeheight = abs(pl->height - viewz);',
         '''    if (n32_rgb_active)
      N32_FlatTexture(ds_source);
    planeheight = abs(pl->height - viewz);''')
    edit('r_draw.c', 'void R_DrawColumn(void) {', decl + 'void R_DrawColumn(void) {')
    edit('r_draw.c', 'N32_DrawColumnRun(dest, frac,', 'N32_Column(columnofs[dc_x], dc_yl + viewwindowy, frac,')
    edit('r_segs.c', 'static inline void N32_DrawWallTier', decl + 'static inline void N32_DrawWallTier')
    edit('r_segs.c', 'N32_DrawColumnRun(ylookup[yl] + columnofs[x],',
         'N32_Column(columnofs[x], yl + viewwindowy,')
    edit('r_things.c', 'static inline void N32_DrawRegularPosts',
         decl + 'static inline void N32_DrawRegularPosts')
    edit('r_things.c', 'void R_DrawMasked(void) {',
         '''void R_DrawMasked(void) {
  if (n32_rgb_active)
    N32_ColumnTexture();''')
    if translucent_projectiles:
        edit('r_things.c', 'static inline void N32_DrawRegularPosts',
             'static unsigned n32_sprite_opacity = 255;\n\n'
             'static inline void N32_DrawRegularPosts')
        edit('r_things.c', 'N32_DrawColumnRun(ylookup[yl] + horizontal,',
             'N32_ColumnWithOpacity(horizontal, yl + viewwindowy,')
        edit('r_things.c', 'inverse, yh - yl + 1, post + 3, light);',
             'inverse, yh - yl + 1, post + 3, light, n32_sprite_opacity);')
        edit('r_things.c', '  R_DrawVisSprite(spr, spr->x1, spr->x2);',
             """  // The world sprite is already clipped and ordered by Doom.
  // Apply the stock rasterizer's 8-bit opacity to missile posts.
  n32_sprite_opacity = (spr->mobjflags & MF_MISSILE) ? 176 : 255;
  R_DrawVisSprite(spr, spr->x1, spr->x2);
  n32_sprite_opacity = 255;""")
    else:
        edit('r_things.c', 'N32_DrawColumnRun(ylookup[yl] + horizontal,',
             'N32_Column(horizontal, yl + viewwindowy,')
    edit('v_video.c', 'void V_DrawPatch(int x, int y, int scrn, patch_t *patch) {',
         '\nextern int n32_rgb_active;\nextern uint16_t n32_rgb[256], *n32_rgb_base;\n' + 'void V_DrawPatch(int x, int y, int scrn, patch_t *patch) {')
    path = src / 'v_video.c'
    text = path.read_text(encoding='utf-8')
    start = text.index('void V_DrawPatch(')
    end = text.index('\n}', start)
    body = text[start:end].replace('          *dest = *source++;'.strip(), '''
          if (!scrn && n32_rgb_active)
            n32_rgb_base[dest - screens[0]] = n32_rgb[*source];
          *dest = *source++;''')
    if 'n32_rgb_base' not in body:
        raise ValueError("Missing HUD patch hook")
    path.write_text(text[:start] + body + text[end:], encoding='utf-8')
    if perspective:
        batch = Path(__file__).with_name('plane_batch.inc').read_text(encoding='utf-8')
        entry = 'void R_ClearPlanes(void) {'
        edit('r_plane.c', entry, batch + '\n' + entry + '''
  for (int row = 0; row < SCREENHEIGHT; ++row)
    n32_rows[row].height = -1;''')
        entry = 'void R_MakeSpans(int x, int t1, int b1, int t2, int b2) {'
        edit('r_plane.c', entry, entry + '''
  if (n32_rgb_active) {
    if (t1 < t2 && t1 <= b1) {
      int end = t2 < b1 + 1 ? t2 : b1 + 1;
      N32_CloseRows(t1, end, x);
      t1 = end;
    }
    if (b1 > b2 && b1 >= t1) {
      int start = b2 + 1 > t1 ? b2 + 1 : t1;
      N32_CloseRows(start, b1 + 1, x);
      b1 = start - 1;
    }
  }''')
    # Fuzz and translated sprites apply to both RGB variants.
    edit('r_draw.c', '    *dest = colormaps[6 * 256 + dest[fuzzoffset[fuzzpos]]];', '''
    if (n32_rgb_active) {
      // Use the same offset sequence against the already rendered RGB scene.
      // Dim each channel without carrying across the packed RGB555 fields.
      uint16_t *pixel = n32_rgb_base + (dest - screens[0]);
      unsigned sample = pixel[fuzzoffset[fuzzpos]];
      *pixel = ((sample & 0x7bde) >> 1) + ((sample & 0x739c) >> 2);
    } else {
      *dest = colormaps[6 * 256 + dest[fuzzoffset[fuzzpos]]];
    }''')
    edit('r_draw.c', '    *dest = dc_colormap[dc_translation[dc_source[frac >> FRACBITS]]];', '''
    byte pen = dc_colormap[dc_translation[dc_source[frac >> FRACBITS]]];
    if (n32_rgb_active)
      n32_rgb_base[dest - screens[0]] = n32_rgb[pen];
    else
      *dest = pen;''')
