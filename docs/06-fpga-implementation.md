# 06 - FPGA Implementation: HLS IPs, Interfaces and Verification

Status: Phase 2 complete (2026-12-24): all seven HLS builds are implemented,
bit-exactly verified in C simulation and quick C/RTL co-simulation, placed and
routed individually at 100 MHz, and packaged as IP catalogs. Phase 3
integration added (2026-12-24): the twelve single-purpose Vivado projects,
integration RTL (live source, replay mailbox, filter wrappers, ring writer,
AXI control), FIR Compiler qualification, firmware and board verification;
see section 11 and `docs/01-system-architecture.md`,
`docs/07-ps-software-and-uart.md`, `docs/08-build-and-run.md`. The Phase 2 HLS
sources, IPs, register maps and fixed-point vectors remain unchanged.

This document is the Task-5 implementation and verification reference for the
three custom HLS IPs. Section 2 gives the PS/PL partition and identifies the
operations that remain in software. Sections 4-6 describe each IP's datapath,
control, buffering, weight storage, numerical precision, PS-PL interface and
verification. Section 7 summarizes verification against the frozen software
references, and section 8 reports synthesis/implementation results with the IIR
filter kept separate from CNN/SNN inference. The frozen plan and submission cue
checklist are in `docs/12-phase2-plan.md`; protocol-v1.1 models and fixed-point
rules are documented in `docs/03-fir-iir-filters.md`, `docs/04-cnn.md` and
`docs/05-snn.md`.

## 1. Scope, target and build matrix

- Device/part: `xc7z020clg400-1` (PYNQ-Z2 Zynq-7020).
- Clock target: 100 MHz (10 ns period), 27 % clock uncertainty.
- Tool flow: Vitis/Vivado 2026.1 HLS (`vitis-run --mode hls`, `v++ --mode
  hls`), source `$HOME/tools/xilinx-sdu/2026.1/Vitis/settings64.sh`.
- Package flow: `package.output.format=ip_catalog`,
  `package.output.syn=false`, so the block design in Phase 3 receives the IP
  catalog entry and can synthesize/implement it in context.
- Batch size: one 150 x 6 window (or one 6-beat sample frame for the IIR) per
  call. CNN and SNN are alternative single-window cores, not run concurrently.
- Weights are compile-time constants generated from the frozen protocol-v1.1
  manifest; there is no runtime weight loading and no DDR/DMA/IRQ use in the
  IPs.

| Build name | Component dir / config | Top function | Role |
|---|---|---|---|
| `iir_filter` | `hardware/hls/iir_filter/`, `hls_config.cfg` | `iir_filter` | 6-channel 4th-order Butterworth IIR, 2 biquads, AXI-Stream |
| `cnn_accel_raw` | `hardware/hls/cnn_accel/`, `hls_config_raw.cfg` | `cnn_accel_raw` | 1D DS-CNN inference with raw-condition weights |
| `cnn_accel_fir` | `hardware/hls/cnn_accel/`, `hls_config_fir.cfg` | `cnn_accel_fir` | 1D DS-CNN inference with FIR-condition weights |
| `cnn_accel_iir` | `hardware/hls/cnn_accel/`, `hls_config_iir.cfg` | `cnn_accel_iir` | 1D DS-CNN inference with IIR-condition weights |
| `snn_accel_raw` | `hardware/hls/snn_accel/`, `hls_config_raw.cfg` | `snn_accel_raw` | Spike encoder + 3-layer LIF SNN with raw-condition weights |
| `snn_accel_fir` | `hardware/hls/snn_accel/`, `hls_config_fir.cfg` | `snn_accel_fir` | Spike encoder + 3-layer LIF SNN with FIR-condition weights |
| `snn_accel_iir` | `hardware/hls/snn_accel/`, `hls_config_iir.cfg` | `snn_accel_iir` | Spike encoder + 3-layer LIF SNN with IIR-condition weights |

The CNN and SNN component directories contain one C++ implementation
(`cnn_accel.cpp` / `snn_accel.cpp` plus `*_body.inc`) and one testbench. The
condition is selected at compile time with `-DCNN_COND=0/1/2` or
`-DSNN_COND=0/1/2` and by including the corresponding generated weight header;
each condition is built into its own work directory (`build_raw`, `build_fir`,
`build_iir`). The IIR uses `build_csim` and `build_syn`. The FIR path remains the
Vivado FIR Compiler v7.2 IP (Phase 1 design and C-model check in `docs/03`); it
is instantiated in Phase 3 and is not one of these seven HLS builds.

## 2. PS/PL partition and accelerated vs software operations

The Phase 2 hardware covers acquisition-adjacent filtering and both inference
cores. Normalization, windowing, quantization and output handling stay in PS
software, and are accounted for in phase-3 end-to-end timing rather than hidden
in inference latency.

```
IMU (Pmod B SPI, PL VHDL, 5 MHz)
  -> raw ring BRAM ------------------------------------------.
  -> sample_streamer -> FIR Compiler IP -> FIR ring BRAM      |  (Phase 3 BD)
                     -> HLS iir_filter  -> IIR ring BRAM      |
                                                              v
PS bare-metal: read selected raw/FIR/IIR ring
  -> normalize (per-condition train stats)
  -> window 6 x 150, quantize to int16 (CNN Q8.8 / SNN Q7)
  -> write channel-major window into PL input buffer (m_axi)
  -> start one HLS call: cnn_accel_<cond> OR snn_accel_<cond>
  -> read logits/prediction/activity (s_axilite) -> UART0
```

| Stage | Implementation | Phase 2 / Phase 3 status |
|---|---|---|
| IMU acquisition | PL VHDL `spi_master`, `imu_controller`, `imu_data_writer` | Existing VHDL, integrated in Phase 3 |
| Raw ring buffer | PL BRAM | Phase 3 block design |
| FIR filtering | PL Vivado FIR Compiler v7.2 + `sample_streamer`/`filter_writer` | Phase 3 integration; Phase 1 bit-exact C-model check |
| IIR filtering | PL HLS `iir_filter` | Implemented and verified in Phase 2; wired in Phase 3 |
| Filter state/reset | IIR state in PL registers inside `iir_filter`; FIR state in FIR Compiler/streamer | Phase 2 IP; PS controls reset/warm-start at recording boundaries in Phase 3 |
| Ring read, filter selection | PS software | Phase 3 firmware; logs active condition/model |
| Normalization, windowing, trigger/segmentation | PS software | Phase 3 firmware |
| Input fixed-point quantization | PS software, round-half-even + saturation (CNN Q8.8, SNN Q7 scale 128) | Phase 3 firmware; included in preprocessing cost |
| CNN inference | PL HLS `cnn_accel_<condition>` | Implemented and verified in Phase 2 |
| SNN spike encoding and inference | PL HLS `snn_accel_<condition>` (encoder inside the PL core) | Implemented and verified in Phase 2 |
| Argmax prediction/readout | PL inside CNN/SNN cores; PS may re-check logits for logging | Implemented in Phase 2 |
| UART output, model/condition ID, timestamp, logging | PS software + PS UART0 | Phase 3 firmware |

Operations explicitly left in software: ring-buffer selection, float
normalization and int16 input quantization, window formation/trigger logic,
model/filter scheduling and all UART/command handling. Accelerated operations:
IIR arithmetic and warm start, all CNN layers/pooling/head/argmax, and SNN
spike encoding, LIF temporal loop and argmax. The IIR is reported separately
from CNN/SNN inference in section 8.

## 3. Shared fixed-point helpers and generated assets

All three cores use explicit integer arithmetic in `hardware/hls/common/fixed_point.h`
instead of implicit `ap_fixed` truncation, so hardware behavior matches the
Python integer references bit-for-bit:

- `fp_floor_rshift`: arithmetic/floor signed right shift.
- `fp_round_shift_even`: signed round-half-even divide by `2^shift`
  (IIR `>>14`, CNN `>>4`, SNN LIF `>>7`).
- `fp_div_round_even`: signed round-half-even division by a positive integer
  (CNN AvgPool `/15`).
- `fp_sat_i16`, `fp_sat_s24`, `fp_sat_i32`: saturation to int16, signed 24-bit
  and int32.
- `fp_q12_12_relu_to_q8_8`: CNN ReLU + requantization.

`scripts/gen_hls_assets.py` reads the frozen `ml/weights/manifest.json`,
model sidecars and `ml/coeffs/` and writes 22 files under
`hardware/hls/generated/` (21 C++ headers plus `manifest.json`):

- `iir_coeffs.h`: Q2.14 section coefficients and warm-start constants.
- `weights_cnn_{raw,fir,iir}.h`, `weights_snn_{raw,fir,iir}.h`: weights,
  biases and model constants in fixed array shapes matching `ml/cnn.py` and
  `ml/snn.py`.
- `tb_vectors_iir.h`: 6 IIR cases (impulse zero/warm start, step, constant
  warm start, real recording slice warm start, rail stress, restart boundary),
  3780 output values total.
- `tb_vectors_cnn_{raw,fir,iir}.h`, `tb_vectors_snn_{raw,fir,iir}.h`: 50
  golden windows per condition and expected logits/prediction, plus SNN
  expected 50 x 12 encoder spikes and 4 activity counters.
- `tb_boundary_cnn_*.h`, `tb_boundary_snn_*.h`: 5 boundary windows per
  condition: `all_zero`, `all_max`, `all_min`, `alternating_rails`,
  `edge_pattern`.
- `tb_fixed_point.h`: host-test vectors for the shared helpers.
- `manifest.json`: SHA-256 of the frozen source files and generated outputs.

`scripts/test_hls_assets.py` checks generator reproducibility against the
frozen sources, deterministic regeneration, manifest consistency, the 19
frozen source files, vector counts, header smoke compilation and the C++
fixed-point test. Final result: all 7 checks PASS
(`results/hls/assets_test.json`, `pass: true`); helpers were exercised on 803
shift, 152 floor-shift, 349 divide, 37 saturation and 24 ReLU/requant checks.
The generator imports `ml/` (torch), so it runs with the project virtualenv;
`scripts/build_hls.py` uses `.venv/bin/python` automatically when present.

## 4. IIR filter HLS IP (`iir_filter`)

### 4.1 Interface, framing and control

Top function (`hardware/hls/iir_filter/iir_filter.cpp`):

```cpp
void iir_filter(hls::stream<axis_t> &in_stream,
                hls::stream<axis_t> &out_stream,
                ap_uint<1> reset_arm,
                ap_uint<1> warm_start,
                ap_uint<1> &framing_error);
```

`axis_t` is `hls::axis<ap_int<16>, 0, 0, 0>`. Generated interfaces:

| Port | Interface | Meaning |
|---|---|---|
| `in_stream` | AXI-Stream slave, 16-bit TDATA | 6 beats per sample in axis order `[gx, gy, gz, ax, ay, az]`; TKEEP/TSTRB `0x3`; TLAST on beat 6 |
| `out_stream` | AXI-Stream master, 16-bit TDATA | 6 filtered beats per valid sample; TLAST on beat 6; TKEEP/TSTRB `0x3` |
| `reset_arm` | `ap_none` (1 bit, driven by PS/PL logic) | Active-high reset/arm: clears all per-channel state and the started flag, latches `warm_start`; the current/next valid sample becomes the first sample after reset |
| `warm_start` | `ap_none` (1 bit) | Latched when `reset_arm=1`: 1 selects warm preload, 0 selects zero state |
| `framing_error` | `ap_none` (1 bit output) | Set for a malformed frame (short or long TLAST position); cleared on a valid frame |
| control | `ap_ctrl_hs` | `ap_clk`, `ap_rst_n`, `ap_start`, `ap_done`, `ap_idle`, `ap_ready` |

Control is a simple frame-driven sequence. Each call accepts one frame of six
16-bit beats. On `reset_arm=1` all 12 biquad states (6 channels x 2 sections x
2 state words) are cleared and `warm_start` is latched. On the first valid
sample after reset, each channel/section either warm-loads
`S1 = WARM_S1 * x0`, `S2 = WARM_S2 * x0` (warm start) or starts from zero, and
then processes that sample. State persists across subsequent calls until the
next `reset_arm`, so consecutive samples of a recording are filtered
continuously, and a recording boundary clears state instead of carrying it
across unrelated recordings.

Framing behavior:

- A valid frame has TLAST on the sixth beat. It is processed, state is updated,
  and six filtered beats are emitted.
- A short frame (TLAST before beat 6) or a long frame (no TLAST on beat 6, more
  beats before TLAST) sets `framing_error=1`, emits six zero output beats with
  TLAST framing, and does **not** update filter state. Extra beats of a long
  frame are drained up to a bounded `MAX_DRAIN_BEATS = 1024` until TLAST.
- Missing/malformed samples therefore cannot corrupt the state of the next
  valid sample; malformed beats are replaced by a zero output frame.

### 4.2 Datapath, numerical precision and state

Per channel the core runs two cascaded direct-form-II transposed biquads in
Q2.14, matching `ml/filters.py::IIRFixed(init='warm')`:

| Constant | Section 0 | Section 1 |
|---|---|---|
| `B0` | 1817 | 2413 |
| `B1` | 3636 | 4826 |
| `B2` | 1818 | 2413 |
| `A1` | -11700 | -15530 |
| `A2` | 2587 | 8798 |
| `WARM_S1` | 14567 | 13971 |
| `WARM_S2` | -769 | -6385 |

