"""Host-side client for the PYNQ-Z2 IMU recorder firmware (substep 1.2.1).

Implements the UART binary protocol in ``recording/firmware/protocol.h``
(921600 baud, 8N1).  Frame::

    [magic u8][cmd u8][status u8][len u16 LE][payload][crc16 u16 LE]

magic 0xA5 host->board request, 0x5A board->host response; CRC16-XMODEM over
cmd,status,len,payload.  A capture is: CMD_REC_START{duration_ms} ->
(ack) CMD_REC_START -> CMD_SAMPLE* / CMD_DROP* -> CMD_REC_SUMMARY.  An
optional CMD_REC_STOP (empty payload) during the capture ends it early and is
acknowledged by the summary with stop_reason=1.

Only pyserial + numpy are required for the serial client; the framing helpers
(``crc16_xmodem``, ``build_request``, ``FrameParser``, ``unpack_*``) are pure
Python so they can be unit-tested without a board.
"""
from __future__ import annotations

import os
import struct
import time
from typing import Iterable, List, Optional

import numpy as np

# ---------------------------------------------------------------- constants
MAGIC_REQ = 0xA5
MAGIC_RSP = 0x5A
PING_MAGIC = 0x31434552          # "REC1" little-endian
FW_VERSION = 0x0100

ST_OK = 0
ST_ERR_CRC = 1
ST_ERR_CMD = 2
ST_ERR_PARAM = 3
ST_ERR_STATE = 4
ST_NAMES = {0: "OK", 1: "ERR_CRC", 2: "ERR_CMD", 3: "ERR_PARAM", 4: "ERR_STATE"}

CMD_PING = 0x01
CMD_REC_START = 0x10
CMD_REC_STOP = 0x11
CMD_SAMPLE = 0x30
CMD_REC_SUMMARY = 0x31
CMD_DROP = 0x32

REC_FS = 104
REC_N_CH = 6
REC_MAX_DURATION_MS = 600000
PERIOD_US = 1000000 // REC_FS       # 9615 us nominal

STOP_DURATION = 0
STOP_HOST = 1

# ------------------------------------------------------------- structs
PING_FMT = "<IHHHHII"      # magic version fs n_ch period_us build_id features
ACK_FMT = "<IHHI"          # duration_ms period_us fs build_id
SAMPLE_FMT = "<II6h"       # seq t_us gx gy gz ax ay az
DROP_FMT = "<II"           # seq count
SUMMARY_FMT = "<16I"
SUMMARY_KEYS = [
    "duration_ms", "stop_reason", "n_ticks", "n_samples", "n_dropped",
    "n_poll_timeouts", "n_skipped_ticks", "n_overruns", "n_sched_late",
    "max_late_us", "mean_period_us", "min_period_us", "max_period_us",
    "n_period_pairs", "elapsed_ms", "reserved",
]
assert struct.calcsize(PING_FMT) == 20
assert struct.calcsize(ACK_FMT) == 12
assert struct.calcsize(SAMPLE_FMT) == 20
assert struct.calcsize(DROP_FMT) == 8
assert struct.calcsize(SUMMARY_FMT) == 64


class RecorderError(RuntimeError):
    pass


# ---------------------------------------------------------------- framing
def crc16_xmodem(data: bytes, crc: int = 0) -> int:
    for b in data:
        crc ^= b << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) & 0xFFFF if (crc & 0x8000) else (crc << 1) & 0xFFFF
    return crc


def build_request(cmd: int, payload: bytes = b"") -> bytes:
    """Host->board request frame (magic 0xA5)."""
    if len(payload) > 0xFFFF:
        raise ValueError("payload too long")
    hdr = struct.pack("<BBH", cmd, 0, len(payload))
    crc = crc16_xmodem(hdr + payload)
    return bytes([MAGIC_REQ]) + hdr + payload + struct.pack("<H", crc)


def build_response(cmd: int, payload: bytes = b"", status: int = 0) -> bytes:
    """Board->host frame (magic 0x5A), for tests/mocks."""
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
        """Add received bytes; return a list of (cmd, status, payload)."""
        self.buf.extend(data)
        out = []
        while True:
            idx = self.buf.find(bytes([MAGIC_RSP]))
            if idx < 0:
                # keep a possible partial? cannot be a frame start -> drop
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


# ------------------------------------------------------------------ unpack
def unpack_ping(p: bytes) -> dict:
    v = struct.unpack(PING_FMT, p)
    return dict(zip(["magic", "version", "fs", "n_ch", "period_us",
                     "build_id", "features"], v))


