#!/usr/bin/env python3
"""Phase 4 offline preflight: exact test inputs, frozen references, provenance.

Builds the six frozen test input bundles (model x condition, 2745 windows
each) from ml/window_dataset.py, reproduces every frozen fixed-point test
metric in ml/results/models/final/test_*.json exactly, compares the
dataset-quantize route with the physical gesture_reference.preprocess_window
route, spot-checks verify_phase3_board.software_eval, and writes
results/phase4/preflight/host_reference.json and results/phase4/manifest.json.

Usage:
  .venv/bin/python scripts/phase4_prepare.py
  .venv/bin/python scripts/phase4_prepare.py --check-only   # verify only
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import OrderedDict
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "ml"))
sys.path.insert(0, str(ROOT / "host"))
sys.path.insert(0, str(ROOT / "scripts"))

import data as D  # noqa: E402
import filters as MLF  # noqa: E402
import window_dataset as WD  # noqa: E402
import cnn as C  # noqa: E402
import snn as S  # noqa: E402
import model_utils as M  # noqa: E402
import gesture_reference as GR  # noqa: E402
from verify_phase3_board import software_eval  # noqa: E402
import phase4_common as P4  # noqa: E402

MANIFEST_MODELS = P4.ROOT / "ml" / "weights" / "manifest.json"
FINAL_DIR = P4.ROOT / "ml" / "results" / "models" / "final"
SPOT_INDICES = np.linspace(0, P4.TEST_N_WINDOWS - 1, 20).astype(int)


def _flat_diff(a, b, prefix=""):
    """Recursively compare JSON-like values; return max abs numeric diff."""
    if isinstance(a, dict) and isinstance(b, dict):
        if set(a) != set(b):
            return float("inf"), f"{prefix}: keys differ {sorted(set(a) ^ set(b))}"
        m, note = 0.0, ""
        for k in a:
            d, n = _flat_diff(a[k], b[k], f"{prefix}.{k}")
            if d > m:
                m, note = d, n
        return m, note
    if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):
        if len(a) != len(b):
            return float("inf"), f"{prefix}: lengths differ {len(a)} vs {len(b)}"
        m, note = 0.0, ""
        for i, (x, y) in enumerate(zip(a, b)):
            d, n = _flat_diff(x, y, f"{prefix}[{i}]")
            if d > m:
                m, note = d, n
        return m, note
    if isinstance(a, (int, float)) and isinstance(b, (int, float)) and not isinstance(a, bool):
        d = abs(float(a) - float(b))
        return (d, "" if d == 0 else f"{prefix}: {a} vs {b}")
    if a == b:
        return 0.0, ""
    return float("inf"), f"{prefix}: {a!r} vs {b!r}"


def _load_inputs_meta() -> dict:
    meta = json.loads(MANIFEST_MODELS.read_text())
    return meta["models"]


def _input_f(model: str, m: dict) -> int:
    if model == "cnn":
        return int(m["fixed_point"]["input_f"])
    return int(m["encoding"]["input_f"])


def _fixed_reference(model: str, cond: str, m: dict, q_tm: np.ndarray, X: np.ndarray):
    """Frozen fixed-point software reference on the exact quantized windows."""
    if model == "cnn":
        qm = C.load_qmodel_npz(m["fixed_point"], P4.ROOT / m["weights_file"])
        logits = C.fixed_forward_logits(qm, q_tm)
        return logits, None
    qm = S.load_qmodel_npz(m["fixed_point"], P4.ROOT / m["weights_file"])
    enc = m["encoding"]
    spikes = S.encode_spikes_fixed(
        q_tm.astype(np.float64) / float(1 << int(enc["input_f"])),
        block=enc["block"], theta=enc["theta"], input_f=enc["input_f"])
    logits = S.fixed_forward_logits(qm, spikes)
    act = S.fixed_activity_summary(qm, spikes)
    return logits, act


def _physical_windows(cond: str, df: pd.DataFrame) -> np.ndarray:
    """Time-major int16 filtered windows via the frozen per-recording route."""
    groups: "OrderedDict[str, list[int]]" = OrderedDict()
    for pos, rec in enumerate(df["recording_id"].to_numpy()):
        groups.setdefault(str(rec), []).append(pos)
    out = np.empty((len(df), D.WINDOW, D.N_CH), dtype=np.int16)
    for rec_id, positions in groups.items():
        counts = np.asarray(D.load_counts(D.recording_path(rec_id)), dtype=np.int16)
        filt = MLF.filter_counts(counts, cond, init="warm")
        starts = df.iloc[positions]["start"].to_numpy(dtype=np.int64)
        out[positions] = np.asarray(D.extract_windows(filt, starts), dtype=np.int16)
    return out


def _q_from_physical(win_tm: np.ndarray, stats: dict, input_f: int) -> np.ndarray:
    """Vectorised equivalent of gesture_reference.preprocess_window (cm q)."""
    phys = np.empty(win_tm.shape, dtype=np.float64)
    phys[..., :3] = win_tm[..., :3].astype(np.float64) * 0.0175
    phys[..., 3:] = win_tm[..., 3:].astype(np.float64) / 8192.0
    mean = np.asarray(stats["mean"], dtype=np.float64)
    std = np.asarray(stats["std"], dtype=np.float64)
    q = np.rint((phys - mean) / std * float(1 << int(input_f)))
    q = np.clip(q, -32768.0, 32767.0).astype(np.int16)
    return np.ascontiguousarray(q.transpose(0, 2, 1))


def prepare(out_dir: Path) -> dict:
    man = _load_inputs_meta()
    df_all = pd.read_csv(WD.WINDOWS_CSV)
    df_test = df_all[df_all["split"] == "test"].reset_index(drop=True)
    assert len(df_test) == P4.TEST_N_WINDOWS, len(df_test)
    n_rec = df_test["recording_id"].nunique()
    assert n_rec == P4.TEST_RECORDINGS, n_rec

    preflight = {
        "schema": "phase4-host-reference-v1",
        "protocol_id": P4.PROTOCOL_ID,
        "created_utc": P4.utc_now(),
        "test_split": {
            "users": sorted(set(df_test["user"])),
            "n_windows": int(len(df_test)),
            "n_recordings": int(n_rec),
            "class_support": P4.TEST_EXPECTED_SUPPORT,
        },
        "configs": {},
        "inputs": {},
    }
    inputs_dir = out_dir / "inputs"
    for cond in P4.FILTERS:
        ds = WD.build_dataset(cond, verbose=False, splits=("test",))
        n = len(ds["y"])
        assert n == P4.TEST_N_WINDOWS, (cond, n)
        # ordering matches windows.csv test rows
        assert np.array_equal(ds["window_id"], df_test["window_id"].to_numpy())
        assert np.array_equal(ds["recording_id"], df_test["recording_id"].to_numpy())
        assert np.array_equal(ds["label"], df_test["label"].to_numpy())
        support = {lab: int((ds["label"] == lab).sum()) for lab in P4.CLASS_NAMES}
        assert support == P4.TEST_EXPECTED_SUPPORT, (cond, support)
        X = ds["X"]
        y = ds["y"]
        stats = ds["norm_stats"]

        phys_windows = _physical_windows(cond, df_test)
        # spot-check the vectorised physical-route q against gesture_reference
        for model in P4.MODELS:
            m = man[f"{model}_{cond}"]
            f_in = _input_f(model, m)
            q_tm = C.quantize_input(X, f_in)
            q_cm = np.ascontiguousarray(q_tm.transpose(0, 2, 1))
            q_phys = _q_from_physical(phys_windows, stats, f_in)
            for i in (0, 1, 137, 2000, P4.TEST_N_WINDOWS - 1):
                assert np.array_equal(GR.preprocess_window(phys_windows[i], cond, f_in), q_phys[i]), \
                    f"vectorised physical route differs from preprocess_window ({model},{cond},idx {i})"
            diff_mask = q_phys != q_cm
            route = {
                "n_windows_with_diff": int(diff_mask.any(axis=(1, 2)).sum()),
                "n_values_diff": int(diff_mask.sum()),
                "n_values_total": int(diff_mask.size),
                "max_abs_lsb_diff": int(np.abs(q_phys.astype(np.int32) - q_cm.astype(np.int32)).max()),
                "note": "dataset route: window_dataset.build_dataset -> cnn.quantize_input (float32 X); "
                        "physical route: int16 filtered counts -> gesture_reference.preprocess_window. "
                        "Frozen accuracy uses the dataset route; stream/replay parity uses the physical route.",
            }
            logits, act = _fixed_reference(model, cond, m, q_tm, X)
            pred = np.asarray(logits).argmax(axis=1)
            metrics = M.compute_metrics(y, pred)
            frozen_doc = json.loads((FINAL_DIR / f"test_{model}_{cond}.json").read_text())
            frozen = frozen_doc["metrics_fixed"]
            max_diff, diff_note = _flat_diff(metrics, frozen)
            matches = bool(max_diff == 0.0)
            act_info = None
            if act is not None:
                fact = frozen_doc.get("activity_fixed_test", {})
                common_diff = {}
                for k, val in act.items():
                    if k in fact:
                        if isinstance(val, (int, float)):
                            common_diff[k] = abs(float(val) - float(fact[k]))
                        if isinstance(fact[k], list) and len(fact[k]) == len(val):
                            common_diff[k] = max(abs(float(a) - float(b)) for a, b in zip(val, fact[k]))
                act_info = {
                    "n_keys_compared": len(common_diff),
                    "max_abs_diff": max(common_diff.values()) if common_diff else None,
                    "matches_frozen": all(v == 0 for v in common_diff.values()),
                    "synaptic_events_per_window": act.get("synaptic_events_per_window"),
                    "input_spike_rate": act.get("input_spike_rate"),
                    "hidden1_firing_rate": act.get("hidden1_firing_rate"),
                    "hidden2_firing_rate": act.get("hidden2_firing_rate"),
                }
            # software_eval per-window spot checks on the same route
            spot = []
            for i in SPOT_INDICES:
                ev = software_eval(model, cond, q_cm[i])
                spot.append(bool(ev["pred"] == int(pred[i]) and
                                 ev["logits"] == [int(x) for x in np.asarray(logits[i]).reshape(-1)]))
            bundle = inputs_dir / f"{model}_{cond}_test_q.npz"
            arrays = {
                "q_tm": q_tm.astype(np.int16),
                "q_cm": q_cm.astype(np.int16),
                "y": y.astype(np.int64),
                "label": np.asarray(ds["label"], dtype="U16"),
                "recording_id": np.asarray(ds["recording_id"], dtype="U64"),
                "window_id": np.asarray(ds["window_id"], dtype="U32"),
                "start": df_test["start"].to_numpy(dtype=np.int64),
                "ref_logits": np.asarray(logits, dtype=np.int64),
                "ref_pred": np.asarray(pred, dtype=np.int64),
            }
            P4.write_npz(bundle, **arrays)
            content_sha = P4.sha256_arrays([arrays[k] for k in (
                "q_tm", "q_cm", "y", "label", "recording_id", "window_id", "start",
                "ref_logits", "ref_pred")])
            file_sha = P4.sha256_file(bundle)
            preflight["inputs"][P4.rel(bundle)] = {
                "model": model, "condition": cond, "input_f": f_in,
                "n_windows": n, "content_sha256": content_sha, "file_sha256": file_sha,
            }
            preflight["configs"][f"{model}_{cond}"] = {
                "model": model, "condition": cond, "input_f": f_in,
                "reference": "ml/results/models/final/test_%s_%s.json" % (model, cond),
                "metrics": metrics,
                "frozen_metrics_match": matches,
                "max_abs_metric_diff": None if not np.isfinite(max_diff) else max_diff,
                "metric_diff_note": diff_note,
                "accuracy_float": frozen_doc.get("metrics_float", {}).get("accuracy"),
                "macro_f1_float": frozen_doc.get("metrics_float", {}).get("macro_f1"),
                "float_fixed_agreement": frozen_doc.get("float_fixed_agreement"),
                "q_route": route,
                "software_eval_spot": {"n": len(spot), "all_match": bool(all(spot))},
                "activity": act_info,
                "input_file": P4.rel(bundle),
                "input_content_sha256": content_sha,
            }
            print(f"[prepare] {model}_{cond}: acc={metrics['accuracy']:.4f} "
                  f"frozen_match={matches} q_route_diff_windows={route['n_windows_with_diff']} "
                  f"spot={sum(spot)}/{len(spot)}", flush=True)

    # determinism vs previous run
    prev_path = out_dir / "preflight" / "host_reference.json"
    if prev_path.exists():
        prev = json.loads(prev_path.read_text())
        same = all(
            prev.get("inputs", {}).get(k, {}).get("content_sha256") == v["content_sha256"]
            and prev.get("inputs", {}).get(k, {}).get("file_sha256") == v["file_sha256"]
            for k, v in preflight["inputs"].items())
        preflight["prepared_inputs_match_previous_run"] = bool(same)
    else:
        preflight["prepared_inputs_match_previous_run"] = None

    P4.write_json(out_dir / "preflight" / "host_reference.json", preflight)
    write_manifest(out_dir, preflight)
    return preflight


def _frozen_files() -> dict:
    files = {}
    for project in P4.VARIANTS:
        for p in (P4.bitstream_path(project), P4.elf_path(project)):
            files[P4.rel(p)] = {"sha256": P4.sha256_file(p), "bytes": p.stat().st_size}
    ml_files = [
        "ml/weights/manifest.json", "ml/norm_stats.json", "ml/splits.json",
        "ml/results/data/windows.csv", "ml/coeffs/fir.json", "ml/coeffs/fir.coe",
        "ml/coeffs/iir_sos.json",
    ]
    man = _load_inputs_meta()
    for m in man.values():
        ml_files.append(m["weights_file"])
    for model in P4.MODELS:
        for cond in P4.FILTERS:
            ml_files.append(f"ml/results/models/final/test_{model}_{cond}.json")
    for relp in ml_files:
        p = P4.ROOT / relp
        files[relp] = {"sha256": P4.sha256_file(p), "bytes": p.stat().st_size}
    return files


def write_manifest(out_dir: Path, preflight: dict | None = None) -> dict:
    if preflight is None:
        preflight = json.loads((out_dir / "preflight" / "host_reference.json").read_text())
    manifest = {
        "schema": "phase4-manifest-v1",
        "protocol_id": P4.PROTOCOL_ID,
        "created_utc": P4.utc_now(),
        "note": "Frozen Phase 1-3 artifacts and prepared Phase 4 inputs are identified by SHA-256 "
                "(the repository is not a git checkout). Phase 4 does not modify them.",
        "frozen": _frozen_files(),
        "inputs": {k: {"sha256": v["content_sha256"], "file_sha256": v["file_sha256"],
                       "n_windows": v["n_windows"], "model": v["model"],
                       "condition": v["condition"], "input_f": v["input_f"]}
                   for k, v in preflight["inputs"].items()},
        "scripts": {},
    }
    for s in P4.PHASE4_SCRIPTS:
        p = P4.ROOT / s
        if p.exists():
            manifest["scripts"][s] = P4.sha256_file(p)
    P4.write_json(out_dir / "manifest.json", manifest)
    return manifest


def check_only(out_dir: Path) -> int:
    man = json.loads((out_dir / "manifest.json").read_text())
    pre = json.loads((out_dir / "preflight" / "host_reference.json").read_text())
    errors = []
    for c, rec in pre["configs"].items():
        if not rec["frozen_metrics_match"]:
            errors.append(f"{c}: frozen metrics mismatch")
        if not rec["software_eval_spot"]["all_match"]:
            errors.append(f"{c}: software_eval spot check failed")
    for relp, rec in man["frozen"].items():
        if P4.sha256_file(P4.ROOT / relp) != rec["sha256"]:
            errors.append(f"frozen file changed: {relp}")
    for relp, rec in man["inputs"].items():
        if P4.sha256_file(P4.ROOT / relp) != rec["file_sha256"]:
            errors.append(f"input changed: {relp}")
    for e in errors:
        print("FAIL:", e)
    print(f"checked {len(pre['configs'])} configs, {len(man['frozen'])} frozen files, "
          f"{len(man['inputs'])} inputs -> {'OK' if not errors else 'FAILED'}")
    return 1 if errors else 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", type=Path, default=P4.P4)
    ap.add_argument("--check-only", action="store_true")
    args = ap.parse_args()
    if args.check_only:
        return check_only(args.out)
    pre = prepare(args.out)
    ok = all(c["frozen_metrics_match"] and c["software_eval_spot"]["all_match"]
             for c in pre["configs"].values())
    print("preflight gate:", "PASS" if ok else "FAIL",
          "| deterministic vs previous run:", pre["prepared_inputs_match_previous_run"])
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
