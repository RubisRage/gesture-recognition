# 04 - CNN Software Baseline (substeps 1.4-1.5)

Status: complete (2026-12-24, protocol v1.1). This document defines the
Lecture-7 / teacher-adapted 1D DS-CNN architecture, the training protocol,
the class-style folded-BN Q8.8/Q12.12 fixed-point scheme and the bit-exact
integer reference used by the CNN half of the six Phase 1 configurations
(CNN x raw/FIR/IIR). All results below use protocol v1.1
(`docs/02-dataset-and-protocol.md`, `ml/data.py`): train = john + blanka +
the own recorded sessions `session_ruben` and `session_aitor` (4654 windows,
of which 1267 come from the recordings), validation = chris (2273 windows),
held-out test = igor (2745 windows, evaluated once after the validation-only
freeze). Recordings are used for training only; validation and test are the
same converted users as in protocol v1.0.

## 1. Where the CNN sits in the pipeline

```
PS: ring buffer (raw/FIR/IIR) -> per-condition train-only normalize -> 6x150 window
    -> int16 Q8.8 -> PL DS-CNN core (Conv-BN-ReLU-MaxPool, DW-BN-ReLU,
       PW-BN-ReLU, AvgPool 5 bins, global max, 1x1 linear)
    -> int16 Q8.8 logits (5 classes in LABELS order) -> argmax -> PS UART
```

The CNN consumes the normalized window `(150, 6)` and outputs five logits in
`DATA.LABELS` order `["circle", "idle", "square", "stroke", "triangle"]`.
`ml/window_dataset.py` reconstructs each condition tensor from the frozen
protocol: load raw counts, `D.apply_condition(counts, cond)`,
`D.normalize(..., norm_stats[cond])`, then the saved window starts in
`ml/results/data/windows.csv`; it asserts exact window order and split labels.
No normalization statistic is refit and test windows are never exposed to
training code.

## 2. Augmentation and input conditions

- **Rotation augmentation (train only):** each epoch selects 50% of training
  windows and applies one independent random SO(3) rotation to each selected
  window's gyro and accelerometer 3-vectors (`D.rotate_windows`, seed
  `100000*seed + epoch`), preserving vector norms and class labels. Validation
  and test windows are unrotated. The same augmentation policy is used for
  raw/FIR/IIR.
- **Conditions:** raw (unfiltered), FIR (55-tap Kaiser, Q1.15 fixed-point
  filter) and IIR (4th-order Butterworth, 2 biquads Q2.14). The input tensor
  and per-condition normalization constants (`ml/norm_stats.json["conditions"]`)
  are the only differences between the three training runs; raw/fir/iir each
  have their own train-only mean/std.

## 3. Architecture: 1D DS-CNN adapted from Lecture 7 and the teacher example

The CNN was redesigned around the depthwise-separable CNN (DS-CNN) from the
Lecture 7 material and the teacher reference in
`../cnn_env/CNN_guest_lecture/code/train_cnn_v2.py` / `ds_cnn.cpp`. The
teacher network is a 2D image DS-CNN; the project is a 6-channel 150-sample
sensor window, so the topology (plain Conv, depthwise Conv, pointwise Conv,
coarse temporal bins, 1x1 classifier, global pooling, no hidden dense layer
and no dropout) is kept and every spatial choice is mapped to the temporal
axis.

Deployed forward pass for input `X (B, 6, 150)`, BatchNorm always folded into
the preceding convolution before deployment:

| Stage | Operation | Output |
|---|---|---|
| `conv1` | `Conv1d(6 -> 64, k=3, pad=1, no bias) + BN + ReLU + MaxPool1d(2, 2)` | `(B, 64, 75)` |
| `dw` | `DepthwiseConv1d(64 -> 64, k=3, pad=1, groups=64, no bias) + BN + ReLU` | `(B, 64, 75)` |
| `pw` | `Conv1d(64 -> 32, k=1, no bias) + BN + ReLU` | `(B, 32, 75)` |
| `avgpool` | `AvgPool1d(kernel=15, stride=15)` -> 5 temporal bins | `(B, 32, 5)` |
| `gmp` | global max over the 5 bins | `(B, 32)` |
| `head` | `Linear(32 -> 5, bias=True)` on the pooled features | `(B, 5)` logits |

