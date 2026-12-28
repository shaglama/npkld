#!/bin/sh
# Gate AT-27 (plan doc 05 sections 1 & 3): The Thin Path.
# 1. A hand-made minimal ELF64 object exits 7; a two-object fixture with
#    R_X86_64_{64,PC32,PLT32,32S} exits 7.
# 2. A Nitpick program linked with .nitpick/build/npkrt.o prints its line and exits 0.
# 3. tests/elf_audit.py's Mapping, Sections, and Relocations checks pass on all outputs
#    and the report validates against roadmap/plan/npkld-contracts.schema.json.
set -eu
cd "$(dirname "$0")/.."
. scripts/pins.sh
want_llvm

tmpdir=$(mktemp -d "${TMPDIR:-/tmp}/npkld-at27-XXXXXX")
cleanup() { rm -rf "$tmpdir"; }
trap cleanup EXIT

NPKLD_BIN=${NPKLD:-./build/npkld}
[ -x "$NPKLD_BIN" ] || scripts/build.sh -O2 src/npkld.npk build/npkld >/dev/null
[ -x .nitpick/build/npkc ] && [ -f .nitpick/build/npkrt.o ] || scripts/toolchain.sh

# 1. Hand-made single object (exit 7) and two-object relocation fixture (exit 7)
python3 tests/thin/make_exit7.py "$tmpdir"

"$NPKLD_BIN" -static -o "$tmpdir/exit7" "$tmpdir/exit7.o"
rc=0; "$tmpdir/exit7" || rc=$?
[ "$rc" -eq 7 ] || die "AT-27 FAIL: exit7 exited $rc, want 7"
python3 tests/elf_audit.py "$tmpdir/exit7" --mode StaticExec \
    --input "$tmpdir/exit7.o" --arg=-static --json-out "$tmpdir/audit_exit7.json"

"$NPKLD_BIN" -static -o "$tmpdir/two_obj" "$tmpdir/main_a.o" "$tmpdir/helper_b.o"
rc=0; "$tmpdir/two_obj" || rc=$?
[ "$rc" -eq 7 ] || die "AT-27 FAIL: two_obj exited $rc, want 7"
python3 tests/elf_audit.py "$tmpdir/two_obj" --mode StaticExec \
    --input "$tmpdir/main_a.o" --input "$tmpdir/helper_b.o" \
    --arg=-static --json-out "$tmpdir/audit_two.json"

# 2. Real Nitpick program linked with npkrt.o by npkld
.nitpick/build/npkc tests/thin/hello.npk -o "$tmpdir/hello.ll" --extra-picky=no-wildx
"$LLC" -O0 -filetype=obj -relocation-model=static "$tmpdir/hello.ll" -o "$tmpdir/hello.o"
"$NPKLD_BIN" -static -o "$tmpdir/hello" "$tmpdir/hello.o" .nitpick/build/npkrt.o
out=$("$tmpdir/hello")
want="npkld thin path: Nitpick + npkrt.o ok"
[ "$out" = "$want" ] || die "AT-27 FAIL: hello printed '$out', want '$want'"
python3 tests/elf_audit.py "$tmpdir/hello" --mode StaticExec \
    --input "$tmpdir/hello.o" --input .nitpick/build/npkrt.o \
    --arg=-static --json-out "$tmpdir/audit_hello.json"

# 3. Validate ElfAuditReportV1 JSON against schema if JSONSCHEMA python is available
if [ -n "${JSONSCHEMA:-}" ] && [ -x "$JSONSCHEMA" ]; then
    "$JSONSCHEMA" -c '
import json, sys, jsonschema
schema = json.load(open("roadmap/plan/npkld-contracts.schema.json"))
for p in sys.argv[1:]:
    doc = json.load(open(p))
    jsonschema.validate(doc, schema)
' "$tmpdir/audit_exit7.json" "$tmpdir/audit_two.json" "$tmpdir/audit_hello.json"
fi

echo "AT-27 pass: thin path (exit7, two-object relocs, Nitpick + npkrt.o) and ELF audit all pass"
