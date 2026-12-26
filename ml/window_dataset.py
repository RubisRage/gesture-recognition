#!/usr/bin/env python3
"""Condition-specific window tensors from the frozen protocol v1.1 (Phase 1).

Reuses the frozen protocol implementation in ml/data.py: for each recording
referenced by ml/results/data/windows.csv the raw counts are loaded, the
condition filter is applied (raw/FIR/IIR, fixed-point model matching the PL),
the signal is normalized with the frozen train-only per-condition statistics
and the saved window starts are extracted.  No statistics, segmentation or
labels are recomputed here.
"""
from __future__ import annotations

from collections import OrderedDict

import numpy as np
import pandas as pd

import data as D

MODELS_RESULTS_DIR = D.ROOT / "ml" / "results" / "models"
WINDOWS_CSV = D.RESULTS_DIR / "windows.csv"
LABELS = list(D.LABELS)


def load_norm_stats() -> dict:
    doc = D.read_json(D.NORM_PATH)
    return doc


def condition_norm_stats(condition: str) -> dict:
    if condition not in D.CONDITIONS:
        raise ValueError(f"unknown condition {condition!r}; expected one of {D.CONDITIONS}")
    return load_norm_stats()["conditions"][condition]


def build_dataset(condition: str, verbose: bool = False, splits=None) -> dict:
    """Return all protocol windows (9672 in v1.1) of one condition in windows.csv order.

    Keys: X (N, 150, 6) float32, y (N,) int64, split (N,) str, label (N,) str,
    recording_id (N,) str, window_id (N,) str, condition.
    """
    if condition not in D.CONDITIONS:
        raise ValueError(f"unknown condition {condition!r}; expected one of {D.CONDITIONS}")
    stats = condition_norm_stats(condition)
    df = pd.read_csv(WINDOWS_CSV)
    if splits is not None:
        splits = set(splits)
        df = df[df["split"].isin(splits)].reset_index(drop=True)
    n = len(df)
    X = np.empty((n, D.WINDOW, D.N_CH), dtype=np.float32)

    # group row positions by recording while preserving windows.csv order
    groups: "OrderedDict[str, list[int]]" = OrderedDict()
    for pos, rec_id in enumerate(df["recording_id"].to_numpy()):
        groups.setdefault(str(rec_id), []).append(pos)

    for k, (rec_id, positions) in enumerate(groups.items()):
        path = D.recording_path(rec_id)
        counts = D.load_counts(path)
        signal = D.normalize(D.apply_condition(counts, condition), stats)
        starts = df.iloc[positions]["start"].to_numpy(dtype=np.int64)
        wins = D.extract_windows(signal, starts)
        X[positions] = wins.astype(np.float32)
        if verbose and (k + 1) % 200 == 0:
            print(f"  [{condition}] {k + 1}/{len(groups)} recordings")

    return {
        "X": X,
        "y": df["label_index"].to_numpy(dtype=np.int64),
        "split": df["split"].to_numpy(dtype=object),
        "label": df["label"].to_numpy(dtype=object),
        "recording_id": df["recording_id"].to_numpy(dtype=object),
        "window_id": df["window_id"].to_numpy(dtype=object),
        "condition": condition,
        "norm_stats": stats,
    }


def split_indices(data: dict, split: str) -> np.ndarray:
    return np.flatnonzero(data["split"] == split)


def subset(data: dict, split: str) -> dict:
    idx = split_indices(data, split)
    out = {k: (v[idx] if isinstance(v, np.ndarray) and v.shape[:1] == (len(data["split"]),) else v)
           for k, v in data.items()}
    return out


def augment_rotation(windows: np.ndarray, seed: int) -> np.ndarray:
    """Fresh independent SO(3) rotation per window (training only)."""
    rng = np.random.default_rng(seed)
    return D.rotate_windows(np.asarray(windows, dtype=np.float64), rng).astype(np.float32)
