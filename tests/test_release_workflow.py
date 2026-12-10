"""Contract tests for GitHub Actions workflows and release build docs."""

from __future__ import annotations

from pathlib import Path
import re

import pytest
import yaml


ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS_DIR = ROOT / ".github" / "workflows"
RELEASE_WORKFLOW = WORKFLOWS_DIR / "release.yml"
AGENTS_MD = ROOT / "AGENTS.md"

ALLOWED_WRITE_JOB_PERMISSIONS: dict[tuple[str, str], dict[str, str]] = {
    ("release.yml", "publish"): {
        "contents": "write",
        "id-token": "write",
        "attestations": "write",
    },
}


def _workflow_files() -> list[Path]:
    return sorted(
        list(WORKFLOWS_DIR.glob("*.yml")) + list(WORKFLOWS_DIR.glob("*.yaml"))
    )


def _load_workflow(path: Path = RELEASE_WORKFLOW) -> dict:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    # PyYAML parses bare YAML 1.1 `on:` keys as boolean True.
    if True in data and "on" not in data:
        data["on"] = data.pop(True)
    return data


def _assert_least_privilege_permissions(workflow_name: str, workflow: dict) -> None:
    assert workflow.get("permissions") == {"contents": "read"}, (
        f"{workflow_name} must declare top-level permissions: {{contents: read}}"
    )

    jobs = workflow.get("jobs") or {}
    assert jobs, f"{workflow_name} must define at least one job"

    for job_name, job in jobs.items():
        job_perms = job.get("permissions")
        allowed = ALLOWED_WRITE_JOB_PERMISSIONS.get((workflow_name, job_name))
        if allowed is not None:
            assert job_perms == allowed, (
                f"{workflow_name} job {job_name!r} permissions must match "
                f"allowlist {allowed}, got {job_perms}"
            )
            continue

        if job_perms is not None:
            assert isinstance(job_perms, dict) and all(
                val in {"read", "none"} for val in job_perms.values()
            ), (
                f"{workflow_name} job {job_name!r} must not request write "
                f"permissions: {job_perms}"
            )


def _find_step(steps: list[dict], *, uses_prefix: str | None = None,
               run_contains: str | None = None) -> dict | None:
    for step in steps:
        if uses_prefix and str(step.get("uses", "")).startswith(uses_prefix):
            return step
        if run_contains and run_contains in str(step.get("run", "")):
            return step
    return None


def test_workflow_permissions_are_least_privilege():
    workflow_files = _workflow_files()
    workflow_names = {path.name for path in workflow_files}
    assert {"ci.yml", "desktop-native.yml", "release.yml"}.issubset(workflow_names), (
        f"Expected core workflows in .github/workflows/, found {sorted(workflow_names)}"
    )

    loaded: dict[str, dict] = {}
    for path in workflow_files:
        workflow = _load_workflow(path)
        loaded[path.name] = workflow
        _assert_least_privilege_permissions(path.name, workflow)

    # ci.yml jobs should inherit top-level contents: read without redundant blocks.
    ci_jobs = loaded["ci.yml"]["jobs"]
    assert "privacy-scan" in ci_jobs
    assert "permissions" not in ci_jobs["privacy-scan"], (
        "ci.yml privacy-scan should inherit top-level permissions: {contents: read}"
    )

    # Preserve explicit release.yml job presence and publish permission assertions.
    release_jobs = loaded["release.yml"]["jobs"]
    assert "build" in release_jobs and "publish" in release_jobs
    assert release_jobs["publish"].get("permissions") == ALLOWED_WRITE_JOB_PERMISSIONS[
        ("release.yml", "publish")
    ]


def test_least_privilege_check_rejects_missing_or_write_permissions():
    with pytest.raises(AssertionError, match="top-level permissions"):
        _assert_least_privilege_permissions(
            "ci.yml",
            {"jobs": {"test": {"runs-on": "ubuntu-latest"}}},
        )

    with pytest.raises(AssertionError, match="must not request write permissions"):
        _assert_least_privilege_permissions(
            "ci.yml",
            {
                "permissions": {"contents": "read"},
                "jobs": {
                    "test": {
                        "runs-on": "ubuntu-latest",
                        "permissions": {"contents": "write"},
                    }
                },
            },
        )

    with pytest.raises(AssertionError, match="must not request write permissions"):
        _assert_least_privilege_permissions(
            "desktop-native.yml",
            {
                "permissions": {"contents": "read"},
                "jobs": {
                    "cargo": {
                        "runs-on": "windows-latest",
                        "permissions": "write-all",
                    }
                },
            },
        )


