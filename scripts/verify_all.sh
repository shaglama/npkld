#!/usr/bin/env bash
# Build npkld and run its gates (plan doc 05 section 3), several at a time.
#
#   scripts/verify_all.sh [--quick] [--skip GATE]... [GATE...]
#
#   --quick      fewer random cases, and none of the three long rungs of the ladder
#   --skip GATE  leave this one out
#   --list       name the gates
#   GATE...      run only these
#
# Every gate has a temporary directory of its own, so they don't get in each other's
# way. What they print goes to build/verify/GATE.log. JOBS is how many run at a time,
# by default one for each processor. LLVM_BIN, NIKOS_BIN, MUSL_ROOT and JSONSCHEMA
# say where tools are (docs/TESTING.md).
set -uo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."

export LLVM_BIN=${LLVM_BIN:-/usr/lib/llvm-20/bin}
export NIKOS_BIN=${NIKOS_BIN:-$HOME/.local/nikos/bin}
JOBS=${JOBS:-$(nproc)}
LOGS=build/verify

quick=0 list=0 only=() skip=()
while [ $# -gt 0 ]; do
    case $1 in
        --quick) quick=1 ;;
        --list) list=1 ;;
        --skip) [ $# -gt 1 ] || { echo "--skip needs the name of a gate" >&2; exit 2; }; shift; skip+=("$1") ;;
        -h|--help) sed -n '2,/^[^#]/s/^# \{0,1\}//p' "$0"; exit 0 ;;
        -*) echo "$0: unknown option $1" >&2; exit 2 ;;
        *) only+=("$1") ;;
    esac
    shift
done

links=5000 damaged=100000 packed=200
if [ "$quick" = 1 ]; then
    links=1000 damaged=20000 packed=50
    skip+=(rung1 rung3 rung5)
fi
workers=$(( JOBS / 4 > 0 ? JOBS / 4 : 1 ))

# Name, command, and what it stands for. The slowest come first, so that none is waited
# for at the end.
gates=(
    "rung5|python3 tests/trophies/rung5_real_programs.py|AT-26: eight C programs, by their own tests"
    "rung3|python3 tests/trophies/rung3_c_testsuite.py|AT-26: c-testsuite with glibc and musl"
    "rung1|python3 tests/trophies/rung1_nitpick_static.py|AT-26: Nitpick programs, and npkld itself"
    "malformed|python3 tests/malformed_elf.py --count $damaged --workers $workers|AT-25: $damaged damaged inputs"
    "diff|python3 tests/diff_lld.py --count $links --workers $workers|AT-24: $links links compared with ld.lld"
    "unpack|python3 tests/unpack.py --objects $packed --damaged $((packed * 50)) --workers $workers|AT-29: compressed sections"
    "stage2|python3 tests/stage2/run_stage2.py|AT-08 to AT-11, AT-23: names, merging, self-link"
    "rung6|python3 tests/trophies/rung6_native_chain.py|AT-26: npkc, npkcee and noom"
    "stage3|python3 tests/stage3/run_stage3.py|AT-12 to AT-14, AT-16 to AT-18: layout, tables"
    "rung4|python3 tests/trophies/rung4_tls_ifunc_lua.py|AT-26: thread-locals, IFUNC, dlopen, Lua"
    "relocations|python3 tests/relocations/run_relocations.py --workers $workers|AT-32: every relocation of real programs"
    "semantics|python3 tests/semantics/run_semantics.py|AT-28: small links whose result is known"
    "semantics-O0|env NPKLD=build/npkld-O0 python3 tests/semantics/run_semantics.py|AT-28: with npkld built at -O0"
    "semantics-lld|python3 tests/semantics/run_semantics.py --linker lld|AT-28: ld.lld agrees with the cases"
    "semantics-bfd|python3 tests/semantics/run_semantics.py --linker bfd|AT-28: GNU ld agrees with the cases"
    "seed|bash tests/at01_seed.sh|AT-01: the seed program"
    "nikos|bash tests/at02_nikos.sh|AT-02: proofs about the contracts"
    "thin|bash tests/at27_thin.sh|AT-27: the smallest programs"
    "versions|python3 tests/version_scripts.py --workers $workers|AT-31: version scripts compared with GNU ld"
    "demangle|python3 tests/demangle.py|AT-30: names of C++"
    "stage1|python3 tests/stage1/run_stage1.py|AT-03 to AT-07: options and inputs"
    "stage4|python3 tests/stage4/run_stage4.py|AT-15, AT-19, AT-20, AT-22: relocations, audit"
    "repeat|python3 tests/repeat.py|AT-21: the same bytes again, build IDs"
    "unwind|python3 tests/unwind_dlopen.py|doc 04 section 3: loader, exceptions, GDB"
    "rung2|python3 tests/trophies/rung2_freestanding_qemu.py|AT-26: a kernel image in QEMU"
    "docs|python3 tests/check_docs.py|the documents name what there is"
)

