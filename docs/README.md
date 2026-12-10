# Docs index

## Operating the pipeline

- [golden-path.md](golden-path.md) — full clone-to-graded-artifact
  walkthrough using the Hancom-free `hwpx` backend.
- [pipeline-master-v0.6.md](pipeline-master-v0.6.md) — the stage graph and
  gate contract; read this before operating a workspace.
- [autonomous-orchestration.md](autonomous-orchestration.md) — running the
  pipeline unattended.
- [migration.md](migration.md) — upgrading a workspace across pipeline
  versions.
- [troubleshooting.md](troubleshooting.md) and
  [trouble-table.md](trouble-table.md) — indexed troubleshooting entries.

## Architecture and design

- [architecture.md](architecture.md) — system architecture.
- [support-matrix.md](support-matrix.md) — per-capability status with
  evidence pointers (generated; do not edit by hand).
- [capability-matrix.md](capability-matrix.md) — module-chain aliases
  and OS ceilings (generated).
- [design-decisions.md](design-decisions.md) — rationale for key
  architectural choices.
- [gate-calibration.md](gate-calibration.md) — gate threshold reasoning.

## Authoring and style

- [report-method.md](report-method.md) — the report-writing method the
  pipeline drives.
- [humanization.md](humanization.md) — the Stage 4 humanization contract.
- [style-rules.md](style-rules.md) — prose and figure style rules enforced
  by the content-audit checkers.

## Extension and installation

- [korean-style-rules.md](korean-style-rules.md) — `rigorloom style check`,
  its versioned Korean phrasing rules, and what a notice means.
- [guard-block-diff.md](guard-block-diff.md) — `rigorloom guard --mode block-diff`,
  the side-by-side edited-paragraph diff format, rules, and exit codes.
- [extensions.md](extensions.md) — receipt-backed, data-only local
  knowledge packs and their resolution precedence.
- [hwp-engine-adapter.md](hwp-engine-adapter.md) — the optional adapter for a
  separately installed HWP engine, and what is refused without it.
- [demo-gongmun.md](demo-gongmun.md) — `rigorloom demo gongmun`, the
  end-to-end 기안문 demo: flags, exit codes and what each artifact holds.
- [web-ui.md](web-ui.md) — `rigorloom ui`, the local browser workspace: how
  to run it, its loopback token model, plan-bound approval and `APPROVALS.md`.
- [mcp.md](mcp.md) — `rigorloom mcp` and `rigorloom mcp setup`: connecting
  Claude Code, Codex CLI, Cursor, and Claude Desktop, root confinement, and
  migrating from deprecated `mcp_server.py`.
- [skills-install.md](skills-install.md) — installing this pipeline as a
  Claude-style skill directory via `sync_local`.
- [archive-policy.md](archive-policy.md) — what gets archived vs. kept
  canonical, and when.

## Releases

- [release-v0.18.0.md](release-v0.18.0.md) — v0.18.0 release record:
  bundle hashes, CI counts on the release commit, known limits.
- [release-v0.17.0.md](release-v0.17.0.md) — v0.17.0 evidence record:
  bundle hashes, validation ledger, honest limits.
- [release-v0.16.0.md](release-v0.16.0.md) — v0.16.0 release record:
  bundle inventory, suite matrix, capability boundaries.
- [lessons-learned.md](lessons-learned.md) — operational knowledge
  distilled from previous runs.

## Research

[research/](research/) holds point-in-time investigations that feed
plans, not living documentation:

- [research/variant-audit.md](research/variant-audit.md) — the Phase 0.C
  variant-audit decision matrix and hybrid gate-architecture verdict.
- [research/skill-efficiency-gen5.md](research/skill-efficiency-gen5.md) —
  authoring research for 5-gen models.
- [research/linux-hwp-edit.md](research/linux-hwp-edit.md) — Linux
  HWP/HWPX tooling research behind the v0.15 renderer-certification work.
- [research/xc1-conversion-bench.md](research/xc1-conversion-bench.md) —
  HWP→HWPX conversion bench (10/10 on official corpus).

## Archive

[archive/](archive/) holds retired plans ([archive/plans/](archive/plans/), one
doc per hardening or feature wave) and legacy design docs
([archive/legacy/](archive/legacy/)); see [archive/README.md](archive/README.md)
for the index. These are point-in-time records, not living documentation; for
current behavior, prefer the operating docs above and
[CHANGELOG.md](../CHANGELOG.md).
