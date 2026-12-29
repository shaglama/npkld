"""What the tests test, and where they find what isn't part of the repository.
docs/TESTING.md lists the environment variables; without them these places are tried."""

import importlib.util
import os
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
HOME = pathlib.Path.home()

# The linker under test.
NPKLD = os.path.abspath(os.environ.get("NPKLD", ROOT / "build/npkld"))
# clang, ld.lld and the others.
LLVM_BIN = os.environ.get("LLVM_BIN", "/usr/lib/llvm-20/bin")

# A musl that isn't installed system-wide: usr/lib/x86_64-linux-musl and
# usr/include/x86_64-linux-musl are looked up below it.
MUSL_ROOT = pathlib.Path(os.environ.get("MUSL_ROOT", HOME / ".local/musl"))


def python_with_jsonschema() -> str:
    """A Python that has the package jsonschema, which validates reports."""
    known = os.environ.get("JSONSCHEMA", str(HOME / ".cache/npkmake-tools/jsonschema/bin/python"))
    if pathlib.Path(known).exists():
        return known
    if importlib.util.find_spec("jsonschema"):
        return sys.executable
    sys.exit("this gate needs the Python package jsonschema: install it, or set JSONSCHEMA to a Python that has it")
