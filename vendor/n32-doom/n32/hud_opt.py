"""Keep the indexed HUD and RGB copy in lockstep without per-pixel setup."""

import re


def unroll_rgb_patches(src):
    path = src / "v_video.c"
    source = path.read_text(encoding="utf-8")
    loop = """\
          if (!scrn && n32_rgb_active)
            n32_rgb_base[dest - screens[0]] = n32_rgb[*source];
          *dest = *source++;
        dest += SCREENWIDTH;
      }"""
    pattern = r"      while \(count--\) \{\n[ \t]*\n" + re.escape(loop)
    source, count = re.subn(pattern, """\
      if (!scrn && n32_rgb_active) {
        uint16_t *rgb = n32_rgb_base + (dest - screens[0]);
        while (count >= 4) {
          const unsigned a = source[0], b = source[1], c = source[2], d = source[3];
          rgb[0] = n32_rgb[a];
          rgb[SCREENWIDTH] = n32_rgb[b];
          rgb[2 * SCREENWIDTH] = n32_rgb[c];
          rgb[3 * SCREENWIDTH] = n32_rgb[d];
          dest[0] = a;
          dest[SCREENWIDTH] = b;
          dest[2 * SCREENWIDTH] = c;
          dest[3 * SCREENWIDTH] = d;
          source += 4;
          dest += 4 * SCREENWIDTH;
          rgb += 4 * SCREENWIDTH;
          count -= 4;
        }
        while (count--) {
          const unsigned pen = *source++;
          *rgb = n32_rgb[pen];
          *dest = pen;
          dest += SCREENWIDTH;
          rgb += SCREENWIDTH;
        }
      } else {
        while (count >= 4) {
          const unsigned a = source[0], b = source[1], c = source[2], d = source[3];
          dest[0] = a;
          dest[SCREENWIDTH] = b;
          dest[2 * SCREENWIDTH] = c;
          dest[3 * SCREENWIDTH] = d;
          source += 4;
          dest += 4 * SCREENWIDTH;
          count -= 4;
        }
        while (count--) {
          *dest = *source++;
          dest += SCREENWIDTH;
        }
      }""", source)
    if count != 1:
        raise ValueError("Cannot locate the RGB patch copy")
    path.write_text(source, encoding="utf-8")
