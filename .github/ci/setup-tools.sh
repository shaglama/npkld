#!/usr/bin/env bash
# Get what the gates need onto a GitHub-hosted Ubuntu 26.04 runner.
#
#   .github/ci/setup-tools.sh
#
# LLVM and a few other packages come from Ubuntu's archive, and the Nitpick compiler is built
# from source in .nitpick/, unless the cache had it. The programs of LLVM, the compiler's code
# and the compiler itself have to have the checksums in tests/tools.toml and pins.env, wherever
# they came from. With NPKLD_CI_SKIP_APT=1 nothing is installed, for a trial without root.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/../.."
. scripts/pins.sh # pin, die, sha256_of
. .github/ci/pins.env

export LLVM_BIN=/usr/lib/llvm-20/bin

if [ "${NPKLD_CI_SKIP_APT:-0}" != 1 ]; then
    packages=()
    for name in $LLVM_PACKAGES; do packages+=("$name=$LLVM_PACKAGE_VERSION"); done
    # shellcheck disable=SC2206 # a list of words
    packages+=($OTHER_PACKAGES)
    echo "installing ${packages[*]}"
    sudo apt-get update -qq
    sudo env DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends --allow-downgrades \
        "${packages[@]}" >/dev/null
fi

for name in ld.lld llc opt clang llvm-as llvm-dwarfdump; do
    want=$(pin llvm "$(tr .- __ <<<"$name")_sha256")
    got=$(sha256_of "$LLVM_BIN/$name")
    [ "$got" = "$want" ] || die "$LLVM_BIN/$name has digest $got, and $want is pinned"
done
echo "LLVM $(pin llvm version) is as pinned"

# The gates show whether another version of these matters.
compare() { # compare SECTION COMMAND...
    local section=$1 want got
    shift
    want=$(pin "$section" version)
    got=$("$@" 2>/dev/null | sed -n 1p) || true
    case " $got " in
        *[\ -]"$want"[\ .-]*) echo "$section: $got" ;;
        *) echo "::warning::$section is \"$got\", and the tests were written with $want" ;;
    esac
}
compare gcc gcc --version
compare gnu_ld ld.bfd --version
compare readelf readelf --version
compare gdb gdb --version
compare glibc ldd --version

commit=$(pin nitpick commit)
if [ ! -d .nitpick/.git ]; then
    git init -q .nitpick
    git -C .nitpick fetch -q --depth 1 "$(pin nitpick repo)" "$commit"
    git -C .nitpick checkout -q --detach FETCH_HEAD
fi
scripts/toolchain.sh # which checks the commit, the compiler's code and the runtime
got=$(sha256_of .nitpick/build/npkc)
[ "$got" = "$NPKC_SHA256" ] || die ".nitpick/build/npkc has digest $got, and $NPKC_SHA256 is pinned"
echo "the compiler is as pinned"
