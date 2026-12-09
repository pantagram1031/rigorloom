#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Execute an approved plan against a COPY, then publish a bound candidate.

Three properties this module owes the rest of the system:

1. **The source is never the subject.** Every step reads one file and writes
   another under ``work/``; the session's source copy is input to step 1 and is
   never an output. That is ``preedit``'s own rule
   (engine/scripts/preedit.py:2335) carried up one level.
2. **A candidate is canonical only once its receipt lands.** Publication is two
   renames — artifact, then receipt — and the run directory is removed if
   anything between them fails. A run directory without ``receipt.json`` is not
   a candidate, which is why ``list_candidates`` skips it. Same shape as
   ``rollback_publication`` in
   pipeline/scripts/diagnostic_candidate_core.py:26.
3. **A check that could not run is never a pass.** ``VerificationReport``
   carries ``unavailable`` as a first-class state and ``acceptance`` is false
   whenever a required check did not run — the rule ``visual_verify`` states at
   pipeline/scripts/visual_verify.py:42-47 ("acceptance is not nothing failed").

E1.4 ADDS A FOURTH, AND IT CLOSES A REAL DEFECT.

Until this slice every apply started from ``session.source``, so two applies in
a row produced two SIBLINGS of the source rather than a chain: the second
candidate silently did not contain the first edit, and exporting it lost work
the user had already approved. There was no lineage to walk and therefore
nothing an undo could be the inverse OF.

4. **A candidate names its parent.** A plan may declare a ``base`` — a
   published candidate of the same session — and then the ops are chained onto
   THAT artifact and the receipt records ``base: {runId, sha256}``. A plan with
   no base still starts from the source and records ``base: null``, which is
   the root of the chain. A plan may additionally declare ``reverses``, the
   candidate whose effect it undoes; that too lands in the receipt, so "which
   candidate reverses which" is a runtime fact rather than something a client
   remembered. Nothing is ever deleted or rewritten: history is append-only and
   an undo is one more candidate.

5. **The bytes that were checked are the bytes that run.** An apply copies its
   input — the session source, or the base candidate — ONCE into a private
   directory under ``work/``, hashes that copy against the plan's
   ``boundSha256``, and profiles, executes and grades from the copy alone. A
   change to the runtime's own copy after the check therefore cannot reach the
   candidate, and the receipt's ``input`` names the digest that actually ran.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
import sys
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import NamedTuple

sys.path.insert(0, str(Path(__file__).resolve().parent))
from rt_codes import IMPL_VERSION, RECEIPT_SCHEMA, RpcError  # noqa: E402
from rt_jsonl import canonical_bytes  # noqa: E402
from rt_session import atomic_write_bytes, now_utc, sha256_file  # noqa: E402

RECEIPT_NAME = "receipt.json"
REQUIRED_CHECKS = ("check_residue",)
#: Run-private input copies live in ``work/input-<label>/``.
INPUT_DIR_PREFIX = "input-"


class Cancelled(Exception):
    """Raised by a checkpoint between steps. Cooperative, never a kill."""


