# -*- coding: utf-8 -*-
"""Round-trip, lexical XML model, and CLI tests for engine/scripts/hwpx_write.py."""
from __future__ import annotations

import json
import subprocess
import sys
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
ENGINE_SCRIPTS = REPO_ROOT / "engine" / "scripts"
if str(ENGINE_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(ENGINE_SCRIPTS))

import hwpx_write  # noqa: E402

CORPUS_ROOT = REPO_ROOT / "tests" / "corpus"
CORPUS_FILES = sorted(CORPUS_ROOT.rglob("*.hwpx"))

#: Known first-pass byte differences across the 14 committed corpus archives:
#: - 3 parts with literal CR-to-LF normalization mandated by XML 1.0 §2.11
#: - 2 render-check headers whose ``&#x2022;`` character reference decodes to ``•``
KNOWN_CR_DIFF_PARTS = {
    ("tests/corpus/forms/converted/jeongbo-gonggae-cheongguseo.hwpx", "Contents/section0.xml"),
    ("tests/corpus/forms/converted/jumin-deungchobon-sinchengseo.hwpx", "Contents/section0.xml"),
    ("tests/corpus/forms/converted/nrf-gyeolgwa-bogoseo-yangsik.hwpx", "Contents/content.hpf"),
}
KNOWN_BULLET_ENTITY_DIFF_PARTS = {
    ("tests/corpus/render-check/render-check-01.hwpx", "Contents/header.xml"),
    ("tests/corpus/render-check/table-break-probe.hwpx", "Contents/header.xml"),
}
KNOWN_FIRST_PASS_DIFF_PARTS = KNOWN_CR_DIFF_PARTS | KNOWN_BULLET_ENTITY_DIFF_PARTS


def _rel(path: Path) -> str:
    return path.relative_to(REPO_ROOT).as_posix()


@pytest.fixture(scope="module")
def corpus_roundtrips(tmp_path_factory):
    """Run read -> roundtrip_report -> materialize -> write -> re-read once per corpus file."""
    out_dir = tmp_path_factory.mktemp("corpus_rt")
    results = {}
    for index, corpus_path in enumerate(CORPUS_FILES):
        rel = _rel(corpus_path)
        pkg = hwpx_write.HwpxPackage.read(corpus_path)
        original_names = pkg.names()
        report = pkg.roundtrip_report()

        out_path = out_dir / f"rt-{index:02d}-{corpus_path.name}"
        pkg.materialize().write(out_path)
        reread = hwpx_write.HwpxPackage.read(out_path)
        reread_report = reread.roundtrip_report()
        results[rel] = {
            "pkg": pkg,
            "original_names": original_names,
            "report": report,
            "reread": reread,
            "reread_report": reread_report,
        }
    return results


# --------------------------------------------------------------------------
# Corpus round-trip matrix (14 archives, 114 XML parts)
# --------------------------------------------------------------------------

def test_corpus_inventory_and_aggregate_metrics(corpus_roundtrips):
    assert len(CORPUS_FILES) == 14

    total_xml = 0
    total_byte_identical = 0
    total_canonical_equal = 0
    total_idempotent = 0
    total_reread_byte_identical = 0
    observed_diffs = {}

    for rel, entry in corpus_roundtrips.items():
        report = entry["report"]
        reread_report = entry["reread_report"]
        total_xml += report["xml_parts"]
        total_byte_identical += report["byte_identical"]
        total_canonical_equal += report["canonical_equal"]
        total_idempotent += report["idempotent"]
        total_reread_byte_identical += reread_report["byte_identical"]

        for row in report["parts"]:
            if row["xml"] and not row["byte_identical"]:
                observed_diffs[(rel, row["name"])] = row

    assert total_xml == 114
    assert total_canonical_equal == 114
    assert total_idempotent == 114
    assert total_reread_byte_identical == 114
    assert total_byte_identical == 109
    assert set(observed_diffs) == KNOWN_FIRST_PASS_DIFF_PARTS

    for key in KNOWN_CR_DIFF_PARTS:
        row = observed_diffs[key]
        assert row["source_had_cr"] is True
        assert "\r" in row["diff"]["original"]

    for key in KNOWN_BULLET_ENTITY_DIFF_PARTS:
        row = observed_diffs[key]
        assert row["source_had_cr"] is False
        assert "&#x2022;" in row["diff"]["original"]
        assert "\u2022" in row["diff"]["emitted"]


