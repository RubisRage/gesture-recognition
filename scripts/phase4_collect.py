#!/usr/bin/env python3
"""Phase 4 aggregation: validate evidence and write phase4_summary.{json,md}.

Reads only the Phase 4 evidence under results/phase4/ and the frozen
manifest; never touches the board.  Recomputes metrics, parity and timing
statistics from the per-window / per-session arrays stored with the JSON
records, validates schemas, provenance hashes, repetition counts and board
reports, and writes:

  results/phase4/phase4_summary.json
  results/phase4/phase4_summary.md

Exit code 0 only when the campaign is complete and every validation passes;
1 otherwise (missing/extra files and every failed check are listed).

Usage:
  python3 scripts/phase4_collect.py           # validate + write summary
  python3 scripts/phase4_collect.py --check   # validate only (no writes)
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "host"))
sys.path.insert(0, str(ROOT / "scripts"))

import phase4_common as P4  # noqa: E402

SCHEMA = "phase4-summary-v1"
OUT_JSON = P4.P4 / "phase4_summary.json"
OUT_MD = P4.P4 / "phase4_summary.md"
MANIFEST = P4.P4 / "manifest.json"

DIRECT_REPEATS = 3
SHUFFLED_N = 200
STILL_DURATION_MS = 30000
REPEATS = 3
TEST_REPLAY_CHUNKS = 1262  # sum(ceil(n_rec / 128)) over the 472 frozen test recordings
FILTER_STICKY = ("framing_error", "live_overflow", "live_timeout", "mbox_overflow")

EXPECTED_DIRECT = list(P4.REPLAY_VARIANTS)
EXPECTED_REPLAY = list(P4.REPLAY_VARIANTS)
EXPECTED_LIVE = list(P4.LIVE_VARIANTS)

LIMITATIONS = [
    "Active gesture, incomplete-gesture and unknown-gesture trials were not performed in "
    "Phase 4; no claim is made that unknown gestures are rejected (the core has no reject "
    "output). Live evidence is still-board only.",
    "Drawing-speed and sensor-orientation robustness were not measured in Phase 4.",
    "Power values are Vivado routed vectorless estimates (per-report Confidence Level; "
    "Low for live builds, Medium for replay builds) and energy was not measured.",
    "Primary accuracy uses the exact 2745 frozen protocol v1.1 test windows sent via "
    "DIRECT_INFER on the six replay builds. Board replay emits 25-grid windows; only "
    "the subset coinciding with a frozen protocol window carries a supplementary "
    "accuracy figure and non-protocol emitted windows are unlabelled.",
    "The accuracy input route is the frozen dataset route (float32 X -> quantize_input); "
    "the physical int16 route (per-recording warm filter + preprocess_window) is used "
    "for stream/replay/live parity. Preflight quantifies the LSB differences between "
    "the two routes.",
    "Rate and capture live runs are reported separately and never pooled together.",
]


class Issues:
    def __init__(self):
        self.items: list[str] = []
        self.warnings: list[str] = []

    def chk(self, cond, msg) -> bool:
        if not cond:
            self.items.append(str(msg))
        return bool(cond)

    def warn(self, msg) -> None:
        self.warnings.append(str(msg))


# ---------------------------------------------------------------- helpers
def _live_flags(include_window: bool, has_filter: bool) -> int:
    return ((0x01 if include_window else 0) | (0x02 if has_filter else 0)
            | (0x04 if has_filter else 0))


def _replay_flags(has_filter: bool) -> int:
    return (0x01 | 0x02) if has_filter else 0


def accounting_scenarios(project: str) -> list[str]:
    """Scenario matrix of docs/14-phase4-plan.md section 2.4 (mirrors
    host/phase4_accounting.py::scenarios_for)."""
    v = P4.parse_variant(project)
    if v["source"] == "live":
        return ["filter_stall" if v["has_filter"] else "source_stall_gap",
                "unread_overwrite"]
    sc = ["replay_backpressure", "ring_wrap_active"]
    if v["filter"] == "iir":
        sc.append("iir_framing")
    return sc


def _proj_input_rel(project: str) -> str:
    v = P4.parse_variant(project)
    return f"results/phase4/inputs/{v['model']}_{v['filter']}_test_q.npz"


def _metrics(y, pred) -> dict:
    """Confusion matrix, accuracy, macro-F1 and per-class metrics (sklearn
    semantics with zero_division=0, as ml/model_utils.compute_metrics)."""
    y = np.asarray(y, dtype=np.int64)
    pred = np.asarray(pred, dtype=np.int64)
    k = len(P4.CLASS_NAMES)
    cm = np.zeros((k, k), dtype=np.int64)
    np.add.at(cm, (y, pred), 1)
    n = int(cm.sum())
    per = {}
    f1s = []
    for i, name in enumerate(P4.CLASS_NAMES):
        tp = int(cm[i, i])
        fp = int(cm[:, i].sum()) - tp
        fn = int(cm[i, :].sum()) - tp
        precision = tp / (tp + fp) if (tp + fp) else 0.0
        recall = tp / (tp + fn) if (tp + fn) else 0.0
        f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) else 0.0
        per[name] = {"precision": float(precision), "recall": float(recall),
                     "f1": float(f1), "support": int(cm[i, :].sum())}
        f1s.append(f1)
    return {
        "accuracy": (float(np.trace(cm) / n) if n else 0.0),
        "macro_f1": float(np.mean(f1s)),
        "per_class": per,
        "confusion_matrix": cm.tolist(),
        "n": n,
    }


def _metrics_close(a, b, tol=1e-12) -> bool:
    if a is None or b is None:
        return False
    if int(a.get("n", -1)) != int(b.get("n", -2)):
        return False
    for key in ("accuracy", "macro_f1"):
        if abs(float(a[key]) - float(b[key])) > tol:
            return False
    if a.get("confusion_matrix") != b.get("confusion_matrix"):
        return False
    pa, pb = a.get("per_class", {}), b.get("per_class", {})
    if set(pa) != set(pb):
        return False
    for c in pa:
        for key in ("precision", "recall", "f1"):
            if abs(float(pa[c][key]) - float(pb[c][key])) > tol:
                return False
        if int(pa[c]["support"]) != int(pb[c]["support"]):
            return False
    return True


def _stats_close(a, b, rtol=1e-9) -> bool:
    if not isinstance(a, dict) or not isinstance(b, dict):
        return False
    if int(a.get("n", -1)) != int(b.get("n", -2)):
        return False
    for key in ("mean", "median", "min", "max", "std", "p5", "p95"):
        va, vb = a.get(key), b.get(key)
        if va is None or vb is None:
            if va is not vb:
                return False
            continue
        if abs(float(va) - float(vb)) > rtol * max(1.0, abs(float(va)), abs(float(vb))):
            return False
    return True


def _timing_rows_named(timing, names) -> list[dict]:
    names = [str(x) for x in names]
    return [dict(zip(names, row)) for row in np.asarray(timing).tolist()]


def _check_variant(rec, project, iss, tag) -> bool:
    v = P4.parse_variant(project)
    var = rec.get("variant") or {}
    ok = True
    for key in ("project", "model", "filter", "source"):
        ok &= iss.chk(var.get(key) == v[key], f"{tag}: variant.{key} {var.get(key)!r} != {v[key]!r}")
    ok &= iss.chk(int(var.get("variant_id", -1)) == v["variant_id"],
                  f"{tag}: variant.variant_id {var.get('variant_id')} != {v['variant_id']}")
    ok &= iss.chk(var.get("expected_variant_id_hex") == v["expected_variant_id_hex"],
                  f"{tag}: expected_variant_id_hex {var.get('expected_variant_id_hex')!r}")
    ok &= iss.chk(rec.get("protocol_id") == P4.PROTOCOL_ID,
                  f"{tag}: protocol_id {rec.get('protocol_id')!r}")
    return bool(ok)


def _check_provenance(rec, project, manifest, iss, tag) -> bool:
    prov = rec.get("provenance") or {}
    frozen = manifest.get("frozen", {})
    ok = True
    ok &= iss.chk(prov.get("project") == project, f"{tag}: provenance.project {prov.get('project')!r}")
    bpath = P4.rel(P4.bitstream_path(project))
    epath = P4.rel(P4.elf_path(project))
    b = prov.get("bitstream") or {}
    e = prov.get("elf") or {}
    ok &= iss.chk(b.get("path") == bpath and b.get("sha256") == frozen.get(bpath, {}).get("sha256"),
                  f"{tag}: bitstream provenance differs from manifest frozen hash")
    ok &= iss.chk(e.get("path") == epath and e.get("sha256") == frozen.get(epath, {}).get("sha256"),
                  f"{tag}: ELF provenance differs from manifest frozen hash")
    ok &= iss.chk(int(prov.get("variant_id", -1)) == P4.parse_variant(project)["variant_id"],
                  f"{tag}: provenance.variant_id")
    scripts = prov.get("scripts") or {}
    ok &= iss.chk(bool(scripts), f"{tag}: provenance.scripts empty")
    for s, h in scripts.items():
        p = P4.ROOT / s
        cur = P4.sha256_file(p) if p.exists() else None
        if cur != h:
            ok = iss.chk(False, f"{tag}: script {s} hash differs from record provenance "
                                f"(record {str(h)[:12]}, current {str(cur)[:12]}): record was "
                                f"produced by a different script version")
    return bool(ok)


def _check_board_info(rec, project, iss, tag) -> bool:
    v = P4.parse_variant(project)
    bi = rec.get("board_info") or {}
    ok = isinstance(bi, dict)
    if ok and bi:
        ok &= iss.chk(bi.get("project") == project and int(bi.get("variant_id", -1)) == v["variant_id"],
                      f"{tag}: board_info project/variant_id mismatch")
    return bool(ok)


# ---------------------------------------------------------- manifest/preflight
def validate_manifest(manifest, iss) -> dict:
    info = {"schema": manifest.get("schema"), "protocol_id": manifest.get("protocol_id"),
            "created_utc": manifest.get("created_utc"),
            "n_frozen": len(manifest.get("frozen", {})),
            "n_inputs": len(manifest.get("inputs", {})),
            "n_scripts": len(manifest.get("scripts", {})),
            "frozen_ok": 0, "inputs_ok": 0, "scripts_ok": 0}
    iss.chk(manifest.get("schema") == "phase4-manifest-v1",
            f"manifest: schema {manifest.get('schema')!r}")
    iss.chk(manifest.get("protocol_id") == P4.PROTOCOL_ID,
            f"manifest: protocol_id {manifest.get('protocol_id')!r}")
    for relp, rec in manifest.get("frozen", {}).items():
        p = P4.ROOT / relp
        if p.exists() and P4.sha256_file(p) == rec.get("sha256"):
            info["frozen_ok"] += 1
        else:
            iss.chk(False, f"manifest: frozen file missing or changed: {relp}")
    for relp, rec in manifest.get("inputs", {}).items():
        p = P4.ROOT / relp
        if p.exists() and P4.sha256_file(p) == rec.get("file_sha256"):
            info["inputs_ok"] += 1
        else:
            iss.chk(False, f"manifest: prepared input missing or changed: {relp}")
    mscripts = manifest.get("scripts", {})
    for s in P4.PHASE4_SCRIPTS:
        p = P4.ROOT / s
        if s not in mscripts:
            iss.chk(False, f"manifest: Phase 4 script not hashed in manifest: {s} "
                           f"(re-run scripts/phase4_prepare.py after final script edits)")
            continue
        if not p.exists() or P4.sha256_file(p) != mscripts[s]:
            iss.chk(False, f"manifest: Phase 4 script changed since manifest was written: {s}")
            continue
        info["scripts_ok"] += 1
    for s, h in mscripts.items():
        if s in P4.PHASE4_SCRIPTS:
            continue
        p = P4.ROOT / s
        if p.exists() and P4.sha256_file(p) == h:
            info["scripts_ok"] += 1
        else:
            iss.chk(False, f"manifest: hashed script missing or changed: {s}")
    return info


def validate_preflight(pre, manifest, iss) -> tuple[dict, bool]:
    ok = True
    tag = "preflight"
    ok &= iss.chk(pre.get("schema") == "phase4-host-reference-v1", f"{tag}: schema")
    ok &= iss.chk(pre.get("protocol_id") == P4.PROTOCOL_ID, f"{tag}: protocol_id")
    configs = pre.get("configs", {})
    ok &= iss.chk(set(configs) == {f"{m}_{c}" for m in P4.MODELS for c in P4.FILTERS},
                  f"{tag}: config keys {sorted(configs)}")
    out_configs = {}
    for key in [f"{m}_{c}" for m in P4.MODELS for c in P4.FILTERS]:
        c = configs.get(key)
        if c is None:
            continue
        ok &= iss.chk(c.get("frozen_metrics_match") is True, f"{tag}/{key}: frozen_metrics_match not True")
        ok &= iss.chk(c.get("max_abs_metric_diff") == 0.0, f"{tag}/{key}: max_abs_metric_diff {c.get('max_abs_metric_diff')}")
        ok &= iss.chk((c.get("software_eval_spot") or {}).get("all_match") is True,
                      f"{tag}/{key}: software_eval spot check failed")
        m = c.get("metrics") or {}
        ok &= iss.chk(int(m.get("n", -1)) == P4.TEST_N_WINDOWS, f"{tag}/{key}: metrics.n {m.get('n')}")
        sup = {k: int((m.get("per_class") or {}).get(k, {}).get("support", -1)) for k in P4.CLASS_NAMES}
        ok &= iss.chk(sup == P4.TEST_EXPECTED_SUPPORT, f"{tag}/{key}: class support {sup}")
        inp_rel = c.get("input_file")
        mi = manifest.get("inputs", {}).get(inp_rel, {})
        ok &= iss.chk(mi.get("sha256") == c.get("input_content_sha256"),
                      f"{tag}/{key}: input content sha != manifest")
        out_configs[key] = {
            "model": c.get("model"), "condition": c.get("condition"), "input_f": c.get("input_f"),
            "reference": c.get("reference"),
            "metrics_fixed": m,
            "accuracy_float": c.get("accuracy_float"),
            "macro_f1_float": c.get("macro_f1_float"),
            "float_fixed_agreement": c.get("float_fixed_agreement"),
            "q_route": c.get("q_route"),
            "software_eval_spot": c.get("software_eval_spot"),
            "activity": c.get("activity"),
            "input_file": inp_rel,
            "input_content_sha256": c.get("input_content_sha256"),
        }
    info = {
        "schema": pre.get("schema"), "created_utc": pre.get("created_utc"),
        "test_split": pre.get("test_split"),
        "prepared_inputs_match_previous_run": pre.get("prepared_inputs_match_previous_run"),
        "configs": out_configs,
    }
    return info, bool(ok)


def load_input_bundles(manifest, iss) -> dict:
    bundles = {}
    for model in P4.MODELS:
        for cond in P4.FILTERS:
            key = f"{model}_{cond}"
            relp = f"results/phase4/inputs/{key}_test_q.npz"
            rec = manifest.get("inputs", {}).get(relp)
            p = P4.ROOT / relp
            if rec is None or not p.exists():
                iss.chk(False, f"inputs: missing prepared input bundle {relp}")
                continue
            try:
                z = np.load(p)
                keys = ("q_tm", "q_cm", "y", "label", "recording_id", "window_id",
                        "start", "ref_logits", "ref_pred")
                bundle = {k: z[k] for k in keys}
            except Exception as e:  # noqa: BLE001
                iss.chk(False, f"inputs/{key}: unreadable ({e})")
                continue
            cs = P4.sha256_arrays([bundle[k] for k in keys])
            iss.chk(cs == rec.get("sha256"), f"inputs/{key}: content sha != manifest")
            iss.chk(len(bundle["y"]) == P4.TEST_N_WINDOWS, f"inputs/{key}: n={len(bundle['y'])}")
            bundles[key] = bundle
    return bundles


# ------------------------------------------------------------ accuracy direct
def _check_accuracy_common(rec, project, tag, manifest, iss) -> bool:
    ok = True
    ok &= _check_variant(rec, project, iss, tag)
    ok &= _check_provenance(rec, project, manifest, iss, tag)
    ok &= _check_board_info(rec, project, iss, tag)
    ok &= iss.chk(rec.get("complete") is True, f"{tag}: complete != True")
    return bool(ok)


def validate_direct(project, manifest, bundles, pre, iss):
    v = P4.parse_variant(project)
    key = f"{v['model']}_{v['filter']}"
    tag = f"{project}/direct"
    ddir = P4.P4 / "accuracy" / project
    dpath, npath, png = ddir / "direct.json", ddir / "direct_records.npz", ddir / "confusion.png"
    missing = [P4.rel(p) for p in (dpath, npath, png) if not p.exists()]
    if missing:
        iss.chk(False, f"{tag}: missing evidence files {missing}")
        return None
    try:
        rec = P4.read_json(dpath)
        z = np.load(npath)
    except Exception as e:  # noqa: BLE001
        iss.chk(False, f"{tag}: unreadable evidence ({e})")
        return None
    ok = True
    ok &= iss.chk(rec.get("schema") == "phase4-accuracy-direct-v1",
                  f"{tag}: schema {rec.get('schema')!r}")
    ok &= _check_accuracy_common(rec, project, tag, manifest, iss)
    st = rec.get("settings") or {}
    ok &= iss.chk(st.get("repeats") == DIRECT_REPEATS, f"{tag}: settings.repeats {st.get('repeats')}")
    ok &= iss.chk(st.get("shuffled_n") == SHUFFLED_N, f"{tag}: settings.shuffled_n {st.get('shuffled_n')}")
    inp = rec.get("inputs") or {}
    inp_rel = _proj_input_rel(project)
    binp = manifest.get("inputs", {}).get(inp_rel, {})
    bundle = bundles.get(key)
    ok &= iss.chk(inp.get("path") == inp_rel, f"{tag}: inputs.path {inp.get('path')!r}")
    ok &= iss.chk(inp.get("file_sha256") == binp.get("file_sha256"),
                  f"{tag}: inputs.file_sha256 != manifest")
    ok &= iss.chk(inp.get("content_sha256") == binp.get("sha256"),
                  f"{tag}: inputs.content_sha256 != manifest")
    ok &= iss.chk(inp.get("n_windows_total") == P4.TEST_N_WINDOWS and
                  inp.get("n_windows_run") == P4.TEST_N_WINDOWS,
                  f"{tag}: inputs.n_windows {inp.get('n_windows_run')}/{inp.get('n_windows_total')}")
    ok &= iss.chk(inp.get("model") == v["model"] and inp.get("condition") == v["filter"]
                  and inp.get("input_f") == v["input_f"], f"{tag}: inputs model/condition/input_f")
    ok &= iss.chk(png.stat().st_size > 0, f"{tag}: confusion.png is empty")
    needed = ("index", "y", "label", "recording_id", "window_id", "start", "pred",
              "logits", "ref_pred", "ref_logits", "activity", "enc", "timing",
              "timing_names", "host_call_ms", "repeat_agree", "repeat_max_logit_diff",
              "shuf_index", "shuf_pred", "shuf_logits", "shuf_timing", "shuf_host_call_ms")
    miss = [k for k in needed if k not in z.files]
    if miss:
        iss.chk(False, f"{tag}: direct_records.npz missing arrays {miss}")
        return None
    y, pred, logits = z["y"], z["pred"], z["logits"]
    ref_pred, ref_logits = z["ref_pred"], z["ref_logits"]
    n = int(len(y))
    ok &= iss.chk(n == P4.TEST_N_WINDOWS, f"{tag}: n={n}")
    if bundle is not None and n == P4.TEST_N_WINDOWS:
        ok &= iss.chk(np.array_equal(y, bundle["y"]), f"{tag}: npz y != input bundle y")
        ok &= iss.chk(np.array_equal(ref_pred, bundle["ref_pred"]), f"{tag}: npz ref_pred != input bundle")
        ok &= iss.chk(np.array_equal(ref_logits, bundle["ref_logits"]), f"{tag}: npz ref_logits != input bundle")
        ok &= iss.chk(np.array_equal(z["label"], bundle["label"]), f"{tag}: label != input bundle")
        ok &= iss.chk(np.array_equal(z["recording_id"], bundle["recording_id"]),
                      f"{tag}: recording_id != input bundle")
        ok &= iss.chk(np.array_equal(z["window_id"], bundle["window_id"]),
                      f"{tag}: window_id != input bundle")
        ok &= iss.chk(np.array_equal(z["start"], bundle["start"]), f"{tag}: start != input bundle")
    ok &= iss.chk(np.array_equal(z["index"], np.arange(n)), f"{tag}: index is not 0..n-1")
    metrics = _metrics(y, pred)
    summ = rec.get("summary") or {}
    ok &= iss.chk(_metrics_close(metrics, summ.get("metrics")),
                  f"{tag}: recomputed board metrics != summary.metrics")
    pre_cfg = (pre.get("configs") or {}).get(key, {})
    pre_metrics = pre_cfg.get("metrics_fixed") or pre_cfg.get("metrics")
    ok &= iss.chk(_metrics_close(summ.get("reference_metrics"), pre_metrics),
                  f"{tag}: summary.reference_metrics != preflight frozen metrics")
    matches_frozen = _metrics_close(metrics, pre_metrics)
    ok &= iss.chk(bool(summ.get("matches_frozen_metrics")) == matches_frozen,
                  f"{tag}: matches_frozen_metrics flag inconsistent with recomputed metrics")
    agree = summ.get("agreement_vs_reference") or {}
    pred_eq = int((pred == ref_pred).sum())
    logits_eq = int(np.all(logits == ref_logits, axis=1).sum())
    maxdiff = int(np.abs(logits.astype(np.int64) - ref_logits.astype(np.int64)).max()) if n else 0
    both_eq = (pred == ref_pred) & np.all(logits == ref_logits, axis=1)
    n_mism = int(np.count_nonzero(~both_eq))
    ok &= iss.chk(int(agree.get("n", -1)) == n and int(agree.get("pred_equal", -1)) == pred_eq
                  and int(agree.get("logits_equal", -1)) == logits_eq,
                  f"{tag}: agreement counts != recomputed (pred {agree.get('pred_equal')}/{pred_eq}, "
                  f"logits {agree.get('logits_equal')}/{logits_eq})")
    ok &= iss.chk(int(agree.get("max_abs_logit_diff", -1)) == maxdiff,
                  f"{tag}: agreement.max_abs_logit_diff {agree.get('max_abs_logit_diff')} != {maxdiff}")
    ok &= iss.chk(int(agree.get("n_mismatches", -1)) == n_mism,
                  f"{tag}: agreement.n_mismatches {agree.get('n_mismatches')} != {n_mism}")
    rc = summ.get("repeat_consistency") or {}
    rep_agree = np.asarray(z["repeat_agree"], dtype=bool)
    rep_maxdiff = np.asarray(z["repeat_max_logit_diff"], dtype=np.int64)
    ok &= iss.chk(bool(rc.get("all_agree")) == bool(rep_agree.all()),
                  f"{tag}: repeat all_agree inconsistent")
    ok &= iss.chk(int(rc.get("n_disagree", -1)) == int((~rep_agree).sum()),
                  f"{tag}: repeat n_disagree inconsistent")
    ok &= iss.chk(int(rc.get("max_abs_logit_diff_across_repeats", -1)) == int(rep_maxdiff.max()) if n else True,
                  f"{tag}: repeat max diff inconsistent")
    sp = summ.get("shuffled_pass") or {}
    shuf_idx = np.asarray(z["shuf_index"], dtype=np.int64)
    shuf_pred, shuf_logits = z["shuf_pred"], z["shuf_logits"]
    shuf_ok = (len(shuf_idx) == SHUFFLED_N and len(np.unique(shuf_idx)) == SHUFFLED_N
               and int(shuf_idx.min()) >= 0 and int(shuf_idx.max()) < n)
    ok &= iss.chk(shuf_ok, f"{tag}: shuffled index invalid")
    if shuf_ok:
        ok &= iss.chk(int(sp.get("n", -1)) == SHUFFLED_N, f"{tag}: shuffled n {sp.get('n')}")
        ok &= iss.chk(int(sp.get("pred_equal_ref", -1)) == int((shuf_pred == ref_pred[shuf_idx]).sum()),
                      f"{tag}: shuffled pred_equal_ref inconsistent")
        ok &= iss.chk(int(sp.get("logits_equal_ref", -1)) ==
                      int(np.all(shuf_logits == ref_logits[shuf_idx], axis=1).sum()),
                      f"{tag}: shuffled logits_equal_ref inconsistent")
        ok &= iss.chk(int(sp.get("pred_equal_full_pass", -1)) ==
                      int((shuf_pred == pred[shuf_idx]).sum()),
                      f"{tag}: shuffled pred_equal_full_pass inconsistent")
        ok &= iss.chk(int(sp.get("logits_equal_full_pass", -1)) ==
                      int(np.all(shuf_logits == logits[shuf_idx], axis=1).sum()),
                      f"{tag}: shuffled logits_equal_full_pass inconsistent")
        ok &= iss.chk(int(sp.get("n_in_full_pass", -1)) == SHUFFLED_N,
                      f"{tag}: shuffled n_in_full_pass {sp.get('n_in_full_pass')}")
    tnames = [str(x) for x in z["timing_names"]]
    ok &= iss.chk(tnames == list(P4.TIMING_NAMES), f"{tag}: timing_names {tnames}")
    tstats = P4.timing_stats(_timing_rows_named(z["timing"], tnames))
    host_stats = P4.stats(z["host_call_ms"])
    shuf_tstats = P4.timing_stats(_timing_rows_named(z["shuf_timing"], tnames))
    shuf_host_stats = P4.stats(z["shuf_host_call_ms"])
    td = summ.get("timing_direct") or {}
    for k in P4.TIMING_NAMES:
        ok &= iss.chk(_stats_close(tstats.get(k), (td.get("stages_us") or {}).get(k)),
                      f"{tag}: timing_direct.stages_us.{k} != recomputed")
        ok &= iss.chk(_stats_close(shuf_tstats.get(k), (td.get("shuffled_stages_us") or {}).get(k)),
                      f"{tag}: timing_direct.shuffled_stages_us.{k} != recomputed")
    ok &= iss.chk(_stats_close(host_stats, td.get("host_call_ms")),
                  f"{tag}: timing_direct.host_call_ms != recomputed")
    ok &= iss.chk(_stats_close(shuf_host_stats, td.get("shuffled_host_call_ms")),
                  f"{tag}: timing_direct.shuffled_host_call_ms != recomputed")
    return {
        "project": project, "model": v["model"], "filter": v["filter"],
        "variant_id_hex": v["expected_variant_id_hex"],
        "created_utc": rec.get("created_utc"),
        "valid": bool(ok),
        "board_metrics": metrics,
        "matches_frozen_metrics": bool(matches_frozen),
        "reference": {
            "metrics_fixed": pre_metrics,
            "accuracy_float": pre_cfg.get("accuracy_float"),
            "macro_f1_float": pre_cfg.get("macro_f1_float"),
            "float_fixed_agreement": pre_cfg.get("float_fixed_agreement"),
            "reference_file": pre_cfg.get("reference"),
        },
        "agreement": {
            "n": n, "pred_equal": pred_eq,
            "pred_agree_rate": (pred_eq / n) if n else None,
            "logits_equal": logits_eq,
            "logits_agree_rate": (logits_eq / n) if n else None,
            "max_abs_logit_diff": maxdiff, "n_mismatches": n_mism,
            "mismatches_listed": int(agree.get("mismatches_listed", 0)),
            "mismatches": list(agree.get("mismatches") or [])[:20],
        },
        "repeat_consistency": {
            "repeats": int(rc.get("repeats", DIRECT_REPEATS)),
            "all_agree": bool(rep_agree.all()),
            "n_disagree": int((~rep_agree).sum()),
            "max_abs_logit_diff_across_repeats": int(rep_maxdiff.max()) if n else 0,
        },
        "shuffled_pass": {
            "n": int(sp.get("n", 0)), "seed": sp.get("seed"),
            "pred_equal_ref": int(sp.get("pred_equal_ref", 0)),
            "logits_equal_ref": int(sp.get("logits_equal_ref", 0)),
            "pred_equal_full_pass": int(sp.get("pred_equal_full_pass", 0)),
            "logits_equal_full_pass": int(sp.get("logits_equal_full_pass", 0)),
            "n_in_full_pass": int(sp.get("n_in_full_pass", 0)),
            "n_mismatches": int(sp.get("n_mismatches", 0)),
        },
        "timing": {"stages_us": tstats, "host_call_ms": host_stats,
                   "shuffled_stages_us": shuf_tstats, "shuffled_host_call_ms": shuf_host_stats},
        "confusion_png": P4.rel(png),
        "records_file": P4.rel(npath),
    }


# ------------------------------------------------------------ replay parity
def validate_replay(project, manifest, bundles, iss):
    v = P4.parse_variant(project)
    key = f"{v['model']}_{v['filter']}"
    tag = f"{project}/replay"
    ddir = P4.P4 / "accuracy" / project
    rpath, npath = ddir / "replay.json", ddir / "replay_records.npz"
    missing = [P4.rel(p) for p in (rpath, npath) if not p.exists()]
    if missing:
        iss.chk(False, f"{tag}: missing evidence files {missing}")
        return None
    try:
        rec = P4.read_json(rpath)
        z = np.load(npath)
    except Exception as e:  # noqa: BLE001
        iss.chk(False, f"{tag}: unreadable evidence ({e})")
        return None
    ok = True
    ok &= iss.chk(rec.get("schema") == "phase4-accuracy-replay-v1",
                  f"{tag}: schema {rec.get('schema')!r}")
    ok &= _check_accuracy_common(rec, project, tag, manifest, iss)
    inp = rec.get("inputs") or {}
    inp_rel = _proj_input_rel(project)
    bundle = bundles.get(key)
    ok &= iss.chk(inp.get("test_recording_list") == "results/phase4/inputs/cnn_raw_test_q.npz",
                  f"{tag}: inputs.test_recording_list {inp.get('test_recording_list')!r}")
    ok &= iss.chk(inp.get("n_recordings_run") == P4.TEST_RECORDINGS and
                  inp.get("n_recordings_total") == P4.TEST_RECORDINGS,
                  f"{tag}: inputs.n_recordings {inp.get('n_recordings_run')}/{inp.get('n_recordings_total')}")
    st = rec.get("settings") or {}
    exp_flags = _replay_flags(v["has_filter"])
    ok &= iss.chk(st.get("chunk_samples") == 128, f"{tag}: settings.chunk_samples {st.get('chunk_samples')}")
    ok &= iss.chk(st.get("flags") == exp_flags, f"{tag}: settings.flags {st.get('flags')} != {exp_flags}")
    ok &= iss.chk(bool(st.get("warm")) == v["has_filter"] and
                  bool(st.get("filter_en")) == v["has_filter"], f"{tag}: settings warm/filter_en")
    summ = rec.get("summary") or {}
    ok &= iss.chk(summ.get("n_recordings") == P4.TEST_RECORDINGS, f"{tag}: n_recordings {summ.get('n_recordings')}")
    ok &= iss.chk(summ.get("n_sessions_ok") == P4.TEST_RECORDINGS and
                  summ.get("n_sessions_failed") == 0,
                  f"{tag}: sessions ok/failed {summ.get('n_sessions_ok')}/{summ.get('n_sessions_failed')}")
    ok &= iss.chk(summ.get("violations") == [], f"{tag}: summary.violations non-empty")
    ok &= iss.chk(summ.get("n_samples") == P4.TEST_SAMPLES_TOTAL, f"{tag}: n_samples {summ.get('n_samples')}")
    ok &= iss.chk(summ.get("n_chunks") == TEST_REPLAY_CHUNKS, f"{tag}: n_chunks {summ.get('n_chunks')}")
    ok &= iss.chk(summ.get("n_windows_emitted") == P4.TEST_REPLAY_WINDOWS,
                  f"{tag}: n_windows_emitted {summ.get('n_windows_emitted')}")
    exp = summ.get("expected") or {}
    ok &= iss.chk(exp == {"n_recordings": P4.TEST_RECORDINGS, "n_samples": P4.TEST_SAMPLES_TOTAL,
                          "n_windows": P4.TEST_REPLAY_WINDOWS}, f"{tag}: summary.expected {exp}")
    tot = summ.get("counters_totals") or {}
    exp_tot = {
        "n_samples_written": P4.TEST_SAMPLES_TOTAL, "n_samples_read": P4.TEST_SAMPLES_TOTAL,
        "n_missing": 0, "n_pending_unread": 0, "n_gap_events": 0,
        "n_windows_used": P4.TEST_REPLAY_WINDOWS, "n_windows_rejected": 0,
        "n_predictions": P4.TEST_REPLAY_WINDOWS, "src_count": P4.TEST_SAMPLES_TOTAL,
        "src_drop_count": 0,
    }
    if v["has_filter"]:
        exp_tot.update({"filter_out_count": P4.TEST_SAMPLES_TOTAL, "filter_err_count": 0})
    else:
        exp_tot.update({"filter_out_count": 0, "filter_err_count": 0,
                        "ring1_write_count": 0, "ring1_wrap_count": 0})
    for k, val in exp_tot.items():
        ok &= iss.chk(int(tot.get(k, -1)) == val, f"{tag}: counters_totals.{k} {tot.get(k)} != {val}")
    ok &= iss.chk(summ.get("counters_reconciled") is True, f"{tag}: counters_reconciled not True")
    needed = ("recording_id", "start", "window_index", "t_us", "flags", "pred", "logits",
              "ref_pred", "ref_logits", "q_equal", "result_equal", "result_ok",
              "in_protocol", "y", "label", "window_id", "q_sha256", "timing",
              "timing_names", "rec_id", "rec_n_samples", "rec_n_chunks",
              "rec_n_windows", "rec_ok", "rec_wrap_count", "rec_push_ms_sum", "rec_session_ms")
    miss = [k for k in needed if k not in z.files]
    if miss:
        iss.chk(False, f"{tag}: replay_records.npz missing arrays {miss}")
        return None
    pred, ref_pred = z["pred"], z["ref_pred"]
    logits, ref_logits = z["logits"], z["ref_logits"]
    W = int(len(pred))
    ok &= iss.chk(W == P4.TEST_REPLAY_WINDOWS, f"{tag}: npz windows {W}")
    rec_ok = np.asarray(z["rec_ok"], dtype=bool)
    rec_ids = [str(x) for x in z["rec_id"]]
    ok &= iss.chk(len(rec_ids) == P4.TEST_RECORDINGS, f"{tag}: rec_id count {len(rec_ids)}")
    ok &= iss.chk(int(rec_ok.sum()) == P4.TEST_RECORDINGS, f"{tag}: rec_ok {int(rec_ok.sum())}/{len(rec_ok)}")
    ok &= iss.chk(int(np.asarray(z["rec_n_samples"]).sum()) == P4.TEST_SAMPLES_TOTAL,
                  f"{tag}: sum rec_n_samples {int(np.asarray(z['rec_n_samples']).sum())}")
    ok &= iss.chk(int(np.asarray(z["rec_n_chunks"]).sum()) == TEST_REPLAY_CHUNKS,
                  f"{tag}: sum rec_n_chunks {int(np.asarray(z['rec_n_chunks']).sum())}")
    ok &= iss.chk(int(np.asarray(z["rec_n_windows"]).sum()) == P4.TEST_REPLAY_WINDOWS,
                  f"{tag}: sum rec_n_windows {int(np.asarray(z['rec_n_windows']).sum())}")
    ok &= iss.chk(bool(np.all(np.asarray(z["flags"]) == 0)),
                  f"{tag}: per-window result flags not all 0")
    ok &= iss.chk(np.all(np.asarray(z["start"]) % 25 == 0), f"{tag}: start not on the 25-grid")
    if bundle is not None:
        ok &= iss.chk(set(rec_ids) == set(str(x) for x in bundle["recording_id"]),
                      f"{tag}: rec_id set != frozen test recording ids")
    q_equal = np.asarray(z["q_equal"], dtype=bool)
    result_equal = np.asarray(z["result_equal"], dtype=bool)
    result_ok_arr = np.asarray(z["result_ok"], dtype=bool)
    qp = summ.get("q_parity") or {}
    ok &= iss.chk(int(qp.get("n_checked", -1)) == W and int(qp.get("n_equal", -1)) == int(q_equal.sum()),
                  f"{tag}: q_parity {qp.get('n_equal')}/{qp.get('n_checked')} != npz {int(q_equal.sum())}/{W}")
    ok &= iss.chk(qp.get("rate") is None or abs(float(qp["rate"]) - float(q_equal.mean())) < 1e-12,
                  f"{tag}: q_parity.rate inconsistent")
    rp = summ.get("result_parity") or {}
    pred_eq = int((pred == ref_pred).sum())
    logits_eq = int(np.all(logits == ref_logits, axis=1).sum())
    mism_mask = ~(q_equal & result_equal & result_ok_arr)
    n_mism = int(mism_mask.sum())
    ok &= iss.chk(int(rp.get("n_checked", -1)) == W and int(rp.get("pred_equal", -1)) == pred_eq
                  and int(rp.get("logits_equal", -1)) == logits_eq
                  and int(rp.get("result_equal", -1)) == int(result_equal.sum())
                  and int(rp.get("result_ok", -1)) == int(result_ok_arr.sum()),
                  f"{tag}: result_parity counts != recomputed")
    ok &= iss.chk(int(rp.get("n_mismatches", -1)) == n_mism,
                  f"{tag}: result_parity.n_mismatches {rp.get('n_mismatches')} != {n_mism}")
    ok &= iss.chk(rp.get("rate") is None or abs(float(rp["rate"]) - float(result_equal.mean())) < 1e-12,
                  f"{tag}: result_parity.rate inconsistent")
    ov = summ.get("overlap") or {}
    in_prot = np.asarray(z["in_protocol"], dtype=bool)
    y_ov = np.asarray(z["y"])[in_prot]
    board_ov = _metrics(y_ov, pred[in_prot])
    ref_ov = _metrics(y_ov, ref_pred[in_prot])
    ok &= iss.chk(int(ov.get("n", -1)) == int(in_prot.sum()),
                  f"{tag}: overlap.n {ov.get('n')} != npz {int(in_prot.sum())}")
    ok &= iss.chk(_metrics_close(ov.get("metrics"), board_ov),
                  f"{tag}: overlap.metrics != recomputed board overlap metrics")
    ok &= iss.chk(_metrics_close(ov.get("reference_metrics"), ref_ov),
                  f"{tag}: overlap.reference_metrics != recomputed reference overlap metrics")
    ok &= iss.chk(int(ov.get("n_correct", -1)) == int((pred[in_prot] == y_ov).sum()),
                  f"{tag}: overlap.n_correct inconsistent")
    ok &= iss.chk(int(ov.get("n_reference_correct", -1)) == int((ref_pred[in_prot] == y_ov).sum()),
                  f"{tag}: overlap.n_reference_correct inconsistent")
    det = summ.get("determinism") or {}
    single = det.get("single") or {}
    seq = det.get("sequence_result") or {}
    ok &= iss.chk(single.get("identical") is True and seq.get("identical") is True,
                  f"{tag}: determinism not identical (single={single.get('identical')}, "
                  f"sequence={seq.get('identical')})")
    tnames = [str(x) for x in z["timing_names"]]
    ok &= iss.chk(tnames == list(P4.TIMING_NAMES), f"{tag}: timing_names {tnames}")
    tstats = P4.timing_stats(_timing_rows_named(z["timing"], tnames))
    tr = summ.get("timing_replay") or {}
    for k in P4.TIMING_NAMES:
        ok &= iss.chk(_stats_close(tstats.get(k), (tr.get("stages_us") or {}).get(k)),
                      f"{tag}: timing_replay.stages_us.{k} != recomputed")
    rec_ns = np.asarray(z["rec_n_samples"], dtype=np.int64)
    rec_nc = np.asarray(z["rec_n_chunks"], dtype=np.int64)
    rec_push = np.asarray(z["rec_push_ms_sum"], dtype=np.float64)
    rec_ms = np.asarray(z["rec_session_ms"], dtype=np.float64)
    push_per_chunk = [float(rec_push[i] / rec_nc[i]) for i in range(len(rec_push)) if rec_nc[i] > 0]
    ok &= iss.chk(_stats_close(P4.stats(push_per_chunk), tr.get("push_ms_per_chunk")),
                  f"{tag}: push_ms_per_chunk stats != recomputed")
    ok &= iss.chk(_stats_close(P4.stats(rec_ms), tr.get("session_host_elapsed_ms")),
                  f"{tag}: session_host_elapsed_ms stats != recomputed")
    total_push = float(rec_push.sum())
    ok &= iss.chk(tr.get("push_ms_total") is not None and
                  abs(float(tr["push_ms_total"]) - total_push) < 1e-6 * max(1.0, total_push),
                  f"{tag}: push_ms_total {tr.get('push_ms_total')} != {total_push}")
    ok &= iss.chk(tr.get("push_ms_overall_mean_per_chunk") is not None and
                  abs(float(tr["push_ms_overall_mean_per_chunk"]) - total_push / TEST_REPLAY_CHUNKS)
                  < 1e-6 * max(1.0, total_push / TEST_REPLAY_CHUNKS),
                  f"{tag}: push_ms_overall_mean_per_chunk inconsistent")
    return {
        "project": project, "model": v["model"], "filter": v["filter"],
        "variant_id_hex": v["expected_variant_id_hex"],
        "created_utc": rec.get("created_utc"),
        "valid": bool(ok),
        "flags": exp_flags,
        "q_route": "physical int16 route (per-recording warm filter + gesture_reference.preprocess_window)",
        "n_recordings": int(summ.get("n_recordings", 0)),
        "n_sessions_ok": int(summ.get("n_sessions_ok", 0)),
        "n_sessions_failed": int(summ.get("n_sessions_failed", 0)),
        "n_samples": int(summ.get("n_samples", 0)),
        "n_chunks": int(summ.get("n_chunks", 0)),
        "n_windows_emitted": W,
        "counters_totals": {k: int(tot[k]) for k in tot if isinstance(tot[k], (int, float))},
        "counters_reconciled": bool(summ.get("counters_reconciled")),
        "q_parity": {"n_checked": W, "n_equal": int(q_equal.sum()),
                     "rate": float(q_equal.mean()) if W else None},
        "result_parity": {
            "n_checked": W, "pred_equal": pred_eq, "logits_equal": logits_eq,
            "result_equal": int(result_equal.sum()), "result_ok": int(result_ok_arr.sum()),
            "rate": float(result_equal.mean()) if W else None,
            "n_mismatches": n_mism,
            "mismatches_listed": int(rp.get("mismatches_listed", 0)),
            "mismatches": list(rp.get("mismatches") or [])[:20],
        },
        "overlap": {
            "n": int(in_prot.sum()),
            "accuracy": board_ov["accuracy"], "macro_f1": board_ov["macro_f1"],
            "n_correct": int((pred[in_prot] == y_ov).sum()),
            "metrics": board_ov, "reference_metrics": ref_ov,
            "note": ov.get("note"),
        },
        "determinism": {
            "single_recording": det.get("single_recording"),
            "sequence": det.get("sequence"),
            "single": single, "sequence_result": seq,
        },
        "timing": {
            "stages_us": tstats,
            "push_ms_per_chunk": P4.stats(push_per_chunk),
            "session_host_elapsed_ms": P4.stats(rec_ms),
            "push_ms_total": total_push,
            "push_ms_overall_mean_per_chunk": total_push / TEST_REPLAY_CHUNKS,
        },
        "records_file": P4.rel(npath),
    }


# --------------------------------------------------------------- live still
def _live_common_checks(rec, project, mode, rep, tag, manifest, iss):
    v = P4.parse_variant(project)
    ok = True
    ok &= iss.chk(rec.get("schema") == "phase4-live-still-v1", f"{tag}: schema {rec.get('schema')!r}")
    ok &= _check_variant(rec, project, iss, tag)
    ok &= _check_provenance(rec, project, manifest, iss, tag)
    ok &= _check_board_info(rec, project, iss, tag)
    run = rec.get("run") or {}
    exp_flags = _live_flags(mode == "capture", v["has_filter"])
    ok &= iss.chk(run.get("mode") == mode, f"{tag}: run.mode {run.get('mode')!r}")
    ok &= iss.chk(int(run.get("repeat", -1)) == rep, f"{tag}: run.repeat {run.get('repeat')}")
    ok &= iss.chk(int(run.get("flags", -1)) == exp_flags,
                  f"{tag}: run.flags {run.get('flags')} != {exp_flags}")
    ok &= iss.chk(int(run.get("duration_ms", -1)) == STILL_DURATION_MS,
                  f"{tag}: duration_ms {run.get('duration_ms')}")
    ok &= iss.chk(rec.get("ok") is True, f"{tag}: ok != True")
    ok &= iss.chk(int(rec.get("violations_count", -1)) == 0,
                  f"{tag}: violations_count {rec.get('violations_count')}")
    ok &= iss.chk(rec.get("failed_checks") == [], f"{tag}: failed_checks {rec.get('failed_checks')}")
    checks = rec.get("checks") or {}
    bad = [k for k, val in checks.items() if not val]
    ok &= iss.chk(bool(checks) and not bad, f"{tag}: failed checks {bad[:5]}")
    sm = rec.get("summary") or {}
    N = int(sm.get("n_samples_written", 0))
    n_read = int(sm.get("n_samples_read", 0))
    pending = int(sm.get("n_pending_unread", 0))
    ok &= iss.chk(n_read + pending == N, f"{tag}: read+pending {n_read + pending} != written {N}")
    ok &= iss.chk(N >= 150 and pending <= 1, f"{tag}: N={N} pending={pending}")
    ok &= iss.chk(int(sm.get("n_missing", -1)) == 0 and int(sm.get("n_gap_events", -1)) == 0 and
                  int(sm.get("n_windows_rejected", -1)) == 0 and
                  int(sm.get("src_drop_count", -1)) == 0,
                  f"{tag}: missing/gap/rejected/drop not zero")
    ok &= iss.chk(int(sm.get("src_count", -1)) == N, f"{tag}: src_count {sm.get('src_count')} != {N}")
    exp_wrap = (N - 1) // 1024 if N >= 1 else 0
    ok &= iss.chk(int(sm.get("ring0_wrap_count", -1)) == exp_wrap,
                  f"{tag}: ring0_wrap_count {sm.get('ring0_wrap_count')} != {exp_wrap}")
    exp_win = (n_read - 150) // 25 + 1 if n_read >= 150 else 0
    ok &= iss.chk(int(sm.get("n_windows_used", -1)) == exp_win and
                  int(sm.get("n_predictions", -1)) == exp_win,
                  f"{tag}: windows_used/predictions {sm.get('n_windows_used')}/{sm.get('n_predictions')} != {exp_win}")
    if v["has_filter"]:
        ok &= iss.chk(int(sm.get("filter_out_count", -1)) == N and
                      int(sm.get("filter_err_count", -1)) == 0,
                      f"{tag}: filter_out/filter_err {sm.get('filter_out_count')}/{sm.get('filter_err_count')}")
        ok &= iss.chk(int(sm.get("ring1_write_count", -1)) == N and
                      int(sm.get("ring1_wrap_count", -1)) == exp_wrap,
                      f"{tag}: ring1 write/wrap {sm.get('ring1_write_count')}/{sm.get('ring1_wrap_count')}")
    else:
        ok &= iss.chk(int(sm.get("filter_out_count", -1)) == 0 and
                      int(sm.get("filter_err_count", -1)) == 0 and
                      int(sm.get("ring1_write_count", -1)) == 0 and
                      int(sm.get("ring1_wrap_count", -1)) == 0,
                      f"{tag}: raw build filter/ring1 counters not zero")
    rate = rec.get("rate") or {}
    ok &= iss.chk(bool(rate.get("prediction_period_plausible")) and
                  bool(rate.get("first_prediction_delay_plausible")),
                  f"{tag}: period/first-prediction plausibility flag false")
    sr = rate.get("sample_rate_hz")
    ok &= iss.chk(sr is not None and 95.0 <= float(sr) <= 112.0, f"{tag}: sample_rate_hz {sr}")
    ok &= iss.chk(rate.get("t_us_monotonic") is True and rate.get("host_rx_t_monotonic") is True,
                  f"{tag}: monotonic flags false")
    ok &= iss.chk(bool(rec.get("ack", {}).get("variant_id", -1)) is not False, f"{tag}: ack missing")
    return bool(ok), N, exp_win


def _filter_item(f: dict) -> dict:
    keys = ("applicable", "clock_mhz", "busy_cycles_before", "busy_cycles_after",
            "busy_cycles_delta_before_to_after", "last_latency_cycles", "busy_us_total",
            "busy_cycles_per_sample", "busy_us_per_sample", "busy_cycles_per_window",
            "busy_us_per_window", "last_latency_us")
    return {k: f.get(k) for k in keys}


def _class_item(pred_arr, cls: dict, tag, iss) -> tuple[dict, bool]:
    n = int(len(pred_arr))
    counts = {name: int((pred_arr == i).sum()) for i, name in enumerate(P4.CLASS_NAMES)}
    idle = counts["idle"]
    n_exc = int(sum(1 for x in pred_arr if int(x) != P4.IDLE_CLASS))
    frac = (idle / n) if n else None
    ok = True
    ok &= iss.chk(cls.get("prediction_counts_all_classes") == counts,
                  f"{tag}: class counts != recomputed")
    ok &= iss.chk(int(cls.get("idle_count", -1)) == idle, f"{tag}: idle_count {cls.get('idle_count')} != {idle}")
    if frac is not None:
        ok &= iss.chk(cls.get("idle_fraction") is not None and
                      abs(float(cls["idle_fraction"]) - frac) < 1e-12,
                      f"{tag}: idle_fraction inconsistent")
    ok &= iss.chk(bool(cls.get("idle_dominant")) == bool(n > 0 and idle > n / 2.0),
                  f"{tag}: idle_dominant inconsistent")
    ok &= iss.chk(int(cls.get("n_exceptions", -1)) == n_exc,
                  f"{tag}: n_exceptions {cls.get('n_exceptions')} != {n_exc}")
    item = {
        "prediction_counts": {k: counts[k] for k in P4.CLASS_NAMES if counts[k]},
        "prediction_counts_all_classes": counts,
        "idle_count": idle, "idle_fraction": frac,
        "idle_dominant": bool(n > 0 and idle > n / 2.0),
        "n_exceptions": n_exc,
        "exceptions": cls.get("exceptions") or [],
        "exceptions_truncated": bool(cls.get("exceptions_truncated")),
    }
    return item, bool(ok)


def validate_live(project, manifest, iss) -> dict:
    v = P4.parse_variant(project)
    out = {"project": project, "model": v["model"], "filter": v["filter"],
           "variant_id_hex": v["expected_variant_id_hex"],
           "runs": {"rate": [], "capture": []}}
    rate_rows_pool: list[dict] = []
    rate_dt_pool: list[np.ndarray] = []
    cap_rows_pool: list[dict] = []
    cap_pool = {"pe": 0, "le": 0, "qc": 0, "qe": 0, "n": 0, "idle": 0, "exc": 0, "N": 0, "ms": 0}
    for mode in ("rate", "capture"):
        for rep in (1, 2, 3):
            tag = f"{project}/{mode}/run{rep}"
            jpath = P4.P4 / "live" / "still" / f"{project}_{mode}_run{rep}.json"
            npath = jpath.with_suffix(".npz")
            missing = [P4.rel(p) for p in ([jpath] + ([npath] if mode == "capture" else []))
                       if not p.exists()]
            if missing:
                iss.chk(False, f"{tag}: missing evidence files {missing}")
                continue
            try:
                rec = P4.read_json(jpath)
            except Exception as e:  # noqa: BLE001
                iss.chk(False, f"{tag}: unreadable JSON ({e})")
                continue
            ok, N, exp_win = _live_common_checks(rec, project, mode, rep, tag, manifest, iss)
            sm = rec.get("summary") or {}
            stored_stats = (rec.get("timing") or {}).get("stats_us") or {}
            if mode == "rate":
                preds = rec.get("predictions") or []
                ok &= iss.chk(len(preds) == exp_win, f"{tag}: predictions {len(preds)} != {exp_win}")
                rows = [p["timing_named"] for p in preds]
                tstats = P4.timing_stats(rows)
                for k in P4.TIMING_NAMES:
                    ok &= iss.chk(_stats_close(tstats.get(k), stored_stats.get(k)),
                                  f"{tag}: timing {k} != recomputed")
                pred_arr = np.asarray([int(p["pred"]) for p in preds], dtype=np.int64)
                cls_item, cok = _class_item(pred_arr, rec.get("classes") or {}, tag, iss)
                ok &= cok
                rate = rec.get("rate") or {}
                t_us = np.asarray([int(p["t_us"]) for p in preds], dtype=np.int64)
                seq = np.asarray([int(p["window_start_seq"]) for p in preds], dtype=np.int64)
                ok &= iss.chk(int(rate.get("n_windows", -1)) == len(preds), f"{tag}: rate.n_windows")
                ok &= iss.chk(bool(np.all(seq == 25 * np.arange(len(preds)))),
                              f"{tag}: window_start_seq not 25*k")
                dt = np.diff(t_us).astype(np.float64) if len(preds) > 1 else np.array([])
                if len(preds):
                    ok &= iss.chk(rate.get("first_prediction_t_us") == int(t_us[0]),
                                  f"{tag}: first_prediction_t_us inconsistent")
                if dt.size:
                    ok &= iss.chk(_stats_close(P4.stats(dt), rate.get("prediction_period_us")),
                                  f"{tag}: prediction_period_us != recomputed")
                    ok &= iss.chk(abs(float(rate.get("prediction_rate_hz_from_t_us", -1)) -
                                      1e6 / float(dt.mean())) < 1e-6,
                                  f"{tag}: prediction_rate_hz_from_t_us != recomputed")
                bad_t = 0
                for p in preds:
                    tn = p["timing_named"]
                    if int(tn["uart_rx"]) != 0 or int(tn["core_exec"]) <= 0 or \
                            int(tn["total"]) != int(tn["ring_read"]) + int(tn["win_prep"]) + \
                            int(tn["input_write"]) + int(tn["core_exec"]) + int(tn["result_read"]):
                        bad_t += 1
                ok &= iss.chk(bad_t == 0, f"{tag}: {bad_t} predictions violate timing invariants")
                out["runs"]["rate"].append({
                    "repeat": rep, "valid": bool(ok), "created_utc": rec.get("created_utc"),
                    "n_samples": N, "elapsed_ms": int(sm.get("elapsed_ms", 0)),
                    "host_elapsed_s": rec.get("host_elapsed_s"),
                    "sample_rate_hz": rate.get("sample_rate_hz"),
                    "n_windows": len(preds),
                    "first_prediction_t_us": rate.get("first_prediction_t_us"),
                    "prediction_period_us": rate.get("prediction_period_us"),
                    "prediction_rate_hz_from_t_us": rate.get("prediction_rate_hz_from_t_us"),
                    "prediction_rate_hz_span": rate.get("prediction_rate_hz_span"),
                    "prediction_period_plausible": rate.get("prediction_period_plausible"),
                    "first_prediction_delay_plausible": rate.get("first_prediction_delay_plausible"),
                    "classes": cls_item,
                    "filter": _filter_item(rec.get("filter") or {}),
                    "timing_us": tstats,
                    "failed_checks": [k for k, x in (rec.get("checks") or {}).items() if not x],
                })
                rate_rows_pool.extend(rows)
                if dt.size:
                    rate_dt_pool.append(dt)
            else:
                try:
                    z = np.load(npath)
                except Exception as e:  # noqa: BLE001
                    iss.chk(False, f"{tag}: unreadable npz ({e})")
                    continue
                needed = ("window_index", "window_start_seq", "t_us", "pred", "logits",
                          "timing", "timing_names", "pred_equal", "logits_equal",
                          "q_checked", "q_equal", "q_max_abs_diff", "ring0_seq", "ring0_ch")
                miss = [k for k in needed if k not in z.files]
                if miss:
                    iss.chk(False, f"{tag}: capture npz missing arrays {miss}")
                    continue
                pred_arr = np.asarray(z["pred"], dtype=np.int64)
                n = int(len(pred_arr))
                ok &= iss.chk(n == exp_win, f"{tag}: capture npz windows {n} != {exp_win}")
                tnames = [str(x) for x in z["timing_names"]]
                ok &= iss.chk(tnames == list(P4.TIMING_NAMES), f"{tag}: timing_names {tnames}")
                rows = _timing_rows_named(z["timing"], tnames)
                tstats = P4.timing_stats(rows)
                for k in P4.TIMING_NAMES:
                    ok &= iss.chk(_stats_close(tstats.get(k), stored_stats.get(k)),
                                  f"{tag}: timing {k} != recomputed")
                cls_item, cok = _class_item(pred_arr, rec.get("classes") or {}, tag, iss)
                ok &= cok
                seq = np.asarray(z["window_start_seq"], dtype=np.int64)
                ok &= iss.chk(bool(np.all(seq == 25 * np.arange(n))), f"{tag}: window_start_seq not 25*k")
                ok &= iss.chk(np.array_equal(np.asarray(z["window_index"]), np.arange(n)),
                              f"{tag}: window_index not 0..n-1")
                cap = rec.get("capture") or {}
                par = cap.get("parity") or {}
                pe = np.asarray(z["pred_equal"], dtype=bool)
                le = np.asarray(z["logits_equal"], dtype=bool)
                ok &= iss.chk(int(par.get("n_windows", -1)) == n and
                              int(par.get("pred_equal", -1)) == int(pe.sum()) and
                              int(par.get("logits_equal", -1)) == int(le.sum()),
                              f"{tag}: parity counts != npz")
                ok &= iss.chk(bool(par.get("all_pred_equal")) == bool(pe.all()) and
                              bool(par.get("all_logits_equal")) == bool(le.all()),
                              f"{tag}: parity all_* flags inconsistent")
                ok &= iss.chk(int(par.get("n_mismatches", -1)) == int((~(pe & le)).sum()),
                              f"{tag}: parity n_mismatches inconsistent")
                q = cap.get("q") or {}
                qc = np.asarray(z["q_checked"], dtype=bool)
                qe = np.asarray(z["q_equal"], dtype=bool)
                qmd = np.asarray(z["q_max_abs_diff"], dtype=np.int64)
                ok &= iss.chk(int(q.get("n_windows", -1)) == n and
                              int(q.get("n_checked", -1)) == int(qc.sum()) and
                              int(q.get("n_equal", -1)) == int((qe & qc).sum()) and
                              int(q.get("n_not_retained", -1)) == n - int(qc.sum()),
                              f"{tag}: q counts != npz")
                ok &= iss.chk(int(q.get("max_abs_lsb_diff", -1)) == (int(qmd.max()) if n else 0),
                              f"{tag}: q max_abs_lsb_diff != npz")
                ok &= iss.chk(int(q.get("n_mismatches", -1)) == int((qc & ~qe).sum()),
                              f"{tag}: q n_mismatches inconsistent")
                ring = cap.get("ring") or {}
                r0n = int(len(z["ring0_seq"]))
                ok &= iss.chk(int(ring.get("n_ring0", -1)) == r0n, f"{tag}: ring.n_ring0 != npz")
                if v["has_filter"]:
                    ok &= iss.chk("ring1_seq" in z.files and int(ring.get("n_ring1", -1)) == len(z["ring1_seq"]),
                                  f"{tag}: ring.n_ring1 != npz")
                    if "ring1_seq" in z.files:
                        ok &= iss.chk(np.array_equal(z["ring0_seq"], z["ring1_seq"]),
                                      f"{tag}: ring0/ring1 sequences differ")
                else:
                    ok &= iss.chk(ring.get("n_ring1") is None, f"{tag}: raw build has n_ring1")
                rw = rec.get("ring_window") or {}
                ok &= iss.chk(rw.get("read") is True and int(rw.get("count", -1)) == r0n,
                              f"{tag}: ring_window.read/count inconsistent")
                ok &= iss.chk(cap.get("predictions_file") == P4.rel(npath),
                              f"{tag}: capture.predictions_file {cap.get('predictions_file')!r}")
                ok &= iss.chk(bool(np.all(np.asarray(z["timing"])[:, 0] == 0)) if n else True,
                              f"{tag}: live uart_rx column not zero")
                out["runs"]["capture"].append({
                    "repeat": rep, "valid": bool(ok), "created_utc": rec.get("created_utc"),
                    "n_samples": N, "elapsed_ms": int(sm.get("elapsed_ms", 0)),
                    "host_elapsed_s": rec.get("host_elapsed_s"),
                    "sample_rate_hz": (rec.get("rate") or {}).get("sample_rate_hz"),
                    "n_windows": n,
                    "classes": cls_item,
                    "filter": _filter_item(rec.get("filter") or {}),
                    "parity": {"n_windows": n, "pred_equal": int(pe.sum()),
                               "logits_equal": int(le.sum()),
                               "pred_agree_rate": (float(pe.mean()) if n else None),
                               "n_mismatches": int((~(pe & le)).sum())},
                    "q": {"n_windows": n, "n_checked": int(qc.sum()),
                          "n_equal": int((qe & qc).sum()),
                          "q_equal_rate_checked": (float(qe[qc].mean()) if qc.any() else None),
                          "max_abs_lsb_diff": int(qmd.max()) if n else 0,
                          "n_mismatches": int((qc & ~qe).sum())},
                    "ring": {"n_ring0": r0n,
                             "n_ring1": (int(len(z["ring1_seq"])) if "ring1_seq" in z.files else None),
                             "ring1_seqs_eq_ring0": ring.get("ring1_seqs_eq_ring0")},
                    "timing_us": tstats,
                    "failed_checks": [k for k, x in (rec.get("checks") or {}).items() if not x],
                })
                cap_rows_pool.extend(rows)
                cap_pool["pe"] += int(pe.sum())
                cap_pool["le"] += int(le.sum())
                cap_pool["qc"] += int(qc.sum())
                cap_pool["qe"] += int((qe & qc).sum())
                cap_pool["n"] += n
                cap_pool["idle"] += cls_item["idle_count"]
                cap_pool["exc"] += cls_item["n_exceptions"]
                cap_pool["N"] += N
                cap_pool["ms"] += int(sm.get("elapsed_ms", 0))
    pooled = {}
    rate_items = out["runs"]["rate"]
    if rate_items:
        dt_all = np.concatenate(rate_dt_pool) if rate_dt_pool else np.array([])
        srs = [r["sample_rate_hz"] for r in rate_items if r["sample_rate_hz"] is not None]
        n_win = sum(r["n_windows"] for r in rate_items)
        N = sum(r["n_samples"] for r in rate_items)
        ms = sum(r["elapsed_ms"] for r in rate_items)
        pooled["rate"] = {
            "n_runs": len(rate_items), "n_windows": n_win, "n_samples": N,
            "sample_rate_hz_by_run": [r["sample_rate_hz"] for r in rate_items],
            "sample_rate_hz_mean_of_runs": (float(np.mean(srs)) if srs else None),
            "sample_rate_hz_total_samples_over_total_time": (N / (ms / 1000.0)) if ms else None,
            "prediction_period_us": P4.stats(dt_all),
            "prediction_rate_hz_from_t_us": (1e6 / float(dt_all.mean())) if dt_all.size else None,
            "timing_us": P4.timing_stats(rate_rows_pool),
            "n_exceptions_total": sum(r["classes"]["n_exceptions"] for r in rate_items),
            "idle_fraction_pooled": (sum(r["classes"]["idle_count"] for r in rate_items) / n_win
                                     if n_win else None),
            "all_idle_dominant": all(r["classes"]["idle_dominant"] for r in rate_items),
        }
    cap_items = out["runs"]["capture"]
    if cap_items:
        srs = [r["sample_rate_hz"] for r in cap_items if r["sample_rate_hz"] is not None]
        n_win = cap_pool["n"]
        pooled["capture"] = {
            "n_runs": len(cap_items), "n_windows": n_win, "n_samples": cap_pool["N"],
            "sample_rate_hz_by_run": [r["sample_rate_hz"] for r in cap_items],
            "sample_rate_hz_mean_of_runs": (float(np.mean(srs)) if srs else None),
            "sample_rate_hz_total_samples_over_total_time":
                (cap_pool["N"] / (cap_pool["ms"] / 1000.0)) if cap_pool["ms"] else None,
            "timing_us": P4.timing_stats(cap_rows_pool),
            "parity": {"n_windows": n_win, "pred_equal": cap_pool["pe"],
                       "logits_equal": cap_pool["le"],
                       "pred_agree_rate": (cap_pool["pe"] / n_win) if n_win else None,
                       "logits_agree_rate": (cap_pool["le"] / n_win) if n_win else None,
                       "all_equal": (cap_pool["pe"] == n_win and cap_pool["le"] == n_win)},
            "q": {"n_windows": n_win, "n_checked": cap_pool["qc"], "n_equal": cap_pool["qe"],
                  "q_equal_rate_checked": (cap_pool["qe"] / cap_pool["qc"]) if cap_pool["qc"] else None,
                  "all_verified_equal": (cap_pool["qc"] == cap_pool["qe"] and cap_pool["qc"] > 0)},
            "idle_fraction_pooled": (cap_pool["idle"] / n_win) if n_win else None,
            "n_exceptions_total": cap_pool["exc"],
            "all_idle_dominant": all(r["classes"]["idle_dominant"] for r in cap_items),
        }
    out["pooled"] = pooled
    return out


# ---------------------------------------------------------------- accounting
def _acct_extract(scenario: str, ev: dict) -> dict:
    if scenario == "source_stall_gap":
        stalled = ev.get("stalled") or {}
        clr = ev.get("after_status_clear") or {}
        return {
            "src_count": ev.get("src_count"),
            "src_drop_count": ev.get("src_drop_snapshot"),
            "ring0_write_count": ev.get("ring0_write_count"),
            "accepted_count": ev.get("accepted_count"),
            "first_seq": (ev.get("first_seqs") or [None])[0],
            "accepted_last_seq": ev.get("accepted_last_seq"),
            "n_gaps": len(ev.get("accepted_seq_gaps") or []),
            "next_valid_sample_nonzero": ev.get("next_valid_sample_nonzero"),
            "stalled_ring0_write_count": stalled.get("ring0_write_count"),
            "stalled_ring_stall": (stalled.get("status_bits") or {}).get("ring_stall"),
            "stalled_live_overflow": (stalled.get("status_bits") or {}).get("live_overflow"),
            "after_clear_live_overflow": (clr.get("status_bits") or {}).get("live_overflow"),
        }
    if scenario == "filter_stall":
        return {
            "src_count": ev.get("src_count"),
            "src_drop_count": ev.get("src_drop_snapshot"),
            "filter_out_count": ev.get("filter_out_count"),
            "ring0_write_count": ev.get("ring0_write_count"),
            "ring1_write_count": ev.get("ring1_write_count"),
            "accepted_count": ev.get("accepted_count"),
            "first_seq": (ev.get("first_seqs") or [None])[0],
            "accepted_last_seq": ev.get("accepted_last_seq"),
            "n_gaps": len(ev.get("accepted_seq_gaps") or []),
            "filtered_exact_after_gap": ev.get("filtered_exact_after_gap"),
            "next_valid_sample_nonzero": bool(ev.get("next_valid_raw_sample") and
                                              any(v != 0 for v in ev["next_valid_raw_sample"])),
        }
    if scenario == "unread_overwrite":
        fc = ev.get("filter_retained_check") or {}
        res = ev.get("direct_pred_on_retained_window") or {}
        return {
            "src_count": ev.get("src_count"),
            "ring0_write_count": ev.get("ring0_write_count"),
            "expected_wrap": ev.get("expected_wrap"),
            "old_slots_valid_ring0": ev.get("old_slots_valid_ring0"),
            "old_slots_valid_ring1": ev.get("old_slots_valid_ring1"),
            "expected_old_slots_valid": ev.get("expected_old_slots_valid"),
            "retained_start": ev.get("retained_start"),
            "retained_count": ev.get("retained_count"),
            "retained_valid_ring0": ev.get("retained_valid_ring0"),
            "retained_valid_ring1": ev.get("retained_valid_ring1"),
            "first_retained_seq": ev.get("first_retained_seq"),
            "last_retained_seq": ev.get("last_retained_seq"),
            "filter_settle_index": fc.get("settle_index"),
            "filter_settle_bound": fc.get("bound"),
            "filter_suffix_exact": fc.get("suffix_exact"),
            "direct_pred": ({"pred": res.get("pred"), "logits": res.get("logits")} if res else None),
        }
    if scenario in ("replay_backpressure", "ring_wrap_active"):
        rs = ev.get("records_summary") or {}
        sm = ev.get("summary") or {}
        ps = (ev.get("push_stats") or {}).get("host_ms") or {}
        return {
            "n_samples": ev.get("n_samples"),
            "n_chunks": ev.get("n_chunks"),
            "n_retries": ev.get("n_retries"),
            "expected_wrap": ev.get("expected_wrap"),
            "expected_windows": ev.get("expected_windows"),
            "n_records": rs.get("n_records"),
            "n_q_equal": rs.get("n_q_equal"),
            "n_result_equal": rs.get("n_result_equal"),
            "wrap_count": sm.get("ring0_wrap_count"),
            "ring0_write_count": sm.get("n_samples_written"),
            "pending_unread": sm.get("n_pending_unread"),
            "missing": sm.get("n_missing"),
            "gap_events": sm.get("n_gap_events"),
            "windows_rejected": sm.get("n_windows_rejected"),
            "n_mismatches": len(ev.get("mismatches") or []),
            "push_host_ms_mean": ps.get("mean"),
            "push_host_ms_median": ps.get("median"),
            "push_host_ms_max": ps.get("max"),
        }
    if scenario == "iir_framing":
        sm = ev.get("summary") or {}
        st = ev.get("status_after") or {}
        st2 = ev.get("status_after_clear") or {}
        pc = ev.get("post_clear_replay") or {}
        psm = pc.get("summary") or {}
        return {
            "n_samples": ev.get("n_samples"),
            "malformed_short_seq": ev.get("malformed_short_seq"),
            "malformed_long_seq": ev.get("malformed_long_seq"),
            "debug_cfg_log": ev.get("debug_cfg_log"),
            "valid_stream_exact": ev.get("valid_stream_exact"),
            "malformed_outputs_zero": ev.get("malformed_outputs_zero"),
            "filter_err_count": sm.get("filter_err_count"),
            "framing_error_sticky": (st.get("status_bits") or {}).get("framing_error"),
            "framing_error_after_clear": (st2.get("status_bits") or {}).get("framing_error"),
            "filter_err_after_clear": st2.get("filter_err_count"),
            "post_clear_n_samples": pc.get("n_samples"),
            "post_clear_n_chunks": pc.get("n_chunks"),
            "post_clear_window_count": pc.get("window_count"),
            "post_clear_ring0_exact": pc.get("ring0_exact"),
            "post_clear_filter_err_count": psm.get("filter_err_count"),
        }
    return dict(ev)


def _gap_span_bad(k: dict) -> list[str]:
    """Accepted sequence span must exceed the accepted count (gap inside the
    accepted range) and be covered by accepted + dropped samples."""
    first = k.get("first_seq")
    last = k.get("accepted_last_seq")
    acc = k.get("accepted_count") or 0
    drops = k.get("src_drop_count") or 0
    if first is None or last is None:
        return ["accepted sequence range missing"]
    span = int(last) - int(first) + 1
    bad = []
    if span <= acc:
        bad.append("accepted sequence span <= accepted_count (no gap)")
    if span > acc + drops:
        bad.append("accepted sequence span > accepted + dropped")
    return bad


def _acct_invariants(scenario: str, k: dict) -> list[str]:
    """Independent evidence-level invariants for each scenario."""
    bad = []
    if scenario == "source_stall_gap":
        if not (k.get("src_drop_count") or 0) > 0:
            bad.append("src_drop_count not > 0")
        if k.get("stalled_ring0_write_count") != 0:
            bad.append("stalled ring0_write_count != 0")
        if not k.get("stalled_ring_stall"):
            bad.append("ring_stall bit not set while stalled")
        if not k.get("stalled_live_overflow"):
            bad.append("overflow sticky not set while stalled")
        if k.get("after_clear_live_overflow") is not False:
            bad.append("overflow sticky not cleared by STATUS_CLEAR")
        # src_count counts the accepted stream (ring0 writes); dropped source
        # samples are only in src_drop_count and appear as sequence-number gaps.
        if k.get("accepted_count") != k.get("src_count") or \
                k.get("ring0_write_count") != k.get("accepted_count"):
            bad.append("accepted/src_count/ring0_write_count differ")
        if not (k.get("n_gaps") or 0) >= 1:
            bad.append("no accepted sequence gap")
        bad += _gap_span_bad(k)
        if k.get("next_valid_sample_nonzero") is not True:
            bad.append("next accepted sample zero")
    elif scenario == "filter_stall":
        if not (k.get("src_drop_count") or 0) > 0:
            bad.append("src_drop_count not > 0")
        if k.get("accepted_count") != k.get("src_count") or \
                k.get("filter_out_count") != k.get("accepted_count"):
            bad.append("accepted/src_count/filter_out_count differ")
        if not (k.get("n_gaps") or 0) >= 1:
            bad.append("no accepted sequence gap")
        bad += _gap_span_bad(k)
        if k.get("filtered_exact_after_gap") is not True:
            bad.append("filtered stream not bit-exact after gap")
        if k.get("ring0_write_count") != k.get("accepted_count") or \
                k.get("ring1_write_count") != k.get("accepted_count"):
            bad.append("ring0/ring1 write count != accepted count")
    elif scenario == "unread_overwrite":
        if k.get("ring0_write_count") != k.get("src_count"):
            bad.append("ring0_write_count != src_count")
        if not (k.get("src_count") or 0) >= 1024:
            bad.append("src_count < 1024")
        if k.get("retained_valid_ring0") != k.get("retained_count"):
            bad.append("retained ring0 count mismatch")
        if k.get("retained_count") != 1024:
            bad.append("retained_count != 1024")
        if k.get("retained_start") != (k.get("src_count") or 0) - 1024:
            bad.append("retained_start != src_count - 1024")
        if k.get("filter_settle_index") is not None and k.get("filter_suffix_exact") is not True:
            bad.append("filtered retained suffix not exact")
    elif scenario == "replay_backpressure":
        if k.get("n_retries") != 0:
            bad.append("n_retries != 0")
        if k.get("n_chunks") != 5:
            bad.append(f"n_chunks {k.get('n_chunks')} != 5")
        if k.get("n_records") != k.get("expected_windows") or \
                k.get("n_q_equal") != k.get("expected_windows") or \
                k.get("n_result_equal") != k.get("expected_windows"):
            bad.append("records/q/result counts != expected windows")
        if k.get("ring0_write_count") != k.get("n_samples"):
            bad.append("ring0_write_count != n_samples")
    elif scenario == "ring_wrap_active":
        if k.get("wrap_count") != k.get("expected_wrap") or k.get("expected_wrap") != 1:
            bad.append("wrap count != 1")
        if k.get("n_records") != k.get("expected_windows") or \
                k.get("n_q_equal") != k.get("expected_windows") or \
                k.get("n_result_equal") != k.get("expected_windows"):
            bad.append("records/q/result counts != expected windows")
        if any(k.get(x) != 0 for x in ("pending_unread", "missing", "gap_events", "windows_rejected")):
            bad.append("pending/missing/gap/rejected not zero")
    elif scenario == "iir_framing":
        if k.get("filter_err_count") != 2:
            bad.append(f"filter_err_count {k.get('filter_err_count')} != 2")
        if k.get("valid_stream_exact") is not True or k.get("malformed_outputs_zero") is not True:
            bad.append("valid stream / malformed output checks not True")
        if k.get("framing_error_sticky") is not True or k.get("framing_error_after_clear") is not False:
            bad.append("framing sticky set/clear mismatch")
        if k.get("filter_err_after_clear") != 2:
            bad.append("STATUS_CLEAR changed filter_err_count")
        if k.get("post_clear_ring0_exact") is not True or k.get("post_clear_filter_err_count") != 0:
            bad.append("post-clear replay not clean")
    return bad


def validate_accounting(project, scenario, rep, manifest, iss):
    tag = f"{project}/{scenario}/run{rep}"
    p = P4.P4 / "accounting" / f"{project}_{scenario}_run{rep}.json"
    if not p.exists():
        iss.chk(False, f"{tag}: missing {P4.rel(p)}")
        return None
    try:
        rec = P4.read_json(p)
    except Exception as e:  # noqa: BLE001
        iss.chk(False, f"{tag}: unreadable JSON ({e})")
        return None
    ok = True
    ok &= iss.chk(rec.get("schema") == "phase4-accounting-v1",
                  f"{tag}: schema {rec.get('schema')!r}")
    ok &= _check_variant(rec, project, iss, tag)
    ok &= _check_provenance(rec, project, manifest, iss, tag)
    ok &= _check_board_info(rec, project, iss, tag)
    ok &= iss.chk(rec.get("scenario") == scenario, f"{tag}: scenario {rec.get('scenario')!r}")
    run = rec.get("run") or {}
    ok &= iss.chk(run.get("mode") == scenario, f"{tag}: run.mode {run.get('mode')!r}")
    ok &= iss.chk(int(run.get("repeat", -1)) == rep, f"{tag}: run.repeat {run.get('repeat')}")
    ok &= iss.chk(rec.get("ok") is True, f"{tag}: ok != True")
    ok &= iss.chk(int(rec.get("violations_count", -1)) == 0,
                  f"{tag}: violations_count {rec.get('violations_count')}")
    ok &= iss.chk(rec.get("failed_checks") == [], f"{tag}: failed_checks {rec.get('failed_checks')}")
    checks = rec.get("checks") or {}
    bad = [k for k, val in checks.items() if not val]
    ok &= iss.chk(bool(checks) and not bad, f"{tag}: failed checks {bad[:5]}")
    key = _acct_extract(scenario, rec.get("evidence") or {})
    inv_bad = _acct_invariants(scenario, key)
    ok &= iss.chk(not inv_bad, f"{tag}: evidence invariants failed: {inv_bad}")
    return {"repeat": rep, "valid": bool(ok), "created_utc": rec.get("created_utc"),
            "flags": run.get("flags"), "duration_ms": run.get("duration_ms"),
            "host_wall_s": rec.get("host_wall_s"), "n_checks": len(checks),
            "failed_checks": bad, "evidence": key}


def validate_accounting_all(manifest, iss) -> dict:
    out = {}
    for project in P4.VARIANTS:
        proj_out = {}
        for scenario in accounting_scenarios(project):
            rows = []
            for rep in (1, 2, 3):
                row = validate_accounting(project, scenario, rep, manifest, iss)
                if row is not None:
                    rows.append(row)
            proj_out[scenario] = {
                "n_present": len(rows), "n_expected": REPEATS,
                "all_ok": bool(len(rows) == REPEATS and all(r["valid"] for r in rows)),
                "repeats": rows,
            }
        out[project] = proj_out
    return out


# ----------------------------------------------------------------- resources
def validate_resources(manifest, iss) -> tuple[dict, bool]:
    tag = "resources"
    p = P4.P4 / "resources" / "resources_power.json"
    if not p.exists():
        iss.chk(False, f"{tag}: missing {P4.rel(p)}")
        return {}, False
    try:
        r = P4.read_json(p)
    except Exception as e:  # noqa: BLE001
        iss.chk(False, f"{tag}: unreadable JSON ({e})")
        return {}, False
    ok = True
    ok &= iss.chk(r.get("schema") == "phase4-resources-v1", f"{tag}: schema {r.get('schema')!r}")
    ok &= iss.chk(r.get("protocol_id") == P4.PROTOCOL_ID, f"{tag}: protocol_id")
    ok &= iss.chk(r.get("energy_measured") is False, f"{tag}: energy_measured is not False")
    variants = r.get("variants") or []
    by_proj = {x.get("project"): x for x in variants}
    ok &= iss.chk(len(variants) == 12 and set(by_proj) == set(P4.VARIANTS),
                  f"{tag}: variants {len(variants)} projects {sorted(by_proj)}")
    frozen = manifest.get("frozen", {})
    for project in P4.VARIANTS:
        x = by_proj.get(project)
        if x is None:
            continue
        v = P4.parse_variant(project)
        ok &= iss.chk(x.get("variant_id") == v["expected_variant_id_hex"],
                      f"{tag}/{project}: variant_id {x.get('variant_id')!r}")
        ok &= iss.chk(x.get("model") == v["model"] and x.get("filter") == v["filter"]
                      and x.get("source") == v["source"], f"{tag}/{project}: model/filter/source")
        bpath = P4.rel(P4.bitstream_path(project))
        epath = P4.rel(P4.elf_path(project))
        ok &= iss.chk((x.get("bitstream") or {}).get("sha256") == frozen.get(bpath, {}).get("sha256"),
                      f"{tag}/{project}: bitstream sha != manifest")
        ok &= iss.chk((x.get("elf") or {}).get("sha256") == frozen.get(epath, {}).get("sha256"),
                      f"{tag}/{project}: ELF sha != manifest")
        pw = x.get("power") or {}
        ok &= iss.chk(pw.get("estimate") is True and pw.get("energy_measured") is False,
                      f"{tag}/{project}: power estimate/energy flags")
        ok &= iss.chk(bool(pw.get("label")) and bool(pw.get("confidence_level")),
                      f"{tag}/{project}: power label/confidence missing")
        ok &= iss.chk(pw.get("total_on_chip_w") is not None and pw.get("dynamic_w") is not None
                      and pw.get("device_static_w") is not None,
                      f"{tag}/{project}: power values missing")
    checks = r.get("checks") or {}
    ok &= iss.chk(checks.get("n_variants") == 12 and checks.get("all_variants_present") is True
                  and checks.get("all_power_parsed") is True and checks.get("all_timing_met") is True,
                  f"{tag}: checks {checks}")
    ok &= iss.chk(len(r.get("filtered_minus_raw") or []) == 8,
                  f"{tag}: filtered_minus_raw rows {len(r.get('filtered_minus_raw') or [])}")
    ok &= iss.chk(len(r.get("hls_ips") or []) == 7,
                  f"{tag}: hls_ips rows {len(r.get('hls_ips') or [])}")
    ok &= iss.chk(bool(r.get("fir_compiler_standalone")), f"{tag}: fir_compiler_standalone missing")
    out = {
        "schema": r.get("schema"), "created_utc": r.get("created_utc"),
        "devices": r.get("devices"), "labels": r.get("labels"),
        "energy_measured": r.get("energy_measured"), "sources": r.get("sources"),
        "variants": variants, "filtered_minus_raw": r.get("filtered_minus_raw"),
        "fir_compiler_standalone": r.get("fir_compiler_standalone"),
        "hls_ips": r.get("hls_ips"), "checks": checks,
    }
    return out, bool(ok)


# ------------------------------------------------------------ file inventory
def expected_files(manifest) -> set[str]:
    exp = {"manifest.json", "preflight/host_reference.json",
           "resources/resources_power.json"}
    for relp in manifest.get("inputs", {}):
        p = relp[len("results/phase4/"):] if relp.startswith("results/phase4/") else relp
        exp.add(p)
    for project in EXPECTED_DIRECT:
        for f in ("direct.json", "direct_records.npz", "confusion.png"):
            exp.add(f"accuracy/{project}/{f}")
    for project in EXPECTED_REPLAY:
        for f in ("replay.json", "replay_records.npz"):
            exp.add(f"accuracy/{project}/{f}")
    for project in EXPECTED_LIVE:
        for rep in (1, 2, 3):
            exp.add(f"live/still/{project}_rate_run{rep}.json")
            exp.add(f"live/still/{project}_capture_run{rep}.json")
            exp.add(f"live/still/{project}_capture_run{rep}.npz")
    for project in P4.VARIANTS:
        for sc in accounting_scenarios(project):
            for rep in (1, 2, 3):
                exp.add(f"accounting/{project}_{sc}_run{rep}.json")
    return exp


def _allowed_extra(relp: str) -> bool:
    if relp in ("phase4_summary.json", "phase4_summary.md"):
        return True
    if relp.startswith("logs/") or relp.endswith(".gitkeep"):
        return True
    if relp.startswith("live/still_dev/") or relp.startswith("accounting_dev/"):
        return True
    if relp.startswith("accuracy/") and relp.endswith("/replay_ckpt.jsonl"):
        return True
    return False


def inventory(manifest) -> tuple[list[str], list[str], list[str]]:
    exp = expected_files(manifest)
    base = P4.P4
    present = set()
    if base.exists():
        for p in base.rglob("*"):
            if p.is_file():
                present.add(p.relative_to(base).as_posix())
    missing = sorted(exp - present)
    extras = sorted(r for r in present - exp if not _allowed_extra(r))
    return sorted(exp), missing, extras


# ------------------------------------------------------------ summary build
def build_summary(manifest, iss: Issues) -> dict:
    man = validate_manifest(manifest, iss)
    pre_path = P4.P4 / "preflight" / "host_reference.json"
    pre, pre_ok = {}, False
    if pre_path.exists():
        try:
            pre, pre_ok = validate_preflight(P4.read_json(pre_path), manifest, iss)
        except Exception as e:  # noqa: BLE001
            iss.chk(False, f"preflight: unreadable ({e})")
    else:
        iss.chk(False, f"preflight: missing {P4.rel(pre_path)}")
    bundles = load_input_bundles(manifest, iss)
    direct = {}
    for project in EXPECTED_DIRECT:
        r = validate_direct(project, manifest, bundles, pre, iss)
        if r is not None:
            direct[project] = r
    replay = {}
    for project in EXPECTED_REPLAY:
        r = validate_replay(project, manifest, bundles, iss)
        if r is not None:
            replay[project] = r
    live = {project: validate_live(project, manifest, iss) for project in EXPECTED_LIVE}
    accounting = validate_accounting_all(manifest, iss)
    resources, resources_ok = validate_resources(manifest, iss)
    exp, missing, extras = inventory(manifest)
    live_rate = [r for p in EXPECTED_LIVE for r in live[p]["runs"]["rate"]]
    live_cap = [r for p in EXPECTED_LIVE for r in live[p]["runs"]["capture"]]
    acc_rows = [row for p in P4.VARIANTS for sc in accounting[p]
                for row in accounting[p][sc]["repeats"]]
    acc_expected = sum(len(accounting_scenarios(p)) * REPEATS for p in P4.VARIANTS)
    counts = {
        "manifest": {
            "frozen": f"{man['frozen_ok']}/{man['n_frozen']}",
            "inputs": f"{man['inputs_ok']}/{man['n_inputs']}",
            "scripts": f"{man['scripts_ok']}/{man['n_scripts']}",
        },
        "preflight_valid": bool(pre_ok),
        "direct_expected": len(EXPECTED_DIRECT),
        "direct_valid": sum(1 for r in direct.values() if r["valid"]),
        "replay_expected": len(EXPECTED_REPLAY),
        "replay_valid": sum(1 for r in replay.values() if r["valid"]),
        "live_rate_expected": len(EXPECTED_LIVE) * REPEATS,
        "live_rate_valid": sum(1 for r in live_rate if r["valid"]),
        "live_capture_expected": len(EXPECTED_LIVE) * REPEATS,
        "live_capture_valid": sum(1 for r in live_cap if r["valid"]),
        "accounting_expected": acc_expected,
        "accounting_valid": sum(1 for r in acc_rows if r["valid"]),
        "resources_valid": bool(resources_ok),
        "expected_files": len(exp),
        "expected_files_present": len(exp) - len(missing),
    }
    summary = {
        "schema": SCHEMA, "protocol_id": P4.PROTOCOL_ID,
        "created_utc": P4.utc_now(),
        "complete": False, "counts": counts,
        "missing_files": missing, "extra_files": extras,
        "violations_count": len(iss.items), "violations": iss.items[:200],
        "warnings": iss.warnings,
        "manifest": man, "preflight": pre,
        "accuracy": [direct[p] for p in EXPECTED_DIRECT if p in direct],
        "replay_parity": [replay[p] for p in EXPECTED_REPLAY if p in replay],
        "live": [live[p] for p in EXPECTED_LIVE],
        "accounting": accounting,
        "resources": resources,
        "limitations": LIMITATIONS,
    }
    c = counts
    summary["complete"] = bool(
        summary["violations_count"] == 0 and not missing
        and c["preflight_valid"] and c["resources_valid"]
        and c["direct_valid"] == c["direct_expected"]
        and c["replay_valid"] == c["replay_expected"]
        and c["live_rate_valid"] == c["live_rate_expected"]
        and c["live_capture_valid"] == c["live_capture_expected"]
        and c["accounting_valid"] == c["accounting_expected"]
    )
    return summary


# ------------------------------------------------------------------ markdown
def _num(x, nd=4) -> str:
    if x is None:
        return "-"
    if isinstance(x, bool):
        return "yes" if x else "no"
    try:
        return f"{float(x):.{nd}f}"
    except (TypeError, ValueError):
        return str(x)


def _yn(b) -> str:
    return "yes" if b else "no"


def _st(st: dict | None, key: str = "median", nd: int = 1) -> str:
    if not st:
        return "-"
    v = st.get(key)
    return "-" if v is None else f"{float(v):.{nd}f}"


def _acct_cell(scenario: str, k: dict) -> str:
    if scenario == "source_stall_gap":
        return (f"src={k.get('src_count')}, drops={k.get('src_drop_count')}, "
                f"accepted={k.get('accepted_count')}, ring0_write={k.get('ring0_write_count')}, "
                f"gaps={k.get('n_gaps')}, stalled_write={k.get('stalled_ring0_write_count')}, "
                f"overflow_cleared={_yn(k.get('after_clear_live_overflow') is False)}")
    if scenario == "filter_stall":
        return (f"src={k.get('src_count')}, drops={k.get('src_drop_count')}, "
                f"accepted={k.get('accepted_count')}, filter_out={k.get('filter_out_count')}, "
                f"ring0_write={k.get('ring0_write_count')}, ring1_write={k.get('ring1_write_count')}, "
                f"filtered_exact={_yn(k.get('filtered_exact_after_gap'))}")
    if scenario == "unread_overwrite":
        return (f"src={k.get('src_count')}, ring0_write={k.get('ring0_write_count')}, "
                f"expected_wrap={k.get('expected_wrap')}, retained_start={k.get('retained_start')} "
                f"n={k.get('retained_count')} [{k.get('first_retained_seq')}..{k.get('last_retained_seq')}], "
                f"ring0_valid={k.get('retained_valid_ring0')}, ring1_valid={k.get('retained_valid_ring1')}, "
                f"old_slots ring0/ring1={k.get('old_slots_valid_ring0')}/{k.get('old_slots_valid_ring1')}, "
                f"filter_settle={k.get('filter_settle_index')} suffix_exact={k.get('filter_suffix_exact')}")
    if scenario == "replay_backpressure":
        return (f"samples={k.get('n_samples')}, chunks={k.get('n_chunks')}, retries={k.get('n_retries')}, "
                f"windows={k.get('n_records')}/{k.get('expected_windows')}, "
                f"q_eq={k.get('n_q_equal')}, result_eq={k.get('n_result_equal')}, "
                f"push max={_num(k.get('push_host_ms_max'), 2)} ms")
    if scenario == "ring_wrap_active":
        return (f"samples={k.get('n_samples')}, chunks={k.get('n_chunks')}, "
                f"wrap={k.get('wrap_count')}/{k.get('expected_wrap')}, "
                f"windows={k.get('n_records')}/{k.get('expected_windows')}, "
                f"q_eq={k.get('n_q_equal')}, result_eq={k.get('n_result_equal')}, "
                f"pending={k.get('pending_unread')}, missing={k.get('missing')}, "
                f"gaps={k.get('gap_events')}, rejected={k.get('windows_rejected')}")
    if scenario == "iir_framing":
        return (f"samples={k.get('n_samples')}, malformed={k.get('malformed_short_seq')}/"
                f"{k.get('malformed_long_seq')}, filter_err={k.get('filter_err_count')}, "
                f"valid_exact={_yn(k.get('valid_stream_exact'))}, "
                f"malformed_zero={_yn(k.get('malformed_outputs_zero'))}, "
                f"framing_sticky={_yn(k.get('framing_error_sticky'))}, "
                f"after_clear framing={k.get('framing_error_after_clear')} "
                f"err={k.get('filter_err_after_clear')}, "
                f"post_clear windows={k.get('post_clear_window_count')} "
                f"exact={_yn(k.get('post_clear_ring0_exact'))} "
                f"err={k.get('post_clear_filter_err_count')}")
    return str(k)


def render_markdown(s: dict) -> str:
    L: list[str] = []

    def a(t: str = "") -> None:
        L.append(t)

    c = s["counts"]
    a("# Phase 4 - Verification and Measurement Results")
    a("")
    a(f"Generated {s['created_utc']} by `scripts/phase4_collect.py` from the evidence files under "
      "`results/phase4/` and the frozen `results/phase4/manifest.json` "
      f"(summary schema `{s['schema']}`, protocol `{s['protocol_id']}`). Every number below is "
      "recomputed from the evidence records; nothing is retyped from earlier documents.")
    a("")
    if s["complete"]:
        a("**Status: COMPLETE - all scheduled evidence present and every validation check passed.**")
    else:
        a(f"**Status: INCOMPLETE - {s['violations_count']} validation violation(s), "
          f"{len(s['missing_files'])} missing file(s).**")
    a("")
    a("## 1. Validation summary")
    a("")
    a("| Check | Result |")
    a("|---|---|")
    a(f"| Manifest frozen artifacts (SHA-256) | {c['manifest']['frozen']} |")
    a(f"| Manifest prepared inputs (SHA-256) | {c['manifest']['inputs']} |")
    a(f"| Manifest scripts (SHA-256) | {c['manifest']['scripts']} |")
    a(f"| Preflight `host_reference.json` valid | {_yn(c['preflight_valid'])} |")
    a(f"| Direct accuracy records valid | {c['direct_valid']}/{c['direct_expected']} |")
    a(f"| Replay parity records valid | {c['replay_valid']}/{c['replay_expected']} |")
    a(f"| Still-board rate runs valid | {c['live_rate_valid']}/{c['live_rate_expected']} |")
    a(f"| Still-board capture runs valid | {c['live_capture_valid']}/{c['live_capture_expected']} |")
    a(f"| Accounting repeats valid | {c['accounting_valid']}/{c['accounting_expected']} |")
    a(f"| Resources/power record valid | {_yn(c['resources_valid'])} |")
    a(f"| Expected evidence files present | {c['expected_files_present']}/{c['expected_files']} |")
    a(f"| Validation violations | {s['violations_count']} |")
    a(f"| Unexpected files under `results/phase4/` | {len(s['extra_files'])} |")
    a("")
    if s["violations"]:
        a("Violations (first 60):")
        a("")
        for v in s["violations"][:60]:
            a(f"- {v}")
        if s["violations_count"] > 60:
            a(f"- ... {s['violations_count'] - 60} more in `phase4_summary.json`")
        a("")
    if s["missing_files"]:
        a("Missing files (first 40):")
        a("")
        for m in s["missing_files"][:40]:
            a(f"- `results/phase4/{m}`")
        if len(s["missing_files"]) > 40:
            a(f"- ... {len(s['missing_files']) - 40} more in `phase4_summary.json`")
        a("")
    if s["extra_files"]:
        a("Unexpected (non-required) files: " + ", ".join(f"`{x}`" for x in s["extra_files"][:40]))
        a("")

    # ---------------- preflight
    pre = s.get("preflight") or {}
    if pre.get("configs"):
        a("## 2. Offline preflight (`preflight/host_reference.json`)")
        a("")
        a("Frozen fixed-point metrics reproduced offline from the prepared input bundles and the "
          "difference between the frozen dataset q route and the physical int16 route:")
        a("")
        a("| Config | Fixed acc (frozen) | Fixed macro-F1 | Float acc | Float/fixed agreement | "
          "q-route windows w/ diff | q-route values diff | max LSB diff | software_eval spot |")
        a("|---|---|---|---|---|---|---|---|---|")
        for key, cfg in pre["configs"].items():
            m = cfg.get("metrics_fixed") or {}
            qr = cfg.get("q_route") or {}
            sp = cfg.get("software_eval_spot") or {}
            a(f"| {key} | {_num(m.get('accuracy'))} | {_num(m.get('macro_f1'))} | "
              f"{_num(cfg.get('accuracy_float'))} | {_num(cfg.get('float_fixed_agreement'), 4)} | "
              f"{qr.get('n_windows_with_diff')} | {qr.get('n_values_diff')}/{qr.get('n_values_total')} | "
              f"{qr.get('max_abs_lsb_diff')} | {sp.get('n')} windows, all match={_yn(sp.get('all_match'))} |")
        a("")

    # ---------------- accuracy
    if s["accuracy"]:
        a("## 3. Primary endpoint: exact-window board accuracy")
        a("")
        a("The 2745 frozen protocol v1.1 test windows were sent once each via `DIRECT_INFER` "
          "(`repeats=3` inside each request) on each replay build; a fixed shuffled 200-window "
          "subset (`seed=20261226`) was sent as independent single requests. Board results are "
          "compared with the frozen fixed-point software reference on the same prepared inputs.")
        a("")
        a("| Configuration | Board acc | Board macro-F1 | Ref fixed acc | Pred agree | Logit agree | "
          "Max abs logit diff | Repeat 3/3 | Shuffled (pred/logits) | Matches frozen |")
        a("|---|---|---|---|---|---|---|---|---|---|")
        for r in s["accuracy"]:
            bm = r["board_metrics"]
            ref = (r.get("reference") or {}).get("metrics_fixed") or {}
            ag = r["agreement"]
            rc = r["repeat_consistency"]
            sp = r["shuffled_pass"]
            n = ag.get("n") or 0
            a(f"| {r['project']} | {_num(bm.get('accuracy'))} | {_num(bm.get('macro_f1'))} | "
              f"{_num(ref.get('accuracy'))} | {ag.get('pred_equal')}/{n} ({_num(ag.get('pred_agree_rate'))}) | "
              f"{ag.get('logits_equal')}/{n} ({_num(ag.get('logits_agree_rate'))}) | "
              f"{ag.get('max_abs_logit_diff')} | "
              f"{'yes' if rc.get('all_agree') else 'NO'} (disagree={rc.get('n_disagree')}, "
              f"max diff={rc.get('max_abs_logit_diff_across_repeats')}) | "
              f"{sp.get('pred_equal_ref')}/{sp.get('n')} / {sp.get('logits_equal_ref')}/{sp.get('n')} "
              f"(full pass {sp.get('pred_equal_full_pass')}/{sp.get('logits_equal_full_pass')}, "
              f"mismatches={sp.get('n_mismatches')}) | "
              f"{_yn(r.get('matches_frozen_metrics'))} |")
        a("")
        for r in s["accuracy"]:
            bm = r["board_metrics"]
            a(f"### {r['project']}")
            a("")
            a(f"- Variant ID `{r['variant_id_hex']}`; record `accuracy/{r['project']}/direct.json`; "
              f"per-window arrays `{r.get('records_file')}`; confusion matrix figure "
              f"`{r.get('confusion_png')}`. Valid: {_yn(r.get('valid'))}.")
            ref = r.get("reference") or {}
            a(f"- Reference: `{ref.get('reference_file')}` (fixed acc {_num((ref.get('metrics_fixed') or {}).get('accuracy'))}, "
              f"float acc {_num(ref.get('accuracy_float'))}, float/fixed agreement {_num(ref.get('float_fixed_agreement'))}). "
              f"Mismatches listed: {r['agreement'].get('mismatches_listed')}.")
            a("")
            a("| Class | Precision | Recall | F1 | Support |")
            a("|---|---|---|---|---|")
            for cls in P4.CLASS_NAMES:
                pc = (bm.get("per_class") or {}).get(cls, {})
                a(f"| {cls} | {_num(pc.get('precision'))} | {_num(pc.get('recall'))} | "
                  f"{_num(pc.get('f1'))} | {pc.get('support')} |")
            a("")
            a("Confusion matrix (rows = true, columns = predicted, class order "
              + ", ".join(P4.CLASS_NAMES) + "):")
            a("")
            cm = bm.get("confusion_matrix") or []
            if cm:
                a("| true \\ pred | " + " | ".join(P4.CLASS_NAMES) + " |")
                a("|---|" + "---|" * len(P4.CLASS_NAMES))
                for i, row in enumerate(cm):
                    a(f"| {P4.CLASS_NAMES[i]} | " + " | ".join(str(x) for x in row) + " |")
                a("")

    # ---------------- replay supplement
    if s["replay_parity"]:
        a("## 4. Supplementary endpoint: whole-recording replay parity")
        a("")
        a("Each of the 472 frozen test recordings replayed in its own session (128-sample chunks, "
          "warm filter state reset per recording; flags 3 = warm|filter_en for FIR/IIR, 0 for raw). "
          "Board-emitted 25-grid windows were compared with the physical int16 host route. "
          "Overlap accuracy is computed only on emitted windows that coincide with a frozen "
          "protocol window (supplementary; non-protocol windows carry no label).")
        a("")
        a("| Configuration | Sessions ok/failed | Samples | Chunks | Emitted windows | "
          "Counters reconciled | q parity | Result parity | Overlap n | Overlap acc | Overlap macro-F1 | Determinism |")
        a("|---|---|---|---|---|---|---|---|---|---|---|---|")
        for r in s["replay_parity"]:
            qp = r["q_parity"]
            rp = r["result_parity"]
            ov = r["overlap"]
            det = r["determinism"]
            det_ok = ((det.get("single") or {}).get("identical") is True and
                      (det.get("sequence_result") or {}).get("identical") is True)
            a(f"| {r['project']} | {r['n_sessions_ok']}/{r['n_sessions_failed']} | {r['n_samples']} | "
              f"{r['n_chunks']} | {r['n_windows_emitted']} | {_yn(r['counters_reconciled'])} | "
              f"{qp.get('n_equal')}/{qp.get('n_checked')} | "
              f"{rp.get('pred_equal')}/{rp.get('n_checked')} pred, {rp.get('logits_equal')}/{rp.get('n_checked')} logits, "
              f"result_ok={rp.get('result_ok')}/{rp.get('n_checked')}, mismatches={rp.get('n_mismatches')} | "
              f"{ov.get('n')} | {_num(ov.get('accuracy'))} | {_num(ov.get('macro_f1'))} | "
              f"{'yes' if det_ok else 'NO'} |")
        a("")
        for r in s["replay_parity"]:
            ct = r.get("counters_totals") or {}
            keys = ("n_samples_written", "n_samples_read", "src_count", "n_missing", "n_pending_unread",
                    "n_gap_events", "n_windows_used", "n_windows_rejected", "n_predictions",
                    "ring0_wrap_count", "ring1_wrap_count", "filter_out_count", "filter_err_count",
                    "src_drop_count")
            a(f"- `{r['project']}` (flags {r.get('flags')}, valid {_yn(r.get('valid'))}; mismatch list: "
              f"{r['result_parity'].get('mismatches_listed')} listed): " +
              ", ".join(f"{k}={ct.get(k)}" for k in keys if k in ct))
        a("")

    # ---------------- timing direct/replay
    if s["accuracy"] or s["replay_parity"]:
        a("## 5. Stage timings - direct and replay")
        a("")
        a("All values in microseconds (median unless noted). Direct calls exercise only the core "
          "path (`ring_read = win_prep = 0`; `uart_rx` only on the first repeat; `total = "
          "input_write + core_exec + result_read`).")
        a("")
        if s["accuracy"]:
            a("### 5.1 Direct `DIRECT_INFER` (2745 windows)")
            a("")
            a("| Configuration | input_write | core_exec | result_read | total | host call ms (median) | "
              "host call ms (p95) | shuffled host ms (median) |")
            a("|---|---|---|---|---|---|---|---|")
            for r in s["accuracy"]:
                t = r["timing"]
                st = t["stages_us"]
                a(f"| {r['project']} | {_st(st.get('input_write'))} | {_st(st.get('core_exec'))} | "
                  f"{_st(st.get('result_read'))} | {_st(st.get('total'))} | "
                  f"{_st(t.get('host_call_ms'), 'median', 3)} | {_st(t.get('host_call_ms'), 'p95', 3)} | "
                  f"{_st(t.get('shuffled_host_call_ms'), 'median', 3)} |")
            a("")
        if s["replay_parity"]:
            a("### 5.2 Replay sessions (eight-stage path)")
            a("")
            a("| Configuration | ring_read | win_prep | input_write | core_exec | result_read | uart_tx | total | "
              "push ms/chunk (median) | push ms/chunk (p95) | session ms (median) |")
            a("|---|---|---|---|---|---|---|---|---|---|---|")
            for r in s["replay_parity"]:
                t = r["timing"]
                st = t["stages_us"]
                a(f"| {r['project']} | {_st(st.get('ring_read'))} | {_st(st.get('win_prep'))} | "
                  f"{_st(st.get('input_write'))} | {_st(st.get('core_exec'))} | {_st(st.get('result_read'))} | "
                  f"{_st(st.get('uart_tx'))} | {_st(st.get('total'))} | "
                  f"{_st(t.get('push_ms_per_chunk'), 'median', 3)} | {_st(t.get('push_ms_per_chunk'), 'p95', 3)} | "
                  f"{_st(t.get('session_host_elapsed_ms'), 'median', 1)} |")
            a("")

    # ---------------- still-board live
    if s["live"]:
        a("## 6. Still-board live validation")
        a("")
        a("Board at rest (no active gestures); rate runs (`include_window=False`) and capture runs "
          "(`include_window=True`) are reported separately and never pooled. Class `idle` = "
          "index 1; exceptions are windows predicted as a non-idle class.")
        a("")
        a("### 6.1 Rate runs (30 s each)")
        a("")
        a("| Configuration | Run | Valid | Windows | Samples | Sample rate Hz | Period ms (median) | "
          "Rate Hz | First pred s | Idle frac | Idle dominant | Exceptions | Busy us/window |")
        a("|---|---|---|---|---|---|---|---|---|---|---|---|---|")
        for p in s["live"]:
            for r in p["runs"]["rate"]:
                pr = r.get("prediction_period_us") or {}
                cls = r["classes"]
                fl = r.get("filter") or {}
                a(f"| {p['project']} | {r['repeat']} | {_yn(r['valid'])} | {r['n_windows']} | "
                  f"{r['n_samples']} | {_num(r.get('sample_rate_hz'), 2)} | "
                  f"{_num((pr.get('median') or 0) / 1000.0 if pr else None, 3)} | "
                  f"{_num(r.get('prediction_rate_hz_from_t_us'), 3)} | "
                  f"{_num((r.get('first_prediction_t_us') or 0) / 1e6, 3)} | "
                  f"{_num(cls.get('idle_fraction'), 4)} | {_yn(cls.get('idle_dominant'))} | "
                  f"{cls.get('n_exceptions')} | {_num(fl.get('busy_us_per_window'), 3)} |")
        a("")
        a("### 6.2 Capture runs (30 s each, with per-window q verification)")
        a("")
        a("| Configuration | Run | Valid | Windows | Samples | Parity pred/logits | q verified | "
          "Idle frac | Idle dominant | Exceptions | Ring0/Ring1 rows | Ring1 seqs == Ring0 | Busy us/window |")
        a("|---|---|---|---|---|---|---|---|---|---|---|---|---|")
        for p in s["live"]:
            for r in p["runs"]["capture"]:
                par = r["parity"]
                q = r["q"]
                cls = r["classes"]
                ring = r["ring"]
                fl = r.get("filter") or {}
                a(f"| {p['project']} | {r['repeat']} | {_yn(r['valid'])} | {r['n_windows']} | "
                  f"{r['n_samples']} | {par.get('pred_equal')}/{par.get('n_windows')} / "
                  f"{par.get('logits_equal')}/{par.get('n_windows')} | "
                  f"{q.get('n_equal')}/{q.get('n_checked')} (max LSB {q.get('max_abs_lsb_diff')}) | "
                  f"{_num(cls.get('idle_fraction'), 4)} | {_yn(cls.get('idle_dominant'))} | "
                  f"{cls.get('n_exceptions')} | {ring.get('n_ring0')}/{ring.get('n_ring1')} | "
                  f"{_yn(ring.get('ring1_seqs_eq_ring0')) if ring.get('ring1_seqs_eq_ring0') is not None else 'n/a'} | "
                  f"{_num(fl.get('busy_us_per_window'), 3)} |")
        a("")
        a("### 6.3 Pooled per configuration (runs pooled only within the same mode)")
        a("")
        a("| Configuration | Mode | Runs | Windows | ring_read | win_prep | input_write | core_exec | "
          "result_read | uart_tx | total (median us) | Idle frac pooled | All idle dominant |")
        a("|---|---|---|---|---|---|---|---|---|---|---|---|---|")
        for p in s["live"]:
            for mode in ("rate", "capture"):
                pl = p.get("pooled", {}).get(mode)
                if not pl:
                    continue
                st = pl.get("timing_us") or {}
                a(f"| {p['project']} | {mode} | {pl.get('n_runs')} | {pl.get('n_windows')} | "
                  f"{_st(st.get('ring_read'))} | {_st(st.get('win_prep'))} | {_st(st.get('input_write'))} | "
                  f"{_st(st.get('core_exec'))} | {_st(st.get('result_read'))} | {_st(st.get('uart_tx'))} | "
                  f"{_st(st.get('total'))} | {_num(pl.get('idle_fraction_pooled'), 4)} | "
                  f"{_yn(pl.get('all_idle_dominant'))} |")
        a("")
        if any(p.get("pooled") for p in s["live"]):
            a("Rate pooled details: prediction period and rate from the PL `t_us` timestamps; "
              "capture pooled parity/q counts over all verified windows:")
            a("")
            a("| Configuration | Rate: sample Hz (mean of runs) | Rate: sample Hz (samples/time) | "
              "Rate: period ms median | Rate: rate Hz | Capture: parity all equal | Capture: q all verified equal |")
            a("|---|---|---|---|---|---|---|")
        for p in s["live"]:
            pr = p.get("pooled", {}).get("rate") or {}
            pc = p.get("pooled", {}).get("capture") or {}
            per = (pr.get("prediction_period_us") or {}).get("median")
            a(f"| {p['project']} | {_num(pr.get('sample_rate_hz_mean_of_runs'), 2)} | "
              f"{_num(pr.get('sample_rate_hz_total_samples_over_total_time'), 2)} | "
              f"{_num(per / 1000.0 if per is not None else None, 3)} | "
              f"{_num(pr.get('prediction_rate_hz_from_t_us'), 3)} | "
              f"{_yn((pc.get('parity') or {}).get('all_equal'))} | "
              f"{_yn((pc.get('q') or {}).get('all_verified_equal'))} |")
        a("")
        filt_rows = []
        for p in s["live"]:
            for mode in ("rate", "capture"):
                for r in p["runs"][mode]:
                    fl = r.get("filter") or {}
                    if fl.get("applicable"):
                        filt_rows.append((p["project"], mode, r["repeat"], fl))
        if filt_rows:
            a("Filter busy metrics from status snapshots (filtered builds only, per run):")
            a("")
            a("| Configuration | Mode | Run | Busy cycles delta | Busy us/sample | Busy us/window | "
              "Last latency cycles | Last latency us |")
            a("|---|---|---|---|---|---|---|---|")
            for proj, mode, rep, fl in filt_rows:
                a(f"| {proj} | {mode} | {rep} | {fl.get('busy_cycles_delta_before_to_after')} | "
                  f"{_num(fl.get('busy_us_per_sample'), 4)} | {_num(fl.get('busy_us_per_window'), 3)} | "
                  f"{fl.get('last_latency_cycles')} | {_num(fl.get('last_latency_us'), 3)} |")
            a("")
        exc_rows = []
        n_live_runs = 0
        for p in s["live"]:
            for mode in ("rate", "capture"):
                for r in p["runs"][mode]:
                    n_live_runs += 1
                    cls = r["classes"]
                    if cls.get("n_exceptions"):
                        for e in (cls.get("exceptions") or [])[:20]:
                            exc_rows.append((p["project"], mode, r["repeat"], e))
        if not n_live_runs:
            pass
        elif exc_rows:
            a("Non-idle exceptions observed during still-board runs:")
            a("")
            for proj, mode, rep, e in exc_rows:
                a(f"- {proj} {mode} run{rep}: `{e}`")
            a("")
        else:
            a("No non-idle exceptions were observed in any still-board run (all windows predicted idle).")
            a("")

    # ---------------- accounting
    if s.get("accounting"):
        a("## 7. Drop/gap/error accounting campaign")
        a("")
        a("Each scenario was run 3 times with reset/setup between repeats; the evidence column "
          "summarises the compact evidence fields of each record (full evidence is in the JSON).")
        a("")
        a("| Project | Scenario | Repeat | Valid | Evidence |")
        a("|---|---|---|---|---|")
        for project in P4.VARIANTS:
            for scenario, agg in s["accounting"].get(project, {}).items():
                for row in agg.get("repeats", []):
                    a(f"| {project} | {scenario} | {row['repeat']} | {_yn(row['valid'])} | "
                      f"{_acct_cell(scenario, row.get('evidence') or {})} |")
        a("")

    # ---------------- resources
    res = s.get("resources") or {}
    if res.get("variants"):
        a("## 8. Resources, timing and power")
        a("")
        labels = res.get("labels") or {}
        a(f"Power label: {labels.get('power', '-')}  ")
        a(f"Energy: {labels.get('energy', '-')}  ")
        a(f"Utilization: {labels.get('utilization', '-')}  ")
        a(f"Timing: {labels.get('timing', '-')}  ")
        a(f"Deltas: {labels.get('deltas', '-')}")
        a("")
        a("| Project | Model | Filter | Source | LUT | FF | BRAM | DSP | WNS ns | WHS ns | "
          "Dynamic W | Static W | Total W | Confidence | Timing met |")
        a("|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|")
        for x in res["variants"]:
            u = x.get("utilization") or {}
            t = x.get("timing") or {}
            pw = x.get("power") or {}
            a(f"| {x.get('project')} | {x.get('model')} | {x.get('filter')} | {x.get('source')} | "
              f"{u.get('lut')} | {u.get('ff')} | {u.get('bram')} | {u.get('dsp')} | "
              f"{_num(t.get('wns_ns'), 3)} | {_num(t.get('whs_ns'), 3)} | {_num(pw.get('dynamic_w'), 3)} | "
              f"{_num(pw.get('device_static_w'), 3)} | {_num(pw.get('total_on_chip_w'), 3)} | "
              f"{pw.get('confidence_level')} | {_yn(t.get('timing_met'))} |")
        a("")
        if res.get("filtered_minus_raw"):
            a("### 8.1 Filtered minus raw (same model and source; filter + wider datapath, not filter alone)")
            a("")
            a("| Model | Source | Filter | dLUT | dFF | dBRAM | dDSP | dWNS ns | dWHS ns | dTotal W | dDynamic W |")
            a("|---|---|---|---|---|---|---|---|---|---|---|")
            for d in res["filtered_minus_raw"]:
                u = d.get("utilization") or {}
                a(f"| {d.get('model')} | {d.get('source')} | {d.get('filter')} | {u.get('lut')} | "
                  f"{u.get('ff')} | {u.get('bram')} | {u.get('dsp')} | {_num(d.get('wns_ns'), 3)} | "
                  f"{_num(d.get('whs_ns'), 3)} | {_num(d.get('total_on_chip_w'), 3)} | "
                  f"{_num(d.get('dynamic_w'), 3)} |")
            a("")
        fir = res.get("fir_compiler_standalone") or {}
        if fir:
            u = fir.get("utilization") or {}
            a(f"FIR Compiler standalone qualification ({fir.get('source')}): clock {fir.get('clock_mhz')} MHz, "
              f"latency {fir.get('latency_cycles')} cycles, WNS {_num(fir.get('wns_ns'), 3)} ns, "
              f"WHS {_num(fir.get('whs_ns'), 3)} ns, LUT {u.get('lut')}, FF {u.get('ff')}, "
              f"BRAM {u.get('bram')}, DSP {u.get('dsp')}, MIF check {fir.get('mif_check')}, "
              f"pass={_yn(fir.get('pass'))}. {fir.get('note', '')}")
            a("")
        if res.get("hls_ips"):
            a("### 8.2 HLS IPs (synthesis/cosim summaries)")
            a("")
            a("| Build | Kind | Top | LUT | FF | DSP | BRAM equiv | Fmax est MHz | WNS ns | WHS ns | csim | cosim |")
            a("|---|---|---|---|---|---|---|---|---|---|---|---|")
            for h in res["hls_ips"]:
                a(f"| {h.get('build')} | {h.get('kind')} | {h.get('top')} | {h.get('lut')} | {h.get('ff')} | "
                  f"{h.get('dsp')} | {h.get('bram_equiv')} | {_num(h.get('fmax_est_mhz'), 2)} | "
                  f"{_num(h.get('wns_ns'), 3)} | {_num(h.get('whs_ns'), 3)} | "
                  f"{_yn(h.get('csim_pass'))} | {_yn(h.get('cosim_pass'))} |")
            a("")

    # ---------------- limitations
    a("## 9. Exclusions and limitations")
    a("")
    for lim in s.get("limitations", []):
        a(f"- {lim}")
    a("")

    # ---------------- reproduce
    a("## 10. Reproduce")
    a("")
    a("```bash")
    a("python3 scripts/phase4_prepare.py")
    a(".venv/bin/python host/phase4_accuracy.py")
    a(".venv/bin/python host/phase4_live.py")
    a(".venv/bin/python host/phase4_accounting.py")
    a("python3 scripts/phase4_resources.py")
    a("python3 scripts/phase4_collect.py")
    a("```")
    a("")
    a("Frozen inputs are hashed in `results/phase4/manifest.json`; each record's `provenance` "
      "carries the bitstream, ELF and script SHA-256 values it was produced with.")
    a("")
    return "\n".join(L)


# ---------------------------------------------------------------------- main
def main() -> int:
    ap = argparse.ArgumentParser(
        description="Validate Phase 4 evidence under results/phase4/ and write "
                    "results/phase4/phase4_summary.{json,md}.")
    ap.add_argument("--check", action="store_true",
                    help="validate only; do not write the summary files")
    args = ap.parse_args()
    if not MANIFEST.exists():
        print(f"FATAL: missing manifest {P4.rel(MANIFEST)}")
        return 1
    try:
        manifest = P4.read_json(MANIFEST)
    except Exception as e:  # noqa: BLE001
        print(f"FATAL: unreadable manifest ({e})")
        return 1
    iss = Issues()
    summary = build_summary(manifest, iss)
    c = summary["counts"]
    print("=== phase4_collect ===")
    print(f"  manifest: frozen {c['manifest']['frozen']} inputs {c['manifest']['inputs']} "
          f"scripts {c['manifest']['scripts']}")
    print(f"  preflight_valid={c['preflight_valid']} direct={c['direct_valid']}/{c['direct_expected']} "
          f"replay={c['replay_valid']}/{c['replay_expected']} "
          f"live_rate={c['live_rate_valid']}/{c['live_rate_expected']} "
          f"live_capture={c['live_capture_valid']}/{c['live_capture_expected']} "
          f"accounting={c['accounting_valid']}/{c['accounting_expected']} "
          f"resources_valid={c['resources_valid']}")
    print(f"  expected files present: {c['expected_files_present']}/{c['expected_files']}; "
          f"missing={len(summary['missing_files'])}; extra={len(summary['extra_files'])}")
    if summary["missing_files"]:
        for m in summary["missing_files"][:20]:
            print(f"  MISSING results/phase4/{m}")
        if len(summary["missing_files"]) > 20:
            print(f"  ... {len(summary['missing_files']) - 20} more missing")
    for x in summary["extra_files"][:20]:
        print(f"  extra (not required) results/phase4/{x}")
    if summary["violations"]:
        for v in summary["violations"][:30]:
            print(f"  VIOLATION {v}")
        if summary["violations_count"] > 30:
            print(f"  ... {summary['violations_count'] - 30} more violations")
    if not args.check:
        P4.write_json(OUT_JSON, summary)
        OUT_MD.write_text(render_markdown(summary))
        print(f"  wrote {P4.rel(OUT_JSON)}")
        print(f"  wrote {P4.rel(OUT_MD)}")
    if summary["complete"]:
        print("RESULT: PASS (complete)")
        return 0
    print(f"RESULT: INCOMPLETE ({summary['violations_count']} violations, "
          f"{len(summary['missing_files'])} missing files)")
    return 1


if __name__ == "__main__":
    sys.exit(main())
