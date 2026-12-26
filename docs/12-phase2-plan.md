# 12 - Phase 2 Plan: HLS IPs, Verification and MiniProject Submission Cues

Status: Phase 2 complete (2026-12-24). All substeps 2.0-2.5 are implemented
and verified: 7 HLS builds (IIR + CNN raw/FIR/IIR + SNN raw/FIR/IIR) pass
bit-exact C-sim and quick C/RTL co-simulation, meet 100 MHz standalone timing,
and are packaged as IP catalogs. Implementation details, Task-5 traceability
and resource/timing results are in `docs/06-fpga-implementation.md`; machine
readable evidence is in `results/hls/`. This document remains the frozen
Phase 2 plan, MiniProject.pdf submission cue checklist and reconciliation
record; board/Vivado/firmware items remain open for Phase 3-5.

## 1. Scope and simplicity rule

Phase 2 delivers the three synthesizable HLS IPs already listed in
`hardware/hls/README.md`:

- `iir_filter`: custom 6-channel, 4th-order Butterworth IIR (2 cascaded biquads,
  DF-II transposed, fixed point, AXI-Stream, warm start).
- `cnn_accel`: 1D DS-CNN fixed-point inference core, compiled per input condition
  (`raw`, `fir`, `iir`; 3 builds).
- `snn_accel`: fixed-point LIF SNN inference core including the signed
  block-delta spike encoder, compiled per input condition (3 builds).

That is 7 HLS builds (1 IIR + 3 CNN + 3 SNN). The FIR path uses the Vivado FIR
Compiler v7.2 IP (already configured and bit-exactly checked in Phase 1,
`docs/03-fir-iir-filters.md` section 3.4 and 5.4) and is instantiated in the
Vivado block design in Phase 3, not built with HLS.

The implementation rule is **simple and in the style of the lectures/teacher
examples**:

- one C++ top function per IP, plain loops, static arrays, no dynamic memory,
  no OS, no runtime weight loading (weights are compile-time `const` arrays);
- data/weight types `ap_int<16>`/`int16_t`, accumulators and state
  `ap_int<32>`/`int32_t` or explicit wider intermediates, with small shared
  inline helpers for round-half-even and saturation so synthesis matches the
  Python integer reference bit-for-bit;
- model cores follow the teacher HLS pattern in
  `../cnn_env/CNN_guest_lecture/code/ds_cnn.cpp` and
  `../SNN_guest_lecture/code/snn_mlp.cpp`: input window on an `m_axi` port
  (AXI-Lite slave control), small result arrays on `s_axilite`, static
  activation buffers with `HLS BIND_STORAGE`, inner loops pipelined and
  buffers partitioned only where the teacher example does it;
- batch size is 1 window per accelerator call; CNN and SNN are used
  sequentially (allowed by the assignment); no DFX, DMA, DDR/HP0 or interrupts;
- optimise only after the bit-exact C simulation passes; keep the first working
  version as the baseline and record its resource/timing report.

Out of Phase 2 (Phase 3-5): Vivado block design, FIR Compiler instance,
`sample_streamer`/`filter_writer` integration, three bitstreams, Vitis firmware
and platform, board bring-up, board-level malformed-sample tests, end-to-end
timing/live demonstration and the final report/video.

## 2. MiniProject.pdf cues that must not be lost

> **Highlighted submission cues.** These are re-checked directly against
> `MiniProject.pdf` (Tasks 5-7, "Document the outcome", deliverables,
> submission section). Every item below must have an explicit place in the
> final 5-page report, the 15-minute video, or the submitted code/evidence.

### 2.1 Hard requirements for the hardware/system (Tasks 5-7)

- **Both models are mandatory.** A CNN-only or SNN-only solution does not meet
  the core requirements. Both CNN and SNN inference must be accelerated and
  verified, and both FIR and IIR filtering alternatives implemented.
- **PL inference component for each model**, with the PS/PL partition
  documented and **the operations left in software identified**.
- **Filtering is before normalization, window formation and spike encoding.**
  Filter state, delay and computation cost belong in the system cost. The
  selected deployment filter (**FIR by validation-only selection, Phase 1**)
  must be used for the final live demonstration.
- **Task 5 verification content:** explain datapaths, control, buffering,
  weight storage, numerical precision and PS-PL interfaces, **including SNN
  neuron-state storage and temporal processing**. Verify each hardware model
  against its software reference on **identical inputs**; report numerical
  deviations and prediction agreement. Test **reset, framing, applicable
  handshakes, buffer boundaries, and missing/malformed samples in simulation
  and on the board**. Report synthesis/implementation results. Verify **both
  FIR and IIR paths in the PS/PL partition** (coefficients, state updates,
  fixed-point behaviour, IIR stability) and report **PL filter resource use and
  timing separately from inference**.
