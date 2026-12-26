#!/usr/bin/env python3
"""Dataset protocol for Phase 1 (substep 1.2; extended to protocol v1.1).

Protocol v1.1 adds the own recorded sessions under dataset/dataset_recorded/
whose recording_log session role is ``train_pool`` (session_ruben,
session_aitor) to the training split only.  The converted users and the
held-out validation (chris) and test (igor) splits are unchanged.  Recorded
sessions marked ``own_test`` are never included in training, validation or
test here.

Single source of truth for the experimental protocol documented in
docs/02-dataset-and-protocol.md:

  - canonical channel order and physical units
  - user-wise / recording-level split (train john+blanka+recorded train_pool,
    val chris, test igor)
  - idle label-quality rule (idle clips that contain motion are excluded)
  - gesture active-interval detection (quiet tails are ignored)
  - window placement (WINDOW, HOP) and extraction with mirror padding
  - train-only, per-condition normalization statistics
  - random rotation augmentation (training only)

Conventions
-----------
* Canonical channel order: ``gx, gy, gz, ax, ay, az`` (same as the CSV
  columns ``gx..az`` and the order used everywhere downstream: ML, HLS, FW).
* Raw counts -> physical units: gyro [dps] = counts * 0.0175,
  accel [g] = counts / 8192.  Signals passed around are float64 arrays of
  shape (N, 6) in physical units unless a name says ``counts``.
* Recording id: ``session_<user>/<label>/<stem>`` (same as the ``output``
  column of the substep 1.1 audit outputs in ml/results/dataset/).
* Nominal sample rate 104 Hz (dt = 1/104 s = 9.615 ms), matching the ODR
  used by the board and the synthetic timestamps of the dataset.

Protocol summary (chosen in 1.2, see docs/02 for the statistics and reasons)
----------------------------------------------------------------------------
* Idle label-quality rule: an idle recording is kept iff the fraction of
  samples with |gyro| > ACTIVE_GYRO_DPS (15 dps) is <= IDLE_MAX_ACTIVE_FRAC
  (5 %).  Other idle recordings contain deliberate/visible hand motion and
  are excluded from all splits (they are not a valid idle example).
* Gesture active interval: first and last sample whose 5-sample moving
  average |gyro| exceeds ACTIVE_GYRO_DPS.  Quiet tails outside this interval
  are ignored: they produce neither gesture windows nor idle windows.
* Windows: WINDOW = 150 samples = 1.44 s at 104 Hz, HOP = 25 samples =
  0.24 s.  Gesture recording with active span >= WINDOW: windows start at
  active_start, active_start + HOP, ... covering the whole span up to
  active_end (last window end-aligned); the window count is
  ceil((span - WINDOW) / HOP) + 1.  Gesture recording with active span <
  WINDOW: one window centred on the active interval (clamped inside the clip
  when the clip is long enough).  Idle recording: windows tile the whole clip
  with the same WINDOW/HOP, last window end-aligned.  When a recording is
  shorter than WINDOW the window extends beyond the recording and the
  out-of-range samples are mirror-reflected (see extract_window).
* Normalization: per-channel mean/std fitted on training recordings only
  (john + blanka + recorded train_pool sessions) after filtering for the
  given condition; gesture
  recordings contribute their active interval, idle recordings their whole
  clip.  Saved per condition in ml/norm_stats.json.  Applied after filtering
  and before windowing: x_norm = (x - mean) / std.
* Rotation augmentation (training only): each training window is rotated by
  an independent random proper rotation R in SO(3) applied to the gyro
  vector and to the accel vector (same R): x' = R x, then normalized with
  the frozen statistics.  All filters are identical across channels and
  linear time-invariant, so filtering commutes with a constant rotation:
  rotating filtered windows is equivalent to filtering rotated raw windows.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
from scipy.ndimage import uniform_filter1d

ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "dataset" / "dataset_converted"
RECORDED_DIR = ROOT / "dataset" / "dataset_recorded"
RESULTS_DIR = ROOT / "ml" / "results" / "data"
SPLITS_PATH = ROOT / "ml" / "splits.json"
NORM_PATH = ROOT / "ml" / "norm_stats.json"

PROTOCOL_VERSION = "1.1"
CSV_HEADER = "time,seq,gx,gy,gz,ax,ay,az"

CONVERTED_USERS = ["john", "blanka", "chris", "igor"]
RECORDED_ROLE_TRAIN = "train_pool"
RECORDED_ROLE_OWN_TEST = "own_test"


def _scan_recorded_train_users():
    """Recorded session users whose recording_log session role is train_pool."""
    users = []
    if not RECORDED_DIR.is_dir():
        return users
    for folder in sorted(RECORDED_DIR.glob("session_*")):
        log_path = folder / "recording_log.json"
        if not log_path.is_file():
            continue
        doc = json.loads(log_path.read_text())
        if doc.get("format") != "recording_log v1":
            raise ValueError(f"{log_path}: unexpected format {doc.get('format')!r}")
        user = folder.name[len("session_"):]
        if doc.get("user") != user:
            raise ValueError(f"{log_path}: user {doc.get('user')!r} != folder user {user!r}")
        sessions = doc.get("sessions", [])
        train_sessions = [s for s in sessions if s.get("role") == RECORDED_ROLE_TRAIN]
        if train_sessions:
            if any(s.get("user") != user for s in sessions):
                raise ValueError(f"{log_path}: session user mismatch")
            users.append(user)
    return users


RECORDED_TRAIN_USERS = _scan_recorded_train_users()
USERS = CONVERTED_USERS + RECORDED_TRAIN_USERS
LABELS = ["circle", "idle", "square", "stroke", "triangle"]
LABEL_TO_INDEX = {name: i for i, name in enumerate(LABELS)}
CHANNELS = ["gx", "gy", "gz", "ax", "ay", "az"]
N_CH = len(CHANNELS)

FS_HZ = 104.0                    # nominal sample rate (ODR), same as hardware pacing
ACCEL_COUNTS_PER_G = 8192.0      # +-4 g full scale
GYRO_DPS_PER_COUNT = 0.0175      # +-500 dps full scale
CONDITIONS = ["raw", "fir", "iir"]

SPLIT_BY_USER = {"train": ["john", "blanka"] + RECORDED_TRAIN_USERS,
                 "val": ["chris"], "test": ["igor"]}
USER_TO_SPLIT = {u: s for s, users in SPLIT_BY_USER.items() for u in users}

# --- protocol constants (chosen in 1.2 from ml/window_analysis.py output) ---
ACTIVE_GYRO_DPS = 15.0           # activity threshold, same as substep 1.1 audit
ACTIVE_SMOOTH_SAMPLES = 5        # 48 ms moving average for gesture segmentation
IDLE_MAX_ACTIVE_FRAC = 0.05      # idle label-quality rule: <= 5 % samples active
WINDOW = 150                     # samples; 150 / 104 Hz = 1.442 s
HOP = 25                         # samples; 25 / 104 Hz = 0.240 s
WINDOW_CANDIDATES = [96, 100, 112, 128, 140, 150, 160, 180, 200]
HOP_CANDIDATES = [10, 25, 50]


# --------------------------------------------------------------------------
# loading / units
# --------------------------------------------------------------------------
def recording_id(user: str, label: str, stem: str) -> str:
    return f"session_{user}/{label}/{stem}"


def list_files():
    """Every protocol CSV on disk, sorted by user, label, filename.

    Converted users come from dataset/dataset_converted (source='converted');
    protocol v1.1 recorded train_pool users come from dataset/dataset_recorded
    (source='recorded', split='train').  Recorded own_test sessions are not
    listed here.
    """
    out = []
    for user in USERS:
        if user in CONVERTED_USERS:
            root = DATA_DIR
            source = "converted"
        else:
            root = RECORDED_DIR
            source = "recorded"
        for label in LABELS:
            folder = root / f"session_{user}" / label
            for path in sorted(folder.glob("*.csv")):
                out.append({
                    "id": recording_id(user, label, path.stem),
                    "user": user,
                    "label": label,
                    "label_index": LABEL_TO_INDEX[label],
                    "split": USER_TO_SPLIT[user],
                    "source": source,
                    "path": str(path),
                })
    return out


def recording_path(rec_id: str) -> Path:
    """Resolve a protocol recording id to its CSV in the converted or recorded root."""
    for root in (DATA_DIR, RECORDED_DIR):
        path = root / f"{rec_id}.csv"
        if path.is_file():
            return path
    raise FileNotFoundError(f"recording {rec_id!r} not found under {DATA_DIR} or {RECORDED_DIR}")


def load_counts(path) -> np.ndarray:
    """Read one converted CSV -> float64 (N, 6) raw int16 counts [gx,gy,gz,ax,ay,az]."""
    path = Path(path)
    with path.open() as fh:
        header = fh.readline().strip()
    if header != CSV_HEADER:
        raise ValueError(f"{path}: unexpected header {header!r}")
    arr = np.loadtxt(path, delimiter=",", skiprows=1, dtype=np.float64)
    if arr.ndim == 1:
        arr = arr.reshape(1, -1)
    if arr.shape[1] != 8:
        raise ValueError(f"{path}: unexpected column count {arr.shape[1]}")
    return arr[:, 2:8].copy()


def to_physical(counts: np.ndarray) -> np.ndarray:
    """Raw counts (N, 6) -> physical units: gyro [dps], accel [g]."""
    x = np.asarray(counts, dtype=np.float64).copy()
    x[:, :3] *= GYRO_DPS_PER_COUNT
    x[:, 3:] /= ACCEL_COUNTS_PER_G
    return x


# --------------------------------------------------------------------------
# activity detection and label-quality rules
# --------------------------------------------------------------------------
def gyro_magnitude_dps(counts: np.ndarray) -> np.ndarray:
    """Per-sample |gyro| in dps from raw counts (N, 6)."""
    return np.linalg.norm(counts[:, :3] * GYRO_DPS_PER_COUNT, axis=1)


def active_fraction(counts: np.ndarray) -> float:
    """Fraction of samples with |gyro| > ACTIVE_GYRO_DPS (per sample, no smoothing).

    Same definition as ``active_frac`` in the substep 1.1 audit; used for the
    idle label-quality rule.
    """
    return float(np.mean(gyro_magnitude_dps(counts) > ACTIVE_GYRO_DPS))


def idle_is_valid(counts: np.ndarray):
    """Idle label-quality rule. Returns (keep, active_frac, gyro_rms_dps)."""
    af = active_fraction(counts)
    grms = float(np.sqrt(np.mean(gyro_magnitude_dps(counts) ** 2)))
    return af <= IDLE_MAX_ACTIVE_FRAC, af, grms


def active_mask(counts: np.ndarray, smooth: int = ACTIVE_SMOOTH_SAMPLES) -> np.ndarray:
    """Active mask used for gesture segmentation.

    |gyro| (dps) is smoothed with a centred moving average of ``smooth``
    samples (edge samples use the nearest edge value) and compared with
    ACTIVE_GYRO_DPS.  Smoothing removes isolated noise spikes.
    """
    g = gyro_magnitude_dps(counts)
    gs = uniform_filter1d(g, size=smooth, mode="nearest")
    return gs > ACTIVE_GYRO_DPS


def active_interval(counts: np.ndarray):
    """Return (start, end) half-open active interval, or (None, None) if inactive."""
    idx = np.flatnonzero(active_mask(counts))
    if idx.size == 0:
        return None, None
    return int(idx[0]), int(idx[-1]) + 1


# --------------------------------------------------------------------------
# window placement and extraction
# --------------------------------------------------------------------------
def gesture_window_starts(n: int, active_start: int, active_end: int,
                          window: int = WINDOW, hop: int = HOP):
    """Window start positions for a gesture recording.

    * span >= window: cover the active interval; starts at active_start,
      active_start+hop, ... and an end-aligned final window at
      active_end-window if not already reached.  All starts lie in
      [0, n - window], so gesture windows spanning >= window need no padding.
    * span < window: one window centred on the active interval, clamped to
      [0, n - window] when n >= window.  If n < window the start is negative
      (window extends past the clip and extract_window mirror-pads).
    """
    span = active_end - active_start
    if span >= window:
        starts = list(range(active_start, active_end - window + 1, hop))
        if starts[-1] != active_end - window:
            starts.append(active_end - window)
        return starts
    s = int(round(0.5 * (active_start + active_end) - 0.5 * window))
    if n >= window:
        s = min(max(s, 0), n - window)
    return [s]


def idle_window_starts(n: int, window: int = WINDOW, hop: int = HOP):
    """Window start positions for an idle recording (whole clip, end-aligned)."""
    if n >= window:
        starts = list(range(0, n - window + 1, hop))
        if starts[-1] != n - window:
            starts.append(n - window)
        return starts
    return [(n - window) // 2]


def window_plan(counts: np.ndarray, label: str, window: int = WINDOW, hop: int = HOP):
    """Window placement for one recording based on the RAW counts.

    Returns a dict: active_start, active_end (None for idle), starts (list of
    ints), active_fallback (True if a gesture clip had no active sample and
    the whole clip was used as the active interval).  The returned start
    positions are applied identically to every filtered condition.
    """
    n = counts.shape[0]
    if label == "idle":
        return {"active_start": None, "active_end": None,
                "starts": idle_window_starts(n, window, hop), "active_fallback": False}
    a, b = active_interval(counts)
    fallback = False
    if a is None:
        a, b, fallback = 0, n, True
    return {"active_start": a, "active_end": b,
            "starts": gesture_window_starts(n, a, b, window, hop),
            "active_fallback": fallback}


def mirror_index(n: int, idx: np.ndarray) -> np.ndarray:
    """Map integer indices onto [0, n-1] by reflecting at both boundaries.

    Uses reflection without repeating the edge sample (numpy ``reflect``
    convention): ..., x[1], x[0], x[1], ..., x[n-2], x[n-1], x[n-2], ...
    """
    if n == 1:
        return np.zeros_like(idx)
    p = 2 * (n - 1)
    k = np.mod(idx, p)
    return np.where(k <= n - 1, k, p - k)


def extract_window(signal: np.ndarray, start: int, window: int = WINDOW) -> np.ndarray:
    """Extract one (window, C) slice starting at ``start`` with mirror padding."""
    n = signal.shape[0]
    idx = mirror_index(n, start + np.arange(window))
    return signal[idx]


def extract_windows(signal: np.ndarray, starts, window: int = WINDOW) -> np.ndarray:
    """Stack windows -> (n_windows, window, C)."""
    if len(starts) == 0:
        return np.zeros((0, window, signal.shape[1]), dtype=signal.dtype)
    return np.stack([extract_window(signal, int(s), window) for s in starts])


def padding_amounts(n: int, start: int, window: int = WINDOW):
    """(left, right) samples that fall outside [0, n) for this window start."""
    return max(0, -start), max(0, start + window - n)


# --------------------------------------------------------------------------
# filtering condition hook (FIR/IIR added by ml/filters.py in substep 1.3)
# --------------------------------------------------------------------------
def apply_condition(counts: np.ndarray, condition: str) -> np.ndarray:
    """Raw counts (N, 6) -> conditioned physical signal (N, 6) [dps, g].

    Causal filtering with zero initial state, state reset per recording.
    'raw' is the unfiltered baseline.  'fir' and 'iir' call ml/filters.py
    (created in substep 1.3); until then they raise NotImplementedError.
    """
    x = to_physical(counts)
    if condition == "raw":
        return x
    if condition in ("fir", "iir"):
        try:
            import filters  # ml/filters.py, substep 1.3
        except ImportError as exc:
            raise NotImplementedError(
                "fir/iir conditions require ml/filters.py (substep 1.3)") from exc
        return filters.apply_filter(x, condition)
    raise ValueError(f"unknown condition {condition!r}")


# --------------------------------------------------------------------------
# normalization (train-only statistics per condition)
# --------------------------------------------------------------------------
def protocol_samples(signal: np.ndarray, label: str, plan: dict) -> np.ndarray:
    """Samples of a recording that belong to the protocol region.

    Gesture recordings contribute their active interval [active_start,
    active_end); idle recordings contribute the whole clip.  These are the
    samples the training windows are drawn from (quiet tails ignored), so
    they are the samples used to fit the normalization statistics.
    """
    if label == "idle":
        return signal
    return signal[plan["active_start"]:plan["active_end"]]


def fit_norm_stats(signals) -> dict:
    """Per-channel mean/std over the concatenated training protocol samples."""
    allsig = np.concatenate([np.asarray(s) for s in signals], axis=0)
    mean = allsig.mean(axis=0)
    std = allsig.std(axis=0)
    if np.any(std <= 0):
        raise ValueError("zero-variance channel in normalization statistics")
    return {"mean": mean.tolist(), "std": std.tolist(), "n_samples": int(allsig.shape[0])}


def normalize(signal: np.ndarray, stats: dict) -> np.ndarray:
    mean = np.asarray(stats["mean"], dtype=np.float64)
    std = np.asarray(stats["std"], dtype=np.float64)
    return (np.asarray(signal, dtype=np.float64) - mean) / std


# --------------------------------------------------------------------------
# rotation augmentation (training only)
# --------------------------------------------------------------------------
def random_rotation_matrix(rng: np.random.Generator) -> np.ndarray:
    """Haar-uniform random proper rotation R in SO(3) (3x3, det = +1)."""
    a = rng.standard_normal((3, 3))
    q, r = np.linalg.qr(a)
    q = q * np.sign(np.diag(r))[None, :]
    if np.linalg.det(q) < 0:
        q[:, 0] = -q[:, 0]
    return q


def rotate_signal(x: np.ndarray, R: np.ndarray) -> np.ndarray:
    """Apply rotation R (v' = R v) to gyro and accel 3-vectors of x (..., 6)."""
    out = np.array(x, dtype=np.float64, copy=True)
    out[..., :3] = x[..., :3] @ R.T
    out[..., 3:] = x[..., 3:] @ R.T
    return out


def rotate_windows(windows: np.ndarray, rng: np.random.Generator) -> np.ndarray:
    """Independent random rotation per window: (N, W, 6) -> (N, W, 6)."""
    out = np.empty_like(np.asarray(windows, dtype=np.float64))
    for i in range(out.shape[0]):
        out[i] = rotate_signal(windows[i], random_rotation_matrix(rng))
    return out


# --------------------------------------------------------------------------
# small IO helpers
# --------------------------------------------------------------------------
def write_json(path, obj):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w") as fh:
        json.dump(obj, fh, indent=2, default=lambda o: o.item() if hasattr(o, "item") else str(o))
        fh.write("\n")


def read_json(path):
    with Path(path).open() as fh:
        return json.load(fh)
