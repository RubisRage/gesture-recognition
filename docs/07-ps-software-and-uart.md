# 07 - PS Software, UART Protocol and Host Tools

Status: complete for Phase 3 (2026-12-24). Describes the bare-metal PS
firmware, UART command protocol, PL access paths, live/replay/direct modes,
timing and drop accounting, and the host client/verification tools.

## 1. Firmware structure and build

One C source tree in `vitis/firmware/` is compiled once per variant against its
XSA:

| File | Purpose |
|---|---|
| `gesture_fw.c` | UART framing/command dispatcher, PL control/mailbox/ring driver, window builder, live/replay sessions, direct inference, timing |
| `gesture_math.c/.h` | Bit-exact fixed-point normalization/quantization and SNN spike-encoder helpers shared with host reference |
| `gesture_proto.h` | Frozen packet/struct/register definitions with compile-time size asserts |
| `norm_constants.h` | Generated normalization mean/std tables from `ml/norm_stats.json` (`scripts/gen_firmware_assets.py`) |
| `variant_template.h` | Template for generated `variant.h` (model, filter, source, variant ID, input fractional bits, feature macros) |

`scripts/build_phase3_vitis.py` generates `variant.h`, creates/updates a
standalone Vitis platform/application for each XSA and copies the ELF to
`results/firmware/<project>.elf`. `VARIANT_MODEL` (0 CNN/1 SNN),
`VARIANT_FILTER` (0 raw/1 FIR/2 IIR), `VARIANT_SOURCE` (0 live/1 replay),
`VARIANT_HAS_FILTER`, `VARIANT_HAS_RING1`, `VARIANT_HAS_LIVE` and
`VARIANT_INPUT_F` select compile-time code paths and command gates. A raw
build compiles out filter control; replay compiles out live commands and vice
versa. No runtime dispatch chooses an alternative datapath.

Runtime setup (`main`): UART0 at 921600 8N1, global timer enable, read
`VARIANT_ID` from PL (`0x43C1_0000`), and if it matches `VARIANT_ID` in
`variant.h`, pulse `datapath_reset`, clear sticky status, set `DEBUG_CFG=0`
and program the model input window pointer registers (`input_win_1=0x40000100`,
`input_win_2=0`). A mismatched bitstream/ELF pair is detected rather than
run; commands return an error/state rather than touching the core.

## 2. PL access model

All PS/PL communication uses memory-mapped PL BRAM/AXI-Lite through the
SmartConnect (no DDR copy, no cache maintenance, no interrupts):

- Model input BRAM at `0x4000_0000`; window base `0x4000_0100`, 450 32-bit
  words, 64 guard words before and after.
- Ring0 at `0x4000_4000` and ring1 at `0x4000_8000` (live filtered only).
- Model HLS control at `0x43C0_0000`; per-window call writes `CTRL` bit0
  (`ap_start`) after setting the input window, polls `CTRL` bit1 (`ap_done`),
  checks `pred_out_ctrl` bit0 (`pred_out_ap_vld`), reads `pred_out` and
  logits (plus SNN `activity_out`/`enc_out`).
- PL control/status at `0x43C1_0000` (register map in `docs/13` section 5 and
  `docs/01` section 4.2).

`core_infer()` implements one inference: writes guard words and 900 int16
window words, executes an ARM `dsb`, starts the core and polls with a 1 s
timeout, reads results, rechecks guards and all window words, and fills
`gesture_result_t` (184 bytes) with variant/model/pred/logits[5],
activity[4], enc[50] (SNN), timing[8] and flags
(`guard_before`, `guard_after`, `window_modified`, `core_timeout`,
`pred_vld_missing`). Direct vector mode uses the same function on a
host-supplied q window.

## 3. UART protocol

Framing and CRC are reused from the recorder tools (`recording/host/`):

```
request  (host -> board): [0xA5][cmd:u8][status:u8=0][len:u16 LE][payload][crc16 LE]
response (board -> host): [0x5A][cmd:u8][status:u8][len:u16 LE][payload][crc16 LE]
```

