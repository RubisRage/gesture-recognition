// Shared integer fixed-point helpers for the Phase 2 HLS cores.
//
// These helpers implement the exact integer rules used by the frozen Python
// fixed-point references (ml/cnn.py, ml/snn.py, ml/filters.py) so that the
// HLS cores and their testbenches do not depend on implicit ap_fixed
// rounding/overflow modes.
#ifndef HLS_COMMON_FIXED_POINT_H
#define HLS_COMMON_FIXED_POINT_H

#include <stdint.h>

// Arithmetic (floor) right shift for signed 64-bit values. C++20 guarantees
// floor behaviour for signed >>; Vitis HLS ap_int also uses arithmetic shift.
static inline int64_t fp_floor_rshift(int64_t x, int shift) {
    if (shift == 0) return x;
    return x >> shift;
}

// Signed division by 2^shift with round-half-even (floor-based, matching
// ml/cnn.py::_round_shift_even_int and ml/filters.py::round_half_even_shift).
// shift must be >= 0 in hardware use; shift 0 is the identity.
static inline int64_t fp_round_shift_even(int64_t x, int shift) {
    if (shift <= 0) return x;
    const int64_t q = x >> shift;                 // floor division
    const int64_t d = ((int64_t)1) << shift;
    const int64_t r = x - (q << shift);           // 0 <= r < d
    const int64_t half = d >> 1;
    const int64_t odd = q & 1;
    const int64_t inc = (r > half) || ((r == half) && (odd != 0));
    return q + inc;
}

// Signed integer division by positive d with round-half-even, matching
// ml/cnn.py::_div_round_half_even_int (used by the CNN average-pool /15).
static inline int64_t fp_div_round_even(int64_t x, int64_t d) {
    const int64_t sign = (x < 0) ? -1 : 1;
    const int64_t a = (x < 0) ? -x : x;
    int64_t q = a / d;
    const int64_t r = a - q * d;
    const int64_t twice = r << 1;
    const int64_t odd = q & 1;
    if ((twice > d) || ((twice == d) && (odd != 0))) {
        q += 1;
    }
    return sign * q;
}

// Saturating conversions used by the IIR, CNN and SNN references.
static inline int16_t fp_sat_i16(int64_t v) {
    if (v > 32767) return (int16_t)32767;
    if (v < -32768) return (int16_t)(-32768);
    return (int16_t)v;
}

static inline int32_t fp_sat_s24(int64_t v) {
    if (v > 8388607) return (int32_t)8388607;       // 2^23 - 1
    if (v < -8388608) return (int32_t)(-8388608);   // -2^23
    return (int32_t)v;
}

static inline int32_t fp_sat_i32(int64_t v) {
    if (v > 2147483647LL) return (int32_t)2147483647LL;
    if (v < -2147483648LL) return (int32_t)(-2147483647LL - 1);
    return (int32_t)v;
}

// CNN ReLU + requantization: clamp Q12.12 accumulator to signed 24-bit,
// clamp negative to zero, round-half-even >> 4 to Q8.8, saturate to
// [0, 32767] int16 (ml/cnn.py::_relu_requant).
static inline int16_t fp_q12_12_relu_to_q8_8(int64_t acc) {
    const int32_t a = fp_sat_s24(acc);
    if (a <= 0) return (int16_t)0;
    const int64_t q = fp_round_shift_even((int64_t)a, 4);
    if (q > 32767) return (int16_t)32767;
    return (int16_t)q;
}

#endif // HLS_COMMON_FIXED_POINT_H