There is a single configuration, `CANDIDATES["ds_cnn"]` in `ml/cnn.py`:
`conv_ch=64, dw_ch=64, pw_ch=32, kernel=3, maxpool=2, avg_pool=15,
avg_bins=5, pool="max"`. There is no dropout, no hidden dense layer and no
residual block.

### 3.1 What matches the lecture/teacher and what was adapted

| Teacher / Lecture 7 element | Teacher implementation | Project adaptation | Why |
|---|---|---|---|
| Input | 2D `60 x 80 x 1` grayscale image, normalized `(x-0.5)/0.25` | 1D `6 x 150` normalized sensor window (train-only per-condition z-score) | The sensor produces 6 time series per window, not an image; time is the spatial axis. |
| First layer | `Conv2D(16, 3x3, same, no bias) + BN + ReLU + MaxPool(2x2)` | `Conv1d(6 -> 64, k=3, pad=1, no bias) + BN + ReLU + MaxPool(2)` | 1D convolution over time; width 64 instead of 16 for the larger 1D temporal input and imbalance/recorded data (validated against narrower configurations during design). |
| Depthwise layer | `DepthwiseConv2D(3x3) + BN + ReLU` | `DepthwiseConv1d(k=3, pad=1, groups=64) + BN + ReLU` | Same separable block, one temporal kernel per channel. |
| Pointwise layer | `Conv2D(1x1, 16 -> 8) + BN + ReLU` | `Conv1d(k=1, 64 -> 32) + BN + ReLU` | Same 1x1 channel mixing; bottleneck 32 chosen for the 5-class sensor task. |
| Coarse bins | `AveragePooling2D((6, 8))` -> `5 x 5` bins | `AvgPool1d(kernel=15, stride=15)` -> 5 time bins | Divides the 75-step feature map into five equal 15-step segments without overlap; exact same idea on time. |
| Classifier | `Conv2D(1x1, 8 -> num_classes, no BN)` then GAP over bins | `Linear(32 -> 5, bias=True)` evaluated once on the pooled 32-vector | Same linear 1x1 classifier with bias and no BN on logits. With global max pooling the linear layer is applied after the pool so the classifier runs once, not once per bin. |
| Global pooling | Global **average** pooling over the `5 x 5` bins | Global **max** pooling over the 5 temporal bins | A gesture is defined by an active segment inside the window; max keeps the strongest bin response and avoids diluting a short stroke/triangle with quiet bins. Selected on validation only; it also removes a division by 5. |
| Output classes | 4 teacher classes | 5 classes (`circle, idle, square, stroke, triangle`) | Project dataset classes. |
| BatchNorm | `eps=1e-3`, Keras `momentum=0.9` | `eps=1e-3`, PyTorch `momentum=0.1` | PyTorch `momentum=0.1` is the same exponential moving-average decay as Keras `momentum=0.9`; BN is folded before quantization in both cases. |
| Arithmetic | HLS `data_t = ap_fixed<16,8>` for data/weights and `acc_t = ap_fixed<24,12>` accumulators | Q8.8 data/weights/biases (int16), Q12.12 24-bit accumulators, exact integer pooling | Directly follows the class fixed-point style while keeping simple per-tensor constants (section 5). |

### 3.2 Deployed cost

Numbers are computed analytically by `ml/cnn.py::complexity` and recorded in
each selected model's metadata; they are the Phase 2 FPGA resource
justification.

| Layer | Operation | Params | MACs/window | Output |
|---|---|---:|---:|---|
| `conv1` | 6->64, k3, p1 + pool2 | 1,216 | 172,800 | 64 x 75 |
| `dw` | depthwise 64->64, k3, groups64 | 256 | 14,400 | 64 x 75 |
| `pw` | 64->32, k1 | 2,080 | 153,600 | 32 x 75 |
| `avgpool` | k15 stride15 | 0 | 0 | 32 x 5 |
| `gmp` | max over 5 bins | 0 | 0 | 32 |
| `head` | 32->5 linear | 165 | 160 | 5 |
| **Total** | | **3,717 deploy** (3,877 trainable incl. BN) | **340,960** | max activation **9,600** elements (64 x 150) |

The depthwise-separable design gives 3,717 deployed parameters and 340,960
MACs/window, 4.0x fewer MACs than the old v1.0 `cnn_l` baseline (23,973
params, 1,366,976 MACs) while adding coarse temporal binning and a true
depthwise/pointwise split. The max activation buffer is 9,600 int16 values
(64 x 150 element-wise; MaxPool halves it to 4,800 at the first block).

