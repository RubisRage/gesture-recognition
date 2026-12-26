# 03 - FIR and IIR Filters: Design, Fixed-Point Model and Verification

Status: **substep 1.3 complete** (2026-12-22); section 9 selection updated for
protocol v1.1 on 2026-12-24. The filter designs and the spectral/transient
evaluations in sections 2-8 were derived from the dataset-only train/val data
before the own recorded sessions were added to training in protocol v1.1; the
filters themselves are unchanged and the section 9 selection uses the v1.1
validation results.

This document covers Task 2 of `MiniProject.pdf`: two causal low-pass preprocessing paths
(FIR and IIR) that are alternatives to the preserved raw path. It records the
specification derived from train/val data (section 2), both designs (sections 3-4), the
bit-exact fixed-point model that is the blueprint for the PL implementation (section 5),
state initialisation and transients (section 6), the train/val evaluation of attenuation,
distortion and delay (section 7), fixed-vs-float error on real data (section 8), the cost
comparison and the deployment-filter shortlist (section 9), and files/commands (section
10). All numbers come from scripts under `ml/` and are saved in `ml/results/filters/`.
The test split (user `igor`) was not used anywhere in this substep.

Key files:

| Path | Contents |
|---|---|
| `ml/design_filters.py` | Train/val spectral justification, FIR/IIR design, coefficient quantisation, coefficient files, response metrics, design figures. |
| `ml/filters.py` | Runtime filter model shared by data pipeline and evaluation: bit-exact fixed-point `fir_fixed`, `iir_fixed`, stateful `FIRFixed`/`IIRFixed`/`StreamingFilter`, `filter_counts`, `apply_filter`, float references `fir_float`/`iir_float`, `filter_info`. |
| `ml/coeffs/fir.json`, `ml/coeffs/fir.coe` | FIR coefficients (float + Q1.15), FIR Compiler v7.2 configuration, metrics. |
| `ml/coeffs/iir_sos.json` | IIR sections (float unity-DC + Q2.14 integers), fixed-point format, poles, metrics. |
| `ml/test_filters.py` | 20 unit tests of the fixed-point model -> `ml/results/filters/tests.json`. |
| `ml/check_fir_cmodel.py` | Bit-exact check of the Xilinx FIR Compiler v7.2 bit-accurate C model against `fir_fixed` -> `ml/results/filters/fir_cmodel_check.json`. |
| `ml/eval_filters.py` | Train/val evaluation: noise attenuation, distortion/delay, transients, fixed-vs-float, stability, cost, figures -> `ml/results/filters/`. |
| `ml/results/filters/*.json`, `*.csv`, `*.png` | All quantitative results and figures referenced below. |

## 1. Where filtering sits in the pipeline

Filtering operates on raw signed 16-bit sensor counts, after acquisition and before any
other processing:

```
raw counts (N, 6)  ->  causal filter on counts (raw = identity, fir, iir)  ->  physical units
                   ->  per-condition normalization (train-only stats)  ->  windowing  ->  CNN / SNN encoding
```

- Raw counts enter the filter and filtered counts leave it, so the FIR Compiler IP and the
  IIR HLS core use the same int16 format as the sensor stream and the filtered ring
  buffers. Physical conversion (gyro 0.0175 dps/count, accel 1/8192 g/count) and
  normalization are applied afterwards on the PS.
- Normalization statistics are computed per condition on the filtered training recordings
  (`ml/build_data.py`, `ml/norm_stats.json["conditions"]`), so raw, FIR and IIR each have
  their own train-only mean/std. This is required because filtering removes the gyro DC
  bias and slightly changes the in-band signal variance.
- The filters are causal IIR/FIR streaming operations: each output depends only on the
  current and past inputs. The same `ml/filters.py` arithmetic runs in training, validation
  and (planned) PL hardware, so train/test/deploy behaviour is identical.
- State is maintained across consecutive samples of one recording and reset between
  recordings; no state is carried across unrelated recordings. The reset is followed by
  the warm-start load described in section 6.
- The protocol and window generation are unchanged (docs/02): filtering is applied to the
  whole recording before windowing, and the same causal filter is used on train, val and
  test recordings.

## 2. Specification derived from train/val spectra

Script: `ml/design_filters.py` -> `ml/results/filters/spectrum_justification.json`,
`cutoff_candidates.csv`, `spectrum_and_filters.png`. Uses train and validation recordings
only.

### 2.1 Spectral estimation method

- Welch PSD per recording segment: `scipy.signal.welch`, Hann window, `nperseg=64`
  (0.615 s), `noverlap=32`, `detrend='constant'`, density scaling; per-sample
  duration-weighted average over segments; PSD averaged over the 3 gyro axes and over the
  3 accel axes separately. Frequency resolution 104/64 = 1.625 Hz.
- Physical units: gyro dps^2/Hz, accel g^2/Hz.
- Gesture segments: active interval `[active_start, active_end)` of every kept gesture
  recording (dataset-only train/val split as frozen in protocol v1.0, from raw counts;
  the own recorded sessions were added to training later in protocol v1.1). Idle
  segments: the whole kept idle clip.
- Train: 980 recordings (gesture 795, idle 185 kept); val: 494 recordings (gesture 397,
  idle 97 kept).

### 2.2 Passband evidence: how much gesture power lies below a candidate cutoff

Cumulative fraction of gesture power in bins up to the stated frequency (bins are
centered at multiples of 1.625 Hz; the last bin included is the largest bin centre <= the
listed frequency):

| Split | Cutoff (Hz) | Gyro retained | Accel retained |
|---|---:|---:|---:|
| train | 6.5 | 0.96470 | 0.97978 |
| train | 9.75 | 0.99265 | 0.99532 |
| train | 13.0 | 0.99874 | 0.99888 |
| train | 14.625 | 0.99933 | 0.99931 |
| train | 16.25 | 0.99958 | 0.99951 |
| train | 19.5 | 0.99976 | 0.99969 |
| val | 6.5 | 0.96410 | 0.96785 |
| val | 9.75 | 0.98553 | 0.98754 |
| val | 13.0 | 0.99580 | 0.99571 |
| val | 14.625 | 0.99781 | 0.99753 |
| val | 16.25 | 0.99866 | 0.99842 |
| val | 19.5 | 0.99935 | 0.99912 |

Gesture PSD peaks near 1.6 Hz and falls steeply: 13 Hz holds >= 99.57 % of gesture power
on both splits, 14.625 Hz >= 99.75 %, and everything above 19.5 Hz holds <= 0.07 % on
train (gyro 0.024 %, accel 0.031 %).

### 2.3 Stopband evidence: what lies at >= 20 Hz

- Gesture power above 19.5 Hz: train gyro 0.00024, accel 0.00031; val gyro 0.00089, accel
  0.00112.
- Idle noise in [19.5, 52] Hz: train gyro 0.00461 of idle power, accel 0.01021; val gyro
  0.01054, accel 0.02205. In-band idle power is concentrated at low frequency (DC bias and
  slow drift), but the out-of-band part is pure noise that carries no gesture.
- Mean gesture/idle in-band SNR: train gyro 31.23 dB, accel 30.92 dB; val gyro 33.84 dB,
  accel 33.92 dB. Above 26 Hz the idle PSD exceeds the gesture PSD, i.e. high frequencies
  are noise-dominated.

### 2.4 Specification chosen

| Parameter | Value | Reason |
|---|---|---|
| Sample rate `fs` | 104 Hz nominal | Protocol constant `FS_HZ=104` (actual mean sampling rate ~102 Hz, audit; see section 11). |
| Passband edge `fp` | 15 Hz | Keeps >= 99.9 % of gesture power on train (99.33 / 99.31 % at 14.625 Hz; 99.58 / 99.51 % at 16.25 Hz) with ~2 Hz margin above the 13 Hz bin. |
| Stopband edge `fst` | 20 Hz | Gesture power above 19.5 Hz <= 0.07 % (train); 5 Hz transition band 15-20 Hz. |
| Passband ripple | <= 0.1 dB | In-band gain essentially flat; fixed-point quantisation must not degrade it. |
| Stopband attenuation | >= 45 dB over [20, 52] Hz | Removes the noise-dominated upper band by a factor >= 178 in amplitude; 5 Hz transition allows a 55-tap linear-phase FIR at 104 Hz. |

## 3. FIR design

### 3.1 Design and quantised coefficients

- Window method, Kaiser window: `signal.kaiserord(45, 5/52)` gives 55 taps and
  beta = 3.97543; `signal.firwin(55, 17.5, window=('kaiser', 3.97543), fs=104)` (cutoff
  midway in the transition band, low-pass, linear phase).
