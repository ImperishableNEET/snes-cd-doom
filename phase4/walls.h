#include "pts_jobs.h"
#include "w_wad.h"

extern int *texturewidthmask;
extern short **texturecolumnlump;
extern unsigned short **texturecolumnofs;
extern byte **texturecomposite;
extern byte *ylookup[];
extern int columnofs[];

typedef struct {
  int texture, mask, origin;
  short *lumps;
  unsigned short *offsets;
} pts_tier;

static inline pts_tier PTS_Tier(int id, int origin) {
  return (pts_tier){id, texturewidthmask[id], origin,
                    texturecolumnlump[id], texturecolumnofs[id]};
}

static inline __attribute__((always_inline)) void
PTS_Wall(pts_tier tier, int column, int x, int first, int last,
         unsigned step, lighttable_t *light) {
  if (last < first) return;
  int col = column & tier.mask, lump = tier.lumps[col];
  // Recheck the zone's owner slot each time. A cache miss may evict a
  // previous patch. Z_Free flushes earlier jobs before reusing that space.
  byte *base = lump > 0 ? lumpcache[lump] : texturecomposite[tier.texture];
  byte *source = base ? base + tier.offsets[col] : R_GetColumn(tier.texture,col);
  byte *dest = ylookup[first] + columnofs[x];
  unsigned frac = tier.origin + (first - centery) * step;
  PTS_QueueIndexed((pts_indexed_job){0,(uintptr_t)dest,(uintptr_t)source,
                   (uintptr_t)light,last-first+1,frac,0,step,0});
}

// Same inclusive clipping and full 16.16 texture arithmetic as R_RenderSegLoop.
// Select the constant wall tiers before the loop so unused paths compile out.
static inline __attribute__((always_inline)) void
PTS_Segment(int single, int upper, int lower) {
  pts_tier middle, high, low;
  if (single) middle=PTS_Tier(midtexture,rw_midtexturemid);
  if (upper) high=PTS_Tier(toptexture,rw_toptexturemid);
  if (lower) low=PTS_Tier(bottomtexture,rw_bottomtexturemid);
  int top=topfrac, bottom=bottomfrac, hi=pixhigh, lo=pixlow, scale=rw_scale;
  const int dt=topstep, db=bottomstep, dh=pixhighstep, dl=pixlowstep, ds=rw_scalestep;
  const int end=rw_stopx, offset=rw_offset, distance=rw_distance;
  const angle_t center=rw_centerangle;
  const int ceiling=markceiling, floor=markfloor, mask=maskedtexture;
  visplane_t *cp=ceilingplane, *fp=floorplane;
  lighttable_t **lights=walllights;
  short *masked=maskedtexturecol;
  for (int x=rw_x;x<end;x++,top+=dt,bottom+=db,scale+=ds) {
    int c=ceilingclip[x], f=floorclip[x];
    int yl=(top+HEIGHTUNIT-1)>>HEIGHTBITS, yh=bottom>>HEIGHTBITS;
    if (yl<=c) yl=c+1;
    if (yh>=f) yh=f-1;
    if (ceiling) {
      int b=(yl<f?yl:f)-1;
      if (c<b) {cp->top[x]=c+1;cp->bottom[x]=b;}
    }
    if (floor) {
      int a=(yh>c?yh:c)+1;
      if (a<f) {fp->top[x]=a;fp->bottom[x]=f-1;}
    }
    int column=0;
    if (single || upper || lower || mask) {
      unsigned angle=(center+xtoviewangle[x])>>ANGLETOFINESHIFT;
      column=(offset-FixedMul(finetangent[angle],distance))>>FRACBITS;
    }
    unsigned step=0;
    lighttable_t *light=0;
    if (single || upper || lower) {
      unsigned index=scale>>LIGHTSCALESHIFT;
      light=lights[index<MAXLIGHTSCALE?index:MAXLIGHTSCALE-1];
      step=0xffffffffu/(unsigned)scale;
    }
    if (single) {
      PTS_Wall(middle,column,x,yl,yh,step,light);
      ceilingclip[x]=viewheight;
      floorclip[x]=-1;
    } else {
      if (upper) {
        int mid=hi>>HEIGHTBITS;
        hi+=dh;
        if (mid>=f) mid=f-1;
        PTS_Wall(high,column,x,yl,mid,step,light);
        c=mid>=yl?mid:yl-1;
      } else if (ceiling) c=yl-1;
      if (lower) {
        int mid=(lo+HEIGHTUNIT-1)>>HEIGHTBITS;
        lo+=dl;
        if (mid<=c) mid=c+1;
        PTS_Wall(low,column,x,mid,yh,step,light);
        f=mid<=yh?mid:yh+1;
      } else if (floor) f=yh+1;
      ceilingclip[x]=c;
      floorclip[x]=f;
      if (mask) masked[x]=column;
    }
  }
}
