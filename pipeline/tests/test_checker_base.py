"""Frame-level contracts shared by deterministic checker CLIs."""
from __future__ import annotations

import argparse
import importlib.util
import json
import math
from pathlib import Path
import re
import sys
import types
import zipfile

import pytest


SCRIPT = Path(__file__).parents[1] / "scripts" / "checker_base.py"
_spec = importlib.util.spec_from_file_location("checker_base", SCRIPT)
checker_base = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(checker_base)


def test_verdict_skeleton_and_exit_mapping_are_stable():
    hard = [{"code": "H", "msg": "broken"}]
    verdict = checker_base.verdict_skeleton(
        "report",
        "synthetic",
        hard=hard,
        warn=[{"code": "W", "msg": "advisory"}],
        extra={"checked": 2},
    )

    assert verdict == {
        "ok": False,
        "workspace": "report",
        "checker": "synthetic",
        "checked": 2,
        "hard": hard,
        "warn": [{"code": "W", "msg": "advisory"}],
        "counts": {"hard": 1, "warn": 1},
        "verdict": "fail",
    }
    assert checker_base.exit_code(hard=[]) == 0
    assert checker_base.exit_code(usage=True) == 2
    assert checker_base.exit_code(hard=hard) == 3


def test_usage_error_supports_full_and_legacy_minimal_shapes():
    full, full_code = checker_base.usage_error(
        "report", "synthetic", "bad input"
    )
    minimal, minimal_code = checker_base.usage_error(
        "report", "synthetic", "bad input", minimal=True
    )

    assert full_code == minimal_code == 2
    assert full == {
        "ok": False,
        "workspace": "report",
        "checker": "synthetic",
        "error": "bad input",
        "hard": [],
        "warn": [],
        "counts": {"hard": 0, "warn": 0},
        "verdict": "usage_error",
    }
    assert minimal == {"ok": False, "error": "bad input"}


def test_dump_json_is_utf8_and_rejects_non_finite_numbers():
    assert json.loads(checker_base.dump_json({"text": "한글"})) == {
        "text": "한글"
    }
    with pytest.raises(ValueError):
        checker_base.dump_json({"value": math.nan})


def test_cli_main_adds_out_prints_and_writes_identical_json(tmp_path, capsys):
    parser = argparse.ArgumentParser()
    parser.add_argument("workspace")
    target = tmp_path / "verdict.json"

    code = checker_base.cli_main(
        parser,
        lambda args: (
            checker_base.verdict_skeleton(
                args.workspace, "synthetic", extra={"text": "한글"}
            ),
            0,
        ),
        ["report", "--out", str(target)],
    )

    assert code == 0
    assert json.loads(capsys.readouterr().out) == json.loads(
        target.read_text(encoding="utf-8")
    )


def test_checker_base_top_level_imports_are_stdlib_only():
    source = SCRIPT.read_text(encoding="utf-8")
    top_level = source.split("\nEXIT_PASS =", 1)[0]
    for forbidden in ("form_inspect", "hwpx_tables", "check_residue"):
        assert forbidden not in top_level


class _CustomError(Exception):
    pass


def test_load_json_object_reads_dict_and_raises_custom_error(tmp_path):
    valid = tmp_path / "ok.json"
    valid.write_text('{"key": "값"}', encoding="utf-8")
    assert checker_base.load_json_object(
        valid, "vocab", error_cls=_CustomError
    ) == {"key": "값"}

    with pytest.raises(_CustomError, match="vocab not found"):
        checker_base.load_json_object(
            tmp_path / "missing.json", "vocab", error_cls=_CustomError
        )

    bad_json = tmp_path / "bad.json"
    bad_json.write_text("{not-json", encoding="utf-8")
    with pytest.raises(_CustomError, match="vocab unreadable"):
        checker_base.load_json_object(
            bad_json, "vocab", error_cls=_CustomError
        )

    not_obj = tmp_path / "list.json"
    not_obj.write_text("[1, 2, 3]", encoding="utf-8")
    with pytest.raises(_CustomError, match="vocab must be a JSON object"):
        checker_base.load_json_object(
            not_obj, "vocab", error_cls=_CustomError
        )


