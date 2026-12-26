void SNN_TOP(const int16_t *input_win, int *pred_out,
             uint16_t enc_out[SNN_W::TIME_STEPS],
             int32_t logits_out[SNN_W::N_CLASSES],
             int32_t activity_out[4]) {
#pragma HLS INTERFACE m_axi port=input_win offset=slave bundle=gmem depth=900
#pragma HLS INTERFACE s_axilite port=input_win bundle=control
#pragma HLS INTERFACE s_axilite port=pred_out bundle=control
#pragma HLS INTERFACE s_axilite port=enc_out bundle=control
#pragma HLS INTERFACE s_axilite port=logits_out bundle=control
#pragma HLS INTERFACE s_axilite port=activity_out bundle=control
#pragma HLS INTERFACE s_axilite port=return bundle=control

    static int16_t img[SNN_W::N_CH][SNN_W::WINDOW];
    static uint16_t enc_mask[SNN_W::TIME_STEPS];
    static int32_t v1[SNN_W::HIDDEN1];
    static int32_t v2[SNN_W::HIDDEN2];
    static int32_t vo[SNN_W::N_CLASSES];
    static uint8_t spk1[SNN_W::HIDDEN1];
    static uint8_t spk2[SNN_W::HIDDEN2];
    static int32_t logits[SNN_W::N_CLASSES];
#pragma HLS BIND_STORAGE variable=img      type=ram_2p impl=bram
#pragma HLS BIND_STORAGE variable=enc_mask type=ram_2p impl=lutram
#pragma HLS BIND_STORAGE variable=v1       type=ram_2p impl=lutram
#pragma HLS BIND_STORAGE variable=v2       type=ram_2p impl=lutram
#pragma HLS BIND_STORAGE variable=vo       type=ram_2p impl=lutram
#pragma HLS BIND_STORAGE variable=spk1     type=ram_2p impl=lutram
#pragma HLS BIND_STORAGE variable=spk2     type=ram_2p impl=lutram
#pragma HLS BIND_STORAGE variable=logits   type=ram_2p impl=lutram

    /* Load channel-major Q7 input window from AXI memory. */
    for (int i = 0; i < SNN_W::N_CH * SNN_W::WINDOW; i++) {
#pragma HLS PIPELINE II=1
        img[i / SNN_W::WINDOW][i % SNN_W::WINDOW] = input_win[i];
    }

    /* Reset neuron state for this invocation (no state across calls). */
    for (int j = 0; j < SNN_W::HIDDEN1; j++) {
#pragma HLS PIPELINE II=1
        v1[j] = 0;
        v2[j] = 0;
        spk1[j] = 0;
        spk2[j] = 0;
    }
    for (int o = 0; o < SNN_W::N_CLASSES; o++) {
#pragma HLS PIPELINE II=1
        vo[o] = 0;
        logits[o] = 0;
    }

    /* Signed delta-threshold spike encoder (block sums / differences). */
    int32_t prev_s[SNN_W::N_CH];
#pragma HLS ARRAY_PARTITION variable=prev_s complete dim=1
    for (int c = 0; c < SNN_W::N_CH; c++) {
#pragma HLS UNROLL
        prev_s[c] = 0;
    }
    int32_t input_total = 0;
    for (int t = 0; t < SNN_W::TIME_STEPS; t++) {
        uint16_t mask = 0;
        const int base = t * SNN_W::ENC_BLOCK;
        for (int c = 0; c < SNN_W::N_CH; c++) {
            int32_t s = (int32_t)img[c][base] +
                        (int32_t)img[c][base + 1] +
                        (int32_t)img[c][base + 2];
            int32_t d = (t == 0) ? s : (s - prev_s[c]);
            prev_s[c] = s;
            if (d > SNN_W::THETA_I) {
                mask |= (uint16_t)(1u << c);
                input_total += 1;
            }
            if (d < -SNN_W::THETA_I) {
                mask |= (uint16_t)(1u << (c + SNN_W::N_CH));
                input_total += 1;
            }
        }
        enc_mask[t] = mask;
        enc_out[t] = mask;
    }

    int32_t h1_total = 0;
    int32_t h2_total = 0;
    int32_t out_total = 0;

    /* Tick-synchronous inference: all three layers advance per time step. */
    for (int t = 0; t < SNN_W::TIME_STEPS; t++) {
        const uint16_t in_mask = enc_mask[t];

        /* Layer 1: 12 binary inputs -> 64 LIF neurons. */
        for (int j = 0; j < SNN_W::HIDDEN1; j++) {
            int32_t acc = (int32_t)SNN_W::L1_B[j];
            for (int i = 0; i < SNN_W::SPIKE_CHANNELS; i++) {
#pragma HLS PIPELINE II=1
                if ((in_mask >> i) & 1u) {
                    acc += (int32_t)SNN_W::L1_W[j][i];
                }
            }
            acc = fp_sat_i32((int64_t)acc);
            const int32_t decayed = (int32_t)fp_floor_rshift(
                (int64_t)SNN_W::BETA_Q * (int64_t)v1[j], SNN_W::SHIFT);
            int32_t v = decayed + acc;
            const int32_t sp = (v >= SNN_W::THRESHOLD_Q1) ? 1 : 0;
            if (sp) {
                v -= SNN_W::THRESHOLD_Q1;
                h1_total += 1;
            }
            v1[j] = v;
            spk1[j] = (uint8_t)sp;
        }

        /* Layer 2: 64 -> 64 LIF neurons. */
        for (int j = 0; j < SNN_W::HIDDEN2; j++) {
            int32_t acc = (int32_t)SNN_W::L2_B[j];
            for (int i = 0; i < SNN_W::HIDDEN1; i++) {
#pragma HLS PIPELINE II=1
                if (spk1[i]) {
                    acc += (int32_t)SNN_W::L2_W[j][i];
                }
            }
            acc = fp_sat_i32((int64_t)acc);
            const int32_t decayed = (int32_t)fp_floor_rshift(
                (int64_t)SNN_W::BETA_Q * (int64_t)v2[j], SNN_W::SHIFT);
            int32_t v = decayed + acc;
            const int32_t sp = (v >= SNN_W::THRESHOLD_Q2) ? 1 : 0;
            if (sp) {
                v -= SNN_W::THRESHOLD_Q2;
                h2_total += 1;
            }
            v2[j] = v;
            spk2[j] = (uint8_t)sp;
        }

        /* Layer 3: 64 -> 5 output LIF neurons with spike-count readout. */
        for (int o = 0; o < SNN_W::N_CLASSES; o++) {
            int32_t acc = (int32_t)SNN_W::L3_B[o];
            for (int i = 0; i < SNN_W::HIDDEN2; i++) {
#pragma HLS PIPELINE II=1
                if (spk2[i]) {
                    acc += (int32_t)SNN_W::L3_W[o][i];
                }
            }
            acc = fp_sat_i32((int64_t)acc);
            const int32_t decayed = (int32_t)fp_floor_rshift(
                (int64_t)SNN_W::BETA_OUT_Q * (int64_t)vo[o], SNN_W::SHIFT);
            int32_t v = decayed + acc;
            const int32_t sp = (v >= SNN_W::READOUT_THRESHOLD_Q) ? 1 : 0;
            if (sp) {
                v -= SNN_W::READOUT_THRESHOLD_Q;
                logits[o] += 1;
                out_total += 1;
            }
            vo[o] = v;
        }
    }

    activity_out[0] = input_total;
    activity_out[1] = h1_total;
    activity_out[2] = h2_total;
    activity_out[3] = out_total;

    int best = 0;
    int32_t best_val = logits[0];
    for (int o = 0; o < SNN_W::N_CLASSES; o++) {
        logits_out[o] = logits[o];
        if (o > 0 && logits[o] > best_val) {
            best_val = logits[o];
            best = o;
        }
    }
    *pred_out = best;
}
