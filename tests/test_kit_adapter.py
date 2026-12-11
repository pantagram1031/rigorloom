# -*- coding: utf-8 -*-
"""The optional HWP engine adapter (runtime/scripts/rt_kit.py).

Two worlds, both must hold: with no engine every call is a structured refusal
naming the missing capability; with an engine (a stand-in that speaks the
kit_api api-1 contract) calls go through a child process and contract breaks
become refusals, never exceptions.
"""
from __future__ import annotations

import json
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "runtime" / "scripts"))

import rt_kit  # noqa: E402

FAKE_ENGINE = textwrap.dedent('''
    import json, sys, time
    fn = sys.argv[1]
    args = json.loads(sys.argv[sys.argv.index("--args") + 1])
    if fn == "features":
        out = {"api": 1, "ok": True, "backend": "python", "fn": fn, "features": ["fill"]}
    elif fn == "fill":
        out = {"api": 1, "ok": True, "backend": "python", "fn": fn, "echo": args}
    elif fn == "pages":
        out = {"api": 1, "ok": False, "backend": "python", "fn": fn,
               "error": {"code": "bad_input", "message": "no such file"}}
    elif fn == "edit":
        print("not json at all")
        sys.exit(1)
    elif fn == "build":
        out = {"api": 2, "ok": True, "fn": fn}
    elif fn == "pdf":
        time.sleep(5)
        out = {"api": 1, "ok": True, "fn": fn}
    else:
        out = {"api": 1, "ok": True, "backend": "python", "fn": fn}
    print("engine log line")
    print(json.dumps(out, ensure_ascii=False))
    sys.exit(0 if out.get("ok") else 1)
''')


@pytest.fixture()
def engine(tmp_path):
    root = tmp_path / "engine"
    root.mkdir()
    (root / "kit_api.py").write_text(FAKE_ENGINE, encoding="utf-8")
    return {rt_kit.ENGINE_ENV: str(root)}


def test_absent_engine_refuses_every_function_with_its_reason():
    for fn in rt_kit.FUNCTIONS:
        out = rt_kit.call(fn, {"x": 1}, env={})
        assert out["ok"] is False
        assert out["error"]["code"] == "capability_unavailable"
        assert out["error"]["reason"] == rt_kit.CANNOT[fn][0]
        assert out["error"]["engine"] == "engine_not_configured"
        assert out["error"]["message"]


def test_cannot_table_covers_exactly_the_forwarded_functions():
    assert set(rt_kit.CANNOT) == set(rt_kit.FUNCTIONS)


def test_env_pointing_nowhere_is_a_reasoned_refusal(tmp_path):
    env = {rt_kit.ENGINE_ENV: str(tmp_path / "missing")}
    found = rt_kit.detect(env)
    assert found["available"] is False
    assert found["reason"] == "engine_path_missing"
    out = rt_kit.call("fill", {}, env=env)
    assert out["error"]["engine"] == "engine_path_missing"


def test_unknown_function_is_refused_without_running_anything(engine):
    out = rt_kit.call("format_disk", {}, env=engine)
    assert out["error"]["reason"] == "unknown_engine_function"


def test_present_engine_round_trips_arguments(engine):
    out = rt_kit.call("fill", {"form": "양식.hwpx", "n": 3}, env=engine)
    assert out["ok"] is True
    assert out["echo"] == {"form": "양식.hwpx", "n": 3}
    assert out["schema"] == rt_kit.ADAPTER_SCHEMA


def test_engine_refusal_keeps_the_engine_error(engine):
    out = rt_kit.call("pages", {}, env=engine)
    assert out["ok"] is False
    assert out["error"]["reason"] == "engine_refused"
    # Only the code crosses the boundary; engine messages may quote paths.
    assert out["error"]["engine"] == {"code": "bad_input"}


def test_non_json_and_wrong_api_are_contract_violations(engine):
    assert rt_kit.call("edit", {}, env=engine)["error"]["reason"] == "engine_contract_violation"
    assert rt_kit.call("build", {}, env=engine)["error"]["reason"] == "engine_contract_violation"


