# -*- coding: utf-8 -*-
"""Concurrency, worker-pool isolation, and active child cancellation tests.

These tests guard the split fast/slow worker-pool architecture and the active
child CancelRegistry in ``rt_server.py`` and ``rt_engine.py``:

  * fast interactive RPCs (``session/list``, ``capabilities/list``,
    ``event/poll``, ``event/subscribe``) stay under 20ms median even while
    slow subprocess-backed RPCs run or saturate the slow lane;
  * ``cancel`` frames terminate active child subprocesses (``module/check``,
    ``plan/apply``) and return ``cancelled`` within 250ms;
  * concurrent mutations on one session serialize cleanly through
    ``session_lock`` with no corrupt JSONL frames or lost events;
  * concurrent ``document/renderPrepare`` calls preserve single-instance
    Hancom COM safety;
  * ``RuntimeServer.shutdown`` cancels active children and returns cleanly
    within a bounded timeout.
"""
from __future__ import annotations

import json
import os
import statistics
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from _runtime_client import CORPUS_FORM, REPO_ROOT, RuntimeClient, runtime_scripts_on_path

runtime_scripts_on_path()

import rt_codes  # noqa: E402
import rt_convert  # noqa: E402
import rt_core  # noqa: E402
import rt_engine  # noqa: E402
import rt_server  # noqa: E402
import rt_ui  # noqa: E402


# --- helpers ----------------------------------------------------------------

def _make_sleep_module(tmp_path: Path, *, sleep_seconds: float = 3.0,
                       pid_dir: Path | None = None) -> tuple[Path, Path]:
    """Create a synthetic enabled distribution module with a sleeping checker."""
    modules_root = tmp_path / "modules"
    mod_dir = modules_root / "slowpack"
    scripts_dir = mod_dir / "scripts"
    scripts_dir.mkdir(parents=True)

    pid_line = ""
    if pid_dir is not None:
        pid_dir.mkdir(parents=True, exist_ok=True)
        pid_line = (
            f"from pathlib import Path\n"
            f"Path({str(pid_dir)!r}).joinpath(f'pid-{{os.getpid()}}.txt')"
            f".write_text(str(os.getpid()), encoding='utf-8')\n"
        )

    checker_script = scripts_dir / "sleep_checker.py"
    checker_script.write_text(
        "import json, os, sys, time\n"
        + pid_line
        + f"time.sleep({sleep_seconds!r})\n"
        + 'print(json.dumps({"ok": True, "verdict": "clean", "counts": {"hard": 0, "warn": 0}, "findings": []}))\n',
        encoding="utf-8",
    )

    manifest = mod_dir / "module.yaml"
    manifest.write_text(
        "schema: rigorloom-module/v1\n"
        "name: slowpack\n"
        'requires: { rigorloom: ">=0.1" }\n'
        "provides:\n"
        "  checkers:\n"
        "    - { name: sleeper, script: scripts/sleep_checker.py, subject: document }\n",
        encoding="utf-8",
    )

    enabled_file = modules_root / "enabled.yaml"
    enabled_file.write_text(
        "schema: rigorloom-enabled-modules/v1\n"
        "enabled: [slowpack]\n",
        encoding="utf-8",
    )
    return modules_root, enabled_file


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def _wait_for_pids(pid_dir: Path, count: int, timeout: float = 5.0) -> list[int]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        files = sorted(pid_dir.glob("pid-*.txt"))
        if len(files) >= count:
            pids = []
            for f in files:
                try:
                    pids.append(int(f.read_text(encoding="utf-8").strip()))
                except (OSError, ValueError):
                    pass
            if len(pids) >= count:
                return pids
        time.sleep(0.01)
    raise AssertionError(f"Expected {count} child PIDs in {pid_dir} within {timeout}s")


def _start_sidecar(root: Path) -> rt_ui.HostSidecarManager:
    sidecar = rt_ui.HostSidecarManager(rt_ui.SSEHub(), REPO_ROOT)
    info = sidecar.start(root)
    assert info["status"]["running"] is True
    return sidecar


# --- 1. lane registry & routing ---------------------------------------------

