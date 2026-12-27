# 00 - Project Overview and Documentation Index

Status: Phase 0 complete; Phase 1 complete - substeps 1.1 (dataset audit), 1.2
(protocol), 1.2.1 (own recording session tooling), 1.3 (FIR/IIR filter design,
fixed-point model and verification), 1.4-1.5 (CNN baseline), 1.6-1.7 (SNN
baseline) and 1.8 (frozen six-model export and held-out test evaluation) complete
(2026-12-23; protocol v1.1 update on 2026-12-24 includes the own recorded
sessions in training, redesigns the CNN as a Lecture-7/teacher-style 1D DS-CNN,
retrains both CNN and SNN with class-style fixed-point quantization and
re-freezes/re-tests all six models). Phase 2 complete (2026-12-24): substeps
2.0-2.5 implemented and verified - shared fixed-point helpers and generated
assets, IIR HLS IP, CNN HLS IP (raw/FIR/IIR), SNN HLS IP (raw/FIR/IIR), full
C-sim plus quick C/RTL co-sim, standalone 100 MHz implementation/resource
reports, packaged IP catalogs and build automation. Evidence: `docs/06-fpga-implementation.md`,
`docs/12-phase2-plan.md` and `results/hls/`. Phase 3 complete (2026-12-24):
substeps 3.0-3.6 implemented and verified - frozen integrated contract,
PL source/filter/ring/control RTL, twelve single-purpose Vivado projects
(`gesture_{cnn|snn}_{raw|fir|iir}_{live|replay}`) with SmartConnect and
AXI4-Lite control, FIR Compiler standalone qualification, one-source-tree
bare-metal firmware with generated per-variant headers, host client/tests
and board verification, one build/report entry point
(`scripts/build_phase3.py`) and documentation (`docs/01`, `docs/07`,
`docs/08`; `docs/06` updated). Evidence:
`results/vivado/`, `results/vitis/`, `results/sim/`,
`results/fir_compiler/`, `results/board/`, `results/phase3_build_summary.{json,md}`
and `docs/13-phase3-plan.md`. Phase 4 complete (2026-12-26): substeps 4.0-4.7
implemented and verified - frozen measurement contract (`docs/14-phase4-plan.md`),
offline preflight, six-configuration exact-window board accuracy plus
whole-test-recording replay parity, still-board live validation, accounting
campaign, resource/power tables, and aggregation (`results/phase4/`, summarized
in `docs/09-verification-and-results.md`). Active gesture trials, incomplete/
unknown gestures and speed/orientation robustness were not measured; power is
tool-estimated and energy was not measured. This file is the entry point for the
documentation and is updated at the end of each substep.

## 1. Goal

Build a ZYNQ (PYNQ-Z2) system that acquires 6-axis IMU data, filters it in PL (FIR or IIR
alternative), normalizes and windows it on the PS, runs CNN and SNN inference accelerated
in PL, and prints the predicted gesture on UART. Six configurations are compared on
identical held-out recordings: CNN and SNN each with raw (unfiltered), FIR-filtered and
IIR-filtered inputs. Source requirement: `MiniProject.pdf` (Tasks 1-7).

Out of scope (as agreed): Electrical Engineering PCB task, optional DFX bonus.

## 2. Agreed design decisions