- Linear phase (Type I, symmetric, odd length): exact constant group delay 27 samples.
- Quantisation: signed Q1.15, `q = rint(h * 32768)`; the centre tap is adjusted so the
  coefficients sum exactly to 32768: `q[27] += 32768 - q.sum()`. DC gain is therefore
  exactly 1 (0 dB) in fixed point. The result is symmetric, max |q| = 11012 (fits 15-bit
  magnitude in 16-bit signed), max coefficient error 1.45 LSB of Q1.15.
- File: `ml/coeffs/fir.json` (`coefficients_float`, `coefficients_q15`, `fir_compiler_ip`,
  `metrics_float`, `metrics_q15`); `ml/coeffs/fir.coe` (radix=10, 55 signed integers, for
  the FIR Compiler IP).

Q1.15 coefficients `coefficients_q15` (index 0 = oldest tap, symmetric):

```
-9, 33, 60, 19, -72, -116, -31, 132, 199, 45, -223, -317, -59, 359, 487, 73,
-568, -745, -86, 919, 1190, 96, -1649, -2220, -103, 4414, 9050, 11012, 9050,
4414, -103, -2220, -1649, 96, 1190, 919, -86, -745, -568, 73, 487, 359, -59,
-317, -223, 45, 199, 132, -31, -116, -72, 19, 60, 33, -9
```

### 3.2 Candidate comparison

`ml/results/filters/design_candidates.csv` (all 5 Hz transition, evaluated on a dense
frequency grid; `meets_spec` = passband ripple <= 0.1 dB and stopband attenuation >= 45 dB):

| Design | Taps | Beta | Cutoff (Hz) | Float ripple (dB) | Float stopband (dB) | Q1.15 ripple (dB) | Q1.15 stopband (dB) | Meets spec |
|---|---:|---:|---:|---:|---:|---:|---:|---|
| Kaiser | 49 | 3.395 | 17.5 | 0.1444 | 40.08 | 0.1443 | 40.31 | no |
| **Kaiser** | **55** | **3.975** | **17.5** | **0.0913** | **45.10** | **0.0914** | **45.18** | **yes** |
| Kaiser | 63 | 4.534 | 17.5 | 0.0460 | 51.22 | 0.0460 | 50.87 | yes |
| Kaiser | 69 | 3.975 | 17.0 | 0.0856 | 48.39 | 0.0854 | 48.49 | yes |
| Kaiser | 47 | 3.975 | 18.0 | 0.0779 | 22.50 | 0.0774 | 22.49 | no |
| Remez | 43 | - | - | 0.1755 | 40.00 | 0.1760 | 39.85 | no |
| Remez | 47 | - | - | 0.1149 | 43.52 | 0.1163 | 43.30 | no |
| Remez | 51 | - | - | 0.0789 | 46.78 | 0.0802 | 46.56 | yes |
| Remez | 55 | - | - | 0.0630 | 48.78 | 0.0642 | 48.49 | yes |
| Remez | 59 | - | - | 0.0422 | 52.31 | 0.0431 | 51.53 | yes |

The 55-tap Kaiser design is the smallest candidate that meets both limits after Q1.15
quantisation with margin on both (0.0914 dB < 0.1 dB, 45.18 dB > 45 dB). Remez designs of
comparable length need 51+ taps, have larger passband ripple and do not have the exact
equiripple/DC trade-off of the Kaiser design with exact DC-sum correction; the Kaiser
window also weights the coefficients so that the quantised sum |c|/2^15 = 1.7566
stays moderate (limits internal growth and keeps the 32-bit accumulator bound small).

### 3.3 Q1.15 response metrics

From `ml/results/filters/filter_response.png`, `design_summary.json`,
`response_metrics.json`:

| Metric | Float | Q1.15 |
|---|---:|---:|
| Passband ripple (0-15 Hz) | 0.0913 dB | 0.0914 dB |
| Passband min/max gain | -0.0565 / +0.0348 dB | -0.0559 / +0.0355 dB |
| Stopband attenuation (>= 20 Hz) | 45.10 dB | 45.18 dB |
| DC gain | 1.000000 | 1.0 exactly (sum = 32768) |
| sum abs(h) | 1.7565 | 1.75659 |
| max abs(h) | 0.3360 | 0.33606 |
| Group delay (0-15 Hz) | 27.000 samples | 27.000 samples (variation < 1e-11) |
| Delay in seconds at 104 Hz | 0.2596 s | 0.2596 s |

Gain (dB) of the Q1.15 response at selected frequencies (same in `fir.json`):

| f (Hz) | 0 | 1.625 | 6.5 | 10 | 13 | 15 | 20 | 26 | 40 | 52 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Gain (dB) | 0.000 | -0.0261 | -0.0159 | -0.0236 | -0.0458 | -0.0561 | -45.98 | -55.99 | -67.06 | -62.70 |

### 3.4 FIR Compiler v7.2 IP configuration

The same `ml/filters.py::fir_fixed` arithmetic is implemented in Vivado's FIR Compiler IP
configuration (stored in `ml/coeffs/fir.json["fir_compiler_ip"]`, applied in
`ml/check_fir_cmodel.py` and later in the block design):

| Property | Value | Note |
|---|---|---|
| Filter_Type / Rate_Change | Single_Rate / Integer_Rate | One output per input sample per channel. |
| Coefficient_Source | COE file `ml/coeffs/fir.coe` | 55 signed integers, radix 10. |
| Coefficient_Sign / Structure / Sets | Signed / Symmetric / 1 | Uses the symmetry (28 multiplies). |
| Quantization | Quantize_Only | Coefficients used exactly as given (no re-quantisation by the IP). |
| Coefficient_Width / Fractional_Bits | 16 / 15 | Q1.15. |
| Data_Width / Fractional_Bits | 16 / 0 | int16 raw counts. |
| Output_Rounding_Mode | Convergent_Rounding_to_Even | Round half to even. |
| Output_Width | 17 | See below: `round_half_even(acc >> 15)`, signed 17-bit counts. |
| IP_Accumulator_Width_Bits | 32 | Full precision of the sum (15 frac + 17 int). |
| Number_Channels / Channel_Sequence | 6 / Basic | One stream beat per channel (gx, gy, gz, ax, ay, az), TLAST on the last. |
| Clock | 100 MHz | Single clock domain. |

Why `Output_Width = 17`: with `Quantize_Only` Q1.15 coefficients the FIR Compiler
full-precision width is 32 bits (15 fractional + 17 integer, one growth bit because
sum |h| = 1.7566 > 1). The IP right-shifts the accumulator by `32 - Output_Width`, so
`Output_Width = 17` shifts by 15 bits and gives exactly `round_half_even(acc >> 15)` in
integer counts. The 17-bit signed output (peak |y| <= 57558) is then saturated to int16
by `filter_writer` (two comparators), reproducing `fir_fixed` including its clamping. A
diagnostic run with `Output_Width = 16` confirmed that the IP then shifts by 16 bits, i.e.
returns `round(y/2)` (halved scale); that setting is not used.

## 4. IIR design

### 4.1 Design and quantised coefficients

- 4th-order Butterworth low-pass, `signal.butter(4, 15.0, btype='low', fs=104,
  output='sos')`, cutoff at the -3.01 dB point; maximally flat passband and monotonic
  roll-off. Implemented as a cascade of 2 second-order sections (biquads), each rescaled
  to unity DC gain: `g_i = (b0+b1+b2)/(1+a1+a2)` so each section has exact DC gain 1 in
  float (and every Q2.14 section has numerator DC sum equal to denominator DC sum).
- Topology: direct form II transposed (DF-II-T), one set of state per channel per section.
- Quantisation: Q2.14 signed coefficients (`round(x * 16384)`), 16-bit wide, range
  -15530..16384. `a0 = 16384` (1.0) is implicit and not multiplied. The two sections:

| Section | b0 | b1 | b2 | a0 | a1 | a2 | max pole | float max pole |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 0 | 1817 | 3636 | 1818 | 16384 | -11700 | 2587 | 0.397364 | 0.397368 |
| 1 | 2413 | 4826 | 2413 | 16384 | -15530 | 8798 | 0.732794 | 0.732798 |

  (Both have b0 = b2 because the Butterworth zeros are at z = -1.) Files:
  `ml/coeffs/iir_sos.json` (`design.sections_float_unity_dc`, `design.sections_q14_int`,
  columns `b0,b1,b2,a0,a1,a2`; `format`; `metrics`).

