# 09 - Verification and Results

Status: Phase 4 verification and measurement campaign complete (2026-12-26). Measurement contract: `docs/14-phase4-plan.md` (protocol `phase4-v1`). Every number in this document is taken from the generated summary `results/phase4/phase4_summary.md` / `phase4_summary.json` (schema `phase4-summary-v1`, created 2026-12-26T01:52:41+00:00), which `scripts/phase4_collect.py` computes only from the evidence files under `results/phase4/` and the frozen `results/phase4/manifest.json`. All twelve configurations are the frozen Phase 3 bitstreams and ELFs; Phase 4 changed no firmware, RTL, HLS, ML asset or Phase 1-3 result.

**Campaign status: COMPLETE - all scheduled evidence present, every validation check passed, 0 violations.**

## 1. What was measured

The six items of `docs/08-build-and-run.md` section 8 were run as specified in `docs/14-phase4-plan.md`:

| Item | What was run | Evidence |
|---|---|---|
| Primary endpoint: exact-window board accuracy | 6 `*_replay` builds; the 2745 frozen protocol v1.1 test windows sent via `DIRECT_INFER` (`repeats=3` folded in each request) plus a fixed shuffled 200-window independent pass (`seed=20261226`) | `results/phase4/accuracy/<project>/direct.json`, `direct_records.npz`, `confusion.png` |
| Supplementary endpoint: whole-recording replay parity | 6 `*_replay` builds; all 472 frozen test recordings replayed in their own session (mailbox -> PL filter -> ring -> PS -> inference) | `results/phase4/accuracy/<project>/replay.json`, `replay_records.npz` |
| Still-board live validation | 6 `*_live` builds x 3 rate runs (`include_window=False`) + 3 capture runs (`include_window=True`), 30 s each, board at rest (no active gestures) | `results/phase4/live/still/<project>_{rate,capture}_run{1..3}.{json,npz}` |
| Drop/gap/error accounting campaign | 26 variant-scenario pairs x 3 repeats = 78 records (stalls, overflow, malformed IIR frames, unread overwrite, ring wrap, mailbox backpressure) | `results/phase4/accounting/<project>_<scenario>_run{1..3}.json` |
| Resources, timing and power | 12 routed Vivado reports, FIR Compiler standalone qualification, 7 HLS IP summaries | `results/phase4/resources/resources_power.json` |
| Offline preflight | Frozen fixed-point metrics reproduced from the prepared inputs, dataset-route vs physical-route q comparison, input determinism, `software_eval` spot check | `results/phase4/preflight/host_reference.json`, `results/phase4/inputs/*.npz` |

## 2. Campaign validation summary

| Check | Result |
|---|---|
| Manifest frozen artifacts (SHA-256) | 43/43 |
| Manifest prepared inputs (SHA-256) | 6/6 |
| Manifest scripts (SHA-256) | 7/7 |
| Preflight `host_reference.json` valid | yes |
| Direct accuracy records valid | 6/6 |
| Replay parity records valid | 6/6 |
| Still-board rate runs valid | 18/18 |
| Still-board capture runs valid | 18/18 |
| Accounting repeats valid | 78/78 |
| Resources/power record valid | yes |
| Expected evidence files present | 171/171 |
| Validation violations | 0 |
| Unexpected files under `results/phase4/` | 0 |

Manifest: 43 frozen Phase 1-3 files (12 bitstreams, 12 ELFs, `ml/weights/manifest.json`, `ml/norm_stats.json`, `ml/splits.json`, `ml/results/data/windows.csv`, FIR coefficients `fir.json`/`fir.coe`, IIR sections `iir_sos.json`, 6 weight files and the 6 frozen `test_*.json` metrics), 6 prepared test input bundles and 7 Phase 4 scripts. Each evidence record carries its own `provenance` block with the bitstream, ELF and script SHA-256 values it was produced with, and the collector re-verifies those hashes.

## 3. Offline preflight (`results/phase4/preflight/host_reference.json`)

Frozen fixed-point metrics were reproduced offline from the prepared input bundles (`ml/window_dataset.build_dataset` -> `ml.cnn.quantize_input`), and the frozen dataset q route was compared with the physical int16 route (`gesture_reference.preprocess_window`) used for stream parity:

| Config | Fixed acc (frozen) | Fixed macro-F1 | Float acc | Float/fixed agreement | q-route windows w/ diff | q-route values diff | max LSB diff | software_eval spot |
|---|---|---|---|---|---|---|---|---|
| cnn_raw | 0.6175 | 0.6093 | 0.6171 | 0.9960 | 1 | 1/2470500 | 1 | 20 windows, all match=yes |
| cnn_fir | 0.6098 | 0.5908 | 0.6120 | 0.9934 | 4 | 4/2470500 | 1 | 20 windows, all match=yes |
| cnn_iir | 0.6175 | 0.5979 | 0.6189 | 0.9942 | 10 | 10/2470500 | 1 | 20 windows, all match=yes |
| snn_raw | 0.5577 | 0.5182 | 0.5647 | 0.9206 | 0 | 0/2470500 | 0 | 20 windows, all match=yes |
| snn_fir | 0.5628 | 0.5204 | 0.5515 | 0.8903 | 3 | 3/2470500 | 1 | 20 windows, all match=yes |
| snn_iir | 0.5723 | 0.5294 | 0.5814 | 0.8951 | 0 | 0/2470500 | 0 | 20 windows, all match=yes |

- All six frozen `metrics_fixed` values are reproduced exactly from the prepared bundles; the test split is user `igor`, 472 recordings, 2745 windows with class supports circle 557, idle 626, square 749, stroke 217, triangle 596.
- Prepared input bundles are deterministic across re-runs (`prepared_inputs_match_previous_run = True`).
- The two q routes differ by at most 1 LSB in at most 10 of 2,470,500 values (one to four windows per condition; zero for SNN raw and SNN IIR). The frozen dataset route is used for the primary accuracy endpoint; the physical int16 route is used for replay and live parity, where the window is produced from int16 physical samples by the same preprocessing the board streams implement.
- Float vs fixed-point agreement is 0.9960/0.9934/0.9942 (CNN raw/FIR/IIR) and 0.9206/0.8903/0.8951 (SNN raw/FIR/IIR): the fixed-point cores reproduce the float reference prediction on nearly all windows, less often for SNN.

## 4. Primary endpoint: exact-window board accuracy

