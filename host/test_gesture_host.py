#!/usr/bin/env python3
"""Standalone host tests for Phase 3 firmware protocol/reference/client.

No board needed.  Covers:
  - framing/CRC reused from the recorder, protocol header vs Python parity;
  - bit-exact C-vs-Python preprocessing parity (vitis/firmware/gesture_math.c vs
    host/gesture_reference.py, all three conditions, both input scales,
    including boundary and exact half-integer tie cases);
  - frozen SNN spike-encoder reference against all 150 golden vectors;
  - struct pack/unpack round trips and simulated GestureClient flows
    (direct, live stream, live host stop, replay mailbox/windowing).

Run:  .venv/bin/python host/test_gesture_host.py
Writes host/results/tests.json.
"""
from __future__ import annotations

import json
import re
import struct
import subprocess
import sys
import time
import types
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(ROOT / "recording" / "host"))
sys.path.insert(0, str(ROOT / "scripts"))

import gesture_proto as GP  # noqa: E402
import gesture_reference as GR  # noqa: E402
import gesture_client as GC  # noqa: E402
import recorder_proto as RP  # noqa: E402
import gen_firmware_assets as GFA  # noqa: E402

TESTS = []
RESULTS_DIR = HERE / "results"


def test(fn):
    TESTS.append(fn)
    return fn


# --------------------------------------------------------------- tests
@test
def test_framing_matches_recorder():
    payloads = [b"", b"\x00", bytes(range(256)), np.arange(1000, dtype=np.uint16).tobytes()]
    for cmd in (0x01, 0x10, 0xFF):
        for pl in payloads:
            assert GP.build_request(cmd, pl) == RP.build_request(cmd, pl)
            assert GP.build_response(cmd, pl, GP.ST_ERR_PARAM) == RP.build_response(cmd, pl, RP.ST_ERR_PARAM)
    # parser tolerates junk, corrupt frames, and multiple frames in one chunk
    stream = b"\x00junk" + GP.build_response(GP.CMD_PING, b"a" * 20) + \
        GP.build_response(GP.CMD_INFO, b"b" * 80, status=3) + b"\x5a\x01\x00"
    bad = bytearray(GP.build_response(GP.CMD_STATUS, b"c" * 80))
    bad[-1] ^= 0xFF
    p = GP.FrameParser()
    frames = p.feed(bytes(bad) + stream)
    assert [(c, s, len(pl)) for c, s, pl in frames] == [
        (GP.CMD_PING, 0, 20), (GP.CMD_INFO, 3, 80)]
    assert p.n_badcrc == 1 and p.n_junk >= 4
    return "request/response bytes identical to recorder; parser junk/CRC handling OK"


