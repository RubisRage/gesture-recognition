#!/usr/bin/env python3
"""Phase 5 SNN encoding-threshold trade-off study (validation-only, frozen weights).

Sweeps the integer encoder threshold theta_i of the frozen protocol-v1.1
snn_64 weights on the validation split (raw/FIR/IIR, 2,273 windows) with
block=3 / T=50 unchanged.  No retraining, no test data, no board access.
Reproduces the frozen validation metrics/activity at theta_i=19 exactly, then
reports validation accuracy/macro-F1, spike activity and operation counts for
theta_i in [4, 8, 12, 16, 19, 24, 32, 48, 64, 96, 128].

Outputs (results/phase5/snn_tradeoff/):
  snn_tradeoff.json, snn_tradeoff.csv, snn_tradeoff.png

Usage:
  .venv/bin/python scripts/phase5_snn_tradeoff.py
  .venv/bin/python scripts/phase5_snn_tradeoff.py --check
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "ml"))

import data as D  # noqa: E402
import window_dataset as W  # noqa: E402
import snn as S  # noqa: E402
import model_utils as U  # noqa: E402

SCHEMA = "phase5-snn-tradeoff-v1"
MANIFEST_PATH = ROOT / "ml" / "weights" / "manifest.json"
WINDOWS_CSV = ROOT / "ml" / "results" / "data" / "windows.csv"
SNN_VALIDATION_DIR = ROOT / "ml" / "results" / "models" / "snn"
DEFAULT_OUT = ROOT / "results" / "phase5" / "snn_tradeoff"

BLOCK = int(S.DEFAULT_BLOCK)              # 3
THETA_IS = [4, 8, 12, 16, 19, 24, 32, 48, 64, 96, 128]
DEPLOYED_THETA_I = 19
EXPECTED_VAL_N = 2273
EXPECTED_VAL_COUNTS = [498, 541, 641, 139, 454]
LATENCY_TEXT = ("The frozen SNN core runs a fixed T=50 synchronous loop over "
                "the 12->64->64->5 layers; theta changes only the input spike "
                "encoder comparisons. Cycle count and PL latency are therefore "
                "invariant across theta_i.")
PHASE4_REF = ("results/phase4/phase4_summary.md (direct SNN replay builds, "
              "core_exec median 2628 us)")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def relpath(path: Path) -> str:
    try:
        return str(path.resolve().relative_to(ROOT))
    except ValueError:
        return str(path)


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
    if isinstance(a, bool) or isinstance(b, bool):
        return (0.0, "") if a == b else (float("inf"), f"{prefix}: {a!r} vs {b!r}")
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        d = abs(float(a) - float(b))
        return (d, "" if d == 0 else f"{prefix}: {a} vs {b}")
    if a == b:
        return 0.0, ""
    return float("inf"), f"{prefix}: {a!r} vs {b!r}"


def _load_frozen_weights(cond: str, manifest: dict) -> tuple[dict, dict]:
    """Load and verify the frozen snn_<cond> bundle from the manifest."""
    m = manifest["models"][f"snn_{cond}"]
    file_map = {f["path"]: f["sha256"] for f in manifest["files"]}
    for key in ("weights_file", "metadata_file"):
        relp = m[key]
        path = ROOT / relp
        if not path.exists():
            raise RuntimeError(f"frozen SNN file missing: {relp}")
        if relp not in file_map or sha256_file(path) != file_map[relp]:
            raise RuntimeError(f"frozen SNN file hash differs from manifest: {relp}")
    meta_side = json.loads((ROOT / m["metadata_file"]).read_text())
    enc = m["encoding"]
    if (enc["block"] != BLOCK or enc["time_steps"] != D.WINDOW // BLOCK
            or enc["theta_i"] != DEPLOYED_THETA_I
            or enc["input_f"] != S.INPUT_F):
        raise RuntimeError(f"unexpected frozen SNN encoding for {cond}: {enc}")
    qmodel = S.load_qmodel_npz(m["fixed_point"], ROOT / m["weights_file"])
    return qmodel, meta_side


def _load_val_windows(cond: str, val_df: pd.DataFrame) -> tuple[np.ndarray, np.ndarray]:
    data = W.build_dataset(cond, splits=("val",))
    n = len(data["window_id"])
    if n != EXPECTED_VAL_N:
        raise RuntimeError(f"{cond}: validation n={n}, expected {EXPECTED_VAL_N}")
    exp_ids = val_df["window_id"].astype(str).to_numpy()
    exp_y = val_df["label_index"].to_numpy(dtype=np.int64)
    if not np.array_equal(data["window_id"].astype(str), exp_ids):
        raise RuntimeError(f"{cond}: validation window ids/order differ from windows.csv")
    if not np.array_equal(data["y"], exp_y):
        raise RuntimeError(f"{cond}: validation labels differ from windows.csv")
    if set(np.unique(data["split"]).tolist()) != {"val"}:
        raise RuntimeError(f"{cond}: non-val rows in validation dataset")
    counts = np.bincount(data["y"], minlength=len(D.LABELS)).tolist()
    if counts != EXPECTED_VAL_COUNTS:
        raise RuntimeError(f"{cond}: validation class counts {counts}")
    return data["X"], data["y"]


def _activity_and_cost(qmodel: dict, spikes: np.ndarray, logits: np.ndarray,
                       act: dict, comp: dict, config: dict) -> tuple[dict, dict]:
    stats = S.spike_stats(spikes)
    n, t, _ = spikes.shape
    h1_dim = int(config["hidden"][0])
    h2_dim = int(config["hidden"][1])
    n_classes = len(D.LABELS)
    input_total = int(stats["input_spikes_total"])
    h1_total = int(act["hidden1_total_spikes"])
    h2_total = int(act["hidden2_total_spikes"])
    events = input_total * h1_dim + h1_total * h2_dim + h2_total * n_classes
    out_total = int(logits.sum())
    activity = {
        **stats,
        "hidden1_spikes_per_window": float(h1_total / n),
        "hidden2_spikes_per_window": float(h2_total / n),
        "hidden1_firing_rate": float(np.asarray(act["hidden1_spikes"]).mean()),
        "hidden2_firing_rate": float(np.asarray(act["hidden2_spikes"]).mean()),
        "hidden1_sparse_fraction": float(act["hidden1_sparse_fraction"]),
        "hidden2_sparse_fraction": float(act["hidden2_sparse_fraction"]),
        "hidden1_total_spikes": h1_total,
        "hidden2_total_spikes": h2_total,
        "output_spikes_total": out_total,
        "output_spikes_per_window": float(out_total / n),
        "output_spike_rate": float(out_total / (n * t * n_classes)),
        "synaptic_events_total": int(events),
        "synaptic_events_per_window": float(events / max(n, 1)),
        "dense_synapses": int(comp["dense_synapses"]),
        "neuron_updates_per_window": int(t * comp["neuron_updates_per_step"]),
    }
    enc_ops = int(S.encoding_cost(n, BLOCK)["encoder_ops_per_window"])
    dense_macs = int(t * (2 * D.N_CH * h1_dim + h1_dim * h2_dim + h2_dim * n_classes))
    neuron_updates = int(t * comp["neuron_updates_per_step"])
    syn_events = float(events / max(n, 1))
    cost = {
        "time_steps": int(t),
        "dense_macs_per_window": dense_macs,
        "neuron_updates_per_window": neuron_updates,
        "encoder_ops_per_window": enc_ops,
        "synaptic_events_per_window": syn_events,
        "total_ops_per_window_dense": int(enc_ops + dense_macs + neuron_updates),
        "total_ops_per_window_event": int(enc_ops + syn_events + neuron_updates),
    }
    return activity, cost


def sweep_condition(cond: str, manifest: dict, val_df: pd.DataFrame,
                    verbose: bool = False) -> tuple[dict, dict, str | None]:
    qmodel, side = _load_frozen_weights(cond, manifest)
    X, y = _load_val_windows(cond, val_df)
    val_rec = json.loads((SNN_VALIDATION_DIR / cond / "validation.json").read_text())
    config = qmodel["config"]
    comp = S.complexity(config)
    sweep = []
    mismatch = ""

    for theta_i in THETA_IS:
        theta = theta_i / (2 ** S.INPUT_F * BLOCK)
        derived = int(round(theta * (2 ** S.INPUT_F) * BLOCK))
        if derived != theta_i:
            raise RuntimeError(f"theta_i rounding mismatch: {theta_i} -> {derived}")
        spikes = S.encode_spikes_fixed(X, block=BLOCK, theta=theta,
                                       input_f=S.INPUT_F)
        logits, act = S.fixed_forward_logits(qmodel, spikes, return_activity=True)
        pred = logits.argmax(axis=1)
        metrics = U.compute_metrics(y, pred)
        activity, cost = _activity_and_cost(qmodel, spikes, logits, act, comp, config)
        point = {
            "theta_i": int(theta_i),
            "theta": float(theta),
            "metrics": metrics,
            "activity": activity,
            "cost": cost,
        }
        sweep.append(point)
        if verbose:
            print(f"  [{cond}] theta_i={theta_i:3d} acc={metrics['accuracy']:.4f} "
                  f"f1={metrics['macro_f1']:.4f} in={activity['mean_spikes_per_window']:.1f} "
                  f"ev/w={activity['synaptic_events_per_window']:.0f}")

        if theta_i == DEPLOYED_THETA_I:
            md, mnote = _flat_diff(metrics, val_rec["val_metrics_fixed"],
                                   f"{cond}.metrics")
            expected_act = val_rec["activity"]
            ad, anote = _flat_diff(
                {k: activity[k] for k in expected_act if k in activity},
                expected_act, f"{cond}.activity")
            missing = sorted(set(expected_act) - set(activity))
            if missing:
                ad, anote = float("inf"), f"{cond}.activity: missing keys {missing}"
            side_act = side.get("validation_activity")
            sd, snote = 0.0, ""
            if isinstance(side_act, dict):
                sd, snote = _flat_diff(
                    {k: activity[k] for k in side_act if k in activity},
                    side_act, f"{cond}.sidecar_activity")
                if set(side_act) - set(activity):
                    sd = float("inf")
                    snote = f"{cond}.sidecar_activity: missing keys"
            baseline = {
                "condition": cond,
                "theta_i": DEPLOYED_THETA_I,
                "metrics_equal": md == 0.0,
                "activity_equal": ad == 0.0,
                "sidecar_activity_equal": sd == 0.0,
                "metrics_max_abs_diff": md,
                "activity_max_abs_diff": ad,
                "sidecar_activity_max_abs_diff": sd,
                "mismatch_notes": [n for n in (mnote, anote, snote) if n],
            }
            if md != 0.0 or ad != 0.0 or sd != 0.0:
                mismatch = "; ".join(baseline["mismatch_notes"])
            point["baseline_reproduction"] = baseline

    if not mismatch:
        baseline = next(p["baseline_reproduction"] for p in sweep
                        if p["theta_i"] == DEPLOYED_THETA_I)
    else:
        baseline = next(p["baseline_reproduction"] for p in sweep
                        if p["theta_i"] == DEPLOYED_THETA_I)

    by_f1 = max(sweep, key=lambda p: (p["metrics"]["macro_f1"],
                                      p["metrics"]["accuracy"], -p["theta_i"]))
    by_acc = max(sweep, key=lambda p: (p["metrics"]["accuracy"],
                                       p["metrics"]["macro_f1"], -p["theta_i"]))
    deployed = next(p for p in sweep if p["theta_i"] == DEPLOYED_THETA_I)
    cond_doc = {
        "condition": cond,
        "weights_file": manifest["models"][f"snn_{cond}"]["weights_file"],
        "metadata_file": manifest["models"][f"snn_{cond}"]["metadata_file"],
        "network": {
            "config_name": manifest["models"][f"snn_{cond}"].get("config_name"),
            "config": config,
            "complexity": comp,
        },
        "deployed_theta_i": DEPLOYED_THETA_I,
        "deployed": {
            "theta_i": deployed["theta_i"],
            "theta": deployed["theta"],
            "accuracy": deployed["metrics"]["accuracy"],
            "macro_f1": deployed["metrics"]["macro_f1"],
            "metrics": deployed["metrics"],
            "activity": deployed["activity"],
            "cost": deployed["cost"],
        },
        "validation_best": {
            "by_macro_f1": {
                "theta_i": by_f1["theta_i"], "theta": by_f1["theta"],
                "macro_f1": by_f1["metrics"]["macro_f1"],
                "accuracy": by_f1["metrics"]["accuracy"],
            },
            "by_accuracy": {
                "theta_i": by_acc["theta_i"], "theta": by_acc["theta"],
                "accuracy": by_acc["metrics"]["accuracy"],
                "macro_f1": by_acc["metrics"]["macro_f1"],
            },
        },
        "sweep": sweep,
        "latency": {
            "time_steps": D.WINDOW // BLOCK,
            "depends_on_theta": False,
            "note": LATENCY_TEXT,
        },
    }
    return cond_doc, baseline, (mismatch or None)


def _frozen_hashes(manifest: dict, conditions: list[str]) -> dict:
    files = {
        "ml/weights/manifest.json": "frozen_model_manifest",
        "ml/results/data/windows.csv": "protocol_v1.1_windows",
        "ml/norm_stats.json": "frozen_normalization_stats",
    }
    for cond in conditions:
        m = manifest["models"][f"snn_{cond}"]
        files[m["weights_file"]] = f"snn_{cond}_weights"
        files[m["metadata_file"]] = f"snn_{cond}_metadata"
        files[f"ml/results/models/snn/{cond}/validation.json"] = f"snn_{cond}_validation"
    out = {}
    for relp, role in files.items():
        path = ROOT / relp
        if not path.exists():
            raise RuntimeError(f"missing frozen input: {relp}")
        out[relp] = {"role": role, "sha256": sha256_file(path)}
    return out


def build_result(conditions: list[str], manifest: dict, verbose: bool = False) -> dict:
    val_df = pd.read_csv(WINDOWS_CSV)
    val_df = val_df[val_df["split"] == "val"].reset_index(drop=True)
    if len(val_df) != EXPECTED_VAL_N:
        raise RuntimeError(f"windows.csv val rows={len(val_df)}, expected {EXPECTED_VAL_N}")
    cond_docs = {}
    baselines = {}
    errors = []
    for cond in conditions:
        cd, bl, mm = sweep_condition(cond, manifest, val_df, verbose=verbose)
        cond_docs[cond] = cd
        baselines[cond] = bl
        if mm:
            errors.append(f"{cond}: {mm}")
    if errors:
        raise RuntimeError("baseline reproduction failed: " + " | ".join(errors))

    result = {
        "schema": SCHEMA,
        "created_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "study": "SNN encoding-threshold trade-off (validation-only, frozen weights)",
        "script": {
            "path": "scripts/phase5_snn_tradeoff.py",
            "sha256": sha256_file(Path(__file__).resolve()),
        },
        "frozen_inputs": _frozen_hashes(manifest, conditions),
        "split": {
            "name": "val",
            "user": "chris",
            "n_windows": EXPECTED_VAL_N,
            "class_counts": dict(zip(D.LABELS, EXPECTED_VAL_COUNTS)),
            "window_source": "ml/results/data/windows.csv",
            "protocol_version": D.PROTOCOL_VERSION,
        },
        "encoder": {
            "mode": "delta",
            "block": BLOCK,
            "time_steps": D.WINDOW // BLOCK,
            "input_f": S.INPUT_F,
            "input_scale": S.INPUT_SCALE,
            "theta_relation": "theta_i = round(theta * 128 * block); theta = theta_i / (128 * block)",
            "theta_grid_i": THETA_IS,
            "deployed_theta_i": DEPLOYED_THETA_I,
            "deployed_theta": DEPLOYED_THETA_I / (2 ** S.INPUT_F * BLOCK),
            "fixed_axes": "block=3, T=50, beta/beta_out/hidden thresholds/readout unchanged",
        },
        "network": {
            "params_deploy": int(S.complexity(S.CONFIGS[S.CONFIG_NAME])["params_deploy"]),
            "dense_synapses": int(S.complexity(S.CONFIGS[S.CONFIG_NAME])["dense_synapses"]),
            "neuron_updates_per_step": int(S.complexity(S.CONFIGS[S.CONFIG_NAME])["neuron_updates_per_step"]),
        },
        "method": (
            "Inference-only sweep: frozen protocol-v1.1 snn_64 weights from "
            "ml/weights/manifest.json, validation split only (chris, 2273 "
            "windows), re-encoded with encode_spikes_fixed at each theta_i and "
            "run through fixed_forward_logits. No retraining, no test data, no "
            "recalibration applied to deployed artifacts."
        ),
        "baseline_reproduction": baselines,
        "conditions": cond_docs,
        "latency_basis": {
            "time_steps": D.WINDOW // BLOCK,
            "depends_on_theta": False,
            "explanation": LATENCY_TEXT,
            "phase4_core_exec_us_median": 2628.0,
            "phase4_reference": PHASE4_REF,
            "energy_measured": False,
            "energy_note": ("Event-op count decreases with theta, but the frozen "
                            "synchronous PL datapath does not skip zero-spike work; "
                            "no energy advantage is claimed."),
        },
        "limitations": [
            "Frozen snn_64 weights were trained at theta_i=19 (theta=0.05); thresholds other than 19 are post-freeze recalibration of a fixed model, not retrained optima.",
            "Only the encoding threshold varies; block=3, T=50, architecture, readout, beta and thresholds are fixed; no architecture, seed or encoder ablation is claimed.",
            "Validation split only (chris, 2273 windows); the test split was not loaded for this study; frozen test metrics remain the protocol-v1.1 values at theta_i=19.",
            "No recalibration was applied to deployed artifacts (HLS/firmware/bitstreams/ELF/Phase 4 frozen at theta_i=19); changing theta would require rebuilding and re-running Phase 4, out of scope.",
            "PL latency is invariant to theta because T=50 is fixed; event-op count is not measured energy and no energy advantage is claimed.",
        ],
        "reproduction": {
            "command": ".venv/bin/python scripts/phase5_snn_tradeoff.py",
            "check_command": ".venv/bin/python scripts/phase5_snn_tradeoff.py --check",
        },
    }
    return result


def csv_rows(result: dict) -> list[dict]:
    rows = []
    for cond in result["conditions"]:
        for p in result["conditions"][cond]["sweep"]:
            m = p["metrics"]
            a = p["activity"]
            c = p["cost"]
            rows.append({
                "condition": cond,
                "theta_i": p["theta_i"],
                "theta": p["theta"],
                "accuracy": m["accuracy"],
                "macro_f1": m["macro_f1"],
                "n": m["n"],
                "input_spikes_per_window": a["mean_spikes_per_window"],
                "input_spike_rate": a["input_spike_rate"],
                "hidden1_spikes_per_window": a["hidden1_spikes_per_window"],
                "hidden1_firing_rate": a["hidden1_firing_rate"],
                "hidden2_spikes_per_window": a["hidden2_spikes_per_window"],
                "hidden2_firing_rate": a["hidden2_firing_rate"],
                "output_spikes_per_window": a["output_spikes_per_window"],
                "output_spike_rate": a["output_spike_rate"],
                "synaptic_events_per_window": c["synaptic_events_per_window"],
                "dense_macs_per_window": c["dense_macs_per_window"],
                "neuron_updates_per_window": c["neuron_updates_per_window"],
                "encoder_ops_per_window": c["encoder_ops_per_window"],
                "total_ops_per_window_dense": c["total_ops_per_window_dense"],
                "total_ops_per_window_event": c["total_ops_per_window_event"],
            })
    return rows


def csv_text(rows: list[dict]) -> str:
    cols = list(rows[0].keys()) if rows else []
    buf = io.StringIO()
    wr = csv.DictWriter(buf, fieldnames=cols, lineterminator="\n")
    wr.writeheader()
    for row in rows:
        wr.writerow(row)
    return buf.getvalue()


def make_figure(result: dict, path: Path) -> None:
    conds = list(result["conditions"])
    fig, axes = plt.subplots(2, len(conds), figsize=(4.6 * len(conds), 7.6),
                             squeeze=False)
    x = np.asarray(THETA_IS, dtype=float)
    for j, cond in enumerate(conds):
        sweep = result["conditions"][cond]["sweep"]
        acc = [p["metrics"]["accuracy"] for p in sweep]
        f1 = [p["metrics"]["macro_f1"] for p in sweep]
        in_rate = [p["activity"]["input_spike_rate"] for p in sweep]
        h1_rate = [p["activity"]["hidden1_firing_rate"] for p in sweep]
        h2_rate = [p["activity"]["hidden2_firing_rate"] for p in sweep]
        ev = [p["cost"]["synaptic_events_per_window"] for p in sweep]
        ax = axes[0, j]
        ax.plot(x, acc, "o-", color="#1f77b4", label="accuracy", ms=4)
        ax.plot(x, f1, "s--", color="#d62728", label="macro-F1", ms=4)
        ax.axvline(DEPLOYED_THETA_I, color="0.35", ls="--", lw=1)
        ax.axhline(1.0 / len(D.LABELS), color="0.55", ls=":", lw=1)
        ax.set_xscale("log", base=2)
        ax.set_xticks([4, 8, 16, 32, 64, 128])
        ax.set_xticklabels(["4", "8", "16", "32", "64", "128"], fontsize=8)
        ax.set_ylim(0.0, 1.0)
        ax.set_xlabel("theta_i (deployed = 19, dashed line)", fontsize=8)
        ax.set_ylabel("validation score", fontsize=8)
        ax.set_title(f"{cond.upper()} validation (frozen snn_64)", fontsize=9)
        ax.grid(alpha=0.25)
        ax.legend(fontsize=7, loc="lower left")
        ax2 = axes[1, j]
        ax2.plot(x, in_rate, "o-", color="#2ca02c", label="input spike rate", ms=4)
        ax2.plot(x, h1_rate, "s-", color="#9467bd", label="hidden1 firing rate", ms=4)
        ax2.plot(x, h2_rate, "^-", color="#8c564b", label="hidden2 firing rate", ms=4)
        ax2.axvline(DEPLOYED_THETA_I, color="0.35", ls="--", lw=1)
        ax2.set_xscale("log", base=2)
        ax2.set_xticks([4, 8, 16, 32, 64, 128])
        ax2.set_xticklabels(["4", "8", "16", "32", "64", "128"], fontsize=8)
        ax2.set_xlabel("theta_i", fontsize=8)
        ax2.set_ylabel("spike / firing rate", fontsize=8)
        ax2.set_ylim(0.0, max(0.55, max(in_rate) * 1.15))
        ax2.grid(alpha=0.25)
        axr = ax2.twinx()
        axr.plot(x, [e / 1000.0 for e in ev], "d--", color="0.25",
                 label="synaptic events/window (k)", ms=4)
        axr.set_ylabel("synaptic events / window (x1000)", fontsize=8)
        axr.set_ylim(0.0, max(ev) / 1000.0 * 1.15)
        h1_, l1_ = ax2.get_legend_handles_labels()
        h2_, l2_ = axr.get_legend_handles_labels()
        ax2.legend(h1_ + h2_, l1_ + l2_, fontsize=6.5, loc="upper right")
    fig.suptitle("SNN encoding-threshold trade-off, validation split (n=2273, frozen weights, no retraining)",
                 fontsize=11)
    fig.tight_layout(rect=(0, 0, 1, 0.96))
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path, dpi=150)
    plt.close(fig)


def _strip_volatile(obj):
    out = json.loads(json.dumps(obj))
    out.pop("created_utc", None)
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--conditions", default="raw,fir,iir")
    ap.add_argument("--out", default=str(DEFAULT_OUT))
    ap.add_argument("--check", action="store_true",
                    help="recompute and compare with stored results; do not write")
    ap.add_argument("--verbose", action="store_true")
    args = ap.parse_args()

    conditions = [c.strip() for c in args.conditions.split(",") if c.strip()]
    for c in conditions:
        if c not in D.CONDITIONS:
            ap.error(f"unknown condition {c!r}; expected subset of {list(D.CONDITIONS)}")
    out_dir = Path(args.out)
    if not out_dir.is_absolute():
        out_dir = ROOT / out_dir
    manifest = json.loads(MANIFEST_PATH.read_text())

    try:
        result = build_result(conditions, manifest, verbose=args.verbose)
    except Exception as exc:
        print(f"ERROR: {exc}")
        print("RESULT: FAIL")
        return 1

    rows = csv_rows(result)
    text = csv_text(rows)
    json_path = out_dir / "snn_tradeoff.json"

    if args.check:
        if not json_path.exists():
            print(f"ERROR: stored result missing: {json_path}")
            print("RESULT: FAIL")
            return 1
        stored = json.loads(json_path.read_text())
        d, note = _flat_diff(_strip_volatile(result), _strip_volatile(stored))
        ok = d == 0.0
        if ok:
            csv_path = out_dir / "snn_tradeoff.csv"
            if not csv_path.exists() or csv_path.read_text() != text:
                ok = False
                note = "stored CSV differs from recomputed CSV"
        if ok:
            print(f"check: {len(rows)} rows, {len(conditions)} conditions match stored JSON/CSV")
            print("RESULT: PASS")
            return 0
        print(f"check mismatch (max diff {d}): {note}")
        print("RESULT: FAIL")
        return 1

    out_dir.mkdir(parents=True, exist_ok=True)
    json_path.write_text(json.dumps(result, indent=2) + "\n")
    (out_dir / "snn_tradeoff.csv").write_text(text)
    make_figure(result, out_dir / "snn_tradeoff.png")
    for cond in conditions:
        cd = result["conditions"][cond]
        dep = cd["deployed"]
        best = cd["validation_best"]["by_macro_f1"]
        print(f"[{cond}] deployed theta_i=19: acc={dep['accuracy']:.4f} "
              f"f1={dep['macro_f1']:.4f}; validation best macro-F1 theta_i={best['theta_i']} "
              f"(acc={best['accuracy']:.4f}, f1={best['macro_f1']:.4f})")
    print(f"wrote {relpath(json_path)}, {relpath(out_dir / 'snn_tradeoff.csv')}, "
          f"{relpath(out_dir / 'snn_tradeoff.png')} ({len(rows)} rows)")
    print("RESULT: PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