The 2745 frozen protocol v1.1 test windows were sent once each via `DIRECT_INFER` (`repeats=3` inside each request) on each replay build; a fixed shuffled 200-window subset (`seed=20261226`) was sent as independent single requests. Board results are compared with the frozen fixed-point software reference on the same prepared inputs.

### 4.1 Summary

| Configuration | Board acc | Board macro-F1 | Ref fixed acc | Pred agree | Logit agree | Max abs logit diff | Repeat 3/3 | Shuffled (pred/logits) | Matches frozen |
|---|---|---|---|---|---|---|---|---|---|
| gesture_cnn_raw_replay | 0.6175 | 0.6093 | 0.6175 | 2745/2745 (1.0000) | 2745/2745 (1.0000) | 0 | yes (disagree=0, max diff=0) | 200/200 / 200/200 (full pass 200/200, mismatches=0) | yes |
| gesture_cnn_fir_replay | 0.6098 | 0.5908 | 0.6098 | 2745/2745 (1.0000) | 2745/2745 (1.0000) | 0 | yes (disagree=0, max diff=0) | 200/200 / 200/200 (full pass 200/200, mismatches=0) | yes |
| gesture_cnn_iir_replay | 0.6175 | 0.5979 | 0.6175 | 2745/2745 (1.0000) | 2745/2745 (1.0000) | 0 | yes (disagree=0, max diff=0) | 200/200 / 200/200 (full pass 200/200, mismatches=0) | yes |
| gesture_snn_raw_replay | 0.5577 | 0.5182 | 0.5577 | 2745/2745 (1.0000) | 2745/2745 (1.0000) | 0 | yes (disagree=0, max diff=0) | 200/200 / 200/200 (full pass 200/200, mismatches=0) | yes |
| gesture_snn_fir_replay | 0.5628 | 0.5204 | 0.5628 | 2745/2745 (1.0000) | 2745/2745 (1.0000) | 0 | yes (disagree=0, max diff=0) | 200/200 / 200/200 (full pass 200/200, mismatches=0) | yes |
| gesture_snn_iir_replay | 0.5723 | 0.5294 | 0.5723 | 2745/2745 (1.0000) | 2745/2745 (1.0000) | 0 | yes (disagree=0, max diff=0) | 200/200 / 200/200 (full pass 200/200, mismatches=0) | yes |

### 4.2 Per-configuration detail

**gesture_cnn_raw_replay** (variant ID `0x47530010`)

- Files: `results/phase4/accuracy/gesture_cnn_raw_replay/direct.json`, `direct_records.npz` (per-window pred, logits, reference pred/logits, agreement, timing), `confusion.png`. Record valid: yes; mismatches listed: 0.
- Reference: `ml/results/models/final/test_cnn_raw.json` (fixed acc 0.6175, float acc 0.6171, float/fixed agreement 0.9960).

| Class | Precision | Recall | F1 | Support |
|---|---|---|---|---|
| circle | 0.6354 | 0.6320 | 0.6337 | 557 |
| idle | 1.0000 | 1.0000 | 1.0000 | 626 |
| square | 0.7708 | 0.2964 | 0.4282 | 749 |
| stroke | 0.4243 | 0.7235 | 0.5349 | 217 |
| triangle | 0.3727 | 0.5671 | 0.4498 | 596 |

Confusion matrix (rows = true, columns = predicted, class order circle, idle, square, stroke, triangle):

| true \ pred | circle | idle | square | stroke | triangle |
|---|---|---|---|---|---|
| circle | 352 | 0 | 3 | 11 | 191 |
| idle | 0 | 626 | 0 | 0 | 0 |
| square | 60 | 0 | 222 | 106 | 361 |
| stroke | 15 | 0 | 28 | 157 | 17 |
| triangle | 127 | 0 | 35 | 96 | 338 |

**gesture_cnn_fir_replay** (variant ID `0x47530014`)

- Files: `results/phase4/accuracy/gesture_cnn_fir_replay/direct.json`, `direct_records.npz` (per-window pred, logits, reference pred/logits, agreement, timing), `confusion.png`. Record valid: yes; mismatches listed: 0.
- Reference: `ml/results/models/final/test_cnn_fir.json` (fixed acc 0.6098, float acc 0.6120, float/fixed agreement 0.9934).

| Class | Precision | Recall | F1 | Support |
|---|---|---|---|---|
| circle | 0.5825 | 0.6338 | 0.6071 | 557 |
| idle | 0.9984 | 1.0000 | 0.9992 | 626 |
| square | 0.6400 | 0.4272 | 0.5124 | 749 |
| stroke | 0.3333 | 0.6452 | 0.4396 | 217 |
| triangle | 0.3970 | 0.3943 | 0.3956 | 596 |

Confusion matrix (rows = true, columns = predicted, class order circle, idle, square, stroke, triangle):

| true \ pred | circle | idle | square | stroke | triangle |
|---|---|---|---|---|---|
| circle | 353 | 0 | 8 | 41 | 155 |
| idle | 0 | 626 | 0 | 0 | 0 |
| square | 131 | 0 | 320 | 115 | 183 |
| stroke | 13 | 1 | 44 | 140 | 19 |
| triangle | 109 | 0 | 128 | 124 | 235 |

**gesture_cnn_iir_replay** (variant ID `0x47530018`)

- Files: `results/phase4/accuracy/gesture_cnn_iir_replay/direct.json`, `direct_records.npz` (per-window pred, logits, reference pred/logits, agreement, timing), `confusion.png`. Record valid: yes; mismatches listed: 0.
- Reference: `ml/results/models/final/test_cnn_iir.json` (fixed acc 0.6175, float acc 0.6189, float/fixed agreement 0.9942).

| Class | Precision | Recall | F1 | Support |
|---|---|---|---|---|
| circle | 0.5694 | 0.8025 | 0.6662 | 557 |
| idle | 1.0000 | 1.0000 | 1.0000 | 626 |
| square | 0.7276 | 0.2710 | 0.3949 | 749 |
| stroke | 0.3811 | 0.8571 | 0.5277 | 217 |
| triangle | 0.4109 | 0.3909 | 0.4007 | 596 |

Confusion matrix (rows = true, columns = predicted, class order circle, idle, square, stroke, triangle):

| true \ pred | circle | idle | square | stroke | triangle |
|---|---|---|---|---|---|
| circle | 447 | 0 | 0 | 32 | 78 |
| idle | 0 | 626 | 0 | 0 | 0 |
| square | 144 | 0 | 203 | 146 | 256 |
| stroke | 27 | 0 | 4 | 186 | 0 |
| triangle | 167 | 0 | 72 | 124 | 233 |

