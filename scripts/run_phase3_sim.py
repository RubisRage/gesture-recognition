#!/usr/bin/env python3
"""Generate Phase 3 reference vectors and run the RTL/integration simulations.

Vectors are regenerated from the frozen fixed-point models in ml/filters.py
(and the dataset's real count slices); the integration testbenches compare
every filtered sample, warm/cold/restart boundary and live fork output
bit-for-bit against them.

The FIR Compiler simulation model is generated from the frozen FIR
configuration in ml/coeffs/fir.json using the derived real COE file from
scripts/gen_fir_coe.py, then its MIF and key configuration fields are checked.

Usage:
  python3 scripts/run_phase3_sim.py
  python3 scripts/run_phase3_sim.py --only core_fir_replay
  python3 scripts/run_phase3_sim.py --vectors-only
  python3 scripts/run_phase3_sim.py --regenerate-fir-ip
"""
from __future__ import annotations

import argparse
import json
import re
import shlex
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))
sys.path.insert(0, str(ROOT / "ml"))

from filters import IIRFixed, fir_fixed, iir_fixed  # noqa: E402
from gen_fir_coe import check_mif, load_frozen, write_real_coe  # noqa: E402

SETTINGS = "$HOME/tools/xilinx-sdu/2026.1/Vivado/settings64.sh"
GLBL = str(Path.home() / "tools/xilinx-sdu/2026.1/Vivado/data/verilog/src/glbl.v")
PART = "xc7z020clg400-1"
DATASET = ROOT / "dataset" / "dataset_converted" / "session_blanka" / "circle" / "circle_001.csv"
RTL_DIR = ROOT / "hardware" / "rtl"
TB_DIR = ROOT / "hardware" / "tb"
HLS_IIR_VHDL = ROOT / "hardware" / "hls" / "iir_filter" / "build_syn" / "hls" / "impl" / "ip" / "hdl" / "vhdl"

BASE_RTL = [
    "gesture_pkg.vhd",
    "imu_ctrl.vhd",
    "spi_master.vhd",
    "gesture_live_source.vhd",
    "gesture_axi_ctrl.vhd",
    "gesture_replay_source.vhd",
    "gesture_ring_writer.vhd",
    "gesture_fir_filter.vhd",
    "gesture_iir_filter.vhd",
    "gesture_pl_core.vhd",
]

# 25 FIR stimulus rows, 50 IIR rows, 8 live rows.
FIR_BOUND_A = [32767, -32768, 30000, -30000, 1234, -1234]
FIR_BOUND_B = [-32768, 32767, 25000, -25000, 0, 32767]
FIR_SAT = [32767] * 6
IIR_RESTART = [
    [32767, -32768, 30000, -30000, 1234, -1234],
    [-1629, 1898, 4253, 3211, 2622, -4690],
    [-32768, 32767, 25000, -25000, 0, 32767],
    [32767, 32767, 32767, 32767, 32767, 32767],
]
IIR_MID = [
    [12000, -8000, 4000, -2000, 1000, -500],
    [32767, -32768, 12345, -12345, 2222, -2222],
    [1000, 2000, 3000, 4000, 5000, 6000],
    [-32768, 32767, -25000, 25000, -15000, 15000],
    [777, -888, 999, -1111, 2222, -3333],
]
IIR_SINGLE = [[32767, -32768, 30000, -30000, 1234, -1234]]

