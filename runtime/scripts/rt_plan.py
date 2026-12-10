#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""OperationPlan, PlanValidation, ApprovalRequest/ApprovalRecord.

A plan declares its backend (orchestrator decision D9). This slice can execute
``preedit`` only; ``xml`` and ``com`` plans are refused with
``unsupported_backend`` that NAMES the backend which would serve them, so the
refusal is a routing answer rather than a wall.

WHAT "validate without executing" ACTUALLY MEANS HERE — recorded, because the
design doc promised more than the code can give:

``preedit``'s own refusals are raised from inside its execution path
(``ScriptAnomalyError`` at engine/scripts/preedit.py:136,
``AmbiguousCellRunError`` at :180, ``AmbiguousReplaceKeyError`` at :221 are all
thrown while the edit walks the document), and it ships no ``--dry-run``.
There is no way to reach that validator without either executing or editing
``engine/``, which this slice may not do.

So validation is derived from the SAME FACTS the engine uses, taken from
``form_inspect``'s preflight instead of from preedit's exception path:

  * ``table_map[*].cells[*].script_anomaly`` / ``charpr_suggested`` — the T30
    preflight, engine/scripts/form_inspect.py:620;
  * ``table_map[*].cells[*].color_anomaly`` — T127, same place;
  * ``--full-text`` run records — engine/scripts/form_inspect.py:913, whose run
    index is deliberately the same enumeration ``preedit --at-cell ROW,COL#RUN``
    edits (engine/scripts/form_inspect.py:122-125).