def test_engine_diagnostics_stay_out_of_results(engine, tmp_path, capsys):
    root = Path(engine[rt_kit.ENGINE_ENV])
    (root / "kit_api.py").write_text(
        "import sys\nsys.stderr.write('/home/someone/private/form.hwpx: 비밀\\n')\nsys.exit(1)\n",
        encoding="utf-8")
    out = rt_kit.call("fill", {}, env=engine)
    assert out["error"]["reason"] == "engine_contract_violation"
    assert "/home/someone" not in json.dumps(out, ensure_ascii=False)
    assert "/home/someone" in capsys.readouterr().err


def test_timeout_is_a_refusal(engine):
    out = rt_kit.call("pdf", {}, env=engine, timeout=0.5)
    assert out["error"]["reason"] == "engine_timeout"


def test_engine_is_never_imported_into_this_process(engine):
    rt_kit.call("fill", {}, env=engine)
    assert "kit_api" not in sys.modules


def test_status_lists_limits_without_engine():
    st = rt_kit.status(env={})
    assert st["available"] is False
    assert set(st["withoutEngine"]) == set(rt_kit.FUNCTIONS)


def test_status_with_engine_reports_backend(engine):
    st = rt_kit.status(env=engine)
    assert st["available"] is True
    assert st["engine"]["ok"] is True and st["engine"]["backend"] == "python"


@pytest.mark.parametrize("with_engine", [False, True])
def test_cli_engine_command_exit_codes(engine, with_engine, tmp_path):
    env = {k: v for k, v in __import__("os").environ.items() if k != rt_kit.ENGINE_ENV}
    if with_engine:
        env.update(engine)
    env["PYTHONIOENCODING"] = "utf-8"
    proc = subprocess.run(
        [sys.executable, str(REPO / "runtime" / "scripts" / "cli.py"), "engine"],
        capture_output=True, env=env, check=False)
    body = json.loads(proc.stdout.decode("utf-8"))
    assert body["command"] == "engine"
    assert body["result"]["available"] is with_engine
    assert proc.returncode == (0 if with_engine else 3)


def test_adapter_ships_no_engine_material():
    for name in ("rt_kit.py", "rt_hwp_engine.py"):
        text = (REPO / "runtime" / "scripts" / name).read_text(encoding="utf-8")
        for marker in ("hnc_layout", "hwpx_kit", "hancom-licensed", "/home/", "C:\\"):
            assert marker not in text


def _make_fake_pkg(site_dir: Path) -> Path:
    pkg = site_dir / "hwp_engine"
    pkg.mkdir(parents=True, exist_ok=True)
    # Guard: host discovery must use find_spec and never import hwp_engine.
    (pkg / "__init__.py").write_text(
        "raise AssertionError('hwp_engine must never be imported into host')\n",
        encoding="utf-8",
    )
    (pkg / "kit_api.py").write_text(
        textwrap.dedent('''
            import json, os, sys
            fn = sys.argv[1]
            args = json.loads(sys.argv[sys.argv.index("--args") + 1])
            out = {
                "api": 1,
                "ok": True,
                "backend": "python",
                "fn": fn,
                "exe": sys.executable,
                "hnc_eqn_path": os.environ.get("HNC_EQN_PATH"),
                "echo": args,
            }
            print(json.dumps(out, ensure_ascii=False))
        '''),
        encoding="utf-8",
    )
    return pkg


def test_detect_discovers_pip_installed_package_without_importing(tmp_path, monkeypatch):
    site = tmp_path / "site"
    pkg = _make_fake_pkg(site)
    monkeypatch.syspath_prepend(str(site))
    monkeypatch.delitem(sys.modules, "hwp_engine", raising=False)

    found = rt_kit.detect(env={})
    assert found["available"] is True
    assert Path(found["path"]).resolve() == pkg.resolve()
    assert Path(found["entry"]).resolve() == (pkg / "kit_api.py").resolve()
    assert "hwp_engine" not in sys.modules
    assert "kit_api" not in sys.modules


def test_env_override_takes_precedence_over_pip_package(tmp_path, monkeypatch, engine):
    site = tmp_path / "site"
    _make_fake_pkg(site)
    monkeypatch.syspath_prepend(str(site))

    found = rt_kit.detect(env=engine)
    assert found["available"] is True
    assert Path(found["path"]).resolve() == Path(engine[rt_kit.ENGINE_ENV]).resolve()
    assert "hwp_engine" not in sys.modules