def test_lane_registry_covers_every_core_method(tmp_path):
    assert rt_server.FAST_METHODS & rt_server.SLOW_METHODS == frozenset()
    assert (rt_server.FAST_METHODS | rt_server.SLOW_METHODS) == set(rt_core.METHODS)

    server = rt_server.RuntimeServer(entry="host", root=tmp_path / "root")
    try:
        expected_slow = {
            "document/inspect",
            "document/readRegion",
            "plan/validate",
            "plan/apply",
            "candidate/compare",
            "document/render",
            "document/renderPrepare",
            "document/pageGeometry",
            "document/pageView",
            "module/check",
        }
        for method in expected_slow:
            assert server._lane_for({"method": method, "params": {}}) == "slow"

        assert server._lane_for({"method": "session/list", "params": {}}) == "fast"
        assert server._lane_for({"method": "capabilities/list", "params": {}}) == "fast"
        assert server._lane_for({
            "method": "capabilities/list",
            "params": {"probeRenderers": False},
        }) == "fast"
        assert server._lane_for({
            "method": "capabilities/list",
            "params": {"probeRenderers": True},
        }) == "slow"
    finally:
        server.shutdown()


# --- 2. no head-of-line blocking on fast RPCs -------------------------------

def test_fast_rpcs_stay_under_20ms_median_during_slow_module_check(tmp_path, monkeypatch):
    pid_dir = tmp_path / "pids"
    modules_root, enabled_file = _make_sleep_module(
        tmp_path, sleep_seconds=2.5, pid_dir=pid_dir)
    monkeypatch.setenv("RIGORLOOM_MODULES_ROOT", str(modules_root))
    monkeypatch.setenv("RIGORLOOM_MODULES_ENABLED", str(enabled_file))

    sidecar = _start_sidecar(tmp_path / "root")
    try:
        ok, opened = sidecar.rpc("workspace/openPath", {"path": str(CORPUS_FORM)})
        assert ok, opened
        session_id = opened["sessionId"]

        slow_result: dict = {}

        def run_slow():
            ok_s, payload_s = sidecar.rpc(
                "module/check",
                {"sessionId": session_id, "module": "slowpack"},
                tag="slow-check",
                timeout=30.0,
            )
            slow_result["ok"] = ok_s
            slow_result["payload"] = payload_s

        t = threading.Thread(target=run_slow, daemon=True)
        t.start()

        # Wait until the sleeping checker child is actually running.
        _wait_for_pids(pid_dir, 1, timeout=5.0)

        session_latencies_ms: list[float] = []
        cap_latencies_ms: list[float] = []
        for _ in range(15):
            t0 = time.perf_counter()
            ok_l, res_l = sidecar.rpc("session/list", {})
            session_latencies_ms.append((time.perf_counter() - t0) * 1000.0)
            assert ok_l, res_l
            assert res_l["sessions"][0]["sessionId"] == session_id

            t1 = time.perf_counter()
            ok_c, res_c = sidecar.rpc("capabilities/list", {})
            cap_latencies_ms.append((time.perf_counter() - t1) * 1000.0)
            assert ok_c, res_c
            assert "methods" in res_c

        # Slow check must still be running after all 30 fast calls finished!
        assert t.is_alive(), "fast RPCs waited for the slow module/check to finish"

        assert statistics.median(session_latencies_ms) < 20.0, (
            f"session/list median too high: {session_latencies_ms}")
        assert statistics.median(cap_latencies_ms) < 20.0, (
            f"capabilities/list median too high: {cap_latencies_ms}")

        # Cancel the slow check so the test cleans up promptly.
        assert sidecar.cancel("slow-check") is True
        t.join(timeout=5.0)
        assert not t.is_alive()
    finally:
        sidecar.stop()


# --- 3. active child cancellation within 250ms ------------------------------

