# -*- coding: utf-8 -*-
"""Focused contract tests for the read-only installed-product doctor."""
from __future__ import annotations

import io
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from _runtime_client import runtime_scripts_on_path

runtime_scripts_on_path()

import cli  # noqa: E402
import doctor  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[1]


def _invoke(*argv: str) -> tuple[int, dict, str, str]:
    stdout = io.StringIO()
    stderr = io.StringIO()
    with patch("sys.stdout", stdout), patch("sys.stderr", stderr):
        code = cli.main(list(argv))
    payload = json.loads(stdout.getvalue())
    return code, payload, stdout.getvalue(), stderr.getvalue()


def _argparse_failure(*argv: str) -> tuple[int, str, str]:
    stdout = io.StringIO()
    stderr = io.StringIO()
    with patch("sys.stdout", stdout), patch("sys.stderr", stderr):
        with pytest.raises(SystemExit) as excinfo:
            cli.main(list(argv))
    return int(excinfo.value.code), stdout.getvalue(), stderr.getvalue()


def _engine_fixture(tmp_path: Path, *, probe_source: bytes | None = None) -> Path:
    root = tmp_path / "installed-engine"
    (root / "engine" / "scripts").mkdir(parents=True)
    (root / "pipeline" / "scripts").mkdir(parents=True)
    (root / "modules" / "style").mkdir(parents=True)
    (root / "engine" / "scripts" / "form_inspect.py").write_text(
        "# marker", encoding="utf-8"
    )
    payload = {
        "schema": doctor.PROBE_SCHEMA,
        "platform": sys.platform,
        "render": {
            "hancom_com": False,
            "soffice": False,
            "renderers": [],
            "pdf_capable": False,
        },
        "modules": {"enabled": ["style"]},
        "backends": "unconfigured",
    }
    source = probe_source or (
        "import json\n"
        f"print(json.dumps({payload!r}, separators=(',', ':')))\n"
    ).encode("utf-8")
    (root / "engine" / "scripts" / "probe.py").write_bytes(source)
    (root / "pipeline" / "scripts" / "module_registry.py").write_text(
        "# marker", encoding="utf-8"
    )
    (root / "pipeline" / "scripts" / "privacy_scan.py").write_text(
        "# marker", encoding="utf-8"
    )
    (root / "pyproject.toml").write_text(
        "[project]\nname='rigorloom'\nversion='0.17.0'\n", encoding="utf-8"
    )
    (root / "modules" / "enabled.yaml").write_text(
        f"schema: {doctor.ENABLED_SCHEMA}\nenabled: [style]\n", encoding="utf-8"
    )
    (root / "modules" / "style" / "module.yaml").write_text(
        "schema: rigorloom-module/v1\n", encoding="utf-8"
    )
    return root


def _check(payload: dict, check_id: str) -> dict:
    return next(row for row in payload["result"]["checks"] if row["id"] == check_id)


def test_wheel_only_no_root_is_successful_and_leaks_no_checkout_path(tmp_path):
    site = tmp_path / "site"
    package = site / "rigorloom_runtime"
    shutil.copytree(
        REPO_ROOT / "runtime" / "scripts",
        package,
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
    )
    environment = dict(os.environ)
    for key in ("PYTHONHOME", "PYTHONSTARTUP", doctor.CHILD_PYTHON_ENV):
        environment.pop(key, None)
    environment["PYTHONPATH"] = str(site)
    environment["PYTHONIOENCODING"] = "utf-8"
    environment["PYTHONUTF8"] = "1"
    completed = subprocess.run(
        [
            sys.executable,
            "-c",
            "from rigorloom_runtime.cli import main; raise SystemExit(main(['doctor']))",
        ],
        cwd=str(tmp_path),
        env=environment,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        timeout=60,
    )
    code = completed.returncode
    stdout = completed.stdout
    payload = json.loads(stdout)

    assert code == 0
    assert payload["ok"] is True
    assert payload["command"] == "doctor"
    assert payload["result"]["schema"] == doctor.DOCTOR_SCHEMA
    assert payload["result"]["requiredPassed"] is True
    engine = _check(payload, "engine")
    assert engine["state"] == "unavailable"
    assert engine["required"] is False
    assert engine["reason"]["code"] == "engine_root_not_configured"
    assert str(REPO_ROOT) not in stdout
    decoded, end = json.JSONDecoder().raw_decode(stdout)
    assert decoded == payload
    assert stdout[end:].strip() == ""