**gesture_snn_raw_replay** (variant ID `0x47530011`)

- Files: `results/phase4/accuracy/gesture_snn_raw_replay/direct.json`, `direct_records.npz` (per-window pred, logits, reference pred/logits, agreement, timing), `confusion.png`. Record valid: yes; mismatches listed: 0.
- Reference: `ml/results/models/final/test_snn_raw.json` (fixed acc 0.5577, float acc 0.5647, float/fixed agreement 0.9206).

| Class | Precision | Recall | F1 | Support |
|---|---|---|---|---|
| circle | 0.4945 | 0.5637 | 0.5268 | 557 |
| idle | 0.9984 | 0.9920 | 0.9952 | 626 |
| square | 0.5496 | 0.4806 | 0.5128 | 749 |
| stroke | 0.1836 | 0.3502 | 0.2409 | 217 |
| triangle | 0.3819 | 0.2685 | 0.3153 | 596 |

Confusion matrix (rows = true, columns = predicted, class order circle, idle, square, stroke, triangle):

| true \ pred | circle | idle | square | stroke | triangle |
|---|---|---|---|---|---|
| circle | 314 | 0 | 55 | 112 | 76 |
| idle | 0 | 621 | 0 | 5 | 0 |
| square | 145 | 1 | 360 | 91 | 152 |
| stroke | 52 | 0 | 58 | 76 | 31 |
| triangle | 124 | 0 | 182 | 130 | 160 |

**gesture_snn_fir_replay** (variant ID `0x47530015`)

- Files: `results/phase4/accuracy/gesture_snn_fir_replay/direct.json`, `direct_records.npz` (per-window pred, logits, reference pred/logits, agreement, timing), `confusion.png`. Record valid: yes; mismatches listed: 0.
- Reference: `ml/results/models/final/test_snn_fir.json` (fixed acc 0.5628, float acc 0.5515, float/fixed agreement 0.8903).

| Class | Precision | Recall | F1 | Support |
|---|---|---|---|---|
| circle | 0.5034 | 0.5260 | 0.5145 | 557 |
| idle | 0.9874 | 1.0000 | 0.9937 | 626 |
| square | 0.5417 | 0.5207 | 0.5310 | 749 |
| stroke | 0.1983 | 0.3318 | 0.2483 | 217 |
| triangle | 0.3677 | 0.2752 | 0.3148 | 596 |

Confusion matrix (rows = true, columns = predicted, class order circle, idle, square, stroke, triangle):

| true \ pred | circle | idle | square | stroke | triangle |
|---|---|---|---|---|---|
| circle | 293 | 1 | 39 | 113 | 111 |
| idle | 0 | 626 | 0 | 0 | 0 |
| square | 153 | 1 | 390 | 66 | 139 |
| stroke | 25 | 3 | 85 | 72 | 32 |
| triangle | 111 | 3 | 206 | 112 | 164 |

**gesture_snn_iir_replay** (variant ID `0x47530019`)

- Files: `results/phase4/accuracy/gesture_snn_iir_replay/direct.json`, `direct_records.npz` (per-window pred, logits, reference pred/logits, agreement, timing), `confusion.png`. Record valid: yes; mismatches listed: 0.
- Reference: `ml/results/models/final/test_snn_iir.json` (fixed acc 0.5723, float acc 0.5814, float/fixed agreement 0.8951).

| Class | Precision | Recall | F1 | Support |
|---|---|---|---|---|
| circle | 0.5558 | 0.5009 | 0.5269 | 557 |
| idle | 0.9968 | 1.0000 | 0.9984 | 626 |
| square | 0.5453 | 0.4980 | 0.5206 | 749 |
| stroke | 0.1462 | 0.2581 | 0.1867 | 217 |
| triangle | 0.4325 | 0.3977 | 0.4143 | 596 |

Confusion matrix (rows = true, columns = predicted, class order circle, idle, square, stroke, triangle):

| true \ pred | circle | idle | square | stroke | triangle |
|---|---|---|---|---|---|
| circle | 279 | 0 | 47 | 139 | 92 |
| idle | 0 | 626 | 0 | 0 | 0 |
| square | 109 | 0 | 373 | 92 | 175 |
| stroke | 28 | 2 | 87 | 56 | 44 |
| triangle | 86 | 0 | 177 | 96 | 237 |

### 4.3 Observations

- The board reproduces the frozen fixed-point software reference exactly on all six configurations: 2745/2745 predictions and 2745/2745 logit vectors agree, maximum absolute logit difference 0, the three folded repeats agree on every request, and the shuffled independent pass agrees 200/200 (0 mismatches). The board therefore adds no error to the frozen software results, and the differences between configurations below are the software differences, not board effects.
- Accuracy (macro-F1) on the 2745-window test split: CNN raw 0.6175 (0.6093), CNN FIR 0.6098 (0.5908), CNN IIR 0.6175 (0.5979); SNN raw 0.5577 (0.5182), SNN FIR 0.5628 (0.5204), SNN IIR 0.5723 (0.5294).
- Every CNN configuration has higher test accuracy than every SNN configuration (lowest CNN 0.6098 > highest SNN 0.5723). The best macro-F1 is CNN raw (0.6093). Among CNN, raw and IIR tie on accuracy (0.6175) with raw higher on macro-F1; among SNN, IIR is highest on both accuracy and macro-F1.
- Idle recall is 1.0000 in all six configurations except SNN raw (0.9920: 5 idle windows predicted as stroke). Idle precision is 1.0000 for CNN raw and CNN IIR; for the other four a few non-idle windows are predicted as idle (CNN FIR 1, SNN raw 1, SNN FIR 8, SNN IIR 2), giving idle precision 0.9874-0.9984.
- Stroke (217 windows) has the lowest F1 for SNN (0.1867-0.2483) and is also weak for CNN (0.4396-0.5349). For CNN the lowest recall is square or triangle (square 0.2710-0.4272, triangle 0.3909-0.5671); for SNN it is stroke or triangle (stroke 0.2581-0.3502, triangle 0.2685-0.3977). Per-class precision/recall/F1 and confusion matrices for all configurations are in section 4.2.
- **FIR vs IIR on the test set (selection reversal, reported honestly).** FIR was selected on the validation split only (`docs/03-fir-iir-filters.md` section 9: validation mean macro-F1 0.7890 vs 0.7644, mean accuracy 0.8247 vs 0.7961). On the frozen held-out test set the order reverses for both models: IIR has higher accuracy and macro-F1 than FIR (CNN IIR 0.6175 / 0.5979 vs FIR 0.6098 / 0.5908; SNN IIR 0.5723 / 0.5294 vs FIR 0.5628 / 0.5204). The difference is small (IIR minus FIR accuracy 0.0095 or less) and the selection is not changed post hoc; the test metrics are reported as measured.

