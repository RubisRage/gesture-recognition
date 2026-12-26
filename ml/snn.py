#!/usr/bin/env python3
"""Three-layer fully connected LIF spiking network and fixed-point reference (1.6-1.7).

The design follows the course notes (Lecture 8: FC + LIF layers, membrane
update, reset and surrogate-gradient BPTT) and the teacher's SNN_guest_lecture
example (fc1/lif1 -> fc2/lif2 -> fc3/lif3).  The network keeps the compact
baseline used by the frozen Phase 1 results:

  encoder:  signed delta-threshold events over integer block sums
            (12 binary channels/time step: 6 positive + 6 negative axes)
  hidden 1: fc1 12 -> 64 + LIF (beta=0.90, threshold=0.30, subtract reset)
  hidden 2: fc2 64 -> 64 + LIF (same neuron parameters)
  readout:  fc3 64 -> 5 + LIF (threshold=1.0, subtract reset); logits are the
            integer output spike counts summed over the T time steps.

The LIF recurrence is the one in the lecture notes:
    v <- beta * v + I
    s = H(v - threshold)
    v <- v - s * threshold
with a snnTorch surrogate gradient only for training (atan, alpha=2.0).
For the temporal gesture window the delta encoder produces T=50 time steps
(block=3, theta=0.05) and the spike-count output is the lecture's T>=2 readout
alternative (the teacher's T=1 example uses a membrane readout instead).

Inference uses the Lecture 8 / teacher SNN_guest_lecture quantization:
  * weights and biases: int16 = round(128 * value), scale 128 (resolution
    1/128, represented range [-256, 255.9921875]); no per-layer calibration
  * accumulators: int32 (exact sum of active int16 weights + int16 bias)
  * LIF update: u = ((mem * beta_q) >> 7) + input_current, arithmetic
    right shift by 7 (floor for signed), threshold comparison u >= thr_q,
    immediate subtract reset mem = u - spike * thr_q
  * beta_q = round(beta * 128) = 115 for beta=0.90, beta_out_q = 128 for
    beta_out=1.0; hidden threshold_q = round(0.30*128)=38, readout 128
  * input encoder features: int16 = round(x * 128), scale 128 (INPUT_F=7);
    the custom signed delta-threshold encoder remains project-specific and
    is reported explicitly in docs/05-snn.md.
The reference is bit-exact with integer arithmetic; no floating point is
required by the fixed-point datapath.
"""
from __future__ import annotations

import numpy as np
import torch
import torch.nn as nn
from snntorch import surrogate

import data as D

LABELS = list(D.LABELS)
INPUT_F = 7                     # input feature scale 128 = 2^7 (Lecture 8)
INPUT_SCALE = 1 << INPUT_F      # 128
ACT_BITS = 32                   # int32 accumulator / membrane
WEIGHT_BITS = 16                # int16 weights and biases
WEIGHT_SCALE = 128              # round(128 * w), same as teacher/lecture
WEIGHT_MIN = -(1 << (WEIGHT_BITS - 1))
WEIGHT_MAX = (1 << (WEIGHT_BITS - 1)) - 1
SHIFT = 7                       # >> 7 rescales weight/beta/input products
BETA_FRAC = 7
BETA_QMAX = 1 << BETA_FRAC      # 128
DEFAULT_BLOCK = 3
DEFAULT_THETA = 0.05
CONFIG_NAME = "snn_64"
CONFIGS = {
    CONFIG_NAME: {
        "hidden": [64, 64], "beta": 0.90, "beta_out": 1.0,
        "threshold": 0.30, "reset": "subtract",
        "readout": "spike_count", "readout_threshold": 1.0,
    },
}


