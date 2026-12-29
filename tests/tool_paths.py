"""Where the tests find what isn't part of the repository. docs/TESTING.md lists the
environment variables; without them these places are tried."""

import importlib.util
import os
import pathlib
import sys

HOME = pathlib.Path.home()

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