TESTS = [
    {"tb": "tb_gesture_axi_ctrl", "marker": "TB_GESTURE_AXI_CTRL PASS", "fir": False, "iir": False, "vectors": []},
    {"tb": "tb_gesture_replay_source", "marker": "TB_GESTURE_REPLAY_SOURCE PASS", "fir": False, "iir": False, "vectors": []},
    {"tb": "tb_gesture_ring_writer", "marker": "TB_GESTURE_RING_WRITER PASS", "fir": False, "iir": False, "vectors": []},
    {"tb": "tb_gesture_fir_filter", "marker": "TB_GESTURE_FIR_FILTER PASS", "fir": True, "iir": False, "vectors": ["firvec"]},
    {"tb": "tb_gesture_iir_filter", "marker": "TB_GESTURE_IIR_FILTER PASS", "fir": False, "iir": True, "vectors": ["iirvec"]},
    {"tb": "tb_gesture_live_source", "marker": "TB_GESTURE_LIVE_SOURCE PASS", "fir": False, "iir": False, "vectors": []},
    {"tb": "tb_gesture_core_raw", "marker": "TB_GESTURE_CORE_RAW PASS", "fir": False, "iir": False, "vectors": []},
    {"tb": "tb_gesture_core_fir_replay", "marker": "TB_GESTURE_CORE_FIR_REPLAY PASS", "fir": True, "iir": False, "vectors": ["firvec"]},
    {"tb": "tb_gesture_core_iir_replay", "marker": "TB_GESTURE_CORE_IIR_REPLAY PASS", "fir": False, "iir": True, "vectors": ["iirvec"]},
    {"tb": "tb_gesture_core_fir_live", "marker": "TB_GESTURE_CORE_FIR_LIVE PASS", "fir": True, "iir": False, "vectors": ["firlive"]},
]


def load_real_counts() -> np.ndarray:
    data = np.loadtxt(DATASET, delimiter=",", skiprows=1)
    counts = np.rint(data[:, 2:8])
    if counts.shape[1] != 6:
        raise SystemExit("unexpected dataset column layout")
    return np.clip(counts, -32768, 32767).astype(np.int16)


def write_rows(path: Path, rows: np.ndarray) -> None:
    path.write_text("".join(" ".join(str(int(v)) for v in row) + "\n" for row in rows))


def write_seq_stim(path: Path, seqs: list[int], rows: np.ndarray) -> None:
    path.write_text("".join(
        str(seq) + " " + " ".join(str(int(v)) for v in row) + "\n"
        for seq, row in zip(seqs, rows)
    ))


def live_raw_row(p: int) -> list[int]:
    def pat(i: int) -> int:
        return (p * 37 + i * 11 + 5) % 256

    vals: list[int] = []
    for c in range(6):
        v = pat(2 * c) + 256 * pat(2 * c + 1)
        if v >= 32768:
            v -= 65536
        vals.append(v)
    return vals


