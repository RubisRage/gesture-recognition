// iir_filter: 6-channel streaming 4th-order Butterworth IIR low-pass filter.
//
// Two cascaded DF-II transposed biquads per channel, Q2.14 coefficients,
// 32-bit state, int16 input/output, round-half-even >>14 per section and
// int16 saturation, matching ml/filters.py::IIRFixed bit-for-bit.
//
// Stream contract: one top invocation reads one 6-beat AXI-Stream frame
// (axis order [gx, gy, gz, ax, ay, az], TLAST on the sixth beat) and writes
// one 6-beat filtered frame with TLAST on the sixth beat.
//   reset_arm = 1 : clear all state and the started flag; latch warm_start
//                   for the next valid sample.
//   warm_start    : when the first valid sample after reset arrives, 1 loads
//                   the exact warm-start state from that sample's x0, 0 keeps
//                   zero state (used by the zero-init verification vectors).
//   framing_error : 1 for the current call if the input frame was short
//                   (TLAST before beat 6) or long (no TLAST on beat 6; extra
//                   beats are drained through TLAST). Malformed frames do not
//                   update filter state and emit six zero beats so downstream
//                   framing stays aligned.
#include <stdint.h>
#include "ap_int.h"
#include "ap_axi_sdata.h"
#include "hls_stream.h"
#include "../common/fixed_point.h"
#include "../generated/iir_coeffs.h"

typedef hls::axis<ap_int<16>, 0, 0, 0> axis_t;

static int32_t iir_s1[iir_coeffs::N_SECTIONS][iir_coeffs::N_CH];
static int32_t iir_s2[iir_coeffs::N_SECTIONS][iir_coeffs::N_CH];
static ap_uint<1> iir_started = 0;
static ap_uint<1> iir_warm_en = 0;

static const int MAX_DRAIN_BEATS = 1024;

static void emit_frame(hls::stream<axis_t> &out_stream, const int16_t y[6]) {
    for (int i = 0; i < iir_coeffs::N_CH; i++) {
#pragma HLS LOOP_TRIPCOUNT min=6 max=6
        axis_t beat;
        beat.data = y[i];
        beat.keep = 0x3;
        beat.strb = 0x3;
        beat.last = (i == iir_coeffs::N_CH - 1) ? 1 : 0;
        out_stream.write(beat);
    }
}

void iir_filter(hls::stream<axis_t> &in_stream,
                hls::stream<axis_t> &out_stream,
                ap_uint<1> reset_arm,
                ap_uint<1> warm_start,
                ap_uint<1> &framing_error) {
#pragma HLS INTERFACE axis port=in_stream
#pragma HLS INTERFACE axis port=out_stream
#pragma HLS INTERFACE ap_none port=reset_arm
#pragma HLS INTERFACE ap_none port=warm_start
#pragma HLS INTERFACE ap_none port=framing_error
#pragma HLS INTERFACE ap_ctrl_hs port=return

    int16_t x[iir_coeffs::N_CH];
    int16_t y[iir_coeffs::N_CH];
#pragma HLS ARRAY_PARTITION variable=x complete
#pragma HLS ARRAY_PARTITION variable=y complete

    if (reset_arm != 0) {
        for (int s = 0; s < iir_coeffs::N_SECTIONS; s++) {
#pragma HLS UNROLL
            for (int c = 0; c < iir_coeffs::N_CH; c++) {
#pragma HLS UNROLL
                iir_s1[s][c] = 0;
                iir_s2[s][c] = 0;
            }
        }
        iir_started = 0;
        iir_warm_en = warm_start;
    }

    framing_error = 0;
    bool valid = true;
    int nread = 0;

    // Read one nominal 6-beat frame; stop early on an early TLAST.
    for (int i = 0; i < iir_coeffs::N_CH; i++) {
#pragma HLS LOOP_TRIPCOUNT min=6 max=6
        axis_t beat = in_stream.read();
        x[i] = (int16_t)beat.data;
        nread = i + 1;
        if (i < iir_coeffs::N_CH - 1) {
            if (beat.last != 0) {
                valid = false;
                break;
            }
        } else if (beat.last == 0) {
            // Long frame: drain extra beats through TLAST (bounded).
            valid = false;
            for (int d = 0; d < MAX_DRAIN_BEATS; d++) {
#pragma HLS LOOP_TRIPCOUNT min=0 max=MAX_DRAIN_BEATS
                axis_t extra = in_stream.read();
                if (extra.last != 0) {
                    break;
                }
            }
        }
    }

    if (!valid) {
        // Emit a zero placeholder frame so the downstream 6-beat framing
        // stays aligned; filter state is not modified.
        framing_error = 1;
        for (int c = 0; c < iir_coeffs::N_CH; c++) {
#pragma HLS UNROLL
            y[c] = 0;
        }
        emit_frame(out_stream, y);
        return;
    }

    if (iir_started == 0) {
        if (iir_warm_en != 0) {
            for (int s = 0; s < iir_coeffs::N_SECTIONS; s++) {
#pragma HLS UNROLL
                for (int c = 0; c < iir_coeffs::N_CH; c++) {
#pragma HLS UNROLL
                    iir_s1[s][c] = (int32_t)(iir_coeffs::WARM_S1[s] *
                                             (int64_t)x[c]);
                    iir_s2[s][c] = (int32_t)(iir_coeffs::WARM_S2[s] *
                                             (int64_t)x[c]);
                }
            }
        } else {
            for (int s = 0; s < iir_coeffs::N_SECTIONS; s++) {
#pragma HLS UNROLL
                for (int c = 0; c < iir_coeffs::N_CH; c++) {
#pragma HLS UNROLL
                    iir_s1[s][c] = 0;
                    iir_s2[s][c] = 0;
                }
            }
        }
        iir_started = 1;
    }

    for (int c = 0; c < iir_coeffs::N_CH; c++) {
#pragma HLS LOOP_TRIPCOUNT min=6 max=6
#pragma HLS UNROLL
        int64_t xi = (int64_t)x[c];
        for (int s = 0; s < iir_coeffs::N_SECTIONS; s++) {
#pragma HLS UNROLL
            const int64_t acc = (int64_t)iir_coeffs::B0[s] * xi +
                                (int64_t)iir_s1[s][c];
            const int64_t y_raw = fp_round_shift_even(acc,
                                                      iir_coeffs::COEFF_FRAC);
            const int16_t y16 = fp_sat_i16(y_raw);
            const int64_t n1 = (int64_t)iir_coeffs::B1[s] * xi -
                               (int64_t)iir_coeffs::A1[s] * (int64_t)y16 +
                               (int64_t)iir_s2[s][c];
            const int64_t n2 = (int64_t)iir_coeffs::B2[s] * xi -
                               (int64_t)iir_coeffs::A2[s] * (int64_t)y16;
            iir_s1[s][c] = fp_sat_i32(n1);
            iir_s2[s][c] = fp_sat_i32(n2);
            xi = (int64_t)y16;
        }
        y[c] = (int16_t)xi;
    }

    emit_frame(out_stream, y);
}