@test
def test_protocol_header_parity():
    text = (ROOT / "vitis" / "firmware" / "gesture_proto.h").read_text()
    defs = {}
    for m in re.finditer(r"^#define\s+(GESTURE_\w+|CMD_G_\w+|G_CTRL_\w+|G_CTRLB_\w+|G_STATB_\w+|GRES_\w+)\s+(0x[0-9A-Fa-f]+|\d+)u?", text, re.M):
        defs[m.group(1)] = int(m.group(2), 0)
    pairs = [
        ("GESTURE_MAGIC_REQ", "MAGIC_REQ"), ("GESTURE_MAGIC_RSP", "MAGIC_RSP"),
        ("GESTURE_PING_MAGIC", "PING_MAGIC"), ("GESTURE_FW_VERSION", "FW_VERSION"),
        ("GESTURE_BUILD_ID", "BUILD_ID"),
        ("GESTURE_ST_OK", "ST_OK"), ("GESTURE_ST_ERR_CRC", "ST_ERR_CRC"),
        ("GESTURE_ST_ERR_CMD", "ST_ERR_CMD"), ("GESTURE_ST_ERR_PARAM", "ST_ERR_PARAM"),
        ("GESTURE_ST_ERR_STATE", "ST_ERR_STATE"),
        ("CMD_G_PING", "CMD_PING"), ("CMD_G_INFO", "CMD_INFO"),
        ("CMD_G_STATUS", "CMD_STATUS"), ("CMD_G_STATUS_CLEAR", "CMD_STATUS_CLEAR"),
        ("CMD_G_SCRATCH", "CMD_SCRATCH"), ("CMD_G_CTRL", "CMD_CTRL"),
        ("CMD_G_DATAPATH_RESET", "CMD_DATAPATH_RESET"), ("CMD_G_RING_READ", "CMD_RING_READ"),
        ("CMD_G_MAILBOX_PUSH", "CMD_MAILBOX_PUSH"), ("CMD_G_FILTER_CTRL", "CMD_FILTER_CTRL"),
        ("CMD_G_DEBUG_CFG", "CMD_DEBUG_CFG"), ("CMD_G_DIRECT_INFER", "CMD_DIRECT_INFER"),
        ("CMD_G_START_LIVE", "CMD_START_LIVE"), ("CMD_G_LIVE_PRED", "CMD_LIVE_PRED"),
        ("CMD_G_LIVE_SUMMARY", "CMD_LIVE_SUMMARY"), ("CMD_G_STOP_LIVE", "CMD_STOP_LIVE"),
        ("CMD_G_START_REPLAY", "CMD_START_REPLAY"), ("CMD_G_STOP_REPLAY", "CMD_STOP_REPLAY"),
        ("GESTURE_VARIANT_BASE", "VARIANT_BASE"),
        ("GESTURE_WINDOW", "WINDOW"), ("GESTURE_HOP", "HOP"),
        ("GESTURE_RING_DEPTH", "RING_DEPTH"), ("GESTURE_RING_SLOT_BYTES", "RING_SLOT_BYTES"),
        ("GESTURE_RING_READ_MAX", "RING_READ_MAX"), ("GESTURE_MAX_PUSH_SAMPLES", "MAX_PUSH_SAMPLES"),
        ("GESTURE_MAX_DIRECT_REPEATS", "MAX_DIRECT_REPEATS"),
        ("GESTURE_INPUT_WIN_BASE", "INPUT_WIN_BASE"),
        ("GESTURE_INPUT_WIN_BYTES", "INPUT_WIN_BYTES"),
        ("GESTURE_INPUT_WIN_WORDS", "INPUT_WIN_WORDS"), ("GESTURE_GUARD_WORDS", "GUARD_WORDS"),
        ("GESTURE_T_UART_RX", "T_UART_RX"), ("GESTURE_T_RING_READ", "T_RING_READ"),
        ("GESTURE_T_WIN_PREP", "T_WIN_PREP"), ("GESTURE_T_INPUT_WRITE", "T_INPUT_WRITE"),
        ("GESTURE_T_CORE_EXEC", "T_CORE_EXEC"), ("GESTURE_T_RESULT_READ", "T_RESULT_READ"),
        ("GESTURE_T_UART_TX", "T_UART_TX"), ("GESTURE_T_TOTAL", "T_TOTAL"),
        ("GRES_FLAG_GUARD_BEFORE", "FLAG_GUARD_BEFORE"),
        ("GRES_FLAG_GUARD_AFTER", "FLAG_GUARD_AFTER"),
        ("GRES_FLAG_WINDOW_MODIFIED", "FLAG_WINDOW_MODIFIED"),
        ("GRES_FLAG_CORE_TIMEOUT", "FLAG_CORE_TIMEOUT"),
        ("GRES_FLAG_PRED_VLD_MISSING", "FLAG_PRED_VLD_MISSING"),
        ("GESTURE_STOP_DURATION", "STOP_DURATION"),
        ("GESTURE_STOP_MAX_WINDOWS", "STOP_MAX_WINDOWS"),
        ("GESTURE_STOP_HOST", "STOP_HOST"),
        ("GESTURE_LIVE_FLAG_INCLUDE_WIN", "LIVE_FLAG_INCLUDE_WIN"),
        ("GESTURE_LIVE_FLAG_WARM", "LIVE_FLAG_WARM"),
        ("GESTURE_LIVE_FLAG_FILTER_EN", "LIVE_FLAG_FILTER_EN"),
        ("GESTURE_REPLAY_FLAG_WARM", "REPLAY_FLAG_WARM"),
        ("GESTURE_REPLAY_FLAG_FILTER_EN", "REPLAY_FLAG_FILTER_EN"),
        ("G_CTRL_VARIANT_ID", "REG_VARIANT_ID"), ("G_CTRL_CTRL", "REG_CTRL"),
        ("G_CTRL_STATUS", "REG_STATUS"), ("G_CTRL_STATUS_CLEAR", "REG_STATUS_CLEAR"),
        ("G_CTRL_MBOX_W0", "REG_MBOX_W0"), ("G_CTRL_MBOX_PUSH", "REG_MBOX_PUSH"),
        ("G_CTRL_SRC_COUNT", "REG_SRC_COUNT"), ("G_CTRL_SRC_DROP_COUNT", "REG_SRC_DROP_COUNT"),
        ("G_CTRL_FILTER_BUSY_CYCLES", "REG_FILTER_BUSY_CYCLES"),
        ("G_CTRL_FILTER_LAST_LATENCY", "REG_FILTER_LAST_LATENCY"),
        ("G_CTRL_FILTER_OUT_COUNT", "REG_FILTER_OUT_COUNT"),
        ("G_CTRL_FILTER_ERR_COUNT", "REG_FILTER_ERR_COUNT"),
        ("G_CTRL_RING0_WRITE_COUNT", "REG_RING0_WRITE_COUNT"),
        ("G_CTRL_RING1_WRITE_COUNT", "REG_RING1_WRITE_COUNT"),
        ("G_CTRL_RING0_WRAP_COUNT", "REG_RING0_WRAP_COUNT"),
        ("G_CTRL_RING1_WRAP_COUNT", "REG_RING1_WRAP_COUNT"),
        ("G_CTRL_DEBUG_CFG", "REG_DEBUG_CFG"), ("G_CTRL_SCRATCH", "REG_SCRATCH"),
        ("G_CTRL_STATUS_WORDS", "STATUS_WORDS"),
        ("G_CTRLB_SRC_EN", "CTRL_SRC_EN"), ("G_CTRLB_FILTER_EN", "CTRL_FILTER_EN"),
        ("G_CTRLB_FILTER_WARM", "CTRL_FILTER_WARM"), ("G_CTRLB_FILTER_RESET", "CTRL_FILTER_RESET"),
        ("G_CTRLB_DATAPATH_RESET", "CTRL_DATAPATH_RESET"),
        ("G_CTRLB_RING_STALL", "CTRL_RING_STALL"), ("G_CTRLB_RW_MASK", "CTRL_RW_MASK"),
    ]
    for cname, pyname in pairs:
        assert cname in defs, f"missing {cname}"
        assert defs[cname] == getattr(GP, pyname), f"{cname}={defs[cname]} != {pyname}={getattr(GP, pyname)}"
    for name, bit in GP.STATUS_BITS.items():
        hname = {"framing_error": "FRAMING_ERR"}.get(name, name.upper())
        assert defs["G_STATB_" + hname] == bit
    # all 12 variant IDs from model/filter/source names
    count = 0
    for model in GP.MODELS:
        for filt in GP.FILTERS:
            for source in GP.SOURCES:
                vid = GP.variant_id(model, filt, source)
                pv = GP.parse_variant_id(vid)
                assert pv["model"] == model and pv["filter"] == filt and pv["source"] == source
                assert pv["base_ok"]
                exp = 0x47530000 | ({"live": 0, "replay": 1}[source] << 4) | \
                    ({"raw": 0, "fir": 1, "iir": 2}[filt] << 2) | {"cnn": 0, "snn": 1}[model]
                assert vid == exp
                count += 1
    assert count == 12
    return f"{len(pairs)} defines + {len(GP.STATUS_BITS)} status bits + 12 variant IDs match C header"