- `len` counts payload bytes only; all multi-byte fields are little-endian.
- CRC-16/XMODEM (poly `0x1021`, init 0) covers the four header bytes
  (`cmd,status,len_lo,len_hi`) followed by payload, transmitted low byte
  first.
- Statuses: 0 OK, 1 ERR_CRC, 2 ERR_CMD, 3 ERR_PARAM, 4 ERR_STATE.
- Payload structs are naturally aligned with no padding; sizes are asserted
  both in C (`gesture_proto.h`) and Python (`host/gesture_proto.py`).
- Request payload lengths, parameter ranges and variant gating are checked;
  malformed/unsupported commands return the appropriate error frame.

Firmware identification: `PING` returns magic `0x31534547` ("GES1"), firmware
version `0x0100`, fs 104 Hz, 6 channels, period 9615 us, build id 20261224.
`INFO` returns variant/project id, model/filter/source ids, window=150,
hop=25, `input_f` (CNN 8, SNN 7), `has_ring1`, `has_filter`, `has_live`.

### 3.1 Command table

| Cmd | Name | Variants | Payload / response |
|---|---|---|---|
| 0x01 | `PING` | all | empty / `gesture_ping_t` (20 B) |
| 0x02 | `INFO` | all | empty / `gesture_info_rsp_t` (80 B) |
| 0x03 | `STATUS` | all | empty / 20 x u32 register image `0x00..0x4C` (80 B) |
| 0x04 | `STATUS_CLEAR` | all | empty / empty; clears sticky flags |
| 0x05 | `SCRATCH` | all | u32 / `reg_rw_rsp_t` (8 B: value,status) |
| 0x06 | `CTRL` | all | u32 mask bits 0,1,2,5 (`CTRL` reserved bits rejected; filter bits rejected in raw) / `reg_rw_rsp_t` |
| 0x07 | `DATAPATH_RESET` | all | u32 warm (0/1; warm rejected in raw; replay rejects while active) / `reg_rw_rsp_t` |
| 0x10 | `RING_READ` | all | `ring_read_req_t` (12 B: ring 0/1, start_seq, count 1..128) / 24 B header + count x 16 B `ring_sample_t` |
| 0x20 | `MAILBOX_PUSH` | replay only | N x `mb_sample_t` (12 B, N 1..128; requires active session) / 64 B header + predictions records (200 B header + 1800 B q each) |
| 0x21 | `FILTER_CTRL` | non-raw | u32 bits filter_en/warm/reset / `reg_rw_rsp_t`; preserves source/ring stall bits |
| 0x22 | `DEBUG_CFG` | IIR only | u32 mode 0/1/2 / `reg_rw_rsp_t` (readback masked) |
| 0x30 | `DIRECT_INFER` | all | `direct_infer_req_t` (1804 B: repeats 1..16 + 900 int16 q_cm) / repeats x `gesture_result_t` (184 B) |
| 0x40 | `START_LIVE` | live only | `live_start_req_t` (16 B) / `gesture_ack_t` (32 B), then stream of `LIVE_PRED` frames and final `LIVE_SUMMARY` |
| 0x41 | `LIVE_PRED` | live board->host | unsolicited; 216 B `live_pred_t` + optional 1800 B q when include_window flag set |
| 0x42 | `LIVE_SUMMARY` | live board->host | 96 B `gesture_summary_t` at end of live run |
| 0x43 | `STOP_LIVE` | live only | empty; accepted non-blockingly during a live run (returns ERR_STATE outside) |
| 0x50 | `START_REPLAY` | replay only | `replay_start_req_t` (16 B: flags warm/filter_en) / `gesture_ack_t` |
| 0x51 | `STOP_REPLAY` | replay only | empty / 96 B summary; requires active session |

Variant-specific commands return `ERR_CMD` in other variant classes, and
filter flag bits/control are rejected with `ERR_PARAM` in raw builds.
`MAILBOX_PUSH` in live builds and `START_LIVE`/`STOP_LIVE` in replay builds
return `ERR_CMD`.

## 4. Operating modes

### 4.1 Live (`START_LIVE`, live builds)

