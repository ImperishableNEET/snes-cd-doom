"""Route the pinned engine's WAD reads through the guest's optical cache."""

from raster import edit


def use_sprite_headers(path):
    edit(path, '''  for (i = 0; i < numspritelumps; i++) {
    patch = W_CacheLumpNum(firstspritelump + i, PU_CACHE);''', '''  const int header_lump = W_GetNumForName("SPRHEAD");
  if (W_LumpLength(header_lump) != numspritelumps * 8)
    I_Error("Invalid baked sprite header table");
  byte *headers = W_CacheLumpNum(header_lump, PU_STATIC);
  for (i = 0; i < numspritelumps; i++) {
    patch = (patch_t *)(headers + i * 8);''')
    edit(path, '''    spritetopoffset[i] = SHORT(patch->topoffset) << FRACBITS;
  }
}''', '''    spritetopoffset[i] = SHORT(patch->topoffset) << FRACBITS;
  }
  Z_Free(headers);
}''')


def use_optical_wad(path):
    edit(path, 'void W_AddMemFile(void) {\n  const uint8_t *base = wd_wad_data();',
         'extern void PTS_ReadWad(unsigned offset, void *out, unsigned size);\n\n'
         'void W_AddMemFile(void) {')
    edit(path, '''  if (!base) {
    I_Error("W_AddMemFile: no WAD staged in memory");
  }

  I_Info(" adding in-memory WAD (%i bytes)\\n", wd_wad_size());''',
         '  I_Info(" adding optical WAD (%i bytes)\\n", wd_wad_size());')
    edit(path, 'memcpy(&header, base, sizeof(header));',
         'PTS_ReadWad(0, &header, sizeof(header));')
    edit(path, 'const uint8_t *directory = base + header.infotableofs;',
         'unsigned directory = header.infotableofs;')
    edit(path, 'memcpy(&entry, directory, sizeof(entry));',
         'PTS_ReadWad(directory, &entry, sizeof(entry));')
    edit(path, '    // lump lives in the host-staged WAD buffer in linear memory\n'
               '    memcpy(dest, wd_wad_data() + l->position, l->size);',
         '    PTS_ReadWad(l->position, dest, l->size);')
    edit(path, 'void **lumpcache;', 'void **lumpcache;\nstatic byte *resident_lumps;')
    edit(path, '  memset(lumpcache, 0, size);', '''  memset(lumpcache, 0, size);
  size = (numlumps + 7) / 8;
  resident_lumps = Z_Malloc(size, PU_STATIC, NULL);
  memset(resident_lumps, 0, size);''')
    edit(path, '  if (!lumpcache[lump]) {', '''  if (resident_lumps[lump >> 3] & (1u << (lump & 7)))
    tag = PU_STATIC;

  if (!lumpcache[lump]) {''')
    edit(path, 'void *W_CacheLumpName(char *name, int tag) {', '''void PTS_PrefetchCombat(void) {
  // The drive is needed for first-time graphics even when PCM is already resident.
  // Keep the starting pistol, its flash and bullet impacts resident during play.
  for (int lump = 0; lump < numlumps; lump++) {
    const char *name = lumpinfo[lump].name;
    if (strncmp(name, "PISG", 4) && strncmp(name, "PISF", 4) &&
        strncmp(name, "PUFF", 4) && strncmp(name, "BLUD", 4))
      continue;
    const unsigned mask = 1u << (lump & 7);
    if (resident_lumps[lump >> 3] & mask)
      continue;
    resident_lumps[lump >> 3] |= mask;
    W_CacheLumpNum(lump, PU_STATIC);
  }
}

void *W_CacheLumpName(char *name, int tag) {''')


def remove_wipe_buffers(src):
    """Keep the back screen and reclaim the two disabled melt-wipe screens."""
    edit(src/'d_main.c', '''  if (gamestate != wipegamestate) {
    wipe = true;
    wipe_StartScreen(0, 0, SCREENWIDTH, SCREENHEIGHT);
  } else {
    wipe = false;
  }''', '  wipe = false;')
    edit(src/'v_video.c', 'screenbuf[4 * SCREENWIDTH * SCREENHEIGHT]',
         'screenbuf[2 * SCREENWIDTH * SCREENHEIGHT]')
    edit(src/'v_video.c', 'for (int i = 0; i < 4; i++) {\n    screens[i] = screenbuf',
         'for (int i = 0; i < 2; i++) {\n    screens[i] = screenbuf')
    edit(src/'d_main.c', '''  // IF STORE DEMO, DO NOT ACCEPT INPUT
  if ((gamemode == commercial) && (W_CheckNumForName("map01") < 0)) {
    return;
  }
''', '  // Single-map retail discs can start directly on any selected map.\n')
    edit(src/'d_main.c', '  switch (demosequence) {', '''  demosequence = 0;
  switch (demosequence) {''')
    edit(src/'d_main.c', 'void D_StartTitle(void) {', '''extern int PTS_ReturnToTitle(void);
void D_StartTitle(void) {
  if (PTS_ReturnToTitle()) return;''')
    edit(src/'m_menu.c', 'void M_NewGame(int choice) {', '''extern int PTS_SkipEpisodeMenu(void);
extern int PTS_RequestNewGame(int skill, int episode);
void M_NewGame(int choice) {''')
    edit(src/'m_menu.c', '''  if (gamemode == commercial) {
    M_SetupNextMenu(&NewDef);''', '''  if (gamemode == commercial || PTS_SkipEpisodeMenu()) {
    M_SetupNextMenu(&NewDef);''')
    for skill in ('nightmare', 'choice'):
        edit(src/'m_menu.c', f'  G_DeferedInitNew({skill}, epi + 1, 1);',
             f'  if (!PTS_RequestNewGame({skill}, epi + 1)) G_DeferedInitNew({skill}, epi + 1, 1);')
    edit(src/'g_game.c', 'void G_DeferedInitNew(skill_t skill, int episode, int map) {',
         '''void G_DeferedInitNew(skill_t skill, int episode, int map) {
  // The disc contains one map. Keep the menu's difficulty selection.
  episode = PTS_START_EPISODE ? PTS_START_EPISODE : 1;
  map = PTS_START_MAP;''')

