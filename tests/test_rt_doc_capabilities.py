# -*- coding: utf-8 -*-
"""Tests for rt_doc handshake capabilities, option/edit preflighting, and engine_status()."""
from __future__ import annotations

import json
import shutil
import sys
import textwrap
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "runtime" / "scripts"))

import rt_doc as D  # noqa: E402

GUARD = REPO / "examples" / "guard" / "before.hwpx"


def _write_stub_engine(root: Path, script: str) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "kit_api.py").write_text(textwrap.dedent(script), encoding="utf-8")
    return root


def _copy_fixture(tmp_path: Path, name: str = "doc.hwpx") -> Path:
    dst = tmp_path / name
    shutil.copyfile(GUARD, dst)
    return dst


def test_handshake_caches_capabilities_once_and_engine_status_reports_it(tmp_path, monkeypatch):
    log = tmp_path / "calls.log"
    eng_dir = _write_stub_engine(tmp_path / "modern_kit", f'''
        import json, sys
        for line in sys.stdin:
            req = json.loads(line)
            fn = req.get("fn")
            with open({str(log)!r}, "a", encoding="utf-8") as fh:
                fh.write(fn + "\\n")
            if fn == "ping":
                out = {{"api": 1, "ok": True, "backend": "rust", "fn": "ping",
                        "backend_default": "rust", "rust_available": True, "capabilities_supported": True}}
            elif fn == "capabilities":
                out = {{"api": 1, "ok": True, "backend": "python", "fn": "capabilities",
                        "backends": {{"configured": "auto", "default": "rust", "rust_available": True,
                                      "rust_kind": "module", "rust_functions": ["pages"], "hybrid_functions": ["edit"]}},
                        "functions": {{"edit": {{"params": ["path", "script", "out", "layout", "page_hash", "draft"],
                                                 "positional": ["path", "script", "out"]}},
                                      "png": {{"params": ["hwpx", "out_dir", "pages", "scale", "notes"],
                                                "positional": ["hwpx", "out_dir"]}}}},
                        "edit_ops": {{"goto": {{"params": ["k"], "positional": ["k"], "var_keyword": False}}}}}}
            else:
                out = {{"api": 1, "ok": True, "backend": "rust", "fn": fn}}
            out["id"] = req.get("id")
            sys.stdout.write(json.dumps(out) + "\\n")
            sys.stdout.flush()
    ''')
    monkeypatch.setenv(D.ENGINE_ENV, str(eng_dir))
    D.close()
    try:
        st = D.engine_status()
        assert st["available"] is True
        assert st["dir"] == str(eng_dir)
        assert st["backend"] == "rust"
        assert st["rust_available"] is True
        assert st["capabilities_supported"] is True
        assert st["capabilities"]["functions"] == ["edit", "png"]
        assert st["capabilities"]["edit_ops_count"] == 1
        # Calling engine_status() again reuses cached handshake data without another capabilities call
        st2 = D.engine_status()
        assert st2 == st
        logged = log.read_text(encoding="utf-8").splitlines()
        assert logged == ["ping", "capabilities"]
    finally:
        D.close()


def test_handshake_and_engine_status_degrade_gracefully_on_older_engine(tmp_path, monkeypatch):
    log = tmp_path / "calls.log"
    eng_dir = _write_stub_engine(tmp_path / "old_kit", f'''
        import json, sys
        for line in sys.stdin:
            req = json.loads(line)
            fn = req.get("fn")
            with open({str(log)!r}, "a", encoding="utf-8") as fh:
                fh.write(fn + "\\n")
            if fn == "ping":
                out = {{"api": 1, "ok": True, "backend": "python", "fn": "ping"}}
            else:
                out = {{"api": 1, "ok": False, "backend": "python", "fn": fn,
                        "error": {{"code": "unsupported", "message": "no such function: " + str(fn)}}}}
            out["id"] = req.get("id")
            sys.stdout.write(json.dumps(out) + "\\n")
            sys.stdout.flush()
    ''')
    monkeypatch.setenv(D.ENGINE_ENV, str(eng_dir))
    D.close()
    try:
        st = D.engine_status()
        assert st["available"] is True
        assert st["backend"] == "python"
        assert st["rust_available"] is None
        assert st["capabilities_supported"] is False
        assert st["capabilities"] is None
        # Older engine ping has no capabilities_supported -> capabilities is never even called
        assert log.read_text(encoding="utf-8").splitlines() == ["ping"]
    finally:
        D.close()