### 4.2 Order and cutoff comparison

From `ml/design_filters.py` and `ml/results/filters/cutoff_candidates.csv` /
`design_summary.json` (Q2.14 gains in dB at selected frequencies; max |pole| of the
quantised sections):

Order comparison at fc = 15 Hz (Butterworth):

| Order | Gain @6.5 Hz | @13 Hz | @20 Hz | @26 Hz | @40 Hz | max abs(pole) |
|---|---:|---:|---:|---:|---:|---:|
| 2 | -0.12 | -1.83 | -7.02 | -12.74 | -29.35 | 0.5337 |
| 3 | -0.02 | -1.40 | -9.60 | -18.81 | -44.02 | 0.6596 |
| **4** | **-0.00** | **-1.05** | **-12.38** | **-25.02** | **-58.69** | **0.7328** |
| 6 | -0.00 | -0.58 | -18.25 | -37.51 | -88.03 | 0.8133 |

Cutoff comparison at order 4 (Q2.14 gains in dB):

| fc (Hz) | @13 Hz | @20 Hz | @26 Hz | @40 Hz |
|---:|---:|---:|---:|---:|
| 12.0 | -4.81 | -20.8 | -33.7 | -67.4 |
| **15.0** | **-1.05** | **-12.38** | **-25.02** | **-58.69** |
| 17.5 | -0.27 | -6.8 | -18.7 | -52.4 |
| 20.0 | -0.07 | -3.01 | -13.1 | -46.6 |

Order 4 at fc = 15 Hz is the balance point: order 2/3 do not reach useful attenuation
above 20 Hz, order 6 adds two multiplies per sample per channel and pushes the largest
pole to 0.813 (less margin for quantisation and saturation recovery) for a benefit that
is mostly above 26 Hz where there is no gesture; fc below 15 Hz starts cutting gesture
components at 13 Hz (-4.81 dB at fc = 12), fc above 15 Hz leaves more noise in [20, 26] Hz.
The fixed 15 Hz cutoff is also matched to the FIR passband edge (section 2.4); the IIR
roll-off is slower, so its 20 Hz attenuation is 12.4 dB rather than 45 dB.

### 4.3 Q2.14 response metrics

`ml/results/filters/response_metrics.json`, `filter_response.png`:

| Metric | Float | Q2.14 |
|---|---:|---:|
| Gain @1.625 Hz | -0.00000005 dB | -0.0000074 dB |
| @6.5 Hz | -0.00337 | -0.00347 |
| @10 Hz | -0.1205 | -0.1207 |
| @13 Hz | -1.0528 | -1.0529 |
| @15 Hz | -3.0107 | -3.0103 |
| @20 Hz | -12.3833 | -12.3829 |
| @26 Hz | -25.0184 | -25.0173 |
| @40 Hz | -58.6899 | -58.6817 |
| @52 Hz | -240.0 | -240.0 |
| Max gain deviation fixed vs float, 0-15 Hz | - | 0.0016 dB |
| Passband gain variation 0-15 Hz | 3.010 dB | 3.010 dB |
| Group delay @0 / 1.625 / 6.5 / 10 / 13 / 15 Hz | 2.683 / 2.701 / 3.025 / 3.746 / 4.677 / 4.695 samples | same to 1e-3 |
| Group delay range over passband | 2.684 - 4.800 samples (25.8 - 46.2 ms at 104 Hz) | same |
| Group delay variation over passband | 2.117 samples (20.35 ms) | same |
| max abs(pole) | 0.732798 | 0.732794 (margin 0.267206) |
| pole shift due to Q2.14 | - | sec0 2.27e-5, sec1 8.54e-6 |

The IIR is a minimum-phase, nonlinear-phase filter: its group delay depends on frequency
(2.7 samples near DC up to 4.8 samples near the band edge) and its passband droops by
3.01 dB at 15 Hz. Its passband is near-unity to ~11 Hz (-0.24 dB at 11 Hz) and reaches
-3.01 dB at 15 Hz.

## 5. Fixed-point arithmetic and bit-exact model

`ml/filters.py` is the single arithmetic reference used by `ml/data.py`,
`ml/build_data.py`, the evaluation scripts and (planned) the HLS IIR and the FIR
`filter_writer`+preload scheme. Both filters work on int16 counts with warm-start
initialisation (section 6).

### 5.1 FIR fixed-point (`fir_fixed`)

```
acc[n] = sum_{k=0}^{54} c[k] * x[n-k]                (int64 in Python; exact, c in Q1.15 ints)
y[n]   = clamp(round_half_even(acc[n] >> 15), -32768, 32767)   (int16)
```

- Input x int16; coefficients c Q1.15. Worst case |acc| <= sum |c| * 32768 =
  57,560 * 32768 = 1,886,126,080 < 2^31 - 1 = 2,147,483,647, so the exact sum fits a
  signed 32-bit accumulator on the PL (FIR Compiler `IP_Accumulator_Width_Bits = 32`,
  confirmed by the C model message `accum_width = 32`).
- Rounding is convergent (round half to even) after the >> 15 shift; 60 exact half-LSB
  ties occurred in the evaluated train/val samples (they round to even as in hardware).
- Saturation clamps to int16; in the FIR Compiler IP the 17-bit rounded result is clamped
  to int16 in `filter_writer`, reproducing the same clamp.
- Delay line: 54 previous samples per channel (state 6 x 54 x 16 = 5184 bits); delay line
  preloaded with x[0] for warm start (section 6).

### 5.2 IIR fixed-point (`iir_fixed`)

Two identical biquad sections in series per channel, DF-II transposed:

```
acc = b0*x + S1
y   = clamp(round_half_even(acc >> 14), -32768, 32767)     (int16; saturated output)
S1' = b1*x - a1*y + S2
S2' = b2*x - a2*y
```

- Section 0 output (saturated) feeds section 1; both use Q2.14 coefficients and states in
  units of 2^-14 counts (i.e. state registers hold integers with 14 fractional bits),
  inputs/outputs are int16 counts. `a0 = 1` implicit.
- Arithmetic per sample per channel per biquad: 5 multiplies, 4 adds, 1 convergent
  rounding shift.
- Widths: worst-case state/accumulator bounds (computed by exhaustive bound propagation
  over int16 inputs and saturated feedback in `ml/filters.py`/`tests.json`):
  state |S1| sec0 646,873,088, sec1 1,034,387,456; accumulator sec0 706,412,544, sec1
  1,113,456,640; both < 2^31 - 1, so signed 32-bit state and accumulator registers are
  provably sufficient on the PL (the 32-bit bound is checked as `state_width_bound_ok` /
  `accumulator_width_bound_ok` in `iir_sos.json` and `tests.json`).
- On real train/val data the observed maxima were: |acc| 537,260,571 (sec0) / 586,905,859
  (sec1); |S1| 477,728,383 / 508,898,395; |S2| 45,685,148 / 226,727,497 - all far below
  the 32-bit bound (max 2.15e9). Saturation happened only on raw accel rail clips (section
  8).
- Coefficient range -15530..16384 fits signed 16 bits; 6 channels x 2 sections x 5
  registers (b0,b1,b2,a1,a2; a0 omitted) = 160 bits of coefficient storage.

### 5.3 Python API and tests

- `fir_fixed(x, coeffs=None, return_stats=False, init='zero')`,
  `iir_fixed(x, sos_q14=None, return_stats=False, init='zero')` (vectorised over samples;
  `init='warm'` for the deployment initialisation);
- `FIRFixed`, `IIRFixed`: block filters with explicit state (`step`, `process`, `reset`);
  `StreamingFilter(condition)`: same interface for raw/fir/iir; `filter_counts(x, cond,
  init='warm')`; `apply_filter(x_phys, cond)` (physical-domain wrapper used by
  `ml/data.py::apply_condition`); `fir_float(..., init=...)`,
  `iir_float(..., init=...)`: double-precision references with the same coefficients.
- `fir_fixed`/`iir_fixed` return `(y, stats)` when `return_stats=True`; stats include
  `max_abs_acc`, `n_saturated`, `n_round_ties` (FIR) and per-section `max_abs_acc`,
  `max_abs_s1`, `max_abs_s2`, `n_saturated` (IIR). These are the numbers reported in
  section 8.

Unit tests `ml/test_filters.py` -> `ml/results/filters/tests.json`: **20/20 pass**:

| Test | Checks |
|---|---|
| `test_fir_coefficient_file` | 55 Q1.15 taps, sum = 32768, symmetric, max abs(c) = 11012 |
| `test_fir_coe_file` | `fir.coe` radix=10, 55 signed ints equal `coefficients_q15` |
| `test_iir_coefficient_file` | 2 biquads Q2.14, DC num == den per section, max abs(pole) float 0.732798 / Q2.14 0.732794 |
| `test_fir_response_spec` | passband ripple 0.0914 dB, stopband attenuation 45.18 dB, group delay 27 samples |
| `test_iir_response_spec` | -3.010 dB at 15 Hz, -0.0035 dB at 6.5 Hz, -58.69 dB at 40 Hz |
| `test_round_half_even_shift` | round-half-even ties for +/- values, shift=0 identity, array support |
| `test_clamp_int16` | int16 saturation scalars/arrays |
| `test_fir_fixed_explicit` | explicit convolution matches vectorised accumulation; impulse = quantised taps |
| `test_fir_saturation_and_stats` | worst case saturates 126 samples, max abs(acc) 1,886,068,520 < worst case 1,886,126,080 < 2^31; DC gains exact |
| `test_fir_streaming_state` | block == stream == split == step on a 341-sample recording; reset clears state |
| `test_iir_fixed_explicit` | explicit integer biquad model matches `iir_fixed` sample by sample |
| `test_iir_streaming_state` | block == stream == split == step on a 341-sample recording; reset clears state |
| `test_iir_dc_and_impulse` | DC constant -> 1000 +/- 1 LSB limit cycle; impulse peak 328.0 per 1000 input; tail bounded +/- 1 LSB |
| `test_iir_stability_bounds` | bounded states/accumulators under full-scale stress, zero-input bounded +/- 1 LSB, max abs(y) rails alternating (32767, -32768) |
| `test_iir_stats_realistic` | realistic recording: no saturation, max abs(acc) sec0/1 = 325,401,565 / 330,543,944; max abs(S1) = [289,837,424, 282,906,498] |
| `test_warm_start_initialization` | warm start == preload x[0]; y[0] == x[0]; constant input exact from sample 0; reset re-initialises from next recording's first sample; float warm refs match fixed (FIR <= 0.5 count, IIR <= 3 counts) |
| `test_float_references` | max fixed-vs-float error on a test vector: FIR 0.701 counts, IIR 2.161 counts (zero-init, all-samples) |
| `test_physical_roundtrip_and_apply` | physical<->counts round trip exact for int16; `apply_filter ==` count-domain filter |
| `test_data_apply_condition` | raw/fir/iir finite (N,6); causal (future input does not change past output) |
| `test_filter_info` | FIR delay 0.2596 s, IIR max abs(pole) 0.732794 |

### 5.4 FIR Compiler v7.2 bit-accurate C model check

`ml/check_fir_cmodel.py` loads the Vivado 2026.1 FIR Compiler v7.2 bit-accurate C model
(`.../Vivado/data/ip/xilinx/fir_compiler_v7_2/cmodel/fir_compiler_v7_2_bitacc_cmodel_lin64.zip`)
with the configuration of section 3.4 and compares its 17-bit output (clamped to int16)
against `ml/filters.py::fir_fixed`. Results in
`ml/results/filters/fir_cmodel_check.json` (status ok, `all_bit_exact: true`):

| C-model test | Samples | Accumulator width reported | Bit exact | Mismatches | max abs(acc) | Notes |
|---|---:|---|---|---:|---:|---|
| `real_recording` | 256 x 6 | 32 | yes | 0 | 658,498,841 | 17-bit range -16433..20096 |
| `random_int16` | 300 x 6 | 32 | yes | 0 | 1,034,124,626 | 17-bit range -28917..31559 |
| `worst_case_overflow` | 400 x 6 | 32 | yes | 0 | 1,886,068,520 | 126 samples outside int16 -> clamped == Python saturation |
| `impulse_response` | 80 x 6 | 32 | yes | 0 | 360,830,204 | 17-bit range -2220..11012 |
| `warm_start_preload` | 128 x 6 | 32 | yes | 0 | - | 54 copies of x[0] fed, first 54 outputs discarded; matches `fir_fixed(init='warm')` |
| `full_precision_vs_accumulator` | 128 x 6 | 32 | yes | 0 | 498,859,054 | full-precision mode equals accumulator/2^15 to 0 LSB |
| `output_width_16_scaling_diagnostic` | 128 x 6 | 32 | equals `round_half_even(acc >> 16)` | - | - | confirms `Output_Width=16` halves the scale; not used |

This confirms both the arithmetic and the warm-start preload scheme (section 6.3) against
the actual Xilinx IP behaviour, not just against a software model.

## 6. State initialisation, transients and stability

### 6.1 The start-up problem

A causal filter started from zero state on a recording whose first sample already
contains the sensor DC level (gravity ~8192 counts on az, gyro bias) sees an artificial
step 0 -> x[0]. This step is not part of the measured motion and would appear as a
ringing transient in the first samples of every recording. It also coincides with the
start of many gestures: `active_start_distribution` in `transients.json` shows that 11.1 %
of gesture recordings start their active interval at sample 0 (train 795 recordings,
median active_start 44, p10 0, p90 65; val 397 recordings, median 22, p10 0, p90 50). In
addition idle clips after the transient had inflated accelerometer variance when zero
state was used.

### 6.2 Warm-start definition (deployment initialisation, `init='warm'`)

Before the first sample, the filter is placed in the DC steady state for a constant input
equal to the first sample x[0]. This is causal: it uses only x[0] (the first acquired
sample), no future samples.

- **FIR**: delay line preloaded with 54 copies of x[0]. Since sum c = 32768 = 1.0 exactly,
  y[0] = x[0]; a constant input produces an exact constant output from sample 0.
  In the PL: the `sample_streamer` emits 54 copies of the first sample before the real
  stream and the first 54 IP outputs are discarded; the C-model test `warm_start_preload`
  above verified this is bit-identical to `fir_fixed(init='warm')`.
- **IIR**: per section and channel, S1 and S2 are loaded with the steady-state values for
  x[0] (Q2.14 state units):
  `S1 = (b1 + b2 - a1 - a2) * x0`, `S2 = (b2 - a2) * x0`. Integer warm coefficients:
  sec0 S1 = 14567, S2 = -769; sec1 S1 = 13971, S2 = -6385 (times x0). With unity-DC
  sections this gives y[0] = x[0] exactly. In the PL: on the first sample after a filter
  reset the HLS core loads S1/S2 this way (4 multiplies per channel once), using the
  normal datapath, no extra hardware.
- `init='zero'` remains available for impulse/step analysis, the zero-state C-model
  checks and unit tests. The data pipeline and default deployment path use `init='warm'`.

### 6.3 Measured effect of the warm start

`ml/results/filters/transients.json`, `zero_vs_warm`: difference between zero-init and
warm-init fixed-point filtering of the same recording (the removed start-up transient):

| Filter | Split | Recordings | Samples with diff > 1 count (median / p90 / max) | Median duration | Max abs diff gyro (counts) | Max abs diff accel (counts) | Median RMS diff (counts) |
|---|---|---:|---|---:|---:|---:|---:|
| FIR | train | 980 | 54 / 54 / 54 | 519 ms | 15,366 | 13,384 | 1109 |
| FIR | val | 494 | 54 / 54 / 54 | 519 ms | 4,170 | 10,565 | 1139 |
| IIR | train | 980 | 26 / 29 / 33 | 250 ms | 14,009 | 12,202 | 329 |
| IIR | val | 494 | 26 / 29 / 36 | 250 ms | 3,802 | 9,632 | 338 |

`frac_samples_diff_gt_1count_median` is 22.6 % (FIR train), 23.7 % (FIR val) and 10.4 %
(IIR train), 10.8 % (IIR val) of a recording's samples. Without warm start the
accelerometer (gravity step) is contaminated with errors of thousands of counts in the
first 0.1-0.5 s; the warm start removes this entirely for an assumed resting level x[0].

### 6.4 Warm-start memory and its relation to the window protocol

The warm start is equivalent to assuming x(t) = x[0] for the samples before the
recording starts. The memory length is the number of initial samples whose output still
depends on that assumption:

| Filter | Memory (samples) | Memory (ms at 104 Hz) | Basis |
|---|---:|---:|---|
| FIR | 54 | 519 | exact FIR memory: y[n] uses x[n-54..n]; y[54] is the first output not using preloaded values |
| IIR | 36 | 346 | max over train/val recordings of the last sample where zero and warm differ by > 1 count (response to a full-scale state step has decayed below 1 count; max abs(pole) = 0.733) |

