# 02 - Dataset and Protocol

Status: **substep 1.1 (dataset audit) and substep 1.2 (protocol) complete; protocol
v1.1** (2026-12-24). Protocol v1.1 adds the own recorded `train_pool` sessions
(`dataset/dataset_recorded/session_ruben`, `session_aitor`) to the training split only;
validation (chris) and test (igor) are unchanged and `own_test` sessions are excluded.
Own-recording tooling is documented in `docs/11-recording-session-guide.md`.

- Sections 1-5 are the dataset facts established by the audit of the converted dataset
  (`ml/data_audit.py`, results in `ml/results/dataset/`); section 3 also summarizes the
  own recorded clips now included in protocol v1.1.
- Sections 6-9 are the experimental protocol: decisions and justification (section 6),
  exact specification (section 7), integrity checks and tests (section 8), files and
  commands (section 9). The protocol is implemented in `ml/data.py`
  (`PROTOCOL_VERSION = "1.1"`); generated artifacts are `ml/splits.json`,
  `ml/norm_stats.json` and `ml/results/data/`.

## 1. Source and structure

- Used: `dataset/dataset_converted/` (converter v2), produced by
  `dataset/dataset_tools/convert_classmate_dataset.py` from
  `dataset/dataset_raw/` (kept for provenance). `dataset_converted_BAD_axgx_swap/`
  is an older buggy conversion and is **never used**. `small_square_dataset_Ale/`
  is not part of the main dataset and is not used.
- 4 users/sessions (`session_john`, `session_blanka`, `session_chris`,
  `session_igor`), 5 classes: `circle`, `idle`, `square`, `stroke`, `triangle`.
- One CSV per recording; header `time,seq,gx,gy,gz,ax,ay,az`. File layout:
  `dataset_converted/session_<user>/<class>/<class>_<NNN>.csv`.
- Converter v2 (see its docstring): fixed a one-column rotation in the source
  columns (checked with the gravity direction in still parts), rescaled gyro
  from the source +-250 dps setting to the +-500 dps scale used by our board,
  dropped 1 malformed row, skipped recordings shorter than 104 samples (1 s),
  and kept 1990 of 2000 source files. `manifest.csv` and `meta.json` record
  this.
- Own recordings (protocol v1.1): `dataset/dataset_recorded/session_ruben` and
  `session_aitor`, recorded with the substep 1.2.1 recorder and already converted
  by the host to the same count scales. Each session has 150 kept clips
  (30/class; gestures 415 samples = 4.0 s, idle 311 samples = 3.0 s). Both
  sessions have `role=train_pool` in `recording_log.json` and are included in the
  **training split only**; `own_test` sessions (none present at the v1.1 freeze)
  are never part of training, validation or model selection.
- What the provided data does **not** document: exact sensor mounting/board
  axes relative to the hand, the physical size/speed of each gesture, the
  start/end procedure, and session dates. Known from the converter notes: the
  source board used LSM6DSO at CTRL1_XL=0x40 (+-4 g, 104 Hz ODR),
  CTRL2_G=0x40 (+-250 dps, 104 Hz ODR), CTRL3_C=0x44, with only the IMU internal
  anti-aliasing (accel LPF1 52 Hz, gyro LPF 33 Hz) and no other filtering.
  These gaps are limitations to state in the report.
- Sensor identity note (substep 1.2.1): the PYNQ-Z2 board's own Pmod IMU is an
  LSM6DSO32 (WHO_AM_I 0x6C); on it `CTRL1_XL = 0x40` is +-4 g (8192 counts/g)
  and `CTRL2_G = 0x44` is +-500 dps (0.0175 dps/count), consistent with the
  converted dataset counts and with the converter's rescale. Own recordings
  (docs/11) are converted in the host to these same count scales.

## 2. Sampling, timing and units

