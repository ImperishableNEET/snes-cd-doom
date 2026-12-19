"""Replay-verified guest caches from phases 26 and 31."""


def replace(text, before, after):
    if text.count(before) != 1:
        raise ValueError(f"Guest cache anchor is absent or ambiguous: {before}")
    return text.replace(before, after, 1)


PAIR = """  angle1 = R_PointToAngle((&vertexes[line->v1])->x, (&vertexes[line->v1])->y);
  angle2 = R_PointToAngle((&vertexes[line->v2])->x, (&vertexes[line->v2])->y);"""
CLEAR = "void R_ClearClipSegs(void) {"

DECLARATIONS = """
typedef struct {
  fixed_t x1, y1, eye, x2, y2, z2, height;
  int s1, s2;
  boolean result, valid;
} pts_sight_entry;
static pts_sight_entry previous_sight;

void PTS_InvalidateSight(void) {
  previous_sight.valid = false;
}
"""


def sight(source, _):
    body = source.read_text(encoding="utf-8")
    marker = "boolean P_CheckSight(mobj_t *t1, mobj_t *t2) {"
    body = replace(body, marker, DECLARATIONS + "\n" + marker)
    body = replace(body, "  topslope = (t2->z + t2->height) - sightzstart;", """
  if (previous_sight.valid &&
      previous_sight.x1 == t1->x && previous_sight.y1 == t1->y &&
      previous_sight.eye == sightzstart &&
      previous_sight.x2 == t2->x && previous_sight.y2 == t2->y &&
      previous_sight.z2 == t2->z && previous_sight.height == t2->height &&
      previous_sight.s1 == s1 && previous_sight.s2 == s2) {
    return previous_sight.result;
  }
  topslope = (t2->z + t2->height) - sightzstart;""")
    return replace(body, "  return P_CrossBSPNode(numnodes - 1);", """  const boolean result = P_CrossBSPNode(numnodes - 1);
  previous_sight = (pts_sight_entry){
    t1->x, t1->y, sightzstart, t2->x, t2->y, t2->z, t2->height, s1, s2, result, true
  };
  return result;""")


def reset(anchor):
    def stage(source, _):
        body = source.read_text(encoding="utf-8")
        return replace(body, anchor, "extern void PTS_InvalidateSight(void);\n" + anchor +
                       "\n  PTS_InvalidateSight();")
    return stage


def planes(source, _):
    body = source.read_text(encoding="utf-8")
    signature = """result_e T_MovePlane(sector_t *sector, fixed_t speed, fixed_t dest,
                     boolean crush, int floorOrCeiling, int direction) {"""
    body = replace(body, signature, "static " + signature.replace("T_MovePlane", "PTS_MovePlane"))
    end = body.index("\n}\n", body.index("static result_e PTS_MovePlane")) + 2
    return body[:end] + """

extern void PTS_InvalidateSight(void);
""" + signature + """
  PTS_InvalidateSight();
  const result_e result = PTS_MovePlane(sector, speed, dest, crush, floorOrCeiling, direction);
  PTS_InvalidateSight();
  return result;
}
""" + body[end:]


def angle(source, _=None):
    body = source.read_text(encoding="utf-8")
    cache = """
enum { PTS_VERTEX_CACHE_ENTRIES = 64 };
static unsigned pts_vertex_generation;
static unsigned pts_vertex_key[PTS_VERTEX_CACHE_ENTRIES];
static angle_t pts_vertex_angle[PTS_VERTEX_CACHE_ENTRIES];

static inline angle_t PTS_VertexAngle(unsigned index) {
  // The low 16 bits are the compact seg vertex index. Clearing the keys
  // on generation wrap keeps an old frame from looking like a cache hit.
  const unsigned key = pts_vertex_generation | index;
  const unsigned slot = index & (PTS_VERTEX_CACHE_ENTRIES - 1);
  if (pts_vertex_key[slot] == key) return pts_vertex_angle[slot];
  const angle_t angle = R_PointToAngle(vertexes[index].x, vertexes[index].y);
  pts_vertex_angle[slot] = angle;
  pts_vertex_key[slot] = key;
  return angle;
}

"""
    advance = """
  pts_vertex_generation += 65536u;
  if (!pts_vertex_generation) {
    for (unsigned i = 0; i < PTS_VERTEX_CACHE_ENTRIES; ++i) pts_vertex_key[i] = 0;
    pts_vertex_generation = 65536u;
  }"""
    body = replace(body, CLEAR, cache + CLEAR + advance)
    return replace(body, PAIR, """  angle1 = PTS_VertexAngle(line->v1);
  angle2 = PTS_VertexAngle(line->v2);""")


def patches():
    return {
        "r_bsp": angle,
        "p_sight": sight,
        "p_floor": planes,
        "p_setup": reset("void P_SetupLevel(int episode, int map, int playermask, skill_t skill) {"),
        "p_saveg": reset("void P_UnArchiveWorld(void) {"),
    }


def apply(source_dir):
    for unit, transform in patches().items():
        path = source_dir / (unit + ".c")
        path.write_text(transform(path, None), encoding="utf-8")
