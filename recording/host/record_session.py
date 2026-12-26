#!/usr/bin/env python3
"""Guided recording session for the PYNQ-Z2 IMU recorder (substep 1.2.1).

Records additional gesture clips (circle, square, triangle, stroke, idle) with
this project's own board, into the same CSV format as the converted dataset:

    dataset/dataset_recorded/session_<user>/<label>/<label>_<NNN>.csv
    dataset/dataset_recorded/session_<user>/recording_log.json  (manifest)

Per clip: the user presses ENTER, the host waits a short "get ready" pause,
starts a capture on the board, beeps "GO" when the firmware acknowledges, and
the user performs the gesture after ~0.5 s of stillness.  The clip is then
validated with the frozen protocol library (ml/data.py): dropped ticks,
active interval, idle label-quality rule, saturation, accelerometer
magnitude.  Hard failures are flagged for redo; soft warnings are shown and
the clip may still be kept, redone, skipped or the session quit.

Usage:
    .venv/bin/python recording/host/record_session.py --check
    .venv/bin/python recording/host/record_session.py --check-capture 1.5
    .venv/bin/python recording/host/record_session.py --user <name> --role train_pool --per-class 60
    .venv/bin/python recording/host/record_session.py --user <name> --role own_test --session-id 20261223 --per-class 20
    .venv/bin/python recording/host/record_session.py --user <name> --session-id <id> --delete-label stroke --dry-run
    .venv/bin/python recording/host/record_session.py --user <name> --session-id <id> --delete-label stroke
    .venv/bin/python recording/host/record_session.py --user <name> --session-id <id> --delete-clips stroke/stroke_003.csv

See docs/11-recording-session-guide.md for the full experiment procedure.
"""
from __future__ import annotations

import argparse
import datetime as _dt
import hashlib
import json
import os
import sys
import time
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(ROOT / "ml"))

import recorder_proto as RP  # noqa: E402
import data as D  # noqa: E402

OUT_ROOT = ROOT / "dataset" / "dataset_recorded"
ORDER = ["circle", "square", "triangle", "stroke", "idle"]
GESTURE_LABELS = ["circle", "square", "triangle", "stroke"]

# --- accelerometer full-scale conversion -----------------------------------
# The IMU on the PYNQ-Z2 Pmod is an LSM6DSO32 (WHO_AM_I 0x6C).  The reused
# first-attempt recorder bitstream sets CTRL1_XL = 0x48 -> +-8 g (4096
# counts/g), while the converted dataset counts are +-4 g (8192 counts/g, the
# original recording board's CTRL1_XL = 0x40).  The host therefore multiplies
# the accelerometer counts by 2 with int16 saturation before validating and
# saving: this is exactly the +-4 g count convention for |a| <= 4 g (the same
# clip point as the original board).  The gyro is +-500 dps (0.0175 dps/count,
# CTRL2_G = 0x44) on both boards and is left unchanged.  Use --accel-scale 1
# when recording with a bitstream that already sets CTRL1_XL = 0x40.
ACCEL_DEFAULT_SCALE = 2
COUNTS_SCALE_NOTE = ("accel x2 int16-saturated (LSM6DSO32 +-8 g recorder bitstream, CTRL1_XL=0x48, "
                     "-> dataset +-4 g scale 8192 counts/g); gyro x1 (+-500 dps, 0.0175 dps/count)")

INSTRUCTIONS = {
    "circle": "Draw a circle ~15-20 cm in diameter, clockwise, starting at the top.\n"
              "     One full revolution, steady speed. Duration ~1.5-2.0 s.",
    "square": "Draw a square ~15 x 15 cm, clockwise, starting at the top-left corner.\n"
              "     One full outline, straight edges, sharp corners. Duration ~1.5-2.0 s.",
    "triangle": "Draw a triangle with ~15 cm sides, clockwise, starting at the top vertex.\n"
                "     One full outline, straight edges. Duration ~1.5-2.0 s.",
    "stroke": "Move in one straight horizontal line ~15-20 cm, left to right, and return\n"
              "     to the start along the same line. Duration ~1.5-2.0 s.",
    "idle": "Hold the sensor still in the same position. Do not move or rotate the hand.\n"
            "     Duration 3.0 s.",
}
READY_TEXT = {
    "circle": "hold still, then draw ONE clockwise circle",
    "square": "hold still, then draw ONE clockwise square",
    "triangle": "hold still, then draw ONE clockwise triangle",
    "stroke": "hold still, then ONE straight stroke left->right and back",
    "idle": "hold the sensor still for the whole clip",
}


