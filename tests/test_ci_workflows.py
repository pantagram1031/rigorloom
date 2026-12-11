"""Contract tests for CI workflows (.github/workflows/ci.yml and desktop-native.yml)."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml


ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS_DIR = ROOT / ".github" / "workflows"
CI_WORKFLOW = WORKFLOWS_DIR / "ci.yml"
DESKTOP_NATIVE_WORKFLOW = WORKFLOWS_DIR / "desktop-native.yml"


def _load_workflow(path: Path) -> dict:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    # PyYAML parses bare YAML 1.1 `on:` keys as boolean True.
    if True in data and "on" not in data:
        data["on"] = data.pop(True)
    return data


@pytest.mark.parametrize(
    ("workflow_path", "expected_group"),
    [
        (CI_WORKFLOW, "ci-${{ github.event_name }}-${{ github.ref }}"),
        (
            DESKTOP_NATIVE_WORKFLOW,
            "desktop-native-${{ github.event_name }}-${{ github.ref }}",
        ),
    ],
)
def test_ci_workflows_scope_concurrency_cancellation_to_pull_requests(
    workflow_path: Path, expected_group: str
):
    workflow = _load_workflow(workflow_path)
    concurrency = workflow.get("concurrency")
    assert isinstance(concurrency, dict), f"{workflow_path.name} must define concurrency"

    group = str(concurrency.get("group", ""))
    assert group == expected_group
    assert "github.event_name" in group
    assert "github.ref" in group

    cancel_in_progress = concurrency.get("cancel-in-progress")
    assert cancel_in_progress is not True, (
        f"{workflow_path.name} must not unconditionally cancel in-progress runs on main"
    )
    assert cancel_in_progress == "${{ github.event_name == 'pull_request' }}"


def test_ci_workflow_triggers_and_jobs_preserved():
    workflow = _load_workflow(CI_WORKFLOW)
    triggers = workflow["on"]
    assert "push" in triggers
    assert triggers["push"].get("branches") == ["main"]
    assert "pull_request" in triggers

    jobs = workflow["jobs"]
    for job_name in ("privacy-scan", "test", "render-smoke"):
        assert job_name in jobs, f"ci.yml missing expected job {job_name!r}"


def test_desktop_native_workflow_triggers_and_jobs_preserved():
    workflow = _load_workflow(DESKTOP_NATIVE_WORKFLOW)
    triggers = workflow["on"]
    assert "push" in triggers
    assert triggers["push"].get("branches") == ["main"]
    assert "pull_request" in triggers
    assert "workflow_dispatch" in triggers

    jobs = workflow["jobs"]
    assert "cargo" in jobs, "desktop-native.yml missing expected job 'cargo'"