| Topic | Decision | Why / reference |
|---|---|---|
| Filtering | PL, sample-driven streaming | Assignment requires FIR and IIR alternative paths; PL chosen by user. |
| FIR filter IP | Built-in FIR Compiler v7.2 | Only filter IP in Vivado 2026.1 catalog; same IP as Lecture 6 lab. |
| IIR filter IP | Custom HLS IP: 4th-order Butterworth as 2 biquads, 6 channels | No built-in IIR IP exists in Vivado 2026.1. |
| Model weights and bitstreams | Phase 3 freezes twelve single-purpose bitstreams named `gesture_{cnn|snn}_{raw|fir|iir}_{live|replay}`; each contains one model core and at most one filter | A bitstream fixes model, filter and sample source; changing any one means loading another bitstream. No runtime switching or live/replay mux (`docs/01`, `docs/13`). |
| Raw condition | Unfiltered baseline | Raw builds write unfiltered samples to ring0. Filtered live builds write filtered samples to ring0 and also keep an unread raw ring1 from the same acquisition; filtered replay builds write ring0 only. |
| Filter trigger | Sample arrival in PL (no per-sample PS trigger) | The live source or replay mailbox feeds the one selected filter (if any); filtered output is written to the sequence-indexed ring with the same sample sequence number. |
| SNN spike encoding | Inside the SNN HLS core (PL) | Project-specific signed delta-threshold encoder on the normalized 6xW window from PS: Q7 scale-128 input, integer 3-sample block sums/differences, `block=3`, `T=50`, `theta=0.05` (`theta_i=19`), positive/negative axis channels. |
| CNN architecture and quantization | 1D DS-CNN adapted from Lecture 7 / teacher example; Q8.8/Q12.12 fixed-point | Plain Conv (6->64, k3) + BN + ReLU + MaxPool -> depthwise Conv (k3, groups 64) + BN + ReLU -> pointwise Conv (64->32, k1) + BN + ReLU -> AvgPool 5 bins -> global max -> 1x1 linear (5 classes). Folded BN, int16 Q8.8 weights/biases/data, 24-bit Q12.12 accumulators, no calibration. |
| SNN fixed-point quantization | Lecture-8 / teacher scale-128 integer arithmetic | int16 weights/biases at global scale 128, int32 currents/accumulators, `beta_q=115`, `>>7` LIF shift, integer thresholds (`threshold_q=38`, readout `128`), immediate subtract reset, no per-layer scaling. |
| PS software | Bare-metal standalone Vitis app, PS UART0 | Matches assignment_1/2 and the working first attempt; no OS. |
| PS-PL data paths | BRAM-based ring buffers, small SmartConnect, no DDR/HP0/DMA/IRQ | Simplicity; PS reads 3 words per sample (<1 us per 9.6 ms sample period). |
| IMU acquisition | `assignment_1` VHDL on Pmod B SPI, 5 MHz domain | Tested modules reused with minimal interface/behaviour changes. |
| Filter designs | FIR: 55-tap Kaiser, fp 15 Hz / fst 20 Hz, 0.1 dB ripple / 45 dB attenuation, Q1.15, linear phase, 27-sample delay. IIR: 4th-order Butterworth fc 15 Hz as 2 biquads DF-II transposed, Q2.14, 32-bit state, nonlinear phase, 2.7-4.8-sample delay. Both causal on raw counts, warm-start initialisation at filter reset. | Spec derived from train/val spectra; fixed-point bit-exact model and FIR Compiler C-model check; see `docs/03-fir-iir-filters.md`. |

## 3. Pipeline at a glance

Phase 3 implements one fixed path per variant (`docs/01-system-architecture.md`
has the complete block diagrams and address map):

```
live variant:   IMU LSM6DSO32 (Pmod B SPI, 5 MHz) -> live source -> async FIFO
                -> 100 MHz -> (FIR Compiler or HLS IIR if selected) -> ring0
                -> PS window/normalize -> model input BRAM -> one HLS core
                -> AXI-Lite result -> PS -> UART0 -> host
replay variant: host UART -> PS sample mailbox -> same filter/ring0 path
                -> PS -> one HLS core -> UART0 -> host
```

Phase 1/2 produced the frozen building blocks (filters, CNN and SNN cores for
raw/FIR/IIR); Phase 3 selected exactly one source, optional filter and model
per project and integrated them over AXI SmartConnect.

## 4. Repository layout

| Path | Planned contents |
|---|---|
| `docs/` | This overview, provenance, and docs 01-14 (see index below). |
| `dataset/` | Copy of `alessandro_project/DATA` (see `docs/provenance.md`); `dataset/dataset_recorded/` holds the own recorded `session_ruben` and `session_aitor` sessions (protocol v1.1 train-only data). |
| `recording/` | Standalone recorder for own recordings (substep 1.2.1): legacy acquisition bitstream (`hw/`), bare-metal recorder firmware (`firmware/`), Vitis build (`build_recorder.py`, `vitis/`), programming scripts, host protocol/session tools (`host/`), see `docs/11-recording-session-guide.md`. |
| `ml/` | Data loading, windowing, FIR/IIR design, CNN/SNN training, fixed-point references, exported weights, results. |
| `hardware/rtl/` | VHDL modules (originals from assignment_1 + small new modules). |
| `hardware/tb/` | VHDL testbenches. |
| `hardware/hls/` | Vitis 2026.1 HLS workspace: components `iir_filter`, `cnn_accel`, `snn_accel` (C++ sources, testbenches, `hls_config.cfg`, packaged IP output). |
| `hardware/vivado/` | Parameterised Vivado build (`build_variant.tcl`) and the 12 generated Phase 3 projects (`projects/<variant>/`: `.xpr`, `.bd`, sources); bitstreams, XSAs and reports are copied to `results/vivado/`. |
| `hardware/constraints/` | PYNQ-Z2 XDC reference plus IMU SPI XDC from assignment_1. |
| `vitis/` | Vitis 2026.1 embedded workspace: 12 per-variant platform/application components (`gesture_<variant>_{platform,app}`) and shared bare-metal firmware sources (`vitis/firmware/`); the recorder workspace is `recording/vitis/`. |
| `host/` | Python host client, evaluation and live-demo scripts. |
| `scripts/` | Build, simulation, board-programming and Phase 3 report scripts (`build_phase3.py` is the single entry point). |
| `results/` | Board logs, timing, resource/timing reports. |

