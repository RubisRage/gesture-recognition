# 01 - System Architecture (Integrated ZYNQ System)

Status: complete for Phase 3 (2026-12-24). This document describes the
integrated PS/PL system built around the frozen Phase 2 cores. The frozen
integration contract is in `docs/13-phase3-plan.md`; HLS core internals and
register maps are in `docs/06-fpga-implementation.md`; firmware and host
protocol details are in `docs/07-ps-software-and-uart.md`.

## 1. Design principle: twelve single-purpose systems

There is no runtime model/filter/source switch, no live/replay mux and no
unused alternative path in any bitstream. Each of the twelve Vivado projects
fixes model, filter and sample source:

`gesture_{cnn|snn}_{raw|fir|iir}_{live|replay}`

The project name is reused for the bitstream, XSA, Vitis platform, firmware
ELF and result directory. Changing model, filter or source means loading a
different bitstream and its matching ELF. Firmware reads `VARIANT_ID` from PL
and refuses normal operation if it does not match the variant it was compiled
for.

| Project class | Source front end | Filter IP | Rings exposed to PS |
|---|---|---|---|
| `*_raw_live` | IMU/SPI live acquisition | none | ring0 = raw |
| `*_raw_replay` | PS mailbox | none | ring0 = raw |
| `*_fir_live` | IMU/SPI live acquisition | FIR Compiler 7.2 | ring0 = FIR, ring1 = raw |
| `*_fir_replay` | PS mailbox | FIR Compiler 7.2 | ring0 = FIR |
| `*_iir_live` | IMU/SPI live acquisition | HLS `iir_filter` | ring0 = IIR, ring1 = raw |
| `*_iir_replay` | PS mailbox | HLS `iir_filter` | ring0 = IIR |

Each project contains PS7, clock/reset generation, the selected PL wrapper,
one HLS accelerator (`cnn_accel_<filter>` or `snn_accel_<filter>`), one model
input BRAM, ring BRAM(s), the selected filter (if any), and one AXI
SmartConnect. Live projects additionally contain the 5 MHz `clk_wiz`, the
live source chain and the physical SPI/LED ports; replay projects contain the
PS mailbox and no IMU logic.

## 2. System block diagrams

### 2.1 Common PS/PL structure

```
             PYNQ-Z2 PS7 (Cortex-A9, 100 MHz FCLK0)
   +---------------------------------------------------------+
   | bare-metal firmware (vitis/firmware/gesture_fw.c)       |
   |  UART0 921600 8N1  <-> host PC                            |
   |  windowing -> normalization -> quantization -> inference |
   |  command dispatcher, ring reader, stage timers           |
   +-----------------------------+---------------------------+
                                 | M_AXI_GP0 (AXI4)
                   +-------------v-------------+
                   |   AXI SmartConnect        |
                   |  S00 = PS GP0             |
                   |  S01 = HLS m_axi_gmem     |
                   +---+----+----+----+--------+
                       |    |    |    |  (live filtered +ring1)
                       |    |    |    |
            +----------v+ +-v--+ | +--v-----------+
            | input BRAM| | HLS| | | ring0 BRAM   |
            | 0x40000000| |ctrl| | | 0x40004000   |
            | 8 KB      | |    | | | 16 KB        |
            +-----+-----+ +----+ | +------^-------+
                  ^              |        | port A write
                  | model m_axi  | +------+-------+
                  +--------------+ | gesture_pl_  |<--- source
                                   | <filter>_    |     (+ filter)
                                   | <source>     |
                                   +--------------+
                     0x43C10000 gesture_axi_ctrl (AXI4-Lite)
```

`SmartConnect` exposes the model input BRAM and rings to PS, the HLS control
port at `0x43C0_0000`, and `gesture_axi_ctrl` at `0x43C1_0000`. The HLS
`m_axi_gmem` master is a second SmartConnect slave and its address space
contains **only** the 8 KB model input BRAM; it cannot reach rings, control
registers or other peripherals. Fabric clock is 100 MHz from PS7 FCLK0 with
active-low peripheral reset (`proc_sys_reset`). The PS UART is PS UART0
(MIO14/15) at 921600 baud, 8N1. No PL interrupts are used; firmware polls.

### 2.2 Live path

```
IMU on PMOD B (LSM6DSO32, SPI)
   -> spi_master -> imu_controller (+ byte capture)   [5 MHz domain]
   -> live sample packer: seq++, {seq, gx,gy,gz,ax,ay,az}
   -> 64-deep FWFT async FIFO (128-bit, 5 -> 100 MHz)
   -> raw/optional filter broadcast
        raw builds:  -> ring0 writer -> ring0 BRAM (raw)
        filtered:    -> ring1 writer -> ring1 BRAM (raw)
                     -> FIR/IIR filter -> ring0 writer -> ring0 BRAM (filtered)
   -> PS reads sequence-numbered samples from ring0 (ring1 available for
      capture/parity), builds windows and runs the one HLS model
```

