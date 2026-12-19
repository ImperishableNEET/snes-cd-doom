"""Build the patched FS32 game engine from an extracted wasmdoom v0.0.2 tree."""

import argparse
from pathlib import Path
import shutil
import subprocess
import tempfile


def change(path, old, new):
    source = path.read_text(encoding='utf-8')
    if source.count(old) != 1:
        raise ValueError(f'{path.name} does not match wasmdoom v0.0.2')
    path.write_text(source.replace(old, new), encoding='utf-8', newline='\n')


def patch_music(root):
    player = root / 'src/music/oplplayer.c'
    change(root / 'src/music/oplplayer.h', '  float freqOffset;',
           '  uint8_t pitchNote;\n  float fineDetune;')
    change(player, """  const genmidi_instrument *instr =
      resolve_instrument(p, voice->channel, voice->note);
  float note_semis;
  if (instr && (instr->flags & GENMIDI_FLAG_FIXED_PITCH)) {
    note_semis = (float)instr->fixedNote + voice->freqOffset;
  } else {
    float bend_semis = ((float)ch->pitchBend - 128.0f) / 64.0f;
    note_semis = (float)voice->note + voice->freqOffset + bend_semis;
  }""", """  // The DOS Doom driver programs OPL an octave above concert MIDI.
  // GENMIDI's voice offsets are authored against that register convention.
  const float bend = ((int)(ch->pitchBend / 2) - 64) / 32.0f;
  const float note_semis = voice->pitchNote + 12.0f + voice->fineDetune + bend;""")
    change(player, """  // Per-voice frequency offset: patch's base note + second-voice detune.
  float freq_offset = (float)pv->baseNote;
  if (is_second_voice) {
    freq_offset += ((float)instr->fineTuning - 128.0f) / 64.0f;
  }
  voice->freqOffset = freq_offset;""", """  // The drum key selects a patch. Unpitched drum patches start from
  // middle C, and fixed-note voices ignore the per-operator note offset.
  int pitch_note = (instr->flags & GENMIDI_FLAG_FIXED_PITCH)
      ? instr->fixedNote : (channel == PERCUSSION_CHANNEL ? 60 : note) + pv->baseNote;
  while (pitch_note < 0)
    pitch_note += 12;
  while (pitch_note > 95)
    pitch_note -= 12;
  voice->pitchNote = (uint8_t)pitch_note;
  voice->fineDetune = is_second_voice
      ? ((int)(instr->fineTuning / 2) - 64) / 32.0f : 0.0f;""")
    change(player, '    p->voices[i].freqOffset = 0.0f;',
           '    p->voices[i].pitchNote = 0;\n    p->voices[i].fineDetune = 0.0f;')