def test_load_scalar_fill_map_and_declared_values(tmp_path):
    assert checker_base.load_scalar_fill_map(None, error_cls=_CustomError) is None
    assert checker_base.declared_values(None) == []
    assert checker_base.declared_values({}) == []

    bare = tmp_path / "bare.json"
    bare.write_text(
        json.dumps({"name": "홍길동", "count": 3, "empty": "   "}, ensure_ascii=False),
        encoding="utf-8",
    )
    loaded = checker_base.load_scalar_fill_map(bare, error_cls=_CustomError)
    assert loaded == {"name": "홍길동", "count": 3, "empty": "   "}
    assert checker_base.declared_values(loaded) == ["홍길동", "3"]

    wrapped = tmp_path / "wrapped.json"
    wrapped.write_text(
        json.dumps({"fill_map": {"id": "12345"}}, ensure_ascii=False),
        encoding="utf-8",
    )
    assert checker_base.load_scalar_fill_map(
        wrapped, error_cls=_CustomError
    ) == {"id": "12345"}

    nested = tmp_path / "nested.json"
    nested.write_text(
        json.dumps({"bad": ["not-scalar"]}),
        encoding="utf-8",
    )
    with pytest.raises(_CustomError, match="offending key 'bad'"):
        checker_base.load_scalar_fill_map(nested, error_cls=_CustomError)

    with pytest.raises(_CustomError):
        checker_base.load_scalar_fill_map(
            tmp_path / "missing.json", error_cls=_CustomError
        )


def test_extract_terms_and_dedupe_items():
    vocab = {
        "sections": {
            "dumun": {
                "labels": ["수신", "  ", 42, "제목"],
                "single": "발신명의",
            }
        }
    }
    assert checker_base.extract_terms(vocab, "dumun", "labels") == ["수신", "제목"]
    assert checker_base.extract_terms(vocab, "dumun", "single") == ["발신명의"]
    assert checker_base.extract_terms(vocab, "dumun", "missing") == []
    assert checker_base.extract_terms(vocab, "unknown", "labels") == []

    assert checker_base.dedupe_items(["b", "", "a", "b", None, "c", "a"]) == [
        "b",
        "a",
        "c",
    ]


def test_whitespace_int_and_finding_helpers():
    assert checker_base.normalize_ws("  행  정\n기 관  ") == "행 정 기 관"
    assert checker_base.normalize_ws(None) == ""
    assert checker_base.squeeze_ws("행 정\t기 관\n명") == "행정기관명"
    assert checker_base.squeeze_ws(None) == ""
    assert checker_base.contains_term("행 정 기 관 명", "행정기관명") is True
    assert checker_base.contains_term("행정기관명", "") is False
    assert checker_base.contains_term("행정기관명", "없음") is False

    assert checker_base.int_or_none("12") == 12
    assert checker_base.int_or_none(7) == 7
    assert checker_base.int_or_none("abc") is None
    assert checker_base.int_or_none(None) is None

    assert checker_base.make_finding("R1", "bad", {"table": 0}, seats=2) == {
        "code": "R1",
        "msg": "bad",
        "at": {"table": 0},
        "seats": 2,
    }


def _install_fake_engine_modules(monkeypatch):
    """Install lightweight stub form_inspect/hwpx_tables without engine/scripts."""
    scan_calls: list[str] = []

    fake_form_inspect = types.ModuleType("form_inspect")
    fake_form_inspect.T_RE = re.compile(r"<t>(.*?)</t>", re.S)

    def _find_top_level_paragraphs(xml: str):
        return [
            (m.start(), m.end(), m.group(1))
            for m in re.finditer(r"<p>(.*?)</p>", xml, re.S)
        ]

    def _own_cell_body(xml: str, cell: dict, _scanned: list[dict]) -> str:
        return cell["body"]

    def _paragraphs(body: str, _styles: dict):
        return [{"text": m.group(1)} for m in re.finditer(r"<t>(.*?)</t>", body, re.S)]

    fake_form_inspect._find_top_level_paragraphs = _find_top_level_paragraphs
    fake_form_inspect._own_cell_body = _own_cell_body
    fake_form_inspect._paragraphs = _paragraphs

    fake_hwpx_tables = types.ModuleType("hwpx_tables")

    def scan_tables(xml: str):
        scan_calls.append(xml)
        tables = []
        for m in re.finditer(r"<tbl([^>]*)>(.*?)</tbl>", xml, re.S):
            cells = [
                {
                    "addr": (0, idx),
                    "span": (1, 1),
                    "attrs": f'borderFillIDRef="{idx + 1}"',
                    "body": cm.group(1),
                }
                for idx, cm in enumerate(re.finditer(r"<tc>(.*?)</tc>", m.group(2), re.S))
            ]
            tables.append(
                {
                    "start": m.start(),
                    "end": m.end(),
                    "depth": 0,
                    "attrs": m.group(1),
                    "cells": cells,
                }
            )
        return tables

    def attr(attrs: str, name: str):
        match = re.search(rf'{name}="([^"]*)"', attrs)
        return match.group(1) if match else None

    fake_hwpx_tables.scan_tables = scan_tables
    fake_hwpx_tables.attr = attr

    monkeypatch.setitem(sys.modules, "form_inspect", fake_form_inspect)
    monkeypatch.setitem(sys.modules, "hwpx_tables", fake_hwpx_tables)
    return scan_calls


