"""Route the software renderer's indexed column and span loops through PTS2."""
from pathlib import Path

BATCH = """
#include "pts_cd.h"

typedef struct {
  uint32_t mode, destination, texture, lighting, count, u, v, du, dv;
} pts_indexed_job;

static pts_indexed_job indexed_jobs[128];
static unsigned indexed_count;

void PTS_FlushRaster(void) {
  if (!indexed_count) return;
  const uint32_t args[]={(uintptr_t)indexed_jobs,indexed_count};
  pts_submit((enum pts_command)18,args,2);
  indexed_count=0;
}

static void PTS_QueueIndexed(pts_indexed_job job) {
  if (indexed_count==sizeof indexed_jobs/sizeof indexed_jobs[0]) PTS_FlushRaster();
  indexed_jobs[indexed_count++]=job;
}
"""

def edit(path, old, new):
    source = path.read_text(encoding='utf-8')
    if source.count(old) != 1:
        raise ValueError(f'Cannot patch {path.name}: {old}')
    path.write_text(source.replace(old,new,1), encoding='utf-8')

def replace_body_tail(path, label, marker, body):
    source = path.read_text(encoding='utf-8')
    start = source.index(marker,source.index(label))
    end = source.index('\n}',start)
    path.write_text(source[:start]+body+source[end:],encoding='utf-8')

def accelerate(source: Path):
    draw=source/'r_draw.c'
    edit(draw,'void R_DrawColumn(void) {',BATCH+'\nvoid R_DrawColumn(void) {')
    replace_body_tail(draw,'void R_DrawColumn(void)', '  // Inner loop', '''
  PTS_QueueIndexed((pts_indexed_job){0,(uintptr_t)dest,(uintptr_t)dc_source,
                    (uintptr_t)dc_colormap,count+1,frac,0,fracstep,0});''')
    replace_body_tail(draw,'void R_DrawSpan(void)', '  do {', '''
  PTS_QueueIndexed((pts_indexed_job){1,(uintptr_t)dest,(uintptr_t)ds_source,
                    (uintptr_t)ds_colormap,count+1,xfrac,yfrac,ds_xstep,ds_ystep});''')
    for name in ('R_DrawColumnLow','R_DrawSpanLow','R_DrawFuzzColumn','R_DrawTranslatedColumn'):
        signature=f'void {name}(void) {{'
        edit(draw,signature,signature+'\n  PTS_FlushRaster();')
    main=source/'r_main.c'
    edit(main,'void R_RenderPlayerView(player_t *player) {',
         'extern void PTS_FlushRaster(void);\nvoid R_RenderPlayerView(player_t *player) {')
    edit(main,'  R_DrawMasked();','  R_DrawMasked();\n  PTS_FlushRaster();')
    zone=source/'z_zone.c'
    edit(zone,'void Z_Free(void *ptr) {',
         'extern void PTS_FlushRaster(void);\nvoid Z_Free(void *ptr) {\n  PTS_FlushRaster();')
