#!/usr/bin/env python3
"""Phase 4 resource/timing/power table from frozen tool outputs (offline).

Parses the twelve routed Vivado power reports (vectorless estimates; confidence \
level Low/Medium as reported), merges
routed utilization and WNS/WHS from results/vivado/phase3_vivado_summary.json,
the FIR Compiler standalone qualification, per-IP HLS results, and ELF
size/hash from the Vitis summary.  Every power value is a Vivado routed
vectorless estimate (confidence level as reported), never a measurement; energy was
not measured.

Writes results/phase4/resources/resources_power.json.  Exits non-zero if any
report/field is missing or inconsistent.

Usage:
  .venv/bin/python scripts/phase4_resources.py
"""
from __future__ import annotations

import csv
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "host"))
sys.path.insert(0, str(ROOT / "scripts"))
import phase4_common as P4  # noqa: E402

VIVADO_SUMMARY = P4.RESULTS / "vivado" / "phase3_vivado_summary.json"
FIR_QUAL = P4.RESULTS / "fir_compiler" / "fir_qualification.json"
HLS_SUMMARY = P4.RESULTS / "hls" / "summary.csv"
VITIS_SUMMARY = P4.RESULTS / "vitis" / "phase3_vitis_summary.json"
OUT = P4.P4 / "resources" / "resources_power.json"
MANIFEST = P4.P4 / "manifest.json"

POWER_LABEL = ("Vivado routed vectorless power estimate (default switching "
               "activity, no simulation activity file; per-report Confidence "
               "Level reported); not a board measurement")
ENERGY_LABEL = "energy not measured (no measurement hardware; tool-based power estimates only)"

_POWER_PATTERNS = {
    "total_on_chip_w": r"\|\s*Total On-Chip Power \(W\)\s*\|\s*([0-9]*\.?[0-9]+)\s*\|",
    "dynamic_w": r"\|\s*Dynamic \(W\)\s*\|\s*([0-9]*\.?[0-9]+)\s*\|",
    "device_static_w": r"\|\s*Device Static \(W\)\s*\|\s*([0-9]*\.?[0-9]+)\s*\|",
    "effective_tja_c_per_w": r"\|\s*Effective TJA \(C/W\)\s*\|\s*([0-9]*\.?[0-9]+)\s*\|",
    "max_ambient_c": r"\|\s*Max Ambient \(C\)\s*\|\s*([0-9]*\.?[0-9]+)\s*\|",
    "junction_temp_c": r"\|\s*Junction Temperature \(C\)\s*\|\s*([0-9]*\.?[0-9]+)\s*\|",
}
_CONFIDENCE_RE = r"\|\s*Confidence Level\s*\|\s*([A-Za-z]+)\s*\|"


def _power_path(project: str) -> Path:
    return P4.RESULTS / "vivado" / project / f"{project}_power.rpt"


def parse_power_report(path: Path) -> dict:
    text = path.read_text()
    out = {}
    for key, pat in _POWER_PATTERNS.items():
        m = re.search(pat, text)
        if not m:
            raise ValueError(f"{path}: field {key} not found")
        out[key] = float(m.group(1))
    m = re.search(_CONFIDENCE_RE, text)
    if not m:
        raise ValueError(f"{path}: Confidence Level not found")
    out["confidence_level"] = m.group(1)
    dyn_sum = out["dynamic_w"] + out["device_static_w"]
    if abs(dyn_sum - out["total_on_chip_w"]) > 0.002:
        raise ValueError(f"{path}: dynamic+static {dyn_sum} != total {out['total_on_chip_w']}")
    return out


def _to_num(s: str):
    s = s.strip()
    if s in ("", "NA", "N/A"):
        return None
    if s in ("True", "False"):
        return s == "True"
    try:
        return int(s)
    except ValueError:
        pass
    try:
        return float(s)
    except ValueError:
        return s


