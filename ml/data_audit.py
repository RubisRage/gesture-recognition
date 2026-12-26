#!/usr/bin/env python3
"""Audit the converted IMU gesture dataset (Phase 1, substep 1.1).

Read-only with respect to dataset/dataset_converted. Verifies the facts
recorded in meta.json/manifest.csv, checks for corrupt/anomalous recordings and
writes tables, figures and audit.json to ml/results/dataset/.

Usage: .venv/bin/python ml/data_audit.py
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "dataset" / "dataset_converted"
OUT = ROOT / "ml" / "results" / "dataset"

USERS = ["john", "blanka", "chris", "igor"]
LABELS = ["circle", "idle", "square", "stroke", "triangle"]
CHANNELS = ["gx", "gy", "gz", "ax", "ay", "az"]
HEADER = ["time", "seq"] + CHANNELS
STEP_NOMINAL_S = 0.009615          # synthetic timestamps, 104 Hz ODR
ACCEL_COUNTS_PER_G = 8192.0        # +-4 g full scale
GYRO_DPS_PER_COUNT = 0.0175        # +-500 dps full scale (17.5 mdps/LSB)
INT16_MIN, INT16_MAX = -32768, 32767
NEAR_SAT = 32000
ACTIVE_GYRO_DPS = 15.0             # audit heuristic for "moving" vs quiet
NEAR_SAT_THRESHOLDS = [32000, 32500, 32600, 32700, 32764]
ACCEL_CLIP_LEVEL = 32764           # |accel| observed at this level = acquisition clipping


def r(x, nd=6):
    """Round scalars / arrays for JSON."""
    if isinstance(x, (np.floating, float)):
        return round(float(x), nd)
    if isinstance(x, (np.integer, int)):
        return int(x)
    if isinstance(x, dict):
        return {str(k): r(v, nd) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [r(v, nd) for v in x]
    return x


def glitches_256(six):
    """Converter definition: single-sample spike that is a multiple of 256 and immediately reverts."""
    d = np.diff(six, axis=0)
    spike = (d[:-1] != 0) & (d[:-1] % 256 == 0) & (d[:-1] == -d[1:])
    return int(spike.sum())


def read_clip(path: Path):
    with path.open() as fh:
        header = fh.readline().strip().split(",")
    if header != HEADER:
        raise ValueError(f"unexpected header {header}")
    arr = np.loadtxt(path, delimiter=",", skiprows=1, dtype=np.float64)
    if arr.ndim == 1:
        arr = arr.reshape(1, -1)
    if arr.shape[1] != 8:
        raise ValueError(f"unexpected column count {arr.shape[1]}")
    if not np.all(np.isfinite(arr)):
        raise ValueError("non-finite values")
    if not np.all(arr[:, 1:8] == np.round(arr[:, 1:8])):
        raise ValueError("non-integer values in seq/channels")
    return arr


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    manifest = pd.read_csv(DATA / "manifest.csv", dtype={"glitches_256": "float"})
    meta = json.loads((DATA / "meta.json").read_text())

    kept_rows = manifest[manifest["status"].str.startswith("ok", na=False)].copy()
    skipped_rows = manifest[~manifest["status"].str.startswith("ok", na=False)].copy()
    disk_files = sorted(DATA.glob("session_*/*/*.csv"))
    disk_rel = {p.relative_to(DATA).as_posix(): p for p in disk_files}

    manifest_outputs = set(kept_rows["output"].tolist())
    missing_from_disk = sorted(manifest_outputs - set(disk_rel))
    extra_on_disk = sorted(set(disk_rel) - manifest_outputs)

    clips = []
    t_chunks = []
    channel_chunks = []
    anomalies = {
        "parse_errors": [], "header_errors": [], "row_count_mismatch": [],
        "seq_gaps": [], "time_grid_mismatch": [], "time_not_monotonic": [],
        "out_of_int16": [], "constant_channel": [], "saturated_clips": [],
        "near_saturated_clips": [], "clipped_32764_clips": [], "duplicate_groups": [],
        "glitch_clips": [], "stdout": [],
    }
    data_hashes = {}
    max_time_dev = 0.0
    unique_steps = set()
    near_sat_thr = {k: 0 for k in NEAR_SAT_THRESHOLDS}
    near_sat_ch = {"ax": 0, "ay": 0, "az": 0}
    accel_abs_max_global = 0

    for rel in sorted(manifest_outputs & set(disk_rel)):
        path = disk_rel[rel]
        row = kept_rows[kept_rows["output"] == rel].iloc[0]
        user = rel.split("/")[0].replace("session_", "")
        label = rel.split("/")[1]
        try:
            arr = read_clip(path)
        except Exception as e:  # noqa: BLE001
            anomalies["parse_errors"].append({"file": rel, "error": str(e)})
            continue
        t = arr[:, 0]
        seq = arr[:, 1].astype(np.int64)
        six = arr[:, 2:8]            # gx gy gz ax ay az
        n = len(arr)

        if n != int(row["samples"]):
            anomalies["row_count_mismatch"].append({"file": rel, "disk": n, "manifest": int(row["samples"])})
        if not np.array_equal(seq, np.arange(n)):
            anomalies["seq_gaps"].append({"file": rel, "n": n, "unique_seq": int(np.unique(seq).size),
                                          "max_seq": int(seq.max())})
        if n > 1:
            diffs = np.diff(t)
            if np.any(diffs <= 0):
                anomalies["time_not_monotonic"].append({"file": rel})
            dev = float(np.max(np.abs(diffs - STEP_NOMINAL_S)))
            max_time_dev = max(max_time_dev, dev)
            unique_steps.update(np.round(diffs, 6).tolist())
        else:
            dev = 0.0
        if abs(t[0]) > 1e-6:
            anomalies["time_grid_mismatch"].append({"file": rel, "t0": float(t[0])})

        if six.min() < INT16_MIN or six.max() > INT16_MAX:
            anomalies["out_of_int16"].append({"file": rel, "min": float(six.min()), "max": float(six.max())})
        const_ch = [CHANNELS[i] for i in range(6) if np.std(six[:, i]) == 0.0]
        if const_ch:
            anomalies["constant_channel"].append({"file": rel, "channels": const_ch})
        sat_hits = int(np.sum((six <= INT16_MIN) | (six >= INT16_MAX)))
        near_hits = int(np.sum(np.abs(six) >= NEAR_SAT))
        if sat_hits:
            anomalies["saturated_clips"].append({"file": rel, "hits": sat_hits})
        if near_hits:
            anomalies["near_saturated_clips"].append({"file": rel, "hits": near_hits})
        gl = glitches_256(six)
        if gl:
            anomalies["glitch_clips"].append({"file": rel, "glitches": gl})

        data_bytes = six.astype("<i2").tobytes()
        h = hashlib.sha256(data_bytes).hexdigest()
        data_hashes.setdefault(h, []).append(rel)

        accel = six[:, 3:6]
        gyro = six[:, 0:3]
        a_mag_g = np.linalg.norm(accel, axis=1) / ACCEL_COUNTS_PER_G
        gyro_mag_dps = np.linalg.norm(gyro, axis=1) * GYRO_DPS_PER_COUNT
        accel_dyn_rms_g = np.sqrt(np.mean(np.sum((accel - accel.mean(axis=0)) ** 2, axis=1))) / ACCEL_COUNTS_PER_G

        active = gyro_mag_dps > ACTIVE_GYRO_DPS
        active_frac = float(active.mean())
        if active.any():
            quiet_start = int(np.argmax(active))          # leading quiet samples
            quiet_end = int(np.argmax(active[::-1]))      # trailing quiet samples
        else:
            quiet_start = n
            quiet_end = n
        abs_acc = np.abs(accel)
        acc_abs_max = int(abs_acc.max())
        accel_abs_max_global = max(accel_abs_max_global, acc_abs_max)
        for k in NEAR_SAT_THRESHOLDS:
            near_sat_thr[k] += int((abs_acc >= k).sum())
        for i, c in enumerate(["ax", "ay", "az"]):
            near_sat_ch[c] += int((abs_acc[:, i] >= NEAR_SAT).sum())
        clipped_samples = int((abs_acc >= ACCEL_CLIP_LEVEL).sum())
        if clipped_samples:
            anomalies["clipped_32764_clips"].append({"file": rel, "samples": clipped_samples})

        clips.append({
            "output": rel, "user": user, "label": label, "n_samples": n,
            "duration_s": float(t[-1] - t[0]) if n > 1 else 0.0,
            "mean_accel_g": float(a_mag_g.mean()),
            "idle_accel_vec_g_x": float(accel[:, 0].mean() / ACCEL_COUNTS_PER_G),
            "idle_accel_vec_g_y": float(accel[:, 1].mean() / ACCEL_COUNTS_PER_G),
            "idle_accel_vec_g_z": float(accel[:, 2].mean() / ACCEL_COUNTS_PER_G),
            "gyro_rms_dps": float(np.sqrt(np.mean(gyro_mag_dps ** 2))),
            "accel_dyn_rms_g": float(accel_dyn_rms_g),
            "saturated_samples": sat_hits, "near_saturated_samples": near_hits,
            "accel_abs_max": acc_abs_max, "clipped_32764_samples": clipped_samples,
            "active_frac": active_frac, "quiet_start_samples": quiet_start, "quiet_end_samples": quiet_end,
            "glitches_256": gl,
            "seq_ok": bool(np.array_equal(seq, np.arange(n))),
            "time_max_dev_s": dev,
        })
        t_chunks.append(t)
        channel_chunks.append(six.astype(np.int16))

    for h, files in data_hashes.items():
        if len(files) > 1:
            anomalies["duplicate_groups"].append({"sha256": h, "files": sorted(files)})
    anomalies["stdout"] = sorted(set(anomalies["stdout"]))  # keep key present

    clips_df = pd.DataFrame(clips).sort_values(["user", "label", "output"]).reset_index(drop=True)
    clips_df.to_csv(OUT / "clips.csv", index=False)
    clips_df[["output", "user", "label", "n_samples", "active_frac",
              "quiet_start_samples", "quiet_end_samples"]].to_csv(OUT / "clip_activity.csv", index=False)
    skipped_rows.to_csv(OUT / "manifest_skipped.csv", index=False)

    # ---------------- class counts ----------------
    cnt = clips_df.groupby(["user", "label"]).size().unstack(fill_value=0).reindex(index=USERS, columns=LABELS)
    cnt.to_csv(OUT / "class_counts.csv")
    counts_dict = {u: {l: int(cnt.loc[u, l]) for l in LABELS} for u in USERS}
    counts_match_meta = counts_dict == meta["kept_per_user_and_label"]

    # ---------------- durations / rows ----------------
    dur_stats = clips_df["duration_s"].describe(percentiles=[0.05, 0.5, 0.95])
    dur_by_label = clips_df.groupby("label")["duration_s"].agg(["count", "min", "median", "mean", "max"]).reindex(LABELS)
    dur_by_user = clips_df.groupby("user")["duration_s"].agg(["count", "min", "median", "mean", "max"]).reindex(USERS)
    dur_by_label.to_csv(OUT / "duration_stats_by_label.csv")
    dur_by_user.to_csv(OUT / "duration_stats_by_user.csv")

    # ---------------- channel stats ----------------
    vals = np.concatenate(channel_chunks, axis=0).astype(np.float64)   # (M, 6)
    channel_stats = {}
    pct = np.percentile(vals, [0.1, 1, 50, 99, 99.9], axis=0)
    for i, ch in enumerate(CHANNELS):
        channel_stats[ch] = {
            "min": int(vals[:, i].min()), "max": int(vals[:, i].max()),
            "mean": round(float(vals[:, i].mean()), 3), "std": round(float(vals[:, i].std()), 3),
            "p0.1": float(pct[0, i]), "p1": float(pct[1, i]), "p50": float(pct[2, i]),
            "p99": float(pct[3, i]), "p99.9": float(pct[4, i]),
            "frac_at_int16_limit": round(float(np.mean((vals[:, i] <= INT16_MIN) | (vals[:, i] >= INT16_MAX))), 8),
            "frac_abs_ge_32000": round(float(np.mean(np.abs(vals[:, i]) >= NEAR_SAT)), 8),
        }
    pd.DataFrame(channel_stats).T.to_csv(OUT / "channel_stats.csv")
    corr = np.corrcoef(vals.T)
    corr_df = pd.DataFrame(corr, index=CHANNELS, columns=CHANNELS)
    corr_df.to_csv(OUT / "channel_correlation.csv")

    # ---------------- motion energy / idle ----------------
    energy_by_label = clips_df.groupby("label")[["gyro_rms_dps", "accel_dyn_rms_g", "mean_accel_g"]].agg(
        ["count", "median", "mean", "max"]).reindex(LABELS)
    energy_by_label.to_csv(OUT / "motion_energy_by_label.csv")

    idle = clips_df[clips_df["label"] == "idle"]
    idle_mean_g = idle["mean_accel_g"]
    idle_stats = {
        "mean_accel_g_min": float(idle_mean_g.min()),
        "mean_accel_g_median": float(idle_mean_g.median()),
        "mean_accel_g_max": float(idle_mean_g.max()),
        "gyro_rms_dps_median": float(idle["gyro_rms_dps"].median()),
        "accel_dyn_rms_g_median": float(idle["accel_dyn_rms_g"].median()),
    }
    idle_vec = {}
    for u in USERS:
        d = idle[idle["user"] == u]
        idle_vec[u] = {
            "n": int(len(d)),
            "mean_accel_vec_g": [round(float(d[f"idle_accel_vec_g_{a}"].mean()), 4) for a in "xyz"],
            "mean_accel_magnitude_of_mean_vec_g": round(float(np.linalg.norm(
                [d[f"idle_accel_vec_g_{a}"].mean() for a in "xyz"])), 4),
        }
    idle_match_meta = (
        abs(idle_stats["mean_accel_g_min"] - meta["idle_mean_accel_g"]["min"]) < 0.002
        and abs(idle_stats["mean_accel_g_median"] - meta["idle_mean_accel_g"]["median"]) < 0.002
        and abs(idle_stats["mean_accel_g_max"] - meta["idle_mean_accel_g"]["max"]) < 0.002
    )

    # ---------------- clip structure (heuristic activity segmentation) ----------------
    non_idle = clips_df[clips_df["label"] != "idle"]
    idle_bad = idle[(idle["active_frac"] > 0.05) | (idle["gyro_rms_dps"] > 20.0)]
    idle_bad.to_csv(OUT / "idle_contaminated.csv", index=False)
    structure = {
        "heuristic": "active sample = |gyro| > 15 dps (audit only); quiet margins = samples before first / after last active sample",
        "by_label": {
            l: {
                "active_frac_q05": round(float(clips_df[clips_df["label"] == l]["active_frac"].quantile(0.05)), 3),
                "active_frac_median": round(float(clips_df[clips_df["label"] == l]["active_frac"].median()), 3),
                "active_frac_q95": round(float(clips_df[clips_df["label"] == l]["active_frac"].quantile(0.95)), 3),
                "quiet_start_median_samples": float(clips_df[clips_df["label"] == l]["quiet_start_samples"].median()),
                "quiet_start_p90_samples": float(clips_df[clips_df["label"] == l]["quiet_start_samples"].quantile(0.9)),
                "quiet_end_median_samples": float(clips_df[clips_df["label"] == l]["quiet_end_samples"].median()),
                "quiet_end_p90_samples": float(clips_df[clips_df["label"] == l]["quiet_end_samples"].quantile(0.9)),
                "quiet_end_max_samples": int(clips_df[clips_df["label"] == l]["quiet_end_samples"].max()),
            } for l in LABELS
        },
        "gesture_clips": {
            "n": int(len(non_idle)),
            "active_frac_min": round(float(non_idle["active_frac"].min()), 3),
            "active_frac_q05": round(float(non_idle["active_frac"].quantile(0.05)), 3),
            "active_frac_median": round(float(non_idle["active_frac"].median()), 3),
            "active_frac_lt_0.5": int((non_idle["active_frac"] < 0.5).sum()),
            "quiet_start_zero": int((non_idle["quiet_start_samples"] == 0).sum()),
            "quiet_end_zero": int((non_idle["quiet_end_samples"] == 0).sum()),
            "quiet_end_ge_104": int((non_idle["quiet_end_samples"] >= 104).sum()),
            "quiet_end_ge_208": int((non_idle["quiet_end_samples"] >= 208).sum()),
            "quiet_end_max_samples": int(non_idle["quiet_end_samples"].max()),
        },
        "idle_clips": {
            "n": int(len(idle)),
            "gyro_rms_gt_10": int((idle["gyro_rms_dps"] > 10).sum()),
            "gyro_rms_gt_20": int((idle["gyro_rms_dps"] > 20).sum()),
            "gyro_rms_gt_50": int((idle["gyro_rms_dps"] > 50).sum()),
            "gyro_rms_gt_100": int((idle["gyro_rms_dps"] > 100).sum()),
            "gyro_rms_gt_20_by_user": {u: int(((idle["user"] == u) & (idle["gyro_rms_dps"] > 20)).sum()) for u in USERS},
            "active_frac_gt_0.05": int((idle["active_frac"] > 0.05).sum()),
            "active_frac_gt_0.05_by_user": {u: int(((idle["user"] == u) & (idle["active_frac"] > 0.05)).sum()) for u in USERS},
            "active_frac_quantiles": {
                q: round(float(idle["active_frac"].quantile(float(q))), 3) for q in ["0.5", "0.75", "0.9", "0.95", "0.99", "1.0"]
            },
            "flagged_count": int(len(idle_bad)),
            "flagged_file": "ml/results/dataset/idle_contaminated.csv",
        },
    }

    saturation = {
        "accel_abs_max_observed": accel_abs_max_global,
        "int16_limit_hits": int(sum(channel_stats[c]["frac_at_int16_limit"] for c in ["ax", "ay", "az"]) > 0),
        "sample_counts_at_or_above": {str(k): int(v) for k, v in near_sat_thr.items()},
        "accel_samples_ge_32000_per_channel": near_sat_ch,
        "clips_with_accel_ge_32000": int((clips_df["near_saturated_samples"] > 0).sum()),
        "clips_with_accel_ge_32000_by_label": {
            l: int(((clips_df["label"] == l) & (clips_df["near_saturated_samples"] > 0)).sum()) for l in LABELS
        },
        "clips_with_accel_eq_32764": len(anomalies["clipped_32764_clips"]),
        "samples_at_32764": int(clips_df["clipped_32764_samples"].sum()),
        "note": "accel full scale +-4 g = +-32768 counts; |accel| repeatedly reaches 32764 in fast gestures (clipping at acquisition)",
    }

    # ---------------- figures ----------------
    # 1. class counts per user
    fig, ax = plt.subplots(figsize=(8, 4.2))
    x = np.arange(len(USERS))
    w = 0.16
    colors = {"circle": "#1f77b4", "idle": "#7f7f7f", "square": "#2ca02c", "stroke": "#d62728", "triangle": "#ff7f0e"}
    for j, l in enumerate(LABELS):
        ax.bar(x + (j - 2) * w, cnt[l].values, width=w, label=l, color=colors[l])
    ax.set_xticks(x, [f"session_{u}" for u in USERS])
    ax.set_ylabel("kept recordings")
    ax.set_title("Kept recordings per user and class (1990 total)")
    ax.legend(ncol=5, fontsize=8, frameon=False, loc="upper center", bbox_to_anchor=(0.5, -0.1))
    ax.set_ylim(0, 110)
    fig.tight_layout()
    fig.savefig(OUT / "class_counts.png", dpi=150)
    plt.close(fig)

    # 2. duration distribution per class
    fig, ax = plt.subplots(figsize=(8, 4))
    data = [clips_df[clips_df["label"] == l]["duration_s"].values for l in LABELS]
    bp = ax.boxplot(data, tick_labels=LABELS, showfliers=False, patch_artist=True)
    for patch, l in zip(bp["boxes"], LABELS):
        patch.set_facecolor(colors[l])
        patch.set_alpha(0.6)
    ax.set_ylabel("clip duration [s]")
    ax.set_title("Clip duration by class (box = IQR, whiskers = 5-95%)")
    ax.grid(axis="y", alpha=0.3)
    fig.tight_layout()
    fig.savefig(OUT / "duration_hist.png", dpi=150)
    plt.close(fig)

    # 3. example traces: one john recording per class, closest to median duration
    fig, axes = plt.subplots(len(LABELS), 2, figsize=(11, 12), sharex=False)
    for row_i, l in enumerate(LABELS):
        cand = clips_df[(clips_df["user"] == "john") & (clips_df["label"] == l)]
        med = cand["duration_s"].median()
        pick = cand.iloc[(cand["duration_s"] - med).abs().argsort().iloc[0]]
        arr = read_clip(DATA / pick["output"])
        t = arr[:, 0]
        g = arr[:, 2:5] * GYRO_DPS_PER_COUNT
        a = arr[:, 5:8] / ACCEL_COUNTS_PER_G
        axg, axa = axes[row_i]
        for k, c in enumerate(["#1f77b4", "#2ca02c", "#d62728"]):
            axg.plot(t, g[:, k], lw=0.9, color=c, label=["gx", "gy", "gz"][k])
            axa.plot(t, a[:, k], lw=0.9, color=c, label=["ax", "ay", "az"][k])
        axg.set_ylabel("gyro [dps]")
        axa.set_ylabel("accel [g]")
        axg.set_title(f"{l}: {pick['output']} (n={int(pick['n_samples'])})", fontsize=9)
        if row_i == 0:
            axg.legend(fontsize=7, ncol=3, loc="upper right")
            axa.legend(fontsize=7, ncol=3, loc="upper right")
        if row_i == len(LABELS) - 1:
            axg.set_xlabel("time [s]")
            axa.set_xlabel("time [s]")
    fig.suptitle("Example recordings (session_john, raw int16 converted to physical units)")
    fig.tight_layout()
    fig.savefig(OUT / "example_traces.png", dpi=150)
    plt.close(fig)

    # 4. motion energy per class
    fig, axes = plt.subplots(1, 2, figsize=(10, 4))
    data_g = [clips_df[clips_df["label"] == l]["gyro_rms_dps"].values for l in LABELS]
    data_a = [clips_df[clips_df["label"] == l]["accel_dyn_rms_g"].values for l in LABELS]
    for ax, data, ylabel, title in [
        (axes[0], data_g, "gyro RMS [dps]", "Rotational activity"),
        (axes[1], data_a, "accel dynamic RMS [g]", "Linear dynamic activity (mean removed)"),
    ]:
        bp = ax.boxplot(data, tick_labels=LABELS, showfliers=False, patch_artist=True, showmeans=True)
        for patch, l in zip(bp["boxes"], LABELS):
            patch.set_facecolor(colors[l])
            patch.set_alpha(0.6)
        ax.set_ylabel(ylabel)
        ax.set_title(title)
        ax.grid(axis="y", alpha=0.3)
        ax.tick_params(axis="x", rotation=20)
    fig.tight_layout()
    fig.savefig(OUT / "motion_energy.png", dpi=150)
    plt.close(fig)

    # 5. active fraction per class (heuristic |gyro| > 15 dps)
    fig, ax = plt.subplots(figsize=(8, 4))
    data_af = [clips_df[clips_df["label"] == l]["active_frac"].values for l in LABELS]
    bp = ax.boxplot(data_af, tick_labels=LABELS, showfliers=True, patch_artist=True, showmeans=True,
                    flierprops=dict(marker=".", markersize=3, alpha=0.5))
    for patch, l in zip(bp["boxes"], LABELS):
        patch.set_facecolor(colors[l])
        patch.set_alpha(0.6)
    ax.set_ylabel("fraction of samples with |gyro| > 15 dps")
    ax.set_title("Activity fraction per class (audit heuristic; idle outliers = motion in idle clips)")
    ax.grid(axis="y", alpha=0.3)
    fig.tight_layout()
    fig.savefig(OUT / "active_fraction.png", dpi=150)
    plt.close(fig)

    # 6. activity profiles of representative clips
    examples = [
        ("session_chris/idle/idle_076.csv", "clean idle"),
        ("session_igor/idle/idle_066.csv", "contaminated idle"),
        ("session_john/circle/circle_001.csv", "typical gesture"),
        ("session_chris/circle/circle_059.csv", "gesture + long quiet tail"),
    ]
    fig, axes = plt.subplots(len(examples), 1, figsize=(11, 9), sharex=False)
    for ax, (rel, desc) in zip(axes, examples):
        arr = read_clip(DATA / rel)
        t = arr[:, 0]
        gm = np.linalg.norm(arr[:, 2:5], axis=1) * GYRO_DPS_PER_COUNT
        w = max(1, int(round(0.25 / STEP_NOMINAL_S)))
        k = len(gm) // w
        rms_t = t[:k * w].reshape(k, w).mean(axis=1)
        rms_v = np.sqrt((gm[:k * w].reshape(k, w) ** 2).mean(axis=1))
        ax.plot(t, gm, lw=0.5, color="#bbbbbb", label="|gyro|")
        ax.plot(rms_t, rms_v, lw=1.5, color="#1f77b4", label="0.25 s RMS")
        ax.axhline(ACTIVE_GYRO_DPS, color="#d62728", ls="--", lw=1, label="15 dps heuristic")
        ax.set_ylabel("dps")
        ax.set_title(f"{desc}: {rel}", fontsize=9)
        ax.legend(fontsize=7, loc="upper right", ncol=3)
        ax.set_xlabel("time [s]")
    fig.suptitle("Gyro magnitude profiles: idle contamination and quiet margins")
    fig.tight_layout()
    fig.savefig(OUT / "activity_profiles.png", dpi=150)
    plt.close(fig)

    # ---------------- checks + JSON ----------------
    anomaly_counts = {k: len(v) for k, v in anomalies.items() if k != "duplicate_groups"}
    anomaly_counts["duplicates"] = len(anomalies["duplicate_groups"])
    n_clips = len(clips_df)
    total_rows = int(clips_df["n_samples"].sum())
    total_dur = float(clips_df["duration_s"].sum())

    audit = {
        "dataset": "dataset/dataset_converted (v2 converter)",
        "manifest": {
            "files_in": int(len(manifest)), "kept": int(len(kept_rows)), "skipped": int(len(skipped_rows)),
            "skipped_status_counts": skipped_rows["status"].value_counts().to_dict(),
            "dropped_rows": int(manifest["dropped_rows"].sum()),
        },
        "files_on_disk": len(disk_files),
        "missing_from_disk": missing_from_disk,
        "extra_on_disk": extra_on_disk,
        "counts": {"per_user_label": counts_dict, "matches_meta": bool(counts_match_meta)},
        "rows": {
            "total": total_rows, "per_clip_min": int(clips_df["n_samples"].min()),
            "per_clip_median": float(clips_df["n_samples"].median()),
            "per_clip_max": int(clips_df["n_samples"].max()),
            "total_duration_s": round(total_dur, 2),
        },
        "duration_s": {
            "min": float(dur_stats["min"]), "median": float(dur_stats["50%"]),
            "mean": float(dur_stats["mean"]), "max": float(dur_stats["max"]),
            "p05": float(dur_stats["5%"]), "p95": float(dur_stats["95%"]),
        },
        "time_column": {
            "format": "synthetic, time = seq * 9615 us",
            "header_interval_s": STEP_NOMINAL_S,
            "unique_diffs_s": sorted(unique_steps)[:10],
            "n_unique_diffs": len(unique_steps),
            "max_deviation_from_9615us_s": max_time_dev,
            "note": "real acquisition rate ~102 Hz per converter notes; not recoverable from timestamps",
        },
        "seq": {"contiguous_all": anomaly_counts["seq_gaps"] == 0, "files_with_gaps": anomaly_counts["seq_gaps"]},
        "units": {
            "accel_counts_per_g": ACCEL_COUNTS_PER_G, "accel_full_scale_g": 4.0,
            "gyro_dps_per_count": GYRO_DPS_PER_COUNT, "gyro_full_scale_dps": 500.0,
            "source": "meta.json (converter v2): gyro rescaled from +-250 dps to +-500 dps",
        },
        "channel_order_in_csv": CHANNELS,
        "channel_stats": channel_stats,
        "structure": structure,
        "saturation": saturation,
        "channel_correlation": {a: {b: round(float(corr_df.loc[a, b]), 4) for b in CHANNELS} for a in CHANNELS},
        "activity": {
            "by_label_median": {
                l: {
                    "gyro_rms_dps": round(float(clips_df[clips_df["label"] == l]["gyro_rms_dps"].median()), 3),
                    "accel_dyn_rms_g": round(float(clips_df[clips_df["label"] == l]["accel_dyn_rms_g"].median()), 4),
                } for l in LABELS
            },
            "idle": idle_stats,
            "idle_matches_meta": bool(idle_match_meta),
            "idle_mean_accel_vector_by_user": idle_vec,
        },
        "anomalies": {
            "counts": anomaly_counts,
            "manifest_skipped": skipped_rows[["source", "user", "label", "samples", "status"]].to_dict("records"),
            "details": {k: v for k, v in anomalies.items() if k != "stdout"},
        },
        "checks": {
            "files_on_disk_eq_manifest_kept": len(disk_files) == len(kept_rows),
            "no_missing_or_extra_files": not missing_from_disk and not extra_on_disk,
            "counts_match_meta": bool(counts_match_meta),
            "samples_match_manifest": anomaly_counts["row_count_mismatch"] == 0,
            "seq_contiguous_all": anomaly_counts["seq_gaps"] == 0,
            "time_grid_consistent": anomaly_counts["time_grid_mismatch"] == 0 and anomaly_counts["time_not_monotonic"] == 0,
            "all_values_int16": anomaly_counts["out_of_int16"] == 0,
            "no_parse_errors": anomaly_counts["parse_errors"] == 0,
            "idle_matches_meta": bool(idle_match_meta),
            "glitches_256_match_meta": int(clips_df["glitches_256"].sum()) == int(meta["glitches_256_total"]),
        },
    }
    (OUT / "audit.json").write_text(json.dumps(r(audit), indent=2))

    print(f"clips={n_clips} rows={total_rows} duration={total_dur:.1f}s")
    print("counts per user x label:")
    print(cnt)
    print(f"rows/clip min/median/max: {audit['rows']['per_clip_min']}/"
          f"{audit['rows']['per_clip_median']:.0f}/{audit['rows']['per_clip_max']}")
    print(f"duration s min/median/mean/max: {dur_stats['min']:.2f}/{dur_stats['50%']:.2f}/"
          f"{dur_stats['mean']:.2f}/{dur_stats['max']:.2f}")
    print(f"time diffs: n_unique={len(unique_steps)} max_dev={max_time_dev:.2e}s")
    print("activity medians by label:")
    for l in LABELS:
        print(f"  {l:8s} gyro_rms={audit['activity']['by_label_median'][l]['gyro_rms_dps']:8.2f} dps  "
              f"accel_dyn={audit['activity']['by_label_median'][l]['accel_dyn_rms_g']:.4f} g")
    print(f"idle |accel| g min/median/max: {idle_stats['mean_accel_g_min']:.3f}/"
          f"{idle_stats['mean_accel_g_median']:.3f}/{idle_stats['mean_accel_g_max']:.3f} "
          f"(meta match: {idle_match_meta})")
    print("idle mean accel vector [g] per user:")
    for u in USERS:
        print(f"  {u:7s} {idle_vec[u]['mean_accel_vec_g']} |vec|={idle_vec[u]['mean_accel_magnitude_of_mean_vec_g']}")
    print("idle flagged (active_frac>5% or gyro_rms>20 dps):", len(idle_bad),
          "by user:", idle_bad.groupby("user").size().to_dict())
    print("gesture quiet_end >= 1 s:", structure["gesture_clips"]["quiet_end_ge_104"],
          "of", structure["gesture_clips"]["n"], "max tail samples:", structure["gesture_clips"]["quiet_end_max_samples"])
    print("accel >= thresholds:", near_sat_thr, "| clips with >=32000:", saturation["clips_with_accel_ge_32000"],
          "| clips at 32764:", saturation["clips_with_accel_eq_32764"])
    print("anomaly counts:", anomaly_counts)
    print("checks:", audit["checks"])
    print("saturation samples per channel:",
          {ch: channel_stats[ch]["frac_at_int16_limit"] for ch in CHANNELS})
    print(f"audit written to {OUT/'audit.json'}")


if __name__ == "__main__":
    main()
