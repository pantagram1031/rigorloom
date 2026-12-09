"""Focused regression tests for the shared child evidence extension."""
from __future__ import annotations

import hashlib
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

SCRIPTS = Path(__file__).parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))

import diagnostic_candidate_core as core  # noqa: E402

# A spawn bound here is a HANG detector, not a stopwatch (T134 — the T121
# class in a second spelling). These four calls assert ``timed_out is False``
# on healthy children, and the old ``timeout=5.0`` sat BELOW the measured
# loaded median cold spawn of 9.00s (tests/test_subprocess_bounds.py carries
# the measurement: idle median 2.76s, loaded median 9.00s, loaded max 36.46s)
# — so under load the bound killed a healthy child and the test flaked, while
# the floor guard reported the tree clean because its scanner only read
# ``subprocess.run(timeout=)`` and this bound is spelled through
# ``run_child_capture``. 120s matches the deliberately-generous-bound
# convention (engine/tests/test_com_backend_offline.py HANG_TIMEOUT): a child
# that trips it is hung, not slow.
HANG_TIMEOUT = 120.0



def test_run_child_capture_evidence_is_hash_and_count_only() -> None:
    script = (
        "import sys; "
        "sys.stdout.buffer.write(bytes((118,101,114,115,105,111,110,10))); "
        "sys.stderr.buffer.write(bytes((110,111,105,115,101,10)))"
    )
    result = core.run_child_capture(
        [sys.executable, "-c", script], timeout=HANG_TIMEOUT,
        return_evidence=True,
    )
    code, timed_out, overflow, evidence = result
    assert code == 0
    assert timed_out is False
    assert overflow is False
    assert evidence == {
        "output": {"sha256": hashlib.sha256(b"version\n").hexdigest(),
                   "bytes": len(b"version\n")},
        "error": {"sha256": hashlib.sha256(b"noise\n").hexdigest(),
                  "bytes": len(b"noise\n")},
    }
    assert core.run_child_capture(
        [sys.executable, "-c", "pass"], timeout=HANG_TIMEOUT
    ) == (0, False, False)


def _wait_until_dead(pid: int, seconds: float = 5.0) -> None:
    end = time.monotonic() + seconds
    while _pid_is_live(pid) and time.monotonic() < end:
        time.sleep(0.02)


def _pid_is_live(pid: int) -> bool:
    if os.name == "nt":
        # ``os.kill(pid, 0)`` maps to an unsupported Windows signal and
        # raises WinError 87 even for a valid PID.  Query the process handle
        # instead so the cleanup assertion is meaningful on Windows too.
        import ctypes

        handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)
        if not handle:
            return False
        exit_code = ctypes.c_uint32()
        try:
            if not ctypes.windll.kernel32.GetExitCodeProcess(
                    handle, ctypes.byref(exit_code)):
                return False
            return exit_code.value == 259  # STILL_ACTIVE
        finally:
            ctypes.windll.kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except (OSError, ProcessLookupError):
        return False
    if os.name != "nt":
        try:
            status = Path(f"/proc/{pid}/status").read_text(encoding="utf-8")
            if any(line.startswith("State:") and "\tZ" in line
                       for line in status.splitlines()):
                return False
        except OSError:
            pass
    return True


def test_run_child_capture_cleans_ordinary_grandchild_cross_platform(tmp_path: Path):
    pid_path = tmp_path / "ordinary-grandchild.pid"
    child = (
        "import os,time; "
        f"open({str(pid_path)!r}, 'w').write(str(os.getpid())); "
        "time.sleep(30)"
    )
    # T134: the parent must not exit until the grandchild has WRITTEN its pid.
    # A blind sleep(0.3) lost that race under load — a cold python grandchild
    # takes a loaded-median 9.00s to start (tests/test_subprocess_bounds.py),
    # so cleanup killed it before the pid existed and the file never appeared
    # no matter how long the test polled afterwards. The wait is bounded and
    # exits the moment the file exists, so the fast path costs milliseconds.
    parent = (
        "import os.path,subprocess,sys,time\n"
        f"subprocess.Popen([sys.executable, '-c', {child!r}])\n"
        "end = time.time() + 60\n"
        f"while not os.path.exists({str(pid_path)!r}) and time.time() < end:\n"
        "    time.sleep(0.05)\n"
    )
    result = core.run_child_capture(
        [sys.executable, "-c", parent], timeout=HANG_TIMEOUT, return_evidence=True)
    assert result[:3] == (0, False, False), result[:3]
    for _ in range(100):
        if pid_path.exists():
            break
        time.sleep(0.01)
    assert pid_path.exists()
    pid = int(pid_path.read_text(encoding="utf-8"))
    try:
        # SIGKILL to the process group is asynchronous: the grandchild can
        # still be running for a moment after run_child_capture returns
        # (seen on a loaded CI runner). Wait for it, bounded, rather than
        # sampling once.
        _wait_until_dead(pid)
        assert not _pid_is_live(pid)
    finally:
        if _pid_is_live(pid):
            if os.name == "nt":
                import ctypes
                handle = ctypes.windll.kernel32.OpenProcess(0x0001, False, pid)
                if handle:
                    try:
                        ctypes.windll.kernel32.TerminateProcess(handle, 1)
                    finally:
                        ctypes.windll.kernel32.CloseHandle(handle)
            else:
                try:
                    os.kill(pid, signal.SIGKILL)
                except OSError:
                    pass