def test_cancel_terminates_active_module_check_child_within_250ms(tmp_path, monkeypatch):
    pid_dir = tmp_path / "pids"
    modules_root, enabled_file = _make_sleep_module(
        tmp_path, sleep_seconds=3.0, pid_dir=pid_dir)
    monkeypatch.setenv("RIGORLOOM_MODULES_ROOT", str(modules_root))
    monkeypatch.setenv("RIGORLOOM_MODULES_ENABLED", str(enabled_file))

    sidecar = _start_sidecar(tmp_path / "root")
    try:
        ok, opened = sidecar.rpc("workspace/openPath", {"path": str(CORPUS_FORM)})
        assert ok, opened
        session_id = opened["sessionId"]

        slow_result: dict = {}

        def run_slow():
            ok_s, payload_s = sidecar.rpc(
                "module/check",
                {"sessionId": session_id, "module": "slowpack"},
                tag="cancel-me",
                timeout=30.0,
            )
            slow_result["ok"] = ok_s
            slow_result["payload"] = payload_s
            slow_result["finished_at"] = time.perf_counter()

        t = threading.Thread(target=run_slow, daemon=True)
        t.start()

        pids = _wait_for_pids(pid_dir, 1, timeout=5.0)
        child_pid = pids[0]
        time.sleep(0.2)

        # Fire a concurrent fast RPC right alongside cancel.
        fast_done: dict = {}

        def run_fast():
            t0 = time.perf_counter()
            ok_f, res_f = sidecar.rpc("session/list", {})
            fast_done["ok"] = ok_f
            fast_done["ms"] = (time.perf_counter() - t0) * 1000.0

        fast_t = threading.Thread(target=run_fast, daemon=True)
        fast_t.start()

        cancel_sent_at = time.perf_counter()
        assert sidecar.cancel("cancel-me") is True

        t.join(timeout=5.0)
        fast_t.join(timeout=5.0)
        assert not t.is_alive()
        assert slow_result["ok"] is False
        assert slow_result["payload"]["code"] == "cancelled"

        cancel_elapsed_ms = (slow_result["finished_at"] - cancel_sent_at) * 1000.0
        assert cancel_elapsed_ms < 250.0, (
            f"cancel took {cancel_elapsed_ms:.1f}ms (budget: 250ms)")
        assert fast_done["ok"] is True
        assert fast_done["ms"] < 250.0

        # Child process must actually be terminated (not sleeping for 3.0s).
        time.sleep(0.05)
        assert not _pid_alive(child_pid), f"child process {child_pid} still alive after cancel"
    finally:
        sidecar.stop()


# --- 4. active child cancellation during plan/apply -------------------------

def test_cancel_terminates_active_plan_apply_child_and_publishes_nothing(tmp_path):
    """Cancel an in-flight plan/apply while its preedit child is blocked."""
    # Build a fake engine root whose preedit.py sleeps 5s after recording PID.
    fake_engine = tmp_path / "engine_root"
    (fake_engine / "engine" / "scripts").mkdir(parents=True)
    (fake_engine / "pipeline" / "scripts").mkdir(parents=True)
    pid_dir = tmp_path / "apply_pids"
    pid_dir.mkdir()

    # Delegate form_inspect to the real script so inspect + propose + validate work.
    real_inspect = REPO_ROOT / "engine" / "scripts" / "form_inspect.py"
    (fake_engine / "engine" / "scripts" / "form_inspect.py").write_text(
        f"import runpy, sys\n"
        f"sys.path.insert(0, {str(real_inspect.parent)!r})\n"
        f"runpy.run_path({str(real_inspect)!r}, run_name='__main__')\n",
        encoding="utf-8",
    )
    (fake_engine / "engine" / "scripts" / "preedit.py").write_text(
        f"import os, time\n"
        f"from pathlib import Path\n"
        f"Path({str(pid_dir)!r}).joinpath(f'pid-{{os.getpid()}}.txt')"
        f".write_text(str(os.getpid()), encoding='utf-8')\n"
        f"time.sleep(5.0)\n",
        encoding="utf-8",
    )

    with RuntimeClient(tmp_path / "root", engine_root=fake_engine) as client:
        client.initialize()
        session = client.ok("workspace/openPath", {"path": str(CORPUS_FORM)})["sessionId"]
        plan = client.ok("plan/propose", {
            "sessionId": session,
            "backend": "preedit",
            "ops": [{
                "kind": "fill_cell",
                "table": 0,
                "row": 5,
                "col": 1,
                "text": "cancelled-edit",
            }],
        })["plan"]
        approval = client.ok("approval/request", {"planId": plan["planId"]})["approval"]
        client.ok("approval/resolve", {
            "approvalId": approval["approvalId"],
            "planId": plan["planId"],
            "planHash": plan["planHash"],
            "decision": "approved",
        })

        client.send_frame({
            "kind": "request",
            "id": "apply-slow-1",
            "method": "plan/apply",
            "params": {"planId": plan["planId"], "approvalId": approval["approvalId"]},
        })

        pids = _wait_for_pids(pid_dir, 1, timeout=10.0)
        child_pid = pids[0]

        cancel_sent_at = time.perf_counter()
        client.send_frame({"kind": "cancel", "id": "apply-slow-1"})
        frame = client.recv_answer("apply-slow-1", timeout=5.0)
        cancel_elapsed_ms = (time.perf_counter() - cancel_sent_at) * 1000.0

        assert frame["kind"] == "error"
        assert frame["error"]["code"] == "cancelled"
        assert cancel_elapsed_ms < 250.0, (
            f"plan/apply cancel took {cancel_elapsed_ms:.1f}ms")

        time.sleep(0.05)
        assert not _pid_alive(child_pid)

        # No candidate was published.
        candidates = client.ok("candidate/list", {"sessionId": session})["candidates"]
        assert candidates == []