def now_iso() -> str:
    return _dt.datetime.now().isoformat(timespec="seconds")


def beep():
    sys.stdout.write("\a")
    sys.stdout.flush()


# ------------------------------------------------------------------ log
def load_log(session_dir: Path) -> dict:
    p = session_dir / "recording_log.json"
    if p.exists():
        with p.open() as fh:
            return json.load(fh)
    return {"format": "recording_log v1", "user": session_dir.name.replace("session_", ""),
            "sessions": []}


def save_log(session_dir: Path, log: dict):
    session_dir.mkdir(parents=True, exist_ok=True)
    p = session_dir / "recording_log.json"
    tmp = p.with_suffix(".json.tmp")
    with tmp.open("w") as fh:
        json.dump(log, fh, indent=2)
    os.replace(tmp, p)


def find_session(log: dict, session_id: str):
    for s in log["sessions"]:
        if s["session_id"] == session_id:
            return s
    return None


def next_index(session_dir: Path, label: str) -> int:
    d = session_dir / label
    mx = 0
    if d.is_dir():
        for f in d.glob(f"{label}_*.csv"):
            stem = f.stem[len(label) + 1:]
            if stem.isdigit():
                mx = max(mx, int(stem))
    return mx + 1


def plan_queue(session_id: str, labels: list, per_class: int, clips: list):
    """Deterministic shuffled clip queue for a session, minus clips already kept.

    The queue is the session's seeded shuffle of labels (per_class rounds)
    with the first done[label] occurrences of each label skipped, done being
    the number of kept clips of that label.  A normal interrupted session
    therefore resumes exactly where it stopped, and a label whose clips were
    removed with --delete-label / --delete-clips is refilled with exactly its
    deficit (per_class - done[label] clips).  Returns (queue, done).
    """
    rng_seed = int(hashlib.sha256(session_id.encode()).hexdigest()[:8], 16)
    rng = np.random.default_rng(rng_seed)
    planned = []
    for _ in range(per_class):
        rnd = list(labels)
        rng.shuffle(rnd)
        planned.extend(rnd)
    done = {}
    for clip in clips:
        done[clip["label"]] = done.get(clip["label"], 0) + 1
    skip = {l: min(per_class, done.get(l, 0)) for l in labels}
    queue = []
    for l in planned:
        if skip[l] > 0:
            skip[l] -= 1
        else:
            queue.append(l)
    return queue, done


def delete_clips(session_dir: Path, log: dict, sess: dict, labels=(), files=(),
                 dry_run: bool = False):
    """Remove clips from a session: CSVs on disk + manifest entries.

    labels: clip labels to remove entirely (e.g. ["stroke"]).
    files: specific clips given as manifest paths or bare names
           ("stroke/stroke_003.csv", "stroke_003.csv" or "stroke_003").
    With dry_run=True nothing is changed.  Returns (removed, missing) where
    removed is the list of removed manifest entries and missing lists any
    requested file that matched no clip.
    """
    want_labels = set(labels or ())
    want_names = set()
    for f in files or ():
        p = Path(f)
        want_names.update((p.as_posix(), p.name, p.stem))

    def matches(clip):
        if clip["label"] in want_labels:
            return True
        rel = Path(clip["file"])
        return bool(want_names & {rel.as_posix(), rel.name, rel.stem})

    removed = [c for c in sess["clips"] if matches(c)]
    keep = [c for c in sess["clips"] if not matches(c)]
    missing = [f for f in files or ()
               if not any(Path(f).stem == Path(c["file"]).stem for c in removed)]
    if dry_run or not removed:
        return removed, missing
    base = session_dir.resolve()
    for clip in removed:
        path = (session_dir / clip["file"]).resolve()
        if base not in path.parents:
            raise SystemExit(f"refusing to delete path outside {session_dir}: {clip['file']}")
        if path.exists():
            path.unlink()
    sess["clips"] = keep
    save_log(session_dir, log)
    return removed, missing


