# 05 - SNN Software Baseline (substeps 1.6-1.7)

Status: complete (2026-12-24, protocol v1.1; retrained and re-frozen with the
Lecture-8 / teacher-style scale-128 quantization scheme). This document
defines the SNN spike encoder, three-layer LIF network, training protocol,
activity/cost accounting and bit-exact fixed-point reference used by the SNN
half of the six Phase 1 configurations (SNN x raw/FIR/IIR). All results use
protocol v1.1 (`docs/02-dataset-and-protocol.md`, `ml/data.py`): train =
john + blanka + the own recorded sessions `session_ruben` and `session_aitor`
(4654 windows, of which 1267 come from the recordings), validation = chris
(2273 windows), held-out test = igor (2745 windows, evaluated once after the
validation-only freeze). Own recordings are used for training only; validation
and test are the same converted users as in protocol v1.0.

## 1. Where the SNN sits in the pipeline

```
PS: ring buffer (raw/FIR/IIR) -> per-condition train-only normalize -> 6x150 window
    -> int16 Q7 (scale 128) -> signed delta-threshold spike encoder (inside PL SNN core)
    -> 12 binary spike channels x 50 time steps
    -> fc1 (12->64) + LIF -> fc2 (64->64) + LIF -> fc3 (64->5) + LIF
    -> spike-count readout -> int64 logits (5 classes in LABELS order)
    -> argmax -> PS UART
```

The SNN consumes the same normalized `(150, 6)` window as the CNN and outputs
five logits in `DATA.LABELS` order `["circle", "idle", "square", "stroke",
"triangle"]`. The spike encoder is part of the SNN core, so the PS->PL
interface is still the fixed-point normalized window; only the model's internal
representation differs. `ml/window_dataset.py` reconstructs each condition
tensor exactly from the frozen protocol (no refit normalisation, no
re-segmentation); training code requests only train/validation splits.

## 2. Input conditions and augmentation

- **Conditions:** raw (unfiltered), FIR (55-tap Kaiser, Q1.15 fixed point) and
  IIR (4th-order Butterworth as 2 biquads, Q2.14). Only the filtered input
  tensor and the corresponding train-only mean/std (`ml/norm_stats.json`)
  differ; the encoder, network, optimiser, schedule, augmentation and epoch
  budget are identical across raw/FIR/IIR.
- **Rotation augmentation (train only):** each epoch selects 50% of training
  windows and applies one independent Haar-uniform SO(3) rotation per selected
  window to the gyro and accel 3-vectors (`D.rotate_windows`, seed
  `100000*seed + epoch`), preserving vector norms and labels. Validation/test
  windows are unrotated. The same policy as the CNN is used.
- **Class weights:** weighted cross-entropy from train window counts
  (`w_c = N_train / (5 * count_c)`); validation/test keep the natural window
  distribution including idle.

## 3. Signed delta-threshold spike encoder

The encoder is defined completely in integer arithmetic and lives in
`ml/snn.py::encode_spikes_fixed` (the planned HLS SNN core implements the same
operations):

1. Quantise each normalized sample to signed int16 with the Lecture-8 feature
   scale 128: `q[t,c] = saturate_int16(round_half_even(x[t,c] * 128))`,
   `INPUT_F = 7`, `INPUT_SCALE = 128` (representable `[-256, 255.9921875]`).
2. One simulation time step consumes a block of `b = 3` samples, giving
   `T = 150 / 3 = 50` time steps. The block sum is
   `S[k,c] = sum_{j=0}^{b-1} q[k*b+j, c]` for `k = 0..T-1` (int16 samples
   summed in integer arithmetic).
3. Take the signed difference from the previous block:
   `d[0,c] = S[0,c]`, `d[k,c] = S[k,c] - S[k-1,c]` for `k >= 1`.
4. With integer threshold `theta_i = round(theta * 128 * b)` and
   `theta = 0.05` (`theta_i = 19`):
   - positive spike on channel `c` (0..5) if `d[k,c] > theta_i`;
   - negative spike on channel `6+c` (6..11) if `d[k,c] < -theta_i`;
   - otherwise no spike. The comparisons are strict: `|d| == theta_i` emits no
     spike.
5. Output is a binary tensor `(N, 50, 12)` (uint8 `{0,1}`). Channels `0..5` are
   positive events for `gx,gy,gz,ax,ay,az` and channels `6..11` are the
   corresponding negative events. The positive/negative channel pairs encode
   event polarity in the same spirit as the ON/OFF event channels discussed in
   Lecture 8; an equivalent signed ternary event (`+1/0/-1` per axis) can be
   carried to HLS, while the binary pair is the documented reference format.

The frozen baseline uses only this delta-threshold encoder (`block=3`,
`theta=0.05`, `theta_i=19`, `T=50`), fixed identically for all three input
conditions. A Phase 5 inference-only sweep of `theta_i` on the frozen weights
(validation split, no retraining) is reported in section 12.2.

> **Report note:** the delta-threshold block-sum encoder is a project-specific
> design, not a technique from Lecture 8 or the teacher's `SNN_guest_lecture`
> example (which encodes static images with Sobel ON/OFF density features at
> `T=1`). It must be explicitly identified and justified as such in the report;
> see section 12.1.

## 4. Three-layer FC+LIF network

The network is the compact fully connected spiking MLP pattern from Lecture 8
and the teacher's `SNN_guest_lecture` (`fc1/lif1 -> fc2/lif2 -> fc3/lif3`),
implemented in `ml/snn.py::SNN`:

