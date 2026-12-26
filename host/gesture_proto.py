"""Host-side UART protocol definitions for the Phase 3 gesture firmware.

Mirrors vitis/firmware/gesture_proto.h exactly (framing reused from the recorder):
  [magic u8][cmd u8][status u8][len u16 LE][payload len bytes][crc16 u16 LE]
magic 0xA5 host->board request, 0x5A board->host frame; CRC-16/XMODEM over
cmd,status,len_lo,len_hi,payload.  All multi-byte fields are little-endian.

Pure Python (no pyserial needed) so it can be unit-tested without a board.
"""
from __future__ import annotations

import struct
from typing import List

import numpy as np

# ---------------------------------------------------------------- framing
MAGIC_REQ = 0xA5
MAGIC_RSP = 0x5A
PING_MAGIC = 0x31534547          # "GES1" little-endian
FW_VERSION = 0x0100
BUILD_ID = 20261224

ST_OK = 0
ST_ERR_CRC = 1
ST_ERR_CMD = 2
ST_ERR_PARAM = 3
ST_ERR_STATE = 4
ST_NAMES = {0: "OK", 1: "ERR_CRC", 2: "ERR_CMD", 3: "ERR_PARAM", 4: "ERR_STATE"}

CMD_PING = 0x01
CMD_INFO = 0x02
CMD_STATUS = 0x03
CMD_STATUS_CLEAR = 0x04
CMD_SCRATCH = 0x05
CMD_CTRL = 0x06
CMD_DATAPATH_RESET = 0x07
CMD_RING_READ = 0x10
CMD_MAILBOX_PUSH = 0x20
CMD_FILTER_CTRL = 0x21
CMD_DEBUG_CFG = 0x22
CMD_DIRECT_INFER = 0x30
CMD_START_LIVE = 0x40
CMD_LIVE_PRED = 0x41
CMD_LIVE_SUMMARY = 0x42
CMD_STOP_LIVE = 0x43
CMD_START_REPLAY = 0x50
CMD_STOP_REPLAY = 0x51

# variant encoding
VARIANT_BASE = 0x47530000
MODEL_CNN = 0
MODEL_SNN = 1
FILTER_RAW = 0
FILTER_FIR = 1
FILTER_IIR = 2
SOURCE_LIVE = 0
SOURCE_REPLAY = 1
MODELS = ("cnn", "snn")
FILTERS = ("raw", "fir", "iir")
SOURCES = ("live", "replay")
CLASS_NAMES = ("circle", "idle", "square", "stroke", "triangle")

# PL register offsets and bits
REG_VARIANT_ID = 0x00
REG_CTRL = 0x04
REG_STATUS = 0x08
REG_STATUS_CLEAR = 0x0C
REG_MBOX_W0 = 0x10
REG_MBOX_W1 = 0x14
REG_MBOX_W2 = 0x18
REG_MBOX_PUSH = 0x1C
REG_SRC_COUNT = 0x20
REG_SRC_DROP_COUNT = 0x24
REG_FILTER_BUSY_CYCLES = 0x28
REG_FILTER_LAST_LATENCY = 0x2C
REG_FILTER_OUT_COUNT = 0x30
REG_FILTER_ERR_COUNT = 0x34
REG_RING0_WRITE_COUNT = 0x38
REG_RING1_WRITE_COUNT = 0x3C
REG_RING0_WRAP_COUNT = 0x40
REG_RING1_WRAP_COUNT = 0x44
REG_DEBUG_CFG = 0x48
REG_SCRATCH = 0x4C
STATUS_WORDS = 20

CTRL_SRC_EN = 0x01
CTRL_FILTER_EN = 0x02
CTRL_FILTER_WARM = 0x04
CTRL_FILTER_RESET = 0x08
CTRL_DATAPATH_RESET = 0x10
CTRL_RING_STALL = 0x20
CTRL_RW_MASK = 0x27

STATUS_BITS = {
    "src_ready": 0,
    "filter_busy": 1,
    "filter_warm_done": 2,
    "framing_error": 3,
    "live_fifo_empty": 4,
    "live_overflow": 5,
    "live_cfg_done": 6,
    "live_timeout": 7,
    "ring_stall": 8,
    "mbox_ready": 9,
    "mbox_overflow": 10,
    "live_busy": 11,
}

