"""Guest CPU specializations and wider RGB555 perspective batches."""
import struct


def edit(src, name, old, new):
    path = src / name
    text = path.read_text(encoding="utf-8")
    if text.count(old) != 1:
        raise ValueError(f"Cannot locate {name} kernel: {old[:64]}")
    path.write_text(text.replace(old, new), encoding="utf-8")


def specialize_logic(src):
    # Avoid dispatch, call frames and repeated loads for resting objects.
    edit(src, "p_tick.c", "        currentthinker->function.acp1(currentthinker);", """          if (currentthinker->function.acp1 == (actionf_p1)P_MobjThinker) {
            mobj_t *mo = (mobj_t *)currentthinker;
            if (!(mo->momx | mo->momy | mo->momz | (mo->flags & MF_SKULLFLY)) &&
                mo->z == mo->floorz) {
              if (mo->tics > 1) {
                --mo->tics;
                currentthinker = currentthinker->next;
                continue;
              }
              if (mo->tics == -1 && (!(mo->flags & MF_COUNTKILL) || !respawnmonsters)) {
                currentthinker = currentthinker->next;
                continue;
              }
            }
          }
          currentthinker->function.acp1(currentthinker);""")
    # Derive the first translated frame once, then cycle without per-frame DIV.
    edit(src, "p_spec.c", """    for (i = anim->basepic; i < anim->basepic + anim->numpics; i++) {
      pic = anim->basepic + ((leveltime / anim->speed + i) % anim->numpics);
      if (anim->istexture) {
        texturetranslation[i] = pic;
      } else {
        flattranslation[i] = pic;
      }
    }""", """    int first = anim->basepic, end = first + anim->numpics;
    int *table = anim->istexture ? texturetranslation : flattranslation;
    pic = first + ((leveltime / anim->speed + first) % anim->numpics);
    for (i = first; i < end; ++i) {
      table[i] = pic;
      if (++pic == end) pic = first;
    }""")
    # Check the traversal watermark before calculating a line opening.
    edit(src, "p_enemy.c", """    P_LineOpening(check);

    if (openrange <= 0) {
      continue; // closed door
    }

    if (sides[check->sidenum[0]].sector == sec) {
      other = sides[check->sidenum[1]].sector;
    } else {
      other = sides[check->sidenum[0]].sector;
    }

    if (check->flags & ML_SOUNDBLOCK) {
      if (!soundblocks) {
        P_RecursiveSound(other, 1);
      }
    } else {
      P_RecursiveSound(other, soundblocks);
    }""", """    int next = soundblocks + !!(check->flags & ML_SOUNDBLOCK);
    if (next > 1 || check->sidenum[1] == -1) continue;
    other = check->frontsector == sec ? check->backsector : check->frontsector;
    if (other->validcount == validcount && other->soundtraversed <= next + 1)
      continue;
    fixed_t top = sec->ceilingheight < other->ceilingheight ?
                  sec->ceilingheight : other->ceilingheight;
    fixed_t bottom = sec->floorheight > other->floorheight ?
                     sec->floorheight : other->floorheight;
    if (top - bottom > 0) P_RecursiveSound(other, next);""")
    edit(src, "r_main.c", "static angle_t N32_RelativePointAngle", """
static inline unsigned N32_Slope(unsigned num, unsigned den) {
    if (den < 512) return SLOPERANGE;
    extern const unsigned n32_inverse[];
    unsigned d = den >> 8, n = num << 3;
    unsigned q;
    if (d < 262144) {
        q = ((uint64_t)n * n32_inverse[d]) >> 32;
        q += n - q * d >= d;
    } else q = n / d;
    return q > SLOPERANGE ? SLOPERANGE : q;
}
#define SlopeDiv N32_Slope
static angle_t N32_RelativePointAngle""")
    for name in ("r_plane.c", "r_segs.c", "r_things.c", "r_main.c", "p_maputl.c"):
        path = src / name
        path.write_text(path.read_text(encoding="utf-8").replace("abs(", "__builtin_abs("), encoding="utf-8")


