#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Shared parser fuzzing targets, strict error contract, and xfail manifest helpers for rigorloom."""
from __future__ import annotations

import json
import struct
import sys
import traceback
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SCRIPTS_DIR = ROOT / "engine" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

FIXTURES_DIR = ROOT / "engine" / "tests" / "fixtures"
CORPUS_DIR = FIXTURES_DIR / "fuzz_corpus"
MANIFEST_PATH = FIXTURES_DIR / "fuzz_xfail_manifest.json"


class ContractViolation(AssertionError):
    """Raised when a rigorloom parser violates the strict error contract."""

    def __init__(self, target: str, exc_type: str, location: str, detail: str):
        self.target = target
        self.exc_type = exc_type
        self.location = location
        self.detail = detail
        super().__init__(f"[{target}] contract violation: {exc_type} at {location}: {detail}")

    @property
    def signature(self) -> str:
        return f"{self.target}:{self.exc_type}:{self.location}"


def _top_frame(exc: BaseException) -> str:
    tb = traceback.extract_tb(exc.__traceback__)
    if not tb:
        return "unknown"
    last = tb[-1]
    p = Path(last.filename)
    mod = p.parent.name if p.name == "__init__.py" else p.stem
    return f"{mod}:{last.name}"


def load_xfail_manifest() -> dict:
    if not MANIFEST_PATH.is_file():
        return {"signatures": {}, "fixtures": {}}
    return json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))


def _run_form_inspect(data: bytes, tmp: Path) -> None:
    import form_inspect

    p = tmp / "fuzz_form.hwpx"
    p.write_bytes(data)
    try:
        form_inspect.analyze(str(p), want_baseline=False)
    except (SystemExit, zipfile.BadZipFile, ET.ParseError, ValueError):
        return


def _run_preedit(data: bytes, tmp: Path) -> None:
    import preedit

    inp = tmp / "fuzz_in.hwpx"
    out = tmp / "fuzz_out.hwpx"
    inp.write_bytes(data)
    try:
        preedit.content_fingerprint(str(inp))
    except (preedit.PreeditError, zipfile.BadZipFile, ET.ParseError, ValueError):
        pass
    try:
        preedit.replace_placeholders(str(inp), str(out), {"__FUZZ_KEY__": "val"}, on_zero_hits="ignore")
    except (preedit.PreeditError, zipfile.BadZipFile, ET.ParseError, ValueError):
        pass
    try:
        preedit.delete_guide_paragraphs(str(inp), str(out), color="#0000FF")
    except (preedit.PreeditError, zipfile.BadZipFile, ET.ParseError, ValueError):
        pass


def _run_hwpx_tables(data: bytes, _tmp: Path) -> None:
    import hwpx_tables

    xml = data.decode("utf-8", errors="replace")
    tables = hwpx_tables.scan_tables(xml)
    assert isinstance(tables, list)


def _run_hwpeqn_parse(data: bytes, _tmp: Path) -> None:
    import hwpeqn_parse

    script = data.decode("utf-8", errors="replace")
    tokens = hwpeqn_parse.tokenize(script)
    assert isinstance(tokens, list)
    res = hwpeqn_parse.parse(script)
    assert res is not None


PARSER_TARGETS = {
    "form_inspect": _run_form_inspect,
    "preedit": _run_preedit,
    "hwpx_tables": _run_hwpx_tables,
    "hwpeqn_parse": _run_hwpeqn_parse,
}


def run_target(target: str, data: bytes, tmp_dir: Path) -> None:
    """Execute `target` on `data` and raise ContractViolation on disallowed crashes."""
    fn = PARSER_TARGETS[target]
    try:
        fn(data, tmp_dir)
    except ContractViolation:
        raise
    except (MemoryError, RecursionError, struct.error, Exception) as exc:
        raise ContractViolation(
            target=target,
            exc_type=type(exc).__name__,
            location=_top_frame(exc),
            detail=str(exc)[:300],
        ) from exc