| Stage | Shape | Neuron parameters |
|---|---|---|
| Input spikes | 12 channels x 50 steps | binary delta events |
| `fc1` + LIF1 | 12 -> 64 | `beta = 0.90`, threshold `0.30`, subtract reset |
| `fc2` + LIF2 | 64 -> 64 | `beta = 0.90`, threshold `0.30`, subtract reset |
| `fc3` + LIF3 (readout) | 64 -> 5 | `beta_out = 1.0`, threshold `1.0`, subtract reset; logits = spike count over `T=50` |

For each hidden layer and time step `k` (zero initial membrane, linear input
current `I = W s + b`):

```
v_k = beta * v_{k-1} + I_k
s_k = H(v_k - threshold)
v_k = v_k - s_k * threshold      # subtract reset
```

This is the Lecture 8 LIF membrane update/reset and the three FC+LIF stage
structure of the teacher example. Because the gesture input is a temporal
window with `T = 50`, the output layer is a spiking LIF layer whose logits are
the integer output spike counts `sum_k s_out,k` over the 50 steps; this is the
`T >= 2` spike-count readout alternative discussed in Lecture 8. The teacher's
`T = 1` image example instead uses a membrane-score readout (`mean_t(mem3)`,
which equals the final membrane at `T=1`). Training uses direct BPTT with the
snnTorch `surrogate.atan(alpha=2.0)` surrogate; the surrogate is training-only
and has no fixed-point/HLS counterpart (inference uses the integer threshold
comparison).

| Config | Hidden layers | Deploy params | Dense synapses | Neuron updates/step | Dense MACs/window (T=50) | Max hidden membrane/activation state |
|---|---|---:|---:|---:|---:|---|
| `snn_64` (fixed baseline) | 64, 64 | 5,317 | 5,184 | 133 | 259,200 | 128 hidden membrane + 5 output membrane + 5 spike-count accumulators (int32/int64) |

## 5. Training protocol

The simplified workflow trains one fixed baseline configuration (`snn_64`,
`block=3`, `T=50`, `theta=0.05`) per condition and one seed (seed 0); there are
no per-condition architecture or encoder sweeps during training. The only
encoder sweep is the Phase 5 inference-only threshold recalibration of the
frozen weights (section 12.2), which does not retrain the model.

- Optimizer: AdamW, learning rate `3e-3`, weight decay `0.01`, cosine annealing
  to 2% of the initial LR over 150 epochs, batch size 64, gradient-norm clip 5.
- Loss: class-weighted cross-entropy on the 5 readout spike-count logits.
- Augmentation: train-only independent SO(3) rotation with probability 0.5 per
  epoch (fresh seed each epoch); validation/test unrotated.
- Early stopping/checkpointing: validation **macro-F1** (tie-break accuracy,
  then lower validation loss), patience 40 epochs, best validation checkpoint
  restored.
- Epoch budget: 150 epochs, identical across raw, FIR and IIR. The SNN uses a
  larger epoch budget/patience (150/40 versus CNN 80/15) because validation-only
  development showed LIF BPTT underfits at the CNN budget (`lr = 3e-3` is also
  LIF-specific). This is applied identically to all three conditions.
- Direct training is on the fixed-point encoder output (no float encoder in
  training or inference). The test split is never loaded by `ml/train_snn.py`.
- **Frozen checkpoint provenance (protocol v1.1):** all three conditions were
  retrained from scratch on the protocol-v1.1 train split (including the own
  recorded sessions) with seed 0, using the fixed scale-128 fixed-point scheme
  described in section 6. Selected runs: raw seed 0 (best epoch 102, 142
  epochs run, 235.2 s), FIR seed 0 (best epoch 92, 132 epochs run, 230.7 s),
  IIR seed 0 (best epoch 102, 142 epochs run, 264.3 s). Validation-only
  selection; the test split was not used for any training or selection
  decision.

## 6. Fixed-point arithmetic and bit-exact reference (scale 128)

The deployment SNN is defined by integer operations in
`ml/snn.py::fixed_forward_logits`; there is no hidden floating-point arithmetic
in inference. The quantization follows the Lecture-8 / teacher scheme directly:
scale 128 (`round(128*w)`), int16 weights and biases, int32 accumulators,
`>> 7` LIF arithmetic and integer thresholds, with **no per-layer scaling** and
no calibration. Every quantization/rounding rule is also stored in the frozen
sidecar metadata (`ml/weights/snn/<cond>.json`).

| Stage | Format / rule |
|---|---|
| Input window | signed int16 scale 128 (`q = round_half_even(x * 128)`, saturate `[-32768, 32767]`, `INPUT_F = 7`, representable `[-256, 255.9921875]`) |
| Spike encoder | integer block sums/differences; `theta_i = round(theta * 128 * b) = 19`; strict `>`/`<` comparisons; 12 binary output channels; no float |
| Weights | signed int16 global scale 128: `q = round_half_even(128 * w)`, saturate to `[-32768, 32767]`; same scale for all layers (`per_layer_scaling=false`) |
| Biases | signed int16 global scale 128: `q = round_half_even(128 * b)`, saturate to `[-32768, 32767]` |
| Layer currents | int32 accumulator: sum of active input weights plus bias for the binary-spike input; a binary spike is represented as 128, so `(128 * w) >> 7 == w` exactly. The Python reference clamps each layer current to signed int32 `[-2^31, 2^31-1]` |
| Decay | `beta_q = round(beta * 128) = 115` for `beta = 0.90`; `beta_out_q = round(beta_out * 128) = 128`; arithmetic right shift `>> 7` (floor for signed integers) everywhere |
| Membrane update | `v = ((beta_q * v) >> 7) + current`; integer accumulator (int32-capable) |
| Threshold / spike | `threshold_q = round(0.30 * 128) = 38`; spike `s = (v >= 38)` |
| Reset | immediate subtract reset `v <- v - s * threshold_q` for both hidden layers and the spike-count output layer |
| Readout | spiking spike-count output layer: `o = ((beta_out_q * o) >> 7) + dense_current`, `s_out = (o >= 128)`, immediate subtract reset `o <- o - 128 * s_out`; logits = integer sum of `s_out` over `T=50` steps |
| Output | int64 spike-count logits -> argmax gives the class in `LABELS` order |

