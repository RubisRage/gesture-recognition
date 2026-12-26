#!/usr/bin/env python3
"""FIR and IIR filter design and spectral justification (Phase 1, substep 1.3).

Designs the two causal preprocessing alternatives used for the 'fir' and
'iir' input conditions of the six-configuration comparison:

  FIR  low-pass, 55-tap Kaiser window (beta = 3.975, fc = 17.5 Hz), fs = 104 Hz,
       symmetric (linear phase), Q1.15 integer coefficients with exact unity
       DC gain.  Target Xilinx FIR Compiler v7.2 (substep 2.x / Phase 3).
  IIR  low-pass, 4th-order Butterworth (fc = 15 Hz), fs = 104 Hz, two biquads
       in direct-form-II transposed topology, Q2.14 integer coefficients,
       unity DC gain per section.

All design choices are made from the training and validation splits only
(john, blanka, chris); the test user (igor) is never read here.

Outputs
-------
  ml/coeffs/fir.json, ml/coeffs/fir.coe
  ml/coeffs/iir_sos.json
  ml/results/filters/spectrum_justification.json
  ml/results/filters/cutoff_candidates.csv
  ml/results/filters/design_candidates.csv
  ml/results/filters/design_summary.json
  ml/results/filters/filter_response.png
  ml/results/filters/spectrum_and_filters.png

Usage: .venv/bin/python ml/design_filters.py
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

COEFFS_DIR = D.ROOT / "ml" / "coeffs"
OUT_DIR = D.ROOT / "ml" / "results" / "filters"
FS = D.FS_HZ
NPER = 64                      # Welch segment: 64 samples = 0.615 s, df = 1.625 Hz
GESTURE_LABELS = [l for l in D.LABELS if l != "idle"]

# Design specification (justified in the spectrum section below)
FP_HZ = 15.0                   # passband edge (preserve gesture band, >= 99.9 % power)
FST_HZ = 20.0                  # stopband edge (gesture power negligible above)
PB_RIPPLE_DB = 0.1             # max passband ripple (FIR)
SB_ATTEN_DB = 45.0             # min stopband attenuation (FIR)
FIR_ATTEN_TARGET = 45.0
IIR_ORDER = 4
IIR_FC_HZ = 15.0

Q15 = 15                       # FIR coefficient fractional bits (Q1.15)
Q14 = 14                       # IIR coefficient/state fractional bits (Q2.14)


# --------------------------------------------------------------------------
# spectral analysis (train / val only)
# --------------------------------------------------------------------------
def welch_segments(segs, nper=NPER, fs=FS):
    """Duration-weighted mean PSD (per channel) over a list of (n, 6) segments."""
    acc = None
    total = 0
    for s in segs:
        if len(s) < nper:
            continue
        f, p = signal.welch(s, fs=fs, window="hann", nperseg=nper, noverlap=nper // 2,
                            detrend="constant", scaling="density", axis=0)
        acc = p * len(s) if acc is None else acc + p * len(s)
        total += len(s)
    return f, acc / total, total


def collect_split_spectra(split):
    """Welch PSDs (physical units^2/Hz) per label for one split, gestures trimmed."""
    splits = D.read_json(D.SPLITS_PATH)
    out = {}
    for label in D.LABELS:
        segs = []
        for rid in splits["recordings"][split][label]:
            counts = D.load_counts(D.recording_path(rid))
            if label == "idle":
                keep, _, _ = D.idle_is_valid(counts)
                if not keep:
                    continue
                segs.append(D.to_physical(counts))
            else:
                a, b = D.active_interval(counts)
                if a is None:
                    a, b = 0, len(counts)
                segs.append(D.to_physical(counts)[a:b])
        f, P, n = welch_segments(segs)
        out[label] = {"psd": P, "n_samples": n, "n_segments": len(segs)}
    return f, out


def band_fraction(psd, f, lo=None, hi=None):
    """Fraction of total PSD power in bins with lo <= f_bin <= hi."""
    sel = np.ones(len(f), dtype=bool)
    if lo is not None:
        sel &= f >= lo - 1e-9
    if hi is not None:
        sel &= f <= hi + 1e-9
    return psd[sel].sum(axis=0) / psd.sum(axis=0)


def spectrum_justification():
    """PSD statistics on train/val, cutoff candidate tables."""
    spec = {"fs_hz": FS, "method": {
        "estimator": "scipy.signal.welch, hann window, nperseg=64 (0.615 s), noverlap=32, "
                     "detrend=constant, density scaling, per-sample duration-weighted mean",
        "frequency_resolution_hz": FS / NPER,
        "units": "gyro dps^2/Hz, accel g^2/Hz (PSD averaged over the 3 axes of each group)",
        "gesture_segments": "active interval [active_start, active_end) of every kept gesture "
                            "recording (ml/data.py active_interval on raw counts)",
        "idle_segments": "whole kept idle recording (idle_is_valid rule of ml/data.py)",
        "splits_used": ["train", "val"],
    }, "splits": {}}
    rows_fp, rows_fst = [], []
    spectra_store = {}
    for split in ["train", "val"]:
        f, res = collect_split_spectra(split)
        df = f[1] - f[0]
        spectra_store[split] = (f, res)
        gest_P = np.mean([res[l]["psd"] for l in GESTURE_LABELS], axis=0)   # (nbins, 6)
        idle_P = res["idle"]["psd"]
        entry = {"labels": {}, "bands": {}}
        for lab in D.LABELS:
            P = res[lab]["psd"]
            entry["labels"][lab] = {
                "n_segments": res[lab]["n_segments"],
                "n_samples": int(res[lab]["n_samples"]),
                "psd_gyro_mean_axes": [float(v) for v in P[:, :3].mean(axis=1)],
                "psd_accel_mean_axes": [float(v) for v in P[:, 3:].mean(axis=1)],
            }
        entry["freqs_hz"] = [float(v) for v in f]
        for grp, sl in (("gyro", slice(0, 3)), ("accel", slice(3, 6))):
            g = gest_P[:, sl].mean(axis=1)
            n = idle_P[:, sl].mean(axis=1)
            cg = np.cumsum(g) / g.sum()
            cn = np.cumsum(n) / n.sum()
            b = {}
            for k in range(len(f)):
                b[f"{f[k]:.3f}"] = {
                    "gesture_cum_frac_below_incl": float(cg[k]),
                    "gesture_frac_above": float(1.0 - cg[k]),
                    "idle_cum_frac_below_incl": float(cn[k]),
                    "idle_frac_above": float(1.0 - cn[k]),
                    "snr_db": float(10 * np.log10(g[k] / n[k])),
                }
            entry["bands"][grp] = {
                "total_gesture_power": float(g.sum()),
                "total_idle_power": float(n.sum()),
                "mean_snr_db": float(10 * np.log10(g.sum() / n.sum())),
                "per_bin": b,
            }
        spec["splits"][split] = entry

        # passband edge candidates (grid bins: df = 1.625 Hz)
        for fp in [6.5, 9.75, 13.0, 14.625, 16.25, 19.5]:
            row = {"split": split, "fp_hz": fp}
            for grp, sl in (("gyro", slice(0, 3)), ("accel", slice(3, 6))):
                g = gest_P[:, sl].mean(axis=1)
                retained = band_fraction(g[:, None], f, None, fp)[0]
                row[f"gesture_power_retained_{grp}"] = float(retained)
                row[f"gesture_power_lost_{grp}"] = float(1.0 - retained)
            rows_fp.append(row)
        # stopband edge candidates
        for fst in [13.0, 16.25, 19.5, 22.75, 26.0, 32.5]:
            row = {"split": split, "fst_hz": fst}
            for grp, sl in (("gyro", slice(0, 3)), ("accel", slice(3, 6))):
                g = gest_P[:, sl].mean(axis=1)
                n = idle_P[:, sl].mean(axis=1)
                row[f"gesture_power_above_{grp}"] = float(band_fraction(g[:, None], f, fst, None)[0])
                row[f"idle_power_in_stopband_{grp}"] = float(band_fraction(n[:, None], f, fst, None)[0])
                row[f"idle_power_below_fst_{grp}"] = float(band_fraction(n[:, None], f, None, fst)[0])
                row[f"gesture_to_noise_power_ratio_above_{grp}"] = float(
                    band_fraction(g[:, None], f, fst, None)[0] / band_fraction(n[:, None], f, fst, None)[0])
            rows_fst.append(row)

    fp_df = pd.DataFrame(rows_fp)
    fst_df = pd.DataFrame(rows_fst)
    fp_df.to_csv(OUT_DIR / "cutoff_candidates.csv", index=False)
    spec["cutoff_candidates_passband"] = fp_df.to_dict(orient="records")
    spec["cutoff_candidates_stopband"] = fst_df.to_dict(orient="records")
    spec["choice"] = {
        "passband_edge_hz": FP_HZ,
        "stopband_edge_hz": FST_HZ,
        "rationale": [
            "Gesture PSD peaks near 1.6 Hz and drops steeply; on both splits the bins up to "
            "14.625 Hz hold >= 99.9 % of the gesture power (gyro and accel) and the bins up to "
            "13.0 Hz alone hold >= 99.57 % (train gyro 99.874 %, accel 99.888 %).",
            "The first bin at/above 19.5 Hz holds <= 0.07 % of the gesture power (train gyro "
            "0.024 %, accel 0.031 %) while still carrying idle noise, so everything at >= 20 Hz "
            "can be removed with negligible gesture loss.",
            "fp = 15 Hz gives ~2 Hz margin above 13 Hz (within-transition) and fp = 20 Hz leaves "
            "a 5 Hz transition band: wide enough for a 55-tap FIR to reach 45 dB stopband "
            "attenuation at 104 Hz, narrow enough to keep passband distortion small.",
            "Idle noise in [20, 52] Hz is attenuated by the filters; the in-band SNR "
            "gesture/idle is > 40 dB up to 26 Hz on both splits, so filtering gains most where "
            "the gesture information is weakest relative to the noise.",
        ],
    }
    D.write_json(OUT_DIR / "spectrum_justification.json", spec)
    return spec, spectra_store


# --------------------------------------------------------------------------
# FIR design
# --------------------------------------------------------------------------
def quantize_fir_q15(h, qbits=Q15):
    """Round float taps to Q1.(qbits) integers, then fix the centre tap so the
    integer sum equals 2**qbits exactly (exact unity DC gain in fixed point)."""
    h = np.asarray(h, dtype=np.float64)
    q = np.rint(h * (1 << qbits)).astype(np.int64)
    mid = len(q) // 2
    q[mid] += (1 << qbits) - int(q.sum())
    return q


def fir_response(h, fs=FS, n=65536):
    w, H = signal.freqz(np.asarray(h, dtype=np.float64), worN=n, fs=fs)
    return w, H


def fir_metrics(h, fp=FP_HZ, fst=FST_HZ, fs=FS):
    """Frequency-response metrics of a FIR filter (magnitude in dB, group delay samples)."""
    w, H = fir_response(h, fs)
    mag = np.abs(H)
    db = 20 * np.log10(np.maximum(mag, 1e-12))  # floor -240 dB
    pb = w <= fp + 1e-9
    sb = w >= fst - 1e-9
    ripple = float(db[pb].max() - db[pb].min())
    atten = float(-db[sb].max())
    gd = signal.group_delay((np.asarray(h, dtype=np.float64), [1.0]), w=w, fs=fs)[1]
    return {
        "pb_ripple_db": ripple,
        "pb_max_db": float(db[pb].max()),
        "pb_min_db": float(db[pb].min()),
        "sb_atten_db": atten,
        "sb_max_db": float(db[sb].max()),
        "dc_gain": float(mag[0]),
        "dc_gain_db": float(db[0]),
        "sum_h": float(np.sum(h)),
        "sum_abs_h": float(np.sum(np.abs(h))),
        "max_abs_h": float(np.max(np.abs(h))),
        "group_delay_at_dc_samples": float(gd[0]),
        "group_delay_min_samples": float(gd[(w >= 0) & (w <= fp)].min()),
        "group_delay_max_samples": float(gd[(w >= 0) & (w <= fp)].max()),
        "gain_db_at_hz": {str(x): float(db[np.argmin(np.abs(w - x))])
                          for x in (1.625, 6.5, 13.0, 15.0, 20.0, 26.0, 40.0, 52.0)},
    }


def design_fir():
    """Compare Kaiser-window and equiripple candidates, return the chosen design."""
    numtaps, beta = signal.kaiserord(SB_ATTEN_DB, (FST_HZ - FP_HZ) / (FS / 2))
    # kaiserord numtaps is odd for a symmetric filter; make sure
    if numtaps % 2 == 0:
        numtaps += 1
    fc = 0.5 * (FP_HZ + FST_HZ)
    h = signal.firwin(numtaps, fc, window=("kaiser", beta), fs=FS)
    h = 0.5 * (h + h[::-1])
    h /= h.sum()               # exact float unity DC
    cands = []
    # Kaiser candidates: (attenuation target, transition width)
    for att_t, width in [(40.0, 5.0), (45.0, 5.0), (50.0, 5.0), (45.0, 4.0), (45.0, 6.0)]:
        nt, bt = signal.kaiserord(att_t, width / (FS / 2))
        if nt % 2 == 0:
            nt += 1
        fcut = (FP_HZ + FST_HZ) / 2 if width == 5.0 else (FP_HZ + (FP_HZ + width)) / 2
        hh = signal.firwin(nt, fcut, window=("kaiser", bt), fs=FS)
        hh = 0.5 * (hh + hh[::-1])
        hh /= hh.sum()
        qq = quantize_fir_q15(hh)
        mf = fir_metrics(hh)
        mq = fir_metrics(qq / (1 << Q15))
        cands.append({
            "design": "kaiser", "num_taps": int(nt), "beta": float(bt), "cutoff_hz": float(fcut),
            "atten_target_db": att_t, "transition_hz": width,
            "float_pb_ripple_db": mf["pb_ripple_db"], "float_sb_atten_db": mf["sb_atten_db"],
            "float_dc_gain": mf["dc_gain"],
            "q15_pb_ripple_db": mq["pb_ripple_db"], "q15_sb_atten_db": mq["sb_atten_db"],
            "q15_dc_gain": mq["dc_gain"], "q15_max_abs_coeff_int": int(np.max(np.abs(qq))),
            "q15_sum_coeff_int": int(qq.sum()),
            "meets_spec": bool(mq["pb_ripple_db"] <= PB_RIPPLE_DB and mq["sb_atten_db"] >= SB_ATTEN_DB),
        })
    # Equiripple (Parks-McClellan) candidates
    for nt in (43, 47, 51, 55, 59):
        try:
            he = signal.remez(nt, [0.0, FP_HZ, FST_HZ, FS / 2], [1.0, 0.0], fs=FS)
        except Exception as exc:  # noqa: BLE001
            cands.append({"design": "remez", "num_taps": nt, "error": str(exc), "meets_spec": False})
            continue
        he_dc = he / he.sum()
        qe = quantize_fir_q15(he_dc)
        mf0 = fir_metrics(he)
        mfd = fir_metrics(he_dc)
        mq = fir_metrics(qe / (1 << Q15))
        cands.append({
            "design": "remez", "num_taps": nt, "beta": None, "cutoff_hz": None,
            "atten_target_db": SB_ATTEN_DB, "transition_hz": FST_HZ - FP_HZ,
            "float_raw_dc_gain": mf0["dc_gain"],
            "float_pb_ripple_db": mfd["pb_ripple_db"], "float_sb_atten_db": mfd["sb_atten_db"],
            "float_dc_gain": mfd["dc_gain"],
            "q15_pb_ripple_db": mq["pb_ripple_db"], "q15_sb_atten_db": mq["sb_atten_db"],
            "q15_dc_gain": mq["dc_gain"], "q15_max_abs_coeff_int": int(np.max(np.abs(qe))),
            "q15_sum_coeff_int": int(qe.sum()),
            "meets_spec": bool(mq["pb_ripple_db"] <= PB_RIPPLE_DB and mq["sb_atten_db"] >= SB_ATTEN_DB),
        })
    q = quantize_fir_q15(h)
    assert np.array_equal(q, q[::-1]), "Q1.15 taps must stay symmetric"
    assert int(q.sum()) == (1 << Q15), "Q1.15 taps must sum to exactly 2^15"
    assert np.max(np.abs(q)) <= 32767
    return h, q, float(beta), int(numtaps), float(fc), cands


# --------------------------------------------------------------------------
# IIR design
# --------------------------------------------------------------------------
def unity_dc_sos(sos):
    """Scale each section so its DC gain (b0+b1+b2)/(1+a1+a2) is exactly 1."""
    s = np.array(sos, dtype=np.float64, copy=True)
    for i in range(len(s)):
        g = s[i, :3].sum() / (1.0 + s[i, 4] + s[i, 5])
        s[i, :3] /= g
    return s


def quantize_sos_q14(sos, qbits=Q14):
    """Q2.(qbits) integers for every section, with exact unity DC per section:
    a0 = 2^q, b0 chosen so b0+b1+b2 = a0+a1+a2."""
    q = np.rint(np.asarray(sos, dtype=np.float64) * (1 << qbits)).astype(np.int64)
    q[:, 3] = 1 << qbits
    for i in range(len(q)):
        q[i, 0] = (1 << qbits) + q[i, 4] + q[i, 5] - q[i, 1] - q[i, 2]
    return q


def sos_poles(sos):
    _, p, _ = signal.sos2zpk(np.asarray(sos, dtype=np.float64))
    return p


def sos_gain_db(sos, freqs, fs=FS):
    w, H = signal.sosfreqz(np.asarray(sos, dtype=np.float64), worN=65536, fs=fs)
    db = 20 * np.log10(np.maximum(np.abs(H), 1e-12))  # floor -240 dB
    return {str(x): float(db[np.argmin(np.abs(w - x))]) for x in freqs}


def sos_group_delay(sos, freqs, fs=FS):
    b, a = signal.sos2tf(np.asarray(sos, dtype=np.float64))
    w = np.linspace(0, fs / 2, 5001)
    _, gd = signal.group_delay((b, a), w=w, fs=fs)
    return {str(x): float(gd[np.argmin(np.abs(w - x))]) for x in freqs}, w, gd


def design_iir():
    """Compare Butterworth orders / cutoffs, return the chosen SOS design."""
    freqs = [1.625, 6.5, 10.0, 13.0, 15.0, 20.0, 26.0, 40.0, 52.0]
    order_rows, cutoff_rows = [], []
    for N in (2, 3, 4, 6):
        sos = signal.butter(N, IIR_FC_HZ, btype="low", fs=FS, output="sos")
        su = unity_dc_sos(sos)
        q = quantize_sos_q14(su)
        g = sos_gain_db(su, freqs)
        gq = sos_gain_db(q / (1 << Q14), freqs)
        p = sos_poles(q / (1 << Q14))
        order_rows.append({
            "order": N, "sections": len(su), "fc_hz": IIR_FC_HZ,
            **{f"gain_db_{k}hz": g[k] for k in g},
            "max_abs_pole_float": float(np.max(np.abs(sos_poles(su)))),
            "max_abs_pole_q14": float(np.max(np.abs(p))),
            "max_abs_gain_diff_db_q14_vs_float_le40hz": float(max(abs(g[k] - gq[k]) for k in g if float(k) <= 40.0)),
            "nonlinear_multiplies_per_sample_per_channel": 5 * len(su),
        })
    sos4 = signal.butter(4, IIR_FC_HZ, btype="low", fs=FS, output="sos")
    for fc in (12.0, 15.0, 17.5, 20.0):
        sos = signal.butter(4, fc, btype="low", fs=FS, output="sos")
        su = unity_dc_sos(sos)
        g = sos_gain_db(su, freqs)
        cutoff_rows.append({"order": 4, "fc_hz": fc, **{f"gain_db_{k}hz": g[k] for k in g},
                            "max_abs_pole_float": float(np.max(np.abs(sos_poles(su))))})
    su = unity_dc_sos(sos4)
    q = quantize_sos_q14(su)
    assert np.max(np.abs(q)) <= 32767
    gd_f, w, gdf = sos_group_delay(su, [0.0, 1.625, 6.5, 10.0, 13.0, 15.0])
    gd_q, _, gdq = sos_group_delay(q / (1 << Q14), [0.0, 1.625, 6.5, 10.0, 13.0, 15.0])
    imp = np.zeros(400); imp[0] = 1.0
    yf = signal.sosfilt(su, imp); yq = signal.sosfilt(q / (1 << Q14), imp)
    step = np.ones(400)
    sf = signal.sosfilt(su, step); sq = signal.sosfilt(q / (1 << Q14), step)
    pf = sos_poles(su); pq = sos_poles(q / (1 << Q14))
    g = sos_gain_db(su, freqs); gq = sos_gain_db(q / (1 << Q14), freqs)
    row = next(r for r in order_rows if r["order"] == 4)
    info = {
        "design": "butterworth", "order": IIR_ORDER, "fc_hz": IIR_FC_HZ,
        "sections": len(su),
        "sos_float_unity_dc": su.tolist(),
        "sos_q14_int": q.tolist(),
        "q14_columns": ["b0", "b1", "b2", "a0", "a1", "a2"],
        "q14_fractional_bits": Q14,
        "q14_min_int": int(q.min()), "q14_max_int": int(q.max()),
        "poles_float": [[float(p.real), float(p.imag)] for p in pf],
        "poles_q14": [[float(p.real), float(p.imag)] for p in pq],
        "max_abs_pole_float": float(np.max(np.abs(pf))),
        "max_abs_pole_q14": float(np.max(np.abs(pq))),
        "stability_margin_1_minus_rmax": float(1.0 - np.max(np.abs(pq))),
        "dc_gain_float_per_section": [float(r[:3].sum() / (1 + r[4] + r[5])) for r in su],
        "dc_gain_q14_per_section": [float(r[:3].sum() / ((1 << Q14) + r[4] + r[5])) for r in q],
        "gain_db_float": g, "gain_db_q14": gq,
        "gain_diff_db_q14_vs_float": {k: float(gq[k] - g[k]) for k in g},
        "group_delay_samples_float": gd_f,
        "group_delay_samples_q14": gd_q,
        "impulse_peak_float": float(yf.max()), "impulse_peak_q14": float(yq.max()),
        "impulse_l1_float": float(np.abs(yf).sum()), "impulse_l1_q14": float(np.abs(yq).sum()),
        "impulse_last_gt_1e-3_float": int(np.where(np.abs(yf) > 1e-3)[0].max()),
        "impulse_last_gt_1e-3_q14": int(np.where(np.abs(yq) > 1e-3)[0].max()),
        "step_final_float": float(sf[-1]), "step_final_q14": float(sq[-1]),
        "max_abs_step_err_q14_after_25": float(np.max(np.abs(sq[25:] - 1.0))),
        "order_candidates": order_rows, "cutoff_candidates": cutoff_rows,
    }
    return info, su, q, w, gdf, gdq


# --------------------------------------------------------------------------
# output writers
# --------------------------------------------------------------------------
def write_coe(path, q):
    lines = ["radix=10;", "coefdata="]
    for i, v in enumerate(q):
        lines.append(f"{int(v)}" + ("," if i < len(q) - 1 else ";"))
    Path(path).write_text("\n".join(lines) + "\n")


def main():
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    COEFFS_DIR.mkdir(parents=True, exist_ok=True)

    # ---- 1. spectral justification ---------------------------------------
    spec, spectra_store = spectrum_justification()
    print("Spectral justification (train, gesture power retained / above):")
    for r in spec["cutoff_candidates_passband"]:
        if r["split"] == "train":
            print(f"  fp={r['fp_hz']:6.3f} Hz  gyro retained {r['gesture_power_retained_gyro']:.5f}  "
                  f"accel retained {r['gesture_power_retained_accel']:.5f}")
    for r in spec["cutoff_candidates_stopband"]:
        if r["split"] == "train":
            print(f"  fst={r['fst_hz']:6.3f} Hz  gyro above {r['gesture_power_above_gyro']:.6f}  "
                  f"accel above {r['gesture_power_above_accel']:.6f}  "
                  f"idle in stopband gyro {r['idle_power_in_stopband_gyro']:.4f}")

    # ---- 2. FIR design ---------------------------------------------------
    h, q, beta, numtaps, fc, fir_cands = design_fir()
    cand_df = pd.DataFrame(fir_cands)
    mf = fir_metrics(h)
    mq = fir_metrics(q / (1 << Q15))
    w, Hf = fir_response(h)
    gd_fir = signal.group_delay((h, [1.0]), w=w, fs=FS)[1]
    imp = np.zeros(55); imp[0] = 1.0
    stepf = np.cumsum(h)
    print(f"\nChosen FIR: Kaiser {numtaps} taps, beta={beta:.4f}, fc={fc} Hz")
    print(f"  float : pb ripple {mf['pb_ripple_db']:.4f} dB, sb atten {mf['sb_atten_db']:.2f} dB, "
          f"DC {mf['dc_gain']:.8f}, sum|h| {mf['sum_abs_h']:.4f}")
    print(f"  Q1.15 : pb ripple {mq['pb_ripple_db']:.4f} dB, sb atten {mq['sb_atten_db']:.2f} dB, "
          f"DC {mq['dc_gain']:.8f}, sum|c| {mq['sum_abs_h']:.6f}, max|c| {np.max(np.abs(q))}")
    print(cand_df[["design", "num_taps", "beta", "cutoff_hz", "float_pb_ripple_db",
                   "float_sb_atten_db", "q15_pb_ripple_db", "q15_sb_atten_db", "meets_spec"]]
          .to_string(index=False))

    fir_doc = {
        "condition": "fir",
        "fs_hz": FS,
        "design": {
            "type": "FIR low-pass, linear phase (symmetric, odd length)",
            "method": "Kaiser window via scipy.signal.firwin",
            "num_taps": numtaps,
            "beta": beta,
            "cutoff_hz": fc,
            "attenuation_target_db": FIR_ATTEN_TARGET,
            "transition_width_hz": FST_HZ - FP_HZ,
            "passband_edge_hz": FP_HZ,
            "stopband_edge_hz": FST_HZ,
            "symmetry": "c[k] == c[N-1-k]; 28 unique coefficients",
            "group_delay_samples": (numtaps - 1) / 2,
            "group_delay_s": (numtaps - 1) / 2 / FS,
            "dc_normalization_float": "h /= sum(h)",
            "dc_normalization_quantized": "centre tap adjusted so sum(c_int) == 32768 exactly",
        },
        "coefficients_float": [float(v) for v in h],
        "coefficients_q15": [int(v) for v in q],
        "format": {
            "coeff_width": 16, "coeff_fractional_bits": Q15, "coeff_type": "signed Q1.15 integer",
            "data_width": 16, "data_fractional_bits": 0, "data_type": "signed int16 raw counts",
            "output_width": 16, "output_fractional_bits": 0,
            "output_note": "int16 sample format of the filtered ring buffers and of the Python "
                           "fixed-point model (ml/filters.py::fir_fixed). The FIR Compiler IP "
                           "output is 17-bit (see fir_compiler_ip) and is saturated to int16 "
                           "by the filter_writer stage.",
            "accumulator": "exact sum(x*c); worst case |acc| <= sum|c| * 32768 = "
                           f"{int(np.sum(np.abs(q)))} * 32768 = {int(np.sum(np.abs(q))) * 32768} "
                           f"(< 2^31 = {1 << 31}), fits signed 32-bit",
            "accumulator_worst_case_abs": int(np.sum(np.abs(q))) * 32768,
            "rounding": "convergent (round half to even) after >> 15",
            "saturation": "clamp to [-32768, 32767] int16",
        },
        "fir_compiler_ip": {
            "tool_version": "Vivado FIR Compiler v7.2 (2026.1)",
            "Filter_Type": "Single_Rate",
            "Rate_Change": "Integer_Rate",
            "Coefficient_Source": "COE_File -> ml/coeffs/fir.coe",
            "Coefficient_Sign": "Signed",
            "Coefficient_Structure": "Symmetric",
            "Coefficient_Sets": 1,
            "Quantization": "Quantize_Only",
            "Coefficient_Width": 16,
            "Coefficient_Fractional_Bits": Q15,
            "Data_Width": 16,
            "Data_Fractional_Bits": 0,
            "Output_Rounding_Mode": "Convergent_Rounding_to_Even",
            "Output_Width": 17,
            "IP_Output_Width_Bits": 17,
            "IP_Output_Fractional_Bits": 0,
            "IP_Accumulator_Width_Bits": 32,
            "Number_Channels": 6,
            "Channel_Sequence": "Basic",
            "Clock_Frequency": 100,
            "output_width_note": (
                "With Quantize_Only Q1.15 coefficients the FIR Compiler full-precision width is "
                "32 bits: 15 fractional + 17 integer (1 growth bit because sum|c| = 1.7566 > 1) "
                "and the IP shifts right by (32 - Output_Width). Output_Width=17 therefore "
                "gives round_half_even(acc >> 15), i.e. the filter output in integer counts "
                "(17-bit signed, peak |y| <= 57558 fits). Output_Width=16 would shift by 16 and "
                "halve the scale (round(acc >> 16) = round(y/2)); this was observed in the "
                "Vivado 2026.1 bit-accurate C model (ml/check_fir_cmodel.py). The 17-bit IP "
                "output is saturated to int16 by filter_writer (2 comparators), matching "
                "ml/filters.py::fir_fixed."),
            "note": "single clock, BRAM-less small filter; properties to be set in create_ip "
                    "(Phase 2/3) and verified bit-exact against ml/filters.py + the bit-accurate "
                    "C model check ml/check_fir_cmodel.py",
        },
        "metrics_float": mf,
        "metrics_q15": mq,
        "quantization": {
            "max_abs_coeff_error_lsb": float(np.max(np.abs(q / (1 << Q15) - h)) * (1 << Q15)),
            "sum_abs_coeff_q15": float(np.sum(np.abs(q)) / (1 << Q15)),
            "sum_coeff_q15": int(q.sum()),
        },
    }
    D.write_json(COEFFS_DIR / "fir.json", fir_doc)
    write_coe(COEFFS_DIR / "fir.coe", q)

    # ---- 3. IIR design ---------------------------------------------------
    iir, su, qi, w_gd, gdf_i, gdq_i = design_iir()
    print(f"\nChosen IIR: Butterworth order {IIR_ORDER}, fc={IIR_FC_HZ} Hz, {len(su)} biquads")
    print("  float SOS:\n", np.array2string(su, precision=8, suppress_small=True))
    print("  Q2.14 int:\n", qi)
    print("  gain dB float:", {k: round(v, 3) for k, v in iir["gain_db_float"].items()})
    print("  gain dB Q2.14:", {k: round(v, 3) for k, v in iir["gain_db_q14"].items()})
    print(f"  max|pole| float {iir['max_abs_pole_float']:.6f}  Q2.14 {iir['max_abs_pole_q14']:.6f}  "
          f"margin {iir['stability_margin_1_minus_rmax']:.4f}")
    print("  group delay float [samples]:", {k: round(v, 3) for k, v in iir["group_delay_samples_float"].items()})
    print("  group delay Q2.14 [samples]:", {k: round(v, 3) for k, v in iir["group_delay_samples_q14"].items()})
    print(pd.DataFrame(iir["order_candidates"])[["order", "sections", "gain_db_1.625hz", "gain_db_6.5hz",
          "gain_db_13.0hz", "gain_db_20.0hz", "gain_db_26.0hz", "gain_db_40.0hz", "max_abs_pole_q14"]].to_string(index=False))
    print(pd.DataFrame(iir["cutoff_candidates"])[["fc_hz", "gain_db_6.5hz", "gain_db_13.0hz",
          "gain_db_20.0hz", "gain_db_26.0hz", "gain_db_40.0hz"]].to_string(index=False))

    iir_doc = {
        "condition": "iir",
        "fs_hz": FS,
        "design": {
            "type": "IIR low-pass, 4th-order Butterworth, cascade of 2 second-order sections",
            "method": "scipy.signal.butter(4, 15.0, btype='low', fs=104, output='sos'), "
                      "each section rescaled to unity DC gain",
            "order": IIR_ORDER,
            "cutoff_hz": IIR_FC_HZ,
            "cutoff_note": "-3.01 dB point; maximally flat passband, monotonic roll-off",
            "topology": "two biquads, direct form II transposed (per channel)",
            "sections_float_unity_dc": su.tolist(),
            "sections_q14_int": qi.tolist(),
            "q14_columns": ["b0", "b1", "b2", "a0", "a1", "a2"],
            "group_delay_samples_float": iir["group_delay_samples_float"],
            "max_abs_pole_float": iir["max_abs_pole_float"],
            "max_abs_pole_q14": iir["max_abs_pole_q14"],
            "stability_margin_1_minus_rmax": iir["stability_margin_1_minus_rmax"],
        },
        "format": {
            "coeff_fractional_bits": Q14,
            "coeff_width": 16, "coeff_range_int": [int(qi.min()), int(qi.max())],
            "a0_representation": "16384 (1.0), not stored in hardware",
            "input_width": 16, "input_fractional_bits": 0,
            "output_width": 16, "output_fractional_bits": 0,
            "state_fractional_bits": Q14,
            "state_registers_per_biquad_per_channel": 2,
            "state_width_min_signed_bits": 32,
            "state_worst_case_abs_sec0": int((abs(qi[0,1]) + abs(qi[0,4])) * 32768
                                             + (abs(qi[0,2]) + abs(qi[0,5])) * 32768),
            "state_worst_case_abs_sec1": int((abs(qi[1,1]) + abs(qi[1,4])) * 32768
                                             + (abs(qi[1,2]) + abs(qi[1,5])) * 32768),
            "accumulator_worst_case_abs_sec0": int(abs(qi[0,0]) * 32768
                                                   + (abs(qi[0,1]) + abs(qi[0,4])) * 32768
                                                   + (abs(qi[0,2]) + abs(qi[0,5])) * 32768),
            "accumulator_worst_case_abs_sec1": int(abs(qi[1,0]) * 32768
                                                   + (abs(qi[1,1]) + abs(qi[1,4])) * 32768
                                                   + (abs(qi[1,2]) + abs(qi[1,5])) * 32768),
            "accumulator_width_min_signed_bits": 32,
            "rounding": "convergent (round half to even) after >> 14 on each biquad output",
            "saturation": "clamp each biquad output to [-32768, 32767] int16",
            "arithmetic_per_sample_per_channel_per_biquad": {
                "multiplies": 5, "adds": 4, "rounding_shift": 1},
        },
        "metrics": iir,
        "quantization": {
            "max_abs_coeff_error_lsb": float(np.max(np.abs(qi[:, [0, 1, 2, 4, 5]] / (1 << Q14)
                                                          - su[:, [0, 1, 2, 4, 5]])) * (1 << Q14)),
            "dc_gain_q14_per_section": iir["dc_gain_q14_per_section"],
            "max_abs_gain_diff_db_le_40hz": float(max(abs(v) for k, v in iir["gain_diff_db_q14_vs_float"].items()
                                                      if float(k) <= 40.0)),
        },
    }
    D.write_json(COEFFS_DIR / "iir_sos.json", iir_doc)

    # ---- 4. summary + candidates table ----------------------------------
    cand_df.to_csv(OUT_DIR / "design_candidates.csv", index=False)
    summary = {
        "fs_hz": FS,
        "spec": {"passband_edge_hz": FP_HZ, "stopband_edge_hz": FST_HZ,
                 "passband_ripple_max_db": PB_RIPPLE_DB, "stopband_atten_min_db": SB_ATTEN_DB,
                 "stopband_band_for_attenuation_measurement_hz": [FST_HZ, FS / 2]},
        "fir_chosen": {
            "num_taps": numtaps, "beta": beta, "cutoff_hz": fc,
            "float": {k: mf[k] for k in ("pb_ripple_db", "sb_atten_db", "dc_gain", "sum_abs_h", "max_abs_h",
                                         "group_delay_at_dc_samples")},
            "q15": {k: mq[k] for k in ("pb_ripple_db", "sb_atten_db", "dc_gain", "sum_abs_h", "max_abs_h",
                                       "group_delay_at_dc_samples")},
            "gain_db_at_hz_q15": mq["gain_db_at_hz"],
            "meets_spec": bool(mq["pb_ripple_db"] <= PB_RIPPLE_DB and mq["sb_atten_db"] >= SB_ATTEN_DB),
        },
        "iir_chosen": {
            "order": IIR_ORDER, "cutoff_hz": IIR_FC_HZ, "sections": len(su),
            "gain_db_float": iir["gain_db_float"], "gain_db_q14": iir["gain_db_q14"],
            "group_delay_samples_q14": iir["group_delay_samples_q14"],
            "max_abs_pole_q14": iir["max_abs_pole_q14"],
            "stability_margin_1_minus_rmax": iir["stability_margin_1_minus_rmax"],
        },
        "files": {
            "fir_json": "ml/coeffs/fir.json", "fir_coe": "ml/coeffs/fir.coe",
            "iir_json": "ml/coeffs/iir_sos.json",
            "code": "ml/design_filters.py", "runtime_model": "ml/filters.py",
        },
    }
    D.write_json(OUT_DIR / "design_summary.json", summary)

    # ---- 5. figures ------------------------------------------------------
    def resp_curve(kind, n=65536):
        if kind == "fir_float":
            ww, H = signal.freqz(h, worN=n, fs=FS)
            _, gd = signal.group_delay((h, [1.0]), w=ww, fs=FS)
        elif kind == "fir_q15":
            ww, H = signal.freqz(q / (1 << Q15), worN=n, fs=FS)
            _, gd = signal.group_delay((q / (1 << Q15), [1.0]), w=ww, fs=FS)
        elif kind == "iir_float":
            ww, H = signal.sosfreqz(su, worN=n, fs=FS)
            b, a = signal.sos2tf(su)
            _, gd = signal.group_delay((b, a), w=ww, fs=FS)
        else:
            s = qi / (1 << Q14)
            ww, H = signal.sosfreqz(s, worN=n, fs=FS)
            b, a = signal.sos2tf(s)
            _, gd = signal.group_delay((b, a), w=ww, fs=FS)
        return ww, 20 * np.log10(np.maximum(np.abs(H), 1e-12)), gd

    ww, fir_db, fir_gd = resp_curve("fir_q15")
    _, fir_db_f, _ = resp_curve("fir_float")
    _, iir_db, iir_gd = resp_curve("iir_q14")
    _, iir_db_f, _ = resp_curve("iir_float")

    fig, axes = plt.subplots(1, 3, figsize=(15, 4.2))
    ax = axes[0]
    ax.plot(ww, fir_db, label="FIR 55-tap Kaiser (Q1.15)", color="tab:blue")
    ax.plot(ww, fir_db_f, "--", label="FIR float", color="tab:blue", alpha=0.5, lw=1)
    ax.plot(ww, iir_db, label="IIR 4th-order Butterworth (Q2.14)", color="tab:orange")
    ax.plot(ww, iir_db_f, "--", label="IIR float", color="tab:orange", alpha=0.5, lw=1)
    ax.axvspan(0, FP_HZ, color="tab:green", alpha=0.07)
    ax.axvspan(FST_HZ, FS / 2, color="tab:red", alpha=0.07)
    ax.axhline(-SB_ATTEN_DB, color="tab:red", ls=":", lw=1)
    ax.axhline(-3.01, color="grey", ls=":", lw=1)
    ax.set_xlim(0, FS / 2); ax.set_ylim(-100, 5)
    ax.set_xlabel("frequency [Hz]"); ax.set_ylabel("magnitude [dB]")
    ax.set_title("Magnitude response"); ax.grid(alpha=0.3); ax.legend(fontsize=7)

    ax = axes[1]
    sel = ww <= 20.0
    ax.plot(ww[sel], fir_db[sel], label="FIR Q1.15", color="tab:blue")
    ax.plot(ww[sel], fir_db_f[sel], "--", color="tab:blue", alpha=0.5, lw=1, label="FIR float")
    ax.plot(ww[sel], iir_db[sel], label="IIR Q2.14", color="tab:orange")
    ax.plot(ww[sel], iir_db_f[sel], "--", color="tab:orange", alpha=0.5, lw=1, label="IIR float")
    ax.axvline(FP_HZ, color="tab:green", ls=":"); ax.axvline(FST_HZ, color="tab:red", ls=":")
    ax.set_xlim(0, 20); ax.set_ylim(-30, 1)
    ax.set_xlabel("frequency [Hz]"); ax.set_ylabel("magnitude [dB]")
    ax.set_title("Passband / transition zoom"); ax.grid(alpha=0.3); ax.legend(fontsize=7)

    ax = axes[2]
    sel = ww <= 17.0
    ax.plot(ww[sel], fir_gd[sel], label="FIR Q1.15 (27 samples)", color="tab:blue")
    ax.plot(ww[sel], iir_gd[sel], label="IIR Q2.14", color="tab:orange")
    ax.set_xlim(0, 17); ax.set_ylim(0, 30)
    ax.set_xlabel("frequency [Hz]"); ax.set_ylabel("group delay [samples]")
    ax.set_title("Group delay (104 Hz: 1 sample = 9.62 ms)"); ax.grid(alpha=0.3); ax.legend(fontsize=8)
    fig.suptitle("Designed filters: frequency response, passband and group delay (fs = 104 Hz)")
    fig.tight_layout()
    fig.savefig(OUT_DIR / "filter_response.png", dpi=130)
    plt.close(fig)

    # spectrum + filters overlay (train and val in the same figure, gyro/accel)
    fig, axes = plt.subplots(2, 2, figsize=(13, 7.5), sharex=True)
    for r_i, split in enumerate(["train", "val"]):
        f, res = spectra_store[split]
        gest_P = np.mean([res[l]["psd"] for l in GESTURE_LABELS], axis=0)
        idle_P = res["idle"]["psd"]
        for c_i, (grp, sl) in enumerate((("gyro", slice(0, 3)), ("accel", slice(3, 6)))):
            ax = axes[r_i, c_i]
            g = gest_P[:, sl].mean(axis=1)
            n = idle_P[:, sl].mean(axis=1)
            ax.semilogy(f, g, "o-", ms=3, label=f"gesture PSD ({split})", color="tab:blue")
            ax.semilogy(f, n, "s-", ms=3, label=f"idle PSD ({split})", color="tab:red")
            # filtered PSDs predicted by |H|^2
            _, Hfir = signal.freqz(q / (1 << Q15), worN=f, fs=FS)
            _, Hiir = signal.sosfreqz(qi / (1 << Q14), worN=f, fs=FS)
            ax.semilogy(f, g * np.abs(Hfir) ** 2, "o--", ms=2.5, lw=1, color="tab:cyan", label="gesture x |FIR|^2")
            ax.semilogy(f, g * np.abs(Hiir) ** 2, "d--", ms=2.5, lw=1, color="tab:orange", label="gesture x |IIR|^2")
            ax.axvline(FP_HZ, color="tab:green", ls=":"); ax.axvline(FST_HZ, color="tab:red", ls=":")
            ax.axvspan(FST_HZ, FS / 2, color="tab:red", alpha=0.05)
            ax.set_title(f"{split}: {grp} mean-axis PSD (units^2/Hz), Welch nperseg=64")
            ax.set_xlabel("frequency [Hz]"); ax.set_ylabel(f"{grp} PSD")
            ax.grid(alpha=0.3, which="both"); ax.legend(fontsize=7, loc="lower left")
    fig.suptitle("Gesture vs idle spectra and the designed filters (train/val only); "
                 "green = passband edge 15 Hz, red = stopband edge 20 Hz")
    fig.tight_layout()
    fig.savefig(OUT_DIR / "spectrum_and_filters.png", dpi=130)
    plt.close(fig)

    print("\nWrote ml/coeffs/fir.json, ml/coeffs/fir.coe, ml/coeffs/iir_sos.json")
    print("Wrote", OUT_DIR / "spectrum_justification.json", ",", OUT_DIR / "design_summary.json")
    print("Wrote", OUT_DIR / "filter_response.png", ",", OUT_DIR / "spectrum_and_filters.png")


if __name__ == "__main__":
    main()
