#!/bin/bash
# Program the PYNQ-Z2 with the recorder bitstream + recorder firmware.
# Usage:  recording/program_recorder.sh
# Environment: XILINX_ROOT overrides /home/rubisrage/xilinx-sdu/2026.1
set -e
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
XIL="${XILINX_ROOT:-/home/rubisrage/xilinx-sdu/2026.1}"
source "$XIL/Vitis/settings64.sh"
cd "$ROOT"
xsdb recording/program_recorder.tcl