| Item | Value |
|---|---|
| ODR / nominal sample rate | 104 Hz |
| Time column | synthetic `time = seq * 9.615 ms` (exactly one diff value; max deviation from 9615 us = 7.4e-16 s) |
| `seq` | contiguous `0..N-1` in all 1990 files (no missing samples) |
| Real acquisition rate | ~102 Hz per converter notes; not recoverable from the synthetic timestamps |
| Accel units | int16 counts, +-4 g full scale, 8192 counts/g |
| Gyro units | int16 counts, rescaled from +-250 dps source to +-500 dps scale: 0.0175 dps/count (17.5 mdps/LSB) |
| Gyro observed range | +-16382 counts (= +-286.7 dps; upper half of int16 unused because of the //2 rescale) |
| Channel order | `gx, gy, gz, ax, ay, az` (board frame, as recorded) |

Consequent notes: durations computed from the synthetic grid are ~1.9% shorter
than real time if the real rate is 102 Hz; the rate difference is documented
wherever delay/latency is discussed. Filter design uses the nominal 104 Hz
sample rate (same number the hardware acquisition paces at).

## 3. Counts, rows and durations

Kept recordings per user and class (`ml/results/dataset/class_counts.csv`):

| user | circle | idle | square | stroke | triangle | total |
|---|---|---|---|---|---|---|
| john | 97 | 100 | 98 | 100 | 100 | 495 |
| blanka | 100 | 100 | 100 | 100 | 100 | 500 |
| chris | 100 | 100 | 100 | 99 | 98 | 497 |
| igor | 100 | 99 | 100 | 99 | 100 | 498 |
| **total** | **397** | **399** | **398** | **398** | **398** | **1990** |

- Source files in: 2000; kept: 1990; skipped: 10 (all "samples < 104":
  chris stroke 12, chris triangle 16/13, igor idle 51, igor stroke 83, john
  circle 96/103/80, john square 103/66); 1 malformed row dropped (john stroke
  108). Full list: `ml/results/dataset/manifest_skipped.csv`.
- Total samples: 509,118. Rows per clip: min 108, median 241, max 636
  (1.03 s to 6.11 s on the synthetic grid).
- Total duration: ~4876 s (~81 min) for the converted dataset. The 300 own
  recorded clips add 118,260 samples (~1137 s), all kept.

Recording counts by source (protocol v1.1):

| source | circle | idle | square | stroke | triangle | total |
|---|---|---|---|---|---|---|
| converted kept | 397 | 355 | 398 | 398 | 398 | 1946 |
| recorded kept (`train_pool`) | 60 | 60 | 60 | 60 | 60 | 300 |
| **total kept** | **457** | **415** | **458** | **458** | **458** | **2246** |

Files on disk: 2290 (1990 converted + 300 recorded); kept 2246; excluded 44
(converted idle only; recorded excluded 0). Total kept samples 614,589.
- Duration by class in seconds (`duration_stats_by_label.csv`):

| label | count | min | median | mean | max |
|---|---|---|---|---|---|
| circle | 397 | 1.07 | 2.01 | 2.23 | 6.11 |
| idle | 399 | 1.08 | 2.59 | 2.70 | 6.10 |
| square | 398 | 1.39 | 2.56 | 2.81 | 6.01 |
| stroke | 398 | 1.03 | 1.95 | 2.05 | 5.24 |
| triangle | 398 | 1.40 | 2.37 | 2.46 | 4.42 |

## 4. Channel statistics and saturation

Global statistics over all 509,118 samples (`channel_stats.csv`,
`channel_correlation.csv`):

| ch | min | max | mean | std | p1 | p50 | p99 |
|---|---|---|---|---|---|---|---|
| gx | -16382 | 16382 | 19.7 | 3986.7 | -13284 | 7 | 12732 |
| gy | -16382 | 16382 | -256.8 | 2848.6 | -9946 | 8 | 8882 |
| gz | -16382 | 16382 | -95.2 | 4440.6 | -15309 | -23 | 15840 |
| ax | -32764 | 32750 | -2566.9 | 6690.0 | -17696 | -3020 | 20136 |
| ay | -32764 | 13919 | -62.6 | 4808.1 | -13376 | 18 | 7847 |
| az | -32750 | 32764 | -2581.2 | 5339.2 | -16341 | -2434 | 10645 |

- No sample reaches the exact int16 limits (-32768/+32767); gyro cannot reach
  them because of the rescale.
- **Accel near/at full scale**: 746 accel samples are >= 32000 counts
  (0.05% of accel samples); 625 >= 32500; 588 >= 32600; 541 >= 32700; 156
  samples sit at the observed ceiling |accel| = 32764. These come from 136
  clips (accel >= 32000: square 80, circle 40, stroke 11, triangle 5, idle 0),
  mostly on `ax` (620 samples; ay 52, az 74). 31 clips contain samples at the
  32764 ceiling, i.e. acquisition clipping during fast movements near +-4 g.
  Consequence: input clipping is part of the real signal chain; filters and
  fixed-point datapaths must handle near-full-scale inputs without adding
  overflow/wrap-around. Details: `audit.json` -> `saturation`.
- Axis correlation is low (largest |r| = 0.22 between ay and az), consistent
  with independent axes of one sensor.

## 5. Activity, gesture structure and anomalies

Median motion energy per class (`motion_energy_by_label.csv`):

| label | gyro RMS [dps] | accel dynamic RMS [g] | mean accel magnitude [g] |
|---|---|---|---|---|
| circle | 155.4 | 0.895 | 1.200 |
| idle | 2.7 | 0.023 | 0.992 |
| square | 110.8 | 0.851 | 1.148 |
| stroke | 109.1 | 0.775 | 1.100 |
| triangle | 122.0 | 0.867 | 1.194 |

Idle |accel| range per clip 0.965-1.099 g (median 0.992), matching `meta.json`.

**Activity heuristic** (audit only): a sample is "active" when |gyro| > 15 dps;
quiet margins are the samples before the first / after the last active sample.
Results (`clip_activity.csv`, `audit.json` -> `structure`):

- Gesture clips (1591): active fraction median 0.799 (min 0.214, q05 0.467);
  stroke is the slowest class (median 0.641). 245 clips start active at sample
  0 and 855 end active at the last sample (no pre/post padding). 30 clips have
  >= 1 s trailing quiet (6 have >= 2 s; max 384 samples = 3.69 s).
- Some clips are much longer than their gesture: e.g.
  `session_chris/circle/circle_059.csv` (6.11 s) has ~2 s of gesture then ~4 s
  of quiet. Labelling all windows of a whole clip with its class would train
  and test the models on quiet data labelled as a gesture (the failure mode of
  the first attempt). See figure `activity_profiles.png`.
- **Idle contamination**: 44 of 399 idle clips are flagged
  (`ml/results/dataset/idle_contaminated.csv`) because they contain movement:
  active_frac > 5% or gyro RMS > 20 dps (john 11, blanka 4, chris 3, igor 26).
  22 idle clips have gyro RMS > 20 dps, 9 > 50 dps and 2 > 100 dps; the worst
  are `session_igor/idle/idle_066.csv` (137 dps RMS) and `idle_052.csv`
  (129 dps RMS), which are as active as gesture clips. These are recordings
  labelled idle that contain real motion; they contradict the idle label.
- **Orientation is not fixed**: idle mean accel vector per user [g] is john
  [-0.02, 0.78, -0.13], blanka [0.05, -0.09, -0.98], chris [-0.43, 0.14, -0.14],
  igor [-0.26, 0.02, -0.21]; for chris/igor the mean vector magnitude is only
  0.48/0.33 g because the orientation changes within/between idle recordings.
  The axes are not aligned to a common reference frame across users or clips;
  gravity direction is a per-recording nuisance for a model generalizing to
  held-out user igor. (Not a data corruption; documented as a property for the
  protocol and the later robustness discussion.)

All integrity checks passed (`audit.json` -> `checks`): files on disk match
manifest (1990), no missing/extra files, counts match meta, rows match
manifest, seq contiguous everywhere, time grid consistent, all values fit
int16, no parse errors, idle |accel| matches meta, glitches_256 = 0 as in meta,
no duplicate recordings.

## 6. Protocol decisions (substep 1.2)

User choices given for this substep: (a) discard idle clips that do not truly
represent an idle state, (b) choose and validate window parameters from
statistics and document the decision and output, (c) ignore the quiet tails of
gesture clips (idle is represented by the kept idle clips; with rotation
augmentation it should be clearly recognizable).

| # | Decision | Rule / value | Where |
|---|---|---|---|
| 1 | Idle label quality | Exclude an idle clip if its active fraction is > 5 % | `ml/data.py: idle_is_valid`, `IDLE_MAX_ACTIVE_FRAC = 0.05` |
| 2 | Gesture active interval | 5-sample (48 ms) moving average of gyro magnitude > 15 dps | `ml/data.py: active_mask`, `active_interval` |
| 3 | Quiet tails | Ignored: no gesture windows there and no idle windows from gesture clips | `ml/data.py: gesture_window_starts`, `idle_window_starts` |
| 4 | Window length | W = 150 samples = 1.442 s | `ml/data.py: WINDOW` |
| 5 | Hop | 25 samples = 0.240 s (83.3 % overlap, 4.16 windows/s) | `ml/data.py: HOP` |
| 6 | Normalization | Per channel, per condition, train-only statistics, physical units | `ml/data.py: fit_norm_stats`, `ml/norm_stats.json` |
| 7 | Augmentation | Training-only random SO(3) rotation per window (gyro and accel together) | `ml/data.py: rotate_windows` |
| 8 | Split | User-wise: train john+blanka+recorded train_pool (aitor, ruben), validation chris, test igor | `ml/data.py: SPLIT_BY_USER`, `ml/splits.json` |

### 6.1 Idle label-quality rule

The audit (section 5) found 44 of 399 idle clips containing real movement
(gyro RMS up to 137 dps). A clip labelled idle that contains motion teaches the
model the wrong class, so those clips are discarded from all splits.

- **Rule**: a sample is active when the gyro magnitude
  `sqrt(gx^2 + gy^2 + gz^2)` exceeds 15 dps (same heuristic as the audit, in
  counts space: `|gyro| > 15 / 0.0175 = 857.14` counts). A recording is kept as
  idle iff `active_fraction <= 0.05`.
- **Why this rule**: it is a single objective threshold on the clip itself,
  independent of any model or test result and applied identically to all users;
  it does not depend on the split. The threshold sits in a clean gap: the
  highest kept idle clip has active fraction 0.0444, the lowest excluded clip
  0.0522, and the lowest gesture clip 0.2143. The 44 clips excluded by the rule
  coincide exactly with the audit list (`ml/results/dataset/idle_contaminated.csv`,
  union of active_frac > 5 % and gyro RMS > 20 dps); the 22 clips with gyro RMS
  > 20 dps are all inside the 44. Verified by `ml/leakage_check.py`.
- **Result**: 44 converted clips excluded (john 11/100, blanka 4/100, chris 3/100,
  igor 26/99); all 60 recorded idle clips pass the rule, so 415 idle clips are kept
  in total (355 converted + 60 recorded). Gesture clips are not affected. The
  excluded list with `active_frac` and `gyro_rms_dps` is
  `ml/results/data/excluded_idle.csv`.
- **Limitation to state in the report**: the rule removes clips rather than
  relabelling them; the gesture labels were not audited the same way because
  motion is expected there. Test-user idle recall is measured on the 73
  remaining igor idle clips.

### 6.2 Gesture active interval and quiet tails

- **Active mask**: convert gyro to dps, take the per-sample magnitude, smooth
  with a centered 5-sample moving average (48 ms, `scipy.ndimage.uniform_filter1d`
  with `mode="nearest"`), active where the smoothed magnitude > 15 dps.
  Smoothing avoids single-sample gyro spikes (present in quiet regions; see
  `activity_profiles.png`) creating false activity, while shifting the gesture
  boundaries by at most ~2 samples.
- **Active interval** `[a, b)`: first and last active sample + 1. Every kept
  gesture clip has a non-empty interval (0 fallback cases in 2246 kept clips).
- **Quiet tails are ignored** (user choice c): before `a` and after `b` no
  gesture window is produced, and these quiet samples are **not** used as idle
  data. Idle windows come only from kept idle clips. Rationale: quiet tails
  are the hand resting in the gesture's final posture (a different distribution
  from genuinely idle recordings), and idle already has 355 clean clips; the
  rotation augmentation is expected to make idle clearly recognizable. This is
  a change from the first attempt, which labelled whole clips and therefore
  trained and tested gestures on quiet data.