That reproduces the two refusals that matter (T30 anomaly, ambiguous cell run)
with the same code names preedit emits. Anything it cannot reach is listed in
``preflight.deferred`` rather than silently assumed clean, and preedit's own
refusal payload is passed through verbatim at apply.
"""
from __future__ import annotations

import hashlib
import re
import sys
import uuid
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from rt_codes import (  # noqa: E402
    APPROVAL_DECISIONS,
    IMPL_VERSION,
    KNOWN_BACKENDS,
    PLAN_SCHEMA,
    SUPPORTED_BACKENDS,
    RpcError,
)
from rt_jsonl import canonical_bytes  # noqa: E402
from rt_session import full_text_spec, now_utc  # noqa: E402

# --- op kinds ---------------------------------------------------------------
#: What this backend can execute, mapped onto the preedit subcommand that does
#: it (engine/scripts/preedit.py:2425, :2464, :2479, :2520).
PREEDIT_OP_KINDS: dict[str, str] = {
    "fill_cell": "fill-cells",
    "replace_at_cell": "replace",
    "set_run": "set-runs",
    "delete_guides": "delete-guides",
}
#: A real preedit subcommand this slice deliberately does not expose: its
#: contract is a header-level charPr rewrite with a post-check
#: (engine/scripts/preedit.py:2526, guards.assert_no_dangling_charpr at
#: engine/scripts/guards.py:142), which needs its own plan shape.
PREEDIT_NOT_IMPLEMENTED = ("normalize_clones",)

#: engine/scripts/xml_backend.py:27
XML_OP_KINDS = frozenset({
    "goto_text", "insert_text", "insert_equation", "insert_table",
    "page_binding", "replace_all", "insert_blank_before", "insert_picture",
    "set_line_spacing",
})
#: engine/scripts/com_backend.py:1598 (22 entries, verified against the source)
COM_OP_KINDS = frozenset({
    "replace_all", "put_field", "goto_text", "find_delete", "move",
    "insert_text", "insert_equation", "edit_equation", "insert_table",
    "insert_picture", "set_cell", "set_char_color", "delete_ctrls",
    "collapse_empty_paragraphs", "delete_blank_after", "delete_blank_before",
    "set_para_align", "insert_blank_before", "insert_hyperlink",
    "page_binding", "set_line_spacing", "page_break_before",
})

#: Refusals only the engine can raise, listed so a clean validation is never
#: read as "apply cannot refuse".
DEFERRED_REFUSALS = (
    "replace_key_ambiguous",
    "at_cell_expect_mismatch",
    "xml_wellformedness",
)

_OP_FIELDS: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    # kind: (required, optional)
    "fill_cell": (("row", "col"),
                  ("table", "at", "text", "lines", "charPr", "paraPr", "overwrite",
                   "belowLabel")),
    "replace_at_cell": (("row", "col", "text"),
                        ("table", "at", "run", "mode", "expect", "charPr")),
    "set_run": (("atPara", "run", "text"), ("at",)),
    "delete_guides": ((), ("color", "charPrIds")),
}

_AT_CONFLICT_FIELDS: dict[str, tuple[str, ...]] = {
    "fill_cell": ("table", "row", "col"),
    "replace_at_cell": ("table", "row", "col"),
    "set_run": ("atPara",),
}

_SEC_RE = re.compile(r"^Contents/section(\d+)\.xml$")
_P_OPEN_TAG_RE = re.compile(r"<hp:p(?:\s|>|/)")
_TBL_OPEN_TAG_RE = re.compile(r"<hp:tbl(?:\s|>)")


def _section_xmls(source_path: Path | str) -> list[tuple[int, str]]:
    """Read Contents/sectionN.xml strings in numeric order, matching preedit.py."""
    with zipfile.ZipFile(source_path, "r") as zf:
        names = [n for n in zf.namelist() if _SEC_RE.match(n)]
        names.sort(key=lambda n: int(_SEC_RE.match(n).group(1)))
        return [(i, zf.read(n).decode("utf-8")) for i, n in enumerate(names)]


def _strip_xml_comments_same_len(xml: str) -> str:
    """Replace <!-- ... --> with spaces of equal length so tag offsets stay exact."""
    if "<!--" not in xml:
        return xml
    out: list[str] = []
    pos = 0
    while True:
        c = xml.find("<!--", pos)
        if c < 0:
            out.append(xml[pos:])
            return "".join(out)
        out.append(xml[pos:c])
        e = xml.find("-->", c + 4)
        e = len(xml) if e < 0 else e + 3
        out.append(" " * (e - c))
        pos = e


def _flat_para_index_map(source_path: Path | str) -> dict[tuple[int, int], int]:
    """Map (section_index, byte_offset) -> flat preedit at_para index across sections."""
    mapping: dict[tuple[int, int], int] = {}
    flat_idx = 0
    for si, xml in _section_xmls(source_path):
        clean = _strip_xml_comments_same_len(xml)
        for m in _P_OPEN_TAG_RE.finditer(clean):
            mapping[(si, m.start())] = flat_idx
            flat_idx += 1
    return mapping


def _flat_table_index_map(source_path: Path | str) -> dict[tuple[int, int], int]:
    """Map (section_index, byte_offset) -> flat preedit --table index across sections."""
    mapping: dict[tuple[int, int], int] = {}
    flat_idx = 0
    for si, xml in _section_xmls(source_path):
        clean = _strip_xml_comments_same_len(xml)
        for m in _TBL_OPEN_TAG_RE.finditer(clean):
            mapping[(si, m.start())] = flat_idx
            flat_idx += 1
    return mapping


def resolve_at_to_preedit(kind: str, at_value: object,
                          source_path: Path | str | None = None, *,
                          op_at: str = "op") -> dict:
    """Validate canonical doc-core `at` via rt_doc.parse_address and translate to preedit coords.

    For `fill_cell` / `replace_at_cell`: returns `{"table": K, "row": R, "col": C}`.
    For `set_run`: returns `{"atPara": flat_idx}` when `source_path` is given, or `{}`
    when deferred until validation/apply has the document bytes.
    """
    import rt_doc

    try:
        parsed = rt_doc.parse_address(at_value)
    except rt_doc.DocError as exc:
        raise RpcError("bad_address", str(exc), at=op_at, address=at_value) from exc

    pkind = parsed["kind"]
    if kind in ("fill_cell", "replace_at_cell"):
        if pkind not in ("cell", "place"):
            raise RpcError(
                "bad_address",
                f"{op_at}.at for {kind} must name a cell (e.g. t0/r0/c1), got {pkind!r}",
                at=op_at, address=at_value, kind=kind)
        if source_path is not None:
            try:
                doc = rt_doc._load(str(source_path))
                res = rt_doc.resolve(doc, at_value, allow=("cell", "place"))
            except rt_doc.DocError as exc:
                raise RpcError("bad_address", str(exc), at=op_at, address=at_value) from exc
            cell = res.get("cell")
            tbl = res.get("table")
            if cell is None or tbl is None:
                raise RpcError(
                    "bad_address",
                    f"{op_at}.at {at_value!r} did not resolve to a table cell",
                    at=op_at, address=at_value, kind=kind)
            tbl_map = _flat_table_index_map(source_path)
            flat_t = tbl_map.get((tbl.si, tbl.start))
            if flat_t is None:
                raise RpcError(
                    "bad_address",
                    f"{op_at}.at {at_value!r} table offset not found in document",
                    at=op_at, address=at_value, kind=kind)
            return {"table": flat_t, "row": cell.row, "col": cell.col}
        if pkind == "cell" and not parsed.get("nest"):
            return {"table": parsed["t"], "row": parsed["r"], "col": parsed["c"]}
        return {}

    if kind == "set_run":
        if pkind not in ("para", "cellpara", "heading", "place"):
            raise RpcError(
                "bad_address",
                f"{op_at}.at for set_run must name a paragraph (e.g. p0 or t0/r0/c0/p0), got {pkind!r}",
                at=op_at, address=at_value, kind=kind)
        if source_path is not None:
            try:
                doc = rt_doc._load(str(source_path))
                res = rt_doc.resolve(doc, at_value)
            except rt_doc.DocError as exc:
                raise RpcError("bad_address", str(exc), at=op_at, address=at_value) from exc
            para = res.get("para")
            if para is None:
                raise RpcError(
                    "bad_address",
                    f"{op_at}.at {at_value!r} did not resolve to a paragraph",
                    at=op_at, address=at_value, kind=kind)
            para_map = _flat_para_index_map(source_path)
            flat_p = para_map.get((para.si, para.start))
            if flat_p is None:
                raise RpcError(
                    "bad_address",
                    f"{op_at}.at {at_value!r} paragraph offset not found in document",
                    at=op_at, address=at_value, kind=kind)
            return {"atPara": flat_p}
        return {}

    raise RpcError("unknown_field", f"{op_at} does not support 'at'", at=op_at, kind=kind)


#: The declaration a plan may carry beside its ops. Exactly the three inputs
#: ``check_residue`` already accepts — this adds no policy vocabulary of its
#: own, it stops the Runtime from withholding the three it had.
DECLARES_FIELDS = ("fillMap", "keep", "keepPattern")

#: ``check_residue.fill_map_scopes`` interprets exactly these two answers to
#: "what are the OTHER occurrences of a key that claims several strings".
FILL_MAP_SCOPES = ("form_text", "seats")


def _fold(text: str) -> str:
    """Whitespace-fold for comparing CALLER INPUT against the inventory.

    Deliberately not a second copy of the gate's matching rule: nothing here
    decides residue. It exists so ``"수 신"`` and ``"수신"`` in a hand-written
    declaration are recognised as naming the same inventory entry, the same
    tolerance ``check_residue._normalize`` applies before it compares. If the
    two ever disagree the consequence is a refusal at propose time, never a
    silent exemption at verify time — the safe direction.
    """
    return " ".join(str(text).split())


def _declared_value(entry, key: str):
    """``(text, scope)`` for one fill-map entry, or a loud refusal.

    Two shapes, both ``check_residue``'s (``normalize_fill_map`` flattens the
    scoped one for every downstream consumer): a bare string, or
    ``{"text": V, "other_occurrences": "form_text"|"seats"}`` for a key that
    claims more than one inventory string and needs to say what the rest are.
    """
    if isinstance(entry, str):
        return entry, None
    if isinstance(entry, dict):
        text = entry.get("text")
        scope = entry.get("other_occurrences")
        unknown = sorted(set(entry) - {"text", "other_occurrences"})
        if unknown:
            raise RpcError("unknown_field",
                           f"declares.fillMap[{key!r}] carries fields a scoped "
                           "value does not define",
                           key=key, unknown=unknown,
                           allowed=["text", "other_occurrences"])
        if not isinstance(text, str) or not text:
            raise RpcError("invalid_params",
                           f"declares.fillMap[{key!r}].text must be a non-empty "
                           "string", key=key)
        if scope is not None and scope not in FILL_MAP_SCOPES:
            raise RpcError("invalid_params",
                           f"declares.fillMap[{key!r}].other_occurrences must be "
                           f"one of {list(FILL_MAP_SCOPES)}",
                           key=key, offered=scope,
                           allowed=list(FILL_MAP_SCOPES))
        return text, scope
    raise RpcError("invalid_params",
                   f"declares.fillMap[{key!r}] must be a string, or an object "
                   'with "text" and optional "other_occurrences"', key=key)


def written_texts(ops: list) -> set:
    """Every string the plan's operations actually put into the document.

    This is what makes a declaration a RECORD rather than a request. A fill map
    tells the residue gate "an occurrence inside this value is text I wrote, not
    form text I left behind" — a claim that is only true if the plan wrote it.
    Without this binding the mechanism is a wildcard: declaring
    ``{"수신": "수신"}`` would lay a value span over the form's own label and
    attribute the label to itself, exempting it document-wide while changing
    nothing. Every value is therefore checked against the ops here, before the
    plan exists to be approved.
    """
    written: set = set()
    for op in ops:
        params = op.get("params") or {}
        text = params.get("text")
        if isinstance(text, str):
            written.add(_fold(text))
        lines = params.get("lines")
        if isinstance(lines, list):
            for line in lines:
                if isinstance(line, str):
                    written.add(_fold(line))
            if all(isinstance(line, str) for line in lines):
                written.add(_fold(" ".join(lines)))
    return written


def normalise_declares(declares, ops: list, *, inventory: dict | None = None):
    """Validate a plan's residue declaration, or refuse it. ``None`` stays None.

    ``inventory`` — ``{"keepable": {...}, "guide": {...}}`` of folded inventory
    strings — enables the checks that need to know what the form actually
    contains. It is optional so the binding rules can be exercised without a
    profile; when it is absent those two checks simply do not run, and the
    caller has not been told anything untrue.

    What this refuses, and why each one is a way the gate could have been
    turned off rather than informed:

    * a value the ops never wrote — the wildcard above;
    * a ``keepPattern`` that keeps everything — a gate with an empty forbidden
      list proves nothing, and ``.*`` is the shortest way to write that;
    * a ``keep`` entry that names no inventory entry — ``check_residue``
      compares a keep against the WHOLE normalized entry, so a prefix keeps
      nothing and does it silently; silence is the defect;
    * a ``keep`` entry that names a removal target — instruction prose is never
      keepable, and a caller who tries should be told, not quietly ignored.

    Everything it accepts is still subject to the gate itself: keeping an entry
    only removes it from the forbidden list, and attribution remains per
    occurrence.
    """
    if declares is None:
        return None
    if not isinstance(declares, dict):
        raise RpcError("invalid_params", "declares must be an object")
    unknown = sorted(set(declares) - set(DECLARES_FIELDS))
    if unknown:
        raise RpcError("unknown_field",
                       "declares carries fields it does not define",
                       unknown=unknown, allowed=list(DECLARES_FIELDS))
    if not any(declares.get(name) for name in DECLARES_FIELDS):
        raise RpcError(
            "invalid_params",
            "declares is empty; omit it rather than declaring nothing — an "
            "empty declaration and no declaration must not grade differently",
            allowed=list(DECLARES_FIELDS))

    written = written_texts(ops)
    out: dict = {}

    raw_map = declares.get("fillMap")
    if raw_map is not None:
        if not isinstance(raw_map, dict):
            raise RpcError("invalid_params", "declares.fillMap must be an object")
        fill_map: dict = {}
        for key, entry in raw_map.items():
            if not isinstance(key, str) or not key.strip():
                raise RpcError("invalid_params",
                               "declares.fillMap keys must be non-empty strings",
                               key=key)
            text, scope = _declared_value(entry, key)
            if _fold(text) not in written:
                raise RpcError(
                    "invalid_params",
                    f"declares.fillMap[{key!r}] declares a value this plan does "
                    "not write; a fill map records what the operations put in "
                    "the document, and a value the plan never writes would "
                    "exempt form text on no authority",
                    key=key, value=text)
            fill_map[key] = ({"text": text, "other_occurrences": scope}
                             if scope is not None else text)
        out["fillMap"] = fill_map

    raw_keep = declares.get("keep")
    if raw_keep is not None:
        if not isinstance(raw_keep, list):
            raise RpcError("invalid_params", "declares.keep must be an array")
        keep: list = []
        for index, entry in enumerate(raw_keep):
            if not isinstance(entry, str) or not entry.strip():
                raise RpcError("invalid_params",
                               f"declares.keep[{index}] must be a non-empty "
                               "string", at=f"declares.keep[{index}]")
            folded = _fold(entry)
            if inventory is not None:
                if folded in inventory.get("guide", ()):
                    raise RpcError(
                        "invalid_params",
                        f"declares.keep[{index}] names a guide removal target; "
                        "instruction prose is never keepable, because a correct "
                        "fill REPLACES it rather than keeping it as a prefix",
                        at=f"declares.keep[{index}]", text=entry)
                if folded not in inventory.get("keepable", ()):
                    raise RpcError(
                        "invalid_params",
                        f"declares.keep[{index}] names no inventory entry; a "
                        "keep is matched against the WHOLE entry, so a prefix "
                        "or an invented string keeps nothing and would do it "
                        "silently",
                        at=f"declares.keep[{index}]", text=entry)
            keep.append(entry)
        out["keep"] = keep

    pattern = declares.get("keepPattern")
    if pattern is not None:
        if not isinstance(pattern, str):
            raise RpcError("invalid_params",
                           "declares.keepPattern must be a string")
        try:
            compiled = re.compile(pattern)
        except re.error as exc:
            raise RpcError("invalid_params",
                           f"declares.keepPattern is not a valid regex: {exc}",
                           pattern=pattern) from exc
        # A pattern that matches at position 0 of the empty string matches the
        # start of EVERY entry, so ``check_residue``'s ``keep_re.match`` keeps
        # the whole inventory and the gate is left with nothing to judge. That
        # is a disabled gate wearing a policy's clothes.
        if compiled.match("") is not None:
            raise RpcError(
                "invalid_params",
                "declares.keepPattern matches every inventory entry, which "
                "would leave the residue gate with an empty forbidden list; "
                "name the entries that legitimately survive instead",
                pattern=pattern)
        out["keepPattern"] = pattern

    return out


def _finding(code: str, msg: str, at: str, **extra) -> dict:
    row = {"code": code, "msg": msg, "at": at}
    row.update(extra)
    return row


def _check_int(value, name, at, hard):
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        hard.append(_finding("op_field_invalid",
                             f"{name} must be a non-negative integer", at))
        return None
    return value


class OperationPlan:
    def __init__(self, payload: dict):
        self.payload = payload

    @property
    def id(self) -> str:
        return self.payload["planId"]

    @property
    def hash(self) -> str:
        return self.payload["planHash"]

    @property
    def state(self) -> str:
        return self.payload["state"]

    @state.setter
    def state(self, value: str) -> None:
        self.payload["state"] = value

    def public(self) -> dict:
        return dict(self.payload)


def _classify_foreign_kind(kind: str) -> str | None:
    if kind in XML_OP_KINDS and kind in COM_OP_KINDS:
        return "xml or com"
    if kind in XML_OP_KINDS:
        return "xml"
    if kind in COM_OP_KINDS:
        return "com"
    return None


#: The one provenance a plan can carry. Set from the identity of the connection
#: a plan arrived on — the runtime the bundled test agents launch is started
#: with ``--provider-identity mock`` — never from a ``proposer`` string, which
#: any caller can spell. A plan from a test agent is a test value, not an
#: agent's reading of the document, and it says so in its own payload so every
#: surface that shows the plan can label it without guessing.
PROVENANCES = frozenset({"mock"})


def build_plan(*, session_id: str, backend: str, ops: list, proposer: str,
               bound_sha256: str, base: dict | None = None,
               reverses: dict | None = None, declares=None,
               inventory: dict | None = None,
               provenance: str | None = None,
               mock_ops: list[str] | None = None,
               source_path: Path | str | None = None) -> OperationPlan:
    """Create a plan. Refuses an unservable backend or op kind before anything else.

    ``base`` is the published candidate these ops are chained onto, or ``None``
    for the session source. ``bound_sha256`` is that subject's digest either
    way, so a plan on a candidate binds the candidate's bytes and ``opsHash``
    separates two identical edits made at different points in the chain — the
    Phase 2 parity property survives unchanged because the subject is still one
    digest.

    ``reverses`` names the candidate this plan undoes, when it undoes one. The
    runtime records the claim; it does not derive it. What makes the claim
    checkable is ``candidate/compare`` after the apply, not this field.
    """
    if backend not in SUPPORTED_BACKENDS:
        known = backend in KNOWN_BACKENDS
        raise RpcError(
            "unsupported_backend",
            (f"backend {backend!r} is declared by the protocol but this build "
             f"executes only {', '.join(SUPPORTED_BACKENDS)}")
            if known else f"unknown backend {backend!r}",
            declared=backend, supported=list(SUPPORTED_BACKENDS),
            known=list(KNOWN_BACKENDS))
    if not isinstance(ops, list) or not ops:
        raise RpcError("invalid_params", "ops must be a non-empty array")

    normalised = []
    seen_ids: set[str] = set()
    for index, op in enumerate(ops):
        at = f"ops[{index}]"
        if not isinstance(op, dict):
            raise RpcError("invalid_params", f"{at} must be an object")
        kind = op.get("kind")
        if not isinstance(kind, str):
            raise RpcError("invalid_params", f"{at}.kind must be a string")
        if kind not in PREEDIT_OP_KINDS:
            owner = _classify_foreign_kind(kind)
            if owner is not None:
                raise RpcError(
                    "unsupported_backend",
                    f"op kind {kind!r} is served by the {owner} backend, which "
                    "this build does not execute",
                    at=at, kind=kind, servedBy=owner,
                    supported=list(SUPPORTED_BACKENDS))
            raise RpcError(
                "unknown_op_kind",
                f"op kind {kind!r} is not known to the "
                f"{', '.join(SUPPORTED_BACKENDS)} backend",
                at=at, kind=kind, knownKinds=sorted(PREEDIT_OP_KINDS),
                notImplemented=list(PREEDIT_NOT_IMPLEMENTED))
        required, optional = _OP_FIELDS[kind]
        allowed = set(required) | set(optional) | {"kind", "opId"}
        unknown = sorted(set(op) - allowed)
        if unknown:
            raise RpcError("unknown_field",
                           f"{at} carries fields this op kind does not define",
                           at=at, kind=kind, unknown=unknown,
                           allowed=sorted(allowed))
        translated_at: dict | None = None
        if "at" in op:
            conflict_fields = _AT_CONFLICT_FIELDS.get(kind, ())
            conflicts = [name for name in conflict_fields if name in op]
            if conflicts:
                raise RpcError(
                    "invalid_params",
                    f"{at} cannot mix 'at' with legacy target fields: {', '.join(conflicts)}",
                    at=at, kind=kind, conflicts=conflicts)
            eff_required = [name for name in required if name not in conflict_fields]
            missing = [name for name in eff_required if name not in op]
            if missing:
                raise RpcError("invalid_params", f"{at} is missing required fields",
                               at=at, kind=kind, missing=missing)
            translated_at = resolve_at_to_preedit(
                kind, op["at"], source_path=source_path, op_at=at)
        else:
            missing = [name for name in required if name not in op]
            if missing:
                raise RpcError("invalid_params", f"{at} is missing required fields",
                               at=at, kind=kind, missing=missing)
        op_id = op.get("opId") or f"op-{index + 1}"
        if not isinstance(op_id, str) or op_id in seen_ids:
            raise RpcError("invalid_params",
                           f"{at}.opId must be a string unique within the plan",
                           at=at, opId=op_id)
        seen_ids.add(op_id)
        params = {key: value for key, value in op.items()
                  if key not in ("kind", "opId")}
        if translated_at:
            params.pop("at", None)
            params.update(translated_at)
        normalised.append({"opId": op_id, "kind": kind, "params": params})

    payload = {
        "schema": PLAN_SCHEMA,
        "planId": uuid.uuid4().hex,
        "sessionId": session_id,
        "backend": backend,
        "boundSha256": bound_sha256,
        "base": dict(base) if base else None,
        "reverses": dict(reverses) if reverses else None,
        "createdUtc": now_utc(),
        "proposer": proposer,
        "implVersion": IMPL_VERSION,
        "ops": normalised,
        # The residue declaration rides BESIDE the ops, never inside them, and
        # ``opsHash`` is computed over ``ops`` alone — so two identical edits
        # still hash identically whether or not one of them declared a keep
        # list, and the Phase 2 parity property survives untouched
        # (tests/test_runtime_parity.py). ``planHash`` covers the whole payload
        # and therefore DOES move, which is the point: an approval binds the
        # exemptions as tightly as it binds the edits.
        "declares": normalise_declares(declares, normalised,
                                       inventory=inventory),
        "state": "proposed",
    }
    # Only present for a test agent's plan, so every other plan hashes exactly
    # as it did before the field existed. Inside the hashed payload on purpose:
    # an approval of a test value binds the fact that it was one.
    if provenance is not None:
        if provenance not in PROVENANCES:
            raise RpcError("invalid_params", "unknown provenance", provenance=provenance)
        payload["provenance"] = provenance
        # A plan that repeats some test values without coming from the test
        # agent names which ops those are; the rest are not test values. Absent
        # means every op is (a test agent's own plan).
        if mock_ops is not None:
            payload["mockOps"] = sorted(set(mock_ops))
    payload["opsHash"] = ops_hash(backend, bound_sha256, normalised)
    payload["planHash"] = hashlib.sha256(
        canonical_bytes(payload, omit=("state",))).hexdigest()
    return OperationPlan(payload)


def ops_hash(backend: str, bound_sha256: str, ops: list) -> str:
    """Hash the INTENT: this document, this backend, these operations.

    Two hashes, two jobs, and conflating them is how a parity claim turns into
    a tautology:

      * ``planHash`` covers the whole object, identity and timestamp included.
        That is what an approval binds to, and it must differ between two
        proposals of the same edit — otherwise approving one would approve the
        other (``resolve_approval`` below).
      * ``opsHash`` covers only what the caller asked for against the bytes it
        asked against. It is identical whenever the document, the target and
        the operation are identical, no matter which front end proposed it or
        when. That is the Phase 2 exit property, and
        ``tests/test_runtime_parity.py`` measures it.
    """
    return hashlib.sha256(canonical_bytes({
        "backend": backend,
        "boundSha256": bound_sha256,
        "ops": ops,
    })).hexdigest()


# --- validation -------------------------------------------------------------

def _cell_index(profile: dict) -> dict[tuple[int, int, int], dict]:
    index: dict[tuple[int, int, int], dict] = {}
    for table in profile.get("table_map", []):
        for cell in table.get("cells", []):
            addr = cell.get("addr") or {}
            try:
                key = (int(table.get("index")), int(addr["row"]), int(addr["col"]))
            except (TypeError, ValueError, KeyError):
                continue
            index[key] = cell
    return index


def wanted_full_text(plan: OperationPlan, *,
                     source_path: Path | str | None = None) -> list[str]:
    """--full-text specs the profile-derived checks need, deduplicated."""
    specs: list[str] = []
    for op in plan.payload["ops"]:
        kind, params = op["kind"], op["params"]
        if "at" in params and source_path is not None:
            try:
                resolved = resolve_at_to_preedit(kind, params["at"], source_path=source_path)
                params = {**params, **resolved}
            except RpcError:
                pass
        entry = None
        if kind == "replace_at_cell":
            entry = {"table": params.get("table", 0),
                     "row": params.get("row"), "col": params.get("col")}
        elif kind == "set_run":
            entry = {"atPara": params.get("atPara")}
        if entry is None:
            continue
        try:
            spec = full_text_spec(entry)
        except (TypeError, ValueError, KeyError):
            continue
        if spec not in specs:
            specs.append(spec)
    return specs


def _full_text_lookup(profile: dict) -> tuple[dict, dict]:
    """(cells_by_addr, paras_by_at_para) from a profile's opt-in full_text."""
    cells: dict[tuple[int, int, int], dict] = {}
    paras: dict[int, dict] = {}
    # Shapes are form_inspect's own: a paragraph request answers with
    # ``at_para``/``runs`` and a cell request with ``table``/``addr``/``runs``
    # (engine/scripts/form_inspect.py:965-1039).
    for entry in profile.get("full_text", []) or []:
        if "at_para" in entry:
            try:
                paras[int(entry["at_para"])] = entry
            except (TypeError, ValueError):
                continue
            continue
        addr = entry.get("addr") or {}
        try:
            cells[(int(entry.get("table", 0)), int(addr["row"]),
                   int(addr["col"]))] = entry
        except (TypeError, ValueError, KeyError):
            continue
    return cells, paras