def test_recognized_installed_engine_reports_modules_and_observed_render(tmp_path):
    engine_root = _engine_fixture(tmp_path)

    code, payload, _stdout, _stderr = _invoke(
        "doctor", "--engine-root", str(engine_root)
    )

    assert code == 0
    assert payload["result"]["requiredPassed"] is True
    engine = _check(payload, "engine")
    assert engine["state"] == "pass"
    assert all(engine["facts"]["markers"].values())
    assert engine["facts"]["enabledModules"] == ["style"]
    assert engine["facts"]["enabledState"] == "configured"
    assert engine["facts"]["probeSchema"] == doctor.PROBE_SCHEMA
    assert engine["facts"]["render"]["hancom_com"] is False
    assert engine["facts"]["render"]["pdf_capable"] is False


def test_missing_engine_marker_is_typed_required_failure(tmp_path):
    engine_root = _engine_fixture(tmp_path)
    (engine_root / "pipeline" / "scripts" / "privacy_scan.py").unlink()

    code, payload, _stdout, _stderr = _invoke(
        "doctor", "--engine-root", str(engine_root)
    )

    assert code == 3
    assert payload["ok"] is False
    assert payload["result"]["requiredPassed"] is False
    engine = _check(payload, "engine")
    assert engine["state"] == "fail"
    assert engine["reason"]["code"] == "engine_markers_missing"
    assert engine["facts"]["markers"]["pipeline/scripts/privacy_scan.py"] is False


def test_doctor_usage_error_is_exit_two_and_one_json_document():
    code, payload, stdout, stderr = _invoke("doctor", "--engine-root")

    assert code == 2
    assert payload["ok"] is False
    assert payload["command"] == "doctor"
    assert payload["error"]["code"] == "invalid_params"
    assert "expected one argument" in stderr
    decoded, end = json.JSONDecoder().raw_decode(stdout)
    assert decoded == payload
    assert stdout[end:].strip() == ""


@pytest.mark.parametrize(
    ("argv", "diagnostic"),
    [
        (("capabilities", "doctor"), "unrecognized arguments: doctor"),
        (("--root", "doctor"), "required: command"),
        (
            ("install", "--engine-root", "doctor"),
            "required: --bundles-dir",
        ),
    ],
)
def test_non_doctor_parse_failures_are_not_mislabeled(argv, diagnostic):
    code, stdout, stderr = _argparse_failure(*argv)

    assert code == 2
    assert stdout == ""
    assert diagnostic in stderr
    assert '"command": "doctor"' not in stdout


def test_doctor_bogus_argument_is_typed_usage_and_one_json_document():
    code, payload, stdout, stderr = _invoke("doctor", "--bogus")

    assert code == 2
    assert payload["ok"] is False
    assert payload["command"] == "doctor"
    assert payload["error"]["code"] == "invalid_params"
    assert "unrecognized arguments: --bogus" in stderr
    decoded, end = json.JSONDecoder().raw_decode(stdout)
    assert decoded == payload
    assert stdout[end:].strip() == ""


@pytest.mark.parametrize("equals_form", [False, True])
def test_global_options_reach_doctor_without_creating_runtime_root(
    tmp_path, equals_form
):
    runtime_root = tmp_path / "must-not-be-created"
    engine_root = tmp_path / "missing-engine"
    argv = (
        [
            f"--root={runtime_root}",
            f"--engine-root={engine_root}",
            "doctor",
        ]
        if equals_form
        else [
            "--root", str(runtime_root),
            "--engine-root", str(engine_root),
            "doctor",
        ]
    )

    code, payload, _stdout, _stderr = _invoke(*argv)

    assert code == 3
    assert payload["command"] == "doctor"
    assert _check(payload, "engine")["reason"]["code"] == "engine_markers_missing"
    assert not runtime_root.exists()


def test_malformed_utf8_probe_output_is_typed_failure(tmp_path):
    source = (
        b"import sys\n"
        b"sys.stdout.buffer.write(b'{\"schema\":\"rigorloom-capability-probe/v1\","
        b"\"render\":\\xff}')\n"
    )
    engine_root = _engine_fixture(tmp_path, probe_source=source)

    code, payload, stdout, _stderr = _invoke(
        "doctor", "--engine-root", str(engine_root)
    )

    assert code == 3
    assert payload["ok"] is False
    engine = _check(payload, "engine")
    assert engine["reason"]["code"] == "engine_probe_output_invalid"
    assert "\ufffd" in engine["reason"]["message"]
    assert "internal_error" not in stdout


def test_broken_child_python_is_typed_required_failure(tmp_path):
    missing = tmp_path / "missing-python.exe"
    with patch.dict(os.environ, {doctor.CHILD_PYTHON_ENV: str(missing)}):
        code, payload, _stdout, _stderr = _invoke("doctor")

    assert code == 3
    child = _check(payload, "child_python")
    assert child["required"] is True
    assert child["state"] == "fail"
    assert child["reason"]["code"] == "child_python_not_executable"


def test_runtime_interpreter_floor_is_required():
    supported = doctor._runtime_python_check((3, 10, 0))
    unsupported = doctor._runtime_python_check((3, 9, 18))

    assert supported["state"] == "pass"
    assert unsupported["state"] == "fail"
    assert unsupported["required"] is True
    assert unsupported["reason"]["code"] == "python_version_unsupported"


