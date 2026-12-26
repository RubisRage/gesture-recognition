#!/usr/bin/env python3
"""DS-CNN (Lecture 7 / teacher adapted 1D) training and validation.

Trains the single 1D depthwise-separable CNN config ``ds_cnn`` (widths
64/64/32, global max over five temporal bins, teacher-style LR 1e-2) per input
condition (raw/FIR/IIR) using only the protocol-v1.1 train split for fitting
and the validation split for model selection.  The test split is never
loaded here.  After float training every candidate is quantized with the
simple class-style fixed-point format (BN folded, Q8.8 weights/biases/acts,
Q12.12 24-bit accumulators; no calibration set) and evaluated on validation
(float vs fixed).

Usage examples:
    .venv/bin/python ml/train_cnn.py --condition raw
    .venv/bin/python ml/train_cnn.py --all --seeds 0 1 2
"""
from __future__ import annotations

import argparse
import copy
import json
import time
from pathlib import Path

import numpy as np
import torch
import torch.nn.functional as F

import cnn as C
import data as D
import model_utils as U
import window_dataset as W

RESULTS_DIR = W.MODELS_RESULTS_DIR / "cnn"


def class_weights(y: np.ndarray) -> torch.Tensor:
    k = len(D.LABELS)
    counts = np.bincount(y, minlength=k).astype(np.float64)
    w = len(y) / (k * np.maximum(counts, 1.0))
    return torch.tensor(w, dtype=torch.float32)


def evaluate_model(model, X_np, y_np, batch: int = 256):
    model.eval()
    preds = []
    losses = []
    with torch.no_grad():
        for i in range(0, len(X_np), batch):
            xb = torch.from_numpy(X_np[i:i + batch].transpose(0, 2, 1))
            yb = torch.from_numpy(y_np[i:i + batch])
            logits = model(xb)
            preds.append(logits.argmax(dim=1).cpu().numpy())
            losses.append(F.cross_entropy(logits, yb, reduction="sum").item())
    yp = np.concatenate(preds)
    met = U.compute_metrics(y_np, yp)
    met["loss"] = float(sum(losses) / len(y_np))
    return met, yp


def train_one(config_name: str, config: dict, Xtr: np.ndarray, ytr: np.ndarray,
              Xval: np.ndarray, yval: np.ndarray, seed: int, args) -> dict:
    U.set_seed(seed)
    model = C.build_model(config_name, config)
    opt = torch.optim.AdamW(model.parameters(), lr=args.lr, weight_decay=args.weight_decay)
    sched = torch.optim.lr_scheduler.CosineAnnealingLR(opt, T_max=args.epochs, eta_min=args.lr * 0.02)
    w_ce = class_weights(ytr)
    best = {"key": (-1e9, -1e9, -1e9), "state": None, "epoch": -1, "metrics": None}
    history = []
    stale = 0
    rng_master = np.random.default_rng(seed)
    t0 = time.time()
    n = len(Xtr)
    for epoch in range(1, args.epochs + 1):
        # fresh independent SO(3) rotation per training window, every epoch
        if args.augment and args.augment_prob > 0:
            Xaug = Xtr.copy()
            n_aug = int(round(args.augment_prob * n))
            if n_aug > 0:
                aug_idx = np.sort(rng_master.choice(n, size=n_aug, replace=False))
                Xaug[aug_idx] = W.augment_rotation(
                    Xtr[aug_idx], seed * 100000 + epoch)
        else:
            Xaug = Xtr
        perm = rng_master.permutation(n)
        model.train()
        total_loss = 0.0
        for i in range(0, n, args.batch):
            idx = perm[i:i + args.batch]
            xb = torch.from_numpy(Xaug[idx].transpose(0, 2, 1))
            yb = torch.from_numpy(ytr[idx])
            opt.zero_grad(set_to_none=True)
            logits = model(xb)
            loss = F.cross_entropy(logits, yb, weight=w_ce)
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), args.grad_clip)
            opt.step()
            total_loss += loss.item() * len(idx)
        sched.step()
        met, _ = evaluate_model(model, Xval, yval)
        rec = {"epoch": epoch, "train_loss": total_loss / n, "val_loss": met["loss"],
               "val_accuracy": met["accuracy"], "val_macro_f1": met["macro_f1"],
               "lr": sched.get_last_lr()[0]}
        history.append(rec)
        key = (met["macro_f1"], met["accuracy"], -met["loss"])
        if key > best["key"]:
            best = {"key": key, "state": copy.deepcopy(model.state_dict()),
                    "epoch": epoch, "metrics": met}
            stale = 0
        else:
            stale += 1
        if args.verbose and (epoch == 1 or epoch % 5 == 0 or epoch == args.epochs):
            print(f"    ep {epoch:02d} loss {rec['train_loss']:.4f} "
                  f"val_acc {met['accuracy']:.4f} val_f1 {met['macro_f1']:.4f}")
        if args.patience and stale >= args.patience:
            break
    model.load_state_dict(best["state"])
    train_time = time.time() - t0
    val_metrics, val_pred = evaluate_model(model, Xval, yval)
    return {
        "model": model,
        "config_name": config_name,
        "config": config,
        "seed": int(seed),
        "best_epoch": int(best["epoch"]),
        "epochs_run": len(history),
        "train_time_s": float(train_time),
        "history": history,
        "val_metrics": val_metrics,
        "val_pred": val_pred,
        "complexity": C.complexity(config),
        "n_params_train": int(sum(p.numel() for p in model.parameters())),
    }


