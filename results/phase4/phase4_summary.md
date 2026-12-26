# Phase 4 - Verification and Measurement Results

Generated 2026-12-26T01:52:41+00:00 by `scripts/phase4_collect.py` from the evidence files under `results/phase4/` and the frozen `results/phase4/manifest.json` (summary schema `phase4-summary-v1`, protocol `phase4-v1`). Every number below is recomputed from the evidence records; nothing is retyped from earlier documents.

**Status: COMPLETE - all scheduled evidence present and every validation check passed.**

## 1. Validation summary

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

## 2. Offline preflight (`preflight/host_reference.json`)

Frozen fixed-point metrics reproduced offline from the prepared input bundles and the difference between the frozen dataset q route and the physical int16 route:

| Config | Fixed acc (frozen) | Fixed macro-F1 | Float acc | Float/fixed agreement | q-route windows w/ diff | q-route values diff | max LSB diff | software_eval spot |
|---|---|---|---|---|---|---|---|---|
| cnn_raw | 0.6175 | 0.6093 | 0.6171 | 0.9960 | 1 | 1/2470500 | 1 | 20 windows, all match=yes |
| cnn_fir | 0.6098 | 0.5908 | 0.6120 | 0.9934 | 4 | 4/2470500 | 1 | 20 windows, all match=yes |
| cnn_iir | 0.6175 | 0.5979 | 0.6189 | 0.9942 | 10 | 10/2470500 | 1 | 20 windows, all match=yes |
| snn_raw | 0.5577 | 0.5182 | 0.5647 | 0.9206 | 0 | 0/2470500 | 0 | 20 windows, all match=yes |
| snn_fir | 0.5628 | 0.5204 | 0.5515 | 0.8903 | 3 | 3/2470500 | 1 | 20 windows, all match=yes |
| snn_iir | 0.5723 | 0.5294 | 0.5814 | 0.8951 | 0 | 0/2470500 | 0 | 20 windows, all match=yes |

## 3. Primary endpoint: exact-window board accuracy

The 2745 frozen protocol v1.1 test windows were sent once each via `DIRECT_INFER` (`repeats=3` inside each request) on each replay build; a fixed shuffled 200-window subset (`seed=20261226`) was sent as independent single requests. Board results are compared with the frozen fixed-point software reference on the same prepared inputs.

| Configuration | Board acc | Board macro-F1 | Ref fixed acc | Pred agree | Logit agree | Max abs logit diff | Repeat 3/3 | Shuffled (pred/logits) | Matches frozen |
|---|---|---|---|---|---|---|---|---|---|
| gesture_cnn_raw_replay | 0.6175 | 0.6093 | 0.6175 | 2745/2745 (1.0000) | 2745/2745 (1.0000) | 0 | yes (disagree=0, max diff=0) | 200/200 / 200/200 (full pass 200/200, mismatches=0) | yes |
| gesture_cnn_fir_replay | 0.6098 | 0.5908 | 0.6098 | 2745/2745 (1.0000) | 2745/2745 (1.0000) | 0 | yes (disagree=0, max diff=0) | 200/200 / 200/200 (full pass 200/200, mismatches=0) | yes |
| gesture_cnn_iir_replay | 0.6175 | 0.5979 | 0.6175 | 2745/2745 (1.0000) | 2745/2745 (1.0000) | 0 | yes (disagree=0, max diff=0) | 200/200 / 200/200 (full pass 200/200, mismatches=0) | yes |
| gesture_snn_raw_replay | 0.5577 | 0.5182 | 0.5577 | 2745/2745 (1.0000) | 2745/2745 (1.0000) | 0 | yes (disagree=0, max diff=0) | 200/200 / 200/200 (full pass 200/200, mismatches=0) | yes |
| gesture_snn_fir_replay | 0.5628 | 0.5204 | 0.5628 | 2745/2745 (1.0000) | 2745/2745 (1.0000) | 0 | yes (disagree=0, max diff=0) | 200/200 / 200/200 (full pass 200/200, mismatches=0) | yes |
| gesture_snn_iir_replay | 0.5723 | 0.5294 | 0.5723 | 2745/2745 (1.0000) | 2745/2745 (1.0000) | 0 | yes (disagree=0, max diff=0) | 200/200 / 200/200 (full pass 200/200, mismatches=0) | yes |

### gesture_cnn_raw_replay

- Variant ID `0x47530010`; record `accuracy/gesture_cnn_raw_replay/direct.json`; per-window arrays `results/phase4/accuracy/gesture_cnn_raw_replay/direct_records.npz`; confusion matrix figure `results/phase4/accuracy/gesture_cnn_raw_replay/confusion.png`. Valid: yes.
- Reference: `ml/results/models/final/test_cnn_raw.json` (fixed acc 0.6175, float acc 0.6171, float/fixed agreement 0.9960). Mismatches listed: 0.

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

### gesture_cnn_fir_replay

- Variant ID `0x47530014`; record `accuracy/gesture_cnn_fir_replay/direct.json`; per-window arrays `results/phase4/accuracy/gesture_cnn_fir_replay/direct_records.npz`; confusion matrix figure `results/phase4/accuracy/gesture_cnn_fir_replay/confusion.png`. Valid: yes.
- Reference: `ml/results/models/final/test_cnn_fir.json` (fixed acc 0.6098, float acc 0.6120, float/fixed agreement 0.9934). Mismatches listed: 0.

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

### gesture_cnn_iir_replay

- Variant ID `0x47530018`; record `accuracy/gesture_cnn_iir_replay/direct.json`; per-window arrays `results/phase4/accuracy/gesture_cnn_iir_replay/direct_records.npz`; confusion matrix figure `results/phase4/accuracy/gesture_cnn_iir_replay/confusion.png`. Valid: yes.
- Reference: `ml/results/models/final/test_cnn_iir.json` (fixed acc 0.6175, float acc 0.6189, float/fixed agreement 0.9942). Mismatches listed: 0.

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

### gesture_snn_raw_replay

- Variant ID `0x47530011`; record `accuracy/gesture_snn_raw_replay/direct.json`; per-window arrays `results/phase4/accuracy/gesture_snn_raw_replay/direct_records.npz`; confusion matrix figure `results/phase4/accuracy/gesture_snn_raw_replay/confusion.png`. Valid: yes.
- Reference: `ml/results/models/final/test_snn_raw.json` (fixed acc 0.5577, float acc 0.5647, float/fixed agreement 0.9206). Mismatches listed: 0.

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

### gesture_snn_fir_replay

