"""Compile the pinned Doom engine and a local IWAD for stock N32 MIPS I."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tarfile
from tempfile import TemporaryDirectory

from raster_opt import prepare_raster
from fast_raster import batch_sky, memoize_plane_lookup, prepare_fast_raster, simplify_plane_lighting, simplify_projection
from kernel_opt import prepare_kernels, prepare_spans
from flat_atlas import write_flat_atlas, use_flat_atlas
from clip_opt import index_sprite_clipping
from plane_opt import fuse_plane_spans, optimize_planes
from mem_opt import optimize_memory
from wall_opt import cache_point_angles, inline_fixed_multiply, optimize_wall_columns
from segment_opt import specialize_plane_edges, specialize_segments
from sprite_opt import optimize_sprite_projection, optimize_sprite_source


HERE = Path(__file__).resolve().parent
SOURCE_SHA = "99bfba51889c2dafbd952da2ff03e636caf581cbddf581fde9853e3031860d48"
SKIP = {"wasmdoom.c", "i_system.c", "m_fixed.c", "wd_save.c", "i_sound.c"}


def stage_sources(archive, destination):
    if hashlib.sha256(archive.read_bytes()).hexdigest() != SOURCE_SHA:
        raise ValueError("expected the wasmdoom v0.0.2 source archive")
    destination.mkdir()
    with tarfile.open(archive, "r:gz") as engine:
        for member in engine.getmembers():
            path = Path(member.name)
            if not member.isfile() or path.parent.name != "src" or path.suffix not in {".c", ".h"}:
                continue
            with engine.extractfile(member) as source, (destination / path.name).open("wb") as output:
                shutil.copyfileobj(source, output)

    # Copy a directory entry at a time so the engine does not put the entire
    # WAD directory on the cartridge's stack or assume that it is word aligned.
    wad = destination / "w_wad.c"
    source = wad.read_text(encoding="utf-8")
    start = source.index("  length = header.numlumps")
    end = source.index("\n}", start)
    source = source[:start] + """\
  if (header.numlumps <= 0 || header.infotableofs < 12 ||
      header.infotableofs > wd_wad_size() ||
      header.numlumps > (wd_wad_size() - header.infotableofs) / sizeof(filelump_t)) {
    I_Error("Invalid IWAD directory");
  }
  const uint8_t *directory = base + header.infotableofs;
  numlumps += header.numlumps;
  lumpinfo = Z_Malloc(numlumps * sizeof(lumpinfo_t), PU_STATIC, NULL);
  lump_p = &lumpinfo[startlump];
  for (i = startlump; i < numlumps; i++, lump_p++) {
    filelump_t entry;
    memcpy(&entry, directory, sizeof(entry));
    directory += sizeof(entry);
    lump_p->handle = WAD_HANDLE_MEM;
    lump_p->position = LONG(entry.filepos);
    lump_p->size = LONG(entry.size);
    if (lump_p->position < 0 || lump_p->position > wd_wad_size() ||
        lump_p->size < 0 || lump_p->size > wd_wad_size() - lump_p->position) {
      I_Error("Invalid IWAD lump %i", i);
    }
    memcpy(lump_p->name, entry.name, sizeof(entry.name));
  }""" + source[end:]
    source = source.replace("  int length;\n  int startlump;\n  filelump_t *fileinfo;", "  int startlump;")
    wad.write_text(source, encoding="utf-8")

    video = destination / "v_video.c"
    source = video.read_text(encoding="utf-8")
    source = source.replace("static byte screenbuf[4 * SCREENWIDTH * SCREENHEIGHT];",
                            "static byte screenbuf[4 * SCREENWIDTH * SCREENHEIGHT] __attribute__((aligned(4)));")
    screen = "    screens[i] = screenbuf + i * SCREENWIDTH * SCREENHEIGHT;"
    index = source.index("  }", source.index(screen)) + 3
    source = source[:index] + """
#ifdef N32_DIRECT_PAGES
  screens[0] = (byte *)(uintptr_t)0x1f050000;
