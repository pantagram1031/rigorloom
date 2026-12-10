#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Read-only installed-product diagnostics for the Runtime CLI."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

try:
    from . import rt_font_install, rt_kit
    from .rt_codes import CHILD_PYTHON_ENV, EXIT_OK, EXIT_REFUSED
    from .rt_engine import child_env
except ImportError:
    import rt_font_install
    import rt_kit
    from rt_codes import CHILD_PYTHON_ENV, EXIT_OK, EXIT_REFUSED
    from rt_engine import child_env

DOCTOR_SCHEMA = "rigorloom-doctor/v1"
PROBE_SCHEMA = "rigorloom-capability-probe/v1"
ENABLED_SCHEMA = "rigorloom-enabled-modules/v1"
VALID_PROFILES = ("core", "full", "mcp")
DEFAULT_PROFILE = "core"
MIN_PYTHON = (3, 10)
PROBE_TIMEOUT_SECONDS = 30
MAX_DIAGNOSTIC_CHARS = 1000
HANCOM_FACES = ("함초롬바탕", "함초롬돋움")
OPTIONAL_EXTRAS = (
    ("python-docx", "docx"),
    ("pillow", "engine"),
    ("pymupdf", "engine"),
    ("pyyaml", "engine"),
)

ENGINE_MARKERS = (
    "engine/scripts/form_inspect.py",
    "engine/scripts/probe.py",
    "pipeline/scripts/module_registry.py",
    "pipeline/scripts/privacy_scan.py",
    "pyproject.toml",
)

_CHILD_FACTS_CODE = r"""
import importlib.metadata as metadata
import json
import sys

def version(name):
    try:
        return metadata.version(name)
    except metadata.PackageNotFoundError:
        return None

print(json.dumps({
    "schema": "rigorloom-child-python/v1",
    "version": list(sys.version_info[:3]),
    "implementation": sys.implementation.name,
    "setuptools": version("setuptools"),
    "wheel": version("wheel"),
    "extras": {
        "python-docx": version("python-docx"),
        "pillow": version("pillow"),
        "pymupdf": version("pymupdf"),
        "pyyaml": version("pyyaml"),
    },
}, separators=(",", ":")))
"""


def _reason(code: str, message: str) -> dict[str, str]:
    return {"code": code, "message": message}


def _remediation(
    summary: str,
    *,
    commands: list[str] | None = None,
    env: dict[str, str] | None = None,
    docs: list[str] | None = None,
) -> dict[str, Any]:
    return {
        "summary": summary,
        "commands": list(commands or []),
        "env": dict(env or {}),
        "docs": list(docs or []),
    }


def _check(
    check_id: str,
    *,
    required: bool,
    state: str,
    facts: dict[str, Any] | None = None,
    reason: dict[str, str] | None = None,
    remediation: dict[str, Any] | None = None,
) -> dict[str, Any]:
    row: dict[str, Any] = {
        "id": check_id,
        "required": required,
        "state": state,
    }
    if facts is not None:
        row["facts"] = facts
    if reason is not None:
        row["reason"] = reason
    if remediation is not None:
        row["remediation"] = remediation
    return row


def _decode(value: bytes | str | None) -> str:
    if value is None:
        return ""
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return str(value)


def _version_tuple(value: str | None) -> tuple[int, ...]:
    if not value:
        return ()
    numbers = re.findall(r"\d+", value)
    return tuple(int(part) for part in numbers[:3])


def _runtime_python_check(
    version: tuple[int, int, int] | None = None,
) -> dict[str, Any]:
    actual = version or tuple(sys.version_info[:3])
    compatible = actual >= MIN_PYTHON
    return _check(
        "runtime_python",
        required=True,
        state="pass" if compatible else "fail",
        facts={"version": list(actual), "requires": ">=3.10"},
        reason=None if compatible else _reason(
            "python_version_unsupported",
            f"Rigorloom requires Python >=3.10; running {'.'.join(map(str, actual))}.",
        ),
        remediation=None if compatible else _remediation(
            "Run Rigorloom with Python 3.10 or newer.",
            commands=["python3 --version"],
            docs=["README.md"],
        ),
    )


