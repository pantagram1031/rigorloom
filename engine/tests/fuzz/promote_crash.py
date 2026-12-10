#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Crash-promotion helper: copy a minimized nightly crash artifact into rigorloom's PR regression corpus."""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

FUZZ_DIR = Path(__file__).resolve().parent
if str(FUZZ_DIR) not in sys.path:
    sys.path.insert(0, str(FUZZ_DIR))

from helpers import CORPUS_DIR, MANIFEST_PATH, PARSER_TARGETS, load_xfail_manifest  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Promote a minimized crash input into fuzz_corpus/")
    parser.add_argument("--target", required=True, choices=sorted(PARSER_TARGETS))
    parser.add_argument("--crash", required=True, type=Path, help="Path to minimized crash input")
    parser.add_argument("--xfail-reason", default="", help="Optional xfail reason until bug is fixed")
    args = parser.parse_args(argv)

    data = args.crash.read_bytes()
    digest = hashlib.sha256(data).hexdigest()[:10]
    dest_dir = CORPUS_DIR / args.target
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / f"crash_{digest}.bin"
    dest.write_bytes(data)

    rel = f"{args.target}/{dest.name}"
    if args.xfail_reason:
        manifest = load_xfail_manifest()
        manifest.setdefault("fixtures", {})[rel] = args.xfail_reason
        MANIFEST_PATH.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    print(f"promoted crash ({len(data)} bytes) -> {dest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
