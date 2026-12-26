#!/usr/bin/env python3
"""Phase 4 still-board live validation (docs/14-phase4-plan.md section 2.3).

For each of the six `*_live` builds (programmed once):

- three RATE runs (`live_flags(include_window=False, warm=filt,
  filter_en=filt)`, 30 s each): prediction period/rate, sample rate,
  first-prediction delay, eight-stage stage timings without the 1800 B q
  window in the response frame, counter reconciliation and no-unread-loss
  checks (ring wrap after 1024 samples is expected, not an error).  The rate
  runs double as the live half of the "ring wrap with active reader, no
  unread overwrite" accounting scenario.
- three CAPTURE runs (`include_window=True`, 30 s each): the same plus every
  logged window compared with the frozen software fixed-point reference
  (verify_phase3_board.software_eval), retained ring windows re-preprocessed
  on the host bit-exact against the board q, idle-dominance counts and the
  list of non-idle exceptions.

Sticky status bits are cleared and the status image is snapshotted before and
after every run.  Filtered builds record FILTER_BUSY_CYCLES and
FILTER_LAST_LATENCY from the after-run status image (per-sample and
per-window averages); a datapath reset right after each run verifies that the
filter counters are cleared by reset, so the after-run value is the total of
that run only.  Rate and capture timings are never pooled.

Outputs (default `results/phase4/live/still/`):
  <project>_rate_run{1..3}.json
  <project>_capture_run{1..3}.json + <project>_capture_run{1..3}.npz
--dev writes under results/phase4/live/still_dev/ instead.

Usage:
  .venv/bin/python host/phase4_live.py                  # all 6, 3 rate + 3 capture
  .venv/bin/python host/phase4_live.py --only gesture_cnn_fir_live --no-program
  .venv/bin/python host/phase4_live.py --dev --duration-ms 5000 --rate-runs 1 --capture-runs 1
"""
from __future__ import annotations

