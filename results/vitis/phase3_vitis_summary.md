# Phase 3 Vitis firmware summary

Generated: 2026-12-26T00:10:03+00:00
Built images: 12

| Project | Model | Filter | Source | Variant ID | input_f | ELF bytes | Pass |
|---|---|---|---|---|---|---|---|
| `gesture_cnn_raw_live` | cnn | raw | live | `0x47530000` | 8 | 241260 | PASS |
| `gesture_cnn_raw_replay` | cnn | raw | replay | `0x47530010` | 8 | 241492 | PASS |
| `gesture_cnn_fir_live` | cnn | fir | live | `0x47530004` | 8 | 242056 | PASS |
| `gesture_cnn_fir_replay` | cnn | fir | replay | `0x47530014` | 8 | 241572 | PASS |
| `gesture_cnn_iir_live` | cnn | iir | live | `0x47530008` | 8 | 242088 | PASS |
| `gesture_cnn_iir_replay` | cnn | iir | replay | `0x47530018` | 8 | 241600 | PASS |
| `gesture_snn_raw_live` | snn | raw | live | `0x47530001` | 7 | 241372 | PASS |
| `gesture_snn_raw_replay` | snn | raw | replay | `0x47530011` | 7 | 241612 | PASS |
| `gesture_snn_fir_live` | snn | fir | live | `0x47530005` | 7 | 242176 | PASS |
| `gesture_snn_fir_replay` | snn | fir | replay | `0x47530015` | 7 | 241692 | PASS |
| `gesture_snn_iir_live` | snn | iir | live | `0x47530009` | 7 | 242208 | PASS |
| `gesture_snn_iir_replay` | snn | iir | replay | `0x47530019` | 7 | 241720 | PASS |

Each image is compiled against its own XSA and generated variant.h; outputs are under `results/firmware/<project>.elf` and `vitis/<project>_app/`.
