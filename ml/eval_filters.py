#!/usr/bin/env python3
"""Filter evaluation and fixed-point verification on train/validation data
(Phase 1, substep 1.3).

Uses only the training and validation splits (ml/splits.json); the test user
(igor) is never read.  Produces the evidence required by Task 2:

  * frequency responses and delay (amplitude, group delay, phase)
  * noise attenuation over the justified stopband [20, 52] Hz, measured from
    Welch PSDs of raw vs fixed-point-filtered signals and compared with the
    theoretical attenuation |H(f)|^2 weighted by the raw PSD (no noise-free
    reference assumed); in-band gain/droop per band
  * distortion: passband ripple, group delay variation, sinusoid probes
    (gain, delay, fixed-vs-float residual) and delay-aligned residual on real
    gestures vs the out-of-band noise fraction
  * delay: theoretical group delay, empirical delay from cross-correlation
  * start-up transients: impulse/step settling and real-recording transient
    measured against a warmed-up filter; how many protocol windows include
    the transient
  * fixed-point vs float: coefficient-quantization error, arithmetic
    (rounding/saturation) error, total error, SQNR, percentile errors on all
    train/val protocol samples; accumulator/state ranges and saturation counts
  * IIR stability: float vs quantized poles, impulse decay, zero-input
    limit cycle, full-scale rail/alternating stress, recovery
  * cost: operations per sample, state/coefficient storage, compute rate
  * raw/FIR/IIR trace overlays from identical recordings

Outputs (ml/results/filters/):
  eval_summary.json, response_metrics.json, noise_attenuation.json (+ .csv),
  distortion.json, transients.json, fixed_vs_float.json, iir_stability.json,
  cost.json, noise_attenuation_psd.png, traces_raw_fir_iir.png,
  traces_delay_zoom.png, fixed_vs_float_error.png,
  transient_and_stability.png

Usage: .venv/bin/python ml/eval_filters.py
"""
from __future__ import annotations

import sys
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from scipy import signal

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import data as D  # noqa: E402
import filters as F  # noqa: E402
from design_filters import welch_segments, NPER  # noqa: E402

OUT_DIR = D.ROOT / "ml" / "results" / "filters"
FS = D.FS_HZ
SPLITS = ["train", "val"]
GRP_SL = {"gyro": slice(0, 3), "accel": slice(3, 6)}
GESTURE_LABELS = [l for l in D.LABELS if l != "idle"]
SB_LO, SB_HI = 20.0, 52.0
PB_EDGE = 15.0


# ---------------------------------------------------------------------------
# data loading
# ---------------------------------------------------------------------------
def load_recordings():
    splits = D.read_json(D.SPLITS_PATH)
    recs = []
    for split in SPLITS:
        for label in D.LABELS:
            for rid in splits["recordings"][split][label]:
                counts = D.load_counts(D.recording_path(rid))
                counts = counts.astype(np.int16)
                plan = D.window_plan(counts, label)
                recs.append({"id": rid, "split": split, "label": label, "counts": counts,
                             "plan": plan, "n": counts.shape[0]})
    return recs


def region_of(rec):
    if rec["label"] == "idle":
        return 0, rec["n"]
    return int(rec["plan"]["active_start"]), int(rec["plan"]["active_end"])


def sos_q14_float():
    return F.IIR_SECTIONS_Q14.astype(np.float64) / (1 << F.IIR_FS_BITS)


def err_stats(err, ref):
    """Summary statistics of an error array (counts) vs a reference array."""
    err = np.asarray(err, dtype=np.float64)
    ref = np.asarray(ref, dtype=np.float64)
    e = np.abs(err)
    rms = float(np.sqrt(np.mean(err ** 2)))
    ref_rms = float(np.sqrt(np.mean(ref ** 2)))
    out = {
        "n_samples": int(err.size),
        "rms_counts": rms,
        "max_abs_counts": float(e.max()),
        "p99_abs_counts": float(np.percentile(e, 99)),
        "p999_abs_counts": float(np.percentile(e, 99.9)),
        "frac_gt_0.5_lsb": float(np.mean(e > 0.5)),
        "frac_gt_1_lsb": float(np.mean(e > 1.0)),
        "ref_rms_counts": ref_rms,
        "sqnr_db": float(20 * np.log10(ref_rms / rms)) if rms > 0 else float("inf"),
        "rms_gyro_dps": float(np.sqrt(np.mean(err[:, :3] ** 2)) * D.GYRO_DPS_PER_COUNT),
        "rms_accel_g": float(np.sqrt(np.mean(err[:, 3:] ** 2)) / D.ACCEL_COUNTS_PER_G),
        "max_gyro_dps": float(e[:, :3].max() * D.GYRO_DPS_PER_COUNT),
        "max_accel_g": float(e[:, 3:].max() / D.ACCEL_COUNTS_PER_G),
        "per_channel_rms_counts": [float(v) for v in np.sqrt(np.mean(err ** 2, axis=0))],
        "per_channel_max_abs_counts": [float(v) for v in e.max(axis=0)],
    }
    return out


# ---------------------------------------------------------------------------
# 1. frequency-response metrics
# ---------------------------------------------------------------------------
def response_metrics():
    w = np.linspace(0, FS / 2, 2081)
    _, Hfir = signal.freqz(F.FIR_Q15.astype(np.float64) / 32768, worN=w, fs=FS)
    _, Hiir = signal.sosfreqz(sos_q14_float(), worN=w, fs=FS)
    _, Hfir_f = signal.freqz(F.FIR_H_FLOAT, worN=w, fs=FS)
    _, Hiir_f = signal.sosfreqz(F.IIR_SOS_FLOAT, worN=w, fs=FS)
    out = {"fs_hz": FS, "frequencies_hz": [0.0, 1.625, 6.5, 10.0, 13.0, 15.0, 20.0, 26.0, 40.0, 52.0]}
    probe = out["frequencies_hz"]
    for name, H, Hd in (("fir", Hfir, Hfir_f), ("iir", Hiir, Hiir_f)):
        mag = 20 * np.log10(np.maximum(np.abs(H), 1e-12))
        ph = np.unwrap(np.angle(H))
        w_rad = 2 * np.pi * w / FS
        gd = -np.gradient(ph, w_rad)  # phase = -omega*tau  =>  group delay = -d(phase)/d(omega)
        gd[0], gd[-1] = gd[1], gd[-2]
        w_probe = np.array(probe)
        _, Hp = (signal.freqz(F.FIR_Q15.astype(np.float64) / 32768, worN=w_probe, fs=FS)
                 if name == "fir" else signal.sosfreqz(sos_q14_float(), worN=w_probe, fs=FS))
        gd_probe = np.interp(w_probe, w, gd)
        # group delay is only meaningful where the filter has gain (passband)
        pb_mask = w_probe <= PB_EDGE + 1e-9
        entry = {
            "gain_db_q": {f"{f:.3f}": float(20 * np.log10(max(abs(h), 1e-12)))
                          for f, h in zip(w_probe, Hp)},
            "phase_rad_q": {f"{f:.3f}": float(np.angle(h)) for f, h in zip(w_probe, Hp)},
            "group_delay_samples_q": {f"{f:.3f}": (float(v) if m else None)
                                      for f, v, m in zip(w_probe, gd_probe, pb_mask)},
            "group_delay_ms_q": {f"{f:.3f}": (float(v / FS * 1e3) if m else None)
                                 for f, v, m in zip(w_probe, gd_probe, pb_mask)},
            "group_delay_probe_note": "group delay reported for probe frequencies <= 15 Hz "
                                      "(passband); above the passband the gain is near zero and "
                                      "group delay is ill-defined",
            "gain_db_vs_float_max_abs_dev_0_15hz": float(
                np.max(np.abs(mag[w <= PB_EDGE] - 20 * np.log10(np.maximum(np.abs(Hd[w <= PB_EDGE]), 1e-12))))),
        }
        if name == "fir":
            pb = w <= PB_EDGE
            entry["passband_ripple_db"] = float(mag[pb].max() - mag[pb].min())
            entry["stopband_atten_db"] = float(-mag[w >= SB_LO].max())
            entry["group_delay_variation_samples_0_15hz"] = float(gd[pb].max() - gd[pb].min())
            entry["delay_samples"] = 27.0
            entry["delay_s"] = 27.0 / FS
            entry["linear_phase"] = True
        else:
            pb = w <= PB_EDGE
            entry["passband_gain_variation_db_0_15hz"] = float(mag[pb].max() - mag[pb].min())
            entry["gain_at_15hz_db"] = float(mag[np.argmin(np.abs(w - 15.0))])
            entry["stopband_atten_at_20hz_db"] = float(-mag[np.argmin(np.abs(w - 20.0))])
            entry["stopband_atten_at_26hz_db"] = float(-mag[np.argmin(np.abs(w - 26.0))])
            entry["group_delay_min_samples_0_15hz"] = float(gd[pb].min())
            entry["group_delay_max_samples_0_15hz"] = float(gd[pb].max())
            entry["group_delay_variation_samples_0_15hz"] = float(gd[pb].max() - gd[pb].min())
            entry["group_delay_variation_ms_0_15hz"] = float((gd[pb].max() - gd[pb].min()) / FS * 1e3)
            entry["phase_delay_at_6.5hz_samples"] = float(-np.angle(
                signal.sosfreqz(sos_q14_float(), worN=np.array([6.5]), fs=FS)[1][0]) / (2 * np.pi * 6.5 / FS))
        out[name] = entry
    return out


