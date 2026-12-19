#include "doomdef.h"
#include "doomstat.h"
#include "r_local.h"
#include "w_wad.h"
#include "z_zone.h"
#include "fs32_blood.h"

#define DROPS 256
#define MIST_PUFFS 24
#define MIST_LIFE 8
#define STAINS 64
#define WALL_MARKS 40
#define CEILING_MARKS 24
#define CEILING_LIFE (35 * 18)
#define STAIN_LIFE (35 * 50)
#define DRAW_DISTANCE (768 * FRACUNIT)
#define SPLASH_VARIANTS 32
#define SPLASH_RADIUS 32
#define SPLASH_SIZE (2 * SPLASH_RADIUS + 1)
#define BLEND_CACHE_BITS 12

typedef struct {
  fixed_t x, y, z;
  fixed_t oldx, oldy, oldz;
  fixed_t vx, vy, vz;
  unsigned life, color, radius, pool, runoff;
} drop_t;

typedef struct {
  fixed_t x, y, rx, ry;
  const sector_t *sector;
  unsigned born, shade, pattern, pool, runoff;
} stain_t;

typedef struct {
  int left, right;
} span_bounds_t;

typedef struct {
  const side_t *side;
  const line_t *line;
  fixed_t along, z, rx, ry;
  unsigned born, last_hit, pattern;
  fixed_t drip_x, drip_y;
  const sector_t *front, *back;
  unsigned next_drip, supply;
} wall_mark_t;

static wall_mark_t wall_marks[WALL_MARKS];
static const wall_mark_t *wall_visible[WALL_MARKS];
static unsigned next_wall, wall_count, wall_landed, floor_pixels, wall_pixels;
static drop_t drops[DROPS + MIST_PUFFS];
static unsigned next_mist;
typedef struct { int dx, dy; unsigned mist, seed; } tail_t;
static tail_t tails[FS32_BLOOD_VISIBLE];
static unsigned next_pool, runoff_cursor, runoff_spawned, runoff_landed;
static stain_t stains[STAINS];
static span_bounds_t bounds[STAINS];
static uint64_t stain_rows[SCREENHEIGHT];
static stain_t ceiling_marks[CEILING_MARKS];
static span_bounds_t ceiling_bounds[CEILING_MARKS];
static uint64_t ceiling_rows[SCREENHEIGHT];
static struct { unsigned next, supply; } ceiling_emitters[CEILING_MARKS];
static unsigned next_ceiling, ceiling_cursor, ceiling_hits, ceiling_drops, ceiling_landings, ceiling_pixels;
static unsigned next_drop, next_stain, clock;
static uint32_t random_state;
static unsigned spawned, landed, rendered;
static byte colors[6];
static byte blood_palette[256 * 3];
static uint32_t blend_cache[1 << BLEND_CACHE_BITS];
static int enabled = 1, palette_ready;
static byte splash_masks[SPLASH_VARIANTS][SPLASH_SIZE][SPLASH_SIZE];
static int splash_masks_ready;

extern byte *ylookup[];
extern int columnofs[];
extern int fs32_fraction;

static unsigned fx_random(void) {
  random_state ^= random_state << 13;
  random_state ^= random_state >> 17;
  random_state ^= random_state << 5;
  return random_state;
}

void FS32_BloodReset(void) {
  memset(drops, 0, sizeof(drops));
  memset(stains, 0, sizeof(stains));
  memset(stain_rows, 0, sizeof(stain_rows));
  memset(wall_marks, 0, sizeof(wall_marks));
  memset(ceiling_marks, 0, sizeof(ceiling_marks));
  memset(ceiling_emitters, 0, sizeof(ceiling_emitters));
  memset(ceiling_rows, 0, sizeof(ceiling_rows));
  next_ceiling=ceiling_cursor=ceiling_hits=ceiling_drops=ceiling_landings=ceiling_pixels=0;
  next_wall = wall_count = wall_landed = floor_pixels = wall_pixels = 0;
  runoff_cursor = runoff_spawned = runoff_landed = 0;
  next_pool = next_drop = next_mist = next_stain = clock = spawned = landed = rendered = 0;
  random_state = 0xad30e417u;
}

__attribute__((export_name("fs32_blood"))) void FS32_BloodEnable(int value) {
  if (enabled == !!value) return;
  enabled = !!value;
  FS32_BloodReset();
}

__attribute__((export_name("fs32_blood_stats"))) unsigned FS32_BloodStats(int kind) {
  if (kind == 0) return spawned;
  if (kind == 1) return landed;
  if (kind == 3) return wall_landed;
  if (kind == 4) return floor_pixels;
  if (kind == 5) return wall_pixels;
  if (kind == 6) return runoff_spawned;
  if (kind == 7) return runoff_landed;
  if (kind == 8) return next_mist;
  if (kind == 9) return ceiling_hits;
  if (kind == 10) return ceiling_drops;
  if (kind == 11) return ceiling_landings;
  if (kind == 12) return ceiling_pixels;
  return rendered;
}

static void choose_colors(void) {
  static const byte rgb[][3] = {
    {224, 41, 26}, {174, 24, 15}, {127, 16, 11},
    {91, 12, 9}, {61, 9, 7}, {37, 7, 6},
  };
  const byte *palette = W_CacheLumpName("PLAYPAL", PU_CACHE);
  memcpy(blood_palette,palette,sizeof(blood_palette));
  for (int shade = 0; shade < 6; ++shade) {
    int best = 3 * 256 * 256;
    for (int index = 0; index < 256; ++index) {
      int r = palette[index * 3] - rgb[shade][0];
      int g = palette[index * 3 + 1] - rgb[shade][1];
      int b = palette[index * 3 + 2] - rgb[shade][2];
      int distance = r*r + g*g + b*b;
      if (distance < best) {
        best = distance;
        colors[shade] = index;
      }
    }
  }
  palette_ready = 1;
}

