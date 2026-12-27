# 15 - Phase 5 Report Checklist: 5-page Report vs MiniProject.pdf

Status: Phase 5 working checklist (updated 2026-12-27). Report deadline: DigitalExam
**23:59 30/12/2026**, report **<= 5 pages PDF**.

This document lists everything the final report must contain, derived from
`MiniProject.pdf` and from the work performed in Phases 0-5. Every item and
sub-item carries:

- a **rank 1-5** (relevance directly correlated with `MiniProject.pdf`, see
  the scale below);
- the **PDF anchor** it comes from;
- **links to the relevant documentation** in `docs/` (and the section inside
  it);
- an **evidence status** (`ok`, `synthesis`, `gap`, `n/a`).

It supersedes the Phase 2 persistent checklist in
[`docs/12-phase2-plan.md` §2.3](12-phase2-plan.md) as the working report
checklist; that checklist keeps the historical Phase 2 view and the
submission constraints.

## Ranking scale

| Rank | Meaning | Where it goes in the report |
|---|---|---|
| **5** | Explicitly required by `MiniProject.pdf` for the report (task imperative or "Document the outcome" requirement); its absence visibly fails a stated requirement. | Main text, figure or table; must be in the <= 5-page PDF. |
| **4** | Explicitly named by `MiniProject.pdf` as a detail/parameter to document, justify, state or report inside a larger requirement. | Compact: one table row, one sentence, or part of a figure/table. |
| **3** | Supporting material the PDF requests for submission (code, scripts, logs, traces, reproduction), or evidence needed to make a rank 4-5 claim defensible. | One line/pointer in the report; full detail in the repository and `docs/`. |
| **2** | Our own extension, not requested by the PDF (extra validation, own recordings, replay parity supplement, demo UI). | Optional footnote/sentence if space allows; full detail in `docs/`. |
| **1** | Optional, background, or out of scope (EE-only PCB task, optional DFX bonus, report boilerplate). | Omit or one-line scope note. |

## PDF anchors

| Anchor | Location in `MiniProject.pdf` |
|---|---|
| `Obj` | Objective |
| `Desc` | Project description |
| `Concept` | "The concept of the project" (block diagram requirements) |
| `T1`-`T7` | Tasks 1-7 |
| `D1`-`D5` | Bullets 1-5 of "Document the outcome" |
| `Sup` | "Support the report with selected code excerpts, simulation traces, and screenshots..." |
| `Deliv` | Final deliverables: video, <= 5-page report, video link, code link, DigitalExam |
| `EE` | Additional requirement - Electrical Engineering students only (PCB task) |
| `DFX` | Bonus task (optional) - Dynamic Function eXchange |

## Evidence status tags

| Tag | Meaning |
|---|---|
| `ev: ok` | Evidence exists in the repository and is documented; ready to cite/summarise in the report. |
| `ev: synthesis` | Evidence exists, but a synthesis (a document or report paragraph that does not exist yet) is needed in Phase 5. |
| `ev: gap` | Required by the PDF, but the evidence is **not yet produced**; must be produced in Phase 5 or explicitly stated as not measured. |
| `ev: n/a` | Not an evidence item (report constraint/boilerplate) or explicitly out of scope. |

The checkbox `[ ]` tracks placement in the final report, not repository
evidence.

## Open gaps and Phase 5 actions (rank 5 first)

| ID | Missing item | Rank | PDF anchor | Status / action                                                                                                                                                                                                                                                                                                                                                                                                |
|---|---|---|---|---|
| 5.4.2 | SNN trade-off investigation (encoding threshold or time steps vs accuracy and inference cost) | 5 | `T4`: "Measure spike activity and investigate at least one trade-off..." | **Resolved (2026-12-27)**: validation-only inference-only encoding-threshold sweep (`theta_i` in `[4,8,12,16,19,24,32,48,64,96,128]`, 11 values x raw/FIR/IIR) on frozen `snn_64` weights, block=3/T=50 unchanged; exact baseline reproduction at `theta_i=19`; accuracy, activity, event ops and latency reported in `docs/05` §12.2; evidence `scripts/phase5_snn_tradeoff.py` and `results/phase5/snn_tradeoff/{snn_tradeoff.json,snn_tradeoff.csv,snn_tradeoff.png}`. No retraining, test split not loaded, no recalibration deployed. |
| 7.2.1 | Active-gesture live recognition with both models using the selected filter (FIR) | 5 | `T6`: "demonstrate live recognition with both models using your selected filter"; `Deliv` (video) | **Not yet performed**: Phase 4 live evidence is still-board only (`docs/09` §9). Phase 5 action: program `gesture_cnn_fir_live` and `gesture_snn_fir_live`, run active gestures with `host/live_demo.py` (or `host/gesture_client.py`), capture logs/screenshots, and film for the video.                                                                                                                      |
| 8.4.1 | CNN vs SNN comparison document and conclusion | 5 | `D5` + `T7` | Evidence ready in `docs/09` §4, §6, §8; `docs/10-cnn-vs-snn-comparison.md` (planned) does not exist yet. Write it, then condense into the report.                                                                                                                                                                                                                                                              |
| 0.2 / 10.10.1 | 15-minute video recorded, uploaded and linked in the report | 5 | `Deliv` | Video does not exist yet; see video content items 10.10.                                                                                                                                                                                                                                                                                                                                                       |
| 0.3 | Link to the developed code | 5 | `Deliv`: "submit a link to your developed code" | Repository is not a git checkout; decide submission method (DigitalExam upload/archive or a hosted link) and put the link in the report.                                                                                                                                                                                                                                                                       |
| 7.2.3 | Screenshots from board-level tests | 4 | `Sup` | No screenshots captured yet (terminal logs exist in `results/`). Capture live UI, UART log/terminal, and board output in Phase 5.                                                                                                                                                                                                                                                                              |
| 10.2 | Simulation traces as report figures | 4 | `Sup` | Simulation logs and verification tables exist (`results/hls/`, `results/sim/`, `docs/06` §7, §11.4); waveform screenshots/figures not captured. Cite logs/tables or capture one trace figure.                                                                                                                                                                                                                  |

Not a gap, but must be written as limitations: incomplete and unknown gestures
and speed/orientation robustness were **not measured** (PDF only requires they
be discussed; see 7.5.2, 7.5.3, 8.3.3, 9.6). Power is a labelled tool estimate
and energy was not measured (8.2.11).

---

## 0. Report framing, scope and submission

- [ ] **0.1 Report format and deadline** - rank **5** - `ev: n/a` - PDF `Deliv`: "no more than 5 pages in PDF format", DigitalExam, 23:59 30/12/2026 - docs: [12 §2.3](12-phase2-plan.md)
- [ ] **0.2 Video link included in the report** - rank **5** - `ev: gap` - PDF `Deliv`: "Include the 15-minute video link in your report" - docs: [08 §6.1](08-build-and-run.md), [12 §2.3](12-phase2-plan.md)
- [ ] **0.3 Code link included in the report / submission** - rank **5** - `ev: gap` - PDF `Deliv`: "submit a link to your developed code" - docs: [00 §4](00-overview.md), [README](../README.md)
- [ ] **0.4 Title block (title, authors, course, date)** - rank **1** - `ev: n/a` - docs: [00 §1](00-overview.md)
- [ ] **0.5 Scope note**: ZYNQ core system only; EE PCB task (EE students only) and DFX bonus (optional) not attempted - rank **1** - `ev: n/a` - PDF `EE`, `DFX` - docs: [README](../README.md), [12 §2.3](12-phase2-plan.md)
- [ ] **0.6 One-paragraph headline result** with the key numbers - rank **2** - `ev: ok` - docs: [09 §4.1](09-verification-and-results.md), [00 §12](00-overview.md)
- [ ] **0.7 Report follows the PDF task order (or maps to it)** - rank **2** - `ev: ok` - docs: [12 §2.1-2.3](12-phase2-plan.md), this checklist