- **Task 6 live demonstration:** acquisition → filtering → normalization →
  window formation → inference → UART output. Output must include **model
  identifier, predicted gesture, and a timestamp or sequence number**. Test
  both filter alternatives and demonstrate live recognition with **both models
  using the selected filter**. Show raw/filtered traces and log the active
  filter. Measure acquisition/windowing delay, filtering/preprocessing,
  transfers, inference and output overhead **separately**, including signal
  delay and start-up transients. Report sustainable sampling and prediction
  rates and show that data are **not silently dropped**. Discuss idle false
  detections, incomplete gestures and unknown gestures; **do not assume unseen
  classes are rejected automatically**.
- **Task 7 fair comparison:** evaluate all **six configurations** (CNN and SNN
  × raw/FIR/IIR) on identical splits, labels, recordings and window durations;
  use identical coefficients, state handling and channel preprocessing within
  each filter condition; include every test window including idle; select
  hyperparameters on validation data only; disclose model size, precision,
  training effort and hardware differences; include model-specific encoding
  in end-to-end costs; compare software vs deployed results, gesture
  confusions, and repeated timing measurements with run counts and
  variability; separate filtering effects from model effects (including filter
  delay/cost). Performance and energy claims need measurements or clearly
  labelled estimates — **spikes alone do not establish an advantage**.

### 2.2 Phase 2 implications and evidence map

| MiniProject cue | Phase 2 action and evidence |
|---|---|
| Verify HW model vs SW reference on identical inputs; report numerical deviations and prediction agreement | Generated golden vectors from frozen `ml/weights/golden/*.npz` (50 vectors per model/condition) plus IIR fixed-point vectors; C simulation and C/RTL co-simulation compare logits, prediction, SNN spikes and activity counts. Expected integer match is bit-exact (0 deviation, 100 % prediction agreement); any deviation must be explained and quantified. Evidence: `results/hls/verification.json` and per-IP logs. |
| Explain datapath, control, buffering, weight storage, precision, PS-PL interfaces, SNN state/temporal processing | `docs/06-fpga-implementation.md` (complete, 2026-12-24) with one section per IP: interfaces/register map, fixed-point format, memory/BRAM binding, weight storage, state arrays, control FSM/handshake, and SNN 50-step temporal loop. |
| Identify accelerated vs software operations | Partition table in section 3.2 below; frozen here and verified against firmware in Phase 3. |
| Test reset, framing, handshakes, buffer boundaries, missing/malformed samples in simulation and on board | Phase 2 simulation: IIR TLAST framing/reset/warm-start and short/long frame error cases; AXI-Stream/m_axi/AXI-Lite handshakes exercised in RTL co-sim; CNN/SNN call boundaries, back-to-back calls and extreme/boundary window values. Explicit forced-backpressure stress, board tests and PS-ring missing/malformed sample injection are Phase 3/4 evidence; both rows stay open in the checklist below. |
| Report PL filter resources/timing separately from inference | IIR standalone implementation report in Phase 2 (unified `results/hls/resources.json` and `results/hls/summary.md`, table kept separate from inference); FIR Compiler standalone/out-of-context report in Phase 3 kept in a separate table from `cnn_accel_*`/`snn_accel_*`. Never report only a combined BD total. |
| Numerical precision / fixed-point formats of filters and models | Reuse Phase 1 formats exactly: FIR Q1.15/int32 accumulator/round-half-even; IIR Q2.14/int32 state/round-half-even per section; CNN Q8.8 data/weights, Q12.12 24-bit accumulator, round-half-even; SNN scale-128 int16 weights, int32 currents/membranes, floor `>>7`, immediate subtract reset. Cite `docs/03`, `docs/04`, `docs/05`. |
| Fair six-configuration comparison and filter effects | Hardware builds cover all 3 conditions for both models; Phase 2 proves they match the already-evaluated fixed-point software models; Phase 4 adds board timing. |

### 2.3 Final report, video and submission checklist

Use this as the persistent checklist when assembling the submission; `[x]`
means the evidence exists in the repository, `[ ]` means it remains to be
written/produced.

**Report content (≤ 5 pages PDF, video link and code link included):**

- [x] Dataset and protocol: gesture definitions, channels, sampling rate,
  units, duration, labels/counts, window/overlap/filter/normalization
  justification, recording-level splits, train-only normalization, leakage
  checks (`docs/02`, `docs/04`, `docs/05`; update if board setup adds details).
- [x] CNN architecture, training, quantization and validation/test results for
  raw/FIR/IIR (`docs/04`); SNN encoding including signed positive/negative
  representation, neuron model, membrane update, threshold, reset, timesteps,
  readout, training method, activity, threshold/timestep trade-off, validation
  recalibration disclosure, test results (`docs/05`). Keep these reproducible.
- [x] FIR/IIR designs: sampling frequency, cutoff, order, coefficients,
  responses, numerical formats, state initialization, transients, IIR
  stability; raw/FIR/IIR traces and quantified attenuation, distortion, delay,
  execution time and cost (`docs/03`). Add hardware execution time/resource
  measurements in Phase 3/4.
- [x] Six recognition results and validation-only deployment-filter
  justification (FIR) (`docs/03` section 9, `docs/04`, `docs/05`). Include
  held-out test accuracy, per-class precision/recall and confusion matrices
  including idle; error discussion vs speed/orientation/execution; robustness
  tests kept separate and tested users/conditions stated (`docs/04`, `docs/05`).
