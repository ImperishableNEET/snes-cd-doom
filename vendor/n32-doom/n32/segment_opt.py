"""Specialize Doom's wall and visplane loops for segment-invariant inputs."""

import re


def specialize_segments(src):
    path = src / "r_segs.c"
    source = path.read_text(encoding="utf-8")
    signature = "void R_RenderSegLoop(void) {"
    start = source.index(signature)
    end = source.index("\n}", start)
    loop = source[start:end]
    loop = loop.replace(signature, """
static inline __attribute__((always_inline)) void N32_RenderSeg(
    int has_mid, int has_top, int has_bottom, int masked, int textured) {""")
    for original, parameter in (("midtexture", "has_mid"), ("toptexture", "has_top"),
                                ("bottomtexture", "has_bottom"), ("maskedtexture", "masked"),
                                ("segtextured", "textured")):
        loop = loop.replace(f"if ({original})", f"if ({parameter})")
    # Masked portals need an exact texture column but no opaque lighting/scale.
    loop = loop.replace("      // calculate lighting", "    }\n    if (has_mid || has_top || has_bottom) {\n      // calculate lighting")
    for name in ("rw_distance", "rw_offset", "rw_centerangle", "markfloor", "markceiling",
                 "midtexture", "toptexture", "bottomtexture", "rw_midtexturemid",
                 "rw_toptexturemid", "rw_bottomtexturemid"):
        loop = re.sub(rf'\b{name}\b', "local_" + name, loop)
        pos = loop.index("  angle_t angle;")
        loop = loop[:pos] + f"  const int local_{name} = {name};\n" + loop[pos:]
    loop += """
}

void R_RenderSegLoop(void) {
  if (midtexture)
    N32_RenderSeg(1, 0, 0, 0, 1);
  else if (!toptexture && !bottomtexture)
    N32_RenderSeg(0, 0, 0, maskedtexture, segtextured);
  else if (!bottomtexture)
    N32_RenderSeg(0, 1, 0, maskedtexture, 1);
  else if (!toptexture)
    N32_RenderSeg(0, 0, 1, maskedtexture, 1);
  else
    N32_RenderSeg(0, 1, 1, maskedtexture, 1);"""
    path.write_text(source[:start] + loop + source[end:], encoding="utf-8")


def specialize_plane_edges(src):
    path = src / "r_plane.c"
    source = path.read_text(encoding="utf-8")
    start = source.index("    for (x = pl->minx; x <= stop; x++)")
    end = source.index("\n    }", start) + len("\n    }")
    # A visplane can cover many columns with identical top/bottom bounds.
    # Only an edge transition opens or closes any horizontal span.
    source = source[:start] + """
    int oldtop = 255, oldbottom = 0;
    for (x = pl->minx; x <= stop; ++x) {
      int top = pl->top[x];
      int bottom = top == 255 ? 0 : pl->bottom[x];
      if (top != oldtop || bottom != oldbottom) {
        R_MakeSpans(x, oldtop, oldbottom, top, bottom);
        oldtop = top;
        oldbottom = bottom;
      }
    }""" + source[end:]
    path.write_text(source, encoding="utf-8")
