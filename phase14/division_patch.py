"""Specialize exact divisions used during world projection."""
import re

from raster import edit


DIVISIONS = """#include "pts_cosine_inverse.h"

// For a positive octant where y <= x, the old FixedDiv result is
// in [0, FRACUNIT]. Truncating it again gives floor(y * 2048 / x).
static unsigned PTS_DistanceSlope(unsigned y, unsigned x) {
  if (y < (1u << 21)) return (y << 11) / x;
  // Shift the denominator down to fit the numerator in a word.
  // q <= 2048, so truncating the denominator biases q by at most one.
  unsigned q = (y << 1) / (x >> 10);
  return q - ((uint64_t)q * x > ((uint64_t)y << 11));
}

static fixed_t PTS_DistanceCosine(unsigned x, unsigned angle) {
  const unsigned cosine = finesine[angle];
  if ((x >> 14) >= cosine) return INT32_MAX;
  const unsigned inverse = pts_cosine_inverse[angle - FINEANGLES / 4];
  // Flooring the reciprocal underestimates by less than one because
  // x < 2^31. Correct once, then retain FixedDiv's positive saturation.
  unsigned q = (uint64_t)x * inverse >> 31;
  q += (uint64_t)(q + 1u) * cosine <= ((uint64_t)x << 16);
  return q > INT32_MAX ? INT32_MAX : (fixed_t)q;
}

static fixed_t PTS_ScaleDivision(fixed_t n, fixed_t d) {
  if (n <= 65535 || n >= (1 << 24) || d < (1 << 24)) return FixedDiv(n, d);
  unsigned q = ((unsigned)n << 8) / ((unsigned)d >> 8);
  return q - ((uint64_t)q * (unsigned)d > ((uint64_t)(unsigned)n << 16));
}

"""


def apply(src, platform):
    from span_patch import apply as resident_flats
    resident_flats(src, platform)
    apply_exact(src)


def apply_exact(src):
    tables = (src / "tables.c").read_text(encoding="utf-8")
    match = re.search(r"\bint\s+finesine\[10240\]\s*=\s*\{([^}]+)\}", tables)
    assert match
    sines = [int(n) for n in re.findall(r"-?\d+", match[1])][2048:3073]
    assert len(sines) == 1025 and min(sines) > (1 << 15)
    values = [(1 << 47) // s for s in sines]
    lines = [", ".join(f"{n}u" for n in values[i:i+8]) for i in range(0,len(values),8)]
    (src / "pts_cosine_inverse.h").write_text(
        "static const uint32_t pts_cosine_inverse[] = {\n    " + ",\n    ".join(lines) + "\n};\n",
        encoding="utf-8")
    main = src / "r_main.c"
    edit(main, "fixed_t R_PointToDist(fixed_t x, fixed_t y) {",
         DIVISIONS + "fixed_t R_PointToDist(fixed_t x, fixed_t y) {")
    edit(main, """  angle = (tantoangle[FixedDiv(dy, dx) >> DBITS] + ANG90) >> ANGLETOFINESHIFT;

  // use as cosine
  dist = FixedDiv(dx, finesine[angle]);""", """  if (dx > 0 && dy >= 0) {
    angle = (tantoangle[PTS_DistanceSlope(dy, dx)] + ANG90) >> ANGLETOFINESHIFT;
    return PTS_DistanceCosine(dx, angle);
  }
  angle = (tantoangle[FixedDiv(dy, dx) >> DBITS] + ANG90) >> ANGLETOFINESHIFT;
  dist = FixedDiv(dx, finesine[angle]);""")
    edit(main, "    scale = FixedDiv(num, den);", "    scale = PTS_ScaleDivision(num, den);")
