#!/usr/bin/env python3
"""Verify the Python fixed-point FIR model against the Xilinx FIR Compiler v7.2
bit-accurate C model (Phase 1, substep 1.3).

The Vivado installation ships the bit-accurate C model of the FIR Compiler IP
(`data/ip/xilinx/fir_compiler_v7_2/cmodel/fir_compiler_v7_2_bitacc_cmodel_lin64.zip`).
This script extracts it to a temporary directory, compiles a small C harness
with gcc, runs the IP model with the exact configuration of
ml/coeffs/fir.json (`fir_compiler_ip` block) and compares every output sample
with ml/filters.py:

  * `fir_fixed`          : y = clamp(round_half_even(acc >> 15), -32768, 32767)
  * IP configuration     : Quantize_Only, coeff_width=16, coeff_fract_width=15,
                           data_width=16, data_fract_width=0, 6 channels,
                           Basic channel sequence, Convergent_Rounding_to_Even,
                           Output_Width = 17

Why Output_Width = 17 (and not 16)
----------------------------------
With Quantize_Only Q1.15 coefficients the IP full-precision accumulator is
32 bits wide = 15 fractional bits + 17 integer bits (1 growth bit, because
sum|c| = 1.7566 > 1; the C model prints `accum_width = 32`).  Reducing the
output width shifts the accumulator right by (32 - Output_Width) bits and
rounds:
    Output_Width = 17  ->  round_half_even(acc >> 15)  = filter output in
                           integer counts (17-bit signed, |y| <= 57558 fits)
    Output_Width = 16  ->  round_half_even(acc >> 16)  = round(y / 2): the
                           scale is halved (C model returns 500 for a DC input
                           of 1000).  This diagnostic is recorded below.
The 17-bit IP output is saturated to int16 by the PL `filter_writer` stage,
which is exactly `clamp_int16(round_half_even(acc >> 15))` = `fir_fixed`.

Test vectors (6 channels, int16 counts):
  * real_recording            first 256 samples of a training recording
  * random_int16              300 x 6 uniform full-scale int16
  * worst_case_overflow       400 x 6 periodic x[n] = 32767 * sign(c[n mod 55])
                              -> accumulator at the exact worst-case bound,
                                 many outputs outside int16 range (tests the
                                 saturation of the 17-bit output and that the
                                 IP itself does not wrap)
  * full_precision            Output_Rounding_Mode = FULL_PRECISION (real
                              values) == acc / 2^15 exactly => confirms the
                              accumulator width/format the IP uses
  * output_width_16_scaling   diagnostic: Output_Width = 16 ==
                              round_half_even(acc >> 16) (not used by the design)
  * impulse_response          single 32767 impulse, ow=17 vs fir_fixed
  * warm_start_preload        PL warm-start scheme: the first sample is sent 54
                              times before the real stream and the first 54 IP
                              outputs are discarded; output [54:] must equal
                              fir_fixed(x, init="warm") (state preloaded with x[0])

Requires gcc and a Vivado 2026.1 installation (path from $XILINX_VIVADO or
~/xilinx-sdu/2026.1/Vivado).  Results:
  ml/results/filters/fir_cmodel_check.json

Usage: .venv/bin/python ml/check_fir_cmodel.py
"""
from __future__ import annotations

import glob
import json
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import data as D  # noqa: E402
import filters as F  # noqa: E402

OUT_PATH = D.ROOT / "ml" / "results" / "filters" / "fir_cmodel_check.json"

