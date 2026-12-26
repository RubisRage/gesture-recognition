/* test_math_main.c - host-side harness for firmware/gesture_math.c.
 * Binary protocol on stdin/stdout used by host/test_gesture_host.py:
 *   in : u32 condition, u32 input_f, u32 n_windows,
 *        n_windows * 900 int16 time-major windows
 *   out: n_windows * 900 int16 channel-major q */
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include "gesture_math.h"

static int read_u32(uint32_t *v) { return fread(v, 4, 1, stdin) == 1; }

int main(void) {
    uint32_t cond, input_f, n;
    if (!read_u32(&cond) || !read_u32(&input_f) || !read_u32(&n)) return 2;
    int16_t *win = (int16_t *)malloc((size_t)n * 900u * sizeof(int16_t));
    int16_t *out = (int16_t *)malloc((size_t)n * 900u * sizeof(int16_t));
    if (!win || !out) return 3;
    if (n && fread(win, sizeof(int16_t), (size_t)n * 900u, stdin) != (size_t)n * 900u) return 4;
    for (uint32_t i = 0; i < n; i++) {
        gesture_preprocess_window(win + (size_t)i * 900u, (int)cond, (int)input_f,
                                  out + (size_t)i * 900u);
    }
    if (n && fwrite(out, sizeof(int16_t), (size_t)n * 900u, stdout) != (size_t)n * 900u) return 5;
    free(win);
    free(out);
    return 0;
}
