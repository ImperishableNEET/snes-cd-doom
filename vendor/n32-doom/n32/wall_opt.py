"""Stage stock-N32-specific wall drawing code in the engine."""

from pathlib import Path
import re


def inline_fixed_multiply(src):
    header = src / "m_fixed.h"
    source = header.read_text(encoding="utf-8")
    declaration = "fixed_t FixedMul(fixed_t a, fixed_t b);"
    if source.count(declaration) != 1:
        raise ValueError("Cannot locate FixedMul declaration")
    header.write_text(source.replace(declaration, """
static inline fixed_t FixedMul(fixed_t a, fixed_t b)
{
    return ((int64_t)a * b) >> FRACBITS;
}
""".strip()), encoding="utf-8")


def cache_point_angles(src):
    # BSP edges and boxes share vertices. Memoize the existing exact mapping
    # using relative coordinates, including R_PointToAngle2's temporary origin.
    filename = src / "r_main.c"
    source = filename.read_text(encoding="utf-8")
    start = source.index("angle_t R_PointToAngle(fixed_t x, fixed_t y) {")
    body = source.index("  if ((!x) && (!y)) {", start)
    end = source.index("\n}", body) + 2
    helper = source[body:end]
    replacement = """\
static angle_t N32_RelativePointAngle(fixed_t x, fixed_t y) {
""" + helper + """

angle_t R_PointToAngle(fixed_t x, fixed_t y) {
  enum { ANGLE_CACHE_SIZE = 512 };
  static struct {
    fixed_t x, y;
    angle_t angle;
  } cache[ANGLE_CACHE_SIZE];

  x -= viewx;
  y -= viewy;
  const unsigned ux = (unsigned)x, uy = (unsigned)y;
  const unsigned index = ((ux >> 16) ^ (ux >> 9) ^
                          (uy >> 13) ^ (uy >> 19)) & (ANGLE_CACHE_SIZE - 1);
  if (cache[index].x != x || cache[index].y != y) {
    cache[index].x = x;
    cache[index].y = y;
    cache[index].angle = N32_RelativePointAngle(x, y);
  }
  return cache[index].angle;
}"""
    source = source[:start] + replacement + source[end:]
    view = "  viewangle = player->mo->angle + viewangleoffset;"
    source = source.replace(view, """\
  extern void N32_SetBspView(void);
  N32_SetBspView();
""" + view)

    # Keep the distance separate because many points are clipped using only
    # their angle. Absolute relative coordinates are the exact inputs here.
    start = source.index("  angle = (tantoangle[FixedDiv(dy, dx) >> DBITS]")
    end = source.index("\n  return dist;", start)
    compute = source[start:end]
    source = source[:start] + """\
  enum { DISTANCE_CACHE_SIZE = 256 };
  static struct {
    fixed_t dx, dy, distance;
    unsigned ready;
  } cache[DISTANCE_CACHE_SIZE];
  unsigned index = (((unsigned)dx >> 11) ^ ((unsigned)dx >> 21) ^
                    ((unsigned)dy >> 16) ^ ((unsigned)dy >> 24)) &
                   (DISTANCE_CACHE_SIZE - 1);
  if (cache[index].ready && cache[index].dx == dx && cache[index].dy == dy)
    return cache[index].distance;

""" + compute + """
  cache[index].dx = dx;
  cache[index].dy = dy;
  cache[index].distance = dist;
  cache[index].ready = 1;""" + source[end:]
    filename.write_text(source, encoding="utf-8")

    vertices = src / "r_defs.h"
    source = vertices.read_text(encoding="utf-8")
    source = source.replace("} vertex_t;", """
  unsigned n32_angle_epoch;
  angle_t n32_angle;
} vertex_t;""")
    vertices.write_text(source, encoding="utf-8")

    setup = src / "p_setup.c"
    source = setup.read_text(encoding="utf-8")
    start = source.index("void P_LoadVertexes")
    end = source.index("\n}", start)
    body = source[start:end]
    body = body.replace("i++, li++, ml++) {",
                        "i++, li++, ml++) {\n    li->n32_angle_epoch = 0;")
    setup.write_text(source[:start] + body + source[end:], encoding="utf-8")

    bsp = src / "r_bsp.c"
    source = bsp.read_text(encoding="utf-8")
    entry = "void R_AddLine(seg_t *line) {"
    source = source.replace(entry, """\
static fixed_t n32_bsp_viewx, n32_bsp_viewy;
static unsigned n32_bsp_angle_epoch = 1;

void N32_SetBspView(void) {
  if (n32_bsp_viewx == viewx && n32_bsp_viewy == viewy)
    return;
  n32_bsp_viewx = viewx;
  n32_bsp_viewy = viewy;
  if (++n32_bsp_angle_epoch == 0) {
    for (int i = 0; i < numvertexes; ++i)
      vertexes[i].n32_angle_epoch = 0;
    n32_bsp_angle_epoch = 1;
  }
}

static inline angle_t N32_VertexAngle(vertex_t *vertex) {
  if (vertex->n32_angle_epoch != n32_bsp_angle_epoch) {
    vertex->n32_angle = R_PointToAngle(vertex->x, vertex->y);
    vertex->n32_angle_epoch = n32_bsp_angle_epoch;
  }
  return vertex->n32_angle;
}

""" + entry)
    for endpoint in ("v1", "v2"):
        source = source.replace(f"R_PointToAngle(line->{endpoint}->x, line->{endpoint}->y)",
                                f"N32_VertexAngle(line->{endpoint})")
    bsp.write_text(source, encoding="utf-8")


