#!/usr/bin/env python3
"""Live demo UI for the Zynq-7020 hand-gesture recognition system (Phase 5).

Streams live predictions from a programmed ``*_live`` variant over UART and
shows the current inference in large text next to the stacked history of the
previous five inferences.  The default front end is a small Tk window;
``--headless`` prints the same information to the terminal and ``--simulate``
uses synthetic predictions with no board attached (UI preview / self-test).

Examples::

    scripts/program_phase3.sh gesture_cnn_fir_live
    .venv/bin/python host/live_demo.py --duration 60
    .venv/bin/python host/live_demo.py --variant snn_iir_live --duration 60
    .venv/bin/python host/live_demo.py --simulate
    .venv/bin/python host/live_demo.py --headless --duration 10

Flags are chosen from the programmed build: raw live builds use no filter
flags; FIR/IIR live builds use ``filter_en|warm`` (as in the Phase 4 still
runs).  ``--include-window`` adds the 1800 B q window to each LIVE_PRED frame
(slower UART, default off for clean timing).  The confidence shown is the
softmax of the float logits over the five classes (CNN int16 Q8.8 logits are
divided by 256 first; SNN int32 logits are used as-is); it is a display aid,
not a calibrated probability.  Escape or the Stop button ends the live run
early and the window then shows the firmware summary.
"""
from __future__ import annotations

import argparse
import re
import subprocess
import sys
import time
from pathlib import Path

import numpy as np

HOST = Path(__file__).resolve().parent
ROOT = HOST.parent
if str(HOST) not in sys.path:
    sys.path.insert(0, str(HOST))

import gesture_client as GC  # noqa: E402
import gesture_proto as GP  # noqa: E402

HISTORY_LEN = 5
CLASS_TITLES = ("Circle", "Idle", "Square", "Stroke", "Triangle")
STOP_TITLES = {GP.STOP_DURATION: "duration elapsed",
               GP.STOP_MAX_WINDOWS: "max windows reached",
               GP.STOP_HOST: "stopped by host"}

CLASS_COLORS = {0: "#4da3ff", 1: "#8b98a5", 2: "#ffa94d",
                3: "#c77dff", 4: "#69db7c"}
BG = "#0f1216"
PANEL = "#181d24"
PANEL_ALT = "#141920"
FG = "#e9eef3"
MUTED = "#8b98a5"
GOOD = "#51cf66"
WARN = "#ffd43b"
BAD = "#ff6b6b"


class DemoError(RuntimeError):
    pass


# --------------------------------------------------------------- helpers
def softmax(logits) -> np.ndarray:
    x = np.asarray(logits, dtype=np.float64)
    x = x - x.max()
    e = np.exp(x)
    return e / e.sum()


def class_title(i: int) -> str:
    return CLASS_TITLES[i] if 0 <= i < len(CLASS_TITLES) else f"class {i}"


def class_color(i: int) -> str:
    return CLASS_COLORS.get(i, FG)


def confidence(rec: dict) -> float:
    p = rec["probs"]
    return float(p[rec["pred"]]) if 0 <= rec["pred"] < len(p) else 0.0


def logit_scale(model_index: int) -> float:
    """Scale raw core logits to float logits for display.

    CNN logits are signed int16 Q8.8 (float logit = raw / 256, docs/04);
    SNN logits are plain int32 readout values used as-is (docs/07).
    """
    return 1.0 / 256.0 if int(model_index) == 0 else 1.0


def frame_to_record(frame: dict, host_t: float) -> dict:
    res = frame["result"]
    logits = [int(v) for v in res["logits"]]
    model_idx = int(frame.get("model", res.get("model", 0)))
    probs = softmax([v * logit_scale(model_idx) for v in logits])
    timing = res.get("timing_named") or dict(zip(GP.TIMING_NAMES, res["timing"]))
    return {
        "window_index": int(frame["window_index"]),
        "window_start_seq": int(frame["window_start_seq"]),
        "t_us": int(frame["t_us"]),
        "pred": int(res["pred"]),
        "logits": logits,
        "probs": [float(p) for p in probs],
        "total_us": int(timing.get("total", 0)),
        "core_us": int(timing.get("core_exec", 0)),
        "variant_id": int(frame.get("variant_id", 0)),
        "host_t": float(host_t),
    }


