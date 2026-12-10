#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Native MCP client setup, status, verify, and uninstall for ``rigorloom mcp``.

Manages client configuration for Claude Code, Codex CLI, Cursor, and Claude
Desktop using Python 3.10+ standard library modules only.

Subcommands:
    rigorloom mcp setup --client <client> [--allow DIR]... [--scope project|user]
                        [--dry-run] [--verify|--no-verify] [--remove-legacy] [--json]
    rigorloom mcp status [--client <client>] [--scope project|user] [--json]
    rigorloom mcp verify [--client <client>] [--scope project|user] [--allow DIR]... [--json]
    rigorloom mcp uninstall --client <client> [--scope project|user] [--legacy]
                            [--dry-run] [--json]

Exit codes:
    0  succeeded
    2  usage or validation error (unsafe --allow path, missing root from home/root, bad config)
    3  refusal or verification failure
"""
from __future__ import annotations

import argparse
import datetime as _dt
import difflib
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

try:  # Python 3.11+ stdlib
    import tomllib as _tomllib
except ImportError:  # Python 3.10 fallback handled by our stdlib TOML reader
    _tomllib = None  # type: ignore[assignment]

try:  # installed as rigorloom_runtime
    from .rt_mcp import LATEST as LATEST_PROTOCOL, cwd_fallback, package_version
    from .rt_paths import PathRefused, canonical
    from .rt_term import prepare_stdio, safe_text
except ImportError:  # a checkout, runtime/scripts on sys.path
    from rt_mcp import LATEST as LATEST_PROTOCOL, cwd_fallback, package_version
    from rt_paths import PathRefused, canonical
    from rt_term import prepare_stdio, safe_text

EXIT_OK = 0
EXIT_USAGE = 2
EXIT_REFUSED = 3

SERVER_NAME = "rigorloom"
LEGACY_SERVER_NAME = "rigorloom-runtime"
LEGACY_SCRIPT_MARKER = "mcp_server.py"
CLIENTS = ("claude-code", "codex", "cursor", "claude-desktop")
SCOPES = ("project", "user")
SUBCOMMANDS = ("setup", "status", "verify", "uninstall")

DEPRECATION_NOTICE = (
    "mcp_server.py (rigorloom-runtime) is deprecated and will be removed in 0.20; "
    "migrate to `rigorloom mcp`."
)


class SetupError(Exception):
    """Structured CLI error with exit code and actionable hint."""

    def __init__(self, code: str, message: str, *, hint: str | None = None,
                 exit_code: int = EXIT_USAGE, detail: dict[str, Any] | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.hint = hint
        self.exit_code = exit_code
        self.detail = detail or {}

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "code": self.code,
            "message": safe_text(self.message),
            "retryable": False,
        }
        if self.hint:
            out["hint"] = safe_text(self.hint)
        if self.detail:
            out["detail"] = self.detail
        return out


@dataclass(frozen=True)
class ClientTarget:
    client: str
    scope: str
    path: Path
    fmt: str  # "json" | "toml"


# ---------------------------------------------------------------------------
# client path resolution
# ---------------------------------------------------------------------------

def default_scope(client: str) -> str:
    if client in ("claude-code", "cursor"):
        return "project"
    return "user"


def supported_scopes(client: str) -> tuple[str, ...]:
    if client in ("claude-code", "cursor"):
        return ("project", "user")
    return ("user",)


def claude_desktop_config_path(
    *,
    home: Path | None = None,
    platform: str | None = None,
    env: dict[str, str] | None = None,
) -> Path:
    """OS-specific Claude Desktop configuration path."""
    home_dir = home if home is not None else Path.home()
    plat = platform if platform is not None else sys.platform
    environ = env if env is not None else os.environ
    if plat == "darwin":
        return home_dir / "Library" / "Application Support" / "Claude" / "claude_desktop_config.json"
    if plat.startswith("win") or (platform is None and os.name == "nt"):
        appdata = environ.get("APPDATA")
        base = Path(appdata) if appdata else (home_dir / "AppData" / "Roaming")
        return base / "Claude" / "claude_desktop_config.json"
    xdg = environ.get("XDG_CONFIG_HOME")
    base = Path(xdg) if xdg else (home_dir / ".config")
    return base / "Claude" / "claude_desktop_config.json"


def resolve_client_target(
    client: str,
    scope: str | None = None,
    *,
    cwd: Path | None = None,
    home: Path | None = None,
    platform: str | None = None,
    env: dict[str, str] | None = None,
    config_override: str | Path | None = None,
) -> ClientTarget:
    if client not in CLIENTS:
        raise SetupError(
            "invalid_params",
            f"Unsupported MCP client: {client!r}.",
            hint=f"Choose one of: {', '.join(CLIENTS)}.",
            exit_code=EXIT_USAGE,
        )
    chosen_scope = scope or default_scope(client)
    if chosen_scope not in supported_scopes(client):
        raise SetupError(
            "invalid_params",
            f"Client {client!r} does not support --scope {chosen_scope}.",
            hint=f"Use --scope {default_scope(client)} for {client}.",
            exit_code=EXIT_USAGE,
        )
    fmt = "toml" if client == "codex" else "json"
    if config_override is not None:
        return ClientTarget(client=client, scope=chosen_scope,
                            path=Path(config_override).expanduser(), fmt=fmt)
    cwd_dir = cwd if cwd is not None else Path.cwd()
    home_dir = home if home is not None else Path.home()
    if client == "claude-code":
        path = (cwd_dir / ".mcp.json") if chosen_scope == "project" else (home_dir / ".claude.json")
    elif client == "codex":
        path = home_dir / ".codex" / "config.toml"
    elif client == "cursor":
        path = (
            (cwd_dir / ".cursor" / "mcp.json")
            if chosen_scope == "project"
            else (home_dir / ".cursor" / "mcp.json")
        )
    else:  # claude-desktop
        path = claude_desktop_config_path(home=home_dir, platform=platform, env=env)
    return ClientTarget(client=client, scope=chosen_scope, path=path, fmt=fmt)


def all_client_targets(
    *,
    client: str | None = None,
    scope: str | None = None,
    cwd: Path | None = None,
    home: Path | None = None,
    platform: str | None = None,
    env: dict[str, str] | None = None,
    config_override: str | Path | None = None,
) -> list[ClientTarget]:
    if client is not None:
        if scope is not None or config_override is not None:
            return [resolve_client_target(
                client, scope, cwd=cwd, home=home, platform=platform,
                env=env, config_override=config_override,
            )]
        return [
            resolve_client_target(client, s, cwd=cwd, home=home, platform=platform, env=env)
            for s in supported_scopes(client)
        ]
    targets: list[ClientTarget] = []
    for c in CLIENTS:
        for s in supported_scopes(c):
            if scope is not None and s != scope:
                continue
            targets.append(resolve_client_target(
                c, s, cwd=cwd, home=home, platform=platform, env=env,
            ))
    return targets


# ---------------------------------------------------------------------------
# --allow root validation & binary command resolution
# ---------------------------------------------------------------------------

def example_allow_folder(*, windows: bool | None = None) -> str:
    is_win = (os.name == "nt") if windows is None else windows
    return "D:\\Documents" if is_win else "$HOME/Documents"


def setup_hint(client: str, *, scope: str | None = None, windows: bool | None = None) -> str:
    folder = example_allow_folder(windows=windows)
    scope_part = f" --scope {scope}" if scope else ""
    return f'rigorloom mcp setup --client {client}{scope_part} --allow "{folder}"'


def validate_allow_path(raw: str | os.PathLike, *, cwd: Path, home: Path) -> Path:
    """Validate a single --allow directory with canonical() and cwd_fallback rules."""
    text = os.fspath(raw)
    try:
        expanded = Path(text).expanduser()
    except RuntimeError as exc:
        raise SetupError("invalid_params", f"Invalid --allow path {text!r}: {exc}") from exc

    # Refuse broken symlinks explicitly so an unvalidated symlink is never granted.
    raw_abs = expanded if expanded.is_absolute() else (cwd / expanded)
    if raw_abs.is_symlink() and not raw_abs.exists():
        raise SetupError(
            "invalid_params",
            f"Refused --allow path because it is a broken symlink: {text}",
            hint="Pass an existing, valid folder to --allow.",
        )

    try:
        resolved = canonical(text, base=cwd)
    except PathRefused as exc:
        raise SetupError("invalid_params", f"Invalid --allow path {text!r}: {exc.message}") from exc

    if cwd_fallback(resolved, home) is None:
        raise SetupError(
            "unsafe_root",
            f"Refused --allow path {resolved}: home directory and filesystem roots cannot be granted.",
            hint="Pass a specific project or documents subfolder to --allow.",
        )

    if resolved.exists() and not resolved.is_dir():
        raise SetupError(
            "invalid_params",
            f"Refused --allow path {resolved}: path is a file, not a directory.",
            hint="Pass a folder path to --allow.",
        )
    return resolved


def resolve_allow_roots(
    allow: list[str] | None,
    *,
    client: str,
    scope: str | None = None,
    cwd: Path | None = None,
    home: Path | None = None,
) -> list[Path]:
    cwd_dir = cwd if cwd is not None else Path.cwd()
    home_dir = home if home is not None else Path.home()
    if allow:
        out: list[Path] = []
        seen: set[str] = set()
        for item in allow:
            resolved = validate_allow_path(item, cwd=cwd_dir, home=home_dir)
            key = os.path.normcase(str(resolved))
            if key not in seen:
                seen.add(key)
                out.append(resolved)
        return out

    fallback = cwd_fallback(cwd_dir, home_dir)
    if fallback is None:
        raise SetupError(
            "no_roots",
            f"Current working directory ({cwd_dir}) is home or a filesystem root and cannot be used as an MCP root.",
            hint=f"Run with an explicit folder: {setup_hint(client, scope=scope)}",
            exit_code=EXIT_USAGE,
        )
    return [fallback]


def resolve_server_command(
    allow_roots: list[Path],
    *,
    command_override: str | None = None,
    which_fn=shutil.which,
) -> tuple[str, list[str]]:
    """Build (command, args) for the ``rigorloom mcp`` stdio server."""
    allow_args: list[str] = []
    for root in allow_roots:
        allow_args.extend(["--allow", str(root)])

    if command_override:
        return command_override, ["mcp", *allow_args]

    found = which_fn("rigorloom")
    if found:
        return found, ["mcp", *allow_args]

    cli_py = Path(__file__).resolve().parent / "cli.py"
    return sys.executable, [str(cli_py), "mcp", *allow_args]


def extract_allow_from_args(args: list[str]) -> list[str]:
    roots: list[str] = []
    idx = 0
    while idx < len(args):
        token = args[idx]
        if token == "--allow" and idx + 1 < len(args):
            roots.append(args[idx + 1])
            idx += 2
            continue
        if token.startswith("--allow="):
            roots.append(token.split("=", 1)[1])
        idx += 1
    return roots


def is_legacy_entry(name: str, command: str | None, args: list[str] | None) -> bool:
    if name == LEGACY_SERVER_NAME:
        return True
    if command and LEGACY_SCRIPT_MARKER in str(command):
        return True
    for item in args or ():
        if LEGACY_SCRIPT_MARKER in str(item):
            return True
    return False


# ---------------------------------------------------------------------------
# JSON config adapter
# ---------------------------------------------------------------------------

def _load_json_object(text: str, path: Path) -> dict[str, Any]:
    if not text.strip():
        return {}
    try:
        parsed = json.loads(text)
    except ValueError as exc:
        raise SetupError(
            "invalid_config",
            f"Config file {path} is not valid JSON: {exc}",
            hint="Fix the JSON syntax before running rigorloom mcp setup.",
            exit_code=EXIT_USAGE,
        ) from exc
    if not isinstance(parsed, dict):
        raise SetupError(
            "invalid_config",
            f"Config file {path} must hold a JSON object at top level.",
            exit_code=EXIT_USAGE,
        )
    return parsed


def json_read_servers(text: str, path: Path) -> dict[str, dict[str, Any]]:
    data = _load_json_object(text, path)
    servers = data.get("mcpServers")
    if servers is None:
        return {}
    if not isinstance(servers, dict):
        raise SetupError(
            "invalid_config",
            f"Config file {path} has a non-object 'mcpServers' field.",
            exit_code=EXIT_USAGE,
        )
    out: dict[str, dict[str, Any]] = {}
    for name, entry in servers.items():
        if isinstance(entry, dict):
            out[str(name)] = entry
    return out


def json_upsert_server(
    text: str,
    path: Path,
    command: str,
    args: list[str],
    *,
    remove_legacy: bool = False,
) -> tuple[str, list[str]]:
    data = _load_json_object(text, path)
    servers = data.get("mcpServers")
    if servers is None:
        servers = {}
        data["mcpServers"] = servers
    elif not isinstance(servers, dict):
        raise SetupError(
            "invalid_config",
            f"Config file {path} has a non-object 'mcpServers' field.",
            exit_code=EXIT_USAGE,
        )

    removed_legacy: list[str] = []
    if remove_legacy:
        for name in list(servers.keys()):
            entry = servers.get(name)
            cmd = entry.get("command") if isinstance(entry, dict) else None
            eargs = entry.get("args") if isinstance(entry, dict) else None
            if name != SERVER_NAME and is_legacy_entry(str(name), cmd, eargs if isinstance(eargs, list) else None):
                del servers[name]
                removed_legacy.append(str(name))

    existing = servers.get(SERVER_NAME)
    new_entry: dict[str, Any] = dict(existing) if isinstance(existing, dict) else {}
    new_entry["command"] = command
    new_entry["args"] = list(args)
    servers[SERVER_NAME] = new_entry
    return json.dumps(data, ensure_ascii=False, indent=2) + "\n", removed_legacy


def json_remove_servers(
    text: str,
    path: Path,
    *,
    include_legacy: bool = False,
) -> tuple[str, list[str]]:
    data = _load_json_object(text, path)
    servers = data.get("mcpServers")
    if not isinstance(servers, dict):
        return text, []
    removed: list[str] = []
    if SERVER_NAME in servers:
        del servers[SERVER_NAME]
        removed.append(SERVER_NAME)
    if include_legacy:
        for name in list(servers.keys()):
            entry = servers.get(name)
            cmd = entry.get("command") if isinstance(entry, dict) else None
            eargs = entry.get("args") if isinstance(entry, dict) else None
            if is_legacy_entry(str(name), cmd, eargs if isinstance(eargs, list) else None):
                del servers[name]
                removed.append(str(name))
    if not removed:
        return text, []
    return json.dumps(data, ensure_ascii=False, indent=2) + "\n", removed


# ---------------------------------------------------------------------------
# Line-preserving TOML adapter (Python 3.10+ stdlib only)
# ---------------------------------------------------------------------------

_TOML_HEADER_RE = re.compile(r"^\s*(\[{1,2})\s*(.*?)\s*(\]{1,2})\s*(?:#.*)?$")
_TOML_ASSIGN_RE = re.compile(r"^\s*([A-Za-z0-9_-]+)\s*=\s*(.*)$")


def _toml_quote(value: str) -> str:
    escaped = (
        value.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\b", "\\b")
        .replace("\t", "\\t")
        .replace("\n", "\\n")
        .replace("\f", "\\f")
        .replace("\r", "\\r")
    )
    return f'"{escaped}"'


def _toml_format_args(args: list[str]) -> str:
    return "[" + ", ".join(_toml_quote(a) for a in args) + "]"


def _parse_toml_header_parts(header_inner: str) -> list[str]:
    """Split a TOML dotted table header into unquoted key segments."""
    parts: list[str] = []
    buf: list[str] = []
    in_quote: str | None = None
    escaped = False
    for ch in header_inner:
        if escaped:
            buf.append(ch)
            escaped = False
            continue
        if in_quote:
            if ch == "\\" and in_quote == '"':
                escaped = True
            elif ch == in_quote:
                in_quote = None
            else:
                buf.append(ch)
            continue
        if ch in ('"', "'"):
            in_quote = ch
        elif ch == ".":
            parts.append("".join(buf).strip())
            buf = []
        else:
            buf.append(ch)
    if buf or parts:
        parts.append("".join(buf).strip())
    return [p for p in parts if p]


def _toml_header_parts(line: str) -> list[str] | None:
    match = _TOML_HEADER_RE.match(line)
    if not match:
        return None
    # Distinguish [table] vs [[array_table]] — both start a new section.
    if len(match.group(1)) != len(match.group(3)):
        return None
    return _parse_toml_header_parts(match.group(2))


def _unquote_toml_string(raw: str) -> str | None:
    text = raw.strip()
    if len(text) < 2:
        return None
    if text[0] == "'" and text[-1] == "'":
        return text[1:-1]
    if text[0] == '"' and text[-1] == '"':
        # Decode basic TOML string escapes (compatible with JSON strings)
        try:
            return json.loads(text)
        except ValueError:
            return text[1:-1]
    return None


def _strip_toml_comment(line: str) -> str:
    in_quote: str | None = None
    escaped = False
    for idx, ch in enumerate(line):
        if escaped:
            escaped = False
            continue
        if in_quote:
            if ch == "\\" and in_quote == '"':
                escaped = True
            elif ch == in_quote:
                in_quote = None
            continue
        if ch in ('"', "'"):
            in_quote = ch
        elif ch == "#":
            return line[:idx]
    return line


def _parse_toml_string_array(raw: str) -> list[str]:
    """Parse a TOML array of strings (single-line or multi-line)."""
    inner = raw.strip()
    if inner.startswith("["):
        inner = inner[1:]
    if inner.endswith("]"):
        inner = inner[:-1]
    items: list[str] = []
    idx = 0
    length = len(inner)
    while idx < length:
        ch = inner[idx]
        if ch in " \t\r\n,":
            idx += 1
            continue
        if ch == "#":
            nl = inner.find("\n", idx)
            if nl < 0:
                break
            idx = nl + 1
            continue
        if ch in ('"', "'"):
            quote = ch
            end = idx + 1
            escaped = False
            while end < length:
                c = inner[end]
                if escaped:
                    escaped = False
                elif c == "\\" and quote == '"':
                    escaped = True
                elif c == quote:
                    break
                end += 1
            token = inner[idx:end + 1]
            unq = _unquote_toml_string(token)
            if unq is not None:
                items.append(unq)
            idx = end + 1
            continue
        idx += 1
    return items


def _brackets_balanced(text: str) -> bool:
    depth = 0
    in_quote: str | None = None
    escaped = False
    for line in text.splitlines():
        clean = _strip_toml_comment(line)
        for ch in clean:
            if escaped:
                escaped = False
                continue
            if in_quote:
                if ch == "\\" and in_quote == '"':
                    escaped = True
                elif ch == in_quote:
                    in_quote = None
                continue
            if ch in ('"', "'"):
                in_quote = ch
            elif ch == "[":
                depth += 1
            elif ch == "]":
                depth -= 1
    return depth <= 0


def toml_read_servers(text: str, path: Path) -> dict[str, dict[str, Any]]:
    """Read ``[mcp_servers.*]`` tables from TOML (uses tomllib on 3.11+, stdlib fallback on 3.10)."""
    if not text.strip():
        return {}
    if _tomllib is not None:
        try:
            parsed = _tomllib.loads(text)
        except ValueError as exc:
            raise SetupError(
                "invalid_config",
                f"Config file {path} is not valid TOML: {exc}",
                hint="Fix the TOML syntax before running rigorloom mcp setup.",
                exit_code=EXIT_USAGE,
            ) from exc
        servers = parsed.get("mcp_servers")
        if not isinstance(servers, dict):
            return {}
        return {str(k): v for k, v in servers.items() if isinstance(v, dict)}

    # Python 3.10 stdlib fallback
    servers: dict[str, dict[str, Any]] = {}
    lines = text.splitlines()
    current_server: str | None = None
    idx = 0
    while idx < len(lines):
        line = lines[idx]
        header = _toml_header_parts(line)
        if header is not None:
            if len(header) == 2 and header[0] == "mcp_servers":
                current_server = header[1]
                servers.setdefault(current_server, {})
            else:
                current_server = None
            idx += 1
            continue
        if current_server is not None:
            m = _TOML_ASSIGN_RE.match(line)
            if m:
                key, rest = m.group(1), m.group(2)
                if key == "command":
                    val = _unquote_toml_string(_strip_toml_comment(rest))
                    if val is not None:
                        servers[current_server]["command"] = val
                elif key == "args":
                    buf = [rest]
                    while not _brackets_balanced("\n".join(buf)) and idx + 1 < len(lines):
                        idx += 1
                        buf.append(lines[idx])
                    servers[current_server]["args"] = _parse_toml_string_array("\n".join(buf))
        idx += 1
    return servers


def _toml_sections(lines: list[str]) -> list[tuple[list[str] | None, int, int]]:
    """Split lines into (header_parts_or_None, start_idx, end_idx) spans."""
    spans: list[tuple[list[str] | None, int, int]] = []
    cur_header: list[str] | None = None
    cur_start = 0
    for idx, line in enumerate(lines):
        header = _toml_header_parts(line)
        if header is not None:
            if idx > cur_start or cur_header is not None:
                spans.append((cur_header, cur_start, idx))
            cur_header = header
            cur_start = idx
    spans.append((cur_header, cur_start, len(lines)))
    return spans


def _update_toml_section_lines(section_lines: list[str], command: str, args: list[str]) -> list[str]:
    """Update ``command`` and ``args`` inside an existing ``[mcp_servers.rigorloom]`` section."""
    out: list[str] = []
    saw_command = False
    saw_args = False
    idx = 0
    while idx < len(section_lines):
        line = section_lines[idx]
        if idx == 0:
            out.append(line)
            idx += 1
            continue
        m = _TOML_ASSIGN_RE.match(line)
        if m:
            key, rest = m.group(1), m.group(2)
            if key == "command":
                if not saw_command:
                    out.append(f"command = {_toml_quote(command)}")
                    saw_command = True
                idx += 1
                continue
            if key == "args":
                buf = [rest]
                while not _brackets_balanced("\n".join(buf)) and idx + 1 < len(section_lines):
                    idx += 1
                    buf.append(section_lines[idx])
                if not saw_args:
                    out.append(f"args = {_toml_format_args(args)}")
                    saw_args = True
                idx += 1
                continue
        out.append(line)
        idx += 1

    # Insert missing keys before trailing blank lines of the section.
    insert_at = len(out)
    while insert_at > 1 and not out[insert_at - 1].strip():
        insert_at -= 1
    additions: list[str] = []
    if not saw_command:
        additions.append(f"command = {_toml_quote(command)}")
    if not saw_args:
        additions.append(f"args = {_toml_format_args(args)}")
    if additions:
        out[insert_at:insert_at] = additions
    return out


def toml_upsert_server(
    text: str,
    path: Path,
    command: str,
    args: list[str],
    *,
    remove_legacy: bool = False,
) -> tuple[str, list[str]]:
    # Validate existing TOML before modifying it.
    existing_servers = toml_read_servers(text, path)
    legacy_names: set[str] = set()
    if remove_legacy:
        for name, entry in existing_servers.items():
            if name != SERVER_NAME and is_legacy_entry(
                name,
                entry.get("command") if isinstance(entry.get("command"), str) else None,
                entry.get("args") if isinstance(entry.get("args"), list) else None,
            ):
                legacy_names.add(name)

    eol = "\r\n" if "\r\n" in text else "\n"
    if not text.strip():
        block = [
            f"[mcp_servers.{SERVER_NAME}]",
            f"command = {_toml_quote(command)}",
            f"args = {_toml_format_args(args)}",
        ]
        return eol.join(block) + eol, []

    lines = text.splitlines()
    spans = _toml_sections(lines)
    new_lines: list[str] = []
    updated = False
    removed_legacy: list[str] = []

    for header, start, end in spans:
        chunk = lines[start:end]
        if header is not None and len(header) >= 2 and header[0] == "mcp_servers":
            if header[1] in legacy_names:
                if len(header) == 2 and header[1] not in removed_legacy:
                    removed_legacy.append(header[1])
                continue
            if len(header) == 2 and header[1] == SERVER_NAME:
                new_lines.extend(_update_toml_section_lines(chunk, command, args))
                updated = True
                continue
        new_lines.extend(chunk)

    if not updated:
        while new_lines and not new_lines[-1].strip():
            new_lines.pop()
        if new_lines:
            new_lines.append("")
        new_lines.extend([
            f"[mcp_servers.{SERVER_NAME}]",
            f"command = {_toml_quote(command)}",
            f"args = {_toml_format_args(args)}",
        ])

    return eol.join(new_lines).rstrip("\r\n") + eol, removed_legacy


def toml_remove_servers(
    text: str,
    path: Path,
    *,
    include_legacy: bool = False,
) -> tuple[str, list[str]]:
    if not text.strip():
        return text, []
    existing_servers = toml_read_servers(text, path)
    to_remove: set[str] = set()
    if SERVER_NAME in existing_servers:
        to_remove.add(SERVER_NAME)
    if include_legacy:
        for name, entry in existing_servers.items():
            if is_legacy_entry(
                name,
                entry.get("command") if isinstance(entry.get("command"), str) else None,
                entry.get("args") if isinstance(entry.get("args"), list) else None,
            ):
                to_remove.add(name)
    if not to_remove:
        return text, []

    eol = "\r\n" if "\r\n" in text else "\n"
    lines = text.splitlines()
    spans = _toml_sections(lines)
    new_lines: list[str] = []
    removed: list[str] = []

    for header, start, end in spans:
        if header is not None and len(header) >= 2 and header[0] == "mcp_servers" and header[1] in to_remove:
            if len(header) == 2 and header[1] not in removed:
                removed.append(header[1])
            continue
        new_lines.extend(lines[start:end])

    # Tidy trailing blank lines without stripping comments/content.
    while len(new_lines) >= 2 and not new_lines[-1].strip() and not new_lines[-2].strip():
        new_lines.pop()
    result = eol.join(new_lines).rstrip("\r\n")
    return (result + eol) if result else "", removed


# ---------------------------------------------------------------------------
# Atomic write & backup
# ---------------------------------------------------------------------------

def _backup_path(target: Path) -> Path:
    stamp = _dt.datetime.now(_dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    candidate = target.with_name(f"{target.name}.bak.{stamp}")
    if not candidate.exists():
        return candidate
    return target.with_name(f"{target.name}.bak.{stamp}-{secrets.token_hex(3)}")


def write_config_atomically(target: Path, new_text: str) -> Path | None:
    """Create a timestamped backup if target exists, then atomically replace target."""
    target.parent.mkdir(parents=True, exist_ok=True)
    backup: Path | None = None
    mode: int | None = None
    if target.exists():
        try:
            mode = target.stat().st_mode & 0o777
        except OSError:
            mode = None
        backup = _backup_path(target)
        shutil.copy2(target, backup)

    temp = target.with_name(f".rl-mcp-{secrets.token_hex(6)}.tmp")
    data = new_text.encode("utf-8")
    try:
        with open(temp, "xb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        if mode is not None and os.name != "nt":
            try:
                os.chmod(temp, mode)
            except OSError:
                pass
        os.replace(temp, target)
    except BaseException:
        try:
            if temp.exists():
                temp.unlink()
        except OSError:
            pass
        raise
    return backup


def render_diff(old_text: str, new_text: str, path: Path) -> str:
    diff_lines = list(difflib.unified_diff(
        old_text.splitlines(keepends=True),
        new_text.splitlines(keepends=True),
        fromfile=f"{path} (before)" if old_text else "/dev/null",
        tofile=f"{path} (after)",
    ))
    return "".join(diff_lines)


# ---------------------------------------------------------------------------
# Live stdio MCP handshake verification
# ---------------------------------------------------------------------------

def _read_line_with_timeout(stream, timeout: float) -> bytes | None:
    result: list[bytes] = []
    err: list[BaseException] = []

    def _reader():
        try:
            result.append(stream.readline())
        except BaseException as exc:  # noqa: BLE001
            err.append(exc)

    thread = threading.Thread(target=_reader, daemon=True)
    thread.start()
    thread.join(timeout)
    if thread.is_alive():
        return None
    if err:
        raise err[0]
    return result[0] if result else b""


def verify_stdio_server(
    command: str,
    args: list[str],
    *,
    timeout: float = 15.0,
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Spawn ``[command, *args]`` and run a real MCP ``initialize`` + ``tools/list`` check."""
    argv = [command, *args]
    run_env = dict(os.environ) if env is None else dict(env)
    try:
        proc = subprocess.Popen(
            argv,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd=str(cwd) if cwd is not None else None,
            env=run_env,
        )
    except OSError as exc:
        return {
            "ok": False,
            "command": command,
            "args": list(args),
            "error": f"Failed to launch server command {command!r}: {exc}",
        }

    assert proc.stdin is not None and proc.stdout is not None and proc.stderr is not None
    stderr_chunks: list[bytes] = []

    def _drain_stderr():
        try:
            stderr_chunks.append(proc.stderr.read())
        except OSError:
            pass

    err_thread = threading.Thread(target=_drain_stderr, daemon=True)
    err_thread.start()

    def _send(payload: dict[str, Any]) -> None:
        raw = (json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8")
        proc.stdin.write(raw)
        proc.stdin.flush()

    def _recv_response(expected_id: int) -> dict[str, Any]:
        deadline = timeout
        while True:
            line = _read_line_with_timeout(proc.stdout, deadline)
            if line is None:
                raise TimeoutError(f"Timed out waiting for JSON-RPC response id={expected_id}")
            if not line:
                raise RuntimeError("Server closed stdout before answering")
            frame = json.loads(line.decode("utf-8"))
            if frame.get("id") == expected_id and "method" not in frame:
                return frame

    try:
        _send({
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": LATEST_PROTOCOL,
                "capabilities": {},
                "clientInfo": {"name": "rigorloom-mcp-verify", "version": package_version()},
            },
        })
        init_resp = _recv_response(1)
        if "result" not in init_resp:
            raise RuntimeError(f"initialize failed: {init_resp.get('error')}")
        init_result = init_resp["result"]
        _send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        _send({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
        tools_resp = _recv_response(2)
        if "result" not in tools_resp:
            raise RuntimeError(f"tools/list failed: {tools_resp.get('error')}")
        tools = tools_resp["result"].get("tools") or []
        tool_names = [t.get("name") for t in tools if isinstance(t, dict) and t.get("name")]
        if not tool_names:
            raise RuntimeError("Server returned an empty tools list")
        return {
            "ok": True,
            "command": command,
            "args": list(args),
            "protocolVersion": init_result.get("protocolVersion"),
            "serverInfo": init_result.get("serverInfo"),
            "toolCount": len(tool_names),
            "tools": tool_names,
        }
    except Exception as exc:  # noqa: BLE001
        stderr_text = b"".join(stderr_chunks).decode("utf-8", errors="replace").strip()
        return {
            "ok": False,
            "command": command,
            "args": list(args),
            "error": str(exc),
            "stderr": stderr_text[-1000:] if stderr_text else "",
        }
    finally:
        try:
            proc.stdin.close()
        except OSError:
            pass
        try:
            proc.wait(timeout=3.0)
        except subprocess.TimeoutExpired:
            proc.terminate()
            try:
                proc.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                proc.kill()
        err_thread.join(timeout=1.0)


# ---------------------------------------------------------------------------
# Inspection / status logic
# ---------------------------------------------------------------------------

def inspect_target(target: ClientTarget, *, home: Path, cwd: Path) -> dict[str, Any]:
    exists = target.path.exists()
    entry_info: dict[str, Any] | None = None
    legacy_entries: list[dict[str, Any]] = []
    warnings: list[str] = []
    parse_error: str | None = None

    if exists:
        try:
            text = target.path.read_text(encoding="utf-8")
            servers = (
                toml_read_servers(text, target.path)
                if target.fmt == "toml"
                else json_read_servers(text, target.path)
            )
        except (OSError, UnicodeDecodeError, SetupError) as exc:
            parse_error = exc.message if isinstance(exc, SetupError) else str(exc)
            servers = {}
            warnings.append(f"Could not read config: {parse_error}")

        for name, entry in servers.items():
            cmd = entry.get("command") if isinstance(entry.get("command"), str) else None
            raw_args = entry.get("args")
            eargs = [str(a) for a in raw_args] if isinstance(raw_args, list) else []
            if name == SERVER_NAME:
                allow = extract_allow_from_args(eargs)
                entry_info = {
                    "name": name,
                    "command": cmd,
                    "args": eargs,
                    "allow": allow,
                }
                if not allow:
                    warnings.append(
                        f"Configured '{SERVER_NAME}' has no --allow folder; "
                        f"re-run `{setup_hint(target.client, scope=target.scope)}` to avoid no_roots errors."
                    )
                else:
                    for folder in allow:
                        try:
                            validate_allow_path(folder, cwd=cwd, home=home)
                        except SetupError as exc:
                            warnings.append(f"Unsafe --allow folder {folder!r}: {exc.message}")
            elif is_legacy_entry(name, cmd, eargs):
                legacy_entries.append({
                    "name": name,
                    "command": cmd,
                    "args": eargs,
                })
                warnings.append(
                    f"Legacy entry '{name}' uses deprecated mcp_server.py (removed in 0.20). "
                    f"Migrate with: {setup_hint(target.client, scope=target.scope)} --remove-legacy"
                )

    return {
        "client": target.client,
        "scope": target.scope,
        "path": str(target.path),
        "format": target.fmt,
        "exists": exists,
        "configured": entry_info is not None,
        "entry": entry_info,
        "legacy": legacy_entries,
        "warnings": warnings,
        "parseError": parse_error,
    }


# ---------------------------------------------------------------------------
# Subcommand handlers
# ---------------------------------------------------------------------------

def cmd_setup(args, *, cwd: Path, home: Path) -> tuple[dict[str, Any], int]:
    target = resolve_client_target(
        args.client,
        args.scope,
        cwd=cwd,
        home=home,
        config_override=args.config,
    )
    allow_roots = resolve_allow_roots(
        args.allow,
        client=target.client,
        scope=args.scope,
        cwd=cwd,
        home=home,
    )
    command, cmd_args = resolve_server_command(allow_roots, command_override=args.command)

    old_text = ""
    if target.path.exists():
        try:
            old_text = target.path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            raise SetupError("io_error", f"Could not read {target.path}: {exc}", exit_code=EXIT_REFUSED) from exc

    # Check for legacy entries before writing so we can warn or migrate.
    existing_servers = (
        toml_read_servers(old_text, target.path)
        if target.fmt == "toml"
        else json_read_servers(old_text, target.path)
    ) if old_text.strip() else {}
    legacy_found = [
        name for name, entry in existing_servers.items()
        if name != SERVER_NAME and is_legacy_entry(
            name,
            entry.get("command") if isinstance(entry.get("command"), str) else None,
            entry.get("args") if isinstance(entry.get("args"), list) else None,
        )
    ]

    if target.fmt == "toml":
        new_text, removed_legacy = toml_upsert_server(
            old_text, target.path, command, cmd_args, remove_legacy=args.remove_legacy,
        )
    else:
        new_text, removed_legacy = json_upsert_server(
            old_text, target.path, command, cmd_args, remove_legacy=args.remove_legacy,
        )

    diff_text = render_diff(old_text, new_text, target.path)
    warnings: list[str] = []
    for root in allow_roots:
        if not root.exists():
            warnings.append(f"Allowed folder does not exist yet: {root}")
    if legacy_found and not args.remove_legacy:
        warnings.append(
            f"Legacy entry {', '.join(legacy_found)} found ({DEPRECATION_NOTICE}) "
            f"Re-run with --remove-legacy to clean it up."
        )

    backup_path: Path | None = None
    verify_result: dict[str, Any] | None = None
    exit_code = EXIT_OK

    if not args.dry_run:
        backup_path = write_config_atomically(target.path, new_text)
        if args.verify:
            verify_result = verify_stdio_server(command, cmd_args, timeout=args.timeout, cwd=cwd)
            if not verify_result.get("ok"):
                exit_code = EXIT_REFUSED

    result: dict[str, Any] = {
        "client": target.client,
        "scope": target.scope,
        "path": str(target.path),
        "format": target.fmt,
        "dryRun": bool(args.dry_run),
        "command": command,
        "args": cmd_args,
        "allow": [str(p) for p in allow_roots],
        "backupPath": str(backup_path) if backup_path is not None else None,
        "legacyDetected": legacy_found,
        "legacyRemoved": removed_legacy,
        "warnings": warnings,
        "diff": diff_text,
        "verified": verify_result,
    }
    return result, exit_code


def cmd_status(args, *, cwd: Path, home: Path) -> tuple[dict[str, Any], int]:
    targets = all_client_targets(
        client=args.client,
        scope=args.scope,
        cwd=cwd,
        home=home,
        config_override=args.config,
    )
    items = [inspect_target(t, home=home, cwd=cwd) for t in targets]
    configured_count = sum(1 for item in items if item["configured"])
    legacy_count = sum(len(item["legacy"]) for item in items)
    return {
        "clients": items,
        "configuredCount": configured_count,
        "legacyCount": legacy_count,
    }, EXIT_OK


def cmd_verify(args, *, cwd: Path, home: Path) -> tuple[dict[str, Any], int]:
    checks: list[dict[str, Any]] = []
    if args.client or args.config:
        client = args.client or "claude-code"
        target = resolve_client_target(
            client, args.scope, cwd=cwd, home=home, config_override=args.config,
        )
        info = inspect_target(target, home=home, cwd=cwd)
        if not info["configured"] or not info["entry"]:
            raise SetupError(
                "not_configured",
                f"No '{SERVER_NAME}' MCP entry found in {target.path}.",
                hint=f"Run: {setup_hint(target.client, scope=args.scope)}",
                exit_code=EXIT_REFUSED,
            )
        entry = info["entry"]
        res = verify_stdio_server(
            entry["command"], entry["args"], timeout=args.timeout, cwd=cwd,
        )
        checks.append({
            "client": target.client,
            "scope": target.scope,
            "path": str(target.path),
            **res,
        })
    elif args.allow:
        allow_roots = resolve_allow_roots(args.allow, client="claude-code", cwd=cwd, home=home)
        command, cmd_args = resolve_server_command(allow_roots, command_override=args.command)
        res = verify_stdio_server(command, cmd_args, timeout=args.timeout, cwd=cwd)
        checks.append({"client": None, "scope": None, "path": None, **res})
    else:
        targets = all_client_targets(scope=args.scope, cwd=cwd, home=home)
        configured = [
            (t, inspect_target(t, home=home, cwd=cwd))
            for t in targets
        ]
        configured = [(t, info) for t, info in configured if info["configured"] and info["entry"]]
        if not configured:
            # Fall back to direct probe if cwd is a safe root; otherwise refuse with setup hint.
            fallback = cwd_fallback(cwd, home)
            if fallback is None:
                raise SetupError(
                    "not_configured",
                    "No configured MCP client found and current directory is not a safe root.",
                    hint=f"Run: {setup_hint('claude-code')}",
                    exit_code=EXIT_REFUSED,
                )
            command, cmd_args = resolve_server_command([fallback], command_override=args.command)
            res = verify_stdio_server(command, cmd_args, timeout=args.timeout, cwd=cwd)
            checks.append({"client": None, "scope": None, "path": None, **res})
        else:
            for target, info in configured:
                entry = info["entry"]
                res = verify_stdio_server(
                    entry["command"], entry["args"], timeout=args.timeout, cwd=cwd,
                )
                checks.append({
                    "client": target.client,
                    "scope": target.scope,
                    "path": str(target.path),
                    **res,
                })

    all_ok = all(item.get("ok") for item in checks)
    return {"checks": checks, "allOk": all_ok}, (EXIT_OK if all_ok else EXIT_REFUSED)


def cmd_uninstall(args, *, cwd: Path, home: Path) -> tuple[dict[str, Any], int]:
    target = resolve_client_target(
        args.client,
        args.scope,
        cwd=cwd,
        home=home,
        config_override=args.config,
    )
    if not target.path.exists():
        return {
            "client": target.client,
            "scope": target.scope,
            "path": str(target.path),
            "dryRun": bool(args.dry_run),
            "removed": [],
            "backupPath": None,
            "diff": "",
        }, EXIT_OK

    try:
        old_text = target.path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise SetupError("io_error", f"Could not read {target.path}: {exc}", exit_code=EXIT_REFUSED) from exc

    if target.fmt == "toml":
        new_text, removed = toml_remove_servers(old_text, target.path, include_legacy=args.legacy)
    else:
        new_text, removed = json_remove_servers(old_text, target.path, include_legacy=args.legacy)

    diff_text = render_diff(old_text, new_text, target.path) if removed else ""
    backup_path: Path | None = None
    if removed and not args.dry_run:
        backup_path = write_config_atomically(target.path, new_text)

    return {
        "client": target.client,
        "scope": target.scope,
        "path": str(target.path),
        "dryRun": bool(args.dry_run),
        "removed": removed,
        "backupPath": str(backup_path) if backup_path is not None else None,
        "diff": diff_text,
    }, EXIT_OK


# ---------------------------------------------------------------------------
# Human output formatting
# ---------------------------------------------------------------------------

def _print_setup(result: dict[str, Any]) -> None:
    prefix = "[dry-run] " if result["dryRun"] else ""
    print(f"{prefix}MCP client: {result['client']} ({result['scope']})")
    print(f"  config : {result['path']}")
    print(f"  command: {result['command']} {' '.join(result['args'])}")
    print(f"  allow  : {', '.join(result['allow'])}")
    if result.get("backupPath"):
        print(f"  backup : {result['backupPath']}")
    if result.get("legacyRemoved"):
        print(f"  removed legacy: {', '.join(result['legacyRemoved'])}")
    for warning in result.get("warnings") or ():
        print(f"  warning: {warning}")
    if result["dryRun"] and result.get("diff"):
        print("\n" + result["diff"].rstrip())
    verified = result.get("verified")
    if verified is not None:
        if verified.get("ok"):
            info = verified.get("serverInfo") or {}
            print(
                f"  verify : OK ({info.get('name', SERVER_NAME)} {info.get('version', '')}, "
                f"protocol {verified.get('protocolVersion')}, {verified.get('toolCount')} tools)"
            )
        else:
            print(f"  verify : FAILED ({verified.get('error')})")


def _print_status(result: dict[str, Any]) -> None:
    for item in result["clients"]:
        state = "configured" if item["configured"] else ("exists" if item["exists"] else "not found")
        print(f"{item['client']} ({item['scope']}): {state}  [{item['path']}]")
        if item["entry"]:
            allow = ", ".join(item["entry"]["allow"]) or "(none)"
            print(f"  command: {item['entry']['command']} {' '.join(item['entry']['args'])}")
            print(f"  allow  : {allow}")
        for leg in item["legacy"]:
            print(f"  legacy : {leg['name']} (deprecated mcp_server.py; removed in 0.20)")
        for warning in item["warnings"]:
            print(f"  warning: {warning}")


def _print_verify(result: dict[str, Any]) -> None:
    for item in result["checks"]:
        label = f"{item['client']} ({item['scope']})" if item.get("client") else "direct"
        if item.get("ok"):
            info = item.get("serverInfo") or {}
            print(
                f"{label}: OK — {info.get('name', SERVER_NAME)} {info.get('version', '')} "
                f"(protocol {item.get('protocolVersion')}, {item.get('toolCount')} tools)"
            )
        else:
            print(f"{label}: FAILED — {item.get('error')}")


def _print_uninstall(result: dict[str, Any]) -> None:
    prefix = "[dry-run] " if result["dryRun"] else ""
    if not result["removed"]:
        print(f"{prefix}Nothing to remove in {result['path']}.")
        return
    print(f"{prefix}Removed {', '.join(result['removed'])} from {result['path']}.")
    if result.get("backupPath"):
        print(f"  backup: {result['backupPath']}")
    if result["dryRun"] and result.get("diff"):
        print("\n" + result["diff"].rstrip())


# ---------------------------------------------------------------------------
# Argument parser and entrypoint
# ---------------------------------------------------------------------------

class _SilentParser(argparse.ArgumentParser):
    def error(self, message: str):
        raise SetupError("invalid_params", message, exit_code=EXIT_USAGE)


def build_parser() -> argparse.ArgumentParser:
    parser = _SilentParser(
        prog="rigorloom mcp",
        description="Configure, inspect, verify, or remove Rigorloom MCP client registrations.",
    )
    sub = parser.add_subparsers(dest="subcommand", required=True)

    p_setup = sub.add_parser("setup", help="Register rigorloom MCP server in a client config")
    p_setup.add_argument("--client", required=True, choices=CLIENTS,
                         help="Target MCP client")
    p_setup.add_argument("--allow", action="append", default=[], metavar="DIR",
                         help="Allowed document folder (repeatable; defaults to cwd if safe)")
    p_setup.add_argument("--scope", choices=SCOPES, default=None,
                         help="Config scope (project or user; default depends on client)")
    p_setup.add_argument("--config", default=None, metavar="PATH",
                         help="Override target config file path")
    p_setup.add_argument("--command", default=None, metavar="CMD",
                         help="Override rigorloom executable command")
    p_setup.add_argument("--dry-run", action="store_true",
                         help="Preview config diff without modifying disk")
    p_setup.add_argument("--verify", action=argparse.BooleanOptionalAction, default=True,
                         help="Run stdio initialize + tools/list handshake after setup (default: enabled)")
    p_setup.add_argument("--remove-legacy", action="store_true",
                         help="Also remove deprecated rigorloom-runtime (mcp_server.py) entries")
    p_setup.add_argument("--timeout", type=float, default=15.0,
                         help="Handshake verification timeout in seconds (default: 15)")
    p_setup.add_argument("--json", action="store_true",
                         help="Emit machine-readable JSON output")

    p_status = sub.add_parser("status", help="Show MCP registration status and legacy warnings")
    p_status.add_argument("--client", choices=CLIENTS, default=None,
                          help="Filter to a single client")
    p_status.add_argument("--scope", choices=SCOPES, default=None,
                          help="Filter to a single scope (project or user)")
    p_status.add_argument("--config", default=None, metavar="PATH",
                          help="Inspect a specific config file path (requires --client)")
    p_status.add_argument("--json", action="store_true",
                          help="Emit machine-readable JSON output")

    p_verify = sub.add_parser("verify", help="Run a live stdio initialize + tools/list check")
    p_verify.add_argument("--client", choices=CLIENTS, default=None,
                          help="Verify a specific configured client")
    p_verify.add_argument("--scope", choices=SCOPES, default=None,
                          help="Config scope (project or user)")
    p_verify.add_argument("--config", default=None, metavar="PATH",
                          help="Verify a specific config file path")
    p_verify.add_argument("--allow", action="append", default=[], metavar="DIR",
                          help="Verify directly with these allowed folders")
    p_verify.add_argument("--command", default=None, metavar="CMD",
                          help="Override rigorloom executable command for direct verify")
    p_verify.add_argument("--timeout", type=float, default=15.0,
                          help="Handshake timeout in seconds (default: 15)")
    p_verify.add_argument("--json", action="store_true",
                          help="Emit machine-readable JSON output")

    p_uninst = sub.add_parser("uninstall", help="Remove rigorloom MCP server from a client config")
    p_uninst.add_argument("--client", required=True, choices=CLIENTS,
                          help="Target MCP client")
    p_uninst.add_argument("--scope", choices=SCOPES, default=None,
                          help="Config scope (project or user)")
    p_uninst.add_argument("--config", default=None, metavar="PATH",
                          help="Override target config file path")
    p_uninst.add_argument("--legacy", action="store_true",
                          help="Also remove deprecated rigorloom-runtime (mcp_server.py) entries")
    p_uninst.add_argument("--dry-run", action="store_true",
                          help="Preview removal without modifying disk")
    p_uninst.add_argument("--json", action="store_true",
                          help="Emit machine-readable JSON output")

    return parser


def _emit_json(payload: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
    sys.stdout.flush()


def main(
    argv: list[str] | None = None,
    *,
    cwd: Path | None = None,
    home: Path | None = None,
) -> int:
    prepare_stdio()
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    want_json = "--json" in raw_argv
    subcmd = raw_argv[0] if raw_argv and raw_argv[0] in SUBCOMMANDS else None
    cmd_label = f"mcp {subcmd}" if subcmd else "mcp"

    parser = build_parser()
    try:
        args = parser.parse_args(raw_argv)
    except SystemExit as exc:
        return int(exc.code or 0)
    except SetupError as exc:
        if want_json:
            _emit_json({"ok": False, "command": cmd_label, "error": exc.to_dict()})
        else:
            sys.stderr.write(f"Error: {safe_text(exc.message)}\n")
            if exc.hint:
                sys.stderr.write(f"  {safe_text(exc.hint)}\n")
        return exc.exit_code

    cwd_dir = cwd if cwd is not None else Path.cwd()
    home_dir = home if home is not None else Path.home()

    try:
        if args.subcommand == "setup":
            result, code = cmd_setup(args, cwd=cwd_dir, home=home_dir)
        elif args.subcommand == "status":
            result, code = cmd_status(args, cwd=cwd_dir, home=home_dir)
        elif args.subcommand == "verify":
            result, code = cmd_verify(args, cwd=cwd_dir, home=home_dir)
        elif args.subcommand == "uninstall":
            result, code = cmd_uninstall(args, cwd=cwd_dir, home=home_dir)
        else:
            raise SetupError("invalid_params", f"Unknown subcommand: {args.subcommand!r}")
    except SetupError as exc:
        if args.json:
            _emit_json({"ok": False, "command": f"mcp {args.subcommand}", "error": exc.to_dict()})
        else:
            sys.stderr.write(f"Error: {safe_text(exc.message)}\n")
            if exc.hint:
                sys.stderr.write(f"  {safe_text(exc.hint)}\n")
        return exc.exit_code

    ok = code == EXIT_OK
    if args.json:
        _emit_json({"ok": ok, "command": f"mcp {args.subcommand}", "result": result})
    else:
        if args.subcommand == "setup":
            _print_setup(result)
        elif args.subcommand == "status":
            _print_status(result)
        elif args.subcommand == "verify":
            _print_verify(result)
        elif args.subcommand == "uninstall":
            _print_uninstall(result)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
