# -*- coding: utf-8 -*-
"""Tests for unified rigorloom CLI subcommands, flag-order routing, --lang, and workflow shims."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

TESTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = TESTS_DIR.parent
CLI_SCRIPT = REPO_ROOT / "runtime" / "scripts" / "cli.py"
NEW_REPORT_SHIM = REPO_ROOT / "scripts" / "new_report.py"
CORPUS_FORM = REPO_ROOT / "tests" / "corpus" / "forms" / "converted" / "gianmun-byeolji-1ho.hwpx"

if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))

from test_cli_distribution import (  # noqa: E402,F401
    build_python,
    built_wheel,
    installed_cli,
)

RUN_TIMEOUT = 120
_HANGUL_RE = re.compile(r"[\uac00-\ud7a3]")


def _run(argv: list[str], *, cwd: Path = REPO_ROOT, extra_env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
    env.pop("PYTHONPATH", None)
    env.pop("RIGORLOOM_LANG", None)
    if extra_env:
        env.update(extra_env)
    return subprocess.run(
        argv,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        cwd=str(cwd),
        env=env,
        timeout=RUN_TIMEOUT,
        check=False,
    )


def _strip_session_volatile(envelope: dict) -> dict:
    copy = json.loads(json.dumps(envelope))
    res = copy.get("result")
    if isinstance(res, dict):
        res.pop("sessionId", None)
        res.pop("createdUtc", None)
        res.pop("openedUtc", None)
        if isinstance(res.get("source"), dict):
            res["source"].pop("copiedPath", None)
    return copy


def test_open_flag_order_parity_checkout(tmp_path: Path):
    form = tmp_path / "form.hwpx"
    shutil.copyfile(CORPUS_FORM, form)
    root_a = tmp_path / "root-a"
    root_b = tmp_path / "root-b"

    p_before = _run([sys.executable, str(CLI_SCRIPT), "--root", str(root_a), "open", "--path", str(form)])
    p_after = _run([sys.executable, str(CLI_SCRIPT), "open", "--root", str(root_b), "--path", str(form)])
    p_eq = _run([sys.executable, str(CLI_SCRIPT), "open", f"--root={root_b}", "--path", str(form)])

    assert p_before.returncode == 0, p_before.stderr
    assert p_after.returncode == 0, p_after.stderr
    assert p_eq.returncode == 0, p_eq.stderr

    env_before = json.loads(p_before.stdout)
    env_after = json.loads(p_after.stdout)
    env_eq = json.loads(p_eq.stdout)
    assert env_before["ok"] is True
    assert _strip_session_volatile(env_before) == _strip_session_volatile(env_after)
    assert _strip_session_volatile(env_before) == _strip_session_volatile(env_eq)


def test_lang_en_help_is_consistent_and_lists_open_and_render_prepare():
    for argv, extra_env in (
        ([sys.executable, str(CLI_SCRIPT), "--lang", "en", "--help"], None),
        ([sys.executable, str(CLI_SCRIPT), "--help"], {"RIGORLOOM_LANG": "en"}),
    ):
        proc = _run(argv, extra_env=extra_env)
        assert proc.returncode == 0, proc.stderr
        assert "usage: rigorloom" in proc.stdout
        assert "open" in proc.stdout
        assert "render-prepare" in proc.stdout
        assert "workflow" in proc.stdout
        assert not _HANGUL_RE.search(proc.stdout), f"Unexpected Hangul in English help:\n{proc.stdout}"

    verb_help = _run([sys.executable, str(CLI_SCRIPT), "--lang", "en", "open", "--help"])
    assert verb_help.returncode == 0, verb_help.stderr
    assert "usage: rigorloom open" in verb_help.stdout
    assert not _HANGUL_RE.search(verb_help.stdout), f"Unexpected Hangul in English verb help:\n{verb_help.stdout}"


def test_default_ko_help_includes_open_and_render_prepare():
    proc = _run([sys.executable, str(CLI_SCRIPT), "--help"])
    assert proc.returncode == 0, proc.stderr
    assert "open" in proc.stdout
    assert "render-prepare" in proc.stdout
    assert "workflow" in proc.stdout


def test_new_report_help_exits_zero_before_module_enablement(tmp_path: Path):
    empty_enabled = tmp_path / "enabled.yaml"
    empty_enabled.write_text("enabled: []\n", encoding="utf-8")
    env = {"RIGORLOOM_MODULES_ENABLED": str(empty_enabled)}

    p_script = _run([sys.executable, str(NEW_REPORT_SHIM), "--help"], extra_env=env)
    assert p_script.returncode == 0, p_script.stderr
    assert "--slug" in p_script.stdout

    p_wf = _run([sys.executable, str(CLI_SCRIPT), "workflow", "new-report", "--help"], extra_env=env)
    assert p_wf.returncode == 0, p_wf.stderr
    assert "--slug" in p_wf.stdout


def test_workflow_subcommands_in_checkout():
    p_help = _run([sys.executable, str(CLI_SCRIPT), "--lang", "en", "workflow", "--help"])
    assert p_help.returncode == 0, p_help.stderr
    for sub in ("modules", "bootstrap", "new-report", "pipeline"):
        assert sub in p_help.stdout
        p_sub = _run([sys.executable, str(CLI_SCRIPT), "workflow", sub, "--help"])
        assert p_sub.returncode == 0, f"workflow {sub} --help failed: {p_sub.stderr}"

    p_list = _run([sys.executable, str(CLI_SCRIPT), "workflow", "modules", "list"])
    assert p_list.returncode == 0, p_list.stderr


def test_installed_cli_prog_and_workflow_wheel_refusal(installed_cli: Path, tmp_path: Path):
    # Installed CLI protocol --help uses prog="rigorloom" and lists open + render-prepare
    p_proto = _run([str(installed_cli), "protocol", "--help"], cwd=tmp_path)
    assert p_proto.returncode == 0, p_proto.stderr
    assert p_proto.stdout.startswith("usage: rigorloom ")
    assert "open" in p_proto.stdout
    assert "render-prepare" in p_proto.stdout

    # Installed CLI --lang en --help uses prog="rigorloom" and pure English
    p_en = _run([str(installed_cli), "--lang", "en", "--help"], cwd=tmp_path)
    assert p_en.returncode == 0, p_en.stderr
    assert "usage: rigorloom" in p_en.stdout
    assert "render-prepare" in p_en.stdout
    assert not _HANGUL_RE.search(p_en.stdout)

    # Installed CLI flag-order parity for open --root
    form = tmp_path / "form.hwpx"
    shutil.copyfile(CORPUS_FORM, form)
    root_1 = tmp_path / "r1"
    root_2 = tmp_path / "r2"
    p1 = _run([str(installed_cli), "--root", str(root_1), "--engine-root", str(REPO_ROOT),
               "open", "--path", str(form)], cwd=tmp_path)
    p2 = _run([str(installed_cli), "open", "--root", str(root_2), "--engine-root", str(REPO_ROOT),
               "--path", str(form)], cwd=tmp_path)
    assert p1.returncode == 0, p1.stderr
    assert p2.returncode == 0, p2.stderr
    assert _strip_session_volatile(json.loads(p1.stdout)) == _strip_session_volatile(json.loads(p2.stdout))

    # Wheel-only install outside checkout: workflow --help / new-report --help exit 0, execution refuses with exit 3
    p_wf_help = _run([str(installed_cli), "--lang", "en", "workflow", "--help"], cwd=tmp_path)
    assert p_wf_help.returncode == 0, p_wf_help.stderr
    p_nr_help = _run([str(installed_cli), "--lang", "en", "workflow", "new-report", "--help"], cwd=tmp_path)
    assert p_nr_help.returncode == 0, p_nr_help.stderr

    p_refuse = _run([str(installed_cli), "--lang", "en", "workflow", "bootstrap", "--json"], cwd=tmp_path)
    assert p_refuse.returncode == 3, p_refuse.stdout + p_refuse.stderr
    payload = json.loads(p_refuse.stdout)
    assert payload["ok"] is False
    assert payload["error"]["code"] == "checkout_required"