Live acquisition uses a 5 MHz phase accumulator polling at 104 Hz (one poll
every 9.615384 ms). Sequence numbers start at 0 after `datapath_reset` and
increment on every scheduled poll, including timed-out polls, so missing
acquisition is visible as sequence gaps. A successful burst captures 12 bytes
into the six signed int16 channels. `imu_controller` is configured for
±2 g (`0x40`) and ±500 dps (`0x44`), BDU+IF_INC (`0x44`). A full 64-deep FIFO
drops the new sample and increments the drop counter/overflow sticky flag.
`cfg_done`, `timeout_error` (sticky) and `busy` are visible in status and on
board LEDs (R14/P14/N16). SPI pins: CS W14, MISO Y14, MOSI T11, SCLK T10.

In filtered live builds the raw sample is broadcast atomically to the ring1
writer and the filter input: both must be ready in the same cycle or the
source holds the sample. This prevents duplicate ring writes or repeated
filter processing under backpressure. FIR/IIR output is written only to
ring0; preload samples never appear in a ring or shift sequence numbers.

### 2.3 Replay path

```
host PC --UART--> PS command parser --mailbox regs--> one-entry pending
   -> optional FIR/IIR filter -> ring0 writer -> ring0 BRAM
   -> PS ring consumer -> window/preprocess -> HLS model -> UART response
```

Replay builds have no IMU or live source. PS writes three 32-bit words
(`MBOX_W0..W2`) and pulses `MBOX_PUSH`; the source accepts the sample only
when enabled and empty (`mailbox_ready`), assigning the next sequence number
on the source handshake. Backpressure and rejected pushes are reported by
sticky overflow and counters. A host batch (`MAILBOX_PUSH`, 1..128 samples)
is pushed one sample at a time with ready/counter polling; resulting windows
and predictions are returned in the same response.

## 3. PS/PL boundary and ownership

| Function | Owner | Notes |
|---|---|---|
| IMU SPI acquisition, poll scheduling, sequence numbers, async CDC | PL (`gesture_live_source`, `imu_controller`, `spi_master`) | Live builds only; 5 MHz to 100 MHz FIFO |
| Replay sample mailbox | PL (`gesture_ps_mailbox`) + PS driver | Replay builds only; PS poll loop obeys `src_ready` |
| FIR filtering | PL FIR Compiler 7.2 + boundary controller | 55 taps Q15, 17-bit output clamped to int16 |
| IIR filtering | PL HLS `iir_filter` + boundary controller | Two biquads/channel Q2.14; malformed frames -> six zero beats, no state change |
| Ring storage, write pointers, sequence gaps/wrap counters | PL ring writer + BRAM | True dual-port 1024 x 32 words per ring |
| Control/status/counters | PL `gesture_axi_ctrl` | AXI4-Lite at `0x43C1_0000` |
| Windowing (150, hop 25), normalization and input quantization | PS firmware | Q8.8 CNN / Q7 SNN, channel-major int16 |
| Model input buffer write, start, completion poll, result read | PS firmware via SmartConnect | Model input BRAM + HLS AXI-Lite control |
| Inference | PL HLS CNN/SNN accelerator | One core per bitstream, frozen weights |
| UART protocol, host command handling, timing counters | PS firmware | 921600 baud, CRC-16/XMODEM |

There is no DDR transfer and no cache maintenance for model input or ring
access: all shared buffers are PL BRAM mapped into the PS address space. PS
accesses use `Xil_In32`/`Xil_Out32` with an ARM `dsb` barrier before starting
the core and after filling the input window.

## 4. Address map

Fabric AXI clock 100 MHz. Address segments are aligned to their range.

| Base | Range | Slave | Owner / access |
|---|---|---|---|
| `0x4000_0000` | 8 KB | Model input BRAM (2048 x 32) | PS writes window; HLS `m_axi_gmem` reads 1800 B |
| `0x4000_4000` | 16 KB | Ring0 BRAM (4096 x 32) | PL port A writes raw or filtered samples; PS reads port B |
| `0x4000_8000` | 16 KB | Ring1 BRAM (4096 x 32) | Live filtered only: PL writes raw samples; PS reads port B |
| `0x43C0_0000` | 64 KB | Selected HLS model `s_axi_control` | PS control/result registers (`docs/06` sections 5.1/6.1) |
| `0x43C1_0000` | 4 KB | `gesture_axi_ctrl` | PS control/status/counters/mailbox (`docs/13` section 5) |