### Tool workspaces and build order

Vitis 2026.1 is used for two distinct jobs, so the repository has two Vitis
workspaces (a Vitis workspace is a directory whose direct children are
components):

- `hardware/hls/` - **HLS workspace**. Components `iir_filter`, `cnn_accel`,
  `snn_accel` build the three PL IPs consumed by the Vivado block design. They
  live under `hardware/` because they define hardware modules; only the build
  tool is Vitis.
- `vitis/` - **embedded workspace**. 12 per-variant platform components
  `gesture_<variant>_platform` (created from the Vivado XSA, standalone BSP
  for `ps7_cortexa9_0`) and application components `gesture_<variant>_app`
  (each compiling the shared bare-metal firmware in `vitis/firmware/`).

Build order: `hardware/hls` (package IPs, frozen from Phase 2) -> Phase 3
`scripts/build_phase3.py` drives `build_phase3_vivado.py` (12 projects in
`hardware/vivado/projects/<variant>/`: bitstreams, XSA, reports) ->
`build_phase3_vitis.py` (matching ELF per
variant from generated `variant.h`) -> host tests/board verification ->
summary report. The detailed command reference is `docs/08-build-and-run.md`.
No other top-level source folders duplicate these components.

## 5. Documentation index

| Doc | Contents | Status |
|---|---|---|
| `docs/00-overview.md` | This file: scope, decisions, layout, index, phase status. | Written (Phase 0) |
| `docs/provenance.md` | Origin and hashes of every copied file; dataset folder roles. | Written (Phase 0) |
| `docs/01-system-architecture.md` | System/block diagram, PS/PL boundary, interfaces, data formats, timing points. | Complete (Phase 3, 2026-12-24) |
| `docs/02-dataset-and-protocol.md` | Recording setup, units, gestures, protocol v1.1 (recorded train-only data, idle rule, trimming, windowing, normalization, augmentation, split), leakage checks, tests. | Complete (1.1 + 1.2, v1.1 2026-12-24) |
| `docs/03-fir-iir-filters.md` | Filter design, coefficients, responses, fixed-point verification, delay/attenuation, stability, transients, cost, deployment shortlist. | Complete (1.3) |
| `docs/04-cnn.md` | 1D DS-CNN architecture and Lecture-7/teacher adaptations, training, Q8.8/Q12.12 folded-BN quantization, validation/test results for raw/FIR/IIR. | Complete (1.4-1.5, test 1.8; DS-CNN v1.1 2026-12-24) |
| `docs/05-snn.md` | Encoding, three-layer LIF model, readout, training, scale-128 fixed-point reference, activity and results. | Complete (1.6-1.7, test 1.8; retrained v1.1 2026-12-24) |
| `docs/06-fpga-implementation.md` | HLS cores: datapaths, control, buffering, weight storage, numerical precision, PS-PL interfaces/register maps, SNN state/temporal processing, verification, separate filter/inference resources and timing, Phase 3 integration implementation and evidence. | Complete Phase 2 + Phase 3 (2026-12-24) |
| `docs/07-ps-software-and-uart.md` | Firmware structure, UART protocol, live/replay modes, timing/drop accounting. | Complete (Phase 3, 2026-12-24) |
| `docs/08-build-and-run.md` | Build HLS/Vivado/Vitis, program bitstreams, run host tools, reproduce one live and one replay run. | Complete (Phase 3, 2026-12-24) |
| `docs/09-verification-and-results.md` | Phase 4 verification and measurement results: campaign validation, offline preflight, six-configuration exact-window board accuracy, replay parity, timings, still-board live validation, accounting, resources/timing/power, limitations, reproduction. | Complete (Phase 4, 2026-12-26) |
| `docs/10-cnn-vs-snn-comparison.md` | Side-by-side comparison and conclusions. | Planned (Phase 5) |
| `docs/11-recording-session-guide.md` | Own recording session: hardware/firmware/protocol, setup, session procedure, quality rules, outputs, protocol v1.1 train-only use, troubleshooting. | Complete (1.2.1, v1.1 2026-12-24) |
| `docs/12-phase2-plan.md` | Phase 2 HLS substeps, frozen interface/fixed-point contract, PS/PL partition, verification gates, MiniProject.pdf submission/report/video checklist, actual files and implementation reconciliation. | Complete/implemented (2026-12-24); open system/board/report/video items tracked for Phase 3-5 |
| `docs/13-phase3-plan.md` | Phase 3 integrated-system plan: frozen contract, substeps, verification gates, result layout, provenance, amendments. | Complete (Phase 3, 2026-12-24) |
| `docs/14-phase4-plan.md` | Phase 4 measurement plan: frozen measurement contract, endpoints, repetition counts, substeps and gates, exclusions, provenance. | Complete (Phase 4, 2026-12-26) |
| `docs/15-report-checklist.md` | Phase 5 final-report checklist derived from `MiniProject.pdf` and the work performed: every item/sub-item ranked 1-5, PDF anchor, links into `docs/`, evidence status, open gaps, suggested <=5-page skeleton. | Working checklist (Phase 5, 2026-12-26) |