`COEFF_FRAC = 14`. Per section and sample, with int32 state `s1`, `s2` and
input `x` (section 1 receives section 0's int16 output):

```
acc = B0*x + s1
y16 = sat_i16(round_shift_even(acc, 14))
n1  = B1*x - A1*y16 + s2
n2  = B2*x - A2*y16
s1  = sat_i32(n1)
s2  = sat_i32(n2)
x   = y16
```

All arithmetic is explicit int32/int64 integer arithmetic with round-half-even
and saturation as shown. There are no large buffers: the complete filter state
is 12 int32 words (96 bytes) plus a started flag and the latched warm-start
bit. Filter execution uses 84 DSPs and no BRAM; the resource/timing report is
in section 8.1.

### 4.3 Verification

The testbench `tb_iir_filter.cpp` drives the C++ function and checks exact
output value and TLAST framing. Summary of simulation evidence:

| Test | Coverage | C-sim / co-sim result |
|---|---|---|
| Golden fixed-point cases | `impulse_zero` (64 samples), `step_zero` (128), `constant_warm` (32), `real_slice_warm` (150), `rail_alternating_zero` (128), `restart_boundary_warm` (128); 3780 values | 0 mismatches, 0 framing errors in both C-sim and co-sim |
| Short frame | 4-beat frame with TLAST on beat 3 | error reported, six zero beats, state unchanged; next valid sample matches software |
| Long frame | 6 payload beats without TLAST plus 3 extra beats, TLAST on beat 9 | error reported, six zero beats, state unchanged; next valid sample matches software |
| Mid-stream reset | Reset/arm at sample 40 with warm start | No protocol error; state restarts cleanly |
| Back-to-back | 16 consecutive valid frames, state persisting | 0 mismatches |

The C/RTL co-simulation uses the same testbench and reports `Verilog Pass`,
3780 values / 0 mismatches. Measured valid-frame latency is 16/30/32 cycles
(min/avg/max; typical valid frame 31 cycles, first frame 32 cycles, short
malformed frame 16 cycles, long malformed frame 24 cycles; interval 17/31/33).
The 61.96 us compile latency is a static worst-case bound dominated by the
1024-beat malformed-frame drain loop, not the valid-sample throughput.

Limitation: the C testbench does not force `TREADY` low mid-frame. The RTL
co-simulation exercises the generated AXI-Stream TVALID/TREADY handshake under
the HLS co-sim environment, and framing/malformed cases above exercise the
control protocol; an explicit backpressure stress test on the integrated
streamer/filter path remains a Phase 3 integration check.

### 4.4 Phase 3 wiring notes

- `sample_streamer` starts one IIR call per captured sample (or supplies the
  6-beat frame continuously) and must **not** route the FIR warm-start preload
  duplicates into the IIR input: the FIR preload emits 54 copies of the first
  sample for its own warm-up, while the IIR has its own internal warm-load.
  Keep the IIR input path separate or explicitly skip preload samples.
- Drive `reset_arm`/`warm_start` once per recording start/session boundary from
  PS or PL control, and surface `framing_error` to a status register/IRQ-less
  poll for firmware logging.
- The IP has no AXI-Lite slave; in Phase 3 direct `ap_none` bits can be driven
  by PS GPIO or a small control wrapper, or the top-level port wrapper can map
  them to AXI-Lite at integration time (documented actual Phase 2 interface is
  `ap_none`).

## 5. CNN accelerator HLS IP (`cnn_accel_<condition>`)

### 5.1 Interface, register map and control

Top function (compiled per condition into `cnn_accel_raw/fir/iir`):

```cpp
void CNN_TOP(const int16_t *input_win, int *pred_out,
             int16_t logits_out[CNN_W::N_CLASSES]);
```

Interfaces generated in the IP:

| Interface | Details |
|---|---|
| `input_win` | AXI master (`m_axi`, bundle `gmem`, `offset=slave`, depth 900 int16, 64-bit address width), read-only load of channel-major `int16 win[6][150]` (1800 bytes) |
| `pred_out` | AXI-Lite slave register (32-bit), argmax class 0..4 |
| `logits_out[0..4]` | AXI-Lite slave, five 16-bit Q8.8 int16 logits packed at `0x30`-`0x3f` |
| control | AXI-Lite slave bundle `control` with `ap_ctrl_hs` (`ap_start/ap_done/ap_idle/ap_ready`) and `ap_clk/ap_rst_n` |

Generated AXI-Lite address map (`xcnn_accel_<cond>_hw.h`): `CTRL 0x00`,
`GIER 0x04`, `IP_IER 0x08`, `IP_ISR 0x0c`, `input_win_1 0x10` (write base
address low), `input_win_2 0x14` (write base address high), reserved `0x18`,
`pred_out 0x1c` (read), `pred_out_ctrl 0x20` (read; bit 0 is
`pred_out_ap_vld`), `logits_out 0x30`-`0x3f` (read; 5 x 16-bit). PS writes the
input-window base address, then starts the core once per window through the
control register and polls `ap_done`/`pred_out_ap_vld`.

Control is one call = one window. The core loads the 900 int16 values from
`m_axi`, runs all layers into static buffers, writes logits/prediction to
AXI-Lite, and completes. It is stateless between calls: buffers are written
before being read each call, and the prediction/argmax starts from class 0
with strict `>` so ties keep the first class in class order. Reset is the
block-level active-low `ap_rst_n`; there is no separate user reset port. The
Phase 2 verification checks repeated back-to-back calls to confirm no state
carries over.

### 5.2 Datapath

The core implements the frozen 1D DS-CNN exactly:

| Stage | Operation | Output shape / buffer |
|---|---|---|
| Input | Load 900 int16 Q8.8 channel-major samples | `img[6][150]` (1800 B) |
| Conv1 + ReLU | 1D Conv 6 -> 64, kernel 3, pad 1, folded BN; ReLU/requant to Q8.8 | `conv1_out[64][150]` (19200 B) |
| MaxPool | 2-sample max pooling, stride 2 | `pooled[64][75]` (9600 B) |
| Depthwise Conv + ReLU | depthwise k3, groups 64, pad 1, folded BN; ReLU/requant | `dw_out[64][75]` (9600 B) |
| Pointwise Conv + ReLU | dense 64 -> 32, k1, folded BN; ReLU/requant | `pw_out[32][75]` (4800 B) |
| AvgPool | 5 bins of 15 samples: exact `fp_div_round_even(sum, 15)` per feature/bin | `bins[32][5]` (320 B) |
| Global max | max over the 5 bins per feature | `feat[32]` |
| Head | linear 32 -> 5 (no ReLU), Q12.12 accumulator requantized to Q8.8 int16 | `logits[5]` |
| Argmax | strict `>` over 5 logits, first class on ties | `pred_out` |

Operation counts per window: Conv1 has 64 x 6 x 3 x 150 multiply-accumulates;
depthwise has 64 x 3 x 75; pointwise has 32 x 64 x 75; head has 5 x 32. The
loops are intentionally conservative (baseline style following the lecture
example); no aggressive unrolling/pipelining beyond what HLS inferred. The
complete window call is a single `ap_ctrl_hs` transaction.

### 5.3 Weight storage, buffering and numerical precision

- **Weights:** 3552 int16 weights = 7104 B plus 165 int16 biases = 330 B,
  7434 B (~7.4 kB) per condition, compile-time `static const` arrays in the
  generated header. Conv1 `[64][6][3]`, depthwise `[64][3]`, pointwise
  `[32][64]`, head `[5][32]`. Each IP variant contains only its condition's
  weights. HLS maps weight ROMs mostly to distributed memory/LUTRAM, with
  pointwise weights using 2 RAMB18; static activation buffers (largest:
  `img` 1800 B, `conv1_out` 19200 B, `pooled`/`dw_out` 9600 B each,
  `pw_out` 4800 B) are bound with `HLS BIND_STORAGE` RAM 2P to BRAM. `bins`
  uses LUTRAM; `logits`/`feat` are fully partitioned.
- **Precision:** input, weights, biases, activations and logits are Q8.8
  int16 (`DATA_FRAC=8`, `WEIGHT_SCALE=256`, `ACC_SCALE=4096`). Every Q8.8 x
  Q8.8 product is rounded half-even `>>4` to Q12.12 **before** accumulation;
  bias is shifted `<<4`; accumulators are saturated signed 24-bit Q12.12
  (`fp_sat_s24`, range -8,388,608..8,388,607). ReLU/requantization clamps to
  [0, 32767] Q8.8 via `fp_q12_12_relu_to_q8_8`. AvgPool divides each 15-term
  sum by 15 with exact round-half-even (`fp_div_round_even`). This is the
  `ml/cnn.py` fixed-point reference with no per-layer calibration.
- **Buffering/control:** no dynamic memory, no heap, no PL-PS shared state
  beyond the input window buffer and AXI-Lite result registers. Input load,
  layer loops and result write are sequenced by HLS control; `img` is loaded
  once at call start.

### 5.4 Verification

For each condition the testbench runs 50/50 golden windows in C-sim (one call
per window, all 5 logits + prediction compared) and a quick co-sim subset of
5/50 golden windows (indices 0, 10, 20, 30, 40; one per class), 5 boundary
cases and 2 back-to-back calls. Results are identical for raw/FIR/IIR:

| Check | C-sim (all 3 conditions) | Quick C/RTL co-sim (all 3 conditions) |
|---|---|---|
| Golden windows | 50/50 vectors, 250/250 logit fields, 50/50 predictions agree | 5/50 vectors, 25/25 logit fields, 5/5 predictions agree |
| Numerical deviations | 0 | 0 |
| Boundary windows (`all_zero`, `all_max`, `all_min`, `alternating_rails`, `edge_pattern`) | 5/5 cases, 0 deviations | 5/5 cases, 0 deviations |
| Back-to-back repeated calls (reset/re-arm behavior) | 0 deviations | 0 deviations |
| Overall | PASS | PASS, `Verilog Pass` |

This is 100 % prediction agreement with the frozen software fixed-point
reference and zero integer deviation on all compared outputs. Reset of the
block-level `ap_rst_n` and the AXI-Lite/m_axi handshakes are exercised by the
HLS-generated RTL co-simulation testbench; back-to-back calls verify the core
carries no state between windows.

## 6. SNN accelerator HLS IP (`snn_accel_<condition>`)

### 6.1 Interface, register map and control

Top function (compiled per condition into `snn_accel_raw/fir/iir`):

```cpp
void SNN_TOP(const int16_t *input_win, int *pred_out,
             uint16_t enc_out[SNN_W::TIME_STEPS],
             int32_t logits_out[SNN_W::N_CLASSES],
             int32_t activity_out[4]);
```

Interfaces generated in the IP:

| Interface | Details |
|---|---|
| `input_win` | AXI master (`m_axi`, bundle `gmem`, `offset=slave`, depth 900 int16, 64-bit address width), read-only load of channel-major Q7 scale-128 `int16 win[6][150]` |
| `pred_out` | AXI-Lite slave register (32-bit), argmax class 0..4 |
| `logits_out[0..4]` | AXI-Lite slave, five 32-bit integer spike-count logits at `0x40`-`0x5f` |
| `activity_out[0..3]` | AXI-Lite slave, four 32-bit counters at `0x30`-`0x3f`: input spike count, hidden1 spike count, hidden2 spike count, output spike count |
| `enc_out[0..49]` | AXI-Lite slave, 50 x 16-bit encoder masks at `0x80`-`0xff` (debug/verification output; bits 0..5 positive channels, bits 6..11 negative channels) |
| control | AXI-Lite slave bundle `control` with `ap_ctrl_hs` and `ap_clk/ap_rst_n` |

Generated AXI-Lite map (`xsnn_accel_<cond>_hw.h`): `CTRL 0x00`, `GIER 0x04`,
`IP_IER 0x08`, `IP_ISR 0x0c`, `input_win_1 0x10`, `input_win_2 0x14`,
reserved `0x18`, `pred_out 0x1c`, `pred_out_ctrl 0x20` (bit 0 =
`pred_out_ap_vld`), `activity_out 0x30`-`0x3f`, `logits_out 0x40`-`0x5f`,
`enc_out 0x80`-`0xff`. The extra `enc_out` and `activity_out` outputs are
verification/debug observability beyond the frozen minimum interface; they let
the testbench and firmware compare encoder spikes and activity counts directly.

One call processes one window. Control is stateless between calls: every call
resets the encoder's previous block sums, all membrane potentials, spike
vectors and logit counters, then runs the encoder and all 50 time steps. The
block-level `ap_rst_n` resets the IP; there is no separate user reset port.
The testbench runs repeated back-to-back calls to verify no state carry-over.

### 6.2 Spike encoder and temporal processing

The encoder is in PL and is part of the SNN inference cost. For `t = 0..49` and
each channel `c`, with `base = 3*t`:

```
s = img[c][base] + img[c][base+1] + img[c][base+2]     // 3-sample block sum
d = (t == 0) ? s : s - prev_s[c]
prev_s[c] = s
if (d >  TI=19) mask |= 1 << c          // positive axis channel (0..5)
if (d < -TI=19) mask |= 1 << (c + 6)    // negative axis channel (6..11)
enc_mask[t] = mask
enc_out[t]  = mask
```

`input_total` increments for each bit set in the mask (per spike event;
activity counters are reported in the standard `[input, hidden1, hidden2,
output]` order). The five windows of 3 samples cover all 150 samples. The 50
masks are stored in a 50-entry state array and then consumed by the temporal
LIF loop. This is the `block=3`, `T=50`, `theta_i=19` encoder defined by
`ml/snn.py` (Q7 scale-128 input); the encoder constants and 19-count threshold
are generated, not hard-coded by hand.

### 6.3 LIF layers, state storage and numerical precision

Three fully connected layers run tick-synchronously for all 50 time steps:
`FC1 12 -> 64`, `FC2 64 -> 64`, `FC3 64 -> 5`, all with LIF hidden neurons.
At each time step, for each layer in order:

```
acc = bias[j] + sum_{i: spike[i] == 1} W[j][i]     // int16 weights, active spikes only
acc = fp_sat_i32(acc)
decayed = (int32_t)fp_floor_rshift((int64_t)BETA_Q * v[j], 7)
v[j] = decayed + acc
if (v[j] >= THRESHOLD_Q) { v[j] -= THRESHOLD_Q; spike[j] = 1; count++ }
```

- Hidden layers use `BETA_Q = 115`, `SHIFT = 7`, `THRESHOLD_Q1 = 38`,
  `THRESHOLD_Q2 = 38` (immediate subtract reset).
- The output layer uses `BETA_OUT_Q = 128`, `SHIFT = 7`,
  `READOUT_THRESHOLD_Q = 128`, immediate subtract reset; each output spike
  increments `logits[o]`, so `logits` are integer spike counts over T = 50.
- Weights are int16 at scale 128 (`WEIGHT_SCALE=128`), biases int16;
  accumulators/membranes are int32; `beta` decay uses floor/arithmetic shift
  `>>7`. Membrane and spike values use `ACT_BITS=32`. No per-layer scaling is
  applied.
- Argmax uses strict `>` starting from class 0, so ties keep the first class.
  Activity counters are `[input_total, h1_total, h2_total, out_total]`.

State storage (per call, reset at start):

| Array | Size | Storage |
|---|---|---|
| `img[6][150]` input window | 1800 B | BRAM (18 RAMB18 blocks, 16 x 50 layout) |
| `enc_mask[50]` | 100 B | LUTRAM |
| `v1[64]`, `v2[64]` membrane potentials | 256 B each | LUTRAM |
| `vo[5]` output membrane | 20 B | LUTRAM |
| `spk1[64]`, `spk2[64]` spike bits | 64 B each | LUTRAM |
| `logits[5]` readout counts | 20 B | LUTRAM |
| `prev_s[6]` encoder previous sums | 24 B (int32) | registers/LUTRAM |
| spike counters, loop indices | few words | registers |

Total neuron/encoder state is roughly 0.8 kB plus the 1.8 kB input buffer.
Weights: `L1_W [64][12]` (768), `L2_W [64][64]` (4096), `L3_W [5][64]` (320)
= 5184 int16 = 10368 B, plus biases 133 int16 = 266 B, total 10634 B (~10.6 kB)
per condition, compile-time `static const`. HLS maps L1/L2/L3 weight ROMs to
4 RAMB18 blocks total (1/2/1) and the rest of the BRAM summary is the input
buffer plus interface storage; the full SNN BRAM summary is 24 RAMB18-equivalent
units (see section 8.3).

### 6.4 Verification

For each condition the testbench compares encoder masks (all 50 masks x 12
bits), logits, prediction and all 4 activity counters against the frozen
software golden/boundary vectors. Quick co-sim runs 5/50 golden windows
(indices 0, 10, 20, 30, 40), 5 boundary cases and 2 back-to-back calls.

| Check | C-sim (all 3 conditions) | Quick C/RTL co-sim (all 3 conditions) |
|---|---|---|
| Golden windows | 50/50 vectors, 30000/30000 spike bits, 250/250 logit fields, 50/50 predictions agree, 200/200 activity counters agree | 5/50 vectors, 3000/3000 spike bits, 25/25 logit fields, 5/5 predictions agree, 20/20 activity counters agree |
| Numerical deviations | 0 | 0 |
| Boundary windows (`all_zero`, `all_max`, `all_min`, `alternating_rails`, `edge_pattern`) | 5/5 cases, 0 deviations | 5/5 cases, 0 deviations |
| Back-to-back repeated calls (reset/re-arm behavior) | 0 deviations | 0 deviations |
| Overall | PASS | PASS, `Verilog Pass` |

This verifies the PL encoder and the 50-step temporal LIF execution against the
software reference bit-for-bit, with 100 % prediction agreement and zero
deviation in spikes, logits, predictions and activity. AXI-Lite/m_axi
handshakes and block reset are exercised by the generated RTL co-simulation
testbench; explicit `TREADY`-style backpressure injection is not part of the C
testbench.

## 7. Verification summary and Task-5 traceability

### 7.1 All-build result summary

| Build | C-sim | C-sim evidence | Quick C/RTL co-sim | Co-sim evidence | Deviations (C-sim/co-sim) |
|---|---|---|---|---|---|
| `iir_filter` | PASS | 3780 values / 0 mismatches | PASS | 3780 values / 0 mismatches | 0 / 0 |
| `cnn_accel_raw` | PASS | 50/50 vectors, 0 dev | PASS | 5/50 vectors, 0 dev | 0 / 0 |
| `cnn_accel_fir` | PASS | 50/50 vectors, 0 dev | PASS | 5/50 vectors, 0 dev | 0 / 0 |
| `cnn_accel_iir` | PASS | 50/50 vectors, 0 dev | PASS | 5/50 vectors, 0 dev | 0 / 0 |
| `snn_accel_raw` | PASS | 50/50 vectors, 0 dev | PASS | 5/50 vectors, 0 dev | 0 / 0 |
| `snn_accel_fir` | PASS | 50/50 vectors, 0 dev | PASS | 5/50 vectors, 0 dev | 0 / 0 |
| `snn_accel_iir` | PASS | 50/50 vectors, 0 dev | PASS | 5/50 vectors, 0 dev | 0 / 0 |

Software-to-hardware prediction agreement is 100 % (50/50 C-sim and 5/5
co-sim per inference condition); numerical deviations are zero for every
compared field (IIR outputs, CNN logits/prediction, SNN encoder bits, logits,
prediction and activity counters). Full C-sim covers all generated vectors;
co-sim is a documented representative subset to keep runtime practical, with
the same testbench running in both modes. Full co-sim can be run with
`python3 scripts/build_hls.py --full-cosim` if desired (not required for the
Phase 2 gate; the quick subset plus full C-sim is the frozen evidence policy).

### 7.2 Task 5 verification matrix

| MiniProject Task-5 item | Phase 2 evidence | Remaining / board-level item |
|---|---|---|
| Datapaths, control, buffering, weight storage, numerical precision | Sections 4-6; source and generated headers | Integrated BD timing/datapath verification in Phase 3 |
| PS-PL interfaces including SNN neuron-state storage and temporal processing | Sections 4.1, 5.1, 6.1-6.3; generated register maps; `enc_out`/`activity_out` observability | PS driver integration in Phase 3 firmware (`docs/07`) |
| Verify each HW model vs SW reference on identical inputs; deviations and prediction agreement | Section 7.1; `results/hls/verification.json`; per-build logs in `results/hls/logs/` and cosim reports in `results/hls/cosim/` | Board replay against software (Phase 3 `results/board/`); Phase 4 six-configuration exact-window board accuracy and replay parity (`results/phase4/accuracy/`, `docs/09`) |
| Reset tests | IIR `reset_arm` mid-stream and recording-boundary cases; CNN/SNN back-to-back stateless calls and block `ap_rst_n` co-sim | Board reset tests (Phase 3 `results/board/`); Phase 4 unread-overwrite/retention and ring-wrap accounting (`results/phase4/accounting/`, `docs/09`) |
| Framing and missing/malformed samples | IIR short/long TLAST frames, zero output frame, unchanged state; bounded drain | PS-ring missing/malformed sample injection and board tests (Phase 3); Phase 4 malformed short/long IIR frame injection and stall/gap accounting (`results/phase4/accounting/`, `docs/09`) |
| Applicable handshakes | AXI-Stream (IIR), m_axi/s_axilite (CNN/SNN) exercised in C/RTL co-simulation; back-to-back call intervals measured | Explicit forced TREADY-low/backpressure stress on integrated path (Phase 3); Phase 4 max-rate replay backpressure accounting (`results/phase4/accounting/`, `docs/09`) |
| Buffer boundaries | 5 extreme boundary windows per inference condition; 900-element input buffer bounds; rail/alternating stress in IIR | Ring-buffer boundary tests on board (Phase 3 `results/board/`; Phase 4 1024-sample retention/overwrite and active-reader wrap, `results/phase4/accounting/`, `docs/09`) |
| Synthesis/implementation results | Section 8; `results/hls/resources.json`, `results/hls/reports/` | In-context BD implementation results, Phase 3 |
| FIR and IIR paths verified, filter resources/timing separate from inference | IIR coefficients/state/warm start/precision verified (section 4); IIR standalone table 8.1; FIR Phase 1 bit-exact model and design in `docs/03` | FIR Compiler standalone resource/timing report and integrated FIR/IIR verification, Phase 3 |
| Task 7: deployed system agreement, latency and resource/power results | Phase 4: six-configuration exact-window board accuracy vs frozen software reference and whole-recording replay parity (`results/phase4/accuracy/`), still-board timings (`results/phase4/live/still/`), timing/power estimates (`results/phase4/resources/resources_power.json`); `docs/09-verification-and-results.md` | Active gesture/incomplete/unknown-gesture and speed/orientation trials not performed (recorded as not measured, `docs/09` section 9); Phase 5 demonstration/report |

## 8. Synthesis/implementation results

All numbers below are standalone (out-of-context) HLS implementation results
for each IP on `xc7z020clg400-1` at a 10 ns target with 27 % clock uncertainty.
They are **not** block-design results: integrated BD utilization, clocking,
SmartConnect/BRAM overhead and CDC/reset are Phase 3 measurements. Source
reports are collected under `results/hls/reports/<build>/`; machine-readable
numbers are in `results/hls/resources.json` and `results/hls/summary.csv`.

Interpretation rules used in the tables:

- HLS P&R `BRAM (eq.)` is the HLS resource-summary count in RAMB18-equivalent
  units (RAMB36 x 2 + RAMB18). `BRAM tiles` is the Vivado routed utilization
  count in RAMB36 tiles (device has 140 tiles / 280 RAMB18).
- `Fmax est.` is the HLS compile estimate. Post-syn/post-route numbers are the
  routed timing path delays; WNS/TNS/WHS/THS/TPWS/WPWS come from the routed
  timing report.
- Compile latency is the HLS `csynth` static/worst-case latency. Co-sim latency
  is measured Verilog transaction latency at 100 MHz (us = cycles / 100).
- The HLS compile resource estimates (pre-implementation) differ from routed
  numbers and are listed separately in section 8.4; the routed tables are the
  reportable implementation results.

### 8.1 IIR filter (kept separate from inference)

| Build | LUT | FF | DSP | BRAM eq. | BRAM tiles | URAM | SRL | Fmax est. (MHz) | Compile latency (cycles / us) | Co-sim latency min/avg/max (cycles) | Post-syn (ns) | Post-route (ns) | WNS (ns) | TNS (ns) | WHS (ns) | Timing |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| `iir_filter` | 2137 | 3617 | 84 | 0 | 0 | 0 | 0 | 139.82 | 6196 / 61.96 | 16/30/32 | 8.341 | 9.392 | 0.608 | 0 | 0.098 | met |

Routed utilization: LUT 4.02 %, FF 3.40 %, DSP 38.18 % (84/220), BRAM 0 %.
THS/TPWS = 0, WPWS = 4.5 ns. Valid-frame latency is 31 cycles typical
(~0.31 us at 100 MHz), so a sample period of 9.615 ms is far above the actual
valid-frame execution time; the compile latency includes the malformed-frame
drain bound. The filter has no BRAM and only its 12 int32 state words plus
control flags, so state storage cost is negligible compared with the CNN/SNN
activation buffers.

### 8.2 CNN inference (per condition)

| Build | LUT | FF | DSP | BRAM eq. | BRAM tiles | URAM | SRL | Fmax est. (MHz) | Compile latency (cycles / us) | Co-sim latency min/avg/max (cycles) | Post-syn (ns) | Post-route (ns) | WNS (ns) | TNS (ns) | WHS (ns) | Timing |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| `cnn_accel_raw` | 4803 | 4229 | 82 | 65 | 32.5 | 0 | 165 | 136.99 | 200504 / 2005.04 | 195695/195695/195695 | 6.986 | 8.497 | 1.503 | 0 | 0.091 | met |
| `cnn_accel_fir` | 4812 | 4229 | 82 | 65 | 32.5 | 0 | 165 | 136.99 | 200504 / 2005.04 | 195695/195695/195695 | 6.986 | 8.953 | 1.047 | 0 | 0.071 | met |
| `cnn_accel_iir` | 4716 | 4185 | 82 | 65 | 32.5 | 0 | 166 | 136.99 | 200504 / 2005.04 | 195695/195695/195695 | 6.986 | 8.446 | 1.554 | 0 | 0.106 | met |

Routed utilization per condition: LUT 9.03 / 9.05 / 8.86 %, FF 3.97 / 3.97 /
3.93 %, DSP 37.27 % (82/220), BRAM tiles 23.21 % = 15 RAMB36 (10.71 %) + 35
RAMB18 (12.5 %), SRL 165/165/166, URAM 0. THS/TPWS = 0, WPWS = 3.75 ns. All
three conditions have identical measured latency (195695 cycles, 1956.95 us at
100 MHz; interval 195718 cycles, 23-cycle call interval overhead) because the
weights differ only in values. The compile estimate (200504 cycles) differs
from the measured valid transaction because the HLS report is a static bound
including interface/control; the measured co-sim figure is the one-window
latency. The one-window inference time (1.96 ms) is far below the 150-sample window
duration (1.442 s), so per-window inference is not a throughput constraint.

### 8.3 SNN inference (per condition, including encoder)

| Build | LUT | FF | DSP | BRAM eq. | BRAM tiles | URAM | SRL | Fmax est. (MHz) | Compile latency (cycles / us) | Co-sim latency min/avg/max (cycles) | Post-syn (ns) | Post-route (ns) | WNS (ns) | TNS (ns) | WHS (ns) | Timing |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| `snn_accel_raw` | 2574 | 2748 | 1 | 24 | 12 | 0 | 58 | 136.99 | 263386 / 2633.86 | 262685/262685/262685 | 7.505 | 8.324 | 1.676 | 0 | 0.098 | met |
| `snn_accel_fir` | 2572 | 2748 | 1 | 24 | 12 | 0 | 58 | 136.99 | 263386 / 2633.86 | 262685/262685/262685 | 7.505 | 8.103 | 1.897 | 0 | 0.070 | met |
| `snn_accel_iir` | 2571 | 2745 | 1 | 24 | 12 | 0 | 58 | 136.99 | 263386 / 2633.86 | 262685/262685/262685 | 7.505 | 8.705 | 1.295 | 0 | 0.071 | met |

Routed utilization per condition: LUT 4.84 / 4.83 / 4.83 %, FF 2.58 %, DSP
0.45 % (1/220), BRAM tiles 8.57 % = 1 RAMB36 (0.71 %) + 22 RAMB18 (7.86 %),
SRL 58, URAM 0. THS/TPWS = 0, WPWS = 3.75 ns. Measured latency includes the PL
spike encoder and all 50 temporal steps across three layers: 262685 cycles
(2626.85 us at 100 MHz; interval 262801 cycles, 116-cycle call overhead),
identical across conditions. The HLS compile estimate lists no DSP (spike-driven
integer additions only), whereas placement/route maps 1 DSP48E1 in the
input-load index pipeline; the routed count is the implementation result. The
SNN inference time is ~2.63 ms per window, larger than the CNN's ~1.96 ms but
still well below the 1.442 s window duration; its resource footprint is
substantially smaller (about half the LUT/FF and ~1/8 the BRAM tiles of the
CNN, and 1 DSP vs 82).

### 8.4 HLS compile estimates (pre-implementation)

| Build family | LUT | FF | DSP | BRAM eq. | Fmax est. (MHz) |
|---|---|---|---|---|---|
| `iir_filter` | 5248 | 6193 | 78 | 0 | 139.82 |
| `cnn_accel_raw` | 13341 | 16904 | 74 | 66 | 136.99 |
| `cnn_accel_fir` | 13347 | 16987 | 74 | 66 | 136.99 |
| `cnn_accel_iir` | 13252 | 16727 | 74 | 66 | 136.99 |
| `snn_accel_raw` | 6792 | 4209 | 0 | 24 | 136.99 |
| `snn_accel_fir` | 6792 | 4206 | 0 | 24 | 136.99 |
| `snn_accel_iir` | 6791 | 4207 | 0 | 24 | 136.99 |

The compile report is a pre-implementation estimate with a conservative static
latency and resource model; the routed tables (8.1-8.3) are authoritative for
reported PL resources and timing.

### 8.5 Resource fit and IP packages

Out-of-context sum if one IIR, one CNN condition and one SNN condition were
resident simultaneously: LUT 2,137 + 4,803 + 2,574 = 9,514 (17.9 % of 53,200),
FF 3,617 + 4,229 + 2,748 = 10,594 (10.0 % of 106,400), DSP 84 + 82 + 1 = 167
(75.9 % of 220), BRAM tiles 0 + 32.5 + 12 = 44.5 (31.8 % of 140). These are
sums of standalone results only; actual block-design utilization (plus
acquisition/FIR/streamer/BRAM rings/SmartConnect) is measured in Phase 3. All
seven builds meet 100 MHz in standalone implementation.

| Build | Primary IP package | Component XML |
|---|---|---|
| `iir_filter` | `hardware/hls/iir_filter/build_syn/iir_filter.zip` | `hardware/hls/iir_filter/build_syn/hls/impl/ip/component.xml` |
| `cnn_accel_raw` | `hardware/hls/cnn_accel/build_raw/cnn_accel_raw.zip` | `hardware/hls/cnn_accel/build_raw/hls/impl/ip/component.xml` |
| `cnn_accel_fir` | `hardware/hls/cnn_accel/build_fir/cnn_accel_fir.zip` | `hardware/hls/cnn_accel/build_fir/hls/impl/ip/component.xml` |
| `cnn_accel_iir` | `hardware/hls/cnn_accel/build_iir/cnn_accel_iir.zip` | `hardware/hls/cnn_accel/build_iir/hls/impl/ip/component.xml` |
| `snn_accel_raw` | `hardware/hls/snn_accel/build_raw/snn_accel_raw.zip` | `hardware/hls/snn_accel/build_raw/hls/impl/ip/component.xml` |
| `snn_accel_fir` | `hardware/hls/snn_accel/build_fir/snn_accel_fir.zip` | `hardware/hls/snn_accel/build_fir/hls/impl/ip/component.xml` |
| `snn_accel_iir` | `hardware/hls/snn_accel/build_iir/snn_accel_iir.zip` | `hardware/hls/snn_accel/build_iir/hls/impl/ip/component.xml` |

## 9. Reproducing Phase 2

From the repository root:

```bash
source "$HOME/tools/xilinx-sdu/2026.1/Vitis/settings64.sh"

# Full asset regeneration + verification only
.venv/bin/python scripts/gen_hls_assets.py
.venv/bin/python scripts/test_hls_assets.py

# Full 7-build Phase 2 flow (assets, C-sim, compile, quick co-sim, impl, package)
python3 scripts/build_hls.py

# One build or a subset
python3 scripts/build_hls.py --only iir_filter
python3 scripts/build_hls.py --only cnn_accel_raw snn_accel_raw

# Re-collect existing logs/reports without rebuilding
python3 scripts/build_hls.py --collect-only

# Optional full co-sim instead of the quick representative subset
python3 scripts/build_hls.py --full-cosim
```

`scripts/build_hls.py` sources the Vitis settings inside its shell command
(`$HOME/tools/xilinx-sdu/2026.1/Vitis/settings64.sh`), runs
`vitis-run --mode hls --csim`, `v++ -c --mode hls`, quick
`HLS_TB_QUICK=1 vitis-run --mode hls --cosim`, `vitis-run --mode hls --impl`
and `vitis-run --mode hls --package` per build, and collects:

- `results/hls/verification.json` - schema `hls-verification-v1`, full C-sim
  and co-sim evidence, asset manifest SHA-256, cosim policy.
- `results/hls/resources.json` - schema `hls-resources-v1`, compile estimates,
  routed utilization, timing, latency per build, notes/units.
- `results/hls/summary.csv`, `results/hls/summary.md` - tabular summaries
  (verification, separate filter/CNN/SNN resource tables, IP packages).
- `results/hls/logs/<build>_{csim,compile,cosim,impl,package}.log` - HLS tool
  logs copied from the build work directories.
- `results/hls/reports/<build>/` - `hls_compile.rpt`, `hls_impl_syn.rpt`,
  `hls_impl_pnr.rpt`, routed timing and utilization reports.
- `results/hls/cosim/<build>/` - `cosim.log`, `hls_cosim.rpt`, `lat.rpt`,
  `result.transaction.rpt`.
- `results/hls/assets_test.json` - 7-check asset verification result.

Generated headers are reproducible from `scripts/gen_hls_assets.py`; never edit
`hardware/hls/generated/` by hand. The frozen `ml/` references and
`ml/weights/manifest.json` remain the numeric source of truth.

## 10. Phase 3 handoff and open items

Phase 3 starts from these packaged IPs:

- `iir_filter`: connect between `sample_streamer`/`filter_writer` and the IIR
  ring buffer; keep FIR warm-preload samples out of it; drive `reset_arm` and
  `warm_start` per recording and expose `framing_error`. Decide whether to use
  the `ap_none` bits directly (PS GPIO/PL control) or wrap them to AXI-Lite.
- `cnn_accel_<cond>` and `snn_accel_<cond>`: instantiate one CNN and one SNN
  build per bitstream (three bitstreams `raw`, `fir`, `iir` per frozen design),
  map their `m_axi` input windows into a PS-writable shared buffer (BRAM/OCM as
  chosen in Phase 3), and connect AXI-Lite control/result registers to PS.
  Read `pred_out`, `logits_out` (and SNN `activity_out`/`enc_out` for
  diagnostics).
- The FIR Compiler v7.2 instance and its standalone resource/timing report are
  Phase 3 deliverables and must stay in a separate table from `docs/06`
  section 8.1/8.2/8.3 results.
- Phase 3/4 board-level tests still required by MiniProject Task 5: reset,
  framing, applicable handshakes, buffer boundaries and missing/malformed
  samples on the integrated board system, plus deterministic replay against
  software and end-to-end timing; board-level tests are not claimed as done in
  Phase 2.

Reconciliation with the original plan (`docs/12-phase2-plan.md`):

- IIR reset/control was planned on `s_axilite`; the implemented IP uses
  `ap_none` direct bits plus an extra `warm_start` bit (needed to select warm
  vs zero initialization at reset). This is reflected in the Phase 3 wiring
  note above.
- SNN has two extra AXI-Lite outputs (`enc_out[50]`, `activity_out[4]`) beyond
  the frozen minimum, for encoder/activity verification; they are documented
  in section 6.1 and do not change the required prediction/logits interface.
- Actual work/output directories are `build_csim`/`build_syn` for IIR and
  `build_{raw,fir,iir}` for CNN/SNN; logs are named
  `results_<stage>[_<cond>].log` and copied to `results/hls/logs/`.
- Reports are collected in unified `results/hls/resources.json`,
  `verification.json`, `summary.csv` and `summary.md` (rather than separate
  per-IP JSON files); per-IP raw reports remain under `results/hls/reports/`.
- Co-sim policy is documented: full C-sim on all 50 golden vectors per
  condition / all 3780 IIR values, and quick co-sim on 5 golden + 5 boundary +
  back-to-back cases per inference condition (IIR co-sim runs all IIR
  testbench vectors). No explicit forced `TREADY`-low backpressure test is in
  the C testbench; handshakes are exercised in RTL co-sim, and explicit
  backpressure/missing-sample board tests remain Phase 3/4.
- IIR malformed-frame drain bound (1024 beats) explains the 61.96 us static
  compile latency versus 31-cycle valid-frame co-sim latency; both are reported
  and distinguished.
- No Phase 3 Vivado block design, firmware, bitstream, board bring-up or
  FIR Compiler implementation work has been mixed into Phase 2.

Phase 2 exit criteria satisfied: all 7 builds pass bit-exact C-sim on all
generated vectors; all builds pass representative co-sim with exact outputs;
reset/framing/boundary simulation tests pass and applicable handshakes are
exercised in co-sim; IIR standalone filter report and per-condition CNN/SNN
reports exist; 100 MHz timing is met for all seven builds; scripts regenerate
assets/logs/reports; `docs/06`, `docs/00` and `hardware/hls/README.md` are
updated.

## 11. Phase 3 integrated FPGA implementation

Phase 3 wraps the frozen Phase 2 IPs into twelve single-purpose Vivado
systems. Phase 2 HLS sources, packaged IP catalogs, model register maps and
fixed-point vectors are unchanged. Architecture, register ownership and data
formats are in `docs/01-system-architecture.md`; the frozen contract is
`docs/13-phase3-plan.md`; build/run commands are in
`docs/08-build-and-run.md`.

### 11.1 PL integration RTL

All integration RTL is VHDL-2008 under `hardware/rtl/`:

| File | Role |
|---|---|
| `gesture_pl_core.vhd` | Generic integration core (generics `VARIANT_ID`, `FILTER_MODE`, `SOURCE_MODE`, `MODEL_ID`): live/replay source selection, raw/filtered fork, filter wrapper selection, ring writers, AXI4-Lite register file, counters (`gesture_axi_ctrl`) |
| `gesture_variants.vhd` | Six thin variant entities `gesture_pl_<filter>_<source>` exposing only ports needed by that variant (no unconnected alternative paths) |
| `gesture_live_source.vhd` | 5 MHz poll scheduler/IMU byte capture -> 128-bit sample packer with sequence numbers -> 64-deep FWFT async FIFO -> 100 MHz; drop/overflow/timeout reporting |
| `gesture_ps_mailbox.vhd` | Replay one-entry mailbox (`MBOX_W0..W2`/`MBOX_PUSH`), ready/backpressure and rejected-push counting |
| `gesture_fir_filter.vhd` | FIR Compiler v7.2 boundary controller: 54-frame warm/cold preload, 54-output discard, 6-beat AXI-Stream framing, 17-bit-to-int16 clamp, busy/latency/out/error counters |
| `gesture_iir_filter.vhd` | HLS `iir_filter` boundary controller: 6-beat frames with TLAST/TKEEP/TSTRB, `reset_arm`/`warm_start` sequencing, malformed short/long frame injection via `DEBUG_CFG`, zero-output drain, `framing_error` capture |
| `gesture_ring_writer.vhd` | Sequence-indexed slot writer (4 words/sample, true dual-port BRAM port A), wrap counters, ready/valid sink, `ring_stall` support |
| `gesture_axi_ctrl` (inside core) | AXI4-Lite register file at `0x43C1_0000`: `VARIANT_ID`, `CTRL`, `STATUS`, `STATUS_CLEAR`, mailbox, counters, `DEBUG_CFG`, `SCRATCH` (map in `docs/01`/`docs/13`) |

Filtered-live source broadcast is atomic: raw ring1 write and filter input
are both accepted in the same cycle or the source holds its sample
(`r1_in_valid <= src_valid and (flt_in_ready or not filter_en)`,
`flt_in_valid <= src_valid and r1_in_ready and filter_en`,
`src_ready <= r1_in_ready and (flt_in_ready or not filter_en)`). This
prevents duplicate ring1 writes and repeated filter processing when either
sink is backpressured (ring writer `in_ready` is high only in its IDLE
cycle, one cycle per accepted sample).

### 11.2 FIR Compiler standalone qualification

The frozen FIR design (`ml/coeffs/fir.json`, 55 taps symmetric, 6 channels,
16-bit data, Q1.15 coefficients, Quantize_Only, convergent rounding to even,
17-bit output, 100 MHz, M_DATA with TREADY, latency 37) was qualified as a
standalone IP with `scripts/run_fir_qual.py`; results are kept separate from
Phase 2 HLS resource tables (section 8) and stored in
`results/fir_compiler/`:

| Metric | Result |
|---|---|
| Part / clock | `xc7z020clg400-1`, 10.0 ns (100 MHz), 1 ns I/O delays |
| Generated MIF vs frozen Q15 coefficients | PASS |
| Setup WNS / Hold WHS | +5.914 ns / +0.013 ns |
| Utilization | 96 LUT, 196 FF, 0.5 BRAM, 1 DSP |
| Frozen coefficient files | `ml/coeffs/fir.json`, `fir.coe` unchanged; derived real COE `results/fir_compiler/fir_real.coe` |

Reports: `results/fir_compiler/{timing_summary,timing_setup,timing_hold,
utilization,utilization_hierarchical,clock_utilization,design_analysis}.rpt`,
`timing_slack.txt`, `fir_qualification.json`, `summary.md`. The Vivado
project generator regenerates the derived real COE from `fir.json` and checks
the FIR MIF per FIR project.

### 11.3 Twelve Vivado projects and reports

`hardware/vivado/build_variant.tcl` parameterises one project flow and
`scripts/build_phase3_vivado.py` runs/verifies the 12 variants
(`gesture_{cnn|snn}_{raw|fir|iir}_{live|replay}`). Common blocks: PS7 with
PYNQ-Z2 preset (FCLK0 100 MHz), 100 MHz `proc_sys_reset`, one AXI
SmartConnect (PS GP0 + HLS `m_axi_gmem` as SIs; input BRAM, model control,
`gesture_axi_ctrl`, ring0 and live-filtered ring1 as MIs), model input BRAM
(2048x32), ring BRAMs (1024 slots x 4 words, true dual-port), selected model
and filter. Live projects add 5 MHz `clk_wiz` + reset and IMU/LED pins
(`hardware/constraints/pynq_z2_live_io.xdc`); replay projects omit them.
Exactly one model core and at most one filter are instantiated per project.
The HLS master address space contains only the model input BRAM at
`0x4000_0000`/8 KB.

Every project produces under `results/vivado/<project>/`:
`<project>.bit`, `<project>.xsa`, `<project>_address_map.txt`, named
routed/synthesis utilization, setup/hold/timing summary/slack, clock
utilization, route status, DRC and power reports, plus FIR MIF/COE for FIR
builds. `results/vivado/phase3_vivado_summary.{json,md}` records per project:
unique/non-overlapping address map check, setup/hold slack at 100 MHz,
routed utilization and artifact checks. All twelve projects pass
(2026-12-24), with address maps unique and non-overlapping, route status
fully routed, and setup/hold met at 100 MHz:

| Project | WNS (ns) | WHS (ns) | LUT | FF | BRAM | DSP |
|---|---|---|---|---|---|---|
| `gesture_cnn_raw_live` | 1.012 | 0.026 | 11081 | 11726 | 40.5 | 79 |
| `gesture_cnn_raw_replay` | 0.722 | 0.013 | 10543 | 11141 | 38.5 | 79 |
| `gesture_cnn_fir_live` | 1.189 | 0.016 | 12459 | 13556 | 45.0 | 80 |
| `gesture_cnn_fir_replay` | 1.590 | 0.020 | 10916 | 11855 | 39.0 | 80 |
| `gesture_cnn_iir_live` | 0.376 | 0.016 | 14409 | 16995 | 44.5 | 163 |
| `gesture_cnn_iir_replay` | 0.517 | 0.023 | 12880 | 15261 | 38.5 | 163 |
| `gesture_snn_raw_live` | 1.494 | 0.009 | 8812 | 10170 | 20.0 | 1 |
| `gesture_snn_raw_replay` | 1.706 | 0.028 | 8260 | 9585 | 18.0 | 1 |
| `gesture_snn_fir_live` | 1.214 | 0.022 | 10177 | 12000 | 24.5 | 2 |
| `gesture_snn_fir_replay` | 1.278 | 0.016 | 8634 | 10299 | 18.5 | 2 |
| `gesture_snn_iir_live` | 0.470 | 0.015 | 12227 | 15478 | 24.0 | 85 |
| `gesture_snn_iir_replay` | 0.592 | 0.009 | 10711 | 14278 | 18.0 | 85 |

These are fully routed, post-implementation figures for the integrated
projects; the standalone FIR Compiler qualification remains in section 11.2
and the standalone HLS IP results in section 10.

### 11.4 Phase 3 PL simulation evidence

`scripts/run_phase3_sim.py` builds and runs ten integration testbenches
against the frozen filter/ring/control RTL and real dataset slices, comparing
bit-exactly with `ml/filters.py::fir_fixed`/`IIRFixed` and checking
handshakes, wrap, stalls, malformed IIR frames and filter preload:

`tb_gesture_axi_ctrl`, `tb_gesture_replay_source`, `tb_gesture_ring_writer`,
`tb_gesture_fir_filter`, `tb_gesture_iir_filter`, `tb_gesture_live_source`,
`tb_gesture_core_raw`, `tb_gesture_core_fir_replay`,
`tb_gesture_core_iir_replay`, `tb_gesture_core_fir_live`.

All ten testbenches pass (2026-12-24); results are collected in
`results/sim/phase3_summary.{json,md}` (logs in `results/sim/logs/`),
including the FIR Compiler MIF check and vector row counts (25 FIR rows,
50 IIR rows, 8 live rows).

### 11.5 Handoff status

The Phase 3 handoff items in section 10 are resolved: packaged IPs are wired
into the twelve projects through SmartConnect, HLS master address spaces are
restricted to the model input BRAM, the FIR Compiler standalone
resource/timing report exists separately above, and board-level reset,
framing, handshakes, buffer boundaries, missing/malformed samples,
deterministic replay, live acquisition and end-to-end timing are exercised
by firmware/host tools and `host/verify_phase3_board.py`. All 12 variants
pass board verification on the PYNQ-Z2 (12/12, 8 or 9 tests per variant; see
`results/board/summary.{json,md}`), including 50 golden plus 5 boundary
vectors per variant, warm/cold/reset filter parity, malformed IIR frames,
ring wrap/overwrite, forced live filter-output/source stalls and 11 s live
captures. Remaining
Phase 4 completed the measurement campaign (`docs/14-phase4-plan.md`,
`docs/09-verification-and-results.md`): six-configuration exact-window board
accuracy and whole-recording replay parity (`results/phase4/accuracy/`),
still-board latency/throughput (`results/phase4/live/still/`),
drop/gap/framing accounting (`results/phase4/accounting/`), and
resource/power/timing (`results/phase4/resources/`). Active gesture,
incomplete-gesture, unknown-gesture and speed/orientation trials were not
performed (recorded as not measured).
