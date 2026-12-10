#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Runtime CLI — the same domain layer, driven by arguments instead of frames.

    python runtime/scripts/cli.py --root <dir> <command> [options]

The CLI is a front end over ``rt_core``, not a second implementation. A plan
proposed here and a plan proposed over the JSONL server are the same object,
with the same hash, validated by the same code and applied by the same code;
``tests/test_runtime_parity.py`` proves it against a corpus document rather
than asserting it in a comment. Front-end differences are exactly two: the
``proposer`` string a caller supplies, and the process exit code.

Output is ONE JSON document per invocation on stdout:

    {"ok": true,  "command": "...", "result": {...}}
    {"ok": false, "command": "...", "error": {"code": ..., "message": ...,
                                              "data": {...}}}

Diagnostics go to stderr. Exit codes:

    0  the command succeeded
    2  usage error — bad arguments, or params the domain calls malformed
    3  refusal — the domain said no (a stale plan, an unapproved plan, a
       backend refusal, an unavailable capability under --require-checks)
    4  internal error — a bug here, not a verdict

The three-value 0/2/3 contract is the repository's
(pipeline/scripts/checker_base.py:13-16). The fourth code is a deliberate
extension: a caller automating this must be able to tell "the Runtime refused"
from "the Runtime broke", and collapsing those into 3 hides the second.

A SUCCESSFUL EXIT DOES NOT MEAN VERIFICATION RAN. ``apply`` exits 0 when the
plan was applied and a candidate published; whether the offline checkers ran
is a separate fact, carried in ``result.candidate.checks`` as ``ranAll`` and
``acceptance``. Pass ``--require-checks`` to turn "a required check did not
run" into exit 3 — the candidate is still published and still named in the
payload, because refusing to report a thing that happened would be worse.
``verify`` is fail-closed by construction: it exits 3 when a required check
could not run.

``render`` follows the same rule from the other side: "there is no page image
for this document" is an ANSWER, not a failure, so it exits 0 and the payload
says ``available: false`` with a reason from a closed set. ``--require-render``
turns that into exit 3 for a caller that wants a picture or nothing.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from rt_codes import (  # noqa: E402
    EXIT_OK,
    EXIT_REFUSED,
    EXIT_USAGE,
    IMPL_VERSION,
    PROTOCOL_VERSION,
    SUPPORTED_BACKENDS,
    RpcError,
)
from rt_core import INCLUDE_SECTIONS, RuntimeCore  # noqa: E402
from rt_jsonl import log  # noqa: E402

#: A bug in this process, not a verdict about the document.
EXIT_INTERNAL = 4

#: Refusals that mean "you called it wrong", not "the answer is no".
#: ``ambiguous_fill_keys`` is here and not with the domain's refusals because
#: the document was never judged: the residue DECLARATION named a fill key that
#: claims two form strings, the keep derivation stopped rather than guessing,
#: and only the caller can say which string it filled. Exit 2, the same as any
#: other malformed request — mapping it to exit 3 would tell an operator the
#: document failed a gate it never reached.
USAGE_CODES = frozenset({"invalid_params", "unknown_field",
                         "ambiguous_fill_keys",
                         # doc_core (rt_doc) spellings of a malformed request
                         "bad_input", "bad_address"})

CLIENT = "cli-client"


class UsageError(Exception):
    """Bad arguments discovered after argparse (exit 2)."""


def utf8_stdio() -> None:
    """Before parse_args, for the cp949 reason at engine/scripts/cli_io.py:3."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError, OSError):
            pass


def emit(payload: dict, code: int) -> int:
    sys.stdout.write(json.dumps(payload, ensure_ascii=False, indent=2,
                                sort_keys=True, allow_nan=False) + "\n")
    sys.stdout.flush()
    return code


def _load_ops(args) -> list:
    ops: list = []
    if args.ops_file:
        try:
            payload = json.loads(Path(args.ops_file).read_text(encoding="utf-8"))
        except (OSError, UnicodeError, ValueError) as exc:
            raise UsageError(f"--ops-file is not readable JSON: {exc}") from exc
        if isinstance(payload, dict) and "ops" in payload:
            payload = payload["ops"]
        if not isinstance(payload, list):
            raise UsageError('--ops-file must hold an array, or an object with '
                             'an "ops" array')
        ops.extend(payload)
    for index, text in enumerate(args.op or ()):
        try:
            ops.append(json.loads(text))
        except ValueError as exc:
            raise UsageError(f"--op[{index}] is not valid JSON: {exc}") from exc
    if not ops:
        raise UsageError("propose needs --ops-file or at least one --op")
    return ops


def _load_declares(args):
    """``--declares-file`` -> the object, or None. Shape is the domain's job."""
    path = getattr(args, "declares_file", None)
    if not path:
        return None
    try:
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, UnicodeError, ValueError) as exc:
        raise UsageError(f"--declares-file is not readable JSON: {exc}") from exc
    if not isinstance(payload, dict):
        raise UsageError("--declares-file must hold an object with fillMap, "
                         "keep and/or keepPattern")
    return payload