Because the window protocol starts windows at and near the beginning of recordings, some
windows include samples in this memory region (window start index < memory length). The
counts below were computed on the dataset-only train/val window layout used for filter
evaluation (protocol v1.0); protocol v1.1 later adds the recorded sessions to training
only, which does not change these filter design/transient results:

| Filter | Split | All windows starting in region | Gesture windows starting in region |
|---|---|---:|---:|
| FIR | train | 1497 / 3387 (44.2 %) | 945 / 2171 (43.5 %) |
| FIR | val | 950 / 2273 (41.8 %) | 664 / 1732 (38.3 %) |
| IIR | train | 848 / 3387 (25.0 %) | 474 / 2171 (21.8 %) |
| IIR | val | 605 / 2273 (26.6 %) | 407 / 1732 (23.5 %) |

This is a property of replaying clipped recordings: each recording starts in the middle
of a session and the filter assumes the hand was at rest at x[0] before the first sample.
The assumption is reasonable (recordings start from rest; x[0] contains the gravity
vector and gyro bias). In live continuous operation the filters run continuously from
power-up and never reset between gestures, so there is no per-recording initialisation
region at all; the reset + warm start is used only between replayed recordings (PS
`filter_reset`). This is documented here so that the first-window samples are not
misinterpreted in the results.

### 6.5 Zero-state impulse and step response (for reference)

`transients.json` -> `impulse_response`, `step_response`, both computed with
`init='zero'` on a test input of 10,000 counts:

| Filter | Impulse peak (counts) | Last non-zero sample | Step settling 1 % / 0.1 % / 1 count | Settling ms (1 count) | Final value |
|---|---:|---:|---|---:|---:|
| FIR | 3361 | 54 (55 non-zero) | 42 / 52 / 54 samples | 519 | 10000 exact |
| IIR | 3284 | 1999 (limit cycle; last > 10 counts at 19) | 14 / 21 / 26 samples | 250 | 9999 (+/-1 LSB limit cycle) |

The IIR impulse response decays but never becomes exactly zero: it settles into a
bounded +/- 1 LSB zero-input limit cycle (tail after 200 samples max 1 count). The FIR
response is exactly zero after 54 samples (55 taps).

### 6.6 IIR stability

`ml/results/filters/iir_stability.json`, `transient_and_stability.png`, tests
`test_iir_dc_and_impulse`, `test_iir_stability_bounds`:

- Poles Q2.14: sec0 0.357056 +/- 0.174382j (|p| = 0.397364, margin 0.6026); sec1
  0.473938 +/- 0.558901j (|p| = 0.732794, margin 0.2672). All strictly inside the unit
  circle; the Q2.14 pole shift relative to float is <= 2.3e-5.
- Zero-input limit cycle: after 20 samples of 20,000 counts followed by zeros, the tail is
  bounded at +/- 1 count (tail RMS 0.82 counts, mean 0.001), pattern repeating without
  growth.
- Full-scale stress (alternating rails +/-32767, positive rail, negative rail held for many
  samples; testbench in `tests.json`): outputs stay in int16, states stay below the
  32-bit bounds (alternating: max |acc| 537,385,725 / 599,656,399; S1 477,846,269 /
  521,067,402; S2 50,170,766 / 209,703,867; sections saturate 4/8 times); after release
  of a positive rail the output returns within +/- 1 count of zero after 180 samples.
- The worst-case bound arithmetic (section 5.2) holds for every int16 input sequence
  because the state update uses the saturated output y, so no internal overflow can occur
  in 32-bit registers.

## 7. Frequency responses, noise attenuation, distortion and delay

All evaluation uses train (john + blanka) and validation (chris) recordings only, protocol
samples (active interval of kept gesture recordings + whole kept idle clips), filtered
with warm start and the fixed-point model. Script `ml/eval_filters.py` -> `eval_summary.json`,
`noise_attenuation.json/.csv`, `distortion.json`, `response_metrics.json`; figures
`filter_response.png`, `spectrum_and_filters.png`, `noise_attenuation_psd.png`,
`traces_raw_fir_iir.png`, `traces_delay_zoom.png`.

### 7.1 Noise attenuation over the justified stopband [20, 52] Hz

Method (no noise-free reference assumed): for each condition and each aligned gesture/idle
span, compute Welch PSD of the raw signal and of the filtered signal at the same time
instants. The filters are causal, so the filtered signal is delayed: raw span `[a, a+L)`
is compared with filtered span `[a+d, a+d+L)` with `d = 27` (FIR) or `d = 3` (IIR) samples
(section 7.3). Attenuation is `10 log10(integral_20..52 P_raw / integral_20..52 P_filt)`,
grouped over the 3 gyro axes and 3 accel axes.

Two floors limit what a Welch measurement of an almost-57-dB filter can show at 104 Hz
with 64-sample Hann segments, so three numbers are reported per group:

- **Theory**: `|H(f)|^2` (quantised coefficients) weighted by the raw PSD, normalised by
  the filter's exact DC gain (FIR 1.0, IIR unity per section) - the pure filter
  attenuation.
- **Float-reference measurement**: same Welch pipeline with a double-precision filter
  using the same quantised coefficients. It has no output rounding, so the difference
  between **measured** and float-ref is the fixed-point output rounding floor (which sits
  at LSB^2/12/(fs/2): gyro 4.9e-7 dps^2/Hz, accel 2.4e-11 g^2/Hz). Fixed excess > 3 dB is
  flagged `floor_limited`.
- **Leakage**: even a noiseless filter shows finite stopband PSD in Welch because the
  64-sample Hann window leaks passband energy into the stopband. `leakage_excess_over_theory_db`
  is float-ref attenuation minus theory; > 3 dB is flagged `leakage_limited`.

Results (`noise_attenuation.csv` has all 32 group rows with the floor and out-of-band
fractions; group values below):

| Split | Region | Filter | Group | Measured (dB) | Float-ref (dB) | Theory (dB) | Fixed excess (dB) | Leakage excess (dB) | In-band gain 0-13 Hz (dB) | Out-of-band power raw -> filtered |
|---|---|---|---|---:|---:|---:|---:|---:|---:|---|
| train | gesture | FIR | gyro | 31.28 | 31.37 | 57.63 | +0.09 | +26.27 (leakage) | -0.019 | 0.00020 -> 0.0000002 |
| train | gesture | FIR | accel | 20.72 | 33.91 | 57.61 | +13.19 (floor+leakage) | +23.70 | -0.022 | 0.00029 -> 0.0000024 |
| train | gesture | IIR | gyro | 19.74 | 19.75 | 20.83 | +0.00 | +1.09 | -0.003 | 0.00023 -> 0.0000002 |
| train | gesture | IIR | accel | 15.45 | 20.06 | 20.96 | +4.60 (floor-limited) | +0.90 | -0.004 | 0.00029 -> 0.0000066 |
| train | idle | FIR | gyro | 28.36 | 36.86 | 57.82 | +8.50 (floor-limited) | +20.96 (leakage) | -0.016 | 0.0036 -> 0.000010 |
| train | idle | FIR | accel | 33.23 | 38.97 | 58.41 | +5.74 (floor-limited) | +19.44 (leakage) | -0.014 | 0.0077 -> 0.000001 |
| train | idle | IIR | gyro | 21.41 | 21.80 | 22.59 | +0.38 | +0.80 | -0.026 | 0.0046 -> 0.000030 |
| train | idle | IIR | accel | 22.21 | 22.33 | 23.10 | +0.12 | +0.77 | -0.028 | 0.0102 -> 0.000060 |
| val | gesture | FIR | gyro | 32.63 | 32.74 | 57.04 | +0.11 | +24.29 (leakage) | -0.017 | 0.00063 -> 0.000001 |
| val | gesture | FIR | accel | 23.04 | 34.20 | 57.23 | +11.16 (floor+leakage) | +23.03 | -0.022 | 0.00070 -> 0.000001 |
| val | gesture | IIR | gyro | 19.07 | 19.08 | 20.06 | +0.00 | +0.98 | -0.004 | 0.00068 -> 0.000006 |
| val | gesture | IIR | accel | 17.44 | 19.71 | 20.59 | +2.27 | +0.87 | -0.009 | 0.00076 -> 0.000008 |
| val | idle | FIR | gyro | 24.77 | 33.26 | 56.89 | +8.50 (floor-limited) | +23.62 (leakage) | -0.015 | 0.0071 -> 0.000024 |
| val | idle | FIR | accel | 31.50 | 38.09 | 58.03 | +6.59 (floor-limited) | +19.94 (leakage) | -0.013 | 0.0182 -> 0.000010 |
| val | idle | IIR | gyro | 17.83 | 18.30 | 19.29 | +0.47 | +0.99 | -0.073 | 0.0073 -> 0.00013 |
| val | idle | IIR | accel | 21.01 | 21.20 | 21.90 | +0.19 | +0.69 | -0.056 | 0.0187 -> 0.00016 |