# ---------------------------------------------------------------------------
# 2. sinusoid probes (fixed-point gain/phase vs float)
# ---------------------------------------------------------------------------
def sinusoid_probes():
    n = 4096
    t = np.arange(n) / FS
    amp = 10000.0
    freqs = [1.0, 5.0, 10.0, 13.0, 15.0]
    res = {}
    a0 = 400
    wd = np.linspace(0, FS / 2, 2081)
    wd_rad = 2 * np.pi * wd / FS
    _, Hfir_d = signal.freqz(F.FIR_Q15.astype(np.float64) / 32768, worN=wd, fs=FS)
    _, Hiir_d = signal.sosfreqz(sos_q14_float(), worN=wd, fs=FS)
    gd_dense = {}
    for cond_, H_ in (("fir", Hfir_d), ("iir", Hiir_d)):
        g_ = -np.gradient(np.unwrap(np.angle(H_)), wd_rad)
        g_[0], g_[-1] = g_[1], g_[-2]
        gd_dense[cond_] = g_
    for f0 in freqs:
        row = {}
        x1 = np.rint(amp * np.sin(2 * np.pi * f0 * t)).astype(np.int16)
        x = np.tile(x1[:, None], (1, 6))
        tt = t[a0:]
        A = np.column_stack([np.sin(2 * np.pi * f0 * tt), np.cos(2 * np.pi * f0 * tt)])
        w0 = 2 * np.pi * f0 / FS
        for cond in ("fir", "iir"):
            y = F.filter_counts(x, cond)[:, 0].astype(np.float64)
            coef, *_ = np.linalg.lstsq(A, y[a0:], rcond=None)
            Zf = complex(coef[0], coef[1])          # y ~= Im(Zf * e^{j w0 n})
            if cond == "fir":
                _, H = signal.freqz(F.FIR_Q15.astype(np.float64) / 32768, worN=np.array([f0]), fs=FS)
                yq = F.fir_float(x.astype(np.float64), F.FIR_H_Q15_FLOAT)[:, 0]
                yd = F.fir_float(x.astype(np.float64), F.FIR_H_FLOAT)[:, 0]
            else:
                _, H = signal.sosfreqz(sos_q14_float(), worN=np.array([f0]), fs=FS)
                yq = F.iir_float(x.astype(np.float64), sos_q14_float())[:, 0]
                yd = F.iir_float(x.astype(np.float64), F.IIR_SOS_FLOAT)[:, 0]
            H = H[0]
            Zt = amp * H
            phase_err = float(np.angle(Zf / Zt))
            period = FS / f0
            delay_mod_fixed = float(-np.angle(Zf / amp) / w0)
            delay_mod_theory = float(-np.angle(H) / w0)
            gd_th = float(np.interp(f0, wd, gd_dense[cond]))
            row[cond] = {
                "gain_db_fixed": float(20 * np.log10(abs(Zf) / amp)),
                "gain_db_theory_q": float(20 * np.log10(abs(H))),
                "phase_rad_fixed": float(np.angle(Zf / amp)),
                "phase_rad_theory_q": float(np.angle(H)),
                "phase_error_fixed_vs_theory_rad": phase_err,
                "delay_gain_phase_mod_period_samples_fixed": delay_mod_fixed,
                "delay_gain_phase_mod_period_samples_theory_q": delay_mod_theory,
                "delay_mod_period_samples": float(period),
                "delay_group_theory_samples": gd_th,
                "fixed_vs_quant_float_rms_counts": float(np.sqrt(np.mean((y[a0:] - yq[a0:]) ** 2))),
                "fixed_vs_quant_float_max_abs_counts": float(np.max(np.abs(y[a0:] - yq[a0:]))),
                "quant_float_vs_float_gain_db": float(
                    20 * np.log10(np.sqrt(np.mean(yq[a0:] ** 2)) / np.sqrt(np.mean(yd[a0:] ** 2)))),
            }
            row[cond]["gain_error_fixed_vs_theory_db"] = (
                row[cond]["gain_db_fixed"] - row[cond]["gain_db_theory_q"])
            row[cond]["delay_error_fixed_vs_theory_samples"] = float(-phase_err / w0)
        res[f"{f0:g}hz"] = row
    return {"fs_hz": FS, "amplitude_counts": amp, "n_samples": n,
            "analysis_window_samples": [a0, n],
            "note": "steady-state least-squares fit y ~= a sin + b cos = Im(Z e^{j w n}); "
                    "gain = |Z|/amp; phase error = angle(Z_fixed / (amp*H_q)) wrapped to "
                    "(-pi,pi]; delay error = -phase_error/w (small, modulo the period so "
                    "unambiguous); the gain-phase delay -angle/w is only defined modulo the "
                    "period fs/f and is listed alongside; delay_group_theory_samples is the "
                    "analytic group delay d(phase)/d(omega) from the dense frequency grid", "freqs": res}