#endif
""" + source[index:]
    video.write_text(source, encoding="utf-8")

    sound = destination / "s_sound.c"
    source = sound.read_text(encoding="utf-8")
    call = "music->handle = I_RegisterSong(music->data);"
    if call not in source:
        raise ValueError("could not wire N32 music registration")
    sound.write_text(source.replace(call, """extern int N32_RegisterSongLump(int lump);
  music->handle = N32_RegisterSongLump(music->lumpnum);"""), encoding="utf-8")

    sprites = destination / "r_things.c"
    source = sprites.read_text(encoding="utf-8")
    # The first four sprite-name bytes can start at any ROM byte address.
    source = source.replace("    intname = *(int *)namelist[i];",
                            "    memcpy(&intname, namelist[i], sizeof(intname));")
    sprites.write_text(source, encoding="utf-8")


def add_profile_markers(src):
    def bracket(filename, statement, section):
        file = src / filename
        source = file.read_text(encoding="utf-8")
        if source.count(statement) != 1:
            raise ValueError(f"Cannot locate {section} in {filename}")
        source = source.replace(statement,
                                f"N32_PROFILE_BEGIN({section}); {statement} N32_PROFILE_END();")
        file.write_text(source, encoding="utf-8")

    bracket("r_main.c", "R_RenderBSPNode(numnodes - 1);", "N32_PROFILE_BSP")
    bracket("r_segs.c", "R_RenderSegLoop();", "N32_PROFILE_WALLS")
    bracket("r_main.c", "R_DrawPlanes();", "N32_PROFILE_PLANES")
    plane = src / "r_plane.c"
    source = plane.read_text(encoding="utf-8")
    marker = "    if (pl->picnum == skyflatnum) {"
    start = source.index(marker) + len(marker)
    end = source.index("      continue;", start)
    source = (source[:start] + "\n      N32_PROFILE_BEGIN(N32_PROFILE_SKY);" +
              source[start:end] + "      N32_PROFILE_END();\n" + source[end:])
    plane.write_text(source, encoding="utf-8")
    bracket("r_plane.c", "  spanfunc();", "N32_PROFILE_SPANS")
    bracket("r_main.c", "R_DrawMasked();", "N32_PROFILE_SPRITES")
    file = src / "d_main.c"
    source = file.read_text(encoding="utf-8")
    start = source.index("void D_DoomLoopTick(void) {")
    end = source.index("  D_Display();", start)
    source = (source[:end] + "  N32_PROFILE_END();\n" + source[end:])
    entry = "void D_DoomLoopTick(void) {"
    source = source.replace(entry, entry + "\n  N32_PROFILE_BEGIN(N32_PROFILE_LOGIC);")
    file.write_text(source, encoding="utf-8")


def use_rom_map_data(src):
    setup = src / "p_setup.c"
    source = setup.read_text(encoding="utf-8")
    source = source.replace('#include "w_wad.h"', '#include "w_wad.h"\n#include "wasmdoom.h"')
    old_blockmap = """  blockmaplump = W_CacheLumpNum(lump, PU_LEVEL);
  blockmap = blockmaplump + 4;
  count = W_LumpLength(lump) / 2;

  for (i = 0; i < count; i++) {
    blockmaplump[i] = SHORT(blockmaplump[i]);
  }"""
    if source.count(old_blockmap) != 1:
        raise ValueError("Cannot locate Doom's blockmap loader")
    source = source.replace(old_blockmap, """  // Cart ROM is already little-endian. Unaligned IWAD lumps need a copy.
  const byte *rom = wd_wad_data() + lumpinfo[lump].position;
  if ((uintptr_t)rom & 1) {
    blockmaplump = W_CacheLumpNum(lump, PU_LEVEL);
    count = W_LumpLength(lump) / 2;
    for (i = 0; i < count; ++i)
      blockmaplump[i] = SHORT(blockmaplump[i]);
  } else {
    blockmaplump = (short *)rom;
  }
  blockmap = blockmaplump + 4;""")
    old_reject = '  rejectmatrix = W_CacheLumpNum(lumpnum + ML_REJECT, PU_LEVEL);'
    if source.count(old_reject) != 1:
        raise ValueError("Cannot locate Doom's visibility-reject loader")
    source = source.replace(old_reject,
                            '  rejectmatrix = (byte *)(wd_wad_data() + lumpinfo[lumpnum + ML_REJECT].position);')
    setup.write_text(source, encoding="utf-8")


def build(args):
    machine = args.station.resolve() / "machine"
    sys.path.insert(0, str(machine))
    from build_n32 import pack_cartridge
    from build_portable import build as build_portable

    zig = Path(args.zig).resolve() if Path(args.zig).is_file() else args.zig
    if subprocess.check_output([zig, "version"], text=True).strip() != "0.13.0":
        raise ValueError("N32 requires Zig 0.13.0")
    wad = args.iwad.read_bytes()
    if len(wad) < 12 or wad[:4] != b"IWAD":
        raise ValueError("expected a Doom-compatible IWAD")
    count, position = struct.unpack_from("<II", wad, 4)
    if not count or position < 12 or position + 16 * count > len(wad):
        raise ValueError("invalid IWAD directory")
    names = {name.rstrip(b"\0").upper() for _, _, name in
             struct.iter_unpack("<II8s", wad[position:position + 16 * count])}
    if b"MAP01" in names:
        mode = "commercial"
    elif b"E4M1" in names:
        mode = "retail"
    elif b"E2M1" in names:
        mode = "registered"
    else:
        mode = "shareware"
    sdk = machine / "n32"
    flags = [
        "-target", "mipsel-freestanding-none", "-mcpu=mips1+soft_float+noabicalls",
        "-mabi=32", "-msoft-float", "-mno-abicalls", "-G0", "-fno-pic", "-fno-pie",
        "-ffreestanding", "-fno-stack-protector", "-mno-check-zero-division",
        "-fno-strict-aliasing", "-fwrapv", "-fno-jump-tables",
        "-mllvm", "-disable-mips-delay-filler", "-O2", "-Wno-everything",
        "-ffunction-sections", "-fdata-sections", "-I", sdk, "-DNORMALUNIX", "-DLINUX",
        f'-DN32_DOOM_MODE="{mode}"',
    ]
    flags.extend((f"-DN32_DOOM_FRAME_BLANKS={60 // args.render_hz}", f'-DN32_DOOM_MAP="{args.map}"'))
    if args.direct_pages:
        flags.append("-DN32_DIRECT_PAGES")
    if args.trace or args.profile:
        flags.append("-DN32_TRACE_DOOM")
    if args.profile:
        flags.append("-DN32_PROFILE_DOOM")
    with TemporaryDirectory(prefix="n32-doom-") as temporary:
        scratch = Path(temporary)
        src = scratch / "engine"
        stage_sources(args.engine, src)
        if args.subsector_cache:
            from subsector_opt import cache_subsector_queries
            cache_subsector_queries(src)
        if args.rom_map_data:
            use_rom_map_data(src)
        defaults = src / "m_misc.c"
        source = defaults.read_text(encoding="utf-8")
        entry = '{"screenblocks", &screenblocks, 9}'
        if source.count(entry) != 1:
            raise ValueError("Cannot locate Doom's default screen size")
        defaults.write_text(source.replace(entry, entry[:-2] + str(args.view_blocks) + '}'), encoding="utf-8")
        inline_fixed_multiply(src)
        cache_point_angles(src)
        if args.early_look_fov:
            from sight_fov import optimize_sight_fov
            optimize_sight_fov(src)
        if args.fast_memory:
            optimize_memory(src)
        if not args.reference_walls:
            optimize_wall_columns(src)
        index_sprite_clipping(src, args.fine_sprite_clips)
        if args.far_division:
            flags.append("-DN32_FAR_DIVISION")
            optimize_sprite_projection(src)
        if not args.reference_planes:
            optimize_planes(src)
            if args.fused_planes:
                fuse_plane_spans(src)
        if args.rom_sprites:
            optimize_sprite_source(src)
        if args.segment_loops:
            if args.reference_walls:
                raise ValueError("--segment-loops requires optimized walls")
            specialize_segments(src)
            specialize_plane_edges(src)
        if args.profile:
            add_profile_markers(src)
        if args.flat_atlas:
            if not args.fused_planes or args.reference_planes:
                raise ValueError("--flat-atlas requires --fused-planes")
            write_flat_atlas(wad, scratch)
            use_flat_atlas(src)
            flags.append("-DN32_FLAT_ATLAS")
        input_wad = scratch / "input.wad"
        input_wad.write_bytes(wad)
        subprocess.run(["node", HERE / "prepare-audio.cjs", input_wad, scratch / "iwad.wad"], check=True)
        sources = [sdk / "crt0.S", HERE / "assets.S", HERE / "platform.c", HERE / "fixed.c", HERE / "audio.c"]
        if args.paired_columns:
            if args.reference_walls:
                raise ValueError("--paired-columns requires optimized walls")
            prepare_kernels(src, scratch)
            sources.append(HERE / "column_pair.S")
        if args.scheduled_spans:
            if not args.flat_atlas:
                raise ValueError("--scheduled-spans requires --flat-atlas")
            prepare_spans(src)
        if args.raster:
            if (not args.paired_columns or not args.fused_planes or args.direct_pages
                    or args.flat_atlas or args.reference_planes):
                raise ValueError("--raster needs --paired-columns --fused-planes without --direct-pages, --flat-atlas or --reference-planes")
            flags.append("-DN32_RASTER")
            if args.hud_background:
                flags.append("-DN32_HUD_BACKGROUND")
            prepare_raster(src, args.perspective_batches, args.translucent_projectiles)
            if args.fast_raster:
                prepare_fast_raster(src)
            if args.coarse_plane_light:
                simplify_plane_lighting(src)
            if args.plane_cache:
                memoize_plane_lookup(src)
            if args.fast_projection:
                simplify_projection(src)
            if args.sky_batches:
                batch_sky(src, args.profile)
                if args.hot_loops:
                    from sky_opt import interleave_clipped_sky
                    interleave_clipped_sky(src, args.profile)
            if args.sprite_batches:
                from sprite_batch import prepare_sprite_batches
                sources.append(prepare_sprite_batches(src, wad, scratch))
            if args.wall_batches:
                from wall_batch import prepare_wall_batches
                sources.append(prepare_wall_batches(src, wad, scratch, args.fast_mask_portals))
            if args.masked_batches:
                from masked_batch import prepare_masked_batches
                sources.append(prepare_masked_batches(src, wad, scratch, args.dense_masks,
                                                      args.lit_dense_masks, args.paired_dense_masks,
                                                      args.close_dense_masks,
                                                      args.map if args.hot_loops and args.close_dense_masks and args.lit_dense_masks else None))
            if args.hot_loops:
                from hot_loops import specialize_logic, bake_palettes, specialize_sight
                from hud_opt import unroll_rgb_patches
                flags.append("-DN32_HOT_LOOPS")
                specialize_logic(src)
                specialize_sight(src)
                unroll_rgb_patches(src)
                if args.wall_batches:
                    from hot_loops import fast_edges
                    fast_edges(src, args.early_look_fov)
                if args.coarse_plane_light and args.segment_loops:
                    from hot_loops import specialize_planes
                    specialize_planes(src)
                sources.append(bake_palettes(src, wad, scratch))
            sources.append(HERE / "n32_raster.c")
        sources.extend(path for path in sorted(src.glob("*.c")) if path.name not in SKIP)

        def compile_source(source):
            obj = scratch / source.with_suffix(".o").name
            options = ["-I", src, "-include", src / "wd_libc.h"] if source.suffix == ".c" else []
            options.append(f"-ffile-prefix-map={src.as_posix()}=engine")
            if source.suffix == ".c":
                options += ["-include", HERE / "profile.h"]
            if args.schedule_delays and source.suffix == ".c":
                from schedule_mips import schedule_branch_slots
                assembly = obj.with_suffix(".s")
                run = subprocess.run([zig, "cc", *flags, *options, "-g0", "-S", source, "-o", assembly],
                                     cwd=scratch, capture_output=True, text=True)
                if run.returncode:
                    raise ValueError(f"{source.name}:\n{run.stderr}")
                scheduled, _ = schedule_branch_slots(assembly.read_text(encoding="utf-8"))
                assembly.write_text(scheduled, encoding="utf-8")
                source = assembly
                options = []
            run = subprocess.run([zig, "cc", *flags, *options, "-c", source, "-o", obj],
                                 cwd=scratch, capture_output=True, text=True)
            if run.returncode:
                raise ValueError(f"{source.name}:\n{run.stderr}")
            return obj

        if args.jobs == 1:
            objects = [compile_source(source) for source in sources]
        else:
            with ThreadPoolExecutor(max_workers=args.jobs) as pool:
                objects = list(pool.map(compile_source, sources))
        elf = scratch / "doom.elf"
        link_map = [f"-Map={args.link_map.resolve()}"] if args.link_map else []
        subprocess.run([zig, "ld.lld", "-m", "elf32ltsmip", "-T", sdk / "cartridge.ld",
                        "--gc-sections", *link_map, *objects, "-o", elf], cwd=scratch, check=True)
        image, instructions = pack_cartridge(elf.read_bytes())
    args.out.parent.mkdir(parents=True, exist_ok=True)
    cart = args.out.with_suffix(".n32")
    cart.write_bytes(image)
    if not args.trace and not args.profile:
        html_path = args.out.with_suffix(".html")
        build_portable(html_path, image)
        html = html_path.read_text(encoding="utf-8")
        keyboard = (HERE / "keyboard.js").read_text(encoding="utf-8")
        head = '<meta name="n32-continue-on-overrun">' + f"<script>{keyboard}</script>"
        controls = "\n".join((HERE / name).read_text(encoding="utf-8") for name in
                             ("doom-controller.js", "n32-doom-controller.js"))
        html = html.replace("</head>", head + "</head>", 1)
        html_path.write_text(html.replace("</body>", f"<script>{controls}</script></body>", 1), encoding="utf-8")
    print(f"{cart}: {len(image):,} bytes, {instructions:,} MIPS I instruction words")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--iwad", type=Path, required=True)
    parser.add_argument("--engine", type=Path,
                        default=HERE.parents[1] / "public-build/wasmdoom-v0.0.2-source.tar.gz")
    parser.add_argument("--station", type=Path, default=HERE.parents[1] / "public-build/field-station-32")
    parser.add_argument("--zig", default=os.environ.get("ZIG", "zig"))
    parser.add_argument("--out", type=Path)
    parser.add_argument("--trace", action="store_true")
    parser.add_argument("--hot-loops", action="store_true", help="specialize guest logic and precompute ROM shade tables")
    parser.add_argument("--schedule-delays", action="store_true", help="schedule independent integer operations in branch delay slots")
    parser.add_argument("--profile", action="store_true", help="mark exclusive guest cycle costs in the trace")
    parser.add_argument("--reference-walls", action="store_true", help="retain original wall column paths for A/B")
    parser.add_argument("--reference-planes", action="store_true", help="use unmodified flat span rendering")
    parser.add_argument("--direct-pages", action="store_true", help="draw to resident indexed VRAM sheets")
    parser.add_argument("--rom-sprites", action="store_true", help="read immutable sprite posts from ROM")
    parser.add_argument("--rom-map-data", action="store_true", help="read aligned blockmap and visibility reject data from ROM")
    parser.add_argument("--jobs", type=int, default=1, help="number of parallel compiler invocations")
    parser.add_argument("--render-hz", type=int, choices=(20, 30), default=20,
                        help="fixed gameplay picture rate at the stock 60 Hz vblank")
    parser.add_argument("--map", type=int, choices=range(1, 10), default=1,
                        metavar="1–9", help="episode-one starting map for local timing runs")
    parser.add_argument("--view-blocks", type=int, choices=(9, 10, 11), default=10,
                        help="initial Doom screen size, including the status bar at 10")
    parser.add_argument("--link-map", type=Path, help="write the exact ELF address map for verification")
    parser.add_argument("--fast-memory", action="store_true", help="use aligned native libc copies and fills")
    parser.add_argument("--fused-planes", action="store_true", help="draw full-detail spans with local parameters")
    parser.add_argument("--flat-atlas", action="store_true", help="bake immutable shaded flat textures into ROM")
    parser.add_argument("--segment-loops", action="store_true", help="specialize the wall tiers and skip unchanged plane edges")
    parser.add_argument("--paired-columns", action="store_true", help="use scheduled MIPS I columns and exact reciprocal table")
    parser.add_argument("--scheduled-spans", action="store_true", help="schedule atlas texel reads and use MIPS fixed multiplication")
    parser.add_argument("--raster", action="store_true", help="use stock RGB555 textured triangles for visible Doom spans")
    parser.add_argument("--wall-batches", action="store_true", help="bake ROM wall columns and batch matching visible tiers")
    parser.add_argument("--perspective-batches", action="store_true", help="combine adjacent raster spans at equal light and extent")
    parser.add_argument("--fast-raster", action="store_true",
                        help="batch magnified sprite posts")
    parser.add_argument("--coarse-plane-light", action="store_true",
                        help="share one flat light level across up to eight rows")
    parser.add_argument("--plane-cache", action="store_true",
                        help="memoize visplane lookup for the current picture")
    parser.add_argument("--fast-projection", action="store_true",
                        help="use narrower render-only fixed-point division for distant walls")
    parser.add_argument("--sky-batches", action="store_true",
                        help="draw clipped sky in short azimuth strips from ROM textures")
    parser.add_argument("--hud-background", action="store_true",
                        help="copy only the HUD beneath a full-width accelerated view")
    parser.add_argument("--sprite-batches", action="store_true",
                        help="draw eligible sprites using processed cartridge data")
    parser.add_argument("--fine-sprite-clips", action="store_true",
                        help="index sprite clipping by narrower overlapping screen intervals")
    parser.add_argument("--far-division", action="store_true",
                        help="shorten exact fixed-point divisions and sprite reciprocals")
    parser.add_argument("--subsector-cache", action="store_true",
                        help="reuse recent exact map leaf lookups")
    parser.add_argument("--early-look-fov", action="store_true",
                        help="skip dormant-monster sight traversal when the player is clearly out of view")
    parser.add_argument("--masked-batches", action="store_true",
                        help="decode masked wall strips from preprocessed cartridge data")
    parser.add_argument("--dense-masks", action="store_true",
                        help="sample dense grilles from compact columns")
    parser.add_argument("--lit-dense-masks", action="store_true",
                        help="draw dense grilles from precolored RGB555 columns")
    parser.add_argument("--paired-dense-masks", action="store_true",
                        help="permit two-pixel horizontal samples in clipped dense grilles")
    parser.add_argument("--close-dense-masks", action="store_true",
                        help="permit paired dense sampling for nearer grilles during palette effects")
    parser.add_argument("--fast-mask-portals", action="store_true",
                        help="specialize portals that have no opaque surfaces or visible plane edges")
    parser.add_argument("--translucent-projectiles", action="store_true",
                        help="blend world projectile sprites in RGB555 mode")
    args = parser.parse_args()
    if args.hot_loops and not args.raster:
        parser.error("--hot-loops requires --raster")
    if args.translucent_projectiles and not args.raster:
        parser.error("--translucent-projectiles requires --raster")
    if args.fast_raster and not (args.raster and args.rom_sprites):
        parser.error("--fast-raster requires --raster --rom-sprites")
    if args.coarse_plane_light and not (args.raster and args.perspective_batches):
        parser.error("--coarse-plane-light requires --raster --perspective-batches")
    if args.plane_cache and not args.raster:
        parser.error("--plane-cache requires --raster")
    if args.fast_projection and not args.raster:
        parser.error("--fast-projection requires --raster")
    if args.sky_batches and not args.wall_batches:
        parser.error("--sky-batches requires --wall-batches")
    if args.hud_background and not args.raster:
        parser.error("--hud-background requires --raster")
    if args.sprite_batches and not args.fast_raster:
        parser.error("--sprite-batches requires --fast-raster")
    if args.far_division and not args.paired_columns:
        parser.error("--far-division requires --paired-columns")
    if args.masked_batches and not args.raster:
        parser.error("--masked-batches requires --raster")
    if args.dense_masks and not args.masked_batches:
        parser.error("--dense-masks requires --masked-batches")
    if args.lit_dense_masks and not args.dense_masks:
        parser.error("--lit-dense-masks requires --dense-masks")
    if args.paired_dense_masks and not args.dense_masks:
        parser.error("--paired-dense-masks requires --dense-masks")
    if args.close_dense_masks and not args.paired_dense_masks:
        parser.error("--close-dense-masks requires --paired-dense-masks")
    if args.fast_mask_portals and not args.wall_batches:
        parser.error("--fast-mask-portals requires --wall-batches")
    if args.perspective_batches and not args.raster:
        parser.error("--perspective-batches requires --raster")
    if args.wall_batches and not (args.raster and args.segment_loops):
        parser.error("--wall-batches requires --raster --segment-loops")
    if args.jobs < 1:
        parser.error("--jobs must be positive")
    if args.out is None:
        suffix = "-profile" if args.profile else "-trace" if args.trace else ""
        args.out = HERE / f"local/FS32-Doom{suffix}"
    try:
        build(args)
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"N32 Doom build failed: {error}\n")


if __name__ == "__main__":
    main()
