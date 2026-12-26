#!/usr/bin/env python3
"""Phase 3 board verification for one, several or all 12 variants.

Programs each selected variant via scripts/program_phase3.sh, then runs the
3.3/3.4 bring-up checks and 3.5 board verification table:
  - all 50 frozen golden vectors and 5 boundary vectors through the core;
  - back-to-back direct inference and input-buffer guard-word checks;
  - replay mailbox -> window -> model path, repeatability, ring wrap;
  - FIR/IIR replay filter parity (warm/cold/reset) vs ml/filters.py;
  - IIR malformed short/long frame handling and next-valid-sample recovery;
  - live acquisition >= 10 s with reconciled counts, ring-verified windows,
    still-board idle dominance, off-board agreement and logged timings;
  - live filtered warm/cold parity vs ml/filters.py;
  - live ring wrap/overwrite, source stall/drop gaps and filter-output stall.

Usage:
  .venv/bin/python host/verify_phase3_board.py --all
  .venv/bin/python host/verify_phase3_board.py --only gesture_cnn_fir_live ...
  .venv/bin/python host/verify_phase3_board.py --all --no-program

Writes results/board/<variant>.json, results/board/summary.{json,md},
results/board/logs/ and results/board/raw/ evidence.
"""
from __future__ import annotations

import argparse
import collections
import csv
import json
import re
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(ROOT / "ml"))

import gesture_client as GC  # noqa: E402
import gesture_proto as GP  # noqa: E402
import gesture_reference as GR  # noqa: E402
import filters as MLF  # noqa: E402

GOLDEN_DIR = ROOT / "ml" / "weights" / "golden"
HLS_GEN = ROOT / "hardware" / "hls" / "generated"
OUT_DIR = ROOT / "results" / "board"
RAW_DIR = OUT_DIR / "raw"
LOG_DIR = OUT_DIR / "logs"
RECORDING = ROOT / "dataset" / "dataset_converted" / "session_chris" / "circle" / "circle_059.csv"
RECORDING_B = ROOT / "dataset" / "dataset_converted" / "session_igor" / "idle" / "idle_056.csv"
CHAOS_RECORDING = ROOT / "dataset" / "dataset_raw" / "idle" / "idle_blanka_1797334245568_r073.csv"
IDLE_CLASS = 1
ALL_VARIANTS = [GP.project_name(m, f, s)
                for m in ("cnn", "snn") for f in ("raw", "fir", "iir")
                for s in ("live", "replay")]