def optimize_wall_columns(src):
    segments = src / "r_segs.c"
    source = segments.read_text(encoding="utf-8")
    start = source.index("  for (; rw_x < rw_stopx; rw_x++) {")
    end = source.index("\n}", start)
    body = source[start:end]
    # Nothing outside this loop reads its final interpolants. Keep them in
    # registers across the calls that draw a column.
    state = {
        "rw_x": "x", "rw_stopx": "stop", "rw_scale": "scale",
        "rw_scalestep": "scale_step", "topfrac": "top_fraction",
        "topstep": "top_step", "bottomfrac": "bottom_fraction",
        "bottomstep": "bottom_step", "pixhigh": "high_fraction",
        "pixhighstep": "high_step", "pixlow": "low_fraction",
        "pixlowstep": "low_step",
    }
    declarations = []
    for original, local in state.items():
        body = re.sub(rf"\b{original}\b", local, body)
        declarations.append(f"  int {local} = {original};\n")
    body = body.replace("      dc_colormap = walllights[index];",
                        "      light = walllights[index];")
    body = body.replace("      dc_x = x;\n", "")
    body = body.replace("      dc_iscale = 0xffffffffu / (unsigned)scale;",
                        "      inverse = 0xffffffffu / (unsigned)scale;")
    for tier, low, high, texture_mid in (
        ("midtexture", "yl", "yh", "rw_midtexturemid"),
        ("toptexture", "yl", "mid", "rw_toptexturemid"),
        ("bottomtexture", "mid", "yh", "rw_bottomtexturemid"),
    ):
        pattern = (rf"dc_yl = {low};\s+dc_yh = {high};\s+dc_texturemid = {texture_mid};\s+"
                   rf"dc_source = R_GetColumn\({tier}, texturecolumn\);\s+colfunc\(\);")
        body, replacements = re.subn(
            pattern,
            f"N32_DrawWallTier(x, {low}, {high}, {texture_mid}, inverse, light,\n"
            f"                       N32_GetOpaqueColumn({tier}, {tier}_columns, texturecolumn));",
            body,
        )
        if replacements != 1:
            raise ValueError(f"Cannot locate {tier} opaque wall path")
    declarations += ["  unsigned inverse = 0;\n", "  byte *light = dc_colormap;\n"]
    declarations += [
        f"  int *{tier}_columns = n32_wall_columns[{tier}];\n"
        for tier in ("midtexture", "toptexture", "bottomtexture")
    ]
    source = source[:start] + "".join(declarations) + "\n" + body + source[end:]
    entry = "void R_RenderSegLoop(void) {"
    source = source.replace('#include "r_sky.h"', '#include "r_sky.h"\n#include "w_wad.h"')
    source = source.replace(entry, """
extern byte *ylookup[];
extern int columnofs[];
extern int **n32_wall_columns;
extern int *texturewidthmask;
extern void N32_DrawColumnRun(byte *dest, unsigned frac, unsigned fracstep,
                              int count, const byte *texture, const byte *light);

static inline byte *N32_GetOpaqueColumn(int texture, int *columns, int column) {
  int source = columns[column & texturewidthmask[texture]];
  return source > 0 ? (byte *)source : R_GetColumn(texture, column);
}

static inline void N32_DrawWallTier(int x, int yl, int yh, int texturemid,
                                    unsigned inverse, byte *light, byte *source) {
  if (!detailshift) {
    if (yl <= yh)
      N32_DrawColumnRun(ylookup[yl] + columnofs[x],
                        texturemid + (yl - centery) * inverse,
                        inverse, yh - yl + 1, source, light);
    return;
  }
  dc_x = x;
  dc_yl = yl;
  dc_yh = yh;
  dc_texturemid = texturemid;
  dc_iscale = inverse;
  dc_colormap = light;
  dc_source = source;
  colfunc();
}

""" + entry)
    segments.write_text(source, encoding="utf-8")

    data = src / "r_data.c"
    source = data.read_text(encoding="utf-8")
    source = source.replace("short **texturecolumnlump;\nunsigned short **texturecolumnofs;",
                            """\
// Positive entries address a single patch in cartridge ROM.
// Negative entries encode the bitwise complement of a composite offset.
int **n32_wall_columns;""")
    source = source.replace("  short *collump;\n  unsigned short *colofs;", "  int *columns;")
    source = source.replace("  collump = texturecolumnlump[texnum];\n  colofs = texturecolumnofs[texnum];",
                            "  columns = n32_wall_columns[texnum];")
    source = source.replace("collump[x] >= 0", "columns[x] >= 0")
    source = source.replace("block + colofs[x]", "block + ~columns[x]")
    source = source.replace(
        "      collump[x] = patch->patch;\n      colofs[x] = LONG(realpatch->columnofs[x - x1]) + 3;",
        """\
      unsigned short offset = LONG(realpatch->columnofs[x - x1]) + 3;
      columns[x] = (int)(n32_wad + lumpinfo[patch->patch].position + offset);""",
    )
    source = source.replace("      collump[x] = -1;\n      colofs[x] = texturecompositesize[texnum];",
                            "      columns[x] = ~texturecompositesize[texnum];")
    start = source.index("byte *R_GetColumn(int tex, int col) {")
    end = source.index("\n}", start) + 2
    source = source[:start] + """\
byte *R_GetColumn(int tex, int col) {
  int column = n32_wall_columns[tex][col & texturewidthmask[tex]];
  if (column > 0)
    return (byte *)column;
  if (!texturecomposite[tex])
    R_GenerateComposite(tex);
  return texturecomposite[tex] + ~column;
}""" + source[end:]
    source = source.replace(
        "  texturecolumnlump = Z_Malloc(numtextures * 4, PU_STATIC, 0);\n"
        "  texturecolumnofs = Z_Malloc(numtextures * 4, PU_STATIC, 0);",
        "  n32_wall_columns = Z_Malloc(numtextures * sizeof(*n32_wall_columns), PU_STATIC, 0);",
    )
    source = source.replace(
        "    texturecolumnlump[i] = Z_Malloc(texture->width * 2, PU_STATIC, 0);\n"
        "    texturecolumnofs[i] = Z_Malloc(texture->width * 2, PU_STATIC, 0);",
        "    n32_wall_columns[i] = Z_Malloc(texture->width * sizeof(*n32_wall_columns[i]), PU_STATIC, 0);",
    )
    source = source.replace('#include "w_wad.h"', '#include "w_wad.h"\n\nextern const byte n32_wad[];')
    data.write_text(source, encoding="utf-8")

    draw = src / "r_draw.c"
    source = draw.read_text(encoding="utf-8")
    start = source.index("  // Inner loop that does the actual texture mapping")
    end = source.index("\n}", start)
    kernel = Path(__file__).with_name("column-fast.inc").read_text(encoding="utf-8")
    source = source[:start] + """
  N32_DrawColumnRun(dest, frac, fracstep, count + 1, dc_source, dc_colormap);
""" + source[end:]
    entry = "void R_DrawColumn(void) {"
    source = source.replace(entry, """
void N32_DrawColumnRun(byte *dest, unsigned frac, unsigned fracstep,
                       int count, const byte *texture, const byte *light) {
""" + kernel + "\n}\n\n" + entry)
    draw.write_text(source, encoding="utf-8")

    things = src / "r_things.c"
    source = things.read_text(encoding="utf-8")
    start = source.index("void R_DrawMaskedColumn(column_t *column) {")
    end = source.index("\n}", start) + 2
    replacement = """\
extern byte *ylookup[];
extern int columnofs[];
extern void N32_DrawColumnRun(byte *dest, unsigned frac, unsigned fracstep,
                              int count, const byte *texture, const byte *light);

static inline void N32_DrawRegularPosts(const byte *post, int horizontal,
                                        int first, int last, int top, int scale,
                                        int mid, unsigned inverse, const byte *light) {
  while (post[0] != 0xff) {
    int offset = post[0];
    int length = post[1];
    int topscreen = top + scale * offset;
    int bottomscreen = topscreen + scale * length;
    int yl = (topscreen + FRACUNIT - 1) >> FRACBITS;
    int yh = (bottomscreen - 1) >> FRACBITS;
    if (yl < first)
      yl = first;
    if (yh > last)
      yh = last;
    if (yl <= yh) {
      N32_DrawColumnRun(ylookup[yl] + horizontal,
                        mid - (offset << FRACBITS) + (yl - centery) * inverse,
                        inverse, yh - yl + 1, post + 3, light);
    }
    post += length + 4;
  }
}

void R_DrawMaskedColumn(column_t *column) {
  int x = dc_x;
  int first = mceilingclip[x] + 1;
  int last = mfloorclip[x] - 1;
  if (first > last)
    return;

  fixed_t basetexturemid = dc_texturemid;
  fixed_t scale = spryscale;
  fixed_t top = sprtopscreen;
  if (colfunc == R_DrawColumn) {
    N32_DrawRegularPosts((const byte *)column, columnofs[x], first, last,
                         top, scale, basetexturemid, dc_iscale, dc_colormap);
    return;
  }

  while (column->topdelta != 0xff) {
    unsigned offset = column->topdelta;
    unsigned length = column->length;
    int topscreen = top + scale * (int)offset;
    int bottomscreen = topscreen + scale * (int)length;
    int yl = (topscreen + FRACUNIT - 1) >> FRACBITS;
    int yh = (bottomscreen - 1) >> FRACBITS;
    if (yl < first)
      yl = first;
    if (yh > last)
      yh = last;

    if (yl <= yh) {
      dc_yl = yl;
      dc_yh = yh;
      dc_source = (byte *)column + 3;
      dc_texturemid = basetexturemid - (offset << FRACBITS);
      colfunc();
    }
    column = (column_t *)((byte *)column + length + 4);
  }
  dc_texturemid = basetexturemid;
}"""
    things.write_text(source[:start] + replacement + source[end:], encoding="utf-8")
