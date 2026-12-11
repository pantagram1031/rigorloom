"""Contract tests for .github/workflows/release.yml and release build docs."""

from __future__ import annotations

from pathlib import Path
import re

import yaml


ROOT = Path(__file__).resolve().parents[1]
RELEASE_WORKFLOW = ROOT / ".github" / "workflows" / "release.yml"
AGENTS_MD = ROOT / "AGENTS.md"


def _load_workflow() -> dict:
    data = yaml.safe_load(RELEASE_WORKFLOW.read_text(encoding="utf-8"))
    # PyYAML parses bare YAML 1.1 `on:` keys as boolean True.
    if True in data and "on" not in data:
        data["on"] = data.pop(True)
    return data


def _find_step(steps: list[dict], *, uses_prefix: str | None = None,
               run_contains: str | None = None) -> dict | None:
    for step in steps:
        if uses_prefix and str(step.get("uses", "")).startswith(uses_prefix):
            return step
        if run_contains and run_contains in str(step.get("run", "")):
            return step
    return None


def test_workflow_permissions_are_least_privilege():
    workflow = _load_workflow()
    assert workflow.get("permissions") == {"contents": "read"}, (
        "release.yml must declare top-level permissions: {contents: read}"
    )

    jobs = workflow["jobs"]
    assert "build" in jobs and "publish" in jobs

    build_perms = jobs["build"].get("permissions")
    if build_perms is not None:
        assert all(val == "read" or val == "none" for val in build_perms.values()), (
            f"build job must not request write permissions: {build_perms}"
        )

    assert jobs["publish"].get("permissions") == {
        "contents": "write",
        "id-token": "write",
        "attestations": "write",
    }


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


def test_workflow_concurrency_serializes_per_version():
    workflow = _load_workflow()
    concurrency = workflow.get("concurrency")
    assert isinstance(concurrency, dict), (
        "release.yml must declare a top-level concurrency block"
    )
    assert concurrency.get("group") == "release-${{ inputs.version }}", (
        "concurrency.group must scope runs per release version"
    )
    assert concurrency.get("cancel-in-progress") is False, (
        "concurrency.cancel-in-progress must be false so active publishes are not aborted"
    )


def test_check_inputs_requires_git_ls_remote_exit_code_2():
    workflow = _load_workflow()
    steps = workflow["jobs"]["build"]["steps"]
    check_step = _find_step(steps, run_contains="git merge-base --is-ancestor")
    assert check_step is not None
    check_run = check_step["run"]

    assert not re.search(r"\bif\s+git\s+ls-remote\b", check_run), (
        "git ls-remote must not be run inside an if condition, which masks remote errors"
    )
    assert re.search(
        r'set \+e\s+git ls-remote --exit-code --tags origin "refs/tags/\$VERSION"[^\n]*\n\s*(\w+)=\$\?\s+set -e',
        check_run,
    ), "Check inputs must capture git ls-remote exit code between set +e and set -e"

    match = re.search(r"(\w+)=\$\?", check_run)
    assert match is not None
    rc_var = match.group(1)
    assert re.search(rf'if\s+\[\s*"\${rc_var}"\s+-eq\s+0\s*\]', check_run), (
        "Check inputs must fail when git ls-remote exits 0 (tag already exists)"
    )
    assert re.search(rf'elif\s+\[\s*"\${rc_var}"\s+-ne\s+2\s*\]', check_run), (
        "Check inputs must fail when git ls-remote exits with any code other than 2"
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
