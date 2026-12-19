"""Keep vanilla planes at their original cost and allocate overflow on demand."""
import os

from raster import edit


POOL = """enum { BASE_VISPLANES = 128, MAXVISPLANES = 256, VISPLANE_PAGE = 4 };
static visplane_t visplanes[BASE_VISPLANES];
static visplane_t *overflow[(MAXVISPLANES - BASE_VISPLANES) / VISPLANE_PAGE];
static visplane_t *plane_order[MAXVISPLANES];
static unsigned plane_count;

static visplane_t *R_AllocPlane(void) {
  const unsigned index = plane_count;
  visplane_t *plane;
  if (index < BASE_VISPLANES) {
    plane = &visplanes[index];
  } else {
    if (index >= MAXVISPLANES) I_Error("Too many visible floor and ceiling regions");
    const unsigned page = (index - BASE_VISPLANES) / VISPLANE_PAGE;
    if (!overflow[page]) {
      const unsigned bytes = VISPLANE_PAGE * sizeof(*plane);
      // Level cleanup frees the block and clears its owner. Drawseg and
      // plane lookup pointers stay stable for the rest of this level.
      // Use the zone allocator so purgeable cache blocks can be reclaimed.
      Z_Malloc(bytes, PU_LEVEL, (void **)&overflow[page]);
      memset(overflow[page], 0, bytes);
    }
    plane = &overflow[page][(index - BASE_VISPLANES) % VISPLANE_PAGE];
  }
  plane_order[plane_count++] = plane;
  return plane;
}"""

PROBE = """
unsigned pts_visplane_probe_result;
static void PTS_StressVisplanes(void) {
  if (pts_visplane_probe_result) return;
  const int pic = skyflatnum + 1;
  visplane_t *base = NULL;
  for (int i = 0; i < BASE_VISPLANES; ++i) {
    base = R_FindPlane(i, pic, 0);
    if (base != &visplanes[i] || base->height != i) I_Error("Visplane probe: base");
  }
  base->minx = base->maxx = 0;
  base->top[0] = 2;
  visplane_t *split = R_CheckPlane(base, 0, 0);
  if (split == base || split != plane_order[128] ||
      split->height != base->height || split->top[0] != 255 ||
      R_FindPlane(base->height, pic, 0) != base) I_Error("Visplane probe: split");
  for (int i = 129; i < 160; ++i) {
    visplane_t *next = R_FindPlane(i, pic, 0);
    if (next != plane_order[i] || next->height != i) I_Error("Visplane probe: overflow");
  }
  if (plane_count != 160 || base->top[0] != 2) I_Error("Visplane probe: live data");
  pts_visplane_probe_result = plane_count;
  plane_count = 0;
  memset(plane_lookup, 0, sizeof(plane_lookup));
}
"""


def apply(src, platform):
    from division_patch import apply as exact_division
    exact_division(src, platform)
    apply_pool(src, stress=os.environ["PTS_PHASE15_MODE"] == "stress")


def apply_pool(src, *, stress=False):
    planes = src / "r_plane.c"
    edit(planes, "#define MAXVISPLANES 128\nvisplane_t visplanes[MAXVISPLANES];\nvisplane_t *lastvisplane;", POOL)
    edit(planes, "  lastvisplane = visplanes;", "  plane_count = 0;")
    edit(planes, "  for (check = visplanes; check < lastvisplane; check++) {",
         "  for (unsigned i = 0; i < plane_count; ++i) {\n    check = plane_order[i];")
    if "plane_lookup" in planes.read_text(encoding="utf-8"):
        edit(planes, """  if (lastvisplane - visplanes == MAXVISPLANES) {
    I_Error("R_FindPlane: no more visplanes");
  }

  lastvisplane++;
  plane_lookup[key] = check;""", """  check = R_AllocPlane();
  plane_lookup[key] = check;""")
    else:
        edit(planes, """        lightlevel == check->lightlevel) {
      break;
    }
  }

  if (check < lastvisplane) {
    return check;
  }

  if (lastvisplane - visplanes == MAXVISPLANES) {
    I_Error("R_FindPlane: no more visplanes");
  }

  lastvisplane++;""", """        lightlevel == check->lightlevel) {
      return check;
    }
  }

  check = R_AllocPlane();""")
    edit(planes, """  lastvisplane->height = pl->height;
  lastvisplane->picnum = pl->picnum;
  lastvisplane->lightlevel = pl->lightlevel;

  pl = lastvisplane++;""", """  visplane_t *split = R_AllocPlane();
  split->height = pl->height;
  split->picnum = pl->picnum;
  split->lightlevel = pl->lightlevel;
  pl = split;""")
    edit(planes, """  if (lastvisplane - visplanes > MAXVISPLANES) {
    I_Error("R_DrawPlanes: visplane overflow (%i)", lastvisplane - visplanes);
  }

""", "")
    edit(planes, "  for (pl = visplanes; pl < lastvisplane; pl++) {",
         "  for (unsigned i = 0; i < plane_count; ++i) {\n    pl = plane_order[i];")
    if stress:
        has_lookup = "plane_lookup" in planes.read_text(encoding="utf-8")
        probe = PROBE if has_lookup else PROBE.replace("  memset(plane_lookup, 0, sizeof(plane_lookup));\n", "")
        edit(planes, "void R_ClearPlanes(void) {", probe + "\nvoid R_ClearPlanes(void) {")
        edit(planes, "  // texture calculation", "  PTS_StressVisplanes();\n\n  // texture calculation")
