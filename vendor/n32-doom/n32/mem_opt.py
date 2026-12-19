"""Use aligned native memory operations in the freestanding Doom libc."""


def optimize_memory(src):
    filename = src / "wd_libc.c"
    source = filename.read_text(encoding="utf-8")
    start = source.index("void *memset(")
    end = source.index("// --- Strings", start)
    replacement = """\
typedef __UINT32_TYPE__ n32_word __attribute__((may_alias));
typedef __UINT16_TYPE__ n32_halfword __attribute__((may_alias));

void *memset(void *dest, int c, size_t n) {
  unsigned char *d = dest;
  unsigned char byte = c;
  while (n && ((__UINTPTR_TYPE__)d & 3)) {
    *d++ = byte;
    --n;
  }
  n32_word word = byte * 0x01010101u;
  while (n >= 16) {
    n32_word *words = (n32_word *)d;
    words[0] = word;
    words[1] = word;
    words[2] = word;
    words[3] = word;
    d += 16;
    n -= 16;
  }
  while (n >= 4) {
    *(n32_word *)d = word;
    d += 4;
    n -= 4;
  }
  while (n--)
    *d++ = byte;
  return dest;
}

void *memcpy(void *dest, const void *src, size_t n) {
  unsigned char *d = dest;
  const unsigned char *s = src;
  __UINTPTR_TYPE__ alignment = (__UINTPTR_TYPE__)d ^ (__UINTPTR_TYPE__)s;

  if (!(alignment & 3)) {
    while (n && ((__UINTPTR_TYPE__)d & 3)) {
      *d++ = *s++;
      --n;
    }
    while (n >= 16) {
      n32_word *out = (n32_word *)d;
      const n32_word *in = (const n32_word *)s;
      out[0] = in[0];
      out[1] = in[1];
      out[2] = in[2];
      out[3] = in[3];
      d += 16;
      s += 16;
      n -= 16;
    }
    while (n >= 4) {
      *(n32_word *)d = *(const n32_word *)s;
      d += 4;
      s += 4;
      n -= 4;
    }
  } else if (!(alignment & 1)) {
    if (n && ((__UINTPTR_TYPE__)d & 1)) {
      *d++ = *s++;
      --n;
    }
    while (n >= 2) {
      *(n32_halfword *)d = *(const n32_halfword *)s;
      d += 2;
      s += 2;
      n -= 2;
    }
  }
  while (n--)
    *d++ = *s++;
  return dest;
}

"""
    filename.write_text(source[:start] + replacement + source[end:], encoding="utf-8")