## 1. System overview, block diagrams and platform facts

- [ ] **1.1 System block diagram** - rank **5** - `ev: ok` - PDF `Concept`: "A system block diagram in the report must identify the PS/PL boundary, interfaces, data formats, and timing points. Show both FIR and IIR alternatives, filter-state storage, and the filter's position before CNN window input and SNN spike encoding. Retain an unfiltered replay path for baseline evaluation."; `D3` - docs: [01 §2](01-system-architecture.md), [03 §1](03-fir-iir-filters.md), [06 §2](06-fpga-implementation.md)
  - [ ] **1.1.1** End-to-end chain shown: IMU acquisition -> filtering -> normalization -> window formation -> CNN window input OR spike encoding + SNN input -> PS/PL inference -> predicted gesture -> UART output - rank **5** - [01 §2.1-2.2](01-system-architecture.md), [07 §4](07-ps-software-and-uart.md)
  - [ ] **1.1.2** PS/PL boundary and hardware/software partition for both models; accelerated vs software operations identified - rank **5** - [01 §3](01-system-architecture.md), [06 §2](06-fpga-implementation.md)
  - [ ] **1.1.3** Interfaces shown: IMU SPI (5 MHz domain) -> async FIFO -> PL; AXI SmartConnect / AXI4; HLS AXI4-Lite control; model input BRAM; ring BRAMs; PS UART0 921600 8N1 - rank **4** - [01 §2, §4](01-system-architecture.md), [06 §4.1, §5.1, §6.1](06-fpga-implementation.md), [07 §2-3](07-ps-software-and-uart.md)
  - [ ] **1.1.4** Data formats at each boundary: int16 IMU counts, Q1.15 FIR / Q2.14 IIR, int16 ring slots, Q8.8 CNN / Q7 scale-128 SNN inputs, UART frames - rank **4** - [01 §5](01-system-architecture.md), [03 §5](03-fir-iir-filters.md), [04 §5](04-cnn.md), [05 §6](05-snn.md), [07 §3](07-ps-software-and-uart.md)
  - [ ] **1.1.5** Timing points marked on the diagram: eight firmware stages (`uart_rx`, `ring_read`, `win_prep`, `input_write`, `core_exec`, `result_read`, `uart_tx`, `total`), PL `t_us` timestamp, PL filter counters - rank **4** - [01 §6](01-system-architecture.md), [07 §5.1](07-ps-software-and-uart.md)
  - [ ] **1.1.6** Both FIR and IIR alternatives, filter-state storage, filter position before normalization/window formation/spike encoding, and the retained raw (unfiltered) replay path - rank **5** - [01 §1-2](01-system-architecture.md), [03 §1](03-fir-iir-filters.md), [06 §4](06-fpga-implementation.md)
- [ ] **1.2 Dataflow / control-flow diagram** - rank **5** - `ev: ok` - PDF `D3`: "using a system block diagram and a dataflow or control-flow diagram. Show how timing, buffering, PS-PL transfers, fixed-point computation, and UART messages work." - docs: [01 §2.2-2.3](01-system-architecture.md), [07 §3-4](07-ps-software-and-uart.md)
  - [ ] **1.2.1** Live path flow: poll -> FIFO -> (filter) -> ring0/ring1 writer -> PS window/preprocess -> HLS core -> result -> UART; buffering points and ring wrap - rank **4** - [01 §2.2, §5](01-system-architecture.md), [07 §4.1](07-ps-software-and-uart.md)
  - [ ] **1.2.2** Replay and direct-vector paths, and why there are 12 single-purpose systems (model/filter/source fixed per bitstream) - rank **4** - [01 §1, §2.3](01-system-architecture.md), [07 §4.2-4.3](07-ps-software-and-uart.md), [13 §1-2](13-phase3-plan.md)
  - [ ] **1.2.3** Fixed-point computation points, PS-PL transfers and UART message sequence (`START_LIVE`/`LIVE_PRED`/`LIVE_SUMMARY`, replay, `DIRECT_INFER`, CRC framing) - rank **4** - [06 §2-3](06-fpga-implementation.md), [07 §3-5](07-ps-software-and-uart.md)
- [ ] **1.3 Target platform and timing boundaries** - rank **4** - `ev: ok` - PDF `D5` - docs: [01 §1-2, §4](01-system-architecture.md), [06 §1](06-fpga-implementation.md), [09 §1](09-verification-and-results.md)
  - [ ] **1.3.1** Board PYNQ-Z2 (Zynq-7020, xc7z020clg400-1), PL 100 MHz FCLK0 (5 MHz SPI domain), PS Cortex-A9, batch size 1 - rank **4** - [01 §1-2](01-system-architecture.md), [06 §1, §8](06-fpga-implementation.md)
  - [ ] **1.3.2** Timing boundaries defined: what each stage includes, filter delay vs filter active time, rate vs capture runs kept separate - rank **4** - [01 §6](01-system-architecture.md), [07 §5.1](07-ps-software-and-uart.md), [09 §6](09-verification-and-results.md)

## 2. Task 1 - Gestures and dataset

- [ ] **2.1 Gesture definitions and acquisition setup** - rank **5** - `ev: ok` - PDF `T1` + `D1` - docs: [02 §1-2](02-dataset-and-protocol.md), [11 §5.3-5.4](11-recording-session-guide.md)
  - [ ] **2.1.1** Five classes: circle, idle, square, triangle, straight-line stroke; gesture execution, start/end procedure, idle rule - rank **5** - [02 §1, §6.1-6.2](02-dataset-and-protocol.md), [11 §5.3-5.4](11-recording-session-guide.md)
  - [ ] **2.1.2** Sensor placement and axes; channels used (all six: gx, gy, gz, ax, ay, az); units and scales (accel +/-4 g, 8192 counts/g; gyro +/-500 dps, 0.0175 dps/count) - rank **5** - [02 §1-2](02-dataset-and-protocol.md), [11 §2](11-recording-session-guide.md)
  - [ ] **2.1.3** Sampling rate (104 Hz nominal protocol constant, hardware-paced; ~102 Hz measured in converted dataset), sequence numbers/timestamps, recording duration, labels, class counts - rank **5** - [02 §2-3, §7.1](02-dataset-and-protocol.md), [01 §2.2](01-system-architecture.md)
  - [ ] **2.1.4** Recording/session counts and sources: converted dataset users + own recorded sessions `session_ruben` and `session_aitor` (150 clips each, 300 clips, 1267 windows, train only) - rank **4** - [02 §1, §3, §7.2-7.4](02-dataset-and-protocol.md), [11 §7-8](11-recording-session-guide.md)
- [ ] **2.2 Preprocessing and windowing** - rank **5** - `ev: ok` - PDF `T1` + `D1` - docs: [02 §6-7](02-dataset-and-protocol.md)
  - [ ] **2.2.1** Filtering before normalization, window formation and spike encoding; causal per-recording filtering - rank **5** - [02 §7.2](02-dataset-and-protocol.md), [03 §1](03-fir-iir-filters.md)
  - [ ] **2.2.2** Idle label-quality rule and gesture active-interval/quiet-tail rule - rank **4** - [02 §6.1-6.2](02-dataset-and-protocol.md)
  - [ ] **2.2.3** Window length 150 samples (1.442 s), hop 25 samples (0.240 s, 83.3 % overlap); statistics-driven justification - rank **5** - [02 §6.3, §7.1](02-dataset-and-protocol.md)
  - [ ] **2.2.4** Normalization per channel and condition from train-only statistics; mirror padding; train-only SO(3) rotation augmentation - rank **4** - [02 §6.4-6.5, §7.2](02-dataset-and-protocol.md), [04 §2](04-cnn.md), [05 §2](05-snn.md)