def generate_vectors(vec_root: Path) -> dict:
    counts = load_real_counts()

    # FIR warm/cold: real dataset slices with injected boundary/saturation rows.
    fir_warm = np.array([
        FIR_BOUND_A, counts[10], counts[11], counts[12], counts[13],
        counts[14], counts[15], counts[16], counts[17], FIR_BOUND_B,
    ], dtype=np.int16)
    fir_cold = np.array([
        FIR_BOUND_A, counts[50], counts[51], counts[52], counts[53],
        counts[54], counts[55], counts[56], counts[57], FIR_BOUND_B,
    ], dtype=np.int16)
    fir_restart = np.array([
        [179, -1224, -1894, -1012, 2446, -1105],
        [838, -1197, 1690, -86, 337, -1440],
        [538, -22, 1063, -1269, 544, 1693],
        [-163, -1600, -2136, 1811, 25, -1609],
    ], dtype=np.int16)
    fir_single = np.array([[32767] * 6], dtype=np.int16)
    fir_stim = np.vstack([fir_warm, fir_cold, fir_restart, fir_single])
    fir_seqs = list(range(100, 110)) + list(range(200, 210)) + list(range(300, 304)) + [400]

    fir_warm_y = fir_fixed(fir_warm, init="warm")
    fir_cold_y = fir_fixed(fir_cold, init="zero")
    fir_restart_y = fir_fixed(fir_restart, init="warm")
    fir_single_y = fir_fixed(fir_single, init="warm")
    # Warm first output preserves the first real sample (unity DC gain).
    assert int(fir_warm_y[0, 0]) == int(fir_warm[0, 0])
    # Ensure the warm boundary preload actually exercises int16 clamping.
    assert int(np.sum(fir_warm_y == 32767)) > 0

    fir_dir = vec_root / "firvec"
    fir_dir.mkdir(parents=True, exist_ok=True)
    write_seq_stim(fir_dir / "stim.txt", fir_seqs, fir_stim)
    write_rows(fir_dir / "exp_warm.txt", fir_warm_y)
    write_rows(fir_dir / "exp_cold.txt", fir_cold_y)
    write_rows(fir_dir / "exp_restart.txt", fir_restart_y)
    write_rows(fir_dir / "exp_single.txt", fir_single_y)

    # IIR: real slices for warm (rows 0..19) and cold (rows 40..59), then
    # synthetic restart, malformed-frame mid, and single-sample phases.
    iir_warm = counts[0:20].copy()
    iir_cold = counts[40:60].copy()
    iir_restart = np.array(IIR_RESTART, dtype=np.int16)
    iir_mid = np.array(IIR_MID, dtype=np.int16)
    iir_single = np.array(IIR_SINGLE, dtype=np.int16)
    iir_stim = np.vstack([iir_warm, iir_cold, iir_restart, iir_mid, iir_single])
    iir_seqs = (list(range(100, 120)) + list(range(200, 220)) +
                list(range(300, 304)) + list(range(400, 405)) + [500])

    iir_warm_y = iir_fixed(iir_warm, init="warm")
    iir_cold_y = iir_fixed(iir_cold, init="zero")
    iir_restart_y = iir_fixed(iir_restart, init="warm")
    iir_single_y = iir_fixed(iir_single, init="warm")
    stream = IIRFixed(init="warm")
    for row in iir_restart:
        stream.step(row)
    # Malformed rows 400 (short) and 402 (long) produce zero frames and do
    # not advance filter state; valid rows 401, 403, 404 do.
    iir_mid_y = np.array([stream.step(iir_mid[i]) for i in (1, 3, 4)], dtype=np.int16)

    iir_dir = vec_root / "iirvec"
    iir_dir.mkdir(parents=True, exist_ok=True)
    write_seq_stim(iir_dir / "stim.txt", iir_seqs, iir_stim)
    write_rows(iir_dir / "exp_warm.txt", iir_warm_y)
    write_rows(iir_dir / "exp_cold.txt", iir_cold_y)
    write_rows(iir_dir / "exp_rest.txt", iir_restart_y)
    write_rows(iir_dir / "exp_mid.txt", iir_mid_y)
    write_rows(iir_dir / "exp_single.txt", iir_single_y)

    # Live FIR fork: pin-level SPI mock pattern and its warm FIR reference.
    live_raw = np.array([live_raw_row(p) for p in range(8)], dtype=np.int16)
    live_y = fir_fixed(live_raw, init="warm")
    assert np.array_equal(live_y[0], live_raw[0])
    live_dir = vec_root / "firlive"
    live_dir.mkdir(parents=True, exist_ok=True)
    write_rows(live_dir / "vec.txt", np.hstack([live_raw, live_y]))

    return {
        "fir_rows": int(fir_stim.shape[0]),
        "iir_rows": int(iir_stim.shape[0]),
        "iir_mid_rows": int(iir_mid_y.shape[0]),
        "live_rows": int(live_raw.shape[0]),
        "reference": "ml/filters.py::fir_fixed, IIRFixed (bit-exact fixed point)",
        "dataset_slice": str(DATASET.relative_to(ROOT)),
        "fir_warm_saturated_values": int(np.sum(fir_warm_y == 32767)),
        "fir_warm_real_rows": 8,
        "fir_cold_real_rows": 8,
    }