def summary_text(summary: dict) -> str:
    reason = STOP_TITLES.get(summary.get("stop_reason"),
                             f"reason {summary.get('stop_reason')}")
    return (f"finished ({reason}): {summary.get('n_predictions', 0)} predictions, "
            f"{summary.get('n_samples_written', 0)} samples, "
            f"drop={summary.get('src_drop_count', 0)} "
            f"gap={summary.get('n_gap_events', 0)} "
            f"rejected={summary.get('n_windows_rejected', 0)} "
            f"wrap={summary.get('ring0_wrap_count', 0)}")


class DemoState:
    """Current inference plus the stacked history of the previous five."""

    def __init__(self, history_len: int = HISTORY_LEN):
        self.history_len = history_len
        self.current = None
        self.history = []
        self.count = 0
        self.first_host_t = None
        self.last_host_t = None
        self.summary = None
        self.error = None

    def add(self, rec: dict):
        if self.current is not None:
            self.history.insert(0, self.current)
            del self.history[self.history_len:]
        self.current = rec
        self.count += 1
        if self.first_host_t is None:
            self.first_host_t = rec["host_t"]
        self.last_host_t = rec["host_t"]

    def rate(self):
        if self.first_host_t is None or self.count < 2:
            return None
        dt = self.last_host_t - self.first_host_t
        return (self.count - 1) / dt if dt > 0 else None


def footer_text(state: DemoState, stop_sent: bool) -> str:
    parts = []
    if state.count:
        parts.append(f"predictions {state.count}")
        r = state.rate()
        if r is not None:
            parts.append(f"{r:.2f} pred/s")
        rec = state.current
        parts.append(f"total {rec['total_us'] / 1000.0:.2f} ms "
                     f"(core {rec['core_us'] / 1000.0:.2f} ms)")
    else:
        parts.append("waiting for first window (~1.5 s after start)")
    parts.append("stopping..." if stop_sent else "Esc or Stop to finish")
    return "   |   ".join(parts)


def format_headless(rec: dict, state: DemoState) -> str:
    hist = " > ".join(f"{class_title(h['pred'])} {100.0 * confidence(h):.0f}%"
                      for h in state.history) or "-"
    return (f"#{rec['window_index']:>4d}  {class_title(rec['pred']):<8s} "
            f"{100.0 * confidence(rec):5.1f}%  logits={rec['logits']}  "
            f"total={rec['total_us'] / 1000.0:.2f} ms  |  prev: {hist}")


# --------------------------------------------------------------- sources
class BoardSource:
    """Live predictions from a programmed *_live build over UART."""

    def __init__(self, port: str, include_window: bool = False):
        self.port = port
        self.include_window = include_window
        self.client = None
        self.meta = None
        self.flags = 0
        self.running = False
        self.stop_sent = False

    def open(self) -> dict:
        self.client = GC.GestureClient(self.port)
        try:
            ping = self.client.ping()
            info = self.client.info()
        except Exception:
            self.client.close()
            self.client = None
            raise
        if not info.get("has_live"):
            project = info.get("project", "?")
            self.client.close()
            self.client = None
            raise DemoError(
                f"board is programmed with {project} (has_live=0); program a "
                "*_live build first, e.g. "
                "scripts/program_phase3.sh gesture_cnn_fir_live")
        model = GP.MODELS[info["model"]] if 0 <= info["model"] < 2 else "?"
        filt = GP.FILTERS[info["filter"]] if 0 <= info["filter"] < 3 else "?"
        filtered = filt != "raw"
        self.flags = GC.live_flags(include_window=self.include_window,
                                   warm=filtered, filter_en=filtered)
        fs = ping.get("fs", 0)
        if not fs and ping.get("period_us"):
            fs = round(1e6 / ping["period_us"], 1)
        self.meta = {
            "project": info.get("project", "?"),
            "model": model,
            "filter": filt,
            "fs": fs,
            "variant_id": int(info["variant_id"]),
        }
        return self.meta

    def start(self, duration_ms: int, max_windows: int) -> dict:
        ack = self.client.start_live(int(duration_ms), int(max_windows), self.flags)
        want = self.meta["variant_id"]
        if int(ack.get("variant_id", -1)) != want:
            raise DemoError(f"START_LIVE ack variant_id {ack.get('variant_id')} "
                            f"does not match info variant_id {want:#x}")
        self.running = True
        self.stop_sent = False
        return ack

    def poll(self, timeout: float = 0.05):
        try:
            kind, d = self.client.read_live_frame(timeout)
        except TimeoutError:
            return None
        if kind == "pred":
            want = self.meta["variant_id"]
            if int(d.get("variant_id", -1)) != want:
                raise DemoError(f"LIVE_PRED variant_id {d.get('variant_id')} "
                                f"!= expected {want:#x}")
            return ("pred", d)
        self.running = False
        return ("summary", d)

    def request_stop(self):
        if self.client is not None and self.running and not self.stop_sent:
            self.stop_sent = True
            self.client.stop_live()

    def close(self):
        if self.client is not None:
            try:
                if self.running and not self.stop_sent:
                    self.stop_sent = True
                    self.client.stop_live()
            except Exception:
                pass
            self.client.close()
            self.client = None


