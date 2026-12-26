// C testbench for snn_accel_{raw,fir,iir}.
// Verifies encoder spikes, logits, prediction and activity counters against
// the frozen golden/boundary vectors; condition selected with -DSNN_COND=0/1/2.
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#ifndef SNN_COND
#define SNN_COND 0
#endif

#if SNN_COND == 0
#include "../generated/tb_vectors_snn_raw.h"
#include "../generated/tb_boundary_snn_raw.h"
namespace tb_snn = tb_snn_raw;
namespace tb_bnd = tb_boundary_snn_raw;
#define SNN_TOP snn_accel_raw
#define COND_NAME "raw"
#elif SNN_COND == 1
#include "../generated/tb_vectors_snn_fir.h"
#include "../generated/tb_boundary_snn_fir.h"
namespace tb_snn = tb_snn_fir;
namespace tb_bnd = tb_boundary_snn_fir;
#define SNN_TOP snn_accel_fir
#define COND_NAME "fir"
#elif SNN_COND == 2
#include "../generated/tb_vectors_snn_iir.h"
#include "../generated/tb_boundary_snn_iir.h"
namespace tb_snn = tb_snn_iir;
namespace tb_bnd = tb_boundary_snn_iir;
#define SNN_TOP snn_accel_iir
#define COND_NAME "iir"
#else
#error "SNN_COND must be 0 (raw), 1 (fir) or 2 (iir)"
#endif

void SNN_TOP(const int16_t *input_win, int *pred_out,
             uint16_t enc_out[tb_snn::TIME_STEPS],
             int32_t logits_out[tb_snn::N_CLASSES],
             int32_t activity_out[4]);

struct Result {
    uint16_t enc[tb_snn::TIME_STEPS];
    int pred;
    int32_t logits[tb_snn::N_CLASSES];
    int32_t activity[4];
};

static void run_top(const int16_t win[tb_snn::WINDOW * tb_snn::N_CH],
                    Result &r) {
    SNN_TOP(win, &r.pred, r.enc, r.logits, r.activity);
}

static void unpack_expected_enc(const uint8_t src[tb_snn::TIME_STEPS][tb_snn::SPIKE_CHANNELS],
                                uint16_t out[tb_snn::TIME_STEPS]) {
    for (int t = 0; t < tb_snn::TIME_STEPS; t++) {
        uint16_t m = 0;
        for (int c = 0; c < tb_snn::SPIKE_CHANNELS; c++) {
            if (src[t][c]) m |= (uint16_t)(1u << c);
        }
        out[t] = m;
    }
}