def safe_full_text_specs(specs: list[str], base_profile: dict) -> list[str]:
    """Drop cell specs the base profile says do not exist.

    ``--full-text`` on a missing cell is a usage exit from form_inspect
    (engine/scripts/form_inspect.py:1032-1037), which would take the whole
    validation down instead of producing a ``cell_address_unknown`` finding.
    Paragraph specs cannot be pre-checked (``at_para`` addresses every
    paragraph, not just anchors), so they are attempted and the caller falls
    back if the child refuses.
    """
    cells = _cell_index(base_profile)
    keep: list[str] = []
    for spec in specs:
        if spec.startswith("PARA:"):
            keep.append(spec)
            continue
        try:
            table_text, _, addr_text = spec.partition(":")
            row_text, _, col_text = addr_text.partition(",")
            key = (int(table_text), int(row_text), int(col_text))
        except (TypeError, ValueError):
            continue
        if key in cells:
            keep.append(spec)
    return keep


def validate_plan(plan: OperationPlan, *, profile: dict,
                  current_sha256: str,
                  source_path: Path | str | None = None) -> dict:
    """PlanValidation (§3.7). Never executes anything."""
    hard: list[dict] = []
    warn: list[dict] = []
    stale = plan.payload["boundSha256"] != current_sha256
    if stale:
        hard.append(_finding(
            "plan_stale",
            "the session source changed after this plan was proposed; re-propose "
            "against the current bytes",
            "plan",
            boundSha256=plan.payload["boundSha256"],
            currentSha256=current_sha256))

    cells = _cell_index(profile)
    ft_cells, ft_paras = _full_text_lookup(profile)

    for op in plan.payload["ops"]:
        at = f"ops[{op['opId']}]"
        kind, params = op["kind"], op["params"]
        if "at" in params:
            try:
                resolved = resolve_at_to_preedit(
                    kind, params["at"], source_path=source_path, op_at=at)
            except RpcError as exc:
                hard.append(_finding("op_field_invalid", exc.message, at,
                                     address=params["at"]))
                continue
            params = {**params, **resolved}

        if kind in ("fill_cell", "replace_at_cell"):
            table = params.get("table", 0)
            row, col = params.get("row"), params.get("col")
            if (_check_int(table, "table", at, hard) is None
                    or _check_int(row, "row", at, hard) is None
                    or _check_int(col, "col", at, hard) is None):
                continue
            cell = cells.get((int(table), int(row), int(col)))
            if cell is None:
                hard.append(_finding(
                    "cell_address_unknown",
                    f"table {table} has no cell at ({row},{col}) in this document",
                    at, table=table, row=row, col=col))
                continue
            classification = cell.get("classification")
            # A below-label fill writes under the printed label, so the cell is
            # not a fill target and its first run is the label's: the engine
            # checks the runs the value will actually take (T30) itself.
            below_label = kind == "fill_cell" and "belowLabel" in params
            if below_label:
                if not str(cell.get("text_preview") or "").strip():
                    hard.append(_finding(
                        "op_field_invalid",
                        "fill_cell with belowLabel needs a cell whose first "
                        "paragraph holds the label; this cell is blank, so it is "
                        "an ordinary fill", at))
            elif classification != "fill_target":
                warn.append(_finding(
                    "cell_not_fill_target",
                    f"cell ({row},{col}) is classified {classification!r}, not a "
                    "fill target; the form scan does not expect a value here",
                    at, classification=classification))
            if not below_label and cell.get("script_anomaly") and not params.get("charPr"):
                suggested = cell.get("charpr_suggested")
                hard.append(_finding(
                    "fill_charpr_script_anomaly",
                    "preserving this run's charPr means printing smaller or "
                    "narrower than the body baseline (T30); declare charPr",
                    at, charPr=cell.get("charpr"), charPrSuggested=suggested,
                    preeditFlag=["--charpr-per-cell", f"{row},{col}={suggested}"]))
            if not below_label and cell.get("color_anomaly") and not params.get("charPr"):
                warn.append(_finding(
                    "fill_charpr_color_anomaly",
                    "this run's charPr is not black/auto, so the fill would take "
                    "the guide colour (T127); declare charPr to override",
                    at, colorValue=cell.get("color_value")))

        if kind == "fill_cell":
            has_text = isinstance(params.get("text"), str)
            lines = params.get("lines")
            has_lines = isinstance(lines, list) and all(
                isinstance(item, str) for item in lines)
            if has_text == has_lines:
                hard.append(_finding(
                    "op_field_invalid",
                    "fill_cell needs exactly one of text (a string) or lines (an "
                    "array of strings)", at))
            if "belowLabel" in params:
                below = params.get("belowLabel")
                if not isinstance(below, dict) or (
                        set(below) - {"label", "previous"}):
                    hard.append(_finding(
                        "op_field_invalid",
                        "belowLabel must be an object with label and optional "
                        "previous", at))
                else:
                    label = below.get("label")
                    prev = below.get("previous")
                    if not isinstance(label, str) or not label.strip():
                        hard.append(_finding(
                            "op_field_invalid",
                            "belowLabel.label must be a non-empty string", at))
                    if prev is not None and not isinstance(prev, str):
                        hard.append(_finding(
                            "op_field_invalid",
                            "belowLabel.previous must be a string when present",
                            at))
                if not has_lines or has_text or not lines:
                    hard.append(_finding(
                        "op_field_invalid",
                        "fill_cell with belowLabel requires lines (not text)",
                        at))
                if params.get("overwrite"):
                    hard.append(_finding(
                        "op_field_invalid",
                        "fill_cell with belowLabel cannot set overwrite", at))

        elif kind == "replace_at_cell":
            mode = params.get("mode", "replace")
            if mode not in ("replace", "append"):
                hard.append(_finding("op_field_invalid",
                                     "mode must be 'replace' or 'append'", at,
                                     mode=mode))
            if not isinstance(params.get("text"), str):
                hard.append(_finding("op_field_invalid", "text must be a string", at))
            if params.get("run") is None:
                key = (int(params.get("table", 0)), int(params["row"]),
                       int(params["col"]))
                entry = ft_cells.get(key)
                runs = (entry or {}).get("runs") or []
                if len(runs) > 1:
                    hard.append(_finding(
                        "at_cell_run_ambiguous",
                        f"cell ({params['row']},{params['col']}) has "
                        f"{len(runs)} text runs; name one with run",
                        at, runs=[{"index": r.get("index"), "text": r.get("text"),
                                   "charpr": r.get("charpr")} for r in runs]))
                elif entry is None:
                    warn.append(_finding(
                        "run_inventory_unavailable",
                        "the run inventory for this cell could not be read, so "
                        "run ambiguity was not checked here", at))

        elif kind == "set_run":
            at_para = _check_int(params.get("atPara"), "atPara", at, hard)
            run_index = _check_int(params.get("run"), "run", at, hard)
            if at_para is None or run_index is None:
                continue
            if not isinstance(params.get("text"), str):
                hard.append(_finding("op_field_invalid", "text must be a string", at))
            entry = ft_paras.get(at_para)
            if entry is None:
                warn.append(_finding(
                    "run_inventory_unavailable",
                    f"paragraph {at_para} was not returned by the run inventory, "
                    "so its run addresses were not checked", at))
            else:
                indexes = {r.get("index") for r in (entry.get("runs") or [])}
                if run_index not in indexes:
                    hard.append(_finding(
                        "run_address_unknown",
                        f"paragraph {at_para} has no run {run_index}",
                        at, available=sorted(i for i in indexes if i is not None)))

        elif kind == "delete_guides":
            if not params.get("color") and not params.get("charPrIds"):
                hard.append(_finding(
                    "op_field_invalid",
                    "delete_guides needs color or charPrIds; deleting every "
                    "coloured paragraph unasked is not an option", at))

    return {
        "planId": plan.id,
        "planHash": plan.hash,
        "backend": plan.payload["backend"],
        "boundSha256": plan.payload["boundSha256"],
        "currentSha256": current_sha256,
        "stale": stale,
        "ok": not hard,
        "verdict": "pass" if not hard else "fail",
        "hard": hard,
        "warn": warn,
        "counts": {"hard": len(hard), "warn": len(warn), "ops": len(plan.payload["ops"])},
        "preflight": {
            "level": "structural+profile",
            "source": "engine/scripts/form_inspect.py preflight fields",
            "deferred": list(DEFERRED_REFUSALS),
            "note": ("preedit raises its own refusals from inside its edit path "
                     "and ships no dry run; a clean validation is not a promise "
                     "that apply cannot refuse"),
        },
    }