@test
def test_norm_constants_up_to_date():
    old = (ROOT / "vitis" / "firmware" / "norm_constants.h").read_text()
    assert old == GFA.render(), "vitis/firmware/norm_constants.h is stale"
    subprocess.run([sys.executable, str(ROOT / "scripts" / "gen_firmware_assets.py"), "--check"],
                   check=True, capture_output=True, text=True)
    return "norm_constants.h matches ml/norm_stats.json via gen_firmware_assets.py --check"


@test
def test_preprocessing_c_vs_python_bit_exact():
    # rebuild the C harness from source every run
    exe = ROOT / "host" / "results" / "test_math_host"
    exe.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["gcc", "-O2", "-ffp-contract=off", "-Wall", "-Wextra",
                    "-I", str(ROOT / "vitis" / "firmware"),
                    str(ROOT / "vitis" / "firmware" / "gesture_math.c"),
                    str(ROOT / "vitis" / "firmware" / "test_math_main.c"),
                    "-o", str(exe)], check=True)
    rng = np.random.default_rng(20261224)
    wins = []
    # deterministic boundary cases
    wins.append(np.zeros((150, 6), dtype=np.int16))
    wins.append(np.full((150, 6), 32767, dtype=np.int16))
    wins.append(np.full((150, 6), -32768, dtype=np.int16))
    alt = np.empty((150, 6), dtype=np.int16)
    for c in range(6):
        alt[:, c] = np.where(np.arange(150) % 2 == 0, 32767, -32768)
    wins.append(alt)
    edge = np.empty((150, 6), dtype=np.int16)
    for c in range(6):
        edge[:, c] = ((np.arange(150) * (37 + 13 * c) + 11 * c) % 65536) - 32768
    wins.append(edge.astype(np.int16))
    # realistic sensor-like counts
    for _ in range(8):
        w = np.zeros((150, 6), dtype=np.int16)
        w[:, :3] = rng.integers(-2500, 2501, size=(150, 3), dtype=np.int16)
        w[:, 3:] = rng.integers(-8192, 8193, size=(150, 3), dtype=np.int16)
        wins.append(w)
    # random full-range int16 windows
    for _ in range(16):
        wins.append(rng.integers(-32768, 32768, size=(150, 6), dtype=np.int16))
    # windows containing exact half-integer scaled values (tie-to-even path)
    stats = GR.load_norm_stats()
    for cond_name in GR.CONDITIONS:
        mean = stats[cond_name]["mean"]
        std = stats[cond_name]["std"]
        w = np.zeros((150, 6), dtype=np.int16)
        for c in range(6):
            for raw in range(-250, 251):
                phys = raw * 0.0175 if c < 3 else raw / 8192.0
                for inf in (7, 8):
                    v = (phys - mean[c]) / std[c] * float(1 << inf)
                    if abs(v - round(v)) == 0.5:
                        w[:, c] = raw
                        break
        wins.append(w)
    wins_arr = np.stack(wins)
    n = len(wins)
    checked = 0
    for cond in range(3):
        for input_f in (7, 8):
            inp = struct.pack("<III", cond, input_f, n) + wins_arr.astype("<i2").tobytes()
            r = subprocess.run([str(exe)], input=inp, capture_output=True, check=True)
            assert len(r.stdout) == n * 900 * 2
            qc = np.frombuffer(r.stdout, dtype="<i2").reshape(n, 6, 150)
            for i in range(n):
                qp = GR.preprocess_window(wins_arr[i], cond, input_f)
                if not np.array_equal(qc[i], qp):
                    diff = np.argwhere(qc[i] != qp)[0]
                    raise AssertionError(
                        f"cond={cond} input_f={input_f} win={i} mismatch at {diff}: "
                        f"C={qc[i][tuple(diff)]} Py={qp[tuple(diff)]}")
                checked += 1
    return f"{checked} windows bit-exact across 3 conditions x input_f 7/8"


