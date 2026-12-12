#!/usr/bin/env python3
"""Blocking CI regression gate for Rigorloom's own renderer corpus.

Runs three deterministic checks without invoking Hancom or Windows COM:
  1. Validates ``tests/corpus/render-cert/manifest.json`` against
     ``manifest.schema.json``, verifies every referenced HWPX and reference PDF
     exists on disk, and checks every reference PDF SHA-256 against both the
     manifest and the privacy allowlist in ``tests/corpus/forms/manifest.json``.
  2. Executes ``engine/scripts/render_scoreboard.py --corpus`` across all 10
     committed 1:1 Hancom reference form pairs and compares every document's
     page count, 1:1 comparability, SSIM, inked SSIM, text-line IoU, pair rate,
     and ink delta against ``tests/corpus/render-cert/floors.json``.
  3. Executes ``engine/scripts/render_check.py`` on ``render-check-01.hwpx``
     and compares page count and every feature block's verdict, SSIM, IoU, and
     ink delta against ``tests/corpus/render-cert/floors.json``.

CLI:
    python engine/scripts/render_ci_gate.py --out DIR
    python engine/scripts/render_ci_gate.py --update-floors --out DIR

Exit codes:
    0  all checks passed (or floors updated)
    1  one or more regressions or validation failures detected
    2  usage or input error
    3  required dependency missing
"""
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[1]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
from cli_io import utf8_stdio  # noqa: E402

FLOORS_SCHEMA_VERSION = 1
VERDICT_RANK = {
    "unsupported": 0,
    "differs": 1,
    "close": 2,
    "match": 3,
}
# Modest headroom when recording floors so minor Pillow/FreeType subpixel
# differences across patch versions do not flake while real regressions fail.
SCOREBOARD_METRIC_HEADROOM = 0.005
INK_DELTA_HEADROOM = 0.002
RENDER_CHECK_METRIC_HEADROOM = 0.005


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def validate_manifest(repo_root: Path) -> tuple[list[str], int]:
    """Validate render-cert/manifest.json schema, paths, and SHA-256 pins."""
    failures: list[str] = []
    rc_dir = repo_root / "tests" / "corpus" / "render-cert"
    manifest_path = rc_dir / "manifest.json"
    schema_path = rc_dir / "manifest.schema.json"
    forms_manifest_path = repo_root / "tests" / "corpus" / "forms" / "manifest.json"

    if not manifest_path.is_file():
        return [f"FAIL manifest: missing {manifest_path}"], 0
    if not schema_path.is_file():
        return [f"FAIL manifest: missing {schema_path}"], 0

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    schema = json.loads(schema_path.read_text(encoding="utf-8"))

    try:
        import jsonschema
    except ImportError:
        jsonschema = None
    if jsonschema is not None:
        try:
            jsonschema.validate(instance=manifest, schema=schema)
        except jsonschema.ValidationError as exc:
            failures.append(f"FAIL manifest schema: {exc.message}")

    docs = manifest.get("documents")
    if not isinstance(docs, list) or not docs:
        failures.append("FAIL manifest: documents array is empty")
        return failures, 0

    # Build allowlist SHA-256 map by resolved path from tests/corpus/forms/manifest.json
    allowlist_shas: dict[Path, str] = {}
    if forms_manifest_path.is_file():
        forms_data = json.loads(forms_manifest_path.read_text(encoding="utf-8"))
        forms_dir = forms_manifest_path.parent
        for item in forms_data.get("documents", []):
            rel = item.get("path")
            sha = item.get("sha256")
            if rel and sha:
                allowlist_shas[(forms_dir / rel).resolve()] = sha

    ready_count = 0
    for entry in docs:
        eid = entry.get("id", "<unknown>")
        if entry.get("status") != "ready":
            continue
        ready_count += 1
        doc_path = (rc_dir / entry["document"]).resolve()
        ref_info = entry.get("reference_pdf") or {}
        ref_path = (rc_dir / ref_info.get("path", "")).resolve()
        expected_sha = ref_info.get("sha256")

        if not doc_path.is_file():
            failures.append(f"FAIL manifest {eid}: missing document {entry['document']}")
        if not ref_path.is_file():
            failures.append(f"FAIL manifest {eid}: missing reference_pdf {ref_info.get('path')}")
            continue
        actual_sha = _sha256(ref_path)
        if actual_sha != expected_sha:
            failures.append(
                f"FAIL manifest {eid}: reference_pdf sha256 mismatch "
                f"(actual={actual_sha}, manifest={expected_sha})"
            )
        allow_sha = allowlist_shas.get(ref_path)
        if allow_sha is None:
            failures.append(
                f"FAIL manifest {eid}: reference_pdf {ref_info.get('path')} "
                "is not pinned in tests/corpus/forms/manifest.json"
            )
        elif allow_sha != actual_sha:
            failures.append(
                f"FAIL manifest {eid}: reference_pdf sha256 disagrees with "
                "tests/corpus/forms/manifest.json"
            )

    if ready_count == 0:
        failures.append("FAIL manifest: zero ready documents in render-cert/manifest.json")
    return failures, ready_count