WINDOW = 150
HOP = 25
N_CH = 6
RING_DEPTH = 1024
RING_SLOT_BYTES = 16
RING_READ_MAX = 128
MAX_PUSH_SAMPLES = 128
MAX_DIRECT_REPEATS = 16
INPUT_WIN_BASE = 0x40000100
INPUT_WIN_BYTES = 1800
INPUT_WIN_WORDS = 450
GUARD_WORDS = 64

T_UART_RX = 0
T_RING_READ = 1
T_WIN_PREP = 2
T_INPUT_WRITE = 3
T_CORE_EXEC = 4
T_RESULT_READ = 5
T_UART_TX = 6
T_TOTAL = 7
TIMING_NAMES = ("uart_rx", "ring_read", "win_prep", "input_write",
                "core_exec", "result_read", "uart_tx", "total")

FLAG_GUARD_BEFORE = 0x01
FLAG_GUARD_AFTER = 0x02
FLAG_WINDOW_MODIFIED = 0x04
FLAG_CORE_TIMEOUT = 0x08
FLAG_PRED_VLD_MISSING = 0x10

STOP_DURATION = 0
STOP_MAX_WINDOWS = 1
STOP_HOST = 2

LIVE_FLAG_INCLUDE_WIN = 0x01
LIVE_FLAG_WARM = 0x02
LIVE_FLAG_FILTER_EN = 0x04
REPLAY_FLAG_WARM = 0x01
REPLAY_FLAG_FILTER_EN = 0x02

# ---------------------------------------------------------------- structs
PING_FMT = "<IHHHHII"
INFO_FMT = "<12I32s"
RW_FMT = "<2I"
RESULT_FMT = "<IIi5i4i50H8II"
ACK_FMT = "<8I"
LIVE_START_FMT = "<4I"
REPLAY_START_FMT = "<4I"
SUMMARY_FMT = "<24I"
LIVE_PRED_FMT = "<8I"
RING_REQ_FMT = "<3I"
RING_RSP_FMT = "<6I"
SAMPLE_FMT = "<I6h"
DIRECT_REQ_FMT = "<I900h"
MB_SAMPLE_FMT = "<6h"
MBOX_RSP_FMT = "<16I"
REPLAY_HDR_FMT = "<4I"
REPLAY_HDR_SKIP = 0x5A000000  # not used; placeholder to keep layout clear
REPLAY_RECORD_BYTES = 2000

INFO_KEYS = [
    "variant_id", "model", "filter", "source", "window", "hop", "input_f",
    "has_ring1", "has_filter", "has_live", "fw_version", "reserved", "project",
]
RESULT_KEYS = [
    "variant_id", "model", "pred", "logits", "activity", "enc", "timing", "flags",
]
SUMMARY_KEYS = [
    "variant_id", "duration_ms", "elapsed_ms", "stop_reason",
    "n_samples_written", "n_samples_read", "n_missing", "n_pending_unread",
    "n_gap_events", "n_windows_used", "n_windows_rejected", "n_predictions",
    "ring0_wrap_count", "ring1_wrap_count", "ring1_write_count", "src_count",
    "src_drop_count", "filter_out_count", "filter_err_count", "status_final",
    "ctrl_final", "first_seq_read", "last_seq_read", "reserved",
]
LIVE_PRED_KEYS = [
    "variant_id", "model", "filter", "source", "window_index",
    "window_start_seq", "t_us", "window_bytes", "result",
]
RING_RSP_KEYS = ["ring", "start_seq", "count", "valid_count", "write_count", "wrap_count"]
MB_RSP_KEYS = [
    "n_accepted", "n_predictions", "src_count", "ring0_write_count",
    "ring0_wrap_count", "src_drop_count", "filter_out_count", "status",
    "total_windows_used", "total_windows_rejected", "total_samples_read",
    "total_missing", "total_gap_events", "pending_unread", "record_bytes",
    "reserved",
]
REPLAY_HDR_KEYS = ["window_index", "window_start_seq", "t_us", "flags", "result"]