has() { # has WORD LIST...
    local word=$1 other
    shift
    for other in "$@"; do [ "$word" = "$other" ] && return 0; done
    return 1
}

names=()
for gate in "${gates[@]}"; do names+=("${gate%%|*}"); done
if [ "$list" = 1 ]; then
    for gate in "${gates[@]}"; do printf '%-14s %s\n' "${gate%%|*}" "${gate##*|}"; done
    exit 0
fi
for name in ${only[@]+"${only[@]}"} ${skip[@]+"${skip[@]}"}; do
    has "$name" "${names[@]}" || { echo "$0: there is no gate $name; --list names them" >&2; exit 2; }
done

rm -rf "$LOGS"
mkdir -p "$LOGS"
echo "building npkld at -O0 and -O2"
scripts/build.sh -O0 src/npkld.npk build/npkld-O0 >"$LOGS/build-O0.log" 2>&1 & o0=$!
scripts/build.sh -O2 src/npkld.npk build/npkld >"$LOGS/build-O2.log" 2>&1 & o2=$!
wait $o0 || { cut -c1-300 "$LOGS/build-O0.log"; echo "the build at -O0 failed" >&2; exit 1; }
wait $o2 || { cut -c1-300 "$LOGS/build-O2.log"; echo "the build at -O2 failed" >&2; exit 1; }

run_gate() { # run_gate NAME COMMAND...
    local name=$1 began=$EPOCHREALTIME status
    shift
    nice -n 5 "$@" >"$LOGS/$name.log" 2>&1
    status=$?
    awk -v s="$status" -v a="$began" -v b="$EPOCHREALTIME" 'BEGIN { printf "%d %.1f\n", s, b - a }' >"$LOGS/$name.rc"
}

running=0 left_out=()
for gate in "${gates[@]}"; do
    IFS='|' read -r name command about <<<"$gate"
    if has "$name" ${skip[@]+"${skip[@]}"} || { [ ${#only[@]} -gt 0 ] && ! has "$name" "${only[@]}"; }; then
        left_out+=("$name")
        continue
    fi
    if [ "$running" -ge "$JOBS" ]; then
        wait -n
        running=$((running - 1))
    fi
    # shellcheck disable=SC2086 # the command is a list of words
    run_gate "$name" $command &
    running=$((running + 1))
done
wait

passed=0 failed=()
for gate in "${gates[@]}"; do
    IFS='|' read -r name command about <<<"$gate"
    if has "$name" ${left_out[@]+"${left_out[@]}"}; then continue; fi
    if ! read -r status seconds <"$LOGS/$name.rc" || [ -z "$seconds" ]; then
        printf '[FAIL] %-14s          no result recorded\n' "$name"
        failed+=("$name")
        continue
    fi
    if [ "$status" = 0 ]; then
        passed=$((passed + 1))
        verdict=PASS
    else
        failed+=("$name")
        verdict=FAIL
    fi
    printf '[%s] %-14s %6ss  %s\n' "$verdict" "$name" "$seconds" "$about"
done
for name in ${failed[@]+"${failed[@]}"}; do
    printf '\n=== the end of %s ===\n' "$LOGS/$name.log"
    tail -n 25 "$LOGS/$name.log" | cut -c1-400
done

echo
echo "$passed passed, ${#failed[@]} failed, ${#left_out[@]} not run${left_out[*]:+ (${left_out[*]})}"
[ ${#failed[@]} -eq 0 ]