@pytest.mark.parametrize("corpus_path", CORPUS_FILES, ids=_rel)
def test_corpus_roundtrip_and_reread_byte_identity(corpus_path, corpus_roundtrips):
    rel = _rel(corpus_path)
    entry = corpus_roundtrips[rel]
    pkg = entry["pkg"]
    original_names = entry["original_names"]
    report = entry["report"]
    reread = entry["reread"]
    reread_report = entry["reread_report"]

    assert report["xml_parts"] > 0
    assert report["canonical_equal"] == report["xml_parts"]
    assert report["idempotent"] == report["xml_parts"]

    for row in report["parts"]:
        if not row["xml"]:
            continue
        key = (rel, row["name"])
        if key in KNOWN_FIRST_PASS_DIFF_PARTS:
            assert row["byte_identical"] is False
            assert row["canonical_equal"] is True
            assert row["idempotent"] is True
        else:
            assert row["byte_identical"] is True, f"unexpected diff in {key}: {row.get('diff')}"

    assert reread.names() == original_names
    assert reread.parts[0].name == hwpx_write.MIMETYPE_MEMBER
    assert reread.parts[0].compress_type == zipfile.ZIP_STORED
    assert reread.parts[0].data == hwpx_write.MIMETYPE

    assert reread_report["xml_parts"] == report["xml_parts"]
    assert reread_report["byte_identical"] == reread_report["xml_parts"]
    assert reread_report["canonical_equal"] == reread_report["xml_parts"]
    assert reread_report["idempotent"] == reread_report["xml_parts"]

    # Every XML member's bytes on disk match the materialized emission exactly.
    for part in reread.xml_parts():
        assert part.data == pkg.part(part.name).bytes()


# --------------------------------------------------------------------------
# blank_package()
# --------------------------------------------------------------------------

def test_blank_package_roundtrip_and_layout(tmp_path):
    pkg = hwpx_write.blank_package()
    assert pkg.names() == hwpx_write.BLANK_MEMBER_ORDER
    assert pkg.parts[0].name == hwpx_write.MIMETYPE_MEMBER
    assert pkg.parts[0].compress_type == zipfile.ZIP_STORED
    assert pkg.parts[0].data == hwpx_write.MIMETYPE
    assert pkg.section_names() == ["Contents/section0.xml"]
    assert pkg.has("Contents/header.xml")

    report = pkg.roundtrip_report()
    assert report["xml_parts"] == 8
    assert report["byte_identical"] == 8
    assert report["canonical_equal"] == 8
    assert report["idempotent"] == 8

    out_path = tmp_path / "blank.hwpx"
    pkg.materialize().write(out_path)
    reread = hwpx_write.HwpxPackage.read(out_path)
    assert reread.names() == hwpx_write.BLANK_MEMBER_ORDER
    assert reread.roundtrip_report()["byte_identical"] == 8

    # Every XML member parses cleanly with ElementTree as well.
    for part in reread.xml_parts():
        ET.fromstring(part.data)


# --------------------------------------------------------------------------
# XML helpers
# --------------------------------------------------------------------------

def test_parse_xml_part_preserves_lexical_detail():
    raw = (
        b'<?xml version="1.0" encoding="UTF-8" standalone="yes" ?>'
        b'<hs:sec xmlns:unused="urn:unused" xmlns:hs="urn:sec" b="2" a="1">'
        b'<emptySelf/>'
        b'<emptyExplicit></emptyExplicit>'
        b'<txt attr="x&quot;&amp;&lt;&gt;&#9;&#10;">a &amp; b &lt; c &gt; d</txt>tail'
        b'</hs:sec>\n'
    )
    part = hwpx_write.parse_xml_part(raw)
    assert part.prolog == hwpx_write.XML_DECLARATION
    assert part.epilog == b"\n"
    assert part.source_had_cr is False
    assert part.root.qname == "hs:sec"
    assert part.root.prefix == "hs"
    assert part.root.local == "sec"
    assert part.root.attr_names() == ["xmlns:unused", "xmlns:hs", "b", "a"]
    assert part.root.children[0].explicit_end is False
    assert part.root.children[1].explicit_end is True
    assert part.root.children[2].text == "a & b < c > d"
    assert part.root.children[2].tail == "tail"
    assert part.tobytes() == raw


def test_parse_xml_part_cr_flag_and_errors():
    with_cr = b'<?xml version="1.0" encoding="UTF-8" ?><r>a\r\nb</r>'
    part = hwpx_write.parse_xml_part(with_cr)
    assert part.source_had_cr is True
    assert part.root.text == "a\nb"

    with pytest.raises(hwpx_write.HwpxWriteError):
        hwpx_write.parse_xml_part("<r/>")  # str instead of bytes

    with pytest.raises(hwpx_write.HwpxWriteError):
        hwpx_write.parse_xml_part(b"<unclosed>")


