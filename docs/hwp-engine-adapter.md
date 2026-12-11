# The optional HWP engine

Rigorloom edits `.hwpx` forms on its own. A separate HWP engine, installed on
its own and not part of this repository, can do more: read and convert `.hwp`
binaries, build documents from a blank form, lay out pages the way Hancom does,
and write PDFs with a text layer. Rigorloom can call it when it is there and
works the same as before when it is not.

This is the first step. Today the adapter can find the engine, call it and
report what it said. Routing runtime plans through the engine is a later piece
of work.

## Turning it on

Rigorloom discovers the engine in three steps (shared by `rt_kit` and `rt_doc`):

1. **`RIGORLOOM_HWP_ENGINE`** — if set, points at a local checkout directory
   holding `kit_api.py` and takes precedence over automatic discovery.
2. **Host `pip` install** — `importlib.util.find_spec("hwp_engine")` in the
   current interpreter (no `RIGORLOOM_HWP_ENGINE` needed when `hwp-engine` is
   installed with `pip`).
3. **Separate virtual environment (`RIGORLOOM_CHILD_PYTHON`)** — when
   `RIGORLOOM_CHILD_PYTHON` points at a different Python interpreter, Rigorloom
   runs a bounded `find_spec("hwp_engine")` probe in that interpreter and runs
   `kit_api.py` under it.

Check the active setup with:

```sh
# With a pip-installed hwp-engine (no env var needed), or a local checkout:
export RIGORLOOM_HWP_ENGINE=/path/to/engine
rigorloom engine          # exit 0 when the engine is available, 3 when it is not
```

Exit code 3 is the CLI's general "refused" code. The CLI has no separate
code for a missing environment piece (4 is reserved for internal errors), so a
missing optional engine is reported as a refusal with the reason in the JSON.
`rigorloom capabilities` also reports the same thing under `hwpEngine`
(`available`, `reason`, and the variable name) without starting the engine or
leaking local filesystem paths.

Rigorloom never imports `hwp_engine` into the host process. Each call runs
`kit_api.py` as a separate process under `RIGORLOOM_CHILD_PYTHON` (or
`sys.executable`) in your working directory, so relative paths mean what you
meant, and a crash in the engine comes back as a refusal. Both `rt_kit.call`
and `rt_doc` populate `HNC_EQN_PATH` via `setdefault` with Rigorloom's `eqn.py`
converter so LaTeX equations work with `pip`-installed engines, while keeping
any user-supplied `HNC_EQN_PATH` override intact.

## What you cannot do without it

When the engine is absent, every adapter call returns
`{"ok": false, "error": {"code": "capability_unavailable", "reason": ...}}`.
The reasons say what the built-in path cannot do:

| Engine function | Reason without the engine | What that means |
|---|---|---|
| `to_hwpx` | `hwp_binary_unsupported` | `.hwp` files cannot be converted, read or edited on Linux |
| `build` | `structural_build_unsupported` | no new paragraphs, tables or sections from a blank form |
| `edit` | `structural_edit_unsupported` | no inserting or restyling paragraphs, tables, equations, pictures |
| `pages` | `page_layout_unavailable` | Hancom-equivalent line and page breaks cannot be predicted |
| `pdf` | `text_pdf_unavailable` | no PDF with a text layer; the built-in renderer gives uncertified PNGs |
| `fill` | `engine_fill_unavailable` | filling stays within the built-in preedit operations |
| `analyze`, `features_used` | `engine_analysis_unavailable`, `feature_scan_unavailable` | the built-in form profile is used |
| `check_form`, `save`, `features` | `engine_form_check_unavailable`, `engine_save_unavailable`, `engine_features_unavailable` | the built-in rules and writer are used |

Other reasons come from a present engine: `engine_path_missing`,
`engine_timeout`, `engine_not_runnable`, `engine_contract_violation`,
`engine_result_too_large`, and `engine_refused`. For a refusal from the engine
only its error code is kept (`error.engine.code`). Engine error messages and
stderr can quote file paths or document text, so they are printed to your
terminal's stderr and never put into a result that might be stored or shared.
This applies to engine errors and diagnostics. A successful engine answer is
passed through whole, so it can contain paths you supplied in the arguments.

## What never goes into this repository

The engine's source, its fonts, and any documents used to test it. The adapter
is the only part that lives here: `runtime/scripts/rt_kit.py` and
`tests/test_kit_adapter.py`.