assert struct.calcsize(PING_FMT) == 20
assert struct.calcsize(INFO_FMT) == 80
assert struct.calcsize(RW_FMT) == 8
assert struct.calcsize(RESULT_FMT) == 184
assert struct.calcsize(ACK_FMT) == 32
assert struct.calcsize(LIVE_START_FMT) == 16
assert struct.calcsize(REPLAY_START_FMT) == 16
assert struct.calcsize(SUMMARY_FMT) == 96
assert struct.calcsize(LIVE_PRED_FMT) == 32
assert struct.calcsize(LIVE_PRED_FMT) + struct.calcsize(RESULT_FMT) == 216
assert struct.calcsize(RING_REQ_FMT) == 12
assert struct.calcsize(RING_RSP_FMT) == 24
assert struct.calcsize(SAMPLE_FMT) == 16
assert struct.calcsize(DIRECT_REQ_FMT) == 1804
assert struct.calcsize(MB_SAMPLE_FMT) == 12
assert struct.calcsize(MBOX_RSP_FMT) == 64
assert struct.calcsize(REPLAY_HDR_FMT) + struct.calcsize(RESULT_FMT) == 200


class GestureProtocolError(RuntimeError):
    pass


# ---------------------------------------------------------------- helpers
def variant_id(model: str, filter_: str, source: str) -> int:
    mi = {"cnn": 0, "snn": 1}[model]
    fi = {"raw": 0, "fir": 1, "iir": 2}[filter_]
    si = {"live": 0, "replay": 1}[source]
    return VARIANT_BASE | (si << 4) | (fi << 2) | mi


def parse_variant_id(vid: int) -> dict:
    return {
        "variant_id": vid,
        "model": MODELS[vid & 0x3] if (vid & 0x3) < 2 else f"unknown({vid & 3})",
        "filter": FILTERS[(vid >> 2) & 0x3] if ((vid >> 2) & 0x3) < 3 else f"unknown({(vid >> 2) & 3})",
        "source": SOURCES[(vid >> 4) & 0x1],
        "base_ok": (vid & 0xFFFF0000) == VARIANT_BASE and (vid & 0xFFE0) == 0
        and (vid & 0x3) < 2 and ((vid >> 2) & 0x3) < 3,
    }


def project_name(model: str, filter_: str, source: str) -> str:
    return f"gesture_{model}_{filter_}_{source}"


def crc16_xmodem(data: bytes, crc: int = 0) -> int:
    for b in data:
        crc ^= b << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) & 0xFFFF if (crc & 0x8000) else (crc << 1) & 0xFFFF
    return crc


def build_request(cmd: int, payload: bytes = b"") -> bytes:
    if len(payload) > 0xFFFF:
        raise ValueError("payload too long")
    hdr = struct.pack("<BBH", cmd, 0, len(payload))
    crc = crc16_xmodem(hdr + payload)
    return bytes([MAGIC_REQ]) + hdr + payload + struct.pack("<H", crc)


def build_response(cmd: int, payload: bytes = b"", status: int = 0) -> bytes:
    hdr = struct.pack("<BBH", cmd, status, len(payload))
    crc = crc16_xmodem(hdr + payload)
    return bytes([MAGIC_RSP]) + hdr + payload + struct.pack("<H", crc)


class FrameParser:
    """Incremental parser for board->host frames (bytes in, frames out)."""

    def __init__(self):
        self.buf = bytearray()
        self.n_junk = 0
        self.n_badcrc = 0

    def feed(self, data: bytes) -> List[tuple]:
        self.buf.extend(data)
        out = []
        while True:
            idx = self.buf.find(bytes([MAGIC_RSP]))
            if idx < 0:
                self.n_junk += len(self.buf)
                self.buf.clear()
                break
            if idx > 0:
                self.n_junk += idx
                del self.buf[:idx]
            if len(self.buf) < 5:
                break
            cmd, status, plen = struct.unpack("<BBH", self.buf[1:5])
            need = 5 + plen + 2
            if len(self.buf) < need:
                break
            payload = bytes(self.buf[5:5 + plen])
            crc = struct.unpack("<H", self.buf[5 + plen:7 + plen])[0]
            if crc != crc16_xmodem(self.buf[1:5 + plen]):
                self.n_badcrc += 1
                del self.buf[:1]
                continue
            del self.buf[:need]
            out.append((cmd, status, payload))
        return out


# --------------------------------------------------------------- unpack
def unpack_ping(p: bytes) -> dict:
    v = struct.unpack(PING_FMT, p)
    return dict(zip(["magic", "version", "fs", "n_ch", "period_us",
                     "build_id", "features"], v))


