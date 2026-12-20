def patch(src):
 from raster import edit
 p=src/'r_segs.c'
 edit(p,'void R_RenderSegLoop(void) {','''extern void PTS_DrawWall(int);
extern void PTS_DrawTextureColumn(int tex, int col);
void R_RenderSegLoop(void) {''')
 for t in ['midtexture','toptexture','bottomtexture']:
  indent='      ' if t=='midtexture' else '          '
  old=f'dc_source = R_GetColumn({t}, texturecolumn);'
  edit(p,old+'\n'+indent+'colfunc();',f'''if(colfunc==R_DrawColumn){{
            PTS_DrawTextureColumn({t}, texturecolumn);
          }}else{{
            {old}
            colfunc();
          }}''')
 # Reuse the resolved lump and column offset instead of looking them up
 # again in the seg loop. Keep the original getter for other callers.
 data=src/'r_data.c'
 text=data.read_text()
 start=text.index('byte *R_GetColumn(int tex, int col) {')
 end=text.index('\n}',start)+2
 lookup=text[start:end].split('\n  if (lump > 0) {')[0]
 lookup=lookup.replace('byte *R_GetColumn','void PTS_DrawTextureColumn')
 bounded=lookup+'''
  unsigned height = textureheight[tex] >> FRACBITS;
  if (lump > 0) {
    dc_source = (byte *)W_CacheLumpNum(lump, PU_CACHE) + ofs;
    if (dc_source[-2] < height) height = dc_source[-2];
  } else {
    if (!texturecomposite[tex]) R_GenerateComposite(tex);
    dc_source = texturecomposite[tex] + ofs;
  }
  PTS_DrawWall(height);
}
'''
 data.write_text(text[:end]+'''
extern void PTS_DrawWall(int height);
extern byte *dc_source;
'''+bounded+text[end:])
 p=src/'r_draw.c'
 s=p.read_text()
 i=s.index('void R_DrawColumn(void) {')
 j=s.index('\n}',i)+2
 body=s[i:j].replace('void R_DrawColumn(void)','void PTS_DrawWall(int height)')
 helper='''// A short column cannot use command 18's default 128-row mask.
// Wrap at its own height. Split irregular periods at wrap boundaries.
static void short_wall(byte *dest, byte *source, lighttable_t *light,
                       unsigned count, int start, unsigned step, unsigned height) {
  if (!height) I_Error("Empty wall column");
  unsigned period=height<<16;
  int offset=(unsigned)start<period ? start : start%(int)period;
  if(offset<0) offset+=period;
  unsigned u=offset;
  if(step>=period) step%=period;
  while(count){
    unsigned run=count;
    if((count-1)*step>period-1-u) run=1+(period-1-u)/step;
    PTS_QueueIndexed((pts_indexed_job){0,(uintptr_t)dest,(uintptr_t)source,
                      (uintptr_t)light,run,u,0,step,0});
    count-=run;
    u+=run*step;
    if(u>=period)u-=period;
    dest+=run*SCREENWIDTH;
  }
}
'''
 key='PTS_QueueIndexed((pts_indexed_job){0,(uintptr_t)dest,(uintptr_t)dc_source,'
 assert body.count(key)==1
 body=body.replace(key,'''unsigned mode=0;
  if(height<128){
    // Command 18 encodes log2 of a power-of-two period in its mode.
    // Table lookup is cheaper than synthesizing CLZ on MIPS I.
    static const unsigned char log_period[128] = {
      [2]=1, [4]=2, [8]=3, [16]=4, [32]=5, [64]=6
    };
    unsigned log = log_period[height];
    if(!log){
      short_wall(dest,dc_source,dc_colormap,count+1,(int)frac,fracstep,height);
      return;
    }
    mode=log<<8;
  }
  PTS_QueueIndexed((pts_indexed_job){mode,(uintptr_t)dest,(uintptr_t)dc_source,''')
 p.write_text(s[:j]+'\n'+helper+body+s[j:])
 # Masked walls use nonrepeating posts. Clamp only the out-of-range
 # samples and preserve the original fixed-point phase for interior rows.
 edit(src/'r_things.c','      colfunc();','''      if(colfunc==R_DrawColumn && column->length){
        int end=dc_yh;
        fixed_t mid=dc_texturemid;
        fixed_t u=mid+(dc_yl-centery)*dc_iscale;
        int limit=column->length<<FRACBITS;
        if(u>=0 && u+(end-dc_yl)*dc_iscale<limit){
          colfunc();
        }else{
          while(dc_yl<=end && u<0){
            dc_yh=dc_yl;
            dc_texturemid=(centery-dc_yl)*dc_iscale;
            colfunc();
            dc_yl++;
            u+=dc_iscale;
          }
          int last=end;
          while(last>=dc_yl && mid+(last-centery)*dc_iscale>=limit)last--;
          dc_texturemid=mid;
          dc_yh=last;
          if(dc_yl<=last)colfunc();
          for(int y=last+1;y<=end;y++){
            dc_yl=dc_yh=y;
            dc_texturemid=limit-FRACUNIT+(centery-y)*dc_iscale;
            colfunc();
          }
          dc_texturemid=mid;
          dc_yh=end;
        }
      }else colfunc();''')
 # Direct sprites bypass the masked wall path but have the same post bounds.
 edit(p,'      const fixed_t sample = origin + yl * ystep - (post->topdelta << FRACBITS);','''      fixed_t sample = origin + yl * ystep - (post->topdelta << FRACBITS);
      const int limit = post->length << FRACBITS;
      if (!limit) continue;
      while(sample<0 && yl<=yh){
        PTS_QueueIndexed((pts_indexed_job){0,(uintptr_t)(ylookup[yl]+x_offset),
          (uintptr_t)((const byte *)post+3),(uintptr_t)colormap,1,0,0,0,0});
        yl++;
        sample+=ystep;
      }
      if(yl>yh)continue;
      if(sample+(yh-yl)*ystep>=limit){
        int last=yh;
        while(last>=yl && sample+(last-yl)*ystep>=limit)last--;
        if(last>=yl)PTS_QueueIndexed((pts_indexed_job){0,(uintptr_t)(ylookup[yl]+x_offset),
          (uintptr_t)((const byte *)post+3),(uintptr_t)colormap,last-yl+1,sample,0,ystep,0});
        PTS_QueueIndexed((pts_indexed_job){0,(uintptr_t)(ylookup[last+1]+x_offset),
          (uintptr_t)((const byte *)post+3),(uintptr_t)colormap,yh-last,limit-FRACUNIT,0,0,0});
        continue;
      }''')