Quantization is post-training (PTQ) with fixed class-style constants: weights
and biases are rounded from the trained float checkpoint with the global scale
128; no quantization-aware training or calibration is used. The input format
uses the same Q7 scale-128 quantization as the Lecture-8 feature scale; the
train+validation normalized range is `[-7.17, +6.16]`, well inside the int16
scale-128 range `[-256, +255.99]`, and no input sample saturates. Rounding uses
round-half-even for parameter/input quantization and floor arithmetic right
shift `>>7` in the LIF update. Because hidden spikes are threshold decisions,
a small membrane perturbation near threshold can flip an occasional hidden
spike; the resulting float-vs-fixed prediction agreement and macro-F1 gap are
reported below rather than assuming bit-identical float predictions.

Selected frozen layer formats (from `ml/weights/snn/<cond>.json`): all three
conditions use the same format — L1: weight shape `[64, 12]`, L2: `[64, 64]`,
L3: `[5, 64]`, all weights and biases int16 at scale 128, `threshold_q=[38,38]`,
`beta_q=115`, `beta_out_q=128`, `readout_threshold_q=128`, reset subtract,
reset timing immediate, comparison `>=`, readout spike_count. No weight or
bias saturates in any condition (max abs weights: raw 1.1825, FIR 1.1370, IIR
1.3315; max abs biases: raw 0.4627, FIR 0.4250, IIR 0.4393).

## 7. Validation results (train/val only, n = 2273)

Selected fixed-point validation metrics, activity and cost on the validation
split (chris, n = 2273). Fixed-point validation is the selection/deployment
metric; quantisation gap is `fixed - float` macro-F1.

| Condition | Selected | Float val acc | Float val F1 | Fixed val acc | Fixed val F1 | Quant gap F1 | Agreement | Input rate | Hidden1/2 rate | Events/win | Ops dense | Ops event |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| RAW | `snn_64` s0 | 0.7791 | 0.7277 | 0.7712 | 0.7195 | -0.0082 | 0.9384 | 0.259 | 0.127/0.106 | 37718 | 267,350 | 45868 |
| FIR | `snn_64` s0 | 0.7589 | 0.7099 | 0.7668 | 0.7127 | +0.0029 | 0.9067 | 0.251 | 0.112/0.125 | 34582 | 267,350 | 42731 |
| IIR | `snn_64` s0 | 0.7589 | 0.7074 | 0.7541 | 0.7055 | -0.0018 | 0.9147 | 0.257 | 0.134/0.114 | 39204 | 267,350 | 47353 |

Observations:
- Fixed-point validation is the deployment metric; the quantisation gap is
  at most 0.0082 macro-F1 and float/fixed prediction agreement is 0.907-0.938
  across conditions. Validation macro-F1 is much higher than the old v1.0
  dataset-only SNN (raw 0.6631, FIR 0.6664, IIR 0.6726), reflecting the
  recorded train-only data and retraining under protocol v1.1.
- Activity and event-based ops are measured on the validation split from the
  fixed-point forward and are the reference counts exported to Phase 2. The
  dense-op count is `encoder + dense MACs + neuron updates`; event-based ops
  replace dense MACs by measured synaptic events (`encoder + synaptic events +
  neuron updates`), where encoder ops = 1500/window, dense MACs = 259,200,
  neuron updates = 6,650.
- Raw is slightly better than FIR/IIR on validation macro-F1 for the SNN
  (0.7195 vs 0.7127/0.7055); the filter selection is a combined CNN+SNN
  validation decision (`docs/03` section 9) and is therefore FIR.

### 7.1 Per-class validation metrics, confusion matrices and activity

**RAW** (`snn_64` seed 0, block=3, theta=0.05)

| Class | Precision | Recall | F1 | Support |
|---|---:|---:|---:|---:|
| circle | 0.8532 | 0.8173 | 0.8349 | 498 |
| idle | 0.9783 | 1.0000 | 0.9890 | 541 |
| square | 0.7404 | 0.7254 | 0.7329 | 641 |
| stroke | 0.3120 | 0.5612 | 0.4010 | 139 |
| triangle | 0.7178 | 0.5771 | 0.6398 | 454 |

Fixed-point validation confusion matrix (rows true, cols predicted):

| True \ Pred | circle | idle | square | stroke | triangle |
|---|---:|---:|---:|---:|---:|
| circle | 407 | 6 | 23 | 37 | 25 |
| idle | 0 | 541 | 0 | 0 | 0 |
| square | 32 | 6 | 465 | 72 | 66 |
| stroke | 31 | 0 | 18 | 78 | 12 |
| triangle | 7 | 0 | 122 | 63 | 262 |

Activity (validation, fixed-point): input spike rate 0.259, mean input
spikes/window 155.5, hidden1 firing rate 0.127, hidden2 firing rate 0.106,
synaptic events/window 37718, time steps 50.

**FIR** (`snn_64` seed 0, block=3, theta=0.05)

| Class | Precision | Recall | F1 | Support |
|---|---:|---:|---:|---:|
| circle | 0.8717 | 0.8052 | 0.8372 | 498 |
| idle | 0.9854 | 1.0000 | 0.9927 | 541 |
| square | 0.7332 | 0.7676 | 0.7500 | 641 |
| stroke | 0.3113 | 0.5755 | 0.4040 | 139 |
| triangle | 0.6815 | 0.5044 | 0.5797 | 454 |

Fixed-point validation confusion matrix (rows true, cols predicted):

