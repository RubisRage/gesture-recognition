#!/usr/bin/env python3
"""Phase 4 board accuracy campaign: exact-window direct test + replay parity.

For each of the six `*_replay` builds (docs/14-phase4-plan.md section 2):

1. Direct endpoint: the 2745 frozen protocol v1.1 test windows (prepared by
   scripts/phase4_prepare.py) are sent one by one to the board core via
   DIRECT_INFER with repeats=3 (repeats must agree).  Board predictions and
   logits are compared with the frozen fixed-point software reference; board
   metrics/per-class/confusion are computed from the board predictions.  A
   fixed shuffled 200-window subset is then sent as independent single
   requests to check history independence.

2. Replay supplement: every one of the 472 test recordings is replayed in its
   own session (warm filter state reset per recording) through the mailbox ->
   PL filter -> ring -> PS -> core path.  Emitted 25-grid windows are checked
   for counter reconciliation, bit-exact q vs the host physical route and
   result parity vs verify_phase3_board.software_eval.  Emitted windows that
   coincide with a frozen protocol window form a labelled overlap subset
   (supplementary accuracy only).

Every window/recording is appended to a JSONL checkpoint bound to the
variant, bitstream, ELF and input hashes; a mismatching checkpoint is refused
(use --fresh to discard).  Outputs (default):
  results/phase4/accuracy/<project>/direct.json + direct_records.npz +
    confusion.png + replay.json + replay_records.npz
--limit N runs a small preflight and writes under results/phase4/accuracy_dev/.

Usage:
  .venv/bin/python host/phase4_accuracy.py                 # all 6, direct+replay
  .venv/bin/python host/phase4_accuracy.py --only gesture_cnn_fir_replay --part direct
  .venv/bin/python host/phase4_accuracy.py --limit 50 --fresh   # dev preflight
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
import traceback
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
for _p in (ROOT / "host", ROOT / "ml"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import data as D  # noqa: E402
import filters as MLF  # noqa: E402
import gesture_client as GC  # noqa: E402
import gesture_proto as GP  # noqa: E402
import gesture_reference as GR  # noqa: E402
import model_utils as M  # noqa: E402
import phase4_common as P4  # noqa: E402
from verify_phase3_board import software_eval  # noqa: E402

SCRIPTS = ("host/phase4_common.py", "host/phase4_accuracy.py")
REPEATS = 3
SHUF_N = 200
SHUF_SEED = 20261226
CHUNK = 128
ACC_DIR = P4.P4 / "accuracy"
DEV_DIR = P4.P4 / "accuracy_dev"
LOG_DIR = P4.P4 / "logs"
MODEL_ID = {"cnn": 0, "snn": 1}
FILTER_ID = {"raw": 0, "fir": 1, "iir": 2}
SOURCE_ID = {"live": 0, "replay": 1}
COUNTER_KEYS = (
    "n_samples_written", "n_samples_read", "n_missing", "n_pending_unread",
    "n_gap_events", "n_windows_used", "n_windows_rejected", "n_predictions",
    "ring0_wrap_count", "ring1_wrap_count", "ring1_write_count", "src_count",
    "src_drop_count", "filter_out_count", "filter_err_count",
)
DET_SUMMARY_KEYS = COUNTER_KEYS + ("stop_reason", "ctrl_final")


# ------------------------------------------------------------------ helpers
def input_bundle_path(model: str, cond: str) -> Path:
    return P4.P4 / "inputs" / f"{model}_{cond}_test_q.npz"


def load_input_bundle(model: str, cond: str) -> tuple[Path, dict, np.lib.npyio.NpzFile]:
    path = input_bundle_path(model, cond)
    pre = P4.read_json(P4.P4 / "preflight" / "host_reference.json")
    meta = pre["inputs"][P4.rel(path)]
    if P4.sha256_file(path) != meta["file_sha256"]:
        raise RuntimeError(f"input bundle changed: {path}")
    z = np.load(path, allow_pickle=False)
    if P4.sha256_arrays([z[k] for k in (
            "q_tm", "q_cm", "y", "label", "recording_id", "window_id", "start",
            "ref_logits", "ref_pred")]) != meta["content_sha256"]:
        raise RuntimeError(f"input bundle content hash mismatch: {path}")
    return path, meta, z


def program_variant(project: str) -> None:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    log = LOG_DIR / f"{project}_program.log"
    with log.open("w") as f:
        r = subprocess.run(["scripts/program_phase3.sh", project], cwd=P4.ROOT,
                           stdout=f, stderr=subprocess.STDOUT, timeout=180)
    if r.returncode != 0:
        raise RuntimeError(f"program failed rc={r.returncode}, see {P4.rel(log)}")
    time.sleep(0.8)


def _check_info(info: dict, project: str) -> None:
    v = P4.parse_variant(project)
    P4.verify_board_info(info, project)
    if info["model"] != MODEL_ID[v["model"]]:
        raise RuntimeError(f"info.model {info['model']} != {MODEL_ID[v['model']]}")
    if info["filter"] != FILTER_ID[v["filter"]]:
        raise RuntimeError(f"info.filter {info['filter']} != {FILTER_ID[v['filter']]}")
    if info["source"] != SOURCE_ID[v["source"]]:
        raise RuntimeError(f"info.source {info['source']} != {SOURCE_ID[v['source']]}")
    if info["window"] != 150 or info["hop"] != 25:
        raise RuntimeError(f"info window/hop {info['window']}/{info['hop']} != 150/25")
    if info["has_filter"] != int(v["has_filter"]):
        raise RuntimeError("info.has_filter mismatch")


class Board:
    """Verified serial connection to one replay project with reconnect."""

    def __init__(self, project: str, port: str | None = None):
        self.project = project
        self.port = port or GC.default_port()
        self.v = P4.parse_variant(project)
        self.c = None
        self.ping = None
        self.info = None
        self.n_reconnects = 0

    def _connect(self):
        c = GC.GestureClient(self.port, timeout=2.0)
        try:
            ping = c.ping()
            if ping["magic"] != GP.PING_MAGIC or ping["version"] != GP.FW_VERSION:
                raise RuntimeError(f"bad ping {ping}")
            if ping["fs"] != 104 or ping["n_ch"] != 6 or ping["period_us"] != 9615:
                raise RuntimeError(f"unexpected ping {ping}")
            info = c.info()
            _check_info(info, self.project)
        except Exception:
            c.close()
            raise
        self.c, self.ping, self.info = c, ping, info

    def open(self, program: bool):
        if program:
            program_variant(self.project)
        self._connect()

    def reopen(self):
        try:
            if self.c is not None:
                self.c.close()
        except Exception:
            pass
        time.sleep(1.0)
        last = None
        for _ in range(3):
            try:
                self._connect()
                self.n_reconnects += 1
                return
            except Exception as exc:  # noqa: BLE001
                last = exc
                time.sleep(1.5)
        raise RuntimeError(f"reconnect failed: {last!r}")

    def close(self):
        try:
            if self.c is not None:
                self.c.close()
        except Exception:
            pass

    def call(self, fn, *args, retries: int = 3, **kwargs):
        """Call fn(client, *args) with reconnect on serial/timeout errors."""
        last = None
        for attempt in range(retries + 1):
            try:
                return fn(self.c, *args, **kwargs)
            except GC.GestureStatusError:
                raise
            except (TimeoutError, OSError, GC.GestureError) as exc:
                last = exc
                if attempt >= retries:
                    break
                print(f"    serial error ({type(exc).__name__}: {exc}); reconnecting", flush=True)
                self.reopen()
        raise RuntimeError(f"call failed after {retries + 1} attempts: {last!r}")


# ------------------------------------------------------------------ direct
def _direct_header(project: str, bundle_rel: str, file_sha: str, content_sha: str,
                   n_windows: int) -> dict:
    v = P4.parse_variant(project)
    prov = P4.provenance(project, SCRIPTS)
    return {
        "kind": "header", "project": project, "variant_id": v["variant_id"],
        "bit_sha256": prov["bitstream"]["sha256"],
        "elf_sha256": prov["elf"]["sha256"],
        "repeats": REPEATS, "n_windows": int(n_windows),
        "input_path": bundle_rel, "input_file_sha256": file_sha,
        "input_content_sha256": content_sha,
    }


def _load_ckpt(path: Path, header: dict, id_key: str):
    """Read a JSONL checkpoint; return list of records (empty if none).

    A non-empty checkpoint whose header differs from `header` is refused.
    """
    if not path.exists():
        return [], False
    lines = path.read_text().splitlines()
    while lines and not lines[-1].strip():
        lines.pop()
    if not lines:
        return [], False
    h = json.loads(lines[0])
    if h != header:
        raise RuntimeError(
            f"checkpoint {P4.rel(path)} header does not match this run "
            f"(project/bit/ELF/input changed); refusing to resume. Use --fresh.")
    recs = [json.loads(ln) for ln in lines[1:]]
    seen = set()
    for r in recs:
        key = r[id_key]
        if key in seen:
            raise RuntimeError(f"checkpoint {P4.rel(path)} has duplicate {id_key}={key!r}")
        seen.add(key)
    return recs, True


def _append_ckpt(path: Path, header: dict | None, rec: dict, fsync: bool = False) -> None:
    with path.open("a") as f:
        if header is not None:
            f.write(json.dumps(P4.jclean(header)) + "\n")
        f.write(json.dumps(P4.jclean(rec)) + "\n")
        f.flush()
        if fsync:
            import os
            os.fsync(f.fileno())


def _window_record(i: int, res_list: list[dict], host_ms: float, v: dict) -> dict:
    if len(res_list) != REPEATS:
        raise RuntimeError(f"window {i}: expected {REPEATS} results, got {len(res_list)}")
    r0 = res_list[0]
    for r in res_list:
        if r["variant_id"] != v["variant_id"]:
            raise RuntimeError(f"window {i}: result variant_id {r['variant_id']} != {v['variant_id']}")
        if r["model"] != MODEL_ID[v["model"]]:
            raise RuntimeError(f"window {i}: result model {r['model']} != {MODEL_ID[v['model']]}")
        if r["flags"] != 0:
            raise RuntimeError(f"window {i}: result flags {r['flags']} != 0")
    rep_ok = all(
        (r["pred"], r["logits"], r["activity"], r["enc"], r["flags"])
        == (r0["pred"], r0["logits"], r0["activity"], r0["enc"], r0["flags"])
        for r in res_list[1:])
    max_d = 0
    for r in res_list[1:]:
        for a, b in zip(r["logits"], r0["logits"]):
            max_d = max(max_d, abs(int(a) - int(b)))
    return {
        "i": int(i), "pred": int(r0["pred"]), "logits": [int(x) for x in r0["logits"]],
        "activity": [int(x) for x in r0["activity"]], "enc": [int(x) for x in r0["enc"]],
        "timing": [int(x) for x in r0["timing"]], "host_ms": float(host_ms),
        "rep_ok": bool(rep_ok), "rep_max_logit_diff": int(max_d),
    }


def run_direct(board: Board, out_dir: Path, limit: int = 0, fresh: bool = False) -> dict:
    v = board.v
    project = board.project
    bundle_path, meta, z = load_input_bundle(v["model"], v["filter"])
    n_all = int(len(z["y"]))
    n = min(limit, n_all) if limit else n_all
    out_dir.mkdir(parents=True, exist_ok=True)
    ckpt = out_dir / "direct_ckpt.jsonl"
    header = _direct_header(project, P4.rel(bundle_path), meta["file_sha256"],
                            meta["content_sha256"], n)
    if fresh and ckpt.exists():
        ckpt.unlink()
    recs, had_ckpt = _load_ckpt(ckpt, header, "i")
    if recs and (len(recs) > n or [r["i"] for r in recs] != list(range(len(recs)))):
        raise RuntimeError(f"checkpoint {P4.rel(ckpt)} inconsistent; use --fresh")
    if len(recs) > n:
        raise RuntimeError(f"checkpoint has {len(recs)} windows > requested {n}; use --fresh")
    start = len(recs)
    if start:
        print(f"  [direct] resuming at window {start}/{n} from checkpoint", flush=True)
    q_cm = z["q_cm"]
    t_begin = time.perf_counter()
    for i in range(start, n):
        q = np.ascontiguousarray(q_cm[i])
        t0 = time.perf_counter()
        res_list = board.call(lambda c, qq: c.direct_infer(qq, REPEATS), q)
        host_ms = (time.perf_counter() - t0) * 1e3
        rec = _window_record(i, res_list, host_ms, v)
        _append_ckpt(ckpt, header if not had_ckpt else None, rec, fsync=((i + 1) % 50 == 0))
        if not had_ckpt:
            had_ckpt = True
        recs.append(rec)
        if (i + 1) % 250 == 0 or (i + 1) == n:
            print(f"  [direct] {i + 1}/{n} windows ({time.perf_counter() - t_begin:.1f}s)", flush=True)
    n_done = len(recs)

    # ---- shuffled independent pass (repeats=1, separate requests)
    rng = np.random.default_rng(SHUF_SEED)
    order = rng.permutation(n_all)[:min(SHUF_N, n_all)]
    shuf = {"idx": [], "pred": [], "logits": [], "timing": [], "host_ms": []}
    for j, idx in enumerate(order):
        q = np.ascontiguousarray(q_cm[int(idx)])
        t0 = time.perf_counter()
        one = board.call(lambda c, qq: c.direct_infer(qq, 1), q)
        host_ms = (time.perf_counter() - t0) * 1e3
        if len(one) != 1:
            raise RuntimeError(f"shuffled request {idx}: {len(one)} results")
        r = one[0]
        if r["variant_id"] != v["variant_id"] or r["model"] != MODEL_ID[v["model"]] or r["flags"] != 0:
            raise RuntimeError(f"shuffled request {idx}: bad result header")
        shuf["idx"].append(int(idx))
        shuf["pred"].append(int(r["pred"]))
        shuf["logits"].append([int(x) for x in r["logits"]])
        shuf["timing"].append([int(x) for x in r["timing"]])
        shuf["host_ms"].append(float(host_ms))
        if (j + 1) % 50 == 0 or (j + 1) == len(order):
            print(f"  [direct] shuffled pass {j + 1}/{len(order)}", flush=True)

    # ---- finalize
    y = np.asarray(z["y"][:n_done], dtype=np.int64)
    label = np.asarray(z["label"][:n_done])
    rec_id = np.asarray(z["recording_id"][:n_done])
    win_id = np.asarray(z["window_id"][:n_done])
    start_arr = np.asarray(z["start"][:n_done], dtype=np.int64)
    ref_logits = np.asarray(z["ref_logits"][:n_done], dtype=np.int64)
    ref_pred = np.asarray(z["ref_pred"][:n_done], dtype=np.int64)
    ref_logits_all = np.asarray(z["ref_logits"], dtype=np.int64)
    ref_pred_all = np.asarray(z["ref_pred"], dtype=np.int64)
    win_id_all = np.asarray(z["window_id"])
    pred = np.array([r["pred"] for r in recs], dtype=np.int64)
    logits = np.array([r["logits"] for r in recs], dtype=np.int64)
    activity = np.array([r["activity"] for r in recs], dtype=np.int64)
    enc = np.array([r["enc"] for r in recs], dtype=np.uint16)
    timing = np.array([r["timing"] for r in recs], dtype=np.int64)
    host_ms = np.array([r["host_ms"] for r in recs], dtype=np.float64)
    rep_ok = np.array([r["rep_ok"] for r in recs], dtype=bool)
    rep_md = np.array([r["rep_max_logit_diff"] for r in recs], dtype=np.int64)

    pred_equal = pred == ref_pred
    logits_equal = np.all(logits == ref_logits, axis=1)
    max_abs_logit_diff = int(np.max(np.abs(logits - ref_logits))) if n_done else 0
    metrics = M.compute_metrics(y, pred)
    pre = P4.read_json(P4.P4 / "preflight" / "host_reference.json")
    cfg = pre["configs"][f"{v['model']}_{v['filter']}"]
    frozen_metrics = cfg["metrics"]
    metrics_match_frozen = (json.dumps(P4.jclean(metrics), sort_keys=True)
                            == json.dumps(P4.jclean(frozen_metrics), sort_keys=True))
    mism = np.flatnonzero(~(pred_equal & logits_equal))
    mismatches = []
    for i in mism[:200]:
        i = int(i)
        se = software_eval(v["model"], v["filter"], q_cm[i])
        mismatches.append({
            "i": i, "window_id": str(win_id[i]), "recording_id": str(rec_id[i]),
            "start": int(start_arr[i]), "label": str(label[i]),
            "board_pred": int(pred[i]), "board_logits": logits[i].tolist(),
            "ref_pred": int(ref_pred[i]), "ref_logits": ref_logits[i].tolist(),
            "software_pred": se["pred"], "software_logits": se["logits"],
        })
    shuf_idx = np.array(shuf["idx"], dtype=np.int64)
    shuf_pred = np.array(shuf["pred"], dtype=np.int64)
    shuf_logits = np.array(shuf["logits"], dtype=np.int64)
    shuf_timing = np.array(shuf["timing"], dtype=np.int64)
    shuf_host = np.array(shuf["host_ms"], dtype=np.float64)
    shuf_in_full = shuf_idx < n_done
    shuf_pred_eq_ref = shuf_pred == ref_pred_all[shuf_idx]
    shuf_logits_eq_ref = np.all(shuf_logits == ref_logits_all[shuf_idx], axis=1)
    shuf_in_full_idx = shuf_idx[shuf_in_full]
    shuf_pred_eq_full = (shuf_pred[shuf_in_full] == pred[shuf_in_full_idx])
    shuf_logits_eq_full = np.all(shuf_logits[shuf_in_full] == logits[shuf_in_full_idx], axis=1)
    shuf_mism = []
    for j in range(len(shuf_idx)):
        j_in = shuf_in_full[j]
        ok_full = bool(shuf_pred_eq_ref[j] and shuf_logits_eq_ref[j]
                       and (not j_in or (pred[shuf_idx[j]] == shuf_pred[j]
                                         and np.array_equal(logits[shuf_idx[j]], shuf_logits[j]))))
        if not ok_full:
            i = int(shuf_idx[j])
            shuf_mism.append({"i": i, "window_id": str(win_id_all[i]),
                              "shuf_pred": int(shuf_pred[j]), "shuf_logits": shuf_logits[j].tolist(),
                              "ref_pred": int(ref_pred_all[i]), "ref_logits": ref_logits_all[i].tolist(),
                              **({"full_pred": int(pred[i]), "full_logits": logits[i].tolist()}
                                 if j_in else {})})

    # confusion figure + npz
    M.save_confusion_figure(metrics["confusion_matrix"], list(P4.CLASS_NAMES),
                            out_dir / "confusion.png",
                            title=f"{project} board direct (n={n_done})")
    P4.write_npz(
        out_dir / "direct_records.npz",
        index=np.arange(n_done, dtype=np.int64), y=y, label=label.astype(str),
        recording_id=rec_id.astype(str), window_id=win_id.astype(str), start=start_arr,
        pred=pred, logits=logits, ref_pred=ref_pred, ref_logits=ref_logits,
        activity=activity, enc=enc, timing=timing, timing_names=np.array(P4.TIMING_NAMES),
        host_call_ms=host_ms, repeat_agree=rep_ok, repeat_max_logit_diff=rep_md,
        shuf_index=shuf_idx, shuf_pred=shuf_pred, shuf_logits=shuf_logits,
        shuf_timing=shuf_timing, shuf_host_call_ms=shuf_host,
    )

    elapsed_ms = (time.perf_counter() - t_begin) * 1e3
    rec = P4.base_record(
        "phase4-accuracy-direct-v1", project, "direct_exact_test", 1, 0,
        duration_ms=int(round(elapsed_ms)),
        note=(f"{n_done} frozen protocol windows via DIRECT_INFER repeats={REPEATS}; "
              f"shuffled independent pass n={len(shuf_idx)} seed={SHUF_SEED}"),
        info=board.info, scripts=SCRIPTS)
    rec["board"] = {"ping": board.ping, "info": board.info,
                    "n_reconnects": board.n_reconnects}
    rec["inputs"] = {"path": P4.rel(bundle_path), "file_sha256": meta["file_sha256"],
                     "content_sha256": meta["content_sha256"], "n_windows_total": n_all,
                     "n_windows_run": n_done, "model": v["model"], "condition": v["filter"],
                     "input_f": v["input_f"]}
    rec["settings"] = {"repeats": REPEATS, "shuffled_n": len(shuf_idx),
                       "shuffle_seed": SHUF_SEED, "limit": int(limit)}
    rec["complete"] = bool(n_done == P4.TEST_N_WINDOWS and not limit)
    rec["summary"] = {
        "metrics": metrics,
        "matches_frozen_metrics": bool(metrics_match_frozen),
        "reference_metrics": frozen_metrics,
        "agreement_vs_reference": {
            "n": n_done,
            "pred_equal": int(pred_equal.sum()), "pred_agree_rate": float(pred_equal.mean()) if n_done else None,
            "logits_equal": int(logits_equal.sum()),
            "logits_agree_rate": float(logits_equal.mean()) if n_done else None,
            "max_abs_logit_diff": max_abs_logit_diff,
            "n_mismatches": int(len(mism)),
            "mismatches_listed": len(mismatches), "mismatches": mismatches,
        },
        "repeat_consistency": {
            "repeats": REPEATS, "n_windows": n_done,
            "all_agree": bool(rep_ok.all()), "n_disagree": int((~rep_ok).sum()),
            "max_abs_logit_diff_across_repeats": int(rep_md.max()) if n_done else 0,
        },
        "shuffled_pass": {
            "n": len(shuf_idx), "seed": SHUF_SEED, "repeats": 1,
            "pred_equal_ref": int(shuf_pred_eq_ref.sum()),
            "logits_equal_ref": int(shuf_logits_eq_ref.sum()),
            "n_in_full_pass": int(shuf_in_full.sum()),
            "pred_equal_full_pass": int(shuf_pred_eq_full.sum()),
            "logits_equal_full_pass": int(shuf_logits_eq_full.sum()),
            "n_mismatches": len(shuf_mism), "mismatches": shuf_mism,
        },
        "result_checks": {
            "flags_zero_all": True, "variant_id_ok_all": True, "model_field_ok_all": True,
        },
        "timing_direct": {
            "note": ("DIRECT_INFER core-path timing from the first repeat of each request: "
                     "uart_rx = request receive time, uart_tx = previous response transmit "
                     "time (last_tx_us), ring_read = win_prep = 0, "
                     "total = input_write + core_exec + result_read. Not comparable to the "
                     "eight-stage live/replay totals."),
            "stages_us": P4.timing_stats(
                [dict(zip(P4.TIMING_NAMES, row)) for row in timing.tolist()]),
            "host_call_ms": P4.stats(host_ms),
            "shuffled_host_call_ms": P4.stats(shuf_host),
            "shuffled_stages_us": P4.timing_stats(
                [dict(zip(P4.TIMING_NAMES, row)) for row in shuf_timing.tolist()]),
        },
        "artifacts": {"records": P4.rel(out_dir / "direct_records.npz"),
                      "confusion_png": P4.rel(out_dir / "confusion.png")},
    }
    P4.write_json(out_dir / "direct.json", rec)
    if ckpt.exists():
        ckpt.unlink()
    ok = (rec["complete"] and bool(pred_equal.all()) and bool(logits_equal.all())
          and bool(rep_ok.all()) and len(shuf_mism) == 0)
    print(f"  [direct] {project}: n={n_done} acc={metrics['accuracy']:.4f} "
          f"pred_eq={int(pred_equal.sum())}/{n_done} logits_eq={int(logits_equal.sum())}/{n_done} "
          f"rep_ok={bool(rep_ok.all())} shuf_ok={len(shuf_mism) == 0} "
          f"-> {P4.rel(out_dir / 'direct.json')}", flush=True)
    return {"ok": ok, "complete": rec["complete"], "n": n_done,
            "accuracy": metrics["accuracy"], "n_mismatches": int(len(mism)),
            "shuf_mismatches": len(shuf_mism)}


# ------------------------------------------------------------------ replay
class ReplayFailure(RuntimeError):
    pass


def _replay_one(c: GC.GestureClient, v: dict, rec_id: str, counts: np.ndarray,
                flags: int) -> dict:
    """One replay session (start, chunked pushes, stop) with full verification."""
    project = v["project"]
    N = len(counts)
    cond = v["filter"]
    input_f = v["input_f"]
    mid = MODEL_ID[v["model"]]
    n_exp = max(0, (N - 150) // 25 + 1) if N >= 150 else 0
    filt_counts = MLF.filter_counts(counts, cond, init="warm")
    t_sess0 = time.perf_counter()
    ack = c.start_replay(flags)
    if (ack["variant_id"] != v["variant_id"] or ack["model"] != mid
            or ack["filter"] != FILTER_ID[cond] or ack["source"] != SOURCE_ID["replay"]
            or ack["flags"] != flags):
        raise RuntimeError(f"{rec_id}: bad replay ack {ack}")
    records = []
    push_ms = []
    n_chunks = 0
    for off in range(0, N, CHUNK):
        chunk = np.ascontiguousarray(counts[off:off + CHUNK])
        t0 = time.perf_counter()
        rsp = c.mailbox_push(chunk)
        dt = (time.perf_counter() - t0) * 1e3
        n_chunks += 1
        if rsp["n_accepted"] != len(chunk):
            raise ReplayFailure(f"{rec_id}: push at {off} accepted {rsp['n_accepted']} != {len(chunk)}")
        push_ms.append(dt)
        records.extend(rsp["records"])
    sm = c.stop_replay()
    session_ms = (time.perf_counter() - t_sess0) * 1e3

    violations = []

    def chk(cond_ok, msg):
        if not cond_ok:
            violations.append(msg)

    chk(sm["variant_id"] == v["variant_id"], f"summary variant_id {sm['variant_id']}")
    chk(sm["n_samples_written"] == N, f"n_samples_written {sm['n_samples_written']} != {N}")
    chk(sm["n_samples_read"] == N, f"n_samples_read {sm['n_samples_read']} != {N}")
    chk(sm["src_count"] == N, f"src_count {sm['src_count']} != {N}")
    chk(sm["n_missing"] == 0, f"n_missing {sm['n_missing']}")
    chk(sm["n_pending_unread"] == 0, f"n_pending_unread {sm['n_pending_unread']}")
    chk(sm["n_gap_events"] == 0, f"n_gap_events {sm['n_gap_events']}")
    chk(sm["n_windows_rejected"] == 0, f"n_windows_rejected {sm['n_windows_rejected']}")
    chk(sm["n_windows_used"] == n_exp, f"n_windows_used {sm['n_windows_used']} != {n_exp}")
    chk(sm["n_predictions"] == n_exp, f"n_predictions {sm['n_predictions']} != {n_exp}")
    chk(sm["stop_reason"] == GP.STOP_HOST, f"stop_reason {sm['stop_reason']}")
    chk(sm["ctrl_final"] == 0, f"ctrl_final {sm['ctrl_final']}")
    chk(sm["src_drop_count"] == 0, f"src_drop_count {sm['src_drop_count']}")
    if v["has_filter"]:
        chk(sm["filter_out_count"] == N, f"filter_out_count {sm['filter_out_count']} != {N}")
        chk(sm["filter_err_count"] == 0, f"filter_err_count {sm['filter_err_count']}")
    if N <= 1024:
        chk(sm["ring0_wrap_count"] == 0, f"ring0_wrap_count {sm['ring0_wrap_count']} (N={N})")
    chk(len(records) == n_exp, f"records {len(records)} != {n_exp}")
    starts = [int(r["window_start_seq"]) for r in records]
    chk(starts == [25 * k for k in range(n_exp)], f"start sequence mismatch {starts[:5]}...")

    rows = []
    for k, r in enumerate(records):
        s = int(r["window_start_seq"])
        if r["window_index"] != k:
            violations.append(f"window {k}: window_index {r['window_index']}")
        if s + 150 > N:
            violations.append(f"window {k}: start {s} out of bounds (N={N})")
            continue
        q = np.asarray(r["q"], dtype=np.int16)
        qexp = GR.preprocess_window(filt_counts[s:s + 150], cond, input_f)
        q_eq = bool(np.array_equal(q, qexp))
        se = software_eval(v["model"], cond, q)
        rr = r["result"]
        res_eq = bool(rr["pred"] == se["pred"] and rr["logits"] == se["logits"])
        res_ok = bool(rr["flags"] == 0 and r["flags"] == 0
                      and rr["variant_id"] == v["variant_id"] and rr["model"] == mid)
        if not res_ok:
            violations.append(f"window {k}: result header/flags anomaly")
        rows.append({
            "s": s, "window_index": int(r["window_index"]), "t_us": int(r["t_us"]),
            "flags": int(r["flags"]), "pred": int(rr["pred"]),
            "logits": [int(x) for x in rr["logits"]],
            "ref_pred": int(se["pred"]), "ref_logits": [int(x) for x in se["logits"]],
            "q_equal": q_eq, "result_equal": res_eq, "result_ok": res_ok,
            "q_sha256": P4.sha256_bytes(q.tobytes())[:16],
            "timing": [int(x) for x in rr["timing"]],
        })
    ok = not violations
    return {
        "kind": "session", "rec_id": rec_id, "n_samples": int(N),
        "n_chunks": int(n_chunks), "n_windows": int(len(rows)),
        "push_ms_sum": float(np.sum(push_ms)) if push_ms else 0.0,
        "push_ms_max": float(np.max(push_ms)) if push_ms else 0.0,
        "session_ms": float(session_ms),
        "wrap_count": int(sm["ring0_wrap_count"]),
        "ok": bool(ok), "violations": violations[:50],
        "summary": {k: int(sm[k]) for k in sm if isinstance(sm[k], (int, np.integer))},
        "records": rows,
    }


def _failed_session(rec_id: str, N: int, msg: str, summary: dict | None = None) -> dict:
    return {
        "kind": "session", "rec_id": rec_id, "n_samples": int(N), "n_chunks": 0,
        "n_windows": 0, "push_ms_sum": 0.0, "push_ms_max": 0.0, "session_ms": 0.0,
        "wrap_count": 0, "ok": False, "violations": [], "failure": msg,
        "summary": summary or {}, "records": [],
    }


def _safe_stop_replay(c: GC.GestureClient) -> dict | None:
    try:
        return c.stop_replay()
    except Exception:  # noqa: BLE001
        return None


def replay_one_with_retry(board: Board, v: dict, rec_id: str, counts: np.ndarray,
                          flags: int, retries: int = 3) -> dict:
    last = None
    for attempt in range(retries + 1):
        try:
            if attempt > 0:
                _safe_stop_replay(board.c)
            return _replay_one(board.c, v, rec_id, counts, flags)
        except GC.GestureStatusError as exc:
            sm = _safe_stop_replay(board.c)
            return _failed_session(rec_id, len(counts), f"GestureStatusError: {exc}", sm)
        except (TimeoutError, OSError, GC.GestureError) as exc:
            last = exc
            if attempt >= retries:
                break
            print(f"    serial error ({type(exc).__name__}: {exc}); reconnecting", flush=True)
            try:
                board.reopen()
            except Exception as exc2:  # noqa: BLE001
                last = exc2
                break
    return _failed_session(rec_id, len(counts), f"serial failure after retries: {last!r}")


def _test_recording_ids(bundle_z) -> list[str]:
    return list(dict.fromkeys(str(x) for x in bundle_z["recording_id"]))


def _replay_header(project: str, flags: int, rec_ids: list[str]) -> dict:
    v = P4.parse_variant(project)
    prov = P4.provenance(project, SCRIPTS)
    return {
        "kind": "header", "project": project, "variant_id": v["variant_id"],
        "bit_sha256": prov["bitstream"]["sha256"],
        "elf_sha256": prov["elf"]["sha256"], "flags": int(flags),
        "chunk": CHUNK,
        "recording_ids_sha256": P4.sha256_bytes("\n".join(rec_ids).encode()),
        "n_recordings": len(rec_ids),
    }


def _sessions_equal(a_list: list[dict], b_list: list[dict]) -> dict:
    """Compare records (excluding wall-clock timings) and counters."""
    rec_same = True
    n = 0
    for a, b in zip(a_list, b_list):
        ra, rb = a["records"], b["records"]
        if len(ra) != len(rb):
            rec_same = False
        for x, y in zip(ra, rb):
            n += 1
            for k in ("s", "window_index", "flags", "pred", "logits", "q_equal",
                      "result_equal", "q_sha256"):
                if x.get(k) != y.get(k):
                    rec_same = False
        sa = a.get("summary", {})
        sb = b.get("summary", {})
        if any(sa.get(k) != sb.get(k) for k in DET_SUMMARY_KEYS):
            rec_same = False
        if len(ra) != len(rb):
            pass
    same_len = len(a_list) == len(b_list)
    return {"identical": bool(rec_same and same_len), "n_records_compared": int(n)}


def _det_sessions(board: Board, v: dict, rec_ids: list[str], flags: int) -> list[dict]:
    out = []
    for rid in rec_ids:
        counts = np.asarray(D.load_counts(D.recording_path(rid)), dtype=np.int16)
        out.append(replay_one_with_retry(board, v, rid, counts, flags))
    return out


def run_replay(board: Board, out_dir: Path, rec_ids_all: list[str], limit: int = 0,
               fresh: bool = False) -> dict:
    v = board.v
    project = board.project
    rec_ids = rec_ids_all[:limit] if limit else list(rec_ids_all)
    flags = GC.replay_flags(warm=v["has_filter"], filter_en=v["has_filter"])
    out_dir.mkdir(parents=True, exist_ok=True)
    ckpt = out_dir / "replay_ckpt.jsonl"
    header = _replay_header(project, flags, rec_ids)
    if fresh and ckpt.exists():
        ckpt.unlink()
    done_list, had_ckpt = _load_ckpt(ckpt, header, "rec_id")
    done = {r["rec_id"]: r for r in done_list}
    unknown = [r for r in done if r not in set(rec_ids)]
    if unknown:
        raise RuntimeError(f"checkpoint has recordings outside this run: {unknown[:3]}; use --fresh")
    print(f"  [replay] {project}: {len(done)}/{len(rec_ids)} recordings in checkpoint, "
          f"flags={flags}", flush=True)
    t_begin = time.perf_counter()
    per_rec_ms = []
    for k, rid in enumerate(rec_ids):
        if rid in done:
            continue
        t0 = time.perf_counter()
        counts = np.asarray(D.load_counts(D.recording_path(rid)), dtype=np.int16)
        srec = replay_one_with_retry(board, v, rid, counts, flags)
        per_rec_ms.append((time.perf_counter() - t0) * 1e3)
        _append_ckpt(ckpt, header if not had_ckpt else None, srec,
                     fsync=((k + 1) % 10 == 0))
        if not had_ckpt:
            had_ckpt = True
        done[rid] = srec
        if (k + 1) % 40 == 0 or (k + 1) == len(rec_ids):
            print(f"  [replay] {k + 1}/{len(rec_ids)} recordings "
                  f"({time.perf_counter() - t_begin:.1f}s), ok={srec['ok']}", flush=True)
    sessions = [done[rid] for rid in rec_ids]

    # ---- determinism repeats (single recording, 3-recording sequence)
    det_ids_single = [rec_ids[0]] if rec_ids else []
    det_ids_seq = rec_ids[:3]
    det = {"single_recording": det_ids_single[0] if det_ids_single else None,
           "sequence": det_ids_seq}
    if det_ids_single:
        a = _det_sessions(board, v, det_ids_single, flags)
        b = _det_sessions(board, v, det_ids_single, flags)
        det["single"] = {**_sessions_equal(a, b),
                         "run_a_ok": all(x["ok"] for x in a),
                         "run_b_ok": all(x["ok"] for x in b),
                         "n_windows": sum(x["n_windows"] for x in a)}
        a = _det_sessions(board, v, det_ids_seq, flags)
        b = _det_sessions(board, v, det_ids_seq, flags)
        det["sequence_result"] = {**_sessions_equal(a, b),
                                  "n_sessions": len(det_ids_seq),
                                  "run_a_ok": all(x["ok"] for x in a),
                                  "run_b_ok": all(x["ok"] for x in b),
                                  "n_windows": sum(x["n_windows"] for x in a)}

    # ---- finalize
    pre = P4.read_json(P4.P4 / "preflight" / "host_reference.json")
    raw_bundle = np.load(input_bundle_path("cnn", "raw"), allow_pickle=False)
    prot = {}
    for rid, st, yy, lab, wid in zip(raw_bundle["recording_id"], raw_bundle["start"],
                                     raw_bundle["y"], raw_bundle["label"],
                                     raw_bundle["window_id"]):
        key = (str(rid), int(st))
        if key in prot and prot[key][0] != int(yy):
            raise RuntimeError(f"conflicting protocol label for {key}")
        prot[key] = (int(yy), str(lab), str(wid))

    cols = {k: [] for k in (
        "recording_id", "start", "window_index", "t_us", "flags", "pred", "ref_pred",
        "q_equal", "result_equal", "result_ok", "in_protocol", "y", "label",
        "window_id", "q_sha256")}
    logits_rows, ref_logits_rows, timing_rows = [], [], []
    rec_rows = []
    violations = []
    totals = {k: 0 for k in COUNTER_KEYS}
    for s in sessions:
        sm = s.get("summary", {})
        for k in COUNTER_KEYS:
            totals[k] += int(sm.get(k, 0))
        if not s["ok"]:
            violations.append({"rec_id": s["rec_id"], "failure": s.get("failure"),
                               "violations": s.get("violations", [])[:10]})
        q_eq_n = sum(1 for r in s["records"] if r["q_equal"])
        res_eq_n = sum(1 for r in s["records"] if r["result_equal"])
        rec_rows.append({
            "rec_id": s["rec_id"], "n_samples": s["n_samples"], "n_chunks": s["n_chunks"],
            "n_windows": s["n_windows"], "push_ms_sum": s["push_ms_sum"],
            "push_ms_max": s["push_ms_max"], "session_ms": s["session_ms"],
            "wrap_count": s["wrap_count"], "ok": bool(s["ok"]),
            "n_q_equal": q_eq_n, "n_result_equal": res_eq_n,
            "missing": int(sm.get("n_missing", 0)),
            "gap_events": int(sm.get("n_gap_events", 0)),
            "windows_rejected": int(sm.get("n_windows_rejected", 0)),
            "pending_unread": int(sm.get("n_pending_unread", 0)),
            "filter_out_count": int(sm.get("filter_out_count", 0)),
            "filter_err_count": int(sm.get("filter_err_count", 0)),
        })
        for r in s["records"]:
            key = (s["rec_id"], int(r["s"]))
            in_prot = key in prot
            cols["recording_id"].append(s["rec_id"])
            cols["start"].append(int(r["s"]))
            cols["window_index"].append(int(r["window_index"]))
            cols["t_us"].append(int(r["t_us"]))
            cols["flags"].append(int(r["flags"]))
            cols["pred"].append(int(r["pred"]))
            cols["ref_pred"].append(int(r["ref_pred"]))
            cols["q_equal"].append(bool(r["q_equal"]))
            cols["result_equal"].append(bool(r["result_equal"]))
            cols["result_ok"].append(bool(r["result_ok"]))
            cols["in_protocol"].append(bool(in_prot))
            cols["y"].append(int(prot[key][0]) if in_prot else -1)
            cols["label"].append(prot[key][1] if in_prot else "")
            cols["window_id"].append(prot[key][2] if in_prot else "")
            cols["q_sha256"].append(r["q_sha256"])
            logits_rows.append(r["logits"])
            ref_logits_rows.append(r["ref_logits"])
            timing_rows.append(r["timing"])
    W = len(cols["pred"])
    pred = np.array(cols["pred"], dtype=np.int64)
    ref_pred = np.array(cols["ref_pred"], dtype=np.int64)
    logits = np.array(logits_rows, dtype=np.int64).reshape(W, 5)
    ref_logits = np.array(ref_logits_rows, dtype=np.int64).reshape(W, 5)
    timing = np.array(timing_rows, dtype=np.int64).reshape(W, 8)
    q_equal = np.array(cols["q_equal"], dtype=bool)
    result_equal = np.array(cols["result_equal"], dtype=bool)
    res_ok_arr = np.array(cols["result_ok"], dtype=bool)
    in_prot_arr = np.array(cols["in_protocol"], dtype=bool)
    y_arr = np.array(cols["y"], dtype=np.int64)
    mism = np.flatnonzero(~(q_equal & result_equal & res_ok_arr))
    mismatches = []
    for i in mism[:200]:
        i = int(i)
        mismatches.append({
            "i": i, "recording_id": cols["recording_id"][i], "start": cols["start"][i],
            "q_equal": cols["q_equal"][i], "result_equal": cols["result_equal"][i],
            "result_ok": cols["result_ok"][i],
            "pred": cols["pred"][i], "logits": logits[i].tolist(),
            "ref_pred": cols["ref_pred"][i], "ref_logits": ref_logits[i].tolist(),
        })
    # overlap subset metrics (supplementary)
    overlap = {"n": int(in_prot_arr.sum()), "note": (
        "Supplementary only: emitted 25-grid windows that coincide with frozen "
        "protocol v1.1 test windows (recording_id, start). Board input is the "
        "physical int16 route q; non-protocol emitted windows are unlabelled.")}
    if overlap["n"] > 0:
        overlap["metrics"] = M.compute_metrics(y_arr[in_prot_arr], pred[in_prot_arr])
        overlap["reference_metrics"] = M.compute_metrics(y_arr[in_prot_arr], ref_pred[in_prot_arr])
        overlap["n_correct"] = int((pred[in_prot_arr] == y_arr[in_prot_arr]).sum())
        overlap["n_reference_correct"] = int((ref_pred[in_prot_arr] == y_arr[in_prot_arr]).sum())
    total_samples = int(sum(s["n_samples"] for s in sessions))
    total_chunks = int(sum(s["n_chunks"] for s in sessions))
    total_push_ms = float(sum(s["push_ms_sum"] for s in sessions))
    n_ok = int(sum(1 for s in sessions if s["ok"]))
    complete = bool(len(rec_ids) == P4.TEST_RECORDINGS and not limit
                    and n_ok == len(rec_ids) and total_samples == P4.TEST_SAMPLES_TOTAL
                    and W == P4.TEST_REPLAY_WINDOWS)
    session_ms_vals = [r["session_ms"] for r in rec_rows]
    push_mean_vals = [r["push_ms_sum"] / r["n_chunks"] for r in rec_rows if r["n_chunks"] > 0]
    push_max_vals = [r["push_ms_max"] for r in rec_rows if r["n_chunks"] > 0]

    P4.write_npz(
        out_dir / "replay_records.npz",
        recording_id=np.array(cols["recording_id"]).astype(str),
        start=np.array(cols["start"], dtype=np.int64),
        window_index=np.array(cols["window_index"], dtype=np.int64),
        t_us=np.array(cols["t_us"], dtype=np.int64),
        flags=np.array(cols["flags"], dtype=np.int64),
        pred=pred, logits=logits, ref_pred=ref_pred, ref_logits=ref_logits,
        q_equal=q_equal, result_equal=result_equal, result_ok=res_ok_arr,
        in_protocol=in_prot_arr, y=y_arr, label=np.array(cols["label"]).astype(str),
        window_id=np.array(cols["window_id"]).astype(str),
        q_sha256=np.array(cols["q_sha256"]).astype(str),
        timing=timing, timing_names=np.array(P4.TIMING_NAMES),
        rec_id=np.array([r["rec_id"] for r in rec_rows]).astype(str),
        rec_n_samples=np.array([r["n_samples"] for r in rec_rows], dtype=np.int64),
        rec_n_chunks=np.array([r["n_chunks"] for r in rec_rows], dtype=np.int64),
        rec_n_windows=np.array([r["n_windows"] for r in rec_rows], dtype=np.int64),
        rec_ok=np.array([r["ok"] for r in rec_rows], dtype=bool),
        rec_wrap_count=np.array([r["wrap_count"] for r in rec_rows], dtype=np.int64),
        rec_push_ms_sum=np.array([r["push_ms_sum"] for r in rec_rows], dtype=np.float64),
        rec_session_ms=np.array([r["session_ms"] for r in rec_rows], dtype=np.float64),
    )
    elapsed_ms = (time.perf_counter() - t_begin) * 1e3
    rec = P4.base_record(
        "phase4-accuracy-replay-v1", project, "replay_supplement", 1, flags,
        duration_ms=int(round(elapsed_ms)),
        note=("one mailbox replay session per test recording (warm filter state reset "
              "per session); chunk=128; 25-grid emitted windows verified against host "
              "physical route and software_eval"),
        info=board.info, scripts=SCRIPTS)
    rec["board"] = {"ping": board.ping, "info": board.info,
                    "n_reconnects": board.n_reconnects}
    rec["inputs"] = {
        "test_recording_list": P4.rel(input_bundle_path("cnn", "raw")),
        "recording_ids_sha256": header["recording_ids_sha256"],
        "n_recordings_total": len(rec_ids_all), "n_recordings_run": len(rec_ids),
        "recording_ids_first": rec_ids[:3],
    }
    rec["settings"] = {"chunk_samples": CHUNK, "flags": flags,
                       "warm": v["has_filter"], "filter_en": v["has_filter"],
                       "limit": int(limit)}
    rec["complete"] = complete
    rec["summary"] = {
        "n_recordings": len(rec_ids), "n_sessions_ok": n_ok,
        "n_sessions_failed": len(rec_ids) - n_ok,
        "violations": violations[:100],
        "n_samples": total_samples, "n_chunks": total_chunks,
        "n_windows_emitted": W,
        "expected": {"n_recordings": P4.TEST_RECORDINGS, "n_samples": P4.TEST_SAMPLES_TOTAL,
                     "n_windows": P4.TEST_REPLAY_WINDOWS},
        "counters_totals": totals,
        "counters_reconciled": bool(
            n_ok == len(rec_ids) and totals["n_samples_written"] == total_samples
            and totals["n_samples_read"] == total_samples and totals["src_count"] == total_samples
            and totals["n_missing"] == 0 and totals["n_gap_events"] == 0
            and totals["n_windows_rejected"] == 0 and totals["n_pending_unread"] == 0
            and totals["src_drop_count"] == 0
            and (not v["has_filter"] or (totals["filter_out_count"] == total_samples
                                         and totals["filter_err_count"] == 0))),
        "q_parity": {"n_checked": W, "n_equal": int(q_equal.sum()),
                     "rate": float(q_equal.mean()) if W else None},
        "result_parity": {"n_checked": W, "pred_equal": int((pred == ref_pred).sum()),
                          "logits_equal": int(np.all(logits == ref_logits, axis=1).sum()),
                          "result_equal": int(result_equal.sum()),
                          "result_ok": int(res_ok_arr.sum()),
                          "rate": float(result_equal.mean()) if W else None,
                          "n_mismatches": int(len(mism)),
                          "mismatches_listed": len(mismatches),
                          "mismatches": mismatches},
        "overlap": overlap,
        "timing_replay": {
            "note": ("Per-window firmware timing from emitted replay records: uart_rx = "
                     "receive time of the mailbox_push frame that produced the window "
                     "(other windows of the same push report 0), uart_tx = transmit "
                     "duration of the previous response frame (last_tx_us); "
                     "total = ring_read + win_prep + input_write + core_exec + result_read."),
            "stages_us": P4.timing_stats(
                [dict(zip(P4.TIMING_NAMES, row)) for row in timing.tolist()]),
            "push_ms_per_chunk": P4.stats(push_mean_vals),
            "push_ms_max_per_session": P4.stats(push_max_vals),
            "push_ms_total": total_push_ms,
            "push_ms_overall_mean_per_chunk": (total_push_ms / total_chunks) if total_chunks else None,
            "session_host_elapsed_ms": P4.stats(session_ms_vals),
        },
        "determinism": det,
        "artifacts": {"records": P4.rel(out_dir / "replay_records.npz")},
    }
    P4.write_json(out_dir / "replay.json", rec)
    if ckpt.exists():
        ckpt.unlink()
    det_ok = (det.get("single", {}).get("identical", True)
              and det.get("sequence_result", {}).get("identical", True))
    ok = bool(rec["complete"] and rec["summary"]["counters_reconciled"]
              and len(mism) == 0 and det_ok)
    print(f"  [replay] {project}: sessions {n_ok}/{len(rec_ids)} samples={total_samples} "
          f"windows={W} q_eq={int(q_equal.sum())}/{W} res_eq={int(result_equal.sum())}/{W} "
          f"overlap={overlap['n']} det={det_ok} -> {P4.rel(out_dir / 'replay.json')}", flush=True)
    return {"ok": ok, "complete": rec["complete"], "n_windows": W,
            "q_equal": int(q_equal.sum()), "result_equal": int(result_equal.sum()),
            "n_mismatches": int(len(mism)), "sessions_failed": len(rec_ids) - n_ok}


# ------------------------------------------------------------------ main
def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--only", nargs="+", default=list(P4.REPLAY_VARIANTS),
                    help="replay projects to run (default: all six)")
    ap.add_argument("--no-program", action="store_true")
    ap.add_argument("--part", choices=["direct", "replay", "all"], default="all")
    ap.add_argument("--fresh", action="store_true",
                    help="discard existing checkpoints for the selected projects")
    ap.add_argument("--limit", type=int, default=0,
                    help="dev preflight: first N windows / recordings, output under accuracy_dev/")
    ap.add_argument("--port", default=None)
    args = ap.parse_args()
    projects = []
    for p in args.only:
        if p not in P4.REPLAY_VARIANTS:
            ap.error(f"{p} is not a *_replay project")
        projects.append(p)
    base_out = DEV_DIR if args.limit else ACC_DIR
    results = {}
    failures = []
    for project in projects:
        print(f"\n=== {project} ===", flush=True)
        board = Board(project, args.port)
        out_dir = base_out / project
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
            if args.part in ("direct", "all"):
                try:
                    results[(project, "direct")] = run_direct(board, out_dir, args.limit, args.fresh)
                except Exception as exc:  # noqa: BLE001
                    traceback.print_exc()
                    failures.append((project, f"direct: {type(exc).__name__}: {exc}"))
                    print(f"  [FAIL] {project} direct: {type(exc).__name__}: {exc}", flush=True)
            if args.part in ("replay", "all"):
                try:
                    _, _, raw_z = load_input_bundle("cnn", "raw")
                    rec_ids = _test_recording_ids(raw_z)
                    results[(project, "replay")] = run_replay(board, out_dir, rec_ids,
                                                              args.limit, args.fresh)
                except Exception as exc:  # noqa: BLE001
                    traceback.print_exc()
                    failures.append((project, f"replay: {type(exc).__name__}: {exc}"))
                    print(f"  [FAIL] {project} replay: {type(exc).__name__}: {exc}", flush=True)
        finally:
            board.close()
    print("\n=== phase4_accuracy summary ===")
    for (project, part), r in results.items():
        print(f"  {project:28s} {part:6s} ok={r['ok']} complete={r['complete']} {r}")
    for project, msg in failures:
        print(f"  FAILED {project}: {msg}")
    all_ok = (not failures) and all(r["ok"] for r in results.values())
    print(f"RESULT: {'PASS' if all_ok else 'FAIL/INCOMPLETE'}")
    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main())
