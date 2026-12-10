# -*- coding: utf-8 -*-
"""Regression, parity, and isolation tests for the content-hashed profile cache
and fast-path region reader.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from collections import OrderedDict
from pathlib import Path

import pytest

from _runtime_client import runtime_scripts_on_path

runtime_scripts_on_path()

import rt_codes  # noqa: E402
import rt_engine  # noqa: E402
import rt_session  # noqa: E402
from rt_core import RuntimeCore  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[1]
FORM_INSPECT = REPO_ROOT / "engine" / "scripts" / "form_inspect.py"
KSTARTUP_FORM = (
    REPO_ROOT / "tests" / "corpus" / "forms" / "converted"
    / "kstartup-jiwon-sincheongseo-saeopgyehoekseo.hwpx"
)
SAEOPJA_FORM = (
    REPO_ROOT / "tests" / "corpus" / "forms" / "converted"
    / "saeopja-deungnok-sinchengseo.hwpx"
)


def _track_form_inspect_spawns(monkeypatch):
    """Spy on rt_engine.run_child to record every form_inspect.py invocation."""
    spawns: list[list[str]] = []
    orig_run_child = rt_engine.run_child

    def spy(argv, *args, **kwargs):
        if any("form_inspect.py" in str(a) for a in argv):
            spawns.append([str(a) for a in argv])
        return orig_run_child(argv, *args, **kwargs)

    monkeypatch.setattr(rt_engine, "run_child", spy)
    return spawns


def test_chunked_read_region_spawns_at_most_two_subprocesses_for_large_form(
    tmp_path, monkeypatch
):
    """Regression test: opening a 400+ cell form and reading all cells in 40-cell
    chunks must spawn at most 1 base and 1 fast-path form_inspect subprocess.
    """
    spawns = _track_form_inspect_spawns(monkeypatch)
    core = RuntimeCore(tmp_path / "rt")
    form_copy = tmp_path / SAEOPJA_FORM.name
    shutil.copyfile(SAEOPJA_FORM, form_copy)

    session_id = core.open_path(str(form_copy))["sessionId"]
    inspect = core.document_inspect(session_id)
    wanted = [
        {"table": t["index"], "row": c["addr"]["row"], "col": c["addr"]["col"]}
        for t in inspect["graph"]["tables"]
        for c in t["cells"]
    ]
    assert len(wanted) >= 400, f"expected >= 400 cells, got {len(wanted)}"

    collected = []
    chunks = 0
    for i in range(0, len(wanted), 40):
        res = core.document_read_region(session_id, wanted[i:i + 40])
        collected.extend(res["regions"])
        chunks += 1

    assert chunks >= 10
    assert len(collected) == len(wanted)
    assert len(spawns) == 2, (
        f"expected at most 1 base + 1 regions-only spawn across {chunks} chunks, "
        f"got {len(spawns)}: {spawns}"
    )
    assert "--regions-only" not in spawns[0]
    assert "--regions-only" in spawns[1]
    assert "--all-cells" in spawns[1]

    # Warm re-reads across inspect, readRegion, pageGeometry, plan/validate,
    # and candidate/compare must hit the cache with zero new spawns.
    spawns.clear()
    core.document_inspect(session_id)
    for i in range(0, len(wanted), 40):
        core.document_read_region(session_id, wanted[i:i + 40])
    core.document_page_geometry(session_id, page=0)
    plan_res = core.plan_propose(
        session_id,
        "preedit",
        [{"opId": "op-1", "kind": "fill_cell", "table": 0, "row": 0, "col": 0,
          "text": "test"}],
        "tester",
    )
    core.plan_validate(plan_res["plan"]["planId"])
    assert spawns == [], f"expected 0 warm spawns, got {len(spawns)}: {spawns}"


def test_disk_profile_cache_reused_across_runtime_instances(tmp_path, monkeypatch):
    """A fresh RuntimeCore pointing at the same root reuses the content-hashed
    on-disk base profile without spawning form_inspect.py.
    """
    spawns = _track_form_inspect_spawns(monkeypatch)
    root = tmp_path / "rt"
    form_copy = tmp_path / KSTARTUP_FORM.name
    shutil.copyfile(KSTARTUP_FORM, form_copy)

    core1 = RuntimeCore(root)
    session_id = core1.open_path(str(form_copy))["sessionId"]
    first = core1.document_inspect(session_id)
    assert len(spawns) == 1

    spawns.clear()
    core2 = RuntimeCore(root)
    second = core2.document_inspect(session_id)
    assert spawns == [], f"expected 0 spawns on disk cache hit, got {spawns}"
    assert second == first


def test_read_region_parity_with_legacy_full_profile(tmp_path):
    """Fast-path cached document/readRegion output must match the legacy
    form_inspect.py full-analysis output byte-for-byte for cells and PARA:N.
    """
    core = RuntimeCore(tmp_path / "rt")
    form_copy = tmp_path / KSTARTUP_FORM.name
    shutil.copyfile(KSTARTUP_FORM, form_copy)
    session_id = core.open_path(str(form_copy))["sessionId"]
    session = core.store.get(session_id)
    inspect = core.document_inspect(session_id)

    # Pick a diverse sample of table cells (spanning multiple tables) + PARA:N.
    sample_cells = [
        {"table": t["index"], "row": c["addr"]["row"], "col": c["addr"]["col"]}
        for t in inspect["graph"]["tables"]
        for c in t["cells"][:5]
    ][:25]
    sample_paras = [{"atPara": 0}, {"atPara": 1}, {"atPara": 2}]
    sample_regions = sample_cells + sample_paras

    # Fast-path cached readRegion
    fast_res = core.document_read_region(session_id, sample_regions)

    # Legacy uncached full_text profile via load_profile(..., full_text=specs)
    specs = core._region_specs(sample_regions)
    legacy_profile = rt_session.load_profile(
        core.tools, session, tag="legacy-parity", full_text=specs
    )
    legacy_res = rt_session.bound_region_result({
        "sessionId": session.id,
        "documentHash": legacy_profile.get("form_hash"),
        "subject": {"kind": "session_source", "sha256": session.meta["sourceSha256"]},
        "regions": rt_session.region_runs_with_faces(legacy_profile),
    })

    assert fast_res == legacy_res
    assert json.dumps(fast_res, sort_keys=True, ensure_ascii=False) == json.dumps(
        legacy_res, sort_keys=True, ensure_ascii=False
    )


def test_candidate_compare_hits_region_cache_and_verifies_receipt_first(
    tmp_path, monkeypatch
):
    """candidate_compare reuses cached regions for unchanged digests, and
    tampering with a candidate artifact is refused by receipt verification
    before any cache lookup can serve stale data.
    """
    spawns = _track_form_inspect_spawns(monkeypatch)
    core = RuntimeCore(tmp_path / "rt")
    form_copy = tmp_path / KSTARTUP_FORM.name
    shutil.copyfile(KSTARTUP_FORM, form_copy)

    session_id = core.open_path(str(form_copy))["sessionId"]
    inspect = core.document_inspect(session_id)
    # Find a safe fill_target cell to edit
    target_cell = None
    for t in inspect["graph"]["tables"]:
        for c in t["cells"]:
            if c.get("classification") == "fill_target":
                target_cell = (t["index"], c["addr"]["row"], c["addr"]["col"])
                break
        if target_cell:
            break
    assert target_cell is not None
    tbl, row, col = target_cell

    # Read source cell to warm source region cache
    src_region = core.document_read_region(
        session_id, [{"table": tbl, "row": row, "col": col}]
    )
    assert len(src_region["regions"]) == 1

    # Propose, approve, apply to create a published candidate
    proposed = core.plan_propose(
        session_id,
        "preedit",
        [{"opId": "op-1", "kind": "fill_cell", "table": tbl, "row": row, "col": col,
          "text": "캐시 검증 값"}],
        "tester",
    )
    plan_id = proposed["plan"]["planId"]
    plan_hash = proposed["plan"]["planHash"]
    approval = core.approval_request(plan_id, "tester")
    approval_id = approval["approval"]["approvalId"]
    core.approval_resolve(approval_id, plan_id, plan_hash, "approved", "tester")
    applied = core.plan_apply(plan_id, approval_id)
    run_id = applied["candidate"]["runId"]

    # Read candidate region to warm candidate region cache
    cand_region = core.document_read_region(
        session_id, [{"table": tbl, "row": row, "col": col}], run_id=run_id
    )
    assert cand_region["subject"]["kind"] == "candidate"
    assert cand_region["subject"]["runId"] == run_id

    # Now candidate/compare on the already-cached digests must spawn 0 subprocesses
    spawns.clear()
    cmp_res = core.candidate_compare(
        session_id, run_id, regions=[{"table": tbl, "row": row, "col": col}]
    )
    assert spawns == [], f"expected 0 spawns on cached compare, got {spawns}"
    assert cmp_res["regionsCompared"] == 1
    assert cmp_res["regionsEqual"] is False

    # Tamper with candidate artifact bytes on disk: receipt verification must
    # refuse BEFORE cache lookup returns stale cached data.
    session = core.store.get(session_id)
    receipt = core.receipt_read(session_id, run_id)["receipt"]
    cand_path = session.candidates_dir / run_id / receipt["candidate"]["path"]
    cand_path.write_bytes(cand_path.read_bytes() + b"\x00")

    with pytest.raises(rt_codes.RpcError) as exc_info:
        core.document_read_region(
            session_id, [{"table": tbl, "row": row, "col": col}], run_id=run_id
        )
    assert exc_info.value.code != "region_too_large"


def test_region_too_large_and_invalid_addresses_preserve_error_contracts(
    tmp_path, monkeypatch
):
    """Oversized batches still raise region_too_large and invalid coordinates
    still fail with backend_refused.
    """
    core = RuntimeCore(tmp_path / "rt")
    form_copy = tmp_path / SAEOPJA_FORM.name
    shutil.copyfile(SAEOPJA_FORM, form_copy)
    session_id = core.open_path(str(form_copy))["sessionId"]
    inspect = core.document_inspect(session_id)
    all_cells = [
        {"table": t["index"], "row": c["addr"]["row"], "col": c["addr"]["col"]}
        for t in inspect["graph"]["tables"]
        for c in t["cells"]
    ]

    # Requesting all 784 cells at once exceeds 256 KiB -> region_too_large
    with pytest.raises(rt_codes.RpcError) as exc_info:
        core.document_read_region(session_id, all_cells)
    assert exc_info.value.code == "region_too_large"

    # Invalid table/cell coordinate -> backend_refused
    with pytest.raises(rt_codes.RpcError) as bad_cell:
        core.document_read_region(session_id, [{"table": 99, "row": 0, "col": 0}])
    assert bad_cell.value.code == "backend_refused"

    # Out-of-range PARA:N -> backend_refused
    with pytest.raises(rt_codes.RpcError) as bad_para:
        core.document_read_region(session_id, [{"atPara": 999999}])
    assert bad_para.value.code == "backend_refused"


def test_lru_cache_caps_evict_oldest_entries():
    cache: OrderedDict[str, int] = OrderedDict()
    for i in range(5):
        rt_session._lru_put(cache, f"k{i}", i, max_entries=3)
    assert list(cache.keys()) == ["k2", "k3", "k4"]
    assert rt_session._lru_get(cache, "k2") == 2
    rt_session._lru_put(cache, "k5", 5, max_entries=3)
    assert list(cache.keys()) == ["k4", "k2", "k5"]


def test_form_inspect_structure_only_and_flag_guards(tmp_path):
    """Omitting --full-text preserves the structure-only contract, and invalid
    --regions-only / --all-cells flag combinations exit 2.
    """
    out = tmp_path / "profile.json"
    proc = subprocess.run(
        [sys.executable, str(FORM_INSPECT), str(KSTARTUP_FORM), "--out", str(out)],
        capture_output=True, text=True, encoding="utf-8",
    )
    assert proc.returncode == 0
    payload = json.loads(out.read_text(encoding="utf-8"))
    assert "full_text" not in payload

    # --all-cells without --regions-only must fail
    bad1 = subprocess.run(
        [sys.executable, str(FORM_INSPECT), str(KSTARTUP_FORM), "--all-cells"],
        capture_output=True, text=True, encoding="utf-8",
    )
    assert bad1.returncode == 2

    # --regions-only without --full-text or --all-cells must fail
    bad2 = subprocess.run(
        [sys.executable, str(FORM_INSPECT), str(KSTARTUP_FORM), "--regions-only"],
        capture_output=True, text=True, encoding="utf-8",
    )
    assert bad2.returncode == 2

    # --regions-only with --baseline must fail
    bad3 = subprocess.run(
        [sys.executable, str(FORM_INSPECT), str(KSTARTUP_FORM),
         "--regions-only", "--all-cells", "--baseline", str(tmp_path / "b.json")],
        capture_output=True, text=True, encoding="utf-8",
    )
    assert bad3.returncode == 2