def test_root_ns_declarations_order_and_errors():
    raw = (
        b'<?xml version="1.0" encoding="UTF-8" standalone="yes" ?>'
        b'<r xmlns="urn:default" xmlns:b="urn:b" id="1" xmlns:a="urn:a">'
        b'<c xmlns:inner="urn:inner"/>'
        b'</r>'
    )
    assert hwpx_write.root_ns_declarations(raw) == [
        ("xmlns", "urn:default"),
        ("xmlns:b", "urn:b"),
        ("xmlns:a", "urn:a"),
    ]

    with pytest.raises(hwpx_write.HwpxWriteError):
        hwpx_write.root_ns_declarations(b"<broken")


def test_namespace_scope_and_iter_with_scope():
    raw = (
        b'<a:root xmlns="urn:def0" xmlns:a="urn:a0" xmlns:b="urn:b0">'
        b'<child xmlns="urn:def1" xmlns:b="urn:b1">'
        b'<a:leaf xmlns:c="urn:c"/>'
        b'</child>'
        b'<sibling/>'
        b'</a:root>'
    )
    part = hwpx_write.parse_xml_part(raw)
    root = part.root
    child = root.children[0]
    leaf = child.children[0]
    sibling = root.children[1]

    assert hwpx_write.namespace_scope(part) == {
        "": "urn:def0", "a": "urn:a0", "b": "urn:b0",
    }
    assert hwpx_write.namespace_scope(part, child) == {
        "": "urn:def1", "a": "urn:a0", "b": "urn:b1",
    }
    assert hwpx_write.namespace_scope(part, leaf) == {
        "": "urn:def1", "a": "urn:a0", "b": "urn:b1", "c": "urn:c",
    }
    assert hwpx_write.namespace_scope(part, sibling) == {
        "": "urn:def0", "a": "urn:a0", "b": "urn:b0",
    }
    assert hwpx_write.qualified_name(part, leaf) == "{urn:a0}leaf"

    walked = list(hwpx_write.iter_with_scope(part))
    assert [node for node, _scope in walked] == [root, child, leaf, sibling]
    for node, scope in walked:
        assert scope == hwpx_write.namespace_scope(part, node)


def test_model_equal_variants():
    base = b'<?xml version="1.0" encoding="UTF-8" ?><r a="1"><c/>tail</r>'
    p1 = hwpx_write.parse_xml_part(base)
    p2 = hwpx_write.parse_xml_part(base)
    assert hwpx_write.model_equal(p1, p2)
    assert hwpx_write.model_equal(p1.root, p2.root)

    # XmlPart vs XmlNode mismatch
    assert not hwpx_write.model_equal(p1, p2.root)

    # Prolog difference
    p_prolog = hwpx_write.parse_xml_part(b'<r a="1"><c/>tail</r>')
    assert not hwpx_write.model_equal(p1, p_prolog)

    # Attribute order difference
    p_attr = hwpx_write.parse_xml_part(b'<r b="2" a="1"/>')
    p_attr_swapped = hwpx_write.parse_xml_part(b'<r a="1" b="2"/>')
    assert not hwpx_write.model_equal(p_attr, p_attr_swapped)

    # explicit_end difference
    p_self = hwpx_write.parse_xml_part(b'<r><c/></r>')
    p_explicit = hwpx_write.parse_xml_part(b'<r><c></c></r>')
    assert not hwpx_write.model_equal(p_self, p_explicit)

    # Text / tail / qname / child count differences
    assert not hwpx_write.model_equal(
        hwpx_write.parse_xml_part(b'<r>x</r>'),
        hwpx_write.parse_xml_part(b'<r>y</r>'),
    )
    assert not hwpx_write.model_equal(
        hwpx_write.parse_xml_part(b'<r><a/>x</r>'),
        hwpx_write.parse_xml_part(b'<r><a/>y</r>'),
    )
    assert not hwpx_write.model_equal(
        hwpx_write.parse_xml_part(b'<r/>'),
        hwpx_write.parse_xml_part(b'<s/>'),
    )
    assert not hwpx_write.model_equal(
        hwpx_write.parse_xml_part(b'<r><a/></r>'),
        hwpx_write.parse_xml_part(b'<r><a/><b/></r>'),
    )


# --------------------------------------------------------------------------
# canonical_from_elementtree()
# --------------------------------------------------------------------------

