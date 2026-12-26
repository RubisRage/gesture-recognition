#!/usr/bin/env python3
"""Qualify the frozen FIR Compiler standalone at 100 MHz on the PYNQ-Z2 part.

Creates the FIR Compiler v7.2 IP with the configuration frozen in
ml/coeffs/fir.json (via the derived real COE from scripts/gen_fir_coe.py),
verifies the generated MIF against the frozen Q15 coefficients, runs Vivado
synthesis and implementation with a 10 ns aclk constraint, and saves the
resource/timing reports and a machine-readable summary under results/fir_compiler/.

Usage:
  python3 scripts/run_fir_qual.py
  python3 scripts/run_fir_qual.py --work-dir results/fir_compiler/work --keep
"""
from __future__ import annotations

import argparse
import json
import re
import shlex
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))

from gen_fir_coe import check_mif, load_frozen, write_real_coe  # noqa: E402

SETTINGS = "$HOME/tools/xilinx-sdu/2026.1/Vivado/settings64.sh"
PART = "xc7z020clg400-1"
CLOCK_NS = 10.0
CLOCK_MHZ = 100.0


def run_shell(cmd: str, cwd: Path, log_path: Path, timeout: int) -> int:
    with log_path.open("w") as log:
        log.write(f"$ {cmd}\n\n")
        log.flush()
        proc = subprocess.run(["bash", "-c", cmd], cwd=cwd, stdout=log,
                              stderr=subprocess.STDOUT, timeout=timeout, text=True)
        log.write(f"\n[exit code {proc.returncode}]\n")
    return proc.returncode


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--work-dir", type=Path, default=ROOT / "results" / "fir_compiler" / "work")
    ap.add_argument("--results-dir", type=Path, default=ROOT / "results" / "fir_compiler")
    ap.add_argument("--timeout", type=int, default=1800)
    args = ap.parse_args()

    work_dir = args.work_dir.resolve()
    results_dir = args.results_dir.resolve()
    work_dir.mkdir(parents=True, exist_ok=True)
    results_dir.mkdir(parents=True, exist_ok=True)

    q, n, bits = load_frozen()
    coe = results_dir / "fir_real.coe"
    write_real_coe(coe, q, bits)
    xdc = work_dir / "fir_standalone.xdc"
    xdc.write_text(
        "create_clock -period %.3f -name aclk [get_ports aclk]\n"
        "set_input_delay 1.000 -clock aclk [get_ports {aresetn s_axis_data_tvalid s_axis_data_tdata* m_axis_data_tready}]\n"
        "set_output_delay 1.000 -clock aclk [get_ports {s_axis_data_tready m_axis_data_tvalid m_axis_data_tdata*}]\n" % CLOCK_NS
    )

    tcl = work_dir / "fir_qual.tcl"
    tcl.write_text(
        "set work {%(work)s}\n"
        "set results {%(results)s}\n"
        "set coe {%(coe)s}\n"
        "set xdc {%(xdc)s}\n"
        "create_project p {%(work)s/p} -part %(part)s -force\n"
        "set_property target_language VHDL [current_project]\n"
        "create_ip -name fir_compiler -vendor xilinx.com -library ip -version 7.2 -module_name d_fir_0_0\n"
        "set p [get_ips d_fir_0_0]\n"
        "set_property -dict [list CONFIG.CoefficientSource COE_File CONFIG.Coefficient_File $coe] $p\n"
        "foreach {k v} {\n"
        "  Filter_Type Single_Rate\n"
        "  Rate_Change_Type Integer\n"
        "  Coefficient_Sign Signed\n"
        "  Coefficient_Structure Symmetric\n"
        "  Coefficient_Sets 1\n"
        "  Quantization Quantize_Only\n"
        "  Coefficient_Width 16\n"
        "  Coefficient_Fractional_Bits 15\n"
        "  Data_Width 16\n"
        "  Data_Fractional_Bits 0\n"
        "  Output_Rounding_Mode Convergent_Rounding_to_Even\n"
        "  Output_Width 17\n"
        "  Number_Channels 6\n"
        "  Channel_Sequence Basic\n"
        "  Clock_Frequency 100\n"
        "  Has_ARESETn true\n"
        "  M_DATA_Has_TREADY true\n"
        "  DATA_Has_TLAST Not_Required\n"
        "} {\n"
        "  set_property CONFIG.$k $v $p\n"
        "}\n"
        "generate_target all $p\n"
        "set fp [open {%(results)s/qual_config.txt} w]\n"
        "puts $fp \"C_DATA_MEMTYPE=[get_property CONFIG.C_DATA_MEMTYPE $p]\"\n"
        "puts $fp \"C_DATA_MEM_PACKING=[get_property CONFIG.C_DATA_MEM_PACKING $p]\"\n"
        "puts $fp \"C_LATENCY=[get_property CONFIG.C_LATENCY $p]\"\n"
        "puts $fp \"C_COEF_FILE_LINES=[get_property CONFIG.C_COEF_FILE_LINES $p]\"\n"
        "close $fp\n"
        "file copy -force {%(work)s/p/p.gen/sources_1/ip/d_fir_0_0/d_fir_0_0.mif} {%(results)s/d_fir_0_0.mif}\n"
        "close_project\n"
        "read_xdc $xdc\n"
        "read_ip {%(work)s/p/p.srcs/sources_1/ip/d_fir_0_0/d_fir_0_0.xci}\n"
        "synth_design -top d_fir_0_0 -part %(part)s -mode out_of_context\n"
        "opt_design\n"
        "place_design\n"
        "route_design\n"
        "set wns [get_property SLACK [get_timing_paths -delay_type max -max_paths 1 -nworst 1]]\n"
        "set whs [get_property SLACK [get_timing_paths -delay_type min -max_paths 1 -nworst 1]]\n"
        "set fp [open {%(results)s/timing_slack.txt} w]\n"
        "puts $fp \"WNS=$wns\"\n"
        "puts $fp \"WHS=$whs\"\n"
        "close $fp\n"
        "report_timing_summary -delay_type min_max -report_unconstrained -max_paths 10 -file {%(results)s/timing_summary.rpt}\n"
        "report_timing -delay_type max -max_paths 5 -nworst 1 -file {%(results)s/timing_setup.rpt}\n"
        "report_timing -delay_type min -max_paths 5 -nworst 1 -file {%(results)s/timing_hold.rpt}\n"
        "report_utilization -file {%(results)s/utilization.rpt}\n"
        "report_utilization -hierarchical -file {%(results)s/utilization_hierarchical.rpt}\n"
        "report_clock_utilization -file {%(results)s/clock_utilization.rpt}\n"
        "report_design_analysis -complexity -file {%(results)s/design_analysis.rpt}\n"
        "puts \"QUAL_DONE WNS=$wns WHS=$whs\"\n"
        % {"work": work_dir, "results": results_dir, "coe": coe, "xdc": xdc, "part": PART}
    )

    log = work_dir / "vivado_qual.log"
    cmd = (f"source {SETTINGS} >/dev/null 2>&1 && "
           f"vivado -mode batch -nojournal -nolog -source {shlex.quote(str(tcl))}")
    print("Running Vivado FIR standalone synthesis + implementation ...", flush=True)
    rc = run_shell(cmd, work_dir, log, args.timeout)
    if rc != 0:
        print(f"Vivado qualification failed; see {log}", file=sys.stderr)
        tail = log.read_text(errors="replace").splitlines()[-40:]
        print("\n".join(tail), file=sys.stderr)
        return 1

    mif = results_dir / "d_fir_0_0.mif"
    mif_ok = mif.exists() and check_mif(mif, q, n)
    cfg = {}
    cfg_path = results_dir / "qual_config.txt"
    if cfg_path.exists():
        for line in cfg_path.read_text().splitlines():
            if "=" in line:
                k, v = line.split("=", 1)
                cfg[k.strip()] = v.strip()
    slack = {}
    slack_path = results_dir / "timing_slack.txt"
    if slack_path.exists():
        for line in slack_path.read_text().splitlines():
            if "=" in line:
                k, v = line.split("=", 1)
                try:
                    slack[k.strip()] = float(v.strip())
                except ValueError:
                    pass
    # Parse utilization values from report_utilization.
    util = {}
    util_path = results_dir / "utilization.rpt"
    if util_path.exists():
        text = util_path.read_text(errors="replace")
        for key, pat in [
            ("lut", r"\|\s*Slice LUTs\s*\|\s*(\d+)\s*\|"),
            ("ff", r"\|\s*Slice Registers\s*\|\s*(\d+)\s*\|"),
            ("bram", r"\|\s*Block RAM Tile\s*\|\s*([0-9.]+)\s*\|"),
            ("dsp", r"\|\s*DSPs\s*\|\s*(\d+)\s*\|"),
        ]:
            m = re.search(pat, text)
            if m:
                util[key] = float(m.group(1)) if "." in m.group(1) else int(m.group(1))
    wns = slack.get("WNS")
    whs = slack.get("WHS")
    timing_ok = wns is not None and whs is not None and wns >= 0.0 and whs >= 0.0
    config_ok = cfg.get("C_DATA_MEMTYPE") == "1" and cfg.get("C_LATENCY") == "37"
    passed = bool(mif_ok and config_ok and timing_ok)

    summary = {
        "schema": "fir-standalone-qual-v1",
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "part": PART,
        "tool": "Vivado 2026.1",
        "clock_mhz": CLOCK_MHZ,
        "clock_period_ns": CLOCK_NS,
        "input_delay_ns": 1.0,
        "output_delay_ns": 1.0,
        "frozen_coefficients": str(Path("ml/coeffs/fir.json")),
        "derived_coe": str(coe.relative_to(ROOT)),
        "mif_check": "PASS" if mif_ok else "FAIL",
        "config": cfg,
        "wns_ns": wns,
        "whs_ns": whs,
        "timing_met": timing_ok,
        "utilization": util,
        "pass": passed,
        "artifacts": {
            "timing_summary": str((results_dir / "timing_summary.rpt").relative_to(ROOT)),
            "timing_setup": str((results_dir / "timing_setup.rpt").relative_to(ROOT)),
            "timing_hold": str((results_dir / "timing_hold.rpt").relative_to(ROOT)),
            "utilization": str(util_path.relative_to(ROOT)),
            "utilization_hierarchical": str((results_dir / "utilization_hierarchical.rpt").relative_to(ROOT)),
            "clock_utilization": str((results_dir / "clock_utilization.rpt").relative_to(ROOT)),
            "design_analysis": str((results_dir / "design_analysis.rpt").relative_to(ROOT)),
            "mif": str(mif.relative_to(ROOT)),
            "coe": str(coe.relative_to(ROOT)),
            "vivado_log": str(log.relative_to(ROOT)),
        },
    }
    (results_dir / "fir_qualification.json").write_text(json.dumps(summary, indent=2) + "\n")
    md = [
        "# FIR Compiler standalone qualification",
        "",
        f"- Part: `{PART}`, clock {CLOCK_NS:.1f} ns ({CLOCK_MHZ:.0f} MHz), I/O delays 1 ns",
        f"- Frozen coefficients: `ml/coeffs/fir.json`; derived real COE: `{coe.relative_to(ROOT)}`",
        f"- Generated MIF vs frozen Q15 coefficients: **{summary['mif_check']}**",
        f"- Configuration: `{cfg}`",
        f"- Setup WNS: **{wns} ns**; Hold WHS: **{whs} ns**",
        f"- Utilization: `{util}`",
        f"- Result: **{'PASS' if passed else 'FAIL'}**",
        "",
        "Reports: `timing_summary.rpt`, `timing_setup.rpt`, `timing_hold.rpt`, "
        "`utilization.rpt`, `utilization_hierarchical.rpt`, `clock_utilization.rpt`, "
        "`design_analysis.rpt`.",
        "",
    ]
    (results_dir / "summary.md").write_text("\n".join(md))
    print(json.dumps({k: summary[k] for k in
                      ("mif_check", "config", "wns_ns", "whs_ns", "timing_met",
                       "utilization", "pass")}, indent=2))
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