// Each pellet arrives separately. Keep pellet sprays smaller so a single
// shotgun blast builds several distinct streaks without exhausting the pool.
typedef enum { BULLET, PELLET, MELEE, BLAST, PROJECTILE } impact_t;

static impact_t impact_kind(const mobj_t *inflictor, const mobj_t *source) {
  if (inflictor && (inflictor->type == MT_ROCKET || inflictor->type == MT_BARREL ||
                    inflictor->type == MT_BFG)) return BLAST;
  if (inflictor && (inflictor->flags & MF_MISSILE)) return PROJECTILE;
  if (source && source->player) {
    switch (source->player->readyweapon) {
    case wp_shotgun: case wp_supershotgun: return PELLET;
    case wp_fist: case wp_chainsaw: return MELEE;
    default: break;
    }
  }
  return BULLET;
}

static void impact_mist(fixed_t x, fixed_t y, fixed_t z, unsigned axis, impact_t kind, int gib) {
  const int count = kind == PELLET ? 1 : kind == BLAST || gib ? 5 : 2;
  const sector_t *sector = R_PointInSubsector(x,y)->sector;
  for (int i = 0; i < count; ++i) {
    drop_t *puff = &drops[DROPS + next_mist++ % MIST_PUFFS];
    // Spread around the impact without changing the larger droplets' random stream.
    const unsigned spread = ((axis + i * FINEANGLES / count) & FINEMASK);
    const fixed_t speed = (kind == BLAST ? 4 : 2) * FRACUNIT;
    puff->x = x + 2 * finecosine[spread];
    puff->y = y + 2 * finesine[spread];
    if (R_PointInSubsector(puff->x,puff->y)->sector != sector) {
      puff->x = x;
      puff->y = y;
    }
    puff->oldx = puff->x;
    puff->oldy = puff->y;
    puff->z = puff->oldz = z + (i % 3 - 1) * 3 * FRACUNIT;
    puff->vx = FixedMul(speed, finecosine[spread]);
    puff->vy = FixedMul(speed, finesine[spread]);
    puff->vz = FRACUNIT + i % 2 * (FRACUNIT / 2);
    puff->radius = kind == BLAST ? 10 : 7;
    puff->color = 1;
    puff->life = MIST_LIFE;
  }
}

void FS32_BloodDamage(const mobj_t *target, const mobj_t *inflictor,
                      const mobj_t *source, int damage) {
  if (!enabled || damage <= 0 || (target->flags & MF_NOBLOOD) ||
      target->type == MT_BARREL || !target->subsector) return;
  const impact_t kind = impact_kind(inflictor, source);
  const mobj_t *origin = inflictor ? inflictor : source;
  const int lethal = damage >= target->health;
  const int gib = lethal && target->info->xdeathstate &&
                  damage - target->health > target->info->spawnhealth;
  const fixed_t saved_viewx=viewx, saved_viewy=viewy;
  const unsigned axis = origin && (origin->x != target->x || origin->y != target->y)
      ? R_PointToAngle2(origin->x, origin->y, target->x, target->y) >> ANGLETOFINESHIFT
      : fx_random() & FINEMASK;
  viewx=saved_viewx;
  viewy=saved_viewy;
  // One wound per hit, with a loose, asymmetric spread around that point.
  // Use the current cosmetic seed without consuming any of the trajectory draws.
  const unsigned pattern = random_state ^ (random_state >> 13);
  const int spread_bias = (int)((pattern >> 4) & 7) - 3;
  const int lateral = (int)((pattern >> 8) & 15) - 7;
  const unsigned across = (axis + FINEANGLES/4) & FINEMASK;
  const fixed_t entry = origin && kind != BLAST ? target->radius * (4 + (pattern & 3))/9 : 0;
  const fixed_t shift = target->radius/32 * lateral;
  fixed_t wound_x = target->x - FixedMul(entry,finecosine[axis]) + FixedMul(shift,finecosine[across]);
  fixed_t wound_y = target->y - FixedMul(entry,finesine[axis]) + FixedMul(shift,finesine[across]);
  const fixed_t wound_z = target->z + target->height/2 + target->height/40 * spread_bias;
  if (R_PointInSubsector(wound_x,wound_y)->sector != target->subsector->sector) {
    wound_x = target->x;
    wound_y = target->y;
  }
  impact_mist(wound_x,wound_y,wound_z,axis,kind,gib);
  const int force = damage > 96 ? 6 : damage / 16;
  const int count = (kind == PELLET ? 9 : kind == BLAST ? 36 : kind == MELEE ? 19 : 16)
                  + force + (lethal ? 21 : 0) + (gib ? 31 : 0);
  const int energy = kind == BLAST ? 13 : kind == MELEE ? 5 : kind == PELLET ? 8 : 9;
  for (int i = 0; i < count; ++i) {
    drop_t *drop = &drops[next_drop++ % DROPS];
    // Alternate the stronger side so successive hits do not share a silhouette.
    const int side = ((i % 3 == 0) != ((pattern & 4) != 0)) ? -1 : 1;
    const int fan = side * (FINEMASK / 18 + (int)(fx_random() % (FINEMASK / 9)));
    unsigned direction = (axis + fan + spread_bias * (FINEANGLES / 128)) & FINEMASK;
    if (kind == BLAST || gib || i % 5 == 0) direction = fx_random() & FINEMASK;
    // Material at the entry surface blows back and sideways. Start outside
    // the victim's central billboard so a head-on shot is visible on contact.
    if (kind != BLAST && (i%3 == 0 || (kind==MELEE && i%2==0)))
      direction = (direction + FINEANGLES / 2) & FINEMASK;
    const fixed_t speed = (3 + fx_random() % (energy+force)) * FRACUNIT;
    const unsigned size_roll = fx_random() & 15;
    // A minority of droplets are heavy enough to leave larger marks.
    if (size_roll < 8) drop->radius = 2;
    else if (size_roll < 14 || (kind == PELLET && !lethal)) drop->radius = 3;
    else drop->radius = 4 + (lethal || kind == BLAST);
    drop->runoff = 0;
    drop->pool = lethal && i == 0;
    const fixed_t spread = (1 + fx_random() % 6) * FRACUNIT;
    drop->x = wound_x + FixedMul(spread,finecosine[direction]);
    drop->y = wound_y + FixedMul(spread,finesine[direction]);
    if (R_PointInSubsector(drop->x,drop->y)->sector != target->subsector->sector) {
      drop->x = wound_x;
      drop->y = wound_y;
    }
    if (drop->pool) {
      drop->x = target->x;
      drop->y = target->y;
    }
    drop->oldx = drop->x;
    drop->oldy = drop->y;
    drop->z = drop->oldz = wound_z + ((int)(fx_random()%15)-7)*FRACUNIT;
    drop->vx = FixedMul(speed, finecosine[direction]);
    drop->vy = FixedMul(speed, finesine[direction]);
    drop->vz = (1 + fx_random() % (kind == BLAST || gib ? 14 : 9))*FRACUNIT;
    if (i % 4 == 0) drop->vz = -drop->vz / 2;
    if (i % 9 == 2 && (kind == BLAST || gib || (lethal && damage >= 32))) {
      drop->vx /= 2;
      drop->vy /= 2;
      drop->vz = (15 + (size_roll & 3))*FRACUNIT;
    }
    if (drop->pool) {
      drop->vx = drop->vy = 0;
      drop->vz = -4*FRACUNIT;
      drop->radius = gib ? 6 : 4;
    }
    drop->life = 64;
    drop->color = i % 6 == 0 ? 2 : fx_random() % 2;
    ++spawned;
  }
}