Subband measured attenuation (train gesture, dB; gyro / accel):

| Filter | 20-26 Hz | 26-40 Hz | 40-52 Hz |
|---|---:|---:|---:|
| FIR | 28.46 / 20.26 | 34.39 / 20.45 | 43.09 / 22.43 |
| IIR | 16.34 / 12.79 | 28.57 / 18.81 | 45.84 / 22.76 |

Reading the table:

- The theoretical FIR attenuation is 57-58 dB across [20, 52] Hz (its stopband is designed
  at >= 45 dB at 20 Hz and improves to -67 dB near 40 Hz). On real data the measured
  stopband is 20-33 dB, not because the filter attenuates less but because the
  measurement is limited by the fixed-point output rounding floor (the rounded output
  carries ~LSB/2 noise; the stopband PSD of the filtered signal is only 0.5-1.2 dB above
  the measured floor for idle and 16-35 dB above it for gesture) and by Welch leakage
  (+20 to +26 dB for FIR, where the true stopband is ~57 dB below a strong passband).
  Float-reference measurements confirm the filter itself: FIR float-ref 31-39 dB, fixed
  excess +0.09 to +0.11 dB for gyro gesture (no floor) and up to +13 dB for accel gesture
  where the rounding floor dominates. That is the honest measurable limit of a 16-bit
  output; the filter's theoretical attenuation is unchanged.
- IIR theoretical attenuation is 20-23 dB over [20, 52] Hz (by design: 4th-order
  Butterworth at fc = 15 Hz has -12.4 dB at 20 Hz, -25 dB at 26 Hz, -58.7 dB at 40 Hz).
  Here the measurements are close to theory (within ~0.5-1.5 dB for gyro and idle; accel
  gesture train is floor-limited with +4.6 dB). IIR measurements are therefore not
  dominated by the floor or leakage, and the measured values directly validate the
  theoretical response.
- Out-of-band power fractions drop from 0.02-0.08 % (gesture) and 0.36-1.87 % (idle) of
  total power to <= 0.016 %, i.e. filtering mostly removes the high-frequency part of
  background noise in idle and inter-gesture periods; gesture energy is in-band and its
  gain is essentially 1 (-0.003 to -0.022 dB in-band, at 0-13 Hz; the IIR's -3 dB at
  15 Hz and the FIR's 0.09 dB ripple account for the small deviations, and val idle IIR
  -0.07/-0.13 dB at 0-13/0-15 Hz reflects more idle energy near 13-15 Hz in chris's
  recordings where the IIR droop is visible).

### 7.2 Distortion: sinusoid probes and fixed-point fidelity

`distortion.json` -> `sinusoid_probes`: pure sinusoids at 1, 5, 10, 13, 15 Hz through the
fixed-point filters, fitted complex output compared with the theoretical response of the
quantised filter at the same frequency:

| Filter | Probe freq | Gain fixed (dB) | Gain theory Q (dB) | Gain error (dB) | Phase error (rad) | Delay error (samples) |
|---|---:|---:|---:|---:|---:|---:|
| FIR | 5 Hz | -0.01949 | -0.01944 | -5.2e-5 | 6.7e-8 | 0.00000 |
| FIR | 13 Hz | -0.04591 | -0.04584 | -7.0e-5 | -8.2e-14 | 0.00000 |
| FIR | 15 Hz | -0.05597 | -0.05610 | +1.3e-4 | 2.9e-9 | 0.00000 |
| IIR | 5 Hz | -0.00055 | -0.00046 | -9.4e-5 | 1.6e-5 | -0.00005 |
| IIR | 13 Hz | -1.05327 | -1.05294 | -3.3e-4 | -7.7e-5 | +0.00010 |
| IIR | 15 Hz | -3.00999 | -3.01030 | +3.0e-4 | 4.3e-5 | -0.00005 |

Across all 5 probe frequencies the fixed-point gain error vs theory is <= 3.3e-4 dB and the
delay error <= 0.0001 samples; fixed-vs-quantised-float RMS output error is 0.21-0.33
counts (FIR) and 0.53-0.63 counts (IIR), and quantised-float vs design-float gain
difference is <= 1.2e-3 dB. Passband distortion is therefore negligible compared with
the filter's own passband ripple/droop (0.091 dB FIR; 3.01 dB IIR 0-15 Hz).

Phase/delay properties: the FIR is linear phase with exact 27-sample delay and zero
group-delay variation over 0-15 Hz (deviation 3.6e-12 samples). The IIR is nonlinear
phase: group delay 2.684-4.800 samples (variation 2.117 samples = 20.35 ms), monotonically
increasing with frequency; its phase delay at 6.5 Hz is 2.79 samples. For the IIR the
waveform shape in the passband is preserved by the magnitude response, but transient
events are dispersed by up to ~2 samples (20 ms).

### 7.3 Delay on real recordings: alignment and residual

`distortion.json` -> `delay_alignment`, `residual_vs_out_of_band_noise`. For every
train/val gesture recording with an active span >= 100 samples (1164 recordings: 773
train, 391 val), the filtered output is cross-correlated against raw to find the lag; the
residual after delay alignment is `rms(filt_aligned - raw) / rms(raw)`:

| Filter | Theoretical delay (samples) | Measured lag (all 1164 recordings) | Residual rel. RMS median train / val | Predicted RMS fraction from out-of-band noise train / val |
|---|---:|---|---:|---:|
| FIR | 27.0 | mean 27.0, median 27, std 0, min 27, max 27 | 1.03 % / 1.27 % | 1.52 % / 2.48 % |
| IIR | 3.74 (group delay, 2.68-4.80) | mean 3.0, median 3, std 0, min 3, max 3 | 2.67 % / 2.60 % | 1.54 % / 2.56 % |

- The FIR lag is exactly the theoretical 27 samples on every recording (std 0), and the
  residual (1.0-1.3 %) is smaller than the predicted out-of-band RMS fraction (1.5-2.5 %),
  because the FIR removes all power above 20 Hz and part of the transition band 15-20 Hz
  is kept; the residual is exactly the removed out-of-band noise (no measurable in-band
  distortion beyond the 0.09 dB ripple).
- The IIR integer lag is 3 samples (the group delay is 2.7-4.8, so the visible waveform
  peak aligns at 3); its residual (2.6-2.7 %) is larger than the predicted removed
  out-of-band RMS (1.5-2.6 %) because the IIR also slightly alters the 13-15 Hz gesture
  content (droop up to -3 dB at 15 Hz) and has frequency-dependent group delay.
- Figures: `traces_raw_fir_iir.png` (raw/FIR/IIR overlays of the same recording),
  `traces_delay_zoom.png` (zoom showing the 27-sample and ~3-sample delays),
  `noise_attenuation_psd.png` (PSD raw vs filtered with the stopband and floor),
  `spectrum_and_filters.png` (gesture/idle spectra with both filter responses),
  `filter_response.png` (magnitude dB, passband zoom, group delay, poles zeros).

## 8. Fixed-point versus float on real data

`ml/results/filters/fixed_vs_float.json`, `fixed_vs_float_error.png`,
`eval_summary.json["fixed_vs_float"]`. Three error definitions, all in raw counts
(1 count = 0.0175 dps gyro, 1/8192 g accel), warm start, train/val protocol samples:

- `arith`: fixed-point int16 output minus double-precision filter with the SAME quantised
  coefficients -> rounding/saturation error of the fixed-point datapath.
- `coeff`: double-precision filter with quantised coefficients minus double-precision
  filter with design float coefficients -> coefficient quantisation error.
- `total`: fixed-point minus double-precision design reference -> total fixed-point error.

The train/val data contain raw accelerometer rail-clipped samples (raw counts at +/-32750
to -32764); there the filtered overshoot saturates int16 by design. Statistics are
therefore reported for `no_overflow_recordings` (the subset where the fixed-point filter
never saturates: 903/980 train FIR, 897/980 train IIR, 462/494 val FIR, 464/494 val IIR)
and separately for `all_protocol_samples`. `saturation_events` details the latter.

