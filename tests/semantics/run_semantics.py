#!/usr/bin/env python3
"""Does the output mean what the inputs say?

Every case links something small whose result is known: what a program prints,
which symbols a library exports, which mistakes are refused. The cases come from
bugs that were found, and from what ld.lld and GNU ld do.

    run_semantics.py                      run all cases with build/npkld (or $NPKLD)
    run_semantics.py weak version         only those whose name contains one of the words
    run_semantics.py scripts              only those of a topic
    run_semantics.py --linker lld         run them with ld.lld (bfd: GNU ld)
"""

import argparse
import concurrent.futures
import os
import pathlib
import shutil
import sys
import tempfile
import time
import traceback

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import harness  # noqa: E402

TOPICS = ["symbols", "names", "loading", "output", "options", "rare", "scripts", "models", "objects", "folding", "ordering",
          "lto", "diagnostics"]


def run_case(case, linker, keep):
    directory = tempfile.mkdtemp(prefix=f"npkld-{case.name}-")
    try:
        case.func(harness.Box(directory, linker))
        return None
    except harness.Failed as e:
        return str(e)
    except Exception:  # a broken case must not end the run
        return traceback.format_exc()
    finally:
        if keep:
            print(f"  {case.name}: {directory}")
        else:
            shutil.rmtree(directory, ignore_errors=True)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("words", nargs="*", help="run only cases of this topic, or whose name contains this")
    ap.add_argument("--linker", choices=sorted(harness.LINKERS), default="npkld")
    ap.add_argument("--jobs", type=int, default=min(8, os.cpu_count() or 1))
    ap.add_argument("--keep", action="store_true", help="keep the directories of the cases")
    ap.add_argument("--list", action="store_true", help="list the cases")
    args = ap.parse_args()

    for topic in TOPICS:
        __import__(f"cases_{topic}")
    cases = [c for c in harness.CASES if not args.words or any(w == c.topic or w in c.name for w in args.words)]
    names = [c.name for c in harness.CASES]
    twice = {n for n in names if names.count(n) > 1}
    if twice:
        sys.exit(f"cases of the same name: {', '.join(sorted(twice))}")
    if args.list:
        for c in cases:
            print(f"{c.topic:8} {c.name:40} {c.doc}")
        return 0

    start = time.time()
    failed = differs = 0
    with concurrent.futures.ThreadPoolExecutor(args.jobs) as pool:
        for c, why in zip(cases, pool.map(lambda c: run_case(c, args.linker, args.keep), cases)):
            known = c.differs.get(args.linker)
            if why and known:
                differs += 1
                print(f"[DIFF] {c.topic}/{c.name}: {known}")
            elif why:
                failed += 1
                print(f"[FAIL] {c.topic}/{c.name}: {c.doc}\n       " + why.strip().replace("\n", "\n       "))
            elif known:
                failed += 1
                print(f"[FAIL] {c.topic}/{c.name}: {args.linker} doesn't differ, although the case says: {known}")
            else:
                print(f"[PASS] {c.topic}/{c.name}")
    if args.linker == "npkld" and not args.words:
        unseen = harness.catalog_codes() - harness.SEEN_CODES
        if unseen:
            failed += 1
            print(f"[FAIL] no case raised {', '.join(sorted(unseen))}")
    print(f"{args.linker}: {len(cases) - failed - differs} passed, {differs} known differences, "
          f"{failed} failed in {time.time() - start:.1f} s")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
