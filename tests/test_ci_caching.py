"""Contract tests for GitHub Actions caching in ci.yml and desktop-native.yml."""

from __future__ import annotations

from pathlib import Path

import yaml


ROOT = Path(__file__).resolve().parents[1]
CI_WORKFLOW = ROOT / ".github" / "workflows" / "ci.yml"
DESKTOP_NATIVE_WORKFLOW = ROOT / ".github" / "workflows" / "desktop-native.yml"


def _load_workflow(path: Path) -> dict:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    # PyYAML 1.1 parses bare `on:` keys as boolean True.
    if True in data and "on" not in data:
        data["on"] = data.pop(True)
    return data


def test_desktop_native_uses_rust_cache_for_src_tauri():
    workflow = _load_workflow(DESKTOP_NATIVE_WORKFLOW)

    assert "push" in workflow["on"]
    assert "pull_request" in workflow["on"]
    assert "workflow_dispatch" in workflow["on"]
    assert "concurrency" in workflow

    job = workflow["jobs"]["cargo"]
    assert job["runs-on"] == "windows-latest"
    steps = job["steps"]

    rust_cache_idx = next(
        (i for i, s in enumerate(steps) if s.get("uses") == "Swatinem/rust-cache@v2"),
        None,
    )
    cargo_check_idx = next(
        (i for i, s in enumerate(steps) if "cargo check --locked" in str(s.get("run", ""))),
        None,
    )
    cargo_test_idx = next(
        (i for i, s in enumerate(steps) if "cargo test --locked" in str(s.get("run", ""))),
        None,
    )

    assert rust_cache_idx is not None, "Swatinem/rust-cache@v2 step missing"
    assert cargo_check_idx is not None, "cargo check --locked step missing"
    assert cargo_test_idx is not None, "cargo test --locked step missing"
    assert rust_cache_idx < cargo_check_idx < cargo_test_idx

    rust_cache_with = steps[rust_cache_idx].get("with", {})
    assert rust_cache_with.get("workspaces") == "desktop/src-tauri"
    assert (ROOT / "desktop" / "src-tauri" / "Cargo.lock").is_file()


def test_ci_test_job_enables_pip_cache_and_privacy_scan_does_not():
    workflow = _load_workflow(CI_WORKFLOW)

    # privacy-scan installs no Python packages and must not enable pip caching.
    privacy_steps = workflow["jobs"]["privacy-scan"]["steps"]
    privacy_py = next(
        s for s in privacy_steps if s.get("uses") == "actions/setup-python@v5"
    )
    assert "cache" not in privacy_py.get("with", {})

    # test job enables pip caching across all 4 matrix cells.
    test_job = workflow["jobs"]["test"]
    matrix = test_job["strategy"]["matrix"]
    assert set(matrix["os"]) == {"ubuntu-latest", "windows-latest"}
    assert set(matrix["module-set"]) == {"core-only", "all-modules"}

    test_steps = test_job["steps"]
    test_py = next(
        s for s in test_steps if s.get("uses") == "actions/setup-python@v5"
    )
    py_with = test_py.get("with", {})
    assert py_with.get("cache") == "pip"

    dep_paths = [
        line.strip()
        for line in str(py_with.get("cache-dependency-path", "")).splitlines()
        if line.strip()
    ]
    assert "pyproject.toml" in dep_paths
    assert ".github/workflows/ci.yml" in dep_paths
    for rel_path in dep_paths:
        assert (ROOT / rel_path).is_file(), f"cache-dependency-path missing: {rel_path}"


def test_ci_test_job_caches_playwright_browsers_and_preserves_browser_guardrail():
    workflow = _load_workflow(CI_WORKFLOW)
    steps = workflow["jobs"]["test"]["steps"]

    install_pw_idx = next(
        (
            i
            for i, s in enumerate(steps)
            if "pip install playwright" in str(s.get("run", ""))
        ),
        None,
    )
    cache_pw_idx = next(
        (
            i
            for i, s in enumerate(steps)
            if s.get("uses") == "actions/cache@v4"
            and "~/.cache/ms-playwright" in str(s.get("with", {}).get("path", ""))
        ),
        None,
    )
    hit_deps_idx = next(
        (
            i
            for i, s in enumerate(steps)
            if "playwright install-deps chromium" in str(s.get("run", ""))
        ),
        None,
    )
    miss_install_idx = next(
        (
            i
            for i, s in enumerate(steps)
            if "playwright install --with-deps chromium" in str(s.get("run", ""))
        ),
        None,
    )
    pytest_idx = next(
        (
            i
            for i, s in enumerate(steps)
            if "python -m pytest -q" in str(s.get("run", ""))
            and "RL_REQUIRE_BROWSER" in s.get("env", {})
        ),
        None,
    )

    assert install_pw_idx is not None
    assert cache_pw_idx is not None
    assert hit_deps_idx is not None
    assert miss_install_idx is not None
    assert pytest_idx is not None
    assert install_pw_idx < cache_pw_idx < hit_deps_idx < pytest_idx
    assert cache_pw_idx < miss_install_idx < pytest_idx

    install_step = steps[install_pw_idx]
    pw_step_id = install_step.get("id")
    assert pw_step_id
    assert "GITHUB_OUTPUT" in install_step["run"]
    assert install_step.get("if") == "runner.os == 'Linux'"

    cache_step = steps[cache_pw_idx]
    cache_step_id = cache_step.get("id")
    assert cache_step_id
    assert cache_step.get("if") == "runner.os == 'Linux'"
    cache_key = str(cache_step["with"]["key"])
    assert "runner.os" in cache_key
    assert f"steps.{pw_step_id}.outputs.version" in cache_key

    hit_step = steps[hit_deps_idx]
    assert f"steps.{cache_step_id}.outputs.cache-hit == 'true'" in str(hit_step.get("if", ""))
    assert "runner.os == 'Linux'" in str(hit_step.get("if", ""))

    miss_step = steps[miss_install_idx]
    assert f"steps.{cache_step_id}.outputs.cache-hit != 'true'" in str(miss_step.get("if", ""))
    assert "runner.os == 'Linux'" in str(miss_step.get("if", ""))

    pytest_step = steps[pytest_idx]
    assert "runner.os == 'Linux'" in str(pytest_step["env"]["RL_REQUIRE_BROWSER"])
    assert "'1'" in str(pytest_step["env"]["RL_REQUIRE_BROWSER"])