- [ ] **2.3 Splits, leakage and generalization scope** - rank **5** - `ev: ok` - PDF `T1` + `D1` + `D4` - docs: [02 §6.6, §7.4, §8](02-dataset-and-protocol.md)
  - [ ] **2.3.1** Recording-level split made before overlapping windows; train [john, blanka, aitor, ruben + recorded train_pool], val [chris], test [igor]; each recording in exactly one split; normalization fit on train only - rank **5** - [02 §6.6, §7.1-7.2](02-dataset-and-protocol.md)
  - [ ] **2.3.2** Leakage checks and unit tests (`ml/leakage_check.py`, `ml/test_data.py`) - rank **5** - [02 §8](02-dataset-and-protocol.md)
  - [ ] **2.3.3** Window counts per split/class: train 4654, val 2273, test 2745 (circle 557, idle 626, square 749, stroke 217, triangle 596) - rank **4** - [02 §7.2](02-dataset-and-protocol.md)
  - [ ] **2.3.4** Users/sessions actually tested: held-out user `igor`; own sessions train-only; conclusions restricted to users/sessions tested - rank **4** - [02 §7.4](02-dataset-and-protocol.md), [09 §9](09-verification-and-results.md)
  - [ ] **2.3.5** Validation-to-test gap explained (held-out user gestures slower; recorded sessions and new architecture/quantization changed distribution) - rank **4** - [02 §7.4](02-dataset-and-protocol.md), [04 §7](04-cnn.md), [05 §8](05-snn.md)
- [ ] **2.4 Own recording tooling and sessions (extension)** - rank **2** - `ev: ok` - docs: [11](11-recording-session-guide.md), [02 §7](02-dataset-and-protocol.md)

## 3. Task 2 - FIR and IIR filters

- [ ] **3.1 Design specification** - rank **5** - `ev: ok` - PDF `T2` + `D2` - docs: [03 §2-4](03-fir-iir-filters.md)
  - [ ] **3.1.1** Sampling frequency fs = 104 Hz nominal and its justification - rank **4** - [03 §2.4, §11](03-fir-iir-filters.md)
  - [ ] **3.1.2** Filter type, cutoff frequencies, order and passband/stopband specification derived from train/val spectra only: FIR 55-tap Kaiser linear-phase low-pass (cutoff 17.5 Hz), IIR 4th-order Butterworth (2 biquads, cutoff 15 Hz), fp 15 Hz / fst 20 Hz, ripple <= 0.1 dB, >= 45 dB over [20, 52] Hz - rank **5** - [03 §2.1-2.4, §3.1, §4.1](03-fir-iir-filters.md)
  - [ ] **3.1.3** Coefficients (floating and quantized): FIR 55 Q1.15 taps with exact unity DC gain; IIR two Q2.14 SOS sections - rank **5** - [03 §3.1, §4.1](03-fir-iir-filters.md)
  - [ ] **3.1.4** Candidate comparisons behind the chosen cutoff/order/window - rank **3** - [03 §3.2, §4.2](03-fir-iir-filters.md)
- [ ] **3.2 Responses, traces and signal metrics** - rank **5** - `ev: ok` - PDF `T2` + `D2` - docs: [03 §7](03-fir-iir-filters.md)
  - [ ] **3.2.1** Frequency responses of FIR and IIR (figures `filter_response.png`, `spectrum_and_filters.png`) - rank **5** - [03 §7](03-fir-iir-filters.md)
  - [ ] **3.2.2** Raw/FIR/IIR time traces from identical recordings (figure `traces_raw_fir_iir.png`) - rank **5** - [03 §7.1-7.3](03-fir-iir-filters.md)
  - [ ] **3.2.3** Quantified noise attenuation over the justified stopband [20, 52] Hz without assuming a noise-free reference (PSD method; figure `noise_attenuation_psd.png`) - rank **5** - [03 §7.1](03-fir-iir-filters.md)
  - [ ] **3.2.4** Distortion: sinusoid probes, passband ripple/droop, fixed-point fidelity - rank **4** - [03 §7.2, §8.1](03-fir-iir-filters.md)
  - [ ] **3.2.5** Delay: FIR 27 samples (259.6 ms) constant; IIR 2.68-4.80 samples (25.8-46.2 ms), measured on real recordings (figure `traces_delay_zoom.png`) - rank **5** - [03 §7.3, §9](03-fir-iir-filters.md)
- [ ] **3.3 Numerical formats and fixed-point verification** - rank **5** - `ev: ok` - PDF `T2` + `D2` + `T5` - docs: [03 §5, §6.6, §8](03-fir-iir-filters.md)
  - [ ] **3.3.1** Fixed-point formats: FIR Q1.15 coefficients / 32-bit accumulator / round-half-even `>>15` / int16 clamp; IIR Q2.14 coefficients with 32-bit state and accumulator per section - rank **5** - [03 §5.1-5.2](03-fir-iir-filters.md)
  - [ ] **3.3.2** Fixed-point vs float reference verification: coefficient quantization error, accumulator range/occupancy, saturation/overflow counts (figure `fixed_vs_float_error.png`) - rank **5** - [03 §8.1-8.3](03-fir-iir-filters.md)
  - [ ] **3.3.3** FIR Compiler v7.2 C-model bit-exact check including warm preload - rank **4** - [03 §5.4](03-fir-iir-filters.md)
  - [ ] **3.3.4** IIR stability check after quantization (pole magnitudes, fixed vs float; figure `transient_and_stability.png`) - rank **5** - [03 §6.6](03-fir-iir-filters.md)
- [ ] **3.4 State initialization, transients and causality** - rank **5** - `ev: ok` - PDF `T2` - docs: [03 §1, §6](03-fir-iir-filters.md)
  - [ ] **3.4.1** State initialization / warm start definition and measured effect, cold-state impulse/step reference - rank **4** - [03 §6.1-6.5](03-fir-iir-filters.md)
  - [ ] **3.4.2** No filter state carried across unrelated recordings; causal filtering consistent in training, test and deployment - rank **5** - [03 §1, §6.2](03-fir-iir-filters.md), [02 §7.2](02-dataset-and-protocol.md), [09 §5](09-verification-and-results.md)
- [ ] **3.5 Implementation cost, execution time and PL filter resources** - rank **5** - `ev: ok` - PDF `T2` + `T5` + `D2` - docs: [03 §9](03-fir-iir-filters.md), [06 §4, §8.1, §11.2](06-fpga-implementation.md), [09 §6, §8](09-verification-and-results.md)
  - [ ] **3.5.1** Computational/memory cost: multiplies and adds per sample, coefficient and state storage, group delay - rank **4** - [03 §9](03-fir-iir-filters.md)
  - [ ] **3.5.2** Execution time: PL filter busy cycles/us per sample and per window (FIR 1.8592 us/sample, 48.496 us/window; IIR 0.3400 us/sample, 8.869 us/window; last latency 182 / 33 cycles) - rank **4** - [09 §6.3](09-verification-and-results.md), [06 §11.2](06-fpga-implementation.md)
  - [ ] **3.5.3** PL filter resource use and timing reported separately from inference: FIR Compiler standalone qualification (LUT 96, FF 196, BRAM 0.5, DSP 1, latency 37 cycles, WNS 5.914 ns at 100 MHz); IIR HLS IP (LUT 2137, FF 3617, DSP 84, BRAM 0, WNS 0.608 ns); integrated filtered-minus-raw deltas labelled "filter + wider datapath, not filter alone" - rank **5** - [06 §8.1, §11.2](06-fpga-implementation.md), [09 §8.1-8.3](09-verification-and-results.md)
  - [ ] **3.5.4** Both FIR and IIR paths verified in the PS/PL partition: coefficients, state updates, fixed-point behaviour, IIR stability and malformed-frame handling (IIR framing injection, filter stall, overwrite/recovery records) - rank **4** - [06 §4.1-4.3](06-fpga-implementation.md), [09 §7](09-verification-and-results.md)
