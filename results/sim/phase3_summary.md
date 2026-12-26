# Phase 3 simulation summary

Generated: 2026-12-24T20:44:09+00:00

- Vectors: FIR 25 rows, IIR 50 rows, live 8 rows; reference `ml/filters.py::fir_fixed, IIRFixed (bit-exact fixed point)`
- FIR IP MIF check: cached-PASS; config `cached`

| Testbench | Result |
|---|---|
| `tb_gesture_axi_ctrl` | PASS |
| `tb_gesture_replay_source` | PASS |
| `tb_gesture_ring_writer` | PASS |
| `tb_gesture_fir_filter` | PASS |
| `tb_gesture_iir_filter` | PASS |
| `tb_gesture_live_source` | PASS |
| `tb_gesture_core_raw` | PASS |
| `tb_gesture_core_fir_replay` | PASS |
| `tb_gesture_core_iir_replay` | PASS |
| `tb_gesture_core_fir_live` | PASS |
