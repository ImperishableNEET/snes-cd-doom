"""Use the vanilla little-endian map records directly on MIPS I.

The immutable BSP needs no second copy. Resolve seg references when a
subsector is visited and expand integer coordinates only at arithmetic
boundaries. Saves 20 bytes per seg and 24 bytes per node in the Doom zone.
"""
import re
from raster import edit


def compact_geometry(src):
    defs = src / 'r_defs.h'
    setup = src / 'p_setup.c'
    main = src / 'r_main.c'
    bsp = src / 'r_bsp.c'
    sight = src / 'p_sight.c'

    text = defs.read_text(encoding='utf-8')
    start = text.index('typedef struct {', text.index('// The LineSeg.'))
    end = text.index('} node_t;', start) + len('} node_t;')
    edit(defs, text[start:end], '''#include "doomdata.h"
typedef mapseg_t seg_t;
typedef mapnode_t node_t;
_Static_assert(sizeof(seg_t) == 12 && sizeof(node_t) == 28, "vanilla map layout");

extern vertex_t *vertexes;
extern line_t *lines;
extern side_t *sides;

static inline fixed_t PTS_Fixed(short n) {
  return (fixed_t)n * FRACUNIT;
}

static inline side_t *PTS_SegSide(const seg_t *seg) {
  return &sides[lines[seg->linedef].sidenum[seg->side]];
}

static inline sector_t *PTS_SegBack(const seg_t *seg) {
  const line_t *line = &lines[seg->linedef];
  return (line->flags & ML_TWOSIDED) ?
    sides[line->sidenum[seg->side ^ 1]].sector : 0;
}''')

    # PU_LEVEL gives both records the same lifetime as the blockmap and
    # reject matrix. On restart Z_FreeTags also clears their lumpcache slots.
    for kind in ('Segs', 'Nodes'):
        text = setup.read_text(encoding='utf-8')
        start = text.index('void P_Load' + kind + '(int lump) {')
        end = text.index('\n}', start) + 2
        name = kind.lower()
        edit(setup, text[start:end], f'''void P_Load{kind}(int lump) {{
  num{name} = W_LumpLength(lump) / sizeof(*{name});
  {name} = W_CacheLumpNum(lump, PU_LEVEL);
}}''')

    # Only rewrite seg_t expressions, never fields on line_t or drawseg_t.
    for path, names in [(setup, ('seg',)), (sight, ('seg',)),
                        (main, ('line',)), (bsp, ('line', 'curline')),
                        (src / 'r_segs.c', ('curline',))]:
        text = path.read_text(encoding='utf-8')
        patched = text
        for name in names:
            fields = {
                'v1': f'(&vertexes[{name}->v1])',
                'v2': f'(&vertexes[{name}->v2])',
                'angle': f'((angle_t){name}->angle << 16)',
                'offset': f'PTS_Fixed({name}->offset)',
                'sidedef': f'PTS_SegSide({name})',
                'linedef': f'(&lines[{name}->linedef])',
                'frontsector': f'PTS_SegSide({name})->sector',
                'backsector': f'PTS_SegBack({name})',
            }
            pattern = rf'\b{name}->({"|".join(fields)})\b'
            patched = re.sub(pattern, lambda m: fields[m[1]], patched)
        if patched == text:
            raise ValueError(f'No map references in {path.name}')
        edit(path, text, patched)

    # Widen before the original 16.16 tests, preserving sign and rounding.
    text = main.read_text(encoding='utf-8')
    start = text.index('int R_PointOnSide(')
    test = text[start:text.index('\n}', start)]
    edit(main, test, re.sub(r'node->(?:x|y|dx|dy)\b', r'PTS_Fixed(\g<0>)', test))
    edit(bsp, 'boolean R_CheckBBox(fixed_t *bspcoord) {',
         '''boolean R_CheckBBox(const short *bounds) {
  fixed_t bspcoord[4];
  for (int i = 0; i < 4; ++i) bspcoord[i] = PTS_Fixed(bounds[i]);''')
    # P_DivlineSide also handles full-precision traces. Never alias a packed
    # node as a full-precision divline_t.
    edit(sight, '  bsp = &nodes[bspnum];', '''  bsp = &nodes[bspnum];
  divline_t split = {
    PTS_Fixed(bsp->x), PTS_Fixed(bsp->y), PTS_Fixed(bsp->dx), PTS_Fixed(bsp->dy)
  };''')
    for xy in ('strace.x, strace.y', 't2x, t2y'):
        edit(sight, f'P_DivlineSide({xy}, (divline_t *)bsp)',
             f'P_DivlineSide({xy}, &split)')


def compact_lines(src):
    """After compact_geometry, save 16 bytes/line and 4 bytes/side.

    All line bounds come from integer vertices. Vertical texture origins are
    also stored as map integers. Keep horizontal scroll accumulators, collision
    tests and texture sampling in their original fixed-point precision.
    """
    defs = src / 'r_defs.h'
    setup = src / 'p_setup.c'
    edit(defs, '  fixed_t bbox[4];', '  short bbox[4];')
    edit(defs, '  slopetype_t slopetype;', '  short slopetype;')
    edit(defs, '  fixed_t rowoffset;', '  short rowoffset;')
    # This engine only attaches special thinkers to sectors. Leave the
    # sector field alone, discarding the unused line_t placeholder.
    edit(defs, '''  // thinker_t for reversable actions
  void *specialdata;
} line_t;''', '''} line_t;
_Static_assert(sizeof(line_t) == 48 && sizeof(side_t) == 16, "compact line layout");''')
    for bound in ('LEFT', 'RIGHT', 'TOP', 'BOTTOM'):
        field = f'ld->bbox[BOX{bound}]'
        axis = 'x' if bound in ('LEFT', 'RIGHT') else 'y'
        for vertex in (1, 2):
            assign = f'{field} = v{vertex}->{axis}'
            edit(setup, assign + ';', assign + ' >> FRACBITS;')
        edit(src / 'p_map.c', field, f'PTS_Fixed({field})')
    edit(setup, 'sd->rowoffset = SHORT(msd->rowoffset) << FRACBITS;',
         'sd->rowoffset = SHORT(msd->rowoffset);')
    draw = src / 'r_segs.c'
    for dest in ('dc_texturemid', 'rw_midtexturemid', 'rw_toptexturemid', 'rw_bottomtexturemid'):
        side = 'PTS_SegSide(curline)' if dest == 'dc_texturemid' else 'sidedef'
        edit(draw, f'{dest} += {side}->rowoffset;', f'{dest} += PTS_Fixed({side}->rowoffset);')
    save = src / 'p_saveg.c'
    edit(save, '*put++ = si->rowoffset >> FRACBITS;', '*put++ = si->rowoffset;')
    edit(save, 'si->rowoffset = *get++ << FRACBITS;', 'si->rowoffset = *get++;')