- Variant ID `0x47530015`; record `accuracy/gesture_snn_fir_replay/direct.json`; per-window arrays `results/phase4/accuracy/gesture_snn_fir_replay/direct_records.npz`; confusion matrix figure `results/phase4/accuracy/gesture_snn_fir_replay/confusion.png`. Valid: yes.
- Reference: `ml/results/models/final/test_snn_fir.json` (fixed acc 0.5628, float acc 0.5515, float/fixed agreement 0.8903). Mismatches listed: 0.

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

### gesture_snn_iir_replay

- Variant ID `0x47530019`; record `accuracy/gesture_snn_iir_replay/direct.json`; per-window arrays `results/phase4/accuracy/gesture_snn_iir_replay/direct_records.npz`; confusion matrix figure `results/phase4/accuracy/gesture_snn_iir_replay/confusion.png`. Valid: yes.
- Reference: `ml/results/models/final/test_snn_iir.json` (fixed acc 0.5723, float acc 0.5814, float/fixed agreement 0.8951). Mismatches listed: 0.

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

## 4. Supplementary endpoint: whole-recording replay parity

Each of the 472 frozen test recordings replayed in its own session (128-sample chunks, warm filter state reset per recording; flags 3 = warm|filter_en for FIR/IIR, 0 for raw). Board-emitted 25-grid windows were compared with the physical int16 host route. Overlap accuracy is computed only on emitted windows that coincide with a frozen protocol window (supplementary; non-protocol windows carry no label).

| Configuration | Sessions ok/failed | Samples | Chunks | Emitted windows | Counters reconciled | q parity | Result parity | Overlap n | Overlap acc | Overlap macro-F1 | Determinism |
|---|---|---|---|---|---|---|---|---|---|---|---|
| gesture_cnn_raw_replay | 472/0 | 133335 | 1262 | 2758 | yes | 2758/2758 | 2758/2758 pred, 2758/2758 logits, result_ok=2758/2758, mismatches=0 | 1124 | 0.7562 | 0.5871 | yes |
| gesture_cnn_fir_replay | 472/0 | 133335 | 1262 | 2758 | yes | 2758/2758 | 2758/2758 pred, 2758/2758 logits, result_ok=2758/2758, mismatches=0 | 1124 | 0.7367 | 0.5563 | yes |
| gesture_cnn_iir_replay | 472/0 | 133335 | 1262 | 2758 | yes | 2758/2758 | 2758/2758 pred, 2758/2758 logits, result_ok=2758/2758, mismatches=0 | 1124 | 0.7731 | 0.5948 | yes |
| gesture_snn_raw_replay | 472/0 | 133335 | 1262 | 2758 | yes | 2758/2758 | 2758/2758 pred, 2758/2758 logits, result_ok=2758/2758, mismatches=0 | 1124 | 0.7002 | 0.4920 | yes |
| gesture_snn_fir_replay | 472/0 | 133335 | 1262 | 2758 | yes | 2758/2758 | 2758/2758 pred, 2758/2758 logits, result_ok=2758/2758, mismatches=0 | 1124 | 0.7046 | 0.4905 | yes |
| gesture_snn_iir_replay | 472/0 | 133335 | 1262 | 2758 | yes | 2758/2758 | 2758/2758 pred, 2758/2758 logits, result_ok=2758/2758, mismatches=0 | 1124 | 0.7073 | 0.4979 | yes |

- `gesture_cnn_raw_replay` (flags 0, valid yes; mismatch list: 0 listed): n_samples_written=133335, n_samples_read=133335, src_count=133335, n_missing=0, n_pending_unread=0, n_gap_events=0, n_windows_used=2758, n_windows_rejected=0, n_predictions=2758, ring0_wrap_count=0, ring1_wrap_count=0, filter_out_count=0, filter_err_count=0, src_drop_count=0
- `gesture_cnn_fir_replay` (flags 3, valid yes; mismatch list: 0 listed): n_samples_written=133335, n_samples_read=133335, src_count=133335, n_missing=0, n_pending_unread=0, n_gap_events=0, n_windows_used=2758, n_windows_rejected=0, n_predictions=2758, ring0_wrap_count=0, ring1_wrap_count=0, filter_out_count=133335, filter_err_count=0, src_drop_count=0
- `gesture_cnn_iir_replay` (flags 3, valid yes; mismatch list: 0 listed): n_samples_written=133335, n_samples_read=133335, src_count=133335, n_missing=0, n_pending_unread=0, n_gap_events=0, n_windows_used=2758, n_windows_rejected=0, n_predictions=2758, ring0_wrap_count=0, ring1_wrap_count=0, filter_out_count=133335, filter_err_count=0, src_drop_count=0
- `gesture_snn_raw_replay` (flags 0, valid yes; mismatch list: 0 listed): n_samples_written=133335, n_samples_read=133335, src_count=133335, n_missing=0, n_pending_unread=0, n_gap_events=0, n_windows_used=2758, n_windows_rejected=0, n_predictions=2758, ring0_wrap_count=0, ring1_wrap_count=0, filter_out_count=0, filter_err_count=0, src_drop_count=0
- `gesture_snn_fir_replay` (flags 3, valid yes; mismatch list: 0 listed): n_samples_written=133335, n_samples_read=133335, src_count=133335, n_missing=0, n_pending_unread=0, n_gap_events=0, n_windows_used=2758, n_windows_rejected=0, n_predictions=2758, ring0_wrap_count=0, ring1_wrap_count=0, filter_out_count=133335, filter_err_count=0, src_drop_count=0
- `gesture_snn_iir_replay` (flags 3, valid yes; mismatch list: 0 listed): n_samples_written=133335, n_samples_read=133335, src_count=133335, n_missing=0, n_pending_unread=0, n_gap_events=0, n_windows_used=2758, n_windows_rejected=0, n_predictions=2758, ring0_wrap_count=0, ring1_wrap_count=0, filter_out_count=133335, filter_err_count=0, src_drop_count=0

## 5. Stage timings - direct and replay

All values in microseconds (median unless noted). Direct calls exercise only the core path (`ring_read = win_prep = 0`; `uart_rx` only on the first repeat; `total = input_write + core_exec + result_read`).

### 5.1 Direct `DIRECT_INFER` (2745 windows)

