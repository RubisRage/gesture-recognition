"""Host-side reference preprocessing and golden-vector helpers (Phase 3).

These functions mirror the frozen Phase 1/2 preprocessing and feed the
vitis/firmware/gesture_math.c implementation.  They use only numpy and the frozen
JSON/NPZ assets under ml/ so tests run without torch.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
NORM_PATH = ROOT / "ml" / "norm_stats.json"
GOLDEN_DIR = ROOT / "ml" / "weights" / "golden"
CONDITIONS = ("raw", "fir", "iir")
CHANNEL_NAMES = ("gx", "gy", "gz", "ax", "ay", "az")


def load_norm_stats(path: Path | None = None) -> dict:
    doc = json.loads((Path(path) if path else NORM_PATH).read_text())
    return doc["conditions"]


def preprocess_window(win_tm: np.ndarray, condition: int | str,
                      input_f: int) -> np.ndarray:
    """Fixed-point preprocess one time-major int16 window (150, 6).

    Returns channel-major int16 q of shape (6, 150), identical to
    ml/data.py::to_physical + normalize and ml/cnn.py::quantize_input.
    """
    stats = load_norm_stats()
    if isinstance(condition, str):
        cond_name = condition
    else:
        cond_name = CONDITIONS[int(condition)]
    win = np.asarray(win_tm, dtype=np.int16)
    if win.shape != (150, 6):
        raise ValueError(f"window shape {win.shape} != (150, 6)")
    phys = np.empty(win.shape, dtype=np.float64)
    phys[:, :3] = win[:, :3].astype(np.float64) * 0.0175
    phys[:, 3:] = win[:, 3:].astype(np.float64) / 8192.0
    mean = np.asarray(stats[cond_name]["mean"], dtype=np.float64)
    std = np.asarray(stats[cond_name]["std"], dtype=np.float64)
    norm = (phys - mean) / std
    scaled = norm * float(1 << int(input_f))
    q = np.rint(scaled)
    q = np.clip(q, -32768.0, 32767.0)
    return q.astype(np.int16).T.copy()


def encode_spikes_fixed(q_cm: np.ndarray, input_f: int = 7, block: int = 3,
                        theta: float = 0.05) -> tuple[np.ndarray, int]:
    """Bit-exact SNN spike encoder matching hardware/HLS.

    q_cm is channel-major int16 (6, 150) or a flat 900 vector.  Returns
    (masks uint16[50], total_input_spikes) where mask bit c (0..5) is a
    positive spike on axis c and bit c+6 a negative spike.
    """
    q = np.asarray(q_cm, dtype=np.int64).reshape(6, 150).T  # time-major
    n_steps = 150 // block
    S = q[:n_steps * block].reshape(n_steps, block, 6).sum(axis=1)
    d = np.empty_like(S)
    d[0] = S[0]
    d[1:] = S[1:] - S[:-1]
    theta_i = int(round(theta * (1 << int(input_f)) * block))
    masks = np.zeros(n_steps, dtype=np.uint16)
    total = 0
    for t in range(n_steps):
        m = 0
        for c in range(6):
            if d[t, c] > theta_i:
                m |= 1 << c
                total += 1
            if d[t, c] < -theta_i:
                m |= 1 << (c + 6)
                total += 1
        masks[t] = m
    return masks, total


def load_golden_npz(model: str, filt: str):
    return np.load(GOLDEN_DIR / f"{model}_{filt}.npz")


def golden_q_cm(model: str, filt: str, idx: int = 0) -> np.ndarray:
    """Frozen golden input_q vector as channel-major int16 (6, 150)."""
    z = load_golden_npz(model, filt)
    return np.asarray(z["input_q"][idx], dtype=np.int16).T.copy()


def golden_expected(model: str, filt: str, idx: int = 0) -> dict:
    z = load_golden_npz(model, filt)
    out = {
        "input_q_tm": np.asarray(z["input_q"][idx], dtype=np.int16),
        "logits": [int(x) for x in z["logits"][idx]],
        "pred": int(z["pred"][idx]),
    }
    if model == "snn":
        spikes = np.asarray(z["spikes"][idx], dtype=np.uint8)  # (50, 12)
        masks = np.zeros(50, dtype=np.uint16)
        for t in range(50):
            m = 0
            for c in range(12):
                if spikes[t, c]:
                    m |= 1 << c
            masks[t] = m
        out["spikes"] = spikes
        out["enc"] = masks
    return out