# --- approvals --------------------------------------------------------------

class ApprovalRecord:
    def __init__(self, payload: dict):
        self.payload = payload

    @property
    def id(self) -> str:
        return self.payload["approvalId"]

    @property
    def state(self) -> str:
        return self.payload["state"]

    def public(self) -> dict:
        return dict(self.payload)


def request_approval(plan: OperationPlan, requested_by: str) -> ApprovalRecord:
    return ApprovalRecord({
        "approvalId": uuid.uuid4().hex,
        "planId": plan.id,
        "planHash": plan.hash,
        "state": "pending",
        "requestedUtc": now_utc(),
        "requestedBy": requested_by,
        "resolvedUtc": None,
        "approver": None,
        "decision": None,
    })


def resolve_approval(record: ApprovalRecord, *, plan_id: str, plan_hash: str,
                     decision: str, approver: str, reason: str | None = None,
                     reason_code: str | None = None) -> ApprovalRecord:
    """Bind the decision to an exact plan id AND plan hash, or refuse.

    The Runtime never fabricates approval and never approves something other
    than what was shown — the same rule ``pipeline_ctl gate`` enforces by
    refusing to resolve a human gate without a matching APPROVALS.md line
    (modules/report/scripts/pipeline_ctl.py:1159).
    """
    if decision not in APPROVAL_DECISIONS:
        raise RpcError("invalid_params",
                       f"decision must be one of {list(APPROVAL_DECISIONS)}",
                       decision=decision)
    if record.state != "pending":
        raise RpcError("approval_already_resolved",
                       f"approval is already {record.state}",
                       approvalId=record.id, state=record.state)
    if plan_id != record.payload["planId"] or plan_hash != record.payload["planHash"]:
        raise RpcError(
            "approval_binding_mismatch",
            "this approval names a different plan than the one being approved",
            approvalId=record.id,
            boundPlanId=record.payload["planId"],
            boundPlanHash=record.payload["planHash"],
            offeredPlanId=plan_id, offeredPlanHash=plan_hash)
    record.payload["state"] = decision
    record.payload["decision"] = decision
    record.payload["approver"] = approver
    record.payload["resolvedUtc"] = now_utc()
    # Why it was returned is its own field. It was once passed as the approver,
    # which wrote a person's feedback into the record of who decided.
    if reason is not None:
        if not isinstance(reason, str):
            raise RpcError("invalid_params", "reason must be a string")
        record.payload["reason"] = reason
    if reason_code is not None:
        record.payload["reasonCode"] = reason_code
    return record
