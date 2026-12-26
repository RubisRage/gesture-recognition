// Host unit test: hardware/hls/common/fixed_point.h against Python reference
// vectors generated in hardware/hls/generated/tb_fixed_point.h.
#include <stdio.h>
#include <stdint.h>

#include "fixed_point.h"
#include "tb_fixed_point.h"

template <typename T>
static int check_array(const char *name, const T *got, const int64_t *expect, int n) {
    int errors = 0;
    for (int i = 0; i < n; ++i) {
        if ((int64_t)got[i] != expect[i]) {
            if (errors < 10) {
                printf("MISMATCH %s[%d]: got %lld expected %lld\n",
                       name, i, (long long)got[i], (long long)expect[i]);
            }
            ++errors;
        }
    }
    printf("fixed_point %-28s %d cases, %d errors\n", name, n, errors);
    return errors;
}

int main() {
    using namespace tb_fixed_point;
    int errors = 0;
    int64_t got64[1024];
    int16_t got16[1024];
    int32_t got32[1024];

    for (int i = 0; i < SHIFT_X_N; ++i)
        got64[i] = fp_round_shift_even(SHIFT_X[i], (int)SHIFT_S[i]);
    errors += check_array("round_shift_even", got64, SHIFT_EXPECT, SHIFT_X_N);

    for (int i = 0; i < FLOOR_X_N; ++i)
        got64[i] = fp_floor_rshift(FLOOR_X[i], (int)FLOOR_S[i]);
    errors += check_array("floor_rshift", got64, FLOOR_EXPECT, FLOOR_X_N);

    for (int i = 0; i < DIV_X_N; ++i)
        got64[i] = fp_div_round_even(DIV_X[i], DIV_D[i]);
    errors += check_array("div_round_even", got64, DIV_EXPECT, DIV_X_N);

    for (int i = 0; i < SAT_V_N; ++i) got16[i] = fp_sat_i16(SAT_V[i]);
    errors += check_array("sat_i16", got16, SAT_I16_EXPECT, SAT_V_N);

    for (int i = 0; i < SAT_V_N; ++i) got32[i] = fp_sat_s24(SAT_V[i]);
    errors += check_array("sat_s24", got32, SAT_S24_EXPECT, SAT_V_N);

    for (int i = 0; i < SAT_V_N; ++i) got32[i] = fp_sat_i32(SAT_V[i]);
    errors += check_array("sat_i32", got32, SAT_I32_EXPECT, SAT_V_N);

    for (int i = 0; i < RELU_V_N; ++i) got16[i] = fp_q12_12_relu_to_q8_8(RELU_V[i]);
    errors += check_array("q12_12_relu_to_q8_8", got16, RELU_EXPECT, RELU_V_N);

    printf("test_fixed_point: %s (%d total mismatches)\n",
           errors == 0 ? "PASS" : "FAIL", errors);
    return errors == 0 ? 0 : 1;
}
