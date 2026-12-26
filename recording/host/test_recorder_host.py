#!/usr/bin/env python3
"""Unit tests for the recorder host code (substep 1.2.1), no board needed.

Checks the framing/CRC/structs against protocol.h, the CSV writer format, the
clip validation rules from ml/data.py, and the RecorderClient capture flow
against a simulated board behind a fake serial port.

Runs standalone (no pytest needed) and writes recording/host/results/tests.json:

    .venv/bin/python recording/host/test_recorder_host.py
"""
from __future__ import annotations

import json
import struct
import sys
import tempfile
import types
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(ROOT / "ml"))
sys.path.insert(0, str(ROOT / "recording" / "firmware"))

import recorder_proto as RP  # noqa: E402
import record_session as RS  # noqa: E402
import data as D  # noqa: E402

TESTS = []
RESULTS_DIR = HERE / "results"


def test(fn):
    TESTS.append(fn)
    return fn


def make_summary(**kw):
    d = {k: 0 for k in RP.SUMMARY_KEYS}
    d.update(duration_ms=4000, stop_reason=0, mean_period_us=9615,
             min_period_us=9570, max_period_us=9660, n_period_pairs=400)
    d.update(kw)
    return d


def synth_signal(n, active=None, gyro_counts=0, accel=(0, 0, 8192)):
    c = np.zeros((n, 6), dtype=np.int16)
    c[:, 3] = accel[0]
    c[:, 4] = accel[1]
    c[:, 5] = accel[2]
    if active is not None:
        a, b = active
        c[a:b, 0] = gyro_counts
    return c