| True \ Pred | circle | idle | square | stroke | triangle |
|---|---:|---:|---:|---:|---:|
| circle | 401 | 1 | 42 | 29 | 25 |
| idle | 0 | 541 | 0 | 0 | 0 |
| square | 22 | 6 | 492 | 63 | 58 |
| stroke | 22 | 0 | 13 | 80 | 24 |
| triangle | 15 | 1 | 124 | 85 | 229 |

Activity (validation, fixed-point): input spike rate 0.251, mean input
spikes/window 150.7, hidden1 firing rate 0.112, hidden2 firing rate 0.125,
synaptic events/window 34582, time steps 50.

**IIR** (`snn_64` seed 0, block=3, theta=0.05)

| Class | Precision | Recall | F1 | Support |
|---|---:|---:|---:|---:|
| circle | 0.8659 | 0.7651 | 0.8124 | 498 |
| idle | 0.9872 | 1.0000 | 0.9936 | 541 |
| square | 0.7616 | 0.6677 | 0.7116 | 641 |
| stroke | 0.2969 | 0.5468 | 0.3848 | 139 |
| triangle | 0.6167 | 0.6344 | 0.6254 | 454 |

Fixed-point validation confusion matrix (rows true, cols predicted):

| True \ Pred | circle | idle | square | stroke | triangle |
|---|---:|---:|---:|---:|---:|
| circle | 381 | 2 | 39 | 32 | 44 |
| idle | 0 | 541 | 0 | 0 | 0 |
| square | 24 | 5 | 428 | 71 | 113 |
| stroke | 30 | 0 | 11 | 76 | 22 |
| triangle | 5 | 0 | 84 | 77 | 288 |

Activity (validation, fixed-point): input spike rate 0.257, mean input
spikes/window 154.2, hidden1 firing rate 0.134, hidden2 firing rate 0.114,
synaptic events/window 39204, time steps 50.

## 8. Test evaluation (substep 1.8, once after freeze)

| Condition | Selected | Float test acc | Float test F1 | Fixed test acc | Fixed test F1 | Quant gap acc | Quant gap F1 | Agreement | Input rate (test) | Events/win (test) | Software fixed ms/window |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| RAW | `snn_64` s0 | 0.5647 | 0.5226 | 0.5577 | 0.5182 | -0.0069 | -0.0044 | 0.9206 | 0.288 | 36854 | 0.0555 |
| FIR | `snn_64` s0 | 0.5515 | 0.5161 | 0.5628 | 0.5204 | +0.0113 | +0.0043 | 0.8903 | 0.278 | 33796 | 0.0703 |
| IIR | `snn_64` s0 | 0.5814 | 0.5298 | 0.5723 | 0.5294 | -0.0091 | -0.0005 | 0.8951 | 0.286 | 38729 | 0.0681 |

**RAW** (`snn_64` seed 0, fixed-point test)

| Class | Precision | Recall | F1 | Support |
|---|---:|---:|---:|---:|
| circle | 0.4945 | 0.5637 | 0.5268 | 557 |
| idle | 0.9984 | 0.9920 | 0.9952 | 626 |
| square | 0.5496 | 0.4806 | 0.5128 | 749 |
| stroke | 0.1836 | 0.3502 | 0.2409 | 217 |
| triangle | 0.3819 | 0.2685 | 0.3153 | 596 |

Fixed-point test confusion matrix (rows true, cols predicted):

| True \ Pred | circle | idle | square | stroke | triangle |
|---|---:|---:|---:|---:|---:|
| circle | 314 | 0 | 55 | 112 | 76 |
| idle | 0 | 621 | 0 | 5 | 0 |
| square | 145 | 1 | 360 | 91 | 152 |
| stroke | 52 | 0 | 58 | 76 | 31 |
| triangle | 124 | 0 | 182 | 130 | 160 |

**FIR** (`snn_64` seed 0, fixed-point test)

| Class | Precision | Recall | F1 | Support |
|---|---:|---:|---:|---:|
| circle | 0.5034 | 0.5260 | 0.5145 | 557 |
| idle | 0.9874 | 1.0000 | 0.9937 | 626 |
| square | 0.5417 | 0.5207 | 0.5310 | 749 |
| stroke | 0.1983 | 0.3318 | 0.2483 | 217 |
| triangle | 0.3677 | 0.2752 | 0.3148 | 596 |

Fixed-point test confusion matrix (rows true, cols predicted):

| True \ Pred | circle | idle | square | stroke | triangle |
|---|---:|---:|---:|---:|---:|
| circle | 293 | 1 | 39 | 113 | 111 |
| idle | 0 | 626 | 0 | 0 | 0 |
| square | 153 | 1 | 390 | 66 | 139 |
| stroke | 25 | 3 | 85 | 72 | 32 |
| triangle | 111 | 3 | 206 | 112 | 164 |

**IIR** (`snn_64` seed 0, fixed-point test)

| Class | Precision | Recall | F1 | Support |
|---|---:|---:|---:|---:|
| circle | 0.5558 | 0.5009 | 0.5269 | 557 |
| idle | 0.9968 | 1.0000 | 0.9984 | 626 |
| square | 0.5453 | 0.4980 | 0.5206 | 749 |
| stroke | 0.1462 | 0.2581 | 0.1867 | 217 |
| triangle | 0.4325 | 0.3977 | 0.4143 | 596 |

Fixed-point test confusion matrix (rows true, cols predicted):

| True \ Pred | circle | idle | square | stroke | triangle |
|---|---:|---:|---:|---:|---:|
| circle | 279 | 0 | 47 | 139 | 92 |
| idle | 0 | 626 | 0 | 0 | 0 |
| square | 109 | 0 | 373 | 92 | 175 |
| stroke | 28 | 2 | 87 | 56 | 44 |
| triangle | 86 | 0 | 177 | 96 | 237 |