- [ ] System block diagram showing PS/PL boundary, interfaces, data formats,
  timing points, both filters, filter state, filtering before CNN windowing and
  SNN encoding, and raw replay path (Phase 3, `docs/01`/`docs/06`/`docs/07`).
- [ ] Dataflow/control-flow diagram showing timing, buffering, PS-PL
  transfers, fixed-point computation, UART messages; HW/SW partition for both
  models and measured software-to-hardware prediction agreement (Phase 2/3/4).
- [x] Phase 2 HLS simulation evidence: bit-exact C-sim and quick C/RTL co-sim
  for all 7 builds, IIR reset/framing/warm-start tests, CNN/SNN boundary and
  back-to-back tests, numerical deviations 0 and 100 % prediction agreement
  (`results/hls/verification.json`, `results/hls/summary.md`, `docs/06`
  section 7).
- [ ] Simulation, deterministic replay and live test evidence; reset, framing,
  handshake, buffer-boundary and missing/malformed-sample results in simulation
  and on board (Phase 2 simulation portion done; Phase 3/4 adds board-level
  replay, forced backpressure, ring-buffer boundary and malformed-sample
  injection and live tests).
- [ ] Side-by-side CNN/SNN comparison: recognition metrics, parameters and
  storage, precision, window duration, inference latency, end-to-end response
  time, prediction throughput, FPGA LUT/FF/BRAM/DSP utilization; state board,
  clock frequency, batch size, timing boundaries and whether transfer and SNN
  encoding costs are included; distinguish sensor sampling rate, prediction
  update rate and SNN timesteps (video FPS is not a throughput measure); report
  spike counts/activity and operation-count convention (Phase 3/4/5,
  `docs/09`, `docs/10`).
- [ ] Energy: either measured with boundary and idle baseline, deriving energy
  per classification over a defined interval/count, or clearly labelled
  tool-based estimate or "not measured"; do not claim energy advantage from
  spikes/operation counts alone (Phase 4/5).
- [ ] Conclusion: preferable model for this setup and accuracy-latency-resource
  trade-off plus limitations (Phase 5, `docs/10`).

**Supporting material and deliverables:**

- [ ] Report support: selected code excerpts, simulation traces and board-test
  screenshots (`docs/09`/`docs/10` in Phase 4/5).
- [x] Source code for both models, acquisition/preprocessing/spike encoding,
  training/evaluation configs, trained weights, dataset scripts/artifacts and
  reproduction commands (repository `ml/`, `recording/`, `docs/`; publish code
  link for DigitalExam).
- [x] Phase 2 HLS hardware design evidence: HLS sources/testbenches/test
  vectors (`hardware/hls/`), generated asset scripts and checks
  (`scripts/gen_hls_assets.py`, `scripts/test_hls_assets.py`), build automation
  (`scripts/build_hls.py`), numerical verification logs/reports
  (`results/hls/`), packaged IP catalogs and implementation notes
  (`docs/06-fpga-implementation.md`, `hardware/hls/README.md`).
- [ ] Hardware design and build instructions for the complete deployed system,
  FIR/IIR design scripts/coefficients, software and deployed implementations,
  and scripts/logs reproducing all raw/FIR/IIR comparisons for both networks
  (FIR Compiler/BD/firmware/board evidence remains Phase 3-4; Phase 1 filter
  design scripts/coefficients already exist in `ml/`).
- [ ] Dataset access/reproduction instructions included with the submitted
  code link (dataset provenance and protocol already documented; confirm
  distribution wording).
- [ ] 15-minute video uploaded to YouTube/other media channel with link in the
  report: sensor setup; live gesture recognition with both models and UART
  output; concise comparison; raw-vs-filtered IMU traces demonstrating FIR and
  IIR noise filtering; selected live filter explained; effect of filtering on
  CNN/SNN outcomes, delay and resource use. No face required (Phase 5).
- [ ] Report ≤ 5 pages PDF with 15-minute video link and code link; submit via
  DigitalExam by **23:59 30/12/2026**.

The Phase 5 working checklist with per-item ranks 1-5, links into `docs/`,
evidence status and open gaps is `docs/15-report-checklist.md`; this section
remains the Phase 2 view.

Out of scope by prior agreement: Electrical Engineering PCB task and optional
DFX bonus; mention only if the submission instructions require a scope note.

## 3. Frozen HLS interface and partition contract

### 3.1 Data formats and memory layouts

All values derive from the frozen protocol-v1.1 models in `ml/weights/`; do not
edit weights or quantization by hand.

- Window: 150 samples × 6 channels, channel order
  `[gx, gy, gz, ax, ay, az]`, class order
  `[circle, idle, square, stroke, triangle]` (same as `ml/data.py`).
