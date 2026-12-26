#!/usr/bin/env python3
"""Build the dataset protocol artifacts (Phase 1, substep 1.2; protocol v1.1).

Applies the protocol implemented in ml/data.py to the converted dataset plus
the own recorded train_pool sessions (dataset/dataset_recorded/session_ruben,
session_aitor) and writes the frozen artifacts:

  ml/splits.json                       recording-level split + excluded idle clips
  ml/norm_stats.json                   train-only per-condition normalization stats
  ml/results/data/window_plan.csv      per-recording active interval + window count
  ml/results/data/windows.csv          every window (id, start, padding, split, label)
  ml/results/data/excluded_idle.csv    idle recordings removed by the label-quality rule
  ml/results/data/class_counts_split.csv
  ml/results/data/window_counts.csv
  ml/results/data/protocol_summary.json
  ml/results/data/window_placement.png, window_examples.png, class_counts_split.png

Condition-dependent parts (normalization statistics, normalized window
examples) are built for every condition that ml/data.py can apply: 'raw'
always; 'fir' and 'iir' are added automatically once ml/filters.py exists
(substep 1.3).  Conditions that are not yet available are skipped with a
notice and omitted from ml/norm_stats.json.

Usage: .venv/bin/python ml/build_data.py
"""
from __future__ import annotations

import sys
from collections import Counter
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import data as D  # noqa: E402


def pick_examples(kept_df: pd.DataFrame) -> dict:
    """Deterministic example recording per class from the training split."""
    out = {}
    train = kept_df[kept_df.split == "train"]
    for lab in D.LABELS:
        sub = train[train.label == lab]
        if lab == "idle":
            key = "n_samples"
            target = sub[key].median()
        else:
            key = "active_span"
            target = sub[key].median()
        sub = sub.assign(_d=(sub[key] - target).abs()).sort_values(["_d", "id"])
        out[lab] = sub.iloc[0]["id"]
    return out