@test
def test_snn_encoder_reference_matches_golden():
    total_vec = 0
    total_bits = 0
    for filt in GP.FILTERS:
        z = np.load(ROOT / "ml" / "weights" / "golden" / f"snn_{filt}.npz")
        for i in range(len(z["input_q"])):
            q_cm = np.asarray(z["input_q"][i], dtype=np.int16).T
            masks, total = GR.encode_spikes_fixed(q_cm, input_f=7)
            exp_masks, exp_total = GR.golden_expected("snn", filt, i)["enc"], None
            spikes = np.asarray(z["spikes"][i], dtype=np.uint8)
            exp_total = int(spikes.sum())
            assert total == exp_total, f"{filt} vec {i}: total {total} != {exp_total}"
            assert np.array_equal(masks, exp_masks), f"{filt} vec {i}: mask mismatch"
            # host preprocessing on an already-normalised/int16 q is identity;
            # verify mask packing covers bits 0..11
            assert all(int(m) < (1 << 12) for m in masks)
            total_vec += 1
            total_bits += int(spikes.size)
    assert total_vec == 150
    return f"{total_vec} golden SNN vectors, {total_bits} spike bits match extractor"


@test
def test_struct_pack_unpack_roundtrips():
    res = {
        "variant_id": 0x47530014, "model": 0, "pred": 2,
        "logits": [1, -2, 3, -4, 5], "activity": [10, 20, 30, 40],
        "enc": list(range(50)), "timing": [100, 200, 300, 400, 500, 600, 700, 1800],
        "flags": 0,
    }
    assert GP.unpack_result(GP.pack_result(res))["logits"] == res["logits"]
    assert GP.unpack_result(GP.pack_result(res))["timing_named"]["total"] == 1800
    q = (np.arange(900, dtype=np.int16).reshape(6, 150) % 300) - 150
    lp = {
        "variant_id": 0x47530015, "model": 1, "filter": 1, "source": 0,
        "window_index": 3, "window_start_seq": 75, "t_us": 123456,
        "window_bytes": 1800, "result": res,
    }
    dec = GP.unpack_live_pred(GP.pack_live_pred(lp, q))
    assert dec["window_start_seq"] == 75 and dec["window_bytes"] == 1800
    assert np.array_equal(dec["q"], q)
    # no-window variant
    lp0 = dict(lp, window_bytes=0)
    dec0 = GP.unpack_live_pred(GP.pack_live_pred(lp0))
    assert dec0["q"] is None
    # mailbox response with two records
    recs = [{"window_index": i, "window_start_seq": 25 * i, "t_us": 1000 + i,
             "flags": 0, "result": res, "q": q} for i in range(2)]
    mresp = GP.pack_mbox_rsp({"n_accepted": 60, "status": 0}, recs)
    mdec = GP.unpack_mbox_rsp(mresp)
    assert mdec["n_predictions"] == 2 and len(mdec["records"]) == 2
    assert np.array_equal(mdec["records"][1]["q"], q)
    assert mdec["records"][1]["window_start_seq"] == 25
    # summary and ring framing
    sm = {k: i for i, k in enumerate(GP.SUMMARY_KEYS)}
    assert GP.unpack_summary(GP.pack_summary(sm)) == sm
    samples = [{"seq": 100 + i, "ch": (i, -i, 1, -2, 3, -4)} for i in range(5)]
    payload = struct.pack(GP.RING_RSP_FMT, 0, 100, 5, 5, 105, 0) + b"".join(
        struct.pack(GP.SAMPLE_FMT, s["seq"], *s["ch"]) for s in samples)
    rdec = GP.unpack_ring_rsp(payload)
    assert rdec["samples"] == samples
    assert len(GP.pack_direct_req(q, 2)) == 1804
    assert len(GP.pack_mb_samples(np.zeros((3, 6), dtype=np.int16))) == 36
    return "result/live_pred/mailbox/ring/summary/direct/mailbox sample codecs round-trip"