- [ ] **3.6 Deployment filter selection** - rank **5** - `ev: ok` - PDF `T2` ("Select a deployment filter based on recognition quality, delay, and cost") + `T6` + `D2` - docs: [03 §9, §11](03-fir-iir-filters.md), [09 §4.3, §9](09-verification-and-results.md)
  - [ ] **3.6.1** Selection rule and validation-only result: FIR selected (fixed-point validation mean macro-F1 0.7890 vs 0.7644; mean accuracy 0.8247 vs 0.7961; delay/cost tie-breakers not needed) - rank **5** - [03 §9](03-fir-iir-filters.md)
  - [ ] **3.6.2** Honest report of the test-set reversal (IIR higher on frozen test for both models) without changing the validation-only selection - rank **4** - [09 §4.3, §9](09-verification-and-results.md), [04 §7](04-cnn.md), [05 §8](05-snn.md)
  - [ ] **3.6.3** Filtering effect on recognition quality, delay and cost for both models (raw vs FIR vs IIR) - rank **5** - [09 §4.1-4.2, §6](09-verification-and-results.md), [04 §6-7](04-cnn.md), [05 §7-8](05-snn.md)

## 4. Task 3 - CNN baseline

- [ ] **4.1 Architecture** - rank **5** - `ev: ok` - PDF `T3` + `D1` - docs: [04 §3](04-cnn.md)
  - [ ] **4.1.1** Input dimensions 6 channels x 150 samples (Q8.8 int16) - rank **4** - [04 §3, §5](04-cnn.md), [01 §5.2](01-system-architecture.md)
  - [ ] **4.1.2** Layers, activations, pooling/downsampling, classifier: Conv1d(6->64, k3)+BN+ReLU+MaxPool(2); depthwise Conv1d(64, k3); pointwise Conv1d(64->32, k1); AvgPool1d(15) -> 5 temporal bins; global max pool; Linear(32->5) - rank **5** - [04 §3](04-cnn.md)
  - [ ] **4.1.3** Architecture justification against FPGA resources: 3,717 deployed parameters (3,877 trainable incl. BN), 340,960 MACs/window, max activation 9,600 elements, 4.0x fewer MACs than v1.0 baseline - rank **4** - [04 §3.1-3.2](04-cnn.md), [06 §5](06-fpga-implementation.md)
- [ ] **4.2 Training protocol** - rank **5** - `ev: ok` - PDF `T3` + `D1` - docs: [04 §4, §6](04-cnn.md)
  - [ ] **4.2.1** Loss (class-weighted cross-entropy), optimizer (AdamW, lr 1e-2, wd 0.01, cosine to 2 %, 80 epochs, batch 64, clip 5), validation-based model selection (macro-F1, patience 15), seeds 0-2 - rank **5** - [04 §4](04-cnn.md)
  - [ ] **4.2.2** Overfitting controls and no test leakage (weight decay, cosine schedule, early stopping, train-only augmentation, test loaded only at freeze) - rank **4** - [04 §2, §4](04-cnn.md)
  - [ ] **4.2.3** Comparable raw/FIR/IIR training protocol and matching preprocessing - rank **4** - [04 §2, §4, §6.2](04-cnn.md)
- [ ] **4.3 Quantization and software reference** - rank **5** - `ev: ok` - PDF `T3` + `D1` - docs: [04 §5, §8](04-cnn.md)
  - [ ] **4.3.1** Quantization/fixed-point format and its effect on recognition: folded BN, Q8.8 data/weights, Q12.12 24-bit accumulators, round-half-even, exact integer pooling; quant gap <= ~0.002 macro-F1, float/fixed agreement >= 0.993 on test - rank **5** - [04 §5, §6.2, §7](04-cnn.md), [09 §3](09-verification-and-results.md)
  - [ ] **4.3.2** Bit-exact fixed-point software reference established before hardware optimization; golden vectors / Phase 2 contract - rank **4** - [04 §8](04-cnn.md), [06 §5.4](06-fpga-implementation.md)
- [ ] **4.4 Results and filtering effect** - rank **5** - `ev: ok` - PDF `T3` + `D1` + `D4` - docs: [04 §6-7](04-cnn.md), [09 §4](09-verification-and-results.md)
  - [ ] **4.4.1** Validation-only search and comparison across raw/FIR/IIR - rank **3** - [04 §6.1-6.2](04-cnn.md)
  - [ ] **4.4.2** Held-out fixed-point test results per condition with per-class precision/recall and confusion matrices (CNN raw 0.6175, FIR 0.6098, IIR 0.6175 accuracy; macro-F1 0.6093/0.5908/0.5979) - rank **5** - [04 §7](04-cnn.md), [09 §4.2](09-verification-and-results.md)
  - [ ] **4.4.3** Filtering effect on CNN accuracy and latency - rank **4** - [04 §7](04-cnn.md), [09 §4, §6](09-verification-and-results.md)

## 5. Task 4 - SNN baseline

- [ ] **5.1 Spike encoding** - rank **5** - `ev: ok` - PDF `T4` + `D1` - docs: [05 §3](05-snn.md)
  - [ ] **5.1.1** Signed delta-threshold encoder: Q7 scale-128 input, 3-sample block sums, signed block differences, threshold theta = 0.05 (theta_i = 19), 6 positive + 6 negative channels (positive/negative values represented), T = 50 steps - rank **5** - [05 §3](05-snn.md)
  - [ ] **5.1.2** Explicit disclosure and justification that the encoder is project-specific (not Lecture 8 / teacher example): block size, threshold, timestep count, effect on event sparsity/latency/hardware cost, first block `d[0]=S[0]`, frozen across raw/FIR/IIR - rank **5** - [05 §3, §12.1](05-snn.md)
- [ ] **5.2 Neuron model and readout** - rank **5** - `ev: ok` - PDF `T4` + `D1` - docs: [05 §4](05-snn.md)
  - [ ] **5.2.1** Three-layer FC+LIF (12->64->64->5); membrane update `v_k = beta*v_{k-1} + I_k`, threshold, subtract reset; beta 0.90 / threshold 0.30 hidden, beta_out 1.0 / threshold 1.0 output; zero initial membrane; T = 50; logits = output spike counts over 50 steps - rank **5** - [05 §4](05-snn.md)
  - [ ] **5.2.2** Fixed-point representation (scale 128): int16 weights, int32 currents/membranes, floor `>>7`, thresholds q38/128, beta_q 115 - rank **4** - [05 §6](05-snn.md), [06 §6.3](06-fpga-implementation.md)
- [ ] **5.3 Training method** - rank **5** - `ev: ok` - PDF `T4` + `D1` - docs: [05 §5, §12.1](05-snn.md)
  - [ ] **5.3.1** Direct training: BPTT with snnTorch `atan(alpha=2.0)` surrogate only for training; class-weighted CE on spike-count logits; AdamW lr 3e-3, wd 0.01, cosine 2 %, 150 epochs, batch 64, clip 5, patience 40, seed 0; trained on fixed-point encoder output - rank **5** - [05 §5](05-snn.md)
  - [ ] **5.3.2** Taught vs project-specific choices disclosed (surrogate, loss, optimizer, reset strictness, readout, thresholds) - rank **3** - [05 §12.1](05-snn.md)
