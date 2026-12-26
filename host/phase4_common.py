#!/usr/bin/env python3
"""Shared helpers for the Phase 4 measurement campaign.

Result layout, schemas, hashing/provenance and statistics used by the
Phase 4 host scripts (host/phase4_*.py) and the offline aggregation scripts
(scripts/phase4_*.py).  No board access here.
"""
from __future__ import annotations

import datetime as _dt
import hashlib
import json
import re
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
HOST = ROOT / "host"
ML = ROOT / "ml"
SCRIPTS = ROOT / "scripts"
RESULTS = ROOT / "results"
P4 = RESULTS / "phase4"
PROTOCOL_ID = "phase4-v1"

MODELS = ("cnn", "snn")
FILTERS = ("raw", "fir", "iir")
SOURCES = ("live", "replay")
VARIANTS = [f"gesture_{m}_{f}_{s}" for m in MODELS for f in FILTERS for s in SOURCES]
REPLAY_VARIANTS = [v for v in VARIANTS if v.endswith("_replay")]
LIVE_VARIANTS = [v for v in VARIANTS if v.endswith("_live")]

CLASS_NAMES = ("circle", "idle", "square", "stroke", "triangle")
IDLE_CLASS = 1
TEST_EXPECTED_SUPPORT = {"circle": 557, "idle": 626, "square": 749,
                         "stroke": 217, "triangle": 596}
TEST_N_WINDOWS = 2745
TEST_RECORDINGS = 472
TEST_SAMPLES_TOTAL = 133335
TEST_REPLAY_WINDOWS = 2758

TIMING_NAMES = ("uart_rx", "ring_read", "win_prep", "input_write",
                "core_exec", "result_read", "uart_tx", "total")

PHASE4_SCRIPTS = [
    "host/phase4_common.py",
    "host/phase4_accuracy.py",
    "host/phase4_live.py",
    "host/phase4_accounting.py",
    "scripts/phase4_prepare.py",
    "scripts/phase4_resources.py",
    "scripts/phase4_collect.py",
]

if str(HOST) not in sys.path:
    sys.path.insert(0, str(HOST))
import gesture_proto as GP  # noqa: E402  (host/gesture_proto.py)

_MODEL_ID = {"cnn": 0, "snn": 1}
_FILTER_ID = {"raw": 0, "fir": 1, "iir": 2}
_SOURCE_ID = {"live": 0, "replay": 1}


def utc_now() -> str:
    return _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds")


def sha256_file(path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_arrays(arrays) -> str:
    """Content hash of an ordered list of arrays (dtype, shape and bytes)."""
    h = hashlib.sha256()
    for a in arrays:
        a = np.ascontiguousarray(a)
        h.update(a.dtype.str.encode())
        h.update(repr(a.shape).encode())
        h.update(a.tobytes())
    return h.hexdigest()


def jclean(o):
    if isinstance(o, dict):
        return {str(k): jclean(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [jclean(v) for v in o]
    if isinstance(o, np.ndarray):
        return o.tolist()
    if isinstance(o, np.integer):
        return int(o)
    if isinstance(o, np.floating):
        return float(o)
    if isinstance(o, np.bool_):
        return bool(o)
    if isinstance(o, Path):
        return str(o)
    return o


def write_json(path, obj) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(jclean(obj), indent=2) + "\n")


def read_json(path):
    return json.loads(Path(path).read_text())


def write_npz(path, **arrays) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(path, **arrays)


def rel(path) -> str:
    path = Path(path).resolve()
    try:
        return str(path.relative_to(ROOT))
    except ValueError:
        return str(path)


def parse_variant(project: str) -> dict:
    m = re.match(r"gesture_(cnn|snn)_(raw|fir|iir)_(live|replay)$", project)
    if not m:
        raise ValueError(f"bad project name {project!r}")
    model, filt, source = m.groups()
    input_f = 8 if model == "cnn" else 7
    vid = 0x47530000 | (_SOURCE_ID[source] << 4) | (_FILTER_ID[filt] << 2) | _MODEL_ID[model]
    return {
        "project": project, "model": model, "filter": filt, "source": source,
        "input_f": input_f, "variant_id": vid,
        "expected_variant_id": vid,
        "expected_variant_id_hex": f"0x{vid:08x}",
        "has_filter": filt != "raw",
        "has_ring1": filt != "raw" and source == "live",
        "has_live": source == "live",
    }


def bitstream_path(project: str) -> Path:
    return RESULTS / "vivado" / project / f"{project}.bit"


def elf_path(project: str) -> Path:
    return RESULTS / "firmware" / f"{project}.elf"


def provenance(project: str, scripts=()) -> dict:
    v = parse_variant(project)
    out = {
        "project": project,
        "bitstream": {"path": rel(bitstream_path(project)), "sha256": sha256_file(bitstream_path(project))},
        "elf": {"path": rel(elf_path(project)), "sha256": sha256_file(elf_path(project))},
        "variant_id": v["variant_id"],
        "scripts": {},
    }
    for s in scripts:
        p = ROOT / s if not Path(s).is_absolute() else Path(s)
        if p.exists():
            out["scripts"][rel(p)] = sha256_file(p)
    return out


def base_record(schema: str, project: str, mode: str, repeat: int, flags: int,
                duration_ms: int = 0, note: str = "", info: dict | None = None,
                scripts=("host/phase4_common.py",)) -> dict:
    v = parse_variant(project)
    return {
        "schema": schema,
        "protocol_id": PROTOCOL_ID,
        "created_utc": utc_now(),
        "variant": {k: v[k] for k in ("project", "model", "filter", "source",
                                      "variant_id", "expected_variant_id_hex")},
        "provenance": provenance(project, scripts),
        "board_info": jclean(info or {}),
        "run": {"mode": mode, "repeat": int(repeat), "flags": int(flags),
                "duration_ms": int(duration_ms), "note": note},
    }


def stats(values) -> dict:
    """Distribution summary: count, mean, median, min, max, std, p5, p95."""
    a = np.asarray(list(values), dtype=np.float64)
    if a.size == 0:
        return {"n": 0, "mean": None, "median": None, "min": None, "max": None,
                "std": None, "p5": None, "p95": None}
    return {
        "n": int(a.size),
        "mean": float(a.mean()),
        "median": float(np.median(a)),
        "min": float(a.min()),
        "max": float(a.max()),
        "std": float(a.std(ddof=0)),
        "p5": float(np.percentile(a, 5)),
        "p95": float(np.percentile(a, 95)),
    }


def timing_stats(records, names=TIMING_NAMES) -> dict:
    """Per-stage timing statistics from a list of 'timing_named' dicts."""
    out = {}
    for k in names:
        vals = [int(t[k]) for t in records if t is not None and k in t]
        out[k] = stats(vals)
    return out


def verify_board_info(info: dict, project: str) -> dict:
    v = parse_variant(project)
    if info.get("project") != project:
        raise RuntimeError(f"board programmed with {info.get('project')!r}, expected {project!r}")
    if int(info.get("variant_id", -1)) != v["variant_id"]:
        raise RuntimeError(f"variant_id {info.get('variant_id')} != {v['variant_id']}")
    if int(info.get("input_f", v["input_f"])) != v["input_f"]:
        raise RuntimeError(f"input_f {info.get('input_f')} != {v['input_f']}")
    return info
