"""End-to-end Playwright coverage for the v2 History pane and Compare/Details drawer."""

from __future__ import annotations

import os
from pathlib import Path
from zipfile import ZipFile

import pytest

from test_ui_playwright import _assert_principles
from test_ui_playwright_v1 import _confirmation_token, _rpc_post
from test_ui_wp3_canvas import _open_sample, browser, canvas_bundle, expect, server
from test_ui_wp4_panel import _confirm_ticks, _propose, _session_id


def _apply_ops_via_rpc(server, session_id: str, ops: list[dict], *, base_run_id: str | None = None) -> dict:
    params: dict = {"sessionId": session_id, "backend": "preedit", "ops": ops}
    if base_run_id is not None:
        params["baseRunId"] = base_run_id
    proposed = _rpc_post(server.url, server.token, "plan/propose", params)
    assert proposed["ok"], proposed
    plan = proposed["result"]["plan"]
    req = _rpc_post(server.url, server.token, "approval/request", {"planId": plan["planId"]})
    assert req["ok"], req
    approval = req["result"]["approval"]
    approved = _rpc_post(
        server.url,
        server.token,
        "approval/resolve",
        {
            "approvalId": approval["approvalId"],
            "planId": plan["planId"],
            "planHash": plan["planHash"],
            "decision": "approved",
            "approver": "history-e2e",
            "confirmationToken": _confirmation_token(server.url, server.token, session_id, plan),
        },
    )
    assert approved["ok"], approved
    applied = _rpc_post(
        server.url,
        server.token,
        "plan/apply",
        {"planId": plan["planId"], "approvalId": approval["approvalId"]},
    )
    assert applied["ok"], applied
    return applied["result"]["candidate"]


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_history_pane_compare_details_export_and_restore(browser, server, tmp_path, theme):
    screenshot_dir = os.environ.get("HISTORY_SCREENSHOT_DIR")

    with browser.new_page(viewport={"width": 1440, "height": 900}, color_scheme=theme) as page:
        _open_sample(page, server)
        sid = _session_id(page)

        # Create Revision 1 through the real approval flow.
        _propose(server, sid, [("rev1-op", 5, "담당관 확인")])
        page.get_by_test_id("change-summary-1").click(timeout=20_000)
        page.keyboard.press("y")
        expect(page.get_by_test_id("approve")).to_be_enabled(timeout=20_000)
        page.get_by_test_id("approve").click()
        _confirm_ticks(page)
        page.get_by_test_id("approve-confirm").click()
        expect(page.get_by_test_id("applied-footer")).to_be_visible(timeout=30_000)

        # Switch to History tab.
        page.keyboard.press("Alt+5")
        expect(page.get_by_test_id("history-pane")).to_be_visible(timeout=15_000)
        expect(page.get_by_test_id("history-row-1")).to_be_visible(timeout=15_000)
        expect(page.get_by_test_id("history-row-source")).to_be_visible()
        _assert_principles(page, f"history pane ({theme})")

        # Open Compare drawer and verify diff + principles.
        page.get_by_test_id("history-compare-1").click()
        drawer = page.get_by_test_id("history-drawer")
        expect(drawer).to_be_visible(timeout=15_000)
        expect(page.get_by_test_id("history-drawer-receipt-status")).to_be_visible(timeout=15_000)
        expect(page.get_by_test_id("history-compare-base")).to_be_visible()
        expect(page.get_by_test_id("history-compare-target")).to_be_visible()
        page.wait_for_timeout(500)
        _assert_principles(page, f"history compare drawer ({theme})")

        if screenshot_dir:
            page.screenshot(path=str(Path(screenshot_dir) / f"history-compare-{theme}.png"))

        # Switch to Details mode inside the drawer.
        drawer.get_by_role("radio").nth(1).click()
        page.wait_for_timeout(400)
        expect(page.get_by_test_id("history-drawer-receipt-status")).to_be_visible()
        _assert_principles(page, f"history details drawer ({theme})")

        if screenshot_dir and theme == "light":
            page.screenshot(path=str(Path(screenshot_dir) / "history-details-light.png"))

        # Escape dismisses the drawer cleanly.
        page.keyboard.press("Escape")
        expect(drawer).to_have_count(0, timeout=10_000)

        # Export triggers a verified .hwpx download.
        with page.expect_download(timeout=20_000) as dl_info:
            page.get_by_test_id("history-export-1").click()
        dl = dl_info.value
        assert dl.suggested_filename.endswith(".hwpx"), dl.suggested_filename
        dl_path = tmp_path / f"exported-{theme}.hwpx"
        dl.save_as(str(dl_path))
        with ZipFile(dl_path) as zf:
            assert "Contents/section0.xml" in zf.namelist()

        # Restore proposes an undo plan and switches to the Changes tab.
        page.get_by_test_id("history-restore-1").click()
        expect(page.get_by_test_id("changes-pane")).to_be_visible(timeout=15_000)
        expect(page.get_by_test_id("change-row-1")).to_be_visible(timeout=15_000)


def test_history_pane_noninvertible_delete_guides_offers_previous_export(browser, server, tmp_path):
    with browser.new_page(viewport={"width": 1440, "height": 900}, color_scheme="light") as page:
        _open_sample(page, server)
        sid = _session_id(page)

        # Revision 1: normal invertible cell edit.
        cand1 = _apply_ops_via_rpc(
            server,
            sid,
            [{"opId": "rev1-fill", "kind": "fill_cell", "table": 0, "row": 5, "col": 1, "text": "담당관"}],
        )

        # Revision 2: non-invertible delete_guides step on top of Revision 1.
        _apply_ops_via_rpc(
            server,
            sid,
            [{"opId": "rev2-del-guides", "kind": "delete_guides", "color": "#0000FF"}],
            base_run_id=cand1["runId"],
        )

        # Switch to History tab; wait for Revision 2 receipt to load.
        page.keyboard.press("Alt+5")
        expect(page.get_by_test_id("history-pane")).to_be_visible(timeout=15_000)
        expect(page.get_by_test_id("history-row-2")).to_be_visible(timeout=15_000)
        expect(page.get_by_test_id("history-noninvertible-2")).to_be_visible(timeout=15_000)
        expect(page.get_by_test_id("history-restore-2")).to_be_disabled()
        expect(page.get_by_test_id("history-export-prev-2")).to_be_visible()
        _assert_principles(page, "history pane noninvertible")

        # Exporting the previous revision from Revision 2 downloads a valid .hwpx.
        with page.expect_download(timeout=20_000) as dl_info:
            page.get_by_test_id("history-export-prev-2").click()
        dl = dl_info.value
        assert dl.suggested_filename.endswith(".hwpx"), dl.suggested_filename
        dl_path = tmp_path / "exported-prev.hwpx"
        dl.save_as(str(dl_path))
        with ZipFile(dl_path) as zf:
            assert "Contents/section0.xml" in zf.namelist()
