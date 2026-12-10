#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Shared doc-core addressing conformance tests for rigorloom.

Verifies:
1. Unified doc-core grammar in rt_doc.parse_address / rt_doc.resolve on addressing.hwpx.
2. Linear-time O(n) ReDoS safety (< 1s on 100 KB malformed inputs).
3. Canonical 'at' adapter in rt_plan.py (fill_cell, replace_at_cell, set_run),
   exact flat at_para translation closing the 18-paragraph shift on addressing.hwpx,
   conflict rejection, and end-to-end execution via rt_apply + preedit.py.
4. Legacy regression (atPara, row/col/table, preedit.py ROW,COL#RUN).
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
RUNTIME = REPO / "runtime" / "scripts"
ENGINE = REPO / "engine" / "scripts"
for p in (RUNTIME, ENGINE):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import preedit  # noqa: E402
import rt_apply  # noqa: E402
import rt_doc  # noqa: E402
import rt_plan  # noqa: E402
from rt_codes import RpcError  # noqa: E402

FX_DIR = REPO / "tests" / "fixtures" / "doc_core"
FX_DOC = FX_DIR / "addressing.hwpx"
FX_JSON = FX_DIR / "addressing.json"


def _expected():
    return json.loads(FX_JSON.read_text(encoding="utf-8"))


# --------------------------------------------------------------------------- 1. Unified grammar

def test_unified_grammar_accept_vectors():
    exp = _expected()
    doc = rt_doc._load(str(FX_DOC))

    # Top-level paragraphs, line suffixes, and character ranges
    assert rt_doc.parse_address("p0") == {"kind": "para", "p": 0}
    assert rt_doc.parse_address("p0#L0") == {"kind": "para", "p": 0, "line": 0}
    assert rt_doc.parse_address("t0/r0/c0/p0#L0") == {
        "kind": "cellpara", "t": 0, "r": 0, "c": 0, "k": 0, "line": 0,
    }
    assert rt_doc.parse_address("p0:0-2") == {"kind": "para", "p": 0, "range": (0, 2)}
    assert rt_doc.parse_address("t0/r0/c0/p0:0-2") == {
        "kind": "cellpara", "t": 0, "r": 0, "c": 0, "k": 0, "range": (0, 2),
    }
    assert rt_doc.parse_address("p0:2-2") == {"kind": "para", "p": 0, "range": (2, 2)}

    # Nested table cell paragraph with range and line
    assert rt_doc.parse_address("t0/r2/c1/t0/r1/c0/p0#L0")["line"] == 0
    assert rt_doc.parse_address("t0/r2/c1/t0/r1/c0/p0:0-2")["range"] == (0, 2)

    # Page addresses (with and without space)
    assert rt_doc.parse_address("page:1") == {"kind": "page", "page": 1}
    assert rt_doc.parse_address("page: 1") == {"kind": "page", "page": 1}
    assert rt_doc.parse_address("page:   42") == {"kind": "page", "page": 42}

    # place:<id> with and without matching quotes
    first_place = exp["cell_places"][0]
    pid, expected_at = first_place["id"], first_place["at"]
    assert rt_doc.parse_address(f"place:{pid}") == {"kind": "place", "id": pid}
    assert rt_doc.parse_address(f'place:"{pid}"') == {"kind": "place", "id": pid}
    assert rt_doc.parse_address(f"place:'{pid}'") == {"kind": "place", "id": pid}

    # Resolution on addressing.hwpx
    assert rt_doc.resolve(doc, "p0#L0")["line"] == 0
    assert rt_doc.resolve(doc, "t0/r0/c0/p0#L0")["line"] == 0
    assert rt_doc.resolve(doc, "p0:0-2")["range"] == (0, 2)
    assert rt_doc.resolve(doc, "t0/r0/c0/p0:0-2")["range"] == (0, 2)
    assert rt_doc.resolve(doc, f'place:"{pid}"')["place"]["at"] == expected_at
    assert rt_doc.resolve(doc, "page: 1")["page"] == 1


@pytest.mark.parametrize("bad", [
    "p0:5-2",               # end < start
    "t0/r0/c0/p0:5-2",      # end < start on cell para
    "p0#L0:0-2",            # combined #L and :range
    "p0:0-2#L0",            # combined :range and #L
    "t0/r0/c0/p0#L0:0-2",   # combined on cell para
    "t0/r0/c0/p0:0-2#L0",   # combined on cell para
    "t0:0-2",               # range on non-paragraph
    "t0/r0:0-2",            # range on row
    "t0/r0/c0:0-2",         # range on cell
    "p0:a-b",               # non-numeric range
    "p0:1",                 # incomplete range
    "p0:1-2-3",             # extra dash
    "p0#2",                 # invalid line suffix
    "p0#L-1",               # negative line
    "",                     # empty
    "   ",                  # whitespace
])
def test_unified_grammar_reject_vectors(bad):
    with pytest.raises(rt_doc.DocError) as exc_info:
        rt_doc.parse_address(bad)
    assert exc_info.value.code == "bad_address"


# --------------------------------------------------------------------------- 2. ReDoS stress

def test_redos_100kb_malformed_inputs_under_1s():
    n = 100_000
    payloads = [
        "p" + "0" * n + "x",
        "t0" + "/r0/c0/t0" * (n // 9) + "!",
        "p0:" + "0" * n + "-0!",
        "p0#L" + "0" * n + "!",
        "p0" + "#L0" * (n // 3) + "!",
        "page:" + " " * n + "!",
    ]
    t0 = time.perf_counter()
    for s in payloads:
        with pytest.raises(rt_doc.DocError) as exc_info:
            rt_doc.parse_address(s)
        assert exc_info.value.code == "bad_address"
    elapsed = time.perf_counter() - t0
    assert elapsed < 1.0, f"ReDoS check took {elapsed:.3f}s (limit 1.0s)"


# --------------------------------------------------------------------------- 3. rt_plan.py canonical 'at' adapter

def test_rt_plan_translates_top_level_and_cell_paras_to_exact_flat_at_para():
    # On addressing.hwpx, 7 top-level paragraphs map to exact preedit flat indices
    expected_top = {
        "p0": 0,
        "p1": 1,
        "p2": 14,
        "p3": 19,
        "p4": 20,
        "p5": 25,
        "p6": 26,
    }
    for addr, flat_idx in expected_top.items():
        res = rt_plan.resolve_at_to_preedit("set_run", addr, source_path=FX_DOC)
        assert res == {"atPara": flat_idx}, (addr, res)

    # Cell paragraphs (including nested table cell paragraph)
    expected_cell_paras = {
        "t0/r0/c0/p0": 2,
        "t0/r2/c1/t0/r1/c0/p0": 11,
        "t1/r0/c0/p0": 15,
        "t2/r1/c0/p0": 23,
    }
    for addr, flat_idx in expected_cell_paras.items():
        res = rt_plan.resolve_at_to_preedit("set_run", addr, source_path=FX_DOC)
        assert res == {"atPara": flat_idx}, (addr, res)

    # Cell paths translate to exact preedit (table, row, col) including nested & hp:switch tables
    assert rt_plan.resolve_at_to_preedit("fill_cell", "t0/r0/c1", source_path=FX_DOC) == {
        "table": 0, "row": 0, "col": 1,
    }
    assert rt_plan.resolve_at_to_preedit("fill_cell", "t0/r2/c1/t0/r0/c1", source_path=FX_DOC) == {
        "table": 1, "row": 0, "col": 1,
    }
    assert rt_plan.resolve_at_to_preedit("fill_cell", "t1/r0/c1", source_path=FX_DOC) == {
        "table": 2, "row": 0, "col": 1,
    }
    assert rt_plan.resolve_at_to_preedit("fill_cell", "t2/r0/c1", source_path=FX_DOC) == {
        "table": 4, "row": 0, "col": 1,
    }
    # Covered cell resolves to its top-left anchor
    assert rt_plan.resolve_at_to_preedit("replace_at_cell", "t0/r1/c2", source_path=FX_DOC) == {
        "table": 0, "row": 0, "col": 2,
    }


def test_rt_plan_build_plan_with_at_and_conflict_rejection():
    plan = rt_plan.build_plan(
        session_id="sess-1",
        backend="preedit",
        proposer="agent",
        bound_sha256="0" * 64,
        source_path=FX_DOC,
        ops=[
            {"kind": "fill_cell", "at": "t0/r0/c1", "text": "홍길동"},
            {"kind": "replace_at_cell", "at": "t0/r0/c0", "text": "이름"},
            {"kind": "set_run", "at": "p3", "run": 0, "text": "변경된 양식"},
        ],
    )
    ops = plan.payload["ops"]
    assert ops[0]["params"] == {"table": 0, "row": 0, "col": 1, "text": "홍길동"}
    assert ops[1]["params"] == {"table": 0, "row": 0, "col": 0, "text": "이름"}
    assert ops[2]["params"] == {"atPara": 19, "run": 0, "text": "변경된 양식"}

    # Without source_path, simple cell 'at' still translates and set_run keeps validated 'at'
    deferred = rt_plan.build_plan(
        session_id="sess-1",
        backend="preedit",
        proposer="agent",
        bound_sha256="0" * 64,
        ops=[
            {"kind": "fill_cell", "at": "t0/r1/c2", "text": "값"},
            {"kind": "set_run", "at": "p3", "run": 0, "text": "변경"},
        ],
    )
    assert deferred.payload["ops"][0]["params"] == {"table": 0, "row": 1, "col": 2, "text": "값"}
    assert deferred.payload["ops"][1]["params"] == {"at": "p3", "run": 0, "text": "변경"}

    # Reject mixing 'at' with legacy fields
    for bad_op in (
        {"kind": "fill_cell", "at": "t0/r0/c1", "row": 0, "col": 1, "text": "x"},
        {"kind": "fill_cell", "at": "t0/r0/c1", "table": 0, "text": "x"},
        {"kind": "replace_at_cell", "at": "t0/r0/c1", "row": 0, "text": "x"},
        {"kind": "set_run", "at": "p3", "atPara": 19, "run": 0, "text": "x"},
    ):
        with pytest.raises(RpcError) as exc_info:
            rt_plan.build_plan(
                session_id="sess-1", backend="preedit", proposer="agent",
                bound_sha256="0" * 64, ops=[bad_op],
            )
        assert exc_info.value.code == "invalid_params"

    # Reject malformed 'at' or wrong address kind
    for bad_op in (
        {"kind": "fill_cell", "at": "p0:5-2", "text": "x"},
        {"kind": "fill_cell", "at": "p0", "text": "x"},
        {"kind": "set_run", "at": "p0#L0:0-2", "run": 0, "text": "x"},
        {"kind": "set_run", "at": "t0/r0/c1", "run": 0, "text": "x"},
    ):
        with pytest.raises(RpcError) as exc_info:
            rt_plan.build_plan(
                session_id="sess-1", backend="preedit", proposer="agent",
                bound_sha256="0" * 64, ops=[bad_op],
            )
        assert exc_info.value.code == "bad_address"


def test_rt_plan_at_end_to_end_with_preedit(tmp_path):
    # Execute set_run targeted by canonical 'at: p3' (flat at_para=19) against preedit
    out1 = tmp_path / "step1.hwpx"
    argv1 = rt_apply._argv_for(
        "set_run", {"at": "p3", "run": 0, "text": "두 번째 수정"}, FX_DOC, out1,
    )
    assert argv1[0] == "set-runs"
    assert "--run" in argv1
    assert "19,0=두 번째 수정" in argv1

    preedit.set_runs(str(FX_DOC), str(out1), [(19, 0, "두 번째 수정")])
    doc = rt_doc._load(str(out1))
    assert rt_doc.resolve(doc, "p3")["para"].text == "두 번째 수정"
    # Legacy preedit ROW,COL#RUN parser remains intact
    assert preedit._parse_at_addr("2,1#0", "--at-cell") == (2, 1, 0)