## 6. Phase status

- [x] Phase 0: scaffolding, provenance, environment, tool verification.
- [x] Phase 1: data protocol, FIR/IIR design, CNN and SNN software baseline (freeze models/weights).
  - [x] 1.1 Dataset audit: `ml/data_audit.py`, `ml/results/dataset/`, `docs/02` section 1-5.
  - [x] 1.2 Protocol: `ml/data.py`, `ml/window_analysis.py`, `ml/build_data.py`, `ml/leakage_check.py`, `ml/test_data.py`, artifacts in `ml/splits.json`, `ml/norm_stats.json`, `ml/results/data/`, `docs/02` section 6-9.
  - [x] 1.2.1 Own recording session tooling and recorded data: `recording/` (firmware, Vitis build, programming scripts, host client + guided session, 10 unit tests), `docs/11-recording-session-guide.md`, board smoke test (ping, 1.5 s capture 0 drops, 9614 us period); `dataset/dataset_recorded/` sessions `session_ruben` and `session_aitor` (150 clips each) are included in protocol v1.1 training only.
  - [x] 1.3 FIR/IIR filters: `ml/design_filters.py`, `ml/filters.py`, `ml/coeffs/` (`fir.json`, `fir.coe`, `iir_sos.json`), `ml/test_filters.py` (20/20), `ml/check_fir_cmodel.py` (FIR Compiler v7.2 C model bit-exact incl. warm preload), `ml/eval_filters.py`, results in `ml/results/filters/`, per-condition norm stats in `ml/norm_stats.json`, `docs/03-fir-iir-filters.md`.
  - [x] 1.4-1.5 CNN baseline: `ml/cnn.py`, `ml/train_cnn.py`, `ml/model_utils.py`, `ml/window_dataset.py`, `ml/test_models.py`, `docs/04-cnn.md` (1D DS-CNN from Lecture 7 / teacher example adapted to the sensor window; CNN x raw/FIR/IIR validation search, folded-BN Q8.8/Q12.12 fixed-point reference).
  - [x] 1.6-1.7 SNN baseline: `ml/snn.py`, `ml/train_snn.py`, fixed three-layer FC+LIF `snn_64` baseline aligned with Lecture 8 and `SNN_guest_lecture`, scale-128 int16/int32/`>>7` quantization, activity/event-cost accounting, `docs/05-snn.md` (SNN x raw/FIR/IIR retrained seed 0 on protocol v1.1).
  - [x] 1.8 Freeze and test: `ml/freeze_models.py`, `ml/weights/` (6 models, weights/sidecars/golden vectors/manifest, protocol v1.1), `ml/results/models/final/` (one post-freeze test evaluation for all six retrained/re-frozen configurations and validation-only filter selection = FIR), `docs/03-fir-iir-filters.md` section 9 updated.
