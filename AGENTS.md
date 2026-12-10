# Agent instructions

To check an edit you made to a document, run
`rigorloom guard BEFORE AFTER` (`.hwpx`, `.txt` or `.md`; or
`python runtime/scripts/cli.py guard BEFORE AFTER` from a checkout). Exit 3
names the paragraphs where a number, date, quotation, negation or direction
word changed; restore those paragraphs instead of arguing with the verdict.

To connect an MCP client (Claude Code, Codex CLI, Cursor, or Claude Desktop),
run `rigorloom mcp setup --client <client> --allow <folder>` and verify with
`rigorloom mcp verify` (see `docs/mcp.md`; the legacy `mcp_server.py` adapter
is deprecated and removed in `0.20`).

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
or generated reports to this repository.
