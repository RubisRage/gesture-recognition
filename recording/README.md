# Recorder for additional own recordings (substep 1.2.1)

Standalone tooling to record extra gesture clips with this project's own PYNQ-Z2
board, in the same CSV format as the converted dataset
(`dataset/dataset_recorded/session_<user>/<label>/<label>_<NNN>.csv`).
It does not touch the frozen protocol v1.0 artifacts (`ml/splits.json`,
`ml/norm_stats.json`); the recordings are optional extra data (see
`docs/11-recording-session-guide.md` for the experiment procedure).

## Files

| Path | Purpose |
|---|---|
| `hw/design_1_wrapper.bit`, `hw/design_1_wrapper.xsa` | Legacy first-attempt bitstream + XSA, used only as the IMU acquisition recorder (see `docs/provenance.md`). |
| `firmware/protocol.h` | UART binary protocol constants and structs (shared contract with the host). |
| `firmware/recorder_fw.c` | Bare-metal recorder firmware: PING, timed capture at 104 Hz, SAMPLE/DROP streaming, REC_STOP, REC_SUMMARY. |
| `build_recorder.py` | Vitis Python build of the recorder platform + app into `recording/vitis/`. |
| `program_recorder.sh` / `program_recorder.tcl` | Program PL + download and start the ELF via xsdb. |
| `host/recorder_proto.py` | Host protocol library: framing, CRC16-XMODEM, `RecorderClient`, CSV writer. |
| `host/record_session.py` | Guided interactive recording session with per-clip validation; `--delete-label` / `--delete-clips` remove clips from a session for re-recording. |
| `host/test_recorder_host.py` | Standalone unit tests (no board needed), results in `host/results/tests.json`. |
| `vitis/` | Build workspace produced by `build_recorder.py` (platform + ELF). |

## Commands

```bash
# rebuild the firmware ELF (only needed after changing firmware/*)
source ~/tools/xilinx-sdu/2026.1/Vitis/settings64.sh
vitis -s recording/build_recorder.py

# program the board (PL bitstream + ELF)
recording/program_recorder.sh

# check the link and run a short test capture (sensor may be still)
.venv/bin/python recording/host/record_session.py --check --check-capture 2

# quick recording session (e.g. 20 clips/class)
.venv/bin/python recording/host/record_session.py --user alice --role train_pool --per-class 20

# remove a mis-recorded label (or specific clips) from an existing session, then
# re-run the same session command to re-record only the missing clips
.venv/bin/python recording/host/record_session.py --user alice --session-id <id> --delete-label stroke --dry-run
.venv/bin/python recording/host/record_session.py --user alice --session-id <id> --delete-label stroke
.venv/bin/python recording/host/record_session.py --user alice --session-id <id> --delete-clips stroke/stroke_003.csv

# unit tests
.venv/bin/python recording/host/test_recorder_host.py
```

Environment: `REC_PORT` overrides the serial port (default `/dev/ttyUSB1`,
921600 baud); `XILINX_ROOT` overrides `~/tools/xilinx-sdu/2026.1`.

The recorder bitstream configures the LSM6DSO32 IMU at +-8 g for the
accelerometer, while the dataset counts are +-4 g (8192 counts/g). The host
therefore multiplies the accel counts by 2 with int16 saturation before
validating and saving (`--accel-scale 2`, default; use `--accel-scale 1` with a
+-4 g bitstream). Gyro is +-500 dps (0.0175 dps/count) in both and unchanged.

Full procedure, quality rules, file formats and troubleshooting:
`docs/11-recording-session-guide.md`.
