// SNN inference HLS top-levels (raw/FIR/IIR weight conditions).
// Weight headers are generated from the frozen ml/weights/snn exports.
#include <stdint.h>
#include "../common/fixed_point.h"
#include "../generated/weights_snn_raw.h"
#include "../generated/weights_snn_fir.h"
#include "../generated/weights_snn_iir.h"

#define SNN_TOP snn_accel_raw
#define SNN_W snn_raw_weights
#include "snn_accel_body.inc"
#undef SNN_TOP
#undef SNN_W

#define SNN_TOP snn_accel_fir
#define SNN_W snn_fir_weights
#include "snn_accel_body.inc"
#undef SNN_TOP
#undef SNN_W

#define SNN_TOP snn_accel_iir
#define SNN_W snn_iir_weights
#include "snn_accel_body.inc"
#undef SNN_TOP
#undef SNN_W
