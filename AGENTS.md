# Agent instructions

To check an edit you made to a document, run
`rigorloom guard BEFORE AFTER` (`.hwpx`, `.txt` or `.md`; or
`python runtime/scripts/cli.py guard BEFORE AFTER` from a checkout). Exit 3
names the paragraphs where a number, date, quotation, negation or direction
word changed; restore those paragraphs instead of arguing with the verdict.

Before product planning or orchestration, read
`docs/archive/plans/rigorloom-master-execution-plan.md`. Its current status is authoritative for
whether execution is active; the plan itself does not grant an assignment or resume a pause.

Read `docs/pipeline-master-v0.6.md` before operating a workspace.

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

Do not commit workspaces, private forms, credentials, personal style profiles,
or generated reports to this repository. Before review, run
`python pipeline/scripts/privacy_scan.py .` locally and require exit code 0
(0 HARD findings; the sha256-pinned corpus allowlist at
`tests/corpus/forms/manifest.json` is auto-detected).

## Render corpus CI gate

To run the blocking corpus scoreboard and feature-block regression gate locally
(matches `ubuntu-latest` CI):

```bash
python engine/scripts/render_ci_gate.py --out /tmp/render-ci-gate
```

After an intentional renderer or layout improvement, refresh the committed floor
thresholds in `tests/corpus/render-cert/floors.json` and commit the diff in the
same PR:

```bash
python engine/scripts/render_ci_gate.py --update-floors
```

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
