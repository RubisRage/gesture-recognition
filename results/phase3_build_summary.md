# Phase 3 build and verification summary

Generated: 2026-12-26T00:10:04+00:00
Selected: 12 variant(s) (full 12-variant matrix)

| Project | Vivado | WNS ns | WHS ns | LUT | FF | BRAM | DSP | ELF | Board |
|---|---|---|---|---|---|---|---|---|---|
| `gesture_cnn_raw_live` | PASS | 1.012 | 0.026 | 11081 | 11726 | 40.500 | 79 | PASS | PASS (9/9) |
| `gesture_cnn_raw_replay` | PASS | 0.722 | 0.013 | 10543 | 11141 | 38.500 | 79 | PASS | PASS (8/8) |
| `gesture_cnn_fir_live` | PASS | 1.189 | 0.016 | 12459 | 13556 | 45 | 80 | PASS | PASS (8/8) |
| `gesture_cnn_fir_replay` | PASS | 1.590 | 0.020 | 10916 | 11855 | 39 | 80 | PASS | PASS (8/8) |
| `gesture_cnn_iir_live` | PASS | 0.376 | 0.016 | 14409 | 16995 | 44.500 | 163 | PASS | PASS (8/8) |
| `gesture_cnn_iir_replay` | PASS | 0.517 | 0.023 | 12880 | 15261 | 38.500 | 163 | PASS | PASS (9/9) |
| `gesture_snn_raw_live` | PASS | 1.494 | 0.009 | 8812 | 10170 | 20 | 1 | PASS | PASS (9/9) |
| `gesture_snn_raw_replay` | PASS | 1.706 | 0.028 | 8260 | 9585 | 18 | 1 | PASS | PASS (8/8) |
| `gesture_snn_fir_live` | PASS | 1.214 | 0.022 | 10177 | 12000 | 24.500 | 2 | PASS | PASS (8/8) |
| `gesture_snn_fir_replay` | PASS | 1.278 | 0.016 | 8634 | 10299 | 18.500 | 2 | PASS | PASS (8/8) |
| `gesture_snn_iir_live` | PASS | 0.470 | 0.015 | 12227 | 15478 | 24 | 85 | PASS | PASS (8/8) |
| `gesture_snn_iir_replay` | PASS | 0.592 | 0.009 | 10711 | 14278 | 18 | 85 | PASS | PASS (9/9) |

## Collected evidence

- Vivado: all_pass=True, address_maps_ok=True, variants in summary=12 (`results/vivado/phase3_vivado_summary.{json,md}`).
- Firmware: selected ELFs present/verified=True (`results/vitis/phase3_vitis_summary.{json,md}`, `results/firmware/`).
- Host tests: 7/7 passed=True (`host/results/tests.json`).
- Simulation: 10/10 passed=True (`results/sim/phase3_summary.{json,md}`).
- Board: summary_present=True, passed=True, covered=12/12, full_matrix=True (`results/board/summary.{json,md}`).