def _argv_for(kind: str, params: dict, source: Path, target: Path) -> list[str]:
    """One preedit invocation per op. Chained by the caller through work files."""
    if kind == "fill_cell":
        table = int(params.get("table", 0))
        row, col = int(params["row"]), int(params["col"])
        argv = ["fill-cells", str(source), "--out", str(target),
                "--table", str(table)]
        if isinstance(params.get("lines"), list):
            for line in params["lines"]:
                argv += ["--cell-line", f"{row},{col}={line}"]
        else:
            argv += ["--cell", f"{row},{col}={params['text']}"]
        if params.get("charPr"):
            argv += ["--charpr-per-cell", f"{row},{col}={params['charPr']}"]
        if params.get("paraPr"):
            argv += ["--parapr-per-cell", f"{row},{col}={params['paraPr']}"]
        if params.get("overwrite"):
            argv.append("--overwrite")
        below = params.get("belowLabel")
        if isinstance(below, dict):
            argv += ["--below-label", f"{row},{col}={below['label']}"]
            if below.get("previous") is not None:
                argv += ["--below-label-previous",
                         f"{row},{col}={below['previous']}"]
        return argv

    if kind == "replace_at_cell":
        table = int(params.get("table", 0))
        row, col = int(params["row"]), int(params["col"])
        addr = f"{row},{col}"
        if params.get("run") is not None:
            addr += f"#{int(params['run'])}"
        flag = ("--at-cell-append" if params.get("mode") == "append"
                else "--at-cell")
        argv = ["replace", str(source), "--out", str(target),
                "--table", str(table), flag, f"{addr}={params['text']}"]
        if params.get("expect") is not None:
            argv += ["--at-cell-expect", f"{addr}={params['expect']}"]
        if params.get("charPr"):
            argv += ["--at-cell-charpr", f"{addr}={params['charPr']}"]
        return argv

    if kind == "set_run":
        return ["set-runs", str(source), "--out", str(target),
                "--run", f"{int(params['atPara'])},{int(params['run'])}="
                         f"{params['text']}"]

    if kind == "delete_guides":
        argv = ["delete-guides", str(source), "--out", str(target)]
        if params.get("color"):
            argv += ["--color", str(params["color"])]
        if params.get("charPrIds"):
            argv += ["--charpr-ids", ",".join(str(x) for x in params["charPrIds"])]
        return argv

    raise RpcError("unknown_op_kind", f"no preedit mapping for {kind!r}", kind=kind)


def _atomic_move(source: Path, target: Path) -> None:
    """Stream the finished work file into place, durably.

    The copy is written through a handle opened for WRITING so it can be
    fsynced: ``os.fsync`` on a read-only handle is ``EBADF`` on Windows, which
    is exactly the kind of platform detail a "just copy then fsync" shortcut
    hides until the first real run.
    """
    tmp = target.with_name(f".tmp-{uuid.uuid4().hex}-{target.name}")
    with source.open("rb") as reader, tmp.open("wb") as writer:
        shutil.copyfileobj(reader, writer, 1024 * 1024)
        writer.flush()
        os.fsync(writer.fileno())
    os.replace(tmp, target)


def _publish_receipt(run_dir: Path, receipt: dict) -> Path:
    """Write the receipt LAST. Its presence is what makes the run canonical."""
    body = dict(receipt)
    body["bodySha256"] = hashlib.sha256(
        canonical_bytes(receipt, omit=("bodySha256",))).hexdigest()
    target = run_dir / RECEIPT_NAME
    atomic_write_bytes(target, json.dumps(body, ensure_ascii=False, indent=2,
                                     sort_keys=True, allow_nan=False).encode("utf-8"))
    return target


def verification_report(tools, source_profile: Path, candidate: Path,
                        declaration: dict | None = None) -> dict:
    """Run the offline checkers we have; report the ones we do not as unavailable.

    ``declaration`` is the approved plan's residue declaration, or ``None``.
    It is lifted to the report's own ``exemptions`` field rather than left
    buried in a checker row, because "was this verdict reached with exemptions,
    and which" is a question about the ACCEPTANCE, not about one checker's
    internals. A report with no exemptions carries ``None`` there, so the two
    cases are distinguishable without inspecting a checker payload.
    """
    checks = [tools.residue(source_profile, candidate, declaration)]
    by_name = {row["checker"]: row for row in checks}
    ran_all = all(by_name.get(name, {}).get("state") == "ran"
                  for name in REQUIRED_CHECKS)
    clean = all(by_name.get(name, {}).get("ok") is True for name in REQUIRED_CHECKS)
    if not ran_all:
        reason = "a required check did not run"
    elif not clean:
        reason = "a required check reported findings"
    else:
        reason = None
    exemptions = None
    for row in checks:
        if isinstance(row.get("exemptions"), dict):
            exemptions = row["exemptions"]
            break
    return {
        "required": list(REQUIRED_CHECKS),
        "ranAll": ran_all,
        "acceptance": bool(ran_all and clean),
        "reason": reason,
        "checks": checks,
        # None when the plan declared nothing — the strict, report-final grade.
        "exemptions": exemptions,
        "note": ("acceptance asserts that every required check RAN and was "
                 "clean; a check that could not run is reported unavailable and "
                 "never counted as a pass. When exemptions is not null the "
                 "verdict was reached with a declared keep list or fill map, "
                 "and that block names every entry it exempted"),
    }


