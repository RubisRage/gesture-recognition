# FIR Compiler standalone qualification

- Part: `xc7z020clg400-1`, clock 10.0 ns (100 MHz), I/O delays 1 ns
- Frozen coefficients: `ml/coeffs/fir.json`; derived real COE: `results/fir_compiler/fir_real.coe`
- Generated MIF vs frozen Q15 coefficients: **PASS**
- Configuration: `{'C_DATA_MEMTYPE': '1', 'C_DATA_MEM_PACKING': '1', 'C_LATENCY': '37', 'C_COEF_FILE_LINES': '28'}`
- Setup WNS: **5.9144439697265625 ns**; Hold WHS: **0.01277905516326427 ns**
- Utilization: `{'lut': 96, 'ff': 196, 'bram': 0.5, 'dsp': 1}`
- Result: **PASS**

Reports: `timing_summary.rpt`, `timing_setup.rpt`, `timing_hold.rpt`, `utilization.rpt`, `utilization_hierarchical.rpt`, `clock_utilization.rpt`, `design_analysis.rpt`.