- **CNN input:** PS normalizes the selected filtered (or raw) window using the
  train-only per-condition stats, quantizes to signed int16 Q8.8 with
  round-half-even (`q = round_half_even(x * 256)`, saturating int16) and writes
  the window channel-major: `int16 win[6][150]`, element `c*150 + t`
  (900 int16 = 1800 bytes). The CNN core reads this buffer through its `m_axi`
  input port and returns Q8.8 int16 logits (5) plus argmax prediction through
  `s_axilite` result registers.
- **SNN input:** the same normalized window is quantized on the PS to signed
  int16 Q7 scale-128 (`q = round_half_even(x * 128)`, saturating int16) and
  written to the same channel-major layout `int16 win[6][150]`. The SNN core
  performs the block-3 delta encoder in PL (integer block sums, `d_k = S_k -
  S_{k-1}`, `d_0 = S_0`, `theta_i = 19`, channels 0..5 positive / 6..11
  negative) and then the three FC+LIF layers over T = 50 steps. It returns
  integer spike-count readout `logits[5]`, argmax prediction and activity
  counters (input/hidden/output spike counts) through `s_axilite`.
  Membrane state and encoder state are reset at the start of every call; no
  temporal state is carried between windows.
- **IIR filter stream:** raw int16 counts, 6 beats per sample in axis order
  `[gx, gy, gz, ax, ay, az]`, AXI-Stream `TDATA` 16-bit with `TVALID/TREADY`
  and `TLAST` on the sixth beat; filtered int16 output on the same 6-beat
  format. Filter state is per channel, 2 sections × (S1, S2) in 32-bit Q2.14
  units. On the first 6-beat sample after reset/arm, the core warm-loads
  `S1 = (b1+b2-a1-a2)·x0`, `S2 = (b2-a2)·x0` per section/channel (using the
  integer warm coefficients generated from `ml/coeffs/iir_sos.json`) and then
  processes `x0`; outputs match `ml/filters.py::IIRFixed(init='warm')`
  bit-for-bit. A reset/arm clears the "started" flag so no state carries across
  unrelated recordings.
- Quantization constants and exact rounding rules are copied into generated
  headers from `ml/weights/*.json` and `ml/coeffs/*.json`; the Python sources
  remain the single reference (`ml/cnn.py`, `ml/snn.py`, `ml/filters.py`).

### 3.2 PS/PL partition (to be reported in Task 5/6)

| Stage | Implementation | Notes / evidence |
|---|---|---|
| IMU acquisition | PL VHDL (`spi_master`, `imu_ctrl`, `imu_data_writer`) | Existing Phase 0/recording blocks. |
| Raw ring buffer | PL BRAM | Unfiltered samples preserved; raw replay path. |
| FIR filtering | PL Vivado FIR Compiler IP + streamer/filter writer | Coeffs Q1.15, 6 channels, preload warm start; Phase 3 integration, Phase 1 bit-exact C-model check. |
| IIR filtering | PL HLS `iir_filter` | 2 biquads/ch, Q2.14/int32 state, warm start; Phase 2 IP. |
| Filter state storage/reset | PL registers/BRAM in filter IPs; PS writes arm/reset at recording start | No state across unrelated recordings; warm start described in `docs/03` section 6. |
| Ring-buffer read, filter selection | PS bare-metal firmware | Selects raw/FIR/IIR ring and logs active condition/model ID. |
| Normalization | PS software | Per-condition train-only mean/std; float arithmetic then fixed-point quantization. |
| Windowing, segmentation/trigger | PS software | 150-sample windows; trigger/segmentation documented in Phase 3 firmware. |
| Input fixed-point quantization | PS software | CNN Q8.8, SNN Q7 scale-128, round-half-even + saturate; included in preprocessing timing. |
| CNN inference | PL HLS `cnn_accel_<condition>` | One window per call, weights compile-time, output logits/pred; Phase 2 IP. |
| SNN spike encoding + inference | PL HLS `snn_accel_<condition>` | Encoder is inside the PL core (model-specific cost counted in SNN inference); Phase 2 IP. |
| Prediction selection, UART output/logging | PS software + PS UART0 | Model ID, gesture, sequence/timestamp; output overhead measured separately. |

## 4. Phase 2 substeps

### 2.0 Contract freeze and MiniProject cue checklist

- **Goal:** freeze the interface/fixed-point contract of section 3 and carry the
  PDF cues as explicit acceptance items.
- **Output:** this document (`docs/12-phase2-plan.md`) and the overview/index
  update. No RTL/HLS code yet.
- **Gate:** contract matches frozen `ml/weights/manifest.json` and Phase 1
  references; no conflicting stream/condition/layout decision remains open.
- **Status (2026-12-24): complete.** Contract frozen in section 3 and carried
  into `hardware/hls/generated/manifest.json` (19 frozen source files);
  deviations discovered during implementation are recorded in section 6 and
  `docs/06`.

### 2.1 Shared fixed-point helpers, generated headers and test vectors

- **Goal:** make hardware assets generated, reproducible and bit-exact.
- **Files:** `hardware/hls/common/fixed_point.h`,
  `scripts/gen_hls_assets.py`, generated files under
  `hardware/hls/generated/` (`iir_coeffs.h`, `weights_cnn_{raw,fir,iir}.h`,
  `weights_snn_{raw,fir,iir}.h`, `tb_vectors_*.h`, `manifest.json`).