def candidate_artifact(session, run_id: str) -> tuple[Path, dict]:
    """(path, receipt) for a published candidate, verified before it is handed out.

    Every caller that wants to READ a candidate — profile it, chain onto it,
    compare it — goes through here rather than composing a path, because
    ``read_receipt`` re-hashes the artifact against its binding and refuses on
    drift. A path built by hand would skip that check silently.
    """
    receipt = read_receipt(session, run_id)
    path = session.candidates_dir / run_id / str(receipt["candidate"]["path"])
    return path, receipt


class InputSnapshot(NamedTuple):
    """A private, read-only copy of an input and the digest of THAT copy."""
    path: Path
    sha256: str
    bytes: int
    kind: str  # "session_source" | "candidate"


def _discard_snapshot(directory: Path) -> None:
    for entry in directory.glob("*"):
        try:
            os.chmod(entry, stat.S_IREAD | stat.S_IWRITE)  # Windows will not unlink read-only
        except OSError:
            pass
    shutil.rmtree(directory, ignore_errors=True)


@contextmanager
def private_snapshot(session, source: Path, label: str, *, expected_sha256: str,
                     kind: str, stale_message: str, **refusal):
    """Copy ``source`` once, hash the copy, and refuse unless it is ``expected_sha256``.

    The copy is made on the runtime's own filesystem (``work/input-<label>/``)
    and keeps the source's file name, so every later reader — form_inspect,
    preedit, the residue gate — sees the same name it always did, but bytes
    nobody else can change. The digest is computed from the COPY: that is the
    whole point, a digest of the original says nothing about what a later
    ``open`` of it returns. The directory is removed when the block exits,
    however it exits.
    """
    session.work_dir.mkdir(parents=True, exist_ok=True)
    directory = session.work_dir / f"{INPUT_DIR_PREFIX}{label}"
    try:
        directory.mkdir(exist_ok=False)
    except OSError as exc:
        raise RpcError("publication_failed", "could not create the input snapshot",
                       detail=str(exc)) from exc
    try:
        target = directory / source.name
        try:
            with source.open("rb") as reader, target.open("xb") as writer:
                shutil.copyfileobj(reader, writer, 1024 * 1024)
            os.chmod(target, stat.S_IREAD)
            digest, size = sha256_file(target)
        except OSError as exc:
            raise RpcError("plan_stale", stale_message, **refusal,
                           boundSha256=expected_sha256, currentSha256=None,
                           detail=str(exc)) from exc
        if digest != expected_sha256:
            raise RpcError("plan_stale", stale_message, **refusal,
                           boundSha256=expected_sha256, currentSha256=digest)
        yield InputSnapshot(target, digest, size, kind)
    finally:
        _discard_snapshot(directory)


@contextmanager
def input_snapshot(session, plan, label: str, *, when: str = "approved"):
    """The plan's input — source or base candidate — as a bound private snapshot.

    A base candidate is resolved through ``candidate_artifact`` first, so its
    receipt and bytes are re-verified as before; the snapshot then closes the
    gap between that check and the first read.
    """
    base = plan.payload.get("base") or None
    if base is None:
        source, kind = session.source, "session_source"
        message = f"the source changed after this plan was {when}"
    else:
        source, _ = candidate_artifact(session, str(base["runId"]))
        kind = "candidate"
        message = f"the base candidate changed after this plan was {when}"
    with private_snapshot(session, source, label,
                          expected_sha256=plan.payload["boundSha256"], kind=kind,
                          stale_message=message, planId=plan.id) as snapshot:
        yield snapshot


