#!/bin/sh
# Gate AT-01 (plan doc 05 sections 3 & 6): build the seed at -O0 and -O2 with
# the pinned tools; each build prints exactly tests/seed/expected.txt and exits 0.
# Before that, compare the constants of ELF with those of the system's elf.h, and
# check the empty handles and the packing of fields.
# The script makes its own build directory and removes it only if it made it.
set -eu
cd "$(dirname "$0")/.."
. scripts/pins.sh
want_llvm

created_dir=0
tmpdir=$(mktemp -d "${TMPDIR:-/tmp}/npkld-at01-XXXXXX")
created_dir=1
cleanup() {
    if [ "$created_dir" -eq 1 ] && [ -d "$tmpdir" ]; then
        rm -rf "$tmpdir"
    fi
}
trap cleanup EXIT

python3 tests/contracts/check_elf_h.py
scripts/build.sh -O2 tests/contracts/contracts.npk "$tmpdir/contracts" >/dev/null
"$tmpdir/contracts"

scripts/build.sh -O0 tests/seed/seed.npk "$tmpdir/seed.O0" >/dev/null
scripts/build.sh -O2 tests/seed/seed.npk "$tmpdir/seed.O2" >/dev/null

want=$(cat tests/seed/expected.txt)
fail=0
for prog in "$tmpdir/seed.O0" "$tmpdir/seed.O2"; do
    out=$("$prog") || { echo "AT-01 FAIL: $prog exited $?"; fail=1; continue; }
    if [ "$out" != "$want" ]; then
        echo "AT-01 FAIL: $prog printed '$out', want '$want'"
        fail=1
    fi
done
[ "$fail" -eq 0 ] || exit 1
echo "AT-01 pass: seed at -O0 and -O2 prints expected line and exits 0"
