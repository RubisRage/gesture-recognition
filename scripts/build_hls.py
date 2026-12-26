#!/usr/bin/env python3
"""Build, verify and report all Phase 2 HLS IPs (Vitis 2026.1 HLS).

Default flow: regenerate assets -> C-sim -> C-synthesis/compile -> C/RTL co-sim
(quick subset unless --full-cosim) -> implementation (synthesis + P&R) ->
package IP catalog -> collect logs/reports into results/hls/.

Examples:
  python3 scripts/build_hls.py                     # full rebuild, all 7 IPs
  python3 scripts/build_hls.py --only iir_filter   # one build
  python3 scripts/build_hls.py --collect-only      # re-parse existing builds
  python3 scripts/build_hls.py --skip-assets --skip-csim --skip-compile --skip-impl --skip-package --collect-only
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HLS = ROOT / "hardware" / "hls"
RESULTS = ROOT / "results" / "hls"
VITIS_SETTINGS = "$HOME/tools/xilinx-sdu/2026.1/Vitis/settings64.sh"
TARGET_PART = "xc7z020clg400-1"
CLOCK_NS = 10.0
CLOCK_MHZ = 100.0
DEVICE = {
    "part": TARGET_PART,
    "lut": 53200,
    "ff": 106400,
    "bram_tiles": 140,
    "ramb18": 280,
    "dsp": 220,
}


def make_builds() -> dict[str, dict]:
    builds: dict[str, dict] = {}
    builds["iir_filter"] = {
        "name": "iir_filter",
        "kind": "filter",
        "model": "iir",
        "condition": None,
        "component": "iir_filter",
        "component_dir": HLS / "iir_filter",
        "config": "hls_config.cfg",
        "top": "iir_filter",
        "csim_work_dir": "build_csim",
        "syn_work_dir": "build_syn",
        "log_prefix": "results",
    }
    for cond in ("raw", "fir", "iir"):
        builds[f"cnn_accel_{cond}"] = {
            "name": f"cnn_accel_{cond}",
            "kind": "inference",
            "model": "cnn",
            "condition": cond,
            "component": "cnn_accel",
            "component_dir": HLS / "cnn_accel",
            "config": f"hls_config_{cond}.cfg",
            "top": f"cnn_accel_{cond}",
            "csim_work_dir": f"build_{cond}",
            "syn_work_dir": f"build_{cond}",
            "log_prefix": f"results_{cond}",
        }
    for cond in ("raw", "fir", "iir"):
        builds[f"snn_accel_{cond}"] = {
            "name": f"snn_accel_{cond}",
            "kind": "inference",
            "model": "snn",
            "condition": cond,
            "component": "snn_accel",
            "component_dir": HLS / "snn_accel",
            "config": f"hls_config_{cond}.cfg",
            "top": f"snn_accel_{cond}",
            "csim_work_dir": f"build_{cond}",
            "syn_work_dir": f"build_{cond}",
            "log_prefix": f"results_{cond}",
        }
    return builds


def log_path(b: dict, stage: str) -> Path:
    if b["kind"] == "filter":
        return b["component_dir"] / f"{b['log_prefix']}_{stage}.log"
    return b["component_dir"] / f"results_{stage}_{b['condition']}.log"


def read_text(path: Path | None) -> str | None:
    if path is None or not path.exists():
        return None
    return path.read_text(errors="replace")


def run_cmd(cmd: list[str], cwd: Path, log_file: Path | None,
            env_extra: dict[str, str] | None = None) -> int:
    env = os.environ.copy()
    if env_extra:
        env.update(env_extra)
    shell_cmd = f'source "{VITIS_SETTINGS}" >/dev/null 2>&1 && exec "$@"'
    print("+", " ".join(cmd), f"(cwd={cwd.relative_to(ROOT)})", flush=True)
    if log_file is None:
        p = subprocess.run(["bash", "-c", shell_cmd, "bash", *cmd], cwd=cwd, env=env)
        return p.returncode
    log_file.parent.mkdir(parents=True, exist_ok=True)
    with log_file.open("w") as fh:
        p = subprocess.run(["bash", "-c", shell_cmd, "bash", *cmd],
                           cwd=cwd, env=env, stdout=fh, stderr=subprocess.STDOUT)
    print(f"  rc={p.returncode} log={log_file.relative_to(ROOT)}", flush=True)
    return p.returncode


def run_stage(b: dict, stage: str, full_cosim: bool) -> int:
    comp_dir = b["component_dir"]
    cfg = b["config"]
    if stage == "csim":
        wd = b["csim_work_dir"]
        cmd = ["vitis-run", "--mode", "hls", "--csim", "--config", cfg, "--work_dir", wd]
        extra = None
    elif stage == "compile":
        wd = b["syn_work_dir"]
        cmd = ["v++", "-c", "--mode", "hls", "--config", cfg, "--work_dir", wd]
        extra = None
    elif stage == "cosim":
        wd = b["syn_work_dir"]
        cmd = ["vitis-run", "--mode", "hls", "--cosim", "--config", cfg, "--work_dir", wd]
        extra = None if full_cosim else {"HLS_TB_QUICK": "1"}
    elif stage == "impl":
        wd = b["syn_work_dir"]
        cmd = ["vitis-run", "--mode", "hls", "--impl", "--config", cfg, "--work_dir", wd]
        extra = None
    elif stage == "package":
        wd = b["syn_work_dir"]
        cmd = ["vitis-run", "--mode", "hls", "--package", "--config", cfg, "--work_dir", wd]
        extra = None
    else:
        raise ValueError(stage)
    return run_cmd(cmd, comp_dir, log_path(b, stage), extra)


# --------------------------------------------------------------------------
# Parsers
# --------------------------------------------------------------------------

def last_match(pattern: str, text: str, flags: int = 0):
    matches = list(re.finditer(pattern, text, flags))
    return matches[-1] if matches else None


def parse_tb_log(text: str | None, b: dict, mode: str) -> dict:
    """Parse testbench output lines from a C-sim or co-sim log."""
    out: dict = {
        "present": text is not None,
        "pass": False,
        "testbench_pass": False,
        "flow_pass": False,
        "golden": None,
        "boundary": None,
        "back_to_back": None,
        "framing_reset": None,
    }
    if text is None:
        return out
    lines = text.splitlines()
    out["testbench_pass"] = any(re.match(r"^PASS \S+ testbench\s*$", l) for l in lines)
    if mode == "csim":
        m = re.search(r"CSim done with (\d+) errors", text)
        out["flow_errors"] = int(m.group(1)) if m else None
        out["flow_pass"] = bool(m and int(m.group(1)) == 0)
    else:
        out["flow_pass"] = "C/RTL co-simulation finished: PASS" in text
        out["flow_errors"] = 0 if out["flow_pass"] else None
    out["pass"] = bool(out["testbench_pass"] and out["flow_pass"])

    if b["kind"] == "filter":
        m = last_match(r"^IIR golden: (\d+) values, (\d+) mismatches, (\d+) framing errors\s*$", text, re.M)
        if m:
            out["golden"] = {
                "values": int(m.group(1)),
                "mismatches": int(m.group(2)),
                "framing_errors": int(m.group(3)),
            }
        m = last_match(r"^IIR framing/reset: (\d+) mismatches, (\d+) protocol errors\s*$", text, re.M)
        if m:
            out["framing_reset"] = {"mismatches": int(m.group(1)), "protocol_errors": int(m.group(2))}
        m = last_match(r"^IIR back-to-back (\d+) samples: (\d+) mismatches\s*$", text, re.M)
        if m:
            out["back_to_back"] = {"samples": int(m.group(1)), "mismatches": int(m.group(2))}
        out["pass"] = bool(out["pass"] and out["golden"] and out["framing_reset"]
                           and out["back_to_back"]
                           and out["golden"]["mismatches"] == 0
                           and out["golden"]["framing_errors"] == 0
                           and out["framing_reset"]["mismatches"] == 0
                           and out["framing_reset"]["protocol_errors"] == 0
                           and out["back_to_back"]["mismatches"] == 0)
        return out

    if b["model"] == "cnn":
        m = last_match(
            r"^CNN \w+ golden: (\d+)/(\d+) vectors, (\d+)/(\d+) logit fields, "
            r"(\d+)/(\d+) predictions agree, (\d+) deviations\s*$", text, re.M)
        if m:
            out["golden"] = {
                "vectors": int(m.group(1)), "total_vectors": int(m.group(2)),
                "logit_fields": int(m.group(3)), "total_logit_fields": int(m.group(4)),
                "predictions_agree": int(m.group(5)), "total_predictions": int(m.group(6)),
                "deviations": int(m.group(7)),
            }
    else:
        m = last_match(
            r"^SNN \w+ golden: (\d+)/(\d+) vectors, (\d+)/(\d+) spike bits, "
            r"(\d+)/(\d+) logit fields, (\d+)/(\d+) predictions agree, "
            r"(\d+)/(\d+) activity counters agree, (\d+) deviations\s*$", text, re.M)
        if m:
            out["golden"] = {
                "vectors": int(m.group(1)), "total_vectors": int(m.group(2)),
                "spike_bits": int(m.group(3)), "total_spike_bits": int(m.group(4)),
                "logit_fields": int(m.group(5)), "total_logit_fields": int(m.group(6)),
                "predictions_agree": int(m.group(7)), "total_predictions": int(m.group(8)),
                "activity_counters_agree": int(m.group(9)), "total_activity_counters": int(m.group(10)),
                "deviations": int(m.group(11)),
            }
    tag = r"(?:CNN|SNN) \w+"
    m = last_match(rf"^{tag} boundary: (\d+)/(\d+) cases, (\d+) deviations\s*$", text, re.M)
    if m:
        out["boundary"] = {"cases": int(m.group(1)), "total_cases": int(m.group(2)),
                           "deviations": int(m.group(3))}
    m = last_match(rf"^{tag} back-to-back: (\d+) deviations\s*$", text, re.M)
    if m:
        out["back_to_back"] = {"deviations": int(m.group(1))}
    g = out["golden"]
    out["pass"] = bool(out["pass"] and g and g["deviations"] == 0
                       and g["vectors"] > 0
                       and out["boundary"] and out["boundary"]["deviations"] == 0
                       and out["back_to_back"] and out["back_to_back"]["deviations"] == 0
                       and out["boundary"]["cases"] == out["boundary"]["total_cases"])
    return out


def parse_count_pct(s: str) -> dict:
    s = s.strip()
    if s in ("-", "", "N/A"):
        return {"raw": s or "-", "count": 0, "percent": None}
    m = re.match(r"^(\d+)(?:\s*\(([\d.]+)%\))?$", s)
    if not m:
        return {"raw": s, "count": None, "percent": None}
    return {"raw": s, "count": int(m.group(1)),
            "percent": float(m.group(2)) if m.group(2) else None}


def parse_num(s: str):
    s = s.strip().replace(",", "")
    if s in ("-", "", "N/A"):
        return None
    try:
        v = float(s)
        return int(v) if v.is_integer() else v
    except ValueError:
        return None


def parse_compile_report(path: Path | None, b: dict) -> dict:
    text = read_text(path)
    out: dict = {"present": text is not None, "summary": None}
    if text is None:
        return out
    top = b["top"]
    for line in text.splitlines():
        if not line.startswith("|"):
            continue
        raw_cells = [c.strip() for c in line.split("|")]
        if len(raw_cells) < 17:
            continue
        cells = raw_cells[1:-1]
        if len(cells) != 15:
            continue
        name = cells[0].lstrip("+*").strip()
        if cells[0].startswith("+") and name == top:
            out["summary"] = {
                "issue_type": cells[1],
                "violation_type": cells[2],
                "iteration_latency": parse_num(cells[3]),
                "interval_cycles": parse_num(cells[4]),
                "trip_count": parse_num(cells[5]),
                "pipelined": cells[6],
                "latency_cycles": parse_num(cells[7]),
                "latency_ns": parse_num(cells[8]),
                "slack_ns": parse_num(cells[9]),
                "bram": parse_count_pct(cells[10]),
                "dsp": parse_count_pct(cells[11]),
                "ff": parse_count_pct(cells[12]),
                "lut": parse_count_pct(cells[13]),
                "uram": parse_count_pct(cells[14]),
            }
            out["summary"]["raw_row"] = line.strip()
            break
    # Top-level loop violation rows in the summary table.
    violations = []
    for line in text.splitlines():
        if not line.startswith("|") or line.startswith("|+") or line.startswith("| "):
            continue
        raw_cells = [c.strip() for c in line.split("|")]
        if len(raw_cells) < 17:
            continue
        cells = raw_cells[1:-1]
        if len(cells) == 15 and cells[1] not in ("-", "") or (len(cells) == 15 and cells[2] not in ("-", "")):
            violations.append(cells[0])
    out["violating_rows"] = violations
    return out


def parse_pnr_report(path: Path | None) -> dict:
    text = read_text(path)
    out: dict = {"present": text is not None}
    if text is None:
        return out
    m = re.search(r"== Place & Route Resource Summary\s*\n=+\n(.*?)\n=+", text, re.S)
    res = {}
    if m:
        for key in ("LUT", "FF", "DSP", "BRAM", "URAM", "SRL"):
            mm = re.search(rf"^{key}:\s+(\d+)", m.group(1), re.M)
            res[key.lower()] = int(mm.group(1)) if mm else None
    out["resources"] = res
    out["timing_met"] = "* Timing was met" in text and "* Timing was NOT met" not in text
    timing = {}
    for label, key in (("Target", "target_ns"), ("Post-Synthesis", "post_synthesis_ns"),
                       ("Post-Route", "post_route_ns")):
        mm = re.search(rf"\|\s*{re.escape(label)}\s*\|\s*([\d.]+)\s*\|", text)
        timing[key] = float(mm.group(1)) if mm else None
    out["timing"] = timing
    # First timing path slack (useful summary alongside routed report).
    mm = re.search(r"\|\s*Path1\s*\|\s*([-\d.]+)\s*\|", text)
    out["worst_path_slack_ns"] = float(mm.group(1)) if mm else None
    return out


def parse_timing_routed(path: Path | None) -> dict:
    text = read_text(path)
    out: dict = {"present": text is not None}
    if text is None:
        return out
    lines = text.splitlines()
    for i, line in enumerate(lines):
        if "WNS(ns)" in line and "TNS(ns)" in line:
            j = i + 1
            while j < len(lines) and (not lines[j].strip() or set(lines[j].strip()) <= {"-", " "}):
                j += 1
            if j < len(lines):
                vals = lines[j].split()
                keys = ["wns_ns", "tns_ns", "tns_failing_endpoints", "tns_total_endpoints",
                        "whs_ns", "ths_ns", "ths_failing_endpoints", "ths_total_endpoints",
                        "wpws_ns", "tpws_ns", "tpws_failing_endpoints", "tpws_total_endpoints"]
                if len(vals) >= len(keys):
                    for k, v in zip(keys, vals[:len(keys)]):
                        out[k] = int(float(v)) if "endpoints" in k else float(v)
            break
    out["timing_constraints_met"] = "All user specified timing constraints are met" in text
    m = re.search(r"^ap_clk\s+\{[^}]*\}\s+([\d.]+)\s+([\d.]+)", text, re.M)
    if m:
        out["clock_period_ns"] = float(m.group(1))
        out["clock_frequency_mhz"] = float(m.group(2))
    return out


def parse_util_routed(path: Path | None) -> dict:
    text = read_text(path)
    out: dict = {"present": text is not None}
    if text is None:
        return out
    wanted = {
        "Slice LUTs": "slice_luts",
        "Slice Registers": "slice_registers",
        "LUT as Memory": "lut_as_memory",
        "LUT as Shift Register": "lut_as_shift_register",
        "Block RAM Tile": "block_ram_tile",
        "RAMB36/FIFO*": "ramb36",
        "RAMB18": "ramb18",
        "DSPs": "dsp",
    }
    rows: dict[str, dict] = {}
    for line in text.splitlines():
        if not line.startswith("|"):
            continue
        cells = [c.strip() for c in line.split("|")[1:-1]]
        if len(cells) >= 6 and cells[0] in wanted:
            try:
                used = float(cells[1])
            except ValueError:
                continue
            pct = None
            try:
                pct = float(cells[5])
            except ValueError:
                pass
            rows[wanted[cells[0]]] = {
                "used": int(used) if used.is_integer() else used,
                "available": parse_num(cells[4]),
                "util_percent": pct,
            }
    for k, v in rows.items():
        out[k] = v
    out["dsp"] = out.get("dsp", out.get("dsp"))
    out["slice_luts"] = out.get("slice_luts")
    return out


def parse_fmax(compile_log: str | None) -> float | None:
    if not compile_log:
        return None
    m = last_match(r"Estimated Fmax:\s*([\d.]+)\s*MHz", compile_log)
    return float(m.group(1)) if m else None


def parse_cosim_rpt(path: Path | None) -> dict:
    text = read_text(path)
    out: dict = {"present": text is not None}
    if text is None:
        return out
    m = re.search(
        r"\|\s*Verilog\|\s*(\w+)\|\s*([-\d.]+)\|\s*([-\d.]+)\|\s*([-\d.]+)\|"
        r"\s*([-\d.]+)\|\s*([-\d.]+)\|\s*([-\d.]+)\|\s*([-\d.]+)\|", text)
    if m:
        out["status"] = m.group(1)
        out["latency_min_cycles"] = int(float(m.group(2)))
        out["latency_avg_cycles"] = int(float(m.group(3)))
        out["latency_max_cycles"] = int(float(m.group(4)))
        out["interval_min_cycles"] = int(float(m.group(5)))
        out["interval_avg_cycles"] = int(float(m.group(6)))
        out["interval_max_cycles"] = int(float(m.group(7)))
        out["total_execution_cycles"] = int(float(m.group(8)))
    return out


def parse_lat_rpt(path: Path | None) -> dict:
    text = read_text(path)
    if text is None:
        return {"present": False}
    out = {"present": True}
    for k, v in re.findall(r"^\$(\w+)\s*=\s*\"([^\"]+)\"", text, re.M):
        out[k.lower()] = int(v) if v.isdigit() else v
    return out


def parse_impl_log(text: str | None) -> dict:
    if text is None:
        return {"present": False}
    out = {"present": True}
    m = last_match(
        r"worst setup slack \(WNS\)=([-\d.]+), worst hold slack \(WHS\)=([-\d.]+), "
        r"total pulse width slack\(TPWS\)=([-\d.]+), number of unrouted nets=(\d+)", text)
    if m:
        out["wns_ns"] = float(m.group(1))
        out["whs_ns"] = float(m.group(2))
        out["tpws_ns"] = float(m.group(3))
        out["unrouted_nets"] = int(m.group(4))
    out["timing_met"] = "Timing met" in text and "Timing NOT met" not in text
    return out


def parse_assets_test(path: Path | None) -> dict:
    if path is None or not path.exists():
        return {"present": False}
    try:
        data = json.loads(path.read_text())
    except Exception as exc:  # pragma: no cover
        return {"present": True, "error": str(exc)}
    checks = data.get("checks", data) if isinstance(data, dict) else {}
    passed = None
    if isinstance(checks, dict):
        if "pass" in checks and isinstance(checks["pass"], bool):
            passed = checks["pass"]
        else:
            vals = [v.get("pass") for v in checks.values() if isinstance(v, dict) and "pass" in v]
            if vals:
                passed = all(vals)
    return {"present": True, "pass": passed, "summary": data if not isinstance(checks, dict) else None}


def collect_build(b: dict) -> tuple[dict, dict]:
    name = b["name"]
    comp_dir = b["component_dir"]
    csim_log = read_text(log_path(b, "csim"))
    cosim_log = read_text(log_path(b, "cosim"))
    compile_log = read_text(log_path(b, "compile"))
    impl_log = read_text(log_path(b, "impl"))
    package_log = read_text(log_path(b, "package"))
    syn_wd = comp_dir / b["syn_work_dir"]
    csim_wd = comp_dir / b["csim_work_dir"]
    reports_dir = syn_wd / "reports"
    verilog_report_dir = syn_wd / "hls" / "impl" / "verilog" / "report"
    sim_report_dir = syn_wd / "hls" / "sim" / "report" / "verilog"

    compile_rpt = parse_compile_report(reports_dir / "hls_compile.rpt", b)
    pnr_rpt = parse_pnr_report(reports_dir / "hls_impl_pnr.rpt")
    syn_rpt_present = (reports_dir / "hls_impl_syn.rpt").exists()
    timing_routed = parse_timing_routed(verilog_report_dir / f"{b['top']}_timing_routed.rpt")
    util_routed = parse_util_routed(verilog_report_dir / f"{b['top']}_utilization_routed.rpt")
    cosim_rpt = parse_cosim_rpt(reports_dir / "hls_cosim.rpt")
    sim_reports_exist = sim_report_dir.exists()
    lat_rpt = parse_lat_rpt(sim_report_dir / "lat.rpt")
    impl_summary = parse_impl_log(impl_log)

    csim = parse_tb_log(csim_log, b, "csim")
    cosim = parse_tb_log(cosim_log, b, "cosim")
    if cosim["present"]:
        cosim["quick"] = bool(cosim["golden"] and cosim["golden"].get("total_vectors")
                              and cosim["golden"]["vectors"] < 50) if b["kind"] != "filter" else False

    zips = sorted(str(p.relative_to(ROOT)) for p in syn_wd.glob("*.zip"))
    primary_zip = syn_wd / f"{b['top']}.zip"
    comp_xml = syn_wd / "hls" / "impl" / "ip" / "component.xml"
    ip_package = str(primary_zip.relative_to(ROOT)) if primary_zip.exists() else None

    verification = {
        "kind": b["kind"],
        "model": b["model"],
        "condition": b["condition"],
        "top": b["top"],
        "component": b["component"],
        "config": b["config"],
        "csim": csim,
        "cosim": cosim,
        "cosim_report": cosim_rpt,
        "cosim_latency_rpt": lat_rpt,
        "compile_log_present": compile_log is not None,
        "impl_log_present": impl_log is not None,
        "package_log": {
            "present": package_log is not None,
            "pass": bool(package_log is not None and "PACKAGING COMPLETED" in package_log.upper()
                         or primary_zip.exists()),
        },
        "ip_package": ip_package,
        "ip_package_zips": zips,
        "component_xml": str(comp_xml.relative_to(ROOT)) if comp_xml.exists() else None,
    }

    vr = verification
    comp_lat_cycles = None
    if compile_rpt.get("summary"):
        comp_lat_cycles = compile_rpt["summary"].get("latency_cycles")
    cosim_lat = None
    if "latency_min_cycles" in cosim_rpt:
        cosim_lat = {
            "min_cycles": cosim_rpt["latency_min_cycles"],
            "avg_cycles": cosim_rpt["latency_avg_cycles"],
            "max_cycles": cosim_rpt["latency_max_cycles"],
            "interval_min_cycles": cosim_rpt.get("interval_min_cycles"),
            "interval_avg_cycles": cosim_rpt.get("interval_avg_cycles"),
            "interval_max_cycles": cosim_rpt.get("interval_max_cycles"),
            "min_us_at_100mhz": round(cosim_rpt["latency_min_cycles"] / CLOCK_MHZ, 3),
            "avg_us_at_100mhz": round(cosim_rpt["latency_avg_cycles"] / CLOCK_MHZ, 3),
            "max_us_at_100mhz": round(cosim_rpt["latency_max_cycles"] / CLOCK_MHZ, 3),
        }
    compile_lat = None
    if comp_lat_cycles is not None:
        compile_lat = {
            "cycles": comp_lat_cycles,
            "ns": compile_rpt["summary"].get("latency_ns"),
            "us_at_100mhz": round(comp_lat_cycles / CLOCK_MHZ, 3) if isinstance(comp_lat_cycles, (int, float)) else None,
            "interval_cycles": compile_rpt["summary"].get("interval_cycles"),
        }
    resources = {
        "kind": b["kind"],
        "model": b["model"],
        "condition": b["condition"],
        "top": b["top"],
        "device": TARGET_PART,
        "clock_period_ns": CLOCK_NS,
        "clock_mhz": CLOCK_MHZ,
        "ip_package": ip_package,
        "compile": {
            **compile_rpt,
            "estimated_fmax_mhz": parse_fmax(compile_log),
            "errors": [l for l in (compile_log or "").splitlines() if l.startswith("ERROR:")],
        },
        "implementation": {
            "syn_report_present": syn_rpt_present,
            "pnr": pnr_rpt,
            "impl_log": impl_summary,
            "timing_routed": timing_routed,
            "utilization_routed": util_routed,
            "latency": {
                "compile": compile_lat,
                "cosim": cosim_lat,
            },
        },
        "verification": {
            "csim_pass": csim["pass"],
            "cosim_pass": cosim["pass"],
            "cosim_quick": cosim.get("quick"),
            "csim_golden": csim.get("golden"),
            "cosim_golden": cosim.get("golden"),
        },
    }
    return verification, resources


def copy_artifacts(builds: dict[str, dict]) -> None:
    logs_out = RESULTS / "logs"
    cosim_out = RESULTS / "cosim"
    reports_out = RESULTS / "reports"
    for d in (logs_out, cosim_out, reports_out):
        d.mkdir(parents=True, exist_ok=True)
    for b in builds.values():
        name = b["name"]
        comp_dir, syn_wd = b["component_dir"], b["component_dir"] / b["syn_work_dir"]
        for stage in ("csim", "compile", "cosim", "impl", "package"):
            src = log_path(b, stage)
            if src.exists():
                shutil.copy2(src, logs_out / f"{name}_{stage}.log")
        # Raw reports for evidence.
        rpt_dir = reports_out / name
        rpt_dir.mkdir(parents=True, exist_ok=True)
        for src in (syn_wd / "reports" / "hls_compile.rpt",
                    syn_wd / "reports" / "hls_impl_syn.rpt",
                    syn_wd / "reports" / "hls_impl_pnr.rpt"):
            if src.exists():
                shutil.copy2(src, rpt_dir / src.name)
        vrd = syn_wd / "hls" / "impl" / "verilog" / "report"
        for fname in (f"{b['top']}_timing_routed.rpt", f"{b['top']}_utilization_routed.rpt"):
            src = vrd / fname
            if src.exists():
                shutil.copy2(src, rpt_dir / fname)
        # Co-sim reports.
        cdir = cosim_out / name
        cdir.mkdir(parents=True, exist_ok=True)
        src_rpt = syn_wd / "reports" / "hls_cosim.rpt"
        if src_rpt.exists():
            shutil.copy2(src_rpt, cdir / "hls_cosim.rpt")
        srd = syn_wd / "hls" / "sim" / "report" / "verilog"
        for fname in ("lat.rpt", "result.transaction.rpt"):
            src = srd / fname
            if src.exists():
                shutil.copy2(src, cdir / fname)
        src_log = log_path(b, "cosim")
        if src_log.exists():
            shutil.copy2(src_log, cdir / "cosim.log")


def fmt_val(v, nd=3):
    if v is None:
        return "-"
    if isinstance(v, bool):
        return "yes" if v else "no"
    if isinstance(v, float):
        if v.is_integer():
            return str(int(v))
        return f"{v:.{nd}f}".rstrip("0").rstrip(".") if nd else f"{v:g}"
    return str(v)


def write_summary_md(verification: dict, resources: dict, out_csv: Path, out_md: Path) -> None:
    builds = verification["builds"]
    res_builds = resources["builds"]

    def pnr_res(name: str, key: str):
        return res_builds[name]["implementation"]["pnr"].get("resources", {}).get(key)

    def timing(name: str, key: str):
        return res_builds[name]["implementation"]["timing_routed"].get(key)

    rows = []
    for name, v in builds.items():
        r = res_builds[name]
        cg = v["csim"].get("golden") or {}
        sg = v["cosim"].get("golden") or {}
        if v["kind"] == "filter":
            vec_s = f"{cg.get('values','-')} values / {cg.get('mismatches','-')} mismatches"
            vec_c = f"{sg.get('values','-')} values / {sg.get('mismatches','-')} mismatches"
            dev = (cg.get("mismatches"), sg.get("mismatches"))
        else:
            vec_s = f"{cg.get('vectors','-')}/{cg.get('total_vectors','-')} vectors"
            vec_c = f"{sg.get('vectors','-')}/{sg.get('total_vectors','-')} vectors"
            dev = (cg.get("deviations"), sg.get("deviations"))
        rows.append({
            "build": name,
            "kind": v["kind"],
            "model": v["model"],
            "condition": v["condition"] or "",
            "top": v["top"],
            "csim_pass": v["csim"]["pass"],
            "csim_evidence": vec_s,
            "cosim_pass": v["cosim"]["pass"],
            "cosim_evidence": vec_c,
            "cosim_quick": v["cosim"].get("quick"),
            "csim_deviations": dev[0],
            "cosim_deviations": dev[1],
            "lut": pnr_res(name, "lut"),
            "ff": pnr_res(name, "ff"),
            "dsp": pnr_res(name, "dsp"),
            "bram_equiv": pnr_res(name, "bram"),
            "uram": pnr_res(name, "uram"),
            "srl": pnr_res(name, "srl"),
            "bram_tiles": (r["implementation"]["utilization_routed"].get("block_ram_tile") or {}).get("used"),
            "bram_tile_pct": (r["implementation"]["utilization_routed"].get("block_ram_tile") or {}).get("util_percent"),
            "fmax_est_mhz": r["compile"].get("estimated_fmax_mhz"),
            "compile_latency_cycles": (r["implementation"]["latency"].get("compile") or {}).get("cycles"),
            "compile_latency_us": (r["implementation"]["latency"].get("compile") or {}).get("us_at_100mhz"),
            "cosim_latency_min_cycles": (r["implementation"]["latency"].get("cosim") or {}).get("min_cycles"),
            "cosim_latency_avg_cycles": (r["implementation"]["latency"].get("cosim") or {}).get("avg_cycles"),
            "cosim_latency_max_cycles": (r["implementation"]["latency"].get("cosim") or {}).get("max_cycles"),
            "cosim_latency_avg_us": (r["implementation"]["latency"].get("cosim") or {}).get("avg_us_at_100mhz"),
            "post_synthesis_ns": r["implementation"]["pnr"].get("timing", {}).get("post_synthesis_ns"),
            "post_route_ns": r["implementation"]["pnr"].get("timing", {}).get("post_route_ns"),
            "wns_ns": timing(name, "wns_ns"),
            "tns_ns": timing(name, "tns_ns"),
            "whs_ns": timing(name, "whs_ns"),
            "ths_ns": timing(name, "ths_ns"),
            "tpws_ns": timing(name, "tpws_ns"),
            "timing_met": r["implementation"]["pnr"].get("timing_met"),
            "ip_package": v.get("ip_package") or "",
        })
    fieldnames = list(rows[0].keys()) if rows else []
    with out_csv.open("w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=fieldnames)
        w.writeheader()
        for row in rows:
            w.writerow(row)

    lines = []
    lines.append("# Phase 2 HLS verification and implementation summary\n")
    lines.append(f"Generated: {verification['generated_at']}  ")
    lines.append(f"Target: {verification['device']['part']}, clock {verification['clock_ns']:.0f} ns "
                 f"({verification['clock_mhz']:.0f} MHz), Vitis/Vivado 2026.1 HLS flow.\n")
    lines.append("## Verification\n")
    lines.append("| Build | Kind | C-sim | C-sim evidence | Co-sim (quick subset) | Co-sim evidence | Deviations C-sim/Co-sim |")
    lines.append("|---|---|---|---|---|---|---|")
    for row in rows:
        lines.append(f"| `{row['build']}` | {row['kind']} {row['model']} {row['condition']}".rstrip()
                     + f" | {'PASS' if row['csim_pass'] else 'FAIL'} | {row['csim_evidence']}"
                     + f" | {'PASS' if row['cosim_pass'] else 'FAIL'} | {row['cosim_evidence']}"
                     + f" | {fmt_val(row['csim_deviations'])} / {fmt_val(row['cosim_deviations'])} |")
    lines.append("\nC-sim covers all 50 golden windows per CNN/SNN condition (and all IIR vectors); "
                 "quick co-sim covers 5 golden windows (one per class) + 5 boundary cases + 2 back-to-back calls "
                 "per condition (IIR co-sim covers all framing/reset/warm-start vectors in the TB).\n")

    def res_table(title: str, names: list[str], notes: str = ""):
        lines.append(f"## {title}\n")
        lines.append("| Build | LUT | FF | DSP | BRAM (eq. RAMB18) | BRAM tiles | URAM | SRL | Fmax est. (MHz) | Compile latency (cycles / µs) | Co-sim latency min/avg/max (cycles) | Post-syn (ns) | Post-route (ns) | WNS (ns) | TNS (ns) | WHS (ns) | Timing |")
        lines.append("|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|")
        for name in names:
            row = next(r for r in rows if r["build"] == name)
            lat_c = f"{fmt_val(row['compile_latency_cycles'])} / {fmt_val(row['compile_latency_us'])}"
            lat_s = "/".join(fmt_val(row[k]) for k in
                             ("cosim_latency_min_cycles", "cosim_latency_avg_cycles", "cosim_latency_max_cycles"))
            lines.append(
                f"| `{name}` | {fmt_val(row['lut'])} | {fmt_val(row['ff'])} | {fmt_val(row['dsp'])} | "
                f"{fmt_val(row['bram_equiv'])} | {fmt_val(row['bram_tiles'])} | {fmt_val(row['uram'])} | "
                f"{fmt_val(row['srl'])} | {fmt_val(row['fmax_est_mhz'], 2)} | {lat_c} | {lat_s} | "
                f"{fmt_val(row['post_synthesis_ns'])} | {fmt_val(row['post_route_ns'])} | "
                f"{fmt_val(row['wns_ns'])} | {fmt_val(row['tns_ns'])} | {fmt_val(row['whs_ns'])} | "
                f"{'met' if row['timing_met'] else 'NOT met'} |")
        if notes:
            lines.append(f"\n{notes}\n")

    res_table("IIR filter standalone resources and timing", ["iir_filter"],
              "Filter evidence is kept separate from inference. `BRAM (eq. RAMB18)` is the HLS P&R "
              "BRAM summary (RAMB18-equivalent units); `BRAM tiles` is the Vivado routed utilization "
              "count (RAMB36 tiles; 0 for IIR). Compile latency is HLS `csynth` worst-case; co-sim latency "
              "is the measured valid-operation latency at 100 MHz. µs = cycles / 100 at 100 MHz.")
    cnn_names = [f"cnn_accel_{c}" for c in ("raw", "fir", "iir")]
    snn_names = [f"snn_accel_{c}" for c in ("raw", "fir", "iir")]
    res_table("CNN inference resources and timing", cnn_names,
              "Inference tables use the same HLS P&R units; BRAM tiles = 32.5 tiles (15 RAMB36 + 35 RAMB18) "
              "for each condition. Latency includes the full one-window call (input load, all layers, head).")
    res_table("SNN inference resources and timing", snn_names,
              "SNN latency includes the PL spike encoder and all 50 temporal steps (three layers per step). "
              "The HLS compile estimate lists no DSP (spike-driven integer additions only), while placement/route "
              "maps 1 DSP48E1 in the input-load index pipeline.")
    lines.append("## IP packages\n")
    lines.append("| Build | Primary package | Component XML |")
    lines.append("|---|---|---|")
    for name, v in builds.items():
        lines.append(f"| `{name}` | `{v.get('ip_package') or '-'}` | `{v.get('component_xml') or '-'}` |")
    lines.append("\nUnit/interpretation notes: the HLS P&R resource summary reports BRAM in "
                 "RAMB18-equivalent units (for CNN: 65 = 15 RAMB36 x 2 + 35 RAMB18); the Vivado "
                 "utilization report counts 32.5 Block RAM tiles (23.21% of 140). HLS compile-estimate "
                 "resources (in `resources.json`) are pre-implementation estimates and differ from placed/routed "
                 "utilization. HLS `csynth` latency is the static worst-case bound (IIR includes the malformed-frame "
                 "drain loop; valid-frame co-sim latency is bounded by measured min/avg/max).\n")
    out_md.write_text("\n".join(lines))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--only", nargs="+", metavar="BUILD", help="build names to run (default all 7)")
    ap.add_argument("--collect-only", action="store_true", help="skip all generation/build stages; only collect existing outputs")
    ap.add_argument("--skip-assets", action="store_true")
    ap.add_argument("--skip-csim", action="store_true")
    ap.add_argument("--skip-compile", action="store_true")
    ap.add_argument("--skip-cosim", action="store_true")
    ap.add_argument("--skip-impl", action="store_true")
    ap.add_argument("--skip-package", action="store_true")
    ap.add_argument("--full-cosim", action="store_true", help="do not set HLS_TB_QUICK=1 for co-simulation")
    ap.add_argument("--keep-going", action="store_true", help="continue after a failing build stage")
    args = ap.parse_args()

    builds = make_builds()
    if args.only:
        unknown = [n for n in args.only if n not in builds]
        if unknown:
            ap.error(f"unknown build(s): {unknown}; choices: {list(builds)}")
        selected = {n: builds[n] for n in args.only}
    else:
        selected = builds

    run_any = not args.collect_only
    if run_any and not args.skip_assets:
        # The generator imports the frozen ml/ package (torch/numpy), which
        # lives in the project virtualenv even when this driver is run with
        # the system python3.
        venv_py = ROOT / ".venv" / "bin" / "python"
        py = str(venv_py) if venv_py.exists() else sys.executable
        rc = run_cmd([py, str(ROOT / "scripts" / "gen_hls_assets.py")], ROOT, None)
        if rc != 0:
            print("Asset generation failed", file=sys.stderr)
            return rc
        rc = run_cmd([py, str(ROOT / "scripts" / "test_hls_assets.py")], ROOT, None)
        if rc != 0:
            print("Asset verification failed", file=sys.stderr)
            return rc

    stages = [
        ("csim", args.skip_csim),
        ("compile", args.skip_compile),
        ("cosim", args.skip_cosim),
        ("impl", args.skip_impl),
        ("package", args.skip_package),
    ]
    failed = []
    if run_any:
        for name, b in selected.items():
            for stage, skip in stages:
                if skip:
                    continue
                rc = run_stage(b, stage, args.full_cosim)
                if rc != 0:
                    failed.append((name, stage, rc))
                    print(f"STAGE FAILED: {name} {stage} rc={rc}", file=sys.stderr, flush=True)
                    if not args.keep_going:
                        break
            if failed and not args.keep_going:
                break

    if failed and not args.keep_going:
        print("Build stopped after failure; rerun with --keep-going to continue.", file=sys.stderr)

    # Always collect from the on-disk build outputs (all builds if no --only, so the
    # summary stays complete even for targeted rebuilds).
    collect_set = builds if args.only is None else builds
    RESULTS.mkdir(parents=True, exist_ok=True)
    verification = {
        "schema": "hls-verification-v1",
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "protocol": "v1.1",
        "device": DEVICE,
        "clock_ns": CLOCK_NS,
        "clock_mhz": CLOCK_MHZ,
        "vitis_version": "2026.1",
        "tool_commands": {
            "csim": "vitis-run --mode hls --csim --config <cfg> --work_dir <wd>",
            "compile": "v++ -c --mode hls --config <cfg> --work_dir <wd>",
            "cosim_quick": "HLS_TB_QUICK=1 vitis-run --mode hls --cosim --config <cfg> --work_dir <wd>",
            "cosim_full": "vitis-run --mode hls --cosim --config <cfg> --work_dir <wd>",
            "impl": "vitis-run --mode hls --impl --config <cfg> --work_dir <wd>",
            "package": "vitis-run --mode hls --package --config <cfg> --work_dir <wd>",
        },
        "assets": {
            "manifest": "hardware/hls/generated/manifest.json",
            "manifest_sha256": (hashlib.sha256((HLS / "generated" / "manifest.json").read_bytes()).hexdigest()
                                if (HLS / "generated" / "manifest.json").exists() else None),
            "assets_test": parse_assets_test(RESULTS / "assets_test.json"),
        },
        "cosim_policy": (
            "Full C-sim on all 50 golden vectors (CNN/SNN) or all generated vectors (IIR); "
            "quick C/RTL co-sim on 5 golden vectors (one per class: indices 0,10,20,30,40), "
            "5 boundary cases and 2 back-to-back calls per CNN/SNN condition; IIR co-sim covers "
            "all golden/warm-start/reset/framing vectors in its testbench."
        ),
        "builds": {},
    }
    resources = {
        "schema": "hls-resources-v1",
        "generated_at": verification["generated_at"],
        "protocol": "v1.1",
        "device": DEVICE,
        "clock_ns": CLOCK_NS,
        "clock_mhz": CLOCK_MHZ,
        "notes": {
            "bram_pnr_summary": "HLS P&R 'BRAM' summary counts RAMB18-equivalent units (RAMB36 x 2 + RAMB18).",
            "bram_utilization": "Vivado routed utilization 'Block RAM Tile' is in RAMB36 tiles (device has 140 tiles / 280 RAMB18).",
            "latency_compile": "HLS csynth static latency report (cycles and ns); worst-case bound including control/drain loops.",
            "latency_cosim": "Measured C/RTL co-simulation Verilog latency from hls_cosim.rpt / lat.rpt; us at 100 MHz = cycles / 100.",
            "timing": "WNS/TNS/WHS/THS/TPWS from Vivado routed timing report (100 MHz target, 10 ns period, 27% synthesis uncertainty).",
        },
        "builds": {},
    }
    for name, b in builds.items():
        v, r = collect_build(b)
        verification["builds"][name] = v
        resources["builds"][name] = r

    copy_artifacts(builds)
    (RESULTS / "verification.json").write_text(json.dumps(verification, indent=2, sort_keys=False) + "\n")
    (RESULTS / "resources.json").write_text(json.dumps(resources, indent=2, sort_keys=False) + "\n")
    write_summary_md(verification, resources, RESULTS / "summary.csv", RESULTS / "summary.md")

    print("\n=== Summary ===")
    for name, v in verification["builds"].items():
        print(f"{name:18s} csim={'PASS' if v['csim']['pass'] else 'FAIL'} "
              f"cosim={'PASS' if v['cosim']['pass'] else 'FAIL'} "
              f"package={'yes' if v['ip_package'] else 'no'}")
    print(f"Wrote {RESULTS.relative_to(ROOT)}/verification.json, resources.json, summary.csv, summary.md")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