## 5. Supplementary endpoint: whole-recording replay parity

Each of the 472 frozen test recordings was replayed in its own session (128-sample chunks, warm filter state reset per recording; flags 3 = `warm|filter_en` for FIR/IIR, 0 for raw) through the full mailbox -> PL filter -> ring -> PS -> inference path. Board-emitted 25-grid windows were compared with the physical int16 host route. Overlap accuracy is computed only on emitted windows that coincide with a frozen protocol v1.1 test window (supplementary; non-protocol emitted windows carry no label and no accuracy claim).

| Configuration | Sessions ok/failed | Samples | Chunks | Emitted windows | Counters reconciled | q parity | Result parity | Overlap n | Overlap acc | Overlap macro-F1 | Determinism |
|---|---|---|---|---|---|---|---|---|---|---|---|
| gesture_cnn_raw_replay | 472/0 | 133335 | 1262 | 2758 | yes | 2758/2758 | 2758/2758 pred, 2758/2758 logits, result_ok=2758/2758, mismatches=0 | 1124 | 0.7562 | 0.5871 | yes |
| gesture_cnn_fir_replay | 472/0 | 133335 | 1262 | 2758 | yes | 2758/2758 | 2758/2758 pred, 2758/2758 logits, result_ok=2758/2758, mismatches=0 | 1124 | 0.7367 | 0.5563 | yes |
| gesture_cnn_iir_replay | 472/0 | 133335 | 1262 | 2758 | yes | 2758/2758 | 2758/2758 pred, 2758/2758 logits, result_ok=2758/2758, mismatches=0 | 1124 | 0.7731 | 0.5948 | yes |
| gesture_snn_raw_replay | 472/0 | 133335 | 1262 | 2758 | yes | 2758/2758 | 2758/2758 pred, 2758/2758 logits, result_ok=2758/2758, mismatches=0 | 1124 | 0.7002 | 0.4920 | yes |
| gesture_snn_fir_replay | 472/0 | 133335 | 1262 | 2758 | yes | 2758/2758 | 2758/2758 pred, 2758/2758 logits, result_ok=2758/2758, mismatches=0 | 1124 | 0.7046 | 0.4905 | yes |
| gesture_snn_iir_replay | 472/0 | 133335 | 1262 | 2758 | yes | 2758/2758 | 2758/2758 pred, 2758/2758 logits, result_ok=2758/2758, mismatches=0 | 1124 | 0.7073 | 0.4979 | yes |

Counters (identical totals for every configuration except the filter counters, which apply to FIR/IIR only):

| Counter | Raw replay builds (CNN raw, SNN raw) | FIR/IIR replay builds (CNN, SNN) |
|---|---|---|
| `n_samples_written` | 133335 | 133335 |
| `n_samples_read` | 133335 | 133335 |
| `src_count` | 133335 | 133335 |
| `src_drop_count` | 0 | 0 |
| `n_missing` | 0 | 0 |
| `n_pending_unread` | 0 | 0 |
| `n_gap_events` | 0 | 0 |
| `n_windows_used` | 2758 | 2758 |
| `n_windows_rejected` | 0 | 0 |
| `n_predictions` | 2758 | 2758 |
| `ring0_wrap_count` | 0 | 0 |
| `ring1_wrap_count` | 0 | 0 |
| `ring1_write_count` | 0 | 0 |
| `filter_out_count` | 0 | 133335 |
| `filter_err_count` | 0 | 0 |

- All 472 sessions per configuration completed without error; all 133,335 test samples per configuration were written, read and matched, and all 2758 emitted windows matched the host q bit-exactly and produced the same prediction and logits as `software_eval` (mismatches 0 across all six configurations).
- `ring0_wrap_count` is 0 in every replay session because each recording runs in its own session and the longest test recording is 636 samples, below the 1024-sample ring depth. Ring wrap with an active reader is exercised separately in the accounting campaign (`ring_wrap_active`, 1200 samples: wrap count 1, 43/43 windows parity).
- Determinism: re-running one recording (`session_igor/circle/circle_001`, 9 windows) and a three-recording sequence (25 windows) produced identical records on every configuration.
- Overlap accuracy (n = 1124 of 2758 emitted windows; support circle 240, idle 559, square 146, stroke 45, triangle 134) is **supplementary only** and is not comparable with the primary endpoint: it is a different, easier subset of windows from a different input route (physical int16). It is reported here only to show that the full stream path produces correct inference results; the primary accuracy figures are those in section 4.

## 6. Stage timings

All values in microseconds (median unless noted). The firmware computes `total = ring_read + win_prep + input_write + core_exec + result_read`; `uart_rx` and `uart_tx` are transfer times and are reported separately. Rate and capture live runs are reported separately and never pooled together.

### 6.1 Direct `DIRECT_INFER` (2745 windows per configuration)

Direct calls exercise only the core path (`ring_read = win_prep = 0`; `uart_rx` is the 1800-byte q-window downlink on every request, mean 20.19 ms; `uart_tx` is the response frame, median 5.34 ms). Host call time is the host-side elapsed time per request; the shuffled pass sends the 200 windows as independent single requests.

| Configuration | input_write | core_exec | result_read | total | host call ms (median) | host call ms (p95) | shuffled host ms (median) |
|---|---|---|---|---|---|---|---|
| gesture_cnn_raw_replay | 257.0 | 1958.0 | 267.0 | 2482.0 | 63.106 | 64.528 | 42.165 |
| gesture_cnn_fir_replay | 257.0 | 1958.0 | 268.0 | 2483.0 | 63.043 | 64.386 | 42.698 |
| gesture_cnn_iir_replay | 257.0 | 1958.0 | 268.0 | 2483.0 | 63.004 | 64.398 | 42.242 |
| gesture_snn_raw_replay | 257.0 | 2628.0 | 281.0 | 3166.0 | 63.359 | 64.931 | 42.565 |
| gesture_snn_fir_replay | 257.0 | 2628.0 | 281.0 | 3166.0 | 63.438 | 64.946 | 42.709 |
| gesture_snn_iir_replay | 257.0 | 2628.0 | 282.0 | 3167.0 | 63.520 | 65.092 | 42.715 |

