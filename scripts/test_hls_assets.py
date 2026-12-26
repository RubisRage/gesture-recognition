#!/usr/bin/env python3
"""Verify substep 2.1 HLS assets: generator determinism, manifest hashes,
generated-header compilation and the C++ fixed-point helper unit test."""
from __future__ import annotations

import hashlib
import importlib.util
import json
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GEN_DIR = ROOT / "hardware" / "hls" / "generated"
COMMON_DIR = ROOT / "hardware" / "hls" / "common"
MANIFEST_PATH = ROOT / "ml" / "weights" / "manifest.json"
RESULT_PATH = ROOT / "results" / "hls" / "assets_test.json"


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run(cmd: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, cwd=ROOT, text=True, capture_output=True)


def main() -> int:
    checks = {}

    # 1. Generator --check (existing generated files match deterministic build).
    p = run([sys.executable, str(ROOT / "scripts" / "gen_hls_assets.py"), "--check"])
    checks["generator_check"] = {"pass": p.returncode == 0, "stdout": p.stdout.strip(),
                                 "stderr": p.stderr.strip()}
    if p.returncode != 0:
        print(p.stdout, p.stderr, file=sys.stderr)
        return finish(checks, 1)

    # 2. Repeated in-process generation must be byte-identical.
    spec = importlib.util.spec_from_file_location("gen_hls_assets", ROOT / "scripts" / "gen_hls_assets.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    gen_a, man_a = mod.build_all()
    gen_b, man_b = mod.build_all()
    checks["deterministic_regeneration"] = {
        "pass": gen_a == gen_b and man_a == man_b and len(gen_a) == 22,
        "files": len(gen_a),
    }

    # 3. Generated manifest hashes and metadata.
    manifest = json.loads((GEN_DIR / "manifest.json").read_text())
    frozen = json.loads(MANIFEST_PATH.read_text())
    file_ok = True
    mismatches = []
    for e in manifest["generated_files"]:
        path = ROOT / e["path"]
        if not path.is_file() or path.stat().st_size != e["bytes"] or sha256_file(path) != e["sha256"]:
            file_ok = False
            mismatches.append(e["path"])
    src_ok = True
    frozen_by_path = {e["path"]: e for e in frozen["files"]}
    for e in manifest["sources"]:
        path = ROOT / e["path"]
        if not path.is_file() or sha256_file(path) != e["sha256"]:
            src_ok = False
            mismatches.append(e["path"])
        if e["path"] in frozen_by_path and frozen_by_path[e["path"]]["sha256"] != e["sha256"]:
            src_ok = False
    if manifest["source_manifest_sha256"] != sha256_file(MANIFEST_PATH):
        src_ok = False
    checks["generated_manifest"] = {
        "pass": file_ok,
        "generated_files": len(manifest["generated_files"]),
        "mismatches": mismatches,
    }
    checks["frozen_sources"] = {
        "pass": src_ok,
        "sources": len(manifest["sources"]),
        "protocol_version": manifest["protocol_version"],
        "source_manifest_created_utc": manifest["source_manifest_created_utc"],
    }
    counts = manifest["counts"]
    vectors_ok = (
        counts["cnn_vectors"] == {"raw": 50, "fir": 50, "iir": 50}
        and counts["snn_vectors"] == {"raw": 50, "fir": 50, "iir": 50}
        and counts["iir_cases"] == 6
        and sum(counts["fixed_point"].values()) == 1365
        and counts.get("boundary_vectors", {}).get("per_condition") == 5
        and manifest["protocol_version"] == frozen["preprocessing"]["protocol_version"]
    )
    checks["vector_counts"] = {"pass": vectors_ok, "counts": counts}

    # 4. Generated headers compile cleanly (C++17, warnings as errors).
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        smoke = td / "smoke_headers.cpp"
        smoke.write_text(
            '#include "fixed_point.h"\n'
            '#include "iir_coeffs.h"\n'
            '#include "weights_cnn_raw.h"\n#include "weights_cnn_fir.h"\n#include "weights_cnn_iir.h"\n'
            '#include "weights_snn_raw.h"\n#include "weights_snn_fir.h"\n#include "weights_snn_iir.h"\n'
            '#include "tb_vectors_iir.h"\n'
            '#include "tb_vectors_cnn_raw.h"\n#include "tb_vectors_cnn_fir.h"\n#include "tb_vectors_cnn_iir.h"\n'
            '#include "tb_vectors_snn_raw.h"\n#include "tb_vectors_snn_fir.h"\n#include "tb_vectors_snn_iir.h"\n'
            '#include "tb_boundary_cnn_raw.h"\n#include "tb_boundary_cnn_fir.h"\n#include "tb_boundary_cnn_iir.h"\n'
            '#include "tb_boundary_snn_raw.h"\n#include "tb_boundary_snn_fir.h"\n#include "tb_boundary_snn_iir.h"\n'
            '#include "tb_fixed_point.h"\n'
            'int main() {\n'
            '  return (tb_iir::IIR_CASES[0].length == 64 && tb_cnn_raw::N_VECTORS == 50 &&\n'
            '          tb_snn_iir::EXPECTED_SPIKES[0][0][0] <= 1 && iir_coeffs::N_CH == 6 &&\n'
            '          cnn_fir_weights::ACC_BITS == 24 && snn_raw_weights::THETA_I == 19 &&\n'
            '          tb_boundary_cnn_raw::CASE_NAMES[0][0] == 97 &&\n'
            '          tb_boundary_cnn_fir::CASE_NAMES[0][0] == 97 &&\n'
            '          tb_boundary_cnn_iir::CASE_NAMES[0][0] == 97 &&\n'
            '          tb_boundary_snn_raw::CASE_NAMES[0][0] == 97 &&\n'
            '          tb_boundary_snn_fir::CASE_NAMES[0][0] == 97 &&\n'
            '          tb_boundary_snn_iir::CASE_NAMES[0][0] == 97) ? 0 : 1;\n'
            '}\n')
        smoke_bin = td / "smoke_headers"
        p = run(["g++", "-std=c++17", "-O0", "-Wall", "-Wextra", "-Werror",
                 "-I", str(COMMON_DIR), "-I", str(GEN_DIR), str(smoke), "-o", str(smoke_bin)])
        smoke_ok = p.returncode == 0
        if smoke_ok:
            smoke_ok = run([str(smoke_bin)]).returncode == 0
        checks["header_smoke_compile"] = {
            "pass": smoke_ok,
            "stderr": p.stderr.strip()[:2000],
        }

        # 5. C++ fixed-point helper test against Python-reference vectors.
        fp_bin = td / "test_fixed_point"
        p = run(["g++", "-std=c++17", "-O2", "-Wall", "-Wextra",
                 "-I", str(COMMON_DIR), "-I", str(GEN_DIR),
                 str(COMMON_DIR / "test_fixed_point.cpp"), "-o", str(fp_bin)])
        fp_pass = False
        fp_out = ""
        if p.returncode == 0:
            r = run([str(fp_bin)])
            fp_pass = r.returncode == 0
            fp_out = r.stdout.strip()
        checks["cpp_fixed_point_test"] = {
            "pass": fp_pass,
            "compile_stderr": p.stderr.strip()[:2000],
            "stdout": fp_out,
        }
        if p.returncode != 0:
            print(p.stderr, file=sys.stderr)

    all_ok = all(c["pass"] for c in checks.values())
    return finish(checks, 0 if all_ok else 1)


def finish(checks: dict, code: int) -> int:
    result = {
        "schema": "gesture-hls-assets-test-v1",
        "utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "pass": code == 0,
        "checks": checks,
    }
    RESULT_PATH.parent.mkdir(parents=True, exist_ok=True)
    RESULT_PATH.write_text(json.dumps(result, indent=2) + "\n")
    for name, c in checks.items():
        print(f"{'PASS' if c['pass'] else 'FAIL'}  {name}")
    print(f"Wrote {RESULT_PATH}")
    return code


if __name__ == "__main__":
    raise SystemExit(main())