def _parse_region(spec: str) -> dict:
    """``T:R,C`` / ``R,C`` / ``para:N`` -> a readRegion address."""
    text = spec.strip()
    lowered = text.lower()
    if lowered.startswith("para:"):
        try:
            return {"atPara": int(text.split(":", 1)[1])}
        except ValueError as exc:
            raise UsageError(f"--region {spec!r}: para:N needs an integer") from exc
    table = 0
    if ":" in text:
        head, _, text = text.partition(":")
        try:
            table = int(head)
        except ValueError as exc:
            raise UsageError(f"--region {spec!r}: table index must be an integer"
                             ) from exc
    row, comma, col = text.partition(",")
    if not comma:
        raise UsageError(f"--region {spec!r}: expected T:R,C, R,C or para:N")
    try:
        return {"table": table, "row": int(row), "col": int(col)}
    except ValueError as exc:
        raise UsageError(f"--region {spec!r}: row and col must be integers") from exc


def _prog_name() -> str:
    arg0 = Path(sys.argv[0]).name if sys.argv else ""
    if arg0.lower() in ("rigorloom", "rigorloom.exe"):
        return "rigorloom"
    return "runtime/scripts/cli.py"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=_prog_name(),
        description="Drive the Runtime domain layer from the command line. "
                    "One JSON document per invocation on stdout.")
    parser.add_argument("--root", default=None,
                        help="directory the Runtime may write under (sessions, "
                             "plans, approvals, candidates). No default, ever.")
    parser.add_argument("--engine-root", default=None,
                        help="repo root holding engine/scripts and "
                             "pipeline/scripts (default: this checkout)")
    sub = parser.add_subparsers(dest="command", required=True)

    p_inst = sub.add_parser("install", help="bootstrap engine and distribution modules from bundle zips")
    p_inst.add_argument("--engine-root", required=True,
                        help="target directory to install the engine into")
    p_inst.add_argument("--bundles-dir", required=True,
                        help="directory containing core and module bundle zips")
    p_inst.add_argument("--modules", default="style,report",
                        help="comma-separated list of modules to enable (default: style,report)")
    p_inst.add_argument("--skills-root", default=None,
                        help="agent skills root (must not exist; newly provisioned)")
    p_inst.add_argument("--replace", action="store_true",
                        help="replace an existing valid rigorloom engine installation")

    p_doctor = sub.add_parser(
        "doctor", help="read-only installed-product prerequisites and engine checks")
    p_doctor.add_argument(
        "--engine-root", dest="doctor_engine_root", default=None,
        help="installed engine root to inspect (optional; no checkout default)")

    p_guard = sub.add_parser(
        "guard", help="did an edit change a number, quote, negation, ...? "
                      "(.hwpx, .txt, .md; no root needed)")
    p_guard.add_argument("before", help="the original file")
    p_guard.add_argument("after", help="the edited file, same type")
    p_guard.add_argument("--format", choices=("json", "text"), default="json",
                         help="json (default, one document on stdout) or a readable table")
    p_guard.add_argument("--mode", choices=("verdict", "block-diff"), default="verdict",
                         help="block-diff prints each edited paragraph's old and new text "
                              "(always text; see docs/guard-block-diff.md)")

    p_style = sub.add_parser(
        "style", help="Korean phrasing worth a second look (.hwpx, .txt, .md; no root needed)")
    style_sub = p_style.add_subparsers(dest="style_command", required=True)
    p_style_check = style_sub.add_parser(
        "check", help="list matches as file:line:col rule-id; exit 3 only on an error rule")
    p_style_check.add_argument("file", help="the document to check")
    p_style_check.add_argument(
        "--doc-type", default=None,
        choices=("report", "gongmun", "grant", "minwon", "contract", "any"),
        help="apply only the rules for this document type (default: pack baseDocType, or all rules)")
    p_style_check.add_argument(
        "--pack", default=None,
        choices=("gongmun", "minwon", "hr", "grant"),
        help="apply a document-type rule pack in addition to ko-style/1")
    p_style_check.add_argument(
        "--format", choices=("json", "text"), default="json",
        help="json (default, one document on stdout) or one line per match")

    sub.add_parser(
        "engine",
        help="is the separately installed HWP engine available (optional)")

    p_demo = sub.add_parser("demo", help="run self-contained end-to-end demonstrations")
    demo_sub = p_demo.add_subparsers(dest="demo_target", required=True)
    p_demo_gongmun = demo_sub.add_parser(
        "gongmun", help="fill and verify a blank statutory gongmun form (no Hancom required)")
    p_demo_gongmun.add_argument(
        "--out", required=True,
        help="output directory for filled.hwpx, plan.json, verdict.json, and approval.json")
    p_demo_gongmun.add_argument(
        "--brief", default=None,
        help="path to brief JSON (default: <engine-root>/examples/gongmun/brief.json)")
    p_demo_gongmun.add_argument(
        "--form", default=None,
        help="path to blank form HWPX (default: <engine-root>/tests/corpus/forms/converted/gianmun-byeolji-1ho.hwpx)")
    p_demo_gongmun.add_argument(
        "--polished", default=None,
        help="optional polished body draft file for Policy (ii) fidelity audit")
    p_demo_gongmun.add_argument(
        "--deterministic", action="store_true",
        help="pin timestamps, UUIDs, and volatile metadata (or set RIGORLOOM_DETERMINISTIC=1)")

    sub.add_parser("capabilities", help="what this build can do")
    sub.add_parser("sessions", help="list sessions under the root")

    p = sub.add_parser("open", help="validate and copy a document into a session")
    p.add_argument("--path", required=True, help="absolute path to the source")

    p = sub.add_parser("inspect", help="summary, graph and editable regions")
    p.add_argument("--session", required=True)
    p.add_argument("--include", default=None,
                   help=f"comma-separated subset of {','.join(INCLUDE_SECTIONS)}")

    p = sub.add_parser("read-region", help="exact text and runs for named regions")
    p.add_argument("--session", required=True)
    p.add_argument("--region", action="append", required=True,
                   metavar="T:R,C|R,C|para:N",
                   help="region address (repeatable)")
    p.add_argument("--run", default=None,
                   help="read from a published candidate instead of the source")

    p = sub.add_parser("render", help="a page image, or why there cannot be one")
    p.add_argument("--session", required=True)
    p.add_argument("--page", type=int, default=0, help="0-based page index")
    p.add_argument("--dpi", type=int, default=None)
    p.add_argument("--run", default=None,
                   help="render a published candidate instead of the source")
    p.add_argument("--no-inline", action="store_true",
                   help="never inline the PNG; report only its path")
    p.add_argument("--require-render", action="store_true",
                   help="exit 3 when no page image is possible (default: exit 0 "
                        "and report the unavailable state, which is an answer)")

    p = sub.add_parser("geometry",
                       help="text positions on a page, mapped to addresses")
    p.add_argument("--session", required=True)
    p.add_argument("--page", type=int, default=0)
    p.add_argument("--run", default=None)
    p.add_argument("--require-geometry", action="store_true",
                   help="exit 3 when no geometry is possible (default: exit 0 "
                        "and report the unavailable state, which is an answer)")

    p = sub.add_parser("render-prepare",
                       help="convert the session copy to a PDF so render can "
                            "raster it (host action; needs Hancom)")
    p.add_argument("--session", required=True)
    p.add_argument("--run", default=None,
                   help="convert a published candidate instead of the source")
    p.add_argument("--timeout", type=float, default=None,
                   help="seconds to allow the converter")

    p = sub.add_parser("events", help="read the session event log")
    p.add_argument("--session", required=True)
    p.add_argument("--after", type=int, default=-1,
                   help="return events with seq > after; -1 replays all")
    p.add_argument("--limit", type=int, default=None)

    sub.add_parser("modules",
                   help="distribution modules on disk and what they contribute")

    p = sub.add_parser("module-check",
                       help="run a distribution module's checkers against a "
                            "session's document")
    p.add_argument("--session", required=True)
    p.add_argument("--module", required=True,
                   help="distribution module name (see the modules command)")
    p.add_argument("--checker", action="append", default=None, metavar="NAME",
                   help="run only this checker (repeatable; default: all the "
                        "module declares)")
    p.add_argument("--run", default=None,
                   help="check a published candidate instead of the session "
                        "source; the source is then supplied as its baseline")
    p.add_argument("--timeout", type=float, default=None,
                   help="seconds to allow EACH checker")
    p.add_argument("--require-checks", action="store_true",
                   help="exit 3 unless every selected checker ran, was clean "
                        "and had every input it declares it needs")

    p = sub.add_parser("propose", help="build an OperationPlan")
    p.add_argument("--session", required=True)
    p.add_argument("--backend", default=SUPPORTED_BACKENDS[0])
    p.add_argument("--op", action="append", metavar="JSON",
                   help="one op object as JSON (repeatable)")
    p.add_argument("--ops-file", default=None,
                   help='JSON array of ops, or an object with an "ops" array')
    p.add_argument("--base-run", default=None,
                   help="chain these ops onto a published candidate instead of "
                        "the session source")
    p.add_argument("--reverses-run", default=None,
                   help="declare that this plan undoes that candidate; recorded "
                        "in the receipt and checkable with compare")
    p.add_argument("--declares-file", default=None, metavar="JSON",
                   help="residue declaration for this plan: an object with "
                        "fillMap, keep and/or keepPattern. fillMap values must "
                        "be text these ops actually write; keep entries must "
                        "name whole entries from `inspect --include forbidden`")
    p.add_argument("--proposer", default=CLIENT)

    p = sub.add_parser("validate", help="validate a plan without executing it")
    p.add_argument("--plan", required=True)

    p = sub.add_parser("plan", help="read a plan back")
    p.add_argument("--plan", required=True)

    p = sub.add_parser("request-approval", help="open an approval for a plan")
    p.add_argument("--plan", required=True)
    p.add_argument("--requested-by", default=CLIENT)

    p = sub.add_parser("approval", help="read an approval back")
    p.add_argument("--approval", required=True)

    for name, decision in (("approve", "approved"), ("reject", "rejected")):
        p = sub.add_parser(name, help=f"resolve an approval as {decision}")
        p.add_argument("--approval", required=True)
        p.add_argument("--plan", required=True)
        p.add_argument("--plan-hash", required=True,
                       help="the plan hash this decision binds; a mismatch is "
                            "refused")
        p.add_argument("--approver", default="cli-operator")
        p.set_defaults(decision=decision)

    p = sub.add_parser("apply", help="execute an approved plan, publish a candidate")
    p.add_argument("--plan", required=True)
    p.add_argument("--approval", required=True)
    p.add_argument("--require-checks", action="store_true",
                   help="exit 3 when a required offline check did not run "
                        "(the candidate is still published and still reported)")

    p = sub.add_parser("candidates", help="published candidates for a session")
    p.add_argument("--session", required=True)

    p = sub.add_parser("compare",
                       help="compare a candidate with another candidate or the "
                            "source at named addresses; how a reversal is proven")
    p.add_argument("--session", required=True)
    p.add_argument("--run", required=True, help="the candidate being checked")
    p.add_argument("--against-run", default=None,
                   help="another candidate; omit to compare against the source")
    p.add_argument("--region", action="append", default=None,
                   metavar="T:R,C|R,C|para:N",
                   help="address to compare (repeatable); omit for digests only")
    p.add_argument("--require-equal", action="store_true",
                   help="exit 3 unless every compared address is equal")

    p = sub.add_parser("receipt", help="read a receipt; refuses on byte drift")
    p.add_argument("--session", required=True)
    p.add_argument("--run", required=True)

    p = sub.add_parser("verify", help="re-run the offline checks; fail closed")
    p.add_argument("--session", required=True)
    p.add_argument("--run", required=True)

    p = sub.add_parser("ui", help="launch the local web UI bridge server")
    p.add_argument("--root", dest="ui_root", default=None,
                   help="runtime root directory (default: $XDG_DATA_HOME/"
                        "rigorloom/runtime-root or "
                        "~/.local/share/rigorloom/runtime-root)")
    p.add_argument("--port", type=int, default=8765,
                   help="TCP port on 127.0.0.1 (0 picks an ephemeral port)")
    p.add_argument("--no-open", action="store_true",
                   help="do not open a browser automatically")

    return parser