- **Work:**
  - implement explicit round-half-even shift/division, int16/24-bit
    saturation and floor arithmetic-shift helpers matching the Python integer
    definitions (signed negative values and tie cases included);
  - verify manifest SHA-256 hashes and emit `const int16_t` arrays in the
    exact shapes used by `cnn.py`/`snn.py` (`conv1 [64][6][3]`,
    `dw [64][3]`, `pw [32][64]`, `head [5][32]`, SNN `l1 [64][12]`,
    `l2 [64][64]`, `l3 [5][64]`, biases and constants);
  - emit IIR Q2.14 coefficients and warm-start integer constants;
  - emit test vectors: 50 golden vectors per CNN/SNN condition (input_q,
    expected logits/pred; SNN also expected spikes and activity) from
    `ml/weights/golden/`; IIR vectors covering impulse/step, warm start with
    nonzero first sample, real recording slices, saturation/extreme inputs,
    reset-boundary restart and stream framing/backpressure cases.
- **Verification gate:** C++ host unit test of `fixed_point.h` vs Python
  reference on edge/tie/negative/saturation vectors has 0 mismatches; generated
  header metadata/hashes match the frozen manifest; generator re-run is
  deterministic.
- **Status (2026-12-24): complete.** 22 generated files (21 headers +
  `manifest.json`), all 7 asset checks PASS in `results/hls/assets_test.json`
  (`shift 803`, `floor 152`, `div 349`, `sat 37`, `relu 24` checks; 50
  CNN/SNN vectors per condition), details in `docs/06` section 3.

### 2.2 IIR filter HLS IP (`hardware/hls/iir_filter/`)

- **Goal:** synthesizable fixed-point 6-channel IIR replacing the old attempt
  (old repo used a different Q16.8 format; must implement current Q2.14 warm
  start).
- **Files:** `iir_filter.cpp`, `tb_iir_filter.cpp`, `hls_config.cfg`, build
  output under `build/`.
- **Work:**
  - one top invocation per captured sample (PL `ap_start` pulse from the
    sample streamer; no per-sample PS trigger): read 6 stream beats, update
    per-channel two cascaded DF-II transposed biquads, emit 6 beats; ports use
    AXI-Stream (`axis`) plus a PS-writable reset/arm bit on `s_axilite`;
  - exact arithmetic: Q2.14 coefficients, int32 state `S1,S2`, explicit
    round-half-even `>>14` then int16 clamp per section; section 0 output feeds
    section 1; warm-start load on first sample after reset using generated
    integer constants; state persists across calls until reset;
  - simple frame validation: detect missing/extra beat via `TLAST` position,
    report framing error without corrupting the next sample state; testbench
    drives backpressure (`TREADY` low), malformed frames, reset mid-stream and
    a recording boundary reset.
- **Verification gate:** C simulation bit-exact on all generated IIR vectors
  (0 mismatch), including warm start and reset/recording-boundary cases;
  framing/backpressure/reset tests pass; C/RTL co-simulation matches C-sim;
  synthesis at 100 MHz meets timing (or timing shortfall recorded and fixed);
  standalone LUT/FF/BRAM/DSP + timing report saved as filter evidence.
- **Status (2026-12-24): complete.** C-sim and co-sim: 3780 values / 0
  mismatches, framing/reset/back-to-back tests pass; standalone routed LUT
  2137, FF 3617, DSP 84, BRAM 0, post-route 9.392 ns, WNS +0.608 ns at 100 MHz;
  packaged as `hardware/hls/iir_filter/build_syn/iir_filter.zip`.
  Implemented control ports are `ap_none` `reset_arm`, `warm_start` and
  `framing_error` (no `s_axilite`); see `docs/06` section 4 and section 7.
- **Note for Phase 3 stream integration:** the FIR warm-start preload emits 54
  copies of the first sample and discards the first 54 FIR outputs. That
  preload path must be kept separate from the IIR input (or explicitly skipped)
  so the IIR never filters duplicate preload samples. FIR Compiler itself and
  `filter_writer` are Phase 3.

### 2.3 CNN accelerator HLS IP (`hardware/hls/cnn_accel/`)

- **Goal:** synthesizable fixed-point 1D DS-CNN core for each condition
  (`raw`, `fir`, `iir`).
- **Files:** `cnn_accel.cpp`, `tb_cnn_accel.cpp`,
  `hls_config_{raw,fir,iir}.cfg`; generated `weights_cnn_<cond>.h` and golden
  vectors; output IP variants `cnn_accel_raw/fir/iir`.
