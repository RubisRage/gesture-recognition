#!/usr/bin/env python3
"""Lecture-7 / teacher-style depthwise-separable CNN and fixed-point reference.

The 2D DS-CNN from the course example (CNN_guest_lecture/code/train_cnn.py and
ds_cnn.cpp) is adapted to 1D temporal IMU windows:

  input (6 channels x 150 samples, z-scored)
    -> Conv1d(6 -> 16, k=3, pad=1) + BN(eps=1e-3) + ReLU + MaxPool1d(2)
    -> DepthwiseConv1d(16, k=3, pad=1) + BN + ReLU
    -> PointwiseConv1d(16 -> 8, k=1) + BN + ReLU
    -> AveragePool1d(kernel=15, stride=15) -> 5 temporal bins
    -> GlobalMaxPooling over the 5 bins (32 features)
    -> Linear 1x1 classifier 32 -> 5 (bias, no BN) -> logits

Adaptations to the 6-axis IMU window (documented in docs/04-cnn.md):
  * teacher 2D image (1x60x80) -> 1D 6-channel x 150 normalized window;
  * teacher Conv2D/DW2D/PW2D kernels -> Conv1d/DepthwiseConv1d/PointwiseConv1d
    with k=3 (same single DS block and 5 bins);
  * width 16/16/8 -> 64/64/32 so the compact model has enough capacity for
    five gesture classes on temporal IMU data (3,717 deploy params);
  * teacher GAP over the 5x5 spatial bins -> global max over the 5 temporal
    bins, because a gesture occupies a localized part of the window and max
    pooling is invariant to its temporal position (and needs no division).

Deployment/quantization follows Lecture 7 and the teacher HLS example:
  * BatchNorm folded into conv1 / depthwise / pointwise weights and biases,
    classifier has no BN (same as teacher export).
  * data type Q8.8: signed 16-bit with 8 fractional bits (int16, scale 256,
    range [-128, 127.99609375]) for folded weights, biases, activations,
    input windows and logits.
  * accumulator type Q12.12: signed 24-bit with 12 fractional bits
    (scale 4096, range [-2048, 2047.999755859...]), represented in int64
    here.  Q8.8 x Q8.8 products are Q16.16 and are requantized to Q12.12
    with round-half-even (>>4); biases are shifted <<4 into Q12.12.
  * ReLU is applied to the Q12.12 accumulator, then converted back to Q8.8
    with round-half-even (>>4) and int16 saturation.
  * AveragePool1d uses an exact integer rounded average (round-half-even
    division by 15) instead of a fixed-point reciprocal multiply; the global
    max over the 5 bins is an exact integer maximum with no division.
  * The integer forward pass below is bit-exact and is the reference for HLS.
"""
from __future__ import annotations

import copy

import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F

import data as D

LABELS = list(D.LABELS)

INPUT_BITS = 16
INPUT_F = 8                     # Q8.8 input/activation/weight fraction bits
DATA_FRAC = 8
WEIGHT_SCALE = 1 << DATA_FRAC   # 256
ACC_BITS = 24
ACC_FRAC = 12
ACC_SCALE = 1 << ACC_FRAC       # 4096
ACC_MIN = -(1 << (ACC_BITS - 1))
ACC_MAX = (1 << (ACC_BITS - 1)) - 1
DATA_MIN = -(1 << (INPUT_BITS - 1))
DATA_MAX = (1 << (INPUT_BITS - 1)) - 1
REQUANT_SHIFT = ACC_FRAC - DATA_FRAC  # Q12.12 -> Q8.8 is >> 4

AVG_POOL_KERNEL = 15
AVG_POOL_BINS = 5
GLOBAL_POOL = "max"

CANDIDATES = {
    "ds_cnn": {
        "conv_ch": 64,
        "dw_ch": 64,
        "pw_ch": 32,
        "kernel": 3,
        "maxpool": 2,
        "avg_pool": AVG_POOL_KERNEL,
        "avg_bins": AVG_POOL_BINS,
        "pool": GLOBAL_POOL,
    },
}


def _bn(channels: int) -> nn.BatchNorm1d:
    # Keras defaults from the teacher scripts: momentum=0.9 -> PyTorch 0.1,
    # epsilon=1e-3.
    return nn.BatchNorm1d(channels, eps=1e-3, momentum=0.1)


