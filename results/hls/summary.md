# Phase 2 HLS verification and implementation summary

Generated: 2026-12-24T17:42:34+00:00  
Target: xc7z020clg400-1, clock 10 ns (100 MHz), Vitis/Vivado 2026.1 HLS flow.

## Verification

| Build | Kind | C-sim | C-sim evidence | Co-sim (quick subset) | Co-sim evidence | Deviations C-sim/Co-sim |
|---|---|---|---|---|---|---|
| `iir_filter` | filter iir | PASS | 3780 values / 0 mismatches | PASS | 3780 values / 0 mismatches | 0 / 0 |
| `cnn_accel_raw` | inference cnn raw | PASS | 50/50 vectors | PASS | 5/50 vectors | 0 / 0 |
| `cnn_accel_fir` | inference cnn fir | PASS | 50/50 vectors | PASS | 5/50 vectors | 0 / 0 |
| `cnn_accel_iir` | inference cnn iir | PASS | 50/50 vectors | PASS | 5/50 vectors | 0 / 0 |
| `snn_accel_raw` | inference snn raw | PASS | 50/50 vectors | PASS | 5/50 vectors | 0 / 0 |
| `snn_accel_fir` | inference snn fir | PASS | 50/50 vectors | PASS | 5/50 vectors | 0 / 0 |
| `snn_accel_iir` | inference snn iir | PASS | 50/50 vectors | PASS | 5/50 vectors | 0 / 0 |

C-sim covers all 50 golden windows per CNN/SNN condition (and all IIR vectors); quick co-sim covers 5 golden windows (one per class) + 5 boundary cases + 2 back-to-back calls per condition (IIR co-sim covers all framing/reset/warm-start vectors in the TB).

## IIR filter standalone resources and timing

| Build | LUT | FF | DSP | BRAM (eq. RAMB18) | BRAM tiles | URAM | SRL | Fmax est. (MHz) | Compile latency (cycles / µs) | Co-sim latency min/avg/max (cycles) | Post-syn (ns) | Post-route (ns) | WNS (ns) | TNS (ns) | WHS (ns) | Timing |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| `iir_filter` | 2137 | 3617 | 84 | 0 | 0 | 0 | 0 | 139.82 | 6196 / 61.96 | 16/30/32 | 8.341 | 9.392 | 0.608 | 0 | 0.098 | met |

Filter evidence is kept separate from inference. `BRAM (eq. RAMB18)` is the HLS P&R BRAM summary (RAMB18-equivalent units); `BRAM tiles` is the Vivado routed utilization count (RAMB36 tiles; 0 for IIR). Compile latency is HLS `csynth` worst-case; co-sim latency is the measured valid-operation latency at 100 MHz. µs = cycles / 100 at 100 MHz.

## CNN inference resources and timing

| Build | LUT | FF | DSP | BRAM (eq. RAMB18) | BRAM tiles | URAM | SRL | Fmax est. (MHz) | Compile latency (cycles / µs) | Co-sim latency min/avg/max (cycles) | Post-syn (ns) | Post-route (ns) | WNS (ns) | TNS (ns) | WHS (ns) | Timing |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| `cnn_accel_raw` | 4803 | 4229 | 82 | 65 | 32.5 | 0 | 165 | 136.99 | 200504 / 2005.04 | 195695/195695/195695 | 6.986 | 8.497 | 1.503 | 0 | 0.091 | met |
| `cnn_accel_fir` | 4812 | 4229 | 82 | 65 | 32.5 | 0 | 165 | 136.99 | 200504 / 2005.04 | 195695/195695/195695 | 6.986 | 8.953 | 1.047 | 0 | 0.071 | met |
| `cnn_accel_iir` | 4716 | 4185 | 82 | 65 | 32.5 | 0 | 166 | 136.99 | 200504 / 2005.04 | 195695/195695/195695 | 6.986 | 8.446 | 1.554 | 0 | 0.106 | met |

Inference tables use the same HLS P&R units; BRAM tiles = 32.5 tiles (15 RAMB36 + 35 RAMB18) for each condition. Latency includes the full one-window call (input load, all layers, head).

## SNN inference resources and timing

| Build | LUT | FF | DSP | BRAM (eq. RAMB18) | BRAM tiles | URAM | SRL | Fmax est. (MHz) | Compile latency (cycles / µs) | Co-sim latency min/avg/max (cycles) | Post-syn (ns) | Post-route (ns) | WNS (ns) | TNS (ns) | WHS (ns) | Timing |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| `snn_accel_raw` | 2574 | 2748 | 1 | 24 | 12 | 0 | 58 | 136.99 | 263386 / 2633.86 | 262685/262685/262685 | 7.505 | 8.324 | 1.676 | 0 | 0.098 | met |
| `snn_accel_fir` | 2572 | 2748 | 1 | 24 | 12 | 0 | 58 | 136.99 | 263386 / 2633.86 | 262685/262685/262685 | 7.505 | 8.103 | 1.897 | 0 | 0.07 | met |
| `snn_accel_iir` | 2571 | 2745 | 1 | 24 | 12 | 0 | 58 | 136.99 | 263386 / 2633.86 | 262685/262685/262685 | 7.505 | 8.705 | 1.295 | 0 | 0.071 | met |

SNN latency includes the PL spike encoder and all 50 temporal steps (three layers per step). The HLS compile estimate lists no DSP (spike-driven integer additions only), while placement/route maps 1 DSP48E1 in the input-load index pipeline.

## IP packages

| Build | Primary package | Component XML |
|---|---|---|
| `iir_filter` | `hardware/hls/iir_filter/build_syn/iir_filter.zip` | `hardware/hls/iir_filter/build_syn/hls/impl/ip/component.xml` |
| `cnn_accel_raw` | `hardware/hls/cnn_accel/build_raw/cnn_accel_raw.zip` | `hardware/hls/cnn_accel/build_raw/hls/impl/ip/component.xml` |
| `cnn_accel_fir` | `hardware/hls/cnn_accel/build_fir/cnn_accel_fir.zip` | `hardware/hls/cnn_accel/build_fir/hls/impl/ip/component.xml` |
| `cnn_accel_iir` | `hardware/hls/cnn_accel/build_iir/cnn_accel_iir.zip` | `hardware/hls/cnn_accel/build_iir/hls/impl/ip/component.xml` |
| `snn_accel_raw` | `hardware/hls/snn_accel/build_raw/snn_accel_raw.zip` | `hardware/hls/snn_accel/build_raw/hls/impl/ip/component.xml` |
| `snn_accel_fir` | `hardware/hls/snn_accel/build_fir/snn_accel_fir.zip` | `hardware/hls/snn_accel/build_fir/hls/impl/ip/component.xml` |
| `snn_accel_iir` | `hardware/hls/snn_accel/build_iir/snn_accel_iir.zip` | `hardware/hls/snn_accel/build_iir/hls/impl/ip/component.xml` |

Unit/interpretation notes: the HLS P&R resource summary reports BRAM in RAMB18-equivalent units (for CNN: 65 = 15 RAMB36 x 2 + 35 RAMB18); the Vivado utilization report counts 32.5 Block RAM tiles (23.21% of 140). HLS compile-estimate resources (in `resources.json`) are pre-implementation estimates and differ from placed/routed utilization. HLS `csynth` latency is the static worst-case bound (IIR includes the malformed-frame drain loop; valid-frame co-sim latency is bounded by measured min/avg/max).
