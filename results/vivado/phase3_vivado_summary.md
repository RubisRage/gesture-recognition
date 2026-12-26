# Phase 3 Vivado project summary

Generated: 2026-12-26T00:10:03+00:00
Stage: `full`; part `xc7z020clg400-1`; tool `Xilinx Vivado 2026.1`
Projects verified: 12 (full 12-variant matrix)

| Project | Model | Filter | Source | Ring1 | Pass | WNS (ns) | WHS (ns) | LUT | FF | BRAM | DSP |
|---|---|---|---|---|---|---|---|---|---|---|---|
| `gesture_cnn_raw_live` | cnn | raw | live | no | PASS | 1.012 | 0.026 | 11081 | 11726 | 40.500 | 79 |
| `gesture_cnn_raw_replay` | cnn | raw | replay | no | PASS | 0.722 | 0.013 | 10543 | 11141 | 38.500 | 79 |
| `gesture_cnn_fir_live` | cnn | fir | live | yes | PASS | 1.189 | 0.016 | 12459 | 13556 | 45 | 80 |
| `gesture_cnn_fir_replay` | cnn | fir | replay | no | PASS | 1.590 | 0.020 | 10916 | 11855 | 39 | 80 |
| `gesture_cnn_iir_live` | cnn | iir | live | yes | PASS | 0.376 | 0.016 | 14409 | 16995 | 44.500 | 163 |
| `gesture_cnn_iir_replay` | cnn | iir | replay | no | PASS | 0.517 | 0.023 | 12880 | 15261 | 38.500 | 163 |
| `gesture_snn_raw_live` | snn | raw | live | no | PASS | 1.494 | 0.009 | 8812 | 10170 | 20 | 1 |
| `gesture_snn_raw_replay` | snn | raw | replay | no | PASS | 1.706 | 0.028 | 8260 | 9585 | 18 | 1 |
| `gesture_snn_fir_live` | snn | fir | live | yes | PASS | 1.214 | 0.022 | 10177 | 12000 | 24.500 | 2 |
| `gesture_snn_fir_replay` | snn | fir | replay | no | PASS | 1.278 | 0.016 | 8634 | 10299 | 18.500 | 2 |
| `gesture_snn_iir_live` | snn | iir | live | yes | PASS | 0.470 | 0.015 | 12227 | 15478 | 24 | 85 |
| `gesture_snn_iir_replay` | snn | iir | replay | no | PASS | 0.592 | 0.009 | 10711 | 14278 | 18 | 85 |

## Address map contract

- PS data space: model input BRAM `0x40000000`/8 KB, ring0 `0x40004000`/16 KB,
  model control `0x43C00000`/64 KB, `gesture_axi_ctrl` `0x43C10000`/4 KB;
  live filtered builds also map ring1 at `0x40008000`/16 KB.
- HLS master address space: only the model input BRAM at `0x40000000`/8 KB.
- All three regions are aligned to their range; 16 KB rings are at 16 KB-aligned bases.

Artifacts and named reports are under `results/vivado/<project>/`. Per-project details are in `results/vivado/phase3_vivado_summary.json`.

