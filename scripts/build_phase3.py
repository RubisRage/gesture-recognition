#!/usr/bin/env python3
"""Single Phase 3 build and report-collection entry point.

Runs the complete twelve-variant flow or a selected subset:

  1. Vivado: build/verify the 12 single-purpose projects (bitstream + XSA +
     address-map/timing/utilization reports) through build_phase3_vivado.py.
  2. Vitis: compile the generated firmware variant.h against each XSA through
     build_phase3_vitis.py, producing results/firmware/<project>.elf.
  3. Final verification summaries from the collected Vivado/Vitis artifacts.
  4. Host protocol/preprocessing tests (host/test_gesture_host.py).
  5. Report collection: merge board results if present, optionally run the
     Phase 3 PL simulation suite, and write results/phase3_build_summary.{json,md}.

Usage:
  python3 scripts/build_phase3.py                 # full 12-system build
  python3 scripts/build_phase3.py --only gesture_cnn_fir_live gesture_snn_iir_replay
  python3 scripts/build_phase3.py --collect-only  # no tools; re-collect reports
  python3 scripts/build_phase3.py --skip-vivado   # firmware + reports only
  python3 scripts/build_phase3.py --skip-vitis    # PL builds + reports only
  python3 scripts/build_phase3.py --with-sim      # also rerun PL sim suite
  python3 scripts/build_phase3.py --board-summary # refresh board summary only
"""
from __future__ import annotations

import argparse
import datetime as _dt
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
RESULTS = ROOT / "results"

MODELS = ("cnn", "snn")
FILTERS = ("raw", "fir", "iir")
SOURCES = ("live", "replay")
VARIANTS = [
    f"gesture_{model}_{filt}_{source}"
    for model in MODELS
    for filt in FILTERS
    for source in SOURCES
]


def _run(label: str, cmd: list[str]) -> int:
    print(f"\n=== {label} ===", flush=True)
    print("+ " + " ".join(cmd), flush=True)
    return subprocess.call(cmd, cwd=str(ROOT))


def _python() -> str:
    venv = ROOT / ".venv" / "bin" / "python"
    return str(venv) if venv.exists() else sys.executable


def _load(path: Path):
    try:
        return json.loads(path.read_text())
    except Exception:
        return None