`core_exec` is constant 1958 us (CNN) and 2628 us (SNN), and `total` 2482-2483 us (CNN) and 3166-3167 us (SNN). `uart_rx` mean is 20,192 us for every configuration; `uart_tx` median 5,336 us.

### 6.2 Replay sessions (eight-stage path, 2758 emitted windows per configuration)

| Configuration | ring_read | win_prep | input_write | core_exec | result_read | uart_tx | total | push ms/chunk (median) | push ms/chunk (p95) | session ms (median) |
|---|---|---|---|---|---|---|---|---|---|---|
| gesture_cnn_raw_replay | 54.0 | 403.0 | 257.0 | 1958.0 | 267.0 | 66.0 | 2940.0 | 91.468 | 122.953 | 274.1 |
| gesture_cnn_fir_replay | 54.0 | 404.0 | 257.0 | 1958.0 | 267.0 | 66.0 | 2941.0 | 91.532 | 122.850 | 274.3 |
| gesture_cnn_iir_replay | 54.0 | 404.0 | 257.0 | 1958.0 | 268.0 | 66.0 | 2941.0 | 91.958 | 123.808 | 275.6 |
| gesture_snn_raw_replay | 54.0 | 404.0 | 257.0 | 2628.0 | 281.0 | 66.0 | 3625.0 | 92.701 | 124.374 | 276.4 |
| gesture_snn_fir_replay | 54.0 | 404.0 | 257.0 | 2628.0 | 280.0 | 66.0 | 3624.0 | 92.836 | 124.700 | 276.7 |
| gesture_snn_iir_replay | 54.0 | 403.0 | 257.0 | 2628.0 | 281.0 | 66.0 | 3624.0 | 92.667 | 124.838 | 277.4 |

`uart_tx` in a replay record is the firmware's duration of the *preceding* UART response frame (`last_tx_us`); it is bimodal (66 us median; 108,066 us p95 when that frame carried a large window payload) and does not enter `total`. Host-side per-chunk push time is 91.5-92.8 ms median (122.9-124.8 ms p95) and a full 472-recording session is 274-277 ms median on the host; the device-side per-window path is 2940-2941 us (CNN) and 3624-3625 us (SNN).

### 6.3 Still-board live runs (36 runs: 6 builds x 3 rate + 3 capture, 30 s each)

The board was at rest, so every window is an idle condition; no active gesture was performed. Each run has 3104 samples and 119 windows; sample rate 103.47 Hz; prediction period 241.559-241.560 ms (241.560 ms median) -> 4.140 Hz; first prediction at 1.452-1.453 s; idle fraction 1.0000 and idle dominant in every run; 0 exceptions in any run.

Pooled per configuration (runs pooled only within the same mode):

| Configuration | Mode | Runs | Windows | ring_read | win_prep | input_write | core_exec | result_read | uart_tx | total (median us) | Idle frac pooled | All idle dominant |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| gesture_cnn_raw_live | rate | 3 | 357 | 54.0 | 400.0 | 257.0 | 1958.0 | 267.0 | 1707.0 | 2937.0 | 1.0000 | yes |
| gesture_cnn_raw_live | capture | 3 | 357 | 54.0 | 400.0 | 257.0 | 1958.0 | 268.0 | 21147.0 | 2937.0 | 1.0000 | yes |
| gesture_cnn_fir_live | rate | 3 | 357 | 54.0 | 388.0 | 257.0 | 1958.0 | 268.0 | 1707.0 | 2925.0 | 1.0000 | yes |
| gesture_cnn_fir_live | capture | 3 | 357 | 54.0 | 389.0 | 257.0 | 1958.0 | 268.0 | 21147.0 | 2926.0 | 1.0000 | yes |
| gesture_cnn_iir_live | rate | 3 | 357 | 54.0 | 402.0 | 257.0 | 1958.0 | 268.0 | 1707.0 | 2939.0 | 1.0000 | yes |
| gesture_cnn_iir_live | capture | 3 | 357 | 54.0 | 403.0 | 257.0 | 1958.0 | 269.0 | 21147.0 | 2941.0 | 1.0000 | yes |
| gesture_snn_raw_live | rate | 3 | 357 | 53.0 | 376.0 | 257.0 | 2628.0 | 281.0 | 1707.0 | 3595.0 | 1.0000 | yes |
| gesture_snn_raw_live | capture | 3 | 357 | 53.0 | 377.0 | 257.0 | 2628.0 | 281.0 | 21147.0 | 3596.0 | 1.0000 | yes |
| gesture_snn_fir_live | rate | 3 | 357 | 53.0 | 398.0 | 257.0 | 2628.0 | 281.0 | 1707.0 | 3617.0 | 1.0000 | yes |
| gesture_snn_fir_live | capture | 3 | 357 | 53.0 | 399.0 | 257.0 | 2628.0 | 281.0 | 21147.0 | 3618.0 | 1.0000 | yes |
| gesture_snn_iir_live | rate | 3 | 357 | 54.0 | 373.0 | 257.0 | 2628.0 | 282.0 | 1707.0 | 3593.0 | 1.0000 | yes |
| gesture_snn_iir_live | capture | 3 | 357 | 54.0 | 374.0 | 257.0 | 2628.0 | 282.0 | 21147.0 | 3595.0 | 1.0000 | yes |

Rate and capture runs differ mainly in `uart_tx` (1707 us vs 21,147 us) because capture frames carry the 1800-byte q window; the per-window processing `total` is the same in both modes (2937/2937 us CNN raw, etc.).

Capture-run parity and q verification (per run with ring capture):

| Check | Per run (18 capture runs) | Pooled per configuration (3 runs) |
|---|---|---|
| Board vs `software_eval` prediction | 119/119 each | 357/357 |
| Board vs `software_eval` logits | 119/119 each | 357/357 |
| q verified bit-exact vs ring/preprocess | 35/35 each | 105/105 |

The 35 q checks per run are the windows whose 150 samples are fully retained in the 1024-sample ring at stop; the remaining windows are still compared via prediction/logits parity (119/119 per run). On filtered live builds the raw ring1 sequence numbers equal the filtered ring0 sequence numbers for every captured slot (`ring1_seqs_eq_ring0 = yes`), and raw builds retain ring0 only (`n_ring1 = None`).

Filter busy metrics from status snapshots (filtered live builds; identical across all 6 runs of each build):