def test_run_child_capture_posix_process_group_boundary_has_no_live_escape(
        tmp_path: Path):
    if os.name == "nt":
        import pytest
        pytest.skip("setsid process-group boundary is POSIX-specific")
    record_path = tmp_path / "setsid-grandchild.txt"
    child = (
        "import os,time; os.setsid(); "
        f"open({str(record_path)!r}, 'w').write(','.join(map(str, "
        "(os.getpid(), os.getsid(0), os.getpgrp(), "
        "int(os.environ['PARENT_PGRP']))))); "
        "time.sleep(0.2)"
    )
    # T134: same handshake as the cross-platform test — wait for the record,
    # never a blind sleep (this arm runs on the POSIX CI runners, which are
    # loaded machines).
    parent = (
        "import os,os.path,subprocess,sys,time\n"
        "env = dict(os.environ, PARENT_PGRP=str(os.getpgrp()))\n"
        f"subprocess.Popen([sys.executable, '-c', {child!r}], env=env)\n"
        "end = time.time() + 60\n"
        f"while not os.path.exists({str(record_path)!r}) and time.time() < end:\n"
        "    time.sleep(0.05)\n"
    )
    result = core.run_child_capture(
        [sys.executable, "-c", parent], timeout=HANG_TIMEOUT, return_evidence=True)
    assert result[:3] == (0, False, False), result[:3]
    for _ in range(100):
        if record_path.exists():
            break
        time.sleep(0.01)
    assert record_path.exists()
    pid, session, process_group, parent_group = map(
        int, record_path.read_text(encoding="utf-8").split(","))
    assert session == process_group
    assert session != parent_group
    _wait_until_dead(pid)
    assert not _pid_is_live(pid)


def test_exported_helpers_in_all() -> None:
    expected = {
        "RUN_ID_RE",
        "coerce_path",
        "path_overlap",
        "normalise_real_path",
        "opened_real_path",
        "validate_run_id",
        "reject_duplicate_keys",
        "decode_json_object_closed",
        "read_json_receipt",
        "check_receipt_run_layout",
        "stage_and_publish_receipt",
    }
    assert expected.issubset(set(core.__all__))


def test_stateless_path_and_json_helpers(tmp_path: Path) -> None:
    import pytest

    assert core.coerce_path(str(tmp_path), "bad") == tmp_path
    assert core.coerce_path(tmp_path, "bad") == tmp_path
    with pytest.raises(core.CoreError) as exc:
        core.coerce_path(123, "path_bad")
    assert exc.value.reason == "path_bad"

    child = tmp_path / "a" / "b"
    sibling = tmp_path / "c"
    assert core.path_overlap(tmp_path, child) is True
    assert core.path_overlap(child, tmp_path) is True
    assert core.path_overlap(tmp_path, tmp_path) is True
    assert core.path_overlap(child, sibling) is False

    norm = core.normalise_real_path(str(tmp_path))
    assert norm == core.DirectoryBinding._normalise_path(str(tmp_path))

    sample = tmp_path / "opened.txt"
    sample.write_bytes(b"ok")
    fd = os.open(str(sample), os.O_RDONLY)
    try:
        real = core.opened_real_path(fd)
        assert real is not None
        assert core.normalise_real_path(real) == core.normalise_real_path(str(sample))
    finally:
        os.close(fd)

    assert core.validate_run_id("0123456789abcdef") == "0123456789abcdef"
    with pytest.raises(core.CoreError) as exc:
        core.validate_run_id("not-a-run-id")
    assert exc.value.reason == "run_id_invalid"

    assert core.decode_json_object_closed(b'{"a":1,"b":2}') == {"a": 1, "b": 2}
    with pytest.raises(core.CoreError) as exc:
        core.decode_json_object_closed(b'{"a":1,"a":2}')
    assert exc.value.reason == "receipt_duplicate_key"
    with pytest.raises(core.CoreError) as exc:
        core.decode_json_object_closed(b'{"a":1,"a":2}', duplicate_reason="json_duplicate_key")
    assert exc.value.reason == "json_duplicate_key"
    with pytest.raises(core.CoreError) as exc:
        core.decode_json_object_closed(b"[1,2]", invalid_reason="not_object")
    assert exc.value.reason == "not_object"


