/* gesture_math.c - bit-exact C copy of the frozen preprocessing chain.
 * Verified against Python (ml/data.py to_physical + normalize and
 * ml/cnn.py quantize_input) on fixed vectors by host/test_gesture_host.py. */
#include "gesture_math.h"
#include "norm_constants.h"

static int32_t round_half_even(double v) {
    if (!(v == v)) return 0;                 /* NaN */
    if (v > 1.0e9) return 1000000000;
    if (v < -1.0e9) return -1000000000;
    int64_t q = (int64_t)v;                  /* truncate toward zero */
    double frac = (v >= 0.0) ? (v - (double)q) : ((double)q - v);
    double step = (v >= 0.0) ? 1.0 : -1.0;
    if (frac > 0.5) {
        q += (int64_t)step;
    } else if (frac == 0.5) {
        /* ties to even, matching np.rint (IEEE round-to-even) */
        if ((q % 2) != 0) q += (int64_t)step;
    }
    if (q > 32767) return 32767;
    if (q < -32768) return -32768;
    return (int32_t)q;
}

void gesture_preprocess_window(const int16_t *win_tm, int condition,
                               int input_f, int16_t *q_cm) {
    if (condition < 0 || condition > 2) condition = 0;
    if (input_f < 0 || input_f > 15) input_f = 8;
    const double scale = (double)(1u << input_f);
    for (int c = 0; c < GESTURE_N_CH; c++) {
        const double mean = GESTURE_NORM_MEAN[condition][c];
        const double std = GESTURE_NORM_STD[condition][c];
        const int gyro = (c < 3);
        for (int t = 0; t < GESTURE_WINDOW; t++) {
            const int16_t raw = win_tm[t * GESTURE_N_CH + c];
            double phys;
            if (gyro) {
                phys = (double)raw * 0.0175;
            } else {
                phys = (double)raw / 8192.0;
            }
            const double norm = (phys - mean) / std;
            const double scaled = norm * scale;
            q_cm[c * GESTURE_WINDOW + t] = (int16_t)round_half_even(scaled);
        }
    }
}
