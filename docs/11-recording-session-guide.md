# 11 - Recording Session Guide (substep 1.2.1)

Status: **substep 1.2.1 complete** (2026-12-22): hardware package assembled,
recorder firmware built and smoke-tested on the board, host tools written and
unit-tested (10/10), this guide written. Two production `train_pool` sessions
(`session_ruben`, `session_aitor`, 150 clips each) have since been recorded and
integrated into protocol v1.1 training only (section 8, updated 2026-12-24).

This document tells you everything needed to record additional gesture clips
with this project's own PYNQ-Z2 board: what the recordings are for, how to set
up and program the board, how to run the guided session, what the quality rules
mean, how to react to each warning, what is saved where, and how the data will
be used later.

Tooling summary: `recording/README.md`. Code: `recording/firmware/`,
`recording/host/`, `recording/build_recorder.py`, `recording/program_recorder.*`.
Tests: `recording/host/test_recorder_host.py` -> `recording/host/results/tests.json`.

## 1. Purpose and scope

The provided dataset has 4 users (john, blanka, chris train/val; igor reserved
test) and was recorded on a different board. The own recordings are additional
data with two possible roles:

| Role (`--role`) | Use | Rules |
|---|---|---|
| `train_pool` | May later be added to the training split to enlarge the training set (protocol extension, see section 8). | Never used as validation or test. Any number of sessions. |
| `own_test` | Reserved for a final evaluation on our own board/user, separate from the dataset test user. | **One** session only, recorded on a **different day** with the sensor re-mounted. Never used for training, design decisions or tuning. |

With protocol v1.1 (`ml/data.py`, implemented 2026-12-24), `train_pool`
sessions present under `dataset/dataset_recorded/` are included in the
**training split only** and the training normalization statistics and
train/val/test window layout are rebuilt accordingly (see section 8 and
`docs/02-dataset-and-protocol.md`). The converted dataset recordings, the
validation user chris and the test user igor are unchanged. `own_test` sessions
remain separate from training and model selection.

## 2. Hardware setup

```
PYNQ-Z2  --USB (JTAG)-->  PC /dev/ttyUSB0     (programming via xsdb)
         --USB (UART)-->  PC /dev/ttyUSB1     (host protocol, 921600 8N1)
         Pmod B       -->  IMU module (LSM6DSO32, SPI, WHO_AM_I = 0x6C)
```

1. Put the PYNQ-Z2 in JTAG boot mode (JP4/JP5 = JTAG as used in assignment_1)
   and connect both USB cables to the PC.
2. Plug the Pmod IMU into **Pmod B** (same pins as the `assignment_1` constraints
   `hardware/constraints/pynq_z2_imu_spi.xdc`).
3. Check the devices: `/dev/ttyUSB0` (JTAG) and `/dev/ttyUSB1` (UART) must exist.
4. Hold the Pmod so that its orientation relative to the hand stays the same in
   every clip and every session (section 5.3).

### 2.1 What the recorder bitstream is

For recording we reuse **unmodified** the first attempt's bitstream
(`recording/hw/design_1_wrapper.bit`, copied from `../assignment_final_cutre`;
provenance in `docs/provenance.md`). It contains the complete legacy IMU
acquisition chain (`spi_master` -> `imu_controller` -> `imu_data_writer`, AXI
GPIO handshake at `0x41200000`, AXI BRAM at `0x40000000`) plus the legacy
filter/inference IPs, which the recorder firmware simply never uses. Only the
PS software is new (`recording/firmware/recorder_fw.c`). The final system
bitstreams are built in Phase 3 and are not involved here.

### 2.2 IMU identity and count scale (important)

The IMU module is an **LSM6DSO32** (not LSM6DSO; both have WHO_AM_I = 0x6C).
The legacy bitstream configures it as follows:

| Register (legacy bitstream) | LSM6DSO32 setting | Scale | Converted dataset convention | Match |
|---|---|---|---|---|
| `CTRL1_XL = 0x48` | FS_XL = `10` -> **+-8 g** | **4096 counts/g** | +-4 g, **8192 counts/g** | **no - accel x2 needed** |
| `CTRL2_G = 0x44` | FS_G = `01` -> +-500 dps | 0.0175 dps/count | +-500 dps, 0.0175 dps/count | yes |
| `CTRL3_C = 0x44` | BDU + IF_INC | - | - | - |

Evidence: datasheet LSM6DSO32 (`FS_XL`: 00 = +-4 g, 01 = +-32 g, 10 = +-8 g,
11 = +-16 g; sensitivity at +-8 g = 0.244 mg/LSB = 4096 counts/g). Measured on
the board at rest: accel magnitude 4116 counts (std 3.7), which is 1.005 g only
at 4096 counts/g (it would be 0.50 g at 8192 counts/g). The original recording
board wrote `CTRL1_XL = 0x40` -> FS_XL = `00` = +-4 g = 8192 counts/g (the
`dataset/dataset_tools` converter notes), which agrees with the dataset scale.
The legacy bitstream's own comment says "+-4 g" but the value 0x48 selects
+-8 g on this chip.

**Handling (implemented in the host, `record_session.py`):** after every capture
the host multiplies the accelerometer columns by **2 with int16 saturation**
before validation and before writing the CSV (`to_dataset_counts()`). For
|a| <= 4 g this is bit-identical to the original +-4 g board's count output;
beyond +-4 g it clips at the int16 rail, i.e. the same clip point as the
original board. The gyro is unchanged. The session manifest records this in
`counts_scale` and every clip in `metrics.accel_scale` / `metrics.accel_clipped`.
If you ever record with a bitstream that already sets `CTRL1_XL = 0x40`, pass
`--accel-scale 1`.

Phase 3 consequence: our own system bitstream must set `CTRL1_XL = 0x40`
(+-4 g), `CTRL2_G = 0x44` (+-500 dps), `CTRL3_C = 0x44` so the hardware output
is directly in dataset counts and the firmware needs no scaling. (The
`assignment_1` default `imu_ctrl.vhd` uses `CTRL2_G = 0x40` = +-250 dps; the
generic values will be overridden in Phase 3.)

## 3. Recorder firmware and host protocol

### 3.1 UART binary protocol (`recording/firmware/protocol.h`)

Host -> board request: `[0xA5][cmd u8][len u16 LE][payload]`.
Board -> host response: `[0x5A][cmd u8][status u8][len u16 LE][payload][crc16 u16 LE]`,
CRC-16/XMODEM over `cmd, status, len, payload`. Status codes: 0 OK, 1 CRC error,
2 unknown command, 3 bad parameter, 4 wrong state. All multi-byte fields are
little-endian.

| Cmd | Name | Request payload | Response payload |
|---|---|---|---|
| `0x01` | PING | none | `rec_ping_t` (20 B): magic `0x31434552`, version `0x0100`, fs 104, n_ch 6, period_us 9615, build_id, features |
| `0x10` | REC_START | `duration_ms` u32 (1..600000) | `rec_ack_t` (12 B), then streaming, then summary |
| `0x11` | REC_STOP | none | - (capture ends with a summary, stop_reason = 1); ERR_STATE if idle |
| `0x30` | SAMPLE | - | `rec_sample_t` (20 B): seq u32 (tick index), t_us u32 (since capture start), gx gy gz ax ay az i16 counts |
| `0x31` | REC_SUMMARY | - | `rec_summary_t` (64 B, 16 x u32): duration_ms, stop_reason (0 = duration elapsed, 1 = host stop), n_ticks, n_samples, n_dropped, n_poll_timeouts, n_skipped_ticks, n_overruns, n_sched_late, max_late_us, mean_period_us, min_period_us, max_period_us, n_period_pairs, elapsed_ms, reserved |
| `0x32` | DROP | - | `rec_drop_t` (8 B): seq u32, count u32 (announces missing tick(s)) |