def run_shell(cmd: str, cwd: Path, log_path: Path, timeout: int) -> int:
    with log_path.open("w") as log:
        log.write(f"$ {cmd}\n\n")
        log.flush()
        proc = subprocess.run(
            ["bash", "-c", cmd], cwd=cwd, stdout=log, stderr=subprocess.STDOUT,
            timeout=timeout, text=True,
        )
        log.write(f"\n[exit code {proc.returncode}]\n")
    return proc.returncode


def ensure_fir_ip(work_dir: Path, regenerate: bool = False) -> dict:
    gen_dir = work_dir / "fir_ip"
    out_dir = gen_dir / "out"
    vhd = out_dir / "d_fir_0_0.vhd"
    mif = out_dir / "d_fir_0_0.mif"
    cfg_file = out_dir / "fir_ip_config.txt"
    if not regenerate and vhd.exists() and mif.exists() and cfg_file.exists():
        # Validate cached artifacts before reusing them.
        q, n, _ = load_frozen()
        if check_mif(mif, q, n):
            return {"generated": False, "vhd": str(vhd.relative_to(ROOT)), "mif": str(mif.relative_to(ROOT))}

    gen_dir.mkdir(parents=True, exist_ok=True)
    out_dir.mkdir(parents=True, exist_ok=True)
    q, n, bits = load_frozen()
    coe = gen_dir / "fir_real.coe"
    write_real_coe(coe, q, bits)
    tcl = gen_dir / "gen_fir_ip.tcl"
    tcl.write_text(
        "set root {%s}\n"
        "set coe {%s}\n"
        "set out {%s}\n"
        "create_project p {%s} -part %s -force\n"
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
        "set fp [open {%s} w]\n"
        "puts $fp \"C_DATA_MEMTYPE=[get_property CONFIG.C_DATA_MEMTYPE $p]\"\n"
        "puts $fp \"C_DATA_MEM_PACKING=[get_property CONFIG.C_DATA_MEM_PACKING $p]\"\n"
        "puts $fp \"C_LATENCY=[get_property CONFIG.C_LATENCY $p]\"\n"
        "puts $fp \"C_HAS_ARESETn=[get_property CONFIG.C_HAS_ARESETn $p]\"\n"
        "close $fp\n"
        "file copy -force {%s/p/p.gen/sources_1/ip/d_fir_0_0/sim/d_fir_0_0.vhd} {%s}\n"
        "file copy -force {%s/p/p.gen/sources_1/ip/d_fir_0_0/d_fir_0_0.mif} {%s}\n"
        % (
            ROOT, coe, out_dir, gen_dir / "p", PART,
            cfg_file,
            gen_dir, vhd,
            gen_dir, mif,
        )
    )
    cmd = f"source {SETTINGS} >/dev/null 2>&1 && vivado -mode batch -nojournal -nolog -source {shlex.quote(str(tcl))}"
    log = gen_dir / "vivado.log"
    rc = run_shell(cmd, gen_dir, log, timeout=900)
    if rc != 0 or not vhd.exists() or not mif.exists():
        raise RuntimeError(f"FIR IP generation failed (rc={rc}); see {log}")
    ok = check_mif(mif, q, n)
    cfg = {}
    for line in cfg_file.read_text().splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            cfg[k.strip()] = v.strip()
    if not ok:
        raise RuntimeError(f"generated FIR MIF does not match frozen Q15 coefficients; see {mif}")
    if cfg.get("C_DATA_MEMTYPE") != "1" or cfg.get("C_LATENCY") != "37":
        raise RuntimeError(f"unexpected FIR IP configuration: {cfg}")
    return {
        "generated": True,
        "vhd": str(vhd.relative_to(ROOT)),
        "mif": str(mif.relative_to(ROOT)),
        "mif_check": "PASS",
        "config": cfg,
    }


def select_tests(only: list[str] | None) -> list[dict]:
    if not only:
        return TESTS
    out = []
    for spec in TESTS:
        if any(pat.lower() in spec["tb"].lower() for pat in only):
            out.append(spec)
    return out