def test_canonical_from_elementtree_on_corpus_section():
    sample = CORPUS_ROOT / "forms" / "converted" / "admrul-gajokdolbom-hyuga-sinchengseo.hwpx"
    pkg = hwpx_write.HwpxPackage.read(sample)
    sec_bytes = pkg.part("Contents/section0.xml").data
    ns_decls = hwpx_write.root_ns_declarations(sec_bytes)
    assert len(ns_decls) == 15

    et_map_before = dict(ET._namespace_map)
    et_root = ET.fromstring(sec_bytes)
    emitted = hwpx_write.canonical_from_elementtree(et_root, ns_declarations=ns_decls)
    assert dict(ET._namespace_map) == et_map_before

    assert emitted.startswith(hwpx_write.XML_DECLARATION + b"<hs:sec ")
    assert b"<ns0:" not in emitted
    assert b"</ns0:" not in emitted
    assert b" />" not in emitted
    assert hwpx_write.root_ns_declarations(emitted) == ns_decls

    reparsed = ET.fromstring(emitted)
    assert reparsed.tag == et_root.tag
    assert len(list(reparsed.iter())) == len(list(et_root.iter()))


def test_canonical_from_elementtree_preserves_added_ns_and_prefixed_attrs():
    et_map_before = dict(ET._namespace_map)
    ns_decls = [
        ("xmlns:hs", "http://www.hancom.co.kr/hwpml/2011/section"),
        ("xmlns:hp", "http://www.hancom.co.kr/hwpml/2011/paragraph"),
        ("xmlns:xlink", "http://www.w3.org/1999/xlink"),
        ("xmlns:ns0", "urn:existing-ns0"),
    ]
    root = ET.Element("{http://www.hancom.co.kr/hwpml/2011/section}sec")
    child = ET.SubElement(
        root,
        "{http://www.hancom.co.kr/hwpml/2011/paragraph}p",
        {"{http://www.w3.org/1999/xlink}href": "https://example.invalid"},
    )
    ET.SubElement(child, "{urn:brand-new}extra")

    emitted = hwpx_write.canonical_from_elementtree(root, ns_declarations=ns_decls)
    assert dict(ET._namespace_map) == et_map_before

    assert emitted.startswith(hwpx_write.XML_DECLARATION + b"<hs:sec ")
    assert b"xlink:href=\"https://example.invalid\"" in emitted
    assert b" />" not in emitted

    reparsed = ET.fromstring(emitted)
    assert reparsed.tag == "{http://www.hancom.co.kr/hwpml/2011/section}sec"
    p_elem = reparsed[0]
    assert p_elem.tag == "{http://www.hancom.co.kr/hwpml/2011/paragraph}p"
    assert p_elem.attrib["{http://www.w3.org/1999/xlink}href"] == "https://example.invalid"
    assert p_elem[0].tag == "{urn:brand-new}extra"


# --------------------------------------------------------------------------
# Malformed inputs & error handling
# --------------------------------------------------------------------------