// Compare in surface coordinates. The clipped corners keep diagonal neighbours
// distinct and the wide differences also work at opposite ends of a map.
static int same_impact(fixed_t x, fixed_t y, fixed_t cx, fixed_t cy,
                       fixed_t rx, fixed_t ry) {
  int64_t dx=(int64_t)x-cx, dy=(int64_t)y-cy;
  if (dx<0) dx=-dx;
  if (dy<0) dy=-dy;
  return dx<rx && dy<ry && dx*ry+dy*rx<(int64_t)rx*ry*3/2;
}

static void leave_stain(const drop_t *drop, const sector_t *sector) {
  if (drop->runoff) {
    if (drop->runoff==2) ++ceiling_landings;
    else ++runoff_landed;
    // Repeated drips feed one puddle at the foot of this wall.
    for (unsigned i = 0; i < STAINS; ++i) {
      stain_t *stain = &stains[i];
      if (!stain->runoff || stain->sector != sector || clock-stain->born >= STAIN_LIFE ||
          stain->x != drop->x || stain->y != drop->y) continue;
      if (stain->rx < 14*FRACUNIT) stain->rx += FRACUNIT;
      if (stain->ry < 10*FRACUNIT) stain->ry += FRACUNIT;
      stain->born=clock;
      ++landed;
      return;
    }
  } else if (!drop->pool) {
    for (unsigned i=0;i<STAINS;++i) {
      stain_t *mark=&stains[i];
      if (mark->sector!=sector || mark->runoff || clock-mark->born>=STAIN_LIFE ||
          !same_impact(drop->x,drop->y,mark->x,mark->y,mark->rx,mark->ry)) continue;
      if (!mark->pool) {
        if (mark->rx<16*FRACUNIT) mark->rx+=FRACUNIT/2;
        if (mark->ry<13*FRACUNIT) mark->ry+=FRACUNIT/2;
        mark->born=clock;
      }
      ++landed;
      return;
    }
  }
  // Corpses retain a deposit during a volley that displaces ordinary droplets.
  const unsigned slot = drop->pool ? STAINS - 12 + next_pool++ % 12 : next_stain++ % (STAINS - 12);
  stain_t *stain = &stains[slot];
  stain->x = drop->x;
  stain->y = drop->y;
  stain->rx = (drop->pool ? 26 + 2*drop->radius : 4 + drop->radius + fx_random() % 7) * FRACUNIT;
  stain->ry = (drop->pool ? 20 + 2*drop->radius : 3 + drop->radius + fx_random() % 6) * FRACUNIT;
  stain->sector = sector;
  stain->born = clock;
  stain->pool = drop->pool;
  stain->runoff = drop->runoff;
  if (drop->runoff) {
    stain->rx=6*FRACUNIT;
    stain->ry=4*FRACUNIT;
  }
  stain->shade = drop->pool ? 1 : fx_random() % 3;
  stain->pattern = fx_random();
  ++landed;
}

// A solid subsector boundary can leave the BSP point query in the same
// subsector. Inspect its segs too. Crossing tests use local differences to
// preserve precision across the whole fixed-point map.
static const seg_t *solid_boundary(const subsector_t *sub, fixed_t x, fixed_t y,
                                   fixed_t nx, fixed_t ny, fixed_t z, double *fraction) {
  if (x == nx && y == ny) return 0;
  const seg_t *nearest = NULL;
  const double dx = (double)nx - x, dy = (double)ny - y;
  for (int i = 0; i < sub->numlines; ++i) {
    const seg_t *seg = &segs[sub->firstline + i];
    if (seg->backsector && z > seg->backsector->floorheight &&
        z < seg->backsector->ceilingheight)
      continue;
    const double sx = (double)seg->v2->x - seg->v1->x;
    const double sy = (double)seg->v2->y - seg->v1->y;
    const double tx = (double)seg->v1->x - x, ty = (double)seg->v1->y - y;
    const double det = dx * sy - dy * sx;
    if (det == 0) continue;
    const double a = (tx * sy - ty * sx) / det;
    const double b = (tx * dy - ty * dx) / det;
    if (a > 0 && a <= *fraction && b >= 0 && b <= 1) {
      nearest = seg;
      *fraction = a;
    }
  }
  return nearest;
}