| Configuration | input_write | core_exec | result_read | total | host call ms (median) | host call ms (p95) | shuffled host ms (median) |
|---|---|---|---|---|---|---|---|
| gesture_cnn_raw_replay | 257.0 | 1958.0 | 267.0 | 2482.0 | 63.106 | 64.528 | 42.165 |
| gesture_cnn_fir_replay | 257.0 | 1958.0 | 268.0 | 2483.0 | 63.043 | 64.386 | 42.698 |
| gesture_cnn_iir_replay | 257.0 | 1958.0 | 268.0 | 2483.0 | 63.004 | 64.398 | 42.242 |
| gesture_snn_raw_replay | 257.0 | 2628.0 | 281.0 | 3166.0 | 63.359 | 64.931 | 42.565 |
| gesture_snn_fir_replay | 257.0 | 2628.0 | 281.0 | 3166.0 | 63.438 | 64.946 | 42.709 |
| gesture_snn_iir_replay | 257.0 | 2628.0 | 282.0 | 3167.0 | 63.520 | 65.092 | 42.715 |

### 5.2 Replay sessions (eight-stage path)

| Configuration | ring_read | win_prep | input_write | core_exec | result_read | uart_tx | total | push ms/chunk (median) | push ms/chunk (p95) | session ms (median) |
|---|---|---|---|---|---|---|---|---|---|---|
| gesture_cnn_raw_replay | 54.0 | 403.0 | 257.0 | 1958.0 | 267.0 | 66.0 | 2940.0 | 91.468 | 122.953 | 274.1 |
| gesture_cnn_fir_replay | 54.0 | 404.0 | 257.0 | 1958.0 | 267.0 | 66.0 | 2941.0 | 91.532 | 122.850 | 274.3 |
| gesture_cnn_iir_replay | 54.0 | 404.0 | 257.0 | 1958.0 | 268.0 | 66.0 | 2941.0 | 91.958 | 123.808 | 275.6 |
| gesture_snn_raw_replay | 54.0 | 404.0 | 257.0 | 2628.0 | 281.0 | 66.0 | 3625.0 | 92.701 | 124.374 | 276.4 |
| gesture_snn_fir_replay | 54.0 | 404.0 | 257.0 | 2628.0 | 280.0 | 66.0 | 3624.0 | 92.836 | 124.700 | 276.7 |
| gesture_snn_iir_replay | 54.0 | 403.0 | 257.0 | 2628.0 | 281.0 | 66.0 | 3624.0 | 92.667 | 124.838 | 277.4 |

## 6. Still-board live validation

Board at rest (no active gestures); rate runs (`include_window=False`) and capture runs (`include_window=True`) are reported separately and never pooled. Class `idle` = index 1; exceptions are windows predicted as a non-idle class.

### 6.1 Rate runs (30 s each)

| Configuration | Run | Valid | Windows | Samples | Sample rate Hz | Period ms (median) | Rate Hz | First pred s | Idle frac | Idle dominant | Exceptions | Busy us/window |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| gesture_cnn_raw_live | 1 | yes | 119 | 3104 | 103.47 | 241.560 | 4.140 | 1.452 | 1.0000 | yes | 0 | - |
| gesture_cnn_raw_live | 2 | yes | 119 | 3104 | 103.47 | 241.560 | 4.140 | 1.452 | 1.0000 | yes | 0 | - |
| gesture_cnn_raw_live | 3 | yes | 119 | 3104 | 103.47 | 241.559 | 4.140 | 1.452 | 1.0000 | yes | 0 | - |
| gesture_cnn_fir_live | 1 | yes | 119 | 3104 | 103.47 | 241.559 | 4.140 | 1.452 | 1.0000 | yes | 0 | 48.496 |
| gesture_cnn_fir_live | 2 | yes | 119 | 3104 | 103.47 | 241.560 | 4.140 | 1.452 | 1.0000 | yes | 0 | 48.496 |
| gesture_cnn_fir_live | 3 | yes | 119 | 3104 | 103.47 | 241.560 | 4.140 | 1.452 | 1.0000 | yes | 0 | 48.496 |
| gesture_cnn_iir_live | 1 | yes | 119 | 3104 | 103.47 | 241.560 | 4.140 | 1.452 | 1.0000 | yes | 0 | 8.869 |
| gesture_cnn_iir_live | 2 | yes | 119 | 3104 | 103.47 | 241.560 | 4.140 | 1.452 | 1.0000 | yes | 0 | 8.869 |
| gesture_cnn_iir_live | 3 | yes | 119 | 3104 | 103.47 | 241.559 | 4.140 | 1.452 | 1.0000 | yes | 0 | 8.869 |
| gesture_snn_raw_live | 1 | yes | 119 | 3104 | 103.47 | 241.560 | 4.140 | 1.453 | 1.0000 | yes | 0 | - |
| gesture_snn_raw_live | 2 | yes | 119 | 3104 | 103.47 | 241.560 | 4.140 | 1.453 | 1.0000 | yes | 0 | - |
| gesture_snn_raw_live | 3 | yes | 119 | 3104 | 103.47 | 241.560 | 4.140 | 1.453 | 1.0000 | yes | 0 | - |
| gesture_snn_fir_live | 1 | yes | 119 | 3104 | 103.47 | 241.559 | 4.140 | 1.453 | 1.0000 | yes | 0 | 48.496 |
| gesture_snn_fir_live | 2 | yes | 119 | 3104 | 103.47 | 241.560 | 4.140 | 1.453 | 1.0000 | yes | 0 | 48.496 |
| gesture_snn_fir_live | 3 | yes | 119 | 3104 | 103.47 | 241.560 | 4.140 | 1.453 | 1.0000 | yes | 0 | 48.496 |
| gesture_snn_iir_live | 1 | yes | 119 | 3104 | 103.47 | 241.560 | 4.140 | 1.453 | 1.0000 | yes | 0 | 8.869 |
| gesture_snn_iir_live | 2 | yes | 119 | 3104 | 103.47 | 241.559 | 4.140 | 1.453 | 1.0000 | yes | 0 | 8.869 |
| gesture_snn_iir_live | 3 | yes | 119 | 3104 | 103.47 | 241.560 | 4.140 | 1.453 | 1.0000 | yes | 0 | 8.869 |

### 6.2 Capture runs (30 s each, with per-window q verification)

