# Provenance of Files in This Repository

All files taken from other sources are copied into this repository so it is
self-contained. This table must be updated whenever a new external file is added.

## Copied files

| Source (outside repo) | Destination (in repo) | Notes |
|---|---|---|
| `../alessandro_project/DATA/` (entire folder, 88 MB) | `dataset/` | Verbatim copy of the provided dataset. Only this repository's `DATA` folder was used. |
| `../assignment_1/assignment_1.srcs/sources_1/new/imu_ctrl.vhd` | `hardware/rtl/imu_ctrl.vhd` | Original, unmodified (sha256 6976cc89bad48cad...). Entity `imu_controller`. |
| `../assignment_1/assignment_1.srcs/sources_1/new/spi_master.vhd` | `hardware/rtl/spi_master.vhd` | Original, unmodified (sha256 7d45e4d9ad24b2ea...). Entity `spi_master`. |
| `../assignment_1/assignment_1.srcs/sources_1/new/imu_data_writer.vhd` | `hardware/rtl/imu_data_writer.vhd` | Original, unmodified (sha256 d56593ae358c0f61...). Entity `imu_data_writer`. |
| `../assignment_1/assignment_1.srcs/sim_1/new/tb_imu_controller.vhd` | `hardware/tb/tb_imu_controller.vhd` | Original testbench (sha256 14cd23510281a19f...). |
| `../assignment_1/assignment_1.srcs/sim_1/new/tb_spi_master.vhd` | `hardware/tb/tb_spi_master.vhd` | Original testbench (sha256 5975bf2f3dbce6be...). |
| `../assignment_1/assignment_1.srcs/sim_1/new/tb_imu_data_writer.vhd` | `hardware/tb/tb_imu_data_writer.vhd` | Original testbench (sha256 b8413eddceceb417...). |
| `../assignment_1/assignment_1.srcs/constrs_1/imports/vhd and PYNQ-z2.xdc/const1.xdc` | `hardware/constraints/pynq_z2_imu_spi.xdc` | Original assignment_1 constraints (SPI on Pmod B, LEDs; sha256 3bcd53cc7d04c0f3...). |
| `../utils_vivado/PYNQ-Z2 v1.0.xdc` | `hardware/constraints/PYNQ-Z2_v1.0.xdc` | Original PYNQ-Z2 pinout template (sha256 1cd43254beece0f7...). |
| `../assignment_final_cutre/hardware/vivado/gesture_accel.runs/impl_1/design_1_wrapper.bit` | `recording/hw/design_1_wrapper.bit` | Unmodified bitstream of the first attempt (sha256 001132774c5ab5fc...), used only as the legacy IMU acquisition recorder for substep 1.2.1 (`docs/11`). |
| `../assignment_final_cutre/hardware/vivado/design_1_wrapper.xsa` | `recording/hw/design_1_wrapper.xsa` | Matching XSA (sha256 9a106f8116c11ec8...), used to build the standalone recorder platform. |

The VHDL files copied at Phase 0 are byte-identical to their assignment_1 originals.
Any later modification will be documented in `docs/06-fpga-implementation.md`, and the
modified file will be kept in `hardware/rtl/`.

## Dataset folder roles (`dataset/`)

`dataset/` is a verbatim copy of `../alessandro_project/DATA/`:

| Folder | Role |
|---|---|
| `dataset_converted/` | **Used for all work.** 1990 recordings across 4 sessions (`session_blanka`, `session_chris`, `session_igor`, `session_john`), 5 classes (`circle`, `idle`, `square`, `stroke`, `triangle`). CSV columns: `time,seq,gx,gy,gz,ax,ay,az`. Includes `manifest.csv` and `meta.json`. |
| `dataset_raw/` | Original recordings (2000 CSVs, columns `timestamp_us,btn,ax,ay,az,gx,gy,gz`) plus `dataset_imu_raw.zip`. Kept for provenance/reproducibility. |
| `dataset_tools/` | `convert_classmate_dataset.py` (converter v2) that produced `dataset_converted/`. |
| `dataset_converted_BAD_axgx_swap/` | Older buggy conversion (only ax/gx swapped). Kept for provenance only; **do not use**. |
| `small_square_dataset_Ale/` | Small extra single-user `square` dataset (not part of the main 4-user dataset); not used unless a later phase says otherwise. |
| `dataset/dataset_recorded/` (own data, not part of the DATA copy) | Own recordings from the substep 1.2.1 recorder (`docs/11`): `session_ruben` and `session_aitor` (`role=train_pool`, 150 clips each, 30/class) are included in the protocol v1.1 training split only; no `own_test` session present. |

Key facts recorded in `dataset/dataset_converted/meta.json` (details in docs/02):
- Converter v2: fixed a 1-column rotation in the source columns and rescaled gyro.
- Units: int16 counts; accel +-4 g (8192 counts/g); gyro rescaled to +-500 dps.
- Sampling: 104 Hz ODR with synthetic timestamps (9615 us); real rate about 102 Hz.
- No extra filtering except IMU internal anti-aliasing (accel LPF1 52 Hz, gyro LPF 33 Hz).
- 2000 files in, 1990 kept; 10 skipped, 1 malformed row dropped.

## Referenced but not copied (tools / references, not project sources)

- Xilinx Vivado/Vitis 2026.1 installation: `~/tools/xilinx-sdu/2026.1/`.
- Lecture 6 material (`~/Desktop/sdu-obsidian/Embedded Systems/Lecture 6/`) was read as
  reference for FIR Compiler IP usage; no file from it has been copied. If any code or
  file from it is adapted later, it will be copied into this repo and added here.
- The first attempt (`../assignment_final_cutre`) is otherwise not copied or used as a
  source in this repository; it served only as a reference for lessons learned. The two
  files under `recording/hw/` above are the only files taken from it; the recorder
  firmware and host tools in `recording/` were written for this repository (the first
  attempt's build/programming scripts were used as a pattern only).
- Own recordings produced by the recorder land in `dataset/dataset_recorded/` (project-own
  data, not from `alessandro_project/DATA`; created empty in substep 1.2.1).
