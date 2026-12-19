/* Integer fixed-point arithmetic for the GPL Doom engine on MIPS I. */
#include "m_fixed.h"

#ifdef N32_FAR_DIVISION
uint32_t N32_UnsignedQuotient(uint32_t n, uint32_t d)
{
    extern const uint32_t n32_inverse[];
    if (d >= 262144)
        return n / d;
    // floor((2^32 - 1) / d) underestimates the quotient by at most one.
    uint32_t q = ((uint64_t)n * n32_inverse[d]) >> 32;
    return q + (n - q * d >= d);
}
#endif

static uint32_t magnitude(int32_t value)
{
    return value < 0 ? 0u - (uint32_t)value : (uint32_t)value;
}

static fixed_t divide(fixed_t a, fixed_t b, unsigned early_saturation)
{
    unsigned negative = (a ^ b) < 0;
    uint32_t numerator = magnitude(a), divisor = magnitude(b);
    int32_t limit = negative ? INT32_MIN : INT32_MAX;
    if (!divisor || (early_saturation && (numerator >> 14) >= divisor))
        return limit;
    if (numerator <= UINT16_MAX) {
        uint32_t quotient = (numerator << 16) / divisor;
        if (quotient >= (1u << 31))
            return limit;
        return negative ? -(int32_t)quotient : (int32_t)quotient;
    }
#ifdef N32_FAR_DIVISION
    if (numerator < (1u << 24) && divisor >= (1u << 24)) {
        // The scaled divisor rounds down. With quotient < 65536 and a
        // scaled divisor >= 65536, this overestimates by at most one.
        uint32_t quotient = N32_UnsignedQuotient(numerator << 8, divisor >> 8);
        if ((uint64_t)quotient * divisor > ((uint64_t)numerator << 16))
            --quotient;
        return negative ? -(int32_t)quotient : (int32_t)quotient;
    }
#endif
    if (numerator < divisor && divisor <= (1u << 24)) {
        // The integer quotient is zero. The fractional quotient fits in
        // two radix-256 digits without a division for the integer part.
        uint32_t dividend = numerator << 8;
        uint32_t high = dividend / divisor;
        uint32_t low = ((dividend % divisor) << 8) / divisor;
        uint32_t quotient = (high << 8) | low;
        return negative ? -(int32_t)quotient : (int32_t)quotient;
    }
    uint32_t whole = numerator / divisor, remainder = numerator % divisor;
    if (whole >= 32768)
        return limit;
    if (remainder <= UINT16_MAX) {
        uint32_t quotient = (whole << 16) | ((remainder << 16) / divisor);
        return negative ? -(int32_t)quotient : (int32_t)quotient;
    }
    if (divisor <= (1u << 24)) {
        // Divide one byte at a time so every partial dividend fits in 32 bits.
        uint32_t dividend = remainder << 8;
        uint32_t high = dividend / divisor;
        uint32_t low = ((dividend % divisor) << 8) / divisor;
        uint32_t quotient = (whole << 16) | (high << 8) | low;
        return negative ? -(int32_t)quotient : (int32_t)quotient;
    }
    uint32_t quotient = whole;
    for (unsigned bit = 0; bit < 16; bit++) {
        remainder <<= 1;
        quotient <<= 1;
        if (remainder >= divisor) {
            remainder -= divisor;
            quotient |= 1;
        }
    }
    return negative ? -(int32_t)quotient : (int32_t)quotient;
}

fixed_t FixedDiv(fixed_t a, fixed_t b)
{
    return divide(a, b, 1);
}

fixed_t FixedDiv2(fixed_t a, fixed_t b)
{
    return divide(a, b, 0);
}