- [ ] **5.4 Spike activity, trade-off and recalibration** - rank **5** - `ev: ok` - PDF `T4`: "Measure spike activity and investigate at least one trade-off, such as encoding threshold or time steps versus accuracy and inference cost... Report effects on activity, accuracy, and latency; disclose encoding recalibration and select it using validation data only." - docs: [05 §7-8, §12, §12.2](05-snn.md)
  - [ ] **5.4.1** Spike activity measured and operation-count convention: input spike rate 0.251-0.288, hidden firing rates ~0.10-0.13, synaptic events/window 33,796-39,204 (test); dense ops 267,350 vs event ops 42,731-47,353 (validation) with the count convention defined - rank **5** - [05 §7, §8](05-snn.md)
  - [ ] **5.4.2** Trade-off investigation (encoding threshold or time steps vs accuracy and inference cost) - rank **5** - `ev: ok` - validation-only inference-only threshold sweep on frozen `snn_64` weights (`theta_i` 4-128, 11 values x raw/FIR/IIR, block=3/T=50 fixed): deployed `theta_i=19` is the validation macro-F1 best for all three conditions; raising `theta_i` cuts input spikes/synaptic events but degrades accuracy; dense cost constant, PL latency invariant (`T=50`; Phase 4 SNN `core_exec` median 2,628 us), event ops not measured energy; disclosed as post-freeze validation-only recalibration not deployed; see `docs/05` §12.2, `scripts/phase5_snn_tradeoff.py`, `results/phase5/snn_tradeoff/` - [05 §3, §5, §12.2](05-snn.md)
  - [ ] **5.4.3** Encoding recalibration disclosure: encoder/theta/T/block were frozen identically across raw/FIR/IIR; no per-condition recalibration was performed (the validation-only frozen-weight threshold sweep is disclosed in §12.2; no deployed recalibration) - rank **4** - [05 §3, §5, §12.1, §12.2](05-snn.md)
  - [ ] **5.4.4** Filtering effects on SNN activity, accuracy and latency - rank **4** - [05 §7-8](05-snn.md), [09 §4, §6](09-verification-and-results.md)
- [ ] **5.5 Results** - rank **5** - `ev: ok` - PDF `T4` + `D4` - docs: [05 §7-8](05-snn.md), [09 §4](09-verification-and-results.md)
  - [ ] **5.5.1** Held-out fixed-point test results per condition with per-class precision/recall and confusion matrices (SNN raw 0.5577, FIR 0.5628, IIR 0.5723 accuracy; macro-F1 0.5182/0.5204/0.5294) - rank **5** - [05 §8](05-snn.md), [09 §4.2](09-verification-and-results.md)
  - [ ] **5.5.2** Validation-to-test gap disclosed - rank **3** - [05 §8, §12](05-snn.md), [04 §7, §11](04-cnn.md)

## 6. Task 5 - FPGA implementation and verification

- [ ] **6.1 HLS components and design** - rank **5** - `ev: ok` - PDF `T5` + `D3` - docs: [06 §1, §4-6](06-fpga-implementation.md), [01 §1, §3](01-system-architecture.md)
  - [ ] **6.1.1** Components and build matrix: HLS `iir_filter`, `cnn_accel_{raw,fir,iir}`, `snn_accel_{raw,fir,iir}`, FIR Compiler 7.2 IP, PL integration RTL, 12 single-purpose Vivado projects - rank **5** - [06 §1, §11.1, §11.3](06-fpga-implementation.md), [01 §1](01-system-architecture.md)
  - [ ] **6.1.2** CNN accelerator: datapath, control, buffering, weight storage, numerical precision, PS-PL interface/register map - rank **5** - [06 §5.1-5.3](06-fpga-implementation.md)
  - [ ] **6.1.3** SNN accelerator: encoder + 50-step temporal loop, control, neuron-state storage, weight storage, precision, register map - rank **5** - [06 §6.1-6.3](06-fpga-implementation.md)
  - [ ] **6.1.4** IIR filter HLS IP (interface/framing, datapath/state/precision) and FIR Compiler configuration (55 taps, 6 channels, symmetric, 100 MHz) - rank **4** - [06 §4.1-4.2, §11.2](06-fpga-implementation.md), [03 §3.4](03-fir-iir-filters.md)
  - [ ] **6.1.5** Hardware/software partition: accelerated vs software operations identified (PS windowing/normalization/quantization/BRAM access/start/poll/result/UART; PL acquisition/filter/rings/inference) - rank **5** - [01 §3](01-system-architecture.md), [06 §2](06-fpga-implementation.md)
- [ ] **6.2 Hardware-vs-software verification** - rank **5** - `ev: ok` - PDF `T5` + `D3` - docs: [06 §5.4, §6.4, §7](06-fpga-implementation.md), [09 §4](09-verification-and-results.md)
  - [ ] **6.2.1** Identical-input verification in simulation: golden vectors (50 per model/condition) + IIR vectors; bit-exact CSIM and quick C/RTL COSIM, 0 deviations, 100 % prediction agreement, spike bits/activity counters match - rank **5** - [06 §4.3, §5.4, §6.4, §7.1-7.2](06-fpga-implementation.md)
  - [ ] **6.2.2** Board vs software reference: 2745/2745 predictions and logit vectors agree (max absolute logit difference 0), repeats 3/3, shuffled independent pass 200/200 - rank **5** - [09 §4.1-4.2](09-verification-and-results.md), [14 §2.1](14-phase4-plan.md)
- [ ] **6.3 Corner-case tests in simulation and on the board** - rank **5** - `ev: ok` - PDF `T5`: "Test reset, framing, applicable handshakes, buffer boundaries, and missing/malformed samples in simulation and on the board." - docs: [06 §4.3, §5.4, §6.4, §11.4](06-fpga-implementation.md), [09 §5, §7](09-verification-and-results.md)
  - [ ] **6.3.1** Simulation: IIR reset/framing/warm-start and short/long TLAST frames; AXI-Stream/m_axi/AXI4-Lite handshakes; CNN/SNN boundary windows, back-to-back calls, extreme values - rank **5** - [06 §4.3, §5.4, §6.4, §11.4](06-fpga-implementation.md)
  - [ ] **6.3.2** Board: accounting campaign 78/78 records - source stall/gap, filter stall, unread overwrite/1024-sample retention, ring wrap with active reader, replay backpressure, malformed IIR frame injection and recovery - rank **5** - [09 §7](09-verification-and-results.md), [14 §2.4](14-phase4-plan.md)
- [ ] **6.4 Synthesis/implementation results** - rank **5** - `ev: ok` - PDF `T5` + `D5` - docs: [06 §8, §11.3](06-fpga-implementation.md), [09 §8](09-verification-and-results.md)
  - [ ] **6.4.1** Per-IP implementation results: HLS IPs (IIR standalone LUT 2137/FF 3617/DSP 84/BRAM 0; CNN 4716-4812 LUT, 82 DSP; SNN 2571-2574 LUT, 1 DSP; Fmax/WNS/WHS) - rank **5** - [06 §8.1-8.5](06-fpga-implementation.md), [09 §8.4](09-verification-and-results.md)
  - [ ] **6.4.2** Twelve integrated variants: routed LUT/FF/BRAM/DSP, WNS/WHS at 100 MHz, all timing met (lowest WNS 0.376 ns on `gesture_cnn_iir_live`) - rank **5** - [06 §11.3](06-fpga-implementation.md), [09 §8.1](09-verification-and-results.md)
  - [ ] **6.4.3** PL filter resource use and timing reported separately from inference: FIR Compiler standalone qualification, IIR HLS IP, integrated filtered-minus-raw deltas labelled as filter + wider datapath - rank **5** - [06 §8.1, §11.2](06-fpga-implementation.md), [09 §8.1-8.3](09-verification-and-results.md)
- [ ] **6.5 Hardware build flow and reproduction** - rank **3** - `ev: ok` - docs: [08 §2](08-build-and-run.md), [06 §9, §11.1](06-fpga-implementation.md), [13](13-phase3-plan.md)

## 7. Task 6 - Integration, live demonstration and system behaviour