def dispatch(core: RuntimeCore, args) -> tuple[dict, int]:
    command = args.command
    if command == "capabilities":
        from rt_core import METHODS
        return {"protocolVersion": PROTOCOL_VERSION, "implVersion": IMPL_VERSION,
                **core.capability_snapshot(methods=list(METHODS))}, EXIT_OK
    if command == "open":
        return core.open_path(args.path), EXIT_OK
    if command == "sessions":
        return core.session_list(), EXIT_OK
    if command == "inspect":
        include = ([item.strip() for item in args.include.split(",") if item.strip()]
                   if args.include else None)
        return core.document_inspect(args.session, include), EXIT_OK
    if command == "read-region":
        regions = [_parse_region(spec) for spec in args.region]
        return core.document_read_region(args.session, regions,
                                         run_id=args.run), EXIT_OK
    if command == "render":
        result = core.document_render(args.session, page=args.page,
                                      dpi=args.dpi, run_id=args.run,
                                      inline=not args.no_inline)
        if args.require_render and not result["available"]:
            return result, EXIT_REFUSED
        return result, EXIT_OK
    if command == "geometry":
        result = core.document_page_geometry(args.session, page=args.page,
                                             run_id=args.run)
        if args.require_geometry and not result["available"]:
            return result, EXIT_REFUSED
        return result, EXIT_OK
    if command == "render-prepare":
        return core.document_render_prepare(args.session, run_id=args.run,
                                            timeout=args.timeout), EXIT_OK
    if command == "events":
        return core.event_poll(args.session, after=args.after,
                               limit=args.limit), EXIT_OK
    if command == "modules":
        return core.module_list(), EXIT_OK
    if command == "module-check":
        result = core.module_check(args.session, args.module,
                                   checkers=args.checker, run_id=args.run,
                                   timeout=args.timeout)
        # A findings report is an ANSWER, so it exits 0 by default: the caller
        # asked what the checkers say, and they said it. --require-checks is
        # for the caller who wants the acceptance to be the exit code.
        if args.require_checks and not result["acceptance"]:
            return result, EXIT_REFUSED
        return result, EXIT_OK
    if command == "propose":
        reverses = ({"runId": args.reverses_run} if args.reverses_run else None)
        return core.plan_propose(args.session, args.backend, _load_ops(args),
                                 args.proposer, base_run_id=args.base_run,
                                 reverses=reverses,
                                 declares=_load_declares(args)), EXIT_OK
    if command == "validate":
        return core.plan_validate(args.plan), EXIT_OK
    if command == "plan":
        return core.plan_get(args.plan), EXIT_OK
    if command == "request-approval":
        return core.approval_request(args.plan, args.requested_by), EXIT_OK
    if command == "approval":
        return core.approval_get(args.approval), EXIT_OK
    if command in ("approve", "reject"):
        return core.approval_resolve(args.approval, args.plan, args.plan_hash,
                                     args.decision, args.approver), EXIT_OK
    if command == "apply":
        result = core.plan_apply(args.plan, args.approval)
        checks = result["candidate"]["checks"]
        if args.require_checks and not checks["ranAll"]:
            # Exit 3, and still report the candidate: it exists, and hiding
            # that would be a worse lie than the one --require-checks guards.
            return result, EXIT_REFUSED
        return result, EXIT_OK
    if command == "candidates":
        return core.candidate_list(args.session), EXIT_OK
    if command == "compare":
        regions = ([_parse_region(spec) for spec in args.region]
                   if args.region else None)
        against = ({"runId": args.against_run} if args.against_run
                   else {"source": True})
        result = core.candidate_compare(args.session, args.run,
                                        against=against, regions=regions)
        # Fail closed on an unreadable address: "the comparison did not happen"
        # is never "the values match".
        if args.require_equal and result["regionsEqual"] is not True:
            return result, EXIT_REFUSED
        return result, EXIT_OK
    if command == "receipt":
        return core.receipt_read(args.session, args.run), EXIT_OK
    if command == "verify":
        result = core.candidate_verify(args.session, args.run)
        # Fail closed: a check that could not run is never a pass
        # (pipeline/scripts/privacy_scan.py:16-25).
        return result, EXIT_OK if result["checks"]["ranAll"] else EXIT_REFUSED
    raise UsageError(f"unknown command {command!r}")


