# hardware/hls - Vitis 2026.1 HLS workspace

This directory is a Vitis 2026.1 HLS workspace containing the three Phase 2
HLS IP components (7 builds total) for target `xc7z020clg400-1` at 100 MHz:

- `iir_filter/` - custom 6-channel, 4th-order Butterworth IIR (2 cascaded
  DF-II transposed biquads, Q2.14, int32 state, AXI-Stream, warm start).
  Build: `hls_config.cfg`, work dirs `build_csim/` and `build_syn/`.
  Packaged IP: `build_syn/iir_filter.zip`.
- `cnn_accel/` - 1D DS-CNN fixed-point inference core with compile-time weights
  per input condition. Builds `cnn_accel_raw`, `cnn_accel_fir`,
  `cnn_accel_iir` via `hls_config_{raw,fir,iir}.cfg` (`-DCNN_COND=0/1/2`) and
  `build_{raw,fir,iir}/`; packaged IPs `build_<cond>/cnn_accel_<cond>.zip`.
- `snn_accel/` - signed block-delta spike encoder + 3-layer LIF SNN inference
  core with compile-time weights per input condition. Builds
  `snn_accel_raw`, `snn_accel_fir`, `snn_accel_iir` via
  `hls_config_{raw,fir,iir}.cfg` (`-DSNN_COND=0/1/2`) and
  `build_{raw,fir,iir}/`; packaged IPs `build_<cond>/snn_accel_<cond>.zip`.

Each component directory holds its C++ source, testbench, per-condition
`hls_config*.cfg` and Vitis build output. Packaging produces the IP catalog
entries (`component.xml` under `build_*/hls/impl/ip/`) consumed by the Vivado
block design in `../vivado/` during Phase 3.

## Implemented Phase 2 layout

```
hardware/hls/
  common/fixed_point.h           shared explicit integer fixed-point helpers
  generated/                     22 generated files from frozen ml/ assets
    iir_coeffs.h, weights_cnn_<cond>.h, weights_snn_<cond>.h,
    tb_vectors_*, tb_boundary_*, tb_fixed_point.h, manifest.json
  iir_filter/
    iir_filter.cpp, tb_iir_filter.cpp, hls_config.cfg
    build_csim/, build_syn/iir_filter.zip
  cnn_accel/
    cnn_accel.cpp, cnn_accel_body.inc, tb_cnn_accel.cpp
    hls_config_{raw,fir,iir}.cfg, build_{raw,fir,iir}/
  snn_accel/
    snn_accel.cpp, snn_accel_body.inc, tb_snn_accel.cpp
    hls_config_{raw,fir,iir}.cfg, build_{raw,fir,iir}/
```

Do not edit `generated/` by hand: regenerate from the frozen `ml/` references
with `scripts/gen_hls_assets.py` (run using the project virtualenv
`.venv/bin/python` because `ml/` imports torch).

## Build and verification

From the repository root:

```bash
source "$HOME/tools/xilinx-sdu/2026.1/Vitis/settings64.sh"

# Regenerate assets and run the 7-check asset test
.venv/bin/python scripts/gen_hls_assets.py
.venv/bin/python scripts/test_hls_assets.py

# Full 7-build flow: assets -> C-sim -> compile -> quick co-sim -> impl -> package
python3 scripts/build_hls.py

# Subset / collect only / optional full co-sim
python3 scripts/build_hls.py --only iir_filter
python3 scripts/build_hls.py --collect-only
python3 scripts/build_hls.py --full-cosim
```

`scripts/build_hls.py` sources the Vitis settings internally, invokes
`vitis-run --mode hls --csim`, `v++ -c --mode hls`, quick
`HLS_TB_QUICK=1 vitis-run --mode hls --cosim`, `vitis-run --mode hls --impl`
and `vitis-run --mode hls --package`, then collects results into
`../../results/hls/`:

- `verification.json`, `resources.json`, `summary.csv`, `summary.md`
- `logs/<build>_<stage>.log`
- `reports/<build>/` (compile, impl syn/P&R, routed timing/utilization)
- `cosim/<build>/` (co-sim log, report, latency, transaction report)
- `assets_test.json`

Result summary (2026-12-24): all 7 builds PASS C-sim and quick C/RTL co-sim
with 0 numerical deviations and 100 % prediction agreement; all meet 100 MHz
standalone timing; all IP catalogs packaged. See `../../docs/06-fpga-implementation.md`
for interfaces/register maps, datapaths, precision, verification details,
separate IIR vs CNN/SNN resource/timing tables and Phase 3 wiring notes.

## Build order and Phase 3 handoff

`hardware/hls` (package IPs) -> `hardware/vivado` (block design, FIR Compiler,
bitstreams, XSA) -> `vitis/` (platform, firmware).

Phase 3 consumes the packaged IPs and must add the FIR Compiler instance,
`sample_streamer`/`filter_writer`, BRAM rings, SmartConnect and PS AXI-Lite/
buffer connections. IIR control bits are `ap_none` (`reset_arm`, `warm_start`,
`framing_error`), so wire them directly to PL/PS GPIO or wrap them to AXI-Lite;
keep FIR preload samples out of the IIR input. SNN IPs also expose AXI-Lite
`enc_out[50]` and `activity_out[4]` for diagnostics. The original frozen plan
and reconciliation are in `../../docs/12-phase2-plan.md`; board-level tests
(forced backpressure, ring-boundary/malformed-sample injection, replay) and
FIR Compiler resource/timing reports remain Phase 3-4 work.