def main():
    D.RESULTS_DIR.mkdir(parents=True, exist_ok=True)

    # ---- 1. classify recordings (idle label-quality rule, activity) -------
    rec_rows, excluded, counts_cache = [], [], {}
    for info in D.list_files():
        counts = D.load_counts(info["path"])
        rid = info["id"]
        counts_cache[rid] = counts
        n = int(counts.shape[0])
        rec = {"id": rid, "user": info["user"], "source": info["source"],
               "label": info["label"], "label_index": info["label_index"],
               "split": info["split"], "n_samples": n,
               "active_start": None, "active_end": None, "active_span": None,
               "active_fallback": False}
        if info["label"] == "idle":
            keep, af, grms = D.idle_is_valid(counts)
            rec.update(keep=bool(keep), active_frac=af, gyro_rms_dps=grms)
            if not keep:
                excluded.append({"id": rid, "user": info["user"], "source": info["source"],
                                 "split": info["split"], "n_samples": n,
                                 "active_frac": af, "gyro_rms_dps": grms})
        else:
            a, b = D.active_interval(counts)
            fallback = a is None
            if fallback:
                a, b = 0, n
            rec.update(keep=True, active_frac=None, gyro_rms_dps=None,
                       active_start=int(a), active_end=int(b),
                       active_span=int(b - a), active_fallback=bool(fallback))
        rec_rows.append(rec)

    rec_df = pd.DataFrame(rec_rows)
    kept_df = rec_df[rec_df.keep].reset_index(drop=True)
    excl_df = pd.DataFrame(excluded)
    excl_df.to_csv(D.RESULTS_DIR / "excluded_idle.csv", index=False)

    # ---- 2. window plan for every kept recording --------------------------
    plan_rows, windows_rows = [], []
    n_fallback = 0
    for r in kept_df.itertuples(index=False):
        counts = counts_cache[r.id]
        plan = D.window_plan(counts, r.label)
        assert bool(plan["active_fallback"]) == bool(r.active_fallback)
        if r.label != "idle":
            assert plan["active_start"] == r.active_start and plan["active_end"] == r.active_end
        n_fallback += int(plan["active_fallback"])
        starts = plan["starts"]
        pad_total = 0
        for k, s in enumerate(starts):
            pl, pr = D.padding_amounts(int(r.n_samples), int(s), D.WINDOW)
            pad_total += pl + pr
            windows_rows.append({
                "window_id": f"{r.id}#{k:02d}", "recording_id": r.id, "user": r.user,
                "source": r.source, "split": r.split, "label": r.label,
                "label_index": int(r.label_index),
                "window_index": k, "start": int(s), "n_padded_left": int(pl),
                "n_padded_right": int(pr), "padded": int(pl + pr > 0),
            })
        plan_rows.append({
            "recording_id": r.id, "user": r.user, "source": r.source,
            "split": r.split, "label": r.label,
            "n_samples": int(r.n_samples), "active_start": plan["active_start"],
            "active_end": plan["active_end"], "active_span": r.active_span,
            "active_fallback": bool(plan["active_fallback"]), "n_windows": len(starts),
            "first_start": int(starts[0]) if starts else None,
            "last_start": int(starts[-1]) if starts else None,
            "padded_samples_total": int(pad_total),
        })

    plan_df = pd.DataFrame(plan_rows)
    win_df = pd.DataFrame(windows_rows)
    plan_df.to_csv(D.RESULTS_DIR / "window_plan.csv", index=False)
    win_df.to_csv(D.RESULTS_DIR / "windows.csv", index=False)

    # ---- 3. counts tables --------------------------------------------------
    cnt_rows = []
    for split in ["train", "val", "test"]:
        for lab in D.LABELS:
            all_n = int(((rec_df.split == split) & (rec_df.label == lab)).sum())
            kept_n = int(((kept_df.split == split) & (kept_df.label == lab)).sum())
            nwin = int(((win_df.split == split) & (win_df.label == lab)).sum())
            nwin_pad = int(((win_df.split == split) & (win_df.label == lab) & (win_df.padded == 1)).sum())
            cnt_rows.append({"split": split, "label": lab, "n_recordings_all": all_n,
                             "n_recordings_kept": kept_n, "n_windows": nwin,
                             "n_windows_padded": nwin_pad})
    cnt_df = pd.DataFrame(cnt_rows)
    cnt_df.to_csv(D.RESULTS_DIR / "class_counts_split.csv", index=False)
    win_df.groupby(["split", "label"]).size().reset_index(name="n_windows").to_csv(
        D.RESULTS_DIR / "window_counts.csv", index=False)

    # ---- 4. splits.json ---------------------------------------------------
    recordings_split = {}
    for split in ["train", "val", "test"]:
        recordings_split[split] = {}
        for lab in D.LABELS:
            ids = sorted(kept_df[(kept_df.split == split) & (kept_df.label == lab)]["id"].tolist())
            recordings_split[split][lab] = ids
    splits_doc = {
        "protocol_version": D.PROTOCOL_VERSION,
        "description": "Recording-level, user-wise split of dataset/dataset_converted "
                       "(john, blanka, chris, igor) plus the protocol v1.1 own recorded "
                       "train_pool sessions in dataset/dataset_recorded (session_ruben, "
                       "session_aitor), which are added to train only. A recording lies "
                       "entirely in one split; whole users are held out. Recorded "
                       "own_test sessions are not included.",
        "split_by_user": D.SPLIT_BY_USER,
        "converted_users": D.CONVERTED_USERS,
        "recorded_train_users": D.RECORDED_TRAIN_USERS,
        "sources": {
            "converted": "dataset/dataset_converted",
            "recorded_train_pool": "dataset/dataset_recorded (sessions with role=train_pool only)",
        },
        "idle_label_quality_rule": {
            "criterion": "active_fraction <= max_active_frac",
            "active_sample": "|gyro| > active_gyro_dps (per sample)",
            "active_gyro_dps": D.ACTIVE_GYRO_DPS,
            "max_active_frac": D.IDLE_MAX_ACTIVE_FRAC,
            "n_idle_total": int((rec_df.label == "idle").sum()),
            "n_idle_excluded": len(excluded),
            "n_idle_kept": int((rec_df.label == "idle").sum()) - len(excluded),
        },
        "counts": {
            split: {
                "recordings": {lab: len(recordings_split[split][lab]) for lab in D.LABELS},
                "recordings_total": int(sum(len(v) for v in recordings_split[split].values())),
                "windows": int((win_df.split == split).sum()),
            } for split in ["train", "val", "test"]
        },
        "totals": {
            "n_recordings_total": int(len(rec_df)),
            "n_recordings_kept": int(len(kept_df)),
            "n_excluded_idle": len(excluded),
            "n_windows": int(len(win_df)),
            "n_recordings_kept_converted": int((kept_df.source == "converted").sum()),
            "n_recordings_kept_recorded_train_pool": int((kept_df.source == "recorded").sum()),
            "n_windows_converted": int((win_df.source == "converted").sum()),
            "n_windows_recorded_train_pool": int((win_df.source == "recorded").sum()),
        },
        "recordings": recordings_split,
        "excluded_idle": sorted(x["id"] for x in excluded),
    }
    D.write_json(D.SPLITS_PATH, splits_doc)

    # ---- 5. normalization statistics per available condition --------------
    norm_path = D.NORM_PATH
    norm_doc = {
        "protocol_version": D.PROTOCOL_VERSION,
        "channel_order": D.CHANNELS,
        "units": {"gx": "dps", "gy": "dps", "gz": "dps", "ax": "g", "ay": "g", "az": "g"},
        "fit_split": "train",
        "fit_users": D.SPLIT_BY_USER["train"],
        "fit_users_converted": ["john", "blanka"],
        "fit_users_recorded_train_pool": D.RECORDED_TRAIN_USERS,
        "fit_samples": "training recordings only, after condition filtering; gesture recordings: "
                       "active interval [active_start, active_end); idle recordings: whole clip",
        "normalization": "x_norm = (x - mean) / std per channel, applied after filtering and "
                         "before windowing (and before SNN spike encoding)",
        "conditions": {},
    }
    conditions_built = []
    examples = pick_examples(kept_df)
    example_arrays = {}
    for cond in D.CONDITIONS:
        try:
            example_signals = {}
            signals = []
            for r in kept_df[kept_df.split == "train"].itertuples(index=False):
                x = D.apply_condition(counts_cache[r.id], cond)
                plan = ({"active_start": int(r.active_start), "active_end": int(r.active_end)}
                        if r.label != "idle" else None)
                signals.append(D.protocol_samples(x, r.label, plan))
                if r.id in examples.values():
                    example_signals[r.id] = (x, plan)
        except NotImplementedError as exc:
            print(f"[skip] condition {cond!r}: {exc}")
            continue
        stats = D.fit_norm_stats(signals)
        stats["n_recordings"] = int(len(signals))
        norm_train = np.concatenate(signals, axis=0)
        norm_train = D.normalize(norm_train, stats)
        stats["train_normalized_mean"] = [float(v) for v in norm_train.mean(axis=0)]
        stats["train_normalized_std"] = [float(v) for v in norm_train.std(axis=0)]

        # windows of the training split: normalized value range (for later fixed-point design)
        wmin, wmax = [], []
        for r in kept_df[kept_df.split == "train"].itertuples(index=False):
            x = D.apply_condition(counts_cache[r.id], cond)
            plan = D.window_plan(counts_cache[r.id], r.label)
            w = D.extract_windows(D.normalize(x, stats), plan["starts"])
            if w.shape[0]:
                wmin.append(float(w.min()))
                wmax.append(float(w.max()))
        stats["train_window_z_min"] = min(wmin) if wmin else None
        stats["train_window_z_max"] = max(wmax) if wmax else None
        norm_doc["conditions"][cond] = stats
        conditions_built.append(cond)

        # example normalized windows for the figure (first window of each example recording)
        for lab, rid in examples.items():
            x, plan = example_signals[rid]
            starts = D.window_plan(counts_cache[rid], lab)["starts"]
            xn = D.normalize(x, stats)
            example_arrays[(cond, lab)] = {
                "id": rid, "signal_norm": xn, "signal": x, "plan": plan, "starts": starts,
                "windows": D.extract_windows(xn, starts), "stats": stats}
        print(f"[cond {cond}] norm stats fitted on {stats['n_samples']} samples "
              f"from {stats['n_recordings']} train recordings; "
              f"window z range [{stats['train_window_z_min']:.2f}, {stats['train_window_z_max']:.2f}]")
    D.write_json(norm_path, norm_doc)

    # ---- 6. figures -------------------------------------------------------
    # (a) window placement: example recording per class
    fig, axes = plt.subplots(5, 1, figsize=(11, 12))
    for ax, lab in zip(axes, D.LABELS):
        counts = counts_cache[examples[lab]]
        g = D.gyro_magnitude_dps(counts)
        t = np.arange(len(g)) / D.FS_HZ
        plan = D.window_plan(counts, lab)
        ax.plot(t, g, lw=0.7, color="tab:blue")
        ax.axhline(D.ACTIVE_GYRO_DPS, color="gray", ls=":", lw=0.8)
        if lab != "idle":
            ax.axvspan(plan["active_start"] / D.FS_HZ, plan["active_end"] / D.FS_HZ,
                       color="tab:green", alpha=0.15)
            ax.text(0.005, 0.93, f"active interval {plan['active_start']}-{plan['active_end']}",
                    transform=ax.transAxes, fontsize=8, color="tab:green")
        for s in plan["starts"]:
            ax.axvline(s / D.FS_HZ, color="tab:orange", lw=0.6, alpha=0.7)
            ax.axvline((s + D.WINDOW) / D.FS_HZ, color="tab:red", lw=0.6, alpha=0.7)
        ax.set_ylabel("|gyro| [dps]")
        ax.set_title(f"{lab}: {examples[lab]}  ({plan['starts'].__len__()} window(s); "
                     f"orange=start, red=end of W={D.WINDOW})", fontsize=9)
        ax.set_xlim(0, t[-1])
    axes[-1].set_xlabel("time [s] (nominal 104 Hz grid)")
    fig.suptitle("Protocol: active intervals (green) and window placement, raw gyro magnitude")
    fig.tight_layout()
    fig.savefig(D.RESULTS_DIR / "window_placement.png", dpi=130)
    plt.close(fig)

    # (b) normalized window examples (raw condition if available, else first)
    fig_cond = "raw" if ("raw" in conditions_built) else (conditions_built[0] if conditions_built else None)
    if fig_cond is not None:
        fig, axes = plt.subplots(len(D.LABELS), 1, figsize=(11, 10))
        for ax, lab in zip(axes, D.LABELS):
            ea = example_arrays[(fig_cond, lab)]
            w = ea["windows"][0].T  # (6, W)
            im = ax.imshow(w, aspect="auto", cmap="RdBu_r", vmin=-3, vmax=3,
                           extent=[0, D.WINDOW, 6, 0])
            ax.set_yticks(np.arange(6) + 0.5)
            ax.set_yticklabels(D.CHANNELS, fontsize=7)
            ax.set_title(f"{lab} - {ea['id']} (window 0 of {ea['windows'].shape[0]}, "
                         f"{fig_cond} input, z-scored)", fontsize=9)
            fig.colorbar(im, ax=ax, pad=0.01, fraction=0.025)
        axes[-1].set_xlabel(f"sample in window (W={D.WINDOW}, {D.WINDOW / D.FS_HZ:.2f} s)")
        fig.suptitle("Example normalized input windows (canonical channel order)")
        fig.tight_layout()
        fig.savefig(D.RESULTS_DIR / "window_examples.png", dpi=130)
        plt.close(fig)

    # (c) kept recording counts by split/class
    fig, ax = plt.subplots(figsize=(8, 4))
    width = 0.26
    x = np.arange(len(D.LABELS))
    for i, split in enumerate(["train", "val", "test"]):
        vals = [int(((kept_df.split == split) & (kept_df.label == lab)).sum()) for lab in D.LABELS]
        ax.bar(x + (i - 1) * width, vals, width, label=split)
    ax.set_xticks(x)
    ax.set_xticklabels(D.LABELS)
    ax.set_ylabel("kept recordings")
    ax.set_title("Protocol split: kept recordings per class and split (user-wise)")
    ax.legend()
    ax.grid(axis="y", alpha=0.3)
    fig.tight_layout()
    fig.savefig(D.RESULTS_DIR / "class_counts_split.png", dpi=130)
    plt.close(fig)

    # ---- 7. summary JSON --------------------------------------------------
    summary = {
        "protocol_version": D.PROTOCOL_VERSION,
        "protocol_scope": "converted users john/blanka/chris/igor plus own recorded "
                          "train_pool sessions (dataset_recorded/session_ruben, session_aitor) "
                          "in train only; val chris and test igor unchanged; own_test excluded",
        "converted_users": D.CONVERTED_USERS,
        "recorded_train_users": D.RECORDED_TRAIN_USERS,
        "constants": {
            "fs_hz": D.FS_HZ, "channel_order": D.CHANNELS,
            "accel_counts_per_g": D.ACCEL_COUNTS_PER_G,
            "gyro_dps_per_count": D.GYRO_DPS_PER_COUNT,
            "active_gyro_dps": D.ACTIVE_GYRO_DPS,
            "active_smooth_samples": D.ACTIVE_SMOOTH_SAMPLES,
            "idle_max_active_frac": D.IDLE_MAX_ACTIVE_FRAC,
            "window": D.WINDOW, "window_s": round(D.WINDOW / D.FS_HZ, 4),
            "hop": D.HOP, "hop_s": round(D.HOP / D.FS_HZ, 4),
            "overlap_frac": round(1.0 - D.HOP / D.WINDOW, 4),
            "update_rate_hz": round(D.FS_HZ / D.HOP, 3),
        },
        "recordings": {
            "total": int(len(rec_df)),
            "kept": int(len(kept_df)),
            "excluded_idle": int(len(excluded)),
            "excluded_idle_by_user": dict(Counter(x["user"] for x in excluded)),
            "active_fallback_gesture_recordings": int(n_fallback),
            "kept_by_split_label": cnt_df.pivot(index="label", columns="split", values="n_recordings_kept")
                                      .to_dict(),
            "kept_by_source": dict(kept_df.groupby("source").size()),
            "windows_by_source": dict(win_df.groupby("source").size()),
            "windows_by_split_label": cnt_df.pivot(index="label", columns="split", values="n_windows")
                                         .to_dict(),
            "windows_total": int(len(win_df)),
            "windows_padded": int(win_df.padded.sum()),
            "recordings_with_padding": int(plan_df.padded_samples_total.gt(0).sum()),
        },
        "normalization_conditions_built": conditions_built,
        "example_recordings": examples,
        "files": {
            "splits": "ml/splits.json", "norm_stats": "ml/norm_stats.json",
            "window_plan": "ml/results/data/window_plan.csv",
            "windows": "ml/results/data/windows.csv",
            "excluded_idle": "ml/results/data/excluded_idle.csv",
            "class_counts_split": "ml/results/data/class_counts_split.csv",
            "window_analysis": "ml/results/data/window_analysis.json",
        },
    }
    D.write_json(D.RESULTS_DIR / "protocol_summary.json", summary)

    # ---- console summary --------------------------------------------------
    print("\nKept recordings by split and label:")
    print(cnt_df.pivot(index="label", columns="split", values="n_recordings_kept").reindex(D.LABELS).to_string())
    print("\nWindows by split and label:")
    print(cnt_df.pivot(index="label", columns="split", values="n_windows").reindex(D.LABELS).to_string())
    print("\nWindows total:", len(win_df), " padded windows:", int(win_df.padded.sum()),
          " recordings with padding:", int(plan_df.padded_samples_total.gt(0).sum()))
    print("Excluded idle by user:", dict(Counter(x["user"] for x in excluded)))
    print("Gesture active-interval fallbacks:", n_fallback)
    print("Conditions built:", conditions_built)
    print("\nExample recordings:", examples)


if __name__ == "__main__":
    main()
