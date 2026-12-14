#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Shared, behavior-neutral frame helpers for deterministic checkers."""
from __future__ import annotations

import argparse
import html
import json
from pathlib import Path
import re
import sys
from typing import Any, Callable, Iterable, Iterator, Mapping, MutableMapping, Sequence
import zipfile


EXIT_PASS = 0
EXIT_USAGE = 2
EXIT_HARD = 3
VALID_EXIT_CODES = frozenset({EXIT_PASS, EXIT_USAGE, EXIT_HARD})


def _utf8_stdio() -> None:
    """Make Korean JSON safe on Windows consoles; no-op when unsupported."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass


def exit_code(*, hard: Sequence[Any] = (), usage: bool = False) -> int:
    """Map checker state to the repository's stable 0/2/3 exit contract."""
    if usage:
        return EXIT_USAGE
    return EXIT_HARD if hard else EXIT_PASS


#: The declared-mode value that means "trust the derived state".
STATE_MODE_AUTO = "auto"

#: Every rule's outcome, one word each. Shared rather than copied per checker
#: (T101: one vocabulary, never two) — T118 introduced it in check_grant and
#: T119 lifted it here so check_hr and check_minwon report the same shape.
RULE_STATES = ("hard", "warn", "skipped", "clean")


def rule_states(rules, hard, warn, skipped) -> dict:
    """rule name -> "hard" | "warn" | "skipped" | "clean", for every rule.

    ``rules`` is the checker's own name inventory, so a rule that never appears
    in any bucket is reported ``clean`` — the thing the old "absent from the
    verdict means it passed" convention tried to express by silence, and could
    not (T118: a name is also written as a positive acknowledgment and as a
    permanent skipped row).

    Precedence is severity first: a rule that fired somewhere is reported by its
    worst outcome, so a skip elsewhere can never mask a finding.
    """
    seen: dict = {}
    for bucket, rows in (("hard", hard), ("warn", warn), ("skipped", skipped)):
        for row in rows or ():
            name = row.get("code") or row.get("rule")
            if name in rules and name not in seen:
                seen[name] = bucket
    return {name: seen.get(name, "clean") for name in rules}


def resolve_state(classification: MutableMapping[str, Any],
                  mode: str) -> Mapping[str, Any] | None:
    """Apply a declared ``--mode`` over a derived state, loudly (T103).

    Every work-type checker derives a document state and then lets ``--mode``
    force it. All four recorded the override in ``state_used`` and none of them
    ever said the two DISAGREED, so a declared mode that contradicts the
    evidence was visible only to a reader who thought to compare two sibling
    keys — and ``document.state`` is the obvious one to read.

    That silence has teeth. Declaring ``final`` on a document the checker reads
    as ``blank`` makes every "you left the form's own guidance in the packet"
    rule fire on content the blank form shipped with; declaring ``blank`` on a
    filled one suppresses those rules instead. Neither is a defect of the
    document, so neither is HARD — it is a declaration disagreeing with the
    evidence, which is a WARN that names both values.

    Mutates ``classification`` to carry ``mode`` and ``state_used`` as before,
    and returns the contradiction row to append, or ``None``.
    """
    derived = classification.get("state")
    state = derived if mode == STATE_MODE_AUTO else mode
    classification["mode"] = mode
    classification["state_used"] = state
    if mode == STATE_MODE_AUTO or mode == derived:
        return None
    classification["state_declaration_conflict"] = True
    return {
        "code": "document_state_declared_against_evidence",
        "msg": ("--mode declared %r but this document reads as %r (%s), and the "
                "declared value is what gates the state-dependent rules — so "
                "findings below may name content the form itself shipped with, "
                "or may be suppressed on a document that is further along than "
                "declared" % (mode, derived,
                              classification.get("state_basis") or "no basis")),
        "declared_mode": mode,
        "derived_state": derived,
        "state_basis": classification.get("state_basis"),
    }


def verdict_skeleton(
    workspace: Any,
    checker: str | None,
    *,
    hard: Sequence[Mapping[str, Any]] = (),
    warn: Sequence[Mapping[str, Any]] = (),
    counts: Mapping[str, Any] | None = None,
    extra: Mapping[str, Any] | None = None,
    ok: bool | None = None,
    verdict: str | None = None,
) -> dict[str, Any]:
    """Build the common verdict shape while allowing checker-specific fields."""
    hard_items = list(hard)
    warn_items = list(warn)
    passed = not hard_items if ok is None else bool(ok)
    payload: dict[str, Any] = {"ok": passed, "workspace": workspace}
    if checker is not None:
        payload["checker"] = checker
    if extra:
        payload.update(extra)
    payload["hard"] = hard_items
    payload["warn"] = warn_items
    payload["counts"] = dict(
        counts
        if counts is not None
        else {"hard": len(hard_items), "warn": len(warn_items)}
    )
    payload["verdict"] = verdict or ("pass" if passed else "fail")
    return payload


