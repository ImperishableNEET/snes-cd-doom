"""Build and pack Relay Service with the existing pinned N32 engine source."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import os
import json
import re
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from zlib import crc32
from level import pack

HERE=Path(__file__).resolve().parent
ROOT=HERE.parent
sys.path.insert(0,str(ROOT))
from build_r3000 import pack_cartridge
from bridge_rom import supervisor_rom
from sdk import pack_disc
from timing import patch_fixed_timing

DOOM2_SCORES = (
    'RUNNIN STALKS COUNTD BETWEE DOOM THE_DA SHAWN DDTBLU IN_CIT DEAD '
    'STLKS2 THEDA2 DOOM2 DDTBL2 RUNNI2 DEAD2 STLKS3 ROMERO SHAWN2 MESSAG COUNT2 '
    'DDTBL3 AMPIE THEDA3 ADRIAN MESSG2 ROMER2 TENSE SHAWN3 OPENIN EVIL ULTIMA'
).split()
EPISODE4_SCORES = ('E3M4', 'E3M2', 'E3M3', 'E1M5', 'E2M7', 'E2M4', 'E2M6', 'E2M5', 'E1M9')

def edit(path, transform):
    path.write_text(transform(path.read_text(encoding='utf-8')),encoding='utf-8')

def prepare(src,n32,enable_sound=False):
    sys.path.insert(0,str(n32))
    from build import stage_sources
    from wall_opt import inline_fixed_multiply
    archive=n32.parents[1]/'public-build/wasmdoom-v0.0.2-source.tar.gz'
    stage_sources(archive,src)
    patch_fixed_timing(src)
    inline_fixed_multiply(src)
    edit(src/'m_misc.c',lambda s:s.replace('{"screenblocks", &screenblocks, 9}', '{"screenblocks", &screenblocks, 10}'))
    edit(src/'p_switch.c',lambda s:s.replace(
        '    if (alphSwitchList[i].episode <= episode) {',
        '    if (alphSwitchList[i].episode <= episode && R_CheckTextureNumForName(alphSwitchList[i].name1) >= 0 && R_CheckTextureNumForName(alphSwitchList[i].name2) >= 0) {'))
    if not enable_sound:
        edit(src/'s_sound.c',lambda s:s.replace(
            'void S_StartSoundAtVolume(void *origin_p, int sfx_id, int volume) {',
            'void S_StartSoundAtVolume(void *origin_p, int sfx_id, int volume) { return;'))
    edit(src/'s_sound.c',lambda s:s.replace(
        'void S_ChangeMusic(int musicnum, int looping) {',
        'void S_ChangeMusic(int musicnum, int looping) { return;'))
    edit(src/'g_game.c',lambda s:s.replace('void G_ExitLevel(void) {','extern void PTS_Exit(int secret);\nvoid G_ExitLevel(void) { PTS_Exit(0); return;')
         .replace('void G_SecretExitLevel(void) {', 'void G_SecretExitLevel(void) { PTS_Exit(1); return;'))
    edit(src/'g_game.c', lambda s:s.replace('  levelstarttic = gametic; // for time calculation',
         '#ifdef PTS_LEVEL_SKY\n'
         '  skytexture = R_TextureNumForName(PTS_LEVEL_SKY);\n'
         '#endif\n'
         '  levelstarttic = gametic; // for time calculation'))
    edit(src/'m_random.c',lambda s:s+'\nint PTS_GameRng(void){return prndindex;}\n')
    edit(src/'z_zone.c',lambda s:s+'''\nvoid PTS_ZoneStats(unsigned *out) {
  out[0]=out[1]=out[2]=0;
  for (memblock_t *b=mainzone->blocklist.next;b!=&mainzone->blocklist;b=b->next) {
    if (!b->user) {
      out[0]+=b->size;
      if ((unsigned)b->size>out[1])out[1]=b->size;
    } else if(b->tag<PU_PURGELEVEL) out[2]+=b->size;
  }
}
''')

def build(args):
    n32=args.n32.resolve()
    iwad=args.iwad.read_bytes()
    overlay=args.pwad.read_bytes() if args.pwad else None
    title=args.title or 'Freedoom E1M1'
    tracks=[]
    if args.e1m1:
        from e1m1_pack import PAGE, compact_iwad, dehacked_null_actions, level_sky, make_pack, place_resident_lumps, wad_records
        archive=n32.parents[1]/'public-build/wasmdoom-v0.0.2-source.tar.gz'
        sky=level_sky(args.map, dict(wad_records(overlay,b'PWAD')) if overlay else {},
                      dict(wad_records(iwad,b'IWAD')))
        virtual,_=compact_iwad(iwad,archive,map_name=args.map,pwad=overlay,sprite_headers=args.bake or args.boot_headers,sky=sky)
        if args.boot_headers:
            from boot_headers import bake_columns
            virtual=bake_columns(virtual)
        null_frames=dehacked_null_actions(overlay) if overlay else []
        profiles=[json.loads(trace.read_text(encoding='utf-8-sig')) for trace in args.bake_trace or []]
        resident_pages=0
        if args.bake_layout:
            reordered,resident_pages=place_resident_lumps(
                virtual,[read for profile in profiles for read in profile['wadReads']],
                gameplay_only=args.bake_gameplay_only)
            if wad_records(reordered,b'IWAD')!=wad_records(virtual,b'IWAD'):
                raise ValueError('A baked WAD changed the original lump contents')
            virtual=reordered
        wad=make_pack(virtual)
        if args.warm_trace:
            from e1m1_pack import ENTRY
            priorities=Counter()
            for trace in args.warm_trace:
                profile=json.loads(trace.read_text(encoding='utf-8-sig'))
                for read in profile['reads']:
                    slow=any(gap['gap']>=18 and gap['start']<=read['tick']<gap['end']
                             for gap in profile.get('worst',()))
                    priorities[read['lba']-256]+=3 if slow else 1
            warm_sectors=0
            warm_pages=[]
            blocks=[(i,lba,sectors) for i,(lba,sectors,_) in
                    enumerate(ENTRY.iter_unpack(wad[2048:4096])) if lba in priorities]
            blocks.sort(key=lambda block:(-priorities[block[1]],block[0]))
            for page,lba,sectors in blocks:
                if (warm_sectors+sectors)*2 <= args.warm_budget:
                    warm_pages.append(page)
                    warm_sectors+=sectors
            if not warm_pages:
                raise ValueError('No matching optical pages selected from trace')
            print(f'Preloading {len(warm_pages)} optical pages ({warm_sectors*2} KiB)',flush=True)
        baked=b''
        baked_pages=[]
        if args.bake_trace:
            from e1m1_pack import ENTRY
            requests=[]
            for profile in profiles:
                requests.extend(profile['bootReads']+profile['reads'])
            for page,(lba,sectors,packed_bytes) in enumerate(ENTRY.iter_unpack(wad[2048:4096])):
                if not sectors:
                    break
                selected=page<resident_pages if args.bake_layout else any(
                    read['lba']<256+lba+sectors and read['lba']+read['sectors']>256+lba for read in requests)
                if selected or page in args.bake_extra_page:
                    baked_pages.append(page)
                    packed=wad[lba*2048:lba*2048+packed_bytes]
                    if args.bake_gameplay_only:
                        packed=virtual[page*PAGE:(page+1)*PAGE]
                        packed_bytes=len(packed)
                    baked+=packed.ljust((packed_bytes+3)//4*4,b'\0')
            baked=baked.ljust((len(baked)+2047)//2048*2048,b'\0')
            if not baked_pages or len(baked)>args.bake_budget*1024:
                raise ValueError(f'Baked pages need {len(baked)//1024} KiB, budget {args.bake_budget} KiB')
            print(f'Baking {len(baked_pages)} pages, {len(baked)//1024} KiB',flush=True)
        wad_lba=256
        sample_lba=256+len(wad)//2048
        if args.e1m1_sound:
            from e1m1_sound import RATE, sound_bank
            bank=sound_bank(iwad, effects_wad=args.effects_mod.read_bytes()) if args.effects_mod else sound_bank(iwad)
            if baked:
                sample_lba=256+len(baked)//2048
                wad_lba=sample_lba+(len(bank)+2047)//2048
                wad=baked+bank.ljust((len(bank)+2047)//2048*2048,b'\0')+wad
            else:
                wad+=bank
        discs=[(title,wad,crc32(title.encode()) or 99)]
    else:
        wad=pack(iwad)
        variant=pack(iwad,True)
        assert len(wad)==len(variant) <= 512*1024
        discs=[('Relay Service',wad,97),('Relay Service Variant',variant,98)]
    print('Disc level pack',len(wad),'bytes',flush=True)
    sdk=ROOT/'sdk'
    with TemporaryDirectory(prefix='pts-doom-') as temp:
        scratch=Path(temp)
        src=scratch/'src'
        prepare(src,n32,args.e1m1_sound)
        if args.e1m1:
            from e1m1_engine import remove_wipe_buffers, use_optical_wad, use_sprite_headers
            from mem_opt import optimize_memory
            use_optical_wad(src/'w_wad.c')
            remove_wipe_buffers(src)
            if args.bake or args.boot_headers:
                use_sprite_headers(src/'r_data.c')
            if args.boot_headers:
                from boot_headers import use_baked_columns
                use_baked_columns(src/'r_data.c')
            optimize_memory(src)
            if args.compact_geometry:
                from compact_geometry import compact_geometry, compact_lines
                compact_geometry(src)
                compact_lines(src)
        if args.accelerate:
            from raster import accelerate
            accelerate(src)
            if args.campaign_stability:
                from opaque_sprite import patch as apply_opaque_sprites
                apply_opaque_sprites(src)
        if args.phase4 in ('walls', 'planes'):
            from phase4_engine import wall_setup
            wall_setup(src)
        if args.phase4 == 'planes':
            from phase4_engine import plane_setup
            plane_setup(src)
        if args.e1m1 and args.accelerate and args.compact_geometry:
            from guest_caches import apply as apply_guest_caches
            apply_guest_caches(src)
        if args.campaign_stability:
            sys.path[:0]=[str(HERE/'phase14'),str(HERE/'phase15')]
            from division_patch import apply_exact
            from visplane_patch import apply_pool
            apply_exact(src)
            apply_pool(src, stress=args.visplane_stress)
            if args.accelerate:
                from column_bounds import patch as bound_columns
                bound_columns(src)
        if args.profile:
            from profile_engine import instrument
            instrument(src)
        flags=[
            '-target','mipsel-freestanding-none','-mcpu=mips1+soft_float+noabicalls',
            '-mabi=32','-msoft-float','-mno-abicalls','-G0','-fno-pic','-fno-pie',
            '-ffreestanding','-fno-stack-protector','-mno-check-zero-division','-fno-strict-aliasing',
            '-fwrapv','-fno-jump-tables','-mllvm','-disable-mips-delay-filler','-O2','-Wno-everything',
            '-ffunction-sections','-fdata-sections','-I',str(sdk),'-I',str(src),
            '-DNORMALUNIX','-DLINUX',f'-DWAD_BYTES={len(wad)}',
            f'-ffile-prefix-map={src.as_posix()}=engine',
            f'-ffile-prefix-map={n32.as_posix()}=n32',
            f'-ffile-prefix-map={ROOT.as_posix()}=source',
        ]
        if args.rev4:
            flags.append('-DPTS_FIXED_TICS=1')
        if args.campaign_stability:
            flags.extend(['-DPTS_REQUEST_ZONE_STATS=1','-DPTS_STACK_GUARD=1'])
        if args.stack_kib:
            flags.append(f'-DPTS_STACK_BYTES={args.stack_kib * 1024}')
        if args.wide_display:
            flags.append('-DPTS_WIDE_DISPLAY=1')
        if args.phase4:
            flags.append('-DPTS_FRESH_PICTURES=1')
        skip={'wasmdoom.c','i_system.c','m_fixed.c','wd_save.c'}
        sources=[sdk/'crt0.S',HERE/'platform.c',n32/'fixed.c']
        if args.e1m1:
            flags.append('-DPTS_OPTICAL_WAD=1')
            sources.append(HERE/'e1m1_reader.c')
            episode=int(args.map[1]) if args.map.startswith('E') else 0
            number=int(args.map[3] if episode else args.map[3:])
            flags.extend([f'-DPTS_START_EPISODE={episode}', f'-DPTS_START_MAP={number}'])
            flags.append(f'-DPTS_LEVEL_SKY="{sky}"')
            flags.append(f'-DE1_CACHE_PAGES={args.cache_pages}')
            if args.bake:
                flags.extend(['-DPTS_BAKED_SPRITES=1', f'-DPTS_WAD_LBA={wad_lba}'])
            if baked:
                flags.extend([f'-DPTS_BAKED_BYTES={len(baked)}',
                              '-DPTS_BAKED_PAGES='+','.join(map(str,baked_pages))])
                if args.bake_gameplay_only:
                    flags.append('-DPTS_BAKED_RAW=1')
            if null_frames:
                flags.append('-DPTS_NULL_ACTIONS='+','.join(map(str,null_frames)))
            if args.warm_trace:
                flags.extend([f'-DPTS_WARM_BYTES={warm_sectors*2048}',
                              '-DPTS_WARM_PAGES='+','.join(map(str,sorted(warm_pages)))])
        if not args.e1m1:
            flags.append('-DPTS_LEVEL_SKY="SKY1"')
        if args.e1m1_sound:
            flags.extend([f'-DPTS_SOUND_LBA={sample_lba}', f'-DPTS_SOUND_BYTES={len(bank)-2048}',
                          f'-DPTS_SOUND_RATE={RATE}'])
            skip.add('i_sound.c')
            sources.append(HERE/'e1m1_sound.c')
        sources.extend(f for f in sorted(src.glob('*.c')) if f.name not in skip)
        def compile_one(source):
            obj=scratch/(source.stem+'.o')
            options=['-include',src/'wd_libc.h'] if source.suffix=='.c' else []
            if args.schedule_delays and source.suffix == '.c':
                from schedule_mips import schedule_branch_slots
                assembly=obj.with_suffix('.s')
                proc=subprocess.run([args.zig,'cc',*flags,*options,'-g0','-S',source,'-o',assembly],
                                    cwd=scratch,text=True,capture_output=True)
                if proc.returncode:
                    raise ValueError(str(source)+'\n'+proc.stderr)
                scheduled,_=schedule_branch_slots(assembly.read_text(encoding='utf-8'))
                assembly.write_text(scheduled,encoding='utf-8')
                source,options=assembly,[]
            proc=subprocess.run([args.zig,'cc',*flags,*options,'-c',source,'-o',obj],
                                cwd=scratch,text=True,capture_output=True)
            if proc.returncode:
                raise ValueError(str(source)+'\n'+proc.stderr)
            return obj
        with ThreadPoolExecutor(max_workers=args.jobs) as pool:
            objects=list(pool.map(compile_one,sources))
        elf=scratch/'relay.elf'
        subprocess.run([args.zig,'ld.lld','-m','elf32ltsmip','-T',sdk/('r3000-ram.ld' if args.rev4 else 'r3000.ld'),'--gc-sections',
                        *objects,'-o',elf],cwd=scratch,check=True)
        elf_bytes=elf.read_bytes()
        boot,instructions=pack_cartridge(elf_bytes,resident=args.rev4)
        if args.e1m1_music:
            from level import lumps
            resources=dict(lumps(iwad))
            if overlay:
                resources.update(lumps(overlay))
            default_score=args.map if episode else DOOM2_SCORES[number-1]
            if episode==4 and 'D_'+args.map not in resources:
                default_score=EPISODE4_SCORES[number-1]
            score_lump=args.score or 'D_'+default_score
            bank_path=scratch/'genmidi.bin'
            song_path=scratch/'level.score'
            bank_path.write_bytes(resources['GENMIDI'])
            song_path.write_bytes(resources[score_lump])
            tools_dir=args.music_tools or n32.parent/'iwad'
            render=['node',HERE/'render-score.cjs',tools_dir,bank_path,song_path]
            pcm=n32.parents[1]/'public-build/field-station-32/machine/pcm.js'
            tracks.append(subprocess.check_output(render))
            if args.music_mod:
                from private_music import render_music_override
                try:
                    recording=render_music_override(args.music_mod,args.music_mod_score or score_lump)
                    if recording is None:
                        raise ValueError(f'{score_lump} has no supported recording in {args.music_mod.name}')
                except ValueError as error:
                    if not args.fallback_music:
                        raise
                    print(f'Using original score: {error}',file=sys.stderr,flush=True)
                else:
                    tracks.append(recording)
            if args.sampled_music and len(tracks)==1 and pcm.is_file():
                sampled=subprocess.run([*render,pcm],stdout=subprocess.PIPE)
                if sampled.returncode==0:
                    tracks.append(sampled.stdout)
            if args.buffered_cd_audio and len(tracks)>1:
                tracks.reverse()
            if args.full_freedoom_scores:
                title_name='D_INTRO' if episode else 'D_DM2TTL'
                scores=[(name, raw) for name,raw in sorted(resources.items())
                        if name.startswith('D_') and raw.startswith((b'MThd',b'MUS\x1a'))
                        and name not in (score_lump,title_name)]
                for name,raw in scores:
                    song_path.write_bytes(raw)
                    tracks.append(subprocess.check_output(render))
                args.out.mkdir(parents=True,exist_ok=True)
                track_names=[score_lump,*(name for name,_ in scores),title_name]
                (args.out/'CD-TRACKS.json').write_text(json.dumps(
                    {index:name for index,name in enumerate(track_names,2)},indent=2)+'\n')
            if args.title_music:
                title_score='D_INTRO' if episode else 'D_DM2TTL'
                title_track=None
                if args.title_music_mod:
                    from private_music import render_music_override
                    try:
                        title_track=render_music_override(args.title_music_mod,args.title_music_mod_score or title_score)
                    except ValueError as error:
                        print(f'Using original title score: {error}',file=sys.stderr,flush=True)
                if not title_track:
                    song_path.write_bytes(resources[title_score])
                    if args.sampled_music and pcm.is_file():
                        title_render=subprocess.run([*render,pcm],stdout=subprocess.PIPE)
                        if title_render.returncode==0:
                            title_track=title_render.stdout
                    if not title_track:
                        title_track=subprocess.check_output(render)
                tracks.append(title_track)
    args.out.mkdir(parents=True,exist_ok=True)
    if os.environ.get('PTS_STABILITY_SYMBOLS') == '1':
        (args.out/'relay.elf').write_bytes(elf_bytes)
    if args.rev4:
        from timing import rev4_supervisor_rom
        host = rev4_supervisor_rom()
    else:
        host = supervisor_rom()
    for title,data,ident in discs:
        disc_set=0x45314D31 if args.e1m1 else 0x52454C59
        image=pack_disc(title,ident,boot,host,data,data_lba=256,audio_tracks=tracks,disc_set=disc_set,
                        resident_boot=args.rev4,buffered_audio=args.buffered_cd_audio,
                        title_track=len(tracks)+1 if args.title_music else 0)
        (args.out/(title+'.ptscd')).write_bytes(image)
    print(f'{instructions} MIPS I instruction words, {len(boot)} boot bytes',flush=True)

if __name__=='__main__':
    vendor=HERE/'vendor'
    n32=vendor/'n32-doom/n32'
    iwad=vendor/'freedoom/freedoom1.wad'
    bundled=Path(os.environ.get('TEMP','.'))/'pts-zig-0.13.0/zig-windows-x86_64-0.13.0/zig.exe'
    zig_default=str(bundled) if bundled.is_file() else 'zig'
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--n32',type=Path,default=n32)
    parser.add_argument('--iwad',type=Path,default=iwad)
    parser.add_argument('--zig',default=os.environ.get('ZIG',zig_default))
    parser.add_argument('--rev4',action='store_true')
    parser.add_argument('--accelerate',action='store_true')
    parser.add_argument('--e1m1',action='store_true',help='Load the supplied Freedoom E1M1 assets through the Rev 4 optical cache')
    parser.add_argument('--e1m1-sound',action='store_true',help='Add PCM effects to the E1M1 disc')
    parser.add_argument('--e1m1-music',action='store_true',help='Record the E1M1 score as a CD audio track')
    parser.add_argument('--music-tools',type=Path,help='Directory containing the N32 MIDI converter and music WASM')
    parser.add_argument('--map',default='E1M1',type=str.upper,help='Single map to pack from the source WAD')
    parser.add_argument('--pwad',type=Path,help='Optional classic-format map/resource overlay')
    parser.add_argument('--title',help='Disc title and output filename stem')
    parser.add_argument('--score',type=str.upper,help='Select a score lump explicitly')
    parser.add_argument('--title-music',action='store_true',help='Append an attract-screen CD audio track')
    parser.add_argument('--title-music-mod',type=Path,help='Recorded replacement source for the title theme')
    parser.add_argument('--title-music-mod-score',type=str.upper,help='Named title recording for a reused stock theme')
    parser.add_argument('--full-freedoom-scores',action='store_true')
    parser.add_argument('--sampled-music',action='store_true',help='Render a CD arrangement with the N32 instrument bank when no recording is supplied')
    parser.add_argument('--music-mod',type=Path,help='Add a second CD track from a local recorded-music WAD')
    parser.add_argument('--music-mod-score',type=str.upper,help='Use a named recording for a stock score reused under another lump name')
    parser.add_argument('--fallback-music',action='store_true',help='Use the original score if the optional recording cannot play')
    parser.add_argument('--buffered-cd-audio',action='store_true',help='Use drive audio read-ahead and default to the arranged recording when present')
    parser.add_argument('--effects-mod',type=Path,help='Override PCM effects using a local sound WAD')
    parser.add_argument('--cache-pages',type=int,choices=range(2,9),default=4,help='32 KiB optical cache slots')
    parser.add_argument('--compact-geometry',action='store_true',help='Use native packed map structures to save RAM')
    parser.add_argument('--warm-trace',type=Path,action='append',help='Preload compressed optical pages from a measured route')
    parser.add_argument('--warm-budget',type=int,choices=range(1,513),metavar='KiB',default=320)
    parser.add_argument('--stack-kib','--trial-stack-kib',type=int,choices=range(16,65))
    parser.add_argument('--boot-headers',action='store_true',help='Trial baked sprite and texture column metadata')
    parser.add_argument('--bake',action='store_true',help='Use a precomputed sprite header table')
    parser.add_argument('--bake-trace',type=Path,action='append',help='Bake the probe’s boot and gameplay pages into one resident extent')
    parser.add_argument('--bake-layout',action='store_true',help='Place accessed WAD lumps together before selecting resident pages')
    parser.add_argument('--bake-gameplay-only',action='store_true',help='Keep gameplay reads resident and order setup-only lumps for optical loading')
    parser.add_argument('--bake-extra-page',type=int,action='append',default=[],help='Add a virtual page observed in the reordered layout')
    parser.add_argument('--bake-budget',type=int,default=512,metavar='KiB')
    parser.add_argument('--profile',action='store_true')
    parser.add_argument('--schedule-delays',action='store_true',
                        help='Run the N32 automatic MIPS delay-slot scheduler')
    parser.add_argument('--wide-display',action='store_true',
                        help='Select Contract v1 320-column display mode at boot')
    parser.add_argument('--campaign-stability',action='store_true')
    parser.add_argument('--visplane-stress',action='store_true')
    parser.add_argument('--phase4',choices=('schedule','walls','planes'))
    parser.add_argument('--out',type=Path,default=HERE)
    parser.add_argument('--jobs',type=int,default=6)
    args=parser.parse_args()
    if args.wide_display and not args.rev4:
        parser.error('--wide-display requires --rev4')
    if args.full_freedoom_scores and not (
            args.e1m1_music and args.title_music and not
            (args.pwad or args.sampled_music or args.music_mod or args.title_music_mod)):
        parser.error('Full scores require title and level CD audio from one unmodified IWAD')
    if args.boot_headers and not args.e1m1:
        parser.error('--boot-headers requires the optical WAD reader')
    if args.visplane_stress and not args.campaign_stability:
        parser.error('--visplane-stress requires --campaign-stability')
    if args.phase4 and not (args.bake_gameplay_only and args.accelerate):
        parser.error('--phase4 requires accelerated resident-pack gameplay')
    if args.title_music and not args.e1m1_music:
        parser.error('--title-music requires --e1m1-music')
    if args.e1m1 and not args.rev4:
        parser.error('--e1m1 requires --rev4')
    if args.e1m1_sound and not args.e1m1:
        parser.error('--e1m1-sound requires --e1m1')
    if args.e1m1_music and not args.e1m1_sound:
        parser.error('--e1m1-music requires --e1m1-sound')
    if not re.fullmatch(r'E[1-4]M[1-9]|MAP(?:0[1-9]|[12][0-9]|3[012])',args.map):
        parser.error('expected a Doom E#M# or Doom II MAP## identifier')
    if args.music_mod and not args.e1m1_music:
        parser.error('--music-mod requires --e1m1-music')
    if args.music_mod_score and not args.music_mod:
        parser.error('--music-mod-score requires --music-mod')
    if args.buffered_cd_audio and not args.e1m1_music:
        parser.error('--buffered-cd-audio requires --e1m1-music')
    if args.effects_mod and not args.e1m1_sound:
        parser.error('--effects-mod requires --e1m1-sound')
    if args.bake and not args.e1m1:
        parser.error('--bake requires --e1m1')
    if args.bake_trace and (not args.bake or not args.e1m1_sound):
        parser.error('--bake-trace requires --bake and --e1m1-sound')
    if args.bake_layout and not args.bake_trace:
        parser.error('--bake-layout requires --bake-trace')
    if args.bake_gameplay_only and not args.bake_layout:
        parser.error('--bake-gameplay-only requires --bake-layout')
    if args.bake and args.warm_trace:
        parser.error('select either baked or legacy warm packs')
    build(args)