- [ ] **7.1 Integrated pipeline and segmentation** - rank **5** - `ev: ok` - PDF `T6` + `D3` - docs: [01 §1-3](01-system-architecture.md), [07 §4.1](07-ps-software-and-uart.md), [08 §6](08-build-and-run.md)
  - [ ] **7.1.1** Acquisition -> filtering -> normalization -> window formation -> inference -> UART output connected and demonstrated - rank **5** - [01 §2.2](01-system-architecture.md), [07 §4.1](07-ps-software-and-uart.md), [08 §6](08-build-and-run.md)
  - [ ] **7.1.2** Repeatable trigger / documented automatic segmentation: overlapping 150-sample windows advancing by 25 samples from the ring (one prediction per ~241.56 ms) - rank **5** - [02 §7.1](02-dataset-and-protocol.md), [07 §4.1](07-ps-software-and-uart.md), [08 §6.1](08-build-and-run.md)
  - [ ] **7.1.3** Output fields: model/filter identity (`VARIANT_ID`/project), predicted gesture, timestamp `t_us` and sequence/window index; UART frame format - rank **5** - [07 §3, §5](07-ps-software-and-uart.md), [01 §6](01-system-architecture.md)
  - [ ] **7.1.4** Raw/filtered traces shown and active filter logged: offline raw/FIR/IIR traces figure; demo UI header logs project/model/filter/sample rate - rank **4** - [03 §7](03-fir-iir-filters.md), [08 §6.1](08-build-and-run.md)
- [ ] **7.2 Live recognition demonstration** - rank **5** - `ev: gap` - PDF `T6`: "Test both filter alternatives and demonstrate live recognition with both models using your selected filter." + `Deliv` - docs: [08 §6-6.1](08-build-and-run.md), [09 §9](09-verification-and-results.md)
  - [ ] **7.2.1** Active-gesture live recognition with both models (CNN and SNN) using the selected filter (FIR) and UART output - rank **5** - `ev: gap` - active-gesture live trials not yet performed (Phase 4 live evidence is still-board only); Phase 5 action in "Open gaps" row 7.2.1 - [08 §6.1](08-build-and-run.md), [09 §9](09-verification-and-results.md)
  - [ ] **7.2.2** Both filter alternatives tested: still-board live rate/capture runs on all 6 live builds (36/36) and replay parity on all 6 replay builds (FIR and IIR paths) - rank **4** - [09 §5-6](09-verification-and-results.md)
  - [ ] **7.2.3** Board-test screenshots (live UI, UART log/terminal, board output) - rank **4** - `ev: gap` - not captured yet; see "Open gaps" row 7.2.3 - [08 §6.1](08-build-and-run.md), [09 §10](09-verification-and-results.md)
- [ ] **7.3 Stage timing and latency** - rank **5** - `ev: ok` - PDF `T6` + `D5` - docs: [09 §6](09-verification-and-results.md), [07 §5.1](07-ps-software-and-uart.md), [01 §6](01-system-architecture.md)
  - [ ] **7.3.1** Separate measurements of acquisition/windowing delay (`uart_rx`, `ring_read`, `win_prep`), filtering/preprocessing, transfers (`input_write`, `result_read`, `uart_tx`), inference (`core_exec`) and output overhead; eight-stage tables with run counts and variability - rank **5** - [09 §6.1-6.3](09-verification-and-results.md), [14 §2.3](14-phase4-plan.md)
  - [ ] **7.3.2** Signal delay and start-up transients: FIR 27-sample (259.6 ms) / IIR 25.8-46.2 ms group delay, warm start, first prediction ~1.45 s (150 samples), filter settle (43-46 FIR / 30-39 IIR samples in overwrite test) - rank **4** - [03 §6, §7.3](03-fir-iir-filters.md), [09 §6.1, §7](09-verification-and-results.md)
  - [ ] **7.3.3** End-to-end response time per window: direct total 2482-2483 us (CNN) / 3166-3167 us (SNN); replay total 2940-2941 / 3624-3625 us; live rate total 2925-2939 / 3593-3617 us; capture `uart_tx` 21,147 us - rank **4** - [09 §6](09-verification-and-results.md), [03 §9](03-fir-iir-filters.md)
- [ ] **7.4 Throughput and drop accounting** - rank **5** - `ev: ok` - PDF `T6`: "Report sustainable sampling and prediction rates and show that data are not silently dropped." - docs: [09 §5-7](09-verification-and-results.md), [07 §5](07-ps-software-and-uart.md)
  - [ ] **7.4.1** Sustainable sampling and prediction rates: 103.47 samples/s, 4.140 predictions/s (241.56 ms median period, 1.452 s first prediction), 119 windows / 3104 samples per 30 s run - rank **5** - [09 §6.1, §6.3](09-verification-and-results.md)
  - [ ] **7.4.2** No silent drops: summary counters reconciled (`n_samples_written = n_samples_read = src_count`, `n_missing = 0`, `n_gap_events = 0`, `n_windows_rejected = 0`, `src_drop_count = 0`), ring wrap expected after 1024 samples and not an error, sticky flags cleared - rank **5** - [07 §5](07-ps-software-and-uart.md), [09 §5-7](09-verification-and-results.md)
  - [ ] **7.4.3** Accounting campaign: stalls, overflow, unread overwrite/retention, ring wrap, backpressure, malformed IIR framing and recovery - rank **4** - [09 §7](09-verification-and-results.md), [14 §2.4](14-phase4-plan.md)
- [ ] **7.5 Idle, incomplete and unknown gestures** - rank **5** - `ev: ok` (discussion; measurements limited) - PDF `T6`: "Discuss idle false detections, incomplete gestures, and unknown gestures; do not assume unseen classes will be rejected automatically." - docs: [09 §4.3, §6, §9](09-verification-and-results.md), [04 §11](04-cnn.md), [05 §12](05-snn.md)
  - [ ] **7.5.1** Idle false detections: still-board live runs all predicted idle (119/119 windows per run, 0 non-idle exceptions; pooled idle fraction 1.0000); held-out idle precision/recall per model - rank **5** - [09 §4.2-4.3, §6](09-verification-and-results.md)
  - [ ] **7.5.2** Incomplete gestures: not measured - state explicitly and discuss expected behaviour (partial motion inside a window still produces a prediction; no reject output) - rank **4** - `ev: gap` (measurement); write as limitation - [09 §9](09-verification-and-results.md)
  - [ ] **7.5.3** Unknown gestures: not measured; the core has no reject output; do not claim automatic rejection - rank **5** - state explicitly in limitations - [09 §9](09-verification-and-results.md)
- [ ] **7.6 Live demo UI `host/live_demo.py` (extension)** - rank **2** - `ev: ok` - current inference in large text with confidence bars, history of the past 5 inferences stacked beside it, header/footer metadata, Stop/Esc - docs: [08 §6.1](08-build-and-run.md)

## 8. Task 7 - Fair CNN vs SNN comparison and conclusion

- [ ] **8.1 Fair six-configuration setup** - rank **5** - `ev: ok` - PDF `T7` + `D5` - docs: [02 §7](02-dataset-and-protocol.md), [03 §1](03-fir-iir-filters.md), [04 §2, §4](04-cnn.md), [05 §2, §5](05-snn.md), [09 §1](09-verification-and-results.md)
  - [ ] **8.1.1** Six configurations evaluated: CNN and SNN x raw/FIR/IIR on identical splits, labels, recordings and window durations (150 samples) - rank **5** - [02 §7.2](02-dataset-and-protocol.md), [09 §4.1](09-verification-and-results.md)
  - [ ] **8.1.2** Identical coefficients, state handling and channel preprocessing within each filter condition - rank **5** - [03 §1, §5](03-fir-iir-filters.md), [02 §7.2](02-dataset-and-protocol.md)
  - [ ] **8.1.3** Every test window included, including idle (2745 windows; 626 idle) - rank **5** - [02 §7.2](02-dataset-and-protocol.md), [09 §4](09-verification-and-results.md)
  - [ ] **8.1.4** Hyperparameters selected on validation data only; test evaluated once after freeze - rank **5** - [04 §4, §7](04-cnn.md), [05 §5, §8](05-snn.md), [03 §9](03-fir-iir-filters.md)
  - [ ] **8.1.5** Disclose differences in model size, precision, training effort and hardware; include model-specific encoding in end-to-end costs - rank **5** - [04 §3.2, §4](04-cnn.md), [05 §4-6](05-snn.md), [09 §6, §8](09-verification-and-results.md)
