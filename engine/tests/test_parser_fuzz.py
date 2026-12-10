# -*- coding: utf-8 -*-
"""PR-gated Hypothesis property tests and deterministic corpus replay for rigorloom parsers.

Targets:
  - engine/scripts/form_inspect.py
  - engine/scripts/preedit.py
  - engine/scripts/hwpx_tables.py
  - engine/scripts/hwpeqn_parse.py
"""
from __future__ import annotations

import io
import os
import sys
import zipfile
from pathlib import Path

import pytest
from hypothesis import HealthCheck, given, settings, strategies as st

FUZZ_DIR = Path(__file__).resolve().parent / "fuzz"
if str(FUZZ_DIR) not in sys.path:
    sys.path.insert(0, str(FUZZ_DIR))

from helpers import CORPUS_DIR, PARSER_TARGETS, ContractViolation, load_xfail_manifest, run_target  # noqa: E402

_MANIFEST = load_xfail_manifest()
_KNOWN_SIGNATURES = _MANIFEST.get("signatures", {})
_XFAIL_FIXTURES = _MANIFEST.get("fixtures", {})

_HYP_SETTINGS = settings(
    max_examples=int(os.environ.get("RL_FUZZ_EXAMPLES", "40")),
    derandomize=True,
    deadline=None,
    suppress_health_check=[
        HealthCheck.too_slow,
        HealthCheck.filter_too_much,
        HealthCheck.function_scoped_fixture,
    ],
)


def _check_with_manifest(target: str, data: bytes, tmp_path: Path) -> None:
    try:
        run_target(target, data, tmp_path)
    except ContractViolation as cv:
        if cv.signature in _KNOWN_SIGNATURES:
            return
        raise


def _hwpx_zip_strategy() -> st.SearchStrategy[bytes]:
    @st.composite
    def _build(draw):
        buf = io.BytesIO()
        members = draw(
            st.lists(
                st.tuples(
                    st.sampled_from([
                        "mimetype",
                        "version.xml",
                        "Contents/header.xml",
                        "Contents/section0.xml",
                        "Contents/content.hpf",
                        "META-INF/manifest.xml",
                    ]),
                    st.binary(min_size=0, max_size=512),
                ),
                min_size=1,
                max_size=5,
            )
        )
        with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for name, payload in members:
                zi = zipfile.ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0))
                zf.writestr(zi, payload, compress_type=zipfile.ZIP_DEFLATED)
        raw = bytearray(buf.getvalue())
        if draw(st.booleans()) and raw:
            idx = draw(st.integers(min_value=0, max_value=len(raw) - 1))
            raw[idx] ^= draw(st.integers(min_value=1, max_value=255))
        return bytes(raw)

    return _build()


def _table_xml_strategy() -> st.SearchStrategy[str]:
    frags = st.sampled_from([
        "<hp:tbl rowCnt='2' colCnt='2'>",
        "</hp:tbl>",
        "<hp:tr>",
        "</hp:tr>",
        "<hp:tc>",
        "</hp:tc>",
        "<hp:cellAddr colAddr='0' rowAddr='0'/>",
        "<hp:cellAddr colAddr='bad' rowAddr='-1'/>",
        "<hp:cellSpan colSpan='1' rowSpan='2'/>",
        "<hp:p><hp:run><hp:t>hello</hp:t></hp:run></hp:p>",
        "<hp:t/>",
        "</hp:bogus>",
    ])
    return st.lists(frags, min_size=0, max_size=24).map("".join)


def _hwpeqn_strategy() -> st.SearchStrategy[str]:
    tokens = st.sampled_from([
        "{", "}", " over ", " atop ", " sqrt ", " root ", " of ",
        " left ( ", " right ) ", " sum ", " int ", " from ", " to ",
        " ^ ", " _ ", " matrix { a # b & c } ", " alpha ", " beta ",
        " x ", " 123 ", ' "lit" ', "`", "~",
    ])
    return st.lists(tokens, min_size=0, max_size=24).map("".join)


@_HYP_SETTINGS
@given(data=st.one_of(st.binary(min_size=0, max_size=512), _hwpx_zip_strategy()))
def test_form_inspect_fuzz(data: bytes, tmp_path: Path) -> None:
    _check_with_manifest("form_inspect", data, tmp_path)


@_HYP_SETTINGS
@given(data=st.one_of(st.binary(min_size=0, max_size=512), _hwpx_zip_strategy()))
def test_preedit_fuzz(data: bytes, tmp_path: Path) -> None:
    _check_with_manifest("preedit", data, tmp_path)


@_HYP_SETTINGS
@given(xml=st.one_of(st.text(min_size=0, max_size=512), _table_xml_strategy()))
def test_hwpx_tables_fuzz(xml: str, tmp_path: Path) -> None:
    _check_with_manifest("hwpx_tables", xml.encode("utf-8", errors="replace"), tmp_path)


@_HYP_SETTINGS
@given(script=st.one_of(st.text(min_size=0, max_size=512), _hwpeqn_strategy()))
def test_hwpeqn_parse_fuzz(script: str, tmp_path: Path) -> None:
    _check_with_manifest("hwpeqn_parse", script.encode("utf-8", errors="replace"), tmp_path)


def _collect_corpus_cases():
    cases = []
    if not CORPUS_DIR.is_dir():
        return cases
    for target in sorted(PARSER_TARGETS):
        tdir = CORPUS_DIR / target
        if not tdir.is_dir():
            continue
        for f in sorted(tdir.iterdir()):
            if not f.is_file() or f.name.startswith("."):
                continue
            rel = f"{target}/{f.name}"
            marks = []
            if rel in _XFAIL_FIXTURES:
                marks.append(pytest.mark.xfail(strict=False, reason=str(_XFAIL_FIXTURES[rel])))
            cases.append(pytest.param(target, f, id=rel, marks=marks))
    return cases


_CORPUS_CASES = _collect_corpus_cases()


def test_corpus_covers_all_rigorloom_parsers() -> None:
    present = {c.values[0] for c in _CORPUS_CASES}
    missing = sorted(set(PARSER_TARGETS) - present)
    assert not missing, f"Missing corpus fixtures for parser target(s): {missing}"


@pytest.mark.parametrize("target,fixture_path", _CORPUS_CASES)
def test_corpus_replay(target: str, fixture_path: Path, tmp_path: Path) -> None:
    run_target(target, fixture_path.read_bytes(), tmp_path)