import argparse
import collections
import sys
import time
import traceback
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
for _p in (ROOT / "host", ROOT / "ml"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import gesture_client as GC  # noqa: E402
import gesture_proto as GP  # noqa: E402
import gesture_reference as GR  # noqa: E402
import phase4_common as P4  # noqa: E402
import phase4_accuracy as ACC  # noqa: E402  (reuse Board / program_variant / _check_info)
import verify_phase3_board as V3  # noqa: E402
from verify_phase3_board import software_eval  # noqa: E402

SCRIPTS = ("host/phase4_common.py", "host/phase4_accuracy.py", "host/phase4_live.py")
SCHEMA = "phase4-live-still-v1"
DURATION_MS = 30000
RATE_RUNS = 3
CAPTURE_RUNS = 3
OUT_DIR = P4.P4 / "live" / "still"
DEV_DIR = P4.P4 / "live" / "still_dev"
STICKY_BITS = ("framing_error", "live_overflow", "live_timeout", "mbox_overflow")
FILTER_CLOCK_MHZ = 100.0


# ------------------------------------------------------------------ helpers
def _ring_changes(st):
    return {
        "variant_id": st["variant_id"], "ctrl": st["ctrl"], "status": st["status"],
        "status_bits": st["status_bits"], "src_count": st["src_count"],
        "src_drop_count": st["src_drop_count"],
        "filter_busy_cycles": st["filter_busy_cycles"],
        "filter_last_latency": st["filter_last_latency"],
        "filter_out_count": st["filter_out_count"],
        "filter_err_count": st["filter_err_count"],
        "ring0_write_count": st["ring0_write_count"],
        "ring1_write_count": st["ring1_write_count"],
        "ring0_wrap_count": st["ring0_wrap_count"],
        "ring1_wrap_count": st["ring1_wrap_count"],
        "debug_cfg": st["debug_cfg"], "scratch": st["scratch"],
    }


def _pred_record(p: dict) -> dict:
    r = p["result"]
    return {
        "window_index": int(p["window_index"]),
        "window_start_seq": int(p["window_start_seq"]),
        "t_us": int(p["t_us"]),
        "host_rx_t_s": float(p["host_rx_t_s"]),
        "pred": int(r["pred"]),
        "logits": [int(x) for x in r["logits"]],
        "activity": [int(x) for x in r["activity"]],
        "flags": int(r["flags"]),
        "timing_named": {k: int(r["timing_named"][k]) for k in P4.TIMING_NAMES},
    }


def _pred_violations(preds, v, include_window: bool) -> tuple[list[str], dict]:
    viols = []
    n = len(preds)
    starts_ok = True
    for k, p in enumerate(preds):
        if int(p["variant_id"]) != v["variant_id"]:
            viols.append(f"win {k}: pred variant_id {p['variant_id']} != {v['variant_id']}")
        if int(p["model"]) != ACC.MODEL_ID[v["model"]]:
            viols.append(f"win {k}: pred model {p['model']}")
        if int(p["filter"]) != ACC.FILTER_ID[v["filter"]]:
            viols.append(f"win {k}: pred filter {p['filter']}")
        if int(p["source"]) != ACC.SOURCE_ID[v["source"]]:
            viols.append(f"win {k}: pred source {p['source']}")
        if int(p["window_index"]) != k:
            viols.append(f"win {k}: window_index {p['window_index']}")
        if int(p["window_start_seq"]) != 25 * k:
            starts_ok = False
            viols.append(f"win {k}: window_start_seq {p['window_start_seq']} != {25 * k}")
        r = p["result"]
        if int(r["variant_id"]) != v["variant_id"]:
            viols.append(f"win {k}: result variant_id {r['variant_id']}")
        if int(r["model"]) != ACC.MODEL_ID[v["model"]]:
            viols.append(f"win {k}: result model {r['model']}")
        if int(r["flags"]) != 0:
            viols.append(f"win {k}: result flags {r['flags']}")
        if len(r["logits"]) != len(P4.CLASS_NAMES):
            viols.append(f"win {k}: logits length {len(r['logits'])}")
        if include_window:
            if int(p["window_bytes"]) != 1800 or p["q"] is None or np.asarray(p["q"]).shape != (6, 150):
                viols.append(f"win {k}: q window bytes {p['window_bytes']} shape "
                             f"{None if p['q'] is None else np.asarray(p['q']).shape}")
        else:
            if int(p["window_bytes"]) != 0 or p["q"] is not None:
                viols.append(f"win {k}: unexpected q window in rate run")
        tn = r["timing_named"]
        if set(tn) != set(P4.TIMING_NAMES):
            viols.append(f"win {k}: timing keys {sorted(tn)}")
            continue
        t = {kk: int(tn[kk]) for kk in P4.TIMING_NAMES}
        if t["uart_rx"] != 0:
            viols.append(f"win {k}: uart_rx {t['uart_rx']} != 0 in live mode")
        for kk in ("win_prep", "input_write", "core_exec", "result_read"):
            if t[kk] <= 0:
                viols.append(f"win {k}: {kk} {t[kk]} <= 0")
        if t["ring_read"] < 0 or t["uart_tx"] < 0:
            viols.append(f"win {k}: negative timing")
        if t["total"] != t["ring_read"] + t["win_prep"] + t["input_write"] + t["core_exec"] + t["result_read"]:
            viols.append(f"win {k}: total {t['total']} != sum of stages")
    return viols, {"starts_25_grid": bool(starts_ok), "n_windows": n}


def _reconcile(sm, preds, v, duration_ms, include_window) -> tuple[dict, dict, dict]:
    N = int(sm["n_samples_written"])
    n_read = int(sm["n_samples_read"])
    pending = int(sm["n_pending_unread"])
    n_pred = len(preds)
    exp_win = (n_read - 150) // 25 + 1 if n_read >= 150 else 0
    exp_wrap = (N - 1) // 1024 if N >= 1 else 0
    elapsed_ms = int(sm["elapsed_ms"])
    sample_rate_hz = N / (elapsed_ms / 1000.0) if elapsed_ms > 0 else None
    checks = {
        "summary_variant_id": int(sm["variant_id"]) == v["variant_id"],
        "summary_duration_ms_requested": int(sm["duration_ms"]) == duration_ms,
        "stop_reason_duration": int(sm["stop_reason"]) == GP.STOP_DURATION,
        "elapsed_ms_ge_duration_minus_500": elapsed_ms >= duration_ms - 500,
        "read_plus_pending_eq_written": n_read + pending == N,
        "pending_unread_le_1": pending <= 1,
        "missing_zero": int(sm["n_missing"]) == 0,
        "gap_events_zero": int(sm["n_gap_events"]) == 0,
        "windows_rejected_zero": int(sm["n_windows_rejected"]) == 0,
        "src_count_eq_samples": int(sm["src_count"]) == N,
        "src_drop_zero": int(sm["src_drop_count"]) == 0,
        "windows_used_eq_expected": int(sm["n_windows_used"]) == exp_win,
        "predictions_eq_windows_used": int(sm["n_predictions"]) == n_pred,
        "predictions_eq_expected": n_pred == exp_win,
        "ring0_wrap_eq_expected": int(sm["ring0_wrap_count"]) == exp_wrap,
        "ctrl_final_zero": int(sm["ctrl_final"]) == 0,
        "sample_rate_plausible": sample_rate_hz is not None and 95.0 <= sample_rate_hz <= 112.0,
        "has_windows": n_pred >= 1,
    }
    if v["has_filter"]:
        checks.update({
            "filter_out_eq_samples": int(sm["filter_out_count"]) == N,
            "filter_err_zero": int(sm["filter_err_count"]) == 0,
            "ring1_write_eq_samples": int(sm["ring1_write_count"]) == N,
            "ring1_wrap_eq_expected": int(sm["ring1_wrap_count"]) == exp_wrap,
        })
    else:
        checks.update({
            "raw_filter_counts_zero": (int(sm["filter_out_count"]) == 0 and
                                       int(sm["filter_err_count"]) == 0 and
                                       int(sm["ring1_write_count"]) == 0),
            "raw_ring1_wrap_zero": int(sm["ring1_wrap_count"]) == 0,
        })
    recon = {
        "n_samples_written": N, "n_samples_read": n_read,
        "n_pending_unread": pending, "expected_windows_from_read": exp_win,
        "n_predictions": n_pred, "expected_ring0_wrap": exp_wrap,
        "elapsed_ms": elapsed_ms, "duration_ms_requested": duration_ms,
        "sample_rate_hz": sample_rate_hz,
        "sample_period_ms_mean": (elapsed_ms / N) if N else None,
        "include_window": bool(include_window),
    }
    return checks, recon, {"expected_windows": exp_win, "expected_wrap": exp_wrap}


def _status_checks(after, sm, v) -> dict:
    bits = after["status_bits"]
    checks = {
        "status_variant_id": int(after["variant_id"]) == v["variant_id"],
        "status_sticky_clear": not any(bool(bits.get(k)) for k in STICKY_BITS),
        "status_ring_stall_clear": not bool(bits.get("ring_stall")),
        "status_ring0_write_eq_summary": int(after["ring0_write_count"]) == int(sm["n_samples_written"]),
        "status_src_count_eq_summary": int(after["src_count"]) == int(sm["src_count"]),
        "status_src_drop_eq_summary": int(after["src_drop_count"]) == int(sm["src_drop_count"]),
        "status_filter_out_eq_summary": int(after["filter_out_count"]) == int(sm["filter_out_count"]),
        "status_filter_err_eq_summary": int(after["filter_err_count"]) == int(sm["filter_err_count"]),
        "status_ring1_write_eq_summary": int(after["ring1_write_count"]) == int(sm["ring1_write_count"]),
    }
    return checks


def _rate_summary(preds, sm, recon) -> dict:
    n = len(preds)
    t_us = [int(p["t_us"]) for p in preds]
    h_s = [float(p["host_rx_t_s"]) for p in preds]
    dt = np.diff(t_us) if n > 1 else np.array([], dtype=np.float64)
    dh = np.diff(h_s) * 1000.0 if n > 1 else np.array([], dtype=np.float64)
    out = {
        "n_windows": n,
        "first_prediction_t_us": int(t_us[0]) if n else None,
        "first_prediction_host_s": h_s[0] if n else None,
        "t_us_monotonic": bool(np.all(np.diff(t_us) > 0)) if n > 1 else True,
        "host_rx_t_monotonic": bool(np.all(np.diff(h_s) >= 0)) if n > 1 else True,
        "prediction_period_us": P4.stats(dt),
        "host_arrival_period_ms": P4.stats(dh),
        "prediction_rate_hz_from_t_us": (1e6 / float(dt.mean())) if dt.size else None,
        "prediction_rate_hz_span": ((n - 1) * 1e6 / float(t_us[-1] - t_us[0])) if n > 1 and t_us[-1] > t_us[0] else None,
        "prediction_period_plausible": bool(np.all((dt >= 200000) & (dt <= 300000))) if dt.size else True,
        "first_prediction_delay_plausible": bool(1300000 <= t_us[0] <= 2000000) if n else False,
        "sample_rate_hz": recon["sample_rate_hz"],
        "sample_period_ms_mean": recon["sample_period_ms_mean"],
    }
    return out


def _class_summary(preds, max_listed: int = 200) -> dict:
    counts = collections.Counter(int(p["result"]["pred"]) for p in preds)
    n = len(preds)
    named = {}
    for k in range(len(P4.CLASS_NAMES)):
        if counts.get(k, 0):
            named[P4.CLASS_NAMES[k]] = int(counts.get(k, 0))
    idle = int(counts.get(P4.IDLE_CLASS, 0))
    exceptions_all = []
    for p in preds:
        r = p["result"]
        if int(r["pred"]) != P4.IDLE_CLASS:
            exceptions_all.append({
                "window_index": int(p["window_index"]),
                "window_start_seq": int(p["window_start_seq"]),
                "t_us": int(p["t_us"]),
                "pred": int(r["pred"]),
                "class": P4.CLASS_NAMES[int(r["pred"])],
                "logits": [int(x) for x in r["logits"]],
            })
    return {
        "prediction_counts": named,
        "prediction_counts_all_classes": {P4.CLASS_NAMES[k]: int(counts.get(k, 0))
                                          for k in range(len(P4.CLASS_NAMES))},
        "idle_count": idle,
        "idle_fraction": (idle / n) if n else None,
        "idle_dominant": bool(n > 0 and idle > n / 2.0),
        "n_exceptions": len(exceptions_all),
        "exceptions": exceptions_all[:max_listed],
        "exceptions_truncated": len(exceptions_all) > max_listed,
    }


def _filter_metrics(before, after, reset_st, N, n_win, has_filter) -> tuple[dict, dict]:
    if not has_filter:
        return ({
            "applicable": False,
            "note": "raw build: no PL filter; filter and ring1 registers read 0 (tied off in PL core)",
            "busy_cycles_before": int(before["filter_busy_cycles"]),
            "busy_cycles_after": int(after["filter_busy_cycles"]),
            "last_latency_cycles_after": int(after["filter_last_latency"]),
        }, {
            "reset_clears_filter_counters": int(reset_st["filter_busy_cycles"]) == 0,
            "reset_last_latency_zero": int(reset_st["filter_last_latency"]) == 0,
        })
    busy = int(after["filter_busy_cycles"])
    last = int(after["filter_last_latency"])
    busy_before = int(before["filter_busy_cycles"])
    metrics = {
        "applicable": True,
        "clock_mhz": FILTER_CLOCK_MHZ,
        "busy_cycles_before": busy_before,
        "busy_cycles_after": busy,
        "busy_cycles_delta_before_to_after": busy - busy_before,
        "last_latency_cycles": last,
        "busy_us_total": busy / FILTER_CLOCK_MHZ,
        "busy_cycles_per_sample": (busy / N) if N else None,
        "busy_us_per_sample": (busy / FILTER_CLOCK_MHZ / N) if N else None,
        "busy_cycles_per_window": (busy / n_win) if n_win else None,
        "busy_us_per_window": (busy / FILTER_CLOCK_MHZ / n_win) if n_win else None,
        "last_latency_us": last / FILTER_CLOCK_MHZ,
        "note": "FILTER_BUSY_CYCLES is a 100 MHz cycle counter incremented while the PL "
                "filter is busy; FILTER_LAST_LATENCY is the cycle count of the last "
                "processed sample (the first sample after reset also includes warm-up "
                "preload).  The live run start applies DATAPATH_RESET, which resets the "
                "filter counters (verified by the post-run reset check), so the after-run "
                "value is the total for this run only.",
    }
    reset_checks = {
        "reset_clears_filter_counters": int(reset_st["filter_busy_cycles"]) == 0,
        "reset_last_latency_zero": int(reset_st["filter_last_latency"]) == 0,
    }
    return metrics, reset_checks


def _capture_eval(v, preds, ring0, ring1) -> dict:
    """Per-window software parity, retained-ring q verification, ring sanity."""
    cond, input_f = v["filter"], v["input_f"]
    n = len(preds)
    soft_pred = np.zeros(n, dtype=np.int64)
    soft_logits = np.zeros((n, 5), dtype=np.int64)
    pred_equal = np.zeros(n, dtype=bool)
    logits_equal = np.zeros(n, dtype=bool)
    q_checked = np.zeros(n, dtype=bool)
    q_equal = np.zeros(n, dtype=bool)
    q_max_diff = np.zeros(n, dtype=np.int64)
    q_sha = []
    ring0_map = {int(s["seq"]): np.asarray(s["ch"], dtype=np.int16) for s in ring0}
    q_mismatches = []
    res_mismatches = []
    for i, p in enumerate(preds):
        q = np.asarray(p["q"], dtype=np.int16).reshape(6, 150)
        q_sha.append(P4.sha256_bytes(q.tobytes()))
        ev = software_eval(v["model"], cond, q)
        soft_pred[i] = int(ev["pred"])
        soft_logits[i] = np.asarray(ev["logits"], dtype=np.int64).reshape(5)
        pred_equal[i] = int(ev["pred"]) == int(p["result"]["pred"])
        logits_equal[i] = [int(x) for x in ev["logits"]] == [int(x) for x in p["result"]["logits"]]
        if not (pred_equal[i] and logits_equal[i]):
            res_mismatches.append({
                "window_index": int(p["window_index"]),
                "window_start_seq": int(p["window_start_seq"]),
                "board_pred": int(p["result"]["pred"]),
                "board_logits": [int(x) for x in p["result"]["logits"]],
                "software_pred": int(ev["pred"]),
                "software_logits": [int(x) for x in ev["logits"]],
            })
        s = int(p["window_start_seq"])
        if all((s + k) in ring0_map for k in range(GP.WINDOW)):
            win = np.stack([ring0_map[s + k] for k in range(GP.WINDOW)]).astype(np.int16)
            qexp = np.asarray(GR.preprocess_window(win, cond, input_f), dtype=np.int16)
            q_checked[i] = True
            q_equal[i] = bool(np.array_equal(q, qexp))
            q_max_diff[i] = int(np.abs(q.astype(np.int32) - qexp.astype(np.int32)).max())
            if not q_equal[i]:
                q_mismatches.append({
                    "window_index": int(p["window_index"]),
                    "window_start_seq": int(p["window_start_seq"]),
                    "max_abs_lsb_diff": int(q_max_diff[i]),
                })
    n_checked = int(q_checked.sum())
    parity = {
        "n_windows": n,
        "pred_equal": int(pred_equal.sum()),
        "logits_equal": int(logits_equal.sum()),
        "pred_agree_rate": (float(pred_equal.mean()) if n else None),
        "logits_agree_rate": (float(logits_equal.mean()) if n else None),
        "all_pred_equal": bool(pred_equal.all()) if n else False,
        "all_logits_equal": bool(logits_equal.all()) if n else False,
        "n_mismatches": len(res_mismatches),
        "mismatches": res_mismatches,
    }
    q_par = {
        "n_windows": n,
        "n_checked": n_checked,
        "n_not_retained": n - n_checked,
        "n_equal": int(q_equal.sum()),
        "q_equal_rate_checked": (float(q_equal[q_checked].mean()) if n_checked else None),
        "all_equal": bool(q_equal[q_checked].all()) if n_checked else False,
        "max_abs_lsb_diff": int(q_max_diff.max()) if n else 0,
        "n_mismatches": len(q_mismatches),
        "mismatches": q_mismatches,
        "note": "window verified when all 150 raw/ring0 samples of its start sequence are still "
                "retained in the last 1024 ring0 slots after stop; q recomputed on the host with "
                "gesture_reference.preprocess_window from the retained ring0 samples "
                "(filtered builds: ring0 already holds the filtered samples).",
    }
    ring_info = {"n_ring0": len(ring0), "n_ring1": len(ring1) if ring1 is not None else None}
    checks = {
        "parity_pred_all_equal": parity["all_pred_equal"],
        "parity_logits_all_equal": parity["all_logits_equal"],
        "q_verified_ge_1": n_checked >= 1,
        "q_all_verified_equal": q_par["all_equal"],
    }
    if ring1 is not None:
        seqs0 = [int(s["seq"]) for s in ring0]
        seqs1 = [int(s["seq"]) for s in ring1]
        checks["ring1_seqs_eq_ring0_seqs"] = bool(seqs0 == seqs1)
        raw_src = np.asarray([s["ch"] for s in ring1], dtype=np.int16) if ring1 else None
        ring_info["ring1_seqs_eq_ring0"] = bool(seqs0 == seqs1)
    else:
        raw_src = np.asarray([s["ch"] for s in ring0], dtype=np.int16) if ring0 else None
    if raw_src is not None and len(raw_src):
        means = raw_src.astype(np.float64).mean(axis=0)
        maxabs = np.abs(raw_src.astype(np.float64)).max(axis=0)
        ring_info["raw_channel_means"] = means.tolist()
        ring_info["raw_channel_maxabs"] = maxabs.tolist()
        checks["sensor_gravity_on_az"] = bool(abs(means[5]) > 4000)
        checks["sensor_gyro_small"] = bool(max(abs(means[0]), abs(means[1]), abs(means[2])) < 2500)
    else:
        checks["sensor_gravity_on_az"] = False
        checks["sensor_gyro_small"] = False
    arrays = {
        "window_index": np.asarray([int(p["window_index"]) for p in preds], dtype=np.int64),
        "window_start_seq": np.asarray([int(p["window_start_seq"]) for p in preds], dtype=np.int64),
        "t_us": np.asarray([int(p["t_us"]) for p in preds], dtype=np.int64),
        "host_rx_t_s": np.asarray([float(p["host_rx_t_s"]) for p in preds], dtype=np.float64),
        "pred": np.asarray([int(p["result"]["pred"]) for p in preds], dtype=np.int64),
        "logits": np.asarray([[int(x) for x in p["result"]["logits"]] for p in preds],
                             dtype=np.int64).reshape(n, 5),
        "activity": np.asarray([[int(x) for x in p["result"]["activity"]] for p in preds],
                               dtype=np.int64).reshape(n, 4),
        "timing": np.asarray([[int(p["result"]["timing_named"][k]) for k in P4.TIMING_NAMES]
                              for p in preds], dtype=np.int64).reshape(n, 8),
        "timing_names": np.asarray(P4.TIMING_NAMES, dtype="U16"),
        "flags": np.asarray([int(p["result"]["flags"]) for p in preds], dtype=np.int64),
        "soft_pred": soft_pred, "soft_logits": soft_logits,
        "pred_equal": pred_equal, "logits_equal": logits_equal,
        "q_checked": q_checked, "q_equal": q_equal, "q_max_abs_diff": q_max_diff,
        "q_sha256": np.asarray(q_sha, dtype="U64"),
        "ring0_seq": np.asarray([int(s["seq"]) for s in ring0], dtype=np.int64),
        "ring0_ch": np.asarray([s["ch"] for s in ring0], dtype=np.int16).reshape(len(ring0), 6),
    }
    if ring1 is not None:
        arrays["ring1_seq"] = np.asarray([int(s["seq"]) for s in ring1], dtype=np.int64)
        arrays["ring1_ch"] = np.asarray([s["ch"] for s in ring1], dtype=np.int16).reshape(len(ring1), 6)
    return {"parity": parity, "q": q_par, "ring": ring_info, "checks": checks, "arrays": arrays}


def _timing_note(include_window: bool) -> dict:
    return {
        "stages": list(P4.TIMING_NAMES),
        "uart_rx": "0 in live mode (PL-paced source; no host UART RX per window)",
        "ring_read": "accumulated ring-read time of the samples consumed since the previous "
                     "window (150 samples for window 0, 25 samples per subsequent window)",
        "win_prep": "firmware normalization/preprocess of the 150x6 window into q_cm",
        "input_write": "PS writes + guard words to the core input BRAM",
        "core_exec": "HLS CNN/SNN core execution (poll until done)",
        "result_read": "result/activity/encoder readback and guard/window integrity checks",
        "uart_tx": "firmware last_tx_us at result time = transmission time of the previous "
                   "frame (first window uses the previous command reply); " +
                   ("capture frames carry the 1800 B q window" if include_window else
                    "rate frames carry no q window (216 B)"),
        "total": "ring_read + win_prep + input_write + core_exec + result_read (excludes uart_tx)",
        "include_window": bool(include_window),
    }


def _run_one(board, project, mode, repeat, flags, duration_ms, npz_path: Path | None) -> dict:
    v = P4.parse_variant(project)
    c = board.c
    include_window = mode == "capture"
    if flags != GC.live_flags(include_window=include_window, warm=v["has_filter"],
                              filter_en=v["has_filter"]):
        raise RuntimeError(f"flags {flags:#x} do not match mode {mode}")
    c.status_clear()
    before = c.status()
    t_wall0 = time.monotonic()
    out = board.call(lambda cc: cc.run_live(duration_ms=duration_ms, max_windows=0,
                                            flags=flags, frame_timeout=5.0), retries=2)
    wall_s = time.monotonic() - t_wall0
    after = c.status()
    ack, preds, sm = out["ack"], out["predictions"], out["summary"]
    N = int(sm["n_samples_written"])

    ring0 = ring1 = None
    ring_start = max(0, N - GP.RING_DEPTH)
    ring_count = N - ring_start
    if include_window and ring_count > 0:
        ring0 = V3._read_ring(c, 0, ring_start, ring_count)
        if v["has_filter"]:
            ring1 = V3._read_ring(c, 1, ring_start, ring_count)

    c.datapath_reset(1 if v["has_filter"] else 0)
    reset_st = c.status()

    checks = {}
    checks.update({
        "ack_variant_id": int(ack["variant_id"]) == v["variant_id"],
        "ack_model": int(ack["model"]) == ACC.MODEL_ID[v["model"]],
        "ack_filter": int(ack["filter"]) == ACC.FILTER_ID[v["filter"]],
        "ack_source": int(ack["source"]) == ACC.SOURCE_ID[v["source"]],
        "ack_flags": int(ack["flags"]) == flags,
        "ack_window_hop_input_f": (int(ack["window"]) == 150 and int(ack["hop"]) == 25 and
                                   int(ack["input_f"]) == v["input_f"]),
    })
    recon_checks, recon, _ = _reconcile(sm, preds, v, duration_ms, include_window)
    checks.update(recon_checks)
    checks.update(_status_checks(after, sm, v))
    viols, pred_info = _pred_violations(preds, v, include_window)
    checks["pred_records_clean"] = len(viols) == 0
    n_win = len(preds)
    filt_metrics, reset_checks = _filter_metrics(before, after, reset_st, N, n_win,
                                                 v["has_filter"])
    checks.update(reset_checks)
    rate = _rate_summary(preds, sm, recon)
    checks["t_us_monotonic"] = rate["t_us_monotonic"]
    checks["host_rx_t_monotonic"] = rate["host_rx_t_monotonic"]
    checks["prediction_period_plausible"] = rate["prediction_period_plausible"]
    checks["first_prediction_delay_plausible"] = rate["first_prediction_delay_plausible"]
    timing = P4.timing_stats([p["result"]["timing_named"] for p in preds])

    cls = _class_summary(preds)
    rec = P4.base_record(
        SCHEMA, project, mode, repeat, flags, duration_ms=duration_ms,
        note=("still-board live rate run (include_window=False); board at rest, no active gesture"
              if mode == "rate" else
              "still-board live capture run (include_window=True); board at rest, no active gesture"),
        info=board.info, scripts=SCRIPTS)
    rec.update({
        "ack": {k: int(ack[k]) for k in ack},
        "counters_before": _ring_changes(before),
        "counters_after": _ring_changes(after),
        "reset_check": {
            "after_datapath_reset": {
                "filter_busy_cycles": int(reset_st["filter_busy_cycles"]),
                "filter_last_latency": int(reset_st["filter_last_latency"]),
                "ring0_write_count": int(reset_st["ring0_write_count"]),
                "ring1_write_count": int(reset_st["ring1_write_count"]),
            },
            "warm_arg": int(1 if v["has_filter"] else 0),
        },
        "summary": {k: int(sm[k]) for k in sm},
        "reconciliation": recon,
        "checks": checks,
        "violations_count": len(viols),
        "violations": viols[:100],
        "timing": {
            "stats_us": timing,
            "note": _timing_note(include_window),
        },
        "rate": rate,
        "classes": cls,
        "filter": filt_metrics,
        "host_elapsed_s": float(out["host_elapsed_s"]),
        "host_call_wall_s": wall_s,
        "ring_window": {"read": include_window and ring0 is not None,
                        "start_seq": int(ring_start), "count": int(ring_count)},
    })
    if mode == "rate":
        rec["predictions"] = [_pred_record(p) for p in preds]
        cap_checks = {}
    else:
        if ring0 is None:
            ring0 = []
        cap = _capture_eval(v, preds, ring0, ring1)
        cap_checks = cap.pop("checks")
        checks.update(cap_checks)
        rec["checks"] = checks
        rec["capture"] = {
            "parity": cap["parity"],
            "q": cap["q"],
            "ring": cap["ring"],
            "predictions_file": P4.rel(npz_path) if npz_path is not None else None,
        }
        if npz_path is not None:
            npz_path.parent.mkdir(parents=True, exist_ok=True)
            P4.write_npz(npz_path, **cap["arrays"])
    rec["ok"] = bool(all(checks.values()) and len(viols) == 0)
    rec["failed_checks"] = sorted(k for k, val in checks.items() if not val)
    return rec


def _load_existing(json_path: Path, npz_path: Path | None, project: str, mode: str,
                   repeat: int, flags: int, duration_ms: int):
    if not json_path.exists():
        return None
    if npz_path is not None and not npz_path.exists():
        return None
    try:
        rec = P4.read_json(json_path)
    except Exception:  # noqa: BLE001
        return None
    if rec.get("schema") != SCHEMA:
        return None
    if rec.get("variant", {}).get("project") != project:
        return None
    r = rec.get("run", {})
    if (r.get("mode") != mode or int(r.get("repeat", -1)) != repeat or
            int(r.get("flags", -1)) != flags or int(r.get("duration_ms", -1)) != duration_ms):
        return None
    return rec


def _print_run(rec: dict, skipped: bool) -> None:
    sm, rate = rec["summary"], rec["rate"]
    cls = rec["classes"]
    tag = " (existing)" if skipped else ""
    line = (f"  [{rec['run']['mode']:7s} {rec['run']['repeat']}] ok={rec['ok']}{tag} "
            f"samples={sm['n_samples_written']} pending={sm['n_pending_unread']} "
            f"win={rate['n_windows']} "
            f"sample_rate={rate['sample_rate_hz']:.2f}Hz "
            f"period_ms={(rate['prediction_period_us']['mean'] or 0.0) / 1000.0:.2f} "
            f"idle={cls['idle_count']}/{rate['n_windows']}")
    if rec["run"]["mode"] == "capture":
        cap = rec.get("capture", {})
        p, q = cap.get("parity", {}), cap.get("q", {})
        line += (f" sw_pred={p.get('pred_equal')}/{p.get('n_windows')} "
                 f"sw_logits={p.get('logits_equal')}/{p.get('n_windows')} "
                 f"q={q.get('n_equal')}/{q.get('n_checked')}")
    print(line, flush=True)
    if not rec["ok"]:
        print(f"    failed checks: {rec.get('failed_checks')}", flush=True)
        for v in rec.get("violations", [])[:5]:
            print(f"    violation: {v}", flush=True)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--only", nargs="+", default=list(P4.LIVE_VARIANTS),
                    help="live projects to run (default: all six)")
    ap.add_argument("--no-program", action="store_true")
    ap.add_argument("--part", choices=["rate", "capture", "all"], default="all")
    ap.add_argument("--fresh", action="store_true",
                    help="re-run and overwrite existing still-board outputs")
    ap.add_argument("--dev", action="store_true",
                    help="write under results/phase4/live/still_dev/ (dev preflight)")
    ap.add_argument("--duration-ms", type=int, default=DURATION_MS)
    ap.add_argument("--rate-runs", type=int, default=RATE_RUNS)
    ap.add_argument("--capture-runs", type=int, default=CAPTURE_RUNS)
    ap.add_argument("--port", default=None)
    args = ap.parse_args()
    projects = []
    for p in args.only:
        if p not in P4.LIVE_VARIANTS:
            ap.error(f"{p} is not a *_live project")
        projects.append(p)
    if args.duration_ms < 2000 or args.duration_ms > 600000:
        ap.error("duration-ms must be 2000..600000")
    out_dir = DEV_DIR if args.dev else OUT_DIR
    results = {}
    failures = []
    for project in projects:
        print(f"\n=== {project} ===", flush=True)
        v = P4.parse_variant(project)
        board = ACC.Board(project, args.port)
        try:
            board.open(program=not args.no_program)
            print(f"  board: {board.info['project']} variant_id={board.info['variant_id']:#x} "
                  f"ping build={board.ping['build_id']}", flush=True)
        except Exception as exc:  # noqa: BLE001
            traceback.print_exc()
            failures.append((project, f"open: {type(exc).__name__}: {exc}"))
            print(f"  [FAIL] {project} open: {type(exc).__name__}: {exc}", flush=True)
            board.close()
            continue
        try:
            for mode in ("rate", "capture"):
                if args.part != "all" and args.part != mode:
                    continue
                n_runs = args.rate_runs if mode == "rate" else args.capture_runs
                flags = GC.live_flags(include_window=(mode == "capture"),
                                      warm=v["has_filter"], filter_en=v["has_filter"])
                for repeat in range(1, n_runs + 1):
                    json_path = out_dir / f"{project}_{mode}_run{repeat}.json"
                    npz_path = (out_dir / f"{project}_{mode}_run{repeat}.npz"
                                if mode == "capture" else None)
                    key = (project, mode, repeat)
                    existing = None if args.fresh else _load_existing(
                        json_path, npz_path, project, mode, repeat, flags, args.duration_ms)
                    if existing is not None:
                        results[key] = {"ok": bool(existing.get("ok")), "skipped": True}
                        _print_run(existing, True)
                        continue
                    try:
                        rec = _run_one(board, project, mode, repeat, flags,
                                       args.duration_ms, npz_path)
                        P4.write_json(json_path, rec)
                        results[key] = {"ok": bool(rec["ok"]), "skipped": False}
                        _print_run(rec, False)
                    except Exception as exc:  # noqa: BLE001
                        traceback.print_exc()
                        failures.append((project, f"{mode} run{repeat}: {type(exc).__name__}: {exc}"))
                        print(f"  [FAIL] {project} {mode} run{repeat}: "
                              f"{type(exc).__name__}: {exc}", flush=True)
                        board.reopen()
        finally:
            board.close()
    print("\n=== phase4_live summary ===")
    n_ok = sum(1 for r in results.values() if r["ok"])
    for (project, mode, repeat), r in sorted(results.items()):
        print(f"  {project:28s} {mode:7s} run{repeat} ok={r['ok']}"
              f"{' (existing)' if r['skipped'] else ''}")
    for project, msg in failures:
        print(f"  FAILED {project}: {msg}")
    all_ok = (not failures) and all(r["ok"] for r in results.values())
    expected = len(projects) * (
        ((args.rate_runs if args.part in ("rate", "all") else 0) +
         (args.capture_runs if args.part in ("capture", "all") else 0)))
    if len(results) != expected:
        all_ok = False
        print(f"  INCOMPLETE: {len(results)}/{expected} runs")
    print(f"RESULT: {'PASS' if all_ok else 'FAIL/INCOMPLETE'}")
    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main())
