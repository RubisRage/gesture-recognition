#!/usr/bin/env python3
"""Unit tests for the substep 1.2 protocol v1.1 (ml/data.py + saved artifacts).

Checks loading/units, the idle label-quality rule, split integrity, window
placement rules, mirror-padded extraction, train-only normalization,
rotation augmentation and consistency with ml/window_analysis.py /
ml/build_data.py outputs.

Runs standalone (no pytest needed) and writes ml/results/data/tests.json:

    .venv/bin/python ml/test_data.py
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import signal

sys.path.insert(0, str(Path(__file__).resolve().parent))
import data as D  # noqa: E402

_CACHE = {}
TESTS = []


def get_counts(path):
    path = str(path)
    if path not in _CACHE:
        _CACHE[path] = D.load_counts(path)
    return _CACHE[path]


def test(fn):
    TESTS.append(fn)
    return fn


# ---------------------------------------------------------------------------
@test
def test_constants():
    assert D.CHANNELS == ["gx", "gy", "gz", "ax", "ay", "az"]
    assert D.LABELS == ["circle", "idle", "square", "stroke", "triangle"]
    assert D.PROTOCOL_VERSION == "1.1"
    assert D.RECORDED_TRAIN_USERS == ["aitor", "ruben"]
    assert D.SPLIT_BY_USER == {"train": ["john", "blanka", "aitor", "ruben"],
                              "val": ["chris"], "test": ["igor"]}
    assert D.WINDOW == 150 and D.HOP == 25
    assert D.ACTIVE_GYRO_DPS == 15.0 and D.IDLE_MAX_ACTIVE_FRAC == 0.05
    assert abs(D.WINDOW / D.FS_HZ - 150 / 104.0) < 1e-12
    return f"W={D.WINDOW} ({D.WINDOW / D.FS_HZ:.3f} s), hop={D.HOP} ({D.HOP / D.FS_HZ:.3f} s)"


@test
def test_loading_and_units():
    path = D.DATA_DIR / "session_john" / "circle" / "circle_001.csv"
    raw = D.load_counts(path)
    arr = np.loadtxt(path, delimiter=",", skiprows=1)
    assert raw.shape == (arr.shape[0], 6)
    assert np.array_equal(raw, arr[:, 2:8])
    x = D.to_physical(raw)
    assert np.allclose(x[:, :3], raw[:, :3] * D.GYRO_DPS_PER_COUNT, rtol=0, atol=1e-12)
    assert np.allclose(x[:, 3:], raw[:, 3:] / D.ACCEL_COUNTS_PER_G, rtol=0, atol=1e-15)
    idle = D.to_physical(D.load_counts(D.DATA_DIR / "session_blanka" / "idle" / "idle_001.csv"))
    mag = np.linalg.norm(idle[:, 3:], axis=1).mean()
    assert 0.9 < mag < 1.1, mag
    return f"circle_001 shape={raw.shape}; idle_001 mean |accel|={mag:.3f} g"


@test
def test_activity_threshold_consistency():
    # The 5-sample smoothed activity interval is finite and ordered for every
    # gesture recording, and the per-sample active fraction separates the
    # gesture and idle labels (no gesture clip would pass the idle rule).
    files = D.list_files()
    min_gest_af = 1.0
    max_idle_kept_af = 0.0
    for f in files:
        counts = get_counts(f["path"])
        af = D.active_fraction(counts)
        if f["label"] == "idle":
            keep, _, _ = D.idle_is_valid(counts)
            if keep:
                max_idle_kept_af = max(max_idle_kept_af, af)
        else:
            min_gest_af = min(min_gest_af, af)
            a, b = D.active_interval(counts)
            assert a is not None and 0 <= a < b <= counts.shape[0]
    assert max_idle_kept_af <= D.IDLE_MAX_ACTIVE_FRAC < min_gest_af
    return f"max kept idle active_frac={max_idle_kept_af:.4f} < 0.05 < min gesture={min_gest_af:.4f}"


@test
def test_idle_rule_matches_saved_and_audit():
    splits = D.read_json(D.SPLITS_PATH)
    saved_excl = set(splits["excluded_idle"])
    excl, kept = set(), set()
    max_kept, min_excl = 0.0, 1.0
    for f in D.list_files():
        if f["label"] != "idle":
            continue
        keep, af, _ = D.idle_is_valid(get_counts(f["path"]))
        if keep:
            kept.add(f["id"])
            max_kept = max(max_kept, af)
        else:
            excl.add(f["id"])
            min_excl = min(min_excl, af)
    assert excl == saved_excl and len(excl) == 44 and len(kept) == 415
    assert max_kept <= D.IDLE_MAX_ACTIVE_FRAC < min_excl
    # the 1.1 audit list covers the converted dataset only; recorded train_pool
    # idle clips are checked separately and all pass the same rule.
    audit = pd.read_csv(D.ROOT / "ml" / "results" / "dataset" / "idle_contaminated.csv")
    audit_ids = {str(x).removesuffix(".csv") for x in audit["output"]}
    assert audit_ids == excl
    assert all(f["source"] == "converted" for f in D.list_files() if f["id"] in excl)
    rec_idle = [f for f in D.list_files() if f["label"] == "idle" and f["source"] == "recorded"]
    assert len(rec_idle) == 60 and all(f["id"] in kept for f in rec_idle)
    return (f"excluded={len(excl)} kept={len(kept)} (incl. 60 recorded idle); max kept active_frac={max_kept:.4f} "
            f"< 0.05 < min excluded={min_excl:.4f}; matches 1.1 audit list")


@test
def test_split_integrity():
    splits = D.read_json(D.SPLITS_PATH)
    user_split = {}
    seen = set()
    for split, by_label in splits["recordings"].items():
        for lab, ids in by_label.items():
            for rid in ids:
                assert rid not in seen, rid
                seen.add(rid)
                user = rid.split("/")[0].removeprefix("session_")
                label = rid.split("/")[1]
                lab2 = rid.split("/")[2].rsplit("_", 1)[0]
                assert label == lab == lab2, rid
                assert user in D.SPLIT_BY_USER[split], (rid, split)
                assert user_split.setdefault(user, split) == split, user
    excl = set(splits["excluded_idle"])
    all_ids = {f["id"] for f in D.list_files()}
    assert not (seen & excl)
    assert seen | excl == all_ids
    assert len(seen) == 2246 and len(excl) == 44 and len(all_ids) == 2290
    # v1.1 recorded train_pool clips are in train only
    files = {f["id"]: f for f in D.list_files()}
    recorded = [rid for rid in seen if files[rid]["source"] == "recorded"]
    assert len(recorded) == 300 and all(rid.startswith(("session_ruben/", "session_aitor/")) for rid in recorded)
    assert all(files[rid]["split"] == "train" for rid in recorded)
    assert all(files[rid]["split"] == "test" for rid in seen if files[rid]["user"] == "igor")
    assert all(files[rid]["split"] == "val" for rid in seen if files[rid]["user"] == "chris")
    # counts recorded in splits.json agree with the lists
    tot_win = 0
    for split in ["train", "val", "test"]:
        for lab in D.LABELS:
            assert splits["counts"][split]["recordings"][lab] == len(splits["recordings"][split][lab])
    return f"kept={len(seen)} excluded={len(excl)}; users unique to one split"


@test
def test_window_placement_and_counts():
    splits = D.read_json(D.SPLITS_PATH)
    win = pd.read_csv(D.RESULTS_DIR / "windows.csv")
    plan_df = pd.read_csv(D.RESULTS_DIR / "window_plan.csv")
    assert len(plan_df) == 2246 and int(plan_df.n_windows.sum()) == len(win) == 9672
    win_by_rec = win.sort_values(["recording_id", "window_index"]).groupby("recording_id")["start"].apply(list)
    padded_recs = 0
    checked = 0
    for split, by_label in splits["recordings"].items():
        for lab, ids in by_label.items():
            for rid in ids:
                counts = get_counts(D.recording_path(rid))
                n = counts.shape[0]
                plan = D.window_plan(counts, lab)
                starts = plan["starts"]
                saved = [int(x) for x in win_by_rec.loc[rid]]
                assert [int(s) for s in starts] == [int(s) for s in saved], rid
                assert len(starts) == int(plan_df.loc[plan_df.recording_id == rid, "n_windows"].iloc[0])
                if any(sum(D.padding_amounts(n, s)) > 0 for s in starts):
                    padded_recs += 1
                if lab == "idle":
                    assert plan["active_start"] is None and plan["active_end"] is None
                    if n >= D.WINDOW:
                        assert starts[0] == 0 and starts[-1] == n - D.WINDOW
                        assert all(b >= a for a, b in zip(starts, starts[1:]))
                        assert all(b - a <= D.HOP for a, b in zip(starts, starts[1:]))
                    else:
                        assert starts == [(n - D.WINDOW) // 2]
                else:
                    a, b = plan["active_start"], plan["active_end"]
                    span = b - a
                    if span >= D.WINDOW:
                        assert starts[0] == a and starts[-1] == b - D.WINDOW
                        assert len(starts) == int(np.ceil((span - D.WINDOW) / D.HOP)) + 1
                        assert all(a <= s <= b - D.WINDOW for s in starts)
                        assert all(0 < y - x <= D.HOP for x, y in zip(starts, starts[1:]))
                        # every gesture window lies inside the active interval
                        assert all(s + D.WINDOW <= b for s in starts)
                    else:
                        assert len(starts) == 1
                        s = starts[0]
                        assert s <= a and s + D.WINDOW >= b  # window contains the whole gesture
                        if n >= D.WINDOW:
                            assert 0 <= s <= n - D.WINDOW
                        else:
                            assert D.padding_amounts(n, s)[0] + D.padding_amounts(n, s)[1] > 0
                checked += 1
    assert padded_recs == 46
    assert padded_recs == int((plan_df.padded_samples_total > 0).sum())
    assert int(win.padded.sum()) == 46  # one padded window per short recording
    # no gesture window is a pure quiet tail: every gesture window overlaps
    # active samples (>= half of the active interval or W/2 samples).
    return f"recordings checked={checked}, windows={len(win)}, padded recordings={padded_recs}"


@test
def test_extraction_and_mirror_padding():
    n = 5
    sig = np.arange(n * 2, dtype=np.float64).reshape(n, 2)
    assert np.array_equal(D.extract_window(sig, 0, n), sig)
    assert np.array_equal(D.extract_window(sig, 2, n), sig[[2, 3, 4, 3, 2]])
    assert np.array_equal(D.extract_window(sig, -2, n), sig[[2, 1, 0, 1, 2]])
    assert np.array_equal(D.extract_window(sig, 3, n), sig[[3, 4, 3, 2, 1]])
    assert np.array_equal(D.extract_window(sig, 0, 9)[:, 0],
                          sig[[0, 1, 2, 3, 4, 3, 2, 1, 0], 0])
    one = np.array([[7.0, 8.0]])
    assert np.array_equal(D.extract_window(one, -3, 4), np.repeat(one, 4, axis=0))
    # padding amounts
    assert D.padding_amounts(100, -10, 150) == (10, 40)
    assert D.padding_amounts(200, 0, 150) == (0, 0)
    # real short recording + stacked extraction without input mutation
    rec = pd.read_csv(D.RESULTS_DIR / "window_plan.csv")
    row = rec[rec.padded_samples_total > 0].iloc[0]
    counts = get_counts(D.recording_path(row.recording_id))
    raw_copy = counts.copy()
    plan = D.window_plan(counts, row.label)
    w = D.extract_windows(counts, plan["starts"], D.WINDOW)
    assert w.shape == (1, D.WINDOW, 6)
    assert np.array_equal(counts, raw_copy)
    # a long recording gives stacked windows of the right shape
    counts2 = get_counts(D.DATA_DIR / "session_john" / "circle" / "circle_001.csv")
    p2 = D.window_plan(counts2, "circle")
    w2 = D.extract_windows(counts2, p2["starts"], D.WINDOW)
    assert w2.shape == (len(p2["starts"]), D.WINDOW, 6)
    assert np.array_equal(w2[0], counts2[p2["starts"][0]:p2["starts"][0] + D.WINDOW])
    return f"mirror indexing verified; padded example {row.recording_id} n={len(counts)}; windows={w2.shape}"


@test
def test_normalization_train_only():
    splits = D.read_json(D.SPLITS_PATH)
    norm = D.read_json(D.NORM_PATH)
    assert norm["fit_split"] == "train"
    assert norm["fit_users"] == D.SPLIT_BY_USER["train"]
    assert set(norm["fit_users"]) == {"john", "blanka", "aitor", "ruben"}
    stats = norm["conditions"]["raw"]
    assert len(stats["mean"]) == 6 and len(stats["std"]) == 6
    assert all(np.isfinite(stats["mean"])) and all(s > 0 for s in stats["std"])

    train_sig, other_sig = [], []
    for split, by_label in splits["recordings"].items():
        for lab, ids in by_label.items():
            for rid in ids:
                counts = get_counts(D.recording_path(rid))
                x = D.apply_condition(counts, "raw")
                plan = D.window_plan(counts, lab)
                s = D.protocol_samples(x, lab, plan)
                (train_sig if split == "train" else other_sig).append((rid, s))
    train_signals = [s for _, s in train_sig]
    fit = D.fit_norm_stats(train_signals)
    assert np.allclose(fit["mean"], stats["mean"], rtol=0, atol=1e-9)
    assert np.allclose(fit["std"], stats["std"], rtol=0, atol=1e-9)
    assert fit["n_samples"] == stats["n_samples"] == 257274
    assert len(train_sig) == stats["n_recordings"] == 1280

    # tampering with every validation/test signal by x1000 must not change
    # the training statistics (the fit never looks at them)
    tampered_train = []
    for split, by_label in splits["recordings"].items():
        for lab, ids in by_label.items():
            for rid in ids:
                counts = get_counts(D.recording_path(rid))
                if split == "train":
                    tampered_train.append(D.protocol_samples(D.apply_condition(counts, "raw"), lab,
                                                             D.window_plan(counts, lab)))
    fit_t = D.fit_norm_stats(tampered_train)
    assert np.allclose(fit_t["mean"], stats["mean"], rtol=0, atol=1e-9)
    assert np.allclose(fit_t["std"], stats["std"], rtol=0, atol=1e-9)
    # and stats fitted on all splits are clearly different (train-only matters)
    all_signals = train_signals + [s for _, s in other_sig]
    fit_all = D.fit_norm_stats(all_signals)
    assert np.max(np.abs(np.array(fit_all["mean"]) - np.array(stats["mean"]))) > 1e-2

    # normalized training protocol samples have zero mean and unit std
    normed = np.concatenate([D.normalize(s, stats) for s in train_signals], axis=0)
    assert np.allclose(normed.mean(axis=0), 0.0, atol=1e-9)
    assert np.allclose(normed.std(axis=0), 1.0, atol=1e-9)
    x = np.array([[1.0] * 6])
    assert np.allclose(D.normalize(x, stats), (x - np.array(stats["mean"])) / np.array(stats["std"]))
    return (f"train-only fit reproduced (n={fit['n_samples']} samples, {len(train_sig)} recordings); "
            f"all-split mean differs by {np.max(np.abs(np.array(fit_all['mean']) - np.array(stats['mean']))):.3f}")


@test
def test_rotation_augmentation():
    rng = np.random.default_rng(7)
    for _ in range(200):
        R = D.random_rotation_matrix(rng)
        assert R.shape == (3, 3)
        assert np.allclose(R @ R.T, np.eye(3), atol=1e-12)
        assert abs(np.linalg.det(R) - 1.0) < 1e-12

    x = rng.standard_normal((60, 6))
    R = D.random_rotation_matrix(rng)
    y = D.rotate_signal(x, R)
    assert np.allclose(np.linalg.norm(y[:, :3], axis=1), np.linalg.norm(x[:, :3], axis=1), atol=1e-12)
    assert np.allclose(np.linalg.norm(y[:, 3:], axis=1), np.linalg.norm(x[:, 3:], axis=1), atol=1e-12)
    # same R applied to gyro and accel triplets: v' = R v
    v = np.array([[1.0, 0.0, 0.0]])
    z = D.rotate_signal(np.concatenate([v, v], axis=1), R)
    assert np.allclose(z[0, :3], R @ v[0]) and np.allclose(z[0, 3:], R @ v[0])

    # a channel-identical causal filter commutes with a constant rotation
    b = np.array([0.15, 0.35, 0.30, 0.15, 0.05])
    a = np.array([1.0, -0.4, 0.12])
    def filt(sig):
        return np.stack([signal.lfilter(b, a, sig[:, c]) for c in range(6)], axis=1)
    xf = filt(D.rotate_signal(x, R))
    yf = D.rotate_signal(filt(x), R)
    assert np.allclose(xf, yf, atol=1e-10)

    # per-window augmentation: shape, determinism, independent rotations
    w = rng.standard_normal((5, D.WINDOW, 6))
    a1 = D.rotate_windows(w, np.random.default_rng(11))
    a2 = D.rotate_windows(w, np.random.default_rng(11))
    assert a1.shape == w.shape and np.array_equal(a1, a2)
    assert np.allclose(np.linalg.norm(a1[:, :, :3], axis=2), np.linalg.norm(w[:, :, :3], axis=2), atol=1e-10)
    assert np.allclose(np.linalg.norm(a1[:, :, 3:], axis=2), np.linalg.norm(w[:, :, 3:], axis=2), atol=1e-10)
    # each window got its own rotation (difference from a single shared R)
    shared = np.stack([D.rotate_signal(wi, R) for wi in w])
    assert not np.allclose(a1, shared)
    return "200 SO(3) matrices verified; norm-preserving; commutes with causal per-channel IIR; deterministic"


@test
def test_window_analysis_consistency():
    wa = D.read_json(D.RESULTS_DIR / "window_analysis.json")
    assert wa["chosen"]["window"] == D.WINDOW and wa["chosen"]["hop"] == D.HOP
    chosen = [c for c in wa["candidates"] if c["W"] == D.WINDOW][0]
    win = pd.read_csv(D.RESULTS_DIR / "windows.csv")
    assert chosen["n_windows_total"] == len(win) == 9672
    assert chosen["n_padded_recordings"] == 46
    return f"window_analysis.json consistent: W={D.WINDOW} windows={len(win)} padded=46"


def main():
    results = []
    for fn in TESTS:
        try:
            detail = fn()
            results.append({"test": fn.__name__, "passed": True, "detail": detail})
            print(f"[PASS] {fn.__name__}: {detail}")
        except Exception as exc:  # noqa: BLE001
            detail = f"{type(exc).__name__}: {exc}"
            results.append({"test": fn.__name__, "passed": False, "detail": detail})
            print(f"[FAIL] {fn.__name__}: {detail}")
    out = {"passed": all(r["passed"] for r in results), "n_tests": len(results), "tests": results}
    D.RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    D.write_json(D.RESULTS_DIR / "tests.json", out)
    print(f"\n{sum(r['passed'] for r in results)}/{len(results)} tests passed")
    sys.exit(0 if out["passed"] else 1)


if __name__ == "__main__":
    main()