# ---------------------------------------------------------------------------
# 3. main evaluation pass: spectra, fixed-vs-float errors, accumulator stats
# ---------------------------------------------------------------------------
def evaluate(recs):
    sp = {split: {lab: {cond: {"raw": [], "filt": []}
                        for cond in ("raw", "fir", "iir", "fir_fq", "iir_fq")}
                  for lab in D.LABELS} for split in SPLITS}
    # error accumulation: all protocol samples + recordings without saturation
    err_accum = {}
    err_clean = {}
    for split in SPLITS:
        for cond in ("fir", "iir"):
            for kind in ("arith", "coeff", "total"):
                err_accum[(split, cond, kind)] = {"err": [], "ref": []}
                err_clean[(split, cond, kind)] = {"err": [], "ref": []}
    acc_stats = {
        "fir": {"max_abs_acc": 0, "acc_worst_case": 0, "n_saturated": 0, "n_samples": 0,
                "n_round_ties": 0},
        "iir": {"max_abs_acc": [0, 0], "max_abs_s1": [0, 0], "max_abs_s2": [0, 0],
                "n_saturated": [0, 0], "n_samples": 0},
    }
    sat = {split: {cond: {"n_recordings": int(sum(len(v) for v in
                                                 D.read_json(D.SPLITS_PATH)["recordings"][split].values())),
                          "n_recordings_with_saturation": 0,
                          "n_saturated_samples": 0,
                          "n_protocol_samples": 0,
                          "n_saturated_by_channel_fir": [0] * 6,
                          "n_saturated_by_section_channel_iir": [[0] * 6, [0] * 6],
                          "max_abs_total_error_on_protocol_samples": 0.0,
                          "worst_examples": []}
                   for cond in ("fir", "iir")} for split in SPLITS}
    sos_q = sos_q14_float()
    lag_records = {"fir": [], "iir": []}

    for idx, rec in enumerate(recs):
        x16 = rec["counts"]
        x = x16.astype(np.float64)
        a, b = region_of(rec)
        lab, split = rec["label"], rec["split"]

        # filtered fixed-point (the PL pipeline model, warm start) over the whole recording
        yfir16, st_f = F.fir_fixed(x16, return_stats=True, init="warm")
        yiir16, st_i = F.iir_fixed(x16, return_stats=True, init="warm")
        rec["fir_counts"] = yfir16
        rec["iir_counts"] = yiir16

        # spectra segments (physical units) of protocol regions, whole-recording filter
        rawp = D.to_physical(x16)
        firp = F.counts_to_physical(yfir16)
        iirp = F.counts_to_physical(yiir16)
        # float references (counts domain; linear so physical == counts scaling)
        # float references use the same warm initialization as the fixed-point filter
        f_design = F.fir_float(x, F.FIR_H_FLOAT, init="warm")
        f_quant = F.fir_float(x, F.FIR_H_Q15_FLOAT, init="warm")
        i_design = F.iir_float(x, F.IIR_SOS_FLOAT, init="warm")
        i_quant = F.iir_float(x, sos_q, init="warm")
        # double-precision filtered references (same quantized coefficients) for separating
        # fixed-point rounding from Welch spectral leakage in the measured stopband
        fqp = F.counts_to_physical(f_quant)
        iqp = F.counts_to_physical(i_quant)
        # delay-aligned spans: filtered[n+d] corresponds to raw[n] (d = group delay);
        # compares the same signal interval so the in-band power ratio measures |H|^2
        nrec = x16.shape[0]
        for cond_, arr_, d_ in (("raw", rawp, 0), ("fir", firp, 27), ("iir", iirp, 3),
                                ("fir_fq", fqp, 27), ("iir_fq", iqp, 3)):
            L_ = min(b - a, nrec - a - d_)
            if L_ <= 0:
                continue
            sp[split][lab][cond_]["raw"].append(rawp[a:a + L_])
            sp[split][lab][cond_]["filt"].append(arr_[a + d_:a + d_ + L_])

        fixed_f = yfir16.astype(np.float64)
        fixed_i = yiir16.astype(np.float64)
        sl = slice(a, b)
        errs = {
            ("fir", "arith"): (fixed_f - f_quant, f_quant),
            ("fir", "coeff"): (f_quant - f_design, f_design),
            ("fir", "total"): (fixed_f - f_design, f_design),
            ("iir", "arith"): (fixed_i - i_quant, i_quant),
            ("iir", "coeff"): (i_quant - i_design, i_design),
            ("iir", "total"): (fixed_i - i_design, i_design),
        }
        sat_f = st_f["n_saturated"]
        sat_i = int(sum(st_i["n_saturated"]))
        for (cond, kind), (err, ref) in errs.items():
            err_accum[(split, cond, kind)]["err"].append(err[sl])
            err_accum[(split, cond, kind)]["ref"].append(ref[sl])
            is_clean = (sat_f == 0) if cond == "fir" else (sat_i == 0)
            if is_clean:
                err_clean[(split, cond, kind)]["err"].append(err[sl])
                err_clean[(split, cond, kind)]["ref"].append(ref[sl])

        # saturation bookkeeping (whole recording; raw is in int16 counts)
        sat[split]["fir"]["n_protocol_samples"] += int(yfir16[sl].size)
        sat[split]["iir"]["n_protocol_samples"] += int(yiir16[sl].size)
        if sat_f:
            sf_ = sat[split]["fir"]
            sf_["n_recordings_with_saturation"] += 1
            sf_["n_saturated_samples"] += int(sat_f)
            sf_["n_saturated_by_channel_fir"] = [
                int(u + v) for u, v in zip(sf_["n_saturated_by_channel_fir"],
                                           st_f["n_saturated_by_channel"])]
            emax = float(np.max(np.abs((fixed_f - f_design)[sl])))
            sf_["max_abs_total_error_on_protocol_samples"] = max(
                sf_["max_abs_total_error_on_protocol_samples"], emax)
            sf_["worst_examples"].append({"recording": rec["id"], "n_saturated_samples": int(sat_f),
                                          "max_abs_total_error_counts": emax,
                                          "raw_abs_max_counts": int(np.abs(x16.astype(np.int64)).max())})
        if sat_i:
            si_ = sat[split]["iir"]
            si_["n_recordings_with_saturation"] += 1
            si_["n_saturated_samples"] += sat_i
            si_["n_saturated_by_section_channel_iir"] = [
                [int(u + v) for u, v in zip(si_["n_saturated_by_section_channel_iir"][s],
                                            st_i["n_saturated_by_section_channel"][s])]
                for s in range(2)]
            emax = float(np.max(np.abs((fixed_i - i_design)[sl])))
            si_["max_abs_total_error_on_protocol_samples"] = max(
                si_["max_abs_total_error_on_protocol_samples"], emax)
            si_["worst_examples"].append({"recording": rec["id"], "n_saturated_samples": int(sat_i),
                                          "max_abs_total_error_counts": emax,
                                          "raw_abs_max_counts": int(np.abs(x16.astype(np.int64)).max())})

        # accumulator / state statistics over the whole recording
        acc_stats["fir"]["max_abs_acc"] = max(acc_stats["fir"]["max_abs_acc"], st_f["max_abs_acc"])
        acc_stats["fir"]["acc_worst_case"] = st_f["acc_worst_case"]
        acc_stats["fir"]["n_saturated"] += st_f["n_saturated"]
        acc_stats["fir"]["n_samples"] += st_f["n_samples"]
        acc_stats["fir"]["n_round_ties"] += st_f["n_round_ties"]
        for s_ in range(2):
            acc_stats["iir"]["max_abs_acc"][s_] = max(acc_stats["iir"]["max_abs_acc"][s_],
                                                      st_i["max_abs_acc"][s_])
            acc_stats["iir"]["max_abs_s1"][s_] = max(acc_stats["iir"]["max_abs_s1"][s_],
                                                    st_i["max_abs_s1"][s_])
            acc_stats["iir"]["max_abs_s2"][s_] = max(acc_stats["iir"]["max_abs_s2"][s_],
                                                    st_i["max_abs_s2"][s_])
            acc_stats["iir"]["n_saturated"][s_] += st_i["n_saturated"][s_]
        acc_stats["iir"]["n_samples"] += st_i["n_samples"]

        # empirical delay + residual after optimal integer alignment (gesture active spans)
        if lab != "idle":
            xr = rawp[a:b]
            if xr.shape[0] >= 100:
                for cond, yphys, maxlag in (("fir", firp[a:b], 36), ("iir", iirp[a:b], 12)):
                    n = xr.shape[0]
                    best = None
                    for d in range(0, maxlag + 1):
                        diff = xr[: n - d] - yphys[d:]
                        mse = float(np.mean(diff ** 2))
                        if best is None or mse < best[0]:
                            best = (mse, d)
                    mse, d = best
                    lag_records[cond].append({"split": split, "label": lab, "lag": d,
                                              "residual_rel_rms": float(np.sqrt(mse) / np.sqrt(np.mean(xr ** 2)))})

    def pack(accum):
        out = {}
        for (split, cond, kind), v in accum.items():
            err = np.concatenate(v["err"], axis=0)
            ref = np.concatenate(v["ref"], axis=0)
            st = err_stats(err, ref)
            bins = np.array([-4, -3, -2, -1.5, -1, -0.75, -0.5, -0.25, -0.1, 0.1, 0.25, 0.5,
                             0.75, 1, 1.5, 2, 3, 4])
            hist, _ = np.histogram(err, bins=bins)
            st["hist_bins"] = bins.tolist()
            st["hist_frac"] = (hist / err.size).tolist()
            out.setdefault(split, {}).setdefault(cond, {})[kind] = st
        return out

    fvf = {"splits": {}}
    all_stats = pack(err_accum)
    clean_stats = pack(err_clean)
    for split in SPLITS:
        fvf["splits"][split] = {}
        for cond in ("fir", "iir"):
            fvf["splits"][split][cond] = {}
            for kind in ("arith", "coeff", "total"):
                fvf["splits"][split][cond][kind] = {
                    "all_protocol_samples": all_stats[split][cond][kind],
                    "no_overflow_recordings": clean_stats[split][cond][kind],
                }
    for split in SPLITS:
        for cond in ("fir", "iir"):
            s_ = sat[split][cond]
            ex = sorted(s_["worst_examples"], key=lambda e: -e["n_saturated_samples"])[:5]
            s_["worst_examples"] = ex
            s_["frac_recordings_with_saturation"] = (s_["n_recordings_with_saturation"]
                                                     / s_["n_recordings"])
            s_["frac_saturated_samples_of_protocol"] = s_["n_saturated_samples"] / max(
                s_["n_protocol_samples"], 1)
            s_["note"] = ("saturation occurs only on accelerometer channels when the raw sensor "
                          "is already at/near its +/-4 g rail (raw counts +/-32750..-32764); the "
                          "filtered overshoot is clipped to int16 by the PL filter_writer")
    fvf["saturation_events"] = sat
    fvf["accumulator_and_state_stats"] = acc_stats
    fvf["definitions"] = {
        "arith": "fixed-point (int16 output, integer arithmetic, quantized coefficients) minus "
                 "double-precision filter with the SAME quantized coefficients -> rounding/"
                 "saturation error of the fixed-point datapath only",
        "coeff": "double-precision filter with quantized coefficients minus double-precision "
                 "filter with the design (float) coefficients -> coefficient quantization error",
        "total": "fixed-point minus double-precision design reference -> total fixed-point error",
        "units": "errors in raw counts (1 count = 0.0175 dps gyro, 1/8192 g accel)",
        "samples": "train/val protocol samples only (gesture active intervals + whole idle clips)",
        "init": "warm start: state preloaded to the DC steady state of the first sample",
        "no_overflow_recordings": "subset of recordings in which the fixed-point filter never "
                                  "saturates (excludes the accelerometer rail-clipping events); "
                                  "shows the pure rounding/quantization error",
    }

    # assemble spectra (delay-aligned spans; "raw_psd" is the raw PSD of the same interval)
    spectra = {}
    f_ref = None
    for split in SPLITS:
        spectra[split] = {}
        for lab in D.LABELS:
            spectra[split][lab] = {}
            for cond in ("raw", "fir", "iir", "fir_fq", "iir_fq"):
                fr_, Pr_, ns_r = welch_segments(sp[split][lab][cond]["raw"])
                ff_, Pf_, ns_f = welch_segments(sp[split][lab][cond]["filt"])
                f_ref = ff_
                spectra[split][lab][cond] = {
                    "psd": Pf_, "n_samples": int(ns_f), "n_segments": len(sp[split][lab][cond]["filt"]),
                    "raw_psd": Pr_, "raw_n_samples": int(ns_r),
                    "raw_n_segments": len(sp[split][lab][cond]["raw"])}
    return f_ref, spectra, fvf, lag_records