- [x] Phase 2: HLS IPs (IIR, CNN, SNN), CSIM/COSIM, per-IP resource/timing reports.
  - [x] 2.0 Phase 2 breakdown, frozen HLS contract and MiniProject.pdf submission cue checklist (`docs/12-phase2-plan.md`).
  - [x] 2.1 Shared fixed-point helpers, generated weight/vector headers and vector generation/checks (`hardware/hls/common/fixed_point.h`, `scripts/gen_hls_assets.py`, `scripts/test_hls_assets.py`; 7/7 asset checks PASS).
  - [x] 2.2 IIR filter HLS IP (`iir_filter`): bit-exact CSIM/COSIM (3780 values, 0 mismatches; framing/reset/warm-start tests pass), standalone routed LUT 2137/FF 3617/DSP 84/BRAM 0, WNS +0.608 ns at 100 MHz, IP packaged.
  - [x] 2.3 CNN accelerator HLS IP (`cnn_accel_{raw,fir,iir}`): full 50/50 golden-vector CSIM, quick co-sim 5/50 + 5 boundary + back-to-back (0 deviations), per-condition routed 4716-4812 LUT / 4185-4229 FF / 82 DSP / 32.5 BRAM tiles, WNS +1.047..+1.554 ns, IPs packaged.
  - [x] 2.4 SNN accelerator HLS IP (`snn_accel_{raw,fir,iir}`): encoder+LIF full 50/50 CSIM (30000/30000 spike bits, 200/200 activity counters), quick co-sim (0 deviations), per-condition routed 2571-2574 LUT / 2745-2748 FF / 1 DSP / 12 BRAM tiles, WNS +1.295..+1.897 ns, IPs packaged.
  - [x] 2.5 Build automation (`scripts/build_hls.py`), `results/hls/` reports, `docs/06-fpga-implementation.md`, `docs/12` reconciliation and Phase 3 IP handoff.
- [x] Phase 3: integrated ZYNQ system and board bring-up (12 single-purpose projects, firmware, board verification).
  - [x] 3.0 Integrated contract frozen (`docs/13-phase3-plan.md`).
  - [x] 3.1 PL source/filter/ring/control RTL, FIR Compiler standalone qualification, PL simulation (`hardware/rtl/`, `scripts/run_phase3_sim.py`, `results/fir_compiler/`, `results/sim/`).
  - [x] 3.2 Twelve Vivado projects with SmartConnect, unique non-overlapping address maps, 100 MHz setup/hold met, bit/XSA/reports (`results/vivado/phase3_vivado_summary.{json,md}`).
  - [x] 3.3 One firmware source tree compiled per variant via XSA; live acquisition >=10 s, mailbox replay without loss, known vector through core (`vitis/firmware/`, `scripts/build_phase3_vitis.py`, `results/vitis/`).
  - [x] 3.4 Complete firmware behavior: preprocessing agreement, overlapping live windows, replay/direct mode, repeatability, timing/drop accounting (`vitis/firmware/`, `host/test_gesture_host.py`).
  - [x] 3.5 Board verification across all 12 variants (`host/verify_phase3_board.py`, `results/board/summary.{json,md}`); live board/manual gesture operation documented in `docs/08-build-and-run.md`.
  - [x] 3.6 Automation and documentation: `scripts/build_phase3.py`, `host/verify_phase3_board.py`, `docs/01-system-architecture.md`, `docs/07-ps-software-and-uart.md`, `docs/08-build-and-run.md`, `docs/06` and overview updated; Phase 4 measurement needs recorded in `docs/08` section 8.
- [x] Phase 4: verification and measurement campaign.
  - [x] 4.0 Measurement contract frozen (`docs/14-phase4-plan.md`, `results/phase4/manifest.json`).
  - [x] 4.1 Offline preflight: `scripts/phase4_prepare.py`, `results/phase4/inputs/` (6 bundles, 2745 windows each), `results/phase4/preflight/host_reference.json`; six frozen `metrics_fixed` reproduced exactly, deterministic inputs, `software_eval` spot checks pass, q-route LSB differences quantified.
  - [x] 4.2 Accuracy + replay parity: `host/phase4_accuracy.py`, `results/phase4/accuracy/`; 6/6 direct records (2745/2745 prediction and logit agreement, repeats 3/3, shuffled 200/200) and 6/6 whole-recording replay passes (472 recordings, 2758 windows, q/result parity, counters reconciled).
  - [x] 4.3 Still-board latency/throughput: `host/phase4_live.py`, `results/phase4/live/still/`; 36/36 runs (6 x 3 rate + 3 capture), idle dominance, capture parity, filter busy cycles.
  - [x] 4.4 Accounting: `host/phase4_accounting.py`, `results/phase4/accounting/`; 78/78 records across 6 scenarios x 3 repeats (source stall/gap, filter stall, unread overwrite, replay backpressure, ring wrap, IIR framing injection).
  - [x] 4.5 Resources/power: `scripts/phase4_resources.py`, `results/phase4/resources/resources_power.json`; 12/12 variants, power labelled Vivado estimate, energy not measured.
  - [x] 4.6 Aggregation: `scripts/phase4_collect.py`, `results/phase4/phase4_summary.{json,md}`; 171/171 evidence files validated, `--check` PASS.
  - [x] 4.7 Docs: `docs/09-verification-and-results.md`, docs/00, docs/06 sections 7.2/11.5, docs/08 section 8, README; numbers match summary, limitations stated.
