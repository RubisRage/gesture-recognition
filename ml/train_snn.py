#!/usr/bin/env python3
"""Train and validate the fixed three-layer LIF SNN baseline (substeps 1.6-1.7).

One fixed configuration is used for all three input conditions (raw/FIR/IIR):
    snn_64: 12 -> 64 -> 64 -> 5 fully connected LIF layers
    delta-threshold encoder, block=3 (T=50), theta=0.05
    beta=0.90, hidden threshold=0.30, subtract reset
    spiking spike-count readout, readout threshold=1.0
Training is direct BPTT with the snnTorch atan surrogate on the train split;
the validation split selects the best checkpoint and reports fixed-point
metrics.  The test split is never loaded here.  Deployment quantization
follows Lecture 8 / SNN_guest_lecture: int16 weights/biases at scale 128,
int32 accumulators, >>7 LIF update, hidden threshold_q=38, readout 128.
"""
from __future__ import annotations

import argparse
import copy
import time

import numpy as np
import torch
import torch.nn.functional as F

import data as D
import model_utils as U
import snn as S
import window_dataset as W

RESULTS_DIR = W.MODELS_RESULTS_DIR / "snn"
CONFIG_NAME = S.CONFIG_NAME
BLOCK = S.DEFAULT_BLOCK
THETA = S.DEFAULT_THETA
EPOCHS = 150
PATIENCE = 40
BATCH = 64
LR = 3e-3
WEIGHT_DECAY = 0.01
GRAD_CLIP = 5.0
AUGMENT_PROB = 0.5

RECIPE = {
    "optimizer": "AdamW", "epochs": EPOCHS, "patience": PATIENCE,
    "batch": BATCH, "lr": LR, "weight_decay": WEIGHT_DECAY,
    "class_weight": "weighted", "grad_clip": GRAD_CLIP,
    "augment": True, "augment_prob": AUGMENT_PROB,
    "encoder": "delta", "block": BLOCK, "theta": THETA,
    "selection_metric": "validation macro-F1",
    "quantization": "lecture8_scale128_int16_int32_shift7",
}


def class_weights(y: np.ndarray) -> torch.Tensor:
    k = len(D.LABELS)
    counts = np.bincount(y, minlength=k).astype(np.float64)
    w = len(y) / (k * np.maximum(counts, 1.0))
    return torch.tensor(w, dtype=torch.float32)


def _batch_spikes(spikes_np: np.ndarray, idx=None) -> torch.Tensor:
    a = spikes_np if idx is None else spikes_np[idx]
    return torch.from_numpy(np.asarray(a, dtype=np.float32))


def evaluate_float(model, spikes, y, batch: int = 256):
    model.eval()
    preds, logits_all = [], []
    with torch.no_grad():
        for i in range(0, len(spikes), batch):
            xb = _batch_spikes(spikes, slice(i, i + batch))
            out = model(xb)
            logits_all.append(out.cpu().numpy())
            preds.append(out.argmax(dim=1).cpu().numpy())
    yp = np.concatenate(preds)
    met = U.compute_metrics(y, yp)
    return met, yp, np.concatenate(logits_all)


