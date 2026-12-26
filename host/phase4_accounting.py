#!/usr/bin/env python3
"""Phase 4 accounting campaign (docs/14-phase4-plan.md section 2.4).

Each scenario x 3 repeats with setup/reset between repeats, full status
snapshots before and after, and every check recorded (nothing silently
dropped):

  live raw builds       source_stall_gap, unread_overwrite
  live filtered builds  filter_stall, unread_overwrite
  replay builds         replay_backpressure, ring_wrap_active
  replay IIR builds     iir_framing (additional)

The stall scenarios need a freshly configured PL: the ring BRAM is only
initialised by bitstream configuration, not by DATAPATH_RESET, so stale
sequence words from an earlier run could read back as valid.  The board is
therefore reprogrammed before every live stall repeat; the same
configuration then runs unread_overwrite.  The live half of "ring wrap with
active reader, no unread overwrite" is the rate runs of host/phase4_live.py.

Outputs (default results/phase4/accounting/):
  <project>_<scenario>_run{1..3}.json
--dev writes under results/phase4/accounting_dev/ instead.

Usage:
  .venv/bin/python host/phase4_accounting.py
  .venv/bin/python host/phase4_accounting.py --only gesture_cnn_iir_replay --no-program
  .venv/bin/python host/phase4_accounting.py --dev --only gesture_cnn_raw_live
"""
from __future__ import annotations