### 6.3 Window length and hop (statistics-driven choice)

`ml/window_analysis.py` evaluates candidate window lengths W and hops on the
kept recordings with the rules above. Metrics for gesture clips:

- **Span coverage** = mean over clips of `min(1, W / span)`: the fraction of the
  active gesture visible in one window (1.0 = the whole gesture fits).
- **span > W**: fraction of gesture clips whose active span is longer than W
  (one window cannot hold them; the sliding windows cover them in steps of HOP).
- **n < W / padded**: kept recordings shorter than W, which need mirror padding.

Window-length candidates (hop = 25):

| W | s | mean span coverage | frac span > W | kept clips n < W | padded recordings | windows (train/val/test) | total |
|---|---|---|---|---|---|---|---|
| 96 | 0.923 | 0.5257 | 0.9880 | 0 | 0 | 7264/3310/3751 | 14325 |
| 100 | 0.962 | 0.5471 | 0.9814 | 0 | 0 | 7074/3214/3674 | 13962 |
| 112 | 1.077 | 0.6093 | 0.9541 | 1 (0.04 %) | 1 (0.04 %) | 6429/2991/3453 | 12873 |
| 128 | 1.231 | 0.6862 | 0.8919 | 7 (0.31 %) | 7 (0.31 %) | 5688/2673/3157 | 11518 |
| 140 | 1.346 | 0.7378 | 0.8318 | 21 (0.93 %) | 21 (0.93 %) | 5083/2463/2933 | 10479 |
| **150** | **1.442** | **0.7769** | **0.7772** | **46 (2.05 %)** | **46 (2.05 %)** | **4654/2273/2745** | **9672** |
| 160 | 1.538 | 0.8118 | 0.7078 | 87 (3.87 %) | 87 (3.87 %) | 4243/2125/2576 | 8944 |
| 180 | 1.731 | 0.8690 | 0.5691 | 237 (10.55 %) | 237 (10.55 %) | 3487/1819/2254 | 7560 |
| 200 | 1.923 | 0.9106 | 0.4266 | 462 (20.57 %) | 462 (20.57 %) | 2837/1553/1939 | 6329 |

