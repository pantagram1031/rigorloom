# Agent instructions

## Product CLI

Run `rigorloom <verb> ...` (or `python runtime/scripts/cli.py <verb> ...` from a checkout).
Edits stay in a draft until `save`; pass `--json` on any product verb for machine-readable output.

- **Verbs**: `open`, `outline`, `read`, `find`, `edit`, `fill`, `new`, `preview`, `check`, `save`, `changes`, `undo`, `convert`, `guide`, `mcp`
- **Op reference**: run `rigorloom guide` to list installed topics, and `rigorloom guide ops` for every `edit` op's fields and examples.
- **Fact-preservation guard**: run `rigorloom guard BEFORE AFTER` (`.hwpx`, `.txt`, or `.md`). Exit 3 names paragraphs where a number, date, quotation, negation, or direction word changed; restore those paragraphs instead of arguing with the verdict.

## MCP server

Run `rigorloom mcp [--allow DIR]...` to start the stdio MCP server exposing the same product tools.
Stdout is reserved for JSON-RPC frames; logs go to stderr.

## Engine configuration (`RIGORLOOM_HWP_ENGINE`)

When running from a checkout without an installed `hwp-engine` package, point `RIGORLOOM_HWP_ENGINE` to a local `hwp-engine` directory containing `kit_api.py` (`rt_doc.py`, `rt_kit.py`).
Without it, `.hwp` binary conversion, page layout/preview, and engine-backed `edit` ops are unavailable (only built-in `.hwpx` fallback ops run).

## Privacy and repo hygiene

Do not commit workspaces, private forms, credentials, personal style profiles,
or generated reports to this repository. Before review, run
`python pipeline/scripts/privacy_scan.py .` locally and require exit code 0
(0 HARD findings; the sha256-pinned corpus allowlist at
`tests/corpus/forms/manifest.json` is auto-detected).

## Local desktop native checks (Windows)

To match `.github/workflows/desktop-native.yml` locally on Windows:

1. Build the embedded desktop frontend:
   `npm ci --prefix desktop && npm --prefix desktop run build`
2. Create the sidecar placeholder required by `cargo check` / `cargo test`:
   `mkdir -p desktop/src-tauri/resources/rigorloomd && echo "placeholder for cargo check" > desktop/src-tauri/resources/rigorloomd/README.txt`
3. Run locked Cargo checks in `desktop/src-tauri`:
   `cargo check --locked` and `cargo test --locked`

Remove `desktop/src-tauri/resources/rigorloomd/README.txt` after local runs (or
keep it untracked) because `desktop/src-tauri/tauri.conf.json` bundles
`resources/rigorloomd/**/*` during packaging.

## Local wheel build and distribution check

Before releasing or changing packaging metadata in `pyproject.toml`, verify the
Python distribution contract and build the wheel and source archive locally
(requires `build`, `pytest`, and `setuptools>=70.1`, or `setuptools` plus
`wheel`):

```bash
python -m pytest -q tests/test_cli_distribution.py
python -m build --sdist --wheel --no-isolation --outdir dist
```

`dist/` is gitignored and should contain one `.whl` file and one `.tar.gz`
source archive.

## Legacy pipeline workflow (`pipeline_ctl.py`)

Only needed when operating a legacy staged report workspace (see `docs/pipeline-master-v0.6.md`).
Before legacy product planning or orchestration, read
`docs/archive/plans/rigorloom-master-execution-plan.md` (its status is authoritative for
whether execution is active; the plan itself does not grant an assignment or resume a pause).

1. Run `python modules/report/scripts/pipeline_ctl.py resume <absolute-workspace>`.
2. Open the returned stage playbook under `modules/report/references/playbooks/`.
3. Read `NEXT_TASK.md` and `WORKSPACE_INDEX.md`.
4. Put drafts, downloads, logs, and experiments in the active
   `work/stage-<id>/scratch/` directory.
5. Publish only canonical outputs declared in
   `modules/report/references/workspace_layout.json`.
6. Resolve gates through `pipeline_ctl.py`; never edit PIPELINE.md state by hand.
7. After a transition, read the regenerated `NEXT_TASK.md` or
   `.pipeline/handoff.json` before beginning another task.

Provider rule: assign roles by capability (`high-reasoning`, `research`,
`vision`, `mechanical`, `independent-review`), not by vendor name. If a listed
backend is unavailable, select an equivalent backend and record it in events.
