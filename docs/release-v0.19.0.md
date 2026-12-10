# Release record — v0.19.0

Prepared from `main` @ `2b62e10` (#500) plus the release commit, which bumps
the version to `0.19.0`, promotes the `Unreleased` section of `CHANGELOG.md`,
and updates release documentation. The tag `v0.19.0` is applied after this PR
is reviewed and merged.

## What this release is

v0.19.0 ships the unified document layer, product CLI verbs, and the
single-command MCP server (`rigorloom mcp`) in the installable wheel:

- **Product verbs on `rigorloom`.** Fifteen verbs (`open`, `outline`, `read`,
  `find`, `edit`, `fill`, `new`, `preview`, `check`, `save`, `changes`, `undo`,
  `convert`, `guide`, `mcp`) run from the same registry (`rt_cli_product.py`).
  Edits stay in a draft until `save`, and `undo` restores the replaced bytes.
- **Single-command MCP server.** `rigorloom mcp` (`runtime/scripts/rt_mcp.py`)
  serves 11 document tools (`open`, `read`, `find`, `edit`, `fill`, `new`,
  `preview`, `check`, `save`, `changes`, `guide`) over stdio (MCP 2025-06-18),
  confined to client roots plus `--allow` folders, with MCP elicitation before
  overwriting an existing file. Setup and rules are documented in
  [docs/mcp.md](mcp.md).
- **Korean amount and swapped-number checks.** `rigorloom guard` and
  `rigorloom check` read Korean amounts with magnitude and unit and flag
  numbers that traded places.
- **Rich document editing ops.** Character/paragraph shapes, styles, table
  merging/styling/formulas, page setup, columns, headers/footers, notes,
  bookmarks/hyperlinks/TOC, memos, pictures, shapes, and charts when the
  optional HWP engine is present.
- **Browser workspace refinements.** Mixed-colour inline cell editing,
  label-top cell filling, and narrow-window touch targets.

The full list of entries is in the v0.19.0 section of
[CHANGELOG.md](../CHANGELOG.md).

## Wheel verification

Built from the release tree with `python3 -m pip wheel --no-deps --no-build-isolation .`
and installed into a clean virtual environment:

- Package metadata reports `rigorloom 0.19.0`.
- `rigorloom mcp --help` and all 15 verbs in `PRODUCT_VERBS` are exposed by the
  installed `rigorloom` entry point.
- `rigorloom mcp` responds to `initialize`, `notifications/initialized`, and
  `tools/list` with all 11 document tools.

## Privacy status

`python3 pipeline/scripts/privacy_scan.py .` exits 0 with `HARD=0`. No user
document, licensed Hancom font, or private engine source is in the tree.

## Known limits

- The HWP engine adapter is optional. The engine itself is private and not part
  of this repository; without it, Rigorloom uses its own minimal HWPX path.
- `style check` rules are notices for a person to read. They have false alarms
  on careful human writing and do not cover every document type equally.
- The legacy MCP adapter script is deprecated in favour of `rigorloom mcp`
  (`runtime/scripts/rt_mcp.py`) and is scheduled for removal in `0.20`.
- The native desktop shell under `desktop/src-tauri/` remains pre-alpha.