def test_read_json_receipt_enforces_reparse_hardlink_and_duplicates(
        tmp_path: Path, monkeypatch) -> None:
    import pytest
    import stat as stat_mod

    receipt = tmp_path / "receipt.json"
    receipt.write_bytes(b'{"ok":true}\n')
    payload, raw = core.read_json_receipt(receipt)
    assert payload == {"ok": True}
    assert raw == b'{"ok":true}\n'

    # Duplicate key rejected.
    dup = tmp_path / "dup.json"
    dup.write_bytes(b'{"ok":true,"ok":false}\n')
    with pytest.raises(core.CoreError) as exc:
        core.read_json_receipt(dup)
    assert exc.value.reason == "receipt_duplicate_key"

    # Simulated Windows FILE_ATTRIBUTE_REPARSE_POINT rejected (including via
    # hwp_semantic_oracle._read_receipt).
    import hwp_semantic_oracle as oracle

    reparse_flag = getattr(stat_mod, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
    real_lstat = Path.lstat

    class FakeReparseStat:
        def __init__(self, inner):
            self._inner = inner
            self.st_mode = inner.st_mode
            self.st_size = inner.st_size
            self.st_nlink = getattr(inner, "st_nlink", 1)
            self.st_file_attributes = reparse_flag

        def __getattr__(self, name):
            return getattr(self._inner, name)

    def fake_lstat(self: Path):
        info = real_lstat(self)
        if self == receipt:
            return FakeReparseStat(info)
        return info

    monkeypatch.setattr(Path, "lstat", fake_lstat)
    with pytest.raises(core.CoreError) as exc:
        core.read_json_receipt(receipt)
    assert exc.value.reason == "receipt_invalid"
    with pytest.raises(oracle.OracleError) as oracle_exc:
        oracle._read_receipt(receipt)
    assert oracle_exc.value.reason == "receipt_invalid"


def test_check_receipt_run_layout_enforces_child_lstat_and_reparse(
        tmp_path: Path, monkeypatch) -> None:
    import pytest
    import stat as stat_mod

    root = tmp_path / "hwp-equation-diagnostic"
    run_id = "0123456789abcdef"
    run_dir = root / run_id
    run_dir.mkdir(parents=True)
    receipt = run_dir / "receipt.json"
    receipt.write_bytes(b'{"ok":true}\n')

    assert core.check_receipt_run_layout(root, run_id) == (run_dir, receipt)

    # Child symlink rejected.
    target = tmp_path / "external.json"
    target.write_bytes(b'{"ok":true}\n')
    receipt.unlink()
    try:
        os.symlink(str(target), str(receipt))
    except OSError:
        pytest.skip("symlinks unavailable")
    with pytest.raises(core.CoreError) as exc:
        core.check_receipt_run_layout(root, run_id)
    assert exc.value.reason == "receipt_layout_invalid"

    # Simulated Windows FILE_ATTRIBUTE_REPARSE_POINT on child receipt rejected.
    receipt.unlink()
    receipt.write_bytes(b'{"ok":true}\n')
    reparse_flag = getattr(stat_mod, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
    real_lstat = Path.lstat

    class FakeReparseStat:
        def __init__(self, inner):
            self._inner = inner
            self.st_mode = inner.st_mode
            self.st_nlink = getattr(inner, "st_nlink", 1)
            self.st_file_attributes = reparse_flag

        def __getattr__(self, name):
            return getattr(self._inner, name)

    def fake_lstat(self: Path):
        info = real_lstat(self)
        if self == receipt:
            return FakeReparseStat(info)
        return info

    monkeypatch.setattr(Path, "lstat", fake_lstat)
    with pytest.raises(core.CoreError) as exc:
        core.check_receipt_run_layout(root, run_id)
    assert exc.value.reason == "receipt_layout_invalid"


def test_stage_and_publish_receipt_preserves_commit_on_cleanup_oserror(
        tmp_path: Path, monkeypatch) -> None:
    import json
    import tempfile

    root = tmp_path / "hwp-diagnostic"
    root.mkdir()
    run_id = "fedcba9876543210"
    resolved = core.prepare_root(root, expected_leaf="hwp-diagnostic")
    guard = core.capture_root_guard(root, resolved)
    payload = {"ok": True, "run": run_id}
    raw = (json.dumps(payload, sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8")

    real_tempdir = tempfile.TemporaryDirectory
    before_calls: list[bool] = []
    final_calls: list[bool] = []

    class FailingCleanup(real_tempdir):
        def __exit__(self, exc_type, exc_value, traceback):
            super().__exit__(exc_type, exc_value, traceback)
            raise OSError("injected cleanup failure")

    monkeypatch.setattr(tempfile, "TemporaryDirectory", FailingCleanup)
    published = core.stage_and_publish_receipt(
        resolved, guard, run_id, payload, raw,
        validate_receipt_fn=lambda path: core.read_json_receipt(
            path, allow_hardlink=True),
        temp_prefix=".test-stage-",
        token_prefix=".test-owner-",
        before_commit_fn=lambda: before_calls.append(True),
        final_commit_fn=lambda: final_calls.append(True),
    )
    assert published == payload
    assert before_calls == [True]
    assert final_calls == [True]
    receipt_path = resolved / run_id / "receipt.json"
    assert receipt_path.read_bytes() == raw
    assert receipt_path.stat().st_nlink == 1