import argparse
import sys
import time
import traceback
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
for _p in (ROOT / "host", ROOT / "ml"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import filters as MLF  # noqa: E402
import gesture_client as GC  # noqa: E402
import gesture_proto as GP  # noqa: E402
import gesture_reference as GR  # noqa: E402
import phase4_common as P4  # noqa: E402
import phase4_accuracy as ACC  # noqa: E402
import verify_phase3_board as V3  # noqa: E402
from verify_phase3_board import software_eval  # noqa: E402

SCRIPTS = ("host/phase4_common.py", "host/phase4_accuracy.py",
           "host/phase4_live.py", "host/phase4_accounting.py")
SCHEMA = "phase4-accounting-v1"
REPEATS = 3
OUT_DIR = P4.P4 / "accounting"
DEV_DIR = P4.P4 / "accounting_dev"
CHUNK = 128
STALL_MS = 1400
STALL_RESUME_MS = 400
OVERWRITE_MS = 10500
STICKY_BITS = ("framing_error", "live_overflow", "live_timeout", "mbox_overflow")
FILTER_SETTLE_MAX = {"fir": 54, "iir": 256}


def scenarios_for(project: str) -> list[str]:
    v = P4.parse_variant(project)
    if v["source"] == "live":
        return ["filter_stall" if v["has_filter"] else "source_stall_gap",
                "unread_overwrite"]
    out = ["replay_backpressure", "ring_wrap_active"]
    if v["filter"] == "iir":
        out.append("iir_framing")
    return out


def _snapshot(st: dict) -> dict:
    return {
        "variant_id": int(st["variant_id"]), "ctrl": int(st["ctrl"]),
        "status": int(st["status"]),
        "status_bits": {k: bool(b) for k, b in st["status_bits"].items()},
        "src_count": int(st["src_count"]),
        "src_drop_count": int(st["src_drop_count"]),
        "filter_busy_cycles": int(st["filter_busy_cycles"]),
        "filter_last_latency": int(st["filter_last_latency"]),
        "filter_out_count": int(st["filter_out_count"]),
        "filter_err_count": int(st["filter_err_count"]),
        "ring0_write_count": int(st["ring0_write_count"]),
        "ring1_write_count": int(st["ring1_write_count"]),
        "ring0_wrap_count": int(st["ring0_wrap_count"]),
        "ring1_wrap_count": int(st["ring1_wrap_count"]),
        "debug_cfg": int(st["debug_cfg"]),
    }


def _ring_seqs(samples) -> list[int]:
    return [int(s["seq"]) for s in samples]


class _Run:
    """Collect named checks and human-readable violations for one run."""

    def __init__(self):
        self.checks: dict[str, bool] = {}
        self.violations: list[str] = []

    def chk(self, name: str, cond, detail: str = "") -> bool:
        if name in self.checks:
            raise RuntimeError(f"duplicate check name {name!r}")
        ok = bool(cond)
        self.checks[name] = ok
        if not ok:
            self.violations.append(f"{name}: {detail}" if detail else name)
        return ok


def _flags_for(v: dict, scenario: str) -> int:
    if v["source"] == "live":
        return GC.live_flags(include_window=False, warm=v["has_filter"],
                             filter_en=v["has_filter"])
    return GC.replay_flags(warm=v["has_filter"], filter_en=v["has_filter"])


# ------------------------------------------------------------------ live raw
def _run_source_stall_gap(c: GC.GestureClient, v: dict, project: str) -> dict:
    r = _Run()
    c.datapath_reset(0)
    c.status_clear()
    time.sleep(0.02)
    ctrl_stall = GP.CTRL_SRC_EN | GP.CTRL_RING_STALL
    t0 = time.monotonic()
    c.ctrl_write(ctrl_stall)
    time.sleep(STALL_MS / 1000.0)
    st_stalled = c.status()
    c.ctrl_write(GP.CTRL_SRC_EN)
    time.sleep(STALL_RESUME_MS / 1000.0)
    st_on = c.status()
    c.ctrl_write(0)
    time.sleep(0.05)
    st = c.status()
    elapsed = time.monotonic() - t0

    r.chk("stalled_ring_stall_bit", st_stalled["status_bits"]["ring_stall"],
          str(st_stalled["status_bits"]))
    r.chk("stalled_drop_count_positive", int(st_stalled["src_drop_count"]) > 0,
          f"src_drop_count={st_stalled['src_drop_count']}")
    r.chk("stalled_overflow_sticky", st_stalled["status_bits"]["live_overflow"])
    r.chk("stalled_ring0_write_zero", int(st_stalled["ring0_write_count"]) == 0,
          f"ring0_write_count={st_stalled['ring0_write_count']}")
    r.chk("resumed_drop_count_positive", int(st_on["src_drop_count"]) > 0,
          f"src_drop_count={st_on['src_drop_count']}")
    r.chk("resumed_overflow_sticky", st_on["status_bits"]["live_overflow"])
    r.chk("post_ctrl_zero", int(st["ctrl"]) == 0, f"ctrl={st['ctrl']:#x}")
    r.chk("post_overflow_sticky_preserved", st["status_bits"]["live_overflow"])
    r.chk("post_framing_error_clear", not st["status_bits"]["framing_error"])
    # The live-source acquisition resets when SRC_EN is cleared (reset_acq in
    # gesture_live_source.vhd), so the drop counter reads 0 after stop; the
    # at-resume snapshot above is the evidence for the drops caused by the stall.
    r.chk("drops_cleared_on_stop",
          int(st["src_drop_count"]) == 0,
          f"stopped={st['src_drop_count']} resumed={st_on['src_drop_count']}")
    r.chk("post_ring0_writes_eq_src_count",
          int(st["ring0_write_count"]) == int(st["src_count"]),
          f"ring0={st['ring0_write_count']} src={st['src_count']}")

    n = int(st["ring0_write_count"])
    rr = V3._read_ring(c, 0, 0, GP.RING_DEPTH)
    seqs = _ring_seqs(rr)
    gaps = [b - a for a, b in zip(seqs, seqs[1:]) if b - a != 1]
    r.chk("accepted_count_eq_ring0_writes", len(seqs) == n,
          f"accepted={len(seqs)} ring0_writes={n}")
    r.chk("accepted_below_ring_depth", n < GP.RING_DEPTH, f"n={n}")
    r.chk("accepted_at_least_10", len(seqs) >= 10, f"accepted={len(seqs)}")
    r.chk("seq_gap_present", any(g > 1 for g in gaps), f"gaps={gaps[:20]}")
    r.chk("src_plus_drops_ge_100",
          int(st["src_count"]) + int(st_on["src_drop_count"]) >= 100,
          f"src={st['src_count']} drops={st_on['src_drop_count']}")
    r.chk("seqs_strictly_increasing",
          all(b > a for a, b in zip(seqs, seqs[1:])), f"seqs={seqs[:20]}")
    raw = (np.array([s["ch"] for s in rr], dtype=np.int16)
           if rr else np.zeros((0, 6), dtype=np.int16))
    r.chk("next_valid_sample_nonzero",
          raw.shape[0] > 0 and bool(np.any(raw[-1] != 0)),
          f"last={raw[-1].tolist() if raw.shape[0] else None}")
    r.chk("no_ring_wrap", int(st["ring0_wrap_count"]) == 0,
          f"wrap={st['ring0_wrap_count']}")
    r.chk("raw_ring1_zero",
          int(st["ring1_write_count"]) == 0 and int(st["ring1_wrap_count"]) == 0,
          f"ring1 writes={st['ring1_write_count']} wrap={st['ring1_wrap_count']}")

    c.status_clear()
    time.sleep(0.02)
    st_clr = c.status()
    r.chk("status_clear_clears_overflow", not st_clr["status_bits"]["live_overflow"])
    r.chk("status_clear_keeps_counters",
          int(st_clr["src_count"]) == int(st["src_count"]) and
          int(st_clr["ring0_write_count"]) == n,
          f"src={st_clr['src_count']} ring0={st_clr['ring0_write_count']}")

    evidence = {
        "stalled": _snapshot(st_stalled),
        "resumed_on": _snapshot(st_on),
        "stopped": _snapshot(st),
        "after_status_clear": _snapshot(st_clr),
        "src_count": int(st["src_count"]),
        "src_drop_snapshot": int(st_on["src_drop_count"]),
        "ring0_write_count": n,
        "accepted_count": len(seqs),
        "accepted_seq_gaps": gaps[:20],
        "first_seqs": seqs[:10],
        "accepted_last_seq": seqs[-1] if seqs else None,
        "next_valid_raw_sample": raw[-1].tolist() if raw.shape[0] else None,
        "next_valid_sample_nonzero": bool(raw.shape[0] and np.any(raw[-1] != 0)),
    }
    setup = {
        "datapath_reset_warm": 0,
        "ctrl_stall": int(ctrl_stall), "ctrl_resume": int(GP.CTRL_SRC_EN),
        "ctrl_stop": 0, "stall_ms": STALL_MS, "resume_ms": STALL_RESUME_MS,
        "elapsed_s": elapsed,
        "note": "RING_STALL holds the ring ready low; the live source FIFO overflows "
                "(src_drop_count), the overflow sticky bit sets, and the accepted stream "
                "has a sequence gap; the next accepted sample is valid",
    }
    return {"setup": setup, "evidence": evidence, "checks": r.checks,
            "violations": r.violations, "flags": _flags_for(v, "source_stall_gap"),
            "duration_ms": STALL_MS + STALL_RESUME_MS,
            "note": "source stall / drop-gap / FIFO overflow sticky (raw live)"}


# --------------------------------------------------------- live filtered
def _run_filter_stall(c: GC.GestureClient, v: dict, project: str) -> dict:
    r = _Run()
    cond = v["filter"]
    c.datapath_reset(1)
    c.status_clear()
    time.sleep(0.02)
    ctrl_run = GP.CTRL_SRC_EN | GP.CTRL_FILTER_EN | GP.CTRL_FILTER_WARM
    t0 = time.monotonic()
    c.ctrl_write(ctrl_run | GP.CTRL_RING_STALL)
    time.sleep(1.5)
    st_stalled = c.status()
    c.ctrl_write(ctrl_run)
    time.sleep(0.4)
    st_on = c.status()
    c.ctrl_write(0)
    time.sleep(0.05)
    st = c.status()
    elapsed = time.monotonic() - t0

    r.chk("stalled_ring_stall_bit", st_stalled["status_bits"]["ring_stall"],
          str(st_stalled["status_bits"]))
    r.chk("stalled_drop_count_positive", int(st_stalled["src_drop_count"]) > 0,
          f"src_drop_count={st_stalled['src_drop_count']}")
    r.chk("stalled_overflow_sticky", st_stalled["status_bits"]["live_overflow"])
    r.chk("resumed_drop_count_positive", int(st_on["src_drop_count"]) > 0,
          f"src_drop_count={st_on['src_drop_count']}")
    r.chk("resumed_overflow_sticky", st_on["status_bits"]["live_overflow"])
    r.chk("resumed_no_framing_error", not st_on["status_bits"]["framing_error"])
    r.chk("resumed_filter_err_zero", int(st_on["filter_err_count"]) == 0,
          f"filter_err={st_on['filter_err_count']}")
    r.chk("resumed_ring0_eq_filter_out",
          int(st_on["ring0_write_count"]) == int(st_on["filter_out_count"]),
          f"ring0={st_on['ring0_write_count']} filter_out={st_on['filter_out_count']}")
    r.chk("resumed_ring1_eq_src_count",
          int(st_on["ring1_write_count"]) == int(st_on["src_count"]),
          f"ring1={st_on['ring1_write_count']} src={st_on['src_count']}")
    r.chk("post_ctrl_zero", int(st["ctrl"]) == 0, f"ctrl={st['ctrl']:#x}")
    r.chk("post_overflow_sticky_preserved", st["status_bits"]["live_overflow"])
    r.chk("post_filter_err_zero", int(st["filter_err_count"]) == 0,
          f"filter_err={st['filter_err_count']}")
    r.chk("post_ring0_eq_filter_out",
          int(st["ring0_write_count"]) == int(st["filter_out_count"]),
          f"ring0={st['ring0_write_count']} filter_out={st['filter_out_count']}")
    r.chk("post_ring1_eq_src_count",
          int(st["ring1_write_count"]) == int(st["src_count"]),
          f"ring1={st['ring1_write_count']} src={st['src_count']}")
    # The live-source acquisition resets when SRC_EN is cleared (reset_acq in
    # gesture_live_source.vhd), so the drop counter reads 0 after stop; the
    # at-resume snapshot above is the evidence for the drops caused by the stall.
    r.chk("drops_cleared_on_stop",
          int(st["src_drop_count"]) == 0,
          f"stopped={st['src_drop_count']} resumed={st_on['src_drop_count']}")

    n1 = int(st["ring1_write_count"])
    n0 = int(st["ring0_write_count"])
    r1 = V3._read_ring(c, 1, 0, GP.RING_DEPTH)
    r0 = V3._read_ring(c, 0, 0, GP.RING_DEPTH)
    seqs1 = _ring_seqs(r1)
    seqs0 = _ring_seqs(r0)
    gaps = [b - a for a, b in zip(seqs1, seqs1[1:]) if b - a != 1]
    r.chk("accepted_seq_gap_present", any(g > 1 for g in gaps), f"gaps={gaps[:20]}")
    r.chk("ring1_count_eq_writes", len(seqs1) == n1, f"valid={len(seqs1)} n1={n1}")
    r.chk("accepted_below_depth_and_gt_70", n1 < GP.RING_DEPTH and n1 > 70, f"n1={n1}")
    r.chk("ring0_seqs_eq_ring1_seqs", seqs0 == seqs1,
          f"len0={len(seqs0)} len1={len(seqs1)}")
    r.chk("ring0_count_eq_writes", len(seqs0) == n0, f"valid={len(seqs0)} n0={n0}")
    r.chk("no_ring_wrap",
          int(st["ring0_wrap_count"]) == 0 and int(st["ring1_wrap_count"]) == 0,
          f"wrap0={st['ring0_wrap_count']} wrap1={st['ring1_wrap_count']}")

    raw = (np.array([s["ch"] for s in r1], dtype=np.int16)
           if r1 else np.zeros((0, 6), dtype=np.int16))
    f0 = (np.array([s["ch"] for s in r0], dtype=np.int16)
          if r0 else np.zeros((0, 6), dtype=np.int16))
    filter_mismatch = None
    if len(seqs1) == len(seqs0) and len(seqs1) > 0 and raw.shape == f0.shape:
        ref = (MLF.fir_fixed(raw, init="warm") if cond == "fir"
               else MLF.iir_fixed(raw, init="warm"))
        exact = bool(np.array_equal(f0, ref))
        if not exact:
            bad = np.argwhere(f0 != ref)[0]
            filter_mismatch = (f"first mismatch at accepted idx {int(bad[0])}: "
                               f"got {f0[tuple(bad)].tolist()} ref {ref[tuple(bad)].tolist()}")
        r.chk("filtered_exact_after_gap", exact, filter_mismatch or "")
    else:
        r.chk("filtered_exact_after_gap", False, "ring0/ring1 length mismatch")
    r.chk("next_valid_sample_nonzero",
          raw.shape[0] > 0 and bool(np.any(raw[-1] != 0)),
          f"last={raw[-1].tolist() if raw.shape[0] else None}")

    c.status_clear()
    time.sleep(0.02)
    st_clr = c.status()
    r.chk("status_clear_clears_overflow", not st_clr["status_bits"]["live_overflow"])
    r.chk("status_clear_keeps_counters",
          int(st_clr["src_count"]) == int(st["src_count"]) and
          int(st_clr["ring0_write_count"]) == n0 and
          int(st_clr["filter_out_count"]) == int(st["filter_out_count"]),
          f"src={st_clr['src_count']} ring0={st_clr['ring0_write_count']} "
          f"filter_out={st_clr['filter_out_count']}")

    evidence = {
        "stalled": _snapshot(st_stalled),
        "resumed_on": _snapshot(st_on),
        "stopped": _snapshot(st),
        "after_status_clear": _snapshot(st_clr),
        "src_count": int(st["src_count"]),
        "src_drop_snapshot": int(st_on["src_drop_count"]),
        "filter_out_count": int(st["filter_out_count"]),
        "ring0_write_count": n0, "ring1_write_count": n1,
        "accepted_count": len(seqs1),
        "accepted_seq_gaps": gaps[:20],
        "first_seqs": seqs1[:10],
        "accepted_last_seq": seqs1[-1] if seqs1 else None,
        "filtered_exact_after_gap": bool(r.checks.get("filtered_exact_after_gap")),
        "filter_mismatch": filter_mismatch,
        "next_valid_raw_sample": raw[-1].tolist() if raw.shape[0] else None,
    }
    setup = {
        "datapath_reset_warm": 1,
        "ctrl_stall": int(ctrl_run | GP.CTRL_RING_STALL),
        "ctrl_resume": int(ctrl_run), "ctrl_stop": 0,
        "stall_ms": 1500, "resume_ms": 400, "elapsed_s": elapsed,
        "note": "RING_STALL blocks the filter output into ring0; backpressure fills "
                "the live FIFO (src_drop_count) and sets the overflow sticky bit; after "
                "release the accepted raw (ring1) and filtered (ring0) streams share "
                "sequence numbers and the filtered output equals ml.filters."
                f"{cond}_fixed(accepted raw, init='warm') bit-exactly",
    }
    return {"setup": setup, "evidence": evidence, "checks": r.checks,
            "violations": r.violations, "flags": _flags_for(v, "filter_stall"),
            "duration_ms": 1500 + 400,
            "note": f"filter-output stall + recovery ({cond} live)"}


# --------------------------------------------------- live unread overwrite
def _run_unread_overwrite(c: GC.GestureClient, v: dict, project: str) -> dict:
    r = _Run()
    cond = v["filter"]
    input_f = v["input_f"]
    has_filter = v["has_filter"]
    ctrl = GP.CTRL_SRC_EN | ((GP.CTRL_FILTER_EN | GP.CTRL_FILTER_WARM)
                             if has_filter else 0)
    c.datapath_reset(1 if has_filter else 0)
    c.status_clear()
    time.sleep(0.02)
    t0 = time.monotonic()
    c.ctrl_write(ctrl)
    time.sleep(OVERWRITE_MS / 1000.0)
    c.ctrl_write(0)
    time.sleep(0.05)
    st = c.status()
    elapsed = time.monotonic() - t0

    n = int(st["ring0_write_count"])
    exp_wrap = (n - 1) // GP.RING_DEPTH if n >= 1 else 0
    r.chk("post_ctrl_zero", int(st["ctrl"]) == 0, f"ctrl={st['ctrl']:#x}")
    r.chk("no_overflow_sticky", not st["status_bits"]["live_overflow"],
          str(st["status_bits"]))
    r.chk("no_framing_error", not st["status_bits"]["framing_error"],
          str(st["status_bits"]))
    r.chk("src_count_eq_ring0_writes", int(st["src_count"]) == n,
          f"src={st['src_count']} ring0={n}")
    r.chk("src_drop_zero", int(st["src_drop_count"]) == 0,
          f"src_drop={st['src_drop_count']}")
    r.chk("samples_ge_1040", n >= 1040, f"n={n}")
    r.chk("ring0_wrap_eq_expected", int(st["ring0_wrap_count"]) == exp_wrap,
          f"wrap={st['ring0_wrap_count']} expected={exp_wrap} n={n}")
    if has_filter:
        r.chk("filter_out_eq_ring0_writes", int(st["filter_out_count"]) == n,
              f"filter_out={st['filter_out_count']} ring0={n}")
        r.chk("filter_err_zero", int(st["filter_err_count"]) == 0,
              f"filter_err={st['filter_err_count']}")
        r.chk("ring1_write_eq_samples", int(st["ring1_write_count"]) == n,
              f"ring1={st['ring1_write_count']} n={n}")
        r.chk("ring1_wrap_eq_expected", int(st["ring1_wrap_count"]) == exp_wrap,
              f"wrap1={st['ring1_wrap_count']} expected={exp_wrap}")
    else:
        r.chk("raw_filter_counts_zero",
              int(st["filter_out_count"]) == 0 and int(st["filter_err_count"]) == 0,
              f"filter_out={st['filter_out_count']} filter_err={st['filter_err_count']}")
        r.chk("raw_ring1_zero",
              int(st["ring1_write_count"]) == 0 and int(st["ring1_wrap_count"]) == 0,
              f"ring1={st['ring1_write_count']} wrap1={st['ring1_wrap_count']}")

    exp_old_valid = 64 - min(64, max(0, n - GP.RING_DEPTH))
    r0_old = c.ring_read(0, 0, 64)
    valid_old0 = sum(1 for i, s in enumerate(r0_old["samples"])
                     if int(s["seq"]) == i)
    r.chk("ring0_old_slots_overwritten", valid_old0 == exp_old_valid,
          f"valid_old={valid_old0} expected={exp_old_valid} n={n}")
    valid_old1 = None
    if has_filter:
        r1_old = c.ring_read(1, 0, 64)
        valid_old1 = sum(1 for i, s in enumerate(r1_old["samples"])
                         if int(s["seq"]) == i)
        r.chk("ring1_old_slots_overwritten", valid_old1 == exp_old_valid,
              f"valid_old={valid_old1} expected={exp_old_valid} n={n}")

    start = n - GP.RING_DEPTH if n >= GP.RING_DEPTH else 0
    count = n - start
    rr0 = V3._read_ring(c, 0, start, count)
    seqs0 = _ring_seqs(rr0)
    r.chk("ring0_retained_count", len(rr0) == count,
          f"retained={len(rr0)} expected={count}")
    r.chk("ring0_retained_seqs_contiguous", seqs0 == list(range(start, n)),
          f"first={seqs0[:3]} last={seqs0[-3:]} start={start} n={n}")
    rr1 = []
    if has_filter:
        rr1 = V3._read_ring(c, 1, start, count)
        seqs1 = _ring_seqs(rr1)
        r.chk("ring1_retained_count", len(rr1) == count,
              f"retained={len(rr1)} expected={count}")
        r.chk("ring1_retained_seqs_contiguous", seqs1 == list(range(start, n)),
              f"first={seqs1[:3]} last={seqs1[-3:]} start={start} n={n}")
        r.chk("ring1_seqs_eq_ring0_seqs", seqs1 == seqs0,
              f"len1={len(seqs1)} len0={len(seqs0)}")
        raw = (np.array([s["ch"] for s in rr1], dtype=np.int16)
               if rr1 else np.zeros((0, 6), dtype=np.int16))
        f0 = (np.array([s["ch"] for s in rr0], dtype=np.int16)
              if rr0 else np.zeros((0, 6), dtype=np.int16))
    else:
        raw = (np.array([s["ch"] for s in rr0], dtype=np.int16)
               if rr0 else np.zeros((0, 6), dtype=np.int16))
        f0 = raw

    means = None
    if raw.shape[0] > 0:
        means = raw.astype(np.float64).mean(axis=0)
        r.chk("sensor_gravity_on_az", bool(abs(means[5]) > 4000),
              f"means={means.tolist()}")
        r.chk("sensor_gyro_small",
              bool(max(abs(means[0]), abs(means[1]), abs(means[2])) < 2500),
              f"means={means.tolist()}")
    else:
        r.chk("sensor_gravity_on_az", False, "no retained samples")
        r.chk("sensor_gyro_small", False, "no retained samples")

    filter_check: dict = {"applicable": bool(has_filter)}
    bound = FILTER_SETTLE_MAX.get(cond)
    if has_filter and raw.shape == f0.shape and \
            raw.shape[0] > (bound if bound is not None else 10**9):
        ref = (MLF.fir_fixed(raw, init="warm") if cond == "fir"
               else MLF.iir_fixed(raw, init="warm"))
        row_eq = (ref == f0).all(axis=1)
        bad = np.where(~row_eq)[0]
        settle = int(bad[-1] + 1) if bad.size else 0
        suffix_ok = bool(row_eq[settle:].all())
        filter_check.update({
            "settle_index": settle, "bound": bound,
            "rows_compared_from_settle": int(row_eq.size - settle),
            "suffix_exact": suffix_ok,
            "note": "ring1 retained raw samples filtered on the host with warm init; "
                    "the pre-retention filter state is unknown, so rows before the "
                    "settling index may differ; the suffix from settle_index on must "
                    "match ring0 bit-exactly",
        })
        r.chk("filter_retained_exact_suffix", suffix_ok,
              f"settle={settle} bound={bound}")
        r.chk("filter_settle_within_bound", settle <= bound,
              f"settle={settle} bound={bound}")
    else:
        filter_check["note"] = ("not applicable (raw build)" if not has_filter
                                else "insufficient retained samples")

    res_info = None
    if f0.shape[0] >= 250:
        q = GR.preprocess_window(f0[100:250], cond, input_f)
        res = c.direct_infer(q, 1)[0]
        res_info = {"window_offset_in_retained": 100,
                    "pred": int(res["pred"]),
                    "logits": [int(x) for x in res["logits"]]}
        r.chk("direct_window_variant_id", int(res["variant_id"]) == v["variant_id"],
              f"variant_id={res['variant_id']}")
        r.chk("direct_window_model",
              int(res["model"]) == ACC.MODEL_ID[v["model"]],
              f"model={res['model']}")
        se = software_eval(v["model"], cond, q)
        r.chk("direct_window_matches_software",
              int(res["pred"]) == se["pred"] and
              [int(x) for x in res["logits"]] == se["logits"],
              f"board={res['pred']}/{res['logits']} software={se['pred']}/{se['logits']}")
    else:
        r.chk("direct_window_variant_id", False, "no retained window")
        r.chk("direct_window_model", False, "no retained window")
        r.chk("direct_window_matches_software", False, "no retained window")

    evidence = {
        "stopped": _snapshot(st),
        "src_count": n, "ring0_write_count": n,
        "expected_wrap": exp_wrap,
        "old_slots_valid_ring0": int(valid_old0),
        "old_slots_valid_ring1": valid_old1,
        "expected_old_slots_valid": int(exp_old_valid),
        "retained_start": int(start), "retained_count": int(count),
        "retained_valid_ring0": len(rr0),
        "retained_valid_ring1": len(rr1) if has_filter else None,
        "first_retained_seq": seqs0[0] if seqs0 else None,
        "last_retained_seq": seqs0[-1] if seqs0 else None,
        "raw_channel_means": means.tolist() if means is not None else None,
        "filter_retained_check": filter_check,
        "direct_pred_on_retained_window": res_info,
    }
    setup = {
        "datapath_reset_warm": int(1 if has_filter else 0),
        "ctrl": int(ctrl), "acquisition_ms": OVERWRITE_MS,
        "elapsed_s": elapsed,
        "note": "unread acquisition with the ring reader off: writes wrap ring0 "
                "(and ring1 on filtered builds); the oldest slots are overwritten, "
                "the last 1024 samples stay contiguous and readable",
    }
    return {"setup": setup, "evidence": evidence, "checks": r.checks,
            "violations": r.violations, "flags": _flags_for(v, "unread_overwrite"),
            "duration_ms": OVERWRITE_MS,
            "note": "intentional unread overwrite / 1024-sample retention (live)"}


# ------------------------------------------------------------------ replay
def _push_all(c: GC.GestureClient, samples: np.ndarray, chunk: int = CHUNK):
    """Push all samples at max rate; retry only the unaccepted suffix."""
    N = len(samples)
    off = 0
    records: list[dict] = []
    pushes: list[dict] = []
    n_retries = 0
    rounds = 0
    max_rounds = 4 * ((N + chunk - 1) // chunk) + 100
    while off < N:
        n = min(chunk, N - off)
        t0 = time.perf_counter()
        rsp = c.mailbox_push(np.ascontiguousarray(samples[off:off + n]))
        ms = (time.perf_counter() - t0) * 1e3
        acc = int(rsp["n_accepted"])
        if acc < 0 or acc > n:
            raise RuntimeError(f"push at {off}: bad n_accepted={acc} (requested {n})")
        records.extend(rsp["records"])
        pushes.append({"off": int(off), "requested": int(n), "accepted": int(acc),
                       "host_ms": float(ms), "records": int(len(rsp["records"]))})
        if acc != n:
            n_retries += 1
        off += acc
        rounds += 1
        if rounds > max_rounds:
            raise RuntimeError(f"push loop did not converge (off={off}, N={N})")
    return records, pushes, n_retries


def _replay_summary_checks(r: _Run, sm: dict, v: dict, N: int, exp_wrap: int,
                           prefix: str = "") -> None:
    cond = v["filter"]
    n_exp = max(0, (N - 150) // 25 + 1) if N >= 150 else 0

    def chk(name, cond_ok, detail=""):
        r.chk(prefix + name, cond_ok, detail)

    chk("summary_variant_id", int(sm["variant_id"]) == v["variant_id"],
        f"variant_id={sm['variant_id']}")
    chk("written_eq_N", int(sm["n_samples_written"]) == N,
        f"written={sm['n_samples_written']} N={N}")
    chk("read_eq_N", int(sm["n_samples_read"]) == N,
        f"read={sm['n_samples_read']} N={N}")
    chk("src_count_eq_N", int(sm["src_count"]) == N,
        f"src_count={sm['src_count']} N={N}")
    chk("missing_zero", int(sm["n_missing"]) == 0, f"n_missing={sm['n_missing']}")
    chk("pending_unread_zero", int(sm["n_pending_unread"]) == 0,
        f"n_pending_unread={sm['n_pending_unread']}")
    chk("gap_events_zero", int(sm["n_gap_events"]) == 0,
        f"n_gap_events={sm['n_gap_events']}")
    chk("windows_rejected_zero", int(sm["n_windows_rejected"]) == 0,
        f"n_windows_rejected={sm['n_windows_rejected']}")
    chk("windows_used_eq_expected", int(sm["n_windows_used"]) == n_exp,
        f"used={sm['n_windows_used']} expected={n_exp}")
    chk("predictions_eq_expected", int(sm["n_predictions"]) == n_exp,
        f"predictions={sm['n_predictions']} expected={n_exp}")
    chk("stop_reason_host", int(sm["stop_reason"]) == GP.STOP_HOST,
        f"stop_reason={sm['stop_reason']}")
    chk("ctrl_final_zero", int(sm["ctrl_final"]) == 0,
        f"ctrl_final={sm['ctrl_final']:#x}")
    chk("src_drop_zero", int(sm["src_drop_count"]) == 0,
        f"src_drop_count={sm['src_drop_count']}")
    chk("ring0_wrap_eq_expected", int(sm["ring0_wrap_count"]) == exp_wrap,
        f"wrap={sm['ring0_wrap_count']} expected={exp_wrap} N={N}")
    chk("ring1_zero", int(sm["ring1_write_count"]) == 0 and
        int(sm["ring1_wrap_count"]) == 0,
        f"ring1_write={sm['ring1_write_count']} wrap={sm['ring1_wrap_count']}")
    if v["has_filter"]:
        chk("filter_out_eq_N", int(sm["filter_out_count"]) == N,
            f"filter_out={sm['filter_out_count']} N={N}")
        chk("filter_err_zero", int(sm["filter_err_count"]) == 0,
            f"filter_err={sm['filter_err_count']}")
    else:
        chk("raw_filter_counts_zero",
            int(sm["filter_out_count"]) == 0 and int(sm["filter_err_count"]) == 0,
            f"filter_out={sm['filter_out_count']} filter_err={sm['filter_err_count']}")


def _replay_records_check(r: _Run, records: list[dict], v: dict,
                          filt_counts: np.ndarray, flags: int, N: int,
                          prefix: str = "") -> tuple[list[dict], list[dict], dict]:
    cond = v["filter"]
    input_f = v["input_f"]
    mid = ACC.MODEL_ID[v["model"]]
    n_exp = max(0, (N - 150) // 25 + 1) if N >= 150 else 0
    starts = [int(x["window_start_seq"]) for x in records]
    r.chk(prefix + "records_count_eq_expected", len(records) == n_exp,
          f"records={len(records)} expected={n_exp}")
    r.chk(prefix + "window_starts_25_grid",
          starts == [25 * k for k in range(n_exp)], f"starts={starts[:6]}...")
    rows: list[dict] = []
    n_q_eq = 0
    n_res_eq = 0
    n_hdr_ok = 0
    for k, x in enumerate(records):
        s = int(x["window_start_seq"])
        rr = x["result"]
        # RESULT_KEYS carry variant_id/model/flags (filter/source live in the
        # session ACK and in variant_id); the firmware writes the replay record
        # header flags as 0 (gesture_fw.c rh->flags = 0), so both must be 0.
        hdr_ok = (int(rr["variant_id"]) == v["variant_id"]
                  and int(rr["model"]) == mid
                  and int(x["flags"]) == 0
                  and int(rr["flags"]) == 0
                  and int(x["window_index"]) == k)
        n_hdr_ok += int(hdr_ok)
        if s + 150 > N:
            rows.append({"window_index": k, "s": s, "q_equal": False,
                         "result_equal": False, "hdr_ok": bool(hdr_ok),
                         "pred": int(rr["pred"]),
                         "logits": [int(z) for z in rr["logits"]],
                         "ref_pred": None, "ref_logits": None})
            continue
        q = np.asarray(x["q"], dtype=np.int16)
        q_exp = GR.preprocess_window(filt_counts[s:s + 150], cond, input_f)
        q_eq = bool(np.array_equal(q, q_exp))
        se = software_eval(v["model"], cond, q)
        res_eq = bool(int(rr["pred"]) == se["pred"]
                      and [int(z) for z in rr["logits"]] == se["logits"])
        n_q_eq += int(q_eq)
        n_res_eq += int(res_eq)
        rows.append({"window_index": k, "s": s, "t_us": int(x["t_us"]),
                     "flags": int(x["flags"]),
                     "pred": int(rr["pred"]), "ref_pred": int(se["pred"]),
                     "logits": [int(z) for z in rr["logits"]],
                     "ref_logits": [int(z) for z in se["logits"]],
                     "q_equal": q_eq, "result_equal": res_eq,
                     "hdr_ok": bool(hdr_ok),
                     "q_sha256": P4.sha256_bytes(q.tobytes())[:16],
                     "timing": [int(z) for z in rr["timing"]]})
    vacuous_ok = n_exp > 0 or len(records) == 0
    r.chk(prefix + "q_bit_exact_all",
          n_q_eq == n_exp and vacuous_ok, f"{n_q_eq}/{n_exp}")
    r.chk(prefix + "result_equal_software_all",
          n_res_eq == n_exp and vacuous_ok, f"{n_res_eq}/{n_exp}")
    r.chk(prefix + "record_headers_ok", n_hdr_ok == len(records),
          f"{n_hdr_ok}/{len(records)}")
    mism = [{"window_index": row["window_index"], "s": row["s"],
             "q_equal": row["q_equal"], "result_equal": row["result_equal"],
             "hdr_ok": row["hdr_ok"], "pred": row["pred"],
             "ref_pred": row["ref_pred"]}
            for row in rows
            if not (row["q_equal"] and row["result_equal"] and row["hdr_ok"])]
    info = {"n_expected_windows": int(n_exp), "n_records": len(records),
            "n_q_equal": int(n_q_eq), "n_result_equal": int(n_res_eq),
            "n_hdr_ok": int(n_hdr_ok)}
    return rows, mism[:100], info


def _replay_status_checks(r: _Run, st: dict, v: dict, sm: dict,
                          expect_clear: bool = True, prefix: str = "") -> None:
    def chk(name, cond_ok, detail=""):
        r.chk(prefix + name, cond_ok, detail)

    chk("status_variant_id", int(st["variant_id"]) == v["variant_id"],
        f"variant_id={st['variant_id']}")
    if expect_clear:
        chk("status_sticky_clear",
            not any(bool(st["status_bits"][k]) for k in STICKY_BITS),
            str(st["status_bits"]))
        chk("status_ring_stall_clear", not st["status_bits"]["ring_stall"],
            str(st["status_bits"]))
    chk("status_ring0_writes_eq_summary",
        int(st["ring0_write_count"]) == int(sm["n_samples_written"]),
        f"status={st['ring0_write_count']} summary={sm['n_samples_written']}")
    chk("status_src_count_eq_summary",
        int(st["src_count"]) == int(sm["src_count"]),
        f"status={st['src_count']} summary={sm['src_count']}")
    chk("status_filter_out_eq_summary",
        int(st["filter_out_count"]) == int(sm["filter_out_count"]),
        f"status={st['filter_out_count']} summary={sm['filter_out_count']}")
    chk("status_ctrl_zero", int(st["ctrl"]) == 0, f"ctrl={st['ctrl']:#x}")


def _ack_checks(r: _Run, ack: dict, v: dict, flags: int,
                prefix: str = "") -> None:
    r.chk(prefix + "ack_variant_id", int(ack["variant_id"]) == v["variant_id"],
          f"variant_id={ack['variant_id']}")
    r.chk(prefix + "ack_model", int(ack["model"]) == ACC.MODEL_ID[v["model"]],
          f"model={ack['model']}")
    r.chk(prefix + "ack_filter",
          int(ack["filter"]) == ACC.FILTER_ID[v["filter"]],
          f"filter={ack['filter']}")
    r.chk(prefix + "ack_source",
          int(ack["source"]) == ACC.SOURCE_ID[v["source"]],
          f"source={ack['source']}")
    r.chk(prefix + "ack_flags", int(ack["flags"]) == int(flags),
          f"flags={ack['flags']:#x} expected={flags:#x}")
    r.chk(prefix + "ack_window_hop_input_f",
          int(ack["window"]) == 150 and int(ack["hop"]) == 25 and
          int(ack["input_f"]) == v["input_f"],
          f"window={ack['window']} hop={ack['hop']} input_f={ack['input_f']}")


def _summary_ints(sm: dict) -> dict:
    return {k: int(sm[k]) for k in sm
            if isinstance(sm[k], (int, np.integer)) and not isinstance(sm[k], bool)}


def _run_replay_backpressure(c: GC.GestureClient, v: dict,
                             project: str) -> dict:
    r = _Run()
    cond = v["filter"]
    counts = V3.load_csv_counts(V3.RECORDING, 636).astype(np.int16)
    N = int(len(counts))
    flags = GC.replay_flags(warm=v["has_filter"], filter_en=v["has_filter"])
    filt_counts = MLF.filter_counts(counts, cond, init="warm")
    t0 = time.perf_counter()
    ack = c.start_replay(flags)
    records, pushes, n_retries = _push_all(c, counts, CHUNK)
    sm = c.stop_replay()
    sess_s = time.perf_counter() - t0
    st = c.status()

    _ack_checks(r, ack, v, flags)
    _replay_summary_checks(r, sm, v, N, 0)
    rows, mism, rec_info = _replay_records_check(r, records, v, filt_counts,
                                                 flags, N)
    _replay_status_checks(r, st, v, sm)
    ms = [p["host_ms"] for p in pushes]
    r.chk("no_retries", n_retries == 0, f"n_retries={n_retries}")
    r.chk("n_chunks_expected", len(pushes) == (N + CHUNK - 1) // CHUNK,
          f"chunks={len(pushes)} expected={(N + CHUNK - 1) // CHUNK}")
    r.chk("all_samples_accepted",
          sum(p["accepted"] for p in pushes) == N,
          f"accepted={sum(p['accepted'] for p in pushes)} N={N}")

    evidence = {
        "recording": P4.rel(V3.RECORDING), "n_samples": N,
        "n_chunks": len(pushes), "n_retries": int(n_retries),
        "expected_wrap": 0, "expected_windows": rec_info["n_expected_windows"],
        "push_stats": {
            "host_ms": P4.stats(ms),
            "host_ms_per_sample": P4.stats(
                [p["host_ms"] / max(1, p["accepted"]) for p in pushes]),
            "accepted_per_push": P4.stats([p["accepted"] for p in pushes]),
        },
        "pushes": pushes,
        "summary": _summary_ints(sm),
        "status_after": _snapshot(st),
        "records_summary": rec_info,
        "mismatches": mism,
        "records": rows,
    }
    setup = {
        "flags": int(flags), "chunk": CHUNK, "chunk_ms": 0,
        "datapath_reset_at_start_replay": True,
        "host_elapsed_s": sess_s,
        "note": "max-rate push (128-sample mailbox chunks, no host delay); the "
                "firmware blocks on mailbox_ready when the PL is busy, observed "
                "as per-push host latency; a partial acceptance would be retried "
                "for the unaccepted suffix only",
    }
    return {"setup": setup, "evidence": evidence, "checks": r.checks,
            "violations": r.violations,
            "flags": flags, "duration_ms": 0,
            "note": "max-rate replay mailbox backpressure (replay)"}


def _run_ring_wrap_active(c: GC.GestureClient, v: dict,
                          project: str) -> dict:
    r = _Run()
    cond = v["filter"]
    a = V3.load_csv_counts(V3.RECORDING, 636)
    b = V3.load_csv_counts(V3.RECORDING_B, 564)
    big = np.concatenate([a, b], axis=0).astype(np.int16)
    N = int(len(big))
    assert N == 1200, N
    flags = GC.replay_flags(warm=v["has_filter"], filter_en=v["has_filter"])
    filt_counts = MLF.filter_counts(big, cond, init="warm")
    exp_wrap = (N - 1) // GP.RING_DEPTH
    t0 = time.perf_counter()
    ack = c.start_replay(flags)
    records, pushes, n_retries = _push_all(c, big, CHUNK)
    sm = c.stop_replay()
    sess_s = time.perf_counter() - t0
    st = c.status()

    _ack_checks(r, ack, v, flags)
    _replay_summary_checks(r, sm, v, N, exp_wrap)
    rows, mism, rec_info = _replay_records_check(r, records, v, filt_counts,
                                                 flags, N)
    _replay_status_checks(r, st, v, sm)
    ms = [p["host_ms"] for p in pushes]
    r.chk("no_retries", n_retries == 0, f"n_retries={n_retries}")
    r.chk("wrap_count_positive", int(sm["ring0_wrap_count"]) == exp_wrap and exp_wrap >= 1,
          f"wrap={sm['ring0_wrap_count']} expected={exp_wrap}")
    r.chk("status_ring0_wrap_eq_summary",
          int(st["ring0_wrap_count"]) == int(sm["ring0_wrap_count"]),
          f"status={st['ring0_wrap_count']} summary={sm['ring0_wrap_count']}")
    r.chk("no_unread_overwrite_evidence",
          len(records) == rec_info["n_expected_windows"] and
          rec_info["n_q_equal"] == rec_info["n_expected_windows"] and
          rec_info["n_result_equal"] == rec_info["n_expected_windows"] and
          int(sm["n_pending_unread"]) == 0 and int(sm["n_missing"]) == 0 and
          int(sm["n_gap_events"]) == 0 and int(sm["n_windows_rejected"]) == 0,
          f"records={len(records)}/{rec_info['n_expected_windows']} "
          f"q_eq={rec_info['n_q_equal']} res_eq={rec_info['n_result_equal']} "
          f"pending={sm['n_pending_unread']} missing={sm['n_missing']} "
          f"gaps={sm['n_gap_events']} rejected={sm['n_windows_rejected']}")

    evidence = {
        "recordings": [P4.rel(V3.RECORDING), P4.rel(V3.RECORDING_B)],
        "n_samples": N, "n_chunks": len(pushes), "n_retries": int(n_retries),
        "expected_wrap": int(exp_wrap), "expected_windows": rec_info["n_expected_windows"],
        "filter_reference_note": "single replay session; host reference filters the "
                                 "concatenated 1200-sample stream with one warm start",
        "push_stats": {"host_ms": P4.stats(ms),
                       "accepted_per_push": P4.stats([p["accepted"] for p in pushes])},
        "summary": _summary_ints(sm),
        "status_after": _snapshot(st),
        "records_summary": rec_info,
        "mismatches": mism,
        "records": rows,
    }
    setup = {
        "flags": int(flags), "chunk": CHUNK,
        "datapath_reset_at_start_replay": True,
        "host_elapsed_s": sess_s,
        "note": "1200 samples in one session wrap ring0 once while the reader "
                "consumes the 25-grid windows; every emitted window is complete, "
                "contiguous and bit-exact",
    }
    return {"setup": setup, "evidence": evidence, "checks": r.checks,
            "violations": r.violations,
            "flags": flags, "duration_ms": 0,
            "note": "ring wrap with active reader, no unread overwrite (replay)"}


def _run_iir_framing(c: GC.GestureClient, v: dict, project: str) -> dict:
    r = _Run()
    input_f = v["input_f"]
    flags = GC.replay_flags(warm=True, filter_en=True)
    x = V3.load_csv_counts(V3.RECORDING, 32).astype(np.int16)
    N = int(len(x))
    t0 = time.perf_counter()
    ack = c.start_replay(flags)
    malformed: list[int] = []
    dbg_log: list[dict] = []
    last_dbg = 0
    for i in range(N):
        dbg = 1 if i == 10 else (2 if i == 21 else 0)
        if dbg != last_dbg:
            resp = c.debug_cfg(dbg)
            dbg_log.append({"i": i, "debug_cfg": int(dbg),
                            "value": int(resp["value"])})
            last_dbg = dbg
            if dbg:
                malformed.append(i)
        rsp = c.mailbox_push(x[i:i + 1])
        if int(rsp["n_accepted"]) != 1:
            raise RuntimeError(f"push at {i}: n_accepted={rsp['n_accepted']}")
    c.debug_cfg(0)
    sm = c.stop_replay()
    st = c.status()
    sess_s = time.perf_counter() - t0

    _ack_checks(r, ack, v, flags)
    r.chk("malformed_indices", malformed == [10, 21], f"malformed={malformed}")
    r.chk("debug_cfg_logged",
          [d["value"] for d in dbg_log] == [d["debug_cfg"] for d in dbg_log],
          str(dbg_log))
    r.chk("written_eq_32",
          int(sm["n_samples_written"]) == N and int(sm["src_count"]) == N,
          f"written={sm['n_samples_written']} src={sm['src_count']} N={N}")
    r.chk("read_eq_32", int(sm["n_samples_read"]) == N,
          f"read={sm['n_samples_read']} N={N}")
    r.chk("filter_out_eq_32", int(sm["filter_out_count"]) == N,
          f"filter_out={sm['filter_out_count']} N={N}")
    r.chk("filter_err_eq_2", int(sm["filter_err_count"]) == 2,
          f"filter_err={sm['filter_err_count']}")
    r.chk("summary_stop_reason_host",
          int(sm["stop_reason"]) == GP.STOP_HOST,
          f"stop_reason={sm['stop_reason']}")
    r.chk("summary_ctrl_final_zero", int(sm["ctrl_final"]) == 0,
          f"ctrl_final={sm['ctrl_final']:#x}")
    r.chk("summary_wrap_zero", int(sm["ring0_wrap_count"]) == 0,
          f"wrap={sm['ring0_wrap_count']}")
    r.chk("status_ring0_writes_eq_32", int(st["ring0_write_count"]) == N,
          f"ring0_writes={st['ring0_write_count']} N={N}")
    r.chk("status_filter_err_eq_2", int(st["filter_err_count"]) == 2,
          f"filter_err={st['filter_err_count']}")
    r.chk("status_framing_error_sticky", st["status_bits"]["framing_error"],
          str(st["status_bits"]))
    r.chk("status_ring_stall_clear", not st["status_bits"]["ring_stall"],
          str(st["status_bits"]))

    ring0 = V3._read_ring(c, 0, 0, N)
    r.chk("ring0_valid_32", len(ring0) == N, f"valid={len(ring0)} N={N}")
    got = (np.array([s["ch"] for s in ring0], dtype=np.int16)
           if len(ring0) == N else np.zeros((0, 6), dtype=np.int16))
    valid_idx = [i for i in range(N) if i not in (10, 21)]
    mismatch = None
    if got.shape[0] == N:
        ref = MLF.iir_fixed(x[valid_idx], init="warm")
        got_valid = got[valid_idx]
        exact = bool(np.array_equal(got_valid, ref))
        if not exact:
            bad = np.argwhere(got_valid != ref)[0]
            mismatch = (f"first mismatch at valid idx {valid_idx[int(bad[0])]}: "
                        f"got {got_valid[tuple(bad)].tolist()} "
                        f"ref {ref[tuple(bad)].tolist()}")
        r.chk("recovered_valid_stream_exact", exact, mismatch or "")
        r.chk("malformed_outputs_zero",
              all(got[i].tolist() == [0] * 6 for i in (10, 21)),
              f"seq10={got[10].tolist()} seq21={got[21].tolist()}")
    else:
        r.chk("recovered_valid_stream_exact", False, "ring0 length != 32")
        r.chk("malformed_outputs_zero", False, "ring0 length != 32")

    c.status_clear()
    time.sleep(0.02)
    st2 = c.status()
    r.chk("status_clear_clears_framing_sticky",
          not st2["status_bits"]["framing_error"], str(st2["status_bits"]))
    r.chk("status_clear_keeps_filter_err_count",
          int(st2["filter_err_count"]) == 2,
          f"filter_err={st2['filter_err_count']}")

    # normal operation after the error clear: a fresh warm session must be clean
    x2 = V3.load_csv_counts(V3.RECORDING, 64).astype(np.int16)
    N2 = int(len(x2))
    ack2 = c.start_replay(flags)
    r2 = _Run()
    recs2, pushes2, retries2 = _push_all(c, x2, CHUNK)
    sm2 = c.stop_replay()
    st3 = c.status()
    _ack_checks(r2, ack2, v, flags, prefix="post_")
    _replay_summary_checks(r2, sm2, v, N2, 0, prefix="post_")
    _replay_records_check(r2, recs2, v, MLF.iir_fixed(x2, init="warm"),
                          flags, N2, prefix="post_")
    _replay_status_checks(r2, st3, v, sm2, prefix="post_")
    r2.chk("post_no_retries", retries2 == 0, f"retries={retries2}")
    ring0_p = V3._read_ring(c, 0, 0, N2)
    r2.chk("post_ring0_valid_64", len(ring0_p) == N2,
           f"valid={len(ring0_p)} N={N2}")
    exact_post = False
    if len(ring0_p) == N2:
        got2 = np.array([s["ch"] for s in ring0_p], dtype=np.int16)
        ref2 = MLF.iir_fixed(x2, init="warm")
        exact_post = bool(np.array_equal(got2, ref2))
        if not exact_post:
            bad = np.argwhere(got2 != ref2)[0]
            r2.chk("post_ring0_exact", False,
                   f"first mismatch at {int(bad[0])}: "
                   f"got {got2[tuple(bad)].tolist()} ref {ref2[tuple(bad)].tolist()}")
        else:
            r2.chk("post_ring0_exact", True)
    else:
        r2.chk("post_ring0_exact", False, "ring0 length != 64")
    # merge post_ checks into the scenario check set (names already prefixed)
    for k, val in r2.checks.items():
        if k in r.checks:
            raise RuntimeError(f"duplicate check name {k!r}")
        r.checks[k] = bool(val)
    r.violations.extend(r2.violations)

    evidence = {
        "recording": P4.rel(V3.RECORDING), "n_samples": N,
        "malformed_short_seq": 10, "malformed_long_seq": 21,
        "debug_cfg_log": dbg_log,
        "summary": _summary_ints(sm),
        "status_after": _snapshot(st),
        "status_after_clear": _snapshot(st2),
        "ring0_output": got.tolist() if got.shape[0] == N else None,
        "valid_stream_exact": bool(r.checks.get("recovered_valid_stream_exact")),
        "valid_stream_mismatch": mismatch,
        "malformed_outputs_zero": bool(r.checks.get("malformed_outputs_zero")),
        "next_valid_sample_after_each_malformed": {
            "after_seq_10": got[11].tolist() if got.shape[0] == N else None,
            "after_seq_21": got[22].tolist() if got.shape[0] == N else None,
        },
        "post_clear_replay": {
            "n_samples": N2, "n_chunks": len(pushes2), "n_retries": int(retries2),
            "summary": _summary_ints(sm2),
            "status_after": _snapshot(st3),
            "ring0_exact": exact_post,
            "window_count": len(recs2),
        },
        "host_elapsed_s": sess_s,
    }
    setup = {
        "flags": int(flags), "chunk": 1, "debug_cfg_injection": {
            "seq_10": 1, "seq_21": 2,
            "note": "DEBUG_CFG=1 injects a short IIR frame, 2 a long frame"},
        "post_clear": {"flags": int(flags), "chunk": CHUNK, "n_samples": N2},
        "datapath_reset_at_start_replay": True,
    }
    return {"setup": setup, "evidence": evidence, "checks": r.checks,
            "violations": r.violations,
            "flags": flags, "duration_ms": 0,
            "note": "malformed short/long IIR frames + next-valid recovery (IIR replay)"}


_SCENARIOS = {
    "source_stall_gap": _run_source_stall_gap,
    "filter_stall": _run_filter_stall,
    "unread_overwrite": _run_unread_overwrite,
    "replay_backpressure": _run_replay_backpressure,
    "ring_wrap_active": _run_ring_wrap_active,
    "iir_framing": _run_iir_framing,
}


def _run_one(board, project: str, scenario: str, repeat: int) -> dict:
    v = P4.parse_variant(project)
    if scenario not in scenarios_for(project):
        raise RuntimeError(f"scenario {scenario} not applicable to {project}")
    c = board.c
    before = board.call(lambda cc: cc.status(), retries=2)
    t_wall0 = time.monotonic()
    out = board.call(_SCENARIOS[scenario], v, project, retries=2)
    wall_s = time.monotonic() - t_wall0
    after = board.call(lambda cc: cc.status(), retries=2)

    checks = dict(out["checks"])
    violations = list(out["violations"])
    run_level = {
        "status_variant_id": int(after["variant_id"]) == v["variant_id"],
        "status_ctrl_zero_after": int(after["ctrl"]) == 0,
        "status_ring_stall_clear_after": not after["status_bits"]["ring_stall"],
        "status_sticky_clear_after": not any(
            bool(after["status_bits"][k]) for k in STICKY_BITS),
    }
    for k, val in run_level.items():
        checks[k] = bool(val)
        if not val:
            violations.append(f"{k}: status={_snapshot(after)}")
    ok = all(checks.values()) and len(violations) == 0

    rec = P4.base_record(
        SCHEMA, project, scenario, repeat, out["flags"],
        duration_ms=out["duration_ms"], note=out["note"],
        info=board.info, scripts=SCRIPTS)
    rec.update({
        "scenario": scenario,
        "setup": out["setup"],
        "counters_before": _snapshot(before),
        "counters_after": _snapshot(after),
        "evidence": out["evidence"],
        "checks": checks,
        "violations": violations[:100],
        "violations_count": len(violations),
        "failed_checks": sorted(k for k, val in checks.items() if not val),
        "host_wall_s": wall_s,
        "ok": bool(ok),
    })
    return rec


def _load_existing(json_path: Path, project: str, scenario: str,
                   repeat: int) -> dict | None:
    if not json_path.exists():
        return None
    try:
        rec = P4.read_json(json_path)
    except Exception:  # noqa: BLE001
        return None
    if rec.get("schema") != SCHEMA:
        return None
    if rec.get("variant", {}).get("project") != project:
        return None
    if rec.get("scenario") != scenario:
        return None
    if int(rec.get("run", {}).get("repeat", -1)) != repeat:
        return None
    return rec


def _print_run(rec: dict, skipped: bool) -> None:
    ev = rec["evidence"]
    tag = " (existing)" if skipped else ""
    bits = []
    for k in ("src_count", "src_drop_snapshot", "ring0_write_count", "accepted_count"):
        if k in ev:
            bits.append(f"{k}={ev[k]}")
    if "accepted_seq_gaps" in ev:
        bits.append(f"gaps={ev['accepted_seq_gaps'][:3]}")
    if "old_slots_valid_ring0" in ev:
        bits.append(f"old_valid={ev['old_slots_valid_ring0']}")
        bits.append(f"retained={ev['retained_valid_ring0']}")
    if "records_summary" in ev:
        rs = ev["records_summary"]
        bits.append(f"win={rs['n_records']}/{rs['n_expected_windows']} "
                    f"q_eq={rs['n_q_equal']} res_eq={rs['n_result_equal']}")
    if "summary" in ev:
        sm = ev["summary"]
        bits.append(f"wrap={sm.get('ring0_wrap_count')}")
    if "filter_err_eq_2" in rec["checks"]:
        bits.append(f"filter_err={ev['summary'].get('filter_err_count')}")
    print(f"  [{rec['run']['mode']:19s} run{rec['run']['repeat']}] "
          f"ok={rec['ok']}{tag} " + " ".join(bits), flush=True)
    if not rec["ok"]:
        print(f"    failed checks: {rec.get('failed_checks')}", flush=True)
        for msg in rec.get("violations", [])[:5]:
            print(f"    violation: {msg}", flush=True)


def main() -> int:
    ap = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--only", nargs="+", default=list(P4.VARIANTS),
                    help="projects to run (default: all twelve)")
    ap.add_argument("--scenario", nargs="+", default=None,
                    help="restrict to these scenarios")
    ap.add_argument("--repeats", type=int, default=REPEATS)
    ap.add_argument("--no-program", action="store_true",
                    help="skip initial programming (the live stall repeats still "
                         "reprogram the board to refresh the ring BRAM)")
    ap.add_argument("--fresh", action="store_true",
                    help="re-run and overwrite existing accounting outputs")
    ap.add_argument("--dev", action="store_true",
                    help="write under results/phase4/accounting_dev/ (dev preflight)")
    ap.add_argument("--port", default=None)
    args = ap.parse_args()

    projects = []
    for p in args.only:
        if p not in P4.VARIANTS:
            ap.error(f"unknown project {p}")
        projects.append(p)
    if args.scenario:
        known = set(_SCENARIOS)
        bad = [s for s in args.scenario if s not in known]
        if bad:
            ap.error(f"unknown scenario(s) {bad}")
    if args.repeats < 1:
        ap.error("repeats must be >= 1")
    out_dir = DEV_DIR if args.dev else OUT_DIR

    results: dict = {}
    failures: list = []
    expected_keys = []
    for project in projects:
        v = P4.parse_variant(project)
        scs = [s for s in scenarios_for(project)
               if args.scenario is None or s in args.scenario]
        if not scs:
            continue
        print(f"\n=== {project} ({', '.join(scs)}) ===", flush=True)
        board = ACC.Board(project, args.port)
        try:
            board.open(program=not args.no_program)
            print(f"  board: {board.info['project']} "
                  f"variant_id={board.info['variant_id']:#x} "
                  f"ping build={board.ping['build_id']}", flush=True)
        except Exception as exc:  # noqa: BLE001
            traceback.print_exc()
            failures.append((project, f"open: {type(exc).__name__}: {exc}"))
            print(f"  [FAIL] {project} open: {type(exc).__name__}: {exc}",
                  flush=True)
            board.close()
            for repeat in range(1, args.repeats + 1):
                for scenario in scs:
                    expected_keys.append((project, scenario, repeat))
            continue
        try:
            for repeat in range(1, args.repeats + 1):
                for scenario in scs:
                    key = (project, scenario, repeat)
                    expected_keys.append(key)
                    json_path = out_dir / f"{project}_{scenario}_run{repeat}.json"
                    existing = None if args.fresh else _load_existing(
                        json_path, project, scenario, repeat)
                    if existing is not None:
                        results[key] = {"ok": bool(existing.get("ok")), "skipped": True}
                        _print_run(existing, True)
                        continue
                    try:
                        if v["source"] == "live" and scenario != "unread_overwrite":
                            # Fresh bitstream configuration: the ring BRAM is only
                            # initialised by configuration, not by DATAPATH_RESET.
                            board.close()
                            board.open(program=True)
                        rec = _run_one(board, project, scenario, repeat)
                        P4.write_json(json_path, rec)
                        results[key] = {"ok": bool(rec["ok"]), "skipped": False}
                        _print_run(rec, False)
                    except Exception as exc:  # noqa: BLE001
                        traceback.print_exc()
                        failures.append(
                            (project, f"{scenario} run{repeat}: "
                                      f"{type(exc).__name__}: {exc}"))
                        print(f"  [FAIL] {project} {scenario} run{repeat}: "
                              f"{type(exc).__name__}: {exc}", flush=True)
                        board.reopen()
        finally:
            board.close()

    print("\n=== phase4_accounting summary ===")
    for (project, scenario, repeat), res in sorted(results.items()):
        print(f"  {project:28s} {scenario:19s} run{repeat} ok={res['ok']}"
              f"{' (existing)' if res['skipped'] else ''}")
    for project, msg in failures:
        print(f"  FAILED {project}: {msg}")
    all_ok = (not failures) and all(res["ok"] for res in results.values())
    if len(results) != len(expected_keys):
        all_ok = False
        print(f"  INCOMPLETE: {len(results)}/{len(expected_keys)} runs")
    print(f"RESULT: {'PASS' if all_ok else 'FAIL/INCOMPLETE'}")
    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main())
