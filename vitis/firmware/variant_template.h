/* variant_template.h - documented shape of the generated per-project variant.h.
 * scripts/build_phase3_vitis.py generates firmware/variant.h in each
 * project's Vitis source directory (never committed per variant). */
#ifndef GESTURE_VARIANT_H
#define GESTURE_VARIANT_H

#define VARIANT_PROJECT   "gesture_cnn_raw_live"
#define VARIANT_MODEL     0u   /* 0 CNN, 1 SNN */
#define VARIANT_FILTER    0u   /* 0 raw, 1 FIR, 2 IIR */
#define VARIANT_SOURCE    0u   /* 0 live, 1 replay */
#define VARIANT_ID        0x47530000u
#define VARIANT_INPUT_F   8u   /* CNN 8, SNN 7 */
#define VARIANT_HAS_FILTER 0
#define VARIANT_HAS_RING1  0
#define VARIANT_HAS_LIVE   1

#endif /* GESTURE_VARIANT_H */