- [ ] Phase 5: live demonstration and documentation completion.
  - [x] 5.0 Report checklist (`docs/15-report-checklist.md`, 2026-12-26): every report item required by `MiniProject.pdf` ranked 1-5 with links into `docs/`, evidence status and open gaps (active live demonstration 7.2.1, board screenshots, `docs/10` comparison, video, code link).
  - [x] 5.1 SNN encoding-threshold trade-off study (`scripts/phase5_snn_tradeoff.py`, `results/phase5/snn_tradeoff/`, `docs/05` §12.2, 2026-12-27): validation-only inference-only sweep of `theta_i` (11 values x raw/FIR/IIR) on frozen `snn_64` weights with block=3/T=50 fixed; exact baseline reproduction at `theta_i=19`, activity/accuracy/event-op/latency results and recalibration disclosure; closes checklist item 5.4.2.

## 7. Phase 0 verification results (2026-12-22)

- Vivado: `vivado v2026.1 (64-bit)` from `~/tools/xilinx-sdu/2026.1/Vivado/settings64.sh`.
- Vitis: `Vitis v2026.1 (64-bit)` from `~/tools/xilinx-sdu/2026.1/Vitis/settings64.sh`;
  HLS entry point `Vitis/bin/vitis-run` (and `Vitis/scripts/vitis_hls`); no separate
  `vitis_hls` binary under `Vitis/bin` in 2026.1.
- Python `.venv`: torch 2.16.0+cpu, snntorch 1.0.0, numpy 2.5.5, scipy 1.18.1,
  scikit-learn 1.10.0, pandas 3.1.2, matplotlib 3.11.2, pyserial 3.5; snnTorch Leaky
  smoke test passed.
- Board serial: `/dev/ttyUSB1` not present in the shell during Phase 0 (board not
  attached); to be confirmed at Phase 3 bring-up.
- Provenance: see `docs/provenance.md`.

## 8. Substep 1.3 verification results (2026-12-22)

- `ml/test_filters.py`: 20/20 pass (`ml/results/filters/tests.json`).
- `ml/check_fir_cmodel.py`: FIR Compiler v7.2 bit-accurate C model matches
  `ml/filters.py::fir_fixed` bit-exactly in all 7 tests (0 mismatches), including
  worst-case accumulator overflow/saturation and the warm-start preload scheme
  (`ml/results/filters/fir_cmodel_check.json`).
- `ml/eval_filters.py`: all train/val metrics regenerated (`ml/results/filters/`);
  IIR poles max abs 0.732794, bounded +/-1 LSB limit cycle and bounded full-scale
  stress; clean fixed-vs-float RMS error FIR 0.287 counts, IIR 0.580 counts.
- `ml/build_data.py` rebuilt `ml/norm_stats.json` for raw/fir/iir; `ml/test_data.py`
  10/10 pass and `ml/leakage_check.py` PASS (train-only stats for all conditions).


## 9. Substeps 1.4-1.8 verification results (protocol v1.1, 2026-12-24)

- Training data: protocol v1.1 includes `session_ruben` and `session_aitor`
  (300 kept clips, 1267 windows) in the train split only; validation = chris
  (2273 windows), test = igor (2745 windows), same as v1.0. Rebuilt artifacts
  and leakage checks pass (11/11 checks, no disjoint-split or normalization
  leakage).
- Validation-only selection: `ds_cnn` was selected per condition (seeds raw 1,
  FIR 1, IIR 0); the SNN uses the single fixed three-layer `snn_64` baseline
  retrained seed 0 for raw/FIR/IIR (`block=3`, `T=50`, `theta=0.05`, scale 128
  quantization). Fixed-point validation macro-F1: CNN raw/FIR/IIR
  0.8296 / 0.8652 / 0.8232; SNN raw/FIR/IIR 0.7195 / 0.7127 / 0.7055. The
  deployment filter was selected from validation only: FIR (mean fixed-point
  validation macro-F1 0.7890 vs IIR 0.7644; mean accuracy 0.8247 vs 0.7961).
- Frozen exports: `ml/weights/manifest.json` records six models and 18
  weight/sidecar/golden files with SHA-256 hashes; 50 stratified validation
  golden vectors per condition reproduce the exported fixed-point logits
  bit-exactly.