# ------------------------------------------------------- fake board
class FakeSerial:
    last = None

    def __init__(self, port=None, baudrate=921600, **kw):
        self.board = FakeBoard()
        self.rx = bytearray()
        self.closed = False
        FakeSerial.last = self

    def reset_input_buffer(self):
        pass

    def read(self, n=1):
        if not self.rx:
            time.sleep(0.0005)
            return b""
        k = min(n, len(self.rx))
        out = bytes(self.rx[:k])
        del self.rx[:k]
        return out

    def write(self, data: bytes):
        self.board.request(bytes(data), self)
        return len(data)

    def flush(self):
        pass

    def close(self):
        self.closed = True


class FakeBoard:
    """Minimal model of the Phase 3 firmware for client flow tests."""

    def __init__(self):
        self.tx = None
        self.buf = bytearray()
        self.scratch = 0
        self.ctrl = 0
        self.status_sticky = 0
        self.ring0 = {}
        self.ring0_wc = 0
        self.last_info = {
            "variant_id": 0x47530014, "model": 0, "filter": 1, "source": 1,
            "window": 150, "hop": 25, "input_f": 8, "has_ring1": 0,
            "has_filter": 1, "has_live": 0, "fw_version": 0x0100,
            "reserved": 0, "project": "gesture_cnn_fir_replay",
        }
        self.replay_active = False
        self.replay_history = []
        self.next_win_at = 150
        self.live_mode = "stop"  # 'stop' waits for STOP_LIVE; 'auto' sends summary
        self.live_stop_seen = False

    def request(self, data: bytes, ser: FakeSerial):
        self.tx = ser
        self.buf.extend(data)
        while True:
            idx = self.buf.find(bytes([GP.MAGIC_REQ]))
            if idx < 0:
                self.buf.clear()
                return
            del self.buf[:idx]
            if len(self.buf) < 5:
                return
            cmd, status, plen = struct.unpack("<BBH", self.buf[1:5])
            if len(self.buf) < 5 + plen + 2:
                return
            payload = bytes(self.buf[5:5 + plen])
            crc = struct.unpack("<H", self.buf[5 + plen:7 + plen])[0]
            if crc != GP.crc16_xmodem(self.buf[1:5 + plen]):
                del self.buf[:1]
                continue
            del self.buf[:5 + plen + 2]
            self.handle(cmd, payload)

    def send(self, cmd, payload=b"", status=0):
        self.tx.rx.extend(GP.build_response(cmd, payload, status))

    def make_result(self, seed=0, pred=1):
        return {
            "variant_id": 0x47530014, "model": 0, "pred": pred,
            "logits": [10 + seed, 20, 15, -5, 0], "activity": [0, 0, 0, 0],
            "enc": [0] * 50,
            "timing": [5, 6, 7, 8, 9, 10, 11, 35], "flags": 0,
        }

    def handle(self, cmd, payload):
        if cmd == GP.CMD_PING:
            self.send(cmd, struct.pack(GP.PING_FMT, GP.PING_MAGIC, GP.FW_VERSION,
                                       104, 6, 9615, GP.BUILD_ID, 0))
        elif cmd == GP.CMD_INFO:
            i = self.last_info
            self.send(cmd, struct.pack(
                GP.INFO_FMT, i["variant_id"], i["model"], i["filter"], i["source"],
                i["window"], i["hop"], i["input_f"], i["has_ring1"],
                i["has_filter"], i["has_live"], i["fw_version"], i["reserved"],
                i["project"].encode().ljust(32, b"\x00")))
        elif cmd == GP.CMD_STATUS:
            words = [self.last_info["variant_id"], self.ctrl, self.status_sticky, 0,
                     0, 0, 0, 0, 0, 0, 0, 0, 0, 0, self.ring0_wc, 0, 0, 0, 0, self.scratch]
            self.send(cmd, struct.pack("<20I", *words))
        elif cmd == GP.CMD_STATUS_CLEAR:
            self.status_sticky = 0
            self.send(cmd)
        elif cmd == GP.CMD_SCRATCH:
            self.scratch = struct.unpack("<I", payload)[0]
            self.send(cmd, struct.pack(GP.RW_FMT, self.scratch, self.status_sticky))
        elif cmd == GP.CMD_CTRL:
            self.ctrl = struct.unpack("<I", payload)[0] & GP.CTRL_RW_MASK
            self.send(cmd, struct.pack(GP.RW_FMT, self.ctrl, self.status_sticky))
        elif cmd == GP.CMD_DATAPATH_RESET:
            v = struct.unpack("<I", payload)[0]
            self.ctrl = (v & 1) * GP.CTRL_FILTER_WARM
            self.send(cmd, struct.pack(GP.RW_FMT, self.ctrl, 0))
        elif cmd == GP.CMD_FILTER_CTRL or cmd == GP.CMD_DEBUG_CFG:
            v = struct.unpack("<I", payload)[0]
            self.send(cmd, struct.pack(GP.RW_FMT, v, self.status_sticky))
        elif cmd == GP.CMD_RING_READ:
            ring, start, count = struct.unpack(GP.RING_REQ_FMT, payload)
            recs = bytearray()
            valid = 0
            for i in range(count):
                seq = start + i
                rec = self.ring0.get(seq & 1023)
                if rec is not None and rec[0] == seq:
                    valid += 1
                    recs += struct.pack(GP.SAMPLE_FMT, rec[0], *rec[1])
                else:
                    recs += struct.pack(GP.SAMPLE_FMT, 0, 0, 0, 0, 0, 0, 0)
            head = struct.pack(GP.RING_RSP_FMT, ring, start, count, valid,
                               self.ring0_wc, self.ring0_wc // 1024)
            self.send(cmd, head + bytes(recs))
        elif cmd == GP.CMD_DIRECT_INFER:
            repeats = struct.unpack("<I", payload[:4])[0]
            out = b"".join(GP.pack_result(self.make_result(seed=r, pred=r % 5))
                           for r in range(repeats))
            self.send(cmd, out)
        elif cmd == GP.CMD_START_LIVE:
            dur, maxw, flags, res = struct.unpack(GP.LIVE_START_FMT, payload)
            ack = struct.pack(GP.ACK_FMT, 0x47530014, 0, 1, 0, flags, 150, 25, 8)
            self.send(cmd, ack)
            self.live_stop_seen = False
            if self.live_mode == "auto":
                self._live_pred(0)
                self.send(GP.CMD_LIVE_SUMMARY, GP.pack_summary({
                    "variant_id": 0x47530014, "duration_ms": dur, "elapsed_ms": dur,
                    "stop_reason": GP.STOP_DURATION, "n_windows_used": 1,
                    "n_predictions": 1}))
        elif cmd == GP.CMD_LIVE_PRED:
            self._live_pred(0)
        elif cmd == GP.CMD_STOP_LIVE:
            self.live_stop_seen = True
            self.send(GP.CMD_LIVE_SUMMARY, GP.pack_summary({
                "variant_id": 0x47530014, "duration_ms": 60000, "elapsed_ms": 10,
                "stop_reason": GP.STOP_HOST, "n_predictions": 1}))
        elif cmd == GP.CMD_START_REPLAY:
            flags, r0, r1, r2 = struct.unpack(GP.REPLAY_START_FMT, payload)
            self.replay_active = True
            self.replay_history = []
            self.next_win_at = 150
            ack = struct.pack(GP.ACK_FMT, 0x47530014, 0, 1, 1, flags, 150, 25, 8)
            self.send(cmd, ack)
        elif cmd == GP.CMD_MAILBOX_PUSH:
            arr = GP.unpack_mb_samples(payload)
            self.replay_history.extend(int(x) for x in arr.reshape(-1))
            samples = np.asarray(self.replay_history, dtype=np.int16).reshape(-1, 6)
            recs = []
            while len(samples) >= self.next_win_at:
                start = self.next_win_at - 150
                q = samples[start:start + 150].T.copy()
                win_idx = len([r for r in recs])  # local; global index not needed here
                recs.append({"window_index": win_idx, "window_start_seq": start,
                             "t_us": self.ring0_wc, "flags": 0,
                             "result": self.make_result(seed=start), "q": q})
                self.next_win_at += 25
            self.ring0_wc += len(arr)
            for seq_off in range(len(arr)):
                seq = self.ring0_wc - len(arr) + seq_off
                self.ring0[seq & 1023] = (seq, tuple(int(v) for v in arr[seq_off]))
            rsp = GP.pack_mbox_rsp({"n_accepted": len(arr), "n_predictions": len(recs),
                                    "src_count": self.ring0_wc,
                                    "ring0_write_count": self.ring0_wc,
                                    "total_windows_used": sum(
                                        1 for _ in range(0))},
                                   recs)
            # patch total_windows_used to reflect emitted windows in session
            self.send(cmd, rsp)
        elif cmd == GP.CMD_STOP_REPLAY:
            if not self.replay_active:
                self.send(cmd, b"", GP.ST_ERR_STATE)
                return
            self.replay_active = False
            total_w = 0
            s = 150
            while s <= len(self.replay_history) // 6:
                total_w += 1
                s += 25
            self.send(cmd, GP.pack_summary({
                "variant_id": 0x47530014, "stop_reason": GP.STOP_HOST,
                "n_samples_read": len(self.replay_history) // 6,
                "n_windows_used": total_w, "n_predictions": total_w}))
        else:
            self.send(cmd, b"", GP.ST_ERR_CMD)

    def _live_pred(self, idx):
        lp = {"variant_id": 0x47530014, "model": 0, "filter": 1, "source": 0,
              "window_index": idx, "window_start_seq": 0, "t_us": 1500000,
              "window_bytes": 0, "result": self.make_result(seed=idx)}
        self.send(GP.CMD_LIVE_PRED, GP.pack_live_pred(lp))


@test
def test_client_flows_with_fake_board():
    old_serial = sys.modules.get("serial")
    fake_mod = types.ModuleType("serial")
    fake_mod.Serial = FakeSerial
    sys.modules["serial"] = fake_mod
    try:
        with GC.GestureClient("fake", timeout=0.5) as c:
            board = c.ser.board
            assert c.ping()["magic"] == GP.PING_MAGIC
            info = c.info()
            assert info["project"] == "gesture_cnn_fir_replay"
            assert c.scratch_write(0x12345678)["value"] == 0x12345678
            assert c.status()["scratch"] == 0x12345678
            r = c.ctrl_write(GP.CTRL_SRC_EN)
            assert r["value"] == GP.CTRL_SRC_EN
            c.status_clear()
            # direct inference repeats
            q = np.arange(900, dtype=np.int16).reshape(6, 150) % 100
            res = c.direct_infer(q, repeats=3)
            assert [x["pred"] for x in res] == [0, 1, 2]
            assert res[2]["logits"][0] == 12
            # ring read via fake ring (after replay push below? test now with empty -> valid 0)
            rr = c.ring_read(0, 0, 3)
            assert rr["count"] == 3 and rr["valid_count"] == 0 and len(rr["samples"]) == 3
            # live auto summary
            board.live_mode = "auto"
            out = c.run_live(1000, flags=GC.live_flags())
            assert len(out["predictions"]) == 1
            assert out["summary"]["stop_reason"] == GP.STOP_DURATION
            # live host stop before duration
            board.live_mode = "stop"
            out2 = c.run_live(60000, flags=GC.live_flags(), stop_after_s=0.02)
            assert board.live_stop_seen
            assert out2["summary"]["stop_reason"] == GP.STOP_HOST
            # replay 160 samples: one window at start_seq 0, chunked 128 + 32
            samples = np.zeros((160, 6), dtype=np.int16)
            for t in range(160):
                samples[t] = [t, -t, 2 * t, 100 - t, 8192, -8192]
            rep = c.replay_session(samples, flags=GC.replay_flags(warm=True, filter_en=True))
            assert len(rep["push_responses"]) == 2
            assert len(rep["records"]) == 1
            rec = rep["records"][0]
            assert rec["window_start_seq"] == 0
            assert np.array_equal(rec["q"], samples[:150].T)
            assert rep["summary"]["n_samples_read"] == 160
            assert rep["summary"]["stop_reason"] == GP.STOP_HOST
            # ring range helper after replay
            rr2 = c.ring_read_range(0, 0, 130)
            assert len(rr2) == 130 and all(x["seq"] == i for i, x in enumerate(rr2))
            assert tuple(rr2[5]["ch"]) == tuple(int(x) for x in samples[5])
        return "ping/info/registers/direct/live(auto+stop)/replay(2 chunks)/ring flows OK"
    finally:
        if old_serial is None:
            sys.modules.pop("serial", None)
        else:
            sys.modules["serial"] = old_serial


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
    out = {"passed": all(r["passed"] for r in results), "n_tests": len(results),
           "tests": results}
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    (RESULTS_DIR / "tests.json").write_text(json.dumps(out, indent=2) + "\n")
    print(f"\n{sum(r['passed'] for r in results)}/{len(results)} tests passed")
    sys.exit(0 if out["passed"] else 1)


if __name__ == "__main__":
    main()
