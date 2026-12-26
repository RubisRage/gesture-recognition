#!/usr/bin/env python3
"""Generate the derived real-valued COE file for the Vivado FIR Compiler.

The frozen Q1.15 coefficients in ml/coeffs/fir.json (and fir.coe) are the
contract.  FIR Compiler v7.2 with Quantization=Quantize_Only,
Coefficient_Width=16, Coefficient_Fractional_Bits=15 needs the same
coefficients expressed as real values in [-1, 1); it quantizes them back to
exactly the frozen Q15 integers.  This script writes that derived COE
(``coefficients_q15 / 32768.0``) without touching the frozen ml/ files, and
can verify a generated FIR Compiler MIF against the frozen Q15 integers.

Usage:
    python3 scripts/gen_fir_coe.py --out-dir results/fir_derived
    python3 scripts/gen_fir_coe.py --check-mif path/to/d_fir_0_0.mif
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIR_JSON = ROOT / "ml" / "coeffs" / "fir.json"


def load_frozen():
    doc = json.loads(FIR_JSON.read_text())
    q = [int(v) for v in doc["coefficients_q15"]]
    n = int(doc["design"]["num_taps"])
    bits = int(doc["format"]["coeff_fractional_bits"])
    if len(q) != n or bits != 15 or sum(q) != (1 << bits):
        raise SystemExit("unexpected frozen FIR coefficient format")
    if any(q[i] != q[n - 1 - i] for i in range(n)):
        raise SystemExit("frozen FIR coefficients are not symmetric")
    return q, n, bits


def write_real_coe(path: Path, q, bits: int) -> None:
    scale = float(1 << bits)
    vals = [repr(v / scale) for v in q]
    text = "radix=10;\ncoefdata=\n" + ",\n".join(vals) + ";\n"
    path.write_text(text)


def check_mif(path: Path, q, n: int) -> bool:
    """Vivado writes a symmetric-FIR MIF with one row per unique tap:
    '<coef hex32> 0 0 0 0 <index> 0'.  Compare it with the frozen Q15 taps."""
    tokens = path.read_text().split()
    if len(tokens) % 7 != 0:
        print(f"MIF {path}: unexpected token count {len(tokens)}")
        return False
    rows = [tokens[i:i + 7] for i in range(0, len(tokens), 7)]
    unique = (n + 1) // 2
    if len(rows) != unique:
        print(f"MIF {path}: {len(rows)} rows, expected {unique}")
        return False
    ok = True
    for idx, r in enumerate(rows):
        v = int(r[0], 16)
        if v >= 1 << 31:
            v -= 1 << 32
        if int(r[5]) != idx or v != q[idx]:
            print(f"MIF {path}: row {idx} value {v} index {r[5]}, expected {q[idx]}")
            ok = False
    return ok


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out-dir", type=Path, default=ROOT / "results" / "fir_derived")
    ap.add_argument("--check-mif", type=Path, default=None)
    args = ap.parse_args()

    q, n, bits = load_frozen()
    if args.check_mif is not None:
        ok = check_mif(args.check_mif, q, n)
        print("MIF check:", "PASS" if ok else "FAIL")
        return 0 if ok else 1

    args.out_dir.mkdir(parents=True, exist_ok=True)
    coe = args.out_dir / "fir_real.coe"
    write_real_coe(coe, q, bits)
    print(f"wrote {coe} ({n} taps, Q{bits} frozen source)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