def _resolve_child_python(environ: dict[str, str]) -> tuple[dict[str, Any], Path | None]:
    override = (environ.get(CHILD_PYTHON_ENV) or "").strip()
    configured = override or sys.executable
    source = "override" if override else "sys.executable"
    expanded = os.path.expanduser(configured)
    candidate = Path(expanded)
    if candidate.is_absolute() or candidate.parent != Path("."):
        resolved_text = str(candidate.resolve())
    else:
        resolved_text = shutil.which(expanded, path=environ.get("PATH")) or ""
    if not resolved_text:
        return _check(
            "child_python",
            required=True,
            state="fail",
            facts={"configured": configured, "source": source, "env": CHILD_PYTHON_ENV},
            reason=_reason(
                "child_python_unresolved",
                f"{CHILD_PYTHON_ENV if override else 'sys.executable'} did not resolve to an executable.",
            ),
            remediation=_remediation(
                f"Point {CHILD_PYTHON_ENV} to a valid Python >=3.10 executable or unset it.",
                commands=[f"unset {CHILD_PYTHON_ENV}"],
                env={CHILD_PYTHON_ENV: "/path/to/python3"},
                docs=["README.md"],
            ),
        ), None
    resolved = Path(resolved_text).resolve()
    if not resolved.is_file() or not os.access(resolved, os.X_OK):
        return _check(
            "child_python",
            required=True,
            state="fail",
            facts={
                "configured": configured,
                "resolved": str(resolved),
                "source": source,
                "env": CHILD_PYTHON_ENV,
            },
            reason=_reason(
                "child_python_not_executable",
                "The configured child Python is not an executable file.",
            ),
            remediation=_remediation(
                f"Point {CHILD_PYTHON_ENV} to an executable Python >=3.10 interpreter or unset it.",
                commands=[f"unset {CHILD_PYTHON_ENV}"],
                env={CHILD_PYTHON_ENV: "/path/to/python3"},
                docs=["README.md"],
            ),
        ), None
    return _check(
        "child_python",
        required=True,
        state="pending",
        facts={
            "configured": configured,
            "resolved": str(resolved),
            "source": source,
            "env": CHILD_PYTHON_ENV,
        },
    ), resolved


def _builder_check(payload: dict[str, Any] | None) -> dict[str, Any]:
    if payload is None:
        return _check(
            "wheel_builder",
            required=False,
            state="unavailable",
            reason=_reason(
                "child_probe_unavailable",
                "Builder availability could not be observed because child Python failed.",
            ),
            remediation=_remediation(
                "Fix the child_python check first, then install setuptools>=70.1 or wheel if building wheels locally.",
                commands=["pip install \"setuptools>=70.1\" wheel"],
                docs=["README.md"],
            ),
        )
    setuptools_version = payload.get("setuptools")
    wheel_version = payload.get("wheel")
    available = (
        _version_tuple(setuptools_version) >= (70, 1)
        or isinstance(wheel_version, str)
    )
    return _check(
        "wheel_builder",
        required=False,
        state="pass" if available else "unavailable",
        facts={
            "setuptools": setuptools_version,
            "wheel": wheel_version,
            "available": available,
            "consumerRequired": False,
        },
        reason=None if available else _reason(
            "wheel_toolchain_unavailable",
            "No offline wheel builder was found; consumer operation remains supported.",
        ),
        remediation=None if available else _remediation(
            "Install setuptools>=70.1 or wheel only if you need to build wheels locally.",
            commands=["pip install \"setuptools>=70.1\" wheel"],
            docs=["README.md"],
        ),
    )