**Selection criteria** (in `ml/results/data/window_analysis.json` -> `selection_criteria`):

1. maximize the mean fraction of the active span visible in one window;
2. keep mirror padding rare: at most ~3 % of kept recordings;
3. window cost grows linearly with W (CNN MACs, SNN time steps), so stop at the
   elbow.

**Decision: W = 150 samples (1.442 s).** Coverage rises from 0.547 at the first
attempt's W=100 to 0.777 at W=150, while padding stays at 2.05 % of kept
recordings (all padded clips are converted clips; recorded `train_pool` clips are
never padded). W=160 adds +3.5 points of coverage but nearly doubles padded
clips (3.87 %); from W=180 the padding exceeds 10.5 % for diminishing coverage
gains. The first attempt's W=100 misses about 45 % of the average gesture span,
which matches its weak stroke recall (stroke is the slowest class: coverage at
W=100 is 0.708, and square is 0.438). Model-level confirmation of W=150 on the
validation user is carried out in substeps 1.4/1.5; this substep's decision
rests on the signal statistics only.

Per-class metrics at the chosen W = 150:

| class | recordings | mean coverage | frac span > W | clips n < W | windows train/val/test | total |
|---|---|---|---|---|---|---|
| circle | 457 | 0.7831 | 0.8031 | 23 | 631/498/557 | 1686 |
| idle | 415 | - | - | 1 | 1696/541/626 | 2863 |
| square | 458 | 0.6540 | 0.9672 | 2 | 1090/641/749 | 2480 |
| stroke | 458 | 0.9247 | 0.4323 | 19 | 485/139/217 | 841 |
| triangle | 458 | 0.7457 | 0.9061 | 1 | 752/454/596 | 1802 |