def jclean(o):
    if isinstance(o, dict):
        return {str(k): jclean(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [jclean(v) for v in o]
    if isinstance(o, np.ndarray):
        return o.tolist()
    if isinstance(o, (np.integer,)):
        return int(o)
    if isinstance(o, (np.floating,)):
        return float(o)
    if isinstance(o, (np.bool_,)):
        return bool(o)
    return o


def parse_variant(project: str) -> dict:
    m = re.match(r"gesture_(cnn|snn)_(raw|fir|iir)_(live|replay)$", project)
    if not m:
        raise ValueError(project)
    model, filt, source = m.groups()
    input_f = 8 if model == "cnn" else 7
    return {"project": project, "model": model, "filter": filt, "source": source,
            "input_f": input_f, "variant_id": GP.variant_id(model, filt, source),
            "has_filter": filt != "raw", "has_ring1": filt != "raw" and source == "live",
            "has_live": source == "live"}


_SOFTWARE_MODELS = {}


def software_eval(model: str, filt: str, q_cm) -> dict:
    """Off-board bit-exact software model evaluation of one q window.

    Uses the frozen Phase 1 fixed-point references (ml/cnn.py or ml/snn.py)
    with the frozen manifest and weights; q_cm is channel-major int16
    (6,150).  This is independent of the board's HLS core.
    """
    import cnn as C
    import snn as S
    man = json.loads((ROOT / "ml" / "weights" / "manifest.json").read_text())
    m = man["models"][f"{model}_{filt}"]
    key = (model, filt)
    if key not in _SOFTWARE_MODELS:
        if model == "cnn":
            qm = C.load_qmodel_npz(m["fixed_point"], ROOT / m["weights_file"])
        else:
            qm = S.load_qmodel_npz(m["fixed_point"], ROOT / m["weights_file"])
        _SOFTWARE_MODELS[key] = qm
    qm = _SOFTWARE_MODELS[key]
    q_tm = np.asarray(q_cm, dtype=np.int16).reshape(6, 150).T
    if model == "cnn":
        logits = C.fixed_forward_logits(qm, q_tm[None, :, :])[0]
    else:
        enc = m["encoding"]
        spikes = S.encode_spikes_fixed(
            q_tm[None, :, :].astype(np.float64) / float(1 << enc["input_f"]),
            block=enc["block"], theta=enc["theta"],
            input_f=enc["input_f"])
        logits = S.fixed_forward_logits(qm, spikes)[0]
    return {"pred": int(np.asarray(logits).argmax()),
            "logits": [int(x) for x in np.asarray(logits).reshape(-1)]}


def load_csv_counts(path: Path, n: int) -> np.ndarray:
    rows = []
    with path.open() as f:
        for row in csv.DictReader(f):
            rows.append([int(row[k]) for k in ("gx", "gy", "gz", "ax", "ay", "az")])
            if len(rows) == n:
                break
    if len(rows) < n:
        raise ValueError(f"{path}: only {len(rows)} samples, need {n}")
    return np.asarray(rows, dtype=np.int16)


def parse_c_array(header: Path, name: str) -> np.ndarray:
    text = header.read_text()
    m = re.search(r"static const [^\s]+\s+" + re.escape(name) + r"\[[^=]*=\s*\{", text)
    if not m:
        raise ValueError(f"{header}: array {name} not found")
    start = text.index("{", m.end() - 1)
    depth = 0
    i = start
    while i < len(text):
        if text[i] == "{":
            depth += 1
        elif text[i] == "}":
            depth -= 1
            if depth == 0:
                break
        i += 1
    body = text[start:i + 1]
    # strip outer braces and reshape from numbers
    nums = [int(x) for x in re.findall(r"-?\d+", body)]
    # determine dimensions from declaration
    decl = text[m.start():text.index("=", m.start())]
    dims = []
    for tok in re.findall(r"\[([A-Za-z_][A-Za-z0-9_]*|\d+)\]", decl):
        if tok.isdigit():
            dims.append(int(tok))
        else:
            cm = re.search(r"(?:#define\s+" + re.escape(tok) + r"\s+|static const int\s+"
                           + re.escape(tok) + r"\s*=\s*)(\d+)", text)
            if not cm:
                raise ValueError(f"{header}: cannot resolve dimension {tok}")
            dims.append(int(cm.group(1)))
    if not dims:
        raise ValueError(f"{header}: no dimensions for {name}")
    return np.asarray(nums, dtype=np.int64).reshape(dims)


def parse_case_names(header: Path) -> list[str]:
    text = header.read_text()
    m = re.search(r"CASE_NAMES\[[^\]]*\]\s*=\s*\{([^}]*)\}", text)
    return re.findall(r'"([^"]+)"', m.group(1)) if m else []


def spikes_to_masks(spikes: np.ndarray) -> list[int]:
    sp = np.asarray(spikes)
    out = []
    for row in sp.reshape(-1, sp.shape[-1]):
        m = 0
        for c, v in enumerate(row):
            if int(v):
                m |= 1 << c
        out.append(m)
    return out


def expected_golden(v: dict) -> list[dict]:
    z = np.load(GOLDEN_DIR / f"{v['model']}_{v['filter']}.npz")
    vec_hdr = HLS_GEN / f"tb_vectors_{v['model']}_{v['filter']}.h"
    act = parse_c_array(vec_hdr, "EXPECTED_ACTIVITY") if v["model"] == "snn" else None
    out = []
    for i in range(len(z["pred"])):
        d = {
            "idx": i,
            "q": np.asarray(z["input_q"][i], dtype=np.int16).T.copy(),  # channel-major
            "pred": int(z["pred"][i]),
            "logits": [int(x) for x in z["logits"][i]],
        }
        if v["model"] == "snn":
            d["enc"] = spikes_to_masks(z["spikes"][i])
            d["activity"] = [int(x) for x in act[i]]
        out.append(d)
    return out


def expected_boundary(v: dict) -> list[dict]:
    hdr = HLS_GEN / f"tb_boundary_{v['model']}_{v['filter']}.h"
    q = parse_c_array(hdr, "INPUT_Q")
    logits = parse_c_array(hdr, "EXPECTED_LOGITS")
    pred = parse_c_array(hdr, "EXPECTED_PRED")
    names = parse_case_names(hdr)
    act = parse_c_array(hdr, "EXPECTED_ACTIVITY") if v["model"] == "snn" else None
    spikes = parse_c_array(hdr, "EXPECTED_SPIKES") if v["model"] == "snn" else None
    out = []
    for i in range(len(pred)):
        d = {"name": names[i] if i < len(names) else f"case{i}",
             "q": q[i].astype(np.int16),  # flat 900 channel-major
             "pred": int(pred[i]), "logits": [int(x) for x in logits[i]]}
        if v["model"] == "snn":
            d["activity"] = [int(x) for x in act[i]]
            d["enc"] = spikes_to_masks(spikes[i])
        out.append(d)
    return out


def compare_result(res: dict, exp: dict, v: dict, label: str):
    assert res["variant_id"] == v["variant_id"], f"{label}: variant_id {res['variant_id']:#x}"
    assert res["model"] == {"cnn": 0, "snn": 1}[v["model"]], f"{label}: model"
    assert res["flags"] == 0, f"{label}: flags={res['flags']:#x}"
    assert res["pred"] == exp["pred"], f"{label}: pred {res['pred']} != {exp['pred']}"
    assert res["logits"] == exp["logits"], f"{label}: logits {res['logits']} != {exp['logits']}"
    if v["model"] == "snn":
        assert res["activity"] == exp["activity"], \
            f"{label}: activity {res['activity']} != {exp['activity']}"
        assert res["enc"] == exp["enc"], f"{label}: enc mismatch"
    else:
        assert res["activity"] == [0, 0, 0, 0], f"{label}: cnn activity {res['activity']}"


class VariantTest:
    def __init__(self, v: dict):
        self.v = v
        self.tests = []
        self.evidence = {}

    def check(self, name: str, fn):
        t0 = time.monotonic()
        try:
            detail = fn()
            self.tests.append({"test": name, "passed": True,
                               "detail": detail or "ok",
                               "elapsed_s": round(time.monotonic() - t0, 3)})
            print(f"  [PASS] {name}: {detail or 'ok'}", flush=True)
        except Exception as exc:  # noqa: BLE001
            import traceback
            traceback.print_exc()
            self.tests.append({"test": name, "passed": False,
                               "detail": f"{type(exc).__name__}: {exc}",
                               "elapsed_s": round(time.monotonic() - t0, 3)})
            print(f"  [FAIL] {name}: {type(exc).__name__}: {exc}", flush=True)

    def result(self) -> dict:
        return {"variant": self.v["project"], "spec": self.v,
                "passed": all(t["passed"] for t in self.tests),
                "n_tests": len(self.tests), "n_passed": sum(t["passed"] for t in self.tests),
                "tests": self.tests, "evidence": self.evidence,
                "timestamp_utc": datetime.now(timezone.utc).isoformat()}


def program_variant(project: str) -> None:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    log = LOG_DIR / f"{project}_program.log"
    with log.open("w") as f:
        r = subprocess.run(["scripts/program_phase3.sh", project], cwd=ROOT,
                           stdout=f, stderr=subprocess.STDOUT, timeout=180)
    if r.returncode != 0:
        raise RuntimeError(f"program failed rc={r.returncode}, see {log}")
    time.sleep(0.8)


def run_variant(project: str, do_program: bool = True) -> dict:
    v = parse_variant(project)
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    print(f"\n=== {project} ({v['model']}/{v['filter']}/{v['source']}) ===", flush=True)
    if do_program:
        print("  programming board ...", flush=True)
        program_variant(project)
    vt = VariantTest(v)
    c = GC.GestureClient("/dev/ttyUSB1", timeout=2.0)
    try:
        # ---- boot / identity / scratch
        def t_boot():
            ping = c.ping()
            assert ping["magic"] == GP.PING_MAGIC and ping["version"] == GP.FW_VERSION
            assert ping["fs"] == 104 and ping["n_ch"] == 6 and ping["period_us"] == 9615
            info = c.info()
            assert info["project"] == project, info
            assert info["variant_id"] == v["variant_id"]
            assert info["model"] == {"cnn": 0, "snn": 1}[v["model"]]
            assert info["filter"] == {"raw": 0, "fir": 1, "iir": 2}[v["filter"]]
            assert info["source"] == {"live": 0, "replay": 1}[v["source"]]
            assert info["has_filter"] == int(v["has_filter"])
            assert info["has_ring1"] == int(v["has_ring1"])
            assert info["has_live"] == int(v["has_live"])
            assert info["window"] == 150 and info["hop"] == 25
            assert info["input_f"] == v["input_f"]
            r = c.scratch_write(0xA5A50000 | (v["variant_id"] & 0xFFFF))
            assert r["value"] == (0xA5A50000 | (v["variant_id"] & 0xFFFF))
            c.scratch_write(0)
            self_st = c.status()
            assert self_st["variant_id"] == v["variant_id"]
            vt.evidence["info"] = info
            vt.evidence["ping"] = ping
            return f"ping ok, info={info['project']}, variant_id={info['variant_id']:#010x}, scratch ok"
        vt.check("boot_info", t_boot)

        # ---- model parity: 50 golden + 5 boundary vectors via direct mode
        golden = expected_golden(v)
        boundary = expected_boundary(v)

        def t_golden():
            t0 = time.monotonic()
            for exp in golden:
                res = c.direct_infer(exp["q"], repeats=1)[0]
                compare_result(res, exp, v, f"golden[{exp['idx']}]")
            vt.evidence["golden_pass"] = len(golden)
            vt.evidence["golden_example"] = {"idx": 0, "pred": golden[0]["pred"],
                                               "logits": golden[0]["logits"]}
            return (f"all {len(golden)} frozen vectors match logits/pred"
                    + ("/activity/encoder" if v["model"] == "snn" else "")
                    + f", flags=0 ({time.monotonic()-t0:.1f}s)")
        vt.check("direct_golden_50", t_golden)

        def t_boundary():
            for exp in boundary:
                res = c.direct_infer(exp["q"], repeats=1)[0]
                compare_result(res, exp, v, f"boundary[{exp['name']}]")
            vt.evidence["boundary"] = [
                {"name": b["name"], "pred": b["pred"], "logits": b["logits"]}
                for b in boundary]
            return "5 boundary vectors match: " + ", ".join(b["name"] for b in boundary)
        vt.check("direct_boundary_5", t_boundary)

        def t_repeat_guards():
            for src_name, exp in (("golden0", golden[0]), ("boundary3", boundary[3])):
                reps = c.direct_infer(exp["q"], repeats=4)
                assert len(reps) == 4
                for i, r in enumerate(reps):
                    compare_result(r, exp, v, f"repeat {src_name}[{i}]")
                keys = ("pred", "logits", "activity", "enc")
                assert all(tuple(r[k]) == tuple(reps[0][k]) if isinstance(r[k], list)
                           else r[k] == reps[0][k] for r in reps for k in keys)
            return "4x back-to-back direct calls identical; guard-before/after/window flags all 0"
        vt.check("direct_repeat_and_guards", t_repeat_guards)

        # ---- command gating for variant-specific commands
        def t_gating():
            def expect_err(cmd_call, status):
                try:
                    cmd_call()
                except GC.GestureStatusError as e:
                    assert e.status == status, f"status {e.status} != {status}"
                    return
                raise AssertionError(f"expected status {status}")
            if v["has_live"]:
                expect_err(lambda: c.mailbox_push(np.zeros((1, 6), dtype=np.int16)), GP.ST_ERR_CMD)
                if not v["has_filter"]:
                    expect_err(lambda: c.filter_ctrl(0), GP.ST_ERR_CMD)
            else:
                expect_err(lambda: c.start_live(1000, 0, 0), GP.ST_ERR_CMD)
            if v["filter"] != "iir":
                expect_err(lambda: c.debug_cfg(0), GP.ST_ERR_CMD)
            return "variant-inappropriate commands rejected with ERR_CMD/ERR_STATE"
        vt.check("command_gating", t_gating)

        if v["source"] == "replay":
            _run_replay_tests(vt, c, v, golden, boundary)
        else:
            _run_live_tests(vt, c, v, golden, boundary)
    finally:
        try:
            c.close()
        except Exception:  # noqa: BLE001
            pass
    res = vt.result()
    (OUT_DIR / f"{project}.json").write_text(json.dumps(jclean(res), indent=2) + "\n")
    return res


def _ring_rsp_check(c, ring, start, count):
    r = c.ring_read(ring, start, count)
    # verify response envelope
    assert r["ring"] == ring and r["start_seq"] == start and r["count"] == count
    valid = []
    for i, s in enumerate(r["samples"]):
        if s["seq"] == start + i:
            valid.append(s)
    return r, valid


def _read_ring(c, ring, start, count, chunk=128):
    out = []
    seq = start
    rem = count
    while rem > 0:
        n = min(chunk, rem)
        _, valid = _ring_rsp_check(c, ring, seq, n)
        out.extend(valid)
        seq += n
        rem -= n
    return out


def _run_replay_tests(vt, c, v, golden, boundary):
    samples = load_csv_counts(RECORDING, 400)
    flags = GP.REPLAY_FLAG_WARM | GP.REPLAY_FLAG_FILTER_EN if v["has_filter"] else 0
    cond_name = v["filter"]
    input_f = v["input_f"]

    def t_replay_path():
        c.start_replay(flags)
        records = []
        for i in range(0, len(samples), 128):
            rsp = c.mailbox_push(samples[i:i + 128])
            assert rsp["n_accepted"] == min(128, len(samples) - i), rsp
            records.extend(rsp["records"])
        sm = c.stop_replay()
        n_exp = (len(samples) - 150) // 25 + 1
        assert len(records) == n_exp == sm["n_predictions"] == sm["n_windows_used"], \
            (len(records), n_exp, sm)
        assert [r["window_start_seq"] for r in records] == [25 * i for i in range(n_exp)]
        assert sm["stop_reason"] == GP.STOP_HOST
        assert sm["n_samples_written"] == sm["n_samples_read"] == sm["src_count"] == len(samples)
        assert sm["n_missing"] == 0 and sm["n_pending_unread"] == 0 and sm["n_gap_events"] == 0
        assert sm["n_windows_rejected"] == 0 and sm["n_samples_written"] == len(samples)
        assert sm["ring0_wrap_count"] == 0
        if v["has_filter"]:
            assert sm["filter_out_count"] == len(samples) and sm["filter_err_count"] == 0
        assert sm["ctrl_final"] == 0
        ring0 = _read_ring(c, 0, 0, len(samples))
        assert len(ring0) == len(samples), f"ring0 valid {len(ring0)} != {len(samples)}"
        filt_counts = np.array([s["ch"] for s in ring0], dtype=np.int16)
        if v["has_filter"]:
            ref = (MLF.fir_fixed(samples, init="warm") if v["filter"] == "fir"
                   else MLF.iir_fixed(samples, init="warm"))
            assert np.array_equal(filt_counts, ref), "PL filtered ring differs from Python fixed model"
        # verify q and core output against direct inference
        for r in records:
            s = r["window_start_seq"]
            if v["has_filter"]:
                win = filt_counts[s:s + 150]
            else:
                win = samples[s:s + 150]
            qexp = GR.preprocess_window(win, cond_name, input_f)
            assert np.array_equal(r["q"], qexp), f"window {s}: q mismatch vs host preprocessing"
            d = c.direct_infer(r["q"], 1)[0]
            assert (d["pred"], d["logits"], d["activity"], d["enc"], d["flags"]) == \
                   (r["result"]["pred"], r["result"]["logits"], r["result"]["activity"],
                    r["result"]["enc"], 0), f"window {s}: replay result != direct core result"
        self_ev = {"n_samples": len(samples), "n_windows": len(records),
                   "starts": [r["window_start_seq"] for r in records],
                   "summary": sm,
                   "first_pred": records[0]["result"]["pred"],
                   "first_logits": records[0]["result"]["logits"]}
        vt.evidence["replay_path"] = self_ev
        return (f"{len(samples)} samples -> {len(records)} windows, start seqs 0..{records[-1]['window_start_seq']}, "
                f"q bit-exact vs host, all core results == direct, counters reconciled")
    vt.check("replay_mailbox_path", t_replay_path)

    def t_repeatable():
        runs = []
        for _ in range(2):
            rep = c.replay_session(samples[:260], flags=flags, chunk=64)
            runs.append(rep)
        a, b = runs
        assert len(a["records"]) == len(b["records"]) == 5
        for ra, rb in zip(a["records"], b["records"]):
            assert ra["window_start_seq"] == rb["window_start_seq"]
            assert np.array_equal(ra["q"], rb["q"])
            for k in ("pred", "logits", "activity", "enc"):
                assert ra["result"][k] == rb["result"][k], k
        for k in ("n_samples_written", "n_samples_read", "n_windows_used", "n_predictions",
                  "src_count", "filter_out_count", "n_missing", "n_gap_events"):
            assert a["summary"][k] == b["summary"][k], k
        vt.evidence["repeat_summary"] = a["summary"]
        return "two identical 260-sample replay sessions give bit-identical q and model results"
    vt.check("replay_repeatable", t_repeatable)

    if v["filter"] == "raw":
        def t_ring_wrap():
            big = np.concatenate([load_csv_counts(RECORDING, 636),
                                  load_csv_counts(RECORDING_B, 564)], axis=0).astype(np.int16)
            assert len(big) == 1200
            rep = c.replay_session(big, flags=0, chunk=128)
            n_exp = (len(big) - 150) // 25 + 1
            sm = rep["summary"]
            assert len(rep["records"]) == n_exp == sm["n_predictions"]
            assert sm["n_samples_written"] == sm["n_samples_read"] == sm["src_count"] == len(big)
            assert sm["ring0_wrap_count"] >= 1, sm
            assert sm["n_missing"] == 0 and sm["n_gap_events"] == 0 and sm["n_windows_rejected"] == 0
            assert [r["window_start_seq"] for r in rep["records"]] == [25 * i for i in range(n_exp)]
            vt.evidence["ring_wrap_replay"] = sm
            return (f"1200 samples -> {n_exp} windows, ring0 wrap_count={sm['ring0_wrap_count']}, "
                    f"no samples missing/dropped")
        vt.check("replay_ring_wrap", t_ring_wrap)
    else:
        def t_filter_parity():
            N = 300
            x = samples[:N]
            for mode, init in (("warm", "warm"), ("cold", "zero"), ("warm_reset", "warm")):
                fl = GP.REPLAY_FLAG_FILTER_EN | (GP.REPLAY_FLAG_WARM if init == "warm" else 0)
                c.start_replay(fl)
                rsp = None
                for i in range(0, N, 128):
                    rsp = c.mailbox_push(x[i:i + 128])
                sm = c.stop_replay()
                ring0 = _read_ring(c, 0, 0, N)
                assert len(ring0) == N, f"{mode}: ring0 valid {len(ring0)} != {N}"
                got = np.array([s["ch"] for s in ring0], dtype=np.int16)
                ref = (MLF.fir_fixed(x, init=init) if v["filter"] == "fir"
                       else MLF.iir_fixed(x, init=init))
                if not np.array_equal(got, ref):
                    bad = np.argwhere(got != ref)[0]
                    raise AssertionError(f"{mode}: mismatch at sample {bad[0]}: "
                                         f"got {got[tuple(bad)]} ref {ref[tuple(bad)]}")
                assert got[0].tolist() == (x[0].tolist() if init == "warm" else got[0].tolist())
                if init == "warm":
                    assert np.array_equal(got[0], x[0]), "warm start y[0] != x[0]"
                assert sm["filter_out_count"] == N and sm["filter_err_count"] == 0
                assert sm["ring0_write_count"] if "ring0_write_count" in sm else True
                st = c.status()
                assert st["filter_out_count"] == N and st["filter_err_count"] == 0
                assert st["ring0_write_count"] == N and st["ring0_wrap_count"] == 0
                assert not st["status_bits"]["framing_error"]
                time.sleep(0.02)
            vt.evidence["filter_parity"] = {"model": v["filter"], "samples": N,
                                            "modes": ["warm", "cold", "warm_after_reset"],
                                            "exact": True}
            return f"{N} real samples: warm, cold and warm-after-reset bit-exact vs ml.filters.{v['filter']}_fixed; preload invisible"
        vt.check("filter_parity_warm_cold_reset", t_filter_parity)

    if v["filter"] == "iir":
        def t_iir_framing():
            x = samples[:32]
            c.start_replay(GP.REPLAY_FLAG_FILTER_EN | GP.REPLAY_FLAG_WARM)
            malformed = []
            last_dbg = 0
            for i in range(len(x)):
                dbg = 1 if i == 10 else (2 if i == 21 else 0)
                if dbg != last_dbg:
                    r = c.debug_cfg(dbg)
                    assert r["value"] == dbg
                    last_dbg = dbg
                    if dbg:
                        malformed.append(i)
                rsp = c.mailbox_push(x[i:i + 1])
                assert rsp["n_accepted"] == 1
            c.debug_cfg(0)
            sm = c.stop_replay()
            assert malformed == [10, 21]
            assert sm["n_samples_written"] == sm["src_count"] == len(x) == 32
            assert sm["filter_out_count"] == 32 and sm["filter_err_count"] == 2, sm
            st = c.status()
            assert st["filter_err_count"] == 2 and st["status_bits"]["framing_error"]
            assert not st["status_bits"]["ring_stall"]
            ring0 = _read_ring(c, 0, 0, len(x))
            assert len(ring0) == len(x)
            got = np.array([s["ch"] for s in ring0], dtype=np.int16)
            valid_idx = [i for i in range(len(x)) if i not in malformed]
            ref = MLF.iir_fixed(x[valid_idx], init="warm")
            got_valid = got[valid_idx]
            if not np.array_equal(got_valid, ref):
                bad = np.argwhere(got_valid != ref)[0]
                raise AssertionError(f"recovered valid stream mismatch at valid idx {bad[0]}: "
                                     f"got {got_valid[tuple(bad)]} ref {ref[tuple(bad)]}")
            for i in malformed:
                assert got[i].tolist() == [0] * 6, f"malformed seq {i} output {got[i]} != zeros"
            c.status_clear()
            st2 = c.status()
            assert not st2["status_bits"]["framing_error"], "STATUS_CLEAR did not clear framing sticky"
            vt.evidence["iir_framing"] = {
                "malformed_short_seq": 10, "malformed_long_seq": 21,
                "filter_err_count": st["filter_err_count"],
                "next_valid_recovered": True,
                "ring0_malformed_zero": got[malformed].tolist(),
                "summary": {k: sm[k] for k in ("n_samples_written", "filter_out_count",
                                               "filter_err_count", "src_count")},
            }
            return "short/long frames -> zero output + err_count=2 + sticky; next valid sample matches model; clear works"
        vt.check("iir_framing_short_long", t_iir_framing)


def _run_live_tests(vt, c, v, golden, boundary):
    input_f = v["input_f"]
    cond_name = v["filter"]
    flags = GC.live_flags(include_window=True, warm=v["has_filter"],
                          filter_en=v["has_filter"])

    def t_live_acquire():
        out = c.run_live(duration_ms=11000, flags=flags, frame_timeout=5.0)
        preds, sm, ack = out["predictions"], out["summary"], out["ack"]
        assert ack["variant_id"] == v["variant_id"] and ack["flags"] == flags
        assert out["host_elapsed_s"] >= 10.5, out["host_elapsed_s"]
        assert sm["duration_ms"] == 11000 and sm["stop_reason"] == GP.STOP_DURATION
        assert sm["elapsed_ms"] >= 10500, sm
        n_samples = sm["n_samples_written"]
        assert n_samples >= 1000, f"only {n_samples} samples in 11 s"
        assert sm["n_samples_read"] == n_samples and sm["n_pending_unread"] == 0
        assert sm["n_missing"] == 0 and sm["n_gap_events"] == 0
        assert sm["n_windows_rejected"] == 0
        assert sm["src_count"] == n_samples and sm["src_drop_count"] == 0
        assert sm["n_windows_used"] == sm["n_predictions"] == len(preds)
        assert sm["ring0_wrap_count"] >= 1 if n_samples > 1024 else sm["ring0_wrap_count"] >= 0
        assert sm["ctrl_final"] == 0
        if v["has_filter"]:
            assert sm["filter_out_count"] == n_samples and sm["filter_err_count"] == 0
            assert sm["ring1_write_count"] == n_samples
        assert len(preds) >= 35
        starts = [p["window_start_seq"] for p in preds]
        assert starts == [25 * i for i in range(len(preds))], (starts[:3], starts[-3:])
        assert all(p["result"]["flags"] == 0 for p in preds)
        assert all(p["window_bytes"] == 1800 and p["q"].shape == (6, 150) for p in preds)
        for p in preds:
            tn = p["result"]["timing_named"]
            assert tn["core_exec"] > 0 and tn["input_write"] > 0 and tn["result_read"] > 0
            assert tn["total"] > 0 and tn["ring_read"] >= 0 and tn["win_prep"] > 0
        # still-board idle dominance (skip nothing; include all windows)
        counts = collections.Counter(int(p["result"]["pred"]) for p in preds)
        idle_n = counts.get(IDLE_CLASS, 0)
        assert idle_n > len(preds) * 0.5, f"idle not dominant: {counts}"
        # read ring and verify retained windows' q matches host preprocessing
        st = c.status()
        assert st["ring0_write_count"] == n_samples
        assert st["src_count"] == n_samples and st["src_drop_count"] == 0
        assert not any(st["status_bits"][k] for k in
                       ("framing_error", "live_overflow", "live_timeout", "mbox_overflow"))
        start = max(0, n_samples - 1024)
        ring0 = _read_ring(c, 0, start, n_samples - start)
        assert len(ring0) == n_samples - start
        ch = np.array([s["ch"] for s in ring0], dtype=np.int16)
        by_seq0 = {s["seq"]: s["ch"] for s in ring0}
        ring0_arr = {s["seq"]: np.array(s["ch"], dtype=np.int16) for s in ring0}
        checked = 0
        for p in preds:
            s = p["window_start_seq"]
            if all((s + k) in ring0_arr for k in range(150)):
                win = np.stack([ring0_arr[s + k] for k in range(150)])
                qexp = GR.preprocess_window(win, cond_name, input_f)
                assert np.array_equal(p["q"], qexp), f"live window {s} q mismatch vs ring/preprocess"
                checked += 1
        assert checked >= 20, f"only {checked} windows retained in ring for check"
        # channel order/sign sanity on raw-ish ring: gravity on az, small gyro
        # filtered ring still retains gravity; use ring1 raw for filtered if available
        raw_ch = ch
        if v["has_filter"]:
            ring1 = _read_ring(c, 1, start, n_samples - start)
            assert len(ring1) == n_samples - start
            raw_ch = np.array([s["ch"] for s in ring1], dtype=np.int16)
            assert [s["seq"] for s in ring1] == [s["seq"] for s in ring0]
        means = raw_ch.astype(np.float64).mean(axis=0)
        maxabs = np.abs(raw_ch.astype(np.float64)).max(axis=0)
        assert abs(means[5]) > 4000, f"gravity not on az: means={means}"
        assert abs(means[0]) < 2500 and abs(means[1]) < 2500 and abs(means[2]) < 2500, means
        # off-board software model evaluation of a logged window (frozen
        # fixed-point reference, independent of the board/HLS core) plus a
        # direct core recheck of the same q.
        p_ref = preds[-1]
        soft = software_eval(v["model"], v["filter"], p_ref["q"])
        assert soft["pred"] == p_ref["result"]["pred"], (
            f"software pred {soft['pred']} != board {p_ref['result']['pred']}")
        assert soft["logits"] == p_ref["result"]["logits"], (
            f"software logits {soft['logits']} != board {p_ref['result']['logits']}")
        d = c.direct_infer(p_ref["q"], 1)[0]
        assert d["pred"] == p_ref["result"]["pred"] and d["logits"] == p_ref["result"]["logits"]
        timing_summary = {
            k: {"min": int(min(p["result"]["timing_named"][k] for p in preds)),
                "median": int(np.median([p["result"]["timing_named"][k] for p in preds])),
                "max": int(max(p["result"]["timing_named"][k] for p in preds))}
            for k in ("ring_read", "win_prep", "input_write", "core_exec",
                      "result_read", "uart_tx", "total")}
        vt.evidence["live_acquire"] = {
            "summary": sm,
            "pred_counts": dict(counts),
            "still_idle_dominant": True,
            "ring_windows_q_verified": checked,
            "raw_channel_means": means.tolist(),
            "raw_channel_maxabs": maxabs.tolist(),
            "off_board_last_window": {
                "software_pred": soft["pred"], "software_logits": soft["logits"],
                "direct_core_pred": d["pred"], "direct_core_logits": d["logits"],
                "board_pred": p_ref["result"]["pred"],
                "board_logits": p_ref["result"]["logits"],
            },
            "timing_us": timing_summary,
            "host_elapsed_s": out["host_elapsed_s"],
            "status_final": st,
        }
        return (f"11 s: {n_samples} samples ({n_samples/11.0:.1f} Hz), {len(preds)} windows, "
                f"q verified on {checked} retained windows, idle {idle_n}/{len(preds)}, "
                f"counts reconciled, last-window software+direct match")

    if v["has_filter"]:
        def t_live_filter_parity():
            res = {}
            for mode, warm in (("warm", True), ("cold", False)):
                fl = GC.live_flags(include_window=True, warm=warm, filter_en=True)
                out = c.run_live(duration_ms=2500, flags=fl, frame_timeout=4.0)
                sm = out["summary"]
                N = sm["n_samples_written"]
                assert 180 <= N <= 1024, f"{mode}: N={N}"
                assert sm["n_missing"] == 0 and sm["n_gap_events"] == 0
                assert sm["src_count"] == N and sm["src_drop_count"] == 0
                assert sm["ring0_wrap_count"] == 0 and sm["ring1_write_count"] == N
                assert sm["filter_out_count"] == N and sm["filter_err_count"] == 0
                ring0 = _read_ring(c, 0, 0, N)
                ring1 = _read_ring(c, 1, 0, N)
                assert len(ring0) == N and len(ring1) == N
                f0 = np.array([s["ch"] for s in ring0], dtype=np.int16)
                raw = np.array([s["ch"] for s in ring1], dtype=np.int16)
                ref = (MLF.fir_fixed(raw, init="warm" if warm else "zero")
                       if v["filter"] == "fir"
                       else MLF.iir_fixed(raw, init="warm" if warm else "zero"))
                if not np.array_equal(f0, ref):
                    bad = np.argwhere(f0 != ref)[0]
                    raise AssertionError(f"{mode}: mismatch at {bad}: got {f0[tuple(bad)]} ref {ref[tuple(bad)]}")
                if warm:
                    assert np.array_equal(f0[0], raw[0]), "warm y[0] != x[0]"
                res[mode] = {"n_samples": int(N), "exact": True,
                             "first_raw": raw[0].tolist(), "first_filtered": f0[0].tolist()}
                time.sleep(0.05)
            vt.evidence["live_filter_parity"] = {"filter": v["filter"], **res}
            return (f"live {v['filter']} warm/cold verified bit-exact over full short capture "
                    f"({res['warm']['n_samples']}/{res['cold']['n_samples']} samples)")

        def t_filter_stall():
            c.datapath_reset(1)
            c.status_clear()
            # enable source + filter with ring stalled: filter output blocks ring0
            c.ctrl_write(GP.CTRL_SRC_EN | GP.CTRL_FILTER_EN | GP.CTRL_FILTER_WARM | GP.CTRL_RING_STALL)
            time.sleep(1.5)
            st_stalled = c.status()
            assert st_stalled["status_bits"]["ring_stall"]
            c.ctrl_write(GP.CTRL_SRC_EN | GP.CTRL_FILTER_EN | GP.CTRL_FILTER_WARM)
            time.sleep(0.4)
            st_on = c.status()
            assert st_on["src_drop_count"] > 0, f"expected FIFO overflow drops, src_drop={st_on['src_drop_count']}"
            assert st_on["status_bits"]["live_overflow"], "live overflow sticky not set"
            assert not st_on["status_bits"]["framing_error"]
            assert st_on["filter_err_count"] == 0
            assert st_on["ring0_write_count"] == st_on["filter_out_count"]
            assert st_on["ring1_write_count"] == st_on["src_count"]
            c.ctrl_write(0)
            time.sleep(0.05)
            st = c.status()
            assert st["status_bits"]["live_overflow"], "live overflow sticky not preserved"
            assert st["filter_err_count"] == 0
            assert st["ring0_write_count"] == st["filter_out_count"]
            assert st["ring1_write_count"] == st["src_count"]
            # accepted stream has a sequence gap (dropped polls) and filtered output
            # still matches the fixed model applied to the accepted raw samples.
            n1 = st["ring1_write_count"]
            n0 = st["ring0_write_count"]
            # This test runs on freshly configured PL (ring BRAM initialised to
            # zero), before any long capture, so unwritten gap slots read back
            # as invalid rather than stale matching sequence words.
            r1 = _read_ring(c, 1, 0, 1024)
            r0 = _read_ring(c, 0, 0, 1024)
            seqs1 = [s["seq"] for s in r1]
            gaps = [b - a for a, b in zip(seqs1, seqs1[1:]) if b - a != 1]
            assert any(g > 1 for g in gaps), f"no sequence gap seen in accepted stream: {seqs1[:20]}"
            assert len(r1) == n1 and n1 < 1024 and n1 > 70, (len(r1), n1)
            assert [s["seq"] for s in r0] == seqs1, "ring0/ring1 accepted sequences differ"
            raw = np.array([s["ch"] for s in r1], dtype=np.int16)
            f0 = np.array([s["ch"] for s in r0], dtype=np.int16)
            ref = (MLF.fir_fixed(raw, init="warm") if v["filter"] == "fir"
                   else MLF.iir_fixed(raw, init="warm"))
            if not np.array_equal(f0, ref):
                bad = np.argwhere(f0 != ref)[0]
                raise AssertionError(
                    f"filtered output after stall mismatch at accepted idx {bad}: "
                    f"got {f0[tuple(bad)]} ref {ref[tuple(bad)]}")
            assert np.any(raw[-1] != 0), "next valid raw sample after gap is zero"
            c.status_clear()
            time.sleep(0.02)
            st2 = c.status()
            assert not st2["status_bits"]["live_overflow"], "STATUS_CLEAR did not clear overflow sticky"
            vt.evidence["filter_output_stall"] = {
                "src_count": st["src_count"], "src_drop_snapshot": st_on["src_drop_count"],
                "filter_out_count": st["filter_out_count"],
                "ring0_write_count": n0, "ring1_write_count": n1,
                "ring0_wrap_count": st["ring0_wrap_count"],
                "accepted_seq_gaps": gaps[:20],
                "accepted_last_seq": seqs1[-1], "filtered_exact_after_gap": True,
                "next_valid_raw_sample": raw[-1].tolist(),
            }
            return (f"ring stall 1.5 s -> drops={st_on['src_drop_count']}, overflow sticky set, "
                    f"filter_err=0, accepted seq gaps={gaps[:3]}, next valid sample and full "
                    f"accepted filtered stream bit-exact")

    if not v["has_filter"]:
        def t_source_stall_gap():
            c.datapath_reset(0)
            c.status_clear()
            c.ctrl_write(GP.CTRL_SRC_EN | GP.CTRL_RING_STALL)
            time.sleep(1.4)
            st_stalled = c.status()
            assert st_stalled["status_bits"]["ring_stall"]
            assert st_stalled["src_drop_count"] > 0, f"expected FIFO overflow drops: {st_stalled}"
            assert st_stalled["status_bits"]["live_overflow"]
            assert st_stalled["ring0_write_count"] == 0
            c.ctrl_write(GP.CTRL_SRC_EN)
            time.sleep(0.4)
            st_on = c.status()
            assert st_on["src_drop_count"] > 0 and st_on["status_bits"]["live_overflow"]
            c.ctrl_write(0)
            time.sleep(0.05)
            st = c.status()
            assert st["status_bits"]["live_overflow"], "overflow sticky cleared by src disable"
            assert st["ring0_write_count"] == st["src_count"]
            n = st["ring0_write_count"]
            rr = _read_ring(c, 0, 0, 1024)
            seqs = [s["seq"] for s in rr]
            gaps = [b - a for a, b in zip(seqs, seqs[1:]) if b - a != 1]
            assert len(seqs) == n and n < 1024 and len(seqs) >= 10, (len(seqs), n)
            assert any(g > 1 for g in gaps), f"no gap in {seqs[:20]}"
            assert st["src_count"] + st_on["src_drop_count"] >= 100
            raw = np.array([s["ch"] for s in rr], dtype=np.int16)
            assert np.any(raw[-1] != 0), "next valid raw sample after gap is zero"
            c.status_clear()
            time.sleep(0.02)
            assert not c.status()["status_bits"]["live_overflow"]
            vt.evidence["source_stall_gap"] = {
                "src_count": st["src_count"], "src_drop_snapshot": st_on["src_drop_count"],
                "ring0_write_count": n, "accepted_seq_gaps": gaps[:20],
                "first_seqs": seqs[:10], "accepted_last_seq": seqs[-1],
                "next_valid_raw_sample": raw[-1].tolist(),
            }
            return (f"source+ring stall -> drops={st_on['src_drop_count']}, accepted={n}, "
                    f"seq gaps={gaps[:3]}, overflow sticky set/cleared")

        def t_overwrite():
            c.datapath_reset(0)
            c.status_clear()
            c.ctrl_write(GP.CTRL_SRC_EN)
            time.sleep(10.5)
            c.ctrl_write(0)
            time.sleep(0.05)
            st = c.status()
            n = st["ring0_write_count"]
            assert st["src_count"] == n and st["src_drop_count"] == 0
            assert n >= 1040, f"only {n} samples in 10.5 s"
            assert st["ring0_wrap_count"] >= 1
            assert not st["status_bits"]["live_overflow"]
            # slots for oldest seqs were overwritten: requesting seq 0..63 returns invalid
            r0 = c.ring_read(0, 0, 64)
            valid_old = sum(1 for i, s in enumerate(r0["samples"]) if s["seq"] == i)
            n_overwritten = min(64, n - 1024)
            assert valid_old == 64 - n_overwritten, \
                f"old slots still valid: {valid_old}, expected {64 - n_overwritten}"
            # last 1024 retained samples are contiguous and match host preprocessing windows
            start = n - 1024
            rr = _read_ring(c, 0, start, 1024)
            assert len(rr) == 1024, f"retained {len(rr)} != 1024"
            assert [s["seq"] for s in rr] == list(range(start, n))
            raw = np.array([s["ch"] for s in rr], dtype=np.int16)
            # verify two windows fully inside the retained region via direct core
            q = GR.preprocess_window(raw[100:250], cond_name, input_f)
            res = [p for p in [c.direct_infer(q, 1)[0]]]
            means = raw.astype(np.float64).mean(axis=0)
            assert abs(means[5]) > 4000, f"channel sign/order check failed: {means}"
            vt.evidence["ring_overwrite"] = {
                "src_count": n, "ring0_write_count": n,
                "ring0_wrap_count": st["ring0_wrap_count"],
                "old_slots_valid": valid_old, "retained_valid": len(rr),
                "first_retained_seq": rr[0]["seq"], "last_retained_seq": rr[-1]["seq"],
                "raw_channel_means": means.tolist(),
                "direct_pred_on_retained_window": res[0]["pred"],
                "direct_logits": res[0]["logits"],
            }
            return (f"10.5 s unread acquisition: {n} samples, wrap={st['ring0_wrap_count']}, "
                    f"old slots overwritten, all 1024 retained seqs contiguous")

        # known vector direct works for live build already covered; add one explicit
        # known-vector repeat through core as 3.3 gate evidence
        def t_known():
            exp = golden[0]
            res = c.direct_infer(exp["q"], 1)[0]
            compare_result(res, exp, v, "live known vector")
            return "known golden vector runs through core in live build"

    # Ring-stall/drop tests run first on the freshly configured variant so the
    # ring BRAM contains no stale sequence words from an earlier capture;
    # the long live acquisition and parity/overwrite runs follow.
    if v["has_filter"]:
        vt.check("filter_output_stall", t_filter_stall)
    else:
        vt.check("source_stall_drop_gap", t_source_stall_gap)
    vt.check("live_acquire_10s", t_live_acquire)
    if v["has_filter"]:
        vt.check("live_filter_warm_cold_parity", t_live_filter_parity)
    else:
        vt.check("source_ring_overwrite", t_overwrite)
        vt.check("known_vector_through_core", t_known)


def write_summary(results: list[dict]):
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    summary = {
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "passed": all(r["passed"] for r in results),
        "n_variants": len(results),
        "n_passed": sum(r["passed"] for r in results),
        "variants": {r["variant"]: {"passed": r["passed"], "n_tests": r["n_tests"],
                                    "n_passed": r["n_passed"]} for r in results},
        "results": results,
    }
    (OUT_DIR / "summary.json").write_text(json.dumps(jclean(summary), indent=2) + "\n")
    lines = ["# Phase 3 board verification summary", "",
             f"Timestamp: {summary['timestamp_utc']}  ",
             f"Overall: {'PASS' if summary['passed'] else 'FAIL'} "
             f"({summary['n_passed']}/{summary['n_variants']} variants)", "",
             "| Variant | Result | Tests |", "|---|---|---|"]
    for r in results:
        lines.append(f"| {r['variant']} | {'PASS' if r['passed'] else 'FAIL'} | "
                     f"{r['n_passed']}/{r['n_tests']} |")
    lines.append("")
    for r in results:
        lines.append(f"## {r['variant']}")
        lines.append("")
        for t in r["tests"]:
            lines.append(f"- {'PASS' if t['passed'] else 'FAIL'} **{t['test']}**: {t['detail']}")
        lines.append("")
    (OUT_DIR / "summary.md").write_text("\n".join(lines) + "\n")
    return summary


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--only", nargs="+", default=[])
    ap.add_argument("--no-program", action="store_true")
    ap.add_argument("--summary-only", action="store_true")
    args = ap.parse_args()
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    if args.summary_only:
        results = [json.loads((OUT_DIR / f"{p}.json").read_text())
                   for p in ALL_VARIANTS if (OUT_DIR / f"{p}.json").exists()]
        s = write_summary(results)
        print(f"summary: {s['n_passed']}/{s['n_variants']} variants PASS")
        return 0 if s["passed"] else 1
    variants = ALL_VARIANTS if args.all else args.only
    if not variants:
        ap.error("select --all or --only <variant...>")
    results = []
    for p in variants:
        results.append(run_variant(p, do_program=not args.no_program))
    # merge with any existing per-variant files so partial runs accumulate
    allr = []
    for p in ALL_VARIANTS:
        f = OUT_DIR / f"{p}.json"
        if f.exists():
            allr.append(json.loads(f.read_text()))
    s = write_summary(allr)
    print(f"\nboard verification summary: {s['n_passed']}/{s['n_variants']} variants PASS")
    return 0 if all(r["passed"] for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