def _probe_child_python(
    row: dict[str, Any],
    executable: Path | None,
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    if executable is None:
        return row, None
    child_remediation = _remediation(
        f"Configure {CHILD_PYTHON_ENV} to a working Python >=3.10 executable or unset it.",
        commands=[f"unset {CHILD_PYTHON_ENV}", "python3 --version"],
        env={CHILD_PYTHON_ENV: "/path/to/python3"},
        docs=["README.md"],
    )
    try:
        completed = subprocess.run(
            [str(executable), "-c", _CHILD_FACTS_CODE],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            env=child_env(),
            cwd=str(executable.parent),
            timeout=PROBE_TIMEOUT_SECONDS,
            check=False,
        )
    except subprocess.TimeoutExpired:
        row["state"] = "fail"
        row["reason"] = _reason(
            "child_python_timeout", "Child Python did not respond within 30 seconds."
        )
        row["remediation"] = child_remediation
        return row, None
    except (OSError, ValueError) as exc:
        row["state"] = "fail"
        row["reason"] = _reason("child_python_spawn_failed", f"Child Python could not start: {exc}")
        row["remediation"] = child_remediation
        return row, None

    stdout = _decode(completed.stdout)
    stderr = _decode(completed.stderr)
    if completed.returncode != 0:
        row["state"] = "fail"
        row["reason"] = _reason(
            "child_python_nonzero",
            f"Child Python exited {completed.returncode}: {(stderr or stdout)[:MAX_DIAGNOSTIC_CHARS]}",
        )
        row["remediation"] = child_remediation
        return row, None
    try:
        payload = json.loads(stdout)
    except (TypeError, ValueError):
        row["state"] = "fail"
        row["reason"] = _reason(
            "child_python_output_invalid",
            f"Child Python returned malformed UTF-8/JSON: {stdout[:MAX_DIAGNOSTIC_CHARS]}",
        )
        row["remediation"] = child_remediation
        return row, None
    version = payload.get("version") if isinstance(payload, dict) else None
    valid = (
        isinstance(payload, dict)
        and payload.get("schema") == "rigorloom-child-python/v1"
        and isinstance(version, list)
        and len(version) >= 2
        and all(isinstance(part, int) for part in version)
    )
    if not valid:
        row["state"] = "fail"
        row["reason"] = _reason(
            "child_python_output_invalid",
            "Child Python output did not match rigorloom-child-python/v1.",
        )
        row["remediation"] = child_remediation
        return row, None
    row["facts"].update({
        "version": version,
        "implementation": payload.get("implementation"),
    })
    if tuple(version) < MIN_PYTHON:
        row["state"] = "fail"
        row["reason"] = _reason(
            "child_python_version_unsupported",
            f"Engine children require Python >=3.10; configured child is {version}.",
        )
        row["remediation"] = child_remediation
        return row, payload
    row["state"] = "pass"
    return row, payload


def _read_enabled_modules(engine_root: Path) -> tuple[list[str] | None, dict[str, str] | None]:
    enabled_file = engine_root / "modules" / "enabled.yaml"
    if not enabled_file.is_file():
        return [], None
    try:
        text = enabled_file.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        return None, _reason("enabled_modules_unreadable", f"enabled.yaml is unreadable: {exc}")
    fields: dict[str, str] = {}
    for number, raw_line in enumerate(text.splitlines(), 1):
        line = raw_line.split("#", 1)[0].strip()
        if not line:
            continue
        key, separator, value = line.partition(":")
        key = key.strip()
        if not separator or key not in {"schema", "enabled"} or key in fields:
            return None, _reason(
                "enabled_modules_invalid",
                f"enabled.yaml line {number} is outside the supported installed schema.",
            )
        fields[key] = value.strip()
    if fields.get("schema") != ENABLED_SCHEMA:
        return None, _reason(
            "enabled_modules_invalid",
            f"enabled.yaml schema must be {ENABLED_SCHEMA}.",
        )
    raw_enabled = fields.get("enabled")
    if raw_enabled is None or not raw_enabled.startswith("[") or not raw_enabled.endswith("]"):
        return None, _reason(
            "enabled_modules_invalid", "enabled.yaml enabled must be an inline list."
        )
    body = raw_enabled[1:-1].strip()
    names = [] if not body else [part.strip() for part in body.split(",")]
    if (
        any(not re.fullmatch(r"[a-z][a-z0-9]*(?:-[a-z0-9]+)*", name) for name in names)
        or len(names) != len(set(names))
    ):
        return None, _reason(
            "enabled_modules_invalid",
            "enabled.yaml contains an invalid or duplicate module name.",
        )
    missing = [
        name for name in names
        if not (engine_root / "modules" / name / "module.yaml").is_file()
    ]
    if missing:
        return None, _reason(
            "enabled_module_missing",
            f"enabled module manifests are missing: {missing}.",
        )
    return names, None


def _engine_check(engine_root_value: str | None, child_python: Path | None) -> dict[str, Any]:
    if not engine_root_value:
        return _check(
            "engine",
            required=False,
            state="unavailable",
            reason=_reason(
                "engine_root_not_configured",
                "No --engine-root was configured; installed-engine checks were not run.",
            ),
            remediation=_remediation(
                "Pass --engine-root pointing to an installed Rigorloom engine root to verify engine modules and render probe.",
                commands=["rigorloom doctor --engine-root /path/to/rigorloom-engine"],
                docs=["README.md"],
            ),
        )
    engine_root = Path(engine_root_value).expanduser().resolve()
    marker_state = {
        relative: (engine_root / Path(relative)).is_file()
        for relative in ENGINE_MARKERS
    }
    missing = [relative for relative, present in marker_state.items() if not present]
    facts: dict[str, Any] = {
        "engineRoot": str(engine_root),
        "markers": marker_state,
    }
    engine_remediation = _remediation(
        "Reinstall or point --engine-root to a valid Rigorloom engine installation.",
        commands=["rigorloom doctor --engine-root /path/to/rigorloom-engine"],
        docs=["README.md"],
    )
    if missing:
        return _check(
            "engine",
            required=True,
            state="fail",
            facts=facts,
            reason=_reason(
                "engine_markers_missing",
                f"Configured engine root is not a recognized install; missing markers: {missing}.",
            ),
            remediation=engine_remediation,
        )
    enabled, enabled_error = _read_enabled_modules(engine_root)
    if enabled_error is not None:
        return _check(
            "engine",
            required=True,
            state="fail",
            facts=facts,
            reason=enabled_error,
            remediation=engine_remediation,
        )
    facts["enabledModules"] = enabled
    facts["enabledState"] = "configured" if enabled else "core-only"
    if child_python is None:
        return _check(
            "engine",
            required=True,
            state="fail",
            facts=facts,
            reason=_reason(
                "engine_probe_unavailable",
                "Installed probe could not run because child Python is unavailable.",
            ),
            remediation=engine_remediation,
        )

    environment = child_env()
    environment["RIGORLOOM_ROOT"] = str(engine_root)
    probe_path = engine_root / "engine" / "scripts" / "probe.py"
    try:
        completed = subprocess.run(
            [str(child_python), str(probe_path), "--json"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            env=environment,
            cwd=str(engine_root),
            timeout=PROBE_TIMEOUT_SECONDS,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return _check(
            "engine",
            required=True,
            state="fail",
            facts=facts,
            reason=_reason("engine_probe_timeout", "Installed probe timed out after 30 seconds."),
            remediation=engine_remediation,
        )
    except (OSError, ValueError) as exc:
        return _check(
            "engine",
            required=True,
            state="fail",
            facts=facts,
            reason=_reason("engine_probe_spawn_failed", f"Installed probe could not start: {exc}"),
            remediation=engine_remediation,
        )
    stdout = _decode(completed.stdout)
    stderr = _decode(completed.stderr)
    if completed.returncode != 0:
        return _check(
            "engine",
            required=True,
            state="fail",
            facts=facts,
            reason=_reason(
                "engine_probe_nonzero",
                f"Installed probe exited {completed.returncode}: {(stderr or stdout)[:MAX_DIAGNOSTIC_CHARS]}",
            ),
            remediation=engine_remediation,
        )
    try:
        payload = json.loads(stdout)
    except (TypeError, ValueError):
        return _check(
            "engine",
            required=True,
            state="fail",
            facts=facts,
            reason=_reason(
                "engine_probe_output_invalid",
                f"Installed probe returned malformed UTF-8/JSON: {stdout[:MAX_DIAGNOSTIC_CHARS]}",
            ),
            remediation=engine_remediation,
        )
    if (
        not isinstance(payload, dict)
        or payload.get("schema") != PROBE_SCHEMA
        or not isinstance(payload.get("render"), dict)
    ):
        return _check(
            "engine",
            required=True,
            state="fail",
            facts=facts,
            reason=_reason(
                "engine_probe_output_invalid",
                f"Installed probe must return {PROBE_SCHEMA} with a render object.",
            ),
            remediation=engine_remediation,
        )
    facts["probeSchema"] = payload["schema"]
    facts["render"] = payload["render"]
    return _check("engine", required=True, state="pass", facts=facts)


_PATH_TOKEN_RE = re.compile(
    r"(?:[A-Za-z]:\\[^\s\"']+)|(?:/(?:home|Users|root|tmp|var|opt|app|mnt|Volumes)/[^\s\"']+)"
)


def _sanitize_text(text: str) -> str:
    return _PATH_TOKEN_RE.sub("<path>", str(text))[:MAX_DIAGNOSTIC_CHARS]


def _sanitize_remediation(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    summary = raw.get("summary")
    if not isinstance(summary, str) or not summary.strip():
        return None
    commands = [
        _sanitize_text(c) for c in (raw.get("commands") or [])
        if isinstance(c, str) and c.strip()
    ]
    env_out: dict[str, str] = {}
    if isinstance(raw.get("env"), dict):
        for k, v in raw["env"].items():
            if isinstance(k, str) and isinstance(v, str):
                env_out[k] = _sanitize_text(v)
    docs = [
        str(d)[:128] for d in (raw.get("docs") or [])
        if isinstance(d, str) and d.strip()
    ]
    return _remediation(_sanitize_text(summary), commands=commands, env=env_out, docs=docs)


_DROPPED_ENGINE_FACT_KEYS = frozenset({"hnc_font_dirs", "path", "entry", "executable", "binary_path"})


def _sanitize_fact_value(value: Any) -> Any:
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        return _sanitize_text(value)
    if isinstance(value, list):
        return [_sanitize_fact_value(item) for item in value[:32]]
    if isinstance(value, dict):
        return {
            str(k): _sanitize_fact_value(v)
            for k, v in value.items()
            if str(k) not in _DROPPED_ENGINE_FACT_KEYS
        }
    return None


def _sanitize_engine_check(row: Any) -> dict[str, Any] | None:
    if not isinstance(row, dict):
        return None
    check_id = row.get("id")
    state = row.get("state")
    if not isinstance(check_id, str) or state not in ("pass", "fail", "unavailable"):
        return None
    out: dict[str, Any] = {
        "id": check_id[:64],
        "required": bool(row.get("required", False)),
        "state": state,
    }
    if isinstance(row.get("facts"), dict):
        out["facts"] = _sanitize_fact_value(row["facts"])
    if isinstance(row.get("reason"), dict):
        code = str(row["reason"].get("code", "unknown"))[:64]
        msg = _sanitize_text(str(row["reason"].get("message", "")))
        out["reason"] = _reason(code, msg)
    rem = _sanitize_remediation(row.get("remediation"))
    if rem is not None:
        out["remediation"] = rem
    return out


def _hwp_engine_check(
    environment: dict[str, str],
    *,
    required: bool,
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    found = rt_kit.detect(environment)
    configured = bool((environment.get(rt_kit.ENGINE_ENV) or "").strip())
    if not found["available"]:
        state = "fail" if required else "unavailable"
        return _check(
            "hwp_engine",
            required=required,
            state=state,
            facts={
                "configured": configured,
                "available": False,
                "env": rt_kit.ENGINE_ENV,
            },
            reason=_reason(found["reason"], found["message"]),
            remediation=_remediation(
                f"Set {rt_kit.ENGINE_ENV} to the directory containing {rt_kit.ENGINE_ENTRY} to enable HWP 5 conversion, layout, and PDF/PNG rendering.",
                commands=[f"export {rt_kit.ENGINE_ENV}=/path/to/hwp-engine"],
                env={rt_kit.ENGINE_ENV: "/path/to/hwp-engine"},
                docs=["README.md"],
            ),
        ), None

    resp = rt_kit.call("doctor", env=environment, timeout=PROBE_TIMEOUT_SECONDS)
    if not resp.get("ok"):
        err = resp.get("error") if isinstance(resp.get("error"), dict) else {}
        return _check(
            "hwp_engine",
            required=required,
            state="fail",
            facts={
                "configured": True,
                "available": True,
                "env": rt_kit.ENGINE_ENV,
                "error": {
                    "code": str(err.get("code", "capability_unavailable"))[:64],
                    "reason": str(err.get("reason", "engine_doctor_failed"))[:64],
                },
            },
            reason=_reason(
                str(err.get("reason", "engine_doctor_failed"))[:64],
                _sanitize_text(str(err.get("message", "HWP engine doctor call failed."))),
            ),
            remediation=_remediation(
                f"Verify {rt_kit.ENGINE_ENV} points to a compatible hwp-engine checkout with kit_api.py doctor.",
                commands=["python3 kit_api.py doctor --json"],
                env={rt_kit.ENGINE_ENV: "/path/to/hwp-engine"},
                docs=["README.md"],
            ),
        ), None

    raw_checks = resp.get("checks") if isinstance(resp.get("checks"), list) else []
    sanitized_checks = [
        item for item in (_sanitize_engine_check(c) for c in raw_checks)
        if item is not None
    ]
    child_by_id = {c["id"]: c for c in sanitized_checks}
    facts: dict[str, Any] = {
        "configured": True,
        "available": True,
        "env": rt_kit.ENGINE_ENV,
        "backend": resp.get("backend"),
        "schema": resp.get("schema"),
        "ready": bool(resp.get("ready", False)),
        "checks": sanitized_checks,
    }
    return _check("hwp_engine", required=required, state="pass", facts=facts), child_by_id


def _hancom_fonts_check(
    hwp_engine_checks: dict[str, Any] | None,
    *,
    required: bool,
) -> dict[str, Any]:
    engine_font_row = (hwp_engine_checks or {}).get("hancom_fonts")
    if isinstance(engine_font_row, dict) and isinstance(engine_font_row.get("facts"), dict):
        engine_facts = dict(engine_font_row["facts"])
        faces = engine_facts.get("faces") if isinstance(engine_facts.get("faces"), dict) else {}
        facts = dict(engine_facts)
        facts["source"] = "hwp_engine"
        facts["requiredFace"] = "함초롬바탕"
    else:
        faces = rt_font_install.installed_states(list(HANCOM_FACES))
        facts = {
            "source": "os_font_probe",
            "faces": faces,
            "requiredFace": "함초롬바탕",
        }

    batang_ok = faces.get("함초롬바탕") == "installed"
    dotum_ok = faces.get("함초롬돋움") == "installed"
    if batang_ok and dotum_ok:
        return _check("hancom_fonts", required=required, state="pass", facts=facts)

    missing = [face for face in HANCOM_FACES if faces.get(face) != "installed"]
    state = "fail" if required else "unavailable"
    rem = (
        engine_font_row.get("remediation")
        if isinstance(engine_font_row, dict) and isinstance(engine_font_row.get("remediation"), dict)
        else _remediation(
            "Install 함초롬바탕 and 함초롬돋움 fonts or set HNC_FONT_DIRS to a folder containing HANBatang*.ttf and HANDotum*.ttf.",
            commands=["mkdir -p ~/.fonts", "fc-cache -f"] if os.name != "nt" else [],
            env={"HNC_FONT_DIRS": "/path/to/hancom/fonts"},
            docs=["FONTS.md"],
        )
    )
    return _check(
        "hancom_fonts",
        required=required,
        state=state,
        facts=facts,
        reason=_reason(
            "hancom_fonts_missing",
            f"Missing Hancom font(s): {', '.join(missing)}.",
        ),
        remediation=rem,
    )


def _optional_extras_check(child_payload: dict[str, Any] | None) -> dict[str, Any]:
    if not isinstance(child_payload, dict) or not isinstance(child_payload.get("extras"), dict):
        return _check(
            "optional_extras",
            required=False,
            state="unavailable",
            facts={"available": False},
            reason=_reason(
                "child_probe_unavailable",
                "Optional Python extras could not be observed from child Python.",
            ),
            remediation=_remediation(
                "Install optional Rigorloom extras in the configured child Python environment.",
                commands=['pip install "rigorloom[docx,engine]"'],
                docs=["README.md"],
            ),
        )
    extras = child_payload["extras"]
    installed = {name: extras.get(name) for name, _ in OPTIONAL_EXTRAS if extras.get(name)}
    missing = [name for name, _ in OPTIONAL_EXTRAS if not extras.get(name)]
    missing_groups = sorted({group for name, group in OPTIONAL_EXTRAS if name in missing})
    facts = {
        "installed": installed,
        "missing": missing,
        "available": not missing,
    }
    if not missing:
        return _check("optional_extras", required=False, state="pass", facts=facts)
    install_cmds = [f'pip install "rigorloom[{group}]"' for group in missing_groups]
    return _check(
        "optional_extras",
        required=False,
        state="unavailable",
        facts=facts,
        reason=_reason(
            "optional_extras_missing",
            f"Optional Python extra(s) not installed in child Python: {', '.join(missing)}.",
        ),
        remediation=_remediation(
            "Install the missing optional extras for DOCX conversion and/or engine rendering.",
            commands=install_cmds,
            docs=["README.md"],
        ),
    )


def _mcp_server_check(*, required: bool) -> dict[str, Any]:
    try:
        try:
            from . import rt_mcp, rt_tools
        except ImportError:
            import rt_mcp
            import rt_tools
    except Exception as exc:  # noqa: BLE001
        return _check(
            "mcp_server",
            required=required,
            state="fail" if required else "unavailable",
            facts={"importable": False, "toolCount": 0},
            reason=_reason(
                "mcp_import_failed",
                f"MCP server module could not be imported: {type(exc).__name__}.",
            ),
            remediation=_remediation(
                "Reinstall rigorloom so runtime MCP modules are available.",
                commands=["pip install -U rigorloom"],
                docs=["README.md"],
            ),
        )

    tools = rt_tools.surface("mcp")
    tool_names = [tool.name for tool in tools]
    fallback = rt_mcp.cwd_fallback(Path.cwd(), Path.home())
    cwd_usable = fallback is not None
    facts: dict[str, Any] = {
        "importable": True,
        "protocolVersion": rt_mcp.LATEST,
        "toolCount": len(tool_names),
        "tools": tool_names,
        "cwdFallbackAvailable": cwd_usable,
        "cwdFallbackStatus": "usable" if cwd_usable else "refused_home_or_root",
    }
    if not tool_names:
        return _check(
            "mcp_server",
            required=required,
            state="fail" if required else "unavailable",
            facts=facts,
            reason=_reason(
                "mcp_tools_empty",
                "MCP server imported but exposed zero tools on rt_tools.surface('mcp').",
            ),
            remediation=_remediation(
                "Verify rt_toolset registration and run rigorloom mcp --allow /path/to/docs.",
                commands=["rigorloom mcp --allow /path/to/docs"],
                docs=["README.md"],
            ),
        )
    return _check("mcp_server", required=required, state="pass", facts=facts)


def run_doctor(
    engine_root: str | None = None,
    *,
    environ: dict[str, str] | None = None,
    profile: str = DEFAULT_PROFILE,
) -> tuple[dict[str, Any], int]:
    """Run all read-only checks and return a JSON-ready result plus exit code."""
    if profile not in VALID_PROFILES:
        raise ValueError(f"Unsupported doctor profile {profile!r}; expected one of {VALID_PROFILES}.")
    environment = dict(os.environ if environ is None else environ)
    checks = [_runtime_python_check()]
    child_row, executable = _resolve_child_python(environment)
    child_row, child_payload = _probe_child_python(child_row, executable)
    checks.append(child_row)
    checks.append(_builder_check(child_payload))
    checks.append(_engine_check(engine_root, executable if child_row["state"] == "pass" else None))

    require_hwp = profile == "full"
    require_fonts = profile == "full"
    require_mcp = profile in ("full", "mcp")

    hwp_row, hwp_child_checks = _hwp_engine_check(environment, required=require_hwp)
    checks.append(hwp_row)
    checks.append(_hancom_fonts_check(hwp_child_checks, required=require_fonts))
    checks.append(_optional_extras_check(child_payload if child_row["state"] == "pass" else None))
    checks.append(_mcp_server_check(required=require_mcp))

    required_passed = all(
        row["state"] == "pass" for row in checks if row["required"]
    )
    result = {
        "schema": DOCTOR_SCHEMA,
        "profile": profile,
        "requiredPassed": required_passed,
        "checks": checks,
    }
    return result, EXIT_OK if required_passed else EXIT_REFUSED