| Configuration | Run | Valid | Windows | Samples | Parity pred/logits | q verified | Idle frac | Idle dominant | Exceptions | Ring0/Ring1 rows | Ring1 seqs == Ring0 | Busy us/window |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| gesture_cnn_raw_live | 1 | yes | 119 | 3104 | 119/119 / 119/119 | 35/35 (max LSB 0) | 1.0000 | yes | 0 | 1024/None | n/a | - |
| gesture_cnn_raw_live | 2 | yes | 119 | 3104 | 119/119 / 119/119 | 35/35 (max LSB 0) | 1.0000 | yes | 0 | 1024/None | n/a | - |
| gesture_cnn_raw_live | 3 | yes | 119 | 3104 | 119/119 / 119/119 | 35/35 (max LSB 0) | 1.0000 | yes | 0 | 1024/None | n/a | - |
| gesture_cnn_fir_live | 1 | yes | 119 | 3104 | 119/119 / 119/119 | 35/35 (max LSB 0) | 1.0000 | yes | 0 | 1024/1024 | yes | 48.496 |
| gesture_cnn_fir_live | 2 | yes | 119 | 3104 | 119/119 / 119/119 | 35/35 (max LSB 0) | 1.0000 | yes | 0 | 1024/1024 | yes | 48.496 |
| gesture_cnn_fir_live | 3 | yes | 119 | 3104 | 119/119 / 119/119 | 35/35 (max LSB 0) | 1.0000 | yes | 0 | 1024/1024 | yes | 48.496 |
| gesture_cnn_iir_live | 1 | yes | 119 | 3104 | 119/119 / 119/119 | 35/35 (max LSB 0) | 1.0000 | yes | 0 | 1024/1024 | yes | 8.869 |
| gesture_cnn_iir_live | 2 | yes | 119 | 3104 | 119/119 / 119/119 | 35/35 (max LSB 0) | 1.0000 | yes | 0 | 1024/1024 | yes | 8.869 |
| gesture_cnn_iir_live | 3 | yes | 119 | 3104 | 119/119 / 119/119 | 35/35 (max LSB 0) | 1.0000 | yes | 0 | 1024/1024 | yes | 8.869 |
| gesture_snn_raw_live | 1 | yes | 119 | 3104 | 119/119 / 119/119 | 35/35 (max LSB 0) | 1.0000 | yes | 0 | 1024/None | n/a | - |
| gesture_snn_raw_live | 2 | yes | 119 | 3104 | 119/119 / 119/119 | 35/35 (max LSB 0) | 1.0000 | yes | 0 | 1024/None | n/a | - |
| gesture_snn_raw_live | 3 | yes | 119 | 3104 | 119/119 / 119/119 | 35/35 (max LSB 0) | 1.0000 | yes | 0 | 1024/None | n/a | - |
| gesture_snn_fir_live | 1 | yes | 119 | 3104 | 119/119 / 119/119 | 35/35 (max LSB 0) | 1.0000 | yes | 0 | 1024/1024 | yes | 48.496 |
| gesture_snn_fir_live | 2 | yes | 119 | 3104 | 119/119 / 119/119 | 35/35 (max LSB 0) | 1.0000 | yes | 0 | 1024/1024 | yes | 48.496 |
| gesture_snn_fir_live | 3 | yes | 119 | 3104 | 119/119 / 119/119 | 35/35 (max LSB 0) | 1.0000 | yes | 0 | 1024/1024 | yes | 48.496 |
| gesture_snn_iir_live | 1 | yes | 119 | 3104 | 119/119 / 119/119 | 35/35 (max LSB 0) | 1.0000 | yes | 0 | 1024/1024 | yes | 8.869 |
| gesture_snn_iir_live | 2 | yes | 119 | 3104 | 119/119 / 119/119 | 35/35 (max LSB 0) | 1.0000 | yes | 0 | 1024/1024 | yes | 8.869 |
| gesture_snn_iir_live | 3 | yes | 119 | 3104 | 119/119 / 119/119 | 35/35 (max LSB 0) | 1.0000 | yes | 0 | 1024/1024 | yes | 8.869 |

### 6.3 Pooled per configuration (runs pooled only within the same mode)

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

Rate pooled details: prediction period and rate from the PL `t_us` timestamps; capture pooled parity/q counts over all verified windows:

| Configuration | Rate: sample Hz (mean of runs) | Rate: sample Hz (samples/time) | Rate: period ms median | Rate: rate Hz | Capture: parity all equal | Capture: q all verified equal |
|---|---|---|---|---|---|---|
| gesture_cnn_raw_live | 103.47 | 103.47 | 241.560 | 4.140 | yes | yes |
| gesture_cnn_fir_live | 103.47 | 103.47 | 241.560 | 4.140 | yes | yes |
| gesture_cnn_iir_live | 103.47 | 103.47 | 241.560 | 4.140 | yes | yes |
| gesture_snn_raw_live | 103.47 | 103.47 | 241.560 | 4.140 | yes | yes |
| gesture_snn_fir_live | 103.47 | 103.47 | 241.560 | 4.140 | yes | yes |
| gesture_snn_iir_live | 103.47 | 103.47 | 241.560 | 4.140 | yes | yes |

Filter busy metrics from status snapshots (filtered builds only, per run):

| Configuration | Mode | Run | Busy cycles delta | Busy us/sample | Busy us/window | Last latency cycles | Last latency us |
|---|---|---|---|---|---|---|---|
| gesture_cnn_fir_live | rate | 1 | 577104 | 1.8592 | 48.496 | 182 | 1.820 |
| gesture_cnn_fir_live | rate | 2 | 577104 | 1.8592 | 48.496 | 182 | 1.820 |
| gesture_cnn_fir_live | rate | 3 | 577104 | 1.8592 | 48.496 | 182 | 1.820 |
| gesture_cnn_fir_live | capture | 1 | 577104 | 1.8592 | 48.496 | 182 | 1.820 |
| gesture_cnn_fir_live | capture | 2 | 577104 | 1.8592 | 48.496 | 182 | 1.820 |
| gesture_cnn_fir_live | capture | 3 | 577104 | 1.8592 | 48.496 | 182 | 1.820 |
| gesture_cnn_iir_live | rate | 1 | 105537 | 0.3400 | 8.869 | 33 | 0.330 |
| gesture_cnn_iir_live | rate | 2 | 105537 | 0.3400 | 8.869 | 33 | 0.330 |
| gesture_cnn_iir_live | rate | 3 | 105537 | 0.3400 | 8.869 | 33 | 0.330 |
| gesture_cnn_iir_live | capture | 1 | 105537 | 0.3400 | 8.869 | 33 | 0.330 |
| gesture_cnn_iir_live | capture | 2 | 105537 | 0.3400 | 8.869 | 33 | 0.330 |
| gesture_cnn_iir_live | capture | 3 | 105537 | 0.3400 | 8.869 | 33 | 0.330 |
| gesture_snn_fir_live | rate | 1 | 577104 | 1.8592 | 48.496 | 182 | 1.820 |
| gesture_snn_fir_live | rate | 2 | 577104 | 1.8592 | 48.496 | 182 | 1.820 |
| gesture_snn_fir_live | rate | 3 | 577104 | 1.8592 | 48.496 | 182 | 1.820 |
| gesture_snn_fir_live | capture | 1 | 577104 | 1.8592 | 48.496 | 182 | 1.820 |
| gesture_snn_fir_live | capture | 2 | 577104 | 1.8592 | 48.496 | 182 | 1.820 |
| gesture_snn_fir_live | capture | 3 | 577104 | 1.8592 | 48.496 | 182 | 1.820 |
| gesture_snn_iir_live | rate | 1 | 105537 | 0.3400 | 8.869 | 33 | 0.330 |
| gesture_snn_iir_live | rate | 2 | 105537 | 0.3400 | 8.869 | 33 | 0.330 |
| gesture_snn_iir_live | rate | 3 | 105537 | 0.3400 | 8.869 | 33 | 0.330 |
| gesture_snn_iir_live | capture | 1 | 105537 | 0.3400 | 8.869 | 33 | 0.330 |
| gesture_snn_iir_live | capture | 2 | 105537 | 0.3400 | 8.869 | 33 | 0.330 |
| gesture_snn_iir_live | capture | 3 | 105537 | 0.3400 | 8.869 | 33 | 0.330 |