## 4. Training protocol

- Optimizer: AdamW, learning rate 1e-2 (teacher value), weight decay 0.01,
  cosine annealing to 2% of the initial LR over 80 epochs, batch size 64,
  gradient-norm clip 5.
- Loss: cross-entropy with class weights computed from the train window counts
  (`w_c = N_train / (5 * count_c)`); idle is much more frequent than stroke, so
  weighted CE prevents ignoring the smaller classes. Validation/test keep the
  natural window distribution including idle.
- Early stopping/model selection: validation macro-F1 (tie-break accuracy, then
  lower validation loss), patience 15 epochs; the best validation checkpoint is
  restored. 3 seeds (`0, 1, 2`) for every condition (9 runs per condition in
  total because only one config `ds_cnn` is trained).
- Fairness: identical configuration, optimizer, schedule, augmentation, epoch
  budget, seeds and selection rule for raw, FIR and IIR; only the input tensor
  and normalization constants differ. The test split is never loaded here.
- The validation-only search (`ml/train_cnn.py`) trains `ds_cnn` x 3 seeds per
  condition and selects by fixed-point validation macro-F1, then accuracy,
  then float macro-F1, then lower MAC cost.

## 5. Quantization: class-style folded BN, Q8.8 and Q12.12

`ml/cnn.py` defines a bit-exact integer datapath matching the planned HLS
implementation; there is no hidden floating-point operation in inference. The
scheme is deliberately simple and follows the Lecture-7/teacher choice of
`ap_fixed<16,8>` data and `ap_fixed<24,12>` accumulators: a single fixed
per-tensor format for every layer, no calibration set, no per-layer scales and
no quantization-aware training. BatchNorm is folded into the convolution
weights and biases at export time, so the deployed operators contain no BN.

| Stage | Format / rule |
|---|---|
| Input window | signed int16 Q8.8: `q = round_half_even(x * 256)`, saturate to `[-32768, 32767]` (representable `[-128, 127.99609375]`); `INPUT_F=8`, `WEIGHT_SCALE=256` |
| BatchNorm | folded into Conv/Linear weights and biases before quantization (`bn_folded=True`) |
| Weights and biases | signed int16 Q8.8: `q = round_half_even(w * 256)`, saturate to `[-32768, 32767]`; same scale for every block, no calibration |
| Accumulator | signed 24-bit Q12.12 (`acc_bits=24`, `acc_frac=12`, `ACC_SCALE=4096`): convolution products are Q16.16, requantized with round-half-even `>> 4` (divide by 16) and saturated to `[-2^23, 2^23 - 1]` |
| Bias injection | bias in Q12.12 is added to the accumulator after shifting the folded bias by `<< 4` (Q8.8 -> Q12.12) |
| ReLU + requantization | clamp accumulator to `[0, 2^23-1]`, then round-half-even `>> 4` to int16 Q8.8 activation, saturating to `[0, 32767]` |
| Max pooling | max on int16 Q8.8 activations (commutes with monotone requantization) |
| Average pooling | exact integer sum over each 15-sample bin, then round-half-even integer division by 15; no fixed-point multiplier needed |
| Global pooling | exact integer maximum over the 5 temporal bins per channel (no division) |
| Classifier | Q12.12 dot product with Q8.8 weights and bias, requantized `>> 4` to int16 Q8.8 logits; argmax gives the class in `LABELS` order |

Rounding is round-half-even everywhere (`round_half_even`, matching Python
`round` and typical hardware ties-to-even). Saturation counts and maximum
absolute folded values are written to each model's JSON metadata at freeze;
zero weights or biases saturate in all three conditions.

Selected-model folded parameter ranges (from `ml/weights/cnn/<cond>.json`):

| Condition | Max abs folded weight | Max abs folded bias | Saturated weights / biases | Acc clamp range | Fixed vs float val F1 gap |
|---|---:|---:|---:|---|---:|
| raw | 9.2146 | 4.3655 | 0 / 0 | `[-2^23, 2^23-1]` | -0.0020 (fixed higher) |
| FIR | 8.8583 | 3.9163 | 0 / 0 | `[-2^23, 2^23-1]` | -0.0004 (fixed higher) |
| IIR | 7.0125 | 5.8823 | 0 / 0 | `[-2^23, 2^23-1]` | +0.0021 (float higher) |