- **Work:**
  - top interface follows the teacher `ds_cnn.cpp` pattern: `m_axi` input
    window port (`offset=slave`, `bundle=gmem`, depth 900 int16, channel-major
    layout), `s_axilite` for `ap_start/ap_done`, prediction, logits[5] and
    optional status; one call computes one window; stateless between calls;
  - layer sequence exactly as `ml/cnn.py`: Conv1d 6→64 k3 pad1 → requant/ReLU
    → MaxPool 2 → depthwise 64 k3 pad1 → requant/ReLU → pointwise 64→32 k1 →
    requant/ReLU → AvgPool 15 (5 bins, exact round-half-even /15) → global max
    → classifier 32→5 → Q8.8 int16 logits → argmax (first maximum in class
    order on ties);
  - exact arithmetic: Q8.8 int16 input/weights/bias; each Q8.8×Q8.8 product is
    Q16.16, rounded half-even `>>4` to Q12.12 **before** accumulation, bias
    shifted `<<4`, accumulator clamped to signed 24-bit Q12.12; ReLU/requant
    clamp to [0, 32767] Q8.8. Use explicit integer helpers (not `ap_fixed`
    implicit truncation) so behavior is unambiguous and matches Python;
  - static local buffers: conv1 temp 64×150, pooled 64×75, depthwise 64×75,
    pointwise 32×75, avg bins 32×5 (int16 Q8.8), plus classifier head; bind
    large buffers to BRAM/LUTRAM as in the teacher example; compile-time
    weights in generated headers (about 7.4 kB per condition); loops
    pipelined/partitioned conservatively;
  - testbench covers 50 golden vectors per condition, back-to-back calls,
    reset/re-arm, all-zero/all-extreme/boundary windows and logits/prediction
    exact comparison.
- **Verification gate:** C simulation bit-exact logits and prediction on
  50/50 golden vectors for each of raw/FIR/IIR (0 deviations, 100 % agreement);
  C/RTL co-simulation matches C-sim on representative vectors and call/reset
  cases (all 50 if runtime is practical, otherwise documented subset plus full
  C-sim); synthesis at 100 MHz, resource/timing report per condition; latency
  cycles/µs recorded for each condition (weights differ only in values, so
  logic latency should match; record actual values).
- **Status (2026-12-24): complete.** All three conditions: C-sim 50/50
  vectors, 250/250 logit fields, 50/50 predictions, 0 deviations; quick
  co-sim 5/50 vectors + 5/5 boundary + back-to-back, 0 deviations; measured
  195695 cycles (1956.95 us) per window. Routed LUT 4716-4812, FF 4185-4229,
  DSP 82, BRAM 32.5 tiles, WNS +1.047..+1.554 ns at 100 MHz; packaged as
  `hardware/hls/cnn_accel/build_{raw,fir,iir}/cnn_accel_{raw,fir,iir}.zip`.
  Details in `docs/06` section 5 and 8.2.

### 2.4 SNN accelerator HLS IP (`hardware/hls/snn_accel/`)

- **Goal:** synthesizable fixed-point LIF SNN core including spike encoder for
  each condition (`raw`, `fir`, `iir`).
- **Files:** `snn_accel.cpp`, `tb_snn_accel.cpp`,
  `hls_config_{raw,fir,iir}.cfg`; generated `weights_snn_<cond>.h` and golden
  vectors; output IP variants `snn_accel_raw/fir/iir`.
- **Work:**
  - top interface similar to CNN/teacher `snn_mlp.cpp`: `m_axi` input window
    (900 int16 Q7 scale-128, channel-major), `s_axilite` outputs: pred,
    spike-count logits/readout[5], activity counts (input/hidden1/hidden2/
    output), control/return; one call computes one full 50-step window;
  - encoder in PL: per time step `k = 0..49`, compute 3-sample block sums for
    each of 6 channels from the input window, `d_k = S_k - S_{k-1}` (initial
    previous sum = 0), 12 binary spikes: channels 0..5 if `d_k > 19`, channels
    6..11 if `d_k < -19`;
  - network exactly as `ml/snn.py`: FC1 12→64, LIF hidden (beta_q=115,
    threshold_q=38, immediate subtract reset, spike when `v >= 38`); FC2
    64→64 same LIF; FC3 64→5 output LIF with beta_out_q=128, threshold=128,
    immediate subtract reset; logits = integer spike count over T=50; current =
    bias + sum of int16 weights of active spikes (binary spike mapping is exact
    with scale 128), int32 clamp; membrane update `v = ((beta_q*v) >> 7) +
    current` using floor/arithmetic shift;
  - reset membranes, previous block sums and spike counters at call start; no
    state between windows; static weight arrays (~10.6 kB per condition) and
    state arrays (hidden1[64], hidden2[64], output[5], counters/regs ~0.6 kB)
    with simple storage binding; sequential time loop is necessary (temporal
    processing), inner dense loops unrolled/pipelined conservatively following
    the teacher example;
  - testbench compares expected encoder spikes (can add a debug output or
    check via activity counts/golden input), logits, prediction and activity
    counters on 50 golden vectors per condition; boundary/extreme/all-zero
    windows, back-to-back calls and reset/re-arm.
- **Verification gate:** C simulation bit-exact encoder/logits/prediction and
  activity counts vs `ml/snn.py` golden/fixed reference on 50/50 vectors for
  each of raw/FIR/IIR (0 deviations, 100 % agreement); C/RTL co-simulation
  matches C-sim on representative vectors and call/reset cases; synthesis at
  100 MHz with resource/timing report per condition; latency cycles/µs
  recorded, including SNN encoding time in the SNN inference cost.