def test_builder_absence_is_informational_not_consumer_failure():
    row = doctor._builder_check({
        "setuptools": "69.5.1",
        "wheel": None,
    })

    assert row["required"] is False
    assert row["state"] == "unavailable"
    assert row["reason"]["code"] == "wheel_toolchain_unavailable"


def test_doctor_spawns_only_python_facts_and_installed_probe(tmp_path):
    engine_root = _engine_fixture(tmp_path)
    calls: list[list[str]] = []
    child_payload = {
        "schema": "rigorloom-child-python/v1",
        "version": [3, 12, 0],
        "implementation": "cpython",
        "setuptools": None,
        "wheel": None,
    }
    probe_payload = {
        "schema": doctor.PROBE_SCHEMA,
        "render": {"hancom_com": False, "renderers": [], "pdf_capable": False},
    }

    def fake_run(argv, **_kwargs):
        command = [str(item) for item in argv]
        calls.append(command)
        payload = child_payload if "-c" in command else probe_payload
        return SimpleNamespace(
            returncode=0,
            stdout=json.dumps(payload).encode("utf-8"),
            stderr=b"",
        )

    with patch("doctor.subprocess.run", side_effect=fake_run):
        result, code = doctor.run_doctor(str(engine_root), environ={})

    assert code == 0
    assert result["requiredPassed"] is True
    assert len(calls) == 2
    assert calls[0][1] == "-c"
    assert Path(calls[1][1]).resolve() == (
        engine_root / "engine" / "scripts" / "probe.py"
    ).resolve()
    assert calls[1][2] == "--json"
    flattened = "\n".join(" ".join(call) for call in calls).lower()
    for forbidden in (
        "com_backend", "hwpframe", "pyhwpx", "soffice",
        "render_probe", "win32com",
    ):
        assert forbidden not in flattened


def _assert_remediation_shape(rem: dict) -> None:
    assert isinstance(rem, dict)
    assert set(rem) == {"summary", "commands", "env", "docs"}
    assert isinstance(rem["summary"], str) and rem["summary"]
    assert isinstance(rem["commands"], list)
    assert isinstance(rem["env"], dict)
    assert isinstance(rem["docs"], list)


def test_default_core_profile_includes_federated_checks_and_remediation():
    with patch.dict(os.environ, {}, clear=False):
        os.environ.pop("RIGORLOOM_HWP_ENGINE", None)
        code, payload, stdout, _stderr = _invoke("doctor")

    assert code == 0
    assert payload["ok"] is True
    result = payload["result"]
    assert result["schema"] == doctor.DOCTOR_SCHEMA
    assert result["profile"] == "core"
    assert result["requiredPassed"] is True

    by_id = {row["id"]: row for row in result["checks"]}
    assert list(by_id) == [
        "runtime_python",
        "child_python",
        "wheel_builder",
        "engine",
        "hwp_engine",
        "hancom_fonts",
        "optional_extras",
        "mcp_server",
    ]
    assert by_id["hwp_engine"]["required"] is False
    assert by_id["hwp_engine"]["state"] == "unavailable"
    _assert_remediation_shape(by_id["hwp_engine"]["remediation"])
    assert "RIGORLOOM_HWP_ENGINE" in by_id["hwp_engine"]["remediation"]["env"]

    assert by_id["mcp_server"]["required"] is False
    assert by_id["mcp_server"]["state"] == "pass"
    assert by_id["mcp_server"]["facts"]["toolCount"] > 0
    assert by_id["mcp_server"]["facts"]["cwdFallbackStatus"] in (
        "usable", "refused_home_or_root"
    )
    assert str(REPO_ROOT) not in stdout

    for row in result["checks"]:
        if row["state"] != "pass":
            _assert_remediation_shape(row["remediation"])


def test_profile_full_exits_three_when_hwp_engine_unset():
    with patch.dict(os.environ, {}, clear=False):
        os.environ.pop("RIGORLOOM_HWP_ENGINE", None)
        code, payload, _stdout, _stderr = _invoke("doctor", "--profile", "full")

    assert code == 3
    assert payload["ok"] is False
    assert payload["result"]["profile"] == "full"
    assert payload["result"]["requiredPassed"] is False
    hwp = _check(payload, "hwp_engine")
    assert hwp["required"] is True
    assert hwp["state"] == "fail"
    _assert_remediation_shape(hwp["remediation"])


