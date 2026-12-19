"""Opt-in Rev 4 renderer specializations, applied to temporary staged sources."""
from pathlib import Path
from raster import BATCH, edit


def wall_setup(src):
    # One queue shared across walls, planes, sprites and software barriers.
    decl, impl = BATCH.split('static pts_indexed_job indexed_jobs')
    globals_, queue = impl.split('void PTS_FlushRaster(void) {')
    header = decl + 'extern pts_indexed_job indexed_jobs' + globals_.replace(
        'static unsigned indexed_count;', 'extern unsigned indexed_count;')
    header += 'void PTS_FlushRaster(void);\n' + queue[queue.index('static void PTS_QueueIndexed'):]
    (src/'pts_jobs.h').write_text(header, encoding='utf-8')
    edit(src/'r_draw.c', BATCH.strip(), '#include "pts_jobs.h"\npts_indexed_job indexed_jobs[128];\n'
         'unsigned indexed_count;\nvoid PTS_FlushRaster(void) {' + queue[:queue.index('static void PTS_QueueIndexed')].rstrip())
    helper = (Path(__file__).parent / 'phase4/walls.h').read_text(encoding='utf-8')
    edit(src/'r_segs.c', 'void R_RenderSegLoop(void) {', helper + '''
void R_RenderSegLoop(void) {
  if (colfunc == R_DrawColumn) {
    if (midtexture) PTS_Segment(1,0,0);
    else if (toptexture) {
      if (bottomtexture) PTS_Segment(0,1,1);
      else PTS_Segment(0,1,0);
    } else if (bottomtexture) PTS_Segment(0,0,1);
    else PTS_Segment(0,0,0);
    return;
  }''')

def plane_setup(src):
    plane = src/'r_plane.c'
    edit(plane, 'void R_MapPlane(int y, int x1, int x2) {', '''
#include "pts_jobs.h"
extern byte *ylookup[];
extern int columnofs[];
void R_MapPlane(int y, int x1, int x2) {
  fixed_t du, dv, u, v;
  lighttable_t *light;''')
    for old, new in [('ds_xstep', 'du'), ('ds_ystep', 'dv'), ('ds_xfrac', 'u'),
                     ('ds_yfrac', 'v'), ('ds_colormap', 'light')]:
        text = plane.read_text(encoding='utf-8')
        a = text.index('void R_MapPlane(')
        b = text.index('  ds_y = y;', a)
        plane.write_text(text[:a]+text[a:b].replace(old+' =', new+' =')+text[b:], encoding='utf-8')
    edit(plane, '  ds_y = y;', '''  if (spanfunc == R_DrawSpan) {
    byte *dest = ylookup[y] + columnofs[x1];
    PTS_QueueIndexed((pts_indexed_job){1,(uintptr_t)dest,(uintptr_t)ds_source,
                      (uintptr_t)light,x2-x1+1,u,v,du,dv});
    return;
  }
  ds_colormap=light;
  ds_xstep=du;
  ds_ystep=dv;
  ds_xfrac=u;
  ds_yfrac=v;
  ds_y = y;''')
    # A run of identical top/bottom pairs has no span transitions. The sky
    # renderer, row caches and exact fixed-point start of each span stay intact.
    edit(plane, '''    for (x = pl->minx; x <= stop; x++) {
      R_MakeSpans(x, pl->top[x - 1], pl->bottom[x - 1], pl->top[x],
                  pl->bottom[x]);
    }''', '''    int prev_top=0xff, prev_bottom=0;
    for (x = pl->minx; x <= stop; x++) {
      int top=x==stop?0xff:pl->top[x];
      int bottom=top==0xff?0:pl->bottom[x];
      if (top!=prev_top || bottom!=prev_bottom) {
        R_MakeSpans(x,prev_top,prev_bottom,top,bottom);
        prev_top=top;
        prev_bottom=bottom;
      }
    }''')
