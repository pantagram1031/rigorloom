"""form_inspect / style_diff 회귀 테스트 (Codex-review 블로커 수정분).

커밋된 코퍼스 픽스처(tests/corpus/forms/converted/*.hwpx) 기반 — 오프라인.
합성 hwpx(attribute-order/quote-variant robustness)는 tmp_path에 직접 zip 생성.
`python -m pytest engine/tests/test_form_inspect.py -q`.
"""
import hashlib
import json
import os
import re
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

HERE = os.path.dirname(__file__)
ROOT = os.path.dirname(HERE)
REPO_ROOT = os.path.dirname(ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import form_inspect  # noqa: E402

CORPUS_CONVERTED = os.path.join(REPO_ROOT, "tests", "corpus", "forms", "converted")
NRF_FORM = os.path.join(CORPUS_CONVERTED, "nrf-gyeolgwa-bogoseo-yangsik.hwpx")
JUMIN_FORM = os.path.join(CORPUS_CONVERTED, "jumin-deungchobon-sinchengseo.hwpx")


# ---------------------------------------------------------------------------
# BLOCKER 3: colored real heading (also anchor) must NOT land in removal_targets
# ---------------------------------------------------------------------------

def test_colored_heading_not_removed():
    profile, _ = form_inspect.analyze(NRF_FORM, want_baseline=False)
    anchor_set = set(profile["anchors"])
    removal_idx = {t["para_idx"] for t in profile["removal_targets"]}
    # 모든 guide_text 중 텍스트가 anchor 목록에도 있는 문단(실제 구조로도 잡힘)은
    # removal_targets에서 반드시 빠져야 한다.
    for g in profile["guide_text"]:
        if g["text"].strip() in anchor_set:
            assert g["para_idx"] not in removal_idx, (
                f"anchor paragraph {g['para_idx']!r} must not be a removal target"
            )


def test_removal_targets_have_confidence_and_policy():
    profile, _ = form_inspect.analyze(NRF_FORM, want_baseline=False)
    assert "removal_policy" in profile
    assert isinstance(profile["removal_policy"], str) and profile["removal_policy"]
    assert len(profile["removal_targets"]) > 0
    for t in profile["removal_targets"]:
        assert set(t.keys()) == {"para_idx", "confidence"}
        assert t["confidence"] in ("high", "medium")


def test_removal_targets_shrunk_by_anchor_exclusion():
    """커밋된 NRF 양식 회귀값: anchor와 겹치는 문단이 빠져 22 -> 5."""
    profile, _ = form_inspect.analyze(NRF_FORM, want_baseline=False)
    guide_idx = {g["para_idx"] for g in profile["guide_text"]}
    removal_idx = {t["para_idx"] for t in profile["removal_targets"]}
    assert len(guide_idx) == 22
    assert len(removal_idx) == 5
    assert removal_idx < guide_idx


# ---------------------------------------------------------------------------
# BLOCKER 4: guide-only colors must not leak into baseline `colors`
# ---------------------------------------------------------------------------

def test_guide_only_color_flagged():
    _, baseline = form_inspect.analyze(NRF_FORM, want_baseline=True)
    assert "#FF0000" in baseline["guide_only_colors"]
    assert "#FF0000" not in baseline["colors"]


def test_style_diff_flags_leftover_guide_color():
    sys.path.insert(0, os.path.join(ROOT, "scripts"))
    import style_diff  # noqa: E402

    _, baseline = form_inspect.analyze(NRF_FORM, want_baseline=True)
    result = style_diff.analyze(NRF_FORM, baseline)
    colors_flagged = {a["value"] for a in result["anomalies"] if a["kind"] == "color"}
    assert "#FF0000" in colors_flagged  # guide-only color present in uncleaned document
    assert not result["ok"]


def test_style_diff_always_flags_hyperlink_blue():
    sys.path.insert(0, os.path.join(ROOT, "scripts"))
    import style_diff  # noqa: E402

    _, baseline = form_inspect.analyze(NRF_FORM, want_baseline=True)
    # 설령 baseline.colors에 과거 버전 호환으로 #0000FF가 남아있어도 항상 flag.
    baseline = dict(baseline)
    baseline["colors"] = list(baseline["colors"]) + ["#0000FF"]
    result = style_diff.analyze(NRF_FORM, baseline)
    colors_flagged = {a["value"] for a in result["anomalies"] if a["kind"] == "color"}
    assert "#0000FF" in colors_flagged


def test_style_diff_allow_colors_suppresses_hyperlink_blue():
    sys.path.insert(0, os.path.join(ROOT, "scripts"))
    import style_diff  # noqa: E402

    _, baseline = form_inspect.analyze(NRF_FORM, want_baseline=True)
    result = style_diff.analyze(NRF_FORM, baseline, build_cfg={"allow_colors": ["#0000FF"]})
    colors_flagged = {a["value"] for a in result["anomalies"] if a["kind"] == "color"}
    assert "#0000FF" not in colors_flagged


# ---------------------------------------------------------------------------
# Constraint keyword-context regex (MINOR)
# ---------------------------------------------------------------------------

def test_constraints_extracted_from_real_form():
    profile, _ = form_inspect.analyze(NRF_FORM, want_baseline=False)
    c = profile["constraints"]
    assert c["base_pt"] == 12
    assert c["min_pages"] == 15


def test_constraint_pt_requires_keyword_context():
    # "10명이 10pt 크기로 참여했다" 처럼 글자/폰트 문맥이 없는 숫자+pt는 오탐 금지.
    guide_texts = ["실험 참가자는 10명, 측정 오차는 10pt 였다"]
    c = form_inspect._parse_constraints(guide_texts)
    assert c["base_pt"] is None


def test_constraint_pt_matches_with_font_keyword():
    guide_texts = ["본문 글자크기 10포인트로 작성하세요"]
    c = form_inspect._parse_constraints(guide_texts)
    assert c["base_pt"] == 10


def test_constraint_spacing_requires_both_keywords():
    guide_texts = ["할인율은 180% 적용됩니다"]  # "줄"도 "간격"도 없음
    c = form_inspect._parse_constraints(guide_texts)
    assert c["line_spacing_pct"] is None


# ---------------------------------------------------------------------------
# BUG: regex XML fragility — attribute order / quote / namespace prefix
# ---------------------------------------------------------------------------

def _build_synthetic_hwpx(tmp_path, header_xml, section_xml, name="synthetic.hwpx"):
    path = tmp_path / name
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("Contents/header.xml", header_xml)
        z.writestr("Contents/section0.xml", section_xml)
    return str(path)


def test_attribute_order_robustness(tmp_path):
    # charPr 속성 순서를 표준(id 먼저)과 반대로(속성 뒤섞기), run도 charPrIDRef가
    # 첫 속성이 아니게 구성 — 실제 다른 생산자가 만든 hwpx를 흉내.
    # textColor는 검정(비-guide 판정 유지)으로 둬 baseline 색 집계 대상이 되게 한다.
    header = (
        '<hh:charPr textColor="#000000" height="1200" id="5">'
        '<hh:fontRef latin="2" hangul="1"/></hh:charPr>'
    )
    section = (
        '<hp:p someattr="x" paraPrIDRef="0">'
        '<hp:run extra="z" charPrIDRef="5">'
        "<hp:t>reordered attrs</hp:t></hp:run></hp:p>"
    )
    path = _build_synthetic_hwpx(tmp_path, header, section)
    profile, baseline = form_inspect.analyze(path, want_baseline=True)
    assert profile["ok"]
    assert 12.0 in baseline["sizes_pt"]
    assert baseline["charpr_hist"] == {"5": 1}


def test_quote_variant_parsing(tmp_path):
    # 큰따옴표 대신 작은따옴표를 쓰는 생산자 대응.
    header = (
        "<hh:charPr id='9' height='1000' textColor='#000000'>"
        "<hh:fontRef hangul='3'/></hh:charPr>"
    )
    section = (
        "<hp:p paraPrIDRef='0'>"
        "<hp:run charPrIDRef='9'><hp:t>single quoted</hp:t></hp:run></hp:p>"
    )
    path = _build_synthetic_hwpx(tmp_path, header, section)
    profile, baseline = form_inspect.analyze(path, want_baseline=True)
    assert profile["ok"]
    assert 10.0 in baseline["sizes_pt"]
    assert profile["guide_text"] == []


def test_color_extraction_robust_to_attr_order_and_quotes():
    # 속성 순서 뒤섞기 + 작은따옴표 + 임의 prefix 조합에서도 color/height 추출.
    header = (
        "<zz:charPr textColor='#AA00BB' id='42' height='900'>"
        "</zz:charPr>"
    )
    defs = form_inspect._charpr_defs(header)
    assert defs["42"]["color"] == "#AA00BB"
    assert defs["42"]["height_pt"] == 9.0


# ---------------------------------------------------------------------------
# form_inspect v2: page_metrics / table_map / break_audit
# ---------------------------------------------------------------------------

def test_page_metrics_golden_numbers():
    # 손계산(nrf-gyeolgwa-bogoseo-yangsik.hwpx의 hp:pagePr/hp:margin 실측값 기준):
    # width=59528 height=84188, left=6520 right=6236 top=5668 bottom=4252
    # header=1416 footer=1416 gutter=0.
    # usable_width = 59528-6520-6236 = 46772
    # usable_height = 84188-5668-4252-1416-1416 = 71436
    # line_height(base_pt=10, spacing=160%) = 10*100*160/100 = 1600
    # lines_per_page = floor(71436/1600) = 44
    # chars_per_line = floor(46772/1000) = 46
    profile, _ = form_inspect.analyze(NRF_FORM, want_baseline=False)
    pm = profile["page_metrics"]
    assert pm["width"] == 59528
    assert pm["height"] == 84188
    assert pm["margin"] == {
        "left": 6520, "right": 6236, "top": 5668, "bottom": 4252,
        "header": 1416, "footer": 1416, "gutter": 0,
    }
    assert pm["usable_width"] == 46772
    assert pm["usable_height"] == 71436
    assert pm["lines_per_page"] == 44
    assert pm["chars_per_line"] == 46
    assert pm["assumptions"]["base_pt"] == 10
    assert pm["assumptions"]["line_spacing_pct"] == 160


def test_page_metrics_respects_cli_args():
    profile, _ = form_inspect.analyze(NRF_FORM, want_baseline=False,
                                      base_pt=12, line_spacing_pct=200)
    pm = profile["page_metrics"]
    # line_height = 12*100*200/100 = 2400; lines_per_page = floor(71436/2400) = 29
    assert pm["assumptions"]["base_pt"] == 12
    assert pm["assumptions"]["line_spacing_pct"] == 200
    assert pm["lines_per_page"] == 29
    # chars_per_line = floor(46772/1200) = 38
    assert pm["chars_per_line"] == 38


def test_break_audit_counts_real_form():
    # 손계산(jumin-deungchobon-sinchengseo.hwpx header.xml 실측):
    # widowOrphan=2, keepWithNext=0, keepLines=0, pageBreakBefore=0, paraPr 총 111개.
    profile, _ = form_inspect.analyze(JUMIN_FORM, want_baseline=False)
    ba = profile["break_audit"]
    assert ba == {
        "widowOrphan": 2,
        "keepWithNext": 0,
        "keepLines": 0,
        "pageBreakBefore": 0,
        "total_parapr": 111,
    }


def test_table_map_flags_shaded_cell_and_cellsz():
    # nrf-gyeolgwa-bogoseo-yangsik.hwpx table[1]:
    # cell(row0,col0) "사업명"은 borderFillIDRef=7 (음영 있음),
    # cell(row1,col1) "반드시 기재"는 borderFillIDRef=4 (음영 없음).
    profile, _ = form_inspect.analyze(NRF_FORM, want_baseline=False)
    tables = profile["table_map"]
    assert len(tables) == 3
    t1 = tables[1]
    assert t1["rowCnt"] == 7
    assert t1["colCnt"] == 7
    assert t1["pageBreak"] == "NONE"
    assert t1["repeatHeader"] == "1"
    cells_by_addr = {(c["addr"]["row"], c["addr"]["col"]): c for c in t1["cells"] if c["addr"]}
    shaded_cell = cells_by_addr[(0, 0)]
    assert shaded_cell["borderFillIDRef"] == "7"
    assert shaded_cell["shaded"] is True
    assert shaded_cell["width"] == 5506
    assert shaded_cell["height"] == 2895

    unshaded_cell = cells_by_addr[(1, 1)]
    assert unshaded_cell["borderFillIDRef"] == "4"
    assert unshaded_cell["shaded"] is False
    assert unshaded_cell["width"] == 6284
    assert unshaded_cell["height"] == 3461


def test_table_map_classifies_cells():
    profile, _ = form_inspect.analyze(NRF_FORM, want_baseline=False)
    t1 = profile["table_map"][1]
    cells_by_addr = {(c["addr"]["row"], c["addr"]["col"]): c for c in t1["cells"] if c["addr"]}
    # (row1,col1) "반드시 기재" -> guide.
    assert cells_by_addr[(1, 1)]["classification"] == "guide"
    # (row1,col3) 빈 셀 -> fill_target.
    assert cells_by_addr[(1, 3)]["classification"] == "fill_target"
    # (row0,col0) "사업명" -> static.
    assert cells_by_addr[(0, 0)]["classification"] == "static"


def test_table_map_covers_all_sections():
    profile, _ = form_inspect.analyze(NRF_FORM, want_baseline=False)
    assert len(profile["table_map"]) == profile["format_hints"]["table_count"]
    for i, t in enumerate(profile["table_map"]):
        assert t["index"] == i
        assert t["rowCnt"] * t["colCnt"] >= 1
        for c in t["cells"]:
            assert "text_preview" in c and len(c["text_preview"]) <= 30


def test_namespace_prefix_agnostic(tmp_path):
    # hp:/hh: 대신 임의 prefix(x:/y:)를 쓰는 생산자 대응.
    header = (
        '<y:charPr id="1" height="1100" textColor="#000000">'
        '<y:fontRef hangul="2"/></y:charPr>'
    )
    section = (
        '<x:p paraPrIDRef="0">'
        '<x:run charPrIDRef="1"><x:t>diff prefix</x:t></x:run></x:p>'
    )
    path = _build_synthetic_hwpx(tmp_path, header, section)
    profile, baseline = form_inspect.analyze(path, want_baseline=True)
    assert profile["ok"]
    assert 11.0 in baseline["sizes_pt"]
    assert profile["guide_text"] == []


# ---------------------------------------------------------------------------
# Rule 1: anchors_blanks_before (form-native blank paragraph preservation)
# ---------------------------------------------------------------------------

def test_anchors_blanks_before_present_for_summary_heading():
    """Verify #1: 커밋된 NRF pristine form의 '201X년 선정 중견연구자지원사업'
    앵커는 앞에 pristine-form 빈 문단이 다수(5개) 있어야 한다 — 구 tidy(keep=1
    전역)가 이걸 뭉개던 버그의 근거값."""
    profile, _ = form_inspect.analyze(NRF_FORM, want_baseline=False)
    assert "anchors_blanks_before" in profile
    blanks = profile["anchors_blanks_before"]
    assert "201X년 선정 중견연구자지원사업" in blanks
    assert blanks["201X년 선정 중견연구자지원사업"] > 1  # keep=1로는 못 보존하는 규모


def test_anchors_blanks_before_covers_all_anchors_keys_subset():
    """anchors_blanks_before의 키는 모두 anchors 목록의 원소여야 한다(모호/미매치
    anchor는 조용히 생략되므로 부분집합 — 전체 커버리지를 강제하지 않음)."""
    profile, _ = form_inspect.analyze(NRF_FORM, want_baseline=False)
    anchor_set = set(profile["anchors"])
    assert set(profile["anchors_blanks_before"].keys()) <= anchor_set


def test_blanks_before_map_counts_consecutive_empty_top_level_paragraphs(tmp_path):
    """합성 hwpx: anchor 앞에 정확히 3개의 빈 top-level 문단이 있으면
    blanks_before == 3이어야 한다."""
    header = (
        '<hh:charPr id="0" height="1000" textColor="#000000">'
        '<hh:fontRef hangul="1"/></hh:charPr>'
    )
    blank_p = '<hp:p paraPrIDRef="0"><hp:run charPrIDRef="0"/></hp:p>'
    section = (
        '<hp:p paraPrIDRef="0"><hp:run charPrIDRef="0">'
        '<hp:t>머리말</hp:t></hp:run></hp:p>'
        + blank_p * 3 +
        '<hp:p paraPrIDRef="0"><hp:run charPrIDRef="0">'
        '<hp:t>[앵커]</hp:t></hp:run></hp:p>'
    )
    path = _build_synthetic_hwpx(tmp_path, header, section)
    profile, _ = form_inspect.analyze(path, want_baseline=False)
    assert profile["anchors_blanks_before"].get("[앵커]") == 3


def test_blanks_before_zero_when_no_blank_paragraph_precedes(tmp_path):
    header = (
        '<hh:charPr id="0" height="1000" textColor="#000000">'
        '<hh:fontRef hangul="1"/></hh:charPr>'
    )
    section = (
        '<hp:p paraPrIDRef="0"><hp:run charPrIDRef="0">'
        '<hp:t>본문 바로 앞</hp:t></hp:run></hp:p>'
        '<hp:p paraPrIDRef="0"><hp:run charPrIDRef="0">'
        '<hp:t>[앵커2]</hp:t></hp:run></hp:p>'
    )
    path = _build_synthetic_hwpx(tmp_path, header, section)
    profile, _ = form_inspect.analyze(path, want_baseline=False)
    assert profile["anchors_blanks_before"].get("[앵커2]") == 0


def test_blanks_before_skipped_for_ambiguous_anchor_in_same_section(tmp_path):
    """같은 섹션에서 anchor 텍스트가 2번 나오면 그 섹션에서는 판정하지 않는다
    (모호함 — die 대신 조용히 생략, form_inspect는 진단 전용이라 안전 우선)."""
    header = (
        '<hh:charPr id="0" height="1000" textColor="#000000">'
        '<hh:fontRef hangul="1"/></hh:charPr>'
    )
    blank_p = '<hp:p paraPrIDRef="0"><hp:run charPrIDRef="0"/></hp:p>'
    dup_p = ('<hp:p paraPrIDRef="0"><hp:run charPrIDRef="0">'
             '<hp:t>[중복앵커]</hp:t></hp:run></hp:p>')
    section = blank_p * 2 + dup_p + blank_p + dup_p
    path = _build_synthetic_hwpx(tmp_path, header, section)
    profile, _ = form_inspect.analyze(path, want_baseline=False)
    assert "[중복앵커]" not in profile["anchors_blanks_before"]


def test_blanks_before_ignores_nested_table_cell_paragraphs(tmp_path):
    """표 셀 내부 문단은 top-level 판정에서 제외되어야 한다 — 표 앞에 빈
    top-level 문단이 없으면(표 자체가 non-empty 취급) blanks_before==0."""
    header = (
        '<hh:charPr id="0" height="1000" textColor="#000000">'
        '<hh:fontRef hangul="1"/></hh:charPr>'
    )
    table = (
        '<hp:tbl rowCnt="1" colCnt="1">'
        '<hp:tr><hp:tc>'
        '<hp:subList><hp:p paraPrIDRef="0"><hp:run charPrIDRef="0"/></hp:p></hp:subList>'
        '</hp:tc></hp:tr></hp:tbl>'
    )
    section = (
        '<hp:p paraPrIDRef="0"><hp:run charPrIDRef="0">' + table + '</hp:run></hp:p>'
        '<hp:p paraPrIDRef="0"><hp:run charPrIDRef="0">'
        '<hp:t>[표뒤앵커]</hp:t></hp:run></hp:p>'
    )
    path = _build_synthetic_hwpx(tmp_path, header, section)
    profile, _ = form_inspect.analyze(path, want_baseline=False)
    # 표를 담은 문단은 비어있지 않다고 취급되므로(그 안 빈 문단은 무관),
    # [표뒤앵커] 바로 앞 top-level 문단은 표-문단(비어있지 않음) -> blanks_before=0.
    assert profile["anchors_blanks_before"].get("[표뒤앵커]") == 0


# ---------------------------------------------------------------------------
# FORM-BASELINE-PRODUCER: bind convert sidecar into baseline
# ---------------------------------------------------------------------------

_INSPECT = os.path.join(ROOT, "scripts", "form_inspect.py")


def _sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _write_conversion_record(path, source, pdf, **over):
    """Same shape ``com_backend.write_conversion_record`` emits. No COM."""
    record = {
        "schema": form_inspect.CONVERSION_RECORD_SCHEMA,
        "tool": form_inspect.CONVERSION_RECORD_TOOL,
        "created_utc": "2026-09-10T00:00:00Z",
        "source": str(Path(source).resolve()),
        "source_sha256": _sha256(source),
        "pdf": str(Path(pdf).resolve()),
        "pdf_sha256": _sha256(pdf),
        "source_print_method": 0,
        "print_method_normalized": None,
        "pages_document": 1,
        "pages_pdf": 1,
    }
    record.update(over)
    path = Path(path)
    path.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def _producer_bundle(tmp_path, name="form"):
    header = (
        '<hh:charPr id="0" height="1000" textColor="#000000">'
        '<hh:fontRef hangul="1"/></hh:charPr>'
    )
    section = (
        '<hp:p paraPrIDRef="0"><hp:run charPrIDRef="0">'
        '<hp:t>[Cover Title]</hp:t></hp:run></hp:p>'
    )
    hwpx = _build_synthetic_hwpx(
        tmp_path, header, section, name=f"{name}.hwpx")
    pdf = tmp_path / f"{name}.pdf"
    pdf.write_bytes(b"%PDF-1.4\n%producer-fixture\n")
    record = _write_conversion_record(
        tmp_path / f"{name}.pdf.conversion.json", hwpx, pdf)
    return hwpx, str(pdf), str(record)


def _run_inspect(*args):
    return subprocess.run(
        [sys.executable, _INSPECT, *map(str, args)],
        capture_output=True, text=True, encoding="utf-8")


def test_conversion_record_schema_matches_com_backend():
    sys.path.insert(0, os.path.join(ROOT, "scripts"))
    import com_backend
    assert form_inspect.CONVERSION_RECORD_SCHEMA == com_backend.CONVERSION_RECORD_SCHEMA
    assert form_inspect.CONVERSION_RECORD_SUFFIX == com_backend.CONVERSION_RECORD_SUFFIX
    assert (str(form_inspect.conversion_record_path("x/y.pdf"))
            == str(com_backend.conversion_record_path("x/y.pdf")))


def test_analyze_without_conversion_record_omits_form_pdf_keys(tmp_path):
    hwpx, _pdf, _record = _producer_bundle(tmp_path)
    _profile, baseline = form_inspect.analyze(hwpx, want_baseline=True)
    assert "form_pdf_hash" not in baseline
    assert "form_pdf_export" not in baseline


def test_apply_form_pdf_export_positive(tmp_path):
    hwpx, pdf, record = _producer_bundle(tmp_path)
    _profile, baseline = form_inspect.analyze(hwpx, want_baseline=True)
    bound, err = form_inspect.apply_form_pdf_export(
        baseline, hwpx, pdf, record)
    assert err is None, err
    assert bound["form_pdf_hash"] == _sha256(pdf)
    export = bound["form_pdf_export"]
    assert export["schema"] == form_inspect.CONVERSION_RECORD_SCHEMA
    assert export["tool"] == form_inspect.CONVERSION_RECORD_TOOL
    assert export["pdf_sha256"] == _sha256(pdf)
    assert export["source_sha256"] == _sha256(hwpx)
    assert "form_pdf_hash" not in baseline
    assert "form_pdf_export" not in baseline


def test_cli_publishes_form_pdf_hash_atomically(tmp_path):
    hwpx, pdf, record = _producer_bundle(tmp_path)
    baseline_path = tmp_path / "form_baseline.json"
    result = _run_inspect(
        hwpx, "--baseline", baseline_path,
        "--form-pdf", pdf, "--conversion-record", record)
    assert result.returncode == 0, result.stdout + result.stderr
    payload = json.loads(baseline_path.read_text(encoding="utf-8"))
    assert payload["form_pdf_hash"] == _sha256(pdf)
    assert payload["form_pdf_export"]["pdf_sha256"] == _sha256(pdf)
    assert payload["form_hash"] == _sha256(hwpx)
    leftover = list(tmp_path.glob("form_baseline.json*.tmp"))
    assert leftover == []


def test_stale_source_does_not_publish(tmp_path):
    hwpx, pdf, record = _producer_bundle(tmp_path)
    Path(hwpx).write_bytes(Path(hwpx).read_bytes() + b"x")
    _profile, baseline = form_inspect.analyze(hwpx, want_baseline=True)
    bound, err = form_inspect.apply_form_pdf_export(
        baseline, hwpx, pdf, record)
    assert bound is None
    assert "source" in err
    assert "form_pdf_hash" not in baseline


def test_stale_pdf_does_not_publish(tmp_path):
    hwpx, pdf, record = _producer_bundle(tmp_path)
    Path(pdf).write_bytes(b"%PDF-1.4\n%changed\n")
    _profile, baseline = form_inspect.analyze(hwpx, want_baseline=True)
    bound, err = form_inspect.apply_form_pdf_export(
        baseline, hwpx, pdf, record)
    assert bound is None
    assert "pdf" in err
    assert "form_pdf_hash" not in baseline


def test_wrong_source_path_does_not_publish(tmp_path):
    hwpx, pdf, _record = _producer_bundle(tmp_path, name="a")
    other, _pdf_b, _ = _producer_bundle(tmp_path, name="b")
    record = _write_conversion_record(
        tmp_path / "wrong-source.json", other, pdf)
    _profile, baseline = form_inspect.analyze(hwpx, want_baseline=True)
    bound, err = form_inspect.apply_form_pdf_export(
        baseline, hwpx, pdf, record)
    assert bound is None
    assert "source path" in err


def test_wrong_pdf_path_does_not_publish(tmp_path):
    hwpx, pdf, _record = _producer_bundle(tmp_path, name="a")
    _hwpx_b, other_pdf, _ = _producer_bundle(tmp_path, name="b")
    record = _write_conversion_record(
        tmp_path / "wrong-pdf.json", hwpx, other_pdf)
    _profile, baseline = form_inspect.analyze(hwpx, want_baseline=True)
    bound, err = form_inspect.apply_form_pdf_export(
        baseline, hwpx, pdf, record)
    assert bound is None
    assert "pdf path" in err


def test_wrong_schema_does_not_publish(tmp_path):
    hwpx, pdf, record = _producer_bundle(tmp_path)
    _write_conversion_record(
        record, hwpx, pdf, schema="rigorloom/conversion-record/v0")
    _profile, baseline = form_inspect.analyze(hwpx, want_baseline=True)
    bound, err = form_inspect.apply_form_pdf_export(
        baseline, hwpx, pdf, record)
    assert bound is None
    assert "schema" in err


def test_malformed_record_does_not_publish(tmp_path):
    hwpx, pdf, record = _producer_bundle(tmp_path)
    Path(record).write_text("{not-json", encoding="utf-8")
    _profile, baseline = form_inspect.analyze(hwpx, want_baseline=True)
    bound, err = form_inspect.apply_form_pdf_export(
        baseline, hwpx, pdf, record)
    assert bound is None
    assert "unreadable" in err
    assert "form_pdf_hash" not in baseline


@pytest.mark.parametrize("field,value", [
    ("source", None),
    ("source", ""),
    ("source", "   "),
    ("source", 12),
    ("source", {"path": "x.hwpx"}),
    ("pdf", None),
    ("pdf", ""),
    ("pdf", ["a.pdf"]),
    ("created_utc", None),
    ("created_utc", ""),
    ("created_utc", "2026-09-10 00:00:00Z"),
    ("created_utc", "2026-09-10T00:00:00+00:00"),
    ("created_utc", "2026/09/10T00:00:00Z"),
    ("created_utc", 0),
    ("source_print_method", True),
    ("source_print_method", False),
    ("source_print_method", -1),
    ("source_print_method", "0"),
    ("source_print_method", 1.5),
    ("source_print_method", {}),
    ("print_method_normalized", False),
    ("print_method_normalized", 0),
    ("print_method_normalized", "none"),
    ("print_method_normalized", {}),
    ("print_method_normalized", {"from": 4}),
    ("print_method_normalized", {"from": 4, "to": 1}),
    ("print_method_normalized", {"from": 4, "to": 0, "extra": 1}),
    ("print_method_normalized", {"from": True, "to": 0}),
    ("print_method_normalized", {"from": -1, "to": 0}),
    ("print_method_normalized", {"from": 4, "to": False}),
    ("print_method_normalized", {"from": 4, "to": "0"}),
    ("pages_document", True),
    ("pages_document", 0),
    ("pages_document", -1),
    ("pages_document", "1"),
    ("pages_document", 1.0),
    ("pages_pdf", False),
    ("pages_pdf", 0),
    ("pages_pdf", -3),
    ("pages_pdf", {}),
])
def test_malformed_typed_fields_do_not_publish(tmp_path, field, value):
    hwpx, pdf, record = _producer_bundle(tmp_path)
    payload = json.loads(Path(record).read_text(encoding="utf-8"))
    payload[field] = value
    Path(record).write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    _profile, baseline = form_inspect.analyze(hwpx, want_baseline=True)
    bound, err = form_inspect.apply_form_pdf_export(
        baseline, hwpx, pdf, record)
    assert bound is None, err
    assert err
    assert "Traceback" not in err
    assert "form_pdf_hash" not in baseline
    assert "form_pdf_export" not in baseline


def test_writer_normalized_dict_is_accepted(tmp_path):
    hwpx, pdf, record = _producer_bundle(tmp_path)
    _write_conversion_record(
        record, hwpx, pdf,
        print_method_normalized={"from": 4, "to": 0})
    _profile, baseline = form_inspect.analyze(hwpx, want_baseline=True)
    bound, err = form_inspect.apply_form_pdf_export(
        baseline, hwpx, pdf, record)
    assert err is None, err
    assert bound["form_pdf_export"]["print_method_normalized"] == {
        "from": 4, "to": 0}


def test_cli_malformed_record_leaves_baseline_bytes_unchanged(tmp_path):
    hwpx, pdf, record = _producer_bundle(tmp_path)
    baseline_path = tmp_path / "form_baseline.json"
    raw = b'{"ok": true, "sentinel": "keep-me", "form_hash": "old"}\n'
    baseline_path.write_bytes(raw)
    _write_conversion_record(
        record, hwpx, pdf, created_utc="not-a-timestamp")
    result = _run_inspect(
        hwpx, "--baseline", baseline_path,
        "--form-pdf", pdf, "--conversion-record", record)
    assert result.returncode == 2, result.stdout + result.stderr
    assert "Traceback" not in (result.stdout or "")
    assert "Traceback" not in (result.stderr or "")
    assert baseline_path.read_bytes() == raw
    assert not list(tmp_path.glob("form_baseline.json*.tmp"))
    assert not list(tmp_path.glob("*.tmp"))


def test_unreadable_record_does_not_publish(tmp_path):
    hwpx, pdf, _record = _producer_bundle(tmp_path)
    _profile, baseline = form_inspect.analyze(hwpx, want_baseline=True)
    bound, err = form_inspect.apply_form_pdf_export(
        baseline, hwpx, pdf, tmp_path / "missing.conversion.json")
    assert bound is None
    assert "not found" in err


def test_unreadable_pdf_does_not_publish(tmp_path):
    hwpx, pdf, record = _producer_bundle(tmp_path)
    Path(pdf).unlink()
    _profile, baseline = form_inspect.analyze(hwpx, want_baseline=True)
    bound, err = form_inspect.apply_form_pdf_export(
        baseline, hwpx, pdf, record)
    assert bound is None
    assert "cannot hash pdf" in err or "pdf path" in err


def test_cli_stale_record_leaves_existing_baseline_untouched(tmp_path):
    hwpx, pdf, record = _producer_bundle(tmp_path)
    baseline_path = tmp_path / "form_baseline.json"
    sentinel = {"ok": True, "sentinel": "keep-me", "form_hash": "old"}
    baseline_path.write_text(json.dumps(sentinel), encoding="utf-8")
    Path(pdf).write_bytes(b"%PDF-1.4\n%stale-pdf\n")
    result = _run_inspect(
        hwpx, "--baseline", baseline_path,
        "--form-pdf", pdf, "--conversion-record", record)
    assert result.returncode == 2, result.stdout + result.stderr
    leftover = json.loads(baseline_path.read_text(encoding="utf-8"))
    assert leftover == sentinel
    assert "form_pdf_hash" not in leftover
    assert "form_pdf_export" not in leftover
    assert not list(tmp_path.glob("form_baseline.json*.tmp"))


def test_cli_without_form_pdf_preserves_existing_baseline_shape(tmp_path):
    hwpx, _pdf, _record = _producer_bundle(tmp_path)
    baseline_path = tmp_path / "form_baseline.json"
    result = _run_inspect(hwpx, "--baseline", baseline_path)
    assert result.returncode == 0, result.stdout + result.stderr
    payload = json.loads(baseline_path.read_text(encoding="utf-8"))
    assert "form_pdf_hash" not in payload
    assert "form_pdf_export" not in payload
    assert payload["form_hash"] == _sha256(hwpx)
