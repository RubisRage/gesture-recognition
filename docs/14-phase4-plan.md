# 14 - Phase 4 Plan: Verification and Measurement Campaign

Status: frozen measurement contract (substep 4.0, 2026-12-26). Phase 1-3
artifacts (bitstreams, ELFs, HLS IP, weights/coefficients, normalization,
protocol v1.1) are frozen inputs; Phase 4 adds only host/aggregation scripts,
`results/phase4/` and documentation. Implementation proceeds against this
contract; any change is recorded in section 8 (amendments), never silently.

## 1. Scope

Phase 4 runs the measurement campaign listed in `docs/08-build-and-run.md`
section 8 with the twelve frozen Phase 3 systems:

1. six-configuration held-out test comparison (CNN/SNN x raw/FIR/IIR) on the
   board against the frozen fixed-point software references;
2. still-board live validation (idle dominance, logged windows vs off-board
   software, counter reconciliation); active-gesture trials are **not**
   performed in Phase 4 (user decision 2026-12-26) and are recorded as not
   measured;
3. latency and throughput distributions (stage timings, filter busy cycles,
   prediction/sample rates);
4. resource/power and timing comparison from tool-based estimates plus the
   FIR Compiler standalone qualification;
5. drop/gap/error accounting campaign (stalls, overflow, malformed IIR
   frames, ring wrap/overwrite, backpressure);
6. Phase 5 inputs: summary tables, limitations, provenance.

Out of scope: firmware/RTL/HLS/ML changes, new bitstreams, measured power or
energy (tool-based estimates only; energy is not measured), active/incomplete/
unknown-gesture trials and speed/orientation robustness (not measured), and
`docs/10`, video, report (Phase 5).

## 2. Endpoints and measurement definitions

### 2.1 Primary endpoint: exact-window board accuracy (six configurations)

- Input set: the frozen protocol v1.1 test split (user `igor`, 472 recordings,
  2745 windows per condition including idle, 8 mirror-padded), built by
  `ml/window_dataset.py::build_dataset(cond, splits=("test",))` and quantized
  with the frozen model input scale (`ml/cnn.py::quantize_input`, CNN
  `input_f=8`, SNN `input_f=7`). Class supports: circle 557, idle 626,
  square 749, stroke 217, triangle 596.
- Board run: six `*_replay` projects (`gesture_{cnn,snn}_{raw,fir,iir}_replay`).
  Each of the 2745 exact channel-major q windows is sent once via
  `DIRECT_INFER` with `repeats=3` (the three results inside the response must
  agree); plus a fixed shuffled 200-window subset (`seed=20261226`) sent as
  independent single requests to check history independence.
- References: frozen `metrics_fixed` in
  `ml/results/models/final/test_<model>_<condition>.json` (reproduced
  bit-exactly offline by `scripts/phase4_prepare.py` on the same inputs) and
  the per-window reference logits stored with the prepared input bundle.
- Reported: board accuracy, macro-F1, per-class precision/recall/support,
  5x5 confusion matrix (PNG), prediction agreement and exact-logit agreement
  vs the reference, repeat agreement (3/3), shuffled-subset agreement, timing
  of the direct call. Agreement is measured, not assumed; mismatches are
  listed.
- Timing semantics: `DIRECT_INFER` exercises only the core path
  (`total = input_write + core_exec + result_read`; `ring_read = win_prep = 0`,
  `uart_rx` only on the first repeat). Direct timings are reported separately
  from the eight-stage live/replay timings.
- The q route used for accuracy is the frozen dataset route (float32 X ->
  `quantize_input`); the physical int16 route
  (`gesture_reference.preprocess_window`) is used for stream/replay parity.
  Preflight quantifies differences between the two routes (section 4.1).

### 2.2 Supplementary endpoint: whole-recording board replay parity

- For each of the six `*_replay` projects, each of the 472 test recordings is
  replayed in its own session (warm filter state reset at recording start;
  flags: FIR/IIR `warm|filter_en`, raw `0`), chunks of 128 samples, pushing
  all 133,335 samples (1262 chunks). The board emits 25-grid windows (expected
  2758), which are **not** the 2745 frozen protocol windows.
- Verified per recording: summary counters reconciled
  (`n_samples_written = n_samples_read = src_count`, `n_missing = 0`,
  `n_gap_events = 0`, `n_windows_rejected = 0`, filtered builds
  `filter_out_count = n_samples`, `filter_err_count = 0`), `n_accepted =
  pushed`, emitted window starts `0, 25, ...`, q bit-exact vs the physical
  host route (`ml/data.py::apply_condition` warm per recording + frozen norm
  stats + `preprocess_window`), board result equal to `software_eval` on the
  emitted q. Per-push host elapsed time is recorded (backpressure).
- Protocol overlap: emitted windows whose `(recording_id, start)` is a frozen
  protocol window form a labelled subset (supplementary accuracy only).
  Non-protocol emitted windows receive no label and no accuracy claim.
- Determinism: one recording and one three-recording sequence are replayed
  twice; records and counters must be identical.

### 2.3 Still-board live validation (live builds)

- Six live projects, three **rate** runs (`include_window=False`) and three
  **capture** runs (`include_window=True`), 30 s each, filtered live builds
  `warm|filter_en`, raw live flags only include_window.
- Rate runs: prediction period/rate, sample rate, first-prediction time,
  eight-stage timings without the 1800 B q frame; counters reconciled; no
  missing/gap/rejected/drop; wrap count is expected after 1024 samples and is
  not an error.