static void leave_wall_mark(const seg_t *seg, const drop_t *drop, double fraction) {
  if (drop->radius < 2 && fx_random() % 3 == 0) return;
  const fixed_t x = drop->x + drop->vx * fraction;
  const fixed_t y = drop->y + drop->vy * fraction;
  const unsigned angle = seg->angle >> ANGLETOFINESHIFT;
  const fixed_t along = seg->offset + FixedMul(x - seg->v1->x, finecosine[angle])
                            + FixedMul(y - seg->v1->y, finesine[angle]);
  const fixed_t z = drop->z + drop->vz * fraction;
  ++wall_landed;
  for (unsigned i=0;i<WALL_MARKS;++i) {
    wall_mark_t *mark=&wall_marks[i];
    if (mark->line!=seg->linedef || mark->side!=seg->sidedef ||
        clock-mark->last_hit>=STAIN_LIFE ||
        !same_impact(along,z,mark->along,mark->z,mark->rx,mark->ry)) continue;
    if (mark->back && (mark->z>=mark->back->ceilingheight)!=(z>=mark->back->ceilingheight))
      continue;
    mark->last_hit=clock;
    if (mark->supply<8 && drop->radius>=3) ++mark->supply;
    return;
  }
  wall_mark_t *mark = &wall_marks[next_wall++ % WALL_MARKS];
  mark->side = seg->sidedef;
  mark->line = seg->linedef;
  mark->along = along;
  mark->z = z;
  mark->rx = (3 + 2*drop->radius + fx_random() % 5) * FRACUNIT;
  mark->ry = (4 + 2*drop->radius + fx_random() % 6) * FRACUNIT;
  mark->born = mark->last_hit = clock;
  mark->pattern = fx_random();
  mark->front=seg->frontsector;
  mark->back=seg->backsector;
  const int runner=(int)(mark->pattern%11)-5;
  const fixed_t offset=runner*mark->rx/16;
  // Move one map unit onto the impacted side, in front of the wall texture.
  mark->drip_x=x+FixedMul(offset,finecosine[angle])+finesine[angle];
  mark->drip_y=y+FixedMul(offset,finesine[angle])-finecosine[angle];
  mark->supply=drop->radius>=3 ? 3+drop->radius : 0;
  if (R_PointInSubsector(mark->drip_x,mark->drip_y)->sector!=mark->front)
    mark->supply=0;
  mark->next_drip=clock+8+(mark->pattern&15);
}

// A run on an upper portal wall ends at its lower lip. A free droplet
// continues down the front side to the current floor, including on lifts.
static fixed_t runoff_length(const wall_mark_t *mark) {
  fixed_t bottom=mark->front->floorheight;
  if (mark->back && mark->back->ceilingheight>mark->back->floorheight) {
    if (mark->z>=mark->back->ceilingheight) {
      if (mark->back->ceilingheight>bottom) bottom=mark->back->ceilingheight;
    } else if (mark->z>mark->back->floorheight) return 0;
  }
  const int64_t available=(int64_t)mark->z-bottom;
  if (available<=0 || mark->z>mark->front->ceilingheight) return 0;
  unsigned age=clock-mark->born;
  if(age>210)age=210;
  const fixed_t length=mark->ry/2+age*(FRACUNIT+FRACUNIT/4);
  return length<available ? length : (fixed_t)available;
}

static void tick_wall_drips(void) {
  unsigned released=0;
  for (unsigned i=0;i<WALL_MARKS && released<2;++i) {
    wall_mark_t *mark=&wall_marks[runoff_cursor++%WALL_MARKS];
    if (!mark->supply || clock-mark->last_hit>210 || (int32_t)(clock-mark->next_drip)<0)
      continue;
    const fixed_t length=runoff_length(mark);
    if (!length || R_PointInSubsector(mark->drip_x,mark->drip_y)->sector!=mark->front) {
      mark->supply=0;
      continue;
    }
    const fixed_t z=mark->z-length;
    drop_t *drop=&drops[next_drop++%DROPS];
    *drop=(drop_t){.x=mark->drip_x, .oldx=mark->drip_x, .y=mark->drip_y,
                   .oldy=mark->drip_y, .z=z, .oldz=z, .vz=-FRACUNIT/2,
                   .life=240, .radius=2, .color=1, .runoff=1};
    --mark->supply;
    mark->next_drip=clock+15+(clock-mark->last_hit)/5+(mark->pattern%7);
    ++released;
    ++spawned;
    ++runoff_spawned;
  }
}

// These vanilla animated flats represent liquids. Drops vanish into them
// instead of growing a solid decal; sector lighting/damage alone is not
// evidence that a flat is liquid.
static int accepts_deposit(int flat) {
  if (flat==skyflatnum || flat<0 || flat>=numlumps-firstflat) return 0;
  const char *name=lumpinfo[firstflat+flat].name;
  // Limit exclusions to the stock animated liquid frame names. For
  // example SLIME13 is a solid tech flat, despite sharing the prefix.
  static const struct { const char *prefix; int prefix_length, last; } liquids[] = {
    {"NUKAGE",6,3}, {"FWATER",6,4}, {"SWATER",6,4}, {"LAVA",4,4}, {"BLOOD",5,3}
  };
  for (unsigned i=0;i<sizeof(liquids)/sizeof(liquids[0]);++i) {
    const int n=liquids[i].prefix_length;
    if (!strncmp(name,liquids[i].prefix,n) && name[n]>='1' &&
        name[n]<='0'+liquids[i].last && name[n+1]=='\0') return 0;
  }
  if (!strncmp(name,"SLIME",5) && name[7]=='\0') {
    if (name[5]=='0' && name[6]>='1' && name[6]<='9') return 0;
    if (name[5]=='1' && name[6]>='0' && name[6]<='2') return 0;
  }
  return 1;
}