class SimSource:
    """Synthetic live stream for UI preview and self-test (no board)."""

    SCRIPT = ("idle", "idle", "idle", "circle", "circle", "circle", "circle",
              "idle", "idle", "square", "square", "square", "square",
              "idle", "idle", "stroke", "stroke", "stroke", "stroke",
              "idle", "idle", "triangle", "triangle", "triangle", "triangle",
              "idle", "idle", "idle")

    def __init__(self, interval: float = 0.25, model: str = "cnn",
                 filt: str = "fir", seed: int = 7):
        self.interval = max(0.01, float(interval))
        self.model = model
        self.filt = filt
        self.rng = np.random.default_rng(seed)
        self.variant_id = GP.variant_id(model, filt, "live")
        self.meta = {"project": f"gesture_{model}_{filt}_live",
                     "model": model, "filter": filt, "fs": 104,
                     "variant_id": self.variant_id}
        self.running = False
        self.stop_sent = False
        self.idx = 0
        self.max_windows = 0
        self.t0 = 0.0
        self.duration_s = 0.0
        self.next_due = 0.0
        self.t_us = 1_500_000
        self.n_samples = 0

    def open(self) -> dict:
        return self.meta

    def start(self, duration_ms: int, max_windows: int) -> dict:
        self.running = True
        self.stop_sent = False
        self.max_windows = int(max_windows)
        self.t0 = time.monotonic()
        self.duration_s = float(duration_ms) / 1000.0
        self.next_due = self.t0 + self.interval
        return {"variant_id": self.variant_id, "flags": 0}

    def _make_pred(self, now: float) -> dict:
        name = self.SCRIPT[self.idx % len(self.SCRIPT)]
        target = GP.CLASS_NAMES.index(name)
        if self.model == "cnn":  # Q8.8 logits
            base = 560.0 * (0.75 + 0.5 * self.rng.random())
            logits = self.rng.normal(100.0, 150.0, size=5)
        else:  # plain integer logits
            base = 3.0 * (0.6 + 0.8 * self.rng.random())
            logits = self.rng.normal(1.5, 2.0, size=5)
        logits[target] += base
        logits = [int(round(v)) for v in logits]
        pred = int(np.argmax(logits))
        core = 1958 if self.model == "cnn" else 2628
        timing = [0, 54, 403, 257, core, 267, 0, core + 257 + 267 + 54 + 403]
        frame = {
            "variant_id": self.variant_id,
            "model": GP.MODELS.index(self.model),
            "filter": GP.FILTERS.index(self.filt),
            "source": 0,
            "window_index": self.idx,
            "window_start_seq": self.idx * 25,
            "t_us": self.t_us,
            "window_bytes": 0,
            "result": {
                "variant_id": self.variant_id,
                "pred": pred,
                "logits": logits,
                "timing": timing,
                "timing_named": dict(zip(GP.TIMING_NAMES, timing)),
            },
        }
        self.idx += 1
        self.t_us += 241559
        self.n_samples = self.idx * 25 + 150
        return frame

    def _summary(self, reason: int, now: float) -> dict:
        return {
            "variant_id": self.variant_id,
            "duration_ms": int(self.duration_s * 1000),
            "elapsed_ms": int((now - self.t0) * 1000),
            "stop_reason": reason,
            "n_samples_written": self.n_samples,
            "n_samples_read": self.n_samples,
            "n_missing": 0, "n_pending_unread": 0, "n_gap_events": 0,
            "n_windows_used": self.idx, "n_windows_rejected": 0,
            "n_predictions": self.idx,
            "ring0_wrap_count": self.n_samples // 1024,
            "src_count": self.n_samples, "src_drop_count": 0,
        }

    def poll(self, timeout: float = 0.05):
        if not self.running:
            return None
        now = time.monotonic()
        if self.stop_sent or (self.max_windows and self.idx >= self.max_windows):
            self.running = False
            reason = GP.STOP_HOST if self.stop_sent else GP.STOP_MAX_WINDOWS
            return ("summary", self._summary(reason, now))
        if now >= self.t0 + self.duration_s:
            self.running = False
            return ("summary", self._summary(GP.STOP_DURATION, now))
        if now >= self.next_due:
            self.next_due = now + self.interval
            return ("pred", self._make_pred(now))
        if timeout > 0:
            time.sleep(max(0.0, min(timeout, self.next_due - now)))
        return None

    def request_stop(self):
        if self.running:
            self.stop_sent = True

    def close(self):
        self.running = False