C_HARNESS = r"""
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "fir_compiler_v7_2_bitacc_cmodel.h"

static void msg_print(void* h, int e, const char* m){
  (void)h; (void)e;
  fprintf(stderr, "IPMSG: %s\n", m);
}

/* usage: fir_cmodel_check <config_file>
 * config: ow (0 = full precision) cfw nc nchan nsamp
 *         nc coefficient doubles (Q1.15 ints / 32768)
 *         nsamp*nchan integers (row-major: sample0 ch0..ch5, sample1 ...)
 * output: nsamp rows of nchan real values (%.17g), row-major
 */
int main(int argc, char** argv){
  if (argc < 2) { fprintf(stderr, "usage: %s cfg\n", argv[0]); return 2; }
  FILE* fp = fopen(argv[1], "r");
  if (!fp) { perror("cfg"); return 2; }
  int ow, cfw, nc, nchan, nsamp;
  if (fscanf(fp, "%d %d %d %d %d", &ow, &cfw, &nc, &nchan, &nsamp) != 5) return 2;
  double* coeffs = calloc(nc, sizeof(double));
  for (int i = 0; i < nc; i++) { if (fscanf(fp, "%lf", &coeffs[i]) != 1) return 2; }
  long* xin = calloc((size_t)nsamp * nchan, sizeof(long));
  for (long i = 0; i < (long)nsamp * nchan; i++) { if (fscanf(fp, "%ld", &xin[i]) != 1) return 2; }
  fclose(fp);
  xip_fir_v7_2_config cfg;
  xip_fir_v7_2_default_config(&cfg);
  cfg.name = "fir_check";
  cfg.data_coefficient_type = XIP_FIR_REAL_TYPE;
  cfg.filter_type = XIP_FIR_SINGLE_RATE;
  cfg.rate_change = XIP_FIR_INTEGER_RATE;
  cfg.coeff = coeffs; cfg.num_coeffs = (unsigned)nc; cfg.coeff_sets = 1;
  cfg.quantization = XIP_FIR_QUANTIZED_ONLY;
  cfg.coeff_width = 16; cfg.coeff_fract_width = (unsigned)cfw;
  cfg.num_channels = (unsigned)nchan; cfg.chan_seq = XIP_FIR_BASIC_CHAN_SEQ;
  cfg.init_pattern = P_BASIC; cfg.num_paths = 1;
  cfg.data_width = 16; cfg.data_fract_width = 0;
  if (ow == 0) { cfg.output_rounding_mode = XIP_FIR_FULL_PRECISION; }
  else { cfg.output_rounding_mode = XIP_FIR_CONVERGENT_EVEN; cfg.output_width = (unsigned)ow; }
  xip_fir_v7_2* f = xip_fir_v7_2_create(&cfg, &msg_print, 0);
  if (!f) { fprintf(stderr, "create failed\n"); return 1; }
  xip_array_real* din = xip_array_real_create();
  xip_array_real_reserve_dim(din, 3); din->dim_size = 3;
  din->dim[0] = 1; din->dim[1] = nchan; din->dim[2] = nsamp;
  din->data_size = (size_t)nsamp * nchan;
  xip_array_real_reserve_data(din, din->data_size);
  for (long i = 0; i < nsamp; i++)
    for (int c = 0; c < nchan; c++)
      xip_fir_v7_2_xip_array_real_set_chan(din, (double)xin[i * nchan + c], 0, c, i, P_BASIC);
  xip_array_real* out = xip_array_real_create();
  xip_array_real_reserve_dim(out, 3); out->dim_size = 3;
  if (xip_fir_v7_2_calc_size(f, din, out, 0) != XIP_STATUS_OK) { fprintf(stderr, "calc_size failed\n"); return 1; }
  xip_array_real_reserve_data(out, out->data_size);
  if (xip_fir_v7_2_data_send(f, din) != XIP_STATUS_OK) { fprintf(stderr, "send failed\n"); return 1; }
  if (xip_fir_v7_2_data_get(f, out, 0) != XIP_STATUS_OK) { fprintf(stderr, "get failed\n"); return 1; }
  fprintf(stderr, "out_dims %d %d %d\n", (int)out->dim[0], (int)out->dim[1], (int)out->dim[2]);
  for (long i = 0; i < nsamp; i++) {
    for (int c = 0; c < nchan; c++) {
      xip_real v;
      xip_fir_v7_2_xip_array_real_get_chan(out, &v, 0, c, i, P_BASIC);
      printf("%.17g%c", v, (c == nchan - 1) ? '\n' : ' ');
    }
  }
  return 0;
}
"""


def find_cmodel_zip():
    cands = []
    env = os.environ.get("XILINX_VIVADO")
    if env:
        cands.append(Path(env) / "data/ip/xilinx/fir_compiler_v7_2/cmodel/fir_compiler_v7_2_bitacc_cmodel_lin64.zip")
    cands += [Path(p) for p in glob.glob(
        os.path.expanduser("~/xilinx-sdu/*/Vivado/data/ip/xilinx/fir_compiler_v7_2/cmodel/fir_compiler_v7_2_bitacc_cmodel_lin64.zip"))]
    cands += [Path(p) for p in glob.glob(
        "/tools/Xilinx/Vivado/*/data/ip/xilinx/fir_compiler_v7_2/cmodel/fir_compiler_v7_2_bitacc_cmodel_lin64.zip")]
    for c in cands:
        if c.exists():
            return c
    return None