static void strike_ceiling(const drop_t *drop, const sector_t *sector, fixed_t x, fixed_t y) {
  if (!accepts_deposit(sector->ceilingpic) || sector->ceilingheight<=sector->floorheight)
    return;
  unsigned slot;
  for (slot=0;slot<CEILING_MARKS;++slot) {
    stain_t *mark=&ceiling_marks[slot];
    if (mark->sector==sector && clock-mark->born<CEILING_LIFE &&
        same_impact(x,y,mark->x,mark->y,mark->rx,mark->ry)) break;
  }
  if (slot==CEILING_MARKS) {
    slot=next_ceiling++%CEILING_MARKS;
    const fixed_t radius=(4+2*drop->radius)*FRACUNIT;
    ceiling_marks[slot]=(stain_t){.x=x,.y=y,.rx=radius,.ry=radius*3/4,
      .sector=sector,.born=clock,.shade=1,.pattern=fx_random()};
    ceiling_emitters[slot].supply=0;
    ceiling_emitters[slot].next=clock+8+(ceiling_marks[slot].pattern%15);
  } else {
    stain_t *mark=&ceiling_marks[slot];
    if (mark->rx<22*FRACUNIT) mark->rx+=FRACUNIT;
    if (mark->ry<16*FRACUNIT) mark->ry+=FRACUNIT;
    mark->born=clock;
  }
  unsigned supply=ceiling_emitters[slot].supply+1+drop->radius/2;
  ceiling_emitters[slot].supply=supply<8?supply:8;
  ++ceiling_hits;
}

static void tick_ceiling_drips(void) {
  // Service at most one emitter per tic, rotating priority under heavy fire.
  for (unsigned i=0;i<CEILING_MARKS;++i) {
    const unsigned slot=ceiling_cursor++%CEILING_MARKS;
    const stain_t *mark=&ceiling_marks[slot];
    if (!ceiling_emitters[slot].supply || clock-mark->born>210 ||
        (int32_t)(clock-ceiling_emitters[slot].next)<0) continue;
    const sector_t *sector=mark->sector;
    if (!accepts_deposit(sector->ceilingpic) ||
        (int64_t)sector->ceilingheight-sector->floorheight<3*FRACUNIT) {
      ceiling_emitters[slot].supply=0;
      continue;
    }
    const fixed_t z=sector->ceilingheight-2*FRACUNIT;
    drop_t *drop=&drops[next_drop++%DROPS];
    *drop=(drop_t){.x=mark->x,.oldx=mark->x,.y=mark->y,.oldy=mark->y,
      .z=z,.oldz=z,.vz=-FRACUNIT/2,.radius=1,.color=1,.life=240,.runoff=2};
    --ceiling_emitters[slot].supply;
    ceiling_emitters[slot].next=clock+16+(clock-mark->born)/5+mark->pattern%9;
    ++ceiling_drops;
    ++spawned;
    break;
  }
}

void FS32_BloodTick(void) {
  if (!enabled) return;
  ++clock;
  if (next_wall) tick_wall_drips();
  if (next_ceiling) tick_ceiling_drips();
  for (int i = 0; i < DROPS + MIST_PUFFS; ++i) {
    drop_t *drop = &drops[i];
    const int mist = i >= DROPS;
    if (!drop->life || !--drop->life) continue;
    drop->oldx = drop->x;
    drop->oldy = drop->y;
    drop->oldz = drop->z;
    const fixed_t nx = drop->x + drop->vx, ny = drop->y + drop->vy;
    const fixed_t nz = drop->z + drop->vz;
    const subsector_t *oldsub = R_PointInSubsector(drop->x, drop->y);
    const subsector_t *newsub = R_PointInSubsector(nx, ny);
    double fraction = 1;
    const seg_t *hit = solid_boundary(oldsub, drop->x, drop->y, nx, ny, nz, &fraction);
    if (hit) {
      if (!mist) leave_wall_mark(hit, drop, fraction);
      drop->vx = drop->vy = 0;
    } else if (newsub != oldsub && solid_boundary(newsub, drop->x, drop->y, nx, ny, nz, &fraction)) {
      drop->vx = drop->vy = 0;
    } else {
      drop->x = nx;
      drop->y = ny;
    }
    const sector_t *sector = R_PointInSubsector(drop->x, drop->y)->sector;
    drop->vx -= drop->vx/18;
    drop->vy -= drop->vy/18;
    drop->z = nz;
    if (mist) drop->vz -= drop->vz / 5;
    else drop->vz -= FRACUNIT * 3 / 4;
    if (drop->z >= sector->ceilingheight) {
      if (sector->ceilingpic==skyflatnum) { drop->life=0; continue; }
      if (!mist && !drop->runoff && nz>drop->oldz && drop->oldz<sector->ceilingheight) {
        const int64_t height=(int64_t)sector->ceilingheight-drop->oldz;
        const int64_t travel=(int64_t)nz-drop->oldz;
        const fixed_t x=drop->oldx+((int64_t)drop->x-drop->oldx)*height/travel;
        const fixed_t y=drop->oldy+((int64_t)drop->y-drop->oldy)*height/travel;
        if (R_PointInSubsector(x,y)->sector==sector) {
          strike_ceiling(drop,sector,x,y);
          drop->life=0;
          continue;
        }
      }
      drop->z = sector->ceilingheight - FRACUNIT;
      drop->vz = -FRACUNIT;
    }
    if (drop->z <= sector->floorheight) {
      if (!mist && (drop->runoff!=2 || accepts_deposit(sector->floorpic)) && (drop->runoff || drop->pool || fx_random() % 3 != 0)) leave_stain(drop, sector);
      drop->life = 0;
    }
  }
}

static fixed_t lerp(fixed_t old, fixed_t now) {
  return old + (((int64_t)now - old) * fs32_fraction >> FRACBITS);
}

static int project(fixed_t x, fixed_t y, int64_t *side, int64_t *depth) {
  int64_t dx = (int64_t)x - viewx, dy = (int64_t)y - viewy;
  *depth = (dx * viewcos + dy * viewsin) >> FRACBITS;
  *side = (dx * viewsin - dy * viewcos) >> FRACBITS;
  return *depth >= 4 * FRACUNIT && *depth < DRAW_DISTANCE;
}

static int project_x(int64_t side, int64_t depth) {
  return (centerxfrac + side * projection / depth) >> FRACBITS;
}