# ---------------------------------------------------------------------------
# Fixed-point signed delta-threshold spike encoder
# ---------------------------------------------------------------------------
def encode_spikes_fixed(X_np: np.ndarray, block: int = DEFAULT_BLOCK,
                        theta: float = DEFAULT_THETA,
                        input_f: int = INPUT_F) -> np.ndarray:
    """Encode normalized windows -> binary spikes (N, T, 12) uint8.

    Uses the int16 Q(input_f) quantized window and integer block sums:
        S_k = sum of b samples; d_k = S_k - S_{k-1} (d_0 = S_0)
        positive spike if d_k > theta_i, negative spike if d_k < -theta_i
    Channels 0..5 are positive events, 6..11 negative events per axis.
    """
    if D.WINDOW % block != 0:
        raise ValueError(f"block {block} must divide WINDOW={D.WINDOW}")
    import cnn as C
    q = C.quantize_input(X_np, input_f).astype(np.int64)
    n, w, c = q.shape
    t = w // block
    S = q[:, :t * block].reshape(n, t, block, c).sum(axis=2)
    d = np.empty_like(S)
    d[:, 0] = S[:, 0]
    d[:, 1:] = S[:, 1:] - S[:, :-1]
    theta_i = int(round(theta * (2 ** input_f) * block))
    pos = (d > theta_i).astype(np.uint8)
    neg = (d < -theta_i).astype(np.uint8)
    return np.concatenate([pos, neg], axis=-1)


def encoding_cost(n_windows: int, block: int) -> dict:
    t = D.WINDOW // block
    return {
        "block": int(block), "time_steps": int(t),
        "samples_per_window": D.WINDOW,
        "input_spike_channels": 2 * D.N_CH,
        "encoder_ops_per_window": int(6 * D.WINDOW + 12 * t),
    }


def spike_stats(spikes: np.ndarray) -> dict:
    """Activity statistics of a batch of binary spikes (N, T, 12)."""
    s = np.asarray(spikes).astype(np.float64)
    n, t, c = s.shape
    per_window = s.sum(axis=(1, 2))
    return {
        "n_windows": int(n), "time_steps": int(t), "input_channels": int(c),
        "input_spikes_total": int(s.sum()),
        "input_spike_rate": float(s.mean()),
        "input_sparse_fraction": float(1.0 - s.mean()),
        "mean_spikes_per_window": float(per_window.mean()),
        "std_spikes_per_window": float(per_window.std()),
        "pos_fraction_of_spikes": float(s[..., :6].sum() / max(s.sum(), 1.0)),
        "per_axis_positive_mean": s[..., :6].mean(axis=(0, 1)).tolist(),
        "per_axis_negative_mean": s[..., 6:].mean(axis=(0, 1)).tolist(),
    }


# ---------------------------------------------------------------------------
# Float SNN model: fc1/lif1 -> fc2/lif2 -> fc3/lif3
# ---------------------------------------------------------------------------
class SNN(nn.Module):
    def __init__(self, config: dict):
        super().__init__()
        hidden = list(config["hidden"])
        assert len(hidden) == 2
        self.config = {k: (list(v) if isinstance(v, list) else v) for k, v in config.items()}
        self.fc1 = nn.Linear(2 * D.N_CH, hidden[0])
        self.fc2 = nn.Linear(hidden[0], hidden[1])
        self.fc3 = nn.Linear(hidden[1], len(LABELS))
        self.beta = float(config["beta"])
        self.beta_out = float(config["beta_out"])
        self.threshold = float(config["threshold"])
        self.readout_threshold = float(config["readout_threshold"])
        # Surrogate gradient for the Heaviside threshold during BPTT only.
        self.spike_fn = surrogate.atan(alpha=2.0)

    @staticmethod
    def _lif_scan(currents: torch.Tensor, beta: float, threshold: float,
                  spike_fn):
        """Hidden LIF layer scan: leak, threshold, subtract reset."""
        bsz, t, h = currents.shape
        v = torch.zeros(bsz, h, dtype=currents.dtype, device=currents.device)
        outs = []
        for k in range(t):
            v = beta * v + currents[:, k]
            s = spike_fn(v - threshold)
            v = v - s * threshold
            outs.append(s)
        return torch.stack(outs, dim=1)

    def forward(self, spikes: torch.Tensor, return_activity: bool = False):
        # spikes: (B, T, 12) binary
        s1 = self._lif_scan(self.fc1(spikes), self.beta, self.threshold,
                            self.spike_fn)
        s2 = self._lif_scan(self.fc2(s1), self.beta, self.threshold,
                            self.spike_fn)
        cur3 = self.fc3(s2)
        bsz, t, n_out = cur3.shape
        o = torch.zeros(bsz, n_out, dtype=cur3.dtype, device=cur3.device)
        count = torch.zeros_like(o)
        for k in range(t):
            o = self.beta_out * o + cur3[:, k]
            s_out = self.spike_fn(o - self.readout_threshold)
            o = o - s_out * self.readout_threshold
            count = count + s_out
        if return_activity:
            return count, {
                "input_spikes": spikes.detach().float(),
                "hidden1_spikes": s1.detach().float(),
                "hidden2_spikes": s2.detach().float(),
                "output_spike_counts": count.detach().float(),
            }
        return count