def unpack_info(p: bytes) -> dict:
    v = struct.unpack(INFO_FMT, p)
    d = dict(zip(INFO_KEYS[:12], v[:12]))
    d["project"] = v[12].split(b"\x00", 1)[0].decode("ascii", "replace")
    return d


def unpack_rw(p: bytes) -> dict:
    return dict(zip(["value", "status"], struct.unpack(RW_FMT, p)))


def unpack_result(p: bytes) -> dict:
    if len(p) != 184:
        raise GestureProtocolError(f"result payload size {len(p)} != 184")
    v = struct.unpack(RESULT_FMT, p)
    res = {
        "variant_id": v[0], "model": v[1], "pred": v[2],
        "logits": list(v[3:8]), "activity": list(v[8:12]),
        "enc": list(v[12:62]), "timing": list(v[62:70]), "flags": v[70],
    }
    res["timing_named"] = dict(zip(TIMING_NAMES, res["timing"]))
    return res


def pack_result(d: dict) -> bytes:
    """Inverse of unpack_result, for tests/mock boards."""
    timing = d.get("timing", [0] * 8)
    return struct.pack(
        RESULT_FMT, d["variant_id"], d["model"], d["pred"],
        *d.get("logits", [0] * 5), *d.get("activity", [0] * 4),
        *d.get("enc", [0] * 50), *timing, d.get("flags", 0),
    )


def unpack_ack(p: bytes) -> dict:
    v = struct.unpack(ACK_FMT, p)
    return dict(zip(["variant_id", "model", "filter", "source", "flags",
                     "window", "hop", "input_f"], v))


def unpack_summary(p: bytes) -> dict:
    if len(p) != 96:
        raise GestureProtocolError(f"summary payload size {len(p)} != 96")
    d = dict(zip(SUMMARY_KEYS, struct.unpack(SUMMARY_FMT, p)))
    return d


def pack_summary(d: dict) -> bytes:
    vals = [int(d.get(k, 0)) for k in SUMMARY_KEYS]
    return struct.pack(SUMMARY_FMT, *vals)


def pack_live_start(duration_ms: int, max_windows: int = 0, flags: int = 0,
                    reserved: int = 0) -> bytes:
    return struct.pack(LIVE_START_FMT, duration_ms, max_windows, flags, reserved)


def pack_replay_start(flags: int = 0, reserved0: int = 0, reserved1: int = 0,
                      reserved2: int = 0) -> bytes:
    return struct.pack(REPLAY_START_FMT, flags, reserved0, reserved1, reserved2)


def unpack_live_pred(p: bytes) -> dict:
    if len(p) < 216:
        raise GestureProtocolError(f"live_pred payload too short: {len(p)}")
    h = struct.unpack(LIVE_PRED_FMT, p[:32])
    d = dict(zip(LIVE_PRED_KEYS[:8], h))
    d["result"] = unpack_result(p[32:216])
    win_bytes = d["window_bytes"]
    if win_bytes:
        qbytes = p[216:216 + win_bytes]
        if len(qbytes) != win_bytes or win_bytes % 2:
            raise GestureProtocolError("live_pred window bytes malformed")
        d["q"] = np.frombuffer(qbytes, dtype="<i2").reshape(N_CH, WINDOW).copy()
    else:
        d["q"] = None
    return d


def pack_live_pred(d: dict, q_cm: np.ndarray | None = None) -> bytes:
    head = struct.pack(
        LIVE_PRED_FMT, d["variant_id"], d["model"], d["filter"], d["source"],
        d["window_index"], d["window_start_seq"], d["t_us"], d["window_bytes"],
    )
    body = pack_result(d["result"])
    if d["window_bytes"]:
        q = np.asarray(q_cm)
        if q.shape != (N_CH, WINDOW):
            raise ValueError("q_cm shape")
        body += q.astype("<i2").tobytes()
    return head + body


def pack_ring_req(ring: int, start_seq: int, count: int) -> bytes:
    return struct.pack(RING_REQ_FMT, ring, start_seq, count)


def unpack_ring_rsp(p: bytes) -> dict:
    if len(p) < 24:
        raise GestureProtocolError("ring_read response too short")
    h = struct.unpack(RING_RSP_FMT, p[:24])
    d = dict(zip(RING_RSP_KEYS, h))
    cnt = d["count"]
    if len(p) != 24 + cnt * 16:
        raise GestureProtocolError("ring_read response length mismatch")
    samples = []
    for i in range(cnt):
        seq, *ch = struct.unpack(SAMPLE_FMT, p[24 + 16 * i:24 + 16 * (i + 1)])
        samples.append({"seq": seq, "ch": tuple(ch)})
    d["samples"] = samples
    return d


