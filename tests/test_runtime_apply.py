# -*- coding: utf-8 -*-
"""Apply class: execution, atomic publication, receipt binding, cancellation.

The end-to-end tests drive a real corpus form
(``tests/corpus/forms/converted/gianmun-byeolji-1ho.hwpx``) through real
``preedit`` and ``check_residue`` children. The rollback and unavailable-checker
tests call the library in-process, because the seam they need is a failure
injected between two renames — a monkeypatch is honest there and a test-only
hook inside the shipped module would not be.
"""
from __future__ import annotations

import hashlib
import shutil

import pytest

from _runtime_client import CORPUS_FORM, RuntimeClient, runtime_scripts_on_path

runtime_scripts_on_path()

import rt_apply  # noqa: E402
import rt_codes  # noqa: E402
import rt_engine  # noqa: E402

OPS_ONE = [{"kind": "fill_cell", "table": 0, "row": 5, "col": 1, "text": "한빛"}]
OPS_THREE = [
    {"kind": "fill_cell", "table": 0, "row": 5, "col": 1, "text": "하나"},
    {"kind": "fill_cell", "table": 0, "row": 5, "col": 2, "text": "둘"},
    {"kind": "fill_cell", "table": 0, "row": 5, "col": 4, "text": "셋"},
]


def _source(tmp_path, name="form.hwpx"):
    target = tmp_path / name
    shutil.copyfile(CORPUS_FORM, target)
    return target


def _sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def drive(client, source, ops, *, approve=True):
    """openPath -> propose -> validate -> request -> resolve -> apply."""
    client.initialize()
    session = client.ok("workspace/openPath", {"path": str(source)})["sessionId"]
    plan = client.ok("plan/propose", {"sessionId": session, "backend": "preedit",
                                      "ops": ops})["plan"]
    validation = client.ok("plan/validate", {"planId": plan["planId"]})["validation"]
    assert validation["ok"] is True, validation["hard"]
    approval = client.ok("approval/request", {"planId": plan["planId"]})["approval"]
    if approve:
        client.ok("approval/resolve", {
            "approvalId": approval["approvalId"], "planId": plan["planId"],
            "planHash": plan["planHash"], "decision": "approved",
            "approver": "test-operator"})
    return session, plan, approval


# --- end to end -------------------------------------------------------------

def test_apply_publishes_a_bound_candidate(tmp_path):
    source = _source(tmp_path)
    with RuntimeClient(tmp_path / "root") as client:
        session, plan, approval = drive(client, source, OPS_ONE)
        result = client.ok("plan/apply", {"planId": plan["planId"],
                                          "approvalId": approval["approvalId"]})
        candidate = result["candidate"]
        assert candidate["canonical"] is True
        assert candidate["candidate"]["role"] == "assembled_hwpx"
        assert len(candidate["candidate"]["sha256"]) == 64

        listed = client.ok("candidate/list", {"sessionId": session})["candidates"]
        assert [row["runId"] for row in listed] == [candidate["runId"]]

        receipt = client.ok("receipt/read", {"sessionId": session,
                                             "runId": candidate["runId"]})["receipt"]
        assert receipt["schema"] == "rigorloom/runtime-candidate/v0"
        assert receipt["planHash"] == plan["planHash"]
        assert receipt["source"]["sha256"] == _sha256(source)
        assert receipt["approval"]["state"] == "approved"
        assert receipt["approval"]["approver"] == "test-operator"
        assert [step["opId"] for step in receipt["steps"]] == ["op-1"]
        assert receipt["steps"][0]["exitCode"] == 0
        assert receipt["implVersion"] == rt_codes.IMPL_VERSION
        assert receipt["evidence"]["class"] == "structural_only"

    artifact = (tmp_path / "root" / "sessions" / session / "candidates"
                / candidate["runId"] / candidate["candidate"]["path"])
    assert _sha256(artifact) == candidate["candidate"]["sha256"]


def test_the_candidate_actually_carries_the_edit(tmp_path):
    source = _source(tmp_path)
    with RuntimeClient(tmp_path / "root") as client:
        session, plan, approval = drive(client, source, OPS_ONE)
        result = client.ok("plan/apply", {"planId": plan["planId"],
                                          "approvalId": approval["approvalId"]})
        run_id = result["candidate"]["runId"]
        artifact = (tmp_path / "root" / "sessions" / session / "candidates"
                    / run_id / result["candidate"]["candidate"]["path"])
        second = client.ok("workspace/openPath", {"path": str(artifact)})["sessionId"]
        region = client.ok("document/readRegion", {
            "sessionId": second,
            "regions": [{"table": 0, "row": 5, "col": 1}]})["regions"][0]
        assert region["text"] == "한빛"


def test_a_multi_op_plan_chains_through_preedit(tmp_path):
    source = _source(tmp_path)
    with RuntimeClient(tmp_path / "root") as client:
        session, plan, approval = drive(client, source, OPS_THREE)
        result = client.ok("plan/apply", {"planId": plan["planId"],
                                          "approvalId": approval["approvalId"]})
        receipt = client.ok("receipt/read", {
            "sessionId": session,
            "runId": result["candidate"]["runId"]})["receipt"]
        assert [step["opId"] for step in receipt["steps"]] == ["op-1", "op-2", "op-3"]
        assert all(step["exitCode"] == 0 for step in receipt["steps"])


def test_a_backend_refusal_is_passed_through_verbatim(tmp_path):
    """The second fill hits a now-non-empty cell; preedit refuses at apply.

    Validation cannot see it — both ops are clean against the ORIGINAL profile —
    which is exactly the class ``preflight.deferred`` exists to admit.
    """
    source = _source(tmp_path)
    ops = [{"kind": "fill_cell", "table": 0, "row": 5, "col": 1, "text": "처음"},
           {"kind": "fill_cell", "table": 0, "row": 5, "col": 1, "text": "두번째",
            "opId": "collide"}]
    with RuntimeClient(tmp_path / "root") as client:
        session, plan, approval = drive(client, source, ops)
        error = client.err("plan/apply", {"planId": plan["planId"],
                                          "approvalId": approval["approvalId"]})
        assert error["code"] == "backend_refused"
        assert error["data"]["opId"] == "collide"
        assert error["data"]["backend"] == "preedit"
        assert "--overwrite" in error["data"]["refusal"]["error"]
        # nothing was published
        assert client.ok("candidate/list", {"sessionId": session})["candidates"] == []