def _top_level_command(argv: list[str]) -> str | None:
    """Return the command-position token after valid global option pairs."""
    index = 0
    while index < len(argv):
        token = argv[index]
        if token in ("--root", "--engine-root"):
            if index + 1 >= len(argv) or argv[index + 1].startswith("-"):
                return None
            index += 2
            continue
        if token.startswith("--root=") or token.startswith("--engine-root="):
            index += 1
            continue
        if token.startswith("-"):
            return None
        return token
    return None


def _legacy_commands() -> frozenset[str]:
    """The protocol parser's command names (without building it twice)."""
    for action in build_parser()._actions:
        if isinstance(action, argparse._SubParsersAction):
            return frozenset(action.choices)
    return frozenset()


def _hoist_global_options(argv: list[str]) -> list[str]:
    """Move global --root / --engine-root placed after a protocol verb to the front.

    Subcommands that define their own --root (ui) or --engine-root (doctor,
    install) keep those options in place.
    """
    cmd = None
    index = 0
    while index < len(argv):
        token = argv[index]
        if token == "--":
            break
        if token in ("--root", "--engine-root"):
            index += 2
            continue
        if token.startswith("--root=") or token.startswith("--engine-root="):
            index += 1
            continue
        if token.startswith("-"):
            index += 1
            continue
        cmd = token
        break
    if cmd is None:
        return argv
    hoist_flags: set[str] = set()
    if cmd != "ui":
        hoist_flags.add("--root")
    if cmd not in ("doctor", "install"):
        hoist_flags.add("--engine-root")
    if not hoist_flags:
        return argv

    globals_out: list[str] = []
    rest_out: list[str] = []
    i = 0
    while i < len(argv):
        token = argv[i]
        if token == "--":
            rest_out.extend(argv[i:])
            break
        if token in hoist_flags and i + 1 < len(argv):
            globals_out.extend((token, argv[i + 1]))
            i += 2
            continue
        if any(token.startswith(flag + "=") for flag in hoist_flags):
            globals_out.append(token)
            i += 1
            continue
        rest_out.append(token)
        i += 1
    return globals_out + rest_out


