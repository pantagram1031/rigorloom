"""Tests for opening password-protected .hwpx, .hwp, and .docx documents in Rigorloom."""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
SCRIPTS = REPO / "runtime" / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import rt_doc
import rt_drafts
import rt_paths
import rt_tools
import rt_toolset  # noqa: F401 - registers tools


def _require_engine():
    """Ensure hwp-engine modules (hnc_crypto, kit_api) are available."""
    d, _why = rt_doc._engine_dir()
    if d is not None and str(d) not in sys.path:
        sys.path.insert(0, str(d))
    hnc_crypto = pytest.importorskip("hnc_crypto")
    kit_api = pytest.importorskip("kit_api")
    return hnc_crypto, kit_api


def _make_hwpx(tmp_path: Path, kit_api, title="비밀 보고서") -> bytes:
    p = tmp_path / "plain.hwpx"
    r = kit_api.build(f"# {title}\n\n기밀 본문입니다.\n", str(p))
    assert r["ok"], r
    return p.read_bytes()


def _make_hwp(tmp_path: Path, kit_api, title="비밀 HWP 보고서") -> bytes:
    hwpx_p = tmp_path / "src_hwp.hwpx"
    hwpx_p.write_bytes(_make_hwpx(tmp_path, kit_api, title=title))
    hwp_p = tmp_path / "plain.hwp"
    r = kit_api.save(str(hwpx_p), str(hwp_p))
    assert r["ok"], r
    return hwp_p.read_bytes()


def _make_docx(tmp_path: Path, title="Secret Word Report") -> bytes:
    docx = pytest.importorskip("docx")
    d = docx.Document()
    d.add_heading(title, level=1)
    d.add_paragraph("Confidential body text.")
    p = tmp_path / "plain.docx"
    d.save(str(p))
    return p.read_bytes()


def _make_ctx(tmp_path: Path) -> rt_tools.Context:
    state = tmp_path / "state"
    state.mkdir(exist_ok=True)
    roots = rt_paths.Roots([tmp_path])
    drafts = rt_drafts.DraftStore(state)
    return rt_tools.Context(
        _doc=rt_doc,
        _drafts=drafts,
        roots=roots,
        source="disk",
        client="test",
    )


def test_rt_doc_open_and_outline_encrypted_hwpx(tmp_path):
    hnc_crypto, kit_api = _require_engine()
    pw = "rt-hwpx-secret-암호"
    p = tmp_path / "secret.hwpx"
    p.write_bytes(hnc_crypto.encrypt_hwpx(_make_hwpx(tmp_path, kit_api, "비밀 제목"), pw))

    rt_doc._DOCS.clear()
    r_no = rt_doc.open(str(p))
    assert not r_no["ok"] and r_no["error"]["code"] == "password_required", r_no
    assert len(rt_doc._DOCS) == 0

    wrong = "wrong-pw-NEVER-LEAK"
    r_bad = rt_doc.open(str(p), password=wrong)
    assert not r_bad["ok"] and r_bad["error"]["code"] == "wrong_password", r_bad
    assert wrong not in r_bad["error"]["message"]
    assert len(rt_doc._DOCS) == 0

    r_ok = rt_doc.open(str(p), password=pw)
    assert r_ok["ok"] and r_ok["format"] == "hwpx", r_ok
    r_out = rt_doc.outline(str(p), password=pw)
    assert r_out["ok"] and any("비밀 제목" in h["text"] for h in r_out["headings"]), r_out

    # Plaintext password must never appear in cache keys
    for k in rt_doc._DOCS:
        assert pw not in repr(k)

    # Wrong password after right password must not hit cache
    r_bad2 = rt_doc.open(str(p), password="other-wrong-pw")
    assert not r_bad2["ok"] and r_bad2["error"]["code"] == "wrong_password", r_bad2