def test_a_refused_apply_leaves_no_work_directory(tmp_path):
    source = _source(tmp_path)
    ops = [{"kind": "fill_cell", "table": 0, "row": 5, "col": 1, "text": "처음"},
           {"kind": "fill_cell", "table": 0, "row": 5, "col": 1, "text": "두번째"}]
    with RuntimeClient(tmp_path / "root") as client:
        session, plan, approval = drive(client, source, ops)
        client.err("plan/apply", {"planId": plan["planId"],
                                  "approvalId": approval["approvalId"]})
    work = tmp_path / "root" / "sessions" / session / "work"
    assert list(work.iterdir()) == []
    candidates = tmp_path / "root" / "sessions" / session / "candidates"
    assert list(candidates.iterdir()) == []


# --- the two-caller identity (orchestrator scope add) -----------------------

def test_an_agent_authored_plan_and_a_host_authored_plan_produce_identical_bytes(
        tmp_path):
    """One OperationPlan path: no code forks on who proposed it.

    Path A: the host opens the document, an AGENT connection proposes and
    validates the plan and requests approval, the host resolves and applies.
    Path B: the host does all of it against a byte-identical source.
    The candidate bytes must be the same.
    """
    source_a = _source(tmp_path, "a.hwpx")
    source_b = _source(tmp_path, "b.hwpx")
    assert _sha256(source_a) == _sha256(source_b)
    root = tmp_path / "shared"

    with RuntimeClient(root, entry="host") as host:
        host.initialize()
        session = host.ok("workspace/openPath", {"path": str(source_a)})["sessionId"]

        with RuntimeClient(root, entry="agent") as agent:
            agent.initialize()
            # the agent can see the host-opened session and address it
            assert session in [row["sessionId"]
                               for row in agent.ok("session/list", {})["sessions"]]
            plan_a = agent.ok("plan/propose", {
                "sessionId": session, "backend": "preedit",
                "ops": OPS_THREE, "proposer": "agent-of-record"})["plan"]
            assert agent.ok("plan/validate",
                            {"planId": plan_a["planId"]})["validation"]["ok"] is True
            approval_a = agent.ok("approval/request", {
                "planId": plan_a["planId"], "requestedBy": "agent-of-record"})["approval"]
            # and it cannot resolve or apply its own plan
            assert agent.err("approval/resolve", {
                "approvalId": approval_a["approvalId"],
                "planId": plan_a["planId"], "planHash": plan_a["planHash"],
                "decision": "approved"})["code"] == "unknown_method"

        host.ok("approval/resolve", {
            "approvalId": approval_a["approvalId"], "planId": plan_a["planId"],
            "planHash": plan_a["planHash"], "decision": "approved",
            "approver": "operator"})
        run_a = host.ok("plan/apply", {"planId": plan_a["planId"],
                                       "approvalId": approval_a["approvalId"]})
        sha_a = run_a["candidate"]["candidate"]["sha256"]

    with RuntimeClient(tmp_path / "solo", entry="host") as host:
        _, plan_b, approval_b = drive(host, source_b, OPS_THREE)
        run_b = host.ok("plan/apply", {"planId": plan_b["planId"],
                                       "approvalId": approval_b["approvalId"]})
        sha_b = run_b["candidate"]["candidate"]["sha256"]

    # the two plans really did differ in proposer, so the test is not vacuous
    assert plan_a["proposer"] == "agent-of-record"
    assert plan_b["proposer"] == "host-client"
    assert plan_a["planHash"] != plan_b["planHash"]
    assert sha_a == sha_b, "the candidate bytes depend on who authored the plan"


# --- atomic publication -----------------------------------------------------

def test_a_failure_between_the_two_renames_leaves_no_canonical_candidate(
        tmp_path, monkeypatch):
    """Kill mid-publish: the artifact landed, the receipt did not, so nothing did."""
    import rt_plan
    import rt_session

    source = _source(tmp_path)
    store = rt_session.SessionStore(tmp_path / "root")
    session = store.open_path(str(source))
    tools = rt_engine.EngineTools()
    plan = rt_plan.build_plan(session_id=session.id, backend="preedit",
                              ops=list(OPS_ONE), proposer="test",
                              bound_sha256=session.current_source_sha256())
    approval = rt_plan.request_approval(plan, "test")
    rt_plan.resolve_approval(approval, plan_id=plan.id, plan_hash=plan.hash,
                             decision="approved", approver="test")

    boom = RuntimeError("power cut between the artifact and the receipt")

    def explode(run_dir, receipt):
        raise boom

    monkeypatch.setattr(rt_apply, "_publish_receipt", explode)
    with pytest.raises(RuntimeError):
        rt_apply.apply_plan(tools, session, plan, approval)

    assert list(session.candidates_dir.iterdir()) == []
    assert list(session.work_dir.iterdir()) == []
    assert rt_apply.list_candidates(session) == []

    monkeypatch.undo()
    result = rt_apply.apply_plan(tools, session, plan, approval)
    assert result["canonical"] is True
    assert [row["runId"] for row in rt_apply.list_candidates(session)] == \
        [result["runId"]]


def test_a_run_directory_without_a_receipt_is_not_a_candidate(tmp_path):
    import rt_session

    store = rt_session.SessionStore(tmp_path / "root")
    session = store.open_path(str(_source(tmp_path)))
    orphan = session.candidates_dir / ("0" * 32)
    orphan.mkdir(parents=True)
    (orphan / "artifact.hwpx").write_bytes(b"not a candidate")
    assert rt_apply.list_candidates(session) == []


def test_list_candidates_oldest_first_when_created_utc_ties(tmp_path):
    """Same-second receipts must not fall back to random hex run-id order.

    CI saw the child's id sort before the parent's (``89344e1…`` < ``c7e9a2e…``)
    when both ``createdUtc`` stamps were the same second. Hex order is not
    history; lineage depth is.
    """
    import json
    import rt_session

    store = rt_session.SessionStore(tmp_path / "root")
    session = store.open_path(str(_source(tmp_path)))
    parent_id = "c7e9a2e683794c17927f0e850326ae8c"
    child_id = "89344e1db1914e62b92b9600ba77379e"
    assert child_id < parent_id
    stamp = "2026-09-07T09:41:00Z"

    def write_receipt(run_id, base):
        run_dir = session.candidates_dir / run_id
        run_dir.mkdir(parents=True)
        payload = {
            "createdUtc": stamp,
            "planId": "plan-" + run_id[:8],
            "candidate": {"sha256": "a" * 64, "bytes": 1, "path": "artifact.hwpx"},
            "base": base,
            "reverses": None,
            "checks": {"acceptance": True},
            "steps": [{"kind": "fill_cell"}],
        }
        (run_dir / rt_apply.RECEIPT_NAME).write_text(
            json.dumps(payload), encoding="utf-8")

    write_receipt(parent_id, None)
    write_receipt(child_id, {"runId": parent_id, "sha256": "a" * 64})
    rows = rt_apply.list_candidates(session)
    assert [row["runId"] for row in rows] == [parent_id, child_id]