def run_scoreboard_corpus(repo_root: Path, out_dir: Path) -> list[dict]:
    """Run engine/scripts/render_scoreboard.py --corpus and return scored list."""
    script = repo_root / "engine" / "scripts" / "render_scoreboard.py"
    sb_out = out_dir / "scoreboard"
    sb_out.mkdir(parents=True, exist_ok=True)
    proc = subprocess.run(
        [sys.executable, str(script), "--corpus", "--out", str(sb_out)],
        cwd=str(repo_root),
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    if proc.returncode != 0:
        raise RuntimeError(
            f"render_scoreboard.py --corpus exited {proc.returncode}: {proc.stderr.strip()}"
        )
    payload = json.loads(proc.stdout)
    (out_dir / "scoreboard-summary.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return payload["scored"]


def run_render_check(repo_root: Path, out_dir: Path) -> dict:
    """Run engine/scripts/render_check.py on render-check-01 and return report."""
    script = repo_root / "engine" / "scripts" / "render_check.py"
    rc_dir = repo_root / "tests" / "corpus" / "render-check"
    hwpx = rc_dir / "render-check-01.hwpx"
    ref_pdf = rc_dir / "render-check-01.pdf"
    blocks = rc_dir / "render-check-01.blocks.json"
    report_path = out_dir / "render-check-report.json"
    markdown_path = out_dir / "render-check-report.md"
    out_dir.mkdir(parents=True, exist_ok=True)

    proc = subprocess.run(
        [
            sys.executable,
            str(script),
            str(hwpx),
            str(ref_pdf),
            "--blocks",
            str(blocks),
            "--report",
            str(report_path),
            "--markdown",
            str(markdown_path),
        ],
        cwd=str(repo_root),
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    if proc.returncode != 0:
        raise RuntimeError(
            f"render_check.py exited {proc.returncode}: {proc.stderr.strip()}"
        )
    return json.loads(report_path.read_text(encoding="utf-8"))


def evaluate_scoreboard_floors(scored: list[dict], floors: dict) -> list[str]:
    """Compare render_scoreboard --corpus output against committed floors."""
    failures: list[str] = []
    by_doc = {item["document"]: item for item in scored}
    doc_floors = floors.get("documents") or {}

    for doc_name, floor in sorted(doc_floors.items()):
        entry = by_doc.get(doc_name)
        if entry is None:
            failures.append(f"FAIL scoreboard {doc_name}: missing from --corpus output")
            continue
        if not entry.get("comparable", False):
            failures.append(
                f"FAIL scoreboard {doc_name}: reference_geometry_scale not comparable "
                f"(scale={entry.get('reference_geometry_scale')})"
            )
        summary = entry["summary"]
        pc = summary["page_count"]
        exp_cand = floor["expected_candidate_pages"]
        exp_ref = floor["expected_reference_pages"]
        if pc["candidate"] != exp_cand or pc["reference"] != exp_ref:
            failures.append(
                f"FAIL scoreboard {doc_name} page_count: "
                f"actual={pc['candidate']}/{pc['reference']} expected={exp_cand}/{exp_ref}"
            )
        if floor.get("page_count_exact") and not pc.get("exact"):
            failures.append(
                f"FAIL scoreboard {doc_name} page_count_exact: "
                f"actual={pc['exact']} expected=True"
            )

        for key, floor_key in (
            ("ssim_min", "ssim_min"),
            ("ssim_inked_min", "ssim_inked_min"),
            ("text_line_iou_mean", "text_line_iou_mean_min"),
            ("text_line_pair_rate_mean", "text_line_pair_rate_mean_min"),
        ):
            val = summary.get(key)
            bound = floor[floor_key]
            if val is None or val < bound:
                failures.append(
                    f"FAIL scoreboard {doc_name} {key}: actual={val} floor>={bound}"
                )

        ink = summary.get("ink_delta_abs_max")
        ink_bound = floor["ink_delta_abs_max"]
        if ink is None or ink > ink_bound:
            failures.append(
                f"FAIL scoreboard {doc_name} ink_delta_abs_max: actual={ink} floor<={ink_bound}"
            )

    return failures


def evaluate_render_check_floors(report: dict, rc_floors: dict) -> list[str]:
    """Compare render_check.py report against committed per-feature floors."""
    failures: list[str] = []
    pages = report["pages"]
    exp_cand = rc_floors["expected_candidate_pages"]
    exp_ref = rc_floors["expected_reference_pages"]
    if pages["candidate"] != exp_cand or pages["reference"] != exp_ref:
        failures.append(
            f"FAIL render_check pages: actual={pages['candidate']}/{pages['reference']} "
            f"expected={exp_cand}/{exp_ref}"
        )
    geom = report.get("reference_geometry_scale") or {}
    if not geom.get("comparable", False):
        failures.append(
            f"FAIL render_check reference_geometry_scale: comparable={geom.get('comparable')} "
            f"scale={geom.get('scale')}"
        )

    by_id = {row["id"]: row for row in report.get("features", [])}
    feat_floors = rc_floors.get("features") or {}
    for fid, floor in sorted(feat_floors.items()):
        row = by_id.get(fid)
        if row is None:
            failures.append(f"FAIL render_check {fid}: missing from report")
            continue
        label = row.get("label", "")
        actual_verdict = row.get("verdict")
        min_verdict = floor["min_verdict"]
        if VERDICT_RANK.get(actual_verdict, -1) < VERDICT_RANK[min_verdict]:
            failures.append(
                f"FAIL render_check {fid} ({label}) verdict: "
                f"actual={actual_verdict} floor>={min_verdict}"
            )
        if "ssim_min" in floor:
            val = row.get("ssim")
            if val is None or val < floor["ssim_min"]:
                failures.append(
                    f"FAIL render_check {fid} ({label}) ssim: "
                    f"actual={val} floor>={floor['ssim_min']}"
                )
        if "iou_min" in floor:
            val = row.get("iou")
            if val is None or val < floor["iou_min"]:
                failures.append(
                    f"FAIL render_check {fid} ({label}) iou: "
                    f"actual={val} floor>={floor['iou_min']}"
                )
        if "ink_delta_abs_max" in floor:
            delta = (row.get("ink") or {}).get("delta")
            actual_abs = abs(delta) if delta is not None else None
            if actual_abs is None or actual_abs > floor["ink_delta_abs_max"]:
                failures.append(
                    f"FAIL render_check {fid} ({label}) |ink_delta|: "
                    f"actual={actual_abs} floor<={floor['ink_delta_abs_max']}"
                )

    return failures


def build_floors_payload(scored: list[dict], rc_report: dict) -> dict:
    """Compute committed floor thresholds from fresh measurements."""
    sb_docs = {}
    for item in sorted(scored, key=lambda x: x["document"]):
        s = item["summary"]
        pc = s["page_count"]
        sb_docs[item["document"]] = {
            "document_class": item["document_class"],
            "expected_candidate_pages": pc["candidate"],
            "expected_reference_pages": pc["reference"],
            "page_count_exact": bool(pc["exact"]),
            "ssim_min": max(-1.0, round(s["ssim_min"] - SCOREBOARD_METRIC_HEADROOM, 4)),
            "ssim_inked_min": max(-1.0, round(s["ssim_inked_min"] - SCOREBOARD_METRIC_HEADROOM, 4)),
            "text_line_iou_mean_min": max(
                0.0, round(s["text_line_iou_mean"] - SCOREBOARD_METRIC_HEADROOM, 4)
            ),
            "text_line_pair_rate_mean_min": max(
                0.0, round(s["text_line_pair_rate_mean"] - SCOREBOARD_METRIC_HEADROOM, 4)
            ),
            "ink_delta_abs_max": round(s["ink_delta_abs_max"] + INK_DELTA_HEADROOM, 4),
        }

    rc_feats = {}
    for row in rc_report["features"]:
        entry = {
            "label": row["label"],
            "min_verdict": row["verdict"],
        }
        if "ssim" in row and row["ssim"] is not None:
            entry["ssim_min"] = max(-1.0, round(row["ssim"] - RENDER_CHECK_METRIC_HEADROOM, 4))
        if "iou" in row and row["iou"] is not None:
            entry["iou_min"] = max(0.0, round(row["iou"] - RENDER_CHECK_METRIC_HEADROOM, 4))
        if "ink" in row and row["ink"].get("delta") is not None:
            entry["ink_delta_abs_max"] = round(
                abs(row["ink"]["delta"]) + INK_DELTA_HEADROOM, 4
            )
        rc_feats[row["id"]] = entry

    return {
        "schema_version": FLOORS_SCHEMA_VERSION,
        "notes": (
            "Committed CI regression floors for Linux bundled-OFL-font runs "
            "(engine/references/fonts/family-map/). Refresh after intentional "
            "renderer improvements via: python engine/scripts/render_ci_gate.py "
            "--update-floors"
        ),
        "headroom": {
            "scoreboard_metric": SCOREBOARD_METRIC_HEADROOM,
            "render_check_metric": RENDER_CHECK_METRIC_HEADROOM,
            "ink_delta_abs": INK_DELTA_HEADROOM,
        },
        "scoreboard": {
            "dpi": 144,
            "documents": sb_docs,
        },
        "render_check": {
            "document": rc_report["document"],
            "reference_pdf": rc_report["reference_pdf"],
            "dpi": rc_report["dpi"],
            "expected_candidate_pages": rc_report["pages"]["candidate"],
            "expected_reference_pages": rc_report["pages"]["reference"],
            "features": rc_feats,
        },
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--floors",
        default=str(REPO_ROOT / "tests" / "corpus" / "render-cert" / "floors.json"),
        help="path to committed regression floor thresholds JSON",
    )
    parser.add_argument(
        "--out",
        help="directory for gate outputs and diff summaries (defaults to a temp dir)",
    )
    parser.add_argument(
        "--update-floors",
        action="store_true",
        help="regenerate the committed floors JSON from current measurements",
    )
    return parser


def main(argv=None) -> int:
    utf8_stdio()
    args = build_parser().parse_args(argv)
    floors_path = Path(args.floors)

    tmp_ctx = None
    if args.out:
        out_dir = Path(args.out)
        out_dir.mkdir(parents=True, exist_ok=True)
    else:
        tmp_ctx = tempfile.TemporaryDirectory(prefix="render-ci-gate-")
        out_dir = Path(tmp_ctx.name)

    try:
        manifest_failures, ready_count = validate_manifest(REPO_ROOT)
        scored = run_scoreboard_corpus(REPO_ROOT, out_dir)
        rc_report = run_render_check(REPO_ROOT, out_dir)

        if args.update_floors:
            if manifest_failures:
                for line in manifest_failures:
                    print(line, file=sys.stderr)
                return 1
            payload = build_floors_payload(scored, rc_report)
            floors_path.parent.mkdir(parents=True, exist_ok=True)
            floors_path.write_text(
                json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
                encoding="utf-8",
            )
            print(
                f"Updated {floors_path} "
                f"({len(payload['scoreboard']['documents'])} scoreboard forms, "
                f"{len(payload['render_check']['features'])} render-check features)"
            )
            return 0

        if not floors_path.is_file():
            print(f"FAIL floors: missing {floors_path}", file=sys.stderr)
            return 2

        floors = json.loads(floors_path.read_text(encoding="utf-8"))
        sb_failures = evaluate_scoreboard_floors(scored, floors["scoreboard"])
        rc_failures = evaluate_render_check_floors(rc_report, floors["render_check"])
        all_failures = manifest_failures + sb_failures + rc_failures

        summary = {
            "ok": not all_failures,
            "manifest_ready_documents": ready_count,
            "scoreboard_documents": len(scored),
            "render_check_features": len(rc_report.get("features", [])),
            "failure_count": len(all_failures),
            "failures": all_failures,
        }
        (out_dir / "gate-summary.json").write_text(
            json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )

        if all_failures:
            for line in all_failures:
                print(line, file=sys.stderr)
            print(
                f"render_ci_gate: FAIL ({len(all_failures)} failure(s))",
                file=sys.stderr,
            )
            return 1

        print(
            f"render_ci_gate: PASS ({ready_count} manifest entries, "
            f"{len(scored)} scoreboard forms, "
            f"{len(rc_report.get('features', []))} render-check features)"
        )
        return 0
    finally:
        if tmp_ctx is not None:
            tmp_ctx.cleanup()


if __name__ == "__main__":
    raise SystemExit(main())