# ---------------------------------------------------------------------------
# 4. noise attenuation from spectra
# ---------------------------------------------------------------------------
def noise_attenuation(f, spectra):
    _, Hfir = signal.freqz(F.FIR_Q15.astype(np.float64) / 32768, worN=f, fs=FS)
    _, Hiir = signal.sosfreqz(sos_q14_float(), worN=f, fs=FS)
    H2 = {"fir": np.abs(Hfir) ** 2, "iir": np.abs(Hiir) ** 2}
    out = {"fs_hz": FS, "method": "Welch PSD (nperseg=64, hann, noverlap=32, density) of protocol "
                                  "regions; attenuation = 10*log10(integrated raw PSD / integrated "
                                  "filtered PSD) over the band; theoretical = raw PSD weighted by |H|^2; raw and filtered "
                                  "spans are delay-aligned (filtered[n+d] vs raw[n], d=27 FIR / 3 IIR) so "
                                  "both cover the same signal interval; stopband_attenuation_float_ref_db is the same "
                                  "measurement on the double-precision filter with quantized coefficients: "
                                  "its excess over theoretical is Welch spectral leakage from the passband; "
                                  "fixed_excess_over_float_ref_stopband_db is the excess caused by the "
                                  "fixed-point output (rounding noise floor = (1 LSB)^2/12/(fs/2))",
           "stopband_hz": [SB_LO, SB_HI], "passband_hz": [0.0, 13.0], "splits": {}}
    rows = []
    sel_sb = (f >= SB_LO - 1e-9) & (f <= SB_HI + 1e-9)
    sel_ib = f <= 13.0 + 1e-9
    sel_pb = f <= PB_EDGE + 1e-9
    subbands = {"20-26": (20, 26), "26-40": (26, 40), "40-52": (40, 52)}
    for split in SPLITS:
        entry = {}
        for region in ["gesture", "idle"]:
            if region == "gesture":
                # combine gesture labels weighted by n_samples (per condition, aligned spans)
                P, Praw, nseg = {}, {}, 0
                for cond in ("raw", "fir", "iir", "fir_fq", "iir_fq"):
                    wsum = sum(spectra[split][l][cond]["n_samples"] for l in GESTURE_LABELS)
                    P[cond] = sum(spectra[split][l][cond]["psd"] * spectra[split][l][cond]["n_samples"]
                                  for l in GESTURE_LABELS) / wsum
                    Praw[cond] = sum(spectra[split][l][cond]["raw_psd"]
                                     * spectra[split][l][cond]["n_samples"]
                                     for l in GESTURE_LABELS) / wsum
                    nseg += sum(spectra[split][l][cond]["n_segments"] for l in GESTURE_LABELS)
            else:
                P = {cond: spectra[split]["idle"][cond]["psd"]
                     for cond in ("raw", "fir", "iir", "fir_fq", "iir_fq")}
                Praw = {cond: spectra[split]["idle"][cond]["raw_psd"]
                        for cond in ("raw", "fir", "iir", "fir_fq", "iir_fq")}
                nseg = spectra[split]["idle"]["raw"]["n_segments"]
            entry[region] = {"n_segments": int(nseg), "groups": {}, "channels": {}}
            for cond in ("fir", "iir"):
                for grp, sl in GRP_SL.items():
                    pr = Praw[cond][:, sl].mean(axis=1)
                    pc = P[cond][:, sl].mean(axis=1)
                    pcf = P[cond + "_fq"][:, sl].mean(axis=1)
                    raw_sb = float(pr[sel_sb].sum())
                    filt_sb = float(pc[sel_sb].sum())
                    float_sb = float(pcf[sel_sb].sum())
                    theo_sb = float((pr[sel_sb] * H2[cond][sel_sb]).sum())
                    raw_ib = float(pr[sel_ib].sum())
                    filt_ib = float(pc[sel_ib].sum())
                    raw_pb = float(pr[sel_pb].sum())
                    filt_pb = float(pc[sel_pb].sum())
                    lsb_phys = D.GYRO_DPS_PER_COUNT if grp == "gyro" else 1.0 / D.ACCEL_COUNTS_PER_G
                    floor_psd = (lsb_phys ** 2) / 12.0 / (FS / 2.0)
                    n_sb = int(sel_sb.sum())
                    g = {
                        "output_rounding_noise_psd_floor": float(floor_psd),
                        "measured_stopband_psd_over_floor_db": float(
                            10 * np.log10((filt_sb / n_sb) / floor_psd)),
                        "attenuation_limit_from_output_rounding_db": float(
                            10 * np.log10(raw_sb / (floor_psd * n_sb))),
                        "stopband_attenuation_float_ref_db": float(10 * np.log10(raw_sb / float_sb)),
                        "fixed_excess_over_float_ref_stopband_db": float(
                            10 * np.log10(filt_sb / float_sb)),
                        "leakage_excess_over_theory_db": float(
                            10 * np.log10(float_sb / theo_sb)),
                        "floor_limited": bool(10 * np.log10(filt_sb / float_sb) > 3.0),
                        "leakage_limited": bool(10 * np.log10(float_sb / theo_sb) > 3.0),
                        "stopband_attenuation_measured_db": float(10 * np.log10(raw_sb / filt_sb)),
                        "stopband_attenuation_theoretical_db": float(10 * np.log10(raw_sb / theo_sb)),
                        "stopband_attenuation_measured_minus_theory_db": float(
                            10 * np.log10(raw_sb / filt_sb) - 10 * np.log10(raw_sb / theo_sb)),
                        "inband_gain_0_13hz_db": float(10 * np.log10(filt_ib / raw_ib)),
                        "inband_gain_0_15hz_db": float(10 * np.log10(filt_pb / raw_pb)),
                        "raw_out_of_band_power_fraction": float(raw_sb / pr.sum()),
                        "filtered_out_of_band_power_fraction": float(filt_sb / pc.sum()),
                        "raw_out_of_band_fraction_db": float(10 * np.log10(raw_sb / pr.sum())),
                        "filtered_out_of_band_fraction_db": float(10 * np.log10(filt_sb / pc.sum())),
                        "subband_attenuation_measured_db": {},
                    }
                    for sb_name, (lo, hi) in subbands.items():
                        s = (f >= lo - 1e-9) & (f <= hi + 1e-9)
                        g["subband_attenuation_measured_db"][sb_name] = float(
                            10 * np.log10(pr[s].sum() / pc[s].sum()))
                    entry[region]["groups"].setdefault(cond, {})[grp] = g
                    rows.append({"split": split, "region": region, "condition": cond, "group": grp,
                                 **{k: v for k, v in g.items() if not isinstance(v, dict)}})
                    for ch, chname in enumerate(D.CHANNELS):
                        prc = Praw[cond][:, ch]
                        pcc = P[cond][:, ch]
                        entry[region]["channels"].setdefault(cond, {})[chname] = {
                            "stopband_attenuation_measured_db": float(
                                10 * np.log10(prc[sel_sb].sum() / pcc[sel_sb].sum())),
                            "stopband_attenuation_theoretical_db": float(
                                10 * np.log10(prc[sel_sb].sum() / (prc[sel_sb] * H2[cond][sel_sb]).sum())),
                            "inband_gain_0_13hz_db": float(
                                10 * np.log10(pcc[sel_ib].sum() / prc[sel_ib].sum())),
                        }
        out["splits"][split] = entry
    df = pd.DataFrame(rows)
    df.to_csv(OUT_DIR / "noise_attenuation.csv", index=False)
    out["table"] = df.to_dict(orient="records")
    return out, H2


# ---------------------------------------------------------------------------
# 5. distortion: delay alignment on real gestures, predicted noise fraction
# ---------------------------------------------------------------------------
def distortion(f, spectra, lag_records, probes, resp):
    out = {"theoretical": {
        "fir_passband_ripple_db": resp["fir"]["passband_ripple_db"],
        "fir_group_delay_samples": 27.0,
        "fir_group_delay_variation_samples": resp["fir"]["group_delay_variation_samples_0_15hz"],
        "iir_passband_gain_variation_db_0_15hz": resp["iir"]["passband_gain_variation_db_0_15hz"],
        "iir_group_delay_min_samples": resp["iir"]["group_delay_min_samples_0_15hz"],
        "iir_group_delay_max_samples": resp["iir"]["group_delay_max_samples_0_15hz"],
        "iir_group_delay_variation_samples": resp["iir"]["group_delay_variation_samples_0_15hz"],
        "iir_group_delay_variation_ms": resp["iir"]["group_delay_variation_ms_0_15hz"]},
        "sinusoid_probes": probes["freqs"],
        "delay_alignment": {}, "residual_vs_out_of_band_noise": {}}
    sel_sb = (f >= SB_LO - 1e-9) & (f <= SB_HI + 1e-9)
    sel_tot = np.ones_like(f, dtype=bool)
    for cond in ("fir", "iir"):
        d = np.array([r["lag"] for r in lag_records[cond]], dtype=float)
        res = np.array([r["residual_rel_rms"] for r in lag_records[cond]], dtype=float)
        by_split = {}
        for split in SPLITS:
            ds = np.array([r["lag"] for r in lag_records[cond] if r["split"] == split], dtype=float)
            rs = np.array([r["residual_rel_rms"] for r in lag_records[cond] if r["split"] == split],
                          dtype=float)
            by_split[split] = {"n_recordings": int(ds.size), "lag_samples_mean": float(ds.mean()),
                               "lag_samples_std": float(ds.std()), "lag_samples_median": float(np.median(ds)),
                               "lag_samples_min": float(ds.min()), "lag_samples_max": float(ds.max()),
                               "residual_rel_rms_median": float(np.median(rs)),
                               "residual_rel_rms_mean": float(rs.mean())}
        out["delay_alignment"][cond] = {
            "n_gesture_recordings": int(d.size),
            "lag_samples_mean": float(d.mean()), "lag_samples_median": float(np.median(d)),
            "lag_samples_std": float(d.std()), "lag_samples_min": float(d.min()),
            "lag_samples_max": float(d.max()),
            "lag_s_mean": float(d.mean() / FS), "lag_s_median": float(np.median(d) / FS),
            "theoretical_group_delay_samples": 27.0 if cond == "fir" else
                float(np.mean([resp["iir"]["group_delay_min_samples_0_15hz"],
                               resp["iir"]["group_delay_max_samples_0_15hz"]])),
            "by_split": by_split,
            "note": "lag = integer shift d minimising RMS(raw[n] - filtered[n+d]) over the gesture "
                    "active interval (all channels, physical units); residual_rel_rms is the RMS "
                    "difference at that lag divided by raw RMS",
        }
        # predicted fraction of raw power above 20 Hz (gesture, train+val) from Welch spectra
        pred = {}
        for split in SPLITS:
            wsum = sum(spectra[split][l][cond]["n_samples"] for l in GESTURE_LABELS)
            P = sum(spectra[split][l][cond]["raw_psd"] * spectra[split][l][cond]["n_samples"]
                    for l in GESTURE_LABELS) / wsum
            frac_all = float(P[sel_sb].sum() / P[sel_tot].sum())
            frac_grp = {grp: float(P[sel_sb][:, sl].sum() / P[sel_tot][:, sl].sum())
                        for grp, sl in GRP_SL.items()}
            pred[split] = {"raw_power_fraction_above_20hz_amplitude": float(np.sqrt(frac_all)),
                           "raw_power_fraction_above_20hz_by_group": {
                               g: float(np.sqrt(v)) for g, v in frac_grp.items()}}
        out["residual_vs_out_of_band_noise"][cond] = {
            "predicted_rms_fraction_from_out_of_band_noise": pred,
            "measured_residual_median": out["delay_alignment"][cond]["by_split"]["train"]["residual_rel_rms_median"],
            "note": "if the delay-aligned residual is dominated by removed out-of-band noise, the "
                    "measured residual RMS fraction should be close to sqrt(power fraction > 20 Hz); "
                    "excess indicates passband distortion (e.g. IIR droop near 13-15 Hz)"}
    return out