### 3.2 Firmware behaviour (`recording/firmware/recorder_fw.c`)

- Pacing: global timer at 104 Hz (period = ticks-per-second / 104, 3,125,000
  ticks = 9615 us on this platform). `next_tick += period` keeps the long-term
  rate exact; `t_us` is the timer value at capture of the sample.
- Per tick the PS pulses the AXI GPIO `start_poll` and waits (timeout 2 ms) for
  `poll_done`, then reads the 3 BRAM words (gx|gy<<16, gz|ax<<16, ay|az<<16),
  clears the GPIO and sends one SAMPLE frame (raw board counts, before the host
  accel x2 conversion).
- Counters: `n_poll_timeouts` = IMU did not answer within 2 ms (sample dropped,
  DROP sent, seq advances); `n_overruns` = main loop finished after the next
  tick was due -> the missed tick(s) are skipped, counted in `n_skipped_ticks`
  and `n_dropped`, one DROP frame with the skipped count is sent;
  `n_sched_late` = a tick started more than half a period late; `max_late_us`
  = worst lateness; period statistics are computed over consecutive captured
  samples.
- `stop_reason`: 0 when `duration_ms` elapsed normally; 1 when a REC_STOP
  request ended the capture early (host `stop()` / `abort_capture()`). The
  guided flow lets the duration elapse, so kept clips have stop_reason 0.
  `abort_capture()` (Ctrl+C during a clip) sends REC_STOP, drains frames until
  the summary and resynchronises the serial input.

### 3.3 Host tools

- `recording/host/recorder_proto.py`: constants, CRC, `FrameParser` (resync on
  junk/bad CRC), struct unpackers, `RecorderClient` (`ping`, `capture`,
  `stop`, `abort_capture`, context manager), `write_recording_csv`.
- `recording/host/record_session.py`: guided session (section 5), validation
  (section 6), manifest (section 7), `--check` / `--check-capture` (section 4),
  `--delete-label` / `--delete-clips` to remove clips for re-recording
  (section 5.5).
- `recording/host/test_recorder_host.py`: 10 unit tests against `protocol.h`, a
  simulated board and synthetic signals (protocol constants match, CRC
  reference, framing/parser resync, struct sizes, CSV round-trip through
  `ml/data.py`, validation hard/soft rules, accel x2 conversion, capture flow
  with an announced drop, abort/resync, clip deletion and resume queue).
  Result file: `recording/host/results/tests.json` (10/10 passed, 2026-12-23).

## 4. Build, program and check

Run everything from the repository root.

```bash
# 1. (only after editing firmware/*) rebuild the ELF:
source ~/tools/xilinx-sdu/2026.1/Vitis/settings64.sh
vitis -s recording/build_recorder.py
#    -> recording/vitis/recorder_platform/... , recording/vitis/recorder_app/build/recorder_app.elf

# 2. program PL and start the firmware on the board:
recording/program_recorder.sh
#    xsdb: reset system -> fpga -file design_1_wrapper.bit -> ps7_init -> dow recorder_app.elf -> con
#    ends with: RECORDER BOARD PROGRAMMED (UART /dev/ttyUSB1, 921600 baud)

# 3. check link + short test capture:
.venv/bin/python recording/host/record_session.py --check --check-capture 2
```

`program_recorder.sh` sources Vitis `settings64.sh` itself (`XILINX_ROOT`
overrides the install path). The host port defaults to `/dev/ttyUSB1`
(`REC_PORT` overrides it), 921600 baud. Re-programming is needed after every
power cycle.

Verified on the board (2026-12-22):