def parse_hls_summary(path: Path) -> list[dict]:
    keep = ["build", "kind", "model", "condition", "top", "csim_pass", "cosim_pass",
            "lut", "ff", "dsp", "bram_equiv", "bram_tiles", "fmax_est_mhz",
            "compile_latency_cycles", "compile_latency_us",
            "cosim_latency_min_cycles", "cosim_latency_avg_cycles",
            "cosim_latency_max_cycles", "cosim_latency_avg_us",
            "wns_ns", "whs_ns", "timing_met"]
    rows = []
    with path.open() as f:
        for r in csv.DictReader(f):
            row = {}
            for k in keep:
                if k not in r:
                    raise ValueError(f"{path}: column {k} missing")
                row[k] = _to_num(r[k]) if k not in ("build", "kind", "model",
                                                     "condition", "top") else r[k]
            rows.append(row)
    if not rows:
        raise ValueError(f"{path}: no HLS rows")
    return rows


def main() -> int:
    errors = []
    man = P4.read_json(MANIFEST) if MANIFEST.exists() else {"frozen": {}}
    viv = P4.read_json(VIVADO_SUMMARY)
    viv_by = {v["spec"]["project"]: v for v in viv["variants"]}
    vit = P4.read_json(VITIS_SUMMARY)
    vit_by = {v["project"]: v for v in vit["variants"]}
    fir = P4.read_json(FIR_QUAL)
    hls = parse_hls_summary(HLS_SUMMARY)

    variants = []
    for project in P4.VARIANTS:
        v = P4.parse_variant(project)
        row = {"project": project, "model": v["model"], "filter": v["filter"],
               "source": v["source"], "variant_id": f"0x{v['variant_id']:08x}"}
        vv = viv_by.get(project)
        if vv is None:
            errors.append(f"{project}: missing from {P4.rel(VIVADO_SUMMARY)}")
            continue
        row["vivado_pass"] = bool(vv.get("pass"))
        row["timing"] = {k: vv["timing"].get(k) for k in ("wns_ns", "whs_ns", "timing_met")}
        row["utilization"] = {k: vv["utilization"].get(k) for k in
                              ("lut", "ff", "bram", "dsp", "io", "bufg")}
        if not vv.get("pass"):
            errors.append(f"{project}: vivado summary pass=False")
        if not vv["timing"].get("timing_met"):
            errors.append(f"{project}: timing_met=False")
        ppath = _power_path(project)
        if not ppath.exists():
            errors.append(f"{project}: power report missing")
            continue
        try:
            pw = parse_power_report(ppath)
        except ValueError as exc:
            errors.append(str(exc))
            continue
        row["power"] = {**pw, "estimate": True, "label": POWER_LABEL,
                        "energy_measured": False,
                        "source_report": P4.rel(ppath)}
        vv_el = vit_by.get(project)
        if vv_el is None:
            errors.append(f"{project}: missing from {P4.rel(VITIS_SUMMARY)}")
        else:
            row["elf"] = {"bytes": int(vv_el["elf_bytes"]),
                          "sha256": vv_el["elf_sha256"],
                          "pass": bool(vv_el["pass"])}
            fz = man.get("frozen", {}).get(vv_el["elf"])
            if fz and fz["sha256"] != vv_el["elf_sha256"]:
                errors.append(f"{project}: ELF sha256 differs from manifest")
            if vv_el["elf_sha256"] != P4.sha256_file(P4.elf_path(project)):
                errors.append(f"{project}: ELF file sha256 changed")
        bit_rel = P4.rel(P4.bitstream_path(project))
        row["bitstream"] = {"bytes": P4.bitstream_path(project).stat().st_size,
                            "sha256": P4.sha256_file(P4.bitstream_path(project))}
        fzb = man.get("frozen", {}).get(bit_rel)
        if fzb and fzb["sha256"] != row["bitstream"]["sha256"]:
            errors.append(f"{project}: bitstream sha256 differs from manifest")
        variants.append(row)

    # filtered-minus-raw deltas (same model and source)
    by_key = {(r["model"], r["filter"], r["source"]): r for r in variants
              if "power" in r}
    deltas = []
    for model in P4.MODELS:
        for source in P4.SOURCES:
            base = by_key.get((model, "raw", source))
            if base is None:
                continue
            for filt in ("fir", "iir"):
                r = by_key.get((model, filt, source))
                if r is None:
                    continue
                d = {
                    "model": model, "source": source, "filter": filt,
                    "raw_project": base["project"], "filtered_project": r["project"],
                    "note": ("filtered variant minus raw variant of the same model/source; "
                             "includes the PL filter, filter state, filtered ring path and "
                             "timing-closure effects - not the filter alone"),
                    "utilization": {k: (r["utilization"][k] - base["utilization"][k])
                                    if r["utilization"][k] is not None and base["utilization"][k] is not None
                                    else None
                                    for k in ("lut", "ff", "bram", "dsp")},
                    "wns_ns": r["timing"]["wns_ns"] - base["timing"]["wns_ns"],
                    "whs_ns": r["timing"]["whs_ns"] - base["timing"]["whs_ns"],
                    "total_on_chip_w": round(r["power"]["total_on_chip_w"]
                                             - base["power"]["total_on_chip_w"], 3),
                    "dynamic_w": round(r["power"]["dynamic_w"] - base["power"]["dynamic_w"], 3),
                }
                deltas.append(d)

    fir_compiler = {
        "source": P4.rel(FIR_QUAL),
        "note": ("standalone FIR Compiler IP qualification at 100 MHz "
                 "(results/fir_compiler/); separate from the filter inside the "
                 "integrated variants"),
        "clock_mhz": fir["clock_mhz"], "latency_cycles": fir["config"].get("C_LATENCY"),
        "wns_ns": fir["wns_ns"], "whs_ns": fir["whs_ns"],
        "timing_met": fir["timing_met"], "utilization": fir["utilization"],
        "mif_check": fir["mif_check"], "pass": fir["pass"],
    }

    out = {
        "schema": "phase4-resources-v1",
        "protocol_id": P4.PROTOCOL_ID,
        "created_utc": P4.utc_now(),
        "devices": {"part": viv.get("part"), "tool": viv.get("tool"),
                    "vivado_stage": viv.get("stage")},
        "labels": {
            "power": POWER_LABEL,
            "energy": ENERGY_LABEL,
            "utilization": "routed Vivado utilization (results/vivado/phase3_vivado_summary.json)",
            "timing": "routed Vivado timing summary (WNS/WHS in ns)",
            "deltas": "filtered minus raw of the same model/source, not filter alone",
        },
        "energy_measured": False,
        "sources": {
            "vivado_summary": P4.rel(VIVADO_SUMMARY),
            "fir_qualification": P4.rel(FIR_QUAL),
            "hls_summary": P4.rel(HLS_SUMMARY),
            "vitis_summary": P4.rel(VITIS_SUMMARY),
            "power_reports": [P4.rel(_power_path(p)) for p in P4.VARIANTS],
        },
        "variants": variants,
        "filtered_minus_raw": deltas,
        "fir_compiler_standalone": fir_compiler,
        "hls_ips": hls,
        "checks": {
            "n_variants": len(variants),
            "all_variants_present": len(variants) == 12,
            "all_power_parsed": all("power" in r for r in variants),
            "confidence_levels": sorted(set(r["power"]["confidence_level"] for r in variants
                                            if "power" in r)),
            "all_timing_met": all(r["timing"]["timing_met"] for r in variants),
            "all_vivado_pass": all(r["vivado_pass"] for r in variants),
            "n_hls_rows": len(hls),
            "n_deltas": len(deltas),
            "errors": errors,
        },
    }
    P4.write_json(OUT, out)
    if errors:
        for e in errors:
            print("FAIL:", e)
        print(f"wrote {P4.rel(OUT)} with {len(errors)} errors")
        return 1
    print(f"parsed {len(variants)}/12 variants, {len(deltas)} deltas, "
          f"{len(hls)} HLS rows -> {P4.rel(OUT)}")
    for r in variants:
        p = r["power"]
        u = r["utilization"]
        print(f"  {r['project']:28s} LUT {u['lut']:5d} FF {u['ff']:5d} BRAM {u['bram']:4} "
              f"DSP {u['dsp']:3d} WNS {r['timing']['wns_ns']:6.3f} "
              f"power {p['total_on_chip_w']:.3f} W (dyn {p['dynamic_w']:.3f}, "
              f"static {p['device_static_w']:.3f}, {p['confidence_level']})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