- Held-out test evaluation (evaluated once after validation-only freeze, igor,
  n = 2745): fixed-point macro-F1 CNN raw/FIR/IIR = 0.6093 / 0.5908 / 0.5979,
  SNN raw/FIR/IIR = 0.5182 / 0.5204 / 0.5294; details in `docs/04-cnn.md`
  section 7, `docs/05-snn.md` section 8 and `ml/results/models/final/`. Test
  metrics did not influence any selection decision. These held-out scores are
  lower than the earlier v1.0 dataset-only scores while validation scores are
  higher; this is reported as the measured effect of the protocol-v1.1 data
  and model changes.
- `ml/test_models.py`: 16/16 pass (`ml/results/models/tests.json`);
  `ml/test_data.py`: 10/10 pass; `ml/test_filters.py`: 20/20 pass;
  `ml/leakage_check.py`: PASS (all re-run after the freeze).

## 10. Phase 2 verification results (2026-12-24)

- Asset pipeline: `scripts/gen_hls_assets.py` regenerates 22 files (21 headers
  plus `manifest.json`) from 19 frozen Phase 1 sources; `scripts/test_hls_assets.py`
  passes all 7 checks (`results/hls/assets_test.json`, `pass: true`), including
  deterministic regeneration, manifest/source hashes, header smoke compile and
  the C++ fixed-point helper test.
- HLS verification: all 7 builds pass C-sim and quick C/RTL co-sim with zero
  numerical deviations and 100 % prediction agreement against the frozen
  fixed-point software references (`results/hls/verification.json`,
  `summary.md`, `docs/06` section 7). Full C-sim: 50/50 golden vectors per
  CNN/SNN condition (250/250 logits, 50/50 predictions; SNN also 30000/30000
  spike bits and 200/200 activity counters) and all 3780 IIR values; quick
  co-sim: 5 golden + 5 boundary + 2 back-to-back calls per inference condition
  and all IIR framing/reset/warm-start cases. Reset, framing, malformed
  short/long frames (IIR), boundary windows and back-to-back calls pass; AXI
  handshakes are exercised in RTL co-sim (explicit forced TREADY-low
  backpressure remains a Phase 3 integrated test).
- Implementation/timing at 100 MHz (`xc7z020clg400-1`, 27 % clock uncertainty),
  all standalone out-of-context results (`results/hls/resources.json`,
  `results/hls/summary.md`):
  - IIR filter (separate from inference): 2137 LUT, 3617 FF, 84 DSP, 0 BRAM;
    post-route 9.392 ns, WNS +0.608 ns, WHS +0.098 ns; valid co-sim latency
    16/30/32 cycles (typical 31 cycles); compile 6196 cycles worst-case bound
    due to malformed-frame drain.
  - CNN inference (raw/FIR/IIR): 4716-4812 LUT, 4185-4229 FF, 82 DSP, 32.5
    BRAM tiles; post-route 8.446-8.953 ns, WNS +1.047..+1.554 ns; measured
    195695 cycles (1956.95 us) per window.
  - SNN inference incl. PL encoder (raw/FIR/IIR): 2571-2574 LUT, 2745-2748 FF,
    1 DSP, 12 BRAM tiles; post-route 8.103-8.705 ns, WNS +1.295..+1.897 ns;
    measured 262685 cycles (2626.85 us) per window.
- Packaged IP catalogs: `hardware/hls/iir_filter/build_syn/iir_filter.zip`,
  `hardware/hls/cnn_accel/build_{raw,fir,iir}/cnn_accel_{raw,fir,iir}.zip`,
  `hardware/hls/snn_accel/build_{raw,fir,iir}/snn_accel_{raw,fir,iir}.zip`
  (component XML and generated drivers under each `hls/impl/ip/`).
- Phase 3 handoff: `docs/06-fpga-implementation.md` section 10 and
  `docs/12-phase2-plan.md` section 6 list wiring notes, actual-vs-planned
  interface differences (IIR `ap_none` reset/warm bits, SNN debug outputs) and
  open items. Those Phase 3 engineering items (Vivado BD, FIR Compiler
  standalone report, twelve integrated projects/firmware, board-level
  malformed/backpressure/boundary tests, end-to-end timing) were completed in
  Phase 3; the report and video remain Phase 5 work.

## 11. Phase 3 verification results (2026-12-24)

- PL simulation: all 10 integration testbenches pass (`results/sim/phase3_summary.{json,md}`),
  including FIR Compiler MIF qualification (55 taps, 37-cycle latency, WNS
  +5.914 ns, WHS +0.013 ns, 96 LUT / 196 FF / 0.5 BRAM / 1 DSP) and real
  dataset slices checked bit-exact against the fixed Python filter models.