def train_one(Xtr: np.ndarray, ytr: np.ndarray, Xval: np.ndarray,
              yval: np.ndarray, seed: int, verbose: bool = False) -> dict:
    U.set_seed(seed)
    config = S.CONFIGS[CONFIG_NAME]
    model = S.build_model(CONFIG_NAME, config)
    opt = torch.optim.AdamW(model.parameters(), lr=LR, weight_decay=WEIGHT_DECAY)
    sched = torch.optim.lr_scheduler.CosineAnnealingLR(opt, T_max=EPOCHS, eta_min=LR * 0.02)
    w_ce = class_weights(ytr)
    val_spikes = S.encode_spikes_fixed(Xval, block=BLOCK, theta=THETA)
    best = {"key": (-1e9, -1e9, -1e9), "state": None, "epoch": -1}
    stale = 0
    rng = np.random.default_rng(seed)
    n = len(Xtr)
    epochs_run = 0
    t0 = time.time()
    for epoch in range(1, EPOCHS + 1):
        epochs_run = epoch
        # rotation augmentation (training only), then exact fixed-point encoding
        Xaug = Xtr.copy()
        n_aug = int(round(AUGMENT_PROB * n))
        if n_aug > 0:
            aug_idx = np.sort(rng.choice(n, size=n_aug, replace=False))
            Xaug[aug_idx] = W.augment_rotation(Xtr[aug_idx], seed * 100000 + epoch)
        train_spikes = S.encode_spikes_fixed(Xaug, block=BLOCK, theta=THETA)
        perm = rng.permutation(n)
        model.train()
        total_loss = 0.0
        for i in range(0, n, BATCH):
            idx = perm[i:i + BATCH]
            xb = _batch_spikes(train_spikes, idx)
            yb = torch.from_numpy(ytr[idx])
            opt.zero_grad(set_to_none=True)
            logits = model(xb)
            loss = F.cross_entropy(logits, yb, weight=w_ce)
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), GRAD_CLIP)
            opt.step()
            total_loss += loss.item() * len(idx)
        sched.step()
        met, yp, logits = evaluate_float(model, val_spikes, yval)
        loss_val = float(F.cross_entropy(torch.from_numpy(logits), torch.from_numpy(yval),
                                         weight=w_ce).item())
        key = (met["macro_f1"], met["accuracy"], -loss_val)
        if key > best["key"]:
            best = {"key": key, "state": copy.deepcopy(model.state_dict()),
                    "epoch": epoch, "metrics": met}
            stale = 0
        else:
            stale += 1
        if verbose and (epoch == 1 or epoch % 5 == 0 or epoch == EPOCHS):
            print(f"    ep {epoch:02d} loss {total_loss / n:.4f} "
                  f"val_acc {met['accuracy']:.4f} val_f1 {met['macro_f1']:.4f}")
        if stale >= PATIENCE:
            break
    model.load_state_dict(best["state"])
    train_time = time.time() - t0
    val_metrics, val_pred, _ = evaluate_float(model, val_spikes, yval)
    qmodel = S.calibrate_quant(model, config)
    fixed_logits = S.fixed_forward_logits(qmodel, val_spikes)
    fixed_pred = fixed_logits.argmax(axis=1)
    fixed_metrics = U.compute_metrics(yval, fixed_pred)
    activity = S.fixed_activity_summary(qmodel, val_spikes)
    return {
        "model": model, "config_name": CONFIG_NAME, "config": config, "seed": int(seed),
        "block": int(BLOCK), "theta": float(THETA), "encoding_mode": "delta",
        "best_epoch": int(best["epoch"]), "epochs_run": int(epochs_run),
        "train_time_s": float(train_time),
        "val_metrics_float": val_metrics, "val_metrics_fixed": fixed_metrics,
        "val_pred_float": val_pred, "val_pred_fixed": fixed_pred,
        "val_spikes": val_spikes, "qmodel": qmodel, "activity": activity,
        "float_fixed_agreement": float(np.mean(val_pred == fixed_pred)),
        "complexity": S.complexity(config),
        "n_params": int(sum(p.numel() for p in model.parameters())),
    }


def _cost_fields(config: dict, activity: dict) -> dict:
    h1, h2 = config["hidden"]
    t = D.WINDOW // BLOCK
    dense_macs = t * (2 * D.N_CH * h1 + h1 * h2 + h2 * len(D.LABELS))
    neuron_updates = t * (h1 + h2 + len(D.LABELS))
    encoder_ops = S.encoding_cost(0, BLOCK)["encoder_ops_per_window"]
    return {
        "time_steps": int(t),
        "dense_macs_per_window": int(dense_macs),
        "neuron_updates_per_window": int(neuron_updates),
        "synaptic_events_per_window": float(activity["synaptic_events_per_window"]),
        "encoder_ops_per_window": int(encoder_ops),
        "total_ops_per_window_dense": int(encoder_ops + dense_macs + neuron_updates),
        "total_ops_per_window_event": int(encoder_ops + activity["synaptic_events_per_window"] + neuron_updates),
    }