# --------------------------------------------------------------- Tk UI
class DemoUI:
    def __init__(self, root, meta: dict, duration_s: float):
        import tkinter as tk
        self.tk = tk
        self.root = root
        self.on_stop = None
        root.title(f"Gesture Live Demo - {meta['project']}")
        root.configure(bg=BG)
        root.geometry("1120x680")
        root.minsize(940, 620)
        root.bind("<Escape>", self._stop)

        hdr = tk.Frame(root, bg=BG)
        hdr.pack(fill="x", padx=18, pady=(12, 4))
        tk.Label(hdr, text="GESTURE LIVE DEMO", bg=BG, fg=MUTED,
                 font=("Helvetica", 12, "bold")).pack(side="left")
        tk.Label(hdr, text=self._meta_text(meta, duration_s), bg=BG, fg=FG,
                 font=("Helvetica", 13)).pack(side="left", padx=(16, 0))
        self.status_lbl = tk.Label(hdr, text="STARTING", bg=BG, fg=WARN,
                                   font=("Helvetica", 14, "bold"))
        self.status_lbl.pack(side="right")

        body = tk.Frame(root, bg=BG)
        body.pack(fill="both", expand=True, padx=18, pady=4)
        body.grid_columnconfigure(0, weight=3, uniform="col")
        body.grid_columnconfigure(1, weight=2, uniform="col")
        body.grid_rowconfigure(0, weight=1)

        left = tk.Frame(body, bg=PANEL, highlightthickness=1,
                        highlightbackground="#2a323d")
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 9))
        tk.Label(left, text="CURRENT INFERENCE", bg=PANEL, fg=MUTED,
                 font=("Helvetica", 12, "bold")).pack(anchor="w", padx=18,
                                                      pady=(12, 0))
        self.cur_lbl = tk.Label(left, text="-", bg=PANEL, fg=FG,
                                font=("Helvetica", 84, "bold"))
        self.cur_lbl.pack(pady=(0, 0))
        self.conf_lbl = tk.Label(left, text="waiting for first window...",
                                 bg=PANEL, fg=MUTED, font=("Helvetica", 22))
        self.conf_lbl.pack()
        self.cur_info = tk.Label(left, text="", bg=PANEL, fg=MUTED,
                                 font=("Helvetica", 11))
        self.cur_info.pack(pady=(2, 6))
        self.bars = tk.Canvas(left, height=160, bg=PANEL, highlightthickness=0)
        self.bars.pack(fill="x", padx=18, pady=(0, 6))
        self._last_probs = None
        self.bars.bind("<Configure>",
                       lambda _e: self._draw_bars(self._last_probs))
        self._draw_bars(None)

        right = tk.Frame(body, bg=PANEL, highlightthickness=1,
                         highlightbackground="#2a323d")
        right.grid(row=0, column=1, sticky="nsew", padx=(9, 0))
        tk.Label(right, text="PREVIOUS 5", bg=PANEL, fg=MUTED,
                 font=("Helvetica", 12, "bold")).pack(anchor="w", padx=16,
                                                      pady=(12, 4))
        self.hist_rows = []
        for i in range(HISTORY_LEN):
            rowbg = PANEL if i % 2 == 0 else PANEL_ALT
            row = tk.Frame(right, bg=rowbg, height=84)
            row.pack(fill="x", padx=10, pady=3)
            row.pack_propagate(False)
            name = tk.Label(row, text="-", bg=rowbg, fg="#3a4552",
                            font=("Helvetica", 26, "bold"))
            name.pack(anchor="w", padx=10, pady=(4, 0))
            info = tk.Label(row, text="", bg=rowbg, fg=MUTED,
                            font=("Helvetica", 10))
            info.pack(anchor="w", padx=12)
            self.hist_rows.append((rowbg, name, info))

        foot = tk.Frame(root, bg=BG)
        foot.pack(fill="x", padx=18, pady=(2, 12))
        self.foot_lbl = tk.Label(foot, text="", bg=BG, fg=MUTED,
                                 font=("Helvetica", 11), anchor="w",
                                 justify="left")
        self.foot_lbl.pack(side="left", fill="x", expand=True)
        self.stop_btn = tk.Button(foot, text="Stop (Esc)", command=self._stop,
                                  bg="#2a323d", fg=FG,
                                  activebackground="#3a4552",
                                  activeforeground=FG, relief="flat",
                                  font=("Helvetica", 11, "bold"),
                                  padx=14, pady=4)
        self.stop_btn.pack(side="right")

    @staticmethod
    def _meta_text(meta: dict, duration_s: float) -> str:
        fs = f"   |   {meta['fs']} Hz" if meta.get("fs") else ""
        return (f"{meta['project']}   |   model {meta['model'].upper()}   |   "
                f"filter {meta['filter'].upper()}{fs}   |   "
                f"{duration_s:g} s live run")

    def _stop(self, *_):
        if self.on_stop is not None:
            self.on_stop()

    def set_status(self, text: str, color: str):
        self.status_lbl.configure(text=text, fg=color)

    def set_footer(self, text: str):
        self.foot_lbl.configure(text=text)

    def _draw_bars(self, probs):
        c = self.bars
        c.delete("all")
        w = max(int(c.winfo_width()), 380)
        row_h = 30
        x0 = 86
        bar_w = max(60, w - x0 - 70)
        for i, title in enumerate(CLASS_TITLES):
            y = i * row_h
            active = probs is not None
            p = float(probs[i]) if active and i < len(probs) else 0.0
            c.create_text(0, y + row_h // 2, anchor="w", text=title,
                          fill=class_color(i) if active else MUTED,
                          font=("Helvetica", 12))
            c.create_rectangle(x0, y + 6, x0 + bar_w, y + row_h - 6,
                               fill="#232a34", outline="")
            if p > 0:
                c.create_rectangle(x0, y + 6,
                                   x0 + max(1, int(bar_w * p)),
                                   y + row_h - 6, fill=class_color(i),
                                   outline="")
            c.create_text(x0 + bar_w + 8, y + row_h // 2, anchor="w",
                          text=f"{100.0 * p:.1f}%" if active else "-",
                          fill=FG if active else MUTED,
                          font=("Helvetica", 11))

    def update(self, rec: dict, state: DemoState):
        self.cur_lbl.configure(text=class_title(rec["pred"]),
                               fg=class_color(rec["pred"]))
        self.conf_lbl.configure(text=f"confidence {100.0 * confidence(rec):.1f}%",
                                fg=FG)
        self.cur_info.configure(
            text=(f"window #{rec['window_index']}  ·  "
                  f"start seq {rec['window_start_seq']}  ·  "
                  f"logits {rec['logits']}"))
        self._last_probs = rec["probs"]
        self._draw_bars(rec["probs"])
        for i, (rowbg, name, info) in enumerate(self.hist_rows):
            if i < len(state.history):
                h = state.history[i]
                name.configure(text=class_title(h["pred"]),
                               fg=class_color(h["pred"]))
                info.configure(text=(f"window #{h['window_index']}  ·  "
                                     f"confidence {100.0 * confidence(h):.1f}%  ·  "
                                     f"start seq {h['window_start_seq']}"))
            else:
                name.configure(text="—", fg="#3a4552")
                info.configure(text="")