def build_and_run(x, ow, cfw, coeff_doubles, tmp, exe):
    """Run the C model on int array x (nsamp, nchan). Returns (out float64, msgs, dims)."""
    nsamp, nchan = x.shape
    cfg = tmp / "cfg.txt"
    with cfg.open("w") as fh:
        fh.write(f"{ow} {cfw} {len(coeff_doubles)} {nchan} {nsamp}\n")
        fh.write(" ".join(f"{v:.17g}" for v in coeff_doubles) + "\n")
        for row in x:
            fh.write(" ".join(str(int(v)) for v in row) + "\n")
    env = dict(os.environ, LD_LIBRARY_PATH=str(tmp))
    p = subprocess.run([str(exe), str(cfg)], capture_output=True, text=True, env=env, cwd=str(tmp))
    if p.returncode != 0:
        raise RuntimeError(f"C model failed rc={p.returncode}: {p.stderr[:2000]}")
    def is_numeric(line):
        toks = line.split()
        if len(toks) != nchan:
            return False
        try:
            for t in toks:
                float(t)
            return True
        except ValueError:
            return False

    data_lines = [l for l in p.stdout.splitlines() if is_numeric(l)]
    out = np.loadtxt(data_lines, dtype=np.float64, ndmin=2).reshape(nsamp, nchan)
    info_lines = [l for l in p.stdout.splitlines() if l.strip() and l not in data_lines]
    msgs = info_lines + [l for l in p.stderr.splitlines() if l.startswith("IPMSG:")]
    dims = [l for l in p.stderr.splitlines() if l.startswith("out_dims")]
    return out, msgs, dims