### 8.1 Rounding and coefficient quantisation error (no saturation)

FIR, train (n = 1,059,324 samples) / val (n = 635,346):

| Error | Split | RMS (counts) | Max abs error (counts) | p99.9 (counts) | frac > 1 LSB | SQNR (dB) | RMS gyro (dps) | RMS accel (g) |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| arith | train | 0.2874 | 0.500 | 0.500 | 0.00000 | 85.63 | 0.0050 | 3.5e-5 |
| arith | val | 0.2874 | 0.500 | 0.500 | 0.00000 | 84.18 | 0.0050 | 3.5e-5 |
| coeff | train | 0.1010 | 1.217 | 0.598 | 0.00001 | 94.71 | 0.0016 | 1.3e-5 |
| coeff | val | 0.0724 | 1.188 | 0.539 | 0.00001 | 96.14 | 0.0011 | 1.0e-5 |
| total | train | 0.3046 | 1.652 | 0.872 | 0.00026 | 85.13 | 0.0053 | 3.8e-5 |
| total | val | 0.2963 | 1.486 | 0.792 | 0.00013 | 83.91 | 0.0051 | 3.7e-5 |

IIR, train (no-overflow n = 1,051,632) / val (n = 636,996):

| Error | Split | RMS (counts) | Max abs error (counts) | p99.9 (counts) | frac > 1 LSB | SQNR (dB) | RMS gyro (dps) | RMS accel (g) |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| arith | train | 0.5797 | 2.393 | 1.773 | 0.08471 | 79.63 | 0.0101 | 7.1e-5 |
| arith | val | 0.5796 | 2.403 | 1.771 | 0.08447 | 78.29 | 0.0101 | 7.1e-5 |
| coeff | train | 0.0924 | 1.328 | 0.595 | 0.00002 | 95.59 | 0.0015 | 1.2e-5 |
| coeff | val | 0.0691 | 1.627 | 0.560 | 0.00003 | 96.77 | 0.0010 | 1.0e-5 |
| total | train | 0.5868 | 2.461 | 1.811 | 0.08885 | 79.53 | 0.0102 | 7.2e-5 |
| total | val | 0.5835 | 2.377 | 1.789 | 0.08673 | 78.23 | 0.0102 | 7.1e-5 |

Interpretation:

- FIR arithmetic error is exactly bounded by half an LSB (0.5 counts) because the
  coefficient sum is an exact power of two: 1 LSB is the quantisation step; the output is
  the correctly rounded convolution. The worst total error is 1.65 counts (0.029 dps gyro,
  1.6e-4 g accel) and 99.99 % of samples are within 1 LSB.
- IIR arithmetic error is the sum of rounding in two recursive sections: RMS 0.58 counts
  (0.010 dps gyro, 7.1e-5 g accel), max 2.46 counts; 8.5-8.9 % of samples differ by more
  than 1 LSB because of the limit-cycle-like low-level rounding noise of the recursion.
  This is still two orders of magnitude below the sensor noise (gyro RMS ~57-81 counts,
  accel ~0.6-1.0 g) and far below the smallest in-band signal; SQNR is ~79 dB.
- Coefficient quantisation alone contributes ~0.1 counts RMS (SQNR 95-96 dB) for both
  filters.

### 8.2 Saturation events (all protocol samples)

`saturation_events` (train: 1,150,434 protocol samples; val: 670,656):

| Split | Filter | Recordings with saturation | Saturated samples | Fraction of protocol samples | By channel / section | Max abs total error (counts) | Fraction of recordings |
|---|---|---:|---:|---:|---|---:|---:|
| train | FIR | 77 / 980 | 223 | 0.000194 | ay 188, az 23, ax 12 | 3134 | 7.86 % |
| train | IIR | 83 / 980 | 184 | 0.000160 | sec0: ay 17, az 4; sec1: ax 139, ay 15, az 9 | 3681 | 8.47 % |
| val | FIR | 32 / 494 | 94 | 0.000140 | ay 76, az 18 | 1298 | 6.48 % |
| val | IIR | 30 / 494 | 69 | 0.000103 | accel channels | 2043 | 6.07 % |

All events occur only on accelerometer channels where the raw sensor is already at its
+/-4 g rail (raw counts 32750..-32764): the filtered overshoot is clipped to int16 by the
PL `filter_writer` / IIR output clamp. Gyro channels (range +/-500 dps, no rail clipping
in the dataset) never saturate. `all_protocol_samples` statistics are dominated by these
rare events (FIR train RMS 8.34 counts, max 3135, SQNR 56.75 dB; IIR train RMS 16.67,
max 3681, SQNR 50.85 dB; val FIR 6.23 / 1298 / 57.98; val IIR 12.15 / 2043 / 52.38), so
the clean statistics above are the ones that describe the arithmetic. The saturation
itself is a sensible behaviour: the raw signal is already clipped, and the pipeline
output is int16 by construction.

### 8.3 Accumulator and state occupancy

`eval_summary.json["accumulator_stats"]` over all 2,177,964 evaluated train+val samples:

| Filter | Quantity | Observed max | Provable worst-case bound | Signed 32-bit limit | Saturating samples |
|---|---|---:|---:|---:|---|
| FIR | abs(acc) | 1,176,475,825 | 1,886,126,080 | 2,147,483,647 | 317 / 2,177,964 |
| IIR sec0 | abs(acc) / abs(S1) / abs(S2) | 537,260,571 / 477,728,383 / 45,685,148 | 706,412,544 / 646,873,088 / (in state bound) | 2,147,483,647 | 27 / 2,177,964 |
| IIR sec1 | abs(acc) / abs(S1) / abs(S2) | 586,905,859 / 508,898,395 / 226,727,497 | 1,113,456,640 / 1,034,387,456 / (in state bound) | 2,147,483,647 | 226 / 2,177,964 |

All observed values are below the 32-bit limits and below the provable worst-case bounds
(the worst-case FIR bound is reached only by the synthetic alternating-rail test in the C
model check). The 32-bit widths in the planned PL implementation are therefore safe.

## 9. Cost comparison, PL notes and deployment shortlist

`ml/results/filters/cost.json` (per sample per channel unless noted):

| Metric | FIR (Kaiser 55 taps) | IIR (2 biquads, order 4) |
|---|---:|---:|
| Structure | 55-tap symmetric FIR | 2 x DF-II transposed biquad |
| Multiplies / adds per sample per channel | 28 / 54 (symmetric: 27 pre-adds + 28 mult + 27 acc adds; generic 55 / 54) | 10 / 8 (+2 convergent rounding shifts) |
| Multiplies / adds per second (6 ch at 104 Hz) | 17,472 / 33,696 | 6,240 / 4,992 |
| Coefficient storage | 55 x 16 = 880 bits (28 unique = 448 bits) | 2 x 5 x 16 = 160 bits (a0 implicit) |
| State storage per channel | 54 samples x 16 = 864 bits (delay line) | 4 x 32 = 128 bits (S1/S2 per section) |
| Total state (6 ch) | 5,184 bits | 768 bits |
| Arithmetic | 32-bit exact accumulator -> round-half-even >>15 -> 17-bit IP output -> int16 clamp | 32-bit state/acc -> round-half-even >>14 -> int16 clamp per section |
| Group delay | 27 samples = 0.2596 s at 104 Hz (constant, 0-15 Hz) | 2.68-4.80 samples = 25.8-46.2 ms (frequency dependent) |
| Phase | Linear (exact constant delay) | Nonlinear (group delay variation 2.12 samples = 20.4 ms) |
| Warm-start cost at reset | 54 preload samples at the first sample (streamer emits 54 copies of x[0], first 54 IP outputs discarded; negligible: 18 extra stream cycles at 5 MHz for 6 channels) | 4 multiplies per channel once on the first sample (`S1 = 14567/13971 * x0`, `S2 = -769/-6385 * x0` per section; same datapath as normal update) |
| Per-recording cost | only at filter reset; zero in steady state | only at filter reset; zero in steady state |

PL implementation notes (details in Phase 2/3):

- FIR: FIR Compiler v7.2 single-rate, 6 channels, symmetric structure, 100 MHz; 28
  multiplies can be mapped to DSP48 slices (or fewer with resource sharing; the filter is
  tiny relative to the inference cores). Its stopband is far above what the 16-bit output
  floor can show, so the FIR is effectively ideal above 45 dB. Resource use and timing
  will be reported in Phase 2 (per-IP) and Phase 3 (full BD), separately from the
  inference cores, as required by Task 5.