def test_profile_full_exits_three_when_batang_missing(tmp_path):
    fake_kit = tmp_path / "fake-hwp-engine"
    fake_kit.mkdir()
    (fake_kit / "kit_api.py").write_text(
        "import json, sys\n"
        "print(json.dumps({\n"
        "  'api': 1, 'ok': True, 'backend': 'python', 'fn': 'doctor',\n"
        "  'schema': 'hwp-engine-doctor/v1', 'ready': False,\n"
        "  'checks': [\n"
        "    {'id': 'hancom_fonts', 'required': True, 'state': 'fail',\n"
        "     'facts': {'faces': {'함초롬바탕': 'missing', '함초롬돋움': 'missing'},\n"
        "               'hnc_font_dirs': ['/home/secret/fonts'], 'hnc_font_dirs_configured': True},\n"
        "     'reason': {'code': 'hancom_fonts_missing', 'message': 'Missing 함초롬바탕'},\n"
        "     'remediation': {'summary': 'Install fonts', 'commands': ['fc-cache -f'],\n"
        "                     'env': {'HNC_FONT_DIRS': '/path/to/fonts'}, 'docs': ['FONTS.md']}},\n"
        "    {'id': 'pypdfium2', 'required': False, 'state': 'unavailable',\n"
        "     'facts': {'package': 'pypdfium2', 'available': False},\n"
        "     'remediation': {'summary': 'Install pypdfium2', 'commands': ['pip install pypdfium2'],\n"
        "                     'env': {}, 'docs': ['PACKAGE.md']}},\n"
        "    {'id': 'eqn', 'required': False, 'state': 'unavailable',\n"
        "     'facts': {'env': 'HNC_EQN_PATH', 'available': False},\n"
        "     'remediation': {'summary': 'Set HNC_EQN_PATH', 'commands': [],\n"
        "                     'env': {'HNC_EQN_PATH': '/path/to/eqn.py'}, 'docs': ['PACKAGE.md']}},\n"
        "    {'id': 'node_rhwp', 'required': False, 'state': 'pass',\n"
        "     'facts': {'node': True, 'rhwp_tool': True, 'available': True}},\n"
        "    {'id': 'pdftoppm', 'required': False, 'state': 'pass',\n"
        "     'facts': {'available': True}}\n"
        "  ]\n"
        "}, ensure_ascii=False))\n",
        encoding="utf-8",
    )

    with patch.dict(os.environ, {"RIGORLOOM_HWP_ENGINE": str(fake_kit)}, clear=False):
        code, payload, stdout, _stderr = _invoke("doctor", "--profile", "full")

    assert code == 3
    assert payload["ok"] is False
    assert payload["result"]["requiredPassed"] is False
    assert "kit_api" not in sys.modules
    assert "/home/secret/fonts" not in stdout
    assert str(fake_kit) not in stdout

    hwp = _check(payload, "hwp_engine")
    assert hwp["state"] == "pass"
    child_by_id = {c["id"]: c for c in hwp["facts"]["checks"]}
    assert "HNC_FONT_DIRS" in child_by_id["hancom_fonts"]["remediation"]["env"]
    assert child_by_id["eqn"]["facts"]["env"] == "HNC_EQN_PATH"
    assert child_by_id["node_rhwp"]["facts"]["node"] is True
    assert child_by_id["pdftoppm"]["facts"]["available"] is True
    assert child_by_id["pypdfium2"]["facts"]["package"] == "pypdfium2"

    fonts = _check(payload, "hancom_fonts")
    assert fonts["required"] is True
    assert fonts["state"] == "fail"
    assert fonts["facts"]["source"] == "hwp_engine"
    assert fonts["facts"]["faces"]["함초롬바탕"] == "missing"


def test_profile_mcp_marks_mcp_server_required():
    with patch.dict(os.environ, {}, clear=False):
        os.environ.pop("RIGORLOOM_HWP_ENGINE", None)
        code, payload, _stdout, _stderr = _invoke("doctor", "--profile", "mcp")

    assert code == 0
    assert payload["result"]["profile"] == "mcp"
    assert payload["result"]["requiredPassed"] is True
    mcp = _check(payload, "mcp_server")
    assert mcp["required"] is True
    assert mcp["state"] == "pass"
    assert _check(payload, "hwp_engine")["required"] is False
    assert _check(payload, "hancom_fonts")["required"] is False


def test_optional_extras_reports_missing_and_remediation():
    row = doctor._optional_extras_check({
        "extras": {
            "python-docx": None,
            "pillow": "10.4.0",
            "pymupdf": None,
            "pyyaml": "6.0.2",
        }
    })
    assert row["required"] is False
    assert row["state"] == "unavailable"
    assert row["facts"]["installed"] == {"pillow": "10.4.0", "pyyaml": "6.0.2"}
    assert row["facts"]["missing"] == ["python-docx", "pymupdf"]
    _assert_remediation_shape(row["remediation"])
    assert 'pip install "rigorloom[docx]"' in row["remediation"]["commands"]
    assert 'pip install "rigorloom[engine]"' in row["remediation"]["commands"]