The fixed-point validation gap is at most 0.0021 macro-F1 (absolute), so the
simple fixed format is sufficient and quantization-aware training was not
needed. Accumulator clamping is theoretically reachable for very large
activations; it is implemented explicitly in `_acc_clamp` and applied in the
integer reference, so the measured fixed-vs-float gap includes its effect.

## 6. Validation results (train/val only, n=2273)

Fixed-point validation metrics are the deployment metrics; float validation
values are the reference. The test split was not loaded during training or
selection.

### 6.1 Candidate search tables (one config `ds_cnn`, 3 seeds per condition)

#### RAW search (3 runs)

| Config | Seed | Float val acc | Float val F1 | Fixed val acc | Fixed val F1 | Agreement | Best epoch |
|---|---:|---:|---:|---:|---:|---:|---:|
| ds_cnn | 0 | 0.8429 | 0.8133 | 0.8425 | 0.8129 | 0.9934 | 12 |
| ds_cnn | 1 | 0.8495 | 0.8317 | 0.8473 | 0.8296 | 0.9978 | 9 |
| ds_cnn | 2 | 0.8025 | 0.7969 | 0.8029 | 0.7972 | 0.9982 | 11 |

**Selected RAW:** `ds_cnn` seed 1, float val acc 0.8495 / F1 0.8317; fixed
val acc 0.8473 / F1 0.8296; agreement 0.9978. Fixed-point per-class
validation:

| Class | Precision | Recall | F1 | Support |
|---|---:|---:|---:|---:|
| circle | 0.9536 | 0.9498 | 0.9517 | 498 |
| idle | 0.9963 | 1.0000 | 0.9982 | 541 |
| square | 0.9294 | 0.6568 | 0.7697 | 641 |
| stroke | 0.6010 | 0.8777 | 0.7135 | 139 |
| triangle | 0.6384 | 0.8128 | 0.7151 | 454 |

Fixed-point validation confusion matrix (rows true, cols predicted, order
circle/idle/square/stroke/triangle):

| True \ Pred | circle | idle | square | stroke | triangle |
|---|---:|---:|---:|---:|---:|
| circle | 473 | 0 | 1 | 13 | 11 |
| idle | 0 | 541 | 0 | 0 | 0 |
| square | 2 | 2 | 421 | 27 | 189 |
| stroke | 5 | 0 | 3 | 122 | 9 |
| triangle | 16 | 0 | 28 | 41 | 369 |

#### FIR search (3 runs)

| Config | Seed | Float val acc | Float val F1 | Fixed val acc | Fixed val F1 | Agreement | Best epoch |
|---|---:|---:|---:|---:|---:|---:|---:|
| ds_cnn | 0 | 0.8443 | 0.8078 | 0.8451 | 0.8086 | 0.9956 | 20 |
| ds_cnn | 1 | 0.8825 | 0.8656 | 0.8825 | 0.8652 | 0.9991 | 32 |
| ds_cnn | 2 | 0.8135 | 0.7770 | 0.8121 | 0.7752 | 0.9965 | 5 |

**Selected FIR:** `ds_cnn` seed 1, float val acc 0.8825 / F1 0.8656; fixed
val acc 0.8825 / F1 0.8652; agreement 0.9991. Fixed-point per-class
validation:

| Class | Precision | Recall | F1 | Support |
|---|---:|---:|---:|---:|
| circle | 0.9716 | 0.9618 | 0.9667 | 498 |
| idle | 0.9945 | 1.0000 | 0.9972 | 541 |
| square | 0.8154 | 0.8752 | 0.8442 | 641 |
| stroke | 0.7176 | 0.8777 | 0.7896 | 139 |
| triangle | 0.8016 | 0.6674 | 0.7284 | 454 |

Fixed-point validation confusion matrix:

| True \ Pred | circle | idle | square | stroke | triangle |
|---|---:|---:|---:|---:|---:|
| circle | 479 | 0 | 8 | 4 | 7 |
| idle | 0 | 541 | 0 | 0 | 0 |
| square | 4 | 3 | 561 | 19 | 54 |
| stroke | 2 | 0 | 1 | 122 | 14 |
| triangle | 8 | 0 | 118 | 25 | 303 |