No non-idle exceptions were observed in any still-board run (all windows predicted idle).

## 7. Drop/gap/error accounting campaign

Each scenario was run 3 times with reset/setup between repeats; the evidence column summarises the compact evidence fields of each record (full evidence is in the JSON).

| Project | Scenario | Repeat | Valid | Evidence |
|---|---|---|---|---|
| gesture_cnn_raw_live | source_stall_gap | 1 | yes | src=111, drops=84, accepted=111, ring0_write=111, gaps=1, stalled_write=0, overflow_cleared=yes |
| gesture_cnn_raw_live | source_stall_gap | 2 | yes | src=111, drops=84, accepted=111, ring0_write=111, gaps=1, stalled_write=0, overflow_cleared=yes |
| gesture_cnn_raw_live | source_stall_gap | 3 | yes | src=111, drops=84, accepted=111, ring0_write=111, gaps=1, stalled_write=0, overflow_cleared=yes |
| gesture_cnn_raw_live | unread_overwrite | 1 | yes | src=1089, ring0_write=1089, expected_wrap=1, retained_start=65 n=1024 [65..1088], ring0_valid=1024, ring1_valid=None, old_slots ring0/ring1=0/None, filter_settle=None suffix_exact=None |
| gesture_cnn_raw_live | unread_overwrite | 2 | yes | src=1088, ring0_write=1088, expected_wrap=1, retained_start=64 n=1024 [64..1087], ring0_valid=1024, ring1_valid=None, old_slots ring0/ring1=0/None, filter_settle=None suffix_exact=None |
| gesture_cnn_raw_live | unread_overwrite | 3 | yes | src=1089, ring0_write=1089, expected_wrap=1, retained_start=65 n=1024 [65..1088], ring0_valid=1024, ring1_valid=None, old_slots ring0/ring1=0/None, filter_settle=None suffix_exact=None |
| gesture_cnn_raw_replay | replay_backpressure | 1 | yes | samples=636, chunks=5, retries=0, windows=20/20, q_eq=20, result_eq=20, push max=168.53 ms |
| gesture_cnn_raw_replay | replay_backpressure | 2 | yes | samples=636, chunks=5, retries=0, windows=20/20, q_eq=20, result_eq=20, push max=169.33 ms |
| gesture_cnn_raw_replay | replay_backpressure | 3 | yes | samples=636, chunks=5, retries=0, windows=20/20, q_eq=20, result_eq=20, push max=169.12 ms |
| gesture_cnn_raw_replay | ring_wrap_active | 1 | yes | samples=1200, chunks=10, wrap=1/1, windows=43/43, q_eq=43, result_eq=43, pending=0, missing=0, gaps=0, rejected=0 |
| gesture_cnn_raw_replay | ring_wrap_active | 2 | yes | samples=1200, chunks=10, wrap=1/1, windows=43/43, q_eq=43, result_eq=43, pending=0, missing=0, gaps=0, rejected=0 |
| gesture_cnn_raw_replay | ring_wrap_active | 3 | yes | samples=1200, chunks=10, wrap=1/1, windows=43/43, q_eq=43, result_eq=43, pending=0, missing=0, gaps=0, rejected=0 |
| gesture_cnn_fir_live | filter_stall | 1 | yes | src=111, drops=94, accepted=111, filter_out=111, ring0_write=111, ring1_write=111, filtered_exact=yes |
| gesture_cnn_fir_live | filter_stall | 2 | yes | src=111, drops=94, accepted=111, filter_out=111, ring0_write=111, ring1_write=111, filtered_exact=yes |
| gesture_cnn_fir_live | filter_stall | 3 | yes | src=111, drops=94, accepted=111, filter_out=111, ring0_write=111, ring1_write=111, filtered_exact=yes |
| gesture_cnn_fir_live | unread_overwrite | 1 | yes | src=1088, ring0_write=1088, expected_wrap=1, retained_start=64 n=1024 [64..1087], ring0_valid=1024, ring1_valid=1024, old_slots ring0/ring1=0/0, filter_settle=44 suffix_exact=True |
| gesture_cnn_fir_live | unread_overwrite | 2 | yes | src=1089, ring0_write=1089, expected_wrap=1, retained_start=65 n=1024 [65..1088], ring0_valid=1024, ring1_valid=1024, old_slots ring0/ring1=0/0, filter_settle=43 suffix_exact=True |
| gesture_cnn_fir_live | unread_overwrite | 3 | yes | src=1089, ring0_write=1089, expected_wrap=1, retained_start=65 n=1024 [65..1088], ring0_valid=1024, ring1_valid=1024, old_slots ring0/ring1=0/0, filter_settle=46 suffix_exact=True |
| gesture_cnn_fir_replay | replay_backpressure | 1 | yes | samples=636, chunks=5, retries=0, windows=20/20, q_eq=20, result_eq=20, push max=170.18 ms |
| gesture_cnn_fir_replay | replay_backpressure | 2 | yes | samples=636, chunks=5, retries=0, windows=20/20, q_eq=20, result_eq=20, push max=168.64 ms |
| gesture_cnn_fir_replay | replay_backpressure | 3 | yes | samples=636, chunks=5, retries=0, windows=20/20, q_eq=20, result_eq=20, push max=169.86 ms |
| gesture_cnn_fir_replay | ring_wrap_active | 1 | yes | samples=1200, chunks=10, wrap=1/1, windows=43/43, q_eq=43, result_eq=43, pending=0, missing=0, gaps=0, rejected=0 |
| gesture_cnn_fir_replay | ring_wrap_active | 2 | yes | samples=1200, chunks=10, wrap=1/1, windows=43/43, q_eq=43, result_eq=43, pending=0, missing=0, gaps=0, rejected=0 |
| gesture_cnn_fir_replay | ring_wrap_active | 3 | yes | samples=1200, chunks=10, wrap=1/1, windows=43/43, q_eq=43, result_eq=43, pending=0, missing=0, gaps=0, rejected=0 |
| gesture_cnn_iir_live | filter_stall | 1 | yes | src=111, drops=94, accepted=111, filter_out=111, ring0_write=111, ring1_write=111, filtered_exact=yes |
| gesture_cnn_iir_live | filter_stall | 2 | yes | src=111, drops=94, accepted=111, filter_out=111, ring0_write=111, ring1_write=111, filtered_exact=yes |
| gesture_cnn_iir_live | filter_stall | 3 | yes | src=111, drops=94, accepted=111, filter_out=111, ring0_write=111, ring1_write=111, filtered_exact=yes |
| gesture_cnn_iir_live | unread_overwrite | 1 | yes | src=1089, ring0_write=1089, expected_wrap=1, retained_start=65 n=1024 [65..1088], ring0_valid=1024, ring1_valid=1024, old_slots ring0/ring1=0/0, filter_settle=37 suffix_exact=True |
| gesture_cnn_iir_live | unread_overwrite | 2 | yes | src=1089, ring0_write=1089, expected_wrap=1, retained_start=65 n=1024 [65..1088], ring0_valid=1024, ring1_valid=1024, old_slots ring0/ring1=0/0, filter_settle=39 suffix_exact=True |
| gesture_cnn_iir_live | unread_overwrite | 3 | yes | src=1089, ring0_write=1089, expected_wrap=1, retained_start=65 n=1024 [65..1088], ring0_valid=1024, ring1_valid=1024, old_slots ring0/ring1=0/0, filter_settle=30 suffix_exact=True |
| gesture_cnn_iir_replay | replay_backpressure | 1 | yes | samples=636, chunks=5, retries=0, windows=20/20, q_eq=20, result_eq=20, push max=167.60 ms |
| gesture_cnn_iir_replay | replay_backpressure | 2 | yes | samples=636, chunks=5, retries=0, windows=20/20, q_eq=20, result_eq=20, push max=168.85 ms |
| gesture_cnn_iir_replay | replay_backpressure | 3 | yes | samples=636, chunks=5, retries=0, windows=20/20, q_eq=20, result_eq=20, push max=168.99 ms |
| gesture_cnn_iir_replay | ring_wrap_active | 1 | yes | samples=1200, chunks=10, wrap=1/1, windows=43/43, q_eq=43, result_eq=43, pending=0, missing=0, gaps=0, rejected=0 |
| gesture_cnn_iir_replay | ring_wrap_active | 2 | yes | samples=1200, chunks=10, wrap=1/1, windows=43/43, q_eq=43, result_eq=43, pending=0, missing=0, gaps=0, rejected=0 |
| gesture_cnn_iir_replay | ring_wrap_active | 3 | yes | samples=1200, chunks=10, wrap=1/1, windows=43/43, q_eq=43, result_eq=43, pending=0, missing=0, gaps=0, rejected=0 |
| gesture_cnn_iir_replay | iir_framing | 1 | yes | samples=32, malformed=10/21, filter_err=2, valid_exact=yes, malformed_zero=yes, framing_sticky=yes, after_clear framing=False err=2, post_clear windows=0 exact=yes err=0 |
| gesture_cnn_iir_replay | iir_framing | 2 | yes | samples=32, malformed=10/21, filter_err=2, valid_exact=yes, malformed_zero=yes, framing_sticky=yes, after_clear framing=False err=2, post_clear windows=0 exact=yes err=0 |
| gesture_cnn_iir_replay | iir_framing | 3 | yes | samples=32, malformed=10/21, filter_err=2, valid_exact=yes, malformed_zero=yes, framing_sticky=yes, after_clear framing=False err=2, post_clear windows=0 exact=yes err=0 |
| gesture_snn_raw_live | source_stall_gap | 1 | yes | src=111, drops=84, accepted=111, ring0_write=111, gaps=1, stalled_write=0, overflow_cleared=yes |
| gesture_snn_raw_live | source_stall_gap | 2 | yes | src=111, drops=84, accepted=111, ring0_write=111, gaps=1, stalled_write=0, overflow_cleared=yes |
| gesture_snn_raw_live | source_stall_gap | 3 | yes | src=111, drops=84, accepted=111, ring0_write=111, gaps=1, stalled_write=0, overflow_cleared=yes |
| gesture_snn_raw_live | unread_overwrite | 1 | yes | src=1089, ring0_write=1089, expected_wrap=1, retained_start=65 n=1024 [65..1088], ring0_valid=1024, ring1_valid=None, old_slots ring0/ring1=0/None, filter_settle=None suffix_exact=None |
| gesture_snn_raw_live | unread_overwrite | 2 | yes | src=1089, ring0_write=1089, expected_wrap=1, retained_start=65 n=1024 [65..1088], ring0_valid=1024, ring1_valid=None, old_slots ring0/ring1=0/None, filter_settle=None suffix_exact=None |
| gesture_snn_raw_live | unread_overwrite | 3 | yes | src=1089, ring0_write=1089, expected_wrap=1, retained_start=65 n=1024 [65..1088], ring0_valid=1024, ring1_valid=None, old_slots ring0/ring1=0/None, filter_settle=None suffix_exact=None |
| gesture_snn_raw_replay | replay_backpressure | 1 | yes | samples=636, chunks=5, retries=0, windows=20/20, q_eq=20, result_eq=20, push max=188.63 ms |
| gesture_snn_raw_replay | replay_backpressure | 2 | yes | samples=636, chunks=5, retries=0, windows=20/20, q_eq=20, result_eq=20, push max=168.88 ms |
| gesture_snn_raw_replay | replay_backpressure | 3 | yes | samples=636, chunks=5, retries=0, windows=20/20, q_eq=20, result_eq=20, push max=170.78 ms |
| gesture_snn_raw_replay | ring_wrap_active | 1 | yes | samples=1200, chunks=10, wrap=1/1, windows=43/43, q_eq=43, result_eq=43, pending=0, missing=0, gaps=0, rejected=0 |
| gesture_snn_raw_replay | ring_wrap_active | 2 | yes | samples=1200, chunks=10, wrap=1/1, windows=43/43, q_eq=43, result_eq=43, pending=0, missing=0, gaps=0, rejected=0 |
| gesture_snn_raw_replay | ring_wrap_active | 3 | yes | samples=1200, chunks=10, wrap=1/1, windows=43/43, q_eq=43, result_eq=43, pending=0, missing=0, gaps=0, rejected=0 |
| gesture_snn_fir_live | filter_stall | 1 | yes | src=111, drops=94, accepted=111, filter_out=111, ring0_write=111, ring1_write=111, filtered_exact=yes |
| gesture_snn_fir_live | filter_stall | 2 | yes | src=111, drops=94, accepted=111, filter_out=111, ring0_write=111, ring1_write=111, filtered_exact=yes |
| gesture_snn_fir_live | filter_stall | 3 | yes | src=111, drops=94, accepted=111, filter_out=111, ring0_write=111, ring1_write=111, filtered_exact=yes |
| gesture_snn_fir_live | unread_overwrite | 1 | yes | src=1089, ring0_write=1089, expected_wrap=1, retained_start=65 n=1024 [65..1088], ring0_valid=1024, ring1_valid=1024, old_slots ring0/ring1=0/0, filter_settle=43 suffix_exact=True |
| gesture_snn_fir_live | unread_overwrite | 2 | yes | src=1088, ring0_write=1088, expected_wrap=1, retained_start=64 n=1024 [64..1087], ring0_valid=1024, ring1_valid=1024, old_slots ring0/ring1=0/0, filter_settle=46 suffix_exact=True |
| gesture_snn_fir_live | unread_overwrite | 3 | yes | src=1088, ring0_write=1088, expected_wrap=1, retained_start=64 n=1024 [64..1087], ring0_valid=1024, ring1_valid=1024, old_slots ring0/ring1=0/0, filter_settle=43 suffix_exact=True |
| gesture_snn_fir_replay | replay_backpressure | 1 | yes | samples=636, chunks=5, retries=0, windows=20/20, q_eq=20, result_eq=20, push max=187.03 ms |
| gesture_snn_fir_replay | replay_backpressure | 2 | yes | samples=636, chunks=5, retries=0, windows=20/20, q_eq=20, result_eq=20, push max=187.62 ms |
| gesture_snn_fir_replay | replay_backpressure | 3 | yes | samples=636, chunks=5, retries=0, windows=20/20, q_eq=20, result_eq=20, push max=188.55 ms |
| gesture_snn_fir_replay | ring_wrap_active | 1 | yes | samples=1200, chunks=10, wrap=1/1, windows=43/43, q_eq=43, result_eq=43, pending=0, missing=0, gaps=0, rejected=0 |
| gesture_snn_fir_replay | ring_wrap_active | 2 | yes | samples=1200, chunks=10, wrap=1/1, windows=43/43, q_eq=43, result_eq=43, pending=0, missing=0, gaps=0, rejected=0 |
| gesture_snn_fir_replay | ring_wrap_active | 3 | yes | samples=1200, chunks=10, wrap=1/1, windows=43/43, q_eq=43, result_eq=43, pending=0, missing=0, gaps=0, rejected=0 |
| gesture_snn_iir_live | filter_stall | 1 | yes | src=111, drops=94, accepted=111, filter_out=111, ring0_write=111, ring1_write=111, filtered_exact=yes |
| gesture_snn_iir_live | filter_stall | 2 | yes | src=111, drops=94, accepted=111, filter_out=111, ring0_write=111, ring1_write=111, filtered_exact=yes |
| gesture_snn_iir_live | filter_stall | 3 | yes | src=111, drops=94, accepted=111, filter_out=111, ring0_write=111, ring1_write=111, filtered_exact=yes |
| gesture_snn_iir_live | unread_overwrite | 1 | yes | src=1089, ring0_write=1089, expected_wrap=1, retained_start=65 n=1024 [65..1088], ring0_valid=1024, ring1_valid=1024, old_slots ring0/ring1=0/0, filter_settle=8 suffix_exact=True |
| gesture_snn_iir_live | unread_overwrite | 2 | yes | src=1088, ring0_write=1088, expected_wrap=1, retained_start=64 n=1024 [64..1087], ring0_valid=1024, ring1_valid=1024, old_slots ring0/ring1=0/0, filter_settle=22 suffix_exact=True |
| gesture_snn_iir_live | unread_overwrite | 3 | yes | src=1089, ring0_write=1089, expected_wrap=1, retained_start=65 n=1024 [65..1088], ring0_valid=1024, ring1_valid=1024, old_slots ring0/ring1=0/0, filter_settle=17 suffix_exact=True |
| gesture_snn_iir_replay | replay_backpressure | 1 | yes | samples=636, chunks=5, retries=0, windows=20/20, q_eq=20, result_eq=20, push max=188.69 ms |
| gesture_snn_iir_replay | replay_backpressure | 2 | yes | samples=636, chunks=5, retries=0, windows=20/20, q_eq=20, result_eq=20, push max=168.44 ms |
| gesture_snn_iir_replay | replay_backpressure | 3 | yes | samples=636, chunks=5, retries=0, windows=20/20, q_eq=20, result_eq=20, push max=190.08 ms |
| gesture_snn_iir_replay | ring_wrap_active | 1 | yes | samples=1200, chunks=10, wrap=1/1, windows=43/43, q_eq=43, result_eq=43, pending=0, missing=0, gaps=0, rejected=0 |
| gesture_snn_iir_replay | ring_wrap_active | 2 | yes | samples=1200, chunks=10, wrap=1/1, windows=43/43, q_eq=43, result_eq=43, pending=0, missing=0, gaps=0, rejected=0 |
| gesture_snn_iir_replay | ring_wrap_active | 3 | yes | samples=1200, chunks=10, wrap=1/1, windows=43/43, q_eq=43, result_eq=43, pending=0, missing=0, gaps=0, rejected=0 |
| gesture_snn_iir_replay | iir_framing | 1 | yes | samples=32, malformed=10/21, filter_err=2, valid_exact=yes, malformed_zero=yes, framing_sticky=yes, after_clear framing=False err=2, post_clear windows=0 exact=yes err=0 |
| gesture_snn_iir_replay | iir_framing | 2 | yes | samples=32, malformed=10/21, filter_err=2, valid_exact=yes, malformed_zero=yes, framing_sticky=yes, after_clear framing=False err=2, post_clear windows=0 exact=yes err=0 |
| gesture_snn_iir_replay | iir_framing | 3 | yes | samples=32, malformed=10/21, filter_err=2, valid_exact=yes, malformed_zero=yes, framing_sticky=yes, after_clear framing=False err=2, post_clear windows=0 exact=yes err=0 |