def main(argv: list[str] | None = None) -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    # Product verbs (open FILE, read, edit, save, ...) and the top-level help
    # go to the registry-backed front end. Everything else, including every
    # command that takes a global --root, stays on the parser below, byte for
    # byte. ``rigorloom protocol ...`` is an explicit way into that parser.
    try:
        from .rt_cli_product import is_product, is_unknown, main as product_main, \
            strip_lang, wants_product_help
    except ImportError:
        from rt_cli_product import is_product, is_unknown, main as product_main, \
            strip_lang, wants_product_help
    no_lang_argv, _lang_opt, lang_err = strip_lang(raw_argv)
    if no_lang_argv[:1] == ["protocol"]:
        if lang_err:
            return product_main(raw_argv)
        raw_argv = _hoist_global_options(no_lang_argv[1:])
    elif wants_product_help(raw_argv) or is_product(raw_argv) \
            or is_unknown(no_lang_argv, _legacy_commands()):
        return product_main(raw_argv)
    else:
        raw_argv = _hoist_global_options(no_lang_argv if _lang_opt is not None else raw_argv)
    utf8_stdio()
    parser = build_parser()
    try:
        args = parser.parse_args(raw_argv)
    except SystemExit as exc:
        if exc.code and _top_level_command(raw_argv) == "doctor":
            return emit({
                "ok": False,
                "command": "doctor",
                "error": {
                    "code": "invalid_params",
                    "message": "invalid doctor command arguments; see stderr",
                },
            }, EXIT_USAGE)
        raise
    command = args.command

    if command == "doctor":
        try:
            from .doctor import DOCTOR_SCHEMA, run_doctor
        except ImportError:
            from doctor import DOCTOR_SCHEMA, run_doctor
        engine_root = args.doctor_engine_root or args.engine_root
        try:
            result, code = run_doctor(engine_root)
        except Exception as exc:  # fail closed under the doctor's 0/2/3 contract
            result = {
                "schema": DOCTOR_SCHEMA,
                "requiredPassed": False,
                "checks": [{
                    "id": "doctor",
                    "required": True,
                    "state": "fail",
                    "reason": {
                        "code": "doctor_check_failed",
                        "message": f"Doctor could not complete: {type(exc).__name__}.",
                    },
                }],
            }
            code = EXIT_REFUSED
        return emit({
            "ok": code == EXIT_OK,
            "command": command,
            "result": result,
        }, code)

    if command == "guard":
        # Read-only and rootless, like doctor: it opens two files and writes
        # nothing. Exit 0 = every protected fact unchanged, 3 = at least one
        # paragraph changed one (or paragraphs were added/removed), 2 = the
        # inputs cannot be compared.
        try:
            from . import rt_guard
        except ImportError:
            import rt_guard
        try:
            if args.mode == "block-diff":
                text, passed = rt_guard.block_diff(Path(args.before), Path(args.after))
                sys.stdout.write(text)
                return EXIT_OK if passed else EXIT_REFUSED
            result = rt_guard.guard(Path(args.before), Path(args.after))
        except (rt_guard.GuardInputError, OSError, UnicodeDecodeError) as exc:
            return emit({"ok": False, "command": command,
                         "error": {"code": "invalid_params", "message": str(exc)}},
                        EXIT_USAGE)
        code = EXIT_OK if result["pass"] else EXIT_REFUSED
        if args.format == "text":
            sys.stdout.write(rt_guard.format_table(result))
            return code
        return emit({"ok": code == EXIT_OK, "command": command, "result": result}, code)

    if command == "style":
        # Read-only and rootless, like guard. Exit 0 = no error-level rule
        # matched (notices may exist), 3 = at least one did, 2 = unreadable.
        try:
            from . import rt_style
        except ImportError:
            import rt_style
        try:
            result = rt_style.check(Path(args.file), args.doc_type, pack=args.pack)
        except (rt_style.StyleInputError, OSError, UnicodeDecodeError) as exc:
            return emit({"ok": False, "command": "style check",
                         "error": {"code": "invalid_params", "message": str(exc)}},
                        EXIT_USAGE)
        code = EXIT_OK if result["pass"] else EXIT_REFUSED
        if args.format == "text":
            sys.stdout.write(rt_style.format_lines(result, args.file))
            return code
        return emit({"ok": code == EXIT_OK, "command": "style check",
                     "result": result}, code)

    if command == "engine":
        try:
            from . import rt_kit
        except ImportError:
            import rt_kit
        result = rt_kit.status()
        return emit({"ok": result["available"], "command": command,
                     "result": result},
                    EXIT_OK if result["available"] else EXIT_REFUSED)

    if command == "install":
        try:
            from .install import run_install
        except ImportError:
            from install import run_install
        return run_install(args)

    if command == "ui":
        try:
            from .rt_ui import run_ui
        except ImportError:
            from rt_ui import run_ui
        chosen_root = args.ui_root if args.ui_root is not None else args.root
        engine_root = Path(args.engine_root).expanduser() if args.engine_root else None
        return run_ui(
            root=Path(chosen_root).expanduser() if chosen_root is not None else None,
            engine_root=engine_root,
            port=args.port,
            no_open=args.no_open,
            explicit_root=chosen_root is not None,
        )

    if command == "demo":
        try:
            from .rt_demo_gongmun import run_demo_cli
        except ImportError:
            from rt_demo_gongmun import run_demo_cli
        return run_demo_cli(args)

    if not args.root:
        parser.error("the following arguments are required: --root")

    root = Path(args.root).expanduser()
    try:
        root.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        return emit({"ok": False, "command": command,
                     "error": {"code": "invalid_params",
                               "message": f"--root is not usable: {exc}"}},
                    EXIT_USAGE)
    try:
        core = RuntimeCore(root, args.engine_root)
        result, code = dispatch(core, args)
    except UsageError as exc:
        return emit({"ok": False, "command": command,
                     "error": {"code": "invalid_params", "message": str(exc)}},
                    EXIT_USAGE)
    except RpcError as exc:
        return emit({"ok": False, "command": command,
                     "error": exc.to_frame_error()},
                    EXIT_USAGE if exc.code in USAGE_CODES else EXIT_REFUSED)
    except Exception as exc:  # noqa: BLE001 - a bug must not look like a verdict
        import traceback
        log("runtime cli internal error:\n" + traceback.format_exc())
        return emit({"ok": False, "command": command,
                     "error": {"code": "internal_error",
                               "message": f"{type(exc).__name__}: see stderr"}},
                    EXIT_INTERNAL)
    return emit({"ok": code == EXIT_OK, "command": command, "result": result}, code)


if __name__ == "__main__":
    raise SystemExit(main())