Square has the lowest per-window coverage (0.654): 97 % of square clips are
longer than one window, but consecutive windows overlap by 83 % and together
cover the full active interval, so the recording is still represented. The
counts per class are not proportional to the number of recordings because
longer active spans produce more windows (see 7.4).

Hop candidates at W = 150:

| hop | s | overlap | updates/s | windows train/val/test | total | mean windows per gesture clip |
|---|---|---|---|---|---|---|
| 10 | 0.096 | 93.3 % | 10.40 | 8952/4673/5834 | 19459 | 7.22 |
| **25** | **0.240** | **83.3 %** | **4.16** | **4654/2273/2745** | **9672** | **3.72** |
| 50 | 0.481 | 66.7 % | 2.08 | 3265/1497/1726 | 6488 | 2.58 |

**Decision: HOP = 25 samples (0.240 s).** This is the prediction update period
the deployed system will use (a new decision every 25 samples, 4.16 decisions/s,
responsive for a live demo). Hop 10 roughly doubles the dataset with highly
redundant near-identical windows; hop 50 cuts it to 6,488 windows and only gives
2.08 decisions/s. At hop 25 a gesture clip contributes on average 3.7 windows
(2.9 in train, 4.4 in validation, 5.3 in test, because held-out users gesture
slower; see 7.4).

### 6.4 Normalization

- Signals are expressed in physical units: gyro in dps (`counts * 0.0175`),
  accel in g (`counts / 8192`), channel order `gx, gy, gz, ax, ay, az`.
- Statistics are **per channel and per input condition** (raw, FIR, IIR): mean
  and standard deviation (ddof = 0) of the condition-filtered signal, fitted on
  **training recordings only** (protocol v1.1: 1280 clips = john + blanka 980
  converted + recorded train_pool aitor + ruben 300), over the protocol region
  only (gesture clips: active interval `[a, b)`; idle clips: whole clip). For
  raw that is 257,274 samples. FIR and IIR statistics are added automatically by
  `ml/build_data.py`.
- Application: `x_norm = (x - mean) / std` per channel, after filtering and
  before windowing (and before SNN spike encoding). The frozen values live in
  `ml/norm_stats.json` under `conditions.<cond>`.

Raw condition statistics (fitted on train only):

| channel | unit | mean | std |
|---|---|---|---|
| gx | dps | 0.027 | 71.20 |
| gy | dps | -2.073 | 49.72 |
| gz | dps | -0.750 | 90.20 |
| ax | g | -0.0650 | 0.8625 |
| ay | g | -0.0514 | 0.5508 |
| az | g | -0.4579 | 0.7231 |

Train-only fit verified: the normalized training distribution has mean 0 and
std 1 to machine precision; fitting on all splits would shift the means by
2.85 (caught and fixed during this substep, see section 8). The raw normalized
training windows range from z = -7.17 to +6.16; this range is the basis for the
input fixed-point format designed in later substeps. Why per condition: the
filters change the amplitude and offset of the signals; why after filtering:
the statistics must describe the signal the model actually sees. Including the
own recorded sessions in v1.1 changes the statistics (for example gyro x std
81.1 -> 71.2 dps) and all models/fixed-point formats were retrained/re-derived
with the v1.1 statistics.

### 6.5 Rotation augmentation (training-only)

The audit showed the sensor orientation is not fixed: gravity direction differs
between users/clips (section 5), and the held-out users chris and igor differ
from the training users. The model must recognize a gesture regardless of how
the sensor is mounted on the hand.

- **Method**: for each training window draw a random rotation matrix
  `R in SO(3)` (uniform: QR decomposition of a Gaussian matrix, signs fixed so
  that det(R) = +1) and rotate the sensor as a rigid body: the gyro 3-vector
  and the accel 3-vector are multiplied by the same `R`
  (`v' = R v` on channels 0-2 and on channels 3-5).
