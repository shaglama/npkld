#!/bin/sh
# Clone the pinned Nitpick compiler into .nitpick/ and build npkc + npkrt.o.
#
#   LLVM_BIN=/usr/lib/llvm-20/bin scripts/toolchain.sh
#
# NITPICK_REPO may name a local checkout (read-only clone). Nothing outside
# .nitpick/ is written.
set -eu
cd "$(dirname "$0")/.."
. scripts/pins.sh
want_llvm

commit=$(pin nitpick commit)
repo=${NITPICK_REPO:-$(pin nitpick repo)}

if [ ! -d .nitpick/.git ]; then
    rm -rf .nitpick
    git clone --quiet --no-checkout "$repo" .nitpick
    git -C .nitpick checkout --quiet --detach "$commit"
fi
head=$(git -C .nitpick rev-parse HEAD)
[ "$head" = "$commit" ] || die ".nitpick is at $head, and $commit is pinned"
[ -z "$(git -C .nitpick status --porcelain --untracked-files=no)" ] ||
    die ".nitpick has changes in it; it is a pinned copy, not a workspace"

want_ll=$(pin nitpick npkc_ll_sha256)
want_rt=$(pin nitpick npkrt_o_sha256)
[ -n "$want_ll" ] || die "no npkc_ll_sha256 in tests/tools.toml"
[ -n "$want_rt" ] || die "no npkrt_o_sha256 in tests/tools.toml"

cd .nitpick
mkdir -p build
if [ ! -x build/npkc ] || [ ! -f build/npkrt.o ] || [ ! -f build/npkc.ll ] ||
   [ "$(sha256_of build/npkc.ll)" != "$want_ll" ] ||
   [ "$(sha256_of build/npkrt.o)" != "$want_rt" ]; then
    echo "building the Nitpick compiler at $commit"
    asm="$LLC -O0 -filetype=obj -relocation-model=static"
    $asm runtime/npkrt.ll -o build/npkrt.o
    got_rt=$(sha256_of build/npkrt.o)
    [ "$got_rt" = "$want_rt" ] ||
        die "npkrt.o has digest $got_rt, and $want_rt is pinned"
    $asm bootstrap/seed/stage1.ll -o build/builder.o
    "$LLD" -static -o build/builder build/builder.o build/npkrt.o
    ./build/builder src/npkc.npk -o build/npkc.ll
    got_ll=$(sha256_of build/npkc.ll)
    [ "$got_ll" = "$want_ll" ] ||
        die "npkc.ll has digest $got_ll, and $want_ll is pinned"
    $asm build/npkc.ll -o build/npkc.o
    "$LLD" -static -o build/npkc build/npkc.o build/npkrt.o
fi
echo "Nitpick $commit is ready, npkc.ll $want_ll, npkrt.o $want_rt"