def test_own_top_level_texts_and_iter_hwpx_sections(tmp_path, monkeypatch):
    scan_calls = _install_fake_engine_modules(monkeypatch)
    xml = (
        '<p><t>Top &amp; Title</t>'
        '<tbl rowCnt="1" colCnt="2"><tc><t>Cell &lt;A&gt;</t></tc></tbl>'
        "</p>"
        "<p><t>After &gt; Table</t></p>"
    )
    hwpx = tmp_path / "sample.hwpx"
    with zipfile.ZipFile(hwpx, "w") as archive:
        archive.writestr("Contents/header.xml", "<header/>")
        archive.writestr("Contents/section0.xml", xml)

    # iter_hwpx_sections calls scan_tables once per section and unescapes by default
    sections = list(checker_base.iter_hwpx_sections(hwpx, unescape=True))
    assert len(scan_calls) == 1
    assert len(sections) == 1
    sec = sections[0]
    assert sec["section"] == "Contents/section0.xml"
    assert sec["header_xml"] == "<header/>"
    assert sec["paragraphs"] == ["Top & Title", "After > Table"]
    assert sec["tables"][0]["rowCnt"] == 1
    assert sec["tables"][0]["colCnt"] == 2
    assert sec["tables"][0]["cells"][0]["paragraphs"] == ["Cell <A>"]

    # unescape=False preserves XML entities (gongmun contract)
    raw_sections = list(checker_base.iter_hwpx_sections(hwpx, unescape=False))
    assert raw_sections[0]["paragraphs"] == ["Top &amp; Title", "After &gt; Table"]
    assert raw_sections[0]["tables"][0]["cells"][0]["paragraphs"] == ["Cell &lt;A&gt;"]

    # own_top_level_texts reuses scanned without calling scan_tables again
    before = len(scan_calls)
    assert checker_base.own_top_level_texts(xml, sec["scanned"], unescape=True) == [
        "Top & Title",
        "After > Table",
    ]
    assert len(scan_calls) == before

    # own_top_level_texts falls back to scan_tables when scanned is omitted
    assert checker_base.own_top_level_texts(xml, None, unescape=False) == [
        "Top &amp; Title",
        "After &gt; Table",
    ]
    assert len(scan_calls) == before + 1

    # Windows-style backslash zip member names are normalized consistently
    win_hwpx = tmp_path / "win_paths.hwpx"
    with zipfile.ZipFile(win_hwpx, "w") as archive:
        archive.writestr("Contents\\header.xml", "<header win='1'/>")
        archive.writestr("Contents\\section0.xml", xml)
    win_sections = list(checker_base.iter_hwpx_sections(win_hwpx, unescape=True))
    assert len(win_sections) == 1
    assert win_sections[0]["header_xml"] == "<header win='1'/>"
    assert win_sections[0]["paragraphs"] == ["Top & Title", "After > Table"]


