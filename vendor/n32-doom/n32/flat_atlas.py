"""Build the immutable, COLORMAP-shaded plane textures used by the N32 renderer."""

import struct


def write_flat_atlas(wad, scratch):
    count, directory = struct.unpack_from("<II", wad, 4)
    entries = list(struct.iter_unpack("<II8s", wad[directory:directory + count * 16]))
    by_name = {name.rstrip(b"\0").upper(): i for i, (_, _, name) in enumerate(entries)}
    offset, length, _ = entries[by_name[b"COLORMAP"]]
    shades = [wad[i:i + 256] for i in range(offset, offset + length - 255, 256)]
    if not shades or offset + length > len(wad):
        raise ValueError("invalid IWAD COLORMAP")

    first, end = by_name[b"F_START"] + 1, by_name[b"F_END"]
    offsets = []
    with (scratch / "flats.bin").open("wb") as output:
        for offset, length, _ in entries[first:end]:
            if length != 4096 or offset + length > len(wad):
                offsets.append(-1)
                continue
            offsets.append(output.tell())
            flat = wad[offset:offset + length]
            # Adjacent Y samples occupy adjacent bytes in this orientation.
            transposed = b"".join(flat[x::64] for x in range(64))
            for shade in shades:
                output.write(transposed.translate(shade))
    (scratch / "engine" / "n32_flat_atlas.h").write_text(
        "extern const byte n32_flat_atlas[];\n"
        "static const int n32_flat_offsets[] = {"
        + ",".join(map(str, offsets)) + "};\n",
        encoding="utf-8",
    )


def use_flat_atlas(src):
    plane = src / "r_plane.c"
    source = plane.read_text(encoding="utf-8")
    marker = "static inline __attribute__((always_inline)) void N32_DrawPlaneSpan"
    source = source.replace(marker, '#include "n32_flat_atlas.h"\nstatic const byte *n32_flat;\n\n' + marker)
    start = source.index("  // Shift", source.index(marker))
    body = r"""
  if (n32_flat) {
    const byte *shaded = n32_flat + ((light - colormaps) << 4);
    // Prove the high six U bits stay constant throughout this span.
    // A signed step under one texel divided by the screen width prevents
    // overflow in the endpoint check. Larger steps use the general loop.
    int du = (int)xstep;
    if (du > -209715 && du < 209715 &&
        (u >> 26) == ((u + du * (count - 1)) >> 26)) {
      const byte *row = shaded + ((u >> 26) << 6);
      while (count >= 4) {
        dest[0] = row[v >> 26]; v += ystep;
        dest[1] = row[v >> 26]; v += ystep;
        dest[2] = row[v >> 26]; v += ystep;
        dest[3] = row[v >> 26]; v += ystep;
        dest += 4;
        count -= 4;
      }
      while (count-- > 0) {
        *dest++ = row[v >> 26];
        v += ystep;
      }
      return;
    }
    while (count-- > 0) {
      *dest++ = shaded[((u >> 20) & 4032) | (v >> 26)];
      u += xstep;
      v += ystep;
    }
    return;
  }
"""
    source = source[:start] + body + source[start:]
    marker = "    int lump = firstflat + flattranslation[pl->picnum];"
    source = source.replace(marker, marker + """
    int atlas_offset = n32_flat_offsets[lump - firstflat];
    n32_flat = atlas_offset < 0 ? 0 : n32_flat_atlas + atlas_offset;""")
    plane.write_text(source, encoding="utf-8")