# --------------------------------------------------------------- runners
def normalize_project(variant: str) -> str:
    v = variant.strip()
    if not v.startswith("gesture_"):
        v = "gesture_" + v
    if not re.match(r"^gesture_(cnn|snn)_(raw|fir|iir)_live$", v):
        raise DemoError("--variant must be a *_live variant, e.g. cnn_fir_live "
                        f"or gesture_cnn_fir_live (got {variant!r})")
    return v


def program_variant(variant: str):
    project = normalize_project(variant)
    script = ROOT / "scripts" / "program_phase3.sh"
    if not script.exists():
        raise DemoError(f"programming script not found: {script}")
    print(f"[live_demo] programming {project} ...", flush=True)
    subprocess.run([str(script), project], check=True)


def run_headless(source, meta: dict, state: DemoState, args, duration_ms: int) -> int:
    print(f"[live_demo] project={meta['project']} model={meta['model']} "
          f"filter={meta['filter']} fs={meta['fs']} Hz  (duration {duration_ms} ms)",
          flush=True)
    source.start(duration_ms, args.max_windows)
    stop_sent = False
    stop_deadline = None
    while state.summary is None:
        if args.frames and state.count >= args.frames and not stop_sent:
            stop_sent = True
            stop_deadline = time.monotonic() + 3.0
            source.request_stop()
        ev = source.poll(0.05)
        now = time.monotonic()
        if ev is None:
            if stop_sent and stop_deadline is not None and now > stop_deadline:
                print("[live_demo] no summary after stop", flush=True)
                break
            continue
        kind, d = ev
        if kind == "pred":
            rec = frame_to_record(d, now)
            state.add(rec)
            print(format_headless(rec, state), flush=True)
        else:
            state.summary = d
            print("[live_demo] " + summary_text(d), flush=True)
    return 0