- **Where in the pipeline**: on the normalized window at training time
  (`ml/data.py: rotate_windows(windows, rng)`; one independent `R` per window).
  Because the filter to be designed in 1.3 is the same causal LTI filter on
  every channel, rotation commutes with filtering: filtering a rotated signal
  equals rotating the filtered signal. The same augmentation is therefore valid
  for raw, FIR and IIR conditions (commutation verified numerically in
  `ml/test_data.py`).
- **Scope**: applied only to training windows; validation and test always use
  the unrotated windows. All five classes are rotated, including idle: an idle
  recording stays idle under any rotation (gravity magnitude is preserved),
  which forces the model not to rely on the absolute gravity direction.
- **Reproducibility**: deterministic given the seed; not applied when building
  the artifacts of this substep (the helper is called by the training scripts of
  1.4-1.7).
- Optional extensions (statistics computed on augmented data, time-stretch for
  gesture speed differences) are not part of the frozen protocol; they will
  only be considered in 1.4/1.5 if validation results call for them.

### 6.6 Split

- **User-wise and recording-level**: train = john + blanka (980 converted kept
  clips) + recorded `train_pool` sessions aitor + ruben (300 clips), validation =
  chris (494), test = igor (472). Each recording lies entirely in one split; no
  user appears in two splits (`USER_TO_SPLIT` / `SPLIT_BY_USER`). Recorded
  `train_pool` sessions are discovered from `recording_log.json`; `own_test`
  sessions are excluded from all splits.
- Validation is used for design and model selection; the test user igor is only
  evaluated in the final evaluation of each model and never used for a design
  choice. Recorded sessions are used for training only and are never used for
  validation or test.
- Kept recordings per split and class (`ml/results/data/class_counts_split.csv`):

| split | users | circle | idle | square | stroke | triangle | total |
|---|---|---|---|---|---|---|---|
| train | john, blanka, aitor, ruben | 257 | 245 | 258 | 260 | 260 | 1280 |
| val | chris | 100 | 97 | 100 | 99 | 98 | 494 |
| test | igor | 100 | 73 | 100 | 99 | 100 | 472 |

## 7. Frozen protocol specification (v1.1)

Implemented in `ml/data.py` (`PROTOCOL_VERSION = "1.1"`). Protocol v1.1 extends
the dataset-only v1.0 with the own recorded `train_pool` sessions in the training
split only; all other constants and rules are unchanged. This section is the
reference for the report and for every later script.

### 7.1 Constants

| Constant | Value | Meaning |
|---|---|---|
| `FS_HZ` | 104.0 | nominal sample rate; same pacing as hardware |
| `ACCEL_COUNTS_PER_G` | 8192.0 | accel scale (±4 g) |
| `GYRO_DPS_PER_COUNT` | 0.0175 | gyro scale (±500 dps) |
| `CHANNELS` | gx, gy, gz, ax, ay, az | channel order shared with hardware |
| `ACTIVE_GYRO_DPS` | 15.0 | activity threshold on gyro magnitude |
| `ACTIVE_SMOOTH_SAMPLES` | 5 | moving-average length for the active mask (48 ms) |
| `IDLE_MAX_ACTIVE_FRAC` | 0.05 | idle kept iff active fraction <= this |
| `WINDOW` | 150 samples | 1.442 s |
| `HOP` | 25 samples | 0.240 s, 83.3 % overlap |
| `SPLIT_BY_USER` | train [john, blanka, aitor, ruben]; val [chris]; test [igor] | recorded users are `train_pool` sessions discovered from `recording_log.json`; `own_test` excluded |
| `LABELS` | circle, idle, square, stroke, triangle | label index 0-4 in this order |

### 7.2 Per-recording processing (exact order)

1. Load raw counts `(N, 6)`, multiply to physical units.
2. Apply the condition filter if condition is `fir` or `iir` (causal per
   channel from zero state, per recording; `ml/filters.py`, substep 1.3).
3. If the label is `idle`: keep the clip only if `active_fraction <= 0.05`.
   Window starts tile the whole clip: `0, HOP, 2*HOP, ...` with the last window
   end-aligned to the clip end; if `N < W`, one window is placed centered
   (`(N - W) // 2`).
4. If the label is a gesture: compute the active interval `[a, b)` (6.2). If
   `b - a >= W`, starts are `a, a+HOP, ...` up to `b - W`, with a final window
   end-aligned at `b - W` unless already there. If `b - a < W`, one window is
   centered on the active interval, `round((a+b)/2 - W/2)`, clamped to
   `[0, N - W]` if `N >= W`. If `N < W`, the window is placed at
   `(N - W) // 2`.
5. Extract each window `[start, start+W)`. Samples outside `[0, N)` are filled
   by mirror reflection without repeating the edge sample (`mirror_index`
   reflects with period `2(N-1)`), so no synthetic flat extension is created.
6. Normalize each channel with the frozen train-only statistics of the
   condition (6.4). For training only, a random SO(3) rotation is applied to
   the window (6.5) with the seed chosen by the training script.
7. Label = the recording's class. Window id = `<recording_id>#<k:02d>`
   (e.g. `session_john/circle/circle_001#00`).