def run_test(spec: dict, work_dir: Path, vec_root: Path, fir_ip: dict, results_log_dir: Path, timeout: int) -> dict:
    tb = spec["tb"]
    cwd = work_dir / "tests" / tb
    if cwd.exists():
        shutil.rmtree(cwd)
    cwd.mkdir(parents=True)
    results_log_dir.mkdir(parents=True, exist_ok=True)

    for vec in spec["vectors"]:
        src = (vec_root / vec).resolve()
        (cwd / vec).symlink_to(src)
    fir_vhd = None
    if spec["fir"]:
        src_vhd = (ROOT / fir_ip["vhd"]).resolve()
        src_mif = (ROOT / fir_ip["mif"]).resolve()
        shutil.copy2(src_vhd, cwd / "d_fir_0_0.vhd")
        shutil.copy2(src_mif, cwd / "d_fir_0_0.mif")
        fir_vhd = cwd / "d_fir_0_0.vhd"

    srcs = [RTL_DIR / f for f in BASE_RTL]
    if spec["iir"]:
        hls = sorted(HLS_IIR_VHDL.glob("*.vhd"))
        if not hls:
            raise RuntimeError(f"missing HLS IIR VHDL under {HLS_IIR_VHDL}")
        srcs.extend(hls)
    if fir_vhd is not None:
        srcs.append(fir_vhd)
    srcs.append(TB_DIR / f"{tb}.vhd")

    compile_cmd = (
        f"source {SETTINGS} >/dev/null 2>&1 && "
        "xvhdl --work work -2008 " + " ".join(shlex.quote(str(p)) for p in srcs)
    )
    rc = run_shell(compile_cmd, cwd, cwd / "xvhdl.log", timeout)
    stage_rc = {"xvhdl": rc}
    if rc != 0:
        return _test_result(tb, False, stage_rc, cwd, results_log_dir)

    glbl_cmd = f"source {SETTINGS} >/dev/null 2>&1 && xvlog --work work {shlex.quote(GLBL)}"
    rc = run_shell(glbl_cmd, cwd, cwd / "xvlog_glbl.log", timeout)
    stage_rc["xvlog_glbl"] = rc
    if rc != 0:
        return _test_result(tb, False, stage_rc, cwd, results_log_dir)

    snap = f"snap_{tb}"
    libs = "-L work -L xpm -L unisims_ver"
    if spec["fir"]:
        libs += " -L fir_compiler_v7_2_27"
    elab_cmd = (
        f"source {SETTINGS} >/dev/null 2>&1 && "
        f"xelab {libs} -s {snap} work.{tb} work.glbl"
    )
    rc = run_shell(elab_cmd, cwd, cwd / "xelab.log", timeout)
    stage_rc["xelab"] = rc
    if rc != 0:
        return _test_result(tb, False, stage_rc, cwd, results_log_dir)

    sim_cmd = f"source {SETTINGS} >/dev/null 2>&1 && xsim {snap} -R"
    rc = run_shell(sim_cmd, cwd, cwd / "simulate.log", timeout=timeout)
    stage_rc["xsim"] = rc
    text = (cwd / "simulate.log").read_text(errors="replace")
    pass_marker = spec["marker"] in text
    fail_marker = bool(re.search(r"(TB_\w+\s+FAIL|FAIL:|\bFAIL\b)", text))
    passed = (rc == 0) and pass_marker and not fail_marker
    return _test_result(tb, passed, stage_rc, cwd, results_log_dir, pass_marker=pass_marker)


