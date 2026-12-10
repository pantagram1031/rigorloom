#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Atheris coverage-guided fuzzing harness for rigorloom parsers.

Usage (nightly Linux CI):
    python engine/tests/fuzz/atheris_harness.py --target form_inspect corpus_dir -max_total_time=60 -rss_limit_mb=768 -timeout=5

Usage (dry-run / replay / synthetic crash check):
    python engine/tests/fuzz/atheris_harness.py --target hwpeqn_parse --replay engine/tests/fixtures/fuzz_corpus/hwpeqn_parse
    python engine/tests/fuzz/atheris_harness.py --target hwpeqn_parse --synthetic-crash
"""
from __future__ import annotations

import argparse
import sys
import tempfile
from pathlib import Path

FUZZ_DIR = Path(__file__).resolve().parent
if str(FUZZ_DIR) not in sys.path:
    sys.path.insert(0, str(FUZZ_DIR))

from helpers import PARSER_TARGETS, ContractViolation, load_xfail_manifest, run_target  # noqa: E402

SYNTHETIC_TRIGGER = b"SYNTHETIC_FUZZ_CRASH_MARKER_V1"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Atheris fuzz harness for rigorloom parsers")
    parser.add_argument("--target", required=True, choices=sorted(PARSER_TARGETS))
    parser.add_argument("--replay", type=Path, default=None, help="Replay files without Atheris")
    parser.add_argument("--ignore-known", action="store_true", help="Ignore crash signatures already in xfail manifest")
    parser.add_argument("--synthetic-crash", action="store_true", help="Trigger synthetic crash for CI dry-run verification")
    args, fuzzer_args = parser.parse_known_args(argv)

    known_sigs = set(load_xfail_manifest().get("signatures", {}).keys()) if args.ignore_known else set()
    tmp_dir = Path(tempfile.mkdtemp(prefix=f"rl_atheris_{args.target}_"))

    def test_one_input(data: bytes) -> None:
        if args.synthetic_crash and SYNTHETIC_TRIGGER in data:
            raise RuntimeError(f"Synthetic seeded crash triggered for target={args.target}")
        try:
            run_target(args.target, data, tmp_dir)
        except ContractViolation as cv:
            if cv.signature in known_sigs:
                return
            raise

    if args.replay is not None:
        files = [args.replay] if args.replay.is_file() else sorted(p for p in args.replay.iterdir() if p.is_file())
        for f in files:
            test_one_input(f.read_bytes())
        print(f"replayed {len(files)} inputs for target={args.target} cleanly")
        return 0

    if args.synthetic_crash and not fuzzer_args:
        test_one_input(SYNTHETIC_TRIGGER)
        return 0

    import atheris  # type: ignore[import-not-found]

    atheris.instrument_all()
    atheris.Setup([sys.argv[0], *fuzzer_args], test_one_input)
    atheris.Fuzz()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
