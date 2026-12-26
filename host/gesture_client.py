"""Serial host client for the Phase 3 gesture firmware.

Use as a context manager:

    with GestureClient("/dev/ttyUSB1") as g:
        print(g.ping())
        print(g.info())
        res = g.direct_infer(q_cm, repeats=2)

Methods cover live streaming, replay mailboxes, ring reads, direct vector
mode and raw PL register commands.  Protocol constants and struct codecs live
in host/gesture_proto.py.
"""
from __future__ import annotations

import os
import time
from typing import Optional

import numpy as np

import gesture_proto as GP


class GestureError(RuntimeError):
    pass


class GestureStatusError(GestureError):
    def __init__(self, cmd: int, status: int, payload: bytes = b""):
        self.cmd = cmd
        self.status = status
        self.payload = payload
        name = GP.ST_NAMES.get(status, f"status({status})")
        super().__init__(f"cmd 0x{cmd:02x} returned {name} (status={status})")


def default_port() -> str:
    return os.environ.get("GESTURE_PORT", "/dev/ttyUSB1")


def live_flags(include_window: bool = False, warm: bool = False,
               filter_en: bool = False) -> int:
    return ((GP.LIVE_FLAG_INCLUDE_WIN if include_window else 0)
            | (GP.LIVE_FLAG_WARM if warm else 0)
            | (GP.LIVE_FLAG_FILTER_EN if filter_en else 0))


def replay_flags(warm: bool = False, filter_en: bool = False) -> int:
    return ((GP.REPLAY_FLAG_WARM if warm else 0)
            | (GP.REPLAY_FLAG_FILTER_EN if filter_en else 0))


def normalize_q_cm(q_cm) -> np.ndarray:
    q = np.asarray(q_cm)
    if q.shape == (900,):
        q = q.reshape(GP.N_CH, GP.WINDOW)
    if q.shape != (GP.N_CH, GP.WINDOW):
        raise ValueError(f"q_cm shape {q.shape} != (6, 150)")
    return q.astype(np.int16)