- [ ] **8.2 Side-by-side comparison table** - rank **5** - `ev: ok` - PDF `D5` - docs: [09 §4, §6, §8](09-verification-and-results.md), [04 §3.2](04-cnn.md), [05 §4](05-snn.md)
  - [ ] **8.2.1** Recognition metrics (accuracy, macro-F1, per-class, confusions) for all six configurations - rank **5** - [09 §4.1-4.2](09-verification-and-results.md), [04 §7](04-cnn.md), [05 §8](05-snn.md)
  - [ ] **8.2.2** Model parameters and storage: CNN 3,717 deployed params, 340,960 MACs/window; SNN 5,317 deployed params, 5,184 dense synapses, 259,200 dense MACs + 6,650 neuron updates; weight/state storage - rank **5** - [04 §3.2](04-cnn.md), [05 §4](05-snn.md), [06 §5.3, §6.3](06-fpga-implementation.md)
  - [ ] **8.2.3** Numerical precision: CNN Q8.8/Q12.12 vs SNN scale-128 int16/int32; quantization gaps and float/fixed agreement - rank **4** - [04 §5](04-cnn.md), [05 §6](05-snn.md), [09 §3](09-verification-and-results.md)
  - [ ] **8.2.4** Input-window duration: 150 samples = 1.442 s (both models) - rank **4** - [02 §7.1](02-dataset-and-protocol.md)
  - [ ] **8.2.5** Inference latency: `core_exec` CNN 1958 us vs SNN 2628 us; direct total 2482-2483 vs 3166-3167 us - rank **5** - [09 §6.1-6.2](09-verification-and-results.md)
  - [ ] **8.2.6** End-to-end response time: live rate total 2925-2939 us (CNN) vs 3593-3617 us (SNN), replay and capture totals, `uart_tx` overhead - rank **5** - [09 §6.2-6.3](09-verification-and-results.md)
  - [ ] **8.2.7** Prediction throughput and units: 4.140 predictions/s (241.56 ms period), 103.47 samples/s; distinguish sensor sampling rate (104 Hz pacing), prediction update rate and SNN simulation time steps (T = 50, block 3); video FPS is not the throughput measure - rank **5** - [09 §6.1, §6.3](09-verification-and-results.md), [01 §2.2](01-system-architecture.md), [05 §4](05-snn.md)
  - [ ] **8.2.8** FPGA utilization LUT/FF/BRAM/DSP for all variants (e.g. live: CNN raw 11081/11726/40.5/79 vs SNN raw 8812/10170/20/1; filtered variants) plus WNS/WHS and per-IP breakdown - rank **5** - [09 §8.1](09-verification-and-results.md), [06 §8, §11.3](06-fpga-implementation.md)
  - [ ] **8.2.9** Conditions stated: board PYNQ-Z2 (Zynq-7020), clock 100 MHz PL (5 MHz SPI domain), batch size 1, timing boundaries, whether transfer, filter and SNN encoding costs are included - rank **4** - [01 §1-2, §6](01-system-architecture.md), [06 §1](06-fpga-implementation.md), [09 §1, §6](09-verification-and-results.md)
  - [ ] **8.2.10** SNN spike counts/activity and operation-count convention: input spike rates, hidden firing rates, events/window, dense ops 267,350 vs event ops 42,731-47,353 (validation), test events 33,796-38,729 - rank **5** - [05 §7-8](05-snn.md)
  - [ ] **8.2.11** Power and energy: no power measurement hardware; Vivado routed vectorless estimates 1.508-1.891 W total (dynamic 1.370-1.736 W), Confidence Low (live) / Medium (replay), labelled as estimates; energy not measured; no energy-advantage claim from spikes or op counts - rank **5** - [09 §8, §9](09-verification-and-results.md), [14 §2.5](14-phase4-plan.md)
- [ ] **8.3 Analysis** - rank **5** - `ev: ok` - PDF `T7` + `D4`/`D5` - docs: [09 §3-4, §6, §8](09-verification-and-results.md)
  - [ ] **8.3.1** Software vs deployed results compared (float vs fixed preflight; board equals frozen fixed-point exactly) - rank **5** - [09 §3-4](09-verification-and-results.md)
  - [ ] **8.3.2** Gesture confusions analysed (square/triangle/stroke mixing; stroke weakest; idle near-perfect) - rank **4** - [09 §4.3](09-verification-and-results.md), [04 §7](04-cnn.md), [05 §8](05-snn.md)
  - [ ] **8.3.3** Errors under changes in drawing speed, sensor orientation and gesture execution: not measured; held-out user gestures slower; state which conditions/users were actually tested - rank **4** - `ev: gap` (measurement); write as limitation - [02 §7.4](02-dataset-and-protocol.md), [09 §9](09-verification-and-results.md), [04 §11](04-cnn.md), [05 §12](05-snn.md)
  - [ ] **8.3.4** Repeated timing measurements with run counts and variability: 2745 direct windows/config, 2758 replay windows/config, 3 x 30 s rate + 3 x 30 s capture runs/config; median/p5/p95/min/max/std - rank **4** - [09 §6](09-verification-and-results.md), [14 §3](14-phase4-plan.md)
  - [ ] **8.3.5** Separate filtering effects from model effects, including filter delay and cost (filtered-minus-raw deltas labelled filter + wider datapath; filter busy cycles; FIR vs IIR differences per model) - rank **5** - [09 §4, §6.3, §8.1-8.2](09-verification-and-results.md), [03 §9](03-fir-iir-filters.md)
- [ ] **8.4 Conclusion** - rank **5** - `ev: synthesis` - PDF `D5` ("Conclude which model is preferable for the tested setup and explain the accuracy-latency-resource trade-off and limitations.") + `T7` - docs: [09 §4.3, §6, §8, §9](09-verification-and-results.md), [04 §11](04-cnn.md), [05 §12](05-snn.md), [03 §9](03-fir-iir-filters.md); synthesis in `docs/10-cnn-vs-snn-comparison.md` (planned, not written yet)
  - [ ] **8.4.1** Preferred model for the tested setup with the accuracy-latency-resource trade-off stated from the measured results (evidence: CNN every config higher accuracy than every SNN config at more LUT/BRAM/DSP; CNN `core_exec` 1958 us vs SNN 2628 us) - rank **5** - `ev: synthesis` - [09 §4.1-4.3, §6.1, §8.1](09-verification-and-results.md)
  - [ ] **8.4.2** Limitations stated (active/incomplete/unknown gestures not measured; power estimate only, energy not measured; speed/orientation robustness not measured; FIR/IIR test reversal; replay overlap supplementary; validation-to-test gap) - rank **4** - [09 §9](09-verification-and-results.md), [14 §6](14-phase4-plan.md)
  - [ ] **8.4.3** Reflection on the approach and reasoning behind the chosen structures - rank **3** - PDF `Obj`: "Reflect on the approach and reasoning behind the chosen structures." - [00 §2](00-overview.md), [03 §2](03-fir-iir-filters.md), [04 §3.1](04-cnn.md), [05 §12.1](05-snn.md)

## 9. Cross-cutting test evidence and robustness ("Document the outcome" D4)

