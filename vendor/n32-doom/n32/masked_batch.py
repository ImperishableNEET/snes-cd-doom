"""Specialize the normal masked-wall pass for single-patch textures."""
from pathlib import Path
import struct

from sprite_batch import bake_patch


def bake_dense_mask(data, table):
    width, height = struct.unpack_from('<hh', data)
    if height > 128 or len(table) < width * 9 * 4:
        return None
    posts = table[width * 4:]
    used = set()
    for begin, end, offset in struct.iter_unpack('<BBH', posts):
        source = offset & 32767
        used.update(data[source:source + end - begin])
    transparent = next((pen for pen in range(256) if pen not in used), None)
    if transparent is None:
        return None
    pixels = bytearray([transparent]) * (128 * width)
    for column, (offset,) in enumerate(struct.iter_unpack('<I', table[:width * 4])):
        while True:
            begin, end, source = struct.unpack_from('<BBH', table, offset)
            pos = 128 * column
            start = source & 32767
            pixels[pos + begin:pos + end] = data[start:start + end - begin]
            if not source & 32768:
                break
            offset += 4
    return pixels, height | (transparent << 8)


def bake_lit_mask(pixels, transparent, shades):
    plane_size = 2 * len(pixels)
    image = bytearray(plane_size * len(shades))
    for row, shade in enumerate(shades):
        start = row * plane_size
        low = bytes(color & 255 for color in shade)
        high = bytes((0x80 if pen == transparent else color >> 8)
                     for pen, color in enumerate(shade))
        image[start:start + plane_size:2] = pixels.translate(low)
        image[start + 1:start + plane_size:2] = pixels.translate(high)
    return image