Test split (igor, 2745 windows including idle) was evaluated once by
`ml/freeze_models.py` after the validation-only freeze; confusion figures are
`ml/results/models/final/snn_<cond>_confusion.png`. Software timing is the CPU
reference (NumPy/PyTorch), not FPGA latency; encode/fixed/float timings are
stored in `ml/results/models/final/test_snn_<cond>.json`. Test activity is
also in that file: mean input spikes/window 173.0 (raw), 166.8 (FIR), 171.4
(IIR); hidden1/2 firing rates raw 0.117/0.109, FIR 0.103/0.122, IIR 0.126/0.122.

**Observation for the report:** under protocol v1.1 the held-out test scores
on igor are slightly lower than the earlier v1.0 dataset-only scores
(raw/FIR/IIR fixed macro-F1 0.5182/0.5204/0.5294 versus old 0.5349/0.5095/
0.5307), while validation scores are much higher (raw/FIR/IIR 0.7195/0.7127/
0.7055 versus old 0.6631/0.6664/0.6726). The test subject was not used for any
training, architecture or filter decision; the difference is the measured
effect of adding the two recorded training sessions plus the Lecture-8
scale-128 quantization. Quantization gap on test is at most 0.0044 macro-F1
and float/fixed agreement is 0.890-0.921.

## 9. Exports, golden vectors and Phase 2 contract

`ml/weights/snn/<cond>.npz` stores the frozen integer tensors `l1_w`, `l2_w`,
`l3_w` and `l1_b`, `l2_b`, `l3_b`, all **int16 at global scale 128** (shapes
`[64,12]`, `[64,64]`, `[5,64]` and `[64]`, `[64]`, `[5]`). The sidecar
`ml/weights/snn/<cond>.json` records the config (`snn_64`), seed, encoding
(`mode=delta`, `block=3`, `theta=0.05`, `input_f=7`, `input_scale=128`,
`theta_i=19`, `time_steps=50`, 12 channels), fixed-point metadata (`kind=
"snn_fixed_class_scale128"`, `weight_bits=16`, `bias_bits=16`, `act_bits=32`,
`shift=7`, `beta_q=115`, `beta_out_q=128`, `beta_frac=7`, `threshold_q=[38,38]`,
`readout_threshold_q=128`, `reset=subtract`, `reset_timing=immediate`,
`comparison=">="`, `readout=spike_count`, `quantization.scheme=
"lecture8_scale128_int16_weights_int32_accum_shift7"`), quantization rules,
validation fixed-point activity and the validation-only selection note.

`ml/weights/golden/snn_<cond>.npz` contains 50 stratified validation windows
(10 per class, seed 0) with `indices`, `window_id`, `y`, exact int16 `input_q`,
encoded `spikes` of shape `(50, 50, 12)` covering all `T = 50` time steps,
expected int64 `logits` and `pred`. `ml/weights/manifest.json` (schema
`gesture-models-manifest-v1`) records SHA-256 hashes of every weight, sidecar
and golden file together with protocol artifact/source hashes, preprocessing
constants, per-condition mean/std, model metadata, complexity, activity and
validation-only selection evidence. No test metrics or test-tuned parameters
are stored in the manifest. `ml/test_models.py` reloads every exported SNN
bundle and verifies that the encoder reproduces `spikes` from `input_q` and
that the integer forward reproduces the exported `logits`/`pred` bit-exactly
for all conditions.

## 10. Files, outputs and reproducing

| Path | Produced by | Contents |
|---|---|---|
| `ml/snn.py` | - | Signed delta-threshold encoder, three-layer FC+LIF model, complexity, scale-128 PTQ, bit-exact fixed-point forward/activity, golden-vector and export/load helpers. |
| `ml/train_snn.py` -> `ml/results/models/snn/<cond>/` | training CLI | `model.pt`, `fixed.npz`, `fixed.json`, `validation.json` for the fixed `snn_64` baseline. |
| `ml/freeze_models.py` -> `ml/weights/` and `ml/results/models/final/` | freeze CLI | `snn/<cond>.npz/.json`, `golden/snn_<cond>.npz`, `manifest.json`, `test_snn_<cond>.json`, confusion figures `snn_<cond>_confusion.png`, `summary.json/.csv`, `filter_selection.json`. |
| `ml/test_models.py` -> `ml/results/models/tests.json` | tests | Standalone dataset, CNN/SNN fixed-point, export, golden-vector and leakage tests. |
| `scripts/phase5_snn_tradeoff.py` -> `results/phase5/snn_tradeoff/` | Phase 5 study | Validation-only encoding-threshold (`theta_i`) sweep on frozen `snn_64` weights: `snn_tradeoff.json`, `snn_tradeoff.csv`, `snn_tradeoff.png`. |

Commands (from repository root, `.venv` active; `raw|fir|iir` may be run in
parallel):

```bash
# train the fixed snn_64 baseline on one condition (default seed 0)
.venv/bin/python ml/train_snn.py --condition raw
# all three conditions, retraining all three conditions used seed 0
.venv/bin/python ml/train_snn.py --all --seeds 0
# freeze weights, write golden vectors and evaluate the test split once
.venv/bin/python ml/freeze_models.py
# verification
.venv/bin/python ml/test_models.py
# Phase 5 validation-only SNN encoding-threshold trade-off (frozen weights)
.venv/bin/python scripts/phase5_snn_tradeoff.py
.venv/bin/python scripts/phase5_snn_tradeoff.py --check
```