def _collect_report(selected: list[str], full: bool) -> dict:
    """Merge existing Vivado, Vitis, host, sim and board reports."""
    viv = _load(RESULTS / "vivado" / "phase3_vivado_summary.json") or {}
    vit = _load(RESULTS / "vitis" / "phase3_vitis_summary.json") or {}
    host = _load(ROOT / "host" / "results" / "tests.json") or {}
    sim = _load(RESULTS / "sim" / "phase3_summary.json") or {}
    board = _load(RESULTS / "board" / "summary.json") or {}

    viv_by = {v.get("spec", {}).get("project"): v for v in viv.get("variants", [])}
    vit_by = {v.get("project"): v for v in vit.get("variants", [])}
    board_by = board.get("variants", {}) if isinstance(board.get("variants"), dict) else {}

    rows = []
    for name in selected:
        vv = viv_by.get(name, {})
        vf = vit_by.get(name, {})
        bj = _load(RESULTS / "board" / f"{name}.json") or {}
        bsum = board_by.get(name, {})
        tim = vv.get("timing", {}) or {}
        util = vv.get("utilization", {}) or {}
        rows.append({
            "project": name,
            "vivado_pass": bool(vv.get("pass")),
            "wns_ns": tim.get("wns_ns"),
            "whs_ns": tim.get("whs_ns"),
            "lut": util.get("lut"),
            "ff": util.get("ff"),
            "bram": util.get("bram"),
            "dsp": util.get("dsp"),
            "elf_pass": bool(vf.get("pass")),
            "elf_bytes": vf.get("elf_bytes", 0),
            "elf_sha256": vf.get("elf_sha256", ""),
            "board_present": bool(bj),
            "board_pass": bj.get("passed") if bj else None,
            "board_n_passed": bj.get("n_passed") if bj else None,
            "board_n_tests": bj.get("n_tests") if bj else None,
            "board_summary_pass": bsum.get("passed") if bsum else None,
        })

    doc = {
        "schema": "phase3-build-summary-v1",
        "generated_at": _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds"),
        "full_matrix": full,
        "variants_selected": selected,
        "vivado": {
            "all_pass": viv.get("all_pass"),
            "all_address_maps_ok": viv.get("all_address_maps_ok"),
            "full_matrix": viv.get("full_matrix"),
            "n_variants": len(viv.get("variants", [])),
        },
        "vitis": {
            "pass": all(r["elf_pass"] for r in rows) if rows else False,
            "n_variants": len(vit.get("variants", [])),
        },
        "host_tests": {
            "passed": host.get("passed"),
            "n_passed": sum(1 for t in host.get("tests", []) if t.get("passed")),
            "n_tests": host.get("n_tests"),
        },
        "simulation": {
            "all_pass": sim.get("all_pass"),
            "n_tests": len(sim.get("tests", [])),
            "n_passed": sum(1 for t in sim.get("tests", []) if t.get("pass")),
        },
        "board": {
            "summary_present": bool(board),
            "passed": board.get("passed"),
            "n_passed": board.get("n_passed"),
            "n_variants": board.get("n_variants"),
            "fully_covered": set(VARIANTS).issubset(set(board_by.keys())),
        },
        "variants": rows,
    }

    lines = [
        "# Phase 3 build and verification summary",
        "",
        f"Generated: {doc['generated_at']}",
        f"Selected: {len(selected)} variant(s)" + (" (full 12-variant matrix)" if full else " (partial)"),
        "",
        "| Project | Vivado | WNS ns | WHS ns | LUT | FF | BRAM | DSP | ELF | Board |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    def fnum(x, nd=3):
        if x is None:
            return "-"
        if isinstance(x, (int, float)):
            return f"{x:.{nd}f}" if isinstance(x, float) else str(x)
        return str(x)
    for r in rows:
        board_txt = "-"
        if r["board_present"]:
            board_txt = f"{'PASS' if r['board_pass'] else 'FAIL'} ({r['board_n_passed']}/{r['board_n_tests']})"
        lines.append(
            f"| `{r['project']}` | {'PASS' if r['vivado_pass'] else 'FAIL'} | "
            f"{fnum(r['wns_ns'])} | {fnum(r['whs_ns'])} | {fnum(r['lut'])} | "
            f"{fnum(r['ff'])} | {fnum(r['bram'])} | {fnum(r['dsp'])} | "
            f"{'PASS' if r['elf_pass'] else 'FAIL'} | {board_txt} |"
        )
    lines += [
        "",
        "## Collected evidence",
        "",
        f"- Vivado: all_pass={doc['vivado']['all_pass']}, "
        f"address_maps_ok={doc['vivado']['all_address_maps_ok']}, "
        f"variants in summary={doc['vivado']['n_variants']} "
        "(`results/vivado/phase3_vivado_summary.{json,md}`).",
        f"- Firmware: selected ELFs present/verified={doc['vitis']['pass']} "
        "(`results/vitis/phase3_vitis_summary.{json,md}`, `results/firmware/`).",
        f"- Host tests: {doc['host_tests']['n_passed']}/{doc['host_tests']['n_tests']} "
        f"passed={doc['host_tests']['passed']} (`host/results/tests.json`).",
        f"- Simulation: {doc['simulation']['n_passed']}/{doc['simulation']['n_tests']} "
        f"passed={doc['simulation']['all_pass']} (`results/sim/phase3_summary.{{json,md}}`).",
        f"- Board: summary_present={doc['board']['summary_present']}, "
        f"passed={doc['board']['passed']}, covered={doc['board']['n_passed']}/"
        f"{doc['board']['n_variants']}, full_matrix={doc['board']['fully_covered']} "
        "(`results/board/summary.{json,md}`).",
        "",
    ]
    out_json = RESULTS / "phase3_build_summary.json"
    out_md = RESULTS / "phase3_build_summary.md"
    out_json.write_text(json.dumps(doc, indent=2) + "\n")
    out_md.write_text("\n".join(lines) + "\n")
    print(f"\nWrote {out_json.relative_to(ROOT)} and {out_md.relative_to(ROOT)}")
    return doc


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--all", action="store_true", help="select all 12 variants (default)")
    ap.add_argument("--only", nargs="+", default=None, help="select variants")
    ap.add_argument("--parallel", type=int, default=2, help="concurrent Vivado projects")
    ap.add_argument("--jobs", type=int, default=6, help="Vivado jobs per project")
    ap.add_argument("--timeout", type=int, default=2400, help="Vivado per-project timeout (s)")
    ap.add_argument("--vivado-stage", choices=("bd", "full"), default="full")
    ap.add_argument("--no-clean", action="store_true", help="keep existing Vivado project dirs")
    ap.add_argument("--skip-vivado", action="store_true")
    ap.add_argument("--skip-vitis", action="store_true")
    ap.add_argument("--collect-only", action="store_true",
                    help="run no builds; refresh verification/report summaries")
    ap.add_argument("--with-sim", action="store_true", help="run Phase 3 PL simulation suite")
    ap.add_argument("--board-summary", action="store_true",
                    help="refresh results/board summary from existing per-variant JSONs")
    args = ap.parse_args()

    if args.only and args.all:
        ap.error("use either --all or --only")
    selected = list(VARIANTS) if (args.all or not args.only) else list(args.only)
    for name in selected:
        if name not in VARIANTS:
            ap.error(f"unknown variant {name!r}")
    full = set(selected) == set(VARIANTS)
    collect_only = args.collect_only or args.board_summary
    failures: list[str] = []

    def sel_args(flag: str = "--only") -> list[str]:
        return [] if full else [flag, *selected]

    if not collect_only and not args.skip_vivado:
        cmd = [sys.executable, str(SCRIPTS / "build_phase3_vivado.py"),
               "--parallel", str(args.parallel), "--jobs", str(args.jobs),
               "--timeout", str(args.timeout), "--stage", args.vivado_stage]
        if args.no_clean:
            cmd.append("--no-clean")
        cmd += sel_args()
        if _run("Vivado projects", cmd) != 0:
            failures.append("vivado build")

    if not collect_only and not args.skip_vitis:
        cmd = [sys.executable, str(SCRIPTS / "build_phase3_vitis.py")]
        cmd += ["--all"] if full else ["--only", *selected]
        if _run("Vitis firmware", cmd) != 0:
            failures.append("vitis build")

    # Regenerate full/partial verification summaries from collected artifacts
    # unless we are doing a board-summary-only refresh.
    if not args.board_summary:
        cmd = [sys.executable, str(SCRIPTS / "build_phase3_vivado.py"), "--verify-only"]
        cmd += sel_args()
        if _run("Vivado verification summary", cmd) != 0:
            failures.append("vivado verify")
        cmd = [sys.executable, str(SCRIPTS / "build_phase3_vitis.py"), "--verify-only"]
        cmd += sel_args("--only")
        if _run("Vitis verification summary", cmd) != 0:
            failures.append("vitis verify")

        rc = _run("Host protocol/reference tests",
                  [_python(), str(ROOT / "host" / "test_gesture_host.py")])
        if rc != 0:
            failures.append("host tests")

        if args.with_sim:
            rc = _run("Phase 3 PL simulation suite",
                      [sys.executable, str(SCRIPTS / "run_phase3_sim.py")])
            if rc != 0:
                failures.append("simulation")

    # Collect board results whenever per-variant files exist (never fails the
    # build if the board is not connected; status is recorded in the report).
    board_files = sorted((RESULTS / "board").glob("gesture_*.json"))
    if board_files:
        rc = _run("Board verification summary collection",
                  [_python(), str(ROOT / "host" / "verify_phase3_board.py"), "--summary-only"])
        if rc != 0:
            print("NOTE: existing board results include failures; see results/board/summary.md",
                  flush=True)

    _collect_report(selected, full)
    if failures:
        print("\nFAILED stages: " + ", ".join(failures), flush=True)
        return 1
    print("\nPhase 3 build/report flow complete.", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