def build_model(config_name: str = CONFIG_NAME, config: dict | None = None) -> SNN:
    if config is None:
        config = CONFIGS[config_name]
    return SNN(config)


def complexity(config: dict) -> dict:
    h1, h2 = config["hidden"]
    params = (2 * D.N_CH * h1 + h1) + (h1 * h2 + h2) + (h2 * len(LABELS) + len(LABELS))
    return {
        "hidden_layers": [int(h1), int(h2)],
        "params_deploy": int(params),
        "dense_synapses": int(2 * D.N_CH * h1 + h1 * h2 + h2 * len(LABELS)),
        "neuron_updates_per_step": int(h1 + h2 + len(LABELS)),
        "beta": float(config["beta"]), "beta_out": float(config["beta_out"]),
        "threshold": float(config["threshold"]),
        "reset": "subtract", "readout": "spike_count",
        "readout_threshold": float(config["readout_threshold"]),
    }


# ---------------------------------------------------------------------------
# Fixed-point quantization and bit-exact integer forward
# ---------------------------------------------------------------------------
def calibrate_quant(model: SNN, config: dict) -> dict:
    """Lecture-8 quantization: int16 weights/biases at scale 128, int32 accumulators."""
    layers = []
    n_sat_w = n_sat_b = 0
    max_w = max_b = 0.0
    for fc in (model.fc1, model.fc2, model.fc3):
        w = fc.weight.detach().cpu().numpy().astype(np.float64)
        b = fc.bias.detach().cpu().numpy().astype(np.float64)
        qw_f = np.rint(w * WEIGHT_SCALE)
        qb_f = np.rint(b * WEIGHT_SCALE)
        n_sat_w += int(np.sum((qw_f < WEIGHT_MIN) | (qw_f > WEIGHT_MAX)))
        n_sat_b += int(np.sum((qb_f < WEIGHT_MIN) | (qb_f > WEIGHT_MAX)))
        max_w = max(max_w, float(np.max(np.abs(w))) if w.size else 0.0)
        max_b = max(max_b, float(np.max(np.abs(b))) if b.size else 0.0)
        qw = np.clip(qw_f, WEIGHT_MIN, WEIGHT_MAX).astype(np.int16)
        qb = np.clip(qb_f, WEIGHT_MIN, WEIGHT_MAX).astype(np.int16)
        layers.append({"qw": qw, "qb": qb, "quant_scale": WEIGHT_SCALE,
                       "w_shape": list(qw.shape), "b_shape": list(qb.shape)})
    beta_q = int(round(float(config["beta"]) * BETA_QMAX))
    beta_out_q = int(round(float(config["beta_out"]) * BETA_QMAX))
    threshold = float(config["threshold"])
    # Both hidden layers use the same threshold; keep a per-layer list.
    thr_q = [int(round(threshold * WEIGHT_SCALE)) for _ in range(2)]
    readout_threshold = float(config["readout_threshold"])
    readout_thr_q = int(round(readout_threshold * WEIGHT_SCALE))
    return {
        "kind": "snn_fixed_class_scale128",
        "input_f": INPUT_F,
        "input_scale": INPUT_SCALE,
        "input_bits": 16,
        "weight_bits": WEIGHT_BITS,
        "bias_bits": WEIGHT_BITS,
        "weight_scale": WEIGHT_SCALE,
        "act_bits": ACT_BITS,
        "shift": SHIFT,
        "beta_q": beta_q,
        "beta_out_q": beta_out_q,
        "beta_frac": BETA_FRAC,
        "threshold": threshold,
        "threshold_q": thr_q,
        "reset": "subtract",
        "reset_timing": "immediate",
        "comparison": ">=",
        "readout": "spike_count",
        "readout_threshold": readout_threshold,
        "readout_threshold_q": readout_thr_q,
        "layers": layers,
        "quantization": {
            "scheme": "lecture8_scale128_int16_weights_int32_accum_shift7",
            "per_layer_scaling": False,
            "n_saturated_weights": int(n_sat_w),
            "n_saturated_biases": int(n_sat_b),
            "max_abs_weight": max_w,
            "max_abs_bias": max_b,
        },
        "config": config,
    }