| Configuration | Busy cycles delta | Busy us/sample | Busy us/window | Last latency cycles | Last latency us |
|---|---|---|---|---|---|
| gesture_cnn_fir_live | 577104 | 1.8592 | 48.496 | 182 | 1.820 |
| gesture_cnn_iir_live | 105537 | 0.3400 | 8.869 | 33 | 0.330 |
| gesture_snn_fir_live | 577104 | 1.8592 | 48.496 | 182 | 1.820 |
| gesture_snn_iir_live | 105537 | 0.3400 | 8.869 | 33 | 0.330 |

The FIR filter is busy 1.8592 us per sample (48.496 us per 25-sample window; last-sample latency 182 cycles = 1.820 us at 100 MHz), the IIR filter 0.3400 us per sample (8.869 us per window; last-sample latency 33 cycles = 0.330 us). Both are small against the 241.56 ms prediction period.

## 7. Drop/gap/error accounting campaign

Seventy-eight records: 26 variant-scenario pairs x 3 repeats, each with setup/reset between repeats and full counter snapshots. Every record passed all of its named checks; the collector recomputes independent invariants from the evidence.

| Scenario | Variants | Repeats | Records | Named checks per record | All passed |
|---|---|---|---|---|---|
| source_stall_gap | 2 (gesture_cnn_raw_live, gesture_snn_raw_live) | 3 each | 6 | 26 | yes |
| filter_stall | 4 (gesture_cnn_fir_live, gesture_cnn_iir_live, gesture_snn_fir_live, gesture_snn_iir_live) | 3 each | 12 | 29 | yes |
| unread_overwrite | 6 (gesture_cnn_fir_live, gesture_cnn_iir_live, gesture_cnn_raw_live, gesture_snn_fir_live, gesture_snn_iir_live, gesture_snn_raw_live) | 3 each | 18 | 21-29 | yes |
| replay_backpressure | 6 (gesture_cnn_fir_replay, gesture_cnn_iir_replay, gesture_cnn_raw_replay, gesture_snn_fir_replay, gesture_snn_iir_replay, gesture_snn_raw_replay) | 3 each | 18 | 40-41 | yes |
| ring_wrap_active | 6 (gesture_cnn_fir_replay, gesture_cnn_iir_replay, gesture_cnn_raw_replay, gesture_snn_fir_replay, gesture_snn_iir_replay, gesture_snn_raw_replay) | 3 each | 18 | 41-42 | yes |
| iir_framing | 2 (gesture_cnn_iir_replay, gesture_snn_iir_replay) | 3 each | 6 | 66 | yes |

Total named checks passed: 2856 across 78 records.

**source_stall_gap** (raw live builds, CNN and SNN; 3 repeats each). The ring-read consumer was stalled for 1.4 s (`RING_STALL`) while the live source kept sampling. During the stall `ring_stall` and `live_overflow` were set with 0 ring writes; at resume the status snapshot recorded `src_drop_count` = 84 dropped samples. After resume 111 samples were accepted (sequence 0..194, span 195 = 111 accepted + 84 dropped, 1 contiguous gap) and `src_count = ring0_write_count = accepted_count` = 111. The first accepted sample after the gap is non-zero; `live_overflow` is sticky and cleared by `STATUS_CLEAR` (`after_clear_live_overflow = False`). Note: the live-source acquisition (and its drop counter) is reset when `SRC_EN` is cleared (`reset_acq` in `gesture_live_source.vhd`), so `src_drop_count` reads 0 after the run stops; the at-resume snapshot and the sequence-number gap are the drops evidence (`drops_cleared_on_stop` check).

**filter_stall** (FIR and IIR live builds, CNN and SNN; 3 repeats each). The ring read was stalled for 1.4 s while the filter output had no consumer. At resume `src_drop_count` = 94; 111 samples were accepted and filtered (sequence 0..204, one gap, span 205 = 111 + 94), with `filter_out_count = ring0_write_count = ring1_write_count = accepted_count` = 111; the filtered stream from the accepted raw samples is bit-exact against `ml.filters.{fir,iir}_fixed` (`filtered_exact_after_gap = True`), and the first valid raw sample after the gap is non-zero.

**unread_overwrite** (all 6 live builds; 3 repeats each). Live sampling ran for 10.5 s (`OVERWRITE_MS`) with no ring reads. 1088-1089 samples were written into the 1024-sample ring (wrap count 1, `expected_wrap = 1`): the overwritten old slots read invalid (`old_slots_valid_ring0 = 0`, and on filtered builds `old_slots_valid_ring1 = 0`), and exactly the last 1024 samples remain valid and contiguous (retained start/first seq 64-65, last seq 1087-1088, `retained_count` = 1024, `retained_valid_ring0` = 1024, and on filtered builds `retained_valid_ring1 = 1024`). On filtered builds the retained raw ring1 suffix, filtered on the host with warm init, matches the device ring1 stream bit-exactly from settling index 43-46 (FIR, bound 54) and 8-39 (IIR, bound 256); `filter_suffix_exact = True` in all runs. Direct inference on a retained window (offset 100 in the retained range) returned idle (class 1) on all 18 runs, with per-variant logits stable to 0-2 LSB across repeats (fresh live capture each repeat).

**replay_backpressure** (all 6 replay builds; 3 repeats each). A 636-sample test recording was pushed at maximum rate in 5 chunks of 128: the mailbox accepted every chunk with 0 retries (`ring0_write_count = 636`), all 20/20 windows matched q and result (20 q equal, 20 result equal, mismatches 0), wrap count 0, pending/missing/gap/rejected = 0/0/0/0. Host push time per chunk: mean 141.907-153.698 ms, median 167.395-186.797 ms, max 167.604-190.084 ms.

**ring_wrap_active** (all 6 replay builds; 3 repeats each). A 1200-sample stream was pushed in 10 chunks while the reader stayed active, wrapping the 1024-sample ring (wrap count 1, expected 1). All 43/43 emitted windows matched q and result (43 q equal, 43 result equal, mismatches 0), with no missing/gap/rejected/pending samples (0/0/0/0), retries 0, `ring0_write_count` = 1200; host push time per chunk median 167.378-177.558 ms, max 208.992-211.963 ms.

**iir_framing** (IIR replay builds, CNN and SNN; 3 repeats each). A 32-sample stream with `DEBUG_CFG` injection at sample 10 (short IIR frame, DEBUG_CFG=1) and sample 21 (long IIR frame, DEBUG_CFG=2) produced `filter_err_count` = 2 and the sticky `framing_error` flag (`framing_error_sticky = True`). Outputs for the malformed samples are zero (`malformed_outputs_zero = True`) and all other valid samples' filtered output is exact (`valid_stream_exact = True`). `STATUS_CLEAR` clears the sticky `framing_error` flag while `filter_err_count` stays 2 (`filter_err_after_clear`). A fresh post-clear warm replay of 64 samples in 1 chunk is exact in ring0 with `filter_err_count` = 0 and emits 0 windows (64 samples < 150-sample window length).