# --- 5. saturating slow lane does not delay fast lane -----------------------

def test_saturating_slow_lane_does_not_delay_fast_lane(tmp_path, monkeypatch):
    pid_dir = tmp_path / "pids"
    modules_root, enabled_file = _make_sleep_module(
        tmp_path, sleep_seconds=2.5, pid_dir=pid_dir)
    monkeypatch.setenv("RIGORLOOM_MODULES_ROOT", str(modules_root))
    monkeypatch.setenv("RIGORLOOM_MODULES_ENABLED", str(enabled_file))

    sidecar = _start_sidecar(tmp_path / "root")
    try:
        ok, opened = sidecar.rpc("workspace/openPath", {"path": str(CORPUS_FORM)})
        assert ok, opened
        session_id = opened["sessionId"]

        # Saturate all DEFAULT_SLOW_WORKERS slow-lane slots simultaneously.
        slow_count = rt_server.DEFAULT_SLOW_WORKERS
        slow_threads: list[threading.Thread] = []
        for idx in range(slow_count):
            tag = f"sat-{idx}"

            def _run(tag=tag):
                sidecar.rpc(
                    "module/check",
                    {"sessionId": session_id, "module": "slowpack"},
                    tag=tag,
                    timeout=30.0,
                )

            t = threading.Thread(target=_run, daemon=True)
            t.start()
            slow_threads.append(t)

        # Wait until all 4 slow workers have spawned their child processes.
        _wait_for_pids(pid_dir, slow_count, timeout=10.0)

        # Fast-lane RPCs must still respond immediately.
        t0 = time.perf_counter()
        ok_list, res_list = sidecar.rpc("session/list", {})
        list_ms = (time.perf_counter() - t0) * 1000.0
        assert ok_list, res_list
        assert list_ms < 200.0

        t1 = time.perf_counter()
        ok_poll, res_poll = sidecar.rpc("event/poll", {"sessionId": session_id})
        poll_ms = (time.perf_counter() - t1) * 1000.0
        assert ok_poll, res_poll
        assert poll_ms < 200.0

        t2 = time.perf_counter()
        ok_sub, res_sub = sidecar.rpc(
            "event/subscribe", {"sessionId": session_id, "after": -1, "intervalMs": 100})
        sub_ms = (time.perf_counter() - t2) * 1000.0
        assert ok_sub, res_sub
        assert sub_ms < 200.0

        ok_unsub, res_unsub = sidecar.rpc(
            "event/unsubscribe", {"subscriptionId": res_sub["subscriptionId"]})
        assert ok_unsub, res_unsub

        # All slow workers should still be alive while fast calls finished.
        assert all(t.is_alive() for t in slow_threads)

        # Cancel all saturated slow workers cleanly.
        for idx in range(slow_count):
            sidecar.cancel(f"sat-{idx}")
        for t in slow_threads:
            t.join(timeout=5.0)
            assert not t.is_alive()
    finally:
        sidecar.stop()


# --- 6. concurrent mutations on one session serialize cleanly ---------------