def run_tk(source, meta: dict, state: DemoState, args, duration_ms: int,
           withdraw: bool = False) -> int:
    import tkinter as tk
    root = tk.Tk()
    if withdraw:
        root.withdraw()
    ui = DemoUI(root, meta, duration_ms / 1000.0)
    done = {"summary": False, "stop_sent": False, "stop_deadline": None}
    source.start(duration_ms, args.max_windows)
    ui.set_status("LIVE", GOOD)
    ui.set_footer(footer_text(state, False))

    def on_stop(*_):
        if done["summary"]:
            root.destroy()
            return
        if not done["stop_sent"]:
            done["stop_sent"] = True
            done["stop_deadline"] = time.monotonic() + 3.0
            source.request_stop()
            ui.set_status("STOPPING", WARN)
            ui.set_footer(footer_text(state, True))

    def on_close():
        if not done["summary"]:
            try:
                source.request_stop()
            except Exception:
                pass
        root.destroy()

    def finish(summary):
        done["summary"] = True
        state.summary = summary
        if summary is not None:
            ui.set_status("FINISHED", GOOD)
            ui.set_footer(summary_text(summary))
        else:
            ui.set_status("STOPPED", WARN)
            ui.set_footer("stopped: no summary received")
        if withdraw or args.exit_on_end:
            root.destroy()

    def fail(msg):
        state.error = msg
        ui.set_status("ERROR", BAD)
        ui.set_footer(msg)
        try:
            source.request_stop()
        except Exception:
            pass
        if withdraw or args.exit_on_end:
            root.destroy()

    ui.on_stop = on_stop
    root.protocol("WM_DELETE_WINDOW", on_close)

    def tick():
        if done["summary"]:
            return
        try:
            ev = source.poll(0.02)
        except DemoError as exc:
            fail(str(exc))
            return
        except Exception as exc:
            fail(f"{type(exc).__name__}: {exc}")
            return
        now = time.monotonic()
        if ev is not None:
            kind, d = ev
            if kind == "pred":
                rec = frame_to_record(d, now)
                state.add(rec)
                ui.update(rec, state)
                if args.frames and state.count >= args.frames and not done["stop_sent"]:
                    on_stop()
                else:
                    ui.set_footer(footer_text(state, done["stop_sent"]))
            else:
                finish(d)
                return
        if (done["stop_sent"] and done["stop_deadline"] is not None
                and now > done["stop_deadline"]):
            finish(None)
            return
        root.after(max(1, args.tick_ms), tick)

    root.after(max(1, args.tick_ms), tick)
    root.mainloop()
    return 0 if state.error is None else 1


