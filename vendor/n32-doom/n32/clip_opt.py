"""Index visible drawsegs before Doom clips its sprites."""


def index_sprite_clipping(src, finer=False):
    filename = src / "r_things.c"
    source = filename.read_text(encoding="utf-8")
    entry = "void R_DrawSprite(vissprite_t *spr) {"
    source = source.replace(entry, """\
enum { N32_CLIP_BUCKETS = 4, N32_CLIP_ALL = N32_CLIP_BUCKETS };
static drawseg_t *n32_clip_segments[N32_CLIP_BUCKETS + 1][MAXDRAWSEGS];
static unsigned n32_clip_counts[N32_CLIP_BUCKETS + 1];

static void N32_IndexSpriteClips(void) {
  memset(n32_clip_counts, 0, sizeof(n32_clip_counts));
  for (drawseg_t *seg = drawsegs; seg < ds_p; ++seg) {
    if (!(seg->silhouette || seg->maskedtexturecol))
      continue;
    n32_clip_segments[N32_CLIP_ALL][n32_clip_counts[N32_CLIP_ALL]++] = seg;
    unsigned first = seg->x1 / (SCREENWIDTH / N32_CLIP_BUCKETS);
    unsigned last = seg->x2 / (SCREENWIDTH / N32_CLIP_BUCKETS);
    for (unsigned bucket = first; bucket <= last; ++bucket)
      n32_clip_segments[bucket][n32_clip_counts[bucket]++] = seg;
  }
}

""" + entry)
    start = source.index("  for (ds = ds_p - 1; ds >= drawsegs; ds--) {", source.index(entry))
    end = source.index("      // does not cover sprite", start)
    source = source[:start] + """\
  unsigned first = spr->x1 / (SCREENWIDTH / N32_CLIP_BUCKETS);
  unsigned last = spr->x2 / (SCREENWIDTH / N32_CLIP_BUCKETS);
  unsigned bucket = first == last ? first : N32_CLIP_ALL;
  for (unsigned i = n32_clip_counts[bucket]; i != 0;) {
    ds = n32_clip_segments[bucket][--i];
    if (ds->x1 > spr->x2 || ds->x2 < spr->x1) {
""" + source[end:]
    source = source.replace("    // draw all vissprites back to front",
                            "    N32_IndexSpriteClips();\n    // draw all vissprites back to front")
    if finer:
        source = source.replace("N32_CLIP_BUCKETS = 4, N32_CLIP_ALL = N32_CLIP_BUCKETS",
                                "N32_CLIP_BUCKETS = 8, N32_CLIP_ALL = 2 * N32_CLIP_BUCKETS - 1")
        source = source.replace("[N32_CLIP_BUCKETS + 1]", "[N32_CLIP_ALL + 1]")
        source = source.replace("      n32_clip_segments[bucket][n32_clip_counts[bucket]++] = seg;", """      n32_clip_segments[bucket][n32_clip_counts[bucket]++] = seg;
    // Adjacent pairs keep boundary-crossing sprites in a small ordered list.
    unsigned pairStart = first ? first - 1 : 0;
    unsigned pairEnd = last < N32_CLIP_BUCKETS - 1 ? last : N32_CLIP_BUCKETS - 2;
    for (unsigned pair = pairStart; pair <= pairEnd; ++pair) {
      unsigned bucket = pair + N32_CLIP_BUCKETS;
      n32_clip_segments[bucket][n32_clip_counts[bucket]++] = seg;
    }""")
        source = source.replace("unsigned bucket = first == last ? first : N32_CLIP_ALL;",
                                "unsigned bucket = first == last ? first :\n"
                                "                    last == first + 1 ? first + N32_CLIP_BUCKETS : N32_CLIP_ALL;")
    filename.write_text(source, encoding="utf-8")