`live_start_req_t`: `duration_ms` 1..600000, `max_windows` (0 unlimited),
`flags`: bit0 include_window (attach 1800 B q window to each prediction),
bit1 warm, bit2 filter_en (filtered builds require filter_en=1; raw builds
reject warm/filter bits), `reserved` must be 0. Firmware resets datapath,
clears sticky status, latches warm, enables source (+ filter for filtered
builds), and returns an ack. It then runs a blocking loop until duration
expiry, `max_windows` reached, or a valid `STOP_LIVE` frame received (parsed
non-blockingly during the run). Each new ring0 sample is consumed in sequence
order; every 150-sample window (hop 25) is preprocessed, inferred and sent
as a `LIVE_PRED` frame; the last frame is `LIVE_SUMMARY` (96 B). On stop,
`CTRL` is cleared so rings/counters remain frozen for inspection.

Window builder (`wb_consume_ring`/`wb_feed`): reads ring slots in order,
validates `seq` before and after the payload, accumulates 150 samples
time-major, and on gap sets `n_gap_events`, adds `n_missing`, discards the
partial window (`n_windows_rejected`) and resynchronizes at the next valid
sequence. After a window is used, the buffer retains the last 125 samples
for the 25-sample hop. `n_windows_used == n_predictions` for completed
windows; rejected windows never produce a prediction.

### 4.2 Replay (`START_REPLAY`/`MAILBOX_PUSH`/`STOP_REPLAY`, replay builds)

`START_REPLAY` flags: bit0 warm, bit1 filter_en (required for filtered
builds; raw rejects nonzero flags). Firmware resets datapath, enables source
(+ filter) and waits for `mailbox_ready`. `MAILBOX_PUSH` carries 1..128 real
12-byte samples. For each sample firmware waits for `src_ready`
(`mailbox_ready`), writes `MBOX_W0..W2`, pulses `MBOX_PUSH`, waits for
`SRC_COUNT` to advance (or 100 ms timeout -> ERR_STATE), then waits until all
accepted samples reach ring0. It consumes ring0 in sequence order through the
same window builder/preprocessing/inference path, returning the new windows
and predictions in the response (each record = 200 B `replay_pred_hdr_t` +
1800 B q). The response header includes `n_accepted`, `n_predictions`,
current PL counters, totals and `pending_unread`. `STOP_REPLAY` freezes
`CTRL` and returns the 96 B summary. Repeat runs reset datapath and are
deterministic for identical host input and flags.

### 4.3 Direct vector mode (all builds)

`DIRECT_INFER` supplies a host-quantized channel-major q window (900 int16)
and `repeats` 1..16. The firmware writes guards + window to model input BRAM,
starts the core, checks guards/window integrity, reads results, and returns
one `gesture_result_t` per repeat. This exercises the actual HLS core and
integrated SmartConnect/model input path without ring/filter/UART
windowing, and is used for frozen golden and boundary vector parity and
back-to-back repeat checks.

## 5. Results, summaries and accounting

`gesture_result_t` (184 B): `variant_id`, `model`, `pred`, `logits[5]`,
`activity[4]` (SNN; zeros for CNN), `enc[50]` (SNN masks; zeros for CNN),
`timing[8]` (u32 us), `flags` (guard/window/core/pred-vld flags; zero on a
healthy inference). CNN logits are signed Q8.8 int16; SNN logits are int32
spike counts.

Summary (`gesture_summary_t`, 96 B) keys: `variant_id`, `duration_ms`,
`elapsed_ms`, `stop_reason` (0 duration, 1 max windows, 2 host), 
`n_samples_written` (ring0 write count), `n_samples_read`, `n_missing`,
`n_pending_unread`, `n_gap_events`, `n_windows_used`,
`n_windows_rejected`, `n_predictions`, `ring0_wrap_count`,
`ring1_wrap_count`, `ring1_write_count`, `src_count`, `src_drop_count`,
`filter_out_count`, `filter_err_count`, `status_final`, `ctrl_final`,
`first_seq_read`, `last_seq_read`, `reserved`.

Reconciliation rules used in tests:

- Raw build: `ring0_write_count == src_count == filter_out_count == 0` (filter
  fields zero); in live acquisition `src_count == n_samples_written` when no
  drops; filter builds `ring0_write_count == filter_out_count` and live
  filtered `ring1_write_count == src_count`.