def bake_masks(wad, scratch, dense_masks=False, lit_masks=False, grille_map=None):
    count, directory = struct.unpack_from('<II', wad, 4)
    lumps = {name.rstrip(b'\0').upper(): (pos, size) for pos, size, name in
             struct.iter_unpack('<II8s', wad[directory:directory + count * 16])}

    def read(name, offset, fmt):
        pos, size = lumps[name]
        if offset < 0 or offset + struct.calcsize('<' + fmt) > size:
            raise ValueError(f'Invalid texture metadata in {name!r}')
        return struct.unpack_from('<' + fmt, wad, pos + offset)

    names = [read(b'PNAMES', 4 + 8 * i, '8s')[0].rstrip(b'\0').upper()
             for i in range(read(b'PNAMES', 0, 'I')[0])]
    shades = []
    if lit_masks:
        base = read(b'PLAYPAL', 0, '768s')[0]
        colors = [((r >> 3) << 10) | ((g >> 3) << 5) | (b >> 3)
                  for r, g, b in struct.iter_unpack('<BBB', base)]
        for row in range(34):
            shades.append([colors[pen] for pen in read(b'COLORMAP', row * 256, '256s')[0]])
        shades.append(colors)
    bank = bytearray()
    locations = {}
    grilles = {}
    texture_index = -1
    asm = scratch / 'masked_data.S'
    with asm.open('w', encoding='ascii') as out:
        out.write('.section .rodata.masks,"a",@progbits\n.balign 4\n'
                  '.globl n32_masked_bank\n')
        if lit_masks:
            out.write('.globl n32_lit_mask_palette\nn32_lit_mask_palette:\n'
                      f'.word n32_wad+{lumps[b"PLAYPAL"][0]}\n')
        out.write('n32_masked_bank:\n')
        for name in (b'TEXTURE1', b'TEXTURE2'):
            if name not in lumps:
                continue
            for i in range(read(name, 0, 'I')[0]):
                texture_index += 1
                entry, = read(name, 4 + 4 * i, 'I')
                width, count = read(name, entry + 12, 'h6xh')
                if count == 1 and width > 0:
                    x0, _, index = read(name, entry + 22, 'hhH')
                    patch = names[index]
                    # R_GetColumn returns the original post data, ignoring
                    # Y origin for a column backed by a single patch.
                    if x0 == 0 and patch in lumps and read(patch, 0, 'h')[0] >= width:
                        pos, size = lumps[patch]
                        if pos not in locations:
                            baked = bake_patch(wad[pos:pos + size], False)
                            if baked:
                                address = len(bank)
                                bank.extend(baked[0])
                                dense_image = bake_dense_mask(wad[pos:pos + size], baked[0]) if dense_masks else None
                                dense = ', 0, 0' if dense_masks else ''
                                lit = ', 0' if lit_masks else ''
                                if dense_image:
                                    pixels, format_word = dense_image
                                    if grille_map:
                                        texture_name = read(name, entry, '8s')[0].rstrip(b'\0').upper()
                                        grilles[texture_name] = texture_index, pixels, (format_word >> 8) & 255
                                    if lit_masks:
                                        format_word |= (len(pixels) // 128) << 16
                                    dense = f', n32_masks+{len(bank)}, {format_word}'
                                    bank.extend(pixels)
                                    if lit_masks:
                                        lit = f', n32_masks+{len(bank)}'
                                        bank.extend(bake_lit_mask(pixels, (format_word >> 8) & 255, shades))
                                locations[pos] = address, dense, lit
                        if pos in locations:
                            mask = (1 << (width.bit_length() - 1)) - 1
                            address, dense, lit = locations[pos]
                            out.write(f'.word n32_masks+{address}, n32_wad+{pos}, {mask}{dense}{lit}\n')
                            continue
                out.write('.word 0,0,0' + ',0,0' * dense_masks + ',0' * lit_masks + '\n')
        out.write('n32_masks:\n.incbin "masks.bin"\n')
        if grille_map:
            from hot_loops import bake_grille
            bake_grille(wad, scratch, grille_map, grilles, out)
    (scratch / 'masks.bin').write_bytes(bank)
    return asm


def prepare_masked_batches(src, wad, scratch, dense_masks=False, lit_masks=False,
                           paired_masks=False, close_masks=False, grille_map=None):
    seg = src / 'r_segs.c'
    text = seg.read_text(encoding='utf-8')
    include = '#include "n32_raster.h"'
    marker = 'void R_RenderMaskedSegRange(drawseg_t *ds, int x1, int x2) {'
    loop = '  // draw the columns\n  for (dc_x = x1; dc_x <= x2; dc_x++) {'
    if any(text.count(token) != 1 for token in (include, marker, loop)):
        raise ValueError('Masked wall batches require stock raster hooks')
    helper = Path(__file__).with_name('masked_batch.inc').read_text(encoding='utf-8')
    if dense_masks:
        helper = '#define N32_DENSE_MASKS\n' + helper
    if lit_masks:
        helper = '#define N32_LIT_DENSE_MASKS\n' + helper
    if paired_masks:
        helper = '#define N32_PAIRED_DENSE_MASKS\n' + helper
    if close_masks:
        helper = '#define N32_CLOSE_DENSE_MASKS\n' + helper
    if grille_map:
        helper = '#define N32_GRILLE_PALETTES\n' + helper
    text = text.replace(include, '').replace(marker, include + '\n' + helper + '\n' + marker)
    text = text.replace(loop, """  if (n32_rgb_active && colfunc == R_DrawColumn && n32_masked_bank[texnum].table) {
    N32_MaskedRange(n32_masked_bank + texnum, x1, x2);
    return;
  }
""" + loop)
    text = text.replace(marker, marker + """
  // A nearer sprite may already have submitted this entire range.
  while (x1 <= x2 && ds->maskedtexturecol[x1] == MAXSHORT)
    ++x1;
  if (x1 > x2)
    return;
  while (ds->maskedtexturecol[x2] == MAXSHORT)
    --x2;""")
    seg.write_text(text, encoding='utf-8')
    return bake_masks(wad, scratch, dense_masks, lit_masks, grille_map)