def quantize_model(model: SNN, config: dict) -> dict:
    return calibrate_quant(model, config)


def _rshift_floor_torch(x: torch.Tensor, shift: int) -> torch.Tensor:
    """Arithmetic right shift for signed integers (floor division by 2^shift)."""
    if shift == 0:
        return x
    return torch.div(x, int(1 << shift), rounding_mode="floor")


def fixed_forward_logits(qmodel: dict, spikes: np.ndarray,
                         return_activity: bool = False):
    """Bit-exact integer SNN forward pass (scale 128, int16 weights, >>7 LIF).

    spikes: (N, T, 12) binary (uint8/bool/int) -> logits (N, 5) int64.
    """
    s = torch.from_numpy(np.asarray(spikes, dtype=np.int64))
    n, t, _ = s.shape
    layers = qmodel["layers"]
    beta_q = int(qmodel["beta_q"])
    shift = int(qmodel.get("shift", SHIFT))
    thr_q = qmodel["threshold_q"]
    activity = {}
    for li in range(2):
        L = layers[li]
        w = torch.from_numpy(np.asarray(L["qw"], dtype=np.int16).astype(np.int64))
        b = torch.from_numpy(np.asarray(L["qb"], dtype=np.int16).astype(np.int64))
        # binary spike x int16 weight: (128 * w) >> 7 == w; bias is scale 128.
        # Integer matmul in float64 is exact here (values far below 2^53) and
        # stays within the int32 accumulator range.
        cur_f = s.to(torch.float64) @ w.to(torch.float64).T + b.to(torch.float64).view(1, 1, -1)
        cur = cur_f.round().to(torch.int64)
        cur = torch.clamp(cur, -(1 << (ACT_BITS - 1)), (1 << (ACT_BITS - 1)) - 1)
        h = w.shape[0]
        v = torch.zeros(n, h, dtype=torch.int64)
        out = []
        for k in range(t):
            v = _rshift_floor_torch(beta_q * v, shift) + cur[:, k]
            spk = (v >= int(thr_q[li])).to(torch.int64)
            v = v - spk * int(thr_q[li])
            out.append(spk)
        s = torch.stack(out, dim=1)
        if return_activity:
            activity[f"hidden{li + 1}_spikes"] = s.cpu().numpy()
            activity[f"hidden{li + 1}_firing_rate"] = float(s.float().mean())
            activity[f"hidden{li + 1}_sparse_fraction"] = float(1.0 - s.float().mean())
            activity[f"hidden{li + 1}_total_spikes"] = int(s.sum())
    L = layers[2]
    w = torch.from_numpy(np.asarray(L["qw"], dtype=np.int16).astype(np.int64))
    b = torch.from_numpy(np.asarray(L["qb"], dtype=np.int16).astype(np.int64))
    cur_f = s.to(torch.float64) @ w.to(torch.float64).T + b.to(torch.float64).view(1, 1, -1)
    cur = cur_f.round().to(torch.int64)
    cur = torch.clamp(cur, -(1 << (ACT_BITS - 1)), (1 << (ACT_BITS - 1)) - 1)
    beta_out_q = int(qmodel["beta_out_q"])
    o = torch.zeros(n, len(LABELS), dtype=torch.int64)
    count = torch.zeros_like(o)
    thr_out = int(qmodel.get("readout_threshold_q",
                             int(round(qmodel.get("readout_threshold", 1.0) * WEIGHT_SCALE))))
    for k in range(t):
        o = _rshift_floor_torch(beta_out_q * o, shift) + cur[:, k]
        spk = (o >= thr_out).to(torch.int64)
        o = o - spk * thr_out
        count = count + spk
    o = count
    if return_activity:
        return o.cpu().numpy(), activity
    return o.cpu().numpy()


