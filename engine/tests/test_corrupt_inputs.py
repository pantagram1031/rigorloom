"""Regression tests for corrupt inputs, equation recursion limits, and lazy fitz import.

Covers:
  - form_inspect.py: empty/truncated/corrupt ZIPs, missing Contents/header.xml,
    invalid UTF-8 members, non-numeric XML attributes, and CLI error handling.
  - preedit.py: _read_zip() and content_fingerprint() on corrupt/missing archives.
  - hwpeqn_parse.py & own_render.py: EquationDepthError on deeply nested braces,
    sqrt, left/right fences, and grids, plus placeholder fallback in own_render.
  - layout_qa.py: importing and calling pure helpers without PyMuPDF (fitz),
    and clear ImportError when analyze()/run_new_checks() are called without fitz.
"""

import importlib
import os
import subprocess
import sys
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

import pytest

HERE = os.path.dirname(__file__)
ROOT = os.path.dirname(HERE)
SCRIPTS_DIR = os.path.join(ROOT, "scripts")
if SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, SCRIPTS_DIR)

import form_inspect  # noqa: E402
import hwpeqn_parse  # noqa: E402
import preedit  # noqa: E402


def _make_zip(path: Path, members: dict[str, bytes | str]) -> Path:
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in members.items():
            z.writestr(name, data)
    return path


