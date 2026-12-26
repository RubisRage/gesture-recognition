void CNN_TOP(const int16_t *input_win, int *pred_out,
              int16_t logits_out[CNN_W::N_CLASSES]) {
#pragma HLS INTERFACE m_axi port=input_win offset=slave bundle=gmem depth=900
#pragma HLS INTERFACE s_axilite port=input_win bundle=control
#pragma HLS INTERFACE s_axilite port=pred_out bundle=control
#pragma HLS INTERFACE s_axilite port=logits_out bundle=control
#pragma HLS INTERFACE s_axilite port=return bundle=control
    static int16_t img[CNN_W::N_CH][CNN_W::WINDOW];
    static int16_t conv1_out[CNN_W::CONV_CH][CNN_W::CONV1_OUT_LEN];
    static int16_t pooled[CNN_W::CONV_CH][CNN_W::POOLED_LEN];
    static int16_t dw_out[CNN_W::DW_CH][CNN_W::POOLED_LEN];
    static int16_t pw_out[CNN_W::PW_CH][CNN_W::POOLED_LEN];
    static int16_t bins[CNN_W::PW_CH][CNN_W::AVG_BINS];
#pragma HLS BIND_STORAGE variable=img       type=ram_2p impl=bram
#pragma HLS BIND_STORAGE variable=conv1_out type=ram_2p impl=bram
#pragma HLS BIND_STORAGE variable=pooled    type=ram_2p impl=bram
#pragma HLS BIND_STORAGE variable=dw_out    type=ram_2p impl=bram
#pragma HLS BIND_STORAGE variable=pw_out    type=ram_2p impl=bram
#pragma HLS BIND_STORAGE variable=bins      type=ram_2p impl=lutram
    int16_t logits[CNN_W::N_CLASSES];
#pragma HLS ARRAY_PARTITION variable=logits complete dim=1
    /* Load channel-major input window from AXI memory. */
    for (int i = 0; i < CNN_W::N_CH * CNN_W::WINDOW; i++) {
#pragma HLS PIPELINE II=1
        img[i / CNN_W::WINDOW][i % CNN_W::WINDOW] = input_win[i];
    }
    /* Conv1d 6->64, k3, pad1, folded BN, ReLU, requant -> Q8.8. */
    for (int oc = 0; oc < CNN_W::CONV_CH; oc++) {
        for (int t = 0; t < CNN_W::CONV1_OUT_LEN; t++) {
#pragma HLS PIPELINE II=1
            int64_t acc = 0;
            for (int c = 0; c < CNN_W::N_CH; c++) {
                for (int k = 0; k < CNN_W::KERNEL; k++) {
                    const int tt = t + k - 1;
                    if (tt >= 0 && tt < CNN_W::WINDOW) {
                        const int64_t prod =
                            (int64_t)img[c][tt] *
                            (int64_t)CNN_W::CONV1_W[oc][c][k];
                        acc += fp_round_shift_even(prod, CNN_W::REQUANT_SHIFT);
                    }
                }
            }
            acc += ((int64_t)CNN_W::CONV1_B[oc]) << CNN_W::REQUANT_SHIFT;
            conv1_out[oc][t] = fp_q12_12_relu_to_q8_8(acc);
        }
    }
    /* MaxPool1d 2 over the 150 conv1 positions -> 75. */
    for (int oc = 0; oc < CNN_W::CONV_CH; oc++) {
        for (int p = 0; p < CNN_W::POOLED_LEN; p++) {
#pragma HLS PIPELINE II=1
            const int16_t a = conv1_out[oc][2 * p];
            const int16_t b = conv1_out[oc][2 * p + 1];
            pooled[oc][p] = (a > b) ? a : b;
        }
    }
    /* Depthwise Conv1d, k3, pad1, folded BN, ReLU, requant. */
    for (int c = 0; c < CNN_W::DW_CH; c++) {
        for (int p = 0; p < CNN_W::POOLED_LEN; p++) {
#pragma HLS PIPELINE II=1
            int64_t acc = 0;
            for (int k = 0; k < CNN_W::KERNEL; k++) {
                const int pp = p + k - 1;
                if (pp >= 0 && pp < CNN_W::POOLED_LEN) {
                    const int64_t prod =
                        (int64_t)pooled[c][pp] *
                        (int64_t)CNN_W::DW_W[c][k];
                    acc += fp_round_shift_even(prod, CNN_W::REQUANT_SHIFT);
                }
            }
            acc += ((int64_t)CNN_W::DW_B[c]) << CNN_W::REQUANT_SHIFT;
            dw_out[c][p] = fp_q12_12_relu_to_q8_8(acc);
        }
    }
    /* Pointwise Conv1d 64->32, k1, folded BN, ReLU, requant. */
    for (int o = 0; o < CNN_W::PW_CH; o++) {
        for (int p = 0; p < CNN_W::POOLED_LEN; p++) {
            int64_t acc = 0;
            for (int c = 0; c < CNN_W::DW_CH; c++) {
#pragma HLS PIPELINE II=1
                const int64_t prod =
                    (int64_t)dw_out[c][p] * (int64_t)CNN_W::PW_W[o][c];
                acc += fp_round_shift_even(prod, CNN_W::REQUANT_SHIFT);
            }
            acc += ((int64_t)CNN_W::PW_B[o]) << CNN_W::REQUANT_SHIFT;
            pw_out[o][p] = fp_q12_12_relu_to_q8_8(acc);
        }
    }
    /* AveragePool15 -> 5 bins; exact round-half-even signed /15. */
    for (int o = 0; o < CNN_W::PW_CH; o++) {
        for (int b = 0; b < CNN_W::AVG_BINS; b++) {
#pragma HLS PIPELINE II=1
            int64_t sum = 0;
            for (int k = 0; k < CNN_W::AVG_POOL; k++) {
#pragma HLS UNROLL
                sum += (int64_t)pw_out[o][b * CNN_W::AVG_POOL + k];
            }
            bins[o][b] = fp_sat_i16(fp_div_round_even(sum, CNN_W::AVG_POOL));
        }
    }
    /* Global max over bins -> 32 pooled features. */
    int16_t feat[CNN_W::PW_CH];
#pragma HLS ARRAY_PARTITION variable=feat complete dim=1
    for (int o = 0; o < CNN_W::PW_CH; o++) {
#pragma HLS PIPELINE II=1
        int16_t m = bins[o][0];
        for (int b = 1; b < CNN_W::AVG_BINS; b++) {
#pragma HLS UNROLL
            if (bins[o][b] > m) m = bins[o][b];
        }
        feat[o] = m;
    }
    /* Linear classifier 32->5: Q12.12 accumulator clamped to 24 bits, */
    /* then Q8.8 int16 logits. */
    for (int o = 0; o < CNN_W::N_CLASSES; o++) {
#pragma HLS PIPELINE II=1
        int64_t acc = 0;
        for (int i = 0; i < CNN_W::PW_CH; i++) {
#pragma HLS UNROLL
            const int64_t prod =
                (int64_t)feat[i] * (int64_t)CNN_W::HEAD_W[o][i];
            acc += fp_round_shift_even(prod, CNN_W::REQUANT_SHIFT);
        }
        acc += ((int64_t)CNN_W::HEAD_B[o]) << CNN_W::REQUANT_SHIFT;
        logits[o] = fp_q12_12_to_q8_8(acc);
        logits_out[o] = logits[o];
    }
    /* Argmax: strict '>' keeps the first class on ties. */
    int best = 0;
    int16_t best_val = logits[0];
    for (int o = 1; o < CNN_W::N_CLASSES; o++) {
#pragma HLS UNROLL
        if (logits[o] > best_val) {
            best_val = logits[o];
            best = o;
        }
    }
    *pred_out = best;
}