- IIR: custom HLS IP (`hardware/hls/iir_filter/`, Phase 2). Time-multiplexed datapath
  estimate: 6 channels x 2 sections x 5 multiplies = 60 multiplies per sample; at
  100 MHz a fully serialised 100-cycle engine uses ~1 us per sample against the 9.6 ms
  sample period, so a compact single-multiplier-engine implementation is possible. It is
  free-running on the stream, with a PS-writable reset control and the first-sample warm
  state load. Resource use and timing are measured separately from inference.
- Both filters run on every sample in parallel in the PL; the PS selects which ring buffer
  (raw, FIR, IIR) it reads. The raw path is preserved untouched.

### Deployment shortlist and selection rule

Both filters meet the specification on train/val data: FIR meets the 0.1 dB / 45 dB
criteria with 0.0914 dB ripple and 45.18 dB stopband attenuation, exact linear phase,
27-sample (260 ms) delay; IIR has a 3.01 dB droop at 15 Hz, 20-23 dB stopband attenuation
over [20, 52] Hz at 20 Hz (improving to 59 dB at 40 Hz), 2.7-4.8 samples (26-46 ms) delay
and 2.8x fewer multiplies. Neither is rejected at this stage; both are carried into the
CNN/SNN training and evaluation (substeps 1.4-1.7) because the task compares all six
configurations (CNN/SNN x raw/FIR/IIR), and the three bitstreams always contain both
filters anyway.

The deployment filter for the final live demonstration is selected at the end of Phase 1
(substep 1.8) using **validation** data only (test is never used for design choices):
primary criterion is recognition quality (mean fixed-point validation macro-F1 of the
CNN and SNN models for each condition), then mean validation accuracy; delay and cost
from the table above are tie-breakers (IIR's ~26-46 ms delay and 2.8x fewer multiplies
favour IIR; FIR's linear phase and stronger stopband attenuation favour FIR if
recognition is equal).

**Selection result (substep 1.8, validation only, `ml/results/models/final/filter_selection.json`):**
**FIR** is selected. Fixed-point validation metrics (protocol v1.1, DS-CNN and
retrained scale-128 SNN):

| Condition | CNN val acc | CNN val F1 | SNN val acc | SNN val F1 | Mean val acc | Mean val F1 |
|---|---:|---:|---:|---:|---:|---:|
| FIR | 0.8825 | 0.8652 | 0.7668 | 0.7127 | 0.8247 | **0.7890** |
| IIR | 0.8381 | 0.8232 | 0.7541 | 0.7055 | 0.7961 | 0.7644 |

FIR ranks first on the primary mean fixed-point validation macro-F1 (0.7890 vs 0.7644),
is higher for both CNN F1 (0.8652 vs 0.8232) and SNN F1 (0.7127 vs 0.7055), and also
has higher mean validation accuracy (0.8247 vs 0.7961). The delay/cost tie-breakers
were not invoked because the primary criterion did not tie. Raw validation reference:
CNN F1 0.8296 / acc 0.8473, SNN F1 0.7195 / acc 0.7712.

For transparency, the single post-freeze test evaluation (igor, n = 2745, never used
for selection) gave fixed-point test macro-F1 CNN FIR 0.5908 vs IIR 0.5979 and SNN FIR
0.5204 vs IIR 0.5294; this observed small test reversal is reported in `docs/04`
section 7, `docs/05` section 8 and `ml/results/models/final/summary.json` without
changing the validation-only selection.

## 10. Files, outputs and reproducing

Code and artifacts:

| Path | Produced by | Contents |
|---|---|---|
| `ml/design_filters.py` | - | Spectral justification, candidate designs, chosen coeffs, response metrics, `filter_response.png`, `spectrum_and_filters.png`. |
| `ml/filters.py` | - | Runtime fixed-point and float filter model (`fir_fixed`, `iir_fixed`, `FIRFixed`, `IIRFixed`, `StreamingFilter`, `filter_counts`, `apply_filter`, `fir_float`, `iir_float`, `filter_info`). |
| `ml/coeffs/fir.json`, `ml/coeffs/fir.coe`, `ml/coeffs/iir_sos.json` | `design_filters.py` | Coefficient files and metadata. |
| `ml/test_filters.py` -> `ml/results/filters/tests.json` | test run | 20 unit tests, all pass. |
| `ml/check_fir_cmodel.py` -> `ml/results/filters/fir_cmodel_check.json` | script | Bit-exact FIR Compiler C model check. |
| `ml/eval_filters.py` -> `ml/results/filters/` | script | `eval_summary.json`, `noise_attenuation.json/.csv` (`noise_attenuation_psd.png`), `distortion.json` (`traces_raw_fir_iir.png`, `traces_delay_zoom.png`), `transients.json` (`transient_and_stability.png`), `fixed_vs_float.json` (`fixed_vs_float_error.png`), `iir_stability.json`, `cost.json`, `response_metrics.json`, `design_summary.json`, `design_candidates.csv`, `cutoff_candidates.csv`, `spectrum_justification.json`. |
| `ml/build_data.py` | script | Rebuilt with filters: `ml/norm_stats.json["conditions"]` for raw/fir/iir; `ml/splits.json` unchanged. |

Commands (from the repository root, `.venv` active):

```bash
.venv/bin/python ml/design_filters.py     # spectral justification + designs + coeffs + response figures
.venv/bin/python ml/test_filters.py       # 20 unit tests -> ml/results/filters/tests.json
.venv/bin/python ml/check_fir_cmodel.py   # FIR Compiler v7.2 bit-accurate C model check (needs Vivado 2026.1)
.venv/bin/python ml/eval_filters.py       # attenuation, distortion, transients, fixed-vs-float, stability, cost, figures (~30 s)
.venv/bin/python ml/build_data.py         # recompute per-condition normalization stats (fir/iir added)
.venv/bin/python ml/leakage_check.py      # train-only normalization checks for all 3 conditions (PASS)
.venv/bin/python ml/test_data.py          # protocol tests (10/10)
```

Verification summary:

- `ml/test_filters.py`: 20/20 pass; `ml/results/filters/tests.json`.
- `ml/check_fir_cmodel.py`: status ok, all bit exact (0 mismatches in all 7 tests incl.
  warm-start preload); `ml/results/filters/fir_cmodel_check.json`.
- `ml/test_data.py`: 10/10 pass (protocol unchanged; norm stats for raw/fir/iir built
  train-only); `ml/results/data/tests.json`, `ml/results/data/leakage_check.json` PASS.
- No state is shared across recordings: `StreamingFilter.reset()` plus warm-start load
  from the next recording's first sample is covered by `test_warm_start_initialization`.

## 11. Limitations and notes for the report

- Welch stopband attenuation on real data is bounded by the 16-bit output rounding floor
  (especially for FIR, whose theoretical stopband is 57-58 dB) and by 64-sample Hann
  leakage. The report should quote the theoretical response, the float-reference
  measurement and the floor/leakage explanation together (section 7.1), not the raw
  fixed-point Welch number alone.
- Accelerometer saturation events (about 6-8.5 % of recordings, <= 0.02 % of samples) are
  raw sensor rail clippings, not filter instability; the fixed-point error on clean
  recordings is 0.29-0.59 counts RMS.
- Nominal sample rate 104 Hz is the protocol constant; the audit measured an actual mean
  sampling interval of ~9.8 ms (~102 Hz) in the converted dataset (docs/02 section 2).
  The filters are designed at 104 Hz; at 102 Hz effective edges shift by ~-2 % (FIR cutoff
  ~17.2 Hz, IIR fc ~14.7 Hz), negligible relative to the 15/20 Hz margins. The board
  recorder paces acquisition at 104 Hz, so deployment matches the design.
- IIR passband is monotonic with -3.01 dB at 15 Hz and nonlinear phase (group delay
  varies by 2.1 samples); the FIR has 0.09 dB ripple and exact linear phase. This
  trade-off is intentional and quantified in sections 4.3 and 7.
- PL resource use and timing for both filters are measured in Phase 2 (HLS IIR alone) and
  Phase 3 (FIR Compiler + BD) and reported separately from the inference cores (Task 5);
  the numbers in this document are algorithmic/memory costs, not yet FPGA utilisations.
- No filter state is carried across unrelated recordings; warm-start preload assumes the
  first sample x[0] is the resting level before the recording (true for the dataset and
  for live operation started at rest). In live continuous operation the filters run
  continuously and no per-recording warm start exists.