def usage_error(
    workspace: Any,
    checker: str | None,
    message: str,
    *,
    counts: Mapping[str, Any] | None = None,
    extra: Mapping[str, Any] | None = None,
    minimal: bool = False,
) -> tuple[dict[str, Any], int]:
    """Return a usage verdict, including a legacy-minimal compatibility mode."""
    if minimal:
        return {"ok": False, "error": message}, EXIT_USAGE
    payload = verdict_skeleton(
        workspace,
        checker,
        hard=(),
        warn=(),
        counts=counts,
        extra={"error": message, **dict(extra or {})},
        ok=False,
        verdict="usage_error",
    )
    return payload, EXIT_USAGE


def dump_json(payload: Mapping[str, Any]) -> str:
    """Render checker JSON strictly: UTF-8 text and no NaN/Infinity tokens."""
    return json.dumps(
        payload,
        ensure_ascii=False,
        indent=2,
        allow_nan=False,
    )


def emit_verdict(
    verdict: Mapping[str, Any],
    code: int,
    out: str | Path | None = None,
    *,
    create_parent: bool = False,
) -> int:
    """Write/print one strict verdict and return its checker exit code."""
    rendered = dump_json(verdict)
    if out:
        target = Path(out)
        if create_parent:
            target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(rendered, encoding="utf-8")
    print(rendered)
    return code


def cli_main(
    parser: argparse.ArgumentParser,
    invoke: Callable[[argparse.Namespace], tuple[dict[str, Any], int]],
    argv: Sequence[str] | None = None,
    *,
    add_out: bool = True,
    create_out_parent: bool = False,
) -> int:
    """Parse arguments, invoke a checker adapter, and emit its strict JSON.

    The cp949 guard runs HERE, before ``parse_args``, because ``parse_args``
    is where ``--help`` prints and exits: an em-dash in a parser description
    killed ``--help`` with ``UnicodeEncodeError`` on a Korean-locale Windows
    console. Every checker that routes through ``cli_main`` is covered by
    construction; the ones with a hand-rolled main call ``_utf8_stdio()``
    themselves (swept and pinned by ``tests/test_cli_cp949_help.py``).
    """
    _utf8_stdio()
    if add_out and not any(action.dest == "out" for action in parser._actions):
        parser.add_argument("--out", default=None, help="write verdict JSON here")
    args = parser.parse_args(argv)
    verdict, code = invoke(args)
    return emit_verdict(
        verdict,
        code,
        getattr(args, "out", None) if add_out else None,
        create_parent=create_out_parent,
    )


# --------------------------------------------------------------------------- #
# Shared form-checker helpers (pure stdlib at import time; lazy engine imports)
# --------------------------------------------------------------------------- #
_WS_RE = re.compile(r"\s+")
_SECTION_MEMBER_RE = re.compile(r"^Contents/section\d*\.xml$", re.IGNORECASE)
_HEADER_MEMBER = "Contents/header.xml"


def _import_check_residue():
    """Lazily import sibling ``check_residue`` without requiring sys.path setup."""
    scripts_dir = str(Path(__file__).resolve().parent)
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    import check_residue  # noqa: PLC0415

    return check_residue


def load_json_object(
    path: Path | str,
    label: str,
    *,
    error_cls: type[Exception] = ValueError,
) -> dict[str, Any]:
    """Load a UTF-8 JSON file and require a top-level JSON object."""
    try:
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise error_cls(f"{label} not found: {path}")
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise error_cls(f"{label} unreadable: {exc}")
    if not isinstance(payload, dict):
        raise error_cls(f"{label} must be a JSON object: {path}")
    return payload


def load_scalar_fill_map(
    path: Path | str | None,
    *,
    error_cls: type[Exception] = ValueError,
) -> dict[str, Any] | None:
    """Load an operator-declared fill map and require string -> scalar entries."""
    if path is None:
        return None
    check_residue = _import_check_residue()
    payload, error = check_residue.load_fill_map(Path(path))
    if error:
        raise error_cls(error)
    for key, value in payload.items():
        if not isinstance(key, str) or not isinstance(value, (str, int, float)):
            raise error_cls(
                "fill map must map strings to scalar values "
                f"(offending key {key!r})"
            )
    return payload