def run_condition(condition: str, config_names, seeds, args) -> dict:
    out_dir = RESULTS_DIR / condition
    out_dir.mkdir(parents=True, exist_ok=True)
    print(f"[cnn:{condition}] building train/val windows (test not loaded)")
    data = W.build_dataset(condition, splits=("train", "val"))
    idx_tr = W.split_indices(data, "train")
    idx_val = W.split_indices(data, "val")
    Xtr = data["X"][idx_tr]
    ytr = data["y"][idx_tr]
    Xval = data["X"][idx_val]
    yval = data["y"][idx_val]
    runs = []
    for config_name in config_names:
        config = C.CANDIDATES[config_name]
        for seed in seeds:
            print(f"[cnn:{condition}] {config_name} seed={seed}")
            res = train_one(config_name, config, Xtr, ytr, Xval, yval, seed, args)
            model = res.pop("model")
            val_pred = res.pop("val_pred")
            # save checkpoint
            ckpt = out_dir / f"{config_name}_s{seed}.pt"
            torch.save(model.state_dict(), ckpt)
            # class-style fixed-point export: fold BN + Q8.8 / Q12.12
            blocks_f = C.folded_weights(model)
            float_pred_val = C.float_predict(blocks_f, Xval)
            qmodel = C.quantize_model(model)
            q_in_val = C.quantize_input(Xval, qmodel["input_f"])
            fixed_logits_val = C.fixed_forward_logits(qmodel, q_in_val)
            fixed_pred_val = fixed_logits_val.argmax(axis=1)
            fixed_metrics = U.compute_metrics(yval, fixed_pred_val)
            fixed_metrics["loss"] = None
            # save quantized candidate bundle (not final freeze)
            npz = out_dir / f"{config_name}_s{seed}_fixed.npz"
            js = out_dir / f"{config_name}_s{seed}_fixed.json"
            C.save_qmodel_npz(qmodel, npz)
            meta = {
                "model": "cnn", "condition": condition, "config_name": config_name,
                "config": config, "seed": int(seed),
                "architecture": C.qmodel_metadata(qmodel),
                "folded_float": {"weights": "derived from checkpoint"},
                "note": "candidate PTQ bundle (final freeze in ml/weights/)",
            }
            U.save_json(js, meta)
            rec = {
                "config_name": config_name, "seed": int(seed),
                "val_metrics_float": res["val_metrics"],
                "val_metrics_fixed": fixed_metrics,
                "float_fixed_agreement": float(np.mean(float_pred_val == fixed_pred_val)),
                "best_epoch": res["best_epoch"], "epochs_run": res["epochs_run"],
                "train_time_s": res["train_time_s"], "complexity": res["complexity"],
                "n_params_train": res["n_params_train"],
                "checkpoint": str(ckpt.relative_to(D.ROOT)),
                "fixed_bundle": str(npz.relative_to(D.ROOT)),
                "fixed_meta": str(js.relative_to(D.ROOT)),
                "val_float_pred": val_pred.tolist(),
                "val_fixed_pred": fixed_pred_val.tolist(),
                "val_y": yval.tolist(),
            }
            U.save_json(out_dir / f"{config_name}_s{seed}_metrics.json", rec)
            # concise run record for search table
            short = {k: v for k, v in rec.items() if not k.endswith("_pred") and k != "val_y"}
            runs.append(short)
            print(f"[cnn:{condition}] {config_name} s{seed}: "
                  f"float acc {res['val_metrics']['accuracy']:.4f} f1 {res['val_metrics']['macro_f1']:.4f} | "
                  f"fixed acc {fixed_metrics['accuracy']:.4f} f1 {fixed_metrics['macro_f1']:.4f} "
                  f"agree {rec['float_fixed_agreement']:.4f} (ep {res['best_epoch']}, "
                  f"{res['train_time_s']:.1f}s)")
    # select by fixed-point validation macro-F1, then float, then lower complexity
    runs_sorted = sorted(runs, key=lambda r: (
        r["val_metrics_fixed"]["macro_f1"], r["val_metrics_fixed"]["accuracy"],
        r["val_metrics_float"]["macro_f1"],
        -r["complexity"]["macs_per_window"]), reverse=True)
    summary = {
        "condition": condition,
        "train_args": {k: v for k, v in vars(args).items()},
        "selection": "fixed-point validation macro-F1, accuracy, float macro-F1, lower MACs",
        "runs": runs,
        "selected": runs_sorted[0] if runs_sorted else None,
    }
    U.save_json(out_dir / "search.json", summary)
    return summary


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--condition", choices=D.CONDITIONS)
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--configs", nargs="+", default=["ds_cnn"])
    ap.add_argument("--seeds", nargs="+", type=int, default=[0, 1, 2])
    ap.add_argument("--epochs", type=int, default=80)
    ap.add_argument("--batch", type=int, default=64)
    ap.add_argument("--lr", type=float, default=1e-2)
    ap.add_argument("--weight-decay", type=float, default=0.01)
    ap.add_argument("--grad-clip", type=float, default=5.0)
    ap.add_argument("--patience", type=int, default=15)
    ap.add_argument("--augment", action=argparse.BooleanOptionalAction, default=True)
    ap.add_argument("--augment-prob", type=float, default=0.5)
    ap.add_argument("--verbose", action="store_true")
    args = ap.parse_args()
    conds = list(D.CONDITIONS) if args.all else [args.condition]
    if conds == [None]:
        ap.error("--condition or --all required")
    for c in conds:
        run_condition(c, args.configs, args.seeds, args)


if __name__ == "__main__":
    main()
