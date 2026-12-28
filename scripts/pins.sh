# Sourced by scripts and tests from the repository root.
# Reads tests/tools.toml and checks pinned tools strictly via explicit env vars
# (LLVM_BIN, NIKOS_BIN, Z3): never searches PATH or $HOME (plan doc 05 section 6).

pin() { # pin SECTION KEY
    awk -v s="[$1]" -v k="$2" '
        $0 == s { on = 1; next }
        /^\[/   { on = 0 }
        on && $1 == k { gsub(/"/, "", $3); print $3; exit }' tests/tools.toml
}

die() { echo "$0: $*" >&2; exit 1; }

sha256_of() {
    sha256sum "$1" | cut -d ' ' -f 1
}

# Sets LLC, OPT, LLD, LLVM_AS to the pinned LLVM programs in LLVM_BIN,
# asserting each reports the pinned version.
want_llvm() {
    want=$(pin llvm version)
    [ -n "${LLVM_BIN:-}" ] || die "set LLVM_BIN to the directory containing LLVM $want (llc, opt, ld.lld, llvm-as)"
    for t in llc opt ld.lld llvm-as; do
        p="$LLVM_BIN/$t"
        [ -x "$p" ] || die "there is no $p"
        case $t in ld.lld) mark="LLD " ;; *) mark="LLVM version " ;; esac
        v=$("$p" --version 2>/dev/null | sed -n "s/.*$mark\\([0-9.]*\\).*/\\1/p" | head -n 1)
        [ "$v" = "$want" ] || die "$p is version '$v', and $want is pinned"
        case $t in
            llc)     LLC=$p ;;
            opt)     OPT=$p ;;
            ld.lld)  LLD=$p ;;
            llvm-as) LLVM_AS=$p ;;
        esac
    done
}

# Sets NIKOS_PP, NIKOS_ANALYZER, NIKOS_REPORT from NIKOS_BIN, asserting version.
want_nikos() {
    want=$(pin nikos version)
    [ -n "${NIKOS_BIN:-}" ] || die "set NIKOS_BIN to the directory containing NIKOS $want"
    for t in ikos ikos-pp ikos-analyzer ikos-report; do
        [ -x "$NIKOS_BIN/$t" ] || die "there is no $NIKOS_BIN/$t"
    done
    v=$("$NIKOS_BIN/ikos" --version 2>/dev/null | sed -n 's/^ikos \([0-9.]*\).*/\1/p' | head -n 1)
    [ "$v" = "$want" ] || die "$NIKOS_BIN/ikos is version '$v', and $want is pinned"
    NIKOS_PP="$NIKOS_BIN/ikos-pp"
    NIKOS_ANALYZER="$NIKOS_BIN/ikos-analyzer"
    NIKOS_REPORT="$NIKOS_BIN/ikos-report"
}