Fixed recipe: 150 epochs, patience 40, AdamW lr `3e-3`, weight decay `0.01`,
batch 64, gradient clip 5, rotation augmentation probability 0.5, weighted
cross-entropy, delta encoder block 3 (`T=50`), theta 0.05, input scale 128
(`INPUT_F=7`). The test split is evaluated only inside `freeze_models.py`
(once, after the validation-only freeze); `train_snn.py` requests train/val
splits only.

## 11. Verification summary

Verification after the protocol-v1.1 retraining and re-freeze (all commands
from repository root with `.venv` active):

- `ml/test_models.py`: **16/16 passed** (`ml/results/models/tests.json`).
  Covers recorded-training protocol windows, split counts/order, exact
  window-tensor reconstruction, per-condition normalization/filter
  differences, train-only rotation augmentation, absence of test data in
  training artifacts, scale-128 input quantization, SNN delta-threshold
  boundaries, three-layer FC+LIF structure, SNN scale-128 fixed-point
  determinism, bit-exact reload of all six frozen bundles and 50 golden
  vectors per condition, manifest completeness/SHA-256 checks, six-configuration
  test JSON/CSV consistency and quantization-gap/agreement bounds.
- `ml/test_data.py`: **10/10 passed**.
- `ml/test_filters.py`: **20/20 passed**.
- `ml/leakage_check.py`: **PASS** (every recording accounted once, disjoint
  user splits, train-only normalization, reproducible window placement).
- Manifest check: 6 models frozen, 18 weight/metadata/golden files SHA-256
  verified, protocol/source hashes in `ml/weights/manifest.json` match current
  files, and the selected deployment filter is re-derived from validation
  evidence only (`fir`).

The frozen test evaluation was run once after validation-only model and filter
selection; all architecture, encoder, readout and filter decisions were made
from validation split metrics as documented above.

## 12. Limitations and notes for the report

- Validation (chris) and test (igor) are different users from the training
  pool; all encoding/architecture/threshold decisions were made on validation
  only and the test split was evaluated once after freezing. The held-out test
  score is lower than validation for both models (see section 8 and
  `docs/04-cnn.md` section 7), so the validation-to-test generalization gap
  should be reported explicitly.
- The SNN is a compact fully connected 3-layer LIF baseline; its validation
  macro-F1 is lower than the CNN baseline (see `docs/04-cnn.md` and the final
  comparison). Idle dominates the window distribution and is easy; macro-F1 and
  per-class stroke/triangle recall should be discussed together with accuracy.
- Relation to the course notes and teacher example: the implementation follows
  the taught FC+LIF structure, LIF leak/integrate/threshold/subtractive-reset
  mechanics, surrogate-gradient BPTT concept, spike/event polarity, scale-128
  integer quantization (`round(128*w)`, int16 weights, int32 accumulators,
  `>>7`, integer thresholds) and HLS export contract. It is **not** a direct
  reproduction of the teacher example: several encoder, architecture, training,
  readout and reset-timing choices are project-specific and were not taught.
  See section 12.1 for the complete side-by-side comparison and the
  report-writing requirements; in particular, the custom input encoder must be
  addressed explicitly in the report.
- The frozen SNN is a single configuration trained with seed 0 per condition
  after the protocol-v1.1 data and quantization update; no seed sweep or
  architecture ablation is claimed. The Phase 5 threshold sweep in section 12.2
  is an inference-only recalibration study on these frozen weights, not a
  retraining or architecture sweep.
- Fixed-point inference is a software reference (exact integer arithmetic with
  explicit int32 current clamps). Phase 2 HLS must preserve rounding, saturation,
  threshold and reset semantics and prove its narrower datapath widths do not
  overflow; the Python integer reference and golden vectors are the bit-exact
  contract.
- Software CPU timings recorded by the freeze script are software measurements
  only, not FPGA latency or throughput.

### 12.1 Alignment with Lecture 8 and `SNN_guest_lecture`: taught vs project-specific

The implementation is **partially aligned** with the course material. The
spiking-neuron model, three-layer FC+LIF pattern, surrogate-gradient BPTT
concept, spike/event polarity and time-step framing, scale-128 integer
quantization and HLS-facing export are taught. Several concrete choices are
custom and were not taught; they are retained design choices and are documented
here for the report.

