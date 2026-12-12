# -*- coding: utf-8 -*-
"""Tests for engine/scripts/render_ci_gate.py (manifest, scoreboard, render-check floors)."""
from __future__ import annotations

import copy
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "engine" / "scripts"))

import render_ci_gate as gate  # noqa: E402


def test_committed_render_cert_manifest_is_populated_and_valid():
    failures, ready_count = gate.validate_manifest(ROOT)
    assert failures == [], failures
    assert ready_count >= 12


def test_committed_floors_file_has_expected_structure():
    floors_path = ROOT / "tests" / "corpus" / "render-cert" / "floors.json"
    assert floors_path.is_file()
    floors = json.loads(floors_path.read_text(encoding="utf-8"))
    assert floors["schema_version"] == 1
    assert len(floors["scoreboard"]["documents"]) == 10
    assert len(floors["render_check"]["features"]) == 51


def test_scoreboard_floor_evaluator_passes_and_catches_regressions():
    floors = {
        "documents": {
            "form-a.hwpx": {
                "expected_candidate_pages": 3,
                "expected_reference_pages": 3,
                "page_count_exact": True,
                "ssim_min": 0.70,
                "ssim_inked_min": 0.10,
                "text_line_iou_mean_min": 0.60,
                "text_line_pair_rate_mean_min": 0.80,
                "ink_delta_abs_max": 0.02,
            }
        }
    }
    good = [
        {
            "document": "form-a.hwpx",
            "comparable": True,
            "reference_geometry_scale": 1.0,
            "summary": {
                "page_count": {"candidate": 3, "reference": 3, "exact": True},
                "ssim_min": 0.75,
                "ssim_inked_min": 0.15,
                "text_line_iou_mean": 0.65,
                "text_line_pair_rate_mean": 0.90,
                "ink_delta_abs_max": 0.01,
            },
        }
    ]
    assert gate.evaluate_scoreboard_floors(good, floors) == []

    # Page count drift fails
    page_drift = copy.deepcopy(good)
    page_drift[0]["summary"]["page_count"] = {"candidate": 4, "reference": 3, "exact": False}
    fails = gate.evaluate_scoreboard_floors(page_drift, floors)
    assert any("page_count" in f and "form-a.hwpx" in f for f in fails), fails

    # SSIM and IoU regression fails
    metric_drop = copy.deepcopy(good)
    metric_drop[0]["summary"]["ssim_min"] = 0.50
    metric_drop[0]["summary"]["text_line_iou_mean"] = 0.40
    fails = gate.evaluate_scoreboard_floors(metric_drop, floors)
    assert any("ssim_min" in f for f in fails), fails
    assert any("text_line_iou_mean" in f for f in fails), fails

    # Ink delta increase fails
    ink_drop = copy.deepcopy(good)
    ink_drop[0]["summary"]["ink_delta_abs_max"] = 0.05
    fails = gate.evaluate_scoreboard_floors(ink_drop, floors)
    assert any("ink_delta_abs_max" in f for f in fails), fails


def test_render_check_floor_evaluator_passes_and_catches_regressions():
    rc_floors = {
        "expected_candidate_pages": 10,
        "expected_reference_pages": 9,
        "features": {
            "F01": {
                "label": "정렬 — 왼쪽",
                "min_verdict": "close",
                "ssim_min": 0.80,
                "iou_min": 0.40,
                "ink_delta_abs_max": 0.02,
            }
        },
    }
    good_report = {
        "pages": {"candidate": 10, "reference": 9, "exact": False},
        "reference_geometry_scale": {"comparable": True, "scale": 0.995},
        "features": [
            {
                "id": "F01",
                "label": "정렬 — 왼쪽",
                "verdict": "close",
                "ssim": 0.85,
                "iou": 0.45,
                "ink": {"delta": -0.005},
            }
        ],
    }
    assert gate.evaluate_render_check_floors(good_report, rc_floors) == []

    # Verdict downgrade fails
    degraded = copy.deepcopy(good_report)
    degraded["features"][0]["verdict"] = "differs"
    fails = gate.evaluate_render_check_floors(degraded, rc_floors)
    assert any("F01" in f and "verdict" in f for f in fails), fails

    # Page count drift fails
    page_drift = copy.deepcopy(good_report)
    page_drift["pages"]["candidate"] = 11
    fails = gate.evaluate_render_check_floors(page_drift, rc_floors)
    assert any("pages" in f for f in fails), fails