HLS master address space: only `0x4000_0000`/8 KB (model input BRAM).
`0x4000_2000..0x4000_3FFF` is intentionally unused to keep 16 KB-aligned
ring bases. Every project's generated address map is captured at
`results/vivado/<project>/<project>_address_map.txt` and checked by
`scripts/build_phase3_vivado.py` for exact segments and non-overlap.

### 4.1 Model input BRAM layout

The 8 KB input BRAM holds one quantized window at byte offset `0x100`
(`0x4000_0100`, 1800 bytes = 450 32-bit words). The window is 900 int16
values in channel-major order `q[channel][time]` for channels
`[gx, gy, gz, ax, ay, az]`. Firmware writes 64 guard words of `0xA5A5_0000|i`
before the window and 64 guard words of `0x5A5A_0000|i` after it, starts the
core with the window base programmed to `0x4000_0100`, and checks both guard
regions plus every window word after completion (`GRES_FLAG_GUARD_BEFORE`,
`GRES_FLAG_GUARD_AFTER`, `GRES_FLAG_WINDOW_MODIFIED`). The HLS registers
`input_win_1/2` are set once at boot to `0x4000_0100`/`0`.

### 4.2 PL register map (`gesture_axi_ctrl`, base `0x43C1_0000`)

| Offset | Name | Access | Meaning |
|---|---|---|---|
| 0x00 | `VARIANT_ID` | RO | `0x4753_0000 | (source<<4) | (filter<<2) | model` |
| 0x04 | `CTRL` | RW | bit0 `src_en`, bit1 `filter_en`, bit2 `filter_warm`, bit3 `filter_reset` pulse, bit4 `datapath_reset` pulse, bit5 `ring_stall` (readback bits 0,1,2,5) |
| 0x08 | `STATUS` | RO | bits 0..11: src_ready, filter_busy, filter_warm_done, framing_error_sticky, live_fifo_empty, live_fifo_overflow_sticky, live_cfg_done, live_timeout_sticky, ring_stall_active, mailbox_ready, mailbox_overflow_sticky, live_busy |
| 0x0C | `STATUS_CLEAR` | W1C | any write clears all sticky flags |
| 0x10/14/18 | `MBOX_W0..W2` | WO | `gx|gy<<16`, `gz|ax<<16`, `ay|az<<16` |
| 0x1C | `MBOX_PUSH` | WO | pulse push of pending sample |
| 0x20 | `SRC_COUNT` | RO | source handshakes completed |
| 0x24 | `SRC_DROP_COUNT` | RO | live FIFO drops/timed polls or rejected mailbox pushes; live source resets this when `src_en=0` |
| 0x28 | `FILTER_BUSY_CYCLES` | RO | 100 MHz cycles filter busy |
| 0x2C | `FILTER_LAST_LATENCY` | RO | cycles from accepted input frame to output valid |
| 0x30 | `FILTER_OUT_COUNT` | RO | real output frames produced |
| 0x34 | `FILTER_ERR_COUNT` | RO | malformed IIR frames |
| 0x38/3C | `RING0/1_WRITE_COUNT` | RO | samples written to ring0/ring1 |
| 0x40/44 | `RING0/1_WRAP_COUNT` | RO | slot-0 wrap counts |
| 0x48 | `DEBUG_CFG` | RW | IIR test mode 0 normal, 1 short frame, 2 long frame |
| 0x4C | `SCRATCH` | RW | scratch register for connectivity tests |

`datapath_reset` clears counters, ring contents/slot tags, sequence and
filter state; `filter_reset` resets filter state and controller; disabling
`filter_en` holds the filter in reset while a live source may continue
writing ring1 raw only. Variant encoding: model 0=CNN/1=SNN; filter 0=raw/
1=FIR/2=IIR; source 0=live/1=replay.

## 5. Data formats and windowing

### 5.1 Sample and ring slot

Each sample carries 32-bit `seq` and six signed int16 counts in canonical
order `[gx, gy, gz, ax, ay, az]`. A ring has 1024 slots of 4 x 32-bit words
(16 KB). Slot byte offset for sequence `seq`:

```
byte_offset = (seq & 1023) * 16
  +0  seq                 (uint32)
  +4  gx[15:0]  | gy[15:0] << 16
  +8  gz[15:0]  | ax[15:0] << 16
  +12 ay[15:0]  | az[15:0] << 16
```

The ring writer writes a slot only after all four words are accepted (one
word per cycle, one accepted sample takes four write cycles). It holds
`seq` in the slot first word; PS validates the slot by reading `seq` before
and after the payload to detect concurrent overwrite. A write to slot index
0 after the first 1024 samples increments `RINGn_WRAP_COUNT`. Sequence
numbers continue modulo 2^32; the ring always retains the latest 1024
samples.