def build(source, zig, output):
    with tempfile.TemporaryDirectory(prefix='fs32-wasmdoom-') as temp:
        root = Path(temp) / 'engine'
        shutil.copytree(source, root, ignore=shutil.ignore_patterns('.git', '.zig-cache', 'zig-out'))
        from presentation60 import patch_presentation
        patch_presentation(root, change)
        from blood_effects import patch_blood
        patch_blood(root, change)
        patch_music(root)
        change(root / 'src/m_misc.c', '{"screenblocks", &screenblocks, 9}',
               '{"screenblocks", &screenblocks, 10}')
        change(root / 'src/s_sound.c', 'void S_StartMusic(int m_id) {', '''int S_FS32SoundPosition(int handle, int *position) {
  if (!channels || gamestate != GS_LEVEL)
    return 0;
  for (int i = 0; i < numChannels; ++i) {
    const channel_t *channel = &channels[i];
    if (!channel->sfxinfo || channel->handle != handle)
      continue;
    const mobj_t *origin = channel->origin;
    if (!origin)
      return 0;
    // Sector sound origins only provide x/y. Never inspect the rest of the mobj.
    position[0] = origin->x;
    position[1] = origin->y;
    return origin == players[consoleplayer].mo ? 1 : 2;
  }
  return 0;
}

void S_StartMusic(int m_id) {''')
        change(root / 'src/wd_events.h', '#define EV_ERROR 3',
               '#define EV_ERROR 3\n#define EV_FS32_QUIT 4\nvoid emit_fs32_quit(void);')
        marker = 'void emit_player_spawned(void)'
        change(root / 'src/wd_events.c', marker,
               'void emit_fs32_quit(void) { begin_record(EV_FS32_QUIT, 0); }\n\n' + marker)
        change(root / 'src/i_system.c', '  I_ShutdownGraphics();\n}',
               '  I_ShutdownGraphics();\n  emit_fs32_quit();\n}')
        change(root / 'src/g_game.c', 'void G_BuildTiccmd(ticcmd_t *cmd) {', '''// Host input, supplied for one tic and mixed with the original controls.
static int fs32_forward, fs32_side, fs32_turn, fs32_weapon_step;

void G_FS32Pad(int forward, int side, int turn, int weapon_step) {
  fs32_forward = forward;
  fs32_side = side;
  fs32_turn = turn;
  fs32_weapon_step = weapon_step;
}

static void G_FS32CycleWeapon(ticcmd_t *cmd) {
  static const weapontype_t slots[] = {
    wp_fist, wp_pistol, wp_shotgun, wp_chaingun,
    wp_missile, wp_plasma, wp_bfg, wp_chainsaw
  };
  player_t *player = &players[consoleplayer];
  int current = player->pendingweapon == wp_nochange
                  ? player->readyweapon : player->pendingweapon;
  if (current == wp_supershotgun)
    current = wp_shotgun;
  const int count = sizeof(slots) / sizeof(slots[0]);
  for (int i = 1; i < count; ++i) {
    int slot = (current + count + i * fs32_weapon_step) % count;
    weapontype_t weapon = slots[slot];
    if (weapon == wp_fist && player->weaponowned[wp_chainsaw]
        && !(player->readyweapon == wp_chainsaw && player->powers[pw_strength]))
      continue; // The chainsaw has its own slot in the cycle.
    if ((weapon == wp_plasma || weapon == wp_bfg) && gamemode == shareware)
      continue;
    if (player->weaponowned[weapon]
        || (weapon == wp_shotgun && player->weaponowned[wp_supershotgun])) {
      cmd->buttons |= BT_CHANGE | (slot << BT_WEAPONSHIFT);
      return;
    }
  }
}

void G_BuildTiccmd(ticcmd_t *cmd) {''')
        change(root / 'src/g_game.c', '  mousex = mousey = 0;\n\n  if (forward > MAXPLMOVE)', '''  mousex = mousey = 0;

  if (gamestate == GS_LEVEL && !demoplayback && !menuactive && !automapactive) {
    forward += fs32_forward;
    side += fs32_side;
    cmd->angleturn -= fs32_turn;
    if (fs32_weapon_step && !(cmd->buttons & BT_CHANGE))
      G_FS32CycleWeapon(cmd);
  }
  G_FS32Pad(0, 0, 0, 0);

  if (forward > MAXPLMOVE)''')
        change(root / 'src/wasmdoom.c', '// --- Player', '''// FS32 host controls and read-only automap counters.
extern void G_FS32Pad(int forward, int side, int turn, int weapon_step);
extern int S_FS32SoundPosition(int handle, int *position);
extern int messageToPrint;

const int32_t *EXPORT(fs32_sound_position)(int handle) {
  static int32_t result[6];
  if (gamestate != GS_LEVEL || !players[consoleplayer].mo)
    return NULL;
  const mobj_t *listener = players[consoleplayer].mo;
  result[0] = listener->x;
  result[1] = listener->y;
  result[2] = listener->angle;
  result[3] = S_FS32SoundPosition(handle, result + 4);
  return result;
}

uint32_t EXPORT(fs32_sound_opening)(int sector) {
  if (gamestate != GS_LEVEL || sector < 0 || sector >= numsectors)
    return 0;
  const sector_t *room = &sectors[sector];
  return ((uint32_t)(uint16_t)(room->ceilingheight >> FRACBITS) << 16)
      | (uint16_t)(room->floorheight >> FRACBITS);
}

int EXPORT(fs32_input_mode)(void) {
  if (messageToPrint)
    return 4;
  if (menuactive)
    return 0;
  if (gamestate == GS_INTERMISSION || gamestate == GS_FINALE)
    return 3;
  if (gamestate != GS_LEVEL || demoplayback)
    return 0;
  return automapactive ? 2 : 1;
}

void EXPORT(fs32_pad)(int forward, int side, int turn, int weapon_step) {
  G_FS32Pad(forward, side, turn, (weapon_step > 0) - (weapon_step < 0));
}

int32_t *EXPORT(fs32_map_stats)(void) {
  static int32_t stats[7];
  if (fs32_input_mode() != 2)
    return NULL;
  player_t *player = &players[consoleplayer];
  stats[0] = player->killcount;   stats[1] = totalkills;
  stats[2] = player->itemcount;   stats[3] = totalitems;
  stats[4] = player->secretcount; stats[5] = totalsecret;
  stats[6] = leveltime;
  return stats;
}

// --- Player''')
        hud = root / 'src/hu_stuff.c'
        change(hud, 'void HU_Drawer(void) {', """static void HU_FS32DrawMapStats(void) {
  hu_textline_t line;
  const player_t *player = &players[consoleplayer];
  const int seconds = leveltime / TICRATE;
  char text[96];
  int width = 0;

  sprintf(text, "KILLS %d/%d  ITEMS %d/%d  SECRETS %d/%d  %d:%02d",
           player->killcount, totalkills, player->itemcount, totalitems,
           player->secretcount, totalsecret, seconds / 60, seconds % 60);
  for (const char *ch = text; *ch; ++ch) {
    const int glyph = *ch - HU_FONTSTART;
    width += *ch != ' ' && glyph >= 0 && glyph < HU_FONTSIZE
                 ? SHORT(hu_font[glyph]->width) : 4;
  }
  HUlib_initTextLine(&line, width < SCREENWIDTH ? (SCREENWIDTH - width) / 2 : 0,
                    SHORT(hu_font[0]->height) + 3, hu_font, HU_FONTSTART);
  for (const char *ch = text; *ch; ++ch)
    HUlib_addCharToTextLine(&line, *ch);
  HUlib_drawTextLine(&line, false);
}

void HU_Drawer(void) {""")
        change(hud, '    HUlib_drawTextLine(&w_title, false);',
               '    HUlib_drawTextLine(&w_title, false);\n    HU_FS32DrawMapStats();')
        subprocess.run([zig, 'build', '-Doptimize=ReleaseSmall'], check=True, cwd=root)
        shutil.copyfile(root / 'zig-out/bin/wasmdoom.wasm', output)
        shutil.copyfile(root / 'zig-out/bin/wasmdoom.music.wasm', output.with_name('wasmdoom-music-fs32.wasm'))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path, help='Extracted wasmdoom v0.0.2 source directory')
    parser.add_argument('--zig', default='zig', help='Path to Zig 0.16.0')
    parser.add_argument('--out', type=Path, default=Path(__file__).with_name('wasmdoom-fs32.wasm'))
    args = parser.parse_args()
    build(args.source, args.zig, args.out)