#### IIR search (3 runs)

| Config | Seed | Float val acc | Float val F1 | Fixed val acc | Fixed val F1 | Agreement | Best epoch |
|---|---:|---:|---:|---:|---:|---:|---:|
| ds_cnn | 0 | 0.8368 | 0.8211 | 0.8381 | 0.8232 | 0.9978 | 53 |
| ds_cnn | 1 | 0.8403 | 0.8161 | 0.8403 | 0.8153 | 0.9982 | 20 |
| ds_cnn | 2 | 0.8346 | 0.8050 | 0.8368 | 0.8077 | 0.9965 | 11 |

**Selected IIR:** `ds_cnn` seed 0, float val acc 0.8368 / F1 0.8211; fixed
val acc 0.8381 / F1 0.8232; agreement 0.9978. Fixed-point per-class
validation:

| Class | Precision | Recall | F1 | Support |
|---|---:|---:|---:|---:|
| circle | 0.8992 | 0.9317 | 0.9152 | 498 |
| idle | 0.9963 | 1.0000 | 0.9982 | 541 |
| square | 0.8520 | 0.6646 | 0.7467 | 641 |
| stroke | 0.6009 | 0.9424 | 0.7339 | 139 |
| triangle | 0.6915 | 0.7555 | 0.7221 | 454 |

Fixed-point validation confusion matrix:

| True \ Pred | circle | idle | square | stroke | triangle |
|---|---:|---:|---:|---:|---:|
| circle | 464 | 0 | 1 | 28 | 5 |
| idle | 0 | 541 | 0 | 0 | 0 |
| square | 40 | 2 | 426 | 28 | 145 |
| stroke | 2 | 0 | 3 | 131 | 3 |
| triangle | 10 | 0 | 70 | 31 | 343 |

### 6.2 Comparison across conditions (validation, fixed-point)

| Condition | Selected seed | Val acc | Val macro-F1 | Agreement float/fixed | Best epoch | Run epochs | Train time (s) |
|---|---:|---:|---:|---:|---:|---:|---:|
| raw | 1 | 0.8473 | 0.8296 | 0.9978 | 9 | 24 | 10.6 |
| FIR | 1 | 0.8825 | 0.8652 | 0.9991 | 32 | 47 | 21.1 |
| IIR | 0 | 0.8381 | 0.8232 | 0.9978 | 53 | 68 | 31.4 |

FIR is the best CNN condition on validation by both accuracy and macro-F1
(+0.0356 F1 over raw, +0.0420 over IIR). Idle is essentially perfect in all
conditions (F1 0.997-0.998); the remaining errors are mostly square/triangle
and stroke/circle confusions, reflecting the shared gesture shapes. All three
selected DS-CNN models are far stronger on validation than the old v1.0
`cnn_l` baseline (raw 0.8154, FIR 0.7852, IIR 0.7727 macro-F1), due to the
recorded train-only data plus the DS-CNN head/pooling changes.

## 7. Test evaluation (substep 1.8, once after freeze)

The frozen weights in `ml/weights/cnn/` were evaluated once on the held-out
test split (igor, 2745 windows) after all selection decisions were fixed.
No test result was used to change architecture, filtering, seed or
quantization. Fixed-point is the deployment metric; float is the software
reference.

| Condition | Seed | Float test acc | Float test F1 | Fixed test acc | Fixed test F1 | Quant gap acc | Quant gap F1 | Agreement | CPU fixed ms/window |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| raw | 1 | 0.6171 | 0.6088 | 0.6175 | 0.6093 | +0.0004 | +0.0005 | 0.9960 | 2.455 |
| FIR | 1 | 0.6120 | 0.5928 | 0.6098 | 0.5908 | -0.0022 | -0.0021 | 0.9934 | 2.439 |
| IIR | 0 | 0.6189 | 0.5988 | 0.6175 | 0.5979 | -0.0015 | -0.0009 | 0.9942 | 2.422 |

Fixed-point test per-class metrics:

| Condition | Class | Precision | Recall | F1 | Support |
|---|---|---:|---:|---:|---:|
| raw | circle | 0.6354 | 0.6320 | 0.6337 | 557 |
| raw | idle | 1.0000 | 1.0000 | 1.0000 | 626 |
| raw | square | 0.7708 | 0.2964 | 0.4282 | 749 |
| raw | stroke | 0.4243 | 0.7235 | 0.5349 | 217 |
| raw | triangle | 0.3727 | 0.5671 | 0.4498 | 596 |
| FIR | circle | 0.5825 | 0.6338 | 0.6071 | 557 |
| FIR | idle | 0.9984 | 1.0000 | 0.9992 | 626 |
| FIR | square | 0.6400 | 0.4272 | 0.5124 | 749 |
| FIR | stroke | 0.3333 | 0.6452 | 0.4396 | 217 |
| FIR | triangle | 0.3970 | 0.3943 | 0.3956 | 596 |
| IIR | circle | 0.5694 | 0.8025 | 0.6662 | 557 |
| IIR | idle | 1.0000 | 1.0000 | 1.0000 | 626 |
| IIR | square | 0.7276 | 0.2710 | 0.3949 | 749 |
| IIR | stroke | 0.3811 | 0.8571 | 0.5277 | 217 |
| IIR | triangle | 0.4109 | 0.3909 | 0.4007 | 596 |

Fixed-point confusion matrices (rows true, cols predicted, order
circle/idle/square/stroke/triangle):

| Condition | True \ Pred | circle | idle | square | stroke | triangle |
|---|---|---:|---:|---:|---:|---:|
| raw | circle | 352 | 0 | 3 | 11 | 191 |
| raw | idle | 0 | 626 | 0 | 0 | 0 |
| raw | square | 60 | 0 | 222 | 106 | 361 |
| raw | stroke | 15 | 0 | 28 | 157 | 17 |
| raw | triangle | 127 | 0 | 35 | 96 | 338 |
| FIR | circle | 353 | 0 | 8 | 41 | 155 |
| FIR | idle | 0 | 626 | 0 | 0 | 0 |
| FIR | square | 131 | 0 | 320 | 115 | 183 |
| FIR | stroke | 13 | 1 | 44 | 140 | 19 |
| FIR | triangle | 109 | 0 | 128 | 124 | 235 |
| IIR | circle | 447 | 0 | 0 | 32 | 78 |
| IIR | idle | 0 | 626 | 0 | 0 | 0 |
| IIR | square | 144 | 0 | 203 | 146 | 256 |
| IIR | stroke | 27 | 0 | 4 | 186 | 0 |
| IIR | triangle | 167 | 0 | 72 | 124 | 233 |

Confusion plots: `ml/results/models/final/cnn_{raw,fir,iir}_confusion.png`.

**Observation for the report:** under protocol v1.1 the held-out test scores
on igor are lower than the earlier v1.0 dataset-only scores, even though
validation scores are much higher: raw/FIR/IIR fixed macro-F1 is
0.6093/0.5908/0.5979 versus the old v1.0 0.6650/0.6204/0.7024. The test
subject was not used for any decision; the drop is the honest measured effect
of adding the two recorded training sessions (which change the train
distribution and normalization statistics) together with the new DS-CNN
architecture and Q8.8 quantization. The validation-only filter ranking is
unchanged (FIR selected; section 6.2 and `docs/03`), and the frozen protocol
was not revised after seeing test. Quantization is nearly lossless on test
(|F1 gap| <= 0.0021, float/fixed agreement >= 0.9934).

## 8. Exports, golden vectors and Phase 2 contract

`ml/freeze_models.py` writes the six frozen models and their metadata:

| File | Content |
|---|---|
| `ml/weights/cnn/<cond>.npz` | folded int16 Q8.8 arrays `conv1_w (64,6,3)`, `conv1_b (64,)`, `dw_w (64,1,3)`, `dw_b (64,)`, `pw_w (32,64,1)`, `pw_b (32,)`, `head_w (5,32)`, `head_b (5,)` |
| `ml/weights/cnn/<cond>.json` | architecture/config, fixed_point metadata (`kind="ds_cnn_1d_fixed"`, `input_f=8`, `data_bits=16`, `acc_bits=24`, `acc_frac=12`, `weight_scale=256`, `acc_scale=4096`, `requant_shift=4`, rounding, avg pool bins, global pool), block tensor names/dtypes, quantization rule strings, complexity, validation metrics and seed |
| `ml/weights/golden/cnn_<cond>.npz` | 50 golden vectors per condition (10 per class, class-stratified), inputs in int16 Q8.8, logits in int16 Q8.8 and expected argmax; used by `ml/test_models.py` |
| `ml/weights/manifest.json` | schema `gesture-models-manifest-v1`, SHA-256 of every weight/sidecar/golden file, selected seeds, input quantization (Q8.8, f=8, scale 256, clip range), selection rule, complexity, validation metrics, quantization rules |

