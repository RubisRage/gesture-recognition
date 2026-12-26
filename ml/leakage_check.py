#!/usr/bin/env python3
"""Leakage and protocol-integrity checks for the substep 1.2 artifacts.

Verifies the saved artifacts (ml/splits.json, ml/norm_stats.json,
ml/results/data/windows.csv and the dataset files) against the rules in
docs/02-dataset-and-protocol.md:

  * every dataset recording is either kept in exactly one split or listed as
    an excluded idle recording; no user is shared between splits
  * windows reference kept recordings only, with matching split and label,
    and the saved window placement is reproducible from ml/data.py
  * normalization statistics reproduce exactly from TRAINING recordings only
    (john + blanka + recorded train_pool sessions), so validation/test
    recordings cannot have influenced them
  * the excluded idle list matches the label-quality rule and the 1.1 audit
  * protocol v1.1 recorded train_pool sessions appear in train only, and
    recording ids resolve from dataset_converted or dataset_recorded

Writes ml/results/data/leakage_check.json. Exit code 0 iff all checks pass.

Usage: .venv/bin/python ml/leakage_check.py
"""
from __future__ import annotations

import hashlib
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import data as D  # noqa: E402


def main():
    checks = []

    def add(name, ok, detail=""):
        checks.append({"check": name, "passed": bool(ok), "detail": detail})

    files = D.list_files()
    by_id = {f["id"]: f for f in files}
    splits = D.read_json(D.SPLITS_PATH)
    norm = D.read_json(D.NORM_PATH)
    win = pd.read_csv(D.RESULTS_DIR / "windows.csv")
    kept_ids, split_of = [], {}
    for split in ["train", "val", "test"]:
        for lab in D.LABELS:
            for rid in splits["recordings"][split][lab]:
                kept_ids.append(rid)
                split_of[rid] = (split, lab)
    excluded = set(splits["excluded_idle"])
    all_ids = set(by_id)

    # A. every file accounted for exactly once
    dup_kept = len(kept_ids) - len(set(kept_ids))
    unaccounted = sorted(all_ids - set(kept_ids) - excluded)
    overlap = sorted(set(kept_ids) & excluded)
    ghost = sorted((set(kept_ids) | excluded) - all_ids)
    add("every_recording_accounted_once",
        dup_kept == 0 and not unaccounted and not overlap and not ghost,
        f"files={len(all_ids)} kept={len(kept_ids)} excluded={len(excluded)} "
        f"dup_kept={dup_kept} unaccounted={len(unaccounted)} kept&excluded={len(overlap)} ghost={len(ghost)}")

    # B. users disjoint across splits and matching ml/data.py
    user_lists = splits["split_by_user"]
    all_users = [u for s in user_lists.values() for u in s]
    add("users_disjoint_and_complete",
        sorted(all_users) == sorted(D.USERS) and len(all_users) == len(set(all_users))
        and {u: s for s, us in user_lists.items() for u in us} == D.USER_TO_SPLIT,
        f"split_by_user={user_lists}")

    # C. each kept recording under its user's split with its label
    bad_split = [f["id"] for f in files
                 if f["id"] in set(kept_ids) and split_of[f["id"]] != (f["split"], f["label"])]
    add("recording_split_matches_user_and_label", not bad_split,
        f"violations={len(bad_split)}")

    # D. excluded idle list matches the idle rule and the 1.1 audit
    idle_excluded_rule = []
    idle_kept_rule = []
    for f in files:
        if f["label"] != "idle":
            continue
        counts = D.load_counts(f["path"])
        keep, af, _ = D.idle_is_valid(counts)
        (idle_kept_rule if keep else idle_excluded_rule).append(f["id"])
    rule_ok = set(idle_excluded_rule) == excluded and set(idle_kept_rule) == {
        rid for rid in kept_ids if by_id[rid]["label"] == "idle"}
    audit_path = D.ROOT / "ml" / "results" / "dataset" / "idle_contaminated.csv"
    audit_ok = True
    detail = f"rule_excluded={len(idle_excluded_rule)} saved_excluded={len(excluded)}"
    if audit_path.exists():
        audit_ids = {str(x).removesuffix(".csv") for x in pd.read_csv(audit_path)["output"]}
        excluded_converted = {rid for rid in excluded if by_id[rid]["source"] == "converted"}
        excluded_recorded = sorted(excluded - excluded_converted)
        audit_ok = audit_ids == excluded_converted and not excluded_recorded
        detail += (f" audit_excluded={len(audit_ids)} converted_excluded={len(excluded_converted)} "
                   f"recorded_excluded={len(excluded_recorded)} match={audit_ok}")
    add("excluded_idle_matches_rule_and_audit", rule_ok and audit_ok, detail)

    # D2. protocol v1.1 own recorded train_pool sessions are train-only
    recorded_files = [f for f in files if f["source"] == "recorded"]
    recorded_ok = (len(recorded_files) == 300
                   and {f["user"] for f in recorded_files} == set(D.RECORDED_TRAIN_USERS)
                   and all(f["split"] == "train" and f["id"] in split_of
                           and split_of[f["id"]][0] == "train" for f in recorded_files))
    converted_holdout = [rid for rid in kept_ids
                         if by_id[rid]["source"] == "converted"
                         and by_id[rid]["user"] in ("chris", "igor")]
    recorded_ok = recorded_ok and all(
        by_id[rid]["user"] in D.SPLIT_BY_USER["train"] for rid in kept_ids
        if by_id[rid]["source"] == "recorded")
    add("recorded_train_pool_in_train_only", recorded_ok,
        f"recorded_files={len(recorded_files)} users={sorted(D.RECORDED_TRAIN_USERS)} "
        f"converted_holdout={len(converted_holdout)}")

    # E. windows reference kept recordings only with matching split/label
    win_bad = 0
    for r in win.itertuples(index=False):
        if r.recording_id not in split_of or split_of[r.recording_id] != (r.split, r.label):
            win_bad += 1
        elif r.recording_id in excluded:
            win_bad += 1
    add("windows_only_from_kept_recordings", win_bad == 0,
        f"windows={len(win)} violations={win_bad}")

    # F. window placement reproducible from raw data with ml/data.py
    mismatch = 0
    for rid in kept_ids:
        f = by_id[rid]
        counts = D.load_counts(f["path"])
        starts = D.window_plan(counts, f["label"])["starts"]
        saved = win.loc[win.recording_id == rid].sort_values("window_index")
        if saved["start"].astype(int).tolist() != [int(s) for s in starts]:
            mismatch += 1
    add("window_placement_reproducible", mismatch == 0,
        f"recordings_checked={len(kept_ids)} mismatches={mismatch}")

    # G. normalization statistics reproduce from training recordings only
    for cond, saved in norm["conditions"].items():
        signals = []
        recorder_ids = []
        for rid in kept_ids:
            f = by_id[rid]
            if f["split"] != "train":
                continue
            counts = D.load_counts(f["path"])
            x = D.apply_condition(counts, cond)
            plan = D.window_plan(counts, f["label"])
            signals.append(D.protocol_samples(x, f["label"], plan))
            recorder_ids.append(rid)
        n_samples = int(sum(s.shape[0] for s in signals))
        stats = D.fit_norm_stats(signals)
        d_mean = float(np.max(np.abs(np.array(stats["mean"]) - np.array(saved["mean"]))))
        d_std = float(np.max(np.abs(np.array(stats["std"]) - np.array(saved["std"]))))
        ok = (d_mean < 1e-9 and d_std < 1e-9 and n_samples == saved["n_samples"]
              and len(recorder_ids) == saved["n_recordings"])
        add(f"norm_stats_train_only_{cond}", ok,
            f"n_recordings={len(recorder_ids)} n_samples={n_samples} "
            f"max|dmean|={d_mean:.3g} max|dstd|={d_std:.3g}")

    add("norm_stats_metadata_train_only",
        norm.get("fit_split") == "train" and set(norm.get("fit_users", [])) == set(user_lists["train"]),
        f"fit_split={norm.get('fit_split')} fit_users={norm.get('fit_users')}")

    report = {
        "description": "Leakage and protocol integrity checks for substep 1.2; see ml/leakage_check.py",
        "passed": all(c["passed"] for c in checks),
        "n_checks": len(checks),
        "checks": checks,
        "artifact_sha256": {
            str(p.relative_to(D.ROOT)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in [D.SPLITS_PATH, D.NORM_PATH, D.RESULTS_DIR / "windows.csv",
                      D.RESULTS_DIR / "window_plan.csv"]
            if p.exists()
        },
    }
    D.write_json(D.RESULTS_DIR / "leakage_check.json", report)
    for c in checks:
        print(f"[{'PASS' if c['passed'] else 'FAIL'}] {c['check']}: {c['detail']}")
    print("leakage check:", "PASS" if report["passed"] else "FAIL")
    sys.exit(0 if report["passed"] else 1)


if __name__ == "__main__":
    main()
