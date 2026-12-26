// Testbench for cnn_accel_<condition>: 50 golden fixed-point vectors plus
// boundary/extreme windows and back-to-back call checks for the compiled
// condition (CNN_COND 0=raw, 1=fir, 2=iir). Set HLS_TB_QUICK=1 to run a
// representative 5-golden (one per class) + 5-boundary subset for C/RTL co-simulation.
#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>
#include "ap_int.h"

#ifndef CNN_COND
#define CNN_COND 0
#endif

#if CNN_COND == 0
#include "../generated/tb_vectors_cnn_raw.h"
#include "../generated/tb_boundary_cnn_raw.h"
namespace tb_cnn = tb_cnn_raw;
namespace tb_bnd = tb_boundary_cnn_raw;
#define TOP_FN cnn_accel_raw
#define COND_NAME "raw"
void cnn_accel_raw(const int16_t *input_win, int *pred_out,
                   int16_t logits_out[5]);
#elif CNN_COND == 1
#include "../generated/tb_vectors_cnn_fir.h"
#include "../generated/tb_boundary_cnn_fir.h"
namespace tb_cnn = tb_cnn_fir;
namespace tb_bnd = tb_boundary_cnn_fir;
#define TOP_FN cnn_accel_fir
#define COND_NAME "fir"
void cnn_accel_fir(const int16_t *input_win, int *pred_out,
                   int16_t logits_out[5]);
#else
#include "../generated/tb_vectors_cnn_iir.h"
#include "../generated/tb_boundary_cnn_iir.h"
namespace tb_cnn = tb_cnn_iir;
namespace tb_bnd = tb_boundary_cnn_iir;
#define TOP_FN cnn_accel_iir
#define COND_NAME "iir"
void cnn_accel_iir(const int16_t *input_win, int *pred_out,
                   int16_t logits_out[5]);
#endif

static int g_fail = 0;

static void run_one(const int16_t *input, const int16_t expected_logits[5],
                    int expected_pred, const char *name) {
    int16_t logits[5];
    int pred = -1;
    TOP_FN(input, &pred, logits);
    int mismatch = 0;
    for (int c = 0; c < 5; c++) {
        if (logits[c] != expected_logits[c]) {
            if (mismatch < 5) {
                printf("MISMATCH %s logit[%d] got=%d exp=%d\n", name, c,
                       (int)logits[c], (int)expected_logits[c]);
            }
            mismatch++;
        }
    }
    if (pred != expected_pred) {
        printf("MISMATCH %s pred got=%d exp=%d\n", name, pred, expected_pred);
        mismatch++;
    }
    if (mismatch != 0) {
        printf("FAIL %s (%d field mismatches)\n", name, mismatch);
        g_fail++;
    }
}

int main() {
    const int quick = (getenv("HLS_TB_QUICK") != NULL);
    const int n_golden = quick ? 5 : tb_cnn::N_VECTORS;
    int16_t input_win[900];

    int golden_total = 0, golden_dev = 0, golden_pred_ok = 0;
    for (int vi = 0; vi < n_golden; vi++) {
        /* Quick mode picks one vector per class (indices 0,10,20,30,40). */
        const int v = quick ? vi * 10 : vi;
        for (int i = 0; i < 900; i++) input_win[i] = tb_cnn::INPUT_Q[v][i];
        int16_t logits[5];
        int pred = -1;
        TOP_FN(input_win, &pred, logits);
        int dev = 0;
        for (int c = 0; c < 5; c++) {
            golden_total++;
            if (logits[c] != tb_cnn::EXPECTED_LOGITS[v][c]) {
                if (golden_dev < 8) {
                    printf("MISMATCH golden[%d] logit[%d] got=%d exp=%d\n", v,
                           c, (int)logits[c],
                           (int)tb_cnn::EXPECTED_LOGITS[v][c]);
                }
                golden_dev++;
                dev++;
            }
        }
        if (pred == (int)tb_cnn::EXPECTED_PRED[v]) golden_pred_ok++;
        else {
            printf("MISMATCH golden[%d] pred got=%d exp=%d\n", v, pred,
                   (int)tb_cnn::EXPECTED_PRED[v]);
            dev++;
        }
        if (dev != 0) g_fail++;
    }
    printf("CNN %s golden: %d/%d vectors, %d/%d logit fields, %d/%d "
           "predictions agree, %d deviations\n",
           COND_NAME, n_golden, tb_cnn::N_VECTORS, golden_total - golden_dev,
           golden_total, golden_pred_ok, n_golden, golden_dev);

    int bnd_dev = 0;
    for (int v = 0; v < tb_bnd::N_VECTORS; v++) {
        for (int i = 0; i < 900; i++) input_win[i] = tb_bnd::INPUT_Q[v][i];
        int16_t logits[5];
        int pred = -1;
        TOP_FN(input_win, &pred, logits);
        for (int c = 0; c < 5; c++) {
            if (logits[c] != tb_bnd::EXPECTED_LOGITS[v][c]) {
                bnd_dev++;
                if (bnd_dev <= 5)
                    printf("MISMATCH boundary %s logit[%d] got=%d exp=%d\n",
                           tb_bnd::CASE_NAMES[v], c, (int)logits[c],
                           (int)tb_bnd::EXPECTED_LOGITS[v][c]);
            }
        }
        if (pred != (int)tb_bnd::EXPECTED_PRED[v]) {
            bnd_dev++;
            printf("MISMATCH boundary %s pred got=%d exp=%d\n",
                   tb_bnd::CASE_NAMES[v], pred,
                   (int)tb_bnd::EXPECTED_PRED[v]);
        }
    }
    printf("CNN %s boundary: %d/%d cases, %d deviations\n", COND_NAME,
           tb_bnd::N_VECTORS, tb_bnd::N_VECTORS, bnd_dev);
    if (bnd_dev != 0) g_fail++;

    // Back-to-back repeated call: stateless core must return identical results.
    for (int i = 0; i < 900; i++) input_win[i] = tb_cnn::INPUT_Q[0][i];
    int16_t l1[5], l2[5];
    int p1 = -1, p2 = -1;
    TOP_FN(input_win, &p1, l1);
    TOP_FN(input_win, &p2, l2);
    int b2b_dev = 0;
    for (int c = 0; c < 5; c++) if (l1[c] != l2[c]) b2b_dev++;
    if (p1 != p2) b2b_dev++;
    if (p1 != (int)tb_cnn::EXPECTED_PRED[0]) b2b_dev++;
    printf("CNN %s back-to-back: %d deviations\n", COND_NAME, b2b_dev);
    if (b2b_dev != 0) g_fail++;

    if (g_fail == 0) {
        printf("PASS cnn_accel_%s testbench\n", COND_NAME);
        return 0;
    }
    printf("FAIL cnn_accel_%s testbench (%d failing checks)\n", COND_NAME,
           g_fail);
    return 1;
}
