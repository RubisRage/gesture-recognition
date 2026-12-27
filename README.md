# FPGA-Accelerated Hand-Gesture Recognition Using IMU Data: Comparing CNNs and SNNs

Second-attempt implementation of the course MiniProject (`MiniProject.pdf`), targeting a
Xilinx Zynq-7020 (PYNQ-Z2). The scope is the core ZYNQ system only: the Electrical
Engineering PCB task and the optional DFX bonus are intentionally excluded.

**Status: Phases 0-4 complete (2026-12-26), Phase 5 in progress** - dataset/protocol v1.1
including the own recorded sessions in training (`docs/02-dataset-and-protocol.md`),
FIR/IIR filters (`docs/03-fir-iir-filters.md`), retrained 1D DS-CNN and SNN software
baselines with bit-exact class-style fixed-point references (`docs/04-cnn.md`,
`docs/05-snn.md`), frozen six-model exports (`ml/weights/`), validation-only filter
selection (FIR) and one post-freeze held-out test evaluation are complete. Phase 0
(scaffolding, provenance, Python environment, tool verification) and the
own-recording tooling (`docs/11-recording-session-guide.md`) are complete. Phase 2
(HLS accelerators, `docs/06-fpga-implementation.md`) and Phase 3 (12 integrated
ZYNQ systems, bare-metal firmware, host tests and board verification,
`docs/08-build-and-run.md`) are complete. Phase 4 (verification and measurement
campaign: `docs/14-phase4-plan.md`, `docs/09-verification-and-results.md`,
evidence in `results/phase4/`) is complete: six-configuration exact-window board
accuracy and replay parity, still-board live validation, timing distributions,
accounting campaign and resource/power estimates; active gesture trials and
energy were not measured (see `docs/09` section 9). Phase 5 is in progress: the
live demo UI is in place (`host/live_demo.py`, see `docs/08-build-and-run.md`
section 6.1) and the validation-only SNN encoding-threshold trade-off study is
complete (`docs/05-snn.md` section 12.2, `results/phase5/snn_tradeoff/`); the
CNN-vs-SNN comparison doc `docs/10`, the demonstration video and the final
report remain. The per-item report checklist with documentation links is
`docs/15-report-checklist.md`.

## System in one line

IMU (LSM6DSO32 on Pmod B, SPI) -> PL FIR/IIR filtering (streaming) -> PS normalization and
windowing -> PL CNN or SNN inference -> PS UART output. Six configurations are evaluated
on identical held-out recordings: CNN and SNN x raw / FIR / IIR.

## Repository map

| Path | Contents |
|---|---|
| `MiniProject.pdf` | Assignment specification. |
| `docs/` | Design decisions, documentation index, provenance (start at `docs/00-overview.md`). |
| `dataset/` | Self-contained copy of the provided dataset (`alessandro_project/DATA`); `dataset_recorded/` holds the own recorded sessions `session_ruben` and `session_aitor` (protocol v1.1 train-only data). |
| `recording/` | Standalone recorder for own recordings: legacy acquisition bitstream, bare-metal recorder firmware, Vitis build, programming scripts, host protocol and guided session; guide in `docs/11-recording-session-guide.md`. |
| `ml/` | Python: data protocol, filter design, training, fixed-point references, results. |
| `hardware/rtl/` | VHDL modules (`assignment_1` acquisition modules + new small modules). |
| `hardware/tb/` | VHDL testbenches. |
| `hardware/hls/` | Vitis HLS workspace: HLS components `iir_filter`, `cnn_accel`, `snn_accel` (C++ sources, testbenches, `hls_config.cfg`, packaged IP). |
| `hardware/vivado/` | Vivado build script (`build_variant.tcl`) and the 12 generated Phase 3 projects (`projects/<variant>/`: `.xpr`, `.bd`, sources); bitstreams, XSAs and reports are copied to `results/vivado/`. |
| `hardware/constraints/` | PYNQ-Z2 pinout and IMU SPI constraints. |
| `vitis/` | Vitis 2026.1 embedded workspace: 12 per-variant platform/application component pairs (`gesture_<variant>_{platform,app}`) and the shared bare-metal firmware sources (`vitis/firmware/`). |
| `host/` | PC-side Python serial client, evaluation and live-demo scripts. |
| `scripts/` | Build, export and board-programming scripts. |
| `results/` | Board logs, timing measurements, synthesis/implementation reports; `results/phase4/` holds the Phase 4 measurement campaign evidence and summary; `results/phase5/snn_tradeoff/` holds the validation-only SNN encoding-threshold trade-off evidence. |
| `.venv/` | Local Python 3.12 virtual environment (not part of the deliverable sources). |

### Tool workspaces

`hardware/hls/` and `vitis/` are two separate Vitis 2026.1 workspaces, so each
opens directly in the Vitis GUI. HLS components (which produce the PL IPs for
the block design) live with the hardware sources in `hardware/hls/`; the
`vitis/` workspace holds the 12 per-variant platform/application component
pairs (`gesture_<variant>_{platform,app}`) built from the generated XSAs, next
to the shared bare-metal firmware sources in `vitis/firmware/`. Build order:
`hardware/hls` (IPs) -> `hardware/vivado` (12 projects: BD, bitstream, XSA in
`hardware/vivado/projects/<variant>/`) -> `vitis` (platform, firmware ELF in
`results/firmware/`). Logs and reports are collected under `results/`.

## Environment

- Python: `.venv/bin/python` (3.12); recreate with
  `python3 -m venv .venv && .venv/bin/pip install -r requirements.txt`.
  Verified imports: torch 2.16.0+cpu, snntorch 1.0.0, numpy, scipy, scikit-learn,
  pandas, matplotlib, pyserial.
- Xilinx tools (installed outside the repo): Vivado v2026.1 and Vitis v2026.1 at
  `~/tools/xilinx-sdu/2026.1/`. Source `Vivado/settings64.sh` or `Vitis/settings64.sh`.
  HLS is driven through the Vitis 2026.1 HLS flow (`vitis-run`, Vitis Python API).
- Board: PYNQ-Z2, UART on `/dev/ttyUSB1` (not attached/present during the Phase 0 check on
  2026-12-22; recheck when the board is connected).

## Documentation

Start at [`docs/00-overview.md`](docs/00-overview.md). File origins and hashes are in
[`docs/provenance.md`](docs/provenance.md).
