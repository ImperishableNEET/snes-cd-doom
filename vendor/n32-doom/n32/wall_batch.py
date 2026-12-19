"""Build a column-major texture bank for the stock rasterizer."""
from pathlib import Path
import struct


def bake_walls(wad, scratch):
    count, directory = struct.unpack_from('<II', wad, 4)
    lumps = {name.rstrip(b'\0').upper(): (pos, size) for pos, size, name in
             struct.iter_unpack('<II8s', wad[directory:directory + count * 16])}

    def read(name, offset, fmt):
        pos, size = lumps[name]
        if offset < 0 or offset + struct.calcsize('<' + fmt) > size:
            raise ValueError(f'Bad wall data in {name!r}')
        return struct.unpack_from('<' + fmt, wad, pos + offset)

    patches = [read(b'PNAMES', 4 + 8 * i, '8s')[0].rstrip(b'\0').upper()
               for i in range(read(b'PNAMES', 0, 'I')[0])]
    bank = bytearray()
    image_offsets = {}
    columns = []
    textures = []
    for table in (b'TEXTURE1', b'TEXTURE2'):
        if table not in lumps:
            continue
        for i in range(read(table, 0, 'I')[0]):
            entry, = read(table, 4 + 4 * i, 'I')
            width, height, num = read(table, entry + 12, 'hh4xh')
            if not (0 < width <= 4096 and 0 < height <= 4096 and num > 0):
                raise ValueError(f'Invalid wall texture {i}')
            sources = [[] for _ in range(width)]
            for j in range(num):
                x0, y0, index = read(table, entry + 22 + 10 * j, 'hhH')
                if index >= len(patches) or patches[index] not in lumps:
                    raise ValueError(f'Missing wall patch {index}')
                patch = patches[index]
                for x in range(max(x0, 0), min(width, x0 + read(patch, 0, 'h')[0])):
                    offset, = read(patch, 8 + (x - x0) * 4, 'I')
                    sources[x].append((patch, offset, y0))

            # R_GetColumn uses the largest power of two <= width. The
            # rasterizer reads 128 samples down each column, just as the
            # guest's wall column kernel does, with V increasing upwards.
            shift = width.bit_length() - 1
            image = bytearray()
            column_sources = []
            for parts in sources[:1 << shift]:
                if len(parts) == 1:
                    patch, offset, _ = parts[0]
                    read(patch, offset, 'B')
                    pos = lumps[patch][0] + offset + 3
                    column_sources.append(f'n32_wad+{pos}')
                    image.extend(wad[pos:pos + 128].ljust(128, b'\0'))
                    continue
                # Match R_DrawColumnInCache, including its source origin
                # when a post is clipped at the top of the composite.
                composite = bytearray(max(height, 128))
                for patch, offset, y0 in parts:
                    while True:
                        top, = read(patch, offset, 'B')
                        if top == 255:
                            break
                        length, = read(patch, offset + 1, 'B')
                        begin = max(y0 + top, 0)
                        end = min(y0 + top + length, height)
                        if end > begin:
                            composite[begin:end] = read(patch, offset + 3, f'{end - begin}s')[0]
                        offset += length + 4
                column_sources.append(len(image))
                image.extend(composite[:128])
            # The rasterizer needs each image contiguous, but multiple texture
            # definitions can share the same byte-for-byte image in ROM.
            image = bytes(image)
            address = image_offsets.get(image)
            if address is None:
                address = len(bank)
                image_offsets[image] = address
                bank.extend(image)
            textures.append((address, shift, len(columns)))
            for source in column_sources:
                columns.append(f'n32_wall_pixels+{address + source}'
                               if isinstance(source, int) else source)

    (scratch / 'walls.bin').write_bytes(bank)
    asm = scratch / 'wall_data.S'
    with asm.open('w', encoding='ascii') as out:
        out.write('.section .rodata.walls,"a",@progbits\n.balign 4\n'
                  'n32_wall_pixels:\n.incbin "walls.bin"\n'
                  '.globl n32_wall_bank, n32_column_table\nn32_wall_bank:\n')
        for address, shift, _ in textures:
            out.write(f'.word n32_wall_pixels+{address}, {shift}\n')
        out.write('n32_column_table:\n')
        for _, _, first in textures:
            out.write(f'.word n32_wall_ptrs+{4 * first}\n')
        out.write('n32_wall_ptrs:\n')
        for ptr in columns:
            out.write(f'.word {ptr}\n')
    return asm