## 8. Resources, timing and power

Power label: Vivado routed vectorless power estimate (default switching activity, no simulation activity file; per-report Confidence Level reported); not a board measurement  
Energy: energy not measured (no measurement hardware; tool-based power estimates only)  
Utilization: routed Vivado utilization (results/vivado/phase3_vivado_summary.json)  
Timing: routed Vivado timing summary (WNS/WHS in ns)  
Deltas: filtered minus raw of the same model/source, not filter alone

| Project | Model | Filter | Source | LUT | FF | BRAM | DSP | WNS ns | WHS ns | Dynamic W | Static W | Total W | Confidence | Timing met |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| gesture_cnn_raw_live | cnn | raw | live | 11081 | 11726 | 40.5 | 79 | 1.012 | 0.026 | 1.642 | 0.152 | 1.794 | Low | yes |
| gesture_cnn_raw_replay | cnn | raw | replay | 10543 | 11141 | 38.5 | 79 | 0.722 | 0.013 | 1.551 | 0.146 | 1.697 | Medium | yes |
| gesture_cnn_fir_live | cnn | fir | live | 12459 | 13556 | 45 | 80 | 1.189 | 0.016 | 1.664 | 0.153 | 1.817 | Low | yes |
| gesture_cnn_fir_replay | cnn | fir | replay | 10916 | 11855 | 39 | 80 | 1.590 | 0.020 | 1.558 | 0.146 | 1.704 | Medium | yes |
| gesture_cnn_iir_live | cnn | iir | live | 14409 | 16995 | 44.5 | 163 | 0.376 | 0.016 | 1.736 | 0.155 | 1.891 | Low | yes |
| gesture_cnn_iir_replay | cnn | iir | replay | 12880 | 15261 | 38.5 | 163 | 0.517 | 0.023 | 1.667 | 0.149 | 1.816 | Medium | yes |
| gesture_snn_raw_live | snn | raw | live | 8812 | 10170 | 20 | 1 | 1.494 | 0.009 | 1.460 | 0.145 | 1.605 | Low | yes |
| gesture_snn_raw_replay | snn | raw | replay | 8260 | 9585 | 18 | 1 | 1.706 | 0.028 | 1.370 | 0.139 | 1.508 | Medium | yes |
| gesture_snn_fir_live | snn | fir | live | 10177 | 12000 | 24.5 | 2 | 1.214 | 0.022 | 1.485 | 0.146 | 1.630 | Low | yes |
| gesture_snn_fir_replay | snn | fir | replay | 8634 | 10299 | 18.5 | 2 | 1.278 | 0.016 | 1.378 | 0.139 | 1.517 | Medium | yes |
| gesture_snn_iir_live | snn | iir | live | 12227 | 15478 | 24 | 85 | 0.470 | 0.015 | 1.584 | 0.148 | 1.732 | Low | yes |
| gesture_snn_iir_replay | snn | iir | replay | 10711 | 14278 | 18 | 85 | 0.592 | 0.009 | 1.487 | 0.142 | 1.629 | Medium | yes |