def main():
    zpath = find_cmodel_zip()
    if zpath is None:
        print("FIR Compiler C model zip not found (Vivado not installed?) - skipping")
        return
    print("C model:", zpath)
    res = {"cmodel_zip": str(zpath), "status": "skipped"}
    with tempfile.TemporaryDirectory(prefix="fir_cmodel_") as td:
        tmp = Path(td)
        with zipfile.ZipFile(zpath) as zf:
            zf.extractall(tmp)
        base = tmp
        if not (base / "fir_compiler_v7_2_bitacc_cmodel.h").exists():
            hits = list(tmp.rglob("fir_compiler_v7_2_bitacc_cmodel.h"))
            if not hits:
                raise RuntimeError("cmodel header not found in zip")
            base = hits[0].parent
        for lib in tmp.rglob("lib*.so*"):
            dst = tmp / lib.name
            if dst != lib:
                shutil.copy2(lib, dst)
        src = tmp / "fir_cmodel_check.c"
        src.write_text(C_HARNESS)
        hdr = base / "fir_compiler_v7_2_bitacc_cmodel.h"
        exe = tmp / "fir_cmodel_check"
        cmd = ["gcc", "-O2", "-o", str(exe), str(src), f"-I{base}"]
        for name in ["libIp_fir_compiler_v7_2_bitacc_cmodel.so",
                     "libIp_floating_point_v7_1_bitacc_cmodel.so",
                     "libgmp.so.11", "libgmpxx.so.4", "libmpfr.so.4"]:
            f = tmp / name
            if f.exists():
                cmd.append(f"-l:{name}")
        cmd += ["-L", str(tmp), "-lstdc++", "-lm"]
        for name in ["libIp_fir_compiler_v7_2_bitacc_cmodel.so",
                     "libIp_floating_point_v7_1_bitacc_cmodel.so",
                     "libgmp.so.11", "libgmpxx.so.4", "libmpfr.so.4"]:
            if not (tmp / name).exists():
                hits = list(tmp.rglob(name))
                if hits:
                    shutil.copy2(hits[0], tmp / name)
        p = subprocess.run(cmd, capture_output=True, text=True, cwd=str(tmp))
        if p.returncode != 0:
            res["status"] = "compile_failed"
            res["error"] = p.stderr[-3000:]
            OUT_PATH.write_text(json.dumps(res, indent=2))
            print("compile failed:\n", p.stderr[-2000:])
            return

        coeff_doubles = (F.FIR_Q15.astype(np.float64) / (1 << F.FIR_Q15_BITS)).tolist()
        cfw = F.FIR_Q15_BITS
        IP_OW = int(json.loads((D.ROOT / "ml/coeffs/fir.json").read_text())
                    ["fir_compiler_ip"]["Output_Width"])

        # --- test vectors ---------------------------------------------------
        rec_id = D.read_json(D.SPLITS_PATH)["recordings"]["train"]["circle"][0]
        real = D.load_counts(D.recording_path(rec_id)).astype(np.int64)
        real = real[:256]
        rng = np.random.default_rng(1)
        rand = rng.integers(-32768, 32768, size=(300, 6)).astype(np.int64)
        # worst case: periodic input aligned with the coefficient sign pattern
        sign = np.where(F.FIR_Q15 >= 0, 1, -1).astype(np.int64)
        pat = 32767 * sign                                    # (55,)
        wp = np.tile(pat, 8)[:400]                            # period 55
        worst = np.tile(wp[:, None], (1, 6)).astype(np.int64)  # (400, 6)
        imp = np.zeros((80, 6), dtype=np.int64)
        imp[0, :] = 32767

        tests = {}
        all_ok = True

        def check_ip(name, x, ow, expect_fn=None):
            """Run the IP model at width ow and compare with the Python reference."""
            y_ip_f, msgs, dims = build_and_run(x, ow, cfw, coeff_doubles, tmp, exe)
            if not np.all(y_ip_f == np.round(y_ip_f)):
                raise RuntimeError(f"{name}: IP output not integer-valued at ow={ow}")
            y_ip = np.round(y_ip_f).astype(np.int64)
            acc = F._fir_acc_vectorized(x, F.FIR_Q15)
            y_raw17 = F.round_half_even_shift(acc, cfw)       # 17-bit IP output at ow=17
            y_py = expect_fn(x) if expect_fn is not None else F.fir_fixed(x.astype(np.int16))
            # PL pipeline: 17-bit IP output (ow=17) -> filter_writer int16 saturation
            y_pl = np.clip(y_ip, -32768, 32767) if ow == 17 else y_ip
            eq = bool(np.array_equal(y_pl, y_py.astype(np.int64)))
            info = {
                "output_width": ow,
                "n_samples": int(x.shape[0]),
                "bit_exact": eq,
                "n_mismatch": int(np.sum(y_pl != y_py.astype(np.int64))),
                "max_abs_acc": int(np.max(np.abs(acc))),
                "ip_msgs": msgs[:8],
                "out_dims": dims,
            }
            if ow == 17:
                info["ip_rounding_exact_vs_acc"] = bool(np.array_equal(y_ip, y_raw17))
                info["ipy17_range"] = [int(y_ip.min()), int(y_ip.max())]
                info["ip_outside_int16_samples"] = int(np.sum((y_ip < -32768) | (y_ip > 32767)))
                info["py_saturated_samples"] = int(np.sum(y_py == -32768)) + int(np.sum(y_py == 32767))
                if info["ip_outside_int16_samples"] > 0:
                    ov = (y_ip < -32768) | (y_ip > 32767)
                    info["ip17_clamped_equals_py"] = bool(np.all(
                        np.clip(y_ip[ov], -32768, 32767) == y_py[ov].astype(np.int64)))
                    info["example_overflow"] = [
                        {"acc": int(a), "ip17": int(v), "py_sat": int(s)}
                        for a, v, s in list(zip(acc[ov].ravel(), y_ip[ov].ravel(),
                                                y_py[ov].ravel()))[:5]]
            if not eq:
                idx = np.argwhere(y_pl != y_py.astype(np.int64))[:5]
                info["first_mismatches"] = [
                    {"sample": int(i), "chan": int(c), "acc": int(acc[i, c]),
                     "ip": int(y_ip[i, c]), "py": int(y_py[i, c])}
                    for i, c in idx]
            tests[name] = info
            print(f"{name}: ow={ow} bit_exact={eq} mismatches={info['n_mismatch']} "
                  f"max|acc|={info['max_abs_acc']} {dims[0] if dims else ''} "
                  f"{'; '.join(m.strip() for m in msgs[:3])}")
            return eq

        for name, x in [("real_recording", real), ("random_int16", rand),
                        ("worst_case_overflow", worst)]:
            all_ok &= check_ip(name, x, IP_OW)
        all_ok &= check_ip("impulse_response", imp, IP_OW)

        # --- PL warm-start scheme: 54 leading copies of x[0], discard 54 outputs
        xw_real = real[:128]
        xw_in = np.concatenate([np.tile(xw_real[0], (F.FIR_N - 1, 1)), xw_real], axis=0)
        yw_f, msgs_w, dims_w = build_and_run(xw_in, IP_OW, cfw, coeff_doubles, tmp, exe)
        yw_ip = np.round(yw_f).astype(np.int64)
        yw_pl = np.clip(yw_ip, -32768, 32767)[F.FIR_N - 1:]
        yw_py = F.fir_fixed(xw_real.astype(np.int16), init="warm").astype(np.int64)
        eq_w = bool(np.array_equal(yw_pl, yw_py))
        tests["warm_start_preload"] = {
            "output_width": IP_OW,
            "n_samples": int(xw_real.shape[0]),
            "bit_exact": eq_w,
            "n_mismatch": int(np.sum(yw_pl != yw_py)),
            "note": "PL warm start: 54 copies of x[0] sent to the IP (zero state), first 54 outputs "
                    "discarded; matches fir_fixed(init='warm') = delay line preloaded with x[0]",
            "ip_msgs": msgs_w[:8],
            "out_dims": dims_w,
        }
        print("warm_start_preload:", eq_w, "mismatches", tests["warm_start_preload"]["n_mismatch"])
        all_ok &= eq_w

        # --- full precision output vs exact accumulator ---------------------
        x = real[:128]
        y_full, msgs_full, dims_full = build_and_run(x, 0, cfw, coeff_doubles, tmp, exe)
        acc = F._fir_acc_vectorized(x, F.FIR_Q15)
        exact = (y_full * (1 << cfw) == acc.astype(np.float64))
        tests["full_precision_vs_accumulator"] = {
            "output_width": "full precision (XIP_FIR_FULL_PRECISION)",
            "bit_exact_units_2_m15": bool(np.all(exact)),
            "n_mismatch": int(np.sum(~exact)),
            "max_abs_acc": int(np.max(np.abs(acc))),
            "max_abs_err_lsb": float(np.max(np.abs(y_full * (1 << cfw) - acc))),
            "ip_msgs": msgs_full[:8],
            "out_dims": dims_full,
        }
        print("full_precision_vs_accumulator:", tests["full_precision_vs_accumulator"]["bit_exact_units_2_m15"],
              "max|acc|", tests["full_precision_vs_accumulator"]["max_abs_acc"])
        all_ok &= tests["full_precision_vs_accumulator"]["bit_exact_units_2_m15"]

        # --- diagnostic: Output_Width 16 halves the scale -------------------
        x = real[:128]
        y16_f, msgs16, dims16 = build_and_run(x, 16, cfw, coeff_doubles, tmp, exe)
        y16 = np.round(y16_f).astype(np.int64)
        acc = F._fir_acc_vectorized(x, F.FIR_Q15)
        half_round = F.round_half_even_shift(acc, cfw + 1)
        tests["output_width_16_scaling_diagnostic"] = {
            "output_width": 16,
            "equals_round_half_even_acc_shr_16": bool(np.array_equal(y16, half_round)),
            "equals_fir_fixed": bool(np.array_equal(y16, F.fir_fixed(x.astype(np.int16)).astype(np.int64))),
            "note": "Output_Width=16 shifts the 32-bit accumulator by 16 bits, i.e. it "
                    "returns round(y/2) (scale halved). Not used; the design uses 17.",
            "ip_msgs": msgs16[:8],
            "out_dims": dims16,
        }
        print("output_width_16_scaling_diagnostic:",
              tests["output_width_16_scaling_diagnostic"]["equals_round_half_even_acc_shr_16"])

        res = {
            "status": "ok" if all_ok else "mismatch",
            "cmodel_zip": str(zpath),
            "config": {
                "quantization": "QUANTIZED_ONLY (Quantize_Only)",
                "coeff_width": 16, "coeff_fract_width": cfw,
                "data_width": 16, "data_fract_width": 0,
                "num_channels": 6, "chan_seq": "BASIC", "num_paths": 1,
                "output_rounding_mode": "CONVERGENT_EVEN (Convergent_Rounding_to_Even)",
                "output_width": IP_OW,
                "ip_full_precision_width": 32,
                "ip_shift_bits": 32 - IP_OW,
                "accum_width_from_model": "accum_width = 32 (see ip_msgs)",
                "python_model": "ml/filters.py::fir_fixed (Q1.15 taps from ml/coeffs/fir.json; "
                                "y = clamp(round_half_even(acc >> 15), -32768, 32767)); "
                                "C-model tests above compare the zero-state core (init='zero'); "
                                "warm_start_preload verifies the PL preload scheme against "
                                "fir_fixed(init='warm')",
                "pl_postprocessing": "filter_writer saturates the 17-bit IP output to int16",
            },
            "tests": tests,
            "all_bit_exact": bool(all_ok),
        }
        OUT_PATH.write_text(json.dumps(res, indent=2))
        print("Wrote", OUT_PATH)
        print("ALL BIT EXACT:", all_ok)


if __name__ == "__main__":
    main()