Window counts per split and class (`ml/results/data/window_counts.csv`):

| split | circle | idle | square | stroke | triangle | total |
|---|---|---|---|---|---|---|
| train | 631 | 1696 | 1090 | 485 | 752 | 4654 |
| val | 498 | 541 | 641 | 139 | 454 | 2273 |
| test | 557 | 626 | 749 | 217 | 596 | 2745 |
| **total** | **1686** | **2863** | **2480** | **841** | **1802** | **9672** |

Window counts by source: converted 8405 + recorded 1267 = 9672 (recorded:
circle 170, idle 480, square 241, stroke 200, triangle 176; aitor 592, ruben
675). All 1267 recorded windows are in train (27.2 % of train windows, 13.1 % of
all windows). Mirror-padded windows: 46 (one per short converted recording; 45
gesture clips + 1 idle clip): train 24, val 14, test 8; no recorded clip needs
padding. Recording id for recorded clips is
`session_<user>/<class>/<class>_<NNN>` (same format, resolved under
`dataset/dataset_recorded/`).

### 7.3 Artifacts

| Artifact | Contents |
|---|---|
| `ml/data.py` | All constants and functions of the protocol (shared by every later script and the host tools). |
| `ml/window_analysis.py` | Candidate W/HOP statistics; writes the files below. |
| `ml/build_data.py` | Builds splits, normalization stats, window tables and figures. |
| `ml/splits.json` | Protocol version 1.1, split rule (converted + recorded train_pool users), per-split/per-label recording ids (kept), sources, excluded idle ids. |
| `ml/norm_stats.json` | Frozen normalization statistics per condition (`raw`, `fir`, `iir`), protocol_version 1.1, fit_users including recorded train_pool users. |
| `ml/results/data/windows.csv` | One row per window (9672): window_id, recording_id, user, source, split, label, label_index, window_index, start, n_padded_left, n_padded_right, padded. |
| `ml/results/data/window_plan.csv` | One row per kept recording (2246): recording_id, user, source, split, label, n_samples, active_start/end/span, fallback flag, n_windows, first/last start, padded sample total. |
| `ml/results/data/excluded_idle.csv` | The 44 excluded converted idle clips with active_frac and gyro_rms_dps. |
| `ml/results/data/class_counts_split.csv` | Kept and excluded recording counts per split and class. |
| `ml/results/data/window_counts.csv` | Window counts per split and class. |
| `ml/results/data/window_analysis.csv/.json` | Candidate tables, chosen values, selection criteria. |
| `ml/results/data/protocol_summary.json` | Summary of constants, counts, example recordings, output file list. |
| `ml/results/data/leakage_check.json`, `tests.json` | Check/test results with artifact SHA-256. |
| `ml/results/data/*.png` | `window_candidates.png` (coverage/padding vs W), `window_placement.png` (window starts on example clips of every class), `window_examples.png` (extracted 6x150 windows), `class_counts_split.png`. |

Example recordings shown in the figures (deterministic: train-split clip nearest
to the class median): circle `session_blanka/circle/circle_007`, idle
`session_john/idle/idle_041`, square `session_blanka/square/square_042`, stroke
`session_blanka/stroke/stroke_024`, triangle
`session_blanka/triangle/triangle_053`.

### 7.4 Dataset properties that affect generalization

- **Held-out users gesture slower.** Mean active span: john 172.4, blanka 181.2,
  aitor 186.5, ruben 204.2 samples (train), chris 219.9 (val), igor 245.2 samples
  (test). Held-out clips therefore produce more windows per gesture recording:
  mean gesture windows per clip 2.86 (train), 4.36 (val), 5.31 (test); held-out
  clip counts are lower relative to train but held-out window counts are similar
  to train. The test metrics should be read as "accuracy on a slower-gesturing
  unseen user".
- **Window-level class imbalance in train.** Idle 1696 windows (36 % of train)
  vs stroke 485 (10 %), ratio 3.5x, whereas at recording level the classes are
  balanced (245-260). Training uses inverse-frequency class weighting derived
  from the train split only; validation and test keep the natural window
  distribution, and macro-F1 is reported alongside accuracy so that rarer
  classes (stroke) count equally.
- **Own recorded sessions in train.** The 300 recorded clips (1267 windows) of
  users aitor/ruben are included in training only; they do not change validation
  or test, which remain the converted users chris and igor. Their clips are
  balanced at recording level (30/class/session) but contribute more idle windows
  (480) than stroke windows (200) due to window-length differences.
- **Test idle subset.** Only 73 idle clips of igor remain after the label-quality
  rule; test idle windows (626) still outnumber test stroke windows (217).
- **Orientation is not fixed** (section 5) -> rotation augmentation (6.5).
- **No sample-rate mismatch inside the data**: the synthetic 104 Hz grid is
  used everywhere; the real ~102 Hz acquisition rate is a documentation note
  for hardware timing, not a protocol parameter.