## 8. Resources, timing and power

Power values are **Vivado routed vectorless power estimates** (default switching activity, no simulation activity file; per-report Confidence Level reported) and are **not board measurements**. **Energy was not measured** (no measurement hardware). Utilization and WNS/WHS are from the routed Vivado reports (`results/vivado/phase3_vivado_summary.json`).

### 8.1 Twelve integrated variants

| Project | Model | Filter | Source | LUT | FF | BRAM | DSP | WNS ns | WHS ns | Timing met | Dynamic W | Static W | Total W | Confidence |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| gesture_cnn_raw_live | cnn | raw | live | 11081 | 11726 | 40.5 | 79 | 1.012 | 0.026 | yes | 1.642 | 0.152 | 1.794 | Low |
| gesture_cnn_raw_replay | cnn | raw | replay | 10543 | 11141 | 38.5 | 79 | 0.722 | 0.013 | yes | 1.551 | 0.146 | 1.697 | Medium |
| gesture_cnn_fir_live | cnn | fir | live | 12459 | 13556 | 45 | 80 | 1.189 | 0.016 | yes | 1.664 | 0.153 | 1.817 | Low |
| gesture_cnn_fir_replay | cnn | fir | replay | 10916 | 11855 | 39 | 80 | 1.590 | 0.020 | yes | 1.558 | 0.146 | 1.704 | Medium |
| gesture_cnn_iir_live | cnn | iir | live | 14409 | 16995 | 44.5 | 163 | 0.376 | 0.016 | yes | 1.736 | 0.155 | 1.891 | Low |
| gesture_cnn_iir_replay | cnn | iir | replay | 12880 | 15261 | 38.5 | 163 | 0.517 | 0.023 | yes | 1.667 | 0.149 | 1.816 | Medium |
| gesture_snn_raw_live | snn | raw | live | 8812 | 10170 | 20 | 1 | 1.494 | 0.009 | yes | 1.460 | 0.145 | 1.605 | Low |
| gesture_snn_raw_replay | snn | raw | replay | 8260 | 9585 | 18 | 1 | 1.706 | 0.028 | yes | 1.370 | 0.139 | 1.508 | Medium |
| gesture_snn_fir_live | snn | fir | live | 10177 | 12000 | 24.5 | 2 | 1.214 | 0.022 | yes | 1.485 | 0.146 | 1.630 | Low |
| gesture_snn_fir_replay | snn | fir | replay | 8634 | 10299 | 18.5 | 2 | 1.278 | 0.016 | yes | 1.378 | 0.139 | 1.517 | Medium |
| gesture_snn_iir_live | snn | iir | live | 12227 | 15478 | 24 | 85 | 0.470 | 0.015 | yes | 1.584 | 0.148 | 1.732 | Low |
| gesture_snn_iir_replay | snn | iir | replay | 10711 | 14278 | 18 | 85 | 0.592 | 0.009 | yes | 1.487 | 0.142 | 1.629 | Medium |

All 12 variants meet timing (lowest WNS 0.376 ns on `gesture_cnn_iir_live`; lowest WHS 0.009 ns on `gesture_snn_raw_live` and `gesture_snn_iir_replay`). Total on-chip power estimates range 1.508-1.891 W (SNN raw replay lowest, CNN IIR live highest); dynamic power 1.370-1.736 W. Live builds report Low confidence and replay builds Medium confidence in their Vivado power reports; both are estimates and comparisons between confidence levels should be read with that caveat.

### 8.2 Filtered minus raw (same model and source)

Deltas are filtered variant minus raw variant of the same model and source: they include the PL filter, its state, the filtered ring path and timing-closure effects, i.e. **filter + wider datapath, not the filter alone**.

| Model | Source | Filter | dLUT | dFF | dBRAM | dDSP | dWNS ns | dWHS ns | dTotal W | dDynamic W |
|---|---|---|---|---|---|---|---|---|---|---|
| cnn | live | fir | 1378 | 1830 | 4.5 | 1 | 0.177 | -0.010 | 0.023 | 0.022 |
| cnn | live | iir | 3328 | 5269 | 4 | 84 | -0.636 | -0.010 | 0.097 | 0.094 |
| cnn | replay | fir | 373 | 714 | 0.5 | 1 | 0.868 | 0.007 | 0.007 | 0.007 |
| cnn | replay | iir | 2337 | 4120 | 0 | 84 | -0.205 | 0.010 | 0.119 | 0.116 |
| snn | live | fir | 1365 | 1830 | 4.5 | 1 | -0.280 | 0.013 | 0.025 | 0.025 |
| snn | live | iir | 3415 | 5308 | 4 | 84 | -1.024 | 0.006 | 0.127 | 0.124 |
| snn | replay | fir | 374 | 714 | 0.5 | 1 | -0.428 | -0.012 | 0.009 | 0.008 |
| snn | replay | iir | 2451 | 4693 | 0 | 84 | -1.114 | -0.019 | 0.121 | 0.117 |

The IIR filter adds 84 DSP blocks and 2,337-3,415 LUTs; the FIR Compiler filter adds 1 DSP and 373-1,378 LUTs. The IIR path decreases WNS on every variant (-0.205 to -1.114 ns) while all variants still meet timing.

### 8.3 FIR Compiler standalone qualification (`results/fir_compiler/fir_qualification.json`)

- Clock 100.0 MHz, latency 37 cycles, WNS 5.914 ns, WHS 0.013 ns, timing met yes. Utilization: LUT 96, FF 196, BRAM 0.5, DSP 1. MIF check PASS; pass=yes.
- This is the standalone FIR Compiler IP qualification at 100 MHz, separate from the filter inside the integrated variants (where the FIR Compiler is embedded and shows the delta in section 8.2).

### 8.4 HLS IPs (synthesis/cosim summaries, `results/hls/summary.csv`)