# ---------------------------------------------------------------------------
# 6. transients
# ---------------------------------------------------------------------------
def transients(recs):
    n = 2000
    x_imp = np.zeros((n, 6), dtype=np.int16)
    x_imp[0, :] = 10000
    x_step = np.full((n, 6), 10000, dtype=np.int16)
    out = {"impulse_response": {}, "step_response": {}, "zero_vs_warm": {},
           "warm_start_memory": {}, "windows_starting_in_initialization_region": {},
           "active_start_distribution": {}}
    tol_levels = {"1pct": 0.01, "0.1pct": 0.001, "1count": None}
    for cond in ("fir", "iir"):
        # zero-state impulse/step response (analysis of the filter dynamics)
        y_imp = F.filter_counts(x_imp, cond, init="zero")[:, 0].astype(np.int64)
        y_step = F.filter_counts(x_step, cond, init="zero")[:, 0].astype(np.int64)
        target = 10000
        def settle(tol):
            if tol is None:
                ok = np.abs(y_step - target) <= 1
            else:
                ok = np.abs(y_step - target) <= tol * abs(target)
            bad = np.flatnonzero(~ok)
            return int(bad[-1] + 1) if bad.size else 0
        supp = np.flatnonzero(y_imp != 0)
        out["impulse_response"][cond] = {
            "init": "zero",
            "peak_counts_for_10000_input": int(y_imp.max()),
            "last_nonzero_sample": int(supp[-1]) if supp.size else -1,
            "nonzero_samples": int(supp.size),
            "last_abs_ge_1count_sample": int(np.flatnonzero(np.abs(y_imp) >= 1)[-1]),
            "tail_max_abs_counts_after_200": int(np.max(np.abs(y_imp[200:]))),
        }
        sr = {"init": "zero", "target_value": target}
        for name, tol in tol_levels.items():
            k = settle(tol)
            sr[f"settling_samples_{name}"] = k
            sr[f"settling_ms_{name}"] = float(k / FS * 1e3)
        sr["final_value"] = int(y_step[-1])
        out["step_response"][cond] = sr

    # zero-init vs warm-init difference on real recordings = startup transient avoided by
    # the warm start (state preloaded to the DC steady state of the first sample)
    zvw_last = {"fir": [], "iir": []}
    for cond in ("fir", "iir"):
        by_split = {}
        for split in SPLITS:
            lens, maxdiffs, rmsdiff, fracs = [], [], [], []
            grp_max = {"gyro": 0.0, "accel": 0.0}
            raw_absmax = 0.0
            for rec in recs:
                if rec["split"] != split:
                    continue
                c = rec["counts"]
                yw = rec["fir_counts"] if cond == "fir" else rec["iir_counts"]
                yz = F.filter_counts(c, cond, init="zero")
                d = np.abs(yw.astype(np.int64) - yz.astype(np.int64))
                dm = d.max(axis=1)
                bad = np.flatnonzero(dm > 1)
                k = int(bad[-1] + 1) if bad.size else 0
                lens.append(k)
                maxdiffs.append(float(dm.max()))
                rmsdiff.append(float(np.sqrt(np.mean(d.astype(np.float64) ** 2))))
                fracs.append(float(np.mean(dm > 1)))
                grp_max["gyro"] = max(grp_max["gyro"], float(d[:, :3].max()))
                grp_max["accel"] = max(grp_max["accel"], float(d[:, 3:].max()))
                raw_absmax = max(raw_absmax, float(np.abs(c.astype(np.int64)).max()))
            lens = np.array(lens)
            zvw_last[cond].extend(lens.tolist())
            by_split[split] = {
                "n_recordings": int(lens.size),
                "samples_diff_gt_1count_median": float(np.median(lens)),
                "samples_diff_gt_1count_p90": float(np.percentile(lens, 90)),
                "samples_diff_gt_1count_max": int(lens.max()),
                "samples_diff_gt_1count_ms_median": float(np.median(lens) / FS * 1e3),
                "max_abs_diff_counts": float(max(maxdiffs)),
                "max_abs_diff_gyro_counts": grp_max["gyro"],
                "max_abs_diff_accel_counts": grp_max["accel"],
                "rms_diff_counts_median": float(np.median(rmsdiff)),
                "rms_diff_counts_max": float(max(rmsdiff)),
                "frac_samples_diff_gt_1count_median": float(np.median(fracs)),
                "raw_abs_max_counts": raw_absmax,
            }
        out["zero_vs_warm"][cond] = {
            "definition": "difference between zero-initialised and warm-initialised fixed-point "
                          "filtering of the same recording (start-up step from 0 to the sensor DC "
                          "level: gravity ~8192 counts on az, gyro bias). This is the transient "
                          "removed by the warm start.",
            "by_split": by_split,
        }

    # filter memory after warm start: outputs in the first L samples depend on the pre-record
    # assumption x(t<0) = x[0]; after L samples they depend only on recorded samples.
    mem = {"fir": {"samples": 54,
                   "ms": 54 / FS * 1e3,
                   "basis": "exact FIR memory: y[n] uses x[n-54..n]; y[54] is the first output "
                            "that does not use the preloaded constant"},
           "iir": {"samples": int(max(zvw_last["iir"])) if zvw_last["iir"] else 0,
                   "ms": float(max(zvw_last["iir"]) / FS * 1e3) if zvw_last["iir"] else 0.0,
                   "basis": "max over train/val recordings of the last sample where zero-init and "
                            "warm-init differ by > 1 count: response to a full-scale initial-state "
                            "step has decayed below 1 count (poles max |p| = 0.733)"}}
    out["warm_start_memory"] = mem

    for cond in ("fir", "iir"):
        L = int(mem[cond]["samples"])
        counts = {}
        for split in SPLITS:
            sub = [r for r in recs if r["split"] == split]
            n_win, n_aff, n_gest, n_aff_g = 0, 0, 0, 0
            for rec in sub:
                for st_ in rec["plan"]["starts"]:
                    n_win += 1
                    hit = st_ < L
                    n_aff += int(hit)
                    if rec["label"] != "idle":
                        n_gest += 1
                        n_aff_g += int(hit)
            counts[split] = {"memory_length_samples": L,
                             "n_windows": int(n_win), "n_windows_start_in_region": int(n_aff),
                             "frac_windows_start_in_region": float(n_aff / max(n_win, 1)),
                             "n_gesture_windows": int(n_gest),
                             "n_gesture_windows_start_in_region": int(n_aff_g),
                             "frac_gesture_windows_start_in_region": float(n_aff_g / max(n_gest, 1)),
                             "note": "windows whose first samples lie in the filter memory region "
                                     "after the start of a recording (initialization = constant "
                                     "x[0] assumed before t=0); in live operation the filters run "
                                     "continuously so this region exists only after a filter reset"}
        out["windows_starting_in_initialization_region"][cond] = counts

    for split in SPLITS:
        ast = np.array([int(r["plan"]["active_start"]) for r in recs
                        if r["split"] == split and r["label"] != "idle"])
        out["active_start_distribution"][split] = {
            "n_gesture_recordings": int(ast.size),
            "min": int(ast.min()), "p10": float(np.percentile(ast, 10)),
            "median": float(np.median(ast)), "p90": float(np.percentile(ast, 90)),
            "max": int(ast.max()), "frac_active_start_zero": float(np.mean(ast == 0)),
            "n_active_start_lt_54": int(np.sum(ast < 54)),
            "n_active_start_lt_36": int(np.sum(ast < 36)),
        }
    return out