# ----------------------------------------------------------- validation
def to_dataset_counts(counts: np.ndarray, accel_scale: int = ACCEL_DEFAULT_SCALE):
    """Convert raw board counts to the converted-dataset count convention.

    Gyro columns 0..2 are unchanged; accel columns 3..5 are multiplied by
    accel_scale with int16 saturation (accel_scale=1 is a copy).
    Returns (counts_int16, n_clipped) where n_clipped is the number of samples
    (rows) with at least one accel axis clipped at the int16 rail.
    """
    c = np.asarray(counts, dtype=np.int64).copy()
    n_clipped = 0
    if int(accel_scale) != 1:
        a = c[:, 3:] * int(accel_scale)
        n_clipped = int(np.sum(np.any((a > 32767) | (a < -32768), axis=1)))
        c[:, 3:] = np.clip(a, -32768, 32767)
    return c.astype(np.int16), n_clipped


def validate_clip(counts: np.ndarray, summary: dict, drops: list,
                  t_us: np.ndarray, label: str) -> dict:
    """Check one captured clip with the frozen protocol rules.

    Returns dict(label, n_samples, duration_s, metrics, hard_flags, soft_flags,
    verdict) where verdict is 'ok' if hard_flags is empty, else 'fail'.
    """
    hard, soft = [], []
    m = {}
    counts = np.asarray(counts)
    n = int(counts.shape[0])
    m["n_samples"] = n
    dur_ms = float(summary.get("duration_ms", 0))
    m["capture_ms"] = dur_ms
    if n == 0:
        return {"label": label, "n_samples": 0, "duration_s": 0.0, "metrics": m,
                "hard_flags": ["empty"], "soft_flags": [], "verdict": "fail"}
    t_us = np.asarray(t_us, dtype=np.int64)
    m["duration_s"] = round(float(t_us[-1] - t_us[0]) / 1e6, 4)
    m["measured_fs"] = round(float((n - 1) / max(1e-9, (t_us[-1] - t_us[0]) / 1e6)), 2) if n > 1 else 0.0

    # acquisition health
    n_drop = int(summary.get("n_dropped", 0))
    n_skip = int(summary.get("n_skipped_ticks", 0))
    n_to = int(summary.get("n_poll_timeouts", 0))
    n_ovr = int(summary.get("n_overruns", 0))
    m.update(n_dropped=n_drop, n_skipped_ticks=n_skip, n_poll_timeouts=n_to,
             n_overruns=n_ovr, n_sched_late=int(summary.get("n_sched_late", 0)),
             max_late_us=int(summary.get("max_late_us", 0)),
             mean_period_us=int(summary.get("mean_period_us", 0)),
             min_period_us=int(summary.get("min_period_us", 0)),
             max_period_us=int(summary.get("max_period_us", 0)))
    if n_drop > 0 or drops or n_to > 0:
        hard.append(f"dropped_ticks:{n_drop}")
    if n_skip > 0 or n_ovr > 0:
        soft.append(f"overruns:{n_ovr}")
    if n > 1 and not np.all(np.diff(t_us) > 0):
        hard.append("non_monotonic_timestamps")
    mp = m["mean_period_us"]
    if mp and not (9000 <= mp <= 10300):
        soft.append(f"mean_period_us:{mp}")
    expected = dur_ms * D.FS_HZ / 1000.0
    if dur_ms and abs(n - expected) > max(5, 0.05 * expected):
        hard.append(f"sample_count:{n}_vs_{expected:.0f}")

    # signal sanity
    c = counts.astype(np.int64)
    if np.any(np.abs(c) >= 32000):
        hard.append("saturation")
    phys = D.to_physical(counts.astype(np.float64))
    acc_mag = float(np.mean(np.linalg.norm(phys[:, 3:], axis=1)))
    m["accel_mean_g"] = round(acc_mag, 3)
    if not (0.80 <= acc_mag <= 1.20):
        soft.append(f"accel_mean_g:{acc_mag:.2f}")

    if n < D.WINDOW:
        soft.append("shorter_than_window")

    if label == "idle":
        ok, af, grms = D.idle_is_valid(counts.astype(np.float64))
        m["idle_active_frac"] = round(af, 4)
        m["gyro_rms_dps"] = round(grms, 2)
        if not ok:
            hard.append(f"idle_not_still:{af:.3f}")
    else:
        a, b = D.active_interval(counts.astype(np.float64))
        af = D.active_fraction(counts.astype(np.float64))
        m["active_frac"] = round(af, 4)
        if a is None:
            hard.append("no_activity")
        else:
            span = b - a
            m["active_start_s"] = round(a / D.FS_HZ, 3)
            m["active_end_s"] = round(b / D.FS_HZ, 3)
            m["active_span_s"] = round(span / D.FS_HZ, 3)
            m["active_span_samples"] = int(span)
            if span < 120:
                soft.append(f"short_gesture:{span}")
            if span > 260:
                soft.append(f"long_gesture:{span}")
            if a / D.FS_HZ < 0.25:
                soft.append("no_lead_in")
            if (n - b) / D.FS_HZ < 0.25:
                soft.append("no_tail")
            if af > 0.75:
                soft.append(f"mostly_active:{af:.2f}")

    return {"label": label, "n_samples": n, "duration_s": m["duration_s"],
            "metrics": m, "hard_flags": hard, "soft_flags": soft,
            "verdict": "ok" if not hard else "fail",
            "summary": {k: int(summary.get(k, 0)) for k in
                        ("stop_reason", "n_ticks", "n_samples", "n_dropped",
                         "n_poll_timeouts", "n_skipped_ticks", "n_overruns",
                         "n_sched_late", "max_late_us", "elapsed_ms")}}