def test_cli_engine_exits_zero_for_pip_installed_package(tmp_path):
    site = tmp_path / "site"
    _make_fake_pkg(site)
    env = {k: v for k, v in __import__("os").environ.items()
           if k not in (rt_kit.ENGINE_ENV, "RIGORLOOM_CHILD_PYTHON")}
    existing_pp = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = str(site) + ((__import__("os").pathsep + existing_pp) if existing_pp else "")
    env["PYTHONIOENCODING"] = "utf-8"
    proc = subprocess.run(
        [sys.executable, str(REPO / "runtime" / "scripts" / "cli.py"), "engine"],
        capture_output=True, env=env, check=False, timeout=60,
    )
    body = json.loads(proc.stdout.decode("utf-8"))
    assert proc.returncode == 0, proc.stderr.decode("utf-8", errors="replace")
    assert body["ok"] is True
    assert body["result"]["available"] is True
    assert body["result"]["engine"]["ok"] is True


def test_runtime_core_status_reports_pip_engine_without_paths(tmp_path, monkeypatch):
    import rt_core

    site = tmp_path / "site"
    _make_fake_pkg(site)
    monkeypatch.syspath_prepend(str(site))
    monkeypatch.delenv(rt_kit.ENGINE_ENV, raising=False)
    monkeypatch.delenv("RIGORLOOM_CHILD_PYTHON", raising=False)

    status = rt_core._hwp_engine_status()
    assert status == {"available": True, "reason": None, "env": rt_kit.ENGINE_ENV}
    assert "path" not in status and "entry" not in status
    assert "hwp_engine" not in sys.modules


def test_call_injects_hnc_eqn_path_and_respects_user_override(tmp_path, monkeypatch):
    site = tmp_path / "site"
    _make_fake_pkg(site)
    monkeypatch.syspath_prepend(str(site))

    out = rt_kit.call("fill", {"a": 1}, env={})
    assert out["ok"] is True
    assert out["hnc_eqn_path"]
    assert Path(out["hnc_eqn_path"]).is_file()
    assert Path(out["hnc_eqn_path"]).name == "eqn.py"

    custom_eqn = str(tmp_path / "custom" / "eqn.py")
    out_override = rt_kit.call("fill", {"a": 1}, env={"HNC_EQN_PATH": custom_eqn})
    assert out_override["ok"] is True
    assert out_override["hnc_eqn_path"] == custom_eqn


def test_multi_venv_child_python_discovery_and_call(tmp_path):
    venv_dir = tmp_path / "engine-venv"
    subprocess.run(
        [sys.executable, "-m", "venv", "--without-pip", str(venv_dir)],
        check=True, capture_output=True, timeout=60,
    )
    bindir = "Scripts" if __import__("os").name == "nt" else "bin"
    child_py = venv_dir / bindir / ("python.exe" if __import__("os").name == "nt" else "python")
    assert child_py.is_file()

    # Locate the child venv's site-packages directory and drop a fake hwp_engine package there.
    site_probe = subprocess.run(
        [str(child_py), "-c", "import sysconfig; print(sysconfig.get_path('purelib'))"],
        check=True, capture_output=True, text=True, encoding="utf-8", timeout=60,
    )
    child_site = Path(site_probe.stdout.strip())
    pkg = _make_fake_pkg(child_site)

    env = {"RIGORLOOM_CHILD_PYTHON": str(child_py)}
    found = rt_kit.detect(env=env)
    assert found["available"] is True
    assert Path(found["path"]).resolve() == pkg.resolve()
    assert "hwp_engine" not in sys.modules

    out = rt_kit.call("fill", {"k": "v"}, env=env)
    assert out["ok"] is True
    assert out["echo"] == {"k": "v"}
    assert out["hnc_eqn_path"] and Path(out["hnc_eqn_path"]).is_file()


def test_pyproject_engine_extra_replaces_agpl_pymupdf():
    import tomllib

    raw = (REPO / "pyproject.toml").read_text(encoding="utf-8")
    assert "pymupdf" not in raw.lower()
    data = tomllib.loads(raw)
    engine_deps = data["project"]["optional-dependencies"]["engine"]
    assert engine_deps == ["fonttools>=4.40", "pypdfium2>=4.20", "pillow>=10", "pyyaml>=6"]


def test_shipped_runtime_eqn_matches_engine_eqn():
    runtime_eqn = (REPO / "runtime" / "scripts" / "eqn.py").read_bytes()
    engine_eqn = (REPO / "engine" / "scripts" / "eqn.py").read_bytes()
    assert runtime_eqn == engine_eqn