def declared_values(fill_map: Mapping[str, Any] | None) -> list[str]:
    """Return non-blank stringified values from an operator fill map."""
    if not fill_map:
        return []
    return [str(value) for value in fill_map.values() if str(value).strip()]


def extract_terms(
    vocabulary: Mapping[str, Any],
    section: str,
    key: str,
) -> list[str]:
    """Read a non-blank string list (or single string) from vocabulary.sections."""
    spec = (vocabulary.get("sections") or {}).get(section) or {}
    value = spec.get(key) or []
    if isinstance(value, str):
        value = [value]
    return [item for item in value if isinstance(item, str) and item.strip()]


def dedupe_items(items: Iterable[Any]) -> list[Any]:
    """Return truthy items in first-seen order without duplicates in O(n)."""
    return list(dict.fromkeys(item for item in items if item))


def normalize_ws(text: str | None) -> str:
    """Collapse internal whitespace runs to single spaces and strip ends."""
    return _WS_RE.sub(" ", text or "").strip()


def squeeze_ws(text: str | None) -> str:
    """Drop every whitespace character for letter-spaced term matching."""
    return _WS_RE.sub("", text or "")


def contains_term(text: str | None, term: str | None) -> bool:
    """Return True when non-empty ``term`` appears in ``text`` ignoring whitespace."""
    return bool(term) and squeeze_ws(term) in squeeze_ws(text)


def int_or_none(value: Any) -> int | None:
    """Parse an integer attribute value or return None when absent/invalid."""
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def make_finding(code: str, msg: str, at: Any, **extra: Any) -> dict[str, Any]:
    """Build a standard finding row with ``code``, ``msg``, ``at``, and extras."""
    row: dict[str, Any] = {"code": code, "msg": msg, "at": at}
    row.update(extra)
    return row


def own_top_level_texts(
    xml: str,
    scanned: Sequence[Mapping[str, Any]] | None = None,
    *,
    unescape: bool = True,
) -> list[str]:
    """Top-level paragraph text with depth-0 table spans removed."""
    import form_inspect  # noqa: PLC0415

    if scanned is None:
        from hwpx_tables import scan_tables  # noqa: PLC0415

        scanned = scan_tables(xml)
    spans = sorted(
        (table["start"], table["end"])
        for table in scanned
        if table["depth"] == 0
    )
    texts: list[str] = []
    for start, end, _text in form_inspect._find_top_level_paragraphs(xml):
        pieces: list[str] = []
        cursor = start
        for table_start, table_end in spans:
            if table_end <= start or table_start >= end:
                continue
            pieces.append(xml[cursor : max(cursor, table_start)])
            cursor = max(cursor, table_end)
        pieces.append(xml[min(cursor, end) : end])
        own = "".join(pieces)
        raw = "".join(
            re.sub(r"<[^>]+>", "", found)
            for found in form_inspect.T_RE.findall(own)
        )
        texts.append(html.unescape(raw) if unescape else raw)
    return texts


def iter_hwpx_sections(
    path: Path | str,
    *,
    unescape: bool = True,
) -> Iterator[dict[str, Any]]:
    """Yield parsed section records for every ``Contents/section*.xml`` in an HWPX."""
    import form_inspect  # noqa: PLC0415
    from hwpx_tables import attr as tbl_attr, scan_tables  # noqa: PLC0415

    with zipfile.ZipFile(path) as archive:
        names = sorted(archive.namelist())
        header_xml = ""
        header_member = next(
            (name for name in names if name.replace("\\", "/") == _HEADER_MEMBER),
            None,
        )
        if header_member is not None:
            header_xml = archive.read(header_member).decode(
                "utf-8", errors="replace"
            )
        for name in names:
            if not _SECTION_MEMBER_RE.match(name.replace("\\", "/")):
                continue
            xml = archive.read(name).decode("utf-8", errors="replace")
            scanned = scan_tables(xml)
            tables: list[dict[str, Any]] = []
            for table in scanned:
                cells: list[dict[str, Any]] = []
                for cell in table["cells"]:
                    body = form_inspect._own_cell_body(xml, cell, scanned)
                    texts = [
                        html.unescape(para["text"]) if unescape else para["text"]
                        for para in form_inspect._paragraphs(body, {})
                    ]
                    cells.append(
                        {
                            "addr": list(cell["addr"]) if cell["addr"] else None,
                            "span": list(cell["span"]),
                            "attrs": cell["attrs"],
                            "paragraphs": texts,
                        }
                    )
                tables.append(
                    {
                        "section": name,
                        "depth": table["depth"],
                        "attrs": table["attrs"],
                        "rowCnt": int_or_none(tbl_attr(table["attrs"], "rowCnt")),
                        "colCnt": int_or_none(tbl_attr(table["attrs"], "colCnt")),
                        "cells": cells,
                    }
                )
            yield {
                "section": name,
                "xml": xml,
                "header_xml": header_xml,
                "scanned": scanned,
                "tables": tables,
                "paragraphs": own_top_level_texts(
                    xml, scanned, unescape=unescape
                ),
            }