def print_validation(v: dict):
    m = v["metrics"]
    print(f"  clip '{v['label']}': {v['n_samples']} samples, {v['duration_s']:.2f} s, "
          f"fs~{m.get('measured_fs', 0):.1f} Hz, mean period {m.get('mean_period_us', 0)} us "
          f"(min {m.get('min_period_us', 0)}, max {m.get('max_period_us', 0)})")
    if v["label"] == "idle":
        print(f"  idle: active fraction {m.get('idle_active_frac', 0):.3f} "
              f"(rule <= {D.IDLE_MAX_ACTIVE_FRAC}), gyro RMS {m.get('gyro_rms_dps', 0):.1f} dps")
    elif "active_span_s" in m:
        print(f"  gesture: active {m['active_start_s']:.2f} s .. {m['active_end_s']:.2f} s, "
              f"span {m['active_span_s']:.2f} s ({m['active_span_samples']} samples), "
              f"active frac {m.get('active_frac', 0):.2f}; accel mean {m.get('accel_mean_g', 0):.2f} g")
    drops = m.get("n_dropped", 0)
    if drops or m.get("n_overruns", 0):
        print(f"  acquisition: dropped {drops}, overruns {m.get('n_overruns', 0)}, "
              f"skipped {m.get('n_skipped_ticks', 0)}, poll timeouts {m.get('n_poll_timeouts', 0)}")
    if v["hard_flags"]:
        print("  FAIL: " + ", ".join(v["hard_flags"]))
    if v["soft_flags"]:
        print("  warnings: " + ", ".join(v["soft_flags"]))
    if not v["hard_flags"] and not v["soft_flags"]:
        print("  OK")


