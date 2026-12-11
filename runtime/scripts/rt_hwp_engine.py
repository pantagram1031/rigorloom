#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Shared HWP engine discovery and child-process launch helpers.

Both ``rt_kit`` and ``rt_doc`` locate the separately installed HWP engine
(``kit_api.py``) and launch it as a child process without ever importing
``hwp_engine`` into the host interpreter.

Discovery order:
  1. ``RIGORLOOM_HWP_ENGINE`` environment variable (explicit override; if set
     but missing ``kit_api.py``, refuses with ``engine_path_missing`` rather
     than falling back silently).
  2. ``importlib.util.find_spec("hwp_engine")`` in the host interpreter.
  3. A bounded ``find_spec("hwp_engine")`` probe in ``RIGORLOOM_CHILD_PYTHON``
     when that override differs from ``sys.executable``.
"""
from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

try:  # installed as rigorloom_runtime.rt_hwp_engine
    from . import rt_engine  # type: ignore
except ImportError:  # run from a checkout with runtime/scripts on sys.path
    import rt_engine  # type: ignore

ENGINE_ENV = "RIGORLOOM_HWP_ENGINE"
ENGINE_ENTRY = "kit_api.py"
ENGINE_PACKAGE = "hwp_engine"
EQN_ENV = "HNC_EQN_PATH"
CHILD_PROBE_TIMEOUT_S = 10.0

_CHILD_FIND_SPEC_SCRIPT = (
    "import importlib.util, json, os\n"
    "try:\n"
    "    spec = importlib.util.find_spec('hwp_engine')\n"
    "except (ImportError, ValueError):\n"
    "    spec = None\n"
    "if spec is None:\n"
    "    print(json.dumps({'found': False}))\n"
    "else:\n"
    "    locs = list(spec.submodule_search_locations or [])\n"
    "    if spec.origin:\n"
    "        locs.append(os.path.dirname(spec.origin))\n"
    "    print(json.dumps({'found': True, 'locs': locs}))\n"
)


def child_python(env: dict | None = None) -> str:
    """Interpreter used for engine child processes."""
    return rt_engine.child_python(env)


def _norm_exe_path(path: str) -> str:
    """Normalize an executable path without resolving symlinks.

    POSIX virtualenvs commonly symlink ``venv/bin/python`` to the base
    interpreter and rely on ``argv[0]`` to locate ``pyvenv.cfg``. Resolving
    symlinks (or using ``os.path.samefile``) would collapse a second venv onto
    ``sys.executable`` and skip probing it.
    """
    return os.path.normcase(os.path.abspath(os.path.expanduser(path)))


def _dir_from_locations(locs: list[str]) -> Path | None:
    for loc in locs:
        if not loc:
            continue
        candidate = Path(loc)
        if (candidate / ENGINE_ENTRY).is_file():
            return Path(os.path.abspath(str(candidate)))
    return None


def _probe_child_python(interpreter: str, env: dict) -> tuple[Path | None, bool]:
    """Run a bounded ``find_spec('hwp_engine')`` probe in ``interpreter``.

    Returns ``(engine_dir, package_found_without_kit_api)``. Never raises and
    never imports ``hwp_engine``.
    """
    probe_env = dict(env)
    probe_env["PYTHONIOENCODING"] = "utf-8"
    probe_env["PYTHONUTF8"] = "1"
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    try:
        proc = subprocess.run(
            [os.path.expanduser(interpreter), "-c", _CHILD_FIND_SPEC_SCRIPT],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=probe_env,
            timeout=CHILD_PROBE_TIMEOUT_S,
            check=False,
            creationflags=flags,
        )
    except (OSError, subprocess.SubprocessError):
        return None, False
    if proc.returncode != 0:
        return None, False
    lines = [line.strip() for line in (proc.stdout or "").splitlines() if line.strip()]
    if not lines:
        return None, False
    try:
        payload = json.loads(lines[-1])
    except ValueError:
        return None, False
    if not isinstance(payload, dict) or not payload.get("found"):
        return None, False
    locs = payload.get("locs")
    if not isinstance(locs, list):
        return None, True
    found = _dir_from_locations([str(x) for x in locs if isinstance(x, str)])
    if found is not None:
        return found, False
    return None, True


def resolve_engine_dir(env: dict | None = None) -> tuple[Path | None, str | None]:
    """Resolve the absolute engine directory holding ``kit_api.py``.

    Returns ``(absolute_dir, None)`` when found, or ``(None, reason)`` when
    unavailable. Never imports ``hwp_engine`` into the host process and never
    raises.
    """
    env = os.environ if env is None else env
    raw = (env.get(ENGINE_ENV) or "").strip()
    if raw:
        d = Path(os.path.abspath(os.path.expanduser(raw)))
        if (d / ENGINE_ENTRY).is_file():
            return d, None
        return None, "engine_path_missing"

    package_without_kit_api = False

    try:
        spec = importlib.util.find_spec(ENGINE_PACKAGE)
    except (ImportError, ValueError):
        spec = None
    if spec is not None:
        locs = list(spec.submodule_search_locations or []) + (
            [str(Path(spec.origin).parent)] if spec.origin else []
        )
        found = _dir_from_locations(locs)
        if found is not None:
            return found, None
        package_without_kit_api = True

    child_py = child_python(env)
    if _norm_exe_path(child_py) != _norm_exe_path(sys.executable):
        found, child_without_kit = _probe_child_python(child_py, env)
        if found is not None:
            return found, None
        if child_without_kit:
            package_without_kit_api = True

    if package_without_kit_api:
        return None, "engine_package_without_kit_api"
    return None, "engine_not_configured"


def eqn_path() -> Path | None:
    """Locate Rigorloom's ``eqn.py`` converter (wheel package or checkout)."""
    here = Path(__file__).resolve()
    candidates = [here.parent / "eqn.py"]
    if len(here.parents) > 2:
        candidates.append(here.parents[2] / "engine" / "scripts" / "eqn.py")
    for cand in candidates:
        if cand.is_file():
            return cand
    return None


def apply_eqn_env(env: dict[str, str]) -> dict[str, str]:
    """Populate ``HNC_EQN_PATH`` via ``setdefault`` when ``eqn.py`` is present."""
    eqn = eqn_path()
    if eqn is not None:
        env.setdefault(EQN_ENV, str(eqn))
    return env
