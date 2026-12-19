"""Reject targets behind dormant actors before walking the sight BSP."""


def optimize_sight_fov(src):
    def replace(name, old, new):
        path = src / name
        source = path.read_text(encoding="utf-8")
        if source.count(old) != 1:
            raise ValueError(f"Cannot locate sight field-of-view hook in {name}")
        path.write_text(source.replace(old, new), encoding="utf-8")

    replace("p_local.h", "boolean P_CheckSight(mobj_t *t1, mobj_t *t2);", """\
boolean P_CheckSight(mobj_t *t1, mobj_t *t2);
boolean N32_CheckSightForLook(mobj_t *t1, mobj_t *t2);""")

    # cache_point_angles has already staged the original exact angle mapping.
    # Expose the relative-coordinate entry while retaining the render entry.
    replace("r_main.c", """\
angle_t R_PointToAngle(fixed_t x, fixed_t y) {
  enum { ANGLE_CACHE_SIZE = 512 };""", """\
angle_t N32_PointAngleDelta(fixed_t x, fixed_t y) {
  enum { ANGLE_CACHE_SIZE = 512 };""")
    replace("r_main.c", """\
  x -= viewx;
  y -= viewy;
  const unsigned ux = (unsigned)x, uy = (unsigned)y;""", """\
  const unsigned ux = (unsigned)x, uy = (unsigned)y;""")
    replace("r_main.c", """\
angle_t R_PointToAngle2(fixed_t x1, fixed_t y1, fixed_t x2, fixed_t y2) {""", """\
angle_t R_PointToAngle(fixed_t x, fixed_t y) {
  return N32_PointAngleDelta(x - viewx, y - viewy);
}

angle_t R_PointToAngle2(fixed_t x1, fixed_t y1, fixed_t x2, fixed_t y2) {""")

    replace("p_enemy.c", """\
  player_t *player;
  sector_t *sector;
  angle_t an;
  fixed_t dist;

  sector = actor->subsector->sector;
""", """\
  player_t *player;
""")
    replace("p_enemy.c", """\
    if (!P_CheckSight(actor, player->mo)) {
      continue; // out of sight
    }

    if (!allaround) {
      an = R_PointToAngle2(actor->x, actor->y, player->mo->x, player->mo->y) -
           actor->angle;

      if (an > ANG90 && an < ANG270) {
        dist =
            P_AproxDistance(player->mo->x - actor->x, player->mo->y - actor->y);
        // if real close, react anyway
        if (dist > MELEERANGE) {
          continue; // behind back
        }
      }
    }""", """\
    if (allaround ? !P_CheckSight(actor, player->mo)
                  : !N32_CheckSightForLook(actor, player->mo)) {
      continue;
    }""")

    replace("p_sight.c", "boolean P_CheckSight(mobj_t *t1, mobj_t *t2) {", """\
extern angle_t N32_PointAngleDelta(fixed_t dx, fixed_t dy);

static boolean CheckSight(mobj_t *t1, mobj_t *t2, boolean check_fov) {""")
    replace("p_sight.c", """\
  validcount++;

  sightzstart""", """\
  validcount++;

  if (check_fov) {
    const fixed_t dx = t2->x - t1->x, dy = t2->y - t1->y;
    const angle_t angle = N32_PointAngleDelta(dx, dy) - t1->angle;
    if (angle > ANG90 && angle < ANG270 && P_AproxDistance(dx, dy) > MELEERANGE) {
      return false;
    }
  }

  sightzstart""")
    replace("p_sight.c", """\
  return P_CrossBSPNode(numnodes - 1);
}""", """\
  const boolean visible = P_CrossBSPNode(numnodes - 1);
  if (visible && check_fov) {
    // R_PointToAngle2 used this origin in the original successful scan.
    viewx = t1->x;
    viewy = t1->y;
  }
  return visible;
}

boolean P_CheckSight(mobj_t *t1, mobj_t *t2) {
  return CheckSight(t1, t2, false);
}

boolean N32_CheckSightForLook(mobj_t *t1, mobj_t *t2) {
  return CheckSight(t1, t2, true);
}""")