def preflight_hwpx_artifact(
    artifact_path: Path | str,
    checker: str,
    *,
    mode: str,
    modes: Sequence[str],
    family_label: str,
    verdict_builder: Callable[[list[dict[str, Any]]], dict[str, Any]],
) -> tuple[dict[str, Any], int] | None:
    """Validate mode, file existence, zip integrity, and XML well-formedness.

    Returns ``(verdict, exit_code)`` when pre-flight stops the check, or
    ``None`` when the artifact is ready to parse.
    """
    path = Path(artifact_path)
    if mode not in modes:
        return usage_error(
            str(path),
            checker,
            f"--mode must be one of {list(modes)} (got {mode!r})",
        )
    if not path.is_file():
        hard = [
            make_finding(
                "artifact_missing",
                f"pinned artifact path does not exist — refusing to pass a "
                f"{family_label} gate against a missing target",
                str(path),
            )
        ]
        return verdict_builder(hard), exit_code(hard=hard)
    if not zipfile.is_zipfile(path):
        return usage_error(
            str(path),
            checker,
            f"artifact is not an hwpx (zip) document — {family_label} checks "
            "read Contents/section*.xml",
        )
    check_residue = _import_check_residue()
    try:
        broken = check_residue.malformed_members(path)
    except (OSError, zipfile.BadZipFile) as exc:
        return usage_error(str(path), checker, f"artifact unreadable: {exc}")
    if broken:
        hard = [
            make_finding(
                "artifact_malformed",
                f"render-critical member {row['member']} is not well-formed "
                f"XML ({row['error']}) — {family_label} structure checks skipped",
                row["member"],
            )
            for row in broken
        ]
        return verdict_builder(hard), exit_code(hard=hard)
    return None


def build_form_verdict(
    artifact_path: Path | str,
    checker: str,
    classification: Mapping[str, Any] | None,
    hard: Sequence[Mapping[str, Any]],
    warn: Sequence[Mapping[str, Any]],
    seats: Sequence[Mapping[str, Any]],
    skipped: Sequence[Mapping[str, Any]],
    *,
    rules: Sequence[str] | None = None,
    extra: Mapping[str, Any] | None = None,
    extra_counts: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Assemble the standard form-checker verdict payload."""
    payload_extra: dict[str, Any] = {
        "artifact": str(artifact_path),
        "document": classification,
    }
    if extra:
        payload_extra.update(extra)
    payload_extra["seats"] = list(seats)
    payload_extra["skipped"] = list(skipped)
    if rules is not None:
        payload_extra["rules"] = rule_states(rules, hard, warn, skipped)
    counts: dict[str, Any] = {
        "hard": len(hard),
        "warn": len(warn),
        "seats": len(seats),
        "skipped": len(skipped),
    }
    if extra_counts:
        counts.update(extra_counts)
    return verdict_skeleton(
        str(artifact_path),
        checker,
        hard=hard,
        warn=warn,
        extra=payload_extra,
        counts=counts,
    )


def add_common_form_args(
    parser: argparse.ArgumentParser,
    *,
    modes: Sequence[str],
    vocabulary_help: str,
    baseline_help: str,
    artifact_help: str = "hwpx document to check",
    fill_map_help: str | None = None,
) -> argparse.ArgumentParser:
    """Register the shared positional and optional flags for form checkers."""
    parser.add_argument("artifact", help=artifact_help)
    parser.add_argument(
        "--mode",
        default=STATE_MODE_AUTO,
        choices=modes,
        help="document state; 'auto' reads it from the document (default)",
    )
    parser.add_argument(
        "--vocabulary",
        default=None,
        help=vocabulary_help,
    )
    parser.add_argument(
        "--baseline",
        default=None,
        help=baseline_help,
    )
    if fill_map_help is not None:
        parser.add_argument(
            "--fill-map",
            dest="fill_map",
            default=None,
            help=fill_map_help,
        )
    return parser
