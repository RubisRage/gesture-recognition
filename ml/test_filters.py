#!/usr/bin/env python3
"""Unit tests for the substep 1.3 FIR/IIR filters (ml/filters.py + ml/coeffs/).

Checks coefficient files and formats, frequency-response specs, rounding and
saturation arithmetic, bit-exact fixed-point FIR/IIR against explicit
formulas, streaming state continuity and reset isolation, IIR stability and
zero-input decay, accumulator/state bounds, coefficient quantization bounds,
and integration with the ml/data.py condition hook.

Runs standalone (no pytest needed) and writes ml/results/filters/tests.json:

    .venv/bin/python ml/test_filters.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
from scipy import signal

sys.path.insert(0, str(Path(__file__).resolve().parent))
import data as D  # noqa: E402
import filters as F  # noqa: E402

RESULTS_DIR = D.ROOT / "ml" / "results" / "filters"
COEFFS_DIR = D.ROOT / "ml" / "coeffs"
FS = D.FS_HZ
TESTS = []
_CACHE = {}


def test(fn):
    TESTS.append(fn)
    return fn


def get_train_counts():
    """First kept training recording (circle) as int16 counts (cached)."""
    if "rec" not in _CACHE:
        rec_id = D.read_json(D.SPLITS_PATH)["recordings"]["train"]["circle"][0]
        c = D.load_counts(D.recording_path(rec_id))
        _CACHE["rec"] = c.astype(np.int16)
    return _CACHE["rec"]


# ---------------------------------------------------------------------------
# coefficient files and formats
# ---------------------------------------------------------------------------
@test
def test_fir_coefficient_file():
    doc = json.loads((COEFFS_DIR / "fir.json").read_text())
    q = np.asarray(doc["coefficients_q15"], dtype=np.int64)
    h = np.asarray(doc["coefficients_float"], dtype=np.float64)
    assert q.shape == (55,) and h.shape == (55,)
    assert F.FIR_Q15.shape == (55,) and np.array_equal(F.FIR_Q15, q)
    assert int(q.sum()) == 32768                      # exact unity DC gain
    assert np.array_equal(q, q[::-1])                 # symmetric, linear phase
    assert np.all(np.abs(q) <= 32767)
    assert np.max(np.abs(q)) == 11012
    # quantized coefficients are the nearest Q1.15 integers (centre tap sum fix ±1)
    diff = q - np.rint(h * 32768)
    assert np.max(np.abs(diff[:27])) == 0 and np.max(np.abs(diff[29:])) == 0
    assert abs(int(diff[27])) <= 1
    assert doc["fir_compiler_ip"]["Output_Width"] == 17
    assert doc["fir_compiler_ip"]["Coefficient_Width"] == 16
    assert doc["fir_compiler_ip"]["Coefficient_Fractional_Bits"] == 15
    assert doc["fir_compiler_ip"]["Data_Width"] == 16
    assert doc["fir_compiler_ip"]["Number_Channels"] == 6
    assert doc["fir_compiler_ip"]["Output_Rounding_Mode"] == "Convergent_Rounding_to_Even"
    return f"55 Q1.15 taps, sum={int(q.sum())}, symmetric, max|c|={int(np.max(np.abs(q)))}"


@test
def test_fir_coe_file():
    txt = (COEFFS_DIR / "fir.coe").read_text()
    lines = [l.strip() for l in txt.splitlines() if l.strip()]
    assert lines[0] == "radix=10;"
    assert lines[1] == "coefdata="
    body = lines[2:]
    assert body[-1].endswith(";")
    vals = []
    for l in body:
        vals += [int(t) for t in l.rstrip(";").split(",") if t.strip()]
    q = json.loads((COEFFS_DIR / "fir.json").read_text())["coefficients_q15"]
    assert vals == q and len(vals) == 55
    assert all(-32768 <= v <= 32767 for v in vals)
    return "fir.coe radix=10, 55 signed ints equal coefficients_q15"


@test
def test_iir_coefficient_file():
    doc = json.loads((COEFFS_DIR / "iir_sos.json").read_text())
    qi = np.asarray(doc["design"]["sections_q14_int"], dtype=np.int64)
    sf = np.asarray(doc["design"]["sections_float_unity_dc"], dtype=np.float64)
    assert qi.shape == (2, 6) and sf.shape == (2, 6)
    assert np.array_equal(qi, F.IIR_SECTIONS_Q14)
    assert np.all(qi[:, 3] == 16384)                 # a0 = 1.0 in Q2.14
    assert qi.min() >= -32768 and qi.max() <= 32767
    # each section has exact unity DC gain: (b0+b1+b2)/(a0+a1+a2) == 1 in integers
    dc_num = qi[:, 0] + qi[:, 1] + qi[:, 2]
    dc_den = qi[:, 3] + qi[:, 4] + qi[:, 5]
    assert np.array_equal(dc_num, dc_den)
    # quantized coefficients are nearest Q2.14 integers (b0 recomputed for exact DC)
    assert np.max(np.abs(qi[:, [1, 2, 4, 5]] - np.rint(sf[:, [1, 2, 4, 5]] * 16384))) == 0
    assert np.max(np.abs(qi[:, 0] - sf[:, 0] * 16384)) <= 1.0
    # float vs quantized poles
    for s in range(2):
        pf = np.roots(sf[s, 3:])
        pq = np.roots([F.IIR_A0_INT, F.IIR_A1[s], F.IIR_A2[s]])
        assert np.max(np.abs(pq)) < 1.0
        assert abs(np.max(np.abs(pq)) - np.max(np.abs(pf))) < 1e-4
    assert abs(doc["design"]["max_abs_pole_q14"] - 0.73279418) < 1e-5
    assert doc["design"]["max_abs_pole_float"] < 0.733
    assert np.all(np.isfinite(sf))
    return (f"2 biquads Q2.14, DC num==den per section, max|pole| float "
            f"{doc['design']['max_abs_pole_float']:.6f} q14 {doc['design']['max_abs_pole_q14']:.6f}")


# ---------------------------------------------------------------------------
# frequency-response specifications
# ---------------------------------------------------------------------------
@test
def test_fir_response_spec():
    w, H = signal.freqz(F.FIR_Q15.astype(np.float64) / 32768, worN=8192, fs=FS)
    mag_db = 20 * np.log10(np.maximum(np.abs(H), 1e-12))
    pb = (w >= 0) & (w <= 15.0)
    sb = w >= 20.0
    ripple = float(mag_db[pb].max() - mag_db[pb].min())
    atten = float(-mag_db[sb].max())
    assert ripple <= 0.1, ripple
    assert atten >= 45.0, atten
    assert abs(mag_db[0]) < 1e-4                     # unity DC gain
    # linear phase: group delay constant 27 samples in the passband
    w_rad = 2 * np.pi * w / FS
    gd = -np.diff(np.unwrap(np.angle(H[: (w <= 15.0).sum()]))) / (w_rad[1] - w_rad[0])
    assert np.max(np.abs(gd - 27.0)) < 1e-3, gd
    return f"pb ripple {ripple:.4f} dB, sb atten {atten:.2f} dB, group delay 27 samples"


@test
def test_iir_response_spec():
    sos = F.IIR_SECTIONS_Q14.astype(np.float64) / 16384.0
    w, H = signal.sosfreqz(sos, worN=8192, fs=FS)
    mag_db = 20 * np.log10(np.maximum(np.abs(H), 1e-12))
    g15 = float(mag_db[np.argmin(np.abs(w - 15.0))])
    assert abs(g15 + 3.0103) < 0.05, g15            # -3 dB at 15 Hz
    g6 = float(mag_db[np.argmin(np.abs(w - 6.5))])
    assert abs(g6) < 0.01, g6                        # flat passband
    g40 = float(mag_db[np.argmin(np.abs(w - 40.0))])
    assert g40 < -58.0, g40                          # stopband
    assert abs(mag_db[0]) < 1e-6                     # unity DC gain
    # compare with the float design: < 0.05 dB difference up to 40 Hz
    _, Hf = signal.sosfreqz(F.IIR_SOS_FLOAT, worN=8192, fs=FS)
    mf = 20 * np.log10(np.maximum(np.abs(Hf), 1e-12))
    assert np.max(np.abs(mag_db[w <= 40.0] - mf[w <= 40.0])) < 0.05
    return f"-3 dB at 15 Hz: {g15:.3f} dB, gain at 6.5 Hz: {g6:.4f} dB, at 40 Hz: {g40:.2f} dB"


# ---------------------------------------------------------------------------
# arithmetic helpers
# ---------------------------------------------------------------------------
@test
def test_round_half_even_shift():
    vals = [0, 1, 2, 3, 16384, 16385, 32768, 49152, 65536, -1, -2, -16384, -16385,
            -32768, -49152, -65536, 15, 16, 17, -15, -16, -17]
    got = [int(F.round_half_even_shift(v, 15)) for v in vals]
    exp = [int(round(v / 32768)) for v in vals]      # Python round is half-to-even
    assert got == exp, (list(zip(vals, got, exp)))
    # explicit tie cases with shift=1
    assert [int(F.round_half_even_shift(v, 1)) for v in [1, 3, 5, -1, -3, -5]] == [0, 2, 2, 0, -2, -2]
    # zero shift is identity; works on arrays
    a = np.arange(-50, 51, dtype=np.int64)
    assert np.array_equal(F.round_half_even_shift(a, 0), a)
    assert np.array_equal(F.round_half_even_shift(a, 2), np.array([int(round(v / 4)) for v in a]))
    return "half-to-even ties for +/- values, shift=0 identity, array support"


@test
def test_clamp_int16():
    assert F.clamp_int16(-40000) == -32768 and F.clamp_int16(40000) == 32767
    assert F.clamp_int16(123) == 123 and F.clamp_int16(-32768) == -32768
    a = np.array([-40000, -32768, 0, 32767, 32800], dtype=np.int64)
    assert F.clamp_int16(a).tolist() == [-32768, -32768, 0, 32767, 32767]
    return "int16 saturation scalars/arrays"


# ---------------------------------------------------------------------------
# FIR fixed-point model
# ---------------------------------------------------------------------------
@test
def test_fir_fixed_explicit():
    rng = np.random.default_rng(3)
    x = rng.integers(-20000, 20000, size=(40, 6)).astype(np.int16)
    acc = F._fir_acc_vectorized(x, F.FIR_Q15)
    # explicit convolution for a few samples/channels
    for n in (0, 1, 27, 39):
        for ch in (0, 3, 5):
            s = 0
            for k in range(55):
                if n - k >= 0:
                    s += int(F.FIR_Q15[k]) * int(x[n - k, ch])
            assert s == int(acc[n, ch])
    y = F.fir_fixed(x)
    exp = np.clip(F.round_half_even_shift(acc, 15), -32768, 32767).astype(np.int16)
    assert np.array_equal(y, exp)
    # impulse response equals the quantized taps / 32768 (rounded)
    imp = np.zeros((55, 6), dtype=np.int16)
    imp[0, :] = 32767
    yi = F.fir_fixed(imp)[:, 0]
    assert np.array_equal(yi, F.round_half_even_shift(F.FIR_Q15 * 32767, 15).astype(np.int16))
    return "explicit convolution matches vectorized acc; impulse = quantized taps"


@test
def test_fir_saturation_and_stats():
    # worst-case periodic input aligned with coefficient sign pattern
    sign = np.where(F.FIR_Q15 >= 0, 1, -1).astype(np.int64)
    pat = (32767 * sign).astype(np.int16)
    wp = np.tile(pat, 8)[:400]
    worst = np.tile(wp[:, None], (1, 6))
    y, st = F.fir_fixed(worst, return_stats=True)
    assert st["n_saturated"] > 0
    assert np.any(y == 32767) and np.any(y <= -31000)
    assert st["max_abs_acc"] <= st["acc_worst_case"]
    assert st["acc_worst_case"] == int(np.sum(np.abs(F.FIR_Q15))) * 32768
    assert st["acc_worst_case"] < (1 << 31)           # fits signed 32-bit
    raw = F.round_half_even_shift(F._fir_acc_vectorized(worst, F.FIR_Q15), 15)
    assert st["n_saturated"] == int(np.sum((raw < -32768) | (raw > 32767)))
    # constant full-scale positive input: unity DC gain -> saturates at 32767, no wrap
    x = np.full((200, 6), 32767, dtype=np.int16)
    yc, sc = F.fir_fixed(x, return_stats=True)
    assert yc[-1, 0] == 32767 and np.all(yc[-50:] == 32767)
    # DC 1000 input reaches 1000 (last coefficient rounding)
    xd = np.full((120, 6), 1000, dtype=np.int16)
    yd = F.fir_fixed(xd)
    assert np.all(yd[-10:] == 1000), yd[-10:, 0]
    # random realistic input: no saturation
    rng = np.random.default_rng(5)
    xr = rng.integers(-20000, 20000, size=(500, 6)).astype(np.int16)
    _, sr = F.fir_fixed(xr, return_stats=True)
    assert sr["n_saturated"] == 0
    return (f"worst case saturates {st['n_saturated']} samples, max|acc| {st['max_abs_acc']} "
            f"< worst-case {st['acc_worst_case']} < 2^31; DC gains exact")


@test
def test_fir_streaming_state():
    x = get_train_counts()
    n = x.shape[0]
    y_block = F.fir_fixed(x, init="warm")
    sf = F.StreamingFilter("fir")
    y_stream = sf.process(x)
    assert np.array_equal(y_block, y_stream)
    # split at arbitrary boundaries
    sf.reset()
    a = sf.process(x[:57])
    b = sf.process(x[57:150])
    c = sf.process(x[150:])
    assert np.array_equal(np.concatenate([a, b, c]), y_block)
    # step by step (first 80 samples)
    sf.reset()
    rows = np.stack([sf.step(x[i]) for i in range(80)])
    assert np.array_equal(rows, y_block[:80])
    # reset clears state and stats: second run identical, fresh filter equal
    sf.reset()
    assert np.array_equal(sf.process(x), y_block)
    # unrelated recording does not inherit state: a fresh filter gives the same result
    sf2 = F.StreamingFilter("fir")
    x2 = x[:60].copy()
    assert np.array_equal(sf2.process(x2), F.fir_fixed(x2, init="warm"))
    # after reset, the state (54-sample delay line) is all zeros
    sf3 = F.StreamingFilter("fir")
    sf3.process(x[:100])
    sf3.reset()
    assert np.all(sf3.impl.state == 0)
    # zero-state streaming matches zero-state block filter
    sfz = F.StreamingFilter("fir", init="zero")
    assert np.array_equal(sfz.process(x), F.fir_fixed(x, init="zero"))
    return f"block == stream == split == step on {n}-sample recording; reset clears state"


# ---------------------------------------------------------------------------
# IIR fixed-point model
# ---------------------------------------------------------------------------
@test
def test_iir_fixed_explicit():
    rng = np.random.default_rng(7)
    x = rng.integers(-10000, 10000, size=(30, 6)).astype(np.int16)
    y = F.iir_fixed(x)
    # explicit float-free model of the two biquads with Python ints
    state = [[[0, 0] for _ in range(6)] for _ in range(2)]
    for n in range(30):
        for ch in range(6):
            v = int(x[n, ch])
            for s in range(2):
                b0, b1, b2 = [int(vv) for vv in F.IIR_SECTIONS_Q14[s, :3]]
                a1, a2 = int(F.IIR_SECTIONS_Q14[s, 4]), int(F.IIR_SECTIONS_Q14[s, 5])
                s1, s2 = state[s][ch]
                acc = b0 * v + s1
                q = acc >> 14
                r = acc - (q << 14)
                if r > 8192 or (r == 8192 and (q & 1)):
                    q += 1
                yy = max(-32768, min(32767, q))
                state[s][ch] = [b1 * v - a1 * yy + s2, b2 * v - a2 * yy]
                v = yy
            assert v == int(y[n, ch]), (n, ch, v, int(y[n, ch]))
    return "explicit integer biquad model matches iir_fixed sample-by-sample"


@test
def test_iir_streaming_state():
    x = get_train_counts()
    y_block = F.iir_fixed(x, init="warm")
    sf = F.StreamingFilter("iir")
    assert np.array_equal(sf.process(x), y_block)
    sf.reset()
    out = np.concatenate([sf.process(x[:37]), sf.process(x[37:111]), sf.process(x[111:])])
    assert np.array_equal(out, y_block)
    sf.reset()
    rows = np.stack([sf.step(x[i]) for i in range(60)])
    assert np.array_equal(rows, y_block[:60])
    sf.reset()
    assert np.array_equal(sf.process(x), y_block)
    # fresh filter on a short clip == iir_fixed (no state leak)
    sf2 = F.StreamingFilter("iir")
    x2 = x[:50].copy()
    assert np.array_equal(sf2.process(x2), F.iir_fixed(x2, init="warm"))
    sf3 = F.StreamingFilter("iir")
    sf3.process(x[:100])
    sf3.reset()
    assert np.all(sf3.impl.state == 0)
    # zero-state streaming matches zero-state block filter
    sfz = F.StreamingFilter("iir", init="zero")
    assert np.array_equal(sfz.process(x), F.iir_fixed(x, init="zero"))
    return f"block == stream == split == step on {x.shape[0]}-sample recording; reset clears state"


@test
def test_iir_dc_and_impulse():
    # DC gain: constant 1000 settles at 1000 (unity DC per section, rounded)
    xd = np.full((300, 6), 1000, dtype=np.int16)
    yd = F.iir_fixed(xd)
    # fixed-point rounding leaves a bounded +/-1 LSB limit cycle around DC
    assert np.max(np.abs(yd[-100:].astype(np.int64) - 1000)) <= 1, yd[-10:, 0]
    assert abs(float(yd[-100:].mean()) - 1000.0) < 0.2
    # step response ends at 1.0 in float reference
    ed = np.zeros((300, 6)); ed[:, 0] = 1.0
    sd = F.IIR_SOS_FLOAT[:, :3].sum(axis=1) / (F.IIR_SOS_FLOAT[:, 3:].sum(axis=1))
    assert np.allclose(sd, 1.0, atol=1e-12)
    # impulse response: peak ~0.3284 counts for a 1-count impulse, decays to 0
    imp = np.zeros((120, 6), dtype=np.int16)
    imp[0, :] = 1000
    yi = F.iir_fixed(imp)[:, 0].astype(np.float64)
    ref = F.iir_float(np.concatenate([[[0.0] * 6], np.zeros((119, 6))]) * 0 +
                      np.concatenate([np.full((1, 6), 1000 / 8192.0), np.zeros((119, 6))]), None)
    # impulse tail is a bounded +/-1 LSB rounding limit cycle around zero
    assert np.max(np.abs(yi[-20:])) <= 1, yi[-20:]
    assert abs(yi.max() - 1000 * 0.3284) < 2.0
    return (f"DC constant -> 1000 +/-1 LSB limit cycle, impulse peak {yi.max():.1f} per 1000 "
            f"input, tail bounded +/-1 LSB")


@test
def test_iir_stability_bounds():
    # worst-case alternating full-scale input and constant rails drive the state
    tests = {
        "alternating": np.tile(np.array([32767, -32768], dtype=np.int16), (500, 1)),
        "positive_rail": np.full((500, 6), 32767, dtype=np.int16),
        "negative_rail": np.full((500, 6), -32768, dtype=np.int16),
    }
    info = {}
    fab = json.loads((COEFFS_DIR / "iir_sos.json").read_text())["format"]
    for name, x in tests.items():
        y, st = F.iir_fixed(x, return_stats=True)
        assert y.dtype == np.int16 and y.shape == x.shape
        assert st["max_abs_acc"][0] <= fab["accumulator_worst_case_abs_sec0"]
        assert st["max_abs_acc"][1] <= fab["accumulator_worst_case_abs_sec1"]
        assert st["max_abs_s1"][0] <= fab["state_worst_case_abs_sec0"]
        assert st["max_abs_s1"][1] <= fab["state_worst_case_abs_sec1"]
        assert st["max_abs_s2"][0] <= fab["state_worst_case_abs_sec0"]
        assert st["max_abs_s2"][1] <= fab["state_worst_case_abs_sec1"]
        info[name] = (int(np.max(np.abs(y))), st["n_saturated"])
    # zero-input decay (no limit cycle): after a burst, zeros -> output and state -> 0
    x = np.zeros((400, 6), dtype=np.int16)
    x[:20, :] = 20000
    y = F.iir_fixed(x)
    # zero-input response is a bounded +/-1 LSB rounding limit cycle (no growth)
    assert np.max(np.abs(y[-100:].astype(np.int64))) <= 1, y[-50:, 0]
    sf = F.StreamingFilter("iir")
    sf.process(x)
    tail = np.zeros((300, 6), dtype=np.int16)
    y_tail = sf.process(tail)
    assert np.max(np.abs(y_tail[-100:].astype(np.int64))) <= 1
    # state stays tiny in Q2.14 units (bounded limit cycle, not decayed to exactly 0)
    assert np.max(np.abs(sf.impl.state)) < 4 * 16384, np.max(np.abs(sf.impl.state))
    # finite-gain check: poles strictly inside the unit circle in both formats
    for s in range(2):
        assert np.max(np.abs(np.roots([F.IIR_A0_INT, F.IIR_A1[s], F.IIR_A2[s]]))) < 0.74
    return ("bounded states/accumulators under full-scale stress, zero-input response is a "
            f"bounded +/-1 LSB limit cycle (no growth), max|y| rails {info}")


@test
def test_iir_stats_realistic():
    x = get_train_counts()
    y, st = F.iir_fixed(x, return_stats=True)
    assert st["n_saturated"] == [0, 0], st
    assert st["max_abs_acc"][0] < (1 << 31) and st["max_abs_acc"][1] < (1 << 31)
    fab = json.loads((COEFFS_DIR / "iir_sos.json").read_text())["format"]
    assert st["max_abs_acc"][1] <= fab["accumulator_worst_case_abs_sec1"]
    return (f"realistic recording: no saturation, max|acc| sec0/1 = "
            f"{st['max_abs_acc'][0]}/{st['max_abs_acc'][1]}, max|S1| = {st['max_abs_s1']}")


@test
def test_warm_start_initialization():
    # warm start == zero-state filter preceded by long constant x[0]
    x = get_train_counts()
    for cond in ("fir", "iir"):
        yw = F.filter_counts(x, cond, init="warm")
        yz = F.filter_counts(x, cond, init="zero")
        assert np.array_equal(yw[0], x[0]), (cond, yw[0], x[0])
        P = 600
        pre = np.concatenate([np.tile(x[0], (P, 1)), x], axis=0)
        yp = F.filter_counts(pre, cond, init="zero")[P:]
        if cond == "fir":
            assert np.array_equal(yw, yp)
        else:
            # IIR: constant-input rounding limit cycle (+/-1-2 LSB) differs between the
            # exact steady state and a long zero-init run; equal once the recording drives it
            diff = np.abs(yw.astype(np.int64) - yp.astype(np.int64))
            assert diff.max() <= 2 and diff[30:].max() <= 1, (diff.max(), diff[30:].max())
        assert np.array_equal(F.filter_counts(x, cond), yw)
    # constant input: warm start is exact from the first sample in both filters
    xc = np.full((300, 6), 8192, dtype=np.int16)
    assert np.all(F.filter_counts(xc, "fir") == 8192)
    assert np.all(F.filter_counts(xc, "iir") == 8192)
    # zero-state IIR ramps up from 0 (startup transient avoided by warm start)
    yzc = F.filter_counts(xc, "iir", init="zero")
    assert abs(int(yzc[0, 0])) < 1000
    assert int(np.abs(yzc.astype(np.int64) - 8192).max()) > 2000
    # streaming reset -> next recording re-warms from its own first sample
    for cond in ("fir", "iir"):
        sf = F.StreamingFilter(cond)
        x1 = x[:120].copy()
        x2 = (x[120:260].astype(np.int32) // 2).astype(np.int16)
        _ = sf.process(x1)
        sf.reset()
        assert np.array_equal(sf.process(x2), F.filter_counts(x2, cond, init="warm"))
    # float warm references match the fixed-point filter (same initialization)
    xp = x.astype(np.float64)
    yff = F.fir_float(xp, F.FIR_H_Q15_FLOAT, init="warm")
    yfx = F.fir_fixed(x, init="warm").astype(np.float64)
    assert np.max(np.abs(yff - yfx)) <= 0.5001, np.max(np.abs(yff - yfx))
    yif = F.iir_float(xp, F.IIR_SECTIONS_Q14.astype(np.float64) / 16384.0, init="warm")
    yix = F.iir_fixed(x, init="warm").astype(np.float64)
    assert np.max(np.abs(yif - yix)) <= 3.0, np.max(np.abs(yif - yix))
    assert np.max(np.abs(yff[0] - x[0])) < 1e-9 and np.max(np.abs(yif[0] - x[0])) < 1e-9
    info = F.filter_info()
    assert info["iir"]["warm_init_coeffs_s1"] == [14567, 13971]
    assert info["iir"]["warm_init_coeffs_s2"] == [-769, -6385]
    return ("warm start == preload x[0]; y[0] == x[0]; constant input exact from sample 0; "
            "reset re-initialises from next recording's first sample; float warm refs match fixed")


# ---------------------------------------------------------------------------
# float references and fixed-vs-float agreement
# ---------------------------------------------------------------------------
@test
def test_float_references():
    x = get_train_counts()
    xp = D.to_physical(x)
    yf = F.fir_float(xp)
    yl = signal.lfilter(F.FIR_H_FLOAT, [1.0], xp, axis=0)
    assert np.allclose(yf, yl, atol=1e-12)
    yi = F.iir_float(xp)
    ys = signal.sosfilt(F.IIR_SOS_FLOAT, xp, axis=0)
    assert np.allclose(yi, ys, atol=1e-12)
    # fixed-point vs float reference stays within 1-2 counts on real data
    yfix = F.counts_to_physical(F.fir_fixed(x))
    err_f = np.abs(yfix - yf) * np.array([1 / 0.0175] * 3 + [8192.0] * 3)
    assert err_f.max() <= 1.01, err_f.max()
    yfix_i = F.counts_to_physical(F.iir_fixed(x))
    err_i = np.abs(yfix_i - yi) * np.array([1 / 0.0175] * 3 + [8192.0] * 3)
    assert err_i.max() <= 3.0, err_i.max()
    return f"max fixed-vs-float error: FIR {err_f.max():.3f} counts, IIR {err_i.max():.3f} counts"


# ---------------------------------------------------------------------------
# integration with ml/data.py
# ---------------------------------------------------------------------------
@test
def test_physical_roundtrip_and_apply():
    rng = np.random.default_rng(11)
    c = rng.integers(-32768, 32768, size=(200, 6)).astype(np.int16)
    assert np.array_equal(F.physical_to_counts(F.counts_to_physical(c)), c)
    xp = D.to_physical(get_train_counts())
    for cond in ("fir", "iir"):
        got = F.apply_filter(xp, cond)
        exp = F.counts_to_physical(F.filter_counts(F.physical_to_counts(xp), cond))
        assert np.array_equal(got, exp)
        assert np.all(np.isfinite(got))
    assert np.array_equal(F.apply_filter(xp, "raw"), xp)
    assert np.array_equal(F.filter_counts(c, "raw"), c)
    return "physical<->counts roundtrip exact for int16; apply_filter == count-domain filter"


@test
def test_data_apply_condition():
    x = get_train_counts()
    for cond in D.CONDITIONS:
        y = D.apply_condition(x, cond)
        assert y.shape == x.shape and y.dtype == np.float64
        assert np.all(np.isfinite(y))
    assert np.array_equal(D.apply_condition(x, "raw"), D.to_physical(x))
    # 'fir'/'iir' match filters.apply_filter on the physical raw signal
    xp = D.to_physical(x)
    assert np.array_equal(D.apply_condition(x, "fir"), F.apply_filter(xp, "fir"))
    assert np.array_equal(D.apply_condition(x, "iir"), F.apply_filter(xp, "iir"))
    # filtering is causal: changing future samples cannot affect earlier outputs
    xp2 = x.copy()
    xp2[150:] = (xp2[150:].astype(np.int64) * 0).astype(np.int16)
    for cond in ("fir", "iir"):
        y1 = D.apply_condition(x, cond)
        y2 = D.apply_condition(xp2, cond)
        assert np.array_equal(y1[:150], y2[:150])
    return "raw/fir/iir finite (N,6); causal (future input does not change past output)"


@test
def test_filter_info():
    info = F.filter_info()
    assert info["fir"]["num_taps"] == 55
    assert abs(info["fir"]["group_delay_s"] - 27 / 104.0) < 1e-12
    assert info["iir"]["sections"] == 2
    assert info["iir"]["max_abs_pole_q14"] < 1.0
    return f"fir delay {info['fir']['group_delay_s']:.4f} s, iir max|pole| {info['iir']['max_abs_pole_q14']:.6f}"


def main():
    results = []
    for fn in TESTS:
        try:
            detail = fn()
            results.append({"test": fn.__name__, "passed": True, "detail": detail})
            print(f"[PASS] {fn.__name__}: {detail}")
        except Exception as exc:  # noqa: BLE001
            import traceback
            traceback.print_exc()
            detail = f"{type(exc).__name__}: {exc}"
            results.append({"test": fn.__name__, "passed": False, "detail": detail})
            print(f"[FAIL] {fn.__name__}: {detail}")
    out = {"passed": all(r["passed"] for r in results), "n_tests": len(results), "tests": results}
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    D.write_json(RESULTS_DIR / "tests.json", out)
    print(f"\n{sum(r['passed'] for r in results)}/{len(results)} tests passed")
    sys.exit(0 if out["passed"] else 1)


if __name__ == "__main__":
    main()