# ------------------------------------------------------------ commands
def cmd_check(args):
    with RP.RecorderClient(args.port, args.baud) as c:
        info = c.ping()
        print("recorder firmware ping OK:")
        for k, v in info.items():
            print(f"  {k:12s} {hex(v) if k == 'magic' else v}")
        if info["fs"] != RP.REC_FS or info["n_ch"] != RP.REC_N_CH:
            print("  WARNING: firmware fs/n_ch differ from host constants")
        if args.check_capture and args.check_capture > 0:
            dur_ms = int(round(args.check_capture * 1000))
            print(f"test capture {dur_ms} ms (move the sensor a bit)...")
            t0 = time.monotonic()
            rec = c.capture(dur_ms)
            wall = time.monotonic() - t0
            s = rec["summary"]
            print(f"  received {len(rec['seq'])} samples in {wall:.2f} s wall; "
                  f"seq contiguous: {bool(len(rec['seq']) and rec['seq'][-1] - rec['seq'][0] + 1 == len(rec['seq']))}")
            for k in RP.SUMMARY_KEYS[:-1]:
                print(f"  {k:18s} {s[k]}")
            if len(rec["counts"]):
                print("  first sample counts [gx,gy,gz,ax,ay,az]:", rec["counts"][0].tolist())
                counts, n_clipped = to_dataset_counts(rec["counts"], args.accel_scale)
                print(f"  raw first accel [counts]: {rec['counts'][0][3:].tolist()}; "
                      f"dataset-scale (x{args.accel_scale}): {counts[0][3:].tolist()}")
                v = validate_clip(counts, s, rec["drops"], rec["t_us"], "circle")
                v["metrics"]["accel_scale"] = args.accel_scale
                v["metrics"]["accel_clipped"] = n_clipped
                if n_clipped:
                    v["soft_flags"].append(f"accel_clipped:{n_clipped}")
                print_validation(v)


def ask(prompt: str) -> str:
    try:
        return input(prompt).strip().lower()
    except (EOFError, KeyboardInterrupt):
        print()
        return "q"


def capture_clip(c, label: str, dur_ms: int, no_beep: bool):
    """One guided capture.  Returns the RecorderClient.capture() dict, or None
    if the user quit at the arm prompt (Ctrl+C during a capture aborts it and
    returns None as well)."""
    print("\n" + "-" * 70)
    print("Get ready... (press ENTER to arm)")
    k = ask("")
    if k == "q":
        return None
    print("Starting in 1 s...", end="", flush=True)
    time.sleep(1.0)
    print("\r" + " " * 30 + "\r", end="", flush=True)
    st = {"n": 0}

    def on_ack():
        # the firmware acknowledges at the moment capture starts
        print("GO!  (" + READY_TEXT[label] + ")", flush=True)
        if not no_beep:
            beep()

    def on_sample(_s):
        st["n"] += 1
        if st["n"] % 10 == 0:
            sys.stdout.write(f"\r  capturing... {st['n']:4d} samples")
            sys.stdout.flush()

    try:
        rec = c.capture(dur_ms, on_sample=on_sample, on_ack=on_ack)
    except KeyboardInterrupt:
        print("\n  capture interrupted; stopping the board capture...")
        c.abort_capture()
        return None
    print(f"\r  capture finished: {st['n']} samples" + " " * 20)
    return rec


