// cnn_accel: 1D DS-CNN fixed-point inference accelerator, one build per
// input condition (raw / fir / iir weights compiled in).
//
// Datapath matches ml/cnn.py::_fixed_forward_logits_batch bit-for-bit:
//   input  int16 Q8.8, channel-major int16 win[6][150] on m_axi (depth 900)
//   Conv1d 6->64 k3 pad1 + folded BN + ReLU + MaxPool2
//   Depthwise Conv1d 64 k3 pad1 + folded BN + ReLU
//   Pointwise Conv1d 64->32 k1 + folded BN + ReLU
//   AvgPool15 -> 5 bins (exact round-half-even /15), global max
//   Linear 32->5 -> int16 Q8.8 logits, argmax (first maximum on ties)
// Every Q8.8*Q8.8 product is rounded half-even >>4 to Q12.12 before
// accumulation; bias is added as bias<<4; accumulators are clamped to the
// signed 24-bit Q12.12 range. Results are returned on s_axilite.
#include <stdint.h>
#include "ap_int.h"
#include "../common/fixed_point.h"
#include "../generated/weights_cnn_raw.h"
#include "../generated/weights_cnn_fir.h"
#include "../generated/weights_cnn_iir.h"

// Q12.12 (clamped signed 24-bit) -> Q8.8 int16 without ReLU (head layer).
static inline int16_t fp_q12_12_to_q8_8(int64_t acc) {
#pragma HLS INLINE
    const int32_t a = fp_sat_s24(acc);
    return fp_sat_i16(fp_round_shift_even((int64_t)a, 4));
}


// One top function per condition is generated from the shared body; each
// condition config sets syn.top to its top function so only the selected
// weights and top are synthesized. The testbench selects its condition via
// tb.cflags=-DCNN_COND=<0|1|2>.
#define CNN_TOP cnn_accel_raw
#define CNN_W cnn_raw_weights
#include "cnn_accel_body.inc"
#undef CNN_TOP
#undef CNN_W

#define CNN_TOP cnn_accel_fir
#define CNN_W cnn_fir_weights
#include "cnn_accel_body.inc"
#undef CNN_TOP
#undef CNN_W

#define CNN_TOP cnn_accel_iir
#define CNN_W cnn_iir_weights
#include "cnn_accel_body.inc"
#undef CNN_TOP
#undef CNN_W