def test_preflight_hwpx_artifact_covers_all_gates(tmp_path):
    modes = ("auto", "blank", "draft", "final")

    def build(hard):
        return checker_base.build_form_verdict(
            tmp_path / "doc.hwpx", "synthetic", None, hard, [], [], []
        )

    # 1. Invalid mode -> usage error (exit 2)
    verdict, code = checker_base.preflight_hwpx_artifact(
        tmp_path / "missing.hwpx",
        "synthetic",
        mode="bogus",
        modes=modes,
        family_label="공문",
        verdict_builder=build,
    )
    assert code == 2
    assert "--mode must be one of" in verdict["error"]

    # 2. Missing file -> HARD artifact_missing (exit 3)
    verdict, code = checker_base.preflight_hwpx_artifact(
        tmp_path / "missing.hwpx",
        "synthetic",
        mode="auto",
        modes=modes,
        family_label="공문",
        verdict_builder=build,
    )
    assert code == 3
    assert [row["code"] for row in verdict["hard"]] == ["artifact_missing"]

    # 3. Non-zip file -> usage error (exit 2)
    plain = tmp_path / "not_a_zip.hwpx"
    plain.write_text("hello", encoding="utf-8")
    verdict, code = checker_base.preflight_hwpx_artifact(
        plain,
        "synthetic",
        mode="auto",
        modes=modes,
        family_label="공문",
        verdict_builder=build,
    )
    assert code == 2
    assert "not an hwpx" in verdict["error"]

    # 4. Malformed XML -> HARD artifact_malformed (exit 3)
    broken = tmp_path / "broken.hwpx"
    with zipfile.ZipFile(broken, "w") as archive:
        archive.writestr("Contents/section0.xml", "<broken>")
    verdict, code = checker_base.preflight_hwpx_artifact(
        broken,
        "synthetic",
        mode="auto",
        modes=modes,
        family_label="공문",
        verdict_builder=build,
    )
    assert code == 3
    assert [row["code"] for row in verdict["hard"]] == ["artifact_malformed"]

    # 5. Valid HWPX -> None (proceed)
    valid = tmp_path / "valid.hwpx"
    with zipfile.ZipFile(valid, "w") as archive:
        archive.writestr("Contents/header.xml", "<header/>")
        archive.writestr("Contents/section0.xml", "<sec/>")
    assert (
        checker_base.preflight_hwpx_artifact(
            valid,
            "synthetic",
            mode="auto",
            modes=modes,
            family_label="공문",
            verdict_builder=build,
        )
        is None
    )


def test_build_form_verdict_with_and_without_rules():
    with_rules = checker_base.build_form_verdict(
        "doc.hwpx",
        "check_demo",
        {"state": "final"},
        hard=[{"code": "r1", "msg": "fail", "at": None}],
        warn=[],
        seats=[{"seat": "s1"}],
        skipped=[{"rule": "r2", "reason": "no_baseline"}],
        rules=("r1", "r2", "r3"),
    )
    assert with_rules["artifact"] == "doc.hwpx"
    assert with_rules["rules"] == {"r1": "hard", "r2": "skipped", "r3": "clean"}
    assert with_rules["counts"] == {"hard": 1, "warn": 0, "seats": 1, "skipped": 1}

    without_rules = checker_base.build_form_verdict(
        "doc.hwpx",
        "check_gongmun",
        None,
        hard=[],
        warn=[],
        seats=[],
        skipped=[],
        extra={"guide_terms": ["t1"]},
        extra_counts={"guide_terms": 1},
    )
    assert "rules" not in without_rules
    assert without_rules["guide_terms"] == ["t1"]
    assert without_rules["counts"]["guide_terms"] == 1


def test_add_common_form_args_with_and_without_fill_map():
    parser = argparse.ArgumentParser()
    checker_base.add_common_form_args(
        parser,
        modes=("auto", "blank", "draft", "final"),
        vocabulary_help="vocab",
        baseline_help="base",
    )
    args = parser.parse_args(["doc.hwpx", "--mode", "final", "--baseline", "b.hwpx"])
    assert args.artifact == "doc.hwpx"
    assert args.mode == "final"
    assert args.baseline == "b.hwpx"
    assert not hasattr(args, "fill_map")

    parser_with_fill = argparse.ArgumentParser()
    checker_base.add_common_form_args(
        parser_with_fill,
        modes=("auto", "blank", "draft", "final"),
        vocabulary_help="vocab",
        baseline_help="base",
        fill_map_help="fill map",
    )
    args2 = parser_with_fill.parse_args(["doc.hwpx", "--fill-map", "map.json"])
    assert args2.fill_map == "map.json"