int main() {
    const int quick = (getenv("HLS_TB_QUICK") != NULL);
    const int n_golden = quick ? 5 : tb_snn::N_VECTORS;
    int deviations = 0;
    int enc_fields = 0, logit_fields = 0, pred_fields = 0, act_fields = 0;
    int enc_dev = 0, logit_dev = 0, pred_dev = 0, act_dev = 0;
    int16_t win[tb_snn::WINDOW * tb_snn::N_CH];

    for (int vi = 0; vi < n_golden; vi++) {
        /* Quick mode picks one vector per class (indices 0,10,20,30,40). */
        const int v = quick ? vi * 10 : vi;
        for (int i = 0; i < tb_snn::WINDOW * tb_snn::N_CH; i++) {
            win[i] = tb_snn::INPUT_Q[v][i];
        }
        Result r;
        run_top(win, r);

        uint16_t exp_enc[tb_snn::TIME_STEPS];
        unpack_expected_enc(tb_snn::EXPECTED_SPIKES[v], exp_enc);
        for (int t = 0; t < tb_snn::TIME_STEPS; t++) {
            for (int c = 0; c < tb_snn::SPIKE_CHANNELS; c++) {
                const int got = (r.enc[t] >> c) & 1u;
                const int exp = (tb_snn::EXPECTED_SPIKES[v][t][c] != 0);
                enc_fields++;
                if (got != exp) enc_dev++;
            }
            if ((r.enc[t] & ~0x0FFFu) != 0) enc_dev++;
        }
        for (int o = 0; o < tb_snn::N_CLASSES; o++) {
            logit_fields++;
            if (r.logits[o] != tb_snn::EXPECTED_LOGITS[v][o]) logit_dev++;
        }
        pred_fields++;
        if (r.pred != tb_snn::EXPECTED_PRED[v]) pred_dev++;
        for (int a = 0; a < 4; a++) {
            act_fields++;
            if (r.activity[a] != tb_snn::EXPECTED_ACTIVITY[v][a]) act_dev++;
        }
    }
    deviations = enc_dev + logit_dev + pred_dev + act_dev;
    printf("SNN %s golden: %d/%d vectors, %d/%d spike bits, %d/%d logit fields, "
           "%d/%d predictions agree, %d/%d activity counters agree, %d deviations\n",
           COND_NAME, n_golden, tb_snn::N_VECTORS,
           enc_fields - enc_dev, enc_fields,
           logit_fields - logit_dev, logit_fields,
           pred_fields - pred_dev, pred_fields,
           act_fields - act_dev, act_fields, deviations);

    int bnd_dev = 0;
    for (int v = 0; v < tb_bnd::N_VECTORS; v++) {
        for (int i = 0; i < tb_snn::WINDOW * tb_snn::N_CH; i++) {
            win[i] = tb_bnd::INPUT_Q[v][i];
        }
        Result r;
        run_top(win, r);
        uint16_t exp_enc[tb_snn::TIME_STEPS];
        for (int t = 0; t < tb_snn::TIME_STEPS; t++) {
            uint16_t m = 0;
            for (int c = 0; c < tb_snn::SPIKE_CHANNELS; c++) {
                if (tb_bnd::EXPECTED_SPIKES[v][t][c]) m |= (uint16_t)(1u << c);
            }
            exp_enc[t] = m;
            if (r.enc[t] != m) bnd_dev++;
        }
        for (int o = 0; o < tb_snn::N_CLASSES; o++) {
            if (r.logits[o] != tb_bnd::EXPECTED_LOGITS[v][o]) bnd_dev++;
        }
        if (r.pred != tb_bnd::EXPECTED_PRED[v]) bnd_dev++;
        for (int a = 0; a < 4; a++) {
            if (r.activity[a] != tb_bnd::EXPECTED_ACTIVITY[v][a]) bnd_dev++;
        }
    }
    printf("SNN %s boundary: %d/%d cases, %d deviations\n",
           COND_NAME, tb_bnd::N_VECTORS, tb_bnd::N_VECTORS, bnd_dev);

    /* Back-to-back repeated calls: same result and no state carry-over. */
    for (int i = 0; i < tb_snn::WINDOW * tb_snn::N_CH; i++) {
        win[i] = tb_snn::INPUT_Q[0][i];
    }
    Result r1, r2;
    run_top(win, r1);
    run_top(win, r2);
    int b2b_dev = 0;
    if (r1.pred != r2.pred) b2b_dev++;
    for (int t = 0; t < tb_snn::TIME_STEPS; t++) {
        if (r1.enc[t] != r2.enc[t]) b2b_dev++;
    }
    for (int o = 0; o < tb_snn::N_CLASSES; o++) {
        if (r1.logits[o] != r2.logits[o]) b2b_dev++;
        if (r2.logits[o] != tb_snn::EXPECTED_LOGITS[0][o]) b2b_dev++;
    }
    if (r2.pred != tb_snn::EXPECTED_PRED[0]) b2b_dev++;
    for (int a = 0; a < 4; a++) {
        if (r1.activity[a] != r2.activity[a]) b2b_dev++;
        if (r2.activity[a] != tb_snn::EXPECTED_ACTIVITY[0][a]) b2b_dev++;
    }
    printf("SNN %s back-to-back: %d deviations\n", COND_NAME, b2b_dev);

    const int failed = (deviations != 0 || bnd_dev != 0 || b2b_dev != 0);
    if (failed) {
        printf("FAIL snn_accel_%s testbench\n", COND_NAME);
        return 1;
    }
    printf("PASS snn_accel_%s testbench\n", COND_NAME);
    return 0;
}