def unpack_ack(p: bytes) -> dict:
    v = struct.unpack(ACK_FMT, p)
    return dict(zip(["duration_ms", "period_us", "fs", "build_id"], v))


def unpack_sample(p: bytes) -> dict:
    v = struct.unpack(SAMPLE_FMT, p)
    return {"seq": v[0], "t_us": v[1],
            "counts": (v[2], v[3], v[4], v[5], v[6], v[7])}


def unpack_drop(p: bytes) -> dict:
    v = struct.unpack(DROP_FMT, p)
    return {"seq": v[0], "count": v[1]}


def unpack_summary(p: bytes) -> dict:
    return dict(zip(SUMMARY_KEYS, struct.unpack(SUMMARY_FMT, p)))


# ------------------------------------------------------------------ client
def default_port() -> str:
    return os.environ.get("REC_PORT", "/dev/ttyUSB1")


class RecorderClient:
    """Serial client for the recorder firmware.  Use as a context manager."""

    def __init__(self, port: Optional[str] = None, baud: int = 921600,
                 timeout: float = 2.0):
        import serial  # imported lazily so the framing helpers work without pyserial
        self.port = port or default_port()
        self.baud = baud
        self.timeout = timeout
        self.ser = serial.Serial(port=self.port, baudrate=baud, bytesize=8,
                                 parity="N", stopbits=1, timeout=0.02,
                                 write_timeout=5.0)
        self.ser.reset_input_buffer()
        self.parser = FrameParser()
        self._pending = []

    def close(self):
        try:
            self.ser.close()
        except Exception:
            pass

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()

    # ---- low level -------------------------------------------------------
    def send(self, cmd: int, payload: bytes = b""):
        self.ser.write(build_request(cmd, payload))
        self.ser.flush()

    def read_frame(self, timeout: Optional[float] = None):
        """Next valid (cmd, status, payload) frame.  Raises TimeoutError."""
        tmo = self.timeout if timeout is None else timeout
        deadline = time.monotonic() + tmo
        while True:
            frames = self.parser.feed(b"")
            if frames:
                self._pending.extend(frames[1:])
                return frames[0]
            if time.monotonic() > deadline:
                raise TimeoutError("UART read timeout")
            chunk = self.ser.read(4096)
            if chunk:
                frames = self.parser.feed(chunk)
                if frames:
                    self._pending.extend(frames[1:])
                    return frames[0]

    def _next_frame(self, timeout: Optional[float] = None):
        if self._pending:
            return self._pending.pop(0)
        return self.read_frame(timeout)

    def _resync_input(self):
        """Forget buffered input bytes/frames before a new request."""
        self._pending = []
        self.parser = FrameParser()
        try:
            self.ser.reset_input_buffer()
        except Exception:
            pass

    def abort_capture(self, timeout: float = 3.0):
        """Stop an in-progress capture and discard frames until its summary."""
        try:
            self.stop()
        except Exception:
            return
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                rcmd, _status, _rpay = self._next_frame(max(0.05, deadline - time.monotonic()))
            except TimeoutError:
                break
            if rcmd == CMD_REC_SUMMARY:
                break
        self._resync_input()

    def transact(self, cmd: int, payload: bytes = b"",
                 timeout: Optional[float] = None):
        self.send(cmd, payload)
        rcmd, status, rpay = self._next_frame(timeout)
        if rcmd != cmd:
            raise RecorderError(f"unexpected response cmd 0x{rcmd:02x} for 0x{cmd:02x}")
        if status != ST_OK:
            raise RecorderError(f"cmd 0x{cmd:02x} failed: {ST_NAMES.get(status, status)}")
        return rpay

    # ---- commands --------------------------------------------------------
    def ping(self, timeout: float = 1.0) -> dict:
        info = unpack_ping(self.transact(CMD_PING, b"", timeout))
        if info["magic"] != PING_MAGIC:
            raise RecorderError(f"bad ping magic 0x{info['magic']:08x}")
        return info

    def stop(self):
        self.send(CMD_REC_STOP, b"")

    def capture(self, duration_ms: int, on_sample=None, on_ack=None,
                stop_after_s: Optional[float] = None,
                timeout: float = 5.0) -> dict:
        """Run one capture of ``duration_ms`` and return the recording.

        Returns a dict with keys:
          ack      : firmware ack (duration_ms, period_us, fs, build_id)
          summary  : accounting counters (see SUMMARY_KEYS)
          seq      : uint32 (n,) tick index per captured sample
          t_us     : uint32 (n,) PS timer timestamp relative to capture start
          counts   : int16 (n, 6) raw counts in CSV channel order gx,gy,gz,ax,ay,az
          drops    : list of {seq, count} gap announcements
        ``on_ack()`` is called when the firmware acknowledgement arrives (the
        capture has started at that instant), ``on_sample(sample_dict)`` for
        each sample (used to print live progress).  ``stop_after_s`` sends
        CMD_REC_STOP after that many seconds of captured data (wall clock,
        approximate).
        """
        if not (1 <= duration_ms <= REC_MAX_DURATION_MS):
            raise ValueError("duration_ms out of range")
        self._resync_input()
        self.send(CMD_REC_START, struct.pack("<I", int(duration_ms)))
        ack = None
        summary = None
        seqs: List[int] = []
        ts: List[int] = []
        cnts: List[tuple] = []
        drops: List[dict] = []
        t0 = time.monotonic()
        stop_sent = False
        while summary is None:
            # choose a read timeout: short while streaming so we can check stop_after_s
            rcmd, status, rpay = self._next_frame(0.1 if (stop_after_s and not stop_sent) else timeout)
            if rcmd == CMD_REC_START:
                if status != ST_OK:
                    raise RecorderError(f"rec start failed: {ST_NAMES.get(status, status)}")
                ack = unpack_ack(rpay)
                t0 = time.monotonic()
                if on_ack:
                    on_ack()
            elif rcmd == CMD_SAMPLE:
                if len(rpay) != 20:
                    raise RecorderError("bad SAMPLE length")
                s = unpack_sample(rpay)
                seqs.append(s["seq"])
                ts.append(s["t_us"])
                cnts.append(s["counts"])
                if on_sample:
                    on_sample(s)
            elif rcmd == CMD_DROP:
                if len(rpay) != 8:
                    raise RecorderError("bad DROP length")
                drops.append(unpack_drop(rpay))
            elif rcmd == CMD_REC_SUMMARY:
                if status != ST_OK:
                    raise RecorderError(f"rec summary error: {ST_NAMES.get(status, status)}")
                summary = unpack_summary(rpay)
            # ignore other frames
            if (stop_after_s is not None and not stop_sent and ack is not None
                    and time.monotonic() - t0 >= stop_after_s):
                self.stop()
                stop_sent = True
        counts = np.array(cnts, dtype=np.int16).reshape(-1, 6)
        return {
            "ack": ack,
            "summary": summary,
            "seq": np.array(seqs, dtype=np.uint32),
            "t_us": np.array(ts, dtype=np.uint32),
            "counts": counts,
            "drops": drops,
        }


