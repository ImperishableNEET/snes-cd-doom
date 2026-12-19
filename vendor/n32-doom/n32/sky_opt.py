"""Interleave clipped RGB555 sky runs with opaque planes to hide FIFO waits."""


def interleave_clipped_sky(src, profile):
    plane = src / "r_plane.c"
    source = plane.read_text(encoding="utf-8")
    signature = "static void N32_DrawSky(const visplane_t *plane, unsigned inverse)"
    start = source.index(signature)
    stop = source.index("\n}", start)
    body = source[start:stop]
    body = body.replace(signature, "static int N32_DrawSky(const visplane_t *plane,\n"
                        "                       unsigned inverse, int x, int runs)")
    body = body.replace("    for (int x = plane->minx; x < end;) {",
                        "    for (; x < end && runs;) {")
    body = body.replace("        int last = plane->bottom[x];",
                        "        --runs;\n        int last = plane->bottom[x];")
    source = source[:start] + body + "\n    return x;" + source[stop:]

    marker = "        N32_DrawSky(pl, pspriteiscale >> detailshift);"
    if source.count(marker) != 1:
        raise ValueError("Interleaving requires the batched RGB sky")
    first = "    if (pl->picnum == skyflatnum) {\n      if (n32_rgb_active) {"
    start = source.index(first) + len(first)
    end = source.index("\n        continue;\n      }", start)
    source = source[:start] + source[end:]

    marks = ("N32_PROFILE_BEGIN(N32_PROFILE_SKY);", "N32_PROFILE_END();") if profile else ("", "")
    entry = "void R_DrawPlanes(void) {"
    source = source.replace(entry, f"""static void N32_SkySlice(visplane_t **cursor, int *x, int runs)
{{
  while (*cursor < lastvisplane &&
         ((*cursor)->picnum != skyflatnum || *x > (*cursor)->maxx)) {{
    ++*cursor;
    if (*cursor < lastvisplane)
      *x = (*cursor)->minx;
  }}
  if (*cursor < lastvisplane) {{
    {marks[0]}
    *x = N32_DrawSky(*cursor, pspriteiscale >> detailshift, *x, runs);
    {marks[1]}
  }}
}}

""" + entry)
    begin = "  for (pl = visplanes; pl < lastvisplane; pl++) {"
    if source.count(begin) != 1:
        raise ValueError("Cannot locate the plane draw loop")
    source = source.replace(begin, """  visplane_t *sky = visplanes;
  int sky_x = sky < lastvisplane ? sky->minx : 0;
""" + begin)
    before_flat = "    // regular flat"
    source = source.replace(before_flat, """    if (n32_rgb_active && sky < lastvisplane)
      N32_SkySlice(&sky, &sky_x, 4);

""" + before_flat)
    start = source.index(entry)
    end = source.index("\n}", start)
    source = source[:end] + """
  // The remaining clipped runs still precede the masked-sprite pass.
  if (n32_rgb_active)
    while (sky < lastvisplane)
      N32_SkySlice(&sky, &sky_x, SCREENWIDTH);
""" + source[end:]
    plane.write_text(source, encoding="utf-8")
