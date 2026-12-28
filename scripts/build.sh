#!/bin/sh
# Build one Nitpick program with --extra-picky=no-wildx.
#
#   LLVM_BIN=/usr/lib/llvm-20/bin scripts/build.sh [-O0|-O2] SOURCE.npk [OUT_PATH]
#
# When OUT_PATH is omitted, outputs to build/<stem> (or build/<stem>.O0 for -O0).
# LINKER may override ld.lld (for self-linking Rung 1).
set -eu
cd "$(dirname "$0")/.."
. scripts/pins.sh
want_llvm

opt=-O2
case "${1:-}" in -O0|-O2) opt=$1; shift ;; esac
[ $# -ge 1 ] && [ $# -le 2 ] || die "usage: scripts/build.sh [-O0|-O2] SOURCE.npk [OUT_PATH]"

src=$1
if [ $# -eq 2 ]; then
    out=$2
else
    stem=$(basename "$src" .npk)
    if [ "$opt" = -O0 ]; then out="build/$stem.O0"; else out="build/$stem"; fi
fi

[ -x .nitpick/build/npkc ] && [ -f .nitpick/build/npkrt.o ] || scripts/toolchain.sh
runtime="$PWD/.nitpick/build/npkrt.o"
linker=${LINKER:-$LLD}

mkdir -p "$(dirname "$out")"
.nitpick/build/npkc "$src" -o "$out.ll" --extra-picky=no-wildx

# Run LLVM from the output directory so module source paths don't perturb output.
outdir=$(cd "$(dirname "$out")" && pwd)
name=$(basename "$out")
(
    cd "$outdir"
    ir="$name.ll"
    if [ "$opt" = -O2 ]; then
        "$OPT" -O2 -S "$name.ll" -o "$name.opt.ll"
        ir="$name.opt.ll"
    fi
    "$LLC" "$opt" -filetype=obj -relocation-model=static "$ir" -o "$name.o"
    "$linker" -static -o "$name" "$name.o" "$runtime"
)
echo "built $out"
