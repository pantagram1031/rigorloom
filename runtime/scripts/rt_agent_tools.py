#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Shared Runtime agent tool schemas derived from ``rt_core.AGENT_METHODS``.

Both ``agenthost/scripts/ah_compile.py`` (the Agent Host compile gate) and the
deprecated ``runtime/scripts/mcp_server.py`` compatibility shim consume this
module so the Runtime session agent surface stays derived in one place without
depending on the legacy MCP adapter.

SURFACE: derived, never rostered. The tool list is ``rt_core.AGENT_METHODS``
minus ``initialize`` (transport handshake), so ``approval/resolve``,
``plan/apply`` and ``workspace/openPath`` are absent by construction rather
than by a filter someone could later loosen. Adding an agent method without a
tool schema raises at import; adding a schema for a method that is not
agent-safe raises at import too.
"""
from __future__ import annotations

import sys
from pathlib import Path

try:
    from .rt_codes import SUPPORTED_BACKENDS
    from .rt_core import AGENT_METHODS, HOST_ONLY_METHODS
except ImportError:
    _HERE = str(Path(__file__).resolve().parent)
    if _HERE not in sys.path:
        sys.path.insert(0, _HERE)
    from rt_codes import SUPPORTED_BACKENDS  # noqa: E402
    from rt_core import AGENT_METHODS, HOST_ONLY_METHODS  # noqa: E402


#: Tool names allow letters, digits, underscore and dash — not slashes.
#: One deterministic mapping, both directions, so nothing is hand-maintained.
def tool_name(method: str) -> str:
    return method.replace("/", "_")


#: The tool surface: every agent method except the transport handshake.
EXPOSED_METHODS: tuple[str, ...] = tuple(
    method for method in AGENT_METHODS if method != "initialize")

_SESSION = {"sessionId": {"type": "string",
                          "description": "session id from the host's open"}}
_PLAN = {"planId": {"type": "string", "description": "plan id"}}

TOOL_SCHEMAS: dict[str, dict] = {
    "capabilities/list": {
        "description": "What this Runtime build can do: methods, backends, op "
                       "kinds, limits, and what is explicitly unavailable.",
        "inputSchema": {"type": "object", "properties": {}, "required": []},
    },
    "session/list": {
        "description": "List the document sessions under this Runtime root. "
                       "Sessions are opened by a host, not by this adapter.",
        "inputSchema": {"type": "object", "properties": {}, "required": []},
    },
    "document/inspect": {
        "description": "Structure of the document in a session: summary, "
                       "paragraph/table graph, and the editable regions with "
                       "their charPr preflight. Carries no body text.",
        "inputSchema": {
            "type": "object",
            "properties": {
                **_SESSION,
                "include": {
                    "type": "array",
                    "items": {"type": "string",
                              "enum": ["summary", "graph", "regions"]},
                    "description": "subset to return; default all three",
                },
            },
            "required": ["sessionId"],
        },
    },
    "document/readRegion": {
        "description": "Exact text and run records for named cells or "
                       "paragraphs. Opt-in and bounded: it refuses rather than "
                       "truncating when the result is too large. Each run "
                       "carries the typeface its charPr resolves to, or null "
                       "where the document declares none.",
        "inputSchema": {
            "type": "object",
            "properties": {
                **_SESSION,
                "regions": {
                    "type": "array",
                    "minItems": 1,
                    "items": {
                        "type": "object",
                        "properties": {
                            "table": {"type": "integer"},
                            "row": {"type": "integer"},
                            "col": {"type": "integer"},
                            "atPara": {"type": "integer"},
                        },
                    },
                    "description": "each entry is {table,row,col} or {atPara}",
                },
                "runId": {"type": "string",
                          "description": "read the text out of a published "
                                         "candidate instead of the session "
                                         "source; the answer states which "
                                         "document it came from"},
            },
            "required": ["sessionId", "regions"],
        },
    },
    "plan/propose": {
        "description": "Build an OperationPlan against the session's current "
                       "bytes, or onto a published candidate. Proposing does "
                       "not edit anything; a host must approve and apply it.",
        "inputSchema": {
            "type": "object",
            "properties": {
                **_SESSION,
                "backend": {"type": "string", "enum": list(SUPPORTED_BACKENDS),
                            "description": "which engine backend serves the ops"},
                "ops": {
                    "type": "array",
                    "minItems": 1,
                    "items": {"type": "object"},
                    "description": "typed operations, e.g. {\"kind\":\"fill_cell\","
                                   "\"table\":0,\"row\":5,\"col\":1,\"text\":\"…\"}",
                },
                "baseRunId": {
                    "type": "string",
                    "description": "chain these ops onto a published candidate "
                                   "rather than the session source; without it "
                                   "the plan starts from the source and the "
                                   "candidate it produces does not carry "
                                   "earlier edits",
                },
                "declares": {
                    "type": "object",
                    "properties": {
                        "fillMap": {"type": "object"},
                        "keep": {"type": "array", "items": {"type": "string"}},
                        "keepPattern": {"type": "string"},
                    },
                    "additionalProperties": False,
                    "description": "residue declaration. fillMap maps a form "
                                   "string to the value THESE ops write over "
                                   "it, so the label surviving inside the value "
                                   "is attributed to the fill instead of "
                                   "counted as residue; a value the plan does "
                                   "not write is refused. keep names whole "
                                   "entries from inspect's forbidden inventory "
                                   "that the form legitimately prints. Guide "
                                   "removal targets are never keepable. Without "
                                   "this the candidate is graded as a report "
                                   "final, which a form fill cannot pass",
                },
                "reverses": {
                    "type": "object",
                    "properties": {"runId": {"type": "string"}},
                    "required": ["runId"],
                    "description": "declare that this plan undoes that "
                                   "candidate; recorded in the receipt and "
                                   "checkable afterwards with candidate/compare",
                },
                "proposer": {"type": "string"},
                "replaces": {
                    "type": "string",
                    "description": "planId of a queued plan this proposal "
                                   "replaces; its open approval is revoked",
                },
            },
            "required": ["sessionId", "backend", "ops"],
        },
    },
    "plan/validate": {
        "description": "Validate a plan against the document without executing "
                       "it. Reports hard findings, warnings, staleness, and "
                       "which refusals are deferred to apply.",
        "inputSchema": {"type": "object", "properties": dict(_PLAN),
                        "required": ["planId"]},
    },
    "plan/get": {
        "description": "Read a plan back, including its state and hashes.",
        "inputSchema": {"type": "object", "properties": dict(_PLAN),
                        "required": ["planId"]},
    },
    "approval/request": {
        "description": "Open an approval request bound to a plan id and plan "
                       "hash. Only a host can resolve it.",
        "inputSchema": {
            "type": "object",
            "properties": {**_PLAN, "requestedBy": {"type": "string"}},
            "required": ["planId"],
        },
    },
    "approval/get": {
        "description": "Read an approval back: pending, approved or rejected.",
        "inputSchema": {
            "type": "object",
            "properties": {"approvalId": {"type": "string"}},
            "required": ["approvalId"],
        },
    },
    "candidate/list": {
        "description": "Published candidates for a session, oldest first, each "
                       "with its lineage: the candidate it was built on "
                       "(base), the candidate it reverses if any, its digest "
                       "and its acceptance. A run without a receipt is not "
                       "listed. Digests are read from the receipt without "
                       "re-hashing the artifact — receipt/read is the "
                       "verifying read, and every row says verified: false.",
        "inputSchema": {"type": "object", "properties": dict(_SESSION),
                        "required": ["sessionId"]},
    },
    "candidate/compare": {
        "description": "Compare a published candidate against another "
                       "candidate or the session source, at named addresses. "
                       "This is how a reversal is PROVEN: both sides are "
                       "re-read from bytes verified against their receipts, "
                       "and each address reports whether the text is equal. "
                       "artifactEqual compares whole-file digests and is "
                       "normally false between an edit and its inverse, "
                       "because the engine rewrites and rezips the package.",
        "inputSchema": {
            "type": "object",
            "properties": {
                **_SESSION,
                "runId": {"type": "string",
                          "description": "the candidate being checked"},
                "against": {
                    "type": "object",
                    "properties": {"runId": {"type": "string"},
                                   "source": {"type": "boolean"}},
                    "description": "{runId} for another candidate, or "
                                   "{source: true}; defaults to the source",
                },
                "regions": {
                    "type": "array",
                    "minItems": 1,
                    "items": {
                        "type": "object",
                        "properties": {
                            "table": {"type": "integer"},
                            "row": {"type": "integer"},
                            "col": {"type": "integer"},
                            "atPara": {"type": "integer"},
                        },
                    },
                    "description": "addresses to compare; omit for digests only",
                },
            },
            "required": ["sessionId", "runId"],
        },
    },
    "document/render": {
        "description": "A page image of the document, when one is possible. "
                       "Returns a PNG (inline base64 when small, always a "
                       "session-relative path) plus page count and page size; "
                       "when no page image is possible it returns a structured "
                       "unavailable state naming exactly what is missing, never "
                       "an approximation.",
        "inputSchema": {
            "type": "object",
            "properties": {
                **_SESSION,
                "page": {"type": "integer", "minimum": 0,
                         "description": "0-based page index"},
                "dpi": {"type": "integer", "minimum": 24, "maximum": 400},
                "runId": {"type": "string",
                          "description": "render a published candidate instead "
                                         "of the session source"},
                "inline": {"type": "boolean",
                           "description": "inline the PNG as base64 when it fits"},
            },
            "required": ["sessionId"],
        },
    },
    "document/pageGeometry": {
        "description": "Text positions on a rendered page, mapped to editable "
                       "addresses. Rects are fractions of the page, origin "
                       "top-left. A span maps to one address, to several "
                       "candidates when the text is genuinely ambiguous, or to "
                       "none. Empty fill seats carry a rect and the method it "
                       "was derived by. A span also carries where each of its "
                       "characters begins (charX), where the render resolved "
                       "one box per character of the line's text; absent where "
                       "it did not.",
        "inputSchema": {
            "type": "object",
            "properties": {
                **_SESSION,
                "page": {"type": "integer", "minimum": 0},
                "runId": {"type": "string",
                          "description": "read a published candidate instead "
                                         "of the session source"},
            },
            "required": ["sessionId"],
        },
    },
    "event/poll": {
        "description": "Read the session's event log from a sequence number. "
                       "Request/response, for a client that cannot be pushed "
                       "to; the JSONL protocol offers event/subscribe instead.",
        "inputSchema": {
            "type": "object",
            "properties": {
                **_SESSION,
                "after": {"type": "integer",
                          "description": "return events with seq > after; -1 "
                                         "replays from the beginning"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 500},
            },
            "required": ["sessionId"],
        },
    },
    "module/list": {
        "description": "The distribution modules installed here, which are "
                       "enabled, and what each contributes — checkers, CLI "
                       "commands, pack types, run modes, panels. A checker row "
                       "says whether it can be run against a document session "
                       "and, when it cannot, why.",
        "inputSchema": {"type": "object", "properties": {}, "required": []},
    },
    "module/check": {
        "description": "Run a distribution module's declared checkers against "
                       "the document in a session and return their findings "
                       "with severity and, where the checker gives one, an "
                       "address. Read-only: each checker sees a scratch copy. A "
                       "checker that could not run is reported skipped or "
                       "unavailable with a reason and is never counted as a "
                       "pass, so acceptance:false with checks present is a real "
                       "answer, not an error.",
        "inputSchema": {
            "type": "object",
            "properties": {
                **_SESSION,
                "module": {"type": "string",
                           "description": "distribution module name, from "
                                          "module_list"},
                "checkers": {
                    "type": "array",
                    "minItems": 1,
                    "items": {"type": "string"},
                    "description": "run only these checkers; default is every "
                                   "checker the module declares",
                },
                "runId": {"type": "string",
                          "description": "check a published candidate instead "
                                         "of the session source; the source is "
                                         "then supplied as its baseline"},
                "timeoutSeconds": {"type": "number", "minimum": 1, "maximum": 600,
                                   "description": "wall-clock bound for EACH "
                                                  "checker"},
            },
            "required": ["sessionId", "module"],
        },
    },
    "receipt/read": {
        "description": "Read a candidate's receipt. Refuses if the candidate "
                       "bytes or the receipt body no longer match their hashes.",
        "inputSchema": {
            "type": "object",
            "properties": {**_SESSION, "runId": {"type": "string"}},
            "required": ["sessionId", "runId"],
        },
    },
}

# Loud at import, both directions — a surface nobody can drift.
_missing = sorted(set(EXPOSED_METHODS) - set(TOOL_SCHEMAS))
assert not _missing, f"agent methods with no MCP tool schema: {_missing}"
_extra = sorted(set(TOOL_SCHEMAS) - set(EXPOSED_METHODS))
assert not _extra, f"MCP tool schemas for non-agent methods: {_extra}"
_forbidden = sorted(set(TOOL_SCHEMAS) & set(HOST_ONLY_METHODS))
assert not _forbidden, f"host-only methods exposed as MCP tools: {_forbidden}"

TOOL_TO_METHOD: dict[str, str] = {tool_name(m): m for m in EXPOSED_METHODS}
assert len(TOOL_TO_METHOD) == len(EXPOSED_METHODS), "tool name collision"


def tool_definitions() -> list[dict]:
    return [
        {
            "name": tool_name(method),
            "description": TOOL_SCHEMAS[method]["description"],
            "inputSchema": TOOL_SCHEMAS[method]["inputSchema"],
        }
        for method in EXPOSED_METHODS
    ]