def write_recording_csv(path, t_us: Iterable[int], seq: Iterable[int],
                        counts: np.ndarray) -> None:
    """Write a recording in the converted-dataset CSV format.

    Header ``time,seq,gx,gy,gz,ax,ay,az``; time in seconds (6 decimals)
    relative to the first sample; seq = firmware tick index; counts raw int16.
    """
    counts = np.asarray(counts, dtype=np.int16)
    t_us = np.asarray(list(t_us), dtype=np.int64)
    seq = np.asarray(list(seq), dtype=np.int64)
    if counts.shape[0] != t_us.shape[0] or counts.shape[0] != seq.shape[0]:
        raise ValueError("length mismatch")
    if counts.shape[0] == 0:
        raise ValueError("empty recording")
    t0 = int(t_us[0])
    lines = ["time,seq,gx,gy,gz,ax,ay,az"]
    for i in range(counts.shape[0]):
        c = counts[i]
        lines.append(f"{(int(t_us[i]) - t0) / 1e6:.6f},{int(seq[i])},"
                     f"{int(c[0])},{int(c[1])},{int(c[2])},"
                     f"{int(c[3])},{int(c[4])},{int(c[5])}")
    with open(path, "w", newline="\n") as fh:
        fh.write("\n".join(lines) + "\n")


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description="Ping the recorder firmware over UART")
    ap.add_argument("--port", default=default_port())
    ap.add_argument("--baud", type=int, default=921600)
    a = ap.parse_args()
    with RecorderClient(a.port, a.baud) as c:
        info = c.ping()
        for k, v in info.items():
            print(f"{k:12s} {hex(v) if k == 'magic' else v}")