- **Status (2026-12-24): complete.** All three conditions: C-sim 50/50
  vectors, 30000/30000 spike bits, 250/250 logit fields, 50/50 predictions,
  200/200 activity counters, 0 deviations; quick co-sim 5/50 vectors + 5/5
  boundary + back-to-back, 0 deviations; measured 262685 cycles (2626.85 us)
  including encoder. Routed LUT 2571-2574, FF 2745-2748, DSP 1, BRAM 12
  tiles, WNS +1.295..+1.897 ns at 100 MHz; packaged as
  `hardware/hls/snn_accel/build_{raw,fir,iir}/snn_accel_{raw,fir,iir}.zip`.
  Extra debug outputs `enc_out[50]` and `activity_out[4]` are AXI-Lite
  registers; details in `docs/06` section 6 and 8.3.

### 2.5 Build automation, reports, docs and Phase 3 handoff

- **Goal:** make every verification and report reproducible from scripts and
  leave ready-to-package IPs.
- **Files:** `scripts/build_hls.py` (or `.sh`) to regenerate assets, run C-sim,
  co-sim and synthesis for 1+3+3 builds, package IP catalogs and collect
  reports; `results/hls/` summary JSON/CSV/Markdown; `docs/06-fpga-implementation.md`;
  updates to `hardware/hls/README.md`, `docs/00-overview.md`, and the checklist
  statuses above.
- **Work:**
  - build script invokes Vitis 2026.1 HLS (`vitis-run --mode hls` / GUI
    equivalent; exact CLI flags recorded in docs/08), one condition-specific
    work/output directory per IP build; no manual header edits;
  - collect per-IP: C-sim pass/fail and vector count, co-sim result, LUT/FF/
    BRAM/DSP, target clock 100 MHz, WNS/TNS, achieved latency (cycles and
    µs at 100 MHz); keep IIR filter table separate from CNN/SNN inference
    tables; add FIR Compiler standalone resource/timing report in Phase 3;
  - write `docs/06-fpga-implementation.md` using the PDF Task 5 headings:
    datapaths/control, buffering, weight storage, numerical precision, PS-PL
    interfaces and register maps, SNN neuron-state/temporal processing,
    accelerated vs software operations, reset/framing/handshake tests,
    numerical deviations and prediction agreement, synthesis results;
  - publish IP packages named consistently for Phase 3 block design
    (`iir_filter`, `cnn_accel_<condition>`, `snn_accel_<condition>`).
- **Verification gate / Phase 2 exit criteria:**
  - all 7 HLS builds pass C-sim bit-exactly on all generated vectors;
  - all builds pass selected co-sim cases with exact outputs (or documented
    discrepancy investigated to closure);
  - reset/framing/handshake/boundary simulation tests pass; IIR standalone
    resource/timing report exists; CNN/SNN per-condition resource/timing
    reports exist; 100 MHz timing met (or shortfall documented with fix);
  - scripts regenerate headers/vectors/logs/reports; docs/06 and overview
    updated; no Phase 3 Vivado/firmware work has been mixed into Phase 2.
- **Status (2026-12-24): complete.** `scripts/build_hls.py` runs/collects all
  7 builds (`results/hls/verification.json`, `resources.json`, `summary.csv`,
  `summary.md`, `logs/`, `reports/`, `cosim/`); `docs/06-fpga-implementation.md`
  written; `hardware/hls/README.md` and `docs/00-overview.md` updated. All
  Phase 2 exit criteria are satisfied; the remaining open items in section 2.3
  are Phase 3-5 system/board/report/video work.

## 5. Actual Phase 2 files

```
hardware/hls/
  README.md
  common/fixed_point.h
  generated/                      (22 generated files, do not edit)
    iir_coeffs.h, manifest.json, tb_fixed_point.h
    weights_cnn_{raw,fir,iir}.h, weights_snn_{raw,fir,iir}.h
    tb_vectors_iir.h
    tb_vectors_cnn_{raw,fir,iir}.h, tb_vectors_snn_{raw,fir,iir}.h
    tb_boundary_cnn_{raw,fir,iir}.h, tb_boundary_snn_{raw,fir,iir}.h
  iir_filter/
    iir_filter.cpp, tb_iir_filter.cpp, hls_config.cfg
    build_csim/, build_syn/ (IP zip + component.xml)
  cnn_accel/
    cnn_accel.cpp, cnn_accel_body.inc, tb_cnn_accel.cpp
    hls_config_{raw,fir,iir}.cfg, build_{raw,fir,iir}/
  snn_accel/
    snn_accel.cpp, snn_accel_body.inc, tb_snn_accel.cpp
    hls_config_{raw,fir,iir}.cfg, build_{raw,fir,iir}/
scripts/
  gen_hls_assets.py, test_hls_assets.py, build_hls.py
results/hls/
  verification.json, resources.json, summary.csv, summary.md,
  assets_test.json, logs/, reports/<build>/, cosim/<build>/
docs/06-fpga-implementation.md
```

