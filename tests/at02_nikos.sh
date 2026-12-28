#!/bin/sh
# Gate AT-02 (plan doc 05 sections 3 & 6): NIKOS runs on seed_checks_hold,
# reports 0 definite unsafe checks, 0 warnings, and SAFE. The report is kept at
# tests/seed/nikos-report.txt. Missing NIKOS fails the gate.
set -eu
cd "$(dirname "$0")/.."
. scripts/pins.sh
want_llvm
want_nikos

tmpdir=$(mktemp -d "${TMPDIR:-/tmp}/npkld-at02-XXXXXX")
cleanup() { rm -rf "$tmpdir"; }
trap cleanup EXIT

scripts/build.sh -O0 tests/seed/seed.npk "$tmpdir/seed.O0" >/dev/null
"$LLVM_AS" "$tmpdir/seed.O0.ll" -o "$tmpdir/seed.bc"
"$NIKOS_PP" "$tmpdir/seed.bc" -o "$tmpdir/seed.pp.bc"
"$NIKOS_ANALYZER" -allow-dbg-mismatch \
    -a=boa -a=dbz -a=nullity -a=sio -a=shc \
    --entry-points="npk.seed.seed_checks_hold" \
    -o "$tmpdir/seed.db" "$tmpdir/seed.pp.bc"
"$NIKOS_REPORT" -s full "$tmpdir/seed.db" > tests/seed/nikos-report.txt.new
mv tests/seed/nikos-report.txt.new tests/seed/nikos-report.txt

grep -q "Total number of definite unsafe checks: 0" tests/seed/nikos-report.txt ||
    die "AT-02 FAIL: NIKOS found definite unsafe checks; see tests/seed/nikos-report.txt"
grep -q "Total number of warnings              : 0" tests/seed/nikos-report.txt ||
    die "AT-02 FAIL: NIKOS reported warnings; see tests/seed/nikos-report.txt"
grep -q "The program is SAFE" tests/seed/nikos-report.txt ||
    die "AT-02 FAIL: NIKOS did not report SAFE; see tests/seed/nikos-report.txt"
echo "AT-02 pass: NIKOS reports 0 errors and 0 warnings on seed_checks_hold"