def prepare_wall_batches(src, wad, scratch, fast_mask_portals=False):
    import re
    data = src / 'r_data.c'
    text = data.read_text(encoding='utf-8')
    begin = text.index('void R_DrawColumnInCache(')
    end = text.index('\n}', text.index('byte *R_GetColumn(')) + 2
    text = text[:begin] + """extern int *n32_column_table[];
byte *R_GetColumn(int tex, int col) {
  return (byte *)n32_column_table[tex][col & texturewidthmask[tex]];
}""" + text[end:]
    begin = text.index('  n32_wall_columns = Z_Malloc(')
    end = text.index('  texturewidthmask =', begin)
    text = text[:begin] + '  n32_wall_columns = n32_column_table;\n' + text[end:]
    text = re.sub(r'    n32_wall_columns\[i\] = Z_Malloc.*\n', '', text)
    begin = text.index('  // Precalculate whatever possible.')
    end = text.index('  // Create translation table', begin)
    data.write_text(text[:begin] + text[end:], encoding='utf-8')

    seg = src / 'r_segs.c'
    text = seg.read_text(encoding='utf-8')
    begin = text.index('static inline __attribute__((always_inline)) void N32_RenderSeg(')
    entry = text.index('void R_RenderSegLoop(void) {', begin)
    stop = text.index('\n}', entry)
    loop = text[begin:entry].replace('N32_RenderSeg(', 'N32_BatchSeg(')
    loop = loop.replace('if (textured)', 'if (masked)')
    loop = loop.replace('      inverse = N32_Inverse(scale);', '')
    # Preserve the original integer bounds before clipping. A projected
    # edge can vary across a run. A clipped edge must stay constant.
    for var, expr, label in (('yl', '(top_fraction + HEIGHTUNIT - 1) >> HEIGHTBITS', 'top'),
                             ('yh', 'bottom_fraction >> HEIGHTBITS', 'bottom'),
                             ('mid', 'high_fraction >> HEIGHTBITS', 'upper'),
                             ('mid', '(low_fraction + HEIGHTUNIT - 1) >> HEIGHTBITS', 'lower')):
        token = f'{var} = {expr};'
        if loop.count(token) != 1:
            raise ValueError(f'Missing wall edge: {token}')
        loop = loop.replace(token, token + f' int projected_{label} = {var};')
    for tier, lo, hi, buf in (('mid', 'yl', 'yh', 'upper'),
                              ('top', 'yl', 'mid', 'upper'),
                              ('bottom', 'mid', 'yh', 'lower')):
        call = f'N32_DrawWallTier(x, {lo}, {hi}, local_rw_{tier}texturemid,'
        start = loop.index(call)
        end = loop.index('));', start) + 3
        a = 'lower' if tier == 'bottom' else 'top'
        b = 'upper' if tier == 'top' else 'bottom'
        key = f'N32_WallKey({lo}, {hi}, projected_{a}, projected_{b}, light)'
        if tier == 'mid':
            key = f'yl <= yh ? {key} : 0'
        else:
            token = f'if (has_{tier}) {{'
            loop = loop[:start] + f'n32_{buf}[x] = {key};' + loop[end:]
            loop = loop.replace(token, token + f'\n        n32_{buf}[x] = 0;')
            continue
        loop = loop[:start] + f'n32_{buf}[x] = {key};' + loop[end:]
    end = loop.rindex('\n}')
    loop = loop[:end] + """
  if (has_mid)
    N32_WallRuns(n32_upper, local_midtexture, local_rw_midtexturemid,
                 topfrac, topstep, bottomfrac, bottomstep);
  if (has_top)
    N32_WallRuns(n32_upper, local_toptexture, local_rw_toptexturemid,
                 topfrac, topstep, pixhigh, pixhighstep);
  if (has_bottom)
    N32_WallRuns(n32_lower, local_bottomtexture, local_rw_bottomtexturemid,
                 pixlow, pixlowstep, bottomfrac, bottomstep);
""" + loop[end:]
    # A constant projected segment needs only one iteration of the exact
    # same visibility code. Expand its plane and clip writes to the span.
    flat = loop.replace('N32_BatchSeg(', 'N32_UniformSeg(')
    flat = flat.replace('for (; x < stop; x++) {', '{')
    for plane in ('ceilingplane', 'floorplane'):
        for bound in ('top', 'bottom'):
            dest = f'{plane}->{bound}'
            flat = flat.replace(f'{dest}[x] = {bound};',
                                f'memset({dest} + x, {bound}, stop - x);')
    flat = flat.replace('  if (has_mid)\n    N32_WallRuns', """
  N32_RepeatClip(ceilingclip, x, stop);
  N32_RepeatClip(floorclip, x, stop);
  if (has_mid)
    N32_WallRuns""")
    flat = flat.replace('N32_WallRuns(n32_upper,', 'N32_WallRuns(n32_upper, 1,')
    flat = flat.replace('N32_WallRuns(n32_lower,', 'N32_WallRuns(n32_lower, 1,')
    loop = loop.replace('N32_WallRuns(n32_upper,', 'N32_WallRuns(n32_upper, 0,')
    loop = loop.replace('N32_WallRuns(n32_lower,', 'N32_WallRuns(n32_lower, 0,')
    loop += flat
    dispatch = text[entry:stop].split('{', 1)[1].replace('N32_RenderSeg(', 'N32_BatchSeg(')
    if fast_mask_portals:
        dispatch = """
    if (!(midtexture | toptexture | bottomtexture | markfloor | markceiling)) {
        // An unoccluding portal changes neither clip array nor any plane.
        // A masked portal still needs the exact stock texture-column list.
        if (maskedtexture) {
            const unsigned center = rw_centerangle;
            const fixed_t distance = rw_distance, offset = rw_offset;
            short *const columns = maskedtexturecol;
            for (int x = rw_x; x < rw_stopx; ++x) {
                unsigned angle = (center + xtoviewangle[x]) >> ANGLETOFINESHIFT;
                columns[x] = (offset - FixedMul(finetangent[angle], distance)) >> FRACBITS;
            }
        }
        return;
    }
""" + dispatch
    dispatch = """
    if (!rw_scalestep && rw_stopx - rw_x >= 12 && !maskedtexture && N32_UniformClip()) {
        N32_UniformSeg(midtexture, !midtexture && toptexture,
                       !midtexture && bottomtexture, 0, 0);
        return;
    }""" + dispatch
    helpers = Path(__file__).with_name('wall_batch.inc').read_text(encoding='utf-8')
    pos = text.index('{', entry) + 1
    seg.write_text(text[:entry] + helpers + loop + text[entry:pos] +
                   '\n  if (n32_rgb_active) {' + dispatch + '\n    return;\n  }' +
                   text[pos:], encoding='utf-8')
    return bake_walls(wad, scratch)