## 8. Leakage checks and unit tests

### 8.1 Leakage checks (`ml/leakage_check.py` -> `ml/results/data/leakage_check.json`)

All 11 checks pass:

| Check | What it proves | Detail |
|---|---|---|
| `every_recording_accounted_once` | kept + excluded = all files, no duplicates | files 2290, kept 2246, excluded 44 |
| `users_disjoint_and_complete` | split is train john+blanka+aitor+ruben / val chris / test igor | - |
| `recording_split_matches_user_and_label` | every window/plan row matches its user's split and folder label | 0 violations |
| `excluded_idle_matches_rule_and_audit` | excluded set equals rule result equals audit list | 44 = 44 = 44 (converted 44, recorded 0) |
| `recorded_train_pool_in_train_only` | all recorded files are `train_pool` sessions of aitor/ruben in train only | recorded_files 300, converted holdout 966 |
| `windows_only_from_kept_recordings` | no window comes from an excluded or unknown clip | 9672 windows, 0 violations |
| `window_placement_reproducible` | recomputing the plan from raw data gives the saved plan | 2246 recordings, 0 mismatches |
| `norm_stats_train_only_raw` | saved raw mean/std equal a fresh fit on train clips only | 1280 recordings, 257274 samples, max diff 2.7e-14 / 1.8e-12 |
| `norm_stats_train_only_fir` | saved FIR mean/std equal a fresh fit on train clips only | 1280 recordings, 257274 samples, max diff 2.5e-14 / 7.3e-12 |
| `norm_stats_train_only_iir` | saved IIR mean/std equal a fresh fit on train clips only | 1280 recordings, 257274 samples, max diff 1.6e-14 / 5.9e-12 |
| `norm_stats_metadata_train_only` | `fit_split = train`, `fit_users = [john, blanka, aitor, ruben]` | - |

During this substep the check `norm_stats_train_only_raw` caught a real leak:
the first build fitted the statistics over all 1946 kept recordings (mean shift
3.15). The window was restricted to `split == train` in `ml/build_data.py`,
the artifacts were rebuilt and all leakage checks and tests passed. For
protocol v1.1 the same checks were extended and re-run on 2290 files
(300 recorded clips in train only) and pass.

### 8.2 Unit tests (`ml/test_data.py` -> `ml/results/data/tests.json`)

All 10 tests pass:

- `test_constants`: W=150 (1.442 s), hop=25 (0.240 s).
- `test_loading_and_units`: shape and physical units against known clips
  (`circle_001` 189x6; `idle_001` mean |accel| 0.989 g).
- `test_activity_threshold_consistency`: max kept idle active_frac 0.0444 <
  0.05 < min gesture 0.2143.
- `test_idle_rule_matches_saved_and_audit`: 44 excluded (all converted), 415
  kept (355 converted + 60 recorded), matches audit list.
- `test_split_integrity`: kept 2246 + excluded 44 = 2290; users unique to a split.
- `test_window_placement_and_counts`: 2246 recordings, 9672 windows, 46 padded,
  plan agrees with `windows.csv`; `test_recorded_train_windows_match_protocol`
  reconstructs the recorded train windows (4654 train windows, 1267 recorded)
  from `dataset/dataset_recorded` and compares them with the dataset tensor.
- `test_extraction_and_mirror_padding`: mirror indexing and a padded example
  (`session_john/circle/circle_003`, N=121).
- `test_normalization_train_only`: reproduces the saved stats, is invariant to
  changes in validation/test data, normalizes train to mean 0 / std 1.
- `test_rotation_augmentation`: 200 rotation matrices are in SO(3), rotations
  preserve vector norms, commute with a causal per-channel IIR, and are
  deterministic per seed and independent per window.
- `test_window_analysis_consistency`: saved analysis matches W=150, 9672
  windows, 46 padded recordings.

## 9. Reproducing the protocol

Run from the repository root, in this order:

```bash
.venv/bin/python ml/data_audit.py        # 1.1 facts -> ml/results/dataset/
.venv/bin/python ml/window_analysis.py   # candidate statistics -> window_analysis.*, window_candidates.png
.venv/bin/python ml/build_data.py        # splits, norm stats, windows, figures -> ml/splits.json, ml/norm_stats.json, ml/results/data/
.venv/bin/python ml/leakage_check.py     # 11 leakage checks -> leakage_check.json
.venv/bin/python ml/test_data.py         # 10 unit tests -> tests.json
```

Everything is deterministic. The build discovers the `train_pool` sessions under
`dataset/dataset_recorded/` from their `recording_log.json`; `own_test` sessions
are ignored for training/validation/test. Substep 1.3 added `ml/filters.py`;
`ml/build_data.py` now also computes the FIR and IIR normalization statistics
into `ml/norm_stats.json["conditions"]` (see `docs/03-fir-iir-filters.md`); no
other protocol file changed.