def test_call_opt_uses_manifest_without_bad_input_retries(monkeypatch):
    monkeypatch.setattr(D, "_NO_OPT", set())
    calls = []

    class FakeEng:
        def capabilities(self, *, start=True):
            return {
                "functions": {
                    "edit": {"params": ["path", "script", "out", "layout", "page_hash"]},  # no draft
                    "png": {"params": ["hwpx", "out_dir", "pages", "scale", "notes"]},     # has notes
                }
            }

        def call(self, fn, *args, **kwargs):
            calls.append((fn, dict(kwargs)))
            return {"ok": True, "fn": fn}

    eng = FakeEng()
    r1 = D._call_opt(eng, "edit", ("a.hwpx", []), {"out": "b.hwpx"}, {"draft": True})
    assert r1["ok"] is True
    assert calls == [("edit", {"out": "b.hwpx"})]
    assert not D._NO_OPT  # omitted proactively via manifest, no bad_input retry needed

    calls.clear()
    r2 = D._call_opt(eng, "png", ("a.hwpx", "/tmp"), {"pages": [1]}, {"notes": "layout"})
    assert r2["ok"] is True
    assert calls == [("png", {"pages": [1], "notes": "layout"})]
    assert not D._NO_OPT


def test_preflight_refuses_unsupported_edit_op_and_keyword_before_calling_edit(tmp_path, monkeypatch):
    edit_calls = []

    class ManifestEngine:
        def __init__(self, edit_ops):
            self._caps = {
                "functions": {"edit": {"params": ["path", "script", "out", "layout", "page_hash", "draft"]},
                              "pages": {"params": ["hwpx", "page_hash"]}},
                "edit_ops": edit_ops,
            }

        def capabilities(self, *, start=True):
            return self._caps

        def call(self, fn, *args, **kwargs):
            edit_calls.append(fn)
            return {"ok": True}

    src = _copy_fixture(tmp_path)
    out = tmp_path / "out.hwpx"

    # Case 1: edit op missing from manifest (merge_cells)
    monkeypatch.setattr(D, "_engine", lambda: ManifestEngine({
        "goto": {"params": ["k"], "var_keyword": False},
        "goto_cell": {"params": ["table", "row", "col", "pos"], "var_keyword": False},
        "cell_block": {"params": ["row", "col"], "var_keyword": False},
    }))
    r1 = D.edit(src, [{"op": "table.merge", "at": "t5/r4/c0", "to": "t5/r4/c1"}], base=D.rev_of(src), out=out)
    assert r1["ok"] is False
    e1 = r1["error"]
    assert e1["code"] == "capability_unavailable"
    assert e1["reason"] == "engine_function_missing"
    assert e1["fn"] == "merge_cells"
    assert e1["written"] is False
    assert "edit" not in edit_calls
    assert not out.exists()

    # Case 2: edit op keyword missing from manifest (insert_header without replace)
    edit_calls.clear()
    monkeypatch.setattr(D, "_engine", lambda: ManifestEngine({
        "goto": {"params": ["k", "pos", "si"], "var_keyword": False},
        "insert_header": {"params": ["text", "kind", "apply"], "var_keyword": False},
    }))
    r2 = D.edit(src, [{"op": "header", "at": "p0", "text": "머리말"}], base=D.rev_of(src), out=out)
    assert r2["ok"] is False
    e2 = r2["error"]
    assert e2["code"] == "capability_unavailable"
    assert e2["reason"] == "engine_function_missing"
    assert e2["fn"] == "insert_header"
    assert e2["keyword"] == "replace"
    assert "2077774" in e2["needs"]
    assert e2["written"] is False
    assert "edit" not in edit_calls
    assert not out.exists()


def test_engine_png_skips_call_when_manifest_omits_png(tmp_path):
    called = []

    class NoPngEng:
        def capabilities(self, *, start=True):
            return {"functions": {"pdf": {"params": ["hwpx", "out"]}}}

        def call(self, fn, *args, **kwargs):
            called.append(fn)
            return {"ok": True}

    res = D._engine_png(NoPngEng(), "a.hwpx", [1], [1], 2.0, {1: tmp_path / "p1.png"}, tmp_path)
    assert res is None
    assert called == []