### 8.1 Filtered minus raw (same model and source; filter + wider datapath, not filter alone)

| Model | Source | Filter | dLUT | dFF | dBRAM | dDSP | dWNS ns | dWHS ns | dTotal W | dDynamic W |
|---|---|---|---|---|---|---|---|---|---|---|
| cnn | live | fir | 1378 | 1830 | 4.5 | 1 | 0.177 | -0.010 | 0.023 | 0.022 |
| cnn | live | iir | 3328 | 5269 | 4.0 | 84 | -0.636 | -0.010 | 0.097 | 0.094 |
| cnn | replay | fir | 373 | 714 | 0.5 | 1 | 0.868 | 0.007 | 0.007 | 0.007 |
| cnn | replay | iir | 2337 | 4120 | 0.0 | 84 | -0.205 | 0.010 | 0.119 | 0.116 |
| snn | live | fir | 1365 | 1830 | 4.5 | 1 | -0.280 | 0.013 | 0.025 | 0.025 |
| snn | live | iir | 3415 | 5308 | 4 | 84 | -1.024 | 0.006 | 0.127 | 0.124 |
| snn | replay | fir | 374 | 714 | 0.5 | 1 | -0.428 | -0.012 | 0.009 | 0.008 |
| snn | replay | iir | 2451 | 4693 | 0 | 84 | -1.114 | -0.019 | 0.121 | 0.117 |