def test_concurrent_session_mutations_serialize_without_corruption(tmp_path):
    sidecar = _start_sidecar(tmp_path / "root")
    try:
        ok, opened = sidecar.rpc("workspace/openPath", {"path": str(CORPUS_FORM)})
        assert ok, opened
        session_id = opened["sessionId"]

        # Propose 4 plans concurrently on the same session.
        def propose(i: int):
            return sidecar.rpc("plan/propose", {
                "sessionId": session_id,
                "backend": "preedit",
                "ops": [{
                    "kind": "fill_cell",
                    "table": 0,
                    "row": 5,
                    "col": 1,
                    "text": f"concurrent-value-{i}",
                }],
            })

        with ThreadPoolExecutor(max_workers=4) as pool:
            proposed = list(pool.map(propose, range(4)))
        assert all(ok_p for ok_p, _ in proposed), proposed
        plans = [payload["plan"] for _, payload in proposed]

        # Validate & request approval concurrently for the first 2 plans.
        with ThreadPoolExecutor(max_workers=4) as pool:
            val_futs = [
                pool.submit(sidecar.rpc, "plan/validate", {"planId": p["planId"]})
                for p in plans[:2]
            ]
            req_futs = [
                pool.submit(sidecar.rpc, "approval/request", {"planId": p["planId"]})
                for p in plans[:2]
            ]
            vals = [f.result() for f in val_futs]
            reqs = [f.result() for f in req_futs]

        assert all(ok_v for ok_v, _ in vals), vals
        assert all(ok_r for ok_r, _ in reqs), reqs
        approvals = [payload["approval"] for _, payload in reqs]

        # Resolve both approvals concurrently.
        def resolve(pair):
            plan, approval = pair
            return sidecar.rpc("approval/resolve", {
                "approvalId": approval["approvalId"],
                "planId": plan["planId"],
                "planHash": plan["planHash"],
                "decision": "approved",
            })

        with ThreadPoolExecutor(max_workers=2) as pool:
            resolved = list(pool.map(resolve, zip(plans[:2], approvals)))
        assert all(ok_res for ok_res, _ in resolved), resolved

        # Apply both approved plans concurrently: exactly ONE must succeed and
        # the other must be cleanly refused because the first moved the head.
        def apply_one(pair):
            plan, approval = pair
            return sidecar.rpc("plan/apply", {
                "planId": plan["planId"],
                "approvalId": approval["approvalId"],
            }, timeout=120.0)

        with ThreadPoolExecutor(max_workers=2) as pool:
            applied = list(pool.map(apply_one, zip(plans[:2], approvals)))

        successes = [p for ok_a, p in applied if ok_a]
        failures = [p for ok_a, p in applied if not ok_a]
        assert len(successes) == 1, applied
        assert len(failures) == 1, applied
        assert failures[0]["code"] in ("plan_behind_head", "plan_not_approved")

        # Event log must be gap-free and strictly sequential.
        ok_ev, polled = sidecar.rpc("event/poll", {"sessionId": session_id, "after": -1})
        assert ok_ev, polled
        seqs = [ev["seq"] for ev in polled["events"]]
        assert seqs == list(range(len(seqs)))
        applied_events = [ev for ev in polled["events"] if ev["kind"] == "plan.applied"]
        assert len(applied_events) == 1
    finally:
        sidecar.stop()


# --- 7. single-instance Hancom COM safety under concurrency -----------------

