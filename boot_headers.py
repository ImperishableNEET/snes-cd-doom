"""Bake Doom's sprite headers and wall-column lookup metadata for a trial disc."""
import struct

from e1m1_pack import encode_wad, from_name8, wad_records
from raster import edit


def bake_columns(wad):
    records = wad_records(wad, b"IWAD")
    resources = {name: (index, data) for index, (name, data) in enumerate(records)}
    pnames = resources["PNAMES"][1]
    names = [from_name8(pnames[i:i+8]) for i in range(4, len(pnames), 8)]
    table = bytearray()
    for key in ("TEXTURE1", "TEXTURE2"):
        if key not in resources:
            continue
        raw = resources[key][1]
        count, = struct.unpack_from("<I", raw)
        for at in struct.unpack_from(f"<{count}I", raw, 4):
            width, height = struct.unpack_from("<hh", raw, at + 12)
            patch_count, = struct.unpack_from("<H", raw, at + 20)
            columns = [[] for _ in range(width)]
            for i in range(patch_count):
                x, _, patch_id = struct.unpack_from("<hhH", raw, at + 22 + 10*i)
                index, patch = resources[names[patch_id]]
                patch_width, = struct.unpack_from("<h", patch)
                for col in range(max(0, x), min(width, x + patch_width)):
                    offset, = struct.unpack_from("<I", patch, 8 + 4*(col-x))
                    columns[col].append((index, (offset+3) & 65535))
            if any(not col for col in columns):
                table.extend(struct.pack("<I", 0xffffffff))
                continue
            size = 0
            entries = bytearray()
            for col in columns:
                if len(col) == 1:
                    entries.extend(struct.pack("<hH", *col[0]))
                else:
                    if size + height > 65536:
                        raise ValueError("Texture composite exceeds the original 64 KiB limit")
                    entries.extend(struct.pack("<hH", -1, size))
                    size += height
            table.extend(struct.pack("<I", size))
            table.extend(entries)
    return encode_wad([*records, ("PTSCOLS", bytes(table))])


def use_baked_columns(path):
    edit(path, """  // Precalculate whatever possible.
  for (i = 0; i < numtextures; i++) {
    R_GenerateLookup(i);
  }""", """  const int column_lump = W_GetNumForName("PTSCOLS");
  const unsigned column_bytes = W_LumpLength(column_lump);
  const byte *column_data = W_CacheLumpNum(column_lump, PU_STATIC);
  unsigned cursor = 0;
  for (i = 0; i < numtextures; i++) {
    if (column_bytes - cursor < 4) I_Error("Truncated baked texture columns");
    unsigned size;
    memcpy(&size, column_data + cursor, 4);
    cursor += 4;
    if (size == 0xffffffffu) {
      R_GenerateLookup(i);
      continue;
    }
    const unsigned width_bytes = textures[i]->width * 2;
    if (column_bytes - cursor < 2 * width_bytes) I_Error("Truncated baked texture entries");
    texturecomposite[i] = 0;
    texturecompositesize[i] = size;
    for (unsigned x = 0; x < width_bytes / 2; ++x) {
      memcpy(texturecolumnlump[i] + x, column_data + cursor, 2);
      memcpy(texturecolumnofs[i] + x, column_data + cursor + 2, 2);
      cursor += 4;
    }
  }
  if (cursor != column_bytes) I_Error("Trailing baked texture columns");
  Z_Free((void *)column_data);""")