class DSCNN(nn.Module):
    """1D depthwise-separable CNN adapted from the Lecture 7 example."""

    def __init__(self, config: dict):
        super().__init__()
        self.config = {k: (list(v) if isinstance(v, list) else v) for k, v in config.items()}
        self.conv_ch = int(config["conv_ch"])
        self.dw_ch = int(config["dw_ch"])
        self.pw_ch = int(config["pw_ch"])
        self.kernel = int(config["kernel"])
        self.maxpool = int(config["maxpool"])
        self.avg_pool = int(config.get("avg_pool", AVG_POOL_KERNEL))
        self.avg_bins = int(config.get("avg_bins", AVG_POOL_BINS))
        self.pool = str(config.get("pool", GLOBAL_POOL))
        assert self.conv_ch == self.dw_ch
        assert self.pool == "max"

        self.conv1 = nn.Conv1d(D.N_CH, self.conv_ch, self.kernel,
                               padding=self.kernel // 2, bias=False)
        self.bn1 = _bn(self.conv_ch)
        self.dw = nn.Conv1d(self.dw_ch, self.dw_ch, self.kernel,
                            padding=self.kernel // 2, groups=self.dw_ch, bias=False)
        self.bn_dw = _bn(self.dw_ch)
        self.pw = nn.Conv1d(self.dw_ch, self.pw_ch, 1, bias=False)
        self.bn_pw = _bn(self.pw_ch)
        self.head = nn.Linear(self.pw_ch, len(LABELS), bias=True)

    def forward(self, x):
        # x: (B, 6, W) channels-first
        x = F.relu(self.bn1(self.conv1(x)))
        x = F.max_pool1d(x, kernel_size=self.maxpool, stride=self.maxpool)
        x = F.relu(self.bn_dw(self.dw(x)))
        x = F.relu(self.bn_pw(self.pw(x)))
        x = F.avg_pool1d(x, kernel_size=self.avg_pool, stride=self.avg_pool)
        feat = x.max(dim=-1).values  # global max over the 5 temporal bins
        return self.head(feat)


def build_model(config_name: str = "ds_cnn", config: dict | None = None) -> DSCNN:
    if config is None:
        config = CANDIDATES[config_name]
    return DSCNN(config)


def complexity(config: dict) -> dict:
    """Deployment parameter count, MACs and activation sizes (one window)."""
    c1 = int(config["conv_ch"])
    dwc = int(config["dw_ch"])
    pwc = int(config["pw_ch"])
    k = int(config["kernel"])
    mp = int(config["maxpool"])
    avg_k = int(config.get("avg_pool", AVG_POOL_KERNEL))
    t = D.WINDOW
    t_pool = t // mp
    assert t % mp == 0 and t_pool % avg_k == 0
    bins = t_pool // avg_k
    assert bins == int(config.get("avg_bins", AVG_POOL_BINS))
    pool_mode = str(config.get("pool", GLOBAL_POOL))
    assert pool_mode == "max"

    conv1_w = c1 * D.N_CH * k
    conv1_b = c1
    dw_w = dwc * k
    dw_b = dwc
    pw_w = pwc * dwc
    pw_b = pwc
    head_w = len(LABELS) * pwc
    head_b = len(LABELS)
    conv1_macs = conv1_w * t
    dw_macs = dw_w * t_pool
    pw_macs = pw_w * t_pool
    head_macs = head_w
    params = conv1_w + conv1_b + dw_w + dw_b + pw_w + pw_b + head_w + head_b
    macs = conv1_macs + dw_macs + pw_macs + head_macs
    max_act = max(c1 * t, dwc * t_pool, pwc * t_pool, pwc * bins, pwc)
    layers = [
        {"name": "conv1", "type": "conv1d", "in": D.N_CH, "out": c1, "kernel": k,
         "padding": k // 2, "groups": 1, "t_in": t, "t_out": t_pool,
         "params": conv1_w + conv1_b, "macs": conv1_macs},
        {"name": "dw", "type": "depthwise_conv1d", "in": dwc, "out": dwc, "kernel": k,
         "padding": k // 2, "groups": dwc, "t_in": t_pool, "t_out": t_pool,
         "params": dw_w + dw_b, "macs": dw_macs},
        {"name": "pw", "type": "pointwise_conv1d", "in": dwc, "out": pwc, "kernel": 1,
         "padding": 0, "groups": 1, "t_in": t_pool, "t_out": t_pool,
         "params": pw_w + pw_b, "macs": pw_macs},
        {"name": "avgpool", "type": "average_pool1d", "kernel": avg_k, "stride": avg_k,
         "t_in": t_pool, "t_out": bins, "params": 0, "macs": 0},
        {"name": "gmp", "type": "global_max_pool1d", "in": pwc, "bins": bins,
         "out": pwc, "params": 0, "macs": 0},
        {"name": "head", "type": "linear_1x1", "in": pwc, "out": len(LABELS),
         "params": head_w + head_b, "macs": head_macs},
    ]
    return {
        "architecture": "ds_cnn_1d",
        "params_deploy": int(params),
        "params_trainable": int(conv1_w + dw_w + pw_w + head_w + head_b
                                + 2 * (c1 + dwc + pwc)),
        "bn_folded_params": int(2 * (c1 + dwc + pwc)),
        "dense_params": int(head_w + head_b),
        "dense_macs": int(head_macs),
        "macs_per_window": int(macs),
        "max_activation_elements": int(max_act),
        "avg_pool_bins": int(bins),
        "global_pool": pool_mode,
        "layers": layers,
    }


# ---------------------------------------------------------------------------
# BatchNorm folding and float reference
# ---------------------------------------------------------------------------
def _fold_conv_bn(conv: nn.Conv1d, bn: nn.BatchNorm1d):
    w = conv.weight.detach().to(torch.float64)
    gamma = bn.weight.detach().to(torch.float64)
    beta = bn.bias.detach().to(torch.float64)
    mean = bn.running_mean.detach().to(torch.float64)
    var = bn.running_var.detach().to(torch.float64)
    scale = gamma / torch.sqrt(var + bn.eps)
    if conv.groups == 1:
        w_f = w * scale.view(-1, 1, 1)
    else:
        w_f = w * scale.view(-1, 1, 1)
    b_f = beta - mean * scale
    return w_f, b_f


def folded_weights(model: DSCNN):
    """Return folded blocks (conv1, dw, pw, head) with BN folded (float64)."""
    model.eval()
    c1w, c1b = _fold_conv_bn(model.conv1, model.bn1)
    dww, dwb = _fold_conv_bn(model.dw, model.bn_dw)
    pww, pwb = _fold_conv_bn(model.pw, model.bn_pw)
    blocks = {
        "conv1": {"w": c1w, "b": c1b, "kernel": int(model.conv1.kernel_size[0]),
                  "padding": int(model.conv1.padding[0]), "groups": 1},
        "dw": {"w": dww, "b": dwb, "kernel": int(model.dw.kernel_size[0]),
               "padding": int(model.dw.padding[0]), "groups": int(model.dw.groups)},
        "pw": {"w": pww, "b": pwb, "kernel": 1, "padding": 0, "groups": 1},
        "head": {"w": model.head.weight.detach().to(torch.float64),
                 "b": model.head.bias.detach().to(torch.float64)},
    }
    return blocks


def folded_float_forward(blocks, X_np: np.ndarray, return_features: bool = False):
    """Float folded inference. X_np: (N, W, 6) -> logits (N, 5) float64."""
    x = torch.from_numpy(np.asarray(X_np, dtype=np.float64)).transpose(1, 2)
    c1, dw, pw, head = blocks["conv1"], blocks["dw"], blocks["pw"], blocks["head"]
    x = F.relu(F.conv1d(x, c1["w"], c1["b"], padding=c1["padding"]))
    x = F.max_pool1d(x, kernel_size=2, stride=2)
    x = F.relu(F.conv1d(x, dw["w"], dw["b"], padding=dw["padding"], groups=dw["groups"]))
    x = F.relu(F.conv1d(x, pw["w"], pw["b"], padding=0))
    bins = x.shape[-1] // AVG_POOL_KERNEL
    x = x.reshape(x.shape[0], x.shape[1], bins, AVG_POOL_KERNEL).mean(dim=-1)
    feat = x.max(dim=-1).values
    logits = feat @ head["w"].T + head["b"]
    if return_features:
        return logits, feat
    return logits


# ---------------------------------------------------------------------------
# Post-training quantization: folded Q8.8 weights/biases, Q12.12 accumulators
# ---------------------------------------------------------------------------
def _q8_8(arr) -> tuple[np.ndarray, int, float]:
    a = np.asarray(arr, dtype=np.float64)
    q = np.rint(a * WEIGHT_SCALE)
    n_sat = int(np.sum((q < DATA_MIN) | (q > DATA_MAX)))
    q = np.clip(q, DATA_MIN, DATA_MAX).astype(np.int16)
    return q, n_sat, float(np.max(np.abs(a))) if a.size else 0.0


def quantize_model(model: DSCNN, input_f: int = INPUT_F) -> dict:
    """Simple class-style PTQ: fold BN and quantize every folded weight/bias to Q8.8.

    No calibration data or per-tensor scaling is used: all folded parameters
    share the Lecture-7 fixed-point format Q8.8 (int16, scale 256).
    """
    if int(input_f) != INPUT_F:
        raise ValueError(f"DS-CNN uses Q{INPUT_F}.{DATA_FRAC} input; got input_f={input_f}")
    f = folded_weights(model)
    blocks = {}
    n_sat_w = n_sat_b = 0
    max_w = max_b = 0.0
    for name in ("conv1", "dw", "pw", "head"):
        qw, sw, mw = _q8_8(f[name]["w"].cpu().numpy())
        qb, sb, mb = _q8_8(f[name]["b"].cpu().numpy())
        n_sat_w += sw
        n_sat_b += sb
        max_w = max(max_w, mw)
        max_b = max(max_b, mb)
        blocks[name] = {
            "qw": qw, "qb": qb,
            "w_shape": list(qw.shape), "b_shape": list(qb.shape),
        }
        if name in ("conv1", "dw"):
            blocks[name]["kernel"] = int(f[name]["kernel"])
            blocks[name]["padding"] = int(f[name]["padding"])
            blocks[name]["groups"] = int(f[name]["groups"])
    return {
        "kind": "ds_cnn_1d_fixed",
        "architecture": "ds_cnn_1d",
        "config": copy.deepcopy(model.config),
        "input_f": INPUT_F,
        "input_bits": INPUT_BITS,
        "data_bits": INPUT_BITS,
        "data_frac": DATA_FRAC,
        "acc_bits": ACC_BITS,
        "acc_frac": ACC_FRAC,
        "weight_scale": WEIGHT_SCALE,
        "acc_scale": ACC_SCALE,
        "requant_shift": REQUANT_SHIFT,
        "rounding": "round_half_even",
        "avg_pool_kernel": AVG_POOL_KERNEL,
        "avg_pool_bins": AVG_POOL_BINS,
        "global_pool": "max",
        "maxpool": int(model.maxpool),
        "blocks": blocks,
        "quantization": {
            "scheme": "class_q8_8_q12_12_folded_bn",
            "bn_folded": True,
            "per_tensor_calibration": False,
            "n_saturated_weights": int(n_sat_w),
            "n_saturated_biases": int(n_sat_b),
            "max_abs_folded_weight": max_w,
            "max_abs_folded_bias": max_b,
        },
    }


def calibrate_quant(model: DSCNN, *args, **kwargs) -> dict:
    """Backward-compatible name: DS-CNN needs no calibration data (fold + Q8.8)."""
    return quantize_model(model)


# ---------------------------------------------------------------------------
# Bit-exact integer forward pass (Q8.8 data, Q12.12 24-bit accumulator)
# ---------------------------------------------------------------------------
def quantize_input(X_np: np.ndarray, f_in: int = INPUT_F) -> np.ndarray:
    """Normalized float window -> signed int16 Q(f_in) with saturation."""
    q = np.rint(np.asarray(X_np, dtype=np.float64) * float(2 ** int(f_in)))
    return np.clip(q, DATA_MIN, DATA_MAX).astype(np.int16)


def _round_shift_even_int(x: np.ndarray, shift: int) -> np.ndarray:
    """Signed integer division by 2^shift with round-half-even (floor based)."""
    x = np.asarray(x, dtype=np.int64)
    if shift == 0:
        return x
    if shift < 0:
        return x * np.int64(1 << (-shift))
    d = np.int64(1 << shift)
    q = x // d
    r = x - q * d
    half = d >> 1
    inc = (r > half) | ((r == half) & ((q & 1) == 1))
    return q + inc.astype(np.int64)


def _div_round_half_even_int(x: np.ndarray, d: int) -> np.ndarray:
    """Signed integer division by d>0 with round-half-even."""
    x = np.asarray(x, dtype=np.int64)
    d = np.int64(d)
    sign = np.where(x < 0, np.int64(-1), np.int64(1))
    a = np.abs(x)
    q, r = np.divmod(a, d)
    twice = r * 2
    inc = (twice > d) | ((twice == d) & ((q & 1) == 1))
    q = q + inc.astype(np.int64)
    return sign * q


def _acc_clamp(acc: np.ndarray) -> np.ndarray:
    return np.clip(acc, ACC_MIN, ACC_MAX)


def _relu_requant(acc: np.ndarray) -> np.ndarray:
    """Q12.12 acc -> ReLU -> Q8.8 int16 (round-half-even, saturating)."""
    acc = _acc_clamp(acc)
    q = _round_shift_even_int(np.maximum(acc, 0), REQUANT_SHIFT)
    return np.clip(q, 0, DATA_MAX).astype(np.int16)


def _conv1d_int(x: np.ndarray, w: np.ndarray, b: np.ndarray, padding: int,
                groups: int = 1) -> np.ndarray:
    """Integer conv1d Q8.8 inputs/weights -> Q12.12 accumulator (N,Cout,T)."""
    x = np.asarray(x, dtype=np.int64)
    w = np.asarray(w, dtype=np.int64)
    b = np.asarray(b, dtype=np.int64)
    n, cin, t = x.shape
    cout, cin_g, k = w.shape
    xp = np.pad(x, ((0, 0), (0, 0), (padding, padding)), mode="constant")
    # windows: (N, Cin, T, k)
    win = np.lib.stride_tricks.sliding_window_view(xp, k, axis=-1)
    if groups == 1:
        assert cin_g == cin
        acc = np.zeros((n, cout, t), dtype=np.int64)
        for o in range(cout):
            # Q16.16 products -> Q12.12 each, then sum
            prod = win[:, :, :, :] * w[o].reshape(1, cin, 1, k)
            pq = _round_shift_even_int(prod, REQUANT_SHIFT)
            acc[:, o, :] = pq.sum(axis=(1, 3))
    else:
        assert groups == cin == cout and cin_g == 1
        prod = win * w.reshape(1, cin, 1, k)
        pq = _round_shift_even_int(prod, REQUANT_SHIFT)
        acc = pq.sum(axis=3)
    acc = _acc_clamp(acc + (b.reshape(1, -1, 1) << REQUANT_SHIFT))
    return acc


def _fixed_forward_logits_batch(qmodel: dict, q_input: np.ndarray) -> np.ndarray:
    q = np.asarray(q_input, dtype=np.int64).transpose(0, 2, 1)  # (N,6,W)
    bl = qmodel["blocks"]
    mp = int(qmodel.get("maxpool", 2))

    # Conv1 + ReLU + Q8.8 + MaxPool1d
    acc = _conv1d_int(q, bl["conv1"]["qw"], bl["conv1"]["qb"],
                      int(bl["conv1"]["padding"]), 1)
    x = _relu_requant(acc)
    n, c, t = x.shape
    t2 = (t // mp) * mp
    x = x[:, :, :t2].reshape(n, c, t2 // mp, mp).max(axis=-1)

    # Depthwise conv + ReLU + Q8.8
    acc = _conv1d_int(x, bl["dw"]["qw"], bl["dw"]["qb"],
                      int(bl["dw"]["padding"]), int(bl["dw"]["groups"]))
    x = _relu_requant(acc)

    # Pointwise conv (k=1) + ReLU + Q8.8
    acc = _conv1d_int(x, bl["pw"]["qw"], bl["pw"]["qb"], 0, 1)
    x = _relu_requant(acc)

    # AveragePool1d over 15 samples -> 5 bins (Q8.8 rounded exact averages)
    n, c, t = x.shape
    ak = int(qmodel.get("avg_pool_kernel", AVG_POOL_KERNEL))
    bins = int(qmodel.get("avg_pool_bins", AVG_POOL_BINS))
    assert t == ak * bins
    s = x.reshape(n, c, bins, ak).sum(axis=-1, dtype=np.int64)
    x = np.clip(_div_round_half_even_int(s, ak), DATA_MIN, DATA_MAX).astype(np.int64)

    # GlobalMaxPooling over the 5 bins -> (N, pw_ch) Q8.8 (exact integer max)
    feat = x.max(axis=-1)

    # 1x1 classifier (bias, no BN), Q12.12 accumulator -> Q8.8 logits
    hw = np.asarray(bl["head"]["qw"], dtype=np.int64)
    hb = np.asarray(bl["head"]["qb"], dtype=np.int64)
    out = np.zeros((n, hw.shape[0]), dtype=np.int64)
    for o in range(hw.shape[0]):
        prod = feat * hw[o].reshape(1, -1)
        pq = _round_shift_even_int(prod, REQUANT_SHIFT)
        out[:, o] = pq.sum(axis=1)
    out = _acc_clamp(out + (hb.reshape(1, -1) << REQUANT_SHIFT))
    logits = np.clip(_round_shift_even_int(out, REQUANT_SHIFT), DATA_MIN, DATA_MAX)
    return logits.astype(np.int64)


def fixed_forward_logits(qmodel: dict, q_input: np.ndarray, batch: int = 128) -> np.ndarray:
    """Bit-exact integer forward pass. q_input: (N, W, 6) int16 -> (N, 5) int64."""
    q_input = np.asarray(q_input, dtype=np.int16)
    out = []
    for i in range(0, len(q_input), batch):
        out.append(_fixed_forward_logits_batch(qmodel, q_input[i:i + batch]))
    if not out:
        return np.zeros((0, len(LABELS)), dtype=np.int64)
    return np.concatenate(out, axis=0)


def fixed_predict(qmodel: dict, q_input: np.ndarray) -> np.ndarray:
    return fixed_forward_logits(qmodel, q_input).argmax(axis=1)


def float_predict(blocks, X_np: np.ndarray) -> np.ndarray:
    return folded_float_forward(blocks, X_np).cpu().numpy().argmax(axis=1)


# ---------------------------------------------------------------------------
# Export bundle and golden vectors
# ---------------------------------------------------------------------------
def qmodel_metadata(qmodel: dict) -> dict:
    """JSON-serializable metadata (no numpy arrays)."""
    out = {k: v for k, v in qmodel.items() if k != "blocks"}
    out["blocks"] = {}
    for name, blk in qmodel["blocks"].items():
        m = {k: v for k, v in blk.items() if k not in ("qw", "qb")}
        m["weight_tensor"] = f"{name}_w"
        m["bias_tensor"] = f"{name}_b"
        m["weight_dtype"] = "int16"
        m["bias_dtype"] = "int16"
        out["blocks"][name] = m
    return out


def save_qmodel_npz(qmodel: dict, npz_path) -> None:
    arrays = {}
    for name, blk in qmodel["blocks"].items():
        arrays[f"{name}_w"] = np.asarray(blk["qw"], dtype=np.int16)
        arrays[f"{name}_b"] = np.asarray(blk["qb"], dtype=np.int16)
    np.savez_compressed(npz_path, **arrays)


def load_qmodel_npz(meta: dict, npz_path) -> dict:
    z = np.load(npz_path)
    w = {k: z[k] for k in z.files}
    qmodel = {k: copy.deepcopy(v) for k, v in meta.items() if k != "blocks"}
    blocks = {}
    for name, bm in meta["blocks"].items():
        blk = {k: v for k, v in bm.items()
               if k not in ("weight_tensor", "bias_tensor", "weight_dtype", "bias_dtype")}
        blk["qw"] = w[f"{name}_w"].astype(np.int16)
        blk["qb"] = w[f"{name}_b"].astype(np.int16)
        blocks[name] = blk
    qmodel["blocks"] = blocks
    return qmodel


def golden_vectors(qmodel: dict, X_np: np.ndarray, y_np: np.ndarray, window_ids,
                   n_per_class: int = 10, seed: int = 0) -> dict:
    """Stratified fixed-size golden set with exact fixed-point inputs/outputs."""
    rng = np.random.default_rng(seed)
    y_np = np.asarray(y_np)
    chosen = []
    for cls in sorted(set(y_np.tolist())):
        cls_idx = np.flatnonzero(y_np == cls)
        if len(cls_idx) == 0:
            continue
        k = min(n_per_class, len(cls_idx))
        chosen.extend(np.sort(rng.choice(cls_idx, size=k, replace=False)).tolist())
    chosen = np.asarray(sorted(chosen), dtype=np.int64)
    q_in = quantize_input(X_np[chosen], qmodel.get("input_f", INPUT_F))
    logits = fixed_forward_logits(qmodel, q_in)
    pred = logits.argmax(axis=1).astype(np.int8)
    return {
        "indices": chosen,
        "window_id": np.asarray(window_ids)[chosen].astype(str),
        "y": y_np[chosen].astype(np.int64),
        "input_q": q_in,
        "logits": logits.astype(np.int64),
        "pred": pred,
    }