#: Supported plan op kinds mapped to their preedit subcommand names.
_BATCH_SUBCOMMAND_FOR_KIND = {
    "fill_cell": "fill-cells",
    "replace_at_cell": "replace",
    "set_run": "set-runs",
    "delete_guides": "delete-guides",
}

#: Default ops per batch subprocess when cooperative cancellation (`checkpoint`)
#: is active. Large enough that typical form-fill plans (<=32 ops) execute in a
#: single child process, while large plans still yield to cancellation checks.
BATCH_CHUNK_SIZE = 32


def _execute_preedit_steps(
    tools,
    ops: list[dict],
    origin: Path,
    work_dir: Path,
    suffix: str,
    *,
    checkpoint=None,
    chunk_size: int | None = None,
) -> tuple[Path, list[dict]]:
    """Run validated preedit steps via ``preedit.py batch`` in `work_dir`."""
    def tick():
        if checkpoint is not None:
            checkpoint()

    for op in ops:
        kind = op.get("kind")
        if kind not in _BATCH_SUBCOMMAND_FOR_KIND:
            raise RpcError("unknown_op_kind", f"no preedit mapping for {kind!r}",
                           kind=kind)

    steps: list[dict] = []
    if not ops:
        tick()
        return origin, steps

    if chunk_size is not None:
        effective_chunk = max(1, int(chunk_size))
    elif checkpoint is not None:
        effective_chunk = BATCH_CHUNK_SIZE
    else:
        effective_chunk = len(ops)

    current = origin
    for chunk_idx, start in enumerate(range(0, len(ops), effective_chunk), start=1):
        tick()
        chunk = ops[start:start + effective_chunk]
        manifest_path = work_dir / f"ops{chunk_idx}.json"
        manifest = {
            "ops": [
                {
                    "opId": op["opId"],
                    "kind": op["kind"],
                    "params": op["params"],
                }
                for op in chunk
            ]
        }
        manifest_path.write_text(
            json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
        target = work_dir / f"batch{chunk_idx}{suffix}"
        argv = ["batch", str(current), "--out", str(target),
                "--ops", str(manifest_path)]
        code, parsed, raw = tools.preedit_run(argv)
        if code != 0:
            # Pass the engine's refusal through VERBATIM, tagged with the
            # failing op's opId/kind/exitCode from the batch response.
            has_op = isinstance(parsed, dict) and parsed.get("opId") is not None
            failing_op_id = parsed["opId"] if has_op else chunk[0]["opId"]
            failing_kind = (parsed.get("kind") if has_op
                            else chunk[0]["kind"])
            failing_code = (parsed.get("exitCode", code)
                            if isinstance(parsed, dict) else code)
            subcmd = ((parsed.get("subcommand") if isinstance(parsed, dict) else None)
                      or _BATCH_SUBCOMMAND_FOR_KIND.get(failing_kind, "batch"))
            raise RpcError(
                "backend_refused",
                (parsed or {}).get("error")
                or f"preedit {subcmd} refused this op (exit {failing_code})",
                opId=failing_op_id, kind=failing_kind, exitCode=failing_code,
                backend="preedit", refusal=parsed,
                raw=None if parsed else raw[:4000])
        batch_steps = parsed.get("steps") if isinstance(parsed, dict) else None
        if not isinstance(batch_steps, list) or len(batch_steps) != len(chunk):
            raise RpcError(
                "backend_refused",
                "preedit batch returned an invalid response payload",
                opId=chunk[0]["opId"], kind=chunk[0]["kind"], exitCode=code,
                backend="preedit", refusal=parsed,
                raw=None if parsed else raw[:4000])
        steps.extend(batch_steps)
        current = target
    tick()
    return current, steps


def apply_plan(tools, session, plan, approval, *, checkpoint=None, run_id=None,
               snapshot: InputSnapshot | None = None) -> dict:
    """Run the plan, publish the candidate, return the CandidateArtifact.

    The first step reads the plan's BASE — a published candidate when the plan
    declared one, the session source otherwise — and every later step chains
    through ``work/``. The source is never an output either way.

    The base is read from ``snapshot``: a private copy already hashed against
    the plan's binding. A caller that validated against a snapshot passes the
    same one, so validation and execution saw identical bytes; without one,
    this takes its own (re-verifying a base candidate's receipt on the way —
    an apply may happen long after the proposal).
    """
    run_id = run_id or uuid.uuid4().hex
    if snapshot is None:
        with input_snapshot(session, plan, run_id) as owned:
            return apply_plan(tools, session, plan, approval, checkpoint=checkpoint,
                              run_id=run_id, snapshot=owned)

    ops = plan.payload["ops"]
    base = plan.payload.get("base") or None
    run_dir = session.candidates_dir / run_id
    work_dir = session.work_dir / run_id
    suffix = session.source.suffix or ".bin"
    origin = snapshot.path

    try:
        work_dir.mkdir(parents=True, exist_ok=False)
        run_dir.mkdir(parents=True, exist_ok=False)
    except OSError as exc:
        raise RpcError("publication_failed", "could not create the run directory",
                       detail=str(exc)) from exc

    steps: list[dict] = []
    try:
        current, steps = _execute_preedit_steps(
            tools, ops, origin, work_dir, suffix, checkpoint=checkpoint)

        artifact = run_dir / f"artifact{suffix}"
        _atomic_move(current, artifact)
        candidate_sha, candidate_bytes = sha256_file(artifact)

        source_profile = session.profile_dir / f"verify-{run_id}.json"
        if base is None:
            # The snapshot IS the bound source: grade against what ran.
            tools.profile(origin, source_profile)
        else:
            # A chained run is graded against the session source, so that
            # reference gets the same treatment, bound to the digest the
            # receipt's ``source`` records.
            with private_snapshot(
                    session, session.source, f"{run_id}-source",
                    expected_sha256=session.meta["sourceSha256"],
                    kind="session_source",
                    stale_message="the session source changed during this apply",
                    planId=plan.id) as reference:
                tools.profile(reference.path, source_profile)
        declaration = plan.payload.get("declares") or None
        checks = verification_report(tools, source_profile, artifact,
                                     declaration)

        receipt = {
            "schema": RECEIPT_SCHEMA,
            "implVersion": IMPL_VERSION,
            "createdUtc": now_utc(),
            "runId": run_id,
            "sessionId": session.id,
            "planId": plan.id,
            "planHash": plan.hash,
            "backend": plan.payload["backend"],
            "source": {
                "name": session.meta["sourceName"],
                "sha256": session.meta["sourceSha256"],
                "bytes": session.meta["sourceBytes"],
            },
            "candidate": {
                "role": "assembled_hwpx",
                "path": artifact.name,
                "sha256": candidate_sha,
                "bytes": candidate_bytes,
            },
            # THE LINEAGE. `null` is the root of the chain — this candidate was
            # built from the session source — and anything else names the exact
            # candidate its ops were chained onto.
            "base": dict(base) if base else None,
            # The bytes the first step actually read: the private snapshot,
            # hashed after it was copied. Equal to the plan's boundSha256 by
            # construction, or nothing was published.
            "input": {"kind": snapshot.kind, "sha256": snapshot.sha256,
                      "bytes": snapshot.bytes},
            # Which candidate this one undoes, when the plan declared one. Never
            # inferred from the ops: a client says what it is reversing and the
            # runtime records the claim beside the bytes that back it.
            "reverses": (dict(plan.payload["reverses"])
                         if plan.payload.get("reverses") else None),
            "approval": approval.public(),
            # Who proposed the bytes, read from the plan the approval binds.
            # ``provenance`` is "mock" for the bundled test agents and absent
            # otherwise, so history can say a test value was approved.
            "proposer": plan.payload.get("proposer"),
            "provenance": plan.payload.get("provenance"),
            "steps": steps,
            "checks": checks,
            # The exemptions this candidate was graded WITH, bound to the plan
            # hash the approval signed. A later ``verify`` reads them from here
            # rather than trusting a caller to re-supply the policy: a candidate
            # that passed under a declaration must be re-checkable under the
            # SAME declaration, and an operator reviewing a pass must be able to
            # see what it was excused from without holding the plan.
            "exemptions": ({"source": "plan.declares",
                            "planId": plan.id,
                            "planHash": plan.hash,
                            "declares": declaration,
                            **checks["exemptions"]}
                           if checks.get("exemptions") else None),
            "evidence": {
                "class": "structural_only",
                "note": ("no renderer ran; this receipt binds bytes and offline "
                         "checker results, and claims no render proof"),
            },
        }
        _publish_receipt(run_dir, receipt)
    except BaseException:
        shutil.rmtree(run_dir, ignore_errors=True)
        shutil.rmtree(work_dir, ignore_errors=True)
        raise

    shutil.rmtree(work_dir, ignore_errors=True)
    return {
        "runId": run_id,
        "sessionId": session.id,
        "planId": plan.id,
        "candidate": receipt["candidate"],
        "base": receipt["base"],
        "reverses": receipt["reverses"],
        "checks": checks,
        # Deliberately NOT repeated here. ``checks.exemptions`` already answers
        # "was this graded with exemptions, and which"; the receipt's own block
        # adds the plan binding and is read through ``receipt/read``. Putting it
        # in this response too would make a fresh apply and a REPLAYED one
        # (rt_apply_once.verified_result, which rebuilds from the receipt)
        # differ by a field, and tests/test_runtime_apply_retry.py exists to
        # catch exactly that divergence.
        "receipt": f"{run_id}/{RECEIPT_NAME}",
        "canonical": True,
    }


def _lineage_depth(rows: list[dict]) -> dict[str, int]:
    """Hops from the source along ``base`` pointers.

    ``createdUtc`` is second-resolution, so two publishes in one second share
    a stamp. The previous tie-break was the random hex run id — directory
    order again, and not oldest-first. Depth keeps a parent ahead of a child
    published in the same second. Cycles and missing parents count as 0.
    """
    by_id = {row["runId"]: row for row in rows}
    memo: dict[str, int] = {}

    def depth(run_id: str, walking: frozenset[str] = frozenset()) -> int:
        cached = memo.get(run_id)
        if cached is not None:
            return cached
        if run_id in walking:
            return 0
        row = by_id.get(run_id)
        if row is None:
            return 0
        base = row.get("base") or None
        parent = base.get("runId") if isinstance(base, dict) else None
        if not parent:
            memo[run_id] = 0
            return 0
        value = 1 + depth(str(parent), walking | {run_id})
        memo[run_id] = value
        return value

    return {row["runId"]: depth(row["runId"]) for row in rows}


def list_candidates(session, *, confine=None) -> list[dict]:
    """Only runs whose receipt landed. A bare artifact is not a candidate.

    Each row carries the lineage fields — ``base``, ``reverses``, the candidate
    digest and the creation stamp — read out of the receipt on disk, so a
    history view is one call rather than one call per candidate. This read does
    NOT re-hash the artifact: that is ``receipt/read``'s job and its refusal
    (``candidate_hash_mismatch``) is the one that matters, so ``verified:
    false`` is stated on every row rather than implied. Ordered by
    ``createdUtc``, then lineage depth (parent before child), with the run id
    breaking remaining ties, because a directory listing is alphabetical by a
    random hex id and that is not history.
    """
    rows = []
    if confine is not None:
        confine(session.candidates_dir)
    if not session.candidates_dir.is_dir():
        return rows
    for run_dir in sorted(session.candidates_dir.iterdir()):
        if not run_dir.is_dir():
            continue
        receipt_path = run_dir / RECEIPT_NAME
        if not receipt_path.is_file():
            continue
        if confine is not None:
            confine(receipt_path)
        row = {"runId": run_dir.name,
               "receipt": f"{run_dir.name}/{RECEIPT_NAME}",
               "verified": False}
        try:
            payload = json.loads(receipt_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            payload = None
        if isinstance(payload, dict):
            candidate = payload.get("candidate") or {}
            row.update({
                "sha256": candidate.get("sha256"),
                "bytes": candidate.get("bytes"),
                "createdUtc": payload.get("createdUtc"),
                "planId": payload.get("planId"),
                "base": payload.get("base"),
                "reverses": payload.get("reverses"),
                "acceptance": (payload.get("checks") or {}).get("acceptance"),
                "proposer": payload.get("proposer"),
                "provenance": payload.get("provenance"),
                "opKinds": [step.get("kind") for step in payload.get("steps") or []],
            })
        rows.append(row)
    depth = _lineage_depth(rows)
    rows.sort(key=lambda row: (
        str(row.get("createdUtc") or ""),
        depth.get(row["runId"], 0),
        row["runId"],
    ))
    return rows


def read_receipt(session, run_id: str, *, confine=None) -> dict:
    """Load a receipt and REFUSE unless it still binds the bytes on disk."""
    if not isinstance(run_id, str) or not run_id or "/" in run_id or "\\" in run_id:
        raise RpcError("invalid_params", "runId must be a bare identifier",
                       runId=run_id)
    run_dir = session.candidates_dir / run_id
    receipt_path = run_dir / RECEIPT_NAME
    if confine is not None:
        confine(receipt_path)
    if not receipt_path.is_file():
        raise RpcError("artifact_missing", "no canonical candidate for that runId",
                       runId=run_id)
    try:
        raw = receipt_path.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        raise RpcError("artifact_missing", "receipt is unreadable",
                       runId=run_id, detail=str(exc)) from exc
    from rt_jsonl import StrictJsonError, loads_strict
    try:
        payload = loads_strict(raw)
    except StrictJsonError as exc:
        raise RpcError("receipt_body_mismatch",
                       f"receipt does not parse strictly: {exc.detail}",
                       runId=run_id, strictCode=exc.code) from exc
    if not isinstance(payload, dict):
        raise RpcError("receipt_body_mismatch", "receipt is not an object",
                       runId=run_id)
    declared = payload.get("bodySha256")
    recomputed = hashlib.sha256(
        canonical_bytes(payload, omit=("bodySha256",))).hexdigest()
    if declared != recomputed:
        raise RpcError("receipt_body_mismatch",
                       "the receipt body does not match its own hash",
                       runId=run_id, declared=declared, recomputed=recomputed)
    candidate = payload.get("candidate") or {}
    artifact = run_dir / str(candidate.get("path") or "")
    if confine is not None:
        confine(artifact)
    if not artifact.is_file():
        raise RpcError("artifact_missing", "the bound candidate is gone",
                       runId=run_id, path=candidate.get("path"))
    actual_sha, actual_bytes = sha256_file(artifact)
    if actual_sha != candidate.get("sha256") or actual_bytes != candidate.get("bytes"):
        raise RpcError("candidate_hash_mismatch",
                       "the candidate bytes changed after the receipt was written",
                       runId=run_id, declared=candidate.get("sha256"),
                       actual=actual_sha)
    return payload