def test_rt_doc_open_and_outline_encrypted_hwp(tmp_path):
    hnc_crypto, kit_api = _require_engine()
    pw = "rt-hwp-secret-2026"
    p = tmp_path / "secret.hwp"
    p.write_bytes(hnc_crypto.encrypt_hwp(_make_hwp(tmp_path, kit_api, "비밀 HWP 제목"), pw))

    rt_doc._DOCS.clear()
    r_no = rt_doc.open(str(p))
    assert not r_no["ok"] and r_no["error"]["code"] == "password_required", r_no

    r_bad = rt_doc.open(str(p), password="nope")
    assert not r_bad["ok"] and r_bad["error"]["code"] == "wrong_password", r_bad

    r_ok = rt_doc.open(str(p), password=pw)
    assert r_ok["ok"] and r_ok["format"] == "hwp", r_ok
    r_out = rt_doc.outline(str(p), password=pw)
    assert r_out["ok"] and any("비밀 HWP 제목" in h["text"] for h in r_out["headings"]), r_out


def test_rt_doc_open_and_outline_encrypted_docx(tmp_path):
    hnc_crypto, _kit_api = _require_engine()
    plain = _make_docx(tmp_path, "Confidential DOCX Heading")
    pw = "rt-docx-secret-!"

    for name, enc_fn in (("agile.docx", hnc_crypto.encrypt_docx_agile),
                         ("standard.docx", hnc_crypto.encrypt_docx_standard)):
        p = tmp_path / name
        p.write_bytes(enc_fn(plain, pw))

        rt_doc._DOCS.clear()
        r_no = rt_doc.open(str(p))
        assert not r_no["ok"] and r_no["error"]["code"] == "password_required", r_no

        r_bad = rt_doc.open(str(p), password="wrong")
        assert not r_bad["ok"] and r_bad["error"]["code"] == "wrong_password", r_bad

        r_ok = rt_doc.open(str(p), password=pw)
        assert r_ok["ok"] and r_ok["format"] == "docx", r_ok
        r_out = rt_doc.outline(str(p), password=pw)
        assert r_out["ok"] and r_out["paragraphs"] >= 1, r_out


def test_rt_doc_protected_docs_never_write_unencrypted_scratch(tmp_path):
    hnc_crypto, kit_api = _require_engine()
    pw = "no-disk-leak-pw"
    p = tmp_path / "nodisk.hwpx"
    p.write_bytes(hnc_crypto.encrypt_hwpx(_make_hwpx(tmp_path, kit_api, "디스크 금지"), pw))

    scratch = rt_doc._scratch()
    before = {str(x) for x in scratch.rglob("*") if x.is_file()}
    r = rt_doc.open(str(p), password=pw)
    assert r["ok"], r
    after = {str(x) for x in scratch.rglob("*") if x.is_file()}
    assert after == before, f"Unexpected scratch files created: {after - before}"


def test_toolset_open_with_password_and_error_codes(tmp_path):
    hnc_crypto, kit_api = _require_engine()
    pw = "toolset-pw-123"
    p = tmp_path / "locked.hwpx"
    p.write_bytes(hnc_crypto.encrypt_hwpx(_make_hwpx(tmp_path, kit_api, "툴셋 제목"), pw))

    ctx = _make_ctx(tmp_path)
    tool = rt_tools.get("open")

    # Schema allows optional password (1..255 chars)
    assert "password" in tool.input_schema["properties"]
    assert tool.input_schema["properties"]["password"]["maxLength"] == 255
    assert "password" not in tool.input_schema["required"]

    # Missing password -> ToolError("password_required") with exit code 3
    with pytest.raises(rt_tools.ToolError) as ei:
        tool.run(ctx, {"path": str(p)})
    assert ei.value.code == "password_required"
    assert rt_tools.ERROR_EXIT[ei.value.code] == 3

    # Wrong password -> ToolError("wrong_password") with exit code 3
    with pytest.raises(rt_tools.ToolError) as ei:
        tool.run(ctx, {"path": str(p), "password": "wrong-pw"})
    assert ei.value.code == "wrong_password"
    assert rt_tools.ERROR_EXIT[ei.value.code] == 3

    # Right password -> succeeds
    res = tool.run(ctx, {"path": str(p), "password": pw})
    assert res["format"] == "hwpx"
    assert any("툴셋 제목" in h["text"] for h in res["headings"])