def fixed_activity_summary(qmodel: dict, spikes: np.ndarray) -> dict:
    logits, act = fixed_forward_logits(qmodel, spikes, return_activity=True)
    stats = spike_stats(spikes)
    h1 = act["hidden1_total_spikes"]
    h2 = act["hidden2_total_spikes"]
    h = qmodel["config"]["hidden"]
    n = spikes.shape[0]
    # synaptic events: each spike drives fan-out synapses
    events = int(act["hidden1_spikes"].sum()) * h[1] + int(act["hidden2_spikes"].sum()) * len(LABELS)
    events += int(np.asarray(spikes).sum()) * h[0]
    stats.update({
        "hidden1_firing_rate": float(act["hidden1_spikes"].mean()),
        "hidden2_firing_rate": float(act["hidden2_spikes"].mean()),
        "hidden1_sparse_fraction": act["hidden1_sparse_fraction"],
        "hidden2_sparse_fraction": act["hidden2_sparse_fraction"],
        "hidden1_total_spikes": int(h1),
        "hidden2_total_spikes": int(h2),
        "synaptic_events_total": int(events),
        "synaptic_events_per_window": float(events / max(n, 1)),
        "dense_synapses": int(complexity(qmodel["config"])["dense_synapses"]),
        "time_steps": int(spikes.shape[1]),
        "neuron_updates_per_window": int(spikes.shape[1] * complexity(qmodel["config"])["neuron_updates_per_step"]),
    })
    return stats


# ---------------------------------------------------------------------------
# Export / load
# ---------------------------------------------------------------------------
def qmodel_metadata(qmodel: dict) -> dict:
    out = {k: v for k, v in qmodel.items() if k not in ("layers",)}
    out["layers"] = []
    for i, layer in enumerate(qmodel["layers"]):
        m = {k: v for k, v in layer.items() if k not in ("qw", "qb")}
        m["weight_tensor"] = f"l{i + 1}_w"
        m["bias_tensor"] = f"l{i + 1}_b"
        m["weight_dtype"] = "int16"
        m["bias_dtype"] = "int16"
        out["layers"].append(m)
    return out


def save_qmodel_npz(qmodel: dict, npz_path) -> None:
    arrays = {}
    for i, layer in enumerate(qmodel["layers"]):
        arrays[f"l{i + 1}_w"] = np.asarray(layer["qw"], dtype=np.int16)
        arrays[f"l{i + 1}_b"] = np.asarray(layer["qb"], dtype=np.int16)
    np.savez_compressed(npz_path, **arrays)


def load_qmodel_npz(meta: dict, npz_path) -> dict:
    z = np.load(npz_path)
    w = {k: z[k] for k in z.files}
    qmodel = {k: v for k, v in meta.items() if k != "layers"}
    layers = []
    for i, lm in enumerate(meta["layers"]):
        layer = {k: v for k, v in lm.items()
                 if k not in ("weight_tensor", "bias_tensor", "weight_dtype", "bias_dtype")}
        layer["qw"] = w[f"l{i + 1}_w"].astype(np.int16)
        layer["qb"] = w[f"l{i + 1}_b"].astype(np.int16)
        layers.append(layer)
    qmodel["layers"] = layers
    return qmodel


def golden_vectors(qmodel: dict, X_np: np.ndarray, y_np: np.ndarray, window_ids,
                   block: int, theta: float, n_per_class: int = 10, seed: int = 0) -> dict:
    rng = np.random.default_rng(seed)
    y_np = np.asarray(y_np)
    chosen = []
    for cls in sorted(set(y_np.tolist())):
        idx = np.flatnonzero(y_np == cls)
        if len(idx) == 0:
            continue
        k = min(n_per_class, len(idx))
        chosen.extend(np.sort(rng.choice(idx, size=k, replace=False)).tolist())
    chosen = np.asarray(sorted(chosen), dtype=np.int64)
    import cnn as C
    q_in = C.quantize_input(X_np[chosen], qmodel.get("input_f", INPUT_F))
    spikes = encode_spikes_fixed(X_np[chosen], block=block, theta=theta,
                                 input_f=qmodel.get("input_f", INPUT_F))
    logits = fixed_forward_logits(qmodel, spikes)
    pred = logits.argmax(axis=1).astype(np.int8)
    return {
        "indices": chosen,
        "window_id": np.asarray(window_ids)[chosen].astype(str),
        "y": y_np[chosen].astype(np.int64),
        "input_q": q_in,
        "spikes": spikes.astype(np.uint8),
        "logits": logits.astype(np.int64),
        "pred": pred,
    }
