#!/usr/bin/env python3
"""Window-length and hop analysis (Phase 1, substep 1.2).

Produces the statistics used to choose WINDOW and HOP in ml/data.py:
for each candidate window length W, how much of a gesture's active span fits
inside one window, how many recordings are shorter than W (and therefore
need mirror padding), and how many windows per recording are produced with
the windowing rules of ml/data.py.  Also compares hop candidates at the
chosen window length.

Outputs (under ml/results/data/):
  window_analysis.csv   candidate table (one row per W and label + 'all')
  window_analysis.json  full results incl. chosen constants and criteria
  window_candidates.png coverage and padding vs window length

Usage: .venv/bin/python ml/window_analysis.py
"""
from __future__ import annotations

import sys
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import data as D  # noqa: E402


def main():
    D.RESULTS_DIR.mkdir(parents=True, exist_ok=True)

    recs = []
    for info in D.list_files():
        counts = D.load_counts(info["path"])
        n = int(counts.shape[0])
        keep = True
        if info["label"] == "idle":
            keep, af, grms = D.idle_is_valid(counts)
            span = None
        else:
            a, b = D.active_interval(counts)
            span = None if a is None else b - a
        recs.append({"id": info["id"], "user": info["user"], "label": info["label"],
                     "split": info["split"], "n": n, "keep": bool(keep), "span": span})
    df = pd.DataFrame(recs)
    kept = df[df.keep].reset_index(drop=True)
    gest = kept[kept.label != "idle"]
    print(f"recordings: {len(df)}, kept: {len(kept)}, excluded idle: {len(df) - len(kept)}")
    assert gest.span.notna().all(), "gesture recording without active interval"

    # ---- candidate window length table -----------------------------------
    rows = []
    for W in D.WINDOW_CANDIDATES:
        # gesture-only metrics per class and overall
        for lab in D.LABELS:
            if lab == "idle":
                sub = kept[kept.label == "idle"]
                cov = np.nan
                frac_multi = np.nan
            else:
                sub = gest[gest.label == lab]
                cov = float(np.minimum(1.0, W / sub.span).mean())
                frac_multi = float((sub.span > W).mean())
            rows.append({"W": W, "label": lab, "n_recordings": len(sub),
                         "mean_span_coverage": round(cov, 4) if cov == cov else None,
                         "frac_span_gt_W": round(frac_multi, 4) if frac_multi == frac_multi else None,
                         "frac_n_lt_W": round(float((sub.n < W).mean()), 4),
                         "n_recordings_n_lt_W": int((sub.n < W).sum())})
    tab = pd.DataFrame(rows)

    # windows per recording require the real start positions (the active
    # interval start is only known from the signal, and the window count
    # depends on active_start and the end-alignment); recompute with
    # ml/data.py window_plan for every candidate W and for the hop candidates.
    cache = {}

    def load_signal(rid):
        if rid not in cache:
            cache[rid] = D.load_counts(D.recording_path(rid))
        return cache[rid]

    # candidate window-length summary for the chosen hop
    plan_cache = {}
    for W in D.WINDOW_CANDIDATES:
        nwin_all, nwin_split = [], {"train": 0, "val": 0, "test": 0}
        padded_all = 0
        for r in kept.itertuples(index=False):
            counts = load_signal(r.id)
            plan = D.window_plan(counts, r.label, window=W, hop=D.HOP)
            starts = plan["starts"]
            nwin_all.append(len(starts))
            nwin_split[r.split] += len(starts)
            if any(sum(D.padding_amounts(int(r.n), s, W)) > 0 for s in starts):
                padded_all += 1
        plan_cache[W] = {"n_windows_total": int(sum(nwin_all)),
                         "n_windows_by_split": nwin_split,
                         "mean_windows_per_recording": round(float(np.mean(nwin_all)), 3),
                         "n_padded_recordings": int(padded_all),
                         "frac_padded_recordings": round(padded_all / len(kept), 4)}
        m = tab["W"] == W
        tab.loc[m, "n_windows_total"] = int(sum(nwin_all))
        tab.loc[m, "mean_windows_per_recording"] = round(float(np.mean(nwin_all)), 3)
        tab.loc[m, "n_padded_recordings"] = int(padded_all)
        tab.loc[m, "frac_padded_recordings"] = round(padded_all / len(kept), 4)

    # overall gesture coverage per W (all gesture classes, equal weight)
    gest_cov = []
    for W in D.WINDOW_CANDIDATES:
        sub = tab[(tab.W == W) & (tab.label != "idle")]
        w = sub.n_recordings.values
        c = sub.mean_span_coverage.values.astype(float)
        gest_cov.append({
            "W": W,
            "window_s": round(W / D.FS_HZ, 3),
            "gesture_mean_span_coverage": round(float(np.sum(c * w) / np.sum(w)), 4),
            "gesture_frac_span_gt_W": round(float(np.sum(sub.frac_span_gt_W.values * w) / np.sum(w)), 4),
            "gesture_frac_n_lt_W": round(float(np.sum(sub.frac_n_lt_W.values * w) / np.sum(w)), 4),
            "n_windows_total": plan_cache[W]["n_windows_total"],
            "n_windows_train": plan_cache[W]["n_windows_by_split"]["train"],
            "n_windows_val": plan_cache[W]["n_windows_by_split"]["val"],
            "n_windows_test": plan_cache[W]["n_windows_by_split"]["test"],
            "n_padded_recordings": plan_cache[W]["n_padded_recordings"],
            "frac_padded_recordings": plan_cache[W]["frac_padded_recordings"],
            "mean_windows_per_recording": plan_cache[W]["mean_windows_per_recording"],
            "relative_compute_cost_W": round(W / D.WINDOW, 3),
        })

    # ---- hop candidates at the chosen window length ----------------------
    hop_rows = []
    for H in D.HOP_CANDIDATES:
        nwin_split = {"train": 0, "val": 0, "test": 0}
        nwin_gest = []
        for r in kept.itertuples(index=False):
            counts = load_signal(r.id)
            starts = D.window_plan(counts, r.label, window=D.WINDOW, hop=H)["starts"]
            nwin_split[r.split] += len(starts)
            if r.label != "idle":
                nwin_gest.append(len(starts))
        hop_rows.append({
            "hop": H,
            "hop_s": round(H / D.FS_HZ, 3),
            "overlap_frac": round(1.0 - H / D.WINDOW, 3),
            "update_rate_hz": round(D.FS_HZ / H, 2),
            "n_windows_train": nwin_split["train"],
            "n_windows_val": nwin_split["val"],
            "n_windows_test": nwin_split["test"],
            "n_windows_total": sum(nwin_split.values()),
            "mean_windows_per_gesture_recording": round(float(np.mean(nwin_gest)), 3),
        })

    # ---- write outputs ---------------------------------------------------
    tab.to_csv(D.RESULTS_DIR / "window_analysis.csv", index=False)
    summary = {
        "chosen": {"window": D.WINDOW, "hop": D.HOP,
                   "window_s": round(D.WINDOW / D.FS_HZ, 3),
                   "hop_s": round(D.HOP / D.FS_HZ, 3),
                   "overlap_frac": round(1.0 - D.HOP / D.WINDOW, 3),
                   "update_rate_hz": round(D.FS_HZ / D.HOP, 2)},
        "selection_criteria": [
            "maximise the mean fraction of the active gesture span visible in one window (mean over recordings of min(1, W/span))",
            "keep mirror padding rare: recordings shorter than W need synthetic samples; require <= ~3% of kept recordings",
            "window and model cost grow linearly with W (CNN MACs and SNN time steps), so stop at the elbow",
        ],
        "candidates": gest_cov,
        "hop_candidates_at_chosen_W": hop_rows,
        "per_class_table": tab.to_dict(orient="records"),
        "notes": [
            "active span from |gyro|>15 dps smoothed over 5 samples; see ml/data.py",
            "W=100 (first attempt) covers only ~55% of the active span on average",
            f"W=150 (chosen): mean coverage {next(c['gesture_mean_span_coverage'] for c in gest_cov if c['W'] == D.WINDOW):.3f}, "
            f"{next(c['n_padded_recordings'] for c in gest_cov if c['W'] == D.WINDOW)} of {len(kept)} kept recordings "
            "(2.0% in protocol v1.1 with the recorded train_pool sessions; 46 converted clips) are shorter than W "
            "and use mirror padding; W=160 adds +0.033 coverage but requires 87 padded recordings; "
            "W=180+ pays much more padding for diminishing coverage gain",
        ],
    }
    D.write_json(D.RESULTS_DIR / "window_analysis.json", summary)

    # figure
    fig, ax = plt.subplots(1, 2, figsize=(11, 4))
    for lab in ["circle", "square", "stroke", "triangle"]:
        ys = tab[tab.label == lab].set_index("W").loc[D.WINDOW_CANDIDATES, "mean_span_coverage"].values
        ax[0].plot(D.WINDOW_CANDIDATES, ys, marker="o", ms=3, label=lab)
    ys = [c["gesture_mean_span_coverage"] for c in gest_cov]
    ax[0].plot(D.WINDOW_CANDIDATES, ys, color="black", lw=2, label="mean (all gestures)")
    ax[0].axvline(100, color="tab:red", ls=":", label="first attempt W=100")
    ax[0].axvline(D.WINDOW, color="tab:green", ls="--", label=f"chosen W={D.WINDOW}")
    ax[0].set_xlabel("window length W [samples]")
    ax[0].set_ylabel("mean active-span coverage in one window")
    ax[0].set_ylim(0, 1.02)
    ax[0].grid(alpha=0.3)
    ax[0].legend(fontsize=8)
    ax[0].set_title("Gesture span visible in one window")

    ys = [100.0 * c["frac_padded_recordings"] for c in gest_cov]
    ax[1].plot(D.WINDOW_CANDIDATES, ys, marker="o", color="tab:purple")
    ax[1].axvline(100, color="tab:red", ls=":")
    ax[1].axvline(D.WINDOW, color="tab:green", ls="--")
    ax[1].set_xlabel("window length W [samples]")
    ax[1].set_ylabel("recordings shorter than W [%]")
    ax[1].set_title("Mirror-padded recordings (kept set)")
    ax[1].grid(alpha=0.3)
    fig.suptitle("Window-length candidates (raw activity intervals, hop=25)")
    fig.tight_layout()
    fig.savefig(D.RESULTS_DIR / "window_candidates.png", dpi=130)
    plt.close(fig)

    # console summary
    print("\nWindow-length candidates (gesture clips, hop=%d):" % D.HOP)
    print(pd.DataFrame(gest_cov)[["W", "window_s", "gesture_mean_span_coverage",
                                  "gesture_frac_span_gt_W", "gesture_frac_n_lt_W",
                                  "n_windows_total", "n_padded_recordings",
                                  "frac_padded_recordings"]].to_string(index=False))
    print("\nHop candidates (W=%d):" % D.WINDOW)
    print(pd.DataFrame(hop_rows).to_string(index=False))
    print(f"\nchosen: WINDOW={D.WINDOW} ({D.WINDOW / D.FS_HZ:.3f} s), "
          f"HOP={D.HOP} ({D.HOP / D.FS_HZ:.3f} s)")


if __name__ == "__main__":
    main()