# --- receipt binding --------------------------------------------------------

def test_mutating_one_candidate_byte_refuses_the_receipt(tmp_path):
    source = _source(tmp_path)
    with RuntimeClient(tmp_path / "root") as client:
        session, plan, approval = drive(client, source, OPS_ONE)
        run_id = client.ok("plan/apply", {
            "planId": plan["planId"],
            "approvalId": approval["approvalId"]})["candidate"]["runId"]
        artifact = (tmp_path / "root" / "sessions" / session / "candidates"
                    / run_id / "artifact.hwpx")
        saved = artifact.read_bytes()

        client.ok("receipt/read", {"sessionId": session, "runId": run_id})

        mutated = bytearray(saved)
        mutated[len(mutated) // 2] ^= 0x01
        artifact.write_bytes(bytes(mutated))
        error = client.err("receipt/read", {"sessionId": session, "runId": run_id})
        assert error["code"] == "candidate_hash_mismatch"

        artifact.write_bytes(saved)  # restore from the saved copy, never git
        assert client.ok("receipt/read", {"sessionId": session,
                                          "runId": run_id})["receipt"]["runId"] == run_id


def test_mutating_the_receipt_body_refuses_it(tmp_path):
    source = _source(tmp_path)
    with RuntimeClient(tmp_path / "root") as client:
        session, plan, approval = drive(client, source, OPS_ONE)
        run_id = client.ok("plan/apply", {
            "planId": plan["planId"],
            "approvalId": approval["approvalId"]})["candidate"]["runId"]
        receipt_path = (tmp_path / "root" / "sessions" / session / "candidates"
                        / run_id / "receipt.json")
        saved = receipt_path.read_text(encoding="utf-8")

        receipt_path.write_text(saved.replace('"approver": "test-operator"',
                                              '"approver": "somebody else"'),
                                encoding="utf-8")
        error = client.err("receipt/read", {"sessionId": session, "runId": run_id})
        assert error["code"] == "receipt_body_mismatch"

        receipt_path.write_text(saved, encoding="utf-8")
        assert client.ok("receipt/read", {"sessionId": session, "runId": run_id})


def test_a_receipt_with_a_duplicate_member_is_refused(tmp_path):
    source = _source(tmp_path)
    with RuntimeClient(tmp_path / "root") as client:
        session, plan, approval = drive(client, source, OPS_ONE)
        run_id = client.ok("plan/apply", {
            "planId": plan["planId"],
            "approvalId": approval["approvalId"]})["candidate"]["runId"]
        receipt_path = (tmp_path / "root" / "sessions" / session / "candidates"
                        / run_id / "receipt.json")
        saved = receipt_path.read_text(encoding="utf-8")
        receipt_path.write_text(
            saved.replace('{\n', '{\n  "runId": "forged",\n', 1), encoding="utf-8")
        error = client.err("receipt/read", {"sessionId": session, "runId": run_id})
        assert error["code"] == "receipt_body_mismatch"
        assert error["data"]["strictCode"] == "duplicate_key"
        receipt_path.write_text(saved, encoding="utf-8")


def test_reading_an_unknown_run_is_refused(tmp_path):
    source = _source(tmp_path)
    with RuntimeClient(tmp_path / "root") as client:
        client.initialize()
        session = client.ok("workspace/openPath",
                            {"path": str(source)})["sessionId"]
        assert client.err("receipt/read", {"sessionId": session,
                                           "runId": "nope"})["code"] == \
            "artifact_missing"
        assert client.err("receipt/read", {"sessionId": session,
                                           "runId": "../escape"})["code"] == \
            "invalid_params"


# --- verification -----------------------------------------------------------

def test_a_missing_checker_is_unavailable_and_never_a_pass(tmp_path):
    """A gate may not claim more than it checked (privacy_scan.py:16-25)."""
    empty_root = tmp_path / "no-pipeline"
    (empty_root / "engine" / "scripts").mkdir(parents=True)
    tools = rt_engine.EngineTools(empty_root)
    assert tools.availability()["check_residue"]["state"] == "unavailable"

    report = rt_apply.verification_report(tools, tmp_path / "profile.json",
                                          tmp_path / "artifact.hwpx")
    row = report["checks"][0]
    assert row["state"] == "unavailable"
    assert row["ok"] is None and row["verdict"] is None
    assert report["ranAll"] is False
    assert report["acceptance"] is False
    assert report["reason"] == "a required check did not run"


def test_the_verification_report_records_a_real_checker_run(tmp_path):
    source = _source(tmp_path)
    with RuntimeClient(tmp_path / "root") as client:
        session, plan, approval = drive(client, source, OPS_ONE)
        result = client.ok("plan/apply", {"planId": plan["planId"],
                                          "approvalId": approval["approvalId"]})
        checks = result["candidate"]["checks"]
        row = next(r for r in checks["checks"] if r["checker"] == "check_residue")
        assert row["state"] == "ran"
        assert row["verdict"] in ("pass", "fail")
        assert checks["ranAll"] is True
        # a blank form filled in one cell still carries the form's own anchors,
        # so the residue gate legitimately reports findings here
        assert checks["acceptance"] is (row["ok"] is True)


# --- cancellation -----------------------------------------------------------

def test_cancel_stops_a_plan_between_steps_and_publishes_nothing(tmp_path):
    source = _source(tmp_path)
    with RuntimeClient(tmp_path / "root") as client:
        session, plan, approval = drive(client, source, OPS_THREE)
        client.send_frame({"kind": "request", "id": "apply-1", "method": "plan/apply",
                           "params": {"planId": plan["planId"],
                                      "approvalId": approval["approvalId"]}})
        client.send_frame({"kind": "cancel", "id": "apply-1"})
        frame = client.recv()
        assert frame["kind"] == "error"
        assert frame["error"]["code"] == "cancelled"
        assert client.ok("candidate/list", {"sessionId": session})["candidates"] == []
        # the connection is still usable afterwards
        assert client.ok("plan/get", {"planId": plan["planId"]})["plan"]["state"] \
            != "applied"


def test_a_cancel_frame_with_extra_members_is_refused(tmp_path):
    with RuntimeClient(tmp_path / "root") as client:
        client.initialize()
        client.send_frame({"kind": "cancel", "id": "x", "reason": "because"})
        assert client.recv()["error"]["code"] == "unknown_field"


def _scrub_generated_receipt_fields(value, id_map: dict[str, str]):
    """Normalize generated IDs, timestamps, and temp paths for receipt comparison."""
    from pathlib import Path

    time_keys = {"createdUtc", "requestedUtc", "resolvedUtc", "appliedUtc",
                 "startedUtc", "finishedUtc", "appliedAt", "resolvedAt",
                 "createdAt", "requestedAt", "at", "timestamp", "durationMs",
                 "elapsedMs"}
    id_keys = {"runId", "sessionId", "planId", "approvalId", "opId",
               "rootRunId", "planHash", "bodySha256"}
    path_keys = {"path", "input", "output"}
    if isinstance(value, dict):
        out = {}
        for k, v in sorted(value.items()):
            if k in time_keys:
                out[k] = "<TIME>"
            elif k in id_keys and isinstance(v, str):
                out[k] = id_map.setdefault(v, f"<{k}>")
            elif k in path_keys and isinstance(v, str):
                out[k] = f"<{k}:{Path(v).name}>"
            elif k == "parentRunId" and isinstance(v, str):
                out[k] = id_map.setdefault(v, "<parentRunId>")
            else:
                out[k] = _scrub_generated_receipt_fields(v, id_map)
        return out
    if isinstance(value, list):
        return [_scrub_generated_receipt_fields(item, id_map) for item in value]
    if isinstance(value, str) and value in id_map:
        return id_map[value]
    return value


def test_execute_preedit_steps_matches_apply_plan_bytes_and_receipt(tmp_path):
    from pathlib import Path

    runtime_scripts_on_path()
    import rt_core
    import rt_engine

    (tmp_path / "src_a").mkdir(parents=True)
    (tmp_path / "src_b").mkdir(parents=True)
    source_a = _source(tmp_path / "src_a", "form.hwpx")
    source_b = _source(tmp_path / "src_b", "form.hwpx")

    with RuntimeClient(tmp_path / "root_a") as client_a:
        s_a, plan_a, app_a = drive(client_a, source_a, OPS_THREE)
        res_a = client_a.ok("plan/apply", {
            "planId": plan_a["planId"],
            "approvalId": app_a["approvalId"],
        })
        run_a = res_a["candidate"]["runId"]
        receipt_a = client_a.ok("receipt/read", {"sessionId": s_a, "runId": run_a})["receipt"]
        art_a = (tmp_path / "root_a" / "sessions" / s_a / "candidates"
                 / run_a / "artifact.hwpx")

    with RuntimeClient(tmp_path / "root_b") as client_b:
        s_b, plan_b, app_b = drive(client_b, source_b, OPS_THREE)
        res_b = client_b.ok("plan/apply", {
            "planId": plan_b["planId"],
            "approvalId": app_b["approvalId"],
        })
        run_b = res_b["candidate"]["runId"]
        receipt_b = client_b.ok("receipt/read", {"sessionId": s_b, "runId": run_b})["receipt"]
        art_b = (tmp_path / "root_b" / "sessions" / s_b / "candidates"
                 / run_b / "artifact.hwpx")

    # Byte-identical candidate artifact and candidate metadata across apply_plan runs
    assert art_a.read_bytes() == art_b.read_bytes()
    assert receipt_a["candidate"] == receipt_b["candidate"]

    # Identical receipt payload once generated IDs, paths, and timestamps are normalized
    norm_a = _scrub_generated_receipt_fields(receipt_a, {})
    norm_b = _scrub_generated_receipt_fields(receipt_b, {})
    assert norm_a == norm_b

    # Direct _execute_preedit_steps produces identical bytes, steps, and checkpoint tick count
    engine_root = Path(__file__).resolve().parents[1]
    tools = rt_engine.EngineTools(engine_root)
    work_dir = tmp_path / "direct_work"
    work_dir.mkdir(parents=True)
    ticks = 0

    def record_tick():
        nonlocal ticks
        ticks += 1

    final_path, direct_steps = rt_apply._execute_preedit_steps(
        tools, plan_a["ops"], source_a, work_dir, ".hwpx", checkpoint=record_tick,
    )
    assert final_path.read_bytes() == art_a.read_bytes()
    assert _scrub_generated_receipt_fields(direct_steps, {}) == _scrub_generated_receipt_fields(receipt_a["steps"], {})
    assert ticks == 2  # 1 chunk for 3 ops: 1 tick before + 1 tick after
    _ = rt_core  # ensure rt_core remains compatible with extracted helper


def test_execute_preedit_steps_refusal_and_cancellation_parity(tmp_path):
    from pathlib import Path

    runtime_scripts_on_path()
    import rt_codes
    import rt_core
    import rt_engine

    engine_root = Path(__file__).resolve().parents[1]
    source = _source(tmp_path, "refusal_form.hwpx")
    bad_ops = [{"kind": "replace_at_cell", "table": 0, "row": 5, "col": 1,
                "expect": "NONEXISTENT_EXPECT_VALUE", "text": "한빛"}]

    # 1. Refusal parity (backend_refused verbatim between apply_plan and _execute_preedit_steps)
    core = rt_core.RuntimeCore(tmp_path / "refusal_root", engine_root=engine_root)
    opened = core.open_path(str(source))
    s_id = (opened.get("session") or opened)["sessionId"]
    plan = core.plan_propose(s_id, "preedit", bad_ops, proposer="test-builder")["plan"]
    core.plan_validate(plan["planId"])
    app = core.approval_request(plan["planId"], requested_by="test-builder")["approval"]
    core.approval_resolve(app["approvalId"], plan["planId"], plan["planHash"],
                          "approved", "test-operator")

    with pytest.raises(rt_codes.RpcError) as apply_exc:
        core.plan_apply(plan["planId"], app["approvalId"])
    assert apply_exc.value.code == "backend_refused"
    assert core.candidate_list(s_id)["candidates"] == []

    direct_work = tmp_path / "direct_refusal_work"
    direct_work.mkdir(parents=True)
    session_source = core.store.get(s_id).source
    with pytest.raises(rt_codes.RpcError) as direct_exc:
        rt_apply._execute_preedit_steps(
            core.tools, plan["ops"], session_source, direct_work, ".hwpx",
        )
    assert direct_exc.value.code == apply_exc.value.code
    assert direct_exc.value.message == apply_exc.value.message
    assert direct_exc.value.data == apply_exc.value.data

    # 2. Cancellation parity (mid-chain checkpoint stops both apply_plan and _execute_preedit_steps)
    core_c = rt_core.RuntimeCore(tmp_path / "cancel_root", engine_root=engine_root)
    opened_c = core_c.open_path(str(source))
    s_c = (opened_c.get("session") or opened_c)["sessionId"]
    plan_c = core_c.plan_propose(s_c, "preedit", OPS_THREE, proposer="test-builder")["plan"]
    core_c.plan_validate(plan_c["planId"])
    app_c = core_c.approval_request(plan_c["planId"], requested_by="test-builder")["approval"]
    core_c.approval_resolve(app_c["approvalId"], plan_c["planId"], plan_c["planHash"],
                            "approved", "test-operator")

    def cancel_after_first_step():
        state = {"n": 0}

        def _tick():
            state["n"] += 1
            if state["n"] == 2:
                raise rt_codes.RpcError("cancelled", "cancelled mid-plan")

        return _tick

    with pytest.raises(rt_codes.RpcError) as cancel_apply_exc:
        core_c.plan_apply(plan_c["planId"], app_c["approvalId"],
                          checkpoint=cancel_after_first_step())
    assert cancel_apply_exc.value.code == "cancelled"
    assert core_c.candidate_list(s_c)["candidates"] == []

    cancel_work = tmp_path / "direct_cancel_work"
    cancel_work.mkdir(parents=True)
    with pytest.raises(rt_codes.RpcError) as cancel_direct_exc:
        rt_apply._execute_preedit_steps(
            rt_engine.EngineTools(engine_root), plan_c["ops"], source,
            cancel_work, ".hwpx", checkpoint=cancel_after_first_step(),
        )
    assert cancel_direct_exc.value.code == cancel_apply_exc.value.code
    assert cancel_direct_exc.value.message == cancel_apply_exc.value.message
    assert (cancel_work / "batch1.hwpx").is_file()
    assert not (cancel_work / "batch2.hwpx").exists()

    # 3. Multi-chunk cooperative cancellation stops before launching chunk 2
    chunk_work = tmp_path / "direct_chunk_cancel_work"
    chunk_work.mkdir(parents=True)
    chunk_tools = rt_engine.EngineTools(engine_root)
    chunk_calls = []
    real_run = chunk_tools.preedit_run

    def _counting_run(argv_tail):
        chunk_calls.append(argv_tail)
        return real_run(argv_tail)

    chunk_tools.preedit_run = _counting_run
    with pytest.raises(rt_codes.RpcError) as chunk_cancel_exc:
        rt_apply._execute_preedit_steps(
            chunk_tools, plan_c["ops"], source, chunk_work, ".hwpx",
            checkpoint=cancel_after_first_step(), chunk_size=2,
        )
    assert chunk_cancel_exc.value.code == "cancelled"
    assert len(chunk_calls) == 1
    assert (chunk_work / "batch1.hwpx").is_file()
    assert not (chunk_work / "batch2.hwpx").exists()


@pytest.mark.parametrize(
    ("form_name", "at_para", "run_idx", "needle", "replacement", "inline_tag", "expected_count", "expected_fragment"),
    [
        (
            "admrul-gajokdolbom-hyuga-sinchengseo.hwpx",
            13,
            1,
            "휴가",
            "휴업",
            "<hp:fwSpace/>",
            2,
            "(□<hp:fwSpace/>휴직, □<hp:fwSpace/>휴업)",
        ),
        (
            "moel-pyojun-geunrogyeyakseo-2025.hwpx",
            21,
            1,
            "기재",
            "작성",
            "<hp:lineBreak/>",
            1,
            "예외 사항 및 사유를 작성<hp:lineBreak/>",
        ),
    ],
    ids=["fwspace-admrul-p13-r1", "linebreak-moel2025-p21-r1"],
)
def test_apply_set_run_preserves_inline_elements_in_saved_xml(
    tmp_path,
    form_name,
    at_para,
    run_idx,
    needle,
    replacement,
    inline_tag,
    expected_count,
    expected_fragment,
):
    import zipfile
    from pathlib import Path

    engine_scripts = Path(__file__).resolve().parents[1] / "engine" / "scripts"
    import sys
    if str(engine_scripts) not in sys.path:
        sys.path.insert(0, str(engine_scripts))
    import preedit

    source = tmp_path / form_name
    shutil.copyfile(CORPUS_FORM.parent / form_name, source)

    with zipfile.ZipFile(source) as zf:
        base_xml = zf.read("Contents/section0.xml").decode("utf-8")
    _, _, base_p_xml = list(preedit._iter_document_paragraphs(base_xml))[at_para]
    assert base_p_xml.count(inline_tag) == expected_count

    with RuntimeClient(tmp_path / "root") as client:
        client.initialize()
        session = client.ok("workspace/openPath", {"path": str(source)})["sessionId"]
        region = client.ok("document/readRegion", {
            "sessionId": session,
            "regions": [{"atPara": at_para}],
        })["regions"][0]
        before_text = next(r["text"] for r in region["runs"] if r["index"] == run_idx)
        assert needle in before_text
        after_text = before_text.replace(needle, replacement, 1)

        ops = [{"kind": "set_run", "atPara": at_para, "run": run_idx, "text": after_text}]
        plan = client.ok("plan/propose", {
            "sessionId": session,
            "backend": "preedit",
            "ops": ops,
        })["plan"]
        validation = client.ok("plan/validate", {"planId": plan["planId"]})["validation"]
        assert validation["ok"] is True, validation["hard"]
        approval = client.ok("approval/request", {"planId": plan["planId"]})["approval"]
        client.ok("approval/resolve", {
            "approvalId": approval["approvalId"],
            "planId": plan["planId"],
            "planHash": plan["planHash"],
            "decision": "approved",
            "approver": "test-operator",
        })
        result = client.ok("plan/apply", {
            "planId": plan["planId"],
            "approvalId": approval["approvalId"],
        })
        run_id = result["candidate"]["runId"]
        artifact = (
            tmp_path / "root" / "sessions" / session / "candidates"
            / run_id / result["candidate"]["candidate"]["path"]
        )

    with zipfile.ZipFile(artifact) as zf:
        saved_xml = zf.read("Contents/section0.xml").decode("utf-8")
    _, _, saved_p_xml = list(preedit._iter_document_paragraphs(saved_xml))[at_para]
    assert replacement in saved_p_xml
    assert needle not in saved_p_xml
    assert saved_p_xml.count(inline_tag) == expected_count
    assert expected_fragment in saved_p_xml


def test_apply_replace_at_cell_preserves_fwspace_in_jumin_cell_7_1_run_2(tmp_path):
    from pathlib import Path
    import sys
    import zipfile

    engine_scripts = Path(__file__).resolve().parents[1] / "engine" / "scripts"
    if str(engine_scripts) not in sys.path:
        sys.path.insert(0, str(engine_scripts))
    import hwpx_tables

    source = tmp_path / "jumin-deungchobon-sinchengseo.hwpx"
    shutil.copyfile(CORPUS_FORM.parent / "jumin-deungchobon-sinchengseo.hwpx", source)

    with RuntimeClient(tmp_path / "root") as client:
        client.initialize()
        session = client.ok("workspace/openPath", {"path": str(source)})["sessionId"]
        region = client.ok("document/readRegion", {
            "sessionId": session,
            "regions": [{"table": 0, "row": 7, "col": 1}],
        })["regions"][0]
        before_text = next(r["text"] for r in region["runs"] if r["index"] == 2)
        after_text = before_text.replace("3쪽 유의사항 3번", "3쪽 유의사항 4번", 1)
        assert after_text != before_text

        ops = [{
            "kind": "replace_at_cell",
            "table": 0,
            "row": 7,
            "col": 1,
            "run": 2,
            "mode": "replace",
            "text": after_text,
        }]
        plan = client.ok("plan/propose", {
            "sessionId": session,
            "backend": "preedit",
            "ops": ops,
        })["plan"]
        validation = client.ok("plan/validate", {"planId": plan["planId"]})["validation"]
        assert validation["ok"] is True, validation["hard"]
        approval = client.ok("approval/request", {"planId": plan["planId"]})["approval"]
        client.ok("approval/resolve", {
            "approvalId": approval["approvalId"],
            "planId": plan["planId"],
            "planHash": plan["planHash"],
            "decision": "approved",
            "approver": "test-operator",
        })
        result = client.ok("plan/apply", {
            "planId": plan["planId"],
            "approvalId": approval["approvalId"],
        })
        run_id = result["candidate"]["runId"]
        artifact = (
            tmp_path / "root" / "sessions" / session / "candidates"
            / run_id / result["candidate"]["candidate"]["path"]
        )

    with zipfile.ZipFile(artifact) as zf:
        saved_xml = zf.read("Contents/section0.xml").decode("utf-8")
    cell = hwpx_tables.find_cell(hwpx_tables.scan_tables(saved_xml)[0], 7, 1)
    cell_body = saved_xml[cell["body_start"]:cell["body_end"]]
    assert "※<hp:fwSpace/>수수료 면제 대상에 대해서는 3쪽 유의사항 4번을 참고하시기 바랍니다." in cell_body


def test_apply_set_run_preserves_tab_attributes_in_kstartup_p751_run_0(tmp_path):
    from pathlib import Path
    import sys
    import zipfile

    engine_scripts = Path(__file__).resolve().parents[1] / "engine" / "scripts"
    if str(engine_scripts) not in sys.path:
        sys.path.insert(0, str(engine_scripts))
    import preedit

    source = tmp_path / "kstartup-jiwon-sincheongseo-saeopgyehoekseo.hwpx"
    shutil.copyfile(
        CORPUS_FORM.parent / "kstartup-jiwon-sincheongseo-saeopgyehoekseo.hwpx",
        source,
    )
    tab_tag = '<hp:tab width="4000" leader="0" type="1"/>'
    new_date = "      서명일 : 2026. 11. 23. "

    with RuntimeClient(tmp_path / "root") as client:
        client.initialize()
        session = client.ok("workspace/openPath", {"path": str(source)})["sessionId"]
        ops = [
            {"kind": "set_run", "atPara": 751, "run": 0, "text": new_date},
            {"kind": "set_run", "atPara": 753, "run": 0, "text": new_date},
        ]
        plan = client.ok("plan/propose", {
            "sessionId": session,
            "backend": "preedit",
            "ops": ops,
        })["plan"]
        validation = client.ok("plan/validate", {"planId": plan["planId"]})["validation"]
        assert validation["ok"] is True, validation["hard"]
        approval = client.ok("approval/request", {"planId": plan["planId"]})["approval"]
        client.ok("approval/resolve", {
            "approvalId": approval["approvalId"],
            "planId": plan["planId"],
            "planHash": plan["planHash"],
            "decision": "approved",
            "approver": "test-operator",
        })
        result = client.ok("plan/apply", {
            "planId": plan["planId"],
            "approvalId": approval["approvalId"],
        })
        run_id = result["candidate"]["runId"]
        artifact = (
            tmp_path / "root" / "sessions" / session / "candidates"
            / run_id / result["candidate"]["candidate"]["path"]
        )

    with zipfile.ZipFile(artifact) as zf:
        saved_xml = zf.read("Contents/section0.xml").decode("utf-8")
    paras = list(preedit._iter_document_paragraphs(saved_xml))
    for at_para in (751, 753):
        _, _, saved_p_xml = paras[at_para]
        assert saved_p_xml.count(tab_tag) == 5
        assert (tab_tag * 5 + new_date) in saved_p_xml


def test_apply_fill_cell_below_label_maps_to_preedit_flags(tmp_path):
    from pathlib import Path
    argv = rt_apply._argv_for(
        "fill_cell",
        {
            "table": 0, "row": 6, "col": 1,
            "lines": ["홍길동"],
            "belowLabel": {
                "label": "성명(법인ㆍ단체명 및 대표자 성명)",
                "previous": "옛이름",
            },
        },
        Path("in.hwpx"),
        Path("out.hwpx"),
    )
    assert "--below-label" in argv
    assert "6,1=성명(법인ㆍ단체명 및 대표자 성명)" in argv
    assert "--below-label-previous" in argv
    assert "6,1=옛이름" in argv


def test_multi_op_plan_spawns_bounded_preedit_subprocesses_apply_and_preview(tmp_path):
    """Regression guard: 25-op plans must run in 1 preedit.py batch subprocess."""
    from pathlib import Path
    import shutil
    import sys

    runtime_scripts_on_path()
    import rt_core

    engine_root = Path(__file__).resolve().parents[1]
    engine_scripts = str(engine_root / "engine" / "scripts")
    if engine_scripts not in sys.path:
        sys.path.insert(0, engine_scripts)
    import preedit  # noqa: E402

    corpus_form = (
        engine_root / "tests" / "corpus" / "forms" / "converted"
        / "saeopja-deungnok-sinchengseo.hwpx"
    )
    source = tmp_path / corpus_form.name
    shutil.copyfile(corpus_form, source)

    # Collect 25 empty cells on saeopja form
    infos, contents = preedit._read_zip(source)
    section_names = preedit._section_names(contents)
    profiles, baseline_id, baseline_profile = preedit._script_baseline(
        contents, section_names)
    ops = []
    total_tables = 0
    for sname in section_names:
        xml = contents[sname].decode("utf-8")
        for tbl in preedit.scan_tables(xml):
            for cell in tbl["cells"]:
                addr = cell.get("addr")
                if not addr:
                    continue
                body = xml[cell["body_start"]:cell["body_end"]]
                if preedit._strip_tags(preedit._strip_nested_tbls(body)).strip():
                    continue
                try:
                    cprs = preedit.fill_target_run_charprs(body, 1)
                except Exception:
                    continue
                op = {
                    "kind": "fill_cell",
                    "table": total_tables,
                    "row": addr[0],
                    "col": addr[1],
                    "text": f"값{len(ops) + 1}",
                }
                if baseline_profile is not None:
                    for cp in cprs:
                        if cp is not None and preedit._script_anomaly(
                                profiles.get(cp), baseline_profile, baseline_id):
                            op["charPr"] = str(baseline_id)
                            break
                ops.append(op)
                if len(ops) >= 25:
                    break
            if len(ops) >= 25:
                break
            total_tables += 1
    assert len(ops) == 25

    core = rt_core.RuntimeCore(tmp_path / "root", engine_root=engine_root)
    opened = core.open_path(str(source))
    s_id = (opened.get("session") or opened)["sessionId"]
    plan = core.plan_propose(s_id, "preedit", ops, proposer="test-builder")["plan"]
    assert core.plan_validate(plan["planId"])["validation"]["ok"] is True
    app = core.approval_request(plan["planId"], requested_by="test-builder")["approval"]
    core.approval_resolve(app["approvalId"], plan["planId"], plan["planHash"],
                          "approved", "test-operator")

    calls = []
    real_preedit_run = core.tools.preedit_run

    def _counting_preedit_run(argv_tail):
        calls.append(list(argv_tail))
        return real_preedit_run(argv_tail)

    core.tools.preedit_run = _counting_preedit_run

    # plan_preview: 1 preedit.py batch subprocess
    preview_out = tmp_path / "preview.hwpx"
    preview_res = core.plan_preview(s_id, plan["planId"], out_path=preview_out)
    assert len(calls) == 1, f"expected 1 preedit subprocess, got {len(calls)}"
    assert calls[0][0] == "batch"
    assert len(preview_res["steps"]) == 25

    # plan_apply: 1 preedit.py batch subprocess
    calls.clear()
    applied = core.plan_apply(plan["planId"], app["approvalId"])
    assert len(calls) == 1, f"expected 1 preedit subprocess, got {len(calls)}"
    assert calls[0][0] == "batch"

    run_id = applied["candidate"]["runId"]
    receipt = core.receipt_read(s_id, run_id)["receipt"]
    assert len(receipt["steps"]) == 25
    assert [s["opId"] for s in receipt["steps"]] == [op["opId"] for op in plan["ops"]]
    assert all(s["kind"] == "fill_cell" and s["subcommand"] == "fill-cells"
               and s["exitCode"] == 0 and s["result"]["ok"] is True
               for s in receipt["steps"])

    artifact = (tmp_path / "root" / "sessions" / s_id / "candidates"
                / run_id / applied["candidate"]["candidate"]["path"])
    assert preedit.content_fingerprint(artifact) == preedit.content_fingerprint(preview_out)


def test_heterogeneous_plan_batch_matches_sequential_and_preserves_receipt_steps(tmp_path):
    """Mixed fill_cell, replace_at_cell, set_run, delete_guides run in 1 batch subprocess."""
    from pathlib import Path
    import sys
    import zipfile

    runtime_scripts_on_path()
    import rt_core

    engine_root = Path(__file__).resolve().parents[1]
    engine_scripts = str(engine_root / "engine" / "scripts")
    if engine_scripts not in sys.path:
        sys.path.insert(0, engine_scripts)
    import preedit  # noqa: E402

    header = (
        '<hh:head xmlns:hh="http://www.hancom.co.kr/hwpml/2011/head">'
        '<hh:refList>'
        '<hh:charProperties itemCnt="3">'
        '<hh:charPr id="0" height="1000" textColor="#000000"/>'
        '<hh:charPr id="1" height="1000" textColor="#0000FF"/>'
        '<hh:charPr id="2" height="1000" textColor="#000000"/>'
        '</hh:charProperties>'
        '<hh:paraProperties itemCnt="1">'
        '<hh:paraPr id="0" tabPrIDRef="0"/>'
        '</hh:paraProperties></hh:refList></hh:head>'
    )
    def _tc(r, c, body):
        return (f'<hp:tc><hp:subList>{body}</hp:subList>'
                f'<hp:cellAddr colAddr="{c}" rowAddr="{r}"/>'
                f'<hp:cellSpan colSpan="1" rowSpan="1"/></hp:tc>')
    empty_p = '<hp:p paraPrIDRef="0"><hp:run charPrIDRef="2"/></hp:p>'
    tbl0 = (
        '<hp:p paraPrIDRef="0"><hp:run charPrIDRef="0">'
        '<hp:tbl id="1" rowCnt="1" colCnt="2"><hp:tr>'
        + _tc(0, 0, empty_p)
        + _tc(0, 1, '<hp:p paraPrIDRef="0"><hp:run charPrIDRef="0"><hp:t>자리표</hp:t></hp:run></hp:p>')
        + '</hp:tr></hp:tbl></hp:run></hp:p>'
    )
    tbl1 = (
        '<hp:p paraPrIDRef="0"><hp:run charPrIDRef="0">'
        '<hp:tbl id="2" rowCnt="1" colCnt="1"><hp:tr>'
        + _tc(0, 0, empty_p)
        + '</hp:tr></hp:tbl></hp:run></hp:p>'
    )
    sec = (
        '<hs:sec xmlns:hs="http://www.hancom.co.kr/hwpml/2011/section"'
        ' xmlns:hp="http://www.hancom.co.kr/hwpml/2011/paragraph">'
        '<hp:p paraPrIDRef="0"><hp:run charPrIDRef="0"><hp:t>제목: </hp:t></hp:run>'
        '<hp:run charPrIDRef="0"><hp:t>미입력</hp:t></hp:run></hp:p>'
        '<hp:p paraPrIDRef="0"><hp:run charPrIDRef="1"><hp:t>파랑 가이드</hp:t></hp:run></hp:p>'
        + tbl0 + tbl1 + '</hs:sec>'
    )
    source = tmp_path / "hetero.hwpx"
    with zipfile.ZipFile(source, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("mimetype", "application/hwp+zip")
        zf.writestr("Contents/header.xml", header)
        zf.writestr("Contents/section0.xml", sec)

    ops = [
        {"opId": "h-1", "kind": "fill_cell", "table": 0, "row": 0, "col": 0, "text": "값A"},
        {"opId": "h-2", "kind": "fill_cell", "table": 1, "row": 0, "col": 0, "text": "값B"},
        {"opId": "h-3", "kind": "replace_at_cell", "table": 0, "row": 0, "col": 1,
         "expect": "자리표", "text": "교체됨"},
        {"opId": "h-4", "kind": "set_run", "atPara": 0, "run": 1, "text": "완료"},
        {"opId": "h-5", "kind": "delete_guides", "color": "blue"},
    ]

    # Sequential reference
    s1 = tmp_path / "s1.hwpx"
    s2 = tmp_path / "s2.hwpx"
    s3 = tmp_path / "s3.hwpx"
    s4 = tmp_path / "s4.hwpx"
    s5 = tmp_path / "s5.hwpx"
    preedit.fill_cells(source, s1, [(0, 0, "값A")], table=0)
    preedit.fill_cells(s1, s2, [(0, 0, "값B")], table=1)
    preedit.replace_at_cells(s2, s3, [(0, 1, None, "교체됨", "replace")],
                             table=0, expects={(0, 1, None): "자리표"})
    preedit.set_runs(s3, s4, [(0, 1, "완료")])
    preedit.delete_guide_paragraphs(s4, s5, color="blue")
    seq_fp = preedit.content_fingerprint(s5)

    core = rt_core.RuntimeCore(tmp_path / "root", engine_root=engine_root)
    opened = core.open_path(str(source))
    s_id = (opened.get("session") or opened)["sessionId"]
    plan = core.plan_propose(s_id, "preedit", ops, proposer="test-builder")["plan"]
    assert core.plan_validate(plan["planId"])["validation"]["ok"] is True
    app = core.approval_request(plan["planId"], requested_by="test-builder")["approval"]
    core.approval_resolve(app["approvalId"], plan["planId"], plan["planHash"],
                          "approved", "test-operator")

    calls = []
    real_run = core.tools.preedit_run

    def _counting_run(argv_tail):
        calls.append(list(argv_tail))
        return real_run(argv_tail)

    core.tools.preedit_run = _counting_run

    applied = core.plan_apply(plan["planId"], app["approvalId"])
    assert len(calls) == 1
    assert calls[0][0] == "batch"

    run_id = applied["candidate"]["runId"]
    receipt = core.receipt_read(s_id, run_id)["receipt"]
    assert [s["opId"] for s in receipt["steps"]] == ["h-1", "h-2", "h-3", "h-4", "h-5"]
    assert [s["kind"] for s in receipt["steps"]] == [
        "fill_cell", "fill_cell", "replace_at_cell", "set_run", "delete_guides",
    ]
    assert [s["subcommand"] for s in receipt["steps"]] == [
        "fill-cells", "fill-cells", "replace", "set-runs", "delete-guides",
    ]
    assert all(s["exitCode"] == 0 and s["result"]["ok"] is True for s in receipt["steps"])

    artifact = (tmp_path / "root" / "sessions" / s_id / "candidates"
                / run_id / applied["candidate"]["candidate"]["path"])
    assert preedit.content_fingerprint(artifact) == seq_fp


def test_mid_plan_refusal_in_batch_raises_backend_refused_and_cleans_work(tmp_path):
    """A failing op mid-plan raises backend_refused with exact opId and leaves work/ empty."""
    from pathlib import Path

    runtime_scripts_on_path()
    import rt_codes
    import rt_core

    engine_root = Path(__file__).resolve().parents[1]
    source = _source(tmp_path, "mid_refusal.hwpx")
    ops = [
        {"opId": "step-1", "kind": "fill_cell", "table": 0, "row": 5, "col": 1, "text": "하나"},
        {"opId": "step-2", "kind": "fill_cell", "table": 0, "row": 5, "col": 2, "text": "둘"},
        {"opId": "step-3-fail", "kind": "replace_at_cell", "table": 0, "row": 5, "col": 1,
         "expect": "MISMATCHED_EXPECT", "text": "셋"},
        {"opId": "step-4", "kind": "fill_cell", "table": 0, "row": 5, "col": 4, "text": "넷"},
    ]
    core = rt_core.RuntimeCore(tmp_path / "root", engine_root=engine_root)
    opened = core.open_path(str(source))
    s_id = (opened.get("session") or opened)["sessionId"]
    plan = core.plan_propose(s_id, "preedit", ops, proposer="test-builder")["plan"]
    core.plan_validate(plan["planId"])
    app = core.approval_request(plan["planId"], requested_by="test-builder")["approval"]
    core.approval_resolve(app["approvalId"], plan["planId"], plan["planHash"],
                          "approved", "test-operator")

    with pytest.raises(rt_codes.RpcError) as exc_info:
        core.plan_apply(plan["planId"], app["approvalId"])
    assert exc_info.value.code == "backend_refused"
    assert exc_info.value.data["opId"] == "step-3-fail"
    assert exc_info.value.data["kind"] == "replace_at_cell"
    assert exc_info.value.data["backend"] == "preedit"
    assert exc_info.value.data["refusal"]["opId"] == "step-3-fail"
    assert "MISMATCHED_EXPECT" in exc_info.value.data["refusal"]["error"]
    assert core.candidate_list(s_id)["candidates"] == []
    work_dir = tmp_path / "root" / "sessions" / s_id / "work"
    assert list(work_dir.iterdir()) == []