def _test_result(tb, passed, stage_rc, cwd, results_log_dir, pass_marker=False) -> dict:
    logs = {}
    for name in ("xvhdl.log", "xvlog_glbl.log", "xelab.log", "simulate.log"):
        src = cwd / name
        if src.exists():
            dst = results_log_dir / f"{tb}.{name}"
            shutil.copy2(src, dst)
            logs[name] = str(dst.relative_to(ROOT))
    return {
        "testbench": tb,
        "pass": bool(passed),
        "pass_marker": bool(pass_marker),
        "stage_return_codes": stage_rc,
        "logs": logs,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--work-dir", type=Path, default=ROOT / "results" / "sim" / "work")
    ap.add_argument("--results-dir", type=Path, default=ROOT / "results" / "sim")
    ap.add_argument("--only", nargs="+", default=None,
                    help="only testbenches whose name contains one of these substrings")
    ap.add_argument("--vectors-only", action="store_true")
    ap.add_argument("--regenerate-fir-ip", action="store_true")
    ap.add_argument("--timeout", type=int, default=900)
    args = ap.parse_args()

    work_dir = args.work_dir.resolve()
    results_dir = args.results_dir.resolve()
    vec_root = work_dir / "vectors"
    results_dir.mkdir(parents=True, exist_ok=True)
    log_dir = results_dir / "logs"

    print(f"Generating Phase 3 vectors in {vec_root} ...", flush=True)
    vec_meta = generate_vectors(vec_root)
    print("Vectors:", json.dumps(vec_meta), flush=True)
    report = {
        "schema": "phase3-sim-v1",
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "tool": "Xilinx Vivado 2026.1 xvhdl/xelab/xsim",
        "vectors": vec_meta,
        "tests": [],
    }
    if args.vectors_only:
        (results_dir / "phase3_summary.json").write_text(json.dumps(report, indent=2) + "\n")
        return 0

    print("Preparing FIR Compiler simulation IP ...", flush=True)
    fir_ip = ensure_fir_ip(work_dir, regenerate=args.regenerate_fir_ip)
    report["fir_ip"] = fir_ip
    print("FIR IP:", json.dumps(fir_ip), flush=True)

    tests = select_tests(args.only)
    if not tests:
        print("No testbenches selected.", file=sys.stderr)
        return 2
    failed = False
    for spec in tests:
        tb = spec["tb"]
        print(f"=== {tb} ===", flush=True)
        res = run_test(spec, work_dir, vec_root, fir_ip, log_dir, args.timeout)
        report["tests"].append(res)
        status = "PASS" if res["pass"] else "FAIL"
        print(f"{tb}: {status} (rc={res['stage_return_codes']})", flush=True)
        if not res["pass"]:
            failed = True
            log_ref = res["logs"].get("simulate.log") or res["logs"].get("xvhdl.log")
            if log_ref:
                p = ROOT / log_ref
                if p.exists():
                    lines = p.read_text(errors="replace").splitlines()
                    print("\n".join(lines[-30:]), flush=True)

    report["all_pass"] = not failed
    (results_dir / "phase3_summary.json").write_text(json.dumps(report, indent=2) + "\n")
    md = ["# Phase 3 simulation summary", "",
          f"Generated: {report['generated_at']}", ""]
    md += [f"- Vectors: FIR {vec_meta['fir_rows']} rows, IIR {vec_meta['iir_rows']} rows, "
           f"live {vec_meta['live_rows']} rows; reference `{vec_meta['reference']}`",
           f"- FIR IP MIF check: {fir_ip.get('mif_check', 'cached-PASS')}; "
           f"config `{fir_ip.get('config', 'cached')}`", "",
           "| Testbench | Result |", "|---|---|"]
    for res in report["tests"]:
        md.append(f"| `{res['testbench']}` | {'PASS' if res['pass'] else 'FAIL'} |")
    (results_dir / "phase3_summary.md").write_text("\n".join(md) + "\n")

    print("\n=== Summary ===")
    for res in report["tests"]:
        print(f"{res['testbench']:32s} {'PASS' if res['pass'] else 'FAIL'}")
    print(f"Wrote {results_dir.relative_to(ROOT)}/phase3_summary.json and .md")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