def test_workflow_dispatch_inputs_preserved():
    workflow = _load_workflow()
    dispatch = workflow["on"]["workflow_dispatch"]
    inputs = dispatch["inputs"]
    for name in ("version", "target", "title"):
        assert name in inputs, f"workflow_dispatch input {name!r} missing"
        assert inputs[name].get("required") is True


def test_no_direct_input_interpolation_in_shell_steps():
    workflow = _load_workflow()
    pattern = re.compile(r"\$\{\{\s*inputs\.")
    for job_name, job in workflow["jobs"].items():
        for step in job.get("steps", []):
            run_script = step.get("run", "")
            assert not pattern.search(run_script), (
                f"job {job_name!r} step {step.get('name')!r} interpolates "
                "inputs directly in run script; pass inputs via env instead"
            )


def test_build_job_validates_tests_builds_checksums_and_uploads():
    workflow = _load_workflow()
    steps = workflow["jobs"]["build"]["steps"]

    check_step = _find_step(steps, run_contains="git merge-base --is-ancestor")
    assert check_step is not None
    check_run = check_step["run"]
    assert 'docs/release-$VERSION.md' in check_run
    assert 'pyproject.toml' in check_run
    assert 'git ls-remote --exit-code --tags origin "refs/tags/$VERSION"' in check_run

    python_step = _find_step(steps, uses_prefix="actions/setup-python@")
    assert python_step is not None
    assert str(python_step.get("with", {}).get("python-version")) == "3.11"

    dist_test_step = _find_step(steps, run_contains="tests/test_cli_distribution.py")
    assert dist_test_step is not None

    build_step = _find_step(steps, run_contains="python -m build")
    assert build_step is not None
    assert "--sdist" in build_step["run"]
    assert "--wheel" in build_step["run"]

    checksum_step = _find_step(steps, run_contains="SHA256SUMS.txt")
    assert checksum_step is not None
    assert "sha256sum" in checksum_step["run"]

    upload_step = _find_step(steps, uses_prefix="actions/upload-artifact@")
    assert upload_step is not None
    artifact_name = str(upload_step.get("with", {}).get("name", ""))
    assert "${{ inputs.version }}" in artifact_name, (
        "artifact name must be version-scoped to prevent concurrent run collisions"
    )
    assert "dist" in str(upload_step.get("with", {}).get("path", ""))

    # Ordering: checks and distribution tests must run before upload.
    assert steps.index(check_step) < steps.index(build_step)
    assert steps.index(dist_test_step) < steps.index(upload_step)
    assert steps.index(build_step) < steps.index(checksum_step) < steps.index(upload_step)


def test_publish_job_depends_on_build_verifies_attests_and_releases():
    workflow = _load_workflow()
    build_steps = workflow["jobs"]["build"]["steps"]
    upload_step = _find_step(build_steps, uses_prefix="actions/upload-artifact@")
    expected_artifact_name = upload_step["with"]["name"]

    publish = workflow["jobs"]["publish"]
    needs = publish.get("needs")
    assert needs == "build" or (isinstance(needs, list) and "build" in needs)

    steps = publish["steps"]
    download_step = _find_step(steps, uses_prefix="actions/download-artifact@")
    assert download_step is not None
    assert download_step.get("with", {}).get("name") == expected_artifact_name

    verify_step = _find_step(steps, run_contains="sha256sum -c SHA256SUMS.txt")
    assert verify_step is not None

    attest_step = _find_step(steps, uses_prefix="actions/attest-build-provenance@")
    assert attest_step is not None
    subject_path = str(attest_step.get("with", {}).get("subject-path", ""))
    assert "dist/*.whl" in subject_path
    assert "dist/*.tar.gz" in subject_path

    release_step = _find_step(steps, run_contains="gh release create")
    assert release_step is not None
    release_run = release_step["run"]
    assert "dist/*.whl" in release_run
    assert "dist/*.tar.gz" in release_run
    assert "dist/SHA256SUMS.txt" in release_run
    assert '--notes-file "docs/release-$VERSION.md"' in release_run

    # Ordering: download -> verify checksums -> attest provenance -> release.
    assert (
        steps.index(download_step)
        < steps.index(verify_step)
        < steps.index(attest_step)
        < steps.index(release_step)
    )


def test_agents_md_documents_local_wheel_build_and_distribution_test():
    text = AGENTS_MD.read_text(encoding="utf-8")
    assert "tests/test_cli_distribution.py" in text
    assert "python -m build" in text