The condition-specific CNN/SNN builds reuse the single source file with
`-DCNN_COND`/`-DSNN_COND` and separate work directories, rather than
duplicating C++ source by hand.

## 6. Phase 2 implementation reconciliation (2026-12-24)

Differences between the frozen plan in sections 1-5 and the delivered Phase 2
implementation, also documented in `docs/06` section 10:

1. **IIR control interface:** planned `s_axilite` reset/arm; implemented as
   `ap_none` bits `reset_arm`, `warm_start`, `framing_error` (plus AXI-Stream
   data ports and `ap_ctrl_hs`). `warm_start` selects warm vs zero state on
   reset; `reset_arm` clears state. Phase 3 must drive these bits directly or
   wrap them to AXI-Lite and must keep FIR preload samples out of the IIR.
2. **SNN extra outputs:** added AXI-Lite `enc_out[50]` (50 x 16-bit encoder
   masks) and `activity_out[4]` (input/hidden1/hidden2/output spike counters)
   for direct verification of the PL encoder and temporal activity; the
   required `pred_out`/`logits_out` interface is unchanged.
3. **CNN/SNN statelessness/reset:** no separate user reset port; block
   `ap_rst_n` plus per-call stateless reinitialization, verified by back-to-back
   calls. IIR has the explicit `reset_arm`/`warm_start` recording-boundary
   reset.
4. **Work/output directories and logs:** IIR uses `build_csim`/`build_syn` and
   log prefix `results`; CNN/SNN use `build_{raw,fir,iir}` and log prefix
   `results_<cond>`. Collected logs are `results/hls/logs/<build>_<stage>.log`.
5. **Reports:** unified `results/hls/{verification,resources}.json` and
   `summary.{csv,md}` instead of separate per-IP JSON files; raw per-build
   reports are in `results/hls/reports/<build>/`.
6. **Co-sim scope:** full C-sim covers all 50 golden vectors per condition
   (all 3780 IIR values); quick co-sim covers 5 golden (indices 0,10,20,30,40)
   + 5 boundary + 2 back-to-back calls per inference condition, and all IIR
   vectors in its testbench. `--full-cosim` is available but the quick subset
   is the recorded Phase 2 co-sim evidence.
7. **Handshake/backpressure limitation:** RTL co-simulation exercises the
   AXI-Stream/m_axi/AXI-Lite handshakes, but the C testbench does not force
   `TREADY` low mid-frame; explicit backpressure and ring-buffer boundary tests
   on the integrated system remain Phase 3/4 board work. IIR short/long frame
   tests cover malformed framing and state preservation in simulation.
8. **Latency interpretation:** IIR HLS compile latency (6196 cycles / 61.96 us)
   is a static bound including the 1024-beat malformed-frame drain loop; valid
   co-sim latency is 31 cycles typical (16/30/32 min/avg/max). CNN/SNN compile
   estimates (200504/263386 cycles) differ slightly from measured valid
   transaction latency (195695/262685 cycles); measured co-sim values are
   reported as one-window latency.
9. **BRAM units/SNN DSP:** HLS P&R summaries use RAMB18-equivalent units
   (CNN 65, SNN 24, IIR 0), while routed utilization reports RAMB36 tiles
   (CNN 32.5, SNN 12, IIR 0). HLS compile estimate lists 0 DSP for SNN but
   placement/route maps 1 DSP48E1 in the input-load index pipeline; routed
   figures are authoritative.
10. **Not in Phase 2:** Vivado block design, FIR Compiler instance and its
    standalone resource/timing report, XSA/bitstreams, Vitis platform/firmware,
    board bring-up/tests, end-to-end timing, final report/video. These remain
    Phase 3-5.

Phase 2 exit gate (section 4, 2.5) is met: all 7 builds pass bit-exact C-sim on
all generated vectors; all pass representative co-sim with exact outputs;
reset/framing/boundary simulation tests pass and applicable handshakes are
exercised in co-sim; IIR standalone filter report and CNN/SNN per-condition
reports exist; 100 MHz timing is met for all builds; scripts regenerate
headers/vectors/logs/reports; `docs/06`, `docs/00` and
`hardware/hls/README.md` are updated; no Phase 3 Vivado/firmware work was mixed
in.

## 7. References used for this plan

- `MiniProject.pdf` (Tasks 5-7, "Document the outcome", deliverables,
  submission; deadline 23:59 30/12/2026).
- `docs/03-fir-iir-filters.md`, `docs/04-cnn.md`, `docs/05-snn.md`,
  `docs/00-overview.md`, `hardware/hls/README.md`.
- Teacher examples: `../cnn_env/CNN_guest_lecture/code/ds_cnn.cpp`,
  `../SNN_guest_lecture/code/snn_mlp.cpp`.
- Earlier attempt HLS sources in `../assignment_final_cutre/vitis/` were
  inspected only for simple interface/build patterns; their models, window
  length/quantization and IIR format are outdated and are not reused as
  numeric references.