def unpack_rw_dummy(p: bytes) -> dict:
    return unpack_rw(p)


def pack_direct_req(q_cm: np.ndarray, repeats: int = 1) -> bytes:
    q = np.asarray(q_cm)
    if q.shape != (N_CH, WINDOW):
        raise ValueError(f"q_cm must have shape {(N_CH, WINDOW)}")
    return struct.pack("<I", repeats) + q.astype("<i2").reshape(-1).tobytes()


def unpack_direct_rsp(p: bytes) -> List[dict]:
    if len(p) == 0 or len(p) % 184:
        raise GestureProtocolError(f"direct_infer response length {len(p)} not multiple of 184")
    return [unpack_result(p[i:i + 184]) for i in range(0, len(p), 184)]


def pack_mb_samples(samples) -> bytes:
    arr = np.asarray(samples, dtype=np.int16)
    if arr.ndim != 2 or arr.shape[1] != 6:
        raise ValueError("samples must be (N, 6)")
    return arr.astype("<i2").tobytes()


def unpack_mb_samples(p: bytes) -> np.ndarray:
    if len(p) % 12:
        raise GestureProtocolError("mailbox sample payload not multiple of 12")
    n = len(p) // 12
    if n == 0:
        return np.zeros((0, 6), dtype=np.int16)
    return np.frombuffer(p, dtype="<i2").reshape(n, 6).copy()


def unpack_mbox_rsp(p: bytes) -> dict:
    if len(p) < 64:
        raise GestureProtocolError("mailbox_push response too short")
    h = struct.unpack(MBOX_RSP_FMT, p[:64])
    d = dict(zip(MB_RSP_KEYS, h))
    rec_bytes = d["record_bytes"] or REPLAY_RECORD_BYTES
    need = 64 + d["n_predictions"] * rec_bytes
    if len(p) != need:
        raise GestureProtocolError(
            f"mailbox_push response len {len(p)} != {need} for {d['n_predictions']} predictions")
    records = []
    off = 64
    for _ in range(d["n_predictions"]):
        hv = struct.unpack(REPLAY_HDR_FMT, p[off:off + 16])
        rec = dict(zip(REPLAY_HDR_KEYS[:4], hv))
        rec["result"] = unpack_result(p[off + 16:off + 200])
        qbytes = p[off + 200:off + 200 + 1800]
        rec["q"] = np.frombuffer(qbytes, dtype="<i2").reshape(N_CH, WINDOW).copy()
        records.append(rec)
        off += rec_bytes
    d["records"] = records
    return d


def pack_mbox_rsp(d: dict, records: List[dict] | None = None) -> bytes:
    records = records or []
    dd = dict(d)
    dd["n_predictions"] = len(records)
    dd.setdefault("record_bytes", 2000)
    head = struct.pack(MBOX_RSP_FMT, *[int(dd.get(k, 0)) for k in MB_RSP_KEYS])
    body = bytearray()
    for rec in records:
        res = rec["result"]
        body += struct.pack(REPLAY_HDR_FMT, rec["window_index"], rec["window_start_seq"],
                            rec["t_us"], rec.get("flags", 0))
        body += pack_result(res)
        q = np.asarray(rec.get("q", np.zeros((N_CH, WINDOW), dtype=np.int16)))
        body += q.astype("<i2").tobytes()
    return head + bytes(body)


def decode_status_image(words: List[int]) -> dict:
    """Decode the 20-word CMD_STATUS raw register image into named fields."""
    names = [
        "variant_id", "ctrl", "status", "status_clear", "mbox_w0", "mbox_w1",
        "mbox_w2", "mbox_push", "src_count", "src_drop_count",
        "filter_busy_cycles", "filter_last_latency", "filter_out_count",
        "filter_err_count", "ring0_write_count", "ring1_write_count",
        "ring0_wrap_count", "ring1_wrap_count", "debug_cfg", "scratch",
    ]
    d = dict(zip(names, words))
    st = d["status"]
    d["status_bits"] = {k: bool((st >> b) & 1) for k, b in STATUS_BITS.items()}
    return d