static int project_y(fixed_t z, int64_t depth) {
  return (centeryfrac - ((int64_t)z - viewz) * (projection << detailshift) / depth) >> FRACBITS;
}

static void prepare_marks(const stain_t *marks, unsigned count, span_bounds_t *bounds,
                          uint64_t *rows, int ceiling) {
  memset(rows,0,sizeof(uint64_t)*SCREENHEIGHT);
  for (unsigned i = 0; i < count; ++i) {
    const stain_t *stain = &marks[i];
    if (!stain->sector || clock-stain->born >= (ceiling?CEILING_LIFE:STAIN_LIFE)) continue;
    const fixed_t plane=ceiling?stain->sector->ceilingheight:stain->sector->floorheight;
    if (ceiling ? (plane<=viewz || !accepts_deposit(stain->sector->ceilingpic)) : plane>=viewz) continue;

    int64_t side, depth;
    project(stain->x, stain->y, &side, &depth);
    const int radius = stain->rx + stain->ry;
    if (depth + radius < 4 * FRACUNIT || depth - radius > DRAW_DISTANCE)
      continue;
    int left = 0, right = viewwidth - 1, first = ceiling ? 0 : centery+1, last = ceiling ? centery-1 : viewheight-1;
    if (depth > radius + 4 * FRACUNIT) {
      int x0 = project_x(side - radius, depth - radius);
      int x1 = project_x(side - radius, depth + radius);
      int x2 = project_x(side + radius, depth - radius);
      int x3 = project_x(side + radius, depth + radius);
      left = (x0 < x1 ? x0 : x1) - 2;
      right = (x2 > x3 ? x2 : x3) + 2;
      if (left < 0) left = 0;
      if (right >= viewwidth) right = viewwidth - 1;
      if (left > right) continue;
      int near_y=project_y(plane,depth-radius), far_y=project_y(plane,depth+radius);
      int lo=(ceiling?near_y:far_y)-2, hi=(ceiling?far_y:near_y)+2;
      if (lo>first) first=lo;
      if (hi<last) last=hi;
    }
    bounds[i] = (span_bounds_t){left, right};
    for (int row = first; row <= last; ++row)
      rows[row] |= UINT64_C(1) << i;
  }
}

static void prepare_splash_masks(void);

void FS32_BloodPrepare(void) {
  if (!enabled) return;
  if (!palette_ready) choose_colors();
  if (next_stain || next_pool || next_wall || next_ceiling) prepare_splash_masks();
  prepare_marks(stains,STAINS,bounds,stain_rows,0);
  if (next_ceiling) prepare_marks(ceiling_marks,CEILING_MARKS,ceiling_bounds,ceiling_rows,1);
}

static void ink(int x, int y, byte color) {
  byte *dest = ylookup[y] + columnofs[x << detailshift];
  dest[0] = color;
  if (detailshift) dest[1] = color;
  ++rendered;
}

// Both colors are already lit. Blend in the mounted IWAD's palette and memoize
// the resulting index, preserving surface detail with no true-color scanout.
static void stain_ink(int x, int y, byte pigment, unsigned coverage) {
  if (coverage==16) {
    ink(x,y,pigment);
    return;
  }
  const byte base = ylookup[y][columnofs[x << detailshift]];
  const unsigned key = (coverage << 16) | (pigment << 8) | base;
  const unsigned slot = (key * 0x9e3779b9u) >> (32 - BLEND_CACHE_BITS);
  uint32_t cached = blend_cache[slot];
  if ((cached >> 8) != key) {
    const byte *a = blood_palette + pigment*3, *b = blood_palette + base*3;
    int r = (a[0]*coverage + b[0]*(16-coverage) + 8) / 16;
    int g = (a[1]*coverage + b[1]*(16-coverage) + 8) / 16;
    int blue = (a[2]*coverage + b[2]*(16-coverage) + 8) / 16;
    int closest = 3*256*256;
    unsigned result = pigment;
    for (unsigned i=0;i<256;++i) {
      int dr = r-blood_palette[3*i], dg = g-blood_palette[3*i+1], db = blue-blood_palette[3*i+2];
      int distance = dr*dr+dg*dg+db*db;
      if (distance < closest) {
        result=i;
        closest=distance;
        if (!distance) break;
      }
    }
    blend_cache[slot]=cached=(key<<8)|result;
  }
  ink(x,y,(byte)cached);
}

// Generate connected irregular blotches and a few separate droplets once.
// Each decal samples a stable mask in surface space.
static void prepare_splash_masks(void) {
  if (splash_masks_ready) return;
  for (unsigned i=0;i<SPLASH_VARIANTS;++i) {
    struct { int x, y, radius; } lobe[8]={{0,0,12+(int)(i%4)}};
    unsigned state = 0xa7b6853du ^ (i * 0x9e3779b9u);
    const unsigned angle=(i*13%SPLASH_VARIANTS)*FINEANGLES/SPLASH_VARIANTS;
    const int ax=finecosine[angle], ay=finesine[angle];
    for (unsigned j=1;j<8;++j) {
      state=state*1664525u+1013904223u;
      // Two shoulders draw pigment out from the core. Ahead of them the
      // fan breaks into beads, with one smaller kick on the opposite side.
      const int forward=j<3 ? 4+(int)j*4 : j==7 ? -22 : 19+(int)((state>>12)%10);
      const int across=j<3 ? (j==1 ? -6 : 3) : (int)((state>>21)%27)-13;
      lobe[j].x=(forward*ax-across*ay)/FRACUNIT;
      lobe[j].y=(forward*ay+across*ax)/FRACUNIT;
      lobe[j].radius=j<3 ? 10-(int)j*2 : 2+(int)((state>>8)%4);
    }
    const int lean=(int)(i%7)-3;
    for (int v=-SPLASH_RADIUS;v<=SPLASH_RADIUS;++v) {
      for (int u=-SPLASH_RADIUS;u<=SPLASH_RADIUS;++u) {
        const int x=u+v*lean/8+(v*v-u*u)/170;
        const int y=v+u*(3-(int)(i%5))/9+u*v/150;
        int strength=0;
        for (unsigned j=0;j<8;++j) {
          const int dx=x-lobe[j].x, dy=y-lobe[j].y;
          const int radius=lobe[j].radius;
          const int distance=dx*dx+dy*dy;
          if (distance>=radius*radius) continue;
          strength=1;
          if (distance*4<radius*radius*3) {
            strength=2;
            break;
          }
        }
        splash_masks[i][v+SPLASH_RADIUS][u+SPLASH_RADIUS]=strength;
      }
    }
  }
  splash_masks_ready=1;
}