# --------------------------------------------------------------- main
def parse_args(argv=None):
    ap = argparse.ArgumentParser(
        description="Live gesture demo: large current inference + stacked "
                    "history of the previous five (Tk UI, headless, or simulated).")
    ap.add_argument("--port", default=GC.default_port(),
                    help="serial port (default: %(default)s)")
    ap.add_argument("--variant", default=None,
                    help="program this live variant first via "
                         "scripts/program_phase3.sh, e.g. cnn_fir_live")
    ap.add_argument("--duration", type=float, default=60.0,
                    help="live run duration in seconds, 1..600 (default: %(default)s)")
    ap.add_argument("--max-windows", type=int, default=0,
                    help="firmware-side limit on predictions (0 = none)")
    ap.add_argument("--include-window", action="store_true",
                    help="include the 1800 B q window in each LIVE_PRED "
                         "(slower UART; default off)")
    ap.add_argument("--simulate", action="store_true",
                    help="synthetic predictions instead of the board "
                         "(UI preview / dry run)")
    ap.add_argument("--sim-interval", type=float, default=0.25,
                    help="seconds between simulated predictions (default: %(default)s)")
    ap.add_argument("--sim-model", choices=("cnn", "snn"), default="cnn")
    ap.add_argument("--sim-filter", choices=("raw", "fir", "iir"), default="fir")
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--headless", action="store_true",
                    help="print updates to stdout instead of opening the Tk window")
    ap.add_argument("--frames", type=int, default=0,
                    help="finish after this many predictions (0 = until duration/stop)")
    ap.add_argument("--exit-on-end", action="store_true",
                    help="close the Tk window automatically when the live run ends")
    ap.add_argument("--tick-ms", type=int, default=10, help=argparse.SUPPRESS)
    ap.add_argument("--self-test", action="store_true",
                    help="build the Tk UI hidden, feed simulated predictions "
                         "through it, verify state and exit")
    return ap.parse_args(argv)


def main(argv=None) -> int:
    args = parse_args(argv)
    if args.self_test:
        args.simulate = True
        args.headless = False
        args.frames = args.frames or 8
        args.exit_on_end = True
        args.sim_interval = min(args.sim_interval, 0.05)
    if not (1.0 <= args.duration <= 600.0):
        print("live_demo: --duration must be 1..600 s", file=sys.stderr)
        return 2
    if args.tick_ms < 1:
        args.tick_ms = 1
    duration_ms = int(round(args.duration * 1000.0))
    state = DemoState()
    source = None
    try:
        if args.simulate:
            source = SimSource(interval=args.sim_interval, model=args.sim_model,
                               filt=args.sim_filter, seed=args.seed)
        else:
            if args.variant:
                program_variant(args.variant)
            source = BoardSource(args.port, include_window=args.include_window)
        meta = source.open()
        if args.headless:
            rc = run_headless(source, meta, state, args, duration_ms)
        else:
            rc = run_tk(source, meta, state, args, duration_ms,
                        withdraw=args.self_test)
        if args.self_test:
            want_hist = min(max(state.count - 1, 0), HISTORY_LEN)
            ok = (rc == 0 and state.error is None and state.count == args.frames
                  and len(state.history) == want_hist and state.current is not None
                  and state.summary is not None
                  and state.summary.get("stop_reason") == GP.STOP_HOST)
            print(f"[self-test] predictions={state.count} history={len(state.history)} "
                  f"current={class_title(state.current['pred']) if state.current else '-'} "
                  f"summary={'yes' if state.summary is not None else 'no'} "
                  f"-> {'PASS' if ok else 'FAIL'}")
            if not ok:
                return 1
        return rc
    except DemoError as exc:
        print(f"live_demo: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nlive_demo: interrupted", file=sys.stderr)
        return 130
    except Exception as exc:  # serial/protocol errors during open/run
        print(f"live_demo: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    finally:
        if source is not None:
            try:
                source.close()
            except Exception:
                pass


if __name__ == "__main__":
    sys.exit(main())