def test_read_malformed_and_truncated_zips_raise_hwpx_write_error(tmp_path):
    not_a_zip = tmp_path / "garbage.hwpx"
    not_a_zip.write_bytes(b"this is definitely not a zip archive")
    with pytest.raises(hwpx_write.HwpxWriteError):
        hwpx_write.HwpxPackage.read(not_a_zip)

    valid_path = tmp_path / "valid.hwpx"
    hwpx_write.blank_package().write(valid_path)
    valid_bytes = valid_path.read_bytes()

    truncated = tmp_path / "truncated.hwpx"
    truncated.write_bytes(valid_bytes[: len(valid_bytes) // 2])
    with pytest.raises(hwpx_write.HwpxWriteError):
        hwpx_write.HwpxPackage.read(truncated)


def test_read_invalid_ocf_packages_raise_hwpx_write_error(tmp_path):
    # Empty ZIP
    empty_zip = tmp_path / "empty.hwpx"
    with zipfile.ZipFile(empty_zip, "w"):
        pass
    with pytest.raises(hwpx_write.HwpxWriteError, match="no members"):
        hwpx_write.HwpxPackage.read(empty_zip)

    # Directory member
    dir_zip = tmp_path / "dir.hwpx"
    with zipfile.ZipFile(dir_zip, "w") as zout:
        zout.writestr("mimetype", hwpx_write.MIMETYPE, compress_type=zipfile.ZIP_STORED)
        zout.writestr("Contents/", b"")
    with pytest.raises(hwpx_write.HwpxWriteError, match="directory members"):
        hwpx_write.HwpxPackage.read(dir_zip)

    # Compressed mimetype
    comp_mime = tmp_path / "comp_mime.hwpx"
    with zipfile.ZipFile(comp_mime, "w") as zout:
        zout.writestr("mimetype", hwpx_write.MIMETYPE, compress_type=zipfile.ZIP_DEFLATED)
        zout.writestr("Contents/header.xml", b"<hh:head/>")
        zout.writestr("Contents/section0.xml", b"<hs:sec/>")
    with pytest.raises(hwpx_write.HwpxWriteError, match="uncompressed"):
        hwpx_write.HwpxPackage.read(comp_mime)

    # Missing header.xml
    no_header = tmp_path / "no_header.hwpx"
    with zipfile.ZipFile(no_header, "w") as zout:
        zout.writestr("mimetype", hwpx_write.MIMETYPE, compress_type=zipfile.ZIP_STORED)
        zout.writestr("Contents/section0.xml", b"<hs:sec/>")
    with pytest.raises(hwpx_write.HwpxWriteError, match="header.xml"):
        hwpx_write.HwpxPackage.read(no_header)

    # Missing section*.xml
    no_section = tmp_path / "no_section.hwpx"
    with zipfile.ZipFile(no_section, "w") as zout:
        zout.writestr("mimetype", hwpx_write.MIMETYPE, compress_type=zipfile.ZIP_STORED)
        zout.writestr("Contents/header.xml", b"<hh:head/>")
    with pytest.raises(hwpx_write.HwpxWriteError, match="section"):
        hwpx_write.HwpxPackage.read(no_section)


def test_part_lookup_and_non_xml_tree_raise_hwpx_write_error():
    pkg = hwpx_write.blank_package()
    with pytest.raises(hwpx_write.HwpxWriteError, match="missing.xml"):
        pkg.part("Contents/missing.xml")

    with pytest.raises(hwpx_write.HwpxWriteError, match="not an XML member"):
        pkg.part("mimetype").tree()


# --------------------------------------------------------------------------
# CLI subcommands (roundtrip, verify, blank)
# --------------------------------------------------------------------------

@pytest.mark.parametrize("corpus_path", CORPUS_FILES, ids=_rel)
def test_cli_verify_all_corpus_files(corpus_path, capsys):
    rc = hwpx_write.main(["verify", str(corpus_path)])
    out = capsys.readouterr().out
    payload = json.loads(out)
    assert rc == 0
    assert payload["ok"] is True
    assert payload["canonical_equal"] == payload["xml_parts"]
    assert payload["idempotent"] == payload["xml_parts"]


def test_cli_roundtrip_and_blank(tmp_path, capsys):
    sample = CORPUS_FILES[0]
    rt_out = tmp_path / "roundtripped.hwpx"
    rc = hwpx_write.main(["roundtrip", str(sample), "--out", str(rt_out)])
    payload = json.loads(capsys.readouterr().out)
    assert rc == 0
    assert payload["ok"] is True
    assert rt_out.is_file()

    rc_verify = hwpx_write.main(["verify", str(rt_out)])
    verify_payload = json.loads(capsys.readouterr().out)
    assert rc_verify == 0
    assert verify_payload["ok"] is True
    assert verify_payload["byte_identical"] == verify_payload["xml_parts"]

    blank_out = tmp_path / "blank_cli.hwpx"
    rc_blank = hwpx_write.main(["blank", str(blank_out)])
    blank_payload = json.loads(capsys.readouterr().out)
    assert rc_blank == 0
    assert blank_payload["ok"] is True
    assert blank_out.is_file()

    rc_blank_verify = hwpx_write.main(["verify", str(blank_out)])
    blank_verify_payload = json.loads(capsys.readouterr().out)
    assert rc_blank_verify == 0
    assert blank_verify_payload["ok"] is True
    assert blank_verify_payload["byte_identical"] == blank_verify_payload["xml_parts"]


def test_cli_malformed_inputs_return_nonzero_without_traceback(tmp_path):
    corrupt = tmp_path / "corrupt.hwpx"
    corrupt.write_bytes(b"not a zip at all")
    rt_out = tmp_path / "should_not_exist.hwpx"

    for args in (
        ["verify", str(corrupt)],
        ["roundtrip", str(corrupt), "--out", str(rt_out)],
    ):
        proc = subprocess.run(
            [sys.executable, str(ENGINE_SCRIPTS / "hwpx_write.py"), *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        assert proc.returncode != 0
        assert "Traceback" not in proc.stderr
        assert "BadZipFile" not in proc.stderr
        payload = json.loads(proc.stdout)
        assert payload["ok"] is False
        assert "error" in payload

    assert not rt_out.exists()
