#!/usr/bin/env bash
# Master end-to-end verification runner for all 27 npkld acceptance gates (AT-01..AT-27).
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

export LLVM_BIN="${LLVM_BIN:-/usr/lib/llvm-20/bin}"
export NIKOS_BIN="${NIKOS_BIN:-/home/randy/.local/nikos/bin}"

echo "=== Building npkld (-O0 and -O2, --extra-picky=no-wildx) ==="
scripts/build.sh -O0 src/npkld.npk build/npkld-O0
scripts/build.sh -O2 src/npkld.npk build/npkld

echo "=== Stage 0 (AT-01, AT-02, AT-27) ==="
bash tests/at01_seed.sh
bash tests/at02_nikos.sh
bash tests/at27_thin.sh

echo "=== Stage 1 (AT-03..AT-07) ==="
python3 tests/stage1/run_stage1.py

echo "=== Stage 2 (AT-08..AT-11, AT-23) ==="
python3 tests/stage2/run_stage2.py

echo "=== Stage 3 (AT-12..AT-14, AT-16..AT-18) ==="
python3 tests/stage3/run_stage3.py

echo "=== Stage 4 (AT-15, AT-19..AT-22) ==="
python3 tests/repeat.py
python3 tests/stage4/run_stage4.py

echo "=== Stage 5 Oracles (unwind_dlopen, AT-24, AT-25) ==="
python3 tests/unwind_dlopen.py
python3 tests/diff_lld.py --count 5000
python3 tests/malformed_elf.py --count 100000

echo "=== Stage 5 Target Ladder (AT-26: Rungs 1..6) ==="
python3 tests/trophies/run_all_rungs.py

echo "=== ALL 27 NPKLD GATES (AT-01..AT-27) PASSED ==="