- Host tests: `host/test_gesture_host.py` 7/7 pass (`host/results/tests.json`):
  UART framing/CRC parity, C/Python header parity, norm constants,
  192 preprocessing windows bit-exact, SNN encoder, codecs and client flows.
- Vivado projects: all 12 single-purpose projects pass
  (`results/vivado/phase3_vivado_summary.{json,md}`): unique address maps,
  non-overlapping ranges, fully routed, setup and hold met at 100 MHz
  (WNS +0.376..+1.706 ns, WHS +0.009..+0.028 ns), with bitstream, XSA,
  address-map, utilization, timing and DRC/power reports per project. The
  per-project routed LUT/FF/BRAM/DSP table is in `docs/06` section 11.3.
- Firmware: all 12 variant ELFs are built against their matching XSAs and
  pass verification (`results/vitis/phase3_vitis_summary.{json,md}`,
  `results/firmware/gesture_*.elf`).
- Board verification: 12/12 variants pass (`results/board/summary.{json,md}`,
  per-variant JSONs and logs under `results/board/`), 8 or 9 tests each.
  Every variant runs the 50 frozen golden vectors and 5 boundary vectors
  through the actual core, back-to-back/guard-word checks and command gating.
  Replay builds pass 400-sample mailbox replay (11 windows, bit-exact q and
  core results vs direct), repeatable replay, ring wrap (1200 samples) and,
  for filtered builds, warm/cold/reset parity on 300 real samples bit-exact
  against `ml/filters.py` plus IIR short/long malformed-frame recovery. All
  six live builds pass an 11 s acquisition (1138 samples at 103.5 Hz, 40
  windows, 35 retained windows q-verified, idle 40/40 on the still board,
  reconciled counts and last-window software/direct parity), forced
  source/filter-output stall with sequence gaps and bit-exact accepted
  filtered stream, overwrite retention (1088 samples, wrap=1), and filtered
  live warm/cold parity (258/258 samples). Median live window latency on
  board is 2.94 ms (CNN) / 3.60 ms (SNN), of which core execution is 1.96 ms
  (CNN) / 2.63 ms (SNN).
- The repeated Phase 4 measurement campaign is complete and reported in
  `docs/09-verification-and-results.md` (summarized in section 12 below).
  Active gesture, incomplete-gesture and unknown-gesture trials were not
  performed (see `docs/09` section 9).

## 12. Phase 4 results summary (2026-12-26)

Full tables, per-class metrics, confusion matrices, limitations and
reproduction commands are in `docs/09-verification-and-results.md`; the
contract is `docs/14-phase4-plan.md` and the raw evidence is under
`results/phase4/` (`phase4_summary.json`, 171/171 evidence files validated).
Key results (CNN / SNN):

- Exact-window board accuracy on the 2745 frozen protocol v1.1 test windows
  (`DIRECT_INFER`, six replay builds): raw 0.6175 / 0.5577, FIR 0.6098 /
  0.5628, IIR 0.6175 / 0.5723. All 2745/2745 predictions and logits agree
  with the frozen fixed-point software reference; repeats 3/3 and shuffled
  200/200 agree. IIR outperforms FIR on the test split for both models
  although FIR was selected on validation only (`docs/03` section 9).
- Whole-recording board replay (472 test recordings, 133,335 samples, 2758
  emitted windows per configuration): counters reconciled, q and result
  parity 2758/2758, zero mismatches; the 1124 emitted windows that coincide
  with protocol windows form a supplementary labelled subset.
- Stage timings: direct core path median 2.48 ms (CNN) / 3.17 ms (SNN), of
  which core execution 1.96 ms / 2.63 ms; replay 2.94 ms / 3.62 ms; still-board
  live (pooled rate+capture) 2.93-2.94 ms / 3.59-3.62 ms per window.
- Still-board live: 36/36 runs valid (30 s, 119 windows, 103.5 Hz sampling),
  idle dominant in every run and capture parity exact.
- Accounting: 78/78 scenario records pass across source stall, filter stall,
  unread overwrite/retention, replay backpressure, active-reader ring wrap
  and malformed IIR framing injection.
- Resources/power: all 12 variants meet timing (lowest WNS 0.376 ns, lowest
  WHS 0.009 ns); total power estimates 1.508-1.891 W (Vivado routed
  vectorless estimates, Low confidence for live builds and Medium for replay
  builds); energy was not measured.