class GestureClient:
    def __init__(self, port: Optional[str] = None, baud: int = 921600,
                 timeout: float = 2.0):
        import serial
        self.port = port or default_port()
        self.baud = baud
        self.timeout = timeout
        self.ser = serial.Serial(port=self.port, baudrate=baud, bytesize=8,
                                 parity="N", stopbits=1, timeout=0.02,
                                 write_timeout=5.0)
        self.ser.reset_input_buffer()
        self.parser = GP.FrameParser()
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

    # ---- framing ---------------------------------------------------------
    def send(self, cmd: int, payload: bytes = b""):
        self.ser.write(GP.build_request(cmd, payload))
        self.ser.flush()

    def _next_frame(self, timeout: Optional[float] = None):
        if self._pending:
            return self._pending.pop(0)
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

    def _resync_input(self):
        self._pending = []
        self.parser = GP.FrameParser()
        try:
            self.ser.reset_input_buffer()
        except Exception:
            pass

    def transact_raw(self, cmd: int, payload: bytes = b"",
                     timeout: Optional[float] = None):
        """Send a request and return (status, payload) of the matching frame."""
        self.send(cmd, payload)
        deadline_timeout = self.timeout if timeout is None else timeout
        deadline = time.monotonic() + deadline_timeout
        while True:
            rem = deadline - time.monotonic()
            if rem <= 0:
                raise TimeoutError(f"response timeout for cmd 0x{cmd:02x}")
            rcmd, status, rpay = self._next_frame(rem)
            if rcmd == cmd:
                return status, rpay

    def transact(self, cmd: int, payload: bytes = b"",
                 timeout: Optional[float] = None) -> bytes:
        status, rpay = self.transact_raw(cmd, payload, timeout)
        if status != GP.ST_OK:
            raise GestureStatusError(cmd, status, rpay)
        return rpay

    # ---- identification / registers -------------------------------------
    def ping(self) -> dict:
        return GP.unpack_ping(self.transact(GP.CMD_PING))

    def info(self) -> dict:
        return GP.unpack_info(self.transact(GP.CMD_INFO))

    def status_words(self) -> list[int]:
        p = self.transact(GP.CMD_STATUS)
        if len(p) != 80:
            raise GestureError(f"STATUS response len {len(p)} != 80")
        import struct
        return list(struct.unpack("<20I", p))

    def status(self) -> dict:
        return GP.decode_status_image(self.status_words())

    def status_clear(self):
        self.transact(GP.CMD_STATUS_CLEAR)

    def scratch_write(self, value: int) -> dict:
        return GP.unpack_rw(self.transact(GP.CMD_SCRATCH, int(value & 0xFFFFFFFF).to_bytes(4, "little")))

    def ctrl_write(self, value: int) -> dict:
        return GP.unpack_rw(self.transact(GP.CMD_CTRL, int(value & 0xFFFFFFFF).to_bytes(4, "little")))

    def datapath_reset(self, warm: int = 0) -> dict:
        return GP.unpack_rw(self.transact(GP.CMD_DATAPATH_RESET, int(warm).to_bytes(4, "little")))

    def filter_ctrl(self, value: int) -> dict:
        return GP.unpack_rw(self.transact(GP.CMD_FILTER_CTRL, int(value & 0xFFFFFFFF).to_bytes(4, "little")))

    def debug_cfg(self, value: int) -> dict:
        return GP.unpack_rw(self.transact(GP.CMD_DEBUG_CFG, int(value & 0xFFFFFFFF).to_bytes(4, "little")))

    # ---- ring / direct --------------------------------------------------
    def ring_read(self, ring: int = 0, start_seq: int = 0, count: int = 1) -> dict:
        payload = GP.pack_ring_req(ring, start_seq, count)
        return GP.unpack_ring_rsp(self.transact(GP.CMD_RING_READ, payload))

    def ring_read_range(self, ring: int, start_seq: int, count: int) -> list[dict]:
        """Read count samples in <=128-sample chunks; returns all records."""
        out = []
        seq = start_seq
        remaining = int(count)
        while remaining > 0:
            n = min(remaining, GP.RING_READ_MAX)
            rsp = self.ring_read(ring, seq, n)
            out.extend(rsp["samples"])
            seq += n
            remaining -= n
        return out

    def direct_infer(self, q_cm, repeats: int = 1) -> list[dict]:
        q = normalize_q_cm(q_cm)
        p = GP.pack_direct_req(q, repeats)
        return GP.unpack_direct_rsp(self.transact(GP.CMD_DIRECT_INFER, p))

    # ---- live -----------------------------------------------------------
    def start_live(self, duration_ms: int, max_windows: int = 0,
                   flags: int = 0) -> dict:
        p = GP.pack_live_start(duration_ms, max_windows, flags)
        return GP.unpack_ack(self.transact(GP.CMD_START_LIVE, p))

    def stop_live(self):
        self.send(GP.CMD_STOP_LIVE)

    def read_live_frame(self, timeout: Optional[float] = None):
        cmd, status, payload = self._next_frame(timeout)
        if status != GP.ST_OK:
            raise GestureStatusError(cmd, status, payload)
        if cmd == GP.CMD_LIVE_PRED:
            return "pred", GP.unpack_live_pred(payload)
        if cmd == GP.CMD_LIVE_SUMMARY:
            return "summary", GP.unpack_summary(payload)
        raise GestureError(f"unexpected live frame cmd 0x{cmd:02x} len {len(payload)}")

    def run_live(self, duration_ms: int, max_windows: int = 0,
                 flags: int = 0, stop_after_s: Optional[float] = None,
                 frame_timeout: float = 5.0) -> dict:
        """Start a live run and collect predictions until LIVE_SUMMARY."""
        t0 = time.monotonic()
        ack = self.start_live(duration_ms, max_windows, flags)
        preds = []
        summary = None
        stop_sent = False
        while summary is None:
            if stop_after_s is not None and not stop_sent:
                rem = stop_after_s - (time.monotonic() - t0)
                if rem <= 0:
                    self.stop_live()
                    stop_sent = True
                    ft = 2.0
                else:
                    ft = max(0.002, min(frame_timeout, rem))
            else:
                ft = frame_timeout
            try:
                kind, d = self.read_live_frame(ft)
            except TimeoutError:
                # Between live windows the read timeout is used to notice the
                # host stop deadline; only propagate a timeout after a stop
                # request has been sent (or when no stop was requested).
                if stop_after_s is not None and not stop_sent:
                    continue
                raise
            if kind == "pred":
                d["host_rx_t_s"] = time.monotonic() - t0
                preds.append(d)
            else:
                summary = d
        return {
            "ack": ack,
            "predictions": preds,
            "summary": summary,
            "host_elapsed_s": time.monotonic() - t0,
        }

    # ---- replay ---------------------------------------------------------
    def start_replay(self, flags: int = 0) -> dict:
        return GP.unpack_ack(self.transact(GP.CMD_START_REPLAY, GP.pack_replay_start(flags)))

    def mailbox_push(self, samples) -> dict:
        payload = GP.pack_mb_samples(samples)
        if len(payload) == 0 or len(payload) > 128 * 12:
            raise ValueError("mailbox_push expects 1..128 samples")
        return GP.unpack_mbox_rsp(self.transact(GP.CMD_MAILBOX_PUSH, payload))

    def stop_replay(self) -> dict:
        return GP.unpack_summary(self.transact(GP.CMD_STOP_REPLAY))

    def replay_session(self, samples, flags: int = 0, chunk: int = 128) -> dict:
        """Start replay, push all samples in chunks, stop and collect results."""
        arr = np.asarray(samples, dtype=np.int16)
        if arr.ndim != 2 or arr.shape[1] != 6:
            raise ValueError("samples must be shape (N, 6)")
        if chunk < 1 or chunk > GP.MAX_PUSH_SAMPLES:
            raise ValueError("chunk must be 1..128")
        t0 = time.monotonic()
        ack = self.start_replay(flags)
        records = []
        responses = []
        for off in range(0, len(arr), chunk):
            rsp = self.mailbox_push(arr[off:off + chunk])
            responses.append(rsp)
            records.extend(rsp["records"])
        summary = self.stop_replay()
        return {
            "ack": ack,
            "records": records,
            "push_responses": responses,
            "summary": summary,
            "host_elapsed_s": time.monotonic() - t0,
        }