### 5.2 Window preparation

Firmware consumes ring0 in sequence order and forms overlapping windows of
150 samples advancing by 25 samples (`docs/02` windowing rule). Missing
sequence numbers or a detected overwrite discard any partial window
(`n_windows_rejected`), increment `n_missing`/`n_gap_events`, and resume at
the next available sequence. Complete windows are converted to physical
units and normalized per filter condition using the frozen statistics
(`ml/norm_stats.json`, compiled into `vitis/firmware/norm_constants.h`), then
quantized to channel-major int16 q:

- CNN: input fixed-point scale `2^8` (Q8.8).
- SNN: input fixed-point scale `2^7` (Q7), with the core's own spike encoder.

The fixed-point C implementation mirrors `ml/data.py`/`host/gesture_reference.py`
bit-for-bit (verified by host tests across 192 windows and both scales). The
quantized window is written to model input BRAM and inferred.

### 5.3 Filtered samples

- FIR: 55-tap symmetric Q15 filter, 16-bit input/output; product sum
  `>> 15` (sum shifted 32768), clamped to int16. After filter reset or
  disable, the first sample triggers 54 preload frames (warm = copies of
  first sample, cold = zeros) before the real frame; first 54 output frames
  are discarded. Warm output for the first sample equals that sample.
- IIR: two cascaded transposed biquads per channel in Q2.14 matching
  `ml/filters.py::iir_fixed`. The first sample after reset uses `reset_arm=1`
  and `warm_start=filter_warm`; later samples continue state. Malformed
  short/long frames (debug injection) emit six zero beats, leave state
  unchanged and increment `FILTER_ERR_COUNT` plus sticky framing error; the
  next valid sample is processed correctly.

## 6. Timing and observability

- Live acquisition: 104 Hz nominal, period 9615 us; windows 150 samples with
  hop 25 -> one prediction every ~240 ms once the first window fills
  (about 4.2 predictions/s).
- Model execution (frozen Phase 2 measurements at 100 MHz): CNN ~1957 us per
  window; SNN ~2627 us per window including PL encoder. These dominate the
  per-window PS+model loop but leave ample margin inside the 240 ms hop.
- Firmware `gesture_result_t.timing[8]` (microseconds) stages: `uart_rx`,
  `ring_read`, `win_prep`, `input_write`, `core_exec`, `result_read`,
  `uart_tx`, `total`. `core_exec` is the full HLS call; input/result stages
  include AXI transfer overhead.
- PL filter counters report `FILTER_BUSY_CYCLES` and
  `FILTER_LAST_LATENCY`; `RINGn_WRITE_COUNT`, `RINGn_WRAP_COUNT`,
  `SRC_COUNT`, `SRC_DROP_COUNT`, `FILTER_OUT_COUNT`, `FILTER_ERR_COUNT`
  reconcile dropped/missing samples, wrap and filter activity.
- Host summaries report `n_samples_written/read`, `n_missing`,
  `n_pending_unread`, `n_gap_events`, windows used/rejected/predictions and
  all PL counters.

## 7. Reset, variant check and warm start

1. `scripts/program_phase3.sh <project>` loads the project bitstream and
   matching ELF via xsdb (`ps7_init`, `dow`, `con`).
2. Firmware reads `VARIANT_ID`; if mismatched, normal operations are blocked.
   If matching, firmware pulses `datapath_reset` with `src_en=0`, clears
   sticky flags, sets `DEBUG_CFG=0` and programs the model input window base.
3. Live `START_LIVE` / replay `START_REPLAY` resets datapath, latches
   `filter_warm`, clears sticky flags and enables source (+ filter for
   filtered builds). For filtered builds the first accepted sample performs
   the warm/cold initialization. Disabling/re-enabling filter or pulsing
   `filter_reset` starts a new initialization; no reset is issued during
   live acquisition unless explicitly requested.
4. On stop, firmware clears `CTRL` (freezes source/filter/ring stall) so
   ring contents and counters remain inspectable until the next reset.

## 8. Variant matrix and deliverables

For each project the build produces:

- `results/vivado/<project>/<project>.bit` and `<project>.xsa`
- `<project>_address_map.txt`, `<project>_utilization.rpt`,
  `<project>_timing_summary.rpt`, `_timing_setup.rpt`, `_timing_hold.rpt`,
  `_timing_slack.txt`, `_clock_utilization.rpt`, `_route_status.rpt`,
  `_drc.rpt`, `_power.rpt`, synthesis utilization reports
- `results/firmware/<project>.elf` compiled from the single firmware source
  tree against that project's XSA and generated `variant.h`

Summary and evidence locations are indexed in `docs/08-build-and-run.md`.