class FakeSerial:
    """serial.Serial stand-in wired to a FakeBoard."""

    last = None

    def __init__(self, port=None, baudrate=921600, **kw):
        self.board = FakeBoard()
        self.rx = bytearray()
        self.timeout = kw.get("timeout", 0.02)
        self.closed = False
        FakeSerial.last = self

    def reset_input_buffer(self):
        pass

    def read(self, n=1):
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
    """Minimal recorder firmware model: answers PING / REC_START / REC_STOP."""

    def __init__(self):
        self.tx = None
        self.buf = bytearray()
        self.in_capture = False
        self.stop_seen = False
        self.n_samples_plan = 0
        self.drop_at = None

    def request(self, data: bytes, ser: FakeSerial):
        self.tx = ser
        self.buf.extend(data)
        while True:
            idx = self.buf.find(bytes([RP.MAGIC_REQ]))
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
            if crc != RP.crc16_xmodem(self.buf[1:5 + plen]):
                del self.buf[:1]
                continue
            del self.buf[:5 + plen + 2]
            self.handle(cmd, payload)

    def send(self, frame: bytes):
        self.tx.rx.extend(frame)

    def handle(self, cmd, payload):
        if cmd == RP.CMD_PING:
            p = struct.pack(RP.PING_FMT, RP.PING_MAGIC, RP.FW_VERSION, RP.REC_FS,
                            RP.REC_N_CH, RP.PERIOD_US, 20261222, 0)
            self.send(RP.build_response(RP.CMD_PING, p))
        elif cmd == RP.CMD_REC_START:
            dur = struct.unpack("<I", payload)[0]
            self.in_capture = True
            self.stop_seen = False
            ack = struct.pack(RP.ACK_FMT, dur, RP.PERIOD_US, RP.REC_FS, 20261222)
            self.send(RP.build_response(RP.CMD_REC_START, ack))
            nsamp = int(dur * RP.REC_FS // 1000)
            self.n_samples_plan = nsamp
            # one dropped tick in the middle when requested by the test
            for k in range(nsamp):
                if self.drop_at is not None and k == self.drop_at:
                    self.send(RP.build_response(RP.CMD_DROP, struct.pack(RP.DROP_FMT, k, 1)))
                    continue
                c = [10 + k, -20, 30, 40, 50, 8000 + (k % 7)]
                p = struct.pack(RP.SAMPLE_FMT, k, k * RP.PERIOD_US, *c)
                self.send(RP.build_response(RP.CMD_SAMPLE, p))
            n_drop = 0 if self.drop_at is None else 1
            s = make_summary(duration_ms=dur, n_ticks=nsamp, n_samples=nsamp - n_drop,
                             n_dropped=n_drop, n_period_pairs=nsamp - n_drop - 1,
                             elapsed_ms=dur)
            self.send(RP.build_response(RP.CMD_REC_SUMMARY, struct.pack(RP.SUMMARY_FMT, *[s[k] for k in RP.SUMMARY_KEYS])))
            self.in_capture = False
        elif cmd == RP.CMD_REC_STOP:
            if self.in_capture:
                self.stop_seen = True
                s = make_summary(stop_reason=1, n_ticks=0, n_samples=0)
                self.send(RP.build_response(RP.CMD_REC_SUMMARY, struct.pack(RP.SUMMARY_FMT, *[s[k] for k in RP.SUMMARY_KEYS])))
                self.in_capture = False
            else:
                self.send(RP.build_response(RP.CMD_REC_STOP, b"", status=RP.ST_ERR_STATE))


def with_fake_serial(fn):
    def wrapper():
        real = sys.modules.get("serial")
        mod = types.ModuleType("serial")
        mod.Serial = FakeSerial
        sys.modules["serial"] = mod
        try:
            return fn()
        finally:
            if real is None:
                sys.modules.pop("serial", None)
            else:
                sys.modules["serial"] = real
    wrapper.__name__ = fn.__name__
    return wrapper


# ---------------------------------------------------------------------------
@test
def test_protocol_h_matches_host():
    """Parse protocol.h constants and compare with recorder_proto.py."""
    h = (ROOT / "recording" / "firmware" / "protocol.h").read_text()
    defs = {}
    for line in h.splitlines():
        s = line.strip()
        if s.startswith("#define "):
            parts = s.split()
            if len(parts) >= 3:
                defs[parts[1]] = parts[2].rstrip("uU")
    def val(name):
        return int(defs[name], 0)
    assert val("REC_MAGIC_REQ") == RP.MAGIC_REQ
    assert val("REC_MAGIC_RSP") == RP.MAGIC_RSP
    assert val("REC_PING_MAGIC") == RP.PING_MAGIC
    assert val("REC_FW_VERSION") == RP.FW_VERSION
    assert val("CMD_PING") == RP.CMD_PING
    assert val("CMD_REC_START") == RP.CMD_REC_START
    assert val("CMD_REC_STOP") == RP.CMD_REC_STOP
    assert val("CMD_SAMPLE") == RP.CMD_SAMPLE
    assert val("CMD_REC_SUMMARY") == RP.CMD_REC_SUMMARY
    assert val("CMD_DROP") == RP.CMD_DROP
    assert val("REC_FS") == RP.REC_FS
    assert val("REC_N_CH") == RP.REC_N_CH
    assert val("REC_MAX_DURATION_MS") == RP.REC_MAX_DURATION_MS
    for st in ("OK", "ERR_CRC", "ERR_CMD", "ERR_PARAM", "ERR_STATE"):
        assert val("REC_ST_" + st) == getattr(RP, "ST_" + st)
    return f"{len(defs)} defines checked"


@test
def test_crc16_reference():
    assert RP.crc16_xmodem(b"123456789") == 0x31C3
    return "CRC16-XMODEM('123456789') = 0x31C3"


@test
def test_framing_roundtrip_and_parser():
    req = RP.build_request(RP.CMD_REC_START, struct.pack("<I", 4000))
    assert req[0] == RP.MAGIC_REQ and req[1] == RP.CMD_REC_START
    assert struct.unpack("<H", req[3:5])[0] == 4
    assert struct.unpack("<H", req[-2:])[0] == RP.crc16_xmodem(req[1:-2])
    f1 = RP.build_response(RP.CMD_PING, b"\x01\x02\x03")
    f2 = RP.build_response(RP.CMD_SAMPLE, bytes(range(20)))
    stream = b"\x00\x5a\xff" + f1 + f2  # junk incl. a stray magic before frames
    p = RP.FrameParser()
    frames = []
    for b in stream:  # byte-by-byte
        frames.extend(p.feed(bytes([b])))
    assert [f[0] for f in frames] == [RP.CMD_PING, RP.CMD_SAMPLE], frames
    assert frames[0][2] == b"\x01\x02\x03" and frames[1][2] == bytes(range(20))
    # corrupt CRC is rejected and resyncs to the next frame
    bad = bytearray(f1)
    bad[-1] ^= 0xFF
    p2 = RP.FrameParser()
    out = p2.feed(bytes(bad) + f2)
    assert [f[0] for f in out] == [RP.CMD_SAMPLE] and p2.n_badcrc == 1
    return f"junk={p.n_junk}, badcrc={p2.n_badcrc}"


@test
def test_struct_sizes_and_unpack():
    assert struct.calcsize(RP.PING_FMT) == 20
    assert struct.calcsize(RP.ACK_FMT) == 12
    assert struct.calcsize(RP.SAMPLE_FMT) == 20
    assert struct.calcsize(RP.DROP_FMT) == 8
    assert struct.calcsize(RP.SUMMARY_FMT) == 64
    ping = struct.pack(RP.PING_FMT, RP.PING_MAGIC, 0x0100, 104, 6, 9615, 20261222, 0)
    assert RP.unpack_ping(ping)["fs"] == 104 and RP.unpack_ping(ping)["magic"] == RP.PING_MAGIC
    ack = RP.unpack_ack(struct.pack(RP.ACK_FMT, 4000, 9615, 104, 20261222))
    assert ack["duration_ms"] == 4000 and ack["build_id"] == 20261222
    s = RP.unpack_sample(struct.pack(RP.SAMPLE_FMT, 7, 67305, -1, 2, -3, 4, -5, 8192))
    assert s["seq"] == 7 and s["t_us"] == 67305 and s["counts"] == (-1, 2, -3, 4, -5, 8192)
    sm = make_summary(duration_ms=1234, n_samples=128)
    d = RP.unpack_summary(struct.pack(RP.SUMMARY_FMT, *[sm[k] for k in RP.SUMMARY_KEYS]))
    assert d == sm
    return "5 payload formats OK"


@test
def test_csv_writer_format():
    counts = np.array([[1, 2, 3, 4, 5, 6], [-7, 8, -9, 10, -11, 12]], dtype=np.int16)
    t_us = [1000000, 1009615]
    seq = [0, 1]
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "clip.csv"
        RP.write_recording_csv(p, t_us, seq, counts)
        txt = p.read_text().splitlines()
    assert txt[0] == D.CSV_HEADER
    assert txt[1] == "0.000000,0,1,2,3,4,5,6"
    assert txt[2] == "0.009615,1,-7,8,-9,10,-11,12"
    # roundtrip through the protocol loader
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "clip.csv"
        RP.write_recording_csv(p, t_us, seq, counts)
        arr = D.load_counts(p)
    assert np.array_equal(arr.astype(np.int64), counts.astype(np.int64))
    return "header/time/seq/counts roundtrip via ml/data.py"


@test
def test_validate_gesture_and_idle():
    n = 400
    t_us = np.arange(n, dtype=np.int64) * 9615
    c = synth_signal(n, active=(60, 250), gyro_counts=5000)
    v = RS.validate_clip(c, make_summary(duration_ms=3846, n_samples=n), [], t_us, "circle")
    assert v["verdict"] == "ok", v
    # the 5-sample smoothed mask extends a 190-sample burst by 2 samples each side
    assert v["metrics"]["active_span_samples"] == 194, v["metrics"]
    # no activity -> hard fail
    v2 = RS.validate_clip(synth_signal(n), make_summary(duration_ms=3846, n_samples=n),
                          [], t_us, "circle")
    assert "no_activity" in v2["hard_flags"] and v2["verdict"] == "fail"
    # dropped ticks -> hard fail
    v3 = RS.validate_clip(c, make_summary(duration_ms=3846, n_samples=n, n_dropped=1),
                          [{"seq": 10, "count": 1}], t_us, "circle")
    assert any(f.startswith("dropped_ticks") for f in v3["hard_flags"])
    # saturation -> hard fail
    c4 = c.copy()
    c4[100, 0] = 32767
    v4 = RS.validate_clip(c4, make_summary(duration_ms=3846, n_samples=n), [], t_us, "square")
    assert "saturation" in v4["hard_flags"]
    # short active span -> soft warning only
    c5 = synth_signal(n, active=(100, 150), gyro_counts=5000)
    v5 = RS.validate_clip(c5, make_summary(duration_ms=3846, n_samples=n), [], t_us, "triangle")
    assert v5["verdict"] == "ok" and any(f.startswith("short_gesture") for f in v5["soft_flags"])
    # idle: still -> ok, moving -> fail
    ni = 312
    ti = np.arange(ni, dtype=np.int64) * 9615
    idle = synth_signal(ni)
    vi = RS.validate_clip(idle, make_summary(duration_ms=3000, n_samples=ni), [], ti, "idle")
    assert vi["verdict"] == "ok" and vi["metrics"]["idle_active_frac"] == 0.0
    vi2 = RS.validate_clip(synth_signal(ni, active=(50, 150), gyro_counts=5000),
                           make_summary(duration_ms=3000, n_samples=ni), [], ti, "idle")
    assert vi2["verdict"] == "fail" and any(f.startswith("idle_not_still") for f in vi2["hard_flags"])
    # non-monotonic timestamps -> hard fail
    t_bad = t_us.copy()
    t_bad[10] = t_bad[9]
    v6 = RS.validate_clip(c, make_summary(duration_ms=3846, n_samples=n), [], t_bad, "stroke")
    assert "non_monotonic_timestamps" in v6["hard_flags"]
    return "gesture ok/fail rules, idle rule, saturation, timestamps OK"


@test
def test_accel_scale_conversion():
    # raw board counts at +-8 g (4096 counts/g): 1 g rest = 4096 counts
    raw = np.array([[10, -20, 30, 4000, -4100, 4096],
                    [0, 0, 0, -20000, 32767, -32768],
                    [0, 0, 0, 16384, -16384, 0]], dtype=np.int16)
    out, n_clip = RS.to_dataset_counts(raw, accel_scale=2)
    assert out.dtype == np.int16 and out.shape == raw.shape
    assert np.array_equal(out[:, :3], raw[:, :3])          # gyro untouched
    assert out[0, 3:].tolist() == [8000, -8200, 8192]      # x2, dataset +-4 g scale
    assert out[1, 3:].tolist() == [-32768, 32767, -32768]  # saturated at int16 rail
    assert out[2, 3:].tolist() == [32767, -32768, 0]       # 32768/-32768 clip
    assert n_clip == 2                                     # rows 1 and 2 clipped
    same, n0 = RS.to_dataset_counts(raw, accel_scale=1)
    assert np.array_equal(same, raw) and n0 == 0
    # the converted clip now reads ~1.0 g in the validation (8192 counts/g)
    n = 400
    rest_raw = np.zeros((n, 6), dtype=np.int16)
    rest_raw[:, 3:] = [0, 0, 4096]
    rest_raw[60:250, 0] = 5000
    rest, _ = RS.to_dataset_counts(rest_raw, accel_scale=2)
    v = RS.validate_clip(rest, make_summary(duration_ms=3846, n_samples=n), [],
                         np.arange(n, dtype=np.int64) * 9615, "circle")
    assert abs(v["metrics"]["accel_mean_g"] - 1.0) < 0.01 and v["verdict"] == "ok", v
    # unscaled raw counts would read ~0.5 g and raise a soft warning
    v_raw = RS.validate_clip(rest_raw, make_summary(duration_ms=3846, n_samples=n), [],
                             np.arange(n, dtype=np.int64) * 9615, "circle")
    assert any(f.startswith("accel_mean_g") for f in v_raw["soft_flags"]), v_raw
    return "accel x2 with int16 saturation, gyro unchanged, 1 g rest reads 1.0 g after scaling"


@test
@with_fake_serial
def test_client_ping_and_capture():
    c = RP.RecorderClient("/dev/fake")
    info = c.ping()
    assert info["magic"] == RP.PING_MAGIC and info["fs"] == 104 and info["n_ch"] == 6
    c.ser.board.drop_at = 50
    rec = c.capture(1000)
    assert rec["ack"]["duration_ms"] == 1000
    assert rec["summary"]["n_samples"] == 103 and rec["summary"]["n_dropped"] == 1
    assert len(rec["seq"]) == 103 and len(rec["t_us"]) == 103
    assert rec["counts"].shape == (103, 6) and rec["counts"].dtype == np.int16
    assert rec["drops"] == [{"seq": 50, "count": 1}]
    # tick 50 is missing from the sequence, the rest is contiguous
    assert list(rec["seq"][:50]) == list(range(50)) and list(rec["seq"][50:]) == list(range(51, 104))
    assert rec["t_us"][1] == RP.PERIOD_US
    c.close()
    return f"ping OK; capture: {len(rec['seq'])} samples, 1 announced drop"


@test
@with_fake_serial
def test_client_abort_and_resync():
    c = RP.RecorderClient("/dev/fake")
    # put the board into an interrupted-capture state
    c.ser.board.in_capture = True
    c.ser.rx.extend(RP.build_response(RP.CMD_REC_START, struct.pack(RP.ACK_FMT, 4000, 9615, 104, 1)))
    c.ser.rx.extend(RP.build_response(RP.CMD_SAMPLE, struct.pack(RP.SAMPLE_FMT, 0, 0, 0, 0, 0, 0, 0, 8192)))
    c.abort_capture(timeout=1.0)
    assert c.ser.board.stop_seen is True
    assert len(c._pending) == 0 and len(c.ser.rx) == 0
    # the client is usable afterwards
    assert c.ping()["magic"] == RP.PING_MAGIC
    c.close()
    return "stop sent, stale frames drained, ping OK afterwards"


@test
def test_delete_clips_and_resume_queue():
    labels = ["circle", "square", "triangle", "stroke", "idle"]
    # fresh session queue for 2 clips/class: 10 clips, 2 of each label
    q0, done0 = RS.plan_queue("s1", labels, 2, [])
    assert len(q0) == 10 and all(q0.count(l) == 2 for l in labels) and done0 == {}
    # a normal interrupted session resumes with the remainder of the same queue
    q1, done1 = RS.plan_queue("s1", labels, 2, [{"label": l} for l in q0[:4]])
    assert q1 == q0[4:] and done1 == {l: q0[:4].count(l) for l in set(q0[:4])}
    with tempfile.TemporaryDirectory() as td:
        sd = Path(td) / "session_test"
        log = {"format": "recording_log v1", "user": "test", "sessions": []}
        sess = {"session_id": "s1", "user": "test", "role": "train_pool",
                "target_per_class": 2, "clips": []}
        log["sessions"].append(sess)
        for i, l in enumerate(q0):
            rel = f"{l}/{l}_{q0[:i + 1].count(l):03d}.csv"
            (sd / l).mkdir(parents=True, exist_ok=True)
            (sd / rel).write_text("time,seq\n")
            sess["clips"].append({"file": rel, "label": l, "captured_at": "t", "verdict": "ok"})
        RS.save_log(sd, log)
        # dry run lists the label's clips and changes nothing
        removed, missing = RS.delete_clips(sd, log, sess, labels=["stroke"], dry_run=True)
        assert len(removed) == 2 and not missing and len(sess["clips"]) == 10
        assert all((sd / c["file"]).exists() for c in removed)
        # delete the whole stroke label: CSVs and manifest entries are removed
        removed, missing = RS.delete_clips(sd, log, sess, labels=["stroke"])
        assert len(removed) == 2 and not missing and len(sess["clips"]) == 8
        assert not any((sd / "stroke").glob("stroke_*.csv"))
        reloaded = RS.load_log(sd)
        assert len(reloaded["sessions"][0]["clips"]) == 8
        # the resume queue asks for exactly the 2 missing stroke clips
        q2, done2 = RS.plan_queue("s1", labels, 2, reloaded["sessions"][0]["clips"])
        assert q2 == ["stroke", "stroke"] and done2.get("stroke", 0) == 0
        # delete one specific clip by bare name; unknown name reported as missing
        removed, missing = RS.delete_clips(sd, log, sess,
                                           files=["circle_001.csv", "nope.csv"])
        assert [c["file"] for c in removed] == ["circle/circle_001.csv"]
        assert missing == ["nope.csv"] and len(sess["clips"]) == 7
        assert not (sd / "circle" / "circle_001.csv").exists()
        # queue refills 1 circle + 2 strokes, --labels stroke only asks for strokes
        q3, _ = RS.plan_queue("s1", labels, 2, sess["clips"])
        assert q3.count("stroke") == 2 and q3.count("circle") == 1 and len(q3) == 3
        q4, _ = RS.plan_queue("s1", ["stroke"], 2, sess["clips"])
        assert q4 == ["stroke", "stroke"]
        # next free index after deletion restarts at 1 for the emptied label
        assert RS.next_index(sd, "stroke") == 1
        assert RS.next_index(sd, "circle") == 3  # circle_002 still there, next is 003
    return "delete by label/file (dry-run, CSV+manifest), resume queue refills exact deficits"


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
    (RESULTS_DIR / "tests.json").write_text(json.dumps(out, indent=2))
    print(f"\n{sum(r['passed'] for r in results)}/{len(results)} tests passed")
    sys.exit(0 if out["passed"] else 1)


if __name__ == "__main__":
    main()
