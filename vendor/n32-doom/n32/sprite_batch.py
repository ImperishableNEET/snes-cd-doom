"""Bake Doom sprite post endpoints and full-size weapon quads into cartridge ROM."""
from pathlib import Path
import struct


WEAPONS = set(b"PUNG PISG PISF SHTG SHTF SHT2 CHGG CHGF MISG MISF "
              b"SAWG PLSG PLSF BFGG BFGF".split())


def rectangles(lines):
    """Partition a binary mask by extending identical runs onto adjacent lines."""
    active = {}
    for y, row in enumerate(lines):
        runs = {}
        x = 0
        while x < len(row):
            if not row[x]:
                x += 1
                continue
            first = x
            while x < len(row) and row[x]:
                x += 1
            runs[first, x] = active.pop((first, x), y)
        for (a, b), start in active.items():
            yield a, start, b, y
        active = runs
    for (a, b), start in active.items():
        yield a, start, b, y + 1


def bake_patch(data, weapon):
    if len(data) < 8:
        return None
    width, height = struct.unpack_from('<hh', data)
    if not (0 < width <= 512 and 0 < height <= 255 and len(data) >= 8 + width * 4):
        return None
    weapon = weapon and width <= 128 and height <= 128
    pixels = bytearray(128 * 128) if weapon else bytearray()
    mask = [bytearray(width) for _ in range(height)] if weapon else []
    offsets, posts = bytearray(), bytearray()
    for x in range(width):
        pos, = struct.unpack_from('<I', data, 8 + x * 4)
        if pos >= len(data):
            return None
        offsets.extend(struct.pack('<I', width * 4 + len(posts)))
        if data[pos] == 255:
            posts.extend(bytes(4))
        while data[pos] != 255:
            if pos + 2 > len(data) or pos + 3 > 32767:
                return None
            top, length = data[pos:pos + 2]
            end = top + length
            next_pos = pos + length + 4
            if next_pos >= len(data) or end > height:
                return None
            # The sign bit marks continuation. The low half holds both
            # projection endpoints, eliminating a load and an addition.
            more = data[next_pos] != 255
            posts.extend(struct.pack('<BBH', top, end, (pos + 3) | (more << 15)))
            if weapon:
                for y in range(top, end):
                    if mask[y][x]:
                        return None
                    mask[y][x] = 1
                    pixels[y * 128 + x] = data[pos + 3 + y - top]
            pos = next_pos
    quads = bytearray()
    if weapon:
        rows = list(rectangles(mask))
        cols = [(y, x, b, a) for x, y, a, b in rectangles(zip(*mask))]
        for rect in min(rows, cols, key=len):
            quads.extend(bytes(rect))
    return offsets + posts, pixels, quads


def bake_sprites(wad, scratch):
    count, directory = struct.unpack_from('<II', wad, 4)
    lumps = [(pos, size, name.rstrip(b'\0').upper()) for pos, size, name in
             struct.iter_unpack('<II8s', wad[directory:directory + count * 16])]
    markers = {name: i for i, (_, _, name) in enumerate(lumps)}
    bank = bytearray()
    asm = scratch / 'sprite_data.S'
    with asm.open('w', encoding='ascii') as out:
        out.write('.section .rodata.sprites,"a",@progbits\n.balign 4\n'
                  '.globl n32_sprite_bank\nn32_sprite_bank:\n')
        for pos, size, name in lumps[markers[b'S_START'] + 1:markers[b'S_END']]:
            entry = bake_patch(wad[pos:pos + size], name[:4] in WEAPONS)
            if entry is None:
                out.write('.word 0,0,0,0\n')
                continue
            table, pixels, quads = entry
            out.write(f'.word n32_sprite_data+{len(bank)}, {len(quads) // 4}, ')
            bank.extend(table)
            out.write(f'n32_sprite_data+{len(bank)}, ')
            bank.extend(pixels)
            out.write(f'n32_sprite_data+{len(bank)}\n')
            bank.extend(quads)
        out.write('n32_sprite_data:\n.incbin "sprites.bin"\n')
    (scratch / 'sprites.bin').write_bytes(bank)
    return asm


def prepare_sprite_batches(src, wad, scratch):
    things = src / 'r_things.c'
    text = things.read_text(encoding='utf-8')
    helper = Path(__file__).with_name('sprite_batch.inc').read_text(encoding='utf-8')
    entry = 'static void N32_DrawRegularSprite('
    marker = '  const int can_batch = clut && inverse < FRACUNIT;'
    if text.count(entry) != 1 or text.count(marker) != 1:
        raise ValueError('sprite batches require fast raster sprite hooks')
    opacity = 'n32_sprite_opacity' if 'static unsigned n32_sprite_opacity' in text else '255'
    text = text.replace(entry, helper + '\n' + entry)
    text = text.replace(marker, f"""  if (clut && inverse >= FRACUNIT && vis->x2 >= vis->x1) {{
    const struct n32_sprite_image *image = n32_sprite_bank + vis->patch;
    if (image->count && scale == FRACUNIT && vis->xiscale == FRACUNIT &&
        ceiling == negonearray && floor == screenheightarray) {{
      N32_WeaponQuads(vis, image, top, clut);
      return;
    }}
    if (image->columns) {{
      N32_SpriteColumns(vis, image->columns, patch, top, clut, inverse, {opacity});
      return;
    }}
  }}
""" + marker)
    things.write_text(defer_sprite_clips(text), encoding='utf-8')
    return bake_sprites(wad, scratch)


def defer_sprite_clips(text):
    """Reuse full drawseg clip arrays. Materialize only fragmented silhouettes."""
    start = text.index('void R_DrawSprite(vissprite_t *spr) {')
    init = text.index('  for (x = spr->x1;', start)
    end = text.index('  // Scan drawsegs', init)
    text = text[:init] + """  short *bottom = 0, *upper = 0;

""" + text[end:]
    begin = text.index('    if (silhouette == 1)', init)
    end = text.index('  mceilingclip = cliptop;', begin) + len('  mceilingclip = cliptop;')

    def merge(side, bit, field, buf):
        return f"""    if ((silhouette & {bit}) && (!{side} || {side} == {buf})) {{
      if (!{side} && r1 == spr->x1 && r2 == spr->x2) {{
        {side} = ds->{field};
      }} else {{
        if (!{side}) {{
          {side} = {buf};
          for (x = spr->x1; x <= spr->x2; ++x)
            {buf}[x] = -2;
        }}
        for (x = r1; x <= r2; ++x)
          if ({buf}[x] == -2)
            {buf}[x] = ds->{field}[x];
      }}
    }}
"""

    return (text[:begin] + merge('bottom', 'SIL_BOTTOM', 'sprbottomclip', 'clipbot')
            + merge('upper', 'SIL_TOP', 'sprtopclip', 'cliptop') + """  }

  if (bottom == clipbot)
    for (x = spr->x1; x <= spr->x2; ++x)
      if (clipbot[x] == -2)
        clipbot[x] = viewheight;
  if (upper == cliptop)
    for (x = spr->x1; x <= spr->x2; ++x)
      if (cliptop[x] == -2)
        cliptop[x] = -1;
  mfloorclip = bottom ? bottom : screenheightarray;
  mceilingclip = upper ? upper : negonearray;""" + text[end:])
