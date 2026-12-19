"""Exact inverse scales and scheduled MIPS I column draws for stock N32."""
import struct


def prepare_kernels(src, scratch):
    draw = src / 'r_draw.c'
    text = draw.read_text(encoding='utf-8')
    start = text.index('void N32_DrawColumnRun(')
    end = text.index('\n}', start) + 2
    draw.write_text(text[:text.index('{', start)] + ';' + text[end:], encoding='utf-8')
    seg = src / 'r_segs.c'
    text = seg.read_text(encoding='utf-8')
    text = text.replace('#include "r_sky.h"', '''#include "r_sky.h"

extern const unsigned n32_inverse[];
static inline unsigned N32_Inverse(unsigned scale) {
  return scale < 262144u ? n32_inverse[scale] : 0xffffffffu / scale;
}''')
    for name in ('scale', 'spryscale'):
        text = text.replace('0xffffffffu / (unsigned)' + name, 'N32_Inverse(' + name + ')')
    seg.write_text(text, encoding='utf-8')
    (scratch / 'inverse.bin').write_bytes(struct.pack('<262144I', 0xffffffff,
        *(0xffffffff // i for i in range(1, 262144))))

def span_loop(axis):
    """Schedule each texel read before its coordinate advance on MIPS I."""
    def pixel(offset):
        lines = ['srl %[i],%[v],26']
        if not axis:
            lines += ['srl %[j],%[u],20', 'andi %[j],%[j],4032',
                      'or %[i],%[i],%[j]', 'addu %[u],%[u],%[du]']
        return lines + ['addu %[i],%[i],%[base]', 'lbu %[i],0(%[i])',
                        'addu %[v],%[v],%[dv]', f'sb %[i],{offset}(%[out])']

    width = 16 if axis else 8
    lines = ['.set push', '.set noreorder', f'slti %[i],%[n],{width}',
             'bnez %[i],2f', 'nop', '1:']
    for offset in range(width):
        lines += pixel(offset)
    lines += [f'addiu %[n],%[n],-{width}', f'slti %[i],%[n],{width}',
              'beqz %[i],1b', f'addiu %[out],%[out],{width}',
              '2:', 'beqz %[n],4f', 'nop', '3:']
    lines += pixel(0)
    lines += ['addiu %[n],%[n],-1', 'bnez %[n],3b', 'addiu %[out],%[out],1',
              '4:', '.set pop']
    code = ''.join('        "' + line + r'\n\t"' + '\n' for line in lines)
    outputs = '[i] "=&r"(i), [out] "+&r"(dest), [v] "+&r"(v), [n] "+&r"(count)'
    inputs = '[dv] "r"(ystep), [base] "r"(' + ('row' if axis else 'shaded') + ')'
    if not axis:
        outputs += ', [j] "=&r"(j), [u] "+&r"(u)'
        inputs += ', [du] "r"(xstep)'
    return ('      unsigned i, j;\n      __asm__ volatile(\n' + code +
            '        : ' + outputs + '\n        : ' + inputs + '\n        : "memory");\n')


def prepare_spans(src):
    plane = src / 'r_plane.c'
    text = plane.read_text(encoding='utf-8')
    start = text.index('      while (count >= 4)', text.index('if (n32_flat)'))
    end = text.index('    return;\n  }', start)
    text = text[:start] + span_loop(True) + '      return;\n    }\n' + span_loop(False) + text[end:]
    text = text.replace('if (du > -209715', 'if (!du || (du > -209715').replace(
        '(count - 1)) >> 26)) {', '(count - 1)) >> 26))) {')
    plane.write_text(text, encoding='utf-8')
    fixed = src / 'm_fixed.h'
    text = fixed.read_text(encoding='utf-8').replace(
        'return ((int64_t)a * b) >> FRACBITS;', '''
    unsigned lo, hi;
    __asm__("mult %2,%3\\n\\tmflo %0\\n\\tmfhi %1"
            : "=r"(lo), "=r"(hi) : "r"(a), "r"(b) : "hi", "lo");
    return (lo >> 16) | (hi << 16);''')
    fixed.write_text(text, encoding='utf-8')
