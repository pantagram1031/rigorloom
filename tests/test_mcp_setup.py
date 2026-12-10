# -*- coding: utf-8 -*-
"""Tests for native ``rigorloom mcp`` client setup, status, verify, and uninstall."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
SCRIPTS = REPO / "runtime" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import rt_mcp  # noqa: E402
import rt_mcp_setup  # noqa: E402


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

def _run_cli(args: list[str], *, cwd: Path, home: Path, extra_env: dict[str, str] | None = None):
    env = dict(os.environ)
    env["HOME"] = str(home)
    env["USERPROFILE"] = str(home)
    env["XDG_CONFIG_HOME"] = str(home / ".config")
    env["APPDATA"] = str(home / "AppData" / "Roaming")
    env["RIGORLOOM_HOME"] = str(home / ".rl-state")
    if extra_env:
        env.update(extra_env)
    return subprocess.run(
        [sys.executable, str(SCRIPTS / "cli.py"), *args],
        cwd=str(cwd),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
    )


@pytest.fixture()
def env(tmp_path):
    home = tmp_path / "home"
    work = tmp_path / "work"
    docs = tmp_path / "docs"
    for d in (home, work, docs):
        d.mkdir()
    return tmp_path, home, work, docs


# ---------------------------------------------------------------------------
# client path resolution
# ---------------------------------------------------------------------------

def test_client_target_paths(env):
    _, home, work, _ = env
    assert rt_mcp_setup.resolve_client_target("claude-code", None, cwd=work, home=home).path \
        == work / ".mcp.json"
    assert rt_mcp_setup.resolve_client_target("claude-code", "user", cwd=work, home=home).path \
        == home / ".claude.json"
    assert rt_mcp_setup.resolve_client_target("codex", None, cwd=work, home=home).path \
        == home / ".codex" / "config.toml"
    assert rt_mcp_setup.resolve_client_target("cursor", None, cwd=work, home=home).path \
        == work / ".cursor" / "mcp.json"
    assert rt_mcp_setup.resolve_client_target("cursor", "user", cwd=work, home=home).path \
        == home / ".cursor" / "mcp.json"

    # Claude Desktop OS-specific paths
    mac = rt_mcp_setup.claude_desktop_config_path(home=home, platform="darwin", env={})
    assert mac == home / "Library" / "Application Support" / "Claude" / "claude_desktop_config.json"

    win = rt_mcp_setup.claude_desktop_config_path(
        home=home, platform="win32", env={"APPDATA": str(home / "Roaming")},
    )
    assert win == home / "Roaming" / "Claude" / "claude_desktop_config.json"

    linux = rt_mcp_setup.claude_desktop_config_path(
        home=home, platform="linux", env={"XDG_CONFIG_HOME": str(home / ".xdg")},
    )
    assert linux == home / ".xdg" / "Claude" / "claude_desktop_config.json"


def test_unsupported_scope_refused(env):
    _, home, work, _ = env
    for client in ("codex", "claude-desktop"):
        with pytest.raises(rt_mcp_setup.SetupError) as exc_info:
            rt_mcp_setup.resolve_client_target(client, "project", cwd=work, home=home)
        assert exc_info.value.exit_code == 2


# ---------------------------------------------------------------------------
# --allow root validation and cwd fallback
# ---------------------------------------------------------------------------

def test_setup_from_home_without_allow_refuses_exit_2(env):
    _, home, _, _ = env
    proc = _run_cli(["mcp", "setup", "--client", "codex", "--no-verify"], cwd=home, home=home)
    assert proc.returncode == 2
    assert "rigorloom mcp setup --client codex --allow" in proc.stderr


def test_setup_from_filesystem_root_without_allow_refuses_exit_2(env):
    tmp, home, _, _ = env
    anchor = Path(tmp.anchor)
    proc = _run_cli(["mcp", "setup", "--client", "claude-code", "--no-verify"], cwd=anchor, home=home)
    assert proc.returncode == 2
    assert "rigorloom mcp setup --client claude-code --allow" in proc.stderr


def test_setup_refuses_explicit_home_and_root_allow(env):
    tmp, home, work, _ = env
    anchor = Path(tmp.anchor)
    for bad in (home, anchor):
        proc = _run_cli(
            ["mcp", "setup", "--client", "claude-code", "--allow", str(bad), "--no-verify"],
            cwd=work, home=home,
        )
        assert proc.returncode == 2
        assert not (work / ".mcp.json").exists()


def test_setup_refuses_symlink_to_home_and_broken_symlink(env):
    tmp, home, work, _ = env
    link_home = tmp / "link-to-home"
    link_broken = tmp / "link-broken"
    try:
        link_home.symlink_to(home, target_is_directory=True)
        link_broken.symlink_to(tmp / "does-not-exist-target")
    except OSError:
        pytest.skip("symlinks unavailable on this platform")

    p1 = _run_cli(
        ["mcp", "setup", "--client", "claude-code", "--allow", str(link_home), "--no-verify"],
        cwd=work, home=home,
    )
    assert p1.returncode == 2

    p2 = _run_cli(
        ["mcp", "setup", "--client", "claude-code", "--allow", str(link_broken), "--no-verify"],
        cwd=work, home=home,
    )
    assert p2.returncode == 2


def test_setup_refuses_file_as_allow_root(env):
    _, home, work, _ = env
    regular = work / "report.txt"
    regular.write_text("hello", encoding="utf-8")
    proc = _run_cli(
        ["mcp", "setup", "--client", "claude-code", "--allow", str(regular), "--no-verify"],
        cwd=work, home=home,
    )
    assert proc.returncode == 2


def test_setup_defaults_allow_to_safe_cwd(env):
    _, home, work, _ = env
    proc = _run_cli(
        ["mcp", "setup", "--client", "claude-code", "--no-verify", "--json"],
        cwd=work, home=home,
    )
    assert proc.returncode == 0, proc.stderr
    payload = json.loads(proc.stdout)
    assert payload["ok"] is True
    assert payload["result"]["allow"] == [str(work.resolve())]


# ---------------------------------------------------------------------------
# dry-run preview
# ---------------------------------------------------------------------------

def test_dry_run_makes_zero_filesystem_changes(env):
    _, home, work, docs = env
    target = work / ".mcp.json"
    proc = _run_cli(
        ["mcp", "setup", "--client", "claude-code", "--allow", str(docs), "--dry-run"],
        cwd=work, home=home,
    )
    assert proc.returncode == 0, proc.stderr
    assert not target.exists()
    assert str(target) in proc.stdout
    assert str(docs.resolve()) in proc.stdout
    assert '"rigorloom"' in proc.stdout


# ---------------------------------------------------------------------------
# all 4 client adapters, backups, preservation, and live stdio verify
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("client,scope,rel_path", [
    ("claude-code", "project", "work/.mcp.json"),
    ("claude-code", "user", "home/.claude.json"),
    ("cursor", "project", "work/.cursor/mcp.json"),
    ("cursor", "user", "home/.cursor/mcp.json"),
    ("codex", "user", "home/.codex/config.toml"),
    ("claude-desktop", "user", "home/.config/Claude/claude_desktop_config.json"),
])
def test_setup_and_verify_all_four_clients(env, client, scope, rel_path):
    if client == "claude-desktop" and (sys.platform == "darwin" or os.name == "nt"):
        pytest.skip("Linux XDG path parametrize case")
    tmp, home, work, docs = env
    target = tmp / rel_path
    target.parent.mkdir(parents=True, exist_ok=True)

    # Seed pre-existing config with unrelated keys/entries to verify preservation & backup
    if target.suffix == ".toml":
        original = (
            '# Top-level comment\n'
            'model = "o3"\n\n'
            '[mcp_servers.other]\n'
            'command = "other-mcp"\n'
            'args = ["--flag"]\n'
        )
    else:
        original = json.dumps({
            "theme": "dark",
            "mcpServers": {
                "other": {"command": "other-mcp", "args": ["--flag"]},
            },
        }, indent=2) + "\n"
    target.write_text(original, encoding="utf-8")

    # Run setup WITH live stdio --verify enabled (default)
    proc = _run_cli(
        ["mcp", "setup", "--client", client, "--scope", scope, "--allow", str(docs), "--json"],
        cwd=work, home=home,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    payload = json.loads(proc.stdout)
    assert payload["ok"] is True
    res = payload["result"]
    assert Path(res["path"]) == target
    assert res["backupPath"] is not None
    backup = Path(res["backupPath"])
    assert backup.exists()
    assert backup.read_text(encoding="utf-8") == original
    assert res["verified"]["ok"] is True
    assert res["verified"]["toolCount"] >= 8
    assert "open" in res["verified"]["tools"]

    # Verify unrelated entries were preserved
    updated_text = target.read_text(encoding="utf-8")
    if target.suffix == ".toml":
        assert "# Top-level comment" in updated_text
        assert 'model = "o3"' in updated_text
        servers = rt_mcp_setup.toml_read_servers(updated_text, target)
        assert "other" in servers
        assert "rigorloom" in servers
        assert str(docs.resolve()) in servers["rigorloom"]["args"]
    else:
        parsed = json.loads(updated_text)
        assert parsed["theme"] == "dark"
        assert parsed["mcpServers"]["other"] == {"command": "other-mcp", "args": ["--flag"]}
        assert "rigorloom" in parsed["mcpServers"]
        assert str(docs.resolve()) in parsed["mcpServers"]["rigorloom"]["args"]

    # Standalone `rigorloom mcp verify` against the written config must pass
    vproc = _run_cli(
        ["mcp", "verify", "--client", client, "--scope", scope, "--json"],
        cwd=work, home=home,
    )
    assert vproc.returncode == 0, vproc.stdout + vproc.stderr
    vpayload = json.loads(vproc.stdout)
    assert vpayload["ok"] is True
    assert vpayload["result"]["allOk"] is True


# ---------------------------------------------------------------------------
# TOML line preservation, multi-line args, Windows backslash escaping, 3.10 parser
# ---------------------------------------------------------------------------

def test_toml_upsert_preserves_comments_and_updates_multiline_args(tmp_path):
    cfg = tmp_path / "config.toml"
    initial = (
        "# User codex config\n"
        'approval_policy = "on-request"\n'
        "\n"
        "[mcp_servers.rigorloom]\n"
        "# keep this comment\n"
        'command = "old-bin"\n'
        "args = [\n"
        '  "mcp",\n'
        '  "--allow",\n'
        '  "/old/dir",\n'
        "]\n"
        "startup_timeout_sec = 30\n"
        "\n"
        "[mcp_servers.other]\n"
        'command = "other"\n'
        'args = []\n'
    )
    updated, _ = rt_mcp_setup.toml_upsert_server(
        initial, cfg, "rigorloom", ["mcp", "--allow", "D:\\문서\\보고서"],
    )
    assert "# User codex config" in updated
    assert "# keep this comment" in updated
    assert "startup_timeout_sec = 30" in updated
    assert "[mcp_servers.other]" in updated
    assert 'command = "rigorloom"' in updated
    assert '"D:\\\\문서\\\\보고서"' in updated

    servers = rt_mcp_setup.toml_read_servers(updated, cfg)
    assert servers["rigorloom"]["command"] == "rigorloom"
    assert servers["rigorloom"]["args"] == ["mcp", "--allow", "D:\\문서\\보고서"]
    assert servers["other"]["command"] == "other"


def test_toml_stdlib_fallback_parser_without_tomllib(tmp_path, monkeypatch):
    monkeypatch.setattr(rt_mcp_setup, "_tomllib", None)
    cfg = tmp_path / "config.toml"
    sample = (
        '[mcp_servers.rigorloom]\n'
        'command = "rigorloom"\n'
        'args = [\n'
        '  "mcp",\n'
        '  "--allow",\n'
        '  "D:\\\\문서",\n'
        ']\n\n'
        '[mcp_servers.rigorloom-runtime]\n'
        'command = "python"\n'
        'args = ["/repo/runtime/scripts/mcp_server.py", "--root", "/tmp/r"]\n'
    )
    servers = rt_mcp_setup.toml_read_servers(sample, cfg)
    assert servers["rigorloom"]["command"] == "rigorloom"
    assert servers["rigorloom"]["args"] == ["mcp", "--allow", "D:\\문서"]
    assert servers["rigorloom-runtime"]["command"] == "python"
    assert "mcp_server.py" in servers["rigorloom-runtime"]["args"][0]


# ---------------------------------------------------------------------------
# status, legacy detection & migration, uninstall
# ---------------------------------------------------------------------------

def test_status_flags_legacy_and_setup_migrates_with_remove_legacy(env):
    _, home, work, docs = env
    mcp_json = work / ".mcp.json"
    mcp_json.write_text(json.dumps({
        "mcpServers": {
            "rigorloom-runtime": {
                "command": "python",
                "args": ["/abs/runtime/scripts/mcp_server.py", "--root", "/tmp/r"],
            },
            "keep-me": {"command": "keeper", "args": []},
        }
    }, indent=2) + "\n", encoding="utf-8")

    # status must flag the legacy entry
    st = _run_cli(["mcp", "status", "--client", "claude-code", "--scope", "project", "--json"],
                  cwd=work, home=home)
    assert st.returncode == 0, st.stderr
    st_payload = json.loads(st.stdout)
    assert st_payload["result"]["legacyCount"] == 1
    entry = st_payload["result"]["clients"][0]
    assert entry["configured"] is False
    assert entry["legacy"][0]["name"] == "rigorloom-runtime"
    assert any("0.20" in w for w in entry["warnings"])

    # setup without --remove-legacy warns and keeps legacy
    s1 = _run_cli(
        ["mcp", "setup", "--client", "claude-code", "--allow", str(docs), "--no-verify", "--json"],
        cwd=work, home=home,
    )
    assert s1.returncode == 0
    p1 = json.loads(s1.stdout)["result"]
    assert p1["legacyDetected"] == ["rigorloom-runtime"]
    assert p1["legacyRemoved"] == []
    assert any("0.20" in w for w in p1["warnings"])

    # setup with --remove-legacy removes rigorloom-runtime while preserving keep-me
    s2 = _run_cli(
        ["mcp", "setup", "--client", "claude-code", "--allow", str(docs),
         "--no-verify", "--remove-legacy", "--json"],
        cwd=work, home=home,
    )
    assert s2.returncode == 0
    p2 = json.loads(s2.stdout)["result"]
    assert p2["legacyRemoved"] == ["rigorloom-runtime"]
    data = json.loads(mcp_json.read_text(encoding="utf-8"))
    assert "rigorloom" in data["mcpServers"]
    assert "rigorloom-runtime" not in data["mcpServers"]
    assert "keep-me" in data["mcpServers"]


def test_uninstall_preserves_other_entries_json_and_toml(env):
    _, home, work, docs = env
    # Setup codex with legacy + other
    codex_cfg = home / ".codex" / "config.toml"
    codex_cfg.parent.mkdir(parents=True, exist_ok=True)
    codex_cfg.write_text(
        "[mcp_servers.rigorloom-runtime]\n"
        'command = "python"\n'
        'args = ["/repo/runtime/scripts/mcp_server.py", "--root", "/tmp/r"]\n\n'
        "[mcp_servers.rigorloom-runtime.env]\n"
        'PYTHONIOENCODING = "utf-8"\n\n'
        "[mcp_servers.other]\n"
        'command = "other"\n'
        'args = []\n',
        encoding="utf-8",
    )
    setup_p = _run_cli(
        ["mcp", "setup", "--client", "codex", "--allow", str(docs), "--no-verify"],
        cwd=work, home=home,
    )
    assert setup_p.returncode == 0

    uninst = _run_cli(
        ["mcp", "uninstall", "--client", "codex", "--legacy", "--json"],
        cwd=work, home=home,
    )
    assert uninst.returncode == 0, uninst.stderr
    res = json.loads(uninst.stdout)["result"]
    assert set(res["removed"]) == {"rigorloom", "rigorloom-runtime"}
    assert res["backupPath"] is not None
    remaining = rt_mcp_setup.toml_read_servers(codex_cfg.read_text(encoding="utf-8"), codex_cfg)
    assert "rigorloom" not in remaining
    assert "rigorloom-runtime" not in remaining
    assert "other" in remaining


# ---------------------------------------------------------------------------
# no_roots_hint and deprecated mcp_server.py stderr notice
# ---------------------------------------------------------------------------

def test_no_roots_hint_recommends_mcp_setup(env):
    _, home, _, _ = env
    import io
    server = rt_mcp.McpServer(io.BytesIO(), io.BytesIO(), allow=[], cwd=home, home=home)
    assert "rigorloom mcp setup --client <client> --allow" in server.no_roots_hint


def test_deprecated_mcp_server_emits_stderr_notice(tmp_path):
    proc = subprocess.run(
        [sys.executable, str(SCRIPTS / "mcp_server.py"), "--root", str(tmp_path / "r")],
        input="",
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=20,
    )
    assert proc.returncode == 0
    assert "DEPRECATED" in proc.stderr
    assert "0.20" in proc.stderr
    assert "rigorloom mcp setup" in proc.stderr