| Aspect | Lecture 8 / teacher example | Implemented SNN | Status |
|---|---|---|---|
| Network pattern | Three `FC + LIF` stages (`SNN_guest_lecture`: `384 -> 64 -> 32 -> 4`, `T=1`; Lecture 8 spiking MLP) | Three `FC + LIF` stages: `12 -> 64 -> 64 -> 5`, `T=50` | **Taught structure**; widths, input size, class count and time steps are project-specific |
| LIF dynamics | Leak/integrate/threshold/reset; lecture teaches hard and subtractive reset; Lecture 8 HLS pseudocode uses immediate subtract; teacher Python uses `snn.Leaky`, teacher HLS uses delayed reset with strict `>` | Immediate subtract reset `v <- v - s*threshold`; fixed-point spike test `v >= threshold` | **Taught mechanics**; reset timing/strictness differs from the teacher HLS code and must be kept consistent in Phase 2 HLS |
| Input spike encoder | Lecture: spike encoding, ON/OFF event polarity and time steps; teacher: Sobel ON/OFF edge density on a 12x16 grid, 384 features, `T=1` | Custom signed delta-threshold encoder over integer 3-sample block sums of the Q7 scale-128 window: 6 positive + 6 negative axis channels, `theta=0.05` (`theta_i=19`), `T=50` | **NOT taught — project-specific design; must be addressed in the report** (see below) |
| Surrogate gradient | Lecture shows triangular and sigmoid-derivative examples; teacher uses `fast_sigmoid` | snnTorch `atan(alpha=2.0)` for BPTT only; no counterpart in inference | **Taught concept**; specific surrogate is project-specific |
| Loss | Lecture/teacher: unweighted cross-entropy plus `1e-5` spike penalty | Class-weighted cross-entropy on spike-count logits, no spike penalty | **Not taught as implemented**; weighted loss is a project choice for class imbalance |
| Optimizer / schedule | Teacher: Adam (`lr=1e-3`), batch 32, 10 epochs, no weight decay, no LR schedule, no gradient clipping | AdamW (`lr=3e-3`, weight decay `0.01`), cosine annealing to 2%, batch 64, gradient clip 5, 150 epochs, patience 40, validation macro-F1 selection | **Not taught**; project training recipe |
| Augmentation | None in the teacher example | Train-only SO(3) rotation with probability 0.5 | **Not taught**; project data-augmentation choice |
| Readout | Lecture contrasts membrane score and spike-count readout (and notes ties for counts); teacher uses mean/final membrane score `mem3` at `T=1` | Separate spiking output LIF (`beta_out=1.0`, threshold `1.0`, subtract reset); logits are integer output spike counts over `T=50` | **Taught concept** (Lecture 8's `T>=2` spike-count alternative); differs from the teacher example |
| Neuron parameters | Teacher: `beta=0.9`, threshold effectively `1.0` | Hidden `beta=0.90` (`beta_q=115`), threshold `0.30` (`threshold_q=38`); output `beta_out=1.0` (`beta_out_q=128`), threshold `1.0` (`readout_threshold_q=128`) | `beta=0.9` matches; thresholds and separate output dynamics are project-specific |
| Fixed-point format | Lecture/teacher: int16 weights `round(128*w)`, `beta ~= 115/128`, int32 accumulation, `>>7`, threshold `128`, round-half-even | Same scheme: global int16 scale-128 weights/biases, int32 currents/accumulators, `>>7` LIF arithmetic (floor shift), integer thresholds `threshold_q=[38,38]`, `beta_q=115`, `beta_out_q=128`, immediate subtract reset, no per-layer scaling | **Taught scheme, directly adopted**; note teacher HLS uses delayed reset and strict `>`, while this project keeps immediate subtract reset and `>=` matching training BPTT and Lecture 8 |
| Sparsity / event cost | Lecture/teacher: zero-skipping of zero inputs/no-spike synapses in HLS | Fixed-point reference is dense; activity and event-based operation counts are measured separately; HLS zero-skipping is a Phase 2 implementation option | **Taught concept**; current reference semantics are dense and Phase 2 must preserve them |
| Provenance | Teacher trained its own network | Retrained from scratch on protocol v1.1 (train includes own recordings) for raw/FIR/IIR seed 0, then frozen after validation-only selection | Project frozen baseline |

**Report requirement — input encoder (must be addressed explicitly).** The
report must not present the signed delta-threshold block-sum encoder as a
course-taught or teacher-example technique. It is a project-specific temporal
encoder chosen for the 6-axis IMU windows: Q7 scale-128 input (`round(x*128)`),
3-sample block sums, signed block differences, threshold `theta_i=19`,
positive/negative channel pairs and `T=50`. The report must (1) distinguish it
clearly from the lecture/teacher spike-coding material, (2) justify the block
size, threshold and time-step count as design choices, (3) state their effect
on event sparsity, latency and hardware cost, (4) note that the first block
emits against zero prior state (`d[0] = S[0]`) and that the encoder is frozen
across raw/FIR/IIR, and (5) identify it as a limitation/opportunity for
comparison because no alternative encoder was trained or evaluated after the
Phase 1 freeze. The taught components (FC+LIF structure, LIF update/reset,
surrogate-gradient BPTT, scale-128 quantization and HLS contract) should be
presented separately from these project-specific additions.

### 12.2 Encoding-threshold trade-off (validation-only, Phase 5)

This is the report's trade-off investigation required by `MiniProject.pdf`
Task 4 ("encoding threshold or time steps versus accuracy and inference
cost"). It sweeps the integer encoder threshold `theta_i` on the **frozen**
protocol-v1.1 `snn_64` weights, with `block=3` (`T=50`), network, readout,
beta and hidden thresholds fixed. No retraining is performed: the weights were
trained at `theta_i=19` (`theta=0.05`), so thresholds other than 19 are
post-freeze recalibration of a fixed model, not retrained optima.

- **Method:** `scripts/phase5_snn_tradeoff.py` loads the frozen weights through
  `ml/weights/manifest.json` (SHA-256 verified), asserts that the validation
  split matches the `val` rows of `ml/results/data/windows.csv` (user `chris`,
  2,273 windows: circle 498, idle 541, square 641, stroke 139, triangle 454),
  re-encodes with `snn.encode_spikes_fixed` and runs
  `snn.fixed_forward_logits`; metrics use `model_utils.compute_metrics`. The
  test split is never loaded.
- **Grid:** `theta_i` in `[4, 8, 12, 16, 19, 24, 32, 48, 64, 96, 128]`
  (`theta = theta_i / (128 * 3)`), 11 thresholds x 3 conditions = 33 points.
- **Baseline gate:** at `theta_i=19` the run reproduces
  `ml/results/models/snn/<cond>/validation.json` `val_metrics_fixed`,
  `activity` and the `validation_activity` sidecar in
  `ml/weights/snn/<cond>.json` exactly (max absolute difference 0.0 for all
  three conditions); any mismatch exits non-zero before writing outputs.

Validation accuracy and macro-F1 (frozen weights, 2,273 windows):

| `theta_i` | `theta` | RAW acc | RAW F1 | FIR acc | FIR F1 | IIR acc | IIR F1 |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 4 | 0.0104 | 0.6964 | 0.6271 | 0.6652 | 0.5894 | 0.6863 | 0.6279 |
| 8 | 0.0208 | 0.7497 | 0.6904 | 0.7233 | 0.6619 | 0.7286 | 0.6697 |
| 12 | 0.0312 | 0.7730 | 0.7170 | 0.7409 | 0.6818 | 0.7369 | 0.6838 |
| 16 | 0.0417 | 0.7699 | 0.7145 | 0.7541 | 0.6989 | 0.7532 | 0.6986 |
| 19 | 0.0495 | 0.7712 | 0.7195 | 0.7668 | 0.7127 | 0.7541 | 0.7055 |
| 24 | 0.0625 | 0.7505 | 0.6999 | 0.7567 | 0.7086 | 0.7435 | 0.6954 |
| 32 | 0.0833 | 0.7105 | 0.6631 | 0.7074 | 0.6542 | 0.6960 | 0.6501 |
| 48 | 0.1250 | 0.5596 | 0.5102 | 0.5807 | 0.5233 | 0.5574 | 0.5108 |
| 64 | 0.1667 | 0.4518 | 0.3888 | 0.4734 | 0.4076 | 0.4545 | 0.3936 |
| 96 | 0.2500 | 0.3471 | 0.2485 | 0.3405 | 0.2375 | 0.3515 | 0.2549 |
| 128 | 0.3333 | 0.2978 | 0.1639 | 0.2860 | 0.1520 | 0.3044 | 0.1787 |

Activity and event-based cost (frozen weights, 2,273 windows):

| `theta_i` | RAW in spk/win | RAW events/win | FIR in spk/win | FIR events/win | IIR in spk/win | IIR events/win |
|---:|---:|---:|---:|---:|---:|---:|
| 4 | 225.9 | 42599 | 221.8 | 40435 | 224.8 | 44591 |
| 8 | 199.3 | 41367 | 194.5 | 38725 | 198.0 | 43051 |
| 12 | 181.3 | 40007 | 176.2 | 37094 | 180.0 | 41615 |
| 16 | 165.9 | 38646 | 161.0 | 35620 | 164.5 | 40175 |
| 19 | 155.5 | 37718 | 150.7 | 34582 | 154.2 | 39204 |
| 24 | 140.1 | 36379 | 135.4 | 32983 | 138.7 | 37711 |
| 32 | 119.6 | 34664 | 115.3 | 30862 | 117.9 | 35719 |
| 48 | 89.2 | 32508 | 85.8 | 27939 | 87.7 | 33129 |
| 64 | 68.5 | 31497 | 65.8 | 26256 | 67.0 | 31774 |
| 96 | 43.1 | 30764 | 41.2 | 24649 | 42.1 | 30618 |
| 128 | 29.3 | 30698 | 27.9 | 24083 | 28.6 | 30307 |

Dense cost is constant across `theta_i`: 259,200 dense MACs/window, 6,650
neuron updates/window, 1,500 encoder ops/window and 267,350 total dense
ops/window. Event-based ops replace dense MACs by measured synaptic events
(`encoder ops + synaptic events + neuron updates`): at `theta_i=19` that is
45,868 (RAW), 42,731 (FIR), 47,353 (IIR) ops/window, matching section 7.

Observations:
- **Activity:** input spikes/window fall monotonically with `theta_i` (RAW
  225.9 at `theta_i=4` to 29.3 at 128; input rate 0.3766 to 0.0489); synaptic
  events/window fall from 42,599 to 30,698 RAW (-27.9 %), 40,435 to 24,083 FIR
  (-40.4 %) and 44,591 to 30,307 IIR (-32.0 %). Hidden firing rates stay in a
  narrow band (RAW hidden1 0.128-0.133, hidden2 0.118-0.103; similar in FIR/IIR)
  because the dense readout still drives spikes.
- **Accuracy:** the deployed `theta_i=19` is the validation macro-F1 optimum for
  all three conditions (RAW 0.7195, FIR 0.7127, IIR 0.7055). RAW accuracy is
  marginally higher at `theta_i=12` (0.7730 vs 0.7712 at 19, but macro-F1
  0.7170 vs 0.7195); FIR and IIR are best at 19 on both metrics. Below 19 the
  extra spikes do not improve macro-F1; above 24 accuracy degrades steeply (`theta_i`
  48: 0.5596/0.5807/0.5574; 128: 0.2978/0.2860/0.3044 accuracy and
  0.1639/0.1520/0.1787 macro-F1: accuracy approaches the 0.238 idle-majority
  baseline and macro-F1 approaches the 0.20 uniform-chance level).
- **Latency and energy:** the PL SNN core runs a fixed `T=50` synchronous
  loop, so the datapath, cycle count and PL latency do not depend on `theta_i`;
  Phase 4 measured direct SNN replay `core_exec` median 2,628 us
  (`results/phase4/phase4_summary.md`). Event-based ops are a model-side
  count, not measured energy; the synchronous PL datapath does not skip
  zero-spike work, so no energy advantage is claimed. See
  `results/phase5/snn_tradeoff/snn_tradeoff.png` for the plots.

**Encoding-recalibration disclosure.** The encoder parameters (`block=3`,
`T=50`, `theta=0.05`/`theta_i=19`) were frozen identically across raw/FIR/IIR
and the sweep in this section was selected on validation data only, after the
freeze, without retraining. No recalibration was deployed: changing `theta_i`
would require rebuilding the frozen HLS/firmware/bitstreams/ELFs and re-running
Phase 4, which is out of scope; the deployed and frozen test results remain at
`theta_i=19` (section 8). The threshold of 19 is therefore both the trained
operating point and the validation-selected setting in this frozen-weight
study; the apparent invariance of the optimum does not rule out a different
optimum if models were retrained per threshold. The study varies only
`theta_i` (no `T`/block, architecture, readout or seed sweep), uses validation
only (`chris`, 2,273 windows), and the validation-to-test gap in section 12
remains unchanged.