static int splash(int u, int v, unsigned seed) {
  const unsigned mask=(seed>>20)%SPLASH_VARIANTS;
  return splash_masks[mask][v+SPLASH_RADIUS][u+SPLASH_RADIUS];
}

void FS32_BloodFloor(fixed_t worldz, int y, int x1, int x2) {
  if (!enabled || y==centery) return;
  const int ceiling = y<centery;
  if (ceiling && !next_ceiling) return;
  const stain_t *marks=ceiling?ceiling_marks:stains;
  const span_bounds_t *limits=ceiling?ceiling_bounds:bounds;
  uint64_t candidates = ceiling?ceiling_rows[y]:stain_rows[y];
  while (candidates) {
    int i = __builtin_ctzll(candidates);
    candidates &= candidates - 1;
    const stain_t *stain = &marks[i];
    if ((ceiling?stain->sector->ceilingheight:stain->sector->floorheight)!=worldz) continue;
    int left = limits[i].left > x1 ? limits[i].left : x1;
    int right = limits[i].right < x2 ? limits[i].right : x2;
    if (left > right) continue;

    int64_t x = (int64_t)ds_xfrac + (int64_t)ds_xstep * (left - x1) - stain->x;
    int64_t y = -(int64_t)ds_yfrac - (int64_t)ds_ystep * (left - x1) - stain->y;
    const unsigned age=clock-stain->born;
    const int growth=stain->pool && age<42 ? 22+age/2 : 43;
    const fixed_t rx=(int64_t)stain->rx*growth/43, ry=(int64_t)stain->ry*growth/43;
    const int shade = 1+(stain->shade==2)+(age>=90);
    for (int column = left; column <= right; ++column, x += ds_xstep, y -= ds_ystep) {
      if (x < -rx || x > rx || y < -ry || y > ry) continue;
      const int u = x * SPLASH_RADIUS / rx, v = y * SPLASH_RADIUS / ry;
      const int shape=splash(u,v,stain->pattern);
      if (shape && R_PointInSubsector(stain->x + x, stain->y + y)->sector == stain->sector) {
        stain_ink(column,ds_y,ds_colormap[colors[shape==2 ? 2+(age>=90) : shade]],
                  shape==2 ? 16 : 10);
        if (ceiling) ++ceiling_pixels; else ++floor_pixels;
      }
    }
  }
}

void FS32_BloodWallBegin(const seg_t *seg) {
  wall_count = 0;
  if (!enabled || !next_wall) return;
  for (int i = 0; i < WALL_MARKS; ++i) {
    const wall_mark_t *mark = &wall_marks[i];
    if (mark->line == seg->linedef && mark->side == seg->sidedef &&
        clock - mark->last_hit < STAIN_LIFE)
      wall_visible[wall_count++] = mark;
  }
}

void FS32_BloodWall(fixed_t along, fixed_t scale) {
  if (!wall_count) return;
  for (unsigned i = 0; i < wall_count; ++i) {
    const wall_mark_t *mark = wall_visible[i];
    const int64_t dx = (int64_t)along - mark->along;
    if (dx < -mark->rx || dx > mark->rx) continue;
    const int mask_u = dx * SPLASH_RADIUS / mark->rx;
    const int64_t center = centeryfrac - (((int64_t)mark->z - viewz) * scale >> FRACBITS);
    const fixed_t height = FixedMul(mark->ry, scale);
    if (!height) continue;
    int first = (center - height) >> FRACBITS;
    const int age = clock - mark->born;
    const int drip = age < 45 ? age : 45;
    const int runner = (int)(mark->pattern%11)-5;
    const int offset = mask_u-2*runner;
    const int side_runner = runner<0 ? runner+7 : runner-7;
    const int side_run = (mark->pattern&8) && mask_u==2*side_runner;
    const int long_trail = mark->rx>=9*FRACUNIT && (offset*offset<=1 || side_run);
    fixed_t length = long_trail ? runoff_length(mark) : 0;
    if (side_run) length=(int64_t)length*(9+(mark->pattern&7))/24;
    int64_t end = center+height+(int64_t)height*drip/32;
    const int64_t tip=center+((int64_t)length*scale>>FRACBITS);
    if (tip>end) end=tip;
    int last=end>>FRACBITS;
    if (first < dc_yl) first = dc_yl;
    if (last > dc_yh) last = dc_yh;
    const unsigned dry = clock - mark->last_hit >= 90;
    for (int y = first; y <= last; ++y) {
      const int v = (((int64_t)y * FRACUNIT - center) * 16) / height;
      const int mask_v = (((int64_t)y * FRACUNIT - center) * SPLASH_RADIUS) / height;
      const int shape = mask_v >= -SPLASH_RADIUS && mask_v <= SPLASH_RADIUS
        ? splash(mask_u,mask_v,mark->pattern) : 0;
      const int trail = v>3 && (long_trail && (int64_t)y*FRACUNIT<=tip ||
                               v<12+drip/2 && offset*offset<(v<12?5:2));
      if (shape || trail) {
        const int thick=shape==2 || (trail && !side_run && offset*offset<=1);
        const int shade=1+dry+thick;
        stain_ink(dc_x,y,dc_colormap[colors[shade]],thick ? 16 : 10);
        ++wall_pixels;
      }
    }
  }
}