def run_condition(condition: str, seed: int, verbose: bool = False) -> dict:
    out_dir = RESULTS_DIR / condition
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.iterdir():
        if old.is_file():
            old.unlink()
    print(f"[snn:{condition}] building train/val windows (test not loaded)")
    data = W.build_dataset(condition, splits=("train", "val"))
    idx_tr = W.split_indices(data, "train")
    idx_val = W.split_indices(data, "val")
    Xtr, ytr = data["X"][idx_tr], data["y"][idx_tr]
    Xval, yval = data["X"][idx_val], data["y"][idx_val]
    print(f"[snn:{condition}] {CONFIG_NAME} seed {seed}")
    res = train_one(Xtr, ytr, Xval, yval, seed, verbose=verbose)

    ckpt = out_dir / "model.pt"
    torch.save(res["model"].state_dict(), ckpt)
    npz = out_dir / "fixed.npz"
    meta_path = out_dir / "fixed.json"
    S.save_qmodel_npz(res["qmodel"], npz)
    encoding = {
        "mode": "delta", "block": BLOCK, "theta": THETA, "input_f": S.INPUT_F,
        "input_scale": S.INPUT_SCALE, "input_bits": 16,
        "input_quantization": "round(x*128) -> int16 (Lecture 8 feature scale)",
        "time_steps": D.WINDOW // BLOCK,
        "theta_i": int(round(THETA * (2 ** S.INPUT_F) * BLOCK)),
        "channels": "0..5 positive delta spikes per axis, 6..11 negative delta spikes per axis",
    }
    U.save_json(meta_path, {
        "model": "snn", "condition": condition, "config_name": CONFIG_NAME,
        "config": res["config"], "seed": int(seed), "encoding": encoding,
        "qmodel": S.qmodel_metadata(res["qmodel"]),
        "note": "single-baseline class-PTQ bundle (final freeze in ml/weights/)",
    })
    cost = _cost_fields(res["config"], res["activity"])
    record = {
        "model": "snn", "condition": condition,
        "config_name": CONFIG_NAME, "config": res["config"], "seed": int(seed),
        "block": int(BLOCK), "theta": float(THETA), "encoding_mode": "delta",
        "encoding": encoding, "train_recipe": RECIPE,
        "best_epoch": res["best_epoch"], "epochs_run": res["epochs_run"],
        "train_time_s": res["train_time_s"],
        "checkpoint": str(ckpt.relative_to(D.ROOT)),
        "fixed_bundle": str(npz.relative_to(D.ROOT)),
        "fixed_meta": str(meta_path.relative_to(D.ROOT)),
        "val_metrics_float": res["val_metrics_float"],
        "val_metrics_fixed": res["val_metrics_fixed"],
        "float_fixed_agreement": res["float_fixed_agreement"],
        "complexity": res["complexity"], "n_params": res["n_params"],
        "activity": res["activity"], **cost,
    }
    U.save_json(out_dir / "validation.json", record)
    print(f"[snn:{condition}] float acc {res['val_metrics_float']['accuracy']:.4f} "
          f"f1 {res['val_metrics_float']['macro_f1']:.4f} | "
          f"fixed acc {res['val_metrics_fixed']['accuracy']:.4f} "
          f"f1 {res['val_metrics_fixed']['macro_f1']:.4f} "
          f"agree {res['float_fixed_agreement']:.4f} "
          f"(best ep {res['best_epoch']}, {res['train_time_s']:.1f}s)")
    return record


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--condition", choices=D.CONDITIONS)
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--verbose", action="store_true")
    args = ap.parse_args()
    conds = list(D.CONDITIONS) if args.all else [args.condition]
    if conds == [None]:
        ap.error("--condition or --all required")
    for c in conds:
        run_condition(c, args.seed, verbose=args.verbose)


if __name__ == "__main__":
    main()