- [ ] **9.1 Simulation evidence** - rank **4** - `ev: ok` - PDF `D4`: "Document simulation, deterministic replay, and live tests." - Phase 2 HLS CSIM/COSIM (7 builds) and Phase 3 PL testbenches - docs: [06 §7, §11.4](06-fpga-implementation.md), [13 §5-6](13-phase3-plan.md)
- [ ] **9.2 Deterministic replay and whole-recording parity evidence** - rank **4** - `ev: ok` - 472 test recordings x 6 replay builds, 133,335 samples, 2758 emitted windows, q and result parity 2758/2758, counters reconciled, determinism repeats identical - docs: [09 §5](09-verification-and-results.md), [14 §2.2](14-phase4-plan.md)
- [ ] **9.3 Live tests evidence** - rank **4** - `ev: ok` - 36/36 still-board live runs (6 builds x 3 rate + 3 capture, 30 s each), idle dominance, capture parity and q verification - docs: [09 §6](09-verification-and-results.md)
- [ ] **9.4 Held-out test accuracy, per-class precision/recall and confusion matrix per model** - rank **5** - `ev: ok` - six configurations, 2745 windows each - docs: [09 §4.2](09-verification-and-results.md), [04 §7](04-cnn.md), [05 §8](05-snn.md)
- [ ] **9.5 Idle/no-gesture performance** - rank **5** - `ev: ok` - idle recall 1.0000 in five configs (SNN raw 0.9920), precision 0.9874-1.0000; still-board all idle - docs: [09 §4.2-4.3, §6](09-verification-and-results.md), [04 §7](04-cnn.md), [05 §8](05-snn.md)
- [ ] **9.6 Robustness tests kept separate; conditions and users actually tested stated** - rank **4** - `ev: ok` (requirements measured = none) - state that speed/orientation/incomplete/unknown conditions were not tested and conclusions are restricted to the tested users (train/val/test split; held-out user igor) - docs: [02 §7.4](02-dataset-and-protocol.md), [09 §9](09-verification-and-results.md), [04 §11](04-cnn.md), [05 §12](05-snn.md)
- [ ] **9.7 Validation-to-test generalization gap** - rank **3** - `ev: ok` - docs: [04 §7](04-cnn.md), [05 §8](05-snn.md), [02 §7.4](02-dataset-and-protocol.md)
- [ ] **9.8 Campaign validation and provenance** - rank **2** - `ev: ok` - 171/171 evidence files, 43/43 manifest hashes, 0 violations - docs: [09 §2, §11](09-verification-and-results.md), [14 §7](14-phase4-plan.md), [provenance](provenance.md)
- [ ] **9.9 Supplementary replay-overlap accuracy and q-route notes** - rank **2** - `ev: ok` - overlap subset 1124 windows (CNN 0.7367-0.7731; SNN 0.7002-0.7073, supplementary); q-route LSB differences <= 1 LSB in <= 10 of 2,470,500 values - docs: [09 §3, §5](09-verification-and-results.md), [14 §2.2](14-phase4-plan.md)

## 10. Supporting material, code, video and submission

- [ ] **10.1 Selected code excerpts in the report** - rank **4** - `ev: ok` - PDF `Sup` - docs: [04 §8-9](04-cnn.md), [05 §9-10](05-snn.md), [06 §5-6](06-fpga-implementation.md), [07 §3](07-ps-software-and-uart.md)
- [ ] **10.2 Simulation traces in the report** - rank **4** - `ev: gap` (logs/tables exist, waveform figures not captured) - PDF `Sup`: "simulation traces" - docs: [06 §7, §11.4](06-fpga-implementation.md), [13 §5-6](13-phase3-plan.md)
- [ ] **10.3 Board-test screenshots in the report** - rank **4** - `ev: gap` - PDF `Sup`: "screenshots from board-level tests" - docs: [08 §6.1](08-build-and-run.md), [09 §10](09-verification-and-results.md)
- [ ] **10.4 Source code submission**: both models, acquisition/preprocessing/spike encoding, training/evaluation configs, trained weights, hardware design and build instructions, scripts/logs - rank **3** - `ev: ok` (repository) - PDF `Sup` - docs: [README](../README.md), [04 §9](04-cnn.md), [05 §10](05-snn.md), [06 §9](06-fpga-implementation.md), [08 §2-3](08-build-and-run.md)
- [ ] **10.5 FIR/IIR design scripts, coefficients, software and deployed implementations, test vectors, numerical verification and comparison scripts** - rank **3** - `ev: ok` - PDF `Sup` - docs: [03 §10](03-fir-iir-filters.md), [06 §9, §11.2](06-fpga-implementation.md), [08 §2](08-build-and-run.md)
- [ ] **10.6 Dataset access/reproduction instructions (consent/data-sharing wording)** - rank **3** - `ev: ok` - PDF `Sup`: "Include the dataset or clear instructions for accessing and reproducing it, subject to applicable consent and data-sharing requirements." - docs: [02 §1, §9](02-dataset-and-protocol.md), [provenance](provenance.md), [README](../README.md)
- [ ] **10.7 Commands to reproduce the Phase 4 numbers** - rank **2** - `ev: ok` - docs: [09 §10](09-verification-and-results.md), [08 §8](08-build-and-run.md)
- [ ] **10.8 Provenance and hashes** - rank **2** - `ev: ok` - docs: [09 §11](09-verification-and-results.md), [provenance](provenance.md), [14 §7](14-phase4-plan.md)
- [ ] **10.9 15-minute video uploaded to YouTube/other media channel with the link in the report** - rank **5** - `ev: gap` - PDF `Deliv` - docs: [08 §6.1](08-build-and-run.md), [12 §2.3](12-phase2-plan.md)
  - [ ] **10.9.1** Sensor setup shown - rank **4** - [11 §2](11-recording-session-guide.md), [02 §1](02-dataset-and-protocol.md)
  - [ ] **10.9.2** Live gesture recognition with both models and UART output - rank **5** - `ev: gap` (see 7.2.1) - [08 §6-6.1](08-build-and-run.md)
  - [ ] **10.9.3** Concise comparison of the results - rank **4** - [09 §4, §6, §8](09-verification-and-results.md)
  - [ ] **10.9.4** FIR and IIR noise filtering demonstrated with raw-versus-filtered IMU traces - rank **4** - [03 §7](03-fir-iir-filters.md)
  - [ ] **10.9.5** Selected live filter (FIR) explained - rank **4** - [03 §9](03-fir-iir-filters.md)
  - [ ] **10.9.6** Effect of filtering on CNN/SNN outcomes, delay and resource use summarised - rank **4** - [09 §4, §6, §8](09-verification-and-results.md)
  - [ ] **10.9.7** EE PCB integrated-IMU filtering demonstration (EE students only) - rank **1** - `ev: n/a` (excluded) - PDF `EE`, `Deliv` - [README](../README.md)

---

## Suggested report skeleton (<= 5 pages; suggestion, not a PDF requirement)

Rank 5 items should be in the main text; rank 4 as compact table rows or
sentences; rank <= 3 normally as pointers to the repository documentation.

| Page | Section | Checklist IDs |
|---|---|---|
| 1 | Title, scope, headline result, system block diagram + PS/PL partition (Fig. 1) | 0.x, 1.1-1.3 |
| 1-2 | Dataset and protocol; FIR/IIR design, responses/traces (Fig. 2), cost table | 2.x, 3.1-3.6 |
| 2-3 | CNN architecture/training/quantization; SNN encoding/neuron/training/activity | 4.1-4.4, 5.1-5.5 |
| 3 | FPGA implementation, HW/SW verification, simulation/board tests, resources table | 6.1-6.5, 9.1 |
| 3-4 | Integration, live demonstration, stage timings, throughput/accounting, idle/incomplete/unknown | 7.1-7.6 |
| 4-5 | Side-by-side CNN/SNN table (results, resources, latency, throughput, energy note), analysis, conclusion, limitations | 8.1-8.4, 9.2-9.9 |
| 5 | References, video link, code link, supporting-material pointers | 0.1-0.3, 10.x |