| Check | Result |
|---|---|
| PING | magic `0x31434552` ("REC1"), version `0x0100`, build `20261222`, fs 104, n_ch 6, period_us 9615 |
| 1.5 s capture | 155 samples, seq contiguous, 0 dropped / 0 poll timeouts / 0 overruns / 0 skipped, mean period 9614 us (min 9614, max 9616) |
| Accel at rest | raw 4116 counts -> dataset scale 8232 counts = 1.005 g (8192 counts/g) |
| Gyro at rest | counts mean about [-9.5, 11.0, -53.2] = 0.96 dps offset; per-sample noise about 1-1.5 counts |
| Drift note | the IMU ODR (independent oscillator) is slightly slower than the PS 104 Hz poll clock, so roughly 5% of consecutive rows can be identical (207 rows in a 2 s test capture: 11 repeated values) - normal, not a drop |

## 5. Running the experiment

### 5.1 Command

```bash
# quick session, 20 clips per class (100 clips, about 15-20 min):
.venv/bin/python recording/host/record_session.py --user <name> --role train_pool --per-class 20

# full session, 60 clips per class (300 clips, about 45-55 min);
# split into two sessions if tired (use --session-id to name them):
.venv/bin/python recording/host/record_session.py --user <name> --role train_pool --per-class 60

# reserved own-board test session (different day, sensor re-mounted):
.venv/bin/python recording/host/record_session.py --user <name> --role own_test --session-id 20261223 --per-class 20
```

