#ifndef FS32_BLOOD_H
#define FS32_BLOOD_H

#include "p_mobj.h"
#include "r_defs.h"

#define FS32_BLOOD_VISIBLE 96

void FS32_BloodDamage(const mobj_t *target, const mobj_t *inflictor, const mobj_t *source, int damage);
void FS32_BloodReset(void);
void FS32_BloodTick(void);
void FS32_BloodPrepare(void);
void FS32_BloodFloor(fixed_t worldz, int y, int x1, int x2);
void FS32_BloodWallBegin(const seg_t *seg);
void FS32_BloodWall(fixed_t along, fixed_t scale);
int FS32_BloodSprites(vissprite_t *sprites);
void FS32_BloodDraw(const vissprite_t *sprite);

#endif