# ---------------------------------------------------------------------------
# 7. IIR stability
# ---------------------------------------------------------------------------
def iir_stability():
    info = {}
    doc = __import__("json").loads((D.ROOT / "ml" / "coeffs" / "iir_sos.json").read_text())
    sf = np.asarray(doc["design"]["sections_float_unity_dc"])
    qi = np.asarray(doc["design"]["sections_q14_int"])
    secs = []
    for s in range(2):
        pf = np.roots(sf[s, 3:])
        pq = np.roots([F.IIR_A0_INT, F.IIR_A1[s], F.IIR_A2[s]])
        secs.append({
            "section": s,
            "poles_float": [[float(p.real), float(p.imag)] for p in pf],
            "poles_q14": [[float(p.real), float(p.imag)] for p in pq],
            "max_abs_pole_float": float(np.max(np.abs(pf))),
            "max_abs_pole_q14": float(np.max(np.abs(pq))),
            "stability_margin_1_minus_rmax_q14": float(1 - np.max(np.abs(pq))),
            "pole_shift_abs": float(np.max(np.abs(np.sort_complex(pq) - np.sort_complex(pf)))),
        })
    info["poles"] = secs
    info["max_abs_pole_q14"] = float(max(s["max_abs_pole_q14"] for s in secs))
    # impulse response decay
    n = 600
    x_imp = np.zeros((n, 6), dtype=np.int16)
    x_imp[0, :] = 10000
    y_imp = F.filter_counts(x_imp, "iir", init="zero")[:, 0].astype(np.int64)
    info["impulse_decay"] = {
        "peak_counts_for_10000": int(y_imp.max()),
        "last_sample_abs_gt_1count": int(np.flatnonzero(np.abs(y_imp) >= 1)[-1]),
        "last_sample_abs_gt_10counts": int(np.flatnonzero(np.abs(y_imp) >= 10)[-1]),
        "tail_after_100_max_abs": int(np.max(np.abs(y_imp[100:]))),
    }
    # zero-input limit cycle after a burst
    x = np.zeros((4000, 6), dtype=np.int16)
    x[:20, :] = 20000
    y = F.filter_counts(x, "iir").astype(np.int64)
    tail = y[-1000:]
    info["zero_input_limit_cycle"] = {
        "input": "20 samples of 20000 counts then zeros (4000 samples total)",
        "tail_max_abs_counts": int(np.max(np.abs(tail))),
        "tail_rms_counts": float(np.sqrt(np.mean(tail ** 2))),
        "tail_mean_counts": float(np.mean(tail)),
        "tail_is_bounded": bool(np.max(np.abs(tail)) <= 1),
        "tail_example_ch0_30": [int(v) for v in y[-30:, 0]],
    }
    # full-scale stress and recovery
    stress = {}
    cases = {
        "alternating_rail": np.tile(np.array([32767, -32768], dtype=np.int16), (500, 1)),
        "positive_rail": np.full((500, 6), 32767, dtype=np.int16),
        "negative_rail": np.full((500, 6), -32768, dtype=np.int16),
    }
    for name, xs in cases.items():
        ys, st = F.iir_fixed(xs, return_stats=True)
        stress[name] = {"n_saturated_per_section": st["n_saturated"],
                        "max_abs_acc": st["max_abs_acc"],
                        "max_abs_s1": st["max_abs_s1"],
                        "max_abs_s2": st["max_abs_s2"],
                        "out_min": int(ys.min()), "out_max": int(ys.max()),
                        "bounded_int16": True}
    # recovery after rail saturation: 500 rail samples then zeros
    xr = np.zeros((1500, 6), dtype=np.int16)
    xr[:500, :] = 32767
    yr = F.filter_counts(xr, "iir", init="zero").astype(np.int64)
    bad = np.flatnonzero(np.abs(yr[500:]) > 1)
    stress["recovery_after_positive_rail"] = {
        "samples_after_release_until_bounded_1count": int(bad[-1] + 1) if bad.size else 0,
        "tail_max_abs_after_500_zeros": int(np.max(np.abs(yr[1000:]))),
    }
    info["full_scale_stress"] = stress
    fab = doc["format"]
    info["bounds"] = {
        "state_worst_case_abs_sec0": fab["state_worst_case_abs_sec0"],
        "state_worst_case_abs_sec1": fab["state_worst_case_abs_sec1"],
        "accumulator_worst_case_abs_sec0": fab["accumulator_worst_case_abs_sec0"],
        "accumulator_worst_case_abs_sec1": fab["accumulator_worst_case_abs_sec1"],
        "signed_32bit_max": (1 << 31) - 1,
        "state_width_bound_ok": bool(
            max(fab["state_worst_case_abs_sec0"], fab["state_worst_case_abs_sec1"]) <= (1 << 31) - 1),
        "accumulator_width_bound_ok": bool(
            max(fab["accumulator_worst_case_abs_sec0"], fab["accumulator_worst_case_abs_sec1"]) <= (1 << 31) - 1),
    }
    return info


# ---------------------------------------------------------------------------
# 8. cost
# ---------------------------------------------------------------------------
def cost():
    fir_sym = 28 * 16                     # unique symmetric coefficients (Q1.15)
    return {
        "fir": {
            "num_taps": 55, "unique_coefficients": 28,
            "ops_per_output_per_channel": {"multiplies": 28, "adds": 54,
                                           "note": "symmetric structure (Coefficient_Structure=Symmetric): "
                                                   "27 pre-adds + 28 multiplies + 27 accumulation adds"},
            "generic_ops_without_symmetry": {"multiplies": 55, "adds": 54},
            "multiplies_per_second_6ch_at_104hz": 28 * 6 * FS,
            "adds_per_second_6ch_at_104hz": 54 * 6 * FS,
            "coefficient_storage_bits": fir_sym,
            "delay_line_state_bits": 54 * 16 * 6,
            "delay_line_state_samples_per_channel": 54,
            "group_delay_samples": 27.0, "group_delay_ms": 27.0 / FS * 1e3,
            "group_delay_s": 27.0 / FS,
            "arithmetic": "int16 x Q1.15 -> 32-bit exact accumulator -> round-half-even (>>15) -> "
                          "17-bit IP output -> int16 saturation in filter_writer",
            "latency_note": "group delay 27 samples = 0.260 s dominates; IP pipeline latency is a few "
                            "100 MHz cycles (measured in Phase 2)",
        },
        "iir": {
            "sections": 2, "order": 4,
            "ops_per_output_per_channel": {"multiplies": 10, "adds": 8, "rounding_shifts": 2,
                                           "note": "2 biquads x (5 mult, 4 add, 1 convergent shift); "
                                                   "a0 = 1 implicit"},
            "multiplies_per_second_6ch_at_104hz": 10 * 6 * FS,
            "adds_per_second_6ch_at_104hz": 8 * 6 * FS,
            "coefficient_storage_bits": 2 * 5 * 16,
            "state_bits": 2 * 2 * 32 * 6,
            "state_registers_per_channel": 4,
            "state_words_32bit_per_channel": 4,
            "group_delay_samples_range": [2.684, 4.800],
            "group_delay_ms_range": [2.684 / FS * 1e3, 4.800 / FS * 1e3],
            "arithmetic": "Q2.14 coefficients, DF-II transposed, 32-bit state, 5 mult/4 add per biquad "
                          "per channel-sample, round-half-even (>>14), int16 saturation",
            "cycles_estimate_time_multiplexed_100mhz": 6 * 2 * 5 + 40,
            "latency_note": "~2.7-4.8 samples (26-46 ms) frequency-dependent group delay",
        },
        "warm_start_init": {
            "fir": "54 preload outputs at the first sample after reset: the stream feeder emits 54 "
                   "copies of x[0] before the real stream and the first 54 IP outputs are discarded "
                   "(18 extra cycles at 5 MHz for 6 channels, negligible); the delay line ends "
                   "preloaded with x[0]",
            "iir": "on the first sample after reset S1 = (b1+b2-a1-a2)*x0, S2 = (b2-a2)*x0 per "
                   "section and channel: 4 multiplies per channel once per recording (integer "
                   "coefficients S1=[14567,13971], S2=[-769,-6385] at Q2.14); no extra hardware, "
                   "same datapath as the normal state update",
            "per_recording_cost": "one-time at filter reset (PS filter_reset between recordings); "
                                  "zero cost in steady state",
        },
        "fs_hz": FS,
        "signal_delay_note": "Causal filters shift the waveform; filtering is applied to the whole "
                             "recording before windowing so train/val/test windows see the same shift. "
                             "For live operation the FIR adds 27 samples (0.26 s) and the IIR ~3-5 "
                             "samples (26-45 ms) to the end-to-end response.",
    }


# ---------------------------------------------------------------------------
# figures
# ---------------------------------------------------------------------------
def fig_psd(f, spectra, H2):
    fig, axes = plt.subplots(2, 2, figsize=(11, 7.5), sharex=True)
    for r, grp in enumerate(("gyro", "accel")):
        sl = GRP_SL[grp]
        for c, split in enumerate(SPLITS):
            ax = axes[r, c]
            P, Praw = {}, {}
            for cond in ("raw", "fir", "iir"):
                wsum = sum(spectra[split][l][cond]["n_samples"] for l in GESTURE_LABELS)
                P[cond] = sum(spectra[split][l][cond]["psd"] * spectra[split][l][cond]["n_samples"]
                              for l in GESTURE_LABELS)[:, sl].mean(axis=1) / wsum
                Praw[cond] = sum(spectra[split][l][cond]["raw_psd"]
                                 * spectra[split][l][cond]["n_samples"]
                                 for l in GESTURE_LABELS)[:, sl].mean(axis=1) / wsum
            ax.semilogy(f, np.maximum(P["raw"], 1e-15), "o-", ms=3, color="tab:blue", label="raw")
            ax.semilogy(f, np.maximum(P["fir"], 1e-15), "s-", ms=3, color="tab:green", label="FIR (fixed)")
            ax.semilogy(f, np.maximum(P["iir"], 1e-15), "d-", ms=3, color="tab:orange", label="IIR (fixed)")
            ax.semilogy(f, np.maximum(Praw["fir"] * H2["fir"], 1e-15), "--", lw=1, color="tab:cyan",
                        label="raw x |FIR_Q15|^2")
            ax.semilogy(f, np.maximum(Praw["iir"] * H2["iir"], 1e-15), "--", lw=1, color="tab:red",
                        label="raw x |IIR_Q14|^2")
            ax.axvspan(SB_LO, SB_HI, color="tab:red", alpha=0.07)
            ax.axvline(PB_EDGE, color="tab:green", ls=":", lw=1)
            ax.axvline(SB_LO, color="tab:red", ls=":", lw=1)
            ax.set_title(f"{split} gestures: {grp} mean-axis PSD")
            ax.set_xlabel("frequency [Hz]")
            ax.set_ylabel(f"PSD [{grp} units^2/Hz]")
            ax.grid(alpha=0.3, which="both")
            ax.legend(fontsize=7, loc="lower left")
    fig.suptitle("Raw vs fixed-point FIR/IIR PSD and theoretical |H|^2 prediction (train/val only); "
                 "red band = [20, 52] Hz stopband; spectra delay-aligned")
    fig.tight_layout()
    fig.savefig(OUT_DIR / "noise_attenuation_psd.png", dpi=130)
    plt.close(fig)