int FS32_BloodSprites(vissprite_t *sprites) {
  if (!enabled) return 0;
  int count = 0;
  // Reserve a small share of the visible list for recent impact clouds.
  const unsigned mist_count = next_mist < MIST_PUFFS ? next_mist : MIST_PUFFS;
  const unsigned drop_count = next_drop < DROPS ? next_drop : DROPS;
  for (unsigned i = 0; i < mist_count + drop_count && count < FS32_BLOOD_VISIBLE; ++i) {
    const int mist = i < mist_count;
    const unsigned slot = mist ? DROPS + (next_mist - 1 - i) % MIST_PUFFS :
                                 (next_drop - 1 - (i - mist_count)) % DROPS;
    const drop_t *drop = &drops[slot];
    if (!drop->life) continue;
    const fixed_t x = lerp(drop->oldx, drop->x), y = lerp(drop->oldy, drop->y);
    const fixed_t z = lerp(drop->oldz, drop->z);
    int64_t side, depth;
    if (!project(x, y, &side, &depth)) continue;
    const int cx = project_x(side, depth), cy = project_y(z, depth);
    fixed_t scale = ((int64_t)projection << FRACBITS) / depth;
    const fixed_t world_radius = (drop->radius + (mist ? MIST_LIFE-drop->life : 0))*FRACUNIT;
    int radius = FixedMul(scale,world_radius) >> FRACBITS;
    const unsigned seed=slot*2654435761u;
    // Collision radius determines the deposited volume. In flight even the
    // heavier drops read as narrow slivers against a 320-pixel-wide view.
    if (!mist) radius=(radius+2)/4;
    const int limit = mist ? 20 : 2;
    if (radius < 1) radius = 1;
    if (radius > limit) radius = limit;
    int tx = 0, ty = 0;
    int64_t os, od;
    if (!mist && project(x-drop->vx/2,y-drop->vy/2,&os,&od)) {
      tx = project_x(os,od)-cx;
      ty = project_y(z-drop->vz/2,od)-cy;
      const int extent=abs(tx)>abs(ty)?abs(tx):abs(ty);
      const int limit=drop->runoff ? 6 : 5+(int)(seed>>29);
      if (extent>limit) {
        tx=tx*limit/extent;
        ty=ty*limit/extent;
      }
    }
    if (!mist && !tx && !ty && radius==2) {
      // A close, head-on trajectory has no measurable screen direction.
      // Use a stable chipped fleck instead of an expanding round billboard.
      tx=(seed&2)?2:-2;
      ty=(seed&4)?1:-1;
    }
    const int left = cx-radius+(tx<0?tx:0), right = cx+radius+(tx>0?tx:0);
    if (right < 0 || left >= viewwidth || cy+radius+(ty>0?ty:0)<0 ||
        cy-radius+(ty<0?ty:0)>=viewheight) continue;
    tails[count] = (tail_t){tx,ty,mist ? drop->life : 0,seed};
    vissprite_t *sprite = &sprites[count];
    sprite->patch = -1-count++;
    sprite->x1 = left < 0 ? 0 : left;
    sprite->x2 = right >= viewwidth ? viewwidth - 1 : right;
    sprite->scale = scale << detailshift;
    sprite->gx = x;
    sprite->gy = y;
    sprite->gz = z - world_radius;
    sprite->gzt = z + world_radius;
    sprite->startfrac = cx;
    sprite->texturemid = cy;
    sprite->xiscale = radius;
    sprite->mobjflags = drop->color;
    int light = (R_PointInSubsector(x, y)->sector->lightlevel >> LIGHTSEGSHIFT) + extralight;
    int distance = sprite->scale >> LIGHTSCALESHIFT;
    if (light < 0) light = 0;
    if (light >= LIGHTLEVELS) light = LIGHTLEVELS - 1;
    if (distance >= MAXLIGHTSCALE) distance = MAXLIGHTSCALE - 1;
    sprite->colormap = fixedcolormap ? fixedcolormap : scalelight[light][distance];
  }
  return count;
}

void FS32_BloodDraw(const vissprite_t *sprite) {
  const int center = sprite->startfrac, cy = sprite->texturemid, radius = sprite->xiscale;
  const tail_t tail = tails[-1-sprite->patch];
  const int length = tail.dx*tail.dx + tail.dy*tail.dy;
  for (int x = sprite->x1; x <= sprite->x2; ++x) {
    int first = cy - radius + (tail.dy<0 ? tail.dy : 0);
    int last = cy + radius + (tail.dy>0 ? tail.dy : 0);
    if (first <= mceilingclip[x]) first = mceilingclip[x] + 1;
    if (last >= mfloorclip[x]) last = mfloorclip[x] - 1;
    for (int y = first; y <= last; ++y) {
      const int dx=x-center, dy=y-cy;
      if (tail.mist) {
        const int cross=dy+(tail.seed&1 ? dx/3 : -dx/3);
        const int squared = dx*dx + 2*cross*cross;
        if (squared >= radius*radius) continue;
        unsigned grain = (unsigned)(dx + 20)*0x045d9f3bu ^ (unsigned)(dy+20)*0x119de1f3u ^ tail.seed;
        grain ^= grain >> 16;
        const unsigned density = 7 * tail.mist * (radius*radius-squared) / (radius*radius);
        if ((grain&255) < density)
          stain_ink(x,y,sprite->colormap[colors[1+((grain>>8)&1)]],9);
        continue;
      }
      const int along=dx*tail.dx+dy*tail.dy;
      if (along<0 || along>length) continue;
      if (!length && (dx || dy)) continue;
      const int cross=dx*tail.dy-dy*tail.dx;
      const int width=radius==2 && along*2<length ? 18 : 11;
      if (cross*cross*256>length*width*width) continue;
      // A short break near the tail separates a bead from the main filament.
      if ((tail.seed&1) && length>=36 && along*3>length*2 && along*6<length*5) continue;
      const int shade=1+(sprite->mobjflags!=0)+(length && along*3>length*2);
      ink(x, y, sprite->colormap[colors[shade]]);
    }
  }
}