def _make_truncated_zip(path: Path) -> Path:
    valid = path.with_suffix(".valid.hwpx")
    _make_zip(valid, {"Contents/header.xml": "<hh:head/>", "Contents/section0.xml": "<hs:sec/>"})
    raw = valid.read_bytes()
    valid.unlink()
    path.write_bytes(raw[: max(1, len(raw) // 2)])
    return path


# ---------------------------------------------------------------------------
# form_inspect.py — malformed archives and XML
# ---------------------------------------------------------------------------


def test_form_inspect_empty_file_raises_form_inspect_error(tmp_path):
    empty = tmp_path / "empty.hwpx"
    empty.write_bytes(b"")
    with pytest.raises(form_inspect.FormInspectError) as exc_info:
        form_inspect.analyze(empty)
    assert isinstance(exc_info.value, ValueError)


def test_form_inspect_truncated_zip_raises_form_inspect_error(tmp_path):
    trunc = _make_truncated_zip(tmp_path / "truncated.hwpx")
    with pytest.raises(form_inspect.FormInspectError):
        form_inspect.analyze(trunc)


def test_form_inspect_non_zip_bytes_raises_form_inspect_error(tmp_path):
    bad = tmp_path / "garbage.hwpx"
    bad.write_bytes(b"this is definitely not a zip archive")
    with pytest.raises(form_inspect.FormInspectError):
        form_inspect.analyze(bad)


def test_form_inspect_missing_file_raises_form_inspect_error(tmp_path):
    missing = tmp_path / "does_not_exist.hwpx"
    with pytest.raises(form_inspect.FormInspectError):
        form_inspect.analyze(missing)


def test_form_inspect_missing_header_xml_raises_form_inspect_error(tmp_path):
    no_header = _make_zip(tmp_path / "no_header.hwpx", {"Contents/section0.xml": "<hs:sec/>"})
    with pytest.raises(form_inspect.FormInspectError, match="Contents/header.xml"):
        form_inspect.analyze(no_header)


def test_form_inspect_invalid_utf8_in_header_and_section_raises_form_inspect_error(tmp_path):
    bad_header = _make_zip(
        tmp_path / "bad_header_utf8.hwpx",
        {"Contents/header.xml": b"\xff\xfe<hh:head/>"},
    )
    with pytest.raises(form_inspect.FormInspectError, match="UTF-8"):
        form_inspect.analyze(bad_header)

    bad_section = _make_zip(
        tmp_path / "bad_section_utf8.hwpx",
        {
            "Contents/header.xml": "<hh:head/>",
            "Contents/section0.xml": b"\x80\x81<hs:sec/>",
        },
    )
    with pytest.raises(form_inspect.FormInspectError, match="UTF-8"):
        form_inspect.analyze(bad_section)


def test_form_inspect_non_numeric_xml_attributes_degrade_safely(tmp_path):
    header_xml = """<?xml version="1.0" encoding="UTF-8"?>
<hh:head xmlns:hh="http://www.hancom.co.kr/hwpml/2011/head">
  <hh:refList>
    <hh:charProperties itemCnt="2">
      <hh:charPr id="0" height="not-a-number" textColor="#000000"/>
      <hh:charPr id="abc" height="1000" textColor="#000000"/>
    </hh:charProperties>
    <hh:paraProperties itemCnt="1">
      <hh:paraPr id="0">
        <hh:lineSpacing type="PERCENT" value="nan"/>
      </hh:paraPr>
    </hh:paraProperties>
  </hh:refList>
</hh:head>"""
    section_xml = """<?xml version="1.0" encoding="UTF-8"?>
<hs:sec xmlns:hs="http://www.hancom.co.kr/hwpml/2011/section"
        xmlns:hp="http://www.hancom.co.kr/hwpml/2011/paragraph">
  <hp:p id="1" paraPrIDRef="0">
    <hp:run charPrIDRef="0">
      <hp:secPr>
        <hp:pagePr width="wide" height="tall">
          <hp:margin left="l" right="r" top="t" bottom="b" header="h" footer="f" gutter="g"/>
        </hp:pagePr>
      </hp:secPr>
      <hp:t>본문</hp:t>
    </hp:run>
  </hp:p>
  <hp:p id="2" paraPrIDRef="0">
    <hp:run charPrIDRef="abc">
      <hp:tbl rowCnt="two" colCnt="three" pageBreak="CELL" repeatHeader="0">
        <hp:tr>
          <hp:tc borderFillIDRef="1">
            <hp:cellAddr colAddr="0" rowAddr="0"/>
            <hp:cellSz width="badw" height="badh"/>
            <hp:cellMargin left="x" right="y" top="z" bottom="w"/>
            <hp:subList>
              <hp:p id="3" paraPrIDRef="0">
                <hp:run charPrIDRef="0"><hp:t>라벨</hp:t></hp:run>
              </hp:p>
            </hp:subList>
          </hp:tc>
        </hp:tr>
      </hp:tbl>
    </hp:run>
  </hp:p>
</hs:sec>"""
    hwpx = _make_zip(
        tmp_path / "non_numeric.hwpx",
        {"Contents/header.xml": header_xml, "Contents/section0.xml": section_xml},
    )

    profile, baseline = form_inspect.analyze(hwpx, want_baseline=True)
    assert profile["ok"] is True
    assert profile["page_metrics"]["width"] is None
    assert profile["page_metrics"]["height"] is None
    assert profile["page_metrics"]["margin"]["left"] is None
    assert len(profile["table_map"]) == 1
    tbl = profile["table_map"][0]
    assert tbl["rowCnt"] is None
    assert tbl["colCnt"] is None
    assert tbl["cells"][0]["width"] is None
    assert tbl["cells"][0]["height"] is None
    assert baseline["ok"] is True


def test_form_inspect_cli_exits_cleanly_on_corrupt_archive(tmp_path):
    bad = tmp_path / "corrupt.hwpx"
    bad.write_bytes(b"not a zip")
    proc = subprocess.run(
        [sys.executable, os.path.join(SCRIPTS_DIR, "form_inspect.py"), str(bad)],
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert proc.returncode != 0
    assert "Traceback" not in proc.stderr


# ---------------------------------------------------------------------------
# preedit.py — corrupt archives
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("kind", ["empty", "truncated", "garbage", "missing"])
def test_preedit_read_zip_and_fingerprint_raise_preedit_error(tmp_path, kind):
    target = tmp_path / f"{kind}.hwpx"
    if kind == "empty":
        target.write_bytes(b"")
    elif kind == "truncated":
        _make_truncated_zip(target)
    elif kind == "garbage":
        target.write_bytes(b"corrupt non-zip bytes")
    elif kind == "missing":
        pass

    with pytest.raises(preedit.PreeditError):
        preedit._read_zip(target)

    with pytest.raises(preedit.PreeditError):
        preedit.content_fingerprint(target)


# ---------------------------------------------------------------------------
# hwpeqn_parse.py & own_render.py — equation nesting depth cap
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "script",
    [
        "{" * 200 + "x" + "}" * 200,
        "sqrt " * 200 + "x",
        "left ( " * 100 + "x" + " right )" * 100,
        "matrix { " * 100 + "x" + " }" * 100,
    ],
)
def test_hwpeqn_parse_deep_nesting_raises_equation_depth_error(script):
    with pytest.raises(hwpeqn_parse.EquationDepthError) as exc_info:
        hwpeqn_parse.parse(script)
    assert isinstance(exc_info.value, ValueError)


def test_hwpeqn_parse_flat_sequence_exceeding_max_depth_succeeds():
    flat = " ".join("{x}" for _ in range(hwpeqn_parse.MAX_PARSE_DEPTH + 20))
    tree, info = hwpeqn_parse.parse(flat)
    assert isinstance(tree, hwpeqn_parse.Row)
    assert len(tree.items) == hwpeqn_parse.MAX_PARSE_DEPTH + 20
    assert info["unsupported"] == {}


def test_own_render_catches_equation_depth_error_and_falls_back_to_placeholder():
    import own_render

    deep_script = "{" * 200 + "x" + "}" * 200
    eq_el = ET.fromstring(
        f'<hp:equation xmlns:hp="http://www.hancom.co.kr/hwpml/2011/paragraph">'
        f"<hp:script>{deep_script}</hp:script>"
        f"</hp:equation>"
    )

    skipped = []

    class _DummyRenderer:
        _image = object()

        def _skip(self, tag, reason):
            skipped.append((tag, reason))

    result = own_render.OwnRenderer._render_equation(
        _DummyRenderer(), eq_el, (0, 0), 1000, 500
    )
    assert result is False
    assert len(skipped) == 1
    assert skipped[0][0] == "hp:equation"


# ---------------------------------------------------------------------------
# layout_qa.py — lazy fitz import
# ---------------------------------------------------------------------------


def test_layout_qa_imports_without_fitz_and_raises_clear_import_error(monkeypatch):
    monkeypatch.setitem(sys.modules, "fitz", None)
    monkeypatch.delitem(sys.modules, "layout_qa", raising=False)

    lq = importlib.import_module("layout_qa")

    # Pure helpers work without PyMuPDF.
    assert lq.CAPTION_RE.match("그림 1. 테스트") is not None
    remnants = lq.check_guide_file_remnants("여기에 예시 안내문이 남았습니다", ["예시 안내문"])
    assert len(remnants) == 1
    assert remnants[0]["kind"] == "guide_remnant"

    # PDF-opening entry points raise a clear ImportError.
    with pytest.raises(ImportError, match="pymupdf"):
        lq.analyze("nonexistent.pdf")

    with pytest.raises(ImportError, match="pymupdf"):
        lq.run_new_checks("nonexistent.pdf")