def test_concurrent_render_prepare_never_launches_two_hancom_instances(tmp_path, monkeypatch):
    core = rt_core.RuntimeCore(tmp_path / "root")
    session_id = core.open_path(str(CORPUS_FORM))["sessionId"]

    entered = threading.Event()
    release = threading.Event()
    convert_calls: list[Path] = []
    call_lock = threading.Lock()

    monkeypatch.setattr(rt_convert, "hancom_facts", lambda: {
        "state": "yes", "reason": None, "progid": "HWPFrame.HwpObject", "pyhwpx": True,
    })
    monkeypatch.setattr(rt_convert, "running_hancom_processes", lambda: {
        "state": "no", "processes": [], "reason": None,
    })

    def fake_convert(_tools, _source, target: Path, *, timeout: float = 300.0):
        with call_lock:
            convert_calls.append(target)
        entered.set()
        release.wait(timeout=5.0)
        target.write_bytes(b"%PDF-1.4\n%%EOF\n")
        return {"argv": ["com_backend.py", "convert"], "exitCode": 0,
                "timedOut": False, "stdout": "", "stderr": ""}

    monkeypatch.setattr(rt_convert, "run_convert", fake_convert)

    first_result: dict = {}

    def run_first():
        first_result["res"] = core.document_render_prepare(session_id)

    t = threading.Thread(target=run_first, daemon=True)
    t.start()
    assert entered.wait(timeout=5.0)

    # A second concurrent renderPrepare must immediately fail with com_busy.
    with pytest.raises(rt_codes.RpcError) as excinfo:
        core.document_render_prepare(session_id)
    assert excinfo.value.code == "com_busy"

    release.set()
    t.join(timeout=5.0)
    assert first_result["res"]["prepared"] is True
    assert len(convert_calls) == 1


# --- 8. clean bounded shutdown cancels active children ----------------------

def test_eof_shutdown_cancels_active_children_within_bounded_timeout(tmp_path, monkeypatch):
    pid_dir = tmp_path / "pids"
    modules_root, enabled_file = _make_sleep_module(
        tmp_path, sleep_seconds=10.0, pid_dir=pid_dir)
    monkeypatch.setenv("RIGORLOOM_MODULES_ROOT", str(modules_root))
    monkeypatch.setenv("RIGORLOOM_MODULES_ENABLED", str(enabled_file))

    with RuntimeClient(tmp_path / "root") as client:
        client.initialize()
        session = client.ok("workspace/openPath", {"path": str(CORPUS_FORM)})["sessionId"]
        client.send_frame({
            "kind": "request",
            "id": "shutdown-slow",
            "method": "module/check",
            "params": {"sessionId": session, "module": "slowpack"},
        })
        pids = _wait_for_pids(pid_dir, 1, timeout=5.0)
        child_pid = pids[0]

        t0 = time.perf_counter()
        client.close_stdin()
        rc = client.wait(timeout=5.0)
        elapsed = time.perf_counter() - t0

        assert rc == 0
        assert elapsed < 2.0, f"shutdown took {elapsed:.2f}s (did not cancel active child)"
        time.sleep(0.05)
        assert not _pid_alive(child_pid)


# --- 9. RuntimeCore cache locks ---------------------------------------------

def test_render_probe_cache_runs_probe_once_under_concurrency(tmp_path, monkeypatch):
    core = rt_core.RuntimeCore(tmp_path / "root")
    calls = 0
    call_lock = threading.Lock()
    barrier = threading.Barrier(4)

    def fake_probe():
        nonlocal calls
        time.sleep(0.05)
        with call_lock:
            calls += 1
        return {"state": "probed", "reason": None, "capabilities": {}, "renderers": []}

    monkeypatch.setattr(core.tools, "render_probe", fake_probe)

    def worker():
        barrier.wait(timeout=5.0)
        return core.capability_snapshot_probed(methods=list(rt_core.METHODS))

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda _: worker(), range(4)))

    assert calls == 1
    assert all(r["render"]["machineProbe"]["state"] == "probed" for r in results)


def test_geometry_cache_is_guarded_under_concurrency(tmp_path, monkeypatch):
    core = rt_core.RuntimeCore(tmp_path / "root")
    session_id = core.open_path(str(CORPUS_FORM))["sessionId"]

    active = 0
    max_active = 0
    probe_lock = threading.Lock()

    def fake_page_geometry(actual_session, *, page, run_id, profile, cache, tools):
        nonlocal active, max_active
        with probe_lock:
            active += 1
            max_active = max(max_active, active)
        try:
            key = f"k:{page}"
            cache[key] = {"page": page}
            time.sleep(0.01)
            return {"sessionId": actual_session.id, "available": True, "page": page}
        finally:
            with probe_lock:
                active -= 1

    monkeypatch.setattr(rt_core, "page_geometry", fake_page_geometry)
    monkeypatch.setattr(rt_core, "load_profile", lambda *a, **kw: None)

    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(
            lambda p: core.document_page_geometry(session_id, page=p),
            range(12),
        ))

    assert len(results) == 12
    assert max_active == 1