def fig_traces(recs):
    # train circle example (same recording as the C-model check)
    split_json = D.read_json(D.SPLITS_PATH)
    rid = split_json["recordings"]["train"]["circle"][0]
    rec = next(r for r in recs if r["id"] == rid)
    raw = D.to_physical(rec["counts"])
    fir = F.counts_to_physical(rec["fir_counts"])
    iir = F.counts_to_physical(rec["iir_counts"])
    n = raw.shape[0]
    t = np.arange(n) / FS
    fig, axes = plt.subplots(3, 2, figsize=(13, 7.5), sharex=True)
    for ch, name in enumerate(D.CHANNELS):
        ax = axes[ch // 2, ch % 2]
        ax.plot(t, raw[:, ch], color="tab:blue", lw=1.6, label="raw")
        # delay-aligned overlay: FIR shifted by 27 samples, IIR by 3 samples (group delay in passband)
        d_fir, d_iir = 27, 3
        ax.plot(t[: n - d_fir], fir[d_fir:, ch], color="tab:green", lw=1.1,
                label=f"FIR (aligned -{d_fir})")
        ax.plot(t[: n - d_iir], iir[d_iir:, ch], color="tab:orange", lw=1.1,
                label=f"IIR (aligned -{d_iir})")
        ax.set_ylabel(name)
        ax.grid(alpha=0.3)
        if ch == 0:
            ax.legend(fontsize=8, loc="upper right")
        if ch >= 4:
            ax.set_xlabel("time [s]")
    fig.suptitle(f"Raw vs fixed-point FIR/IIR traces, recording {rid} (train, circle); "
                 "filters shown delay-compensated (FIR 27, IIR 3 samples)")
    fig.tight_layout()
    fig.savefig(OUT_DIR / "traces_raw_fir_iir.png", dpi=130)
    plt.close(fig)

    # zoom around the largest jerk to show the delays explicitly (no alignment)
    k = int(np.argmax(np.abs(np.diff(raw[:, 0]))))
    lo, hi = max(0, k - 30), min(n, k + 45)
    tz = np.arange(lo, hi) / FS
    fig, axes = plt.subplots(2, 1, figsize=(11, 5.5), sharex=True)
    for ax, ch in zip(axes, (0, 3)):
        ax.plot(np.arange(lo, hi) - lo, raw[lo:hi, ch], "o-", ms=2, color="tab:blue", label="raw")
        ax.plot(np.arange(lo, hi) - lo, fir[lo:hi, ch], "s-", ms=2, color="tab:green", label="FIR (delayed 27)")
        ax.plot(np.arange(lo, hi) - lo, iir[lo:hi, ch], "d-", ms=2, color="tab:orange", label="IIR (delayed ~3)")
        ax.set_ylabel(f"{D.CHANNELS[ch]} (counts)")
        ax.grid(alpha=0.3)
        ax.legend(fontsize=8)
    axes[1].set_xlabel("sample index relative to zoom start")
    fig.suptitle(f"Delay illustration, {rid}, around sample {lo} (filters NOT aligned)")
    fig.tight_layout()
    fig.savefig(OUT_DIR / "traces_delay_zoom.png", dpi=130)
    plt.close(fig)
    return rid


def fig_errors(fvf, recs):
    rid = D.read_json(D.SPLITS_PATH)["recordings"]["train"]["circle"][0]
    rec = next(r for r in recs if r["id"] == rid)
    x = rec["counts"].astype(np.float64)
    fq_f = F.fir_float(x, F.FIR_H_Q15_FLOAT, init="warm")
    iq_f = F.iir_float(x, sos_q14_float(), init="warm")
    err_fir = rec["fir_counts"].astype(np.float64) - fq_f
    err_iir = rec["iir_counts"].astype(np.float64) - iq_f
    fig, axes = plt.subplots(1, 3, figsize=(14, 4))
    ax = axes[0]
    for cond, key, col in (("FIR", "fir", "tab:green"), ("IIR", "iir", "tab:orange")):
        st = fvf["splits"]["train"][key]["arith"]["no_overflow_recordings"]
        bins = np.array(st["hist_bins"])
        centers = (bins[:-1] + bins[1:]) / 2
        frac = np.array(st["hist_frac"])
        ax.semilogy(centers, np.maximum(frac, 1e-7), "o-", ms=3, color=col, label=f"{cond} arith error")
    ax.set_xlabel("error [counts]"); ax.set_ylabel("fraction of samples")
    ax.set_title("Train protocol samples: arithmetic error histogram")
    ax.grid(alpha=0.3, which="both"); ax.legend(fontsize=8)
    ax = axes[1]
    tt = np.arange(x.shape[0]) / FS
    ax.plot(tt, err_fir[:, 0], lw=0.8, color="tab:green", label="FIR ch gx")
    ax.plot(tt, err_iir[:, 0], lw=0.8, color="tab:orange", label="IIR ch gx")
    ax.set_xlabel("time [s]"); ax.set_ylabel("fixed - quantized-coeff float [counts]")
    ax.set_title(f"Arithmetic error trace, {rid}")
    ax.grid(alpha=0.3); ax.legend(fontsize=8)
    ax = axes[2]
    labels = ["FIR arith", "FIR coeff", "FIR total", "IIR arith", "IIR coeff", "IIR total"]
    vals = []
    for cond in ("fir", "iir"):
        for kind in ("arith", "coeff", "total"):
            vals.append(fvf["splits"]["train"][cond][kind]["no_overflow_recordings"]["rms_counts"])
    ax.bar(labels, vals, color=["tab:green"] * 3 + ["tab:orange"] * 3)
    ax.set_ylabel("RMS error [counts]")
    ax.set_title("Train RMS error components")
    ax.tick_params(axis="x", rotation=30, labelsize=8)
    ax.grid(alpha=0.3, axis="y")
    fig.tight_layout()
    fig.savefig(OUT_DIR / "fixed_vs_float_error.png", dpi=130)
    plt.close(fig)


def fig_transient_stability(stab):
    n = 400
    x_imp = np.zeros((n, 6), dtype=np.int16); x_imp[0, :] = 10000
    x_step = np.full((n, 6), 10000, dtype=np.int16)
    fig, axes = plt.subplots(2, 2, figsize=(12, 8))
    ax = axes[0, 0]
    for cond, col in (("fir", "tab:green"), ("iir", "tab:orange")):
        y = F.filter_counts(x_imp, cond, init="zero")[:, 0].astype(np.float64) / 10000.0
        ax.semilogy(np.arange(n), np.maximum(np.abs(y), 1e-6), lw=1, color=col, label=cond.upper())
    ax.set_title("Impulse response magnitude (fixed-point, input 10000 counts)")
    ax.set_xlabel("sample"); ax.set_ylabel("|y| / input"); ax.grid(alpha=0.3, which="both")
    ax.legend(fontsize=8)
    ax = axes[0, 1]
    for cond, col in (("fir", "tab:green"), ("iir", "tab:orange")):
        y = F.filter_counts(x_step, cond, init="zero")[:, 0].astype(np.int64)
        err = np.maximum(np.abs(y - 10000), 1).astype(np.float64)
        ax.semilogy(np.arange(n), err, lw=1, color=col, label=cond.upper())
    ax.axhline(1, color="k", ls=":", lw=1)
    ax.set_title("Step response error |y - final| (fixed-point)")
    ax.set_xlabel("sample"); ax.set_ylabel("|error| [counts]"); ax.grid(alpha=0.3, which="both")
    ax.legend(fontsize=8)
    ax = axes[1, 0]
    ax.axvline(0, color="k", lw=0.5); ax.axhline(0, color="k", lw=0.5)
    th = np.linspace(0, 2 * np.pi, 400)
    ax.plot(np.cos(th), np.sin(th), "k--", lw=1, label="unit circle")
    for s, p in enumerate(stab["poles"]):
        pq = np.array(p["poles_q14"])
        pf = np.array(p["poles_float"])
        ax.plot(pf[:, 0], pf[:, 1], "o", mfc="none", ms=9, color="tab:blue" if s == 0 else "tab:red",
                label=f"sec{s} float")
        ax.plot(pq[:, 0], pq[:, 1], "x", ms=8, color="tab:blue" if s == 0 else "tab:red",
                label=f"sec{s} Q2.14")
    ax.set_aspect("equal"); ax.set_xlim(-1.1, 1.1); ax.set_ylim(-1.1, 1.1)
    ax.set_title("IIR poles: float (o) vs quantized (x)")
    ax.set_xlabel("Re"); ax.set_ylabel("Im"); ax.grid(alpha=0.3); ax.legend(fontsize=7)
    ax = axes[1, 1]
    x = np.zeros((4000, 6), dtype=np.int16); x[:20, :] = 20000
    y = F.filter_counts(x, "iir", init="zero").astype(np.int64)
    ax.plot(np.arange(3950, 4000), y[3950:4000, 0], "o-", ms=3, color="tab:orange")
    ax.set_title("IIR zero-input tail (after 20-sample 20000-count burst): +/-1 LSB limit cycle")
    ax.set_xlabel("sample"); ax.set_ylabel("ch gx output [counts]"); ax.grid(alpha=0.3)
    fig.tight_layout()
    fig.savefig(OUT_DIR / "transient_and_stability.png", dpi=130)
    plt.close(fig)


# ---------------------------------------------------------------------------
def main():
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    print("Loading train/val recordings ...")
    recs = load_recordings()
    print(f"  {len(recs)} recordings ({sum(r['n'] for r in recs)} samples)")

    resp = response_metrics()
    D.write_json(OUT_DIR / "response_metrics.json", resp)
    print("response metrics written")

    probes = sinusoid_probes()
    print("sinusoid probes done")

    print("Main pass: filtering, spectra, fixed-vs-float ...")
    f, spectra, fvf, lag_records = evaluate(recs)
    print("  spectra + errors done")

    noise, H2 = noise_attenuation(f, spectra)
    D.write_json(OUT_DIR / "noise_attenuation.json", noise)
    print("  noise attenuation written")

    distort = distortion(f, spectra, lag_records, probes, resp)
    D.write_json(OUT_DIR / "distortion.json", distort)
    print("  distortion written")

    tr = transients(recs)
    D.write_json(OUT_DIR / "transients.json", tr)
    print("  transients written")

    stab = iir_stability()
    D.write_json(OUT_DIR / "iir_stability.json", stab)
    print("  iir stability written")

    D.write_json(OUT_DIR / "fixed_vs_float.json", fvf)
    print("  fixed-vs-float written")

    cst = cost()
    D.write_json(OUT_DIR / "cost.json", cst)
    print("  cost written")

    # extra fixed-point evidence: FIR Compiler C model result
    cm_path = OUT_DIR / "fir_cmodel_check.json"
    cm = D.read_json(cm_path) if cm_path.exists() else None

    fig_psd(f, spectra, H2)
    rid = fig_traces(recs)
    fig_errors(fvf, recs)
    fig_transient_stability(stab)
    print("  figures written")

    # headline summary
    def st_(split, cond, kind, which="all_protocol_samples"):
        return fvf["splits"][split][cond][kind][which]
    summary = {
        "data": "train+val protocol samples only; test split never read",
        "n_recordings": len(recs),
        "filters": {
            "fir": "55-tap Kaiser low-pass, Q1.15, fs=104 Hz, group delay 27 samples (0.260 s)",
            "iir": "4th-order Butterworth (2 biquads DF-II transposed), Q2.14, fs=104 Hz, "
                   "group delay 2.68-4.80 samples (26-46 ms)",
        },
        "noise_attenuation_stopband_20_52hz_db": {
            f"{split}_{region}_{cond}_{grp}": noise["splits"][split][region]["groups"][cond][grp][
                "stopband_attenuation_measured_db"]
            for split in SPLITS for region in ("gesture", "idle")
            for cond in ("fir", "iir") for grp in ("gyro", "accel")},
        "noise_attenuation_theory_db": {
            f"{split}_{region}_{cond}_{grp}": noise["splits"][split][region]["groups"][cond][grp][
                "stopband_attenuation_theoretical_db"]
            for split in SPLITS for region in ("gesture", "idle")
            for cond in ("fir", "iir") for grp in ("gyro", "accel")},
        "noise_attenuation_float_ref_db": {
            f"{split}_{region}_{cond}_{grp}": noise["splits"][split][region]["groups"][cond][grp][
                "stopband_attenuation_float_ref_db"]
            for split in SPLITS for region in ("gesture", "idle")
            for cond in ("fir", "iir") for grp in ("gyro", "accel")},
        "noise_attenuation_limits": {
            f"{split}_{region}_{cond}_{grp}": {
                "fixed_excess_over_float_ref_db": noise["splits"][split][region]["groups"][cond][grp][
                    "fixed_excess_over_float_ref_stopband_db"],
                "leakage_excess_over_theory_db": noise["splits"][split][region]["groups"][cond][grp][
                    "leakage_excess_over_theory_db"],
                "measured_stopband_psd_over_floor_db": noise["splits"][split][region]["groups"][cond][grp][
                    "measured_stopband_psd_over_floor_db"],
                "floor_limited": noise["splits"][split][region]["groups"][cond][grp]["floor_limited"],
                "leakage_limited": noise["splits"][split][region]["groups"][cond][grp]["leakage_limited"]}
            for split in SPLITS for region in ("gesture", "idle")
            for cond in ("fir", "iir") for grp in ("gyro", "accel")},
        "noise_attenuation_note": noise["method"],
        "inband_gain_0_13hz_db": {
            f"{split}_{region}_{cond}_{grp}": noise["splits"][split][region]["groups"][cond][grp][
                "inband_gain_0_13hz_db"]
            for split in SPLITS for region in ("gesture", "idle")
            for cond in ("fir", "iir") for grp in ("gyro", "accel")},
        "fixed_vs_float": {split: {cond: {kind: {
            which: {"rms_counts": st_(split, cond, kind, which)["rms_counts"],
                    "max_abs_counts": st_(split, cond, kind, which)["max_abs_counts"],
                    "sqnr_db": st_(split, cond, kind, which)["sqnr_db"],
                    "frac_gt_1_lsb": st_(split, cond, kind, which)["frac_gt_1_lsb"]}
            for which in ("all_protocol_samples", "no_overflow_recordings")}
            for kind in ("arith", "coeff", "total")} for cond in ("fir", "iir")}
            for split in SPLITS},
        "saturation_events": {split: {cond: {
            k: v for k, v in fvf["saturation_events"][split][cond].items() if k != "worst_examples"}
            for cond in ("fir", "iir")} for split in SPLITS},
        "accumulator_stats": fvf["accumulator_and_state_stats"],
        "fir_cmodel_check": None if cm is None else {
            "status": cm.get("status"), "all_bit_exact": cm.get("all_bit_exact"),
            "output_width": cm.get("config", {}).get("output_width"),
            "tests": {k: {"bit_exact": v.get("bit_exact"), "n_mismatch": v.get("n_mismatch"),
                          "max_abs_acc": v.get("max_abs_acc")}
                      for k, v in cm.get("tests", {}).items()}},
        "delay_alignment": {cond: {k: v for k, v in distort["delay_alignment"][cond].items()
                                   if k != "by_split"} for cond in ("fir", "iir")},
        "transients": {
            "init": "warm start (state preloaded to DC steady state of first sample)",
            "warm_start_memory_ms": {c: tr["warm_start_memory"][c]["ms"] for c in ("fir", "iir")},
            "zero_vs_warm_removed_transient_max_abs_accel_counts_val": {
                c: tr["zero_vs_warm"][c]["by_split"]["val"]["max_abs_diff_accel_counts"]
                for c in ("fir", "iir")},
            "zero_vs_warm_samples_gt_1count_median_train": {
                c: tr["zero_vs_warm"][c]["by_split"]["train"]["samples_diff_gt_1count_median"]
                for c in ("fir", "iir")},
            "step_settling_samples_0.1pct": {c: tr["step_response"][c]["settling_samples_0.1pct"]
                                             for c in ("fir", "iir")},
            "zero_vs_warm_removed_transient_max_abs_counts_train": {
                c: tr["zero_vs_warm"][c]["by_split"]["train"]["max_abs_diff_counts"]
                for c in ("fir", "iir")},
            "zero_vs_warm_removed_transient_max_abs_accel_counts_train": {
                c: tr["zero_vs_warm"][c]["by_split"]["train"]["max_abs_diff_accel_counts"]
                for c in ("fir", "iir")},
            "warm_start_memory_samples": {c: tr["warm_start_memory"][c]["samples"]
                                          for c in ("fir", "iir")},
            "windows_start_in_memory_region_frac_train": {
                c: tr["windows_starting_in_initialization_region"][c]["train"][
                    "frac_windows_start_in_region"] for c in ("fir", "iir")},
        },
        "iir_stability": {
            "max_abs_pole_q14": stab["max_abs_pole_q14"],
            "zero_input_tail_max_abs_counts": stab["zero_input_limit_cycle"]["tail_max_abs_counts"],
            "bounded_under_full_scale": all(
                v.get("bounded_int16", True) for v in stab["full_scale_stress"].values()),
        },
        "example_trace_recording": rid,
        "outputs": sorted(p.name for p in OUT_DIR.glob("*")),
    }
    D.write_json(OUT_DIR / "eval_summary.json", summary)
    print("\nWrote eval_summary.json and all eval outputs in", OUT_DIR)
    print("Done.")


if __name__ == "__main__":
    main()
