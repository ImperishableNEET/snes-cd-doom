# FS32 Doom

**[Play in your browser](https://imperishableneet.github.io/fs32-doom/)** · [Download the player and cartridge](https://github.com/ImperishableNEET/fs32-doom/releases/latest)

![Freedoom Phase 2 gameplay on Field Station 32 in 4:3, with the player firing a pistol in the opening level](screenshots/freedoom-phase-2.png)

The Field Station 32 port uses the 256-color video mode, 4:3 scanout and the engine's palette flashes. Play either phase of Freedoom from the launcher. To use a legally acquired Doom or Doom II base IWAD, choose **Mount local IWAD**. The browser reads the file locally.

WASD moves and strafes. Q/R or arrow keys turn. Shift runs, E or Space uses doors and switches, and Ctrl or left click fires. Click the playfield for mouse aiming. Esc releases the mouse and opens the game menu. Hold Home for the 2x loupe. F8 cycles brightness. F9 saves a 320 × 240 PNG of the current scanout. F10 toggles browser fullscreen. The default 4:3 view fills the picture above the original status bar. During active play the camera interpolates between Doom’s original 35 Hz gameplay tics. Firefox and Edge displayed about 60 distinct scanouts per second on E1M1 at 60 Hz.

To build the player, clone [Field Station 32](https://github.com/ImperishableNEET/field-station-32) alongside this repo, then run `python -B iwad/build.py --out dist`. For a private offline player with your own base IWAD baked in, run `python iwad/patch.pyw` or pass the IWAD path to the builder. Keep the patched output private.

Uses [wasmdoom v0.0.2](https://github.com/theMagicalKarp/wasmdoom/tree/v0.0.2) and [Freedoom 0.13.0](https://github.com/freedoom/freedoom/releases/tag/v0.13.0). The engine runs on the host through the cartridge SDK and draws through the emulated indexed display. See the [port notes](iwad/README.md) for details.

## License and source

The integrated FS32 Doom player and its original integration code are distributed under [GPL-2.0-only](COPYING). The standalone Field Station 32 emulator keeps its MIT license. Freedoom game data, the OPL component, and the bundled interpreter and parser retain their respective upstream licenses.

The [corresponding source archive](https://github.com/ImperishableNEET/fs32-doom/releases/latest/download/FS32-Doom-source.zip) contains the exact player integration, emulator source, upstream engine source, and build scripts used for this release. The browser player also provides notices at [#licenses](https://imperishableneet.github.io/fs32-doom/#licenses).

World acoustics are on by default. The engine supplies emitter coordinates and
live floor and ceiling heights. Walls darken blocked effects. Open doorways can
shift where a sound seems to come from, and a nearby wall can supply a short
reflection with its own stereo position. Music and effects have independent
trims. Confirming Quit returns to the disc menu.

Doom keeps its original 35 Hz gameplay ticks and smooths the camera between
them. Exceptionally fast mouse flicks are metered across consecutive ticks so
their direction survives the native turn command's limit. Impact effects are
on by default. Use **Impact effects** in the disc menu or **Shift+B** in game
to switch back to stock rendering.

The launcher opens with **Instrument bank: Original IWAD**. Its OPL voices use
the original Doom octave convention. **FS32 sampled guitar and bass** replaces
three patches. **FS32 Thrash** adds sharper guitar attacks, acoustic drums, and
instrument choices for Doom II. The mounted IWAD supplies the score in all
three modes. See [recorded bank credits](iwad/recorded-bank-sources.md) and
[additional sample credits](iwad/demon-bank-sources.md).

Press **F4** for music and effects trims, stereo peak meters, and flat or
arcade music tone. Both Freedoom discs play their built-in MIDI scores.
Freedoom Phase 1 can also use the CC0 [Double Impact MIDI Pack](https://opengameart.org/content/double-impact-midi-pack) for episode four.
