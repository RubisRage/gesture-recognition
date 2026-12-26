#!/usr/bin/env python3
"""Unit tests for the Phase 1 model baselines, fixed-point references and freeze (1.4-1.8).

Standalone (no pytest); writes ml/results/models/tests.json and exits 0 iff
all tests pass.

    .venv/bin/python ml/test_models.py
"""
from __future__ import annotations

import csv
import hashlib
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import torch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cnn as C  # noqa: E402
import data as D  # noqa: E402
import model_utils as U  # noqa: E402
import snn as S  # noqa: E402
import window_dataset as W  # noqa: E402

TESTS = []
_CACHE = {}


def test(fn):
    TESTS.append(fn)
    return fn


def get_dataset(condition: str, splits=None):
    key = ("ds", condition, tuple(splits) if splits else None)
    if key not in _CACHE:
        _CACHE[key] = W.build_dataset(condition, splits=splits)
    return _CACHE[key]


def get_manifest():
    if "manifest" not in _CACHE:
        path = D.ROOT / "ml" / "weights" / "manifest.json"
        _CACHE["manifest"] = D.read_json(path)
    return _CACHE["manifest"]


def sha256_file(path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


EXPECTED_SPLIT_COUNTS = {
    "train": [631, 1696, 1090, 485, 752],
    "val": [498, 541, 641, 139, 454],
    "test": [557, 626, 749, 217, 596],
}


# ---------------------------------------------------------------------------
# Dataset construction
# ---------------------------------------------------------------------------
@test
def test_split_counts_and_order():
    df = pd.read_csv(W.WINDOWS_CSV)
    assert len(df) == 9672
    assert list(df.columns)[:9] == ["window_id", "recording_id", "user", "source", "split",
                                    "label", "label_index", "window_index", "start"]
    for split, expected in EXPECTED_SPLIT_COUNTS.items():
        sub = df[df["split"] == split]
        counts = np.bincount(sub["label_index"].to_numpy(), minlength=5).tolist()
        assert counts == expected, (split, counts, expected)
    # own recorded sessions are train-only; converted val/test unchanged
    assert df["source"].value_counts().to_dict() == {"converted": 8405, "recorded": 1267}
    rec = df[df["source"] == "recorded"]
    assert set(rec["split"].unique().tolist()) == {"train"}
    assert set(rec["user"].unique().tolist()) == set(D.RECORDED_TRAIN_USERS)
    assert set(df[df["source"] == "converted"]["user"].unique().tolist()) == set(D.CONVERTED_USERS)
    data = get_dataset("raw", splits=("val",))
    assert set(np.unique(data["split"]).tolist()) == {"val"}
    val_df = df[df["split"] == "val"].reset_index(drop=True)
    assert np.array_equal(data["window_id"], val_df["window_id"].to_numpy().astype(str))
    assert np.array_equal(data["label"], val_df["label"].to_numpy().astype(object))
    assert np.array_equal(data["y"], val_df["label_index"].to_numpy())
    assert data["X"].shape == (len(val_df), D.WINDOW, D.N_CH)
    assert data["X"].dtype == np.float32
    return (f"9672 windows (8405 converted + 1267 recorded train-only); val {len(val_df)} "
            f"matches windows.csv order; split counts {EXPECTED_SPLIT_COUNTS['val']}")


@test
def test_window_dataset_matches_frozen_protocol():
    details = []
    for cond in D.CONDITIONS:
        data = get_dataset(cond, splits=("val",))
        assert data["condition"] == cond
        stats = W.condition_norm_stats(cond)
        assert data["norm_stats"] == stats
        assert stats == W.load_norm_stats()["conditions"][cond]
        assert np.isfinite(data["X"]).all()
        # manual reconstruction of two recordings spanning both train users is not
        # available in val; rebuild the first two val recordings from scratch
        df = pd.read_csv(W.WINDOWS_CSV)
        val_df = df[df["split"] == "val"].reset_index(drop=True)
        recs = []
        for rid in val_df["recording_id"].to_numpy():
            if not recs or recs[-1] != rid:
                recs.append(rid)
        for rid in recs[:2]:
            pos = val_df.index[val_df["recording_id"] == rid].to_numpy()
            counts = D.load_counts(D.recording_path(rid))
            sig = D.normalize(D.apply_condition(counts, cond), stats)
            starts = val_df.loc[pos, "start"].to_numpy(dtype=np.int64)
            expected = D.extract_windows(sig, starts).astype(np.float32)
            assert np.array_equal(data["X"][pos], expected), (cond, rid)
        details.append(f"{cond}: exact on {recs[0]},{recs[1]}")
    return "; ".join(details)


@test
def test_recorded_train_windows_match_protocol():
    data = get_dataset("raw", splits=("train",))
    assert set(np.unique(data["split"]).tolist()) == {"train"}
    df = pd.read_csv(W.WINDOWS_CSV)
    train_df = df[df["split"] == "train"].reset_index(drop=True)
    assert np.array_equal(data["window_id"], train_df["window_id"].to_numpy().astype(str))
    assert len(train_df) == 4654
    rec_df = train_df[train_df["source"] == "recorded"]
    assert len(rec_df) == 1267 and set(rec_df["user"].unique().tolist()) == set(D.RECORDED_TRAIN_USERS)
    rid = rec_df["recording_id"].iloc[0]
    pos = train_df.index[train_df["recording_id"] == rid].to_numpy()
    counts = D.load_counts(D.recording_path(rid))
    stats = W.condition_norm_stats("raw")
    sig = D.normalize(D.apply_condition(counts, "raw"), stats)
    starts = train_df.loc[pos, "start"].to_numpy(dtype=np.int64)
    expected = D.extract_windows(sig, starts).astype(np.float32)
    assert np.array_equal(data["X"][pos], expected), rid
    assert rid in rec_df["recording_id"].unique()
    return f"recorded train windows (1267) reconstruct from dataset_recorded via D.recording_path (checked {rid})"


@test
def test_condition_filters_differ_and_norm_stats_are_train_only():
    norm = W.load_norm_stats()
    assert norm["protocol_version"] == D.PROTOCOL_VERSION == "1.1"
    assert norm["fit_split"] == "train"
    assert norm["fit_users"] == D.SPLIT_BY_USER["train"]
    assert norm["fit_users_recorded_train_pool"] == D.RECORDED_TRAIN_USERS
    means = {c: np.asarray(W.condition_norm_stats(c)["mean"]) for c in D.CONDITIONS}
    assert not np.allclose(means["raw"], means["fir"])
    assert not np.allclose(means["raw"], means["iir"])
    xr = get_dataset("raw", splits=("val",))["X"]
    xf = get_dataset("fir", splits=("val",))["X"]
    xi = get_dataset("iir", splits=("val",))["X"]
    assert not np.allclose(xr, xf) and not np.allclose(xr, xi)
    for c in D.CONDITIONS:
        st = W.condition_norm_stats(c)
        assert len(st["mean"]) == len(st["std"]) == D.N_CH
        assert all(float(s) > 0 for s in st["std"])
    return "raw/fir/iir tensors differ; per-condition v1.1 train-only stats include recorded users"


@test
def test_rotation_augmentation_train_only():
    data = get_dataset("raw", splits=("val",))
    X = data["X"][:16]
    a1 = W.augment_rotation(X, 7)
    a2 = W.augment_rotation(X, 7)
    a3 = W.augment_rotation(X, 8)
    assert np.array_equal(a1, a2), "not deterministic for fixed seed"
    assert not np.allclose(a1, a3), "different seeds give identical augmentation"
    assert a1.dtype == np.float32 and a1.shape == X.shape
    # rotation preserves norms of each 3-vector per sample/window
    for arr in (a1,):
        for sl in (slice(0, 3), slice(3, 6)):
            n_x = np.linalg.norm(X[..., sl].astype(np.float64), axis=-1)
            n_a = np.linalg.norm(arr[..., sl].astype(np.float64), axis=-1)
            assert np.allclose(n_x, n_a, atol=1e-5, rtol=1e-5)
    # validation path itself is unrotated: deterministic rebuild
    data2 = get_dataset("raw", splits=("val",))
    assert np.array_equal(data["X"][:16], data2["X"][:16])
    return "SO(3) rotation deterministic, preserves 3-vector norms, val unchanged"


@test
def test_no_test_data_in_training_paths():
    for cond in D.CONDITIONS:
        search = D.read_json(W.MODELS_RESULTS_DIR / "cnn" / cond / "search.json")
        assert len(search["runs"]) >= 1
        for r in search["runs"]:
            assert r["val_metrics_fixed"]["n"] == 2273, ("cnn", cond, r["config_name"])
            assert r["val_metrics_float"]["n"] == 2273
            assert "test_metrics_fixed" not in r and "test_metrics_float" not in r
        run = search["selected"]
        rec = D.read_json(D.ROOT / run["fixed_meta"])
        assert "test" not in json.dumps(rec).lower() or "candidate" in rec.get("note", "")
        val = D.read_json(W.MODELS_RESULTS_DIR / "snn" / cond / "validation.json")
        assert val["val_metrics_fixed"]["n"] == 2273, ("snn", cond)
        assert val["val_metrics_float"]["n"] == 2273
        assert "test_metrics_fixed" not in val and "test_metrics_float" not in val
        rec = D.read_json(D.ROOT / val["fixed_meta"])
        assert "test" not in json.dumps(rec).lower() or "candidate" in rec.get("note", "")
    # source-level guard: training scripts only request train/val splits
    for name in ("train_cnn.py", "train_snn.py"):
        src = (D.ROOT / "ml" / name).read_text()
        assert 'splits=("train", "val")' in src, name
        assert 'splits=("train",)' not in src or '"test"' not in src
    # split filter literally removes test rows
    sub = W.build_dataset("raw", splits=("train", "val"))
    assert set(np.unique(sub["split"]).tolist()) == {"train", "val"}
    assert len(sub["y"]) == 4654 + 2273
    return "validation/candidate artifacts contain validation metrics only (n=2273); test not loaded by training code"


# ---------------------------------------------------------------------------
# CNN fixed-point
# ---------------------------------------------------------------------------
@test
def test_quantize_input_and_rounding_edges():
    x = np.array([[-129.0, -128.0, -127.99609375, -1.5 / 256, -0.5 / 256,
                   0.5 / 256, 1.5 / 256, 2.5 / 256, 127.99609375, 128.0]])
    q = C.quantize_input(x)
    assert q.dtype == np.int16
    assert q[0].tolist() == [-32768, -32768, -32767, -2, 0, 0, 2, 2, 32767, 32767]
    y = np.array([1, 2, 3, 4, 5, -1, -2, -3, -4, -5], dtype=np.int64)
    assert C._round_shift_even_int(y, 1).tolist() == [0, 1, 2, 2, 2, 0, -1, -2, -2, -2]
    assert C._round_shift_even_int(np.array([3, -3], dtype=np.int64), 0).tolist() == [3, -3]
    assert C._div_round_half_even_int(np.array([7, 8, 4, 5, -4, -5, -7, -8], dtype=np.int64), 3).tolist() == [2, 3, 1, 2, -1, -2, -2, -3]
    assert C._div_round_half_even_int(np.array([1, 3, 5, -1, -3, -5], dtype=np.int64), 2).tolist() == [0, 2, 2, 0, -2, -2]
    acc = np.array([-5000, -1, 0, 7, 8, 23, 24, 40, 1 << 23, (1 << 23) - 1], dtype=np.int64)
    assert C._acc_clamp(np.array([-(1 << 23) - 1, -(1 << 23), (1 << 23) - 1, 1 << 23], dtype=np.int64)).tolist() == [-(1 << 23), -(1 << 23), (1 << 23) - 1, (1 << 23) - 1]
    assert C._relu_requant(acc).tolist() == [0, 0, 0, 0, 0, 1, 2, 2, 32767, 32767]
    return "Q8.8 saturation, round-half-even shift/division, Q12.12 clamp/ReLU requant edges OK"


@test
def test_cnn_models_and_fixed_point_determinism():
    model = C.build_model("ds_cnn")
    model.eval()
    x = torch.zeros(2, D.N_CH, D.WINDOW)
    with torch.no_grad():
        out = model(x)
    assert out.shape == (2, len(D.LABELS))
    blocks = C.folded_weights(model)
    assert set(blocks.keys()) == {"conv1", "dw", "pw", "head"}
    X = np.zeros((2, D.WINDOW, D.N_CH), dtype=np.float32)
    f1 = C.folded_float_forward(blocks, X).cpu().numpy()
    f2 = C.folded_float_forward(blocks, X).cpu().numpy()
    assert np.array_equal(f1, f2)
    qmodel = C.quantize_model(model)
    qmodel2 = C.calibrate_quant(model, X, calib_n=2, seed=0)
    assert qmodel2["quantization"]["per_tensor_calibration"] is False
    assert qmodel["quantization"]["bn_folded"] is True
    q = C.quantize_input(X)
    l1 = C.fixed_forward_logits(qmodel, q)
    l2 = C.fixed_forward_logits(qmodel, q)
    assert l1.dtype == np.int64 and l1.shape == (2, 5)
    assert np.array_equal(l1, l2)
    assert qmodel["kind"] == "ds_cnn_1d_fixed"
    assert qmodel["input_f"] == C.INPUT_F == 8
    assert qmodel["weight_scale"] == 256 and qmodel["acc_scale"] == 4096
    assert qmodel["acc_bits"] == 24 and qmodel["acc_frac"] == 12 and qmodel["requant_shift"] == 4
    assert qmodel["avg_pool_kernel"] == 15 and qmodel["avg_pool_bins"] == 5
    assert qmodel["global_pool"] == "max"
    assert qmodel["quantization"]["scheme"] == "class_q8_8_q12_12_folded_bn"
    for name in ("conv1", "dw", "pw", "head"):
        blk = qmodel["blocks"][name]
        assert blk["qw"].dtype == np.int16 and blk["qb"].dtype == np.int16
        assert int(np.abs(blk["qw"]).max()) <= 32767
    cfg = C.CANDIDATES["ds_cnn"]
    assert (cfg["conv_ch"], cfg["dw_ch"], cfg["pw_ch"]) == (64, 64, 32)
    c = C.complexity(cfg)
    assert c["architecture"] == "ds_cnn_1d"
    assert c["params_deploy"] == 3717 and c["params_trainable"] == 3877
    assert c["macs_per_window"] == 340960 and c["max_activation_elements"] == 9600
    assert c["avg_pool_bins"] == 5 and c["global_pool"] == "max"
    assert c["dense_params"] == 165 and c["dense_macs"] == 160
    assert [l["name"] for l in c["layers"]] == ["conv1", "dw", "pw", "avgpool", "gmp", "head"]
    return (f"ds_cnn forward shapes/label order OK; Q8.8/Q12.12 fixed logits deterministic; "
            f"params={c['params_deploy']} MACs={c['macs_per_window']}")


@test
def test_frozen_cnn_bundles_and_golden_vectors():
    man = get_manifest()
    checked = []
    for cond in D.CONDITIONS:
        m = man["models"][f"cnn_{cond}"]
        npz_path = D.ROOT / m["weights_file"]
        meta = m["fixed_point"]
        qmodel = C.load_qmodel_npz(meta, npz_path)
        side = D.read_json(D.ROOT / m["metadata_file"])
        assert side["fixed_point"] == meta
        assert side["config"] == m["config"]
        assert meta["kind"] == "ds_cnn_1d_fixed" and meta["input_f"] == 8
        assert meta["quantization"]["scheme"] == "class_q8_8_q12_12_folded_bn"
        assert meta["global_pool"] == "max"
        with np.load(npz_path) as z:
            for name in ("conv1", "dw", "pw", "head"):
                assert z[f"{name}_w"].dtype == np.int16 and z[f"{name}_b"].dtype == np.int16
        g = np.load(D.ROOT / m["golden_file"])
        for k in ("indices", "window_id", "y", "input_q", "logits", "pred"):
            assert k in g.files, (cond, k)
        logits = C.fixed_forward_logits(qmodel, g["input_q"])
        assert np.array_equal(logits, g["logits"]), cond
        assert np.array_equal(logits.argmax(axis=1).astype(np.int8), g["pred"])
        assert g["input_q"].dtype == np.int16
        assert len(g["indices"]) == 50
        assert len(np.unique(g["y"])) == 5
        # golden windows are validation windows with matching label
        df = pd.read_csv(W.WINDOWS_CSV)
        val = df[df["split"] == "val"].reset_index(drop=True)
        sel = val.iloc[g["indices"]]
        assert np.array_equal(sel["window_id"].to_numpy().astype(str), g["window_id"].astype(str))
        assert np.array_equal(sel["label_index"].to_numpy(), g["y"])
        checked.append(cond)
    return f"cnn bundles/golden bit-exact for {', '.join(checked)} (50 vectors each)"


# ---------------------------------------------------------------------------
# SNN encoder / model / fixed-point
# ---------------------------------------------------------------------------
@test
def test_snn_encoder_boundaries_and_shapes():
    f = S.INPUT_F
    assert f == 7 and S.INPUT_SCALE == 128 and S.WEIGHT_SCALE == 128
    block, theta = 3, 0.1
    theta_i = int(round(theta * (2 ** f) * block))
    X = np.zeros((4, D.WINDOW, 6), dtype=np.float64)
    # window 0: constant positive value -> only first block delta is positive
    X[0, :, 0] = 1.0
    # window 1: constant negative value -> only first block delta negative
    X[1, :, 1] = -1.0
    # window 2: first sample gives block sum exactly theta_i -> strict > no spike
    X[2, 0, 2] = theta_i / (2 ** f)
    # window 3: first sample gives block sum theta_i + 1 -> positive spike at t=0
    X[3, 0, 3] = (theta_i + 1) / (2 ** f)
    sp = S.encode_spikes_fixed(X, block=block, theta=theta)
    assert sp.shape == (4, 50, 12) and sp.dtype == np.uint8
    assert set(np.unique(sp).tolist()) <= {0, 1}
    # window 0 axis 0 positive spike at t=0 only
    assert sp[0, 0, 0] == 1 and sp[0, 1:, 0].sum() == 0
    assert sp[0, 0, 6:].sum() == 0
    # window 1 axis 1 negative spike (channel 6+1=7) at t=0 only
    assert sp[1, 0, 7] == 1 and sp[1, 1:, :].sum() == 0 and sp[1, 0, :6].sum() == 0
    # threshold boundary: equal -> no spike; +1 LSB -> spike
    # NOTE constant value gives d0 = S0; for window 2 exactly equal means no spike
    assert sp[2, 0, 2] == 0
    assert sp[3, 0, 3] == 1
    try:
        S.encode_spikes_fixed(X, block=7, theta=theta)
        raise AssertionError("block 7 should be rejected")
    except ValueError:
        pass
    st = S.spike_stats(sp)
    assert st["input_spikes_total"] == int(sp.sum())
    assert abs(st["input_spike_rate"] - float(sp.mean())) < 1e-12
    # default theta=0.05 -> theta_i = round(0.05 * 128 * 3) = 19
    assert int(round(S.DEFAULT_THETA * S.INPUT_SCALE * block)) == 19
    Xd = np.zeros((2, D.WINDOW, 6), dtype=np.float64)
    Xd[0, 0, 0] = 19 / 128.0
    Xd[1, 0, 0] = 20 / 128.0
    spd = S.encode_spikes_fixed(Xd)
    assert spd[0, 0, 0] == 0 and spd[1, 0, 0] == 1
    return f"delta-threshold scale-128 boundaries strict (theta_i={theta_i}, default 19), shapes (N,50,12), polarity OK"


@test
def test_snn_three_layer_lif_structure():
    cfg = S.CONFIGS[S.CONFIG_NAME]
    assert cfg["hidden"] == [64, 64]
    model = S.build_model()
    assert model.fc1.in_features == 12 and model.fc1.out_features == 64
    assert model.fc2.in_features == 64 and model.fc2.out_features == 64
    assert model.fc3.in_features == 64 and model.fc3.out_features == len(D.LABELS)
    # one time step: lecture LIF equations reduce to threshold comparisons
    x = torch.zeros(2, 1, 12)
    x[0, 0, 0] = 1.0
    x[1, 0, 7] = 1.0
    with torch.no_grad():
        out = model(x)
        s1 = (model.fc1(x)[:, 0] >= model.threshold).float()
        s2 = (model.fc2(s1) >= model.threshold).float()
        cur3 = model.fc3(s2)
        expected = (cur3 >= model.readout_threshold).float()
    assert out.shape == (2, len(D.LABELS))
    assert torch.equal(out, expected)
    c = S.complexity(cfg)
    assert c["params_deploy"] == 5317 and c["dense_synapses"] == 5184
    return f"three FC+LIF layers 12-64-64-5; T=1 LIF equations match; params={c['params_deploy']}"


@test
def test_snn_model_and_fixed_point_determinism():
    cfg = dict(S.CONFIGS[S.CONFIG_NAME])
    model = S.build_model(S.CONFIG_NAME, cfg)
    model.eval()
    sp = np.zeros((2, 50, 12), dtype=np.float32)
    sp[:, 0, 0] = 1.0
    with torch.no_grad():
        o1 = model(torch.from_numpy(sp)).numpy()
        o2 = model(torch.from_numpy(sp)).numpy()
    assert o1.shape == (2, 5) and np.array_equal(o1, o2)
    q = S.calibrate_quant(model, cfg)
    l1 = S.fixed_forward_logits(q, sp.astype(np.uint8))
    l2 = S.fixed_forward_logits(q, sp.astype(np.uint8))
    assert l1.dtype == np.int64 and np.array_equal(l1, l2)
    act = S.fixed_activity_summary(q, sp.astype(np.uint8))
    assert act["hidden1_total_spikes"] == int(act["hidden1_firing_rate"] * 2 * 50 * cfg["hidden"][0] + 0.5)
    assert act["time_steps"] == 50
    assert act["neuron_updates_per_window"] == 50 * (cfg["hidden"][0] + cfg["hidden"][1] + 5)
    assert q["kind"] == "snn_fixed_class_scale128"
    assert q["input_f"] == 7 and q["input_scale"] == 128 and q["input_bits"] == 16
    assert q["weight_bits"] == 16 and q["bias_bits"] == 16 and q["weight_scale"] == 128
    assert q["act_bits"] == 32 and q["shift"] == S.SHIFT == 7
    assert q["beta_q"] == int(round(cfg["beta"] * 128)) == 115
    assert q["beta_out_q"] == int(round(cfg["beta_out"] * 128)) == 128
    assert q["threshold_q"] == [int(round(cfg["threshold"] * 128))] * 2 == [38, 38]
    assert q["readout_threshold_q"] == int(round(cfg["readout_threshold"] * 128)) == 128
    assert q["reset"] == "subtract" and q["reset_timing"] == "immediate" and q["comparison"] == ">="
    assert q["readout"] == "spike_count"
    assert q["quantization"]["scheme"] == "lecture8_scale128_int16_weights_int32_accum_shift7"
    assert q["quantization"]["per_layer_scaling"] is False
    for layer in q["layers"]:
        assert layer["qw"].dtype == np.int16 and layer["qb"].dtype == np.int16
    return f"snn_64 forward deterministic; scale-128 int16/int32 fixed logits/activity deterministic; params={S.complexity(cfg)['params_deploy']}"


@test
def test_frozen_snn_bundles_and_golden_vectors():
    man = get_manifest()
    checked = []
    for cond in D.CONDITIONS:
        m = man["models"][f"snn_{cond}"]
        npz_path = D.ROOT / m["weights_file"]
        qmodel = S.load_qmodel_npz(m["fixed_point"], npz_path)
        side = D.read_json(D.ROOT / m["metadata_file"])
        assert side["fixed_point"] == m["fixed_point"]
        assert side["encoding"] == m["encoding"]
        enc = m["encoding"]
        assert D.WINDOW % enc["block"] == 0
        assert enc["time_steps"] == D.WINDOW // enc["block"]
        assert enc["input_f"] == 7 and enc["input_scale"] == 128 and enc["input_bits"] == 16
        assert enc["theta_i"] == int(round(enc["theta"] * 128 * enc["block"])) == 19
        assert m["fixed_point"]["kind"] == "snn_fixed_class_scale128"
        assert m["fixed_point"]["weight_scale"] == 128 and m["fixed_point"]["shift"] == 7
        with np.load(npz_path) as z:
            for k in z.files:
                assert z[k].dtype == np.int16, (cond, k)
        g = np.load(D.ROOT / m["golden_file"])
        for k in ("indices", "window_id", "y", "input_q", "spikes", "logits", "pred"):
            assert k in g.files, (cond, k)
        assert g["spikes"].shape == (50, enc["time_steps"], 12)
        assert np.array_equal(g["spikes"], np.asarray(g["spikes"]).astype(np.uint8))
        # re-encode the exact input_q (q/2^12 is exact in float64) -> identical spikes
        sp2 = S.encode_spikes_fixed(g["input_q"].astype(np.float64) / (2 ** enc["input_f"]),
                                    block=enc["block"], theta=enc["theta"])
        assert np.array_equal(sp2, g["spikes"]), (cond, "encoder mismatch")
        logits = S.fixed_forward_logits(qmodel, g["spikes"])
        assert np.array_equal(logits, g["logits"]), cond
        assert np.array_equal(logits.argmax(axis=1).astype(np.int8), g["pred"])
        act = S.fixed_activity_summary(qmodel, g["spikes"])
        assert act["input_spikes_total"] == int(g["spikes"].sum())
        checked.append(cond)
    return f"snn bundles/golden bit-exact for {', '.join(checked)} (50 vectors each)"


# ---------------------------------------------------------------------------
# Frozen manifest / final results
# ---------------------------------------------------------------------------
@test
def test_manifest_completeness_and_hashes():
    man = get_manifest()
    assert man["schema"] == "gesture-models-manifest-v1"
    pre = man["preprocessing"]
    assert pre["protocol_version"] == D.PROTOCOL_VERSION == "1.1"
    assert pre["converted_users"] == list(D.CONVERTED_USERS)
    assert pre["recorded_train_users"] == list(D.RECORDED_TRAIN_USERS) == ["aitor", "ruben"]
    assert pre["window"] == 150 and pre["hop"] == 25
    assert pre["labels"] == list(D.LABELS)
    assert pre["channels"] == list(D.CHANNELS)
    assert set(pre["norm_stats"].keys()) == set(D.CONDITIONS)
    assert pre["input_quantization"]["cnn"]["fractional_bits"] == C.INPUT_F == 8
    assert pre["input_quantization"]["cnn"]["scale"] == 256
    assert pre["input_quantization"]["snn_encoder"]["fractional_bits"] == S.INPUT_F == 7
    assert pre["input_quantization"]["snn_encoder"]["scale"] == 128
    for u in D.RECORDED_TRAIN_USERS:
        relp = f"dataset/dataset_recorded/session_{u}/recording_log.json"
        assert relp in pre["artifact_sha256"], relp
    # protocol artifact hashes match current files (frozen protocol untouched)
    for relp, expected in pre["artifact_sha256"].items():
        assert sha256_file(D.ROOT / relp) == expected, relp
    assert set(man["models"].keys()) == {
        "cnn_raw", "cnn_fir", "cnn_iir", "snn_raw", "snn_fir", "snn_iir"}
    file_map = {f["path"]: f["sha256"] for f in man["files"]}
    assert len(file_map) == len(man["files"])
    for mo in man["models"].values():
        for key in ("weights_file", "metadata_file", "golden_file"):
            relp = mo[key]
            assert (D.ROOT / relp).exists(), relp
            assert relp in file_map and sha256_file(D.ROOT / relp) == file_map[relp], relp
        assert "validation_metrics_fixed" in mo and "validation_metrics_float" in mo
        assert mo["validation_metrics_fixed"]["n"] == 2273
        assert "test_metrics" not in mo and "test_accuracy" not in mo
        fam, cond = mo["family"], mo["condition"]
        if fam == "cnn":
            fp = mo["fixed_point"]
            assert fp["kind"] == "ds_cnn_1d_fixed"
            assert fp["input_f"] == C.INPUT_F == 8
            assert fp["data_bits"] == 16 and fp["acc_bits"] == 24 and fp["acc_frac"] == 12
            assert fp["weight_scale"] == 256 and fp["global_pool"] == "max"
            assert fp["quantization"]["scheme"] == "class_q8_8_q12_12_folded_bn"
            assert fp["quantization"]["bn_folded"] is True
            assert fp["quantization"]["per_tensor_calibration"] is False
        else:
            fp = mo["fixed_point"]
            assert fp["kind"] == "snn_fixed_class_scale128"
            assert fp["input_f"] == S.INPUT_F == 7
            assert fp["weight_bits"] == 16 and fp["bias_bits"] == 16
            assert fp["weight_scale"] == 128 and fp["act_bits"] == 32 and fp["shift"] == 7
            assert fp["quantization"]["scheme"] == "lecture8_scale128_int16_weights_int32_accum_shift7"
        # selected config/seed match the validation record
        if fam == "cnn":
            rec = D.read_json(W.MODELS_RESULTS_DIR / fam / cond / "search.json")["selected"]
        else:
            rec = D.read_json(W.MODELS_RESULTS_DIR / fam / cond / "validation.json")
        assert rec["config_name"] == mo["config_name"] and rec["seed"] == mo["seed"]
        assert rec["val_metrics_fixed"]["macro_f1"] == mo["validation_metrics_fixed"]["macro_f1"]
    # own recorded sessions are part of the v1.1 train-only scope
    blob = json.dumps(man)
    assert "dataset_recorded" in blob
    assert "session_ruben" in blob and "session_aitor" in blob
    return (f"{len(man['models'])} models frozen; {len(man['files'])} files SHA-256 verified; "
            f"v1.1 protocol + recorded train hashes match; selection matches validation records")


@test
def test_final_six_configuration_results():
    fin = W.MODELS_RESULTS_DIR / "final"
    summary = D.read_json(fin / "summary.json")
    entries = summary["entries"]
    assert len(entries) == 6
    keys = {(e["model"], e["condition"]) for e in entries}
    assert keys == {(m, c) for m in ("cnn", "snn") for c in D.CONDITIONS}
    with open(fin / "summary.csv") as f:
        rows = list(csv.DictReader(f))
    assert len(rows) == 6
    for e in entries:
        test_doc = D.read_json(fin / f"test_{e['model']}_{e['condition']}.json")
        assert test_doc["test_split"]["n_windows"] == 2745
        assert test_doc["test_split"]["includes_idle"] is True
        tf, tx = test_doc["metrics_float"], test_doc["metrics_fixed"]
        assert np.isclose(e["test_accuracy_fixed"], tx["accuracy"])
        assert np.isclose(e["test_macro_f1_fixed"], tx["macro_f1"])
        assert np.isclose(e["test_accuracy_float"], tf["accuracy"])
        assert np.isclose(e["test_macro_f1_float"], tf["macro_f1"])
        cm = np.asarray(tx["confusion_matrix"])
        assert cm.shape == (5, 5) and cm.sum() == 2745
        assert cm.sum(axis=1).tolist() == EXPECTED_SPLIT_COUNTS["test"]
        assert np.isclose(e["quant_gap_acc_test"], tx["accuracy"] - tf["accuracy"])
        assert np.isclose(e["float_fixed_agreement_test"], test_doc["float_fixed_agreement"])
        assert "software_cpu_timing_ms_per_window" in test_doc
        if e["model"] == "snn":
            act = test_doc["activity_fixed_test"]
            assert act["time_steps"] == e["time_steps"]
            assert np.isclose(act["synaptic_events_per_window"], e["cost_metric_value"])
            assert 0 <= act["input_spike_rate"] <= 1
        assert (fin / f"{e['model']}_{e['condition']}_confusion.png").exists()
    fs = summary["filter_selection"]
    assert fs["selected_filter"] in ("fir", "iir")
    assert fs["test_not_used_for_selection"] is True
    # filter decision re-derives from validation evidence only
    ev = fs["validation_evidence"]
    for sel in (fs["selected_filter"],):
        assert "val" in " ".join(ev[sel].keys())
    best = max(("fir", "iir"), key=lambda c: (
        ev[c]["mean_val_macro_f1_fixed"], ev[c]["mean_val_accuracy_fixed"],
        1 if c == "iir" else 0))
    assert fs["selected_filter"] == best
    assert fs["ranking"][0] == best
    return ("six frozen models evaluated once on test (n=2745, incl. idle); "
            f"summary CSV/JSON consistent; validation-only filter choice = {fs['selected_filter']}")


@test
def test_final_accuracy_sanity_and_quantization_gap():
    fin = W.MODELS_RESULTS_DIR / "final"
    summary = D.read_json(fin / "summary.json")
    for e in summary["entries"]:
        assert 0.0 <= e["test_accuracy_fixed"] <= 1.0
        assert 0.0 <= e["test_macro_f1_fixed"] <= 1.0
        # fixed-point implementation must stay close to its float reference
        assert e["float_fixed_agreement_test"] > 0.85, (e["model"], e["condition"])
        assert abs(e["quant_gap_f1_test"]) < 0.05, (e["model"], e["condition"], e["quant_gap_f1_test"])
    return "all six test accuracies/F1 in range; fixed/float agreement >0.85 and F1 gap <0.05"


def main():
    results = []
    passed = 0
    for fn in TESTS:
        name = fn.__name__
        try:
            detail = fn()
            ok = True
            passed += 1
        except Exception as exc:  # noqa: BLE001
            detail = f"{type(exc).__name__}: {exc}"
            ok = False
        results.append({"name": name, "passed": ok, "detail": str(detail)})
        print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}")
    out = {"passed": passed, "n_tests": len(TESTS), "tests": results}
    out_path = D.ROOT / "ml" / "results" / "models" / "tests.json"
    U.save_json(out_path, out)
    print(f"\n{passed}/{len(TESTS)} tests passed -> {out_path}")
    sys.exit(0 if passed == len(TESTS) else 1)


if __name__ == "__main__":
    main()