- `n_samples_read + n_pending_unread == n_samples_written` when no gaps; each
  missing sequence increments `n_missing`; a gap or overwrite discards the
  partial window (`n_windows_rejected`); windows used each yield one
  prediction.
- Ring wrap: `RINGn_WRAP_COUNT` increments on each write to slot 0 after the
  first 1024 samples; the latest 1024 sequences remain valid.
- Filter malformed frames: `FILTER_ERR_COUNT` increments, framing sticky sets,
  output zero frame is written (so ring write/out counts stay aligned), and
  the next valid sample is unaffected.
- Live source backpressure with `ring_stall=1`: the source FIFO fills, new
  polls drop and increment `src_drop_count`; sequence numbers skip the
  dropped polls (gap visible); once unstalled, accepted samples are written
  with no duplicates. Note the live source resets `src_drop_count` when
  `src_en` is cleared, while the overflow sticky bit persists until
  `STATUS_CLEAR`; snapshot counters before clearing `src_en`.

### 5.1 Stage timing

`gesture_result_t.timing` indices: 0 `uart_rx` (request receive time for the
triggering command), 1 `ring_read` (accumulated ring-slot read cycles for
the window feeding the prediction, converted to us), 2 `win_prep`
(preprocessing+quantization), 3 `input_write` (guard/window BRAM writes +
barrier), 4 `core_exec` (HLS start-to-done poll, includes AXI input read and
model execution), 5 `result_read` (result loads + guard/window checks),
6 `uart_tx` (duration of the previous transmitted frame), 7 `total` (sum of
stages 1..5). PL filter timing: `FILTER_BUSY_CYCLES`,
`FILTER_LAST_LATENCY` at 100 MHz; `FILTER_OUT_COUNT` counts real output
frames (preload outputs are not counted).

## 6. Host client, references and tests

`host/` contains:

- `gesture_proto.py`: protocol constants, struct codecs, frame builder/parser
  (junk/CRC handling), status decoder, golden expected helpers.
- `gesture_client.py`: serial client (`GestureClient`, default
  `/dev/ttyUSB1`, 921600 baud) with ping/info/status/register helpers,
  ring read chunking, direct inference, `run_live` (streaming collection and
  optional timed stop), `replay_session`/`mailbox_push`/`start_replay`/
  `stop_replay`.
- `gesture_reference.py`: numpy fixed-point preprocessing reference
  (`preprocess_window`), SNN spike encoder reference (`encode_spikes_fixed`)
  and golden vector loaders from `ml/weights/golden/`.
- `test_gesture_host.py`: 7 standalone tests (framing/CRC parity with
  recorder, C/Python header parity, norm constants freshness, 192-window
  C-vs-Python preprocessing bit-exactness across conditions and scales, SNN
  encoder vs 150 golden vectors, struct round-trips, fake-board client
  flows). Writes `host/results/tests.json`.
- `verify_phase3_board.py`: board verification harness; programs variants via
  `scripts/program_phase3.sh`, runs base/core/filter/ring/live tests per
  variant, writes `results/board/<variant>.json` and merges
  `results/board/summary.{json,md}`.

Typical host usage:

```python
import sys
sys.path.insert(0, "host")
from gesture_client import GestureClient, live_flags, replay_flags
from gesture_reference import preprocess_window

with GestureClient("/dev/ttyUSB1") as g:
    print(g.ping()); print(g.info()); print(g.status())
    # direct golden vector
    q = ...  # int16 (6,150) channel-major
    print(g.direct_infer(q, repeats=2))
    # replay a recording (N,6 int16 time-major)
    r = g.replay_session(samples, flags=replay_flags(warm=True, filter_en=True))
    print(r["summary"])
    # live run for 5 s, collecting predictions
    r = g.run_live(5000, max_windows=0,
                   flags=live_flags(include_window=False, warm=True, filter_en=True))
    print(r["summary"])
```

Documentation of the recording-side protocol and dataset format is in
`docs/02-dataset-and-protocol.md` and `docs/11-recording-session-guide.md`.
