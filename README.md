# SNES-CD Doom

A MIPS I Doom port for the fictional 21.477 MHz SNES-CD from RySenkari and Nivek’s [Player Two Start](https://www.alternatehistory.com/forum/threads/player-two-start-an-snes-cd-timeline.280151/). This repository owns the guest engine, disc builder, Freedoom player and Relay Service test fixtures. The [console and SDK](https://github.com/ImperishableNEET/player-two-start-snes-cd) are maintained separately.

The authors also posted a [collected edition of Player Two Start](https://www.alternatehistory.com/forum/threads/player-two-start.381232/).

## Play Freedoom

[Download the disc (1.18 GB)](https://github.com/ImperishableNEET/player-two-start-snes-cd/releases/download/v0.3.0/freedoom-e1m1.ptscd) · [Open the browser player](https://imperishableneet.github.io/player-two-start-snes-cd/) · [Offline HTML](https://github.com/ImperishableNEET/player-two-start-snes-cd/releases/download/v0.3.0/Freedoom.html) · [Checksums and notices](https://github.com/ImperishableNEET/player-two-start-snes-cd/releases/tag/v0.3.0)

Select the downloaded disc in the player and enable audio. The browser reads the file locally. The demo includes the opening map of Freedoom Phase 1 and all 41 CD tracks, rendered from its scores with its GENMIDI instruments. Uncompressed stereo PCM accounts for most of the download. No commercial game is needed. The files remain hosted with the release that introduced this build.

## Build and test independently

Install Git, Python 3.11, Pillow, NumPy, Node.js and Zig 0.13.0. Put zig on PATH or set ZIG to its executable. Use a Git checkout so the staging tool can enumerate tracked sources.

~~~sh
git clone https://github.com/ImperishableNEET/snes-cd-doom.git
cd snes-cd-doom
python -m pip install Pillow numpy
python run.py test
python run.py freedoom
~~~

The test command generates the console and Relay fixtures, then runs the unchanged [Contract v1 suite](https://github.com/ImperishableNEET/player-two-start-snes-cd/blob/v0.3.0/contract/test-contract.cjs). Expect 22/22. The second build renders the soundtrack and writes the disc, HTML and track list under out/. Run python run.py all for both steps. Each invocation downloads a clean kit and verifies [the v0.3.0 commit](https://github.com/ImperishableNEET/player-two-start-snes-cd/commit/6c9d94d87a35273d22a54005b2c2a24b5ddb9e85). Its historical Doom directory is excluded. The build uses this checkout’s tracked files, including local edits. Stage any new source files before testing.

## Inside the port

* [Build pipeline](build.py) assembles the guest, compacts geometry, schedules safe branch slots and packages data and CD audio.
* [Indexed renderer](raster.py) submits columns and spans. [Opaque sprite posts](opaque_sprite.py) feed command 18 directly while retaining clipping and colormap selection. Fuzz and translated sprites follow the existing path.
* [Disc reader](e1m1_reader.c) and [startup headers](boot_headers.py) manage optical data access. [Sound](e1m1_sound.c) and [browser audio](player-audio.js) handle effects and recorded music.
* [Relay replay](replay.cjs) and [device tests](test-rev4.cjs) remain available at the path the emulator suite expects when checked out as its doom-check submodule.

The port starts from the public [v0.3.0 engine tree](https://github.com/ImperishableNEET/player-two-start-snes-cd/tree/v0.3.0/doom-check). See [renderer measurements and campaign research](https://github.com/ImperishableNEET/player-two-start-snes-cd/blob/v0.3.0/CHANGELOG.md). Retail campaign experiments are documented separately from what you can run here. No commercial WADs, retail-derived resident packs, cache discs, private launcher, captured retail frames or third-party soundtrack recordings are included.

## Licensing

The Doom port and discs containing it are [GPL-2.0](COPYING). Freedoom assets and scores retain [their licence](vendor/freedoom/COPYING.txt), [credits](vendor/freedoom/CREDITS.txt) and [music credits](vendor/freedoom/CREDITS-MUSIC.txt). The [engine and FM source archive](vendor/public-build/wasmdoom-v0.0.2-source.tar.gz) includes upstream notices. The separate emulator and its noncommercial Snes9x runtime retain the [kit’s terms](https://github.com/ImperishableNEET/player-two-start-snes-cd/blob/v0.3.0/LICENSES.md).