The golden vectors are generated from the frozen integer reference in
`ml/cnn.py::_fixed_forward_logits_batch`; the Phase 2 HLS core must reproduce
the same int16 logits and argmax for these 2745-window-trained models. All
fixed-point output logits are signed int16 Q8.8; the PS takes argmax over the
five values in `LABELS` order.

## 9. Files, outputs and reproducing

| Path | Purpose |
|---|---|
| `ml/cnn.py` | DS-CNN config, PyTorch model, BN folding, Q8.8/Q12.12 quantization, bit-exact integer forward, golden I/O |
| `ml/train_cnn.py` | validation-only training/search for one condition or `--all` |
| `ml/freeze_models.py` | validates, folds, quantizes and freezes selected CNN/SNN models; writes manifest, golden vectors and one test evaluation |
| `ml/test_models.py` | golden/export/manifest/architecture/quantization tests |
| `ml/results/models/cnn/<cond>/search.json` | validation search runs and selected model per condition |
| `ml/results/models/cnn/<cond>/ds_cnn_s<seed>_metrics.json` | per-run float/fixed validation metrics and predictions |
| `ml/results/models/cnn/<cond>/ds_cnn_s<seed>.pt`, `_fixed.npz`, `_fixed.json` | checkpoints and candidate fixed bundles |
| `ml/weights/cnn/<cond>.npz`, `.json` | frozen deployment weights and metadata |
| `ml/weights/golden/cnn_<cond>.npz` | golden vectors |
| `ml/results/models/final/test_cnn_<cond>.json` | one-time held-out test metrics |
| `ml/results/models/final/summary.json`, `.csv`, `filter_selection.json` | all six frozen results and validation-only filter choice |

Commands (from repository root):

```bash
# retrain validation-only search, all conditions, 3 seeds (defaults: lr 1e-2,
# epochs 80, patience 15, batch 64, weight decay 0.01, augmentation 0.5)
.venv/bin/python ml/train_cnn.py --all --seeds 0 1 2 --verbose

# single condition
.venv/bin/python ml/train_cnn.py --condition raw --seeds 0 1 2 --verbose

# freeze validation-selected weights, write golden vectors, evaluate test once
.venv/bin/python ml/freeze_models.py

# verification
.venv/bin/python ml/test_models.py
```

## 10. Verification summary

- `ml/test_models.py`: 16/16 passed (recorded-training protocol windows,
  DS-CNN structure/complexity, Q8.8/Q12.12 folded-BN quantization and fixed
  reference, golden vectors, manifest v1.1, final six-config consistency).
- Float vs fixed validation: agreement 0.993-0.999, |F1 gap| <= 0.0021.
- Float vs fixed test: agreement 0.993-0.996, |F1 gap| <= 0.0021.
- No weight or bias saturates in any selected CNN; no input saturation on the
  train/validation normalized range.
- Frozen output: 18 files (6 models x weight npz + json + golden) with SHA-256
  recorded in `ml/weights/manifest.json`; 50 golden vectors per model.

## 11. Limitations and notes for the report

- The test score drop versus the old v1.0 dataset-only results (section 7) is
  reported as measured. The recorded sessions are train-only and were not
  used to tune test-facing choices; no post-test revision was made.
- The DS-CNN structure is a 1D adaptation of the 2D teacher example; only one
  configuration was trained after the design validation, so no broad
  architecture ablation is claimed. Width 64/64/32 and global max over 5 bins
  were chosen from validation-only probes.
- Fixed Q8.8/Q12.12 with 24-bit accumulators is simple and class-style, but
  the accumulator has a finite clamp `[-2^23, 2^23-1]`; the kernel saturates
  explicitly. Very large activations outside the training/validation range
  could clamp on device.
- Class imbalance remains: idle has much higher support than stroke, and the
  natural window distribution is preserved on validation/test. Stroke and
  triangle are still the hardest classes on the held-out test subject.
- CPU timing in the final JSON is software reference timing only, not an FPGA
  cycle count.