Options: `--session-id` (default: today's date `YYYYMMDD`), `--per-class` (60),
`--labels` (default all five, order handled by the script: shuffled rounds of
the five labels), `--gesture-dur` 4.0 s, `--idle-dur` 3.0 s, `--out-root`
(default `dataset/dataset_recorded`), `--accel-scale` (2), `--note`, `--no-beep`.

Keep `--gesture-dur`/`--idle-dur` at their defaults for every session. Do not
change the `--user` name between sessions of the same person: the user folder
`session_<user>` holds the manifest; sessions are identified by `--session-id`
inside it. Re-running the same command with the same `--user` and
`--session-id` resumes the unfinished clips (already saved clips count toward
`--per-class`; the role of an existing session cannot be changed).

A good plan: 2 `train_pool` sessions on 2 different days of 30/class each (or
1 session of 60/class), plus 1 `own_test` session (20/class, separate day,
sensor re-mounted). At least 20/class per session keeps all classes balanced.

### 5.2 Clip lengths

| Label | Capture length | Content |
|---|---|---|
| circle, square, triangle, stroke | 4.0 s | ~0.5 s still + gesture 1.5-2.0 s + remainder still |
| idle | 3.0 s | still the whole time |

The 4.0 s gesture clip gives the lead-in and tail that the protocol's
segmentation expects (`no_lead_in` / `no_tail` warnings below) and leaves room
for slightly slower gestures.

### 5.3 Gesture definitions (same as `INSTRUCTIONS` in `record_session.py`)

| Label | Motion |
|---|---|
| circle | Draw a circle ~15-20 cm in diameter, clockwise, starting at the top. One full revolution, steady speed, ~1.5-2.0 s. |
| square | Draw a square ~15 x 15 cm, clockwise, starting at the top-left corner. One full outline, straight edges, sharp corners, ~1.5-2.0 s. |
| triangle | Draw a triangle with ~15 cm sides, clockwise, starting at the top vertex. One full outline, straight edges, ~1.5-2.0 s. |
| stroke | Move in one straight horizontal line ~15-20 cm, left to right, and return to the start along the same line, ~1.5-2.0 s. |
| idle | Hold the sensor still in the same position. Do not move or rotate the hand, 3.0 s. |

These match the dataset labels (the dataset does not document the exact motion;
these are the natural readings of the class names and were fixed in docs/02).
The motion is the motion of the **sensor**, not of the fingertips: hold the
Pmod rigidly and move your whole hand/arm along the shape in the air at a
steady speed. The dataset does not document sensor mounting: pick one
convention and keep it for **all** sessions and users - e.g. the Pmod taped on
the back of the hand, stiff side down, USB cable toward the arm, long axis
along the middle finger - and write it in `--note "mounting: ..."`. Do not
change the hand (left/right), grip, mounting or seating between `train_pool`
and `own_test` sessions; for `own_test`, re-attach the Pmod (different day) so
the test does not repeat the exact same mounting. The training augmentation
(rotation, train-only) makes the classifier robust to orientation, but the
data should still be recorded cleanly.

### 5.4 Step-by-step clip procedure

1. The script shows the label and its instruction. Read it; prepare.
2. Press **ENTER** to arm. The host waits 1 s ("Starting in 1 s...").
3. On **GO!** (printed and a terminal beep), stay still for about 0.5 s.
4. Perform the gesture once, smoothly, ~1.5-2.0 s, then hold still again until
   the capture ends (4.0 s total). Do not move between the beep and the end of
   the gesture unless the instruction says so (lead-in stillness is needed for
   the segmentation).
5. Idle clips: on GO simply keep the sensor still for the whole 3.0 s.
6. The script validates the clip and prints the metrics and flags (section 6).
7. Answer the prompt (ENTER keep / r redo / s skip / q quit; on a hard failure:
   r redo (default) / k keep anyway / s skip / q quit).
8. Next clip. The five labels come in shuffled rounds, so you cannot
   anticipate the next label; take a real pause between clips if the arm is
   getting tired.

### 5.5 Removing and re-recording clips (after a session)

If a clip (or a whole label) was recorded wrong and already kept, it can be
removed from the session and re-recorded later without touching the other
clips. `--delete-label` removes every kept clip of one or more labels (CSV
files and manifest entries); `--delete-clips` removes specific clips given as
`<label>/<label>_<NNN>.csv` or just `<label>_<NNN>`. `--dry-run` only lists
what would be removed. `--session-id` is required (it is not defaulted for
deletion).

```bash
# see what would be removed (no changes):
.venv/bin/python recording/host/record_session.py --user <name> --session-id <id> --delete-label stroke --dry-run
# remove all kept clips of a label from the session:
.venv/bin/python recording/host/record_session.py --user <name> --session-id <id> --delete-label stroke
# or remove only specific clips:
.venv/bin/python recording/host/record_session.py --user <name> --session-id <id> --delete-clips stroke/stroke_003.csv,stroke_012.csv
```

Then re-run the recording session with the same `--user`, `--session-id`,
`--role` and `--per-class`: the script plans the clips each label is still
missing and asks only for those (e.g. 30 `stroke` clips after deleting the
stroke label), continuing the same session. Numbering restarts at the lowest
free index when a label folder is emptied, or continues at max+1 otherwise.
The seeded round order of the remaining clips is the same as if the deleted
clips had never been recorded (the first `done[label]` occurrences of each
label in the session's shuffle are skipped).

Tips: be generous with redo - a redo costs 10 s. Do not try to "steer" the
gesture to avoid warnings; repeat it with the same natural style. If a warning
about drops appears repeatedly, stop the session (q) and check the board/USB
(section 9) instead of keeping bad clips. Ctrl+C during a capture aborts it
cleanly (the firmware is stopped and the host is resynchronised).

## 6. Validation rules and how to react

Validation uses the frozen protocol constants from `ml/data.py` (section 7 of
`docs/02-dataset-and-protocol.md`) on the dataset-scale counts.

**Hard flags (`FAIL`), the default answer is redo:**

| Flag | Meaning | Action |
|---|---|---|
| `empty` | no samples received | redo; if it repeats, check the board |
| `dropped_ticks:N` | firmware reported dropped ticks (DROP frame, poll timeout or overrun) | redo; repeat -> check board/USB |
| `non_monotonic_timestamps` | timestamps not increasing | redo; repeat -> restart board |
| `sample_count:N_vs_M` | sample count differs from `duration_ms * 104 / 1000` by more than max(5, 5%) | redo |
| `saturation` | any sample with abs(count) >= 32000 (dataset scale: accel near +-4 g, gyro near +-560 dps) | redo more gently; one isolated spike can still be kept |
| `idle_not_still:af` | idle clip active fraction > 0.05 (|gyro| > 15 dps after 5-sample smoothing) | redo the idle clip, keep still |
| `no_activity` | gesture clip has no active sample at all | redo with a clearer motion |

**Soft warnings (`warnings`), the clip can be kept:**

| Flag | Meaning | Advice |
|---|---|---|
| `overruns:N` | the main loop started a tick more than half a period late (a fully skipped tick is a hard `dropped_ticks` instead) | keep if no `dropped_ticks`; repeat -> check PC/USB load |
| `mean_period_us:X` | mean sample period outside 9000..10300 us | usually host/board load; redo if repeated |
| `accel_mean_g:X` | mean |accel| outside 0.80..1.20 g | keep if isolated; repeat -> check the IMU sits flat and still at start |
| `shorter_than_window` | fewer than 150 samples (W=150) | redo (clip too short, would be mirror padded) |
| `short_gesture:N` | active span < 120 samples (1.15 s) | redo, the motion was too brief |
| `long_gesture:N` | active span > 260 samples (2.5 s) | keep only if the gesture really was slower than 2.5 s; otherwise redo at ~1.5-2.0 s |
| `no_lead_in` | activity starts before 0.25 s after GO | redo: wait ~0.5 s after the beep before moving |
| `no_tail` | activity ends closer than 0.25 s to the clip end | redo: finish the gesture by ~3.0-3.5 s and stay still |
| `mostly_active:X` | active fraction > 0.75 | usually too long a gesture; keep if the motion is fine |
| `accel_clipped:N` | N accel samples hit the +-4 g int16 rail after the x2 conversion | keep unless frequent; it means accel > 4 g (same clip as the original board) |

`verdict` is `ok` when there are no hard flags, else `fail`. Kept clips with
soft warnings are marked in the manifest so they can be filtered later; hard
failures can still be kept manually (`k`) if you judge the clip good (e.g. one
dropped tick), but it is rarely worth it.

## 7. Files produced

```
dataset/dataset_recorded/
  session_<user>/
    recording_log.json                 manifest (all sessions of this user)
    <label>/<label>_<NNN>.csv          clips, NNN = 001, 002, ... per label
```

CSV format is identical to `dataset_converted`: header `time,seq,gx,gy,gz,ax,ay,az`;
`time` = measured time since capture start in seconds with 6 decimals
(`(t_us - t_us[0]) / 1e6`); `seq` = firmware tick index (contiguous 0..N-1 for
kept clips, because any gap is a hard failure); `gx gy gz ax ay az` = int16
counts in the dataset convention (accel x2 applied, gyro raw). Unlike the
dataset's synthetic `seq * 9615 us` time, `time` here is the measured capture
timestamp (same nominal grid, jitter of a few microseconds).

`recording_log.json`: `{"format": "recording_log v1", "user": ..., "sessions":
[ { "session_id", "user", "role", "started", "ended", "target_per_class",
"gesture_dur_ms", "idle_dur_ms", "firmware": {"version", "build_id"},
"counts_scale": {"accel": 2, "gyro": 1, "note"}, "note", "clips": [ {"file",
"label", "session_id", "captured_at", "verdict", "hard_flags", "soft_flags",
"n_samples", "duration_s", "metrics": {...}, "summary": {...}} ] } ] }`.
The manifest is rewritten atomically after every kept clip, so an interrupted
session keeps everything saved so far and can be resumed.

## 8. How the own recordings are used (protocol v1.1)

Own data is integrated through the documented protocol extension v1.1 in
`ml/data.py` and `docs/02-dataset-and-protocol.md` (implemented 2026-12-24):

- `train_pool` sessions are added to the **training split only** (same
  windowing, trimming and label rules as the dataset; own recordings are
  raw counts after the host accel x2 conversion, i.e. already in dataset
  counts). `dataset/dataset_recorded/session_ruben` and `session_aitor`
  (150 clips each, 30/class, 300 clips total) are included this way; sessions
  are discovered from their `recording_log.json` role.
- Training-only normalization statistics were recomputed on the combined
  training set (john + blanka + recorded aitor + ruben: 1280 clips, 257,274
  samples; never val/test).
- `own_test` sessions are evaluated **separately** from the dataset test user
  igor - reported as an additional, independent cross-board test set, never
  merged into training or model selection. No `own_test` session was present at
  the v1.1 freeze, so the held-out test evaluation remains igor (n = 2745
  windows).
- Validation stays the dataset val user chris; nothing from `own_test` is ever
  used for design decisions. The v1.1 split has train = john, blanka, aitor,
  ruben (4654 windows), validation = chris (2273), test = igor (2745), windows
  total 9672.

All Phase 1 models (CNN DS-CNN and SNN, raw/FIR/IIR) were retrained and frozen
under protocol v1.1. A future `own_test` recording can still be evaluated
separately against the frozen `ml/weights/` exports without touching training
or validation.

## 9. Troubleshooting

| Symptom | Likely cause / fix |
|---|---|
| `--check`: cannot open `/dev/ttyUSB1` or no reply | board not programmed after power-up (`recording/program_recorder.sh`); wrong port (`ls /dev/ttyUSB*`; JTAG = ttyUSB0, UART = ttyUSB1; `REC_PORT` overrides); UART cable not connected |
| ping timeout but port opens | firmware not running (re-program); board in wrong boot mode; another program holds the port (`lsof /dev/ttyUSB1`) |
| ping reports wrong fs/n_ch | ELF/bitstream mismatch: rebuild firmware (`vitis -s recording/build_recorder.py`) and re-program |
| repeated `dropped_ticks` | USB/cable noise, JTAG cable near the UART, PC CPU load, or the IMU not answering (check 3V3/GND on Pmod B); re-program the board; keep the cables short |
| `overruns` / `mean_period_us` warning | PC load during the capture (close other programs) or long USB cable; redo the clip |
| `accel_mean_g:~0.5` warning on every clip | you passed `--accel-scale 1` with the legacy +-8 g bitstream; use the default (2) |
| `accel_mean_g` far from 1.0 even with scale 2 | sensor mounted vertically/upside down is fine (magnitude is orientation independent); it means |a| differs: check the Pmod seating, or the sensor was moved during the clip |
| `accel_clipped` often | gestures with hard stops (>4 g); smooth the turns |
| `idle_not_still` | hand not still enough (threshold |gyro| > 15 dps for > 5% of the clip); relax the arm, redo |
| `no_activity` / `short_gesture` | motion too small or too slow for |gyro| > 15 dps; make the shape larger / faster, 1.5-2.0 s |
| `no_lead_in`, `no_tail` | wait ~0.5 s after the GO beep before moving, finish by ~3.0-3.5 s |
| script exits with "session already exists with role ..." | you changed `--role` for an existing `--user`/`--session-id`; use the same role or a new `--session-id` |
| want to delete a bad clip or label | `record_session.py --user <name> --session-id <id> --delete-clips <file>` (or `--delete-label <label>`, add `--dry-run` to preview), then re-run the session command to re-record the missing clips (section 5.5) |

## 10. Verification summary (2026-12-22)

- Firmware builds clean with Vitis 2026.1 (`vitis -s recording/build_recorder.py`,
  ELF `recording/vitis/recorder_app/build/recorder_app.elf`).
- Board smoke test: ping OK, 1.5 s capture 155 samples, 0 drops/overruns, mean
  period 9614 us; accel rest magnitude 1.005 g after the x2 conversion.
- Host unit tests: 10/10 (`recording/host/test_recorder_host.py`, results in
  `recording/host/results/tests.json`).
- Interactive flow smoke test (temp output dir, 2.0 s idle clip, sensor at rest):
  207 samples, fs 104.0 Hz, mean period 9614 us, active fraction 0.000, gyro RMS
  1.0 dps, accel mean 1.005 g, verdict ok, CSV + manifest written correctly.
- Production recordings: to be performed by the user with sections 4-7.
