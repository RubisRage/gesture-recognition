#!/usr/bin/env python3
"""Freeze the six Phase 1 models and evaluate the held-out test split once (1.8).

For each condition (raw, FIR, IIR) and each model family (CNN, SNN) the
validation-selected candidate from ml/results/models/<family>/<cond>/search.json
(CNN) or the fixed three-layer SNN baseline record validation.json (SNN) is
frozen:

  * quantized/fixed-point weights -> ml/weights/{cnn,snn}/<cond>.npz
    (+ sidecar JSON metadata)
  * stratified fixed-point golden vectors from the validation split ->
    ml/weights/golden/{cnn,snn}_<cond>.npz
  * ml/weights/manifest.json: protocol hashes, preprocessing constants, model
    metadata, quantization/encoding rules and SHA-256 of every frozen file.

The test split (user igor, all 2745 windows) is evaluated exactly once here,
after all selection decisions have been made on train/validation.  Results go to
ml/results/models/final/ (test metrics JSON, confusion matrices, summary CSV/JSON,
and the validation-only deployment-filter decision required by docs/03 section 9).
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import shutil
import time
from pathlib import Path

import numpy as np
import torch

import cnn as C
import data as D
import model_utils as U
import snn as S
import window_dataset as W

WEIGHTS_DIR = D.ROOT / "ml" / "weights"
FINAL_DIR = W.MODELS_RESULTS_DIR / "final"
MODEL_FAMILIES = ("cnn", "snn")
N_GOLDEN_PER_CLASS = 10
GOLDEN_SEED = 0


def sha256_file(path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def rel(path) -> str:
    return str(Path(path).resolve().relative_to(D.ROOT.resolve()))


def write_sidecar_json(path, obj) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    D.write_json(Path(path), obj)


# ---------------------------------------------------------------------------
# CNN helpers
# ---------------------------------------------------------------------------
def load_cnn_selected(condition: str) -> dict:
    search = D.read_json(W.MODELS_RESULTS_DIR / "cnn" / condition / "search.json")
    run = search["selected"]
    meta_path = D.ROOT / run["fixed_meta"]
    npz_path = D.ROOT / run["fixed_bundle"]
    ckpt_path = D.ROOT / run["checkpoint"]
    meta = D.read_json(meta_path)
    qmodel = C.load_qmodel_npz(meta["architecture"], npz_path)
    config_name = run["config_name"]
    config = meta.get("config", C.CANDIDATES[config_name])
    model = C.build_model(config_name, config)
    model.load_state_dict(torch.load(ckpt_path, map_location="cpu", weights_only=True))
    model.eval()
    return {
        "run": run, "meta": meta, "qmodel": qmodel, "model": model,
        "config_name": config_name, "config": config, "seed": int(run["seed"]),
        "ckpt_path": ckpt_path, "npz_path": npz_path, "meta_path": meta_path,
        "search": search,
    }


def load_snn_selected(condition: str) -> dict:
    run = D.read_json(W.MODELS_RESULTS_DIR / "snn" / condition / "validation.json")
    meta_path = D.ROOT / run["fixed_meta"]
    npz_path = D.ROOT / run["fixed_bundle"]
    ckpt_path = D.ROOT / run["checkpoint"]
    meta = D.read_json(meta_path)
    qmodel = S.load_qmodel_npz(meta["qmodel"], npz_path)
    config_name = run["config_name"]
    config = meta.get("config", run.get("config"))
    model = S.build_model(config_name, config)
    model.load_state_dict(torch.load(ckpt_path, map_location="cpu", weights_only=True))
    model.eval()
    return {
        "run": run, "meta": meta, "qmodel": qmodel, "model": model,
        "config_name": config_name, "config": config, "seed": int(run["seed"]),
        "block": int(run["block"]), "theta": float(run["theta"]),
        "ckpt_path": ckpt_path, "npz_path": npz_path, "meta_path": meta_path,
        "validation": run,
    }


def snn_float_logits(model, spikes_np: np.ndarray, batch: int = 256) -> np.ndarray:
    outs = []
    with torch.no_grad():
        for i in range(0, len(spikes_np), batch):
            xb = torch.from_numpy(np.asarray(spikes_np[i:i + batch], dtype=np.float32))
            outs.append(model(xb).cpu().numpy())
    return np.concatenate(outs, axis=0)


def cnn_float_logits(model, X_np: np.ndarray) -> np.ndarray:
    blocks = C.folded_weights(model)
    return C.folded_float_forward(blocks, X_np).cpu().numpy()


def assert_same_metrics(stored: dict, recomputed: dict, tag: str) -> None:
    for key in ("accuracy", "macro_f1"):
        if not np.isclose(float(stored[key]), float(recomputed[key]), rtol=0, atol=1e-9):
            raise RuntimeError(f"{tag}: {key} mismatch stored={stored[key]} recomputed={recomputed[key]}")
    if "confusion_matrix" in stored and stored["confusion_matrix"] != recomputed.get("confusion_matrix"):
        raise RuntimeError(f"{tag}: confusion matrix mismatch")


# ---------------------------------------------------------------------------
# Metadata / rules
# ---------------------------------------------------------------------------
CNN_QUANT_RULES = {
    "scheme": "Lecture 7 / teacher-style folded-batch-norm DS-CNN quantization: Q8.8 data, Q12.12 24-bit accumulator, no calibration",
    "batch_norm": "folded into conv1, depthwise and pointwise weights/biases at export; classifier has no BN (same as teacher export)",
    "input": "signed int16 Q8.8 (q = round_half_even(x * 256), saturate int16), represented range [-128, 127.99609375]",
    "weights": "folded weights quantized to signed int16 Q8.8 (q = round_half_even(w * 256), saturate int16); no per-tensor scale search",
    "bias": "folded biases quantized to signed int16 Q8.8 (q = round_half_even(b * 256), saturate int16)",
    "accumulator": "signed 24-bit Q12.12 (scale 4096, int64 storage with saturation clamp [-2^23, 2^23-1]); Q8.8 x Q8.8 products are Q16.16 and are requantized to Q12.12 with round-half-even >>4 before accumulation; biases shift <<4 into Q12.12",
    "relu": "clamp Q12.12 accumulator >= 0, then requantize to Q8.8 with round-half-even >>4 and saturate int16 [0, 32767]",
    "pooling": "MaxPool1d over Q8.8 int16 activations; AveragePool1d over 15 samples gives 5 bins using exact integer rounded averages (round-half-even division by 15); global max over the 5 bins is an exact integer maximum (project adaptation from teacher GAP, no division)",
    "classifier": "global max pooling over the 5 temporal bins first, then 1x1 classifier with Q12.12 accumulator and Q8.8 int16 logits; argmax over int16 logits gives class in LABELS order",
    "rounding": "round-half-even everywhere (floor-based signed integer implementation); no floating point in inference",
}

SNN_QUANT_RULES = {
    "scheme": "Lecture 8 / teacher-style scale-128 integer SNN quantization: int16 weights/biases, int32 accumulators, >>7 LIF arithmetic, no per-layer scaling",
    "input": "normalized window quantized to signed int16 feature scale 128 (q = round_half_even(x * 128), saturate int16, INPUT_F=7)",
    "encoder": "project-specific signed delta-threshold over integer block sums: S_k = sum of b int16 samples; d_k = S_k - S_{k-1} (d_0 = S_0); theta_i = round(theta * 128 * b) = 19; spike if d_k > theta_i (channels 0..5) or d_k < -theta_i (channels 6..11); no floating point",
    "weights": "signed int16 = round_half_even(128 * w), fixed global scale 128 (resolution 1/128, represented range [-256, 255.9921875]); no per-layer scale",
    "bias": "signed int16 = round_half_even(128 * b), same global scale 128",
    "currents": "int32 accumulator: sum of active input weights + bias; for binary spikes represented as 128, (128 * w) >> 7 == w exactly",
    "membrane": "integer LIF update v = ((beta_q * v) >> 7) + current; arithmetic right shift by 7 (floor for signed integers); beta_q = round(beta * 128) = 115 for beta=0.90",
    "threshold": "integer threshold_q = round(0.30 * 128) = 38; spike when v >= threshold_q",
    "reset": "immediate subtract reset v <- v - spike * threshold_q for hidden LIF layers and the spike-count output layer",
    "readout": "spiking spike-count readout: o = ((beta_out_q * o) >> 7) + dense_current, beta_out_q = 128 for beta_out=1.0; s_out = (o >= 128); immediate subtract reset; logits = integer sum of s_out over T=50 steps",
    "rounding": "floor arithmetic right shift >>7 everywhere; no floating point in inference; note teacher HLS snn_mlp.cpp uses delayed reset and > comparison, while this project keeps immediate subtract reset and >= matching training BPTT and Lecture 8",
}


def preprocessing_manifest() -> dict:
    norm_all = W.load_norm_stats()
    src_files = ["ml/data.py", "ml/filters.py", "ml/window_dataset.py", "ml/cnn.py",
                 "ml/snn.py", "ml/train_cnn.py", "ml/train_snn.py"]
    coeff_files = ["ml/coeffs/fir.json", "ml/coeffs/fir.coe", "ml/coeffs/iir_sos.json"]
    return {
        "protocol_version": D.PROTOCOL_VERSION,
        "protocol_scope": "protocol v1.1: converted users john/blanka/chris/igor plus own recorded train_pool sessions session_ruben and session_aitor in train only; val chris and test igor unchanged; own_test excluded",
        "converted_users": list(D.CONVERTED_USERS),
        "recorded_train_users": list(D.RECORDED_TRAIN_USERS),
        "fs_hz": D.FS_HZ,
        "window": D.WINDOW,
        "hop": D.HOP,
        "channels": list(D.CHANNELS),
        "labels": list(D.LABELS),
        "split_by_user": D.SPLIT_BY_USER,
        "counts_conversion": {"gyro_dps_per_count": D.GYRO_DPS_PER_COUNT,
                              "accel_counts_per_g": D.ACCEL_COUNTS_PER_G},
        "normalization": "per-condition train-only mean/std from ml/norm_stats.json; normalize(x, stats) = (x - mean)/std applied to the condition-filtered signal",
        "norm_stats": {c: norm_all["conditions"][c] for c in D.CONDITIONS},
        "input_quantization": {
            "cnn": {"format": "signed int16 Q8.8", "fractional_bits": C.INPUT_F,
                    "scale": C.WEIGHT_SCALE, "saturation": "[-32768, 32767]",
                    "clip_range_normalized": [-128.0, 127.99609375]},
            "snn_encoder": {"format": "signed int16 feature scale 128", "fractional_bits": S.INPUT_F,
                            "scale": S.INPUT_SCALE, "saturation": "[-32768, 32767]",
                            "clip_range_normalized": [-256.0, 255.9921875]},
        },
        "rotation_augmentation": {"used": "training only", "prob_train_windows": 0.5,
                                  "note": "D.rotate_windows with independent SO(3) rotation per window; validation/test unrotated"},
        "artifact_sha256": {
            "ml/results/data/windows.csv": sha256_file(W.WINDOWS_CSV),
            "ml/norm_stats.json": sha256_file(D.NORM_PATH),
            "ml/splits.json": sha256_file(D.SPLITS_PATH),
            **{p: sha256_file(D.ROOT / p) for p in src_files + coeff_files},
            **{f"dataset/dataset_recorded/session_{u}/recording_log.json":
               sha256_file(D.RECORDED_DIR / f"session_{u}" / "recording_log.json")
               for u in D.RECORDED_TRAIN_USERS
               if (D.RECORDED_DIR / f"session_{u}" / "recording_log.json").is_file()},
        },
    }


def file_record(path, role: str) -> dict:
    path = Path(path)
    return {"path": rel(path), "role": role, "bytes": int(path.stat().st_size),
            "sha256": sha256_file(path)}


# ---------------------------------------------------------------------------
# Main freeze
# ---------------------------------------------------------------------------
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--skip-clean", action="store_true",
                    help="do not delete existing ml/weights/ directory before writing")
    args = ap.parse_args()

    if WEIGHTS_DIR.exists() and not args.skip_clean:
        shutil.rmtree(WEIGHTS_DIR)
    for sub in ("cnn", "snn", "golden"):
        (WEIGHTS_DIR / sub).mkdir(parents=True, exist_ok=True)
    FINAL_DIR.mkdir(parents=True, exist_ok=True)

    # clean stale final outputs
    for pat in ("test_*.json", "*.png", "summary.*", "filter_selection.json"):
        for p in FINAL_DIR.glob(pat):
            p.unlink()

    manifest = {
        "schema": "gesture-models-manifest-v1",
        "created_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "phase_step": "1.8",
        "preprocessing": preprocessing_manifest(),
        "selection_rule": ("validation-only: CNN single adapted ds_cnn architecture (64/64/32, global max over 5 temporal bins) over seeds, selected by fixed-point validation macro-F1 (then accuracy, float macro-F1, lower cost, see cnn/<cond>/search.json); "
                           "SNN single fixed three-layer snn_64 baseline, best checkpoint selected on validation fixed-point macro-F1 (see snn/<cond>/validation.json)"),
        "models": {},
        "files": [],
    }

    final_entries = []
    for condition in D.CONDITIONS:
        print(f"[freeze] loading condition tensors: {condition}")
        data = W.build_dataset(condition)
        splits = {s: W.split_indices(data, s) for s in ("train", "val", "test")}
        idx_val, idx_test = splits["val"], splits["test"]
        Xval, yval = data["X"][idx_val], data["y"][idx_val]
        wid_val = data["window_id"][idx_val]
        Xtest, ytest = data["X"][idx_test], data["y"][idx_test]
        wid_test = data["window_id"][idx_test]

        # ---------------- CNN ----------------
        cobj = load_cnn_selected(condition)
        run = cobj["run"]
        qmodel = cobj["qmodel"]
        # verify validation metrics reproduce from the frozen checkpoint/bundle
        c_float_val_logits = cnn_float_logits(cobj["model"], Xval)
        c_float_val_met = U.compute_metrics(yval, c_float_val_logits.argmax(axis=1))
        assert_same_metrics(run["val_metrics_float"], c_float_val_met,
                            f"cnn_{condition} float val")
        c_q_val = C.quantize_input(Xval, qmodel["input_f"])
        c_fixed_val_logits = C.fixed_forward_logits(qmodel, c_q_val)
        c_fixed_val_met = U.compute_metrics(yval, c_fixed_val_logits.argmax(axis=1))
        assert_same_metrics(run["val_metrics_fixed"], c_fixed_val_met,
                            f"cnn_{condition} fixed val")

        # frozen weights + metadata
        c_meta = C.qmodel_metadata(qmodel)
        c_meta["config"] = cobj["config"]
        c_npz = WEIGHTS_DIR / "cnn" / f"{condition}.npz"
        C.save_qmodel_npz(qmodel, c_npz)
        c_meta_path = WEIGHTS_DIR / "cnn" / f"{condition}.json"
        c_meta_doc = {
            "model": "cnn", "condition": condition, "config_name": cobj["config_name"],
            "config": cobj["config"], "seed": cobj["seed"],
            "fixed_point": c_meta, "quantization_rules": CNN_QUANT_RULES,
            "weights_file": f"ml/weights/cnn/{condition}.npz",
            "selected_on": "validation fixed-point macro-F1 (search.json)",
        }
        write_sidecar_json(c_meta_path, c_meta_doc)

        # golden vectors (validation split only)
        c_gold = C.golden_vectors(qmodel, Xval, yval, wid_val,
                                  n_per_class=N_GOLDEN_PER_CLASS, seed=GOLDEN_SEED)
        # verify golden logits reproduce prediction and match full-pass logits
        gold_idx = c_gold["indices"]
        assert np.array_equal(c_gold["logits"], c_fixed_val_logits[gold_idx])
        assert np.array_equal(c_gold["pred"], c_gold["logits"].argmax(axis=1).astype(np.int8))
        c_gold_path = WEIGHTS_DIR / "golden" / f"cnn_{condition}.npz"
        np.savez_compressed(
            c_gold_path,
            indices=c_gold["indices"], window_id=c_gold["window_id"], y=c_gold["y"],
            input_q=c_gold["input_q"], logits=c_gold["logits"], pred=c_gold["pred"],
        )

        # single test evaluation (float + fixed)
        t0 = time.perf_counter(); c_float_test_logits = cnn_float_logits(cobj["model"], Xtest); t_float = time.perf_counter() - t0
        c_float_test_met = U.compute_metrics(ytest, c_float_test_logits.argmax(axis=1))
        t0 = time.perf_counter()
        c_q_test = C.quantize_input(Xtest, qmodel["input_f"])
        c_fixed_test_logits = C.fixed_forward_logits(qmodel, c_q_test)
        t_fixed = time.perf_counter() - t0
        c_fixed_pred = c_fixed_test_logits.argmax(axis=1)
        c_fixed_test_met = U.compute_metrics(ytest, c_fixed_pred)
        c_float_pred = c_float_test_logits.argmax(axis=1)
        c_agree = float(np.mean(c_float_pred == c_fixed_pred))
        c_test_doc = {
            "model": "cnn", "condition": condition, "config_name": cobj["config_name"],
            "config": cobj["config"], "seed": cobj["seed"],
            "test_split": {"users": D.SPLIT_BY_USER["test"], "n_windows": int(len(ytest)),
                           "includes_idle": True},
            "metrics_float": c_float_test_met, "metrics_fixed": c_fixed_test_met,
            "quantization_gap": {
                "accuracy": float(c_fixed_test_met["accuracy"] - c_float_test_met["accuracy"]),
                "macro_f1": float(c_fixed_test_met["macro_f1"] - c_float_test_met["macro_f1"]),
            },
            "float_fixed_agreement": c_agree,
            "software_cpu_timing_ms_per_window": {
                "float": 1000.0 * t_float / len(ytest),
                "fixed": 1000.0 * t_fixed / len(ytest),
                "note": "software CPU reference (PyTorch), NOT FPGA timing",
            },
        }
        U.save_json(FINAL_DIR / f"test_cnn_{condition}.json", c_test_doc)
        U.save_confusion_figure(c_fixed_test_met["confusion_matrix"], D.LABELS,
                                FINAL_DIR / f"cnn_{condition}_confusion.png",
                                f"CNN {condition.upper()} fixed-point (test, n={len(ytest)})")

        manifest["models"][f"cnn_{condition}"] = {
            "family": "cnn", "condition": condition,
            "config_name": cobj["config_name"], "config": cobj["config"],
            "seed": cobj["seed"], "best_epoch": run.get("best_epoch"),
            "weights_file": rel(c_npz), "metadata_file": rel(c_meta_path),
            "golden_file": rel(c_gold_path),
            "golden": {"n_vectors": int(len(c_gold["indices"])), "n_per_class": N_GOLDEN_PER_CLASS,
                       "seed": GOLDEN_SEED, "fields": ["indices", "window_id", "y", "input_q", "logits", "pred"],
                       "note": "stratified validation windows; input_q is the exact int16 fixed-point input"},
            "fixed_point": c_meta,
            "quantization_rules": CNN_QUANT_RULES,
            "complexity": run["complexity"],
            "validation_metrics_float": run["val_metrics_float"],
            "validation_metrics_fixed": run["val_metrics_fixed"],
            "validation_float_fixed_agreement": run["float_fixed_agreement"],
            "training_source": {"checkpoint": run["checkpoint"], "checkpoint_sha256": sha256_file(cobj["ckpt_path"]),
                                "train_args": cobj["search"].get("train_args")},
        }
        final_entries.append({
            "model": "cnn", "condition": condition, "config_name": cobj["config_name"],
            "seed": cobj["seed"],
            "val_accuracy_float": run["val_metrics_float"]["accuracy"],
            "val_macro_f1_float": run["val_metrics_float"]["macro_f1"],
            "val_accuracy_fixed": run["val_metrics_fixed"]["accuracy"],
            "val_macro_f1_fixed": run["val_metrics_fixed"]["macro_f1"],
            "test_accuracy_float": c_float_test_met["accuracy"],
            "test_macro_f1_float": c_float_test_met["macro_f1"],
            "test_accuracy_fixed": c_fixed_test_met["accuracy"],
            "test_macro_f1_fixed": c_fixed_test_met["macro_f1"],
            "quant_gap_acc_test": c_fixed_test_met["accuracy"] - c_float_test_met["accuracy"],
            "quant_gap_f1_test": c_fixed_test_met["macro_f1"] - c_float_test_met["macro_f1"],
            "float_fixed_agreement_test": c_agree,
            "params_deploy": run["complexity"]["params_deploy"],
            "cost_metric_name": "macs_per_window",
            "cost_metric_value": run["complexity"]["macs_per_window"],
            "time_steps": None,
            "software_fixed_ms_per_window": c_test_doc["software_cpu_timing_ms_per_window"]["fixed"],
        })
        print(f"[freeze] cnn_{condition}: test float {c_float_test_met['accuracy']:.4f}/"
              f"{c_float_test_met['macro_f1']:.4f} fixed {c_fixed_test_met['accuracy']:.4f}/"
              f"{c_fixed_test_met['macro_f1']:.4f} agree {c_agree:.4f}")

        # ---------------- SNN ----------------
        sobj = load_snn_selected(condition)
        srun = sobj["run"]
        sq = sobj["qmodel"]
        block, theta = sobj["block"], sobj["theta"]
        s_val_spikes = S.encode_spikes_fixed(Xval, block=block, theta=theta)
        s_float_val_logits = snn_float_logits(sobj["model"], s_val_spikes)
        s_float_val_met = U.compute_metrics(yval, s_float_val_logits.argmax(axis=1))
        assert_same_metrics(srun["val_metrics_float"], s_float_val_met,
                            f"snn_{condition} float val")
        s_fixed_val_logits = S.fixed_forward_logits(sq, s_val_spikes)
        s_fixed_val_met = U.compute_metrics(yval, s_fixed_val_logits.argmax(axis=1))
        assert_same_metrics(srun["val_metrics_fixed"], s_fixed_val_met,
                            f"snn_{condition} fixed val")
        s_val_activity = S.fixed_activity_summary(sq, s_val_spikes)

        s_meta = S.qmodel_metadata(sq)
        s_meta["config"] = sobj["config"]
        s_npz = WEIGHTS_DIR / "snn" / f"{condition}.npz"
        S.save_qmodel_npz(sq, s_npz)
        s_meta_path = WEIGHTS_DIR / "snn" / f"{condition}.json"
        s_encoding = {"mode": "delta", "block": block, "theta": theta,
                      "input_f": S.INPUT_F, "input_scale": S.INPUT_SCALE,
                      "input_bits": 16,
                      "input_quantization": "round(x*128) -> int16 (Lecture 8 feature scale)",
                      "time_steps": D.WINDOW // block,
                      "theta_i": int(round(theta * (2 ** S.INPUT_F) * block)),
                      "channels": "0..5 positive delta spikes per axis, 6..11 negative delta spikes per axis"}
        s_meta_doc = {
            "model": "snn", "condition": condition, "config_name": sobj["config_name"],
            "config": sobj["config"], "seed": sobj["seed"],
            "encoding": s_encoding, "fixed_point": s_meta,
            "quantization_rules": SNN_QUANT_RULES,
            "weights_file": f"ml/weights/snn/{condition}.npz",
            "selected_on": "validation fixed-point macro-F1 (validation.json)",
            "validation_activity": s_val_activity,
        }
        write_sidecar_json(s_meta_path, s_meta_doc)

        s_gold = S.golden_vectors(sq, Xval, yval, wid_val, block, theta,
                                  n_per_class=N_GOLDEN_PER_CLASS, seed=GOLDEN_SEED)
        gidx = s_gold["indices"]
        assert np.array_equal(s_gold["logits"], s_fixed_val_logits[gidx])
        assert np.array_equal(s_gold["spikes"], s_val_spikes[gidx])
        assert np.array_equal(s_gold["pred"], s_gold["logits"].argmax(axis=1).astype(np.int8))
        s_gold_path = WEIGHTS_DIR / "golden" / f"snn_{condition}.npz"
        np.savez_compressed(
            s_gold_path,
            indices=s_gold["indices"], window_id=s_gold["window_id"], y=s_gold["y"],
            input_q=s_gold["input_q"], spikes=s_gold["spikes"],
            logits=s_gold["logits"], pred=s_gold["pred"],
        )

        # single test evaluation (float + fixed + activity)
        t0 = time.perf_counter(); s_test_spikes = S.encode_spikes_fixed(Xtest, block=block, theta=theta); t_enc = time.perf_counter() - t0
        t0 = time.perf_counter(); s_float_test_logits = snn_float_logits(sobj["model"], s_test_spikes); t_float = time.perf_counter() - t0
        s_float_test_met = U.compute_metrics(ytest, s_float_test_logits.argmax(axis=1))
        t0 = time.perf_counter()
        s_fixed_test_logits = S.fixed_forward_logits(sq, s_test_spikes)
        t_fixed = time.perf_counter() - t0
        s_fixed_pred = s_fixed_test_logits.argmax(axis=1)
        s_float_pred = s_float_test_logits.argmax(axis=1)
        s_fixed_test_met = U.compute_metrics(ytest, s_fixed_pred)
        s_agree = float(np.mean(s_float_pred == s_fixed_pred))
        s_test_activity = S.fixed_activity_summary(sq, s_test_spikes)
        s_test_activity["encoder_ops_per_window"] = S.encoding_cost(len(ytest), block)["encoder_ops_per_window"]
        s_test_doc = {
            "model": "snn", "condition": condition, "config_name": sobj["config_name"],
            "config": sobj["config"], "seed": sobj["seed"],
            "encoding": s_encoding,
            "test_split": {"users": D.SPLIT_BY_USER["test"], "n_windows": int(len(ytest)),
                           "includes_idle": True},
            "metrics_float": s_float_test_met, "metrics_fixed": s_fixed_test_met,
            "quantization_gap": {
                "accuracy": float(s_fixed_test_met["accuracy"] - s_float_test_met["accuracy"]),
                "macro_f1": float(s_fixed_test_met["macro_f1"] - s_float_test_met["macro_f1"]),
            },
            "float_fixed_agreement": s_agree,
            "activity_fixed_test": s_test_activity,
            "software_cpu_timing_ms_per_window": {
                "encode_fixed": 1000.0 * t_enc / len(ytest),
                "float": 1000.0 * t_float / len(ytest),
                "fixed": 1000.0 * t_fixed / len(ytest),
                "note": "software CPU reference (NumPy/PyTorch), NOT FPGA timing",
            },
        }
        U.save_json(FINAL_DIR / f"test_snn_{condition}.json", s_test_doc)
        U.save_confusion_figure(s_fixed_test_met["confusion_matrix"], D.LABELS,
                                FINAL_DIR / f"snn_{condition}_confusion.png",
                                f"SNN {condition.upper()} fixed-point (test, n={len(ytest)})")

        manifest["models"][f"snn_{condition}"] = {
            "family": "snn", "condition": condition,
            "config_name": sobj["config_name"], "config": sobj["config"],
            "seed": sobj["seed"], "best_epoch": srun.get("best_epoch"),
            "encoding": s_encoding,
            "weights_file": rel(s_npz), "metadata_file": rel(s_meta_path),
            "golden_file": rel(s_gold_path),
            "golden": {"n_vectors": int(len(s_gold["indices"])), "n_per_class": N_GOLDEN_PER_CLASS,
                       "seed": GOLDEN_SEED,
                       "fields": ["indices", "window_id", "y", "input_q", "spikes", "logits", "pred"],
                       "note": "stratified validation windows; input_q exact int16, spikes exact delta-threshold encoder output"},
            "fixed_point": s_meta,
            "quantization_rules": SNN_QUANT_RULES,
            "complexity": srun["complexity"],
            "validation_metrics_float": {**srun["val_metrics_float"], "n": int(len(yval))},
            "validation_metrics_fixed": {**srun["val_metrics_fixed"], "n": int(len(yval))},
            "validation_float_fixed_agreement": srun["float_fixed_agreement"],
            "validation_activity": s_val_activity,
            "training_source": {"checkpoint": srun["checkpoint"], "checkpoint_sha256": sha256_file(sobj["ckpt_path"]),
                                "train_args": srun.get("train_recipe")},
        }
        final_entries.append({
            "model": "snn", "condition": condition, "config_name": sobj["config_name"],
            "seed": sobj["seed"],
            "val_accuracy_float": srun["val_metrics_float"]["accuracy"],
            "val_macro_f1_float": srun["val_metrics_float"]["macro_f1"],
            "val_accuracy_fixed": srun["val_metrics_fixed"]["accuracy"],
            "val_macro_f1_fixed": srun["val_metrics_fixed"]["macro_f1"],
            "test_accuracy_float": s_float_test_met["accuracy"],
            "test_macro_f1_float": s_float_test_met["macro_f1"],
            "test_accuracy_fixed": s_fixed_test_met["accuracy"],
            "test_macro_f1_fixed": s_fixed_test_met["macro_f1"],
            "quant_gap_acc_test": s_fixed_test_met["accuracy"] - s_float_test_met["accuracy"],
            "quant_gap_f1_test": s_fixed_test_met["macro_f1"] - s_float_test_met["macro_f1"],
            "float_fixed_agreement_test": s_agree,
            "params_deploy": srun["complexity"]["params_deploy"],
            "cost_metric_name": "synaptic_events_per_window",
            "cost_metric_value": s_test_activity["synaptic_events_per_window"],
            "time_steps": D.WINDOW // block,
            "software_fixed_ms_per_window": s_test_doc["software_cpu_timing_ms_per_window"]["fixed"],
        })
        print(f"[freeze] snn_{condition}: test float {s_float_test_met['accuracy']:.4f}/"
              f"{s_float_test_met['macro_f1']:.4f} fixed {s_fixed_test_met['accuracy']:.4f}/"
              f"{s_fixed_test_met['macro_f1']:.4f} agree {s_agree:.4f}")

    # ---------------- manifest file hashes ----------------
    for fam_dir in ("cnn", "snn"):
        for cond in D.CONDITIONS:
            manifest["files"].append(file_record(WEIGHTS_DIR / fam_dir / f"{cond}.npz", f"{fam_dir}_weights"))
            manifest["files"].append(file_record(WEIGHTS_DIR / fam_dir / f"{cond}.json", f"{fam_dir}_metadata"))
            manifest["files"].append(file_record(WEIGHTS_DIR / "golden" / f"{fam_dir}_{cond}.npz", "golden_vectors"))
    manifest_path = WEIGHTS_DIR / "manifest.json"
    U.save_json(manifest_path, manifest)

    # ---------------- deployment filter decision (validation only) ----------------
    by_key = {(e["model"], e["condition"]): e for e in final_entries}
    filter_evidence = {}
    for cond in ("fir", "iir"):
        c = by_key[("cnn", cond)]
        s = by_key[("snn", cond)]
        filter_evidence[cond] = {
            "cnn_val_accuracy_fixed": c["val_accuracy_fixed"],
            "cnn_val_macro_f1_fixed": c["val_macro_f1_fixed"],
            "snn_val_accuracy_fixed": s["val_accuracy_fixed"],
            "snn_val_macro_f1_fixed": s["val_macro_f1_fixed"],
            "mean_val_accuracy_fixed": 0.5 * (c["val_accuracy_fixed"] + s["val_accuracy_fixed"]),
            "mean_val_macro_f1_fixed": 0.5 * (c["val_macro_f1_fixed"] + s["val_macro_f1_fixed"]),
        }
    cost = D.read_json(D.ROOT / "ml" / "results" / "filters" / "cost.json")
    for cond in ("fir", "iir"):
        if cond == "fir":
            filter_evidence[cond]["group_delay_ms"] = cost["fir"]["group_delay_ms"]
            filter_evidence[cond]["multiplies_per_second_6ch"] = cost["fir"]["multiplies_per_second_6ch_at_104hz"]
        else:
            filter_evidence[cond]["group_delay_ms_range"] = cost["iir"]["group_delay_ms_range"]
            filter_evidence[cond]["multiplies_per_second_6ch"] = cost["iir"]["multiplies_per_second_6ch_at_104hz"]

    def filter_rank_key(cond):
        e = filter_evidence[cond]
        return (e["mean_val_macro_f1_fixed"], e["mean_val_accuracy_fixed"],
                1 if cond == "iir" else 0)  # tie-break: IIR lower delay / 2.8x fewer multiplies

    ranked = sorted(("fir", "iir"), key=filter_rank_key, reverse=True)
    selected_filter = ranked[0]
    tie = (abs(filter_evidence["fir"]["mean_val_macro_f1_fixed"]
               - filter_evidence["iir"]["mean_val_macro_f1_fixed"]) < 1e-12
           and abs(filter_evidence["fir"]["mean_val_accuracy_fixed"]
                   - filter_evidence["iir"]["mean_val_accuracy_fixed"]) < 1e-12)
    filter_decision = {
        "selected_filter": selected_filter,
        "ranking": ranked,
        "rule": ("docs/03 section 9: recognition quality on the validation split "
                 "(accuracy and macro-F1 of the fixed-point CNN and SNN) is primary; "
                 "mean validation macro-F1, then mean validation accuracy; delay and cost "
                 "are tie-breakers (IIR has 26-46 ms delay and 2.8x fewer multiplies)"),
        "tie_break_applied": bool(tie),
        "validation_evidence": filter_evidence,
        "raw_reference_validation": {
            "cnn_val_accuracy_fixed": by_key[("cnn", "raw")]["val_accuracy_fixed"],
            "cnn_val_macro_f1_fixed": by_key[("cnn", "raw")]["val_macro_f1_fixed"],
            "snn_val_accuracy_fixed": by_key[("snn", "raw")]["val_accuracy_fixed"],
            "snn_val_macro_f1_fixed": by_key[("snn", "raw")]["val_macro_f1_fixed"],
        },
        "test_not_used_for_selection": True,
    }
    U.save_json(FINAL_DIR / "filter_selection.json", filter_decision)

    # ---------------- summary JSON / CSV ----------------
    summary = {
        "phase_step": "1.8",
        "protocol_version": D.PROTOCOL_VERSION,
        "test_split": {"users": D.SPLIT_BY_USER["test"], "n_windows": int(len(ytest)),
                       "note": "evaluated once after validation-only freeze"},
        "entries": final_entries,
        "filter_selection": filter_decision,
        "manifest": rel(manifest_path),
    }
    U.save_json(FINAL_DIR / "summary.json", summary)
    csv_fields = ["model", "condition", "config_name", "seed",
                  "val_accuracy_float", "val_macro_f1_float", "val_accuracy_fixed", "val_macro_f1_fixed",
                  "test_accuracy_float", "test_macro_f1_float", "test_accuracy_fixed", "test_macro_f1_fixed",
                  "quant_gap_acc_test", "quant_gap_f1_test", "float_fixed_agreement_test",
                  "params_deploy", "cost_metric_name", "cost_metric_value", "time_steps",
                  "software_fixed_ms_per_window"]
    with open(FINAL_DIR / "summary.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=csv_fields)
        w.writeheader()
        for e in final_entries:
            w.writerow({k: e[k] for k in csv_fields})

    print(f"[freeze] wrote {manifest_path}")
    print(f"[freeze] selected deployment filter (validation only): {selected_filter}")
    print(f"[freeze] final results in {FINAL_DIR}")


if __name__ == "__main__":
    main()