FIR Compiler standalone qualification (results/fir_compiler/fir_qualification.json): clock 100.0 MHz, latency 37 cycles, WNS 5.914 ns, WHS 0.013 ns, LUT 96, FF 196, BRAM 0.5, DSP 1, MIF check PASS, pass=yes. standalone FIR Compiler IP qualification at 100 MHz (results/fir_compiler/); separate from the filter inside the integrated variants

### 8.2 HLS IPs (synthesis/cosim summaries)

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

- Active gesture, incomplete-gesture and unknown-gesture trials were not performed in Phase 4; no claim is made that unknown gestures are rejected (the core has no reject output). Live evidence is still-board only.
- Drawing-speed and sensor-orientation robustness were not measured in Phase 4.
- Power values are Vivado routed vectorless estimates (per-report Confidence Level; Low for live builds, Medium for replay builds) and energy was not measured.
- Primary accuracy uses the exact 2745 frozen protocol v1.1 test windows sent via DIRECT_INFER on the six replay builds. Board replay emits 25-grid windows; only the subset coinciding with a frozen protocol window carries a supplementary accuracy figure and non-protocol emitted windows are unlabelled.
- The accuracy input route is the frozen dataset route (float32 X -> quantize_input); the physical int16 route (per-recording warm filter + preprocess_window) is used for stream/replay/live parity. Preflight quantifies the LSB differences between the two routes.
- Rate and capture live runs are reported separately and never pooled together.

## 10. Reproduce

```bash
python3 scripts/phase4_prepare.py
.venv/bin/python host/phase4_accuracy.py
.venv/bin/python host/phase4_live.py
.venv/bin/python host/phase4_accounting.py
python3 scripts/phase4_resources.py
python3 scripts/phase4_collect.py
```

Frozen inputs are hashed in `results/phase4/manifest.json`; each record's `provenance` carries the bitstream, ELF and script SHA-256 values it was produced with.