| Build | Kind | Top | LUT | FF | DSP | BRAM equiv | Fmax est MHz | WNS ns | WHS ns | csim | cosim |
|---|---|---|---|---|---|---|---|---|---|---|---|
| iir_filter | filter | iir_filter | 2137 | 3617 | 84 | 0 | 139.82 | 0.608 | 0.098 | yes | yes |
| cnn_accel_raw | inference | cnn_accel_raw | 4803 | 4229 | 82 | 65 | 136.99 | 1.503 | 0.091 | yes | yes |
| cnn_accel_fir | inference | cnn_accel_fir | 4812 | 4229 | 82 | 65 | 136.99 | 1.047 | 0.071 | yes | yes |
| cnn_accel_iir | inference | cnn_accel_iir | 4716 | 4185 | 82 | 65 | 136.99 | 1.554 | 0.106 | yes | yes |
| snn_accel_raw | inference | snn_accel_raw | 2574 | 2748 | 1 | 24 | 136.99 | 1.676 | 0.098 | yes | yes |
| snn_accel_fir | inference | snn_accel_fir | 2572 | 2748 | 1 | 24 | 136.99 | 1.897 | 0.070 | yes | yes |
| snn_accel_iir | inference | snn_accel_iir | 2571 | 2745 | 1 | 24 | 136.99 | 1.295 | 0.071 | yes | yes |

## 9. Exclusions and limitations

- **What was not measured.** Active gesture, incomplete-gesture and unknown-gesture trials were not performed in Phase 4; no claim is made that unknown gestures are rejected (the core has no reject output). Live evidence is still-board only. Drawing-speed and sensor-orientation robustness were not measured in Phase 4.
- **Accuracy path.** Primary accuracy is measured with `DIRECT_INFER` on the six replay builds: the exact 2745 frozen windows are sent to the PL model core through the PS, so the figure characterises the deployed fixed-point core on the frozen protocol input bundles. The full live/replay ring path is validated separately (replay parity, still-board capture parity); it is not used to compute the primary accuracy figures.
- **Replay overlap accuracy is supplementary.** Primary accuracy uses the exact 2745 frozen protocol v1.1 test windows sent via DIRECT_INFER on the six replay builds. Board replay emits 25-grid windows; only the subset coinciding with a frozen protocol window carries a supplementary accuracy figure and non-protocol emitted windows are unlabelled.
- **q routes.** The accuracy input route is the frozen dataset route (float32 X -> quantize_input); the physical int16 route (per-recording warm filter + preprocess_window) is used for stream/replay/live parity. Preflight quantifies the LSB differences between the two routes.
- **Power and energy.** Power values are Vivado routed vectorless estimates (per-report Confidence Level; Low for live builds, Medium for replay builds) and energy was not measured.
- **FIR vs IIR selection reversal.** FIR was selected on the validation split only (`docs/03` section 9); on the frozen test set IIR outperforms FIR for both models (section 4.3). The selection is kept; the test result is reported as measured.
- **Rate vs capture.** Rate and capture live runs are reported separately and never pooled together.
## 10. Reproduce

Offline (no board):

```bash
.venv/bin/python scripts/phase4_prepare.py            # inputs, frozen-metric reproduction, manifest
.venv/bin/python scripts/phase4_resources.py          # resources/power table
.venv/bin/python scripts/phase4_collect.py --check    # validate evidence only (no writes)
.venv/bin/python scripts/phase4_collect.py            # validate and write phase4_summary.{json,md}
```

Board campaigns (PYNQ-Z2 on `/dev/ttyUSB1`, one script at a time; each script programs the required builds with `scripts/program_phase3.sh` and validates `ping`/`info`/`variant_id` before every run):

```bash
.venv/bin/python host/phase4_accuracy.py              # 6 replay builds: direct 2745 windows + 472-recording replay
.venv/bin/python host/phase4_live.py                  # 6 live builds: 3 rate + 3 capture runs each
.venv/bin/python host/phase4_accounting.py            # 78 accounting repeats
```

Frozen inputs are hashed in `results/phase4/manifest.json`; each record's `provenance` carries the bitstream, ELF and script SHA-256 values it was produced with. Re-running the collector after any change is the gate: `RESULT: PASS (complete)` only when all 171 expected files are present, valid and hash-consistent.

## 11. Files, outputs and provenance

| Path | Contents |
|---|---|
| `results/phase4/manifest.json` | Protocol id, SHA-256 of 43 frozen Phase 1-3 files, 6 prepared test input bundles, 7 Phase 4 scripts |
| `results/phase4/preflight/host_reference.json` | Reproduced frozen metrics, q-route comparison, input determinism, `software_eval` spot check |
| `results/phase4/inputs/<model>_<cond>_test_q.npz` | The 2745 prepared channel-major int16 windows per condition with labels, recording/window IDs and content SHA-256 |
| `results/phase4/accuracy/<project>/direct.json`, `direct_records.npz`, `confusion.png` | Primary endpoint record, per-window arrays (pred, logits, reference, agreement, timing), confusion matrix figure |
| `results/phase4/accuracy/<project>/replay.json`, `replay_records.npz` | Supplementary replay record: counters, parity, overlap metrics, determinism, per-window arrays |
| `results/phase4/live/still/<project>_{rate,capture}_run{1..3}.json` (+ `.npz` for capture) | Still-board runs: counts, sample rate, period, class counts, filter busy metrics, stage timings, ring capture, q verification |
| `results/phase4/accounting/<project>_<scenario>_run{1..3}.json` | Accounting records: setup, counters before/after, evidence, named checks, violations |
| `results/phase4/resources/resources_power.json` | 12-variant utilization/timing/power table, filtered-minus-raw deltas, FIR standalone, HLS IPs |
| `results/phase4/logs/` | Vitis programming logs from the board campaigns |
| `results/phase4/phase4_summary.{json,md}` | Generated campaign summary (this document's numeric source) |
| `host/phase4_common.py`, `host/phase4_accuracy.py`, `host/phase4_live.py`, `host/phase4_accounting.py` | Board campaign scripts |
| `scripts/phase4_prepare.py`, `scripts/phase4_resources.py`, `scripts/phase4_collect.py` | Offline preparation, resource table and aggregation/validation scripts |

Provenance: the repo is not a git checkout; integrity is by SHA-256. `results/phase4/manifest.json` freezes the 43 Phase 1-3 artifacts (12 bitstreams, 12 ELFs, ML manifest/normalization/splits/windows, FILter coefficients and IIR sections, 6 weight files, 6 frozen test metric files) and the 7 Phase 4 scripts; every evidence record carries the bitstream/ELF/script hashes of the run that produced it; `scripts/phase4_collect.py` re-verifies all hashes, schemas, counts and cross-record invariants and exits non-zero if anything is missing, unexpected or inconsistent.

