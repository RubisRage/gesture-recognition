#!/bin/bash
# Program one Phase 3 variant: scripts/program_phase3.sh gesture_cnn_raw_replay
set -e

# The Vitis settings script is bash-only; re-exec under bash if started with sh.
if [ -z "${BASH_VERSION:-}" ]; then
    exec bash "$0" "$@"
fi

usage() {
    echo "usage: program_phase3.sh <project>" >&2
    echo "  <project>: gesture_<cnn|snn>_<raw|fir|iir>_<live|replay>" >&2
    exit 2
}

if [ "$#" -ne 1 ] || [ -z "$1" ]; then
    usage
fi
PROJECT="$1"
case "$PROJECT" in
    gesture_cnn_raw_live|gesture_cnn_raw_replay|\
    gesture_cnn_fir_live|gesture_cnn_fir_replay|\
    gesture_cnn_iir_live|gesture_cnn_iir_replay|\
    gesture_snn_raw_live|gesture_snn_raw_replay|\
    gesture_snn_fir_live|gesture_snn_fir_replay|\
    gesture_snn_iir_live|gesture_snn_iir_replay) ;;
    *)
        echo "program_phase3.sh: unknown project '$PROJECT'" >&2
        usage
        ;;
esac

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
XIL="${XILINX_ROOT:-/home/rubisrage/xilinx-sdu/2026.1}"
source "$XIL/Vitis/settings64.sh"
cd "$ROOT"
xsdb scripts/program_phase3.tcl "$PROJECT"
