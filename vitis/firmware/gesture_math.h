/* gesture_math.h - fixed-point preprocessing shared by gesture firmware.
 *
 * A window is 150 samples x 6 int16 counts in time-major order
 * win_tm[t * 6 + c], c in [gx, gy, gz, ax, ay, az].  The PL ring stores the
 * condition-selected counts (raw, FIR or IIR filtered).  Preprocessing is
 * the frozen Phase 1/2 chain:
 *   physical:  gyro counts * 0.0175 [dps], accel counts / 8192.0 [g]
 *   normalise: (x - mean[condition]) / std[condition]
 *   quantise:  rint(x * 2^input_f), clamp int16, channel-major output
 *              q_cm[c * 150 + t] (same layout as the HLS input_win slice and
 *              the frozen golden vectors INPUT_Q).
 */
#ifndef GESTURE_MATH_H
#define GESTURE_MATH_H

#include <stdint.h>

#ifndef GESTURE_WINDOW
#define GESTURE_WINDOW 150
#endif
#ifndef GESTURE_N_CH
#define GESTURE_N_CH 6
#endif
#ifndef GESTURE_WIN_WORDS
#define GESTURE_WIN_WORDS 900
#endif

/* Quantise a time-major window of ring counts into channel-major q.
 * condition: 0=raw, 1=fir, 2=iir.  input_f: 8 (CNN) or 7 (SNN). */
void gesture_preprocess_window(const int16_t *win_tm, int condition,
                               int input_f, int16_t *q_cm);

#endif /* GESTURE_MATH_H */