def bake_palettes(src, wad, scratch):
    count, directory = struct.unpack_from("<II", wad, 4)
    lumps = {name.rstrip(b"\0").upper(): (pos, size) for pos, size, name in
             struct.iter_unpack("<II8s", wad[directory:directory + count * 16])}
    pal, size = lumps[b"PLAYPAL"]
    cmap, length = lumps[b"COLORMAP"]
    if length < 34 * 256 or size < 768:
        raise ValueError("Incomplete PLAYPAL or COLORMAP")
    # Copy into the usual RAM cache so the device sees the same memory port.
    shades = bytearray()
    for page in range(size // 768):
        start = pal + 768 * page
        rgb = [((r >> 3) << 10) | ((g >> 3) << 5) | (b >> 3)
               for r,g,b in struct.iter_unpack("<BBB", wad[start:start + 768])]
        for index in wad[cmap:cmap + 34 * 256]:
            shades.extend(struct.pack("<H", rgb[index]))
    (scratch / "shade_tables.bin").write_bytes(shades)
    asm = scratch / "shade_tables.S"
    asm.write_text('.section .rodata.shades,"a",@progbits\n.balign 16\n'
                   '.globl n32_palette_shades\nn32_palette_shades:\n.incbin "shade_tables.bin"\n',
                   encoding="ascii")
    edit(src, "i_video.c", "unsigned n32_palette_revision;", """unsigned n32_palette_revision;
const unsigned short *n32_rom_shades;
int n32_palette_page = -1;
extern const unsigned short n32_palette_shades[];
extern const unsigned char n32_wad[];""")
    edit(src, "i_video.c", "  ++n32_palette_revision;", f"""  ++n32_palette_revision;
  n32_rom_shades = 0;
  n32_palette_page = -1;
  for (unsigned n = 0; n < {size // 768}; ++n) {{
    const byte *p = n32_wad + {pal} + 768 * n;
    if (p[0] != palette[0] || p[1] != palette[1] || p[96] != palette[96]) continue;
    unsigned i = 0;
    while (i < 768 && p[i] == palette[i]) ++i;
    if (i == 768) {{
      n32_palette_page = n;
      n32_rom_shades = n32_palette_shades + n * 34 * 256;
      break;
    }}
  }}""")
    return asm


def specialize_sight(src):
    path = src / "p_sight.c"
    text = path.read_text(encoding="utf-8")
    begin = text.index("boolean P_CrossBSPNode(int bspnum) {")
    end = text.index("\n}", begin) + 2
    text = text[:begin] + """boolean P_CrossBSPNode(int bspnum) {
  // Keep the ordered far children on a short local stack instead of
  // building a call frame for every partition. Deep trees recurse safely.
  unsigned short pending[64];
  unsigned depth = 0;
  const fixed_t ax = strace.x, ay = strace.y, bx = t2x, by = t2y;
  for (;;) {
    while (!(bspnum & NF_SUBSECTOR)) {
      const node_t *node = nodes + bspnum;
      const fixed_t x = node->x, y = node->y, dx = node->dx, dy = node->dy;
      int a, b;
      if (!dx) {
        a = ax == x ? 0 : (ax < x ? dy > 0 : dy < 0);
        b = bx == x ? 2 : (bx < x ? dy > 0 : dy < 0);
      } else if (!dy) {
        // Preserve Doom's horizontal equality test against X.
        a = ax == y ? 0 : (ay <= y ? dx < 0 : dx > 0);
        b = bx == y ? 2 : (by <= y ? dx < 0 : dx > 0);
      } else {
        const fixed_t u = dx >> 16, v = dy >> 16;
        a = ((ay-y) >> 16) * u > ((ax-x) >> 16) * v;
        const fixed_t left = ((bx-x) >> 16) * v, right = ((by-y) >> 16) * u;
        b = left == right ? 2 : right > left;
      }
      int first = node->children[a];
      if (a != b) {
        int next = node->children[a^1];
        if (depth == 64) {
          if (!P_CrossBSPNode(first)) return false;
          first = next;
        } else pending[depth++] = next;
      }
      bspnum = first;
    }
    if (!P_CrossSubsector(bspnum == -1 ? 0 : bspnum & ~NF_SUBSECTOR)) return false;
    if (!depth) return true;
    bspnum = pending[--depth];
  }
}""" + text[end:]
    path.write_text(text, encoding="utf-8")


def bake_grille(wad, scratch, number, grilles, out):
    """Cache the most common dense middle texture on the selected map.

    Cartridge words contain two equal RGB555 pixels, or the sign bit for
    holes. The same word can be written as a halfword for single columns.
    """
    from collections import Counter
    count, directory = struct.unpack_from("<II", wad, 4)
    entries = [(name.rstrip(b"\0").upper(), pos, size) for pos, size, name in
               struct.iter_unpack("<II8s", wad[directory:directory + count * 16])]
    lumps = {name: (pos, size) for name, pos, size in entries}
    tag = (f"MAP{number:02d}" if b"MAP01" in lumps else f"E1M{number}").encode()
    sides = Counter()
    for i, (name, _, _) in enumerate(entries[:-3]):
        if name == tag and entries[i+3][0] == b"SIDEDEFS":
            _, pos, size = entries[i+3]
            for j in range(pos+20, pos+size, 30):
                key = wad[j:j+8].rstrip(b"\0").upper()
                if key in grilles:
                    sides[key] += 1
    image = bytearray()
    offsets = []
    index = -1
    if sides:
        name = sides.most_common(1)[0][0]
        index, pixels, transparent = grilles[name]
        pal, size = lumps[b"PLAYPAL"]
        cmap, _ = lumps[b"COLORMAP"]
        colors = sorted(set(pixels))
        seen = {}
        for page in range(size // 768):
            start = pal + page * 768
            rgb = [((r >> 3) << 10) | ((g >> 3) << 5) | (b >> 3)
                   for r,g,b in struct.iter_unpack("<BBB", wad[start:start+768])]
            for row in range(35):
                ink = [rgb[wad[cmap+row*256+i]] if row < 34 else rgb[i] for i in range(256)]
                ink[transparent] = 0x8000
                key = tuple(ink[p] for p in colors)
                if key not in seen:
                    seen[key] = len(image)
                    low = pixels.translate(bytes(c & 255 for c in ink))
                    high = pixels.translate(bytes(c >> 8 for c in ink))
                    plane = bytearray(4 * len(pixels))
                    plane[::4] = plane[2::4] = low
                    plane[1::4] = plane[3::4] = high
                    image.extend(plane)
                offsets.append(seen[key])
            if len(image) > 13 * 1024 * 1024:
                # Preserve the generic renderer for unusually large assets.
                image.clear()
                offsets.clear()
                index = -1
                break
    out.write('.balign 4\n.globl n32_grille_index\nn32_grille_index:\n'
              f'.word {index}\n.globl n32_grille_shades\nn32_grille_shades:\n')
    for offset in offsets:
        out.write(f'.word n32_grille_data+{offset}\n')
    (scratch / "grille.bin").write_bytes(image)
    out.write('n32_grille_data:\n.incbin "grille.bin"\n')


def specialize_planes(src):
    # Group narrow spans too. Wider batches retain coverage but can change
    # the interpolated UVs and coarse lighting on floors and ceilings.
    edit(src, "r_plane.c", "if (width >= 4 && __builtin_abs(first - centery)",
         "if (__builtin_abs(first - centery)")
    edit(src, "r_plane.c", "if (stop > first + 8)\n                stop = first + 8;",
         "if (stop > first + 32)\n                stop = first + 32;")
    edit(src, "r_plane.c", "eight adjacent screen rows.", "32 adjacent screen rows.")
    edit(src, "r_plane.c", "      R_MakeSpans(x, oldtop, oldbottom, top, bottom);", """
      if (n32_rgb_active) {
        // Close the old interval before opening the new one. Empty columns
        // use sentinel top 255, so disjoint spans take the same fast path.
        if (oldtop != 255 && (top > oldbottom || bottom < oldtop)) {
          N32_CloseRows(oldtop, oldbottom + 1, x);
        } else {
          if (oldtop < top) N32_CloseRows(oldtop, top, x);
          if (oldbottom > bottom) N32_CloseRows(bottom + 1, oldbottom + 1, x);
        }
        if (top != 255) {
          if (top > oldbottom || bottom < oldtop) {
            for (int y=top; y<=bottom; ++y) spanstart[y]=x;
          } else {
            for (int y=top; y<oldtop; ++y) spanstart[y]=x;
            for (int y=oldbottom+1; y<=bottom; ++y) spanstart[y]=x;
          }
        }
      } else R_MakeSpans(x, oldtop, oldbottom, top, bottom);""")


def fast_edges(src, fov):
    if fov:
        edit(src, "r_bsp.c", "seg_t *curline;", """extern angle_t N32_PointAngleDelta(fixed_t, fixed_t);
#define R_PointToAngle(x,y) N32_PointAngleDelta((x) - viewx, (y) - viewy)
seg_t *curline;""")
    # A portal with just a floor or ceiling edge does not need the other
    # accumulator, texture projection, wall keys, lighting or inverse scale.
    edit(src, "r_segs.c", "void R_RenderSegLoop(void) {\n  if (n32_rgb_active) {", """
void R_RenderSegLoop(void) {
  if (n32_rgb_active) {
    if (!(midtexture | toptexture | bottomtexture | maskedtexture)) {
      if (markfloor && !markceiling) {
        int frac = bottomfrac, step = bottomstep;
        int end = rw_stopx;
        visplane_t *plane = floorplane;
        for (int x = rw_x; x < end; ++x, frac += step) {
          int first = (frac >> HEIGHTBITS) + 1;
          int limit = floorclip[x];
          if (first >= limit) continue;
          floorclip[x] = first;
          if (first <= ceilingclip[x]) first = ceilingclip[x] + 1;
          if (first < limit) {
            plane->top[x] = first;
            plane->bottom[x] = limit - 1;
          }
        }
        return;
      }
      if (markceiling && !markfloor) {
        int frac = topfrac - 1, step = topstep;
        int end = rw_stopx;
        visplane_t *plane = ceilingplane;
        for (int x = rw_x; x < end; ++x, frac += step) {
          int last = frac >> HEIGHTBITS;
          int limit = ceilingclip[x];
          if (last <= limit) continue;
          ceilingclip[x] = last;
          if (last >= floorclip[x]) last = floorclip[x] - 1;
          if (last > limit) {
            plane->top[x] = limit + 1;
            plane->bottom[x] = last;
          }
        }
        return;
      }
    }""")
    edit(src, "r_main.c", "  num = FixedMul(projection, sineb) << detailshift;",
         "  num = (projection == 160 * FRACUNIT ? 160 * sineb : FixedMul(projection, sineb)) << detailshift;")
    edit(src, "r_segs.c", "  topstep = -FixedMul(rw_scalestep, worldtop);",
         """  if (markceiling || midtexture || toptexture) {
  topstep = -FixedMul(rw_scalestep, worldtop);""")
    edit(src, "r_segs.c", "  bottomstep = -FixedMul(rw_scalestep, worldbottom);", """  }
  if (markfloor || midtexture || bottomtexture) {
  bottomstep = -FixedMul(rw_scalestep, worldbottom);""")
    edit(src, "r_segs.c", "  bottomfrac = (centeryfrac >> 4) - FixedMul(worldbottom, rw_scale);",
         "  bottomfrac = (centeryfrac >> 4) - FixedMul(worldbottom, rw_scale);\n  }")
    edit(src, "r_segs.c", "    if (worldhigh < worldtop) {\n      pixhigh =",
         "    if (toptexture && worldhigh < worldtop) {\n      pixhigh =")
    edit(src, "r_segs.c", "    if (worldlow > worldbottom) {\n      pixlow =",
         "    if (bottomtexture && worldlow > worldbottom) {\n      pixlow =")