def recording_loop(c, args, log, sess, session_dir: Path):
    labels = args.labels_list
    planned, done = plan_queue(sess["session_id"], labels, args.per_class, sess["clips"])
    if not planned:
        print("All planned clips for this session are already recorded.")
        return

    print(f"\nSession {sess['session_id']} user={sess['user']} role={sess['role']}: "
          f"{len(planned)} clips remaining ({args.per_class}/class target).")
    print("Controls: ENTER = arm clip; during the review: k/ENTER keep, r redo, s skip, q quit.")
    n_saved = 0
    for i, label in enumerate(planned):
        dur_ms = args.idle_dur_ms if label == "idle" else args.gesture_dur_ms
        k_done = done.get(label, 0) + 1
        while True:
            print("\n" + "=" * 70)
            print(f"[{i + 1}/{len(planned)}]  {label.upper()}  (#{k_done} this session)  clip {dur_ms / 1000:.1f} s")
            print("  " + INSTRUCTIONS[label])
            print("  On GO (beep): stay still ~0.5 s, then " + READY_TEXT[label] + ".")
            rec = capture_clip(c, label, dur_ms, args.no_beep)
            if rec is None:
                return
            counts, n_clipped = to_dataset_counts(rec["counts"], args.accel_scale)
            v = validate_clip(counts, rec["summary"], rec["drops"], rec["t_us"], label)
            v["metrics"]["accel_scale"] = args.accel_scale
            v["metrics"]["accel_clipped"] = n_clipped
            if n_clipped:
                v["soft_flags"].append(f"accel_clipped:{n_clipped}")
            print_validation(v)
            if v["verdict"] == "fail":
                ans = ask("  => [R]edo (default) / [k]eep anyway / [s]kip / [q]uit: ")
                if ans == "q":
                    return
                if ans == "s":
                    break
                if ans != "k":
                    continue  # redo
            else:
                ans = ask("  => [ENTER] keep / [r] redo / [s] skip / [q] quit: ")
                if ans == "q":
                    return
                if ans == "s":
                    break
                if ans == "r":
                    continue
            # save
            idx = next_index(session_dir, label)
            rel = f"{label}/{label}_{idx:03d}.csv"
            (session_dir / label).mkdir(parents=True, exist_ok=True)
            RP.write_recording_csv(session_dir / rel, rec["t_us"], rec["seq"], counts)
            entry = {"file": rel, "label": label, "session_id": sess["session_id"],
                     "captured_at": now_iso(), "verdict": v["verdict"],
                     "hard_flags": v["hard_flags"], "soft_flags": v["soft_flags"],
                     "n_samples": v["n_samples"], "duration_s": v["duration_s"],
                     "metrics": v["metrics"], "summary": v["summary"]}
            sess["clips"].append(entry)
            save_log(session_dir, log)
            done[label] = k_done
            n_saved += 1
            print(f"  saved -> {session_dir / rel}")
            break
    print(f"\nSession {sess['session_id']}: {n_saved} clips saved in this run.")


def cmd_delete(args):
    """Remove clips from an existing session (manifest entries + CSV files)."""
    if not args.user:
        raise SystemExit("--user is required with --delete-label/--delete-clips")
    if not args.session_id:
        raise SystemExit("--session-id is required with --delete-label/--delete-clips")
    session_dir = Path(args.out_root) / f"session_{args.user}"
    log = load_log(session_dir)
    sess = find_session(log, args.session_id)
    if sess is None:
        raise SystemExit(f"session {args.session_id} not found in {session_dir / 'recording_log.json'}")
    labels = [x for x in (args.delete_label or "").split(",") if x]
    for l in labels:
        if l not in ORDER:
            raise SystemExit(f"unknown label {l!r}")
    files = [x for x in (args.delete_clips or "").split(",") if x]
    removed, missing = delete_clips(session_dir, log, sess, labels=labels, files=files,
                                    dry_run=args.dry_run)
    remaining = sess["clips"]
    if args.dry_run and removed:
        rm_ids = {id(c) for c in removed}
        remaining = [c for c in sess["clips"] if id(c) not in rm_ids]
    verb = "would delete" if args.dry_run else "deleted"
    if not removed:
        print("No matching clips found; nothing to delete.")
    else:
        print(f"{verb} {len(removed)} clip(s) from session {args.session_id}:")
        for c in removed:
            print(f"  {c['file']}  (captured {c.get('captured_at', '?')}, verdict {c.get('verdict', '?')})")
    for f in missing:
        print(f"  WARNING: no clip matches {f!r}")
    counts = {}
    for clip in remaining:
        counts[clip["label"]] = counts.get(clip["label"], 0) + 1
    print("Remaining clips in session: " + ", ".join(f"{l} {counts.get(l, 0)}" for l in ORDER)
          + f" (total {sum(counts.values())})")
    if removed and not args.dry_run:
        print(f"Manifest updated: {session_dir / 'recording_log.json'}")
        print("Re-run the recording session with the same --user/--session-id/--role/--per-class")
        print("(optionally --labels <label>) to record only the missing clips.")