- Capture runs: same plus per-window q verified against the ring/preprocess
  route, board vs `software_eval` agreement for every window, idle-dominance
  count (class `idle` = index 1) and the list of non-idle exceptions with
  time, sequence, prediction and logits.
- Filter builds: `FILTER_BUSY_CYCLES` and `FILTER_LAST_LATENCY` deltas from
  status snapshots (session averages per sample and per window).
- Rate and capture runs are never pooled.

### 2.4 Accounting campaign

Each scenario x 3 repeats with reset/setup between repeats:

| Scenario | Variants |
|---|---|
| Source stall / drop-gap / FIFO overflow sticky | raw live (CNN, SNN) |
| Filter-output stall + recovery | FIR and IIR live (CNN, SNN) |
| Malformed short/long IIR frames + next-valid recovery | IIR replay (CNN, SNN) |
| Intentional unread overwrite / 1024-sample retention | live builds (ring0, ring1 on filtered) |
| Ring wrap with active reader, no unread overwrite | replay builds (max-rate push) and live rate runs (2.3) |
| Max-rate replay mailbox backpressure | replay builds |

### 2.5 Resource, timing and power

Twelve routed Vivado projects (LUT/FF/BRAM/DSP, WNS/WHS from
`results/vivado/phase3_vivado_summary.json`), power from each project's
routed `*_power.rpt` (Vivado vectorless estimate; Confidence Level as
reported in each report, Low for live builds, Medium for replay builds),
FIR Compiler standalone qualification (`results/fir_compiler/`), HLS per-IP
table (`results/hls/summary.csv`), ELF sizes/hashes
(`results/vitis/phase3_vitis_summary.json`), and filtered-minus-raw resource
deltas (filter + wider datapath, labelled). Energy is not measured.

## 3. Repetition counts

- Accuracy: 1 full pass of 2745 windows with `repeats=3` per request, plus the
  200-window shuffled independent pass, per configuration.
- Replay parity: 1 full pass of 472 recordings per configuration + 2x
  determinism repeats (1 recording, 1 three-recording sequence).
- Still-board: 3 rate + 3 capture runs per live configuration (30 s each).
- Accounting: 3 repeats per scenario and applicable variant.

## 4. Substeps and verification gates

| Substep | Output | Gate | Status |
|---|---|---|---|
| 4.0 Freeze protocol | this document, `results/phase4/manifest.json` | every endpoint maps to one file and definition | complete (2026-12-26) |
| 4.1 Offline preflight | `scripts/phase4_prepare.py`, `results/phase4/inputs/`, `preflight/host_reference.json` | six frozen `metrics_fixed` reproduced exactly, inputs deterministic, `software_eval` spot checks pass, q-route differences quantified | complete (2026-12-26) |
| 4.2 Accuracy + replay parity | `host/phase4_accuracy.py`, `results/phase4/accuracy/` | 6/6 direct records complete, 6/6 replay passes reconciled, parity exceptions listed | complete (2026-12-26) |
| 4.3 Still-board latency/throughput | `host/phase4_live.py`, `results/phase4/live/still/` | 36/36 runs (6 x 3 rate + 3 capture), reconciled counters | complete (2026-12-26) |
| 4.4 Accounting | `host/phase4_accounting.py`, `results/phase4/accounting/` | all scheduled repeats present, exceptions explained | complete (2026-12-26) |
| 4.5 Resources/power | `scripts/phase4_resources.py`, `results/phase4/resources/resources_power.json` | 12/12 rows parsed, every power value labelled estimate | complete (2026-12-26) |
| 4.6 Aggregation | `scripts/phase4_collect.py`, `results/phase4/phase4_summary.{json,md}` | summary derived only from evidence files; non-zero exit if incomplete | complete (2026-12-26) |
| 4.7 Docs | `docs/09-verification-and-results.md`, docs/00, docs/06, docs/08, README | numbers match summary; limitations stated | complete (2026-12-26) |

## 5. Result layout

```
results/phase4/
  manifest.json
  preflight/host_reference.json
  inputs/{cnn,snn}_{raw,fir,iir}_test_q.npz
  accuracy/<project>/direct.json + direct_records.npz + confusion.png
  accuracy/<project>/replay.json + replay_records.npz
  live/still/<project>_rate_run{1..3}.json
  live/still/<project>_capture_run{1..3}.json + .npz
  accounting/<project>_<scenario>_run{1..3}.json
  resources/resources_power.json
  phase4_summary.json / phase4_summary.md
```

Common JSON envelope: `schema`, `protocol_id = phase4-v1`, `created_utc`,
`variant` (project/model/filter/source/variant_id), `provenance` (bitstream
and ELF SHA-256, script SHA-256, board `info`), `run` (mode, repeat, flags,
duration_ms, note), `counters_before/after`, `summary`, measurement fields.

## 6. Exclusions and limitations recorded with the results

- Active gesture, incomplete-gesture, unknown-gesture, drawing-speed and
  sensor-orientation trials were not performed in Phase 4. No claim is made
  that unknown gestures are rejected (there is no reject output).
- Power values are Vivado routed vectorless estimates (per-report
  confidence: Low for live builds, Medium for replay builds); energy was
  not measured.
- Board replay emits 25-grid windows; only the subset that coincides with a
  frozen protocol window carries a (supplementary) accuracy figure.
- The q-route difference between the float32 dataset route and the int16
  physical route is recorded in the preflight file.

## 7. Provenance

`results/phase4/manifest.json` hashes the 12 bitstreams, 12 ELFs, frozen ML
inputs and reference files, prepared input bundles and Phase 4 scripts. The
aggregation script re-checks the frozen hashes; any change invalidates the
campaign.