def cmd_record(args):
    if not args.user:
        raise SystemExit("--user is required for a recording session")
    session_id = args.session_id or _dt.date.today().strftime("%Y%m%d")
    session_dir = Path(args.out_root) / f"session_{args.user}"
    session_dir.mkdir(parents=True, exist_ok=True)
    log = load_log(session_dir)
    sess = find_session(log, session_id)
    with RP.RecorderClient(args.port, args.baud) as c:
        info = c.ping()
        print(f"recorder firmware OK: version 0x{info['version']:04x}, build {info['build_id']}, "
              f"fs {info['fs']} Hz, period {info['period_us']} us")
        if sess is None:
            sess = {"session_id": session_id, "user": args.user, "role": args.role,
                    "started": now_iso(), "ended": None,
                    "target_per_class": args.per_class,
                    "gesture_dur_ms": args.gesture_dur_ms, "idle_dur_ms": args.idle_dur_ms,
                    "firmware": {"version": info["version"], "build_id": info["build_id"]},
                    "counts_scale": {"accel": args.accel_scale, "gyro": 1,
                                     "note": COUNTS_SCALE_NOTE},
                    "note": args.note or "", "clips": []}
            log["sessions"].append(sess)
            save_log(session_dir, log)
        else:
            if sess["role"] != args.role:
                raise SystemExit(f"session {session_id} already exists with role {sess['role']!r}; "
                                 f"use --role {sess['role']} or another --session-id")
        try:
            recording_loop(c, args, log, sess, session_dir)
        finally:
            sess["ended"] = now_iso()
            save_log(session_dir, log)
    # session summary
    counts = {}
    flagged = 0
    for clip in sess["clips"]:
        counts[clip["label"]] = counts.get(clip["label"], 0) + 1
        if clip["soft_flags"]:
            flagged += 1
    print(f"\nTotals for session {session_id} ({sess['role']}): "
          + ", ".join(f"{l} {counts.get(l, 0)}" for l in ORDER)
          + f" (total {sum(counts.values())}); clips with warnings: {flagged}")
    print("Manifest:", session_dir / "recording_log.json")


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--port", default=RP.default_port())
    ap.add_argument("--baud", type=int, default=921600)
    ap.add_argument("--check", action="store_true", help="ping the firmware and exit")
    ap.add_argument("--check-capture", type=float, default=0.0, metavar="S",
                    help="with --check: also run a test capture of S seconds")
    ap.add_argument("--user", default=None)
    ap.add_argument("--session-id", default=None, help="default: today's date YYYYMMDD")
    ap.add_argument("--role", default="train_pool", choices=["train_pool", "own_test"])
    ap.add_argument("--per-class", type=int, default=60)
    ap.add_argument("--labels", default=",".join(ORDER),
                    help="comma separated subset of: " + ",".join(ORDER))
    ap.add_argument("--gesture-dur", type=float, default=4.0, help="gesture clip ms = s*1000 (default 4.0 s)")
    ap.add_argument("--idle-dur", type=float, default=3.0)
    ap.add_argument("--out-root", default=str(OUT_ROOT))
    ap.add_argument("--note", default="")
    ap.add_argument("--no-beep", action="store_true")
    ap.add_argument("--accel-scale", type=int, default=ACCEL_DEFAULT_SCALE, choices=[1, 2],
                    help="accelerometer count multiplier applied before validation and save: "
                         "2 for the reused +-8 g recorder bitstream (default), 1 for a +-4 g bitstream")
    ap.add_argument("--delete-label", default=None, metavar="LABELS",
                    help="maintenance: delete all kept clips of these labels (comma separated) "
                         "from the given --session-id: CSV files and manifest entries")
    ap.add_argument("--delete-clips", default=None, metavar="FILES",
                    help="maintenance: delete specific clips (comma separated, e.g. "
                         "stroke/stroke_003.csv or stroke_003.csv) from the given --session-id")
    ap.add_argument("--dry-run", action="store_true",
                    help="with --delete-label/--delete-clips: only list what would be deleted")
    args = ap.parse_args()
    args.labels_list = [x for x in args.labels.split(",") if x]
    for l in args.labels_list:
        if l not in ORDER:
            raise SystemExit(f"unknown label {l!r}")
    args.gesture_dur_ms = int(round(args.gesture_dur * 1000))
    args.idle_dur_ms = int(round(args.idle_dur * 1000))
    if args.check:
        cmd_check(args)
    elif args.delete_label or args.delete_clips:
        cmd_delete(args)
    else:
        cmd_record(args)


if __name__ == "__main__":
    main()
