# Contributing to Rigorloom

Contributions are welcome. This document covers dev setup, the review
discipline this repo follows, and what a PR is expected to include.

## Dev setup

```sh
git clone https://github.com/pantagram1031/rigorloom.git
cd rigorloom
python3 scripts/bootstrap.py
python -m pytest -q
```

`bootstrap.py` uses only the standard library and proves a fresh clone is
wired correctly (interpreter check, private profile, end-to-end smoke test).
No Hancom, no Windows, and no model account needed. Optional extras
(`docx`, `engine`, `hwp`) cover optional backends (`docx` and `hwp` status are
listed at the end of `bootstrap.py`'s output); install only what you need for
the area you're changing.

## Where to start

If you're not sure where a change belongs, [docs/golden-path.md](docs/golden-path.md)
walks through the full pipeline and [docs/architecture.md](docs/architecture.md)
explains the separation of concerns. The issue templates under
[`.github/ISSUE_TEMPLATE/`](.github/ISSUE_TEMPLATE/) are the best place to
propose work.

## Review discipline

This repo treats its gates as the product, not scaffolding around it. That
shapes how changes get reviewed:

- **Adversarial review before merge.** Changes to gates, checkers, or the
  stage machine are expected to be reviewed looking for ways the new logic
  could be bypassed, fail open, or produce a false pass — not just whether it
  works on the happy path. Several changelog entries exist specifically
  because an adversarial pass found a fail-open or false-block bug after the
  initial implementation (see [CHANGELOG.md](CHANGELOG.md)).
- **Deterministic-gate philosophy.** Every gate in this pipeline is expected
  to resolve one of three ways:
  - A **provable break** (a fabricated citation, a mutated form, a missing
    required file) is **HARD** — it fails the gate, unconditionally.
  - An **uncertain** case (a reference that can't be verified offline, a
    render path with unmeasured fidelity) is **WARN** or an explicit,
    logged exception — never silently accepted as if it were verified.
  - Nothing passes silently. A gate's verdict is always visible in its
    output (exit code, JSON verdict, or both), never inferred from the
    absence of an error.
- **A false-blocking gate is worse than none.** A gate that HARD-fails valid
  work erodes trust and gets bypassed or disabled — which is worse than not
  having the check at all. If you're adding or tightening a HARD condition,
  show it doesn't fire on legitimate content (a test fixture, an existing
  workspace, or both), not just that it fires on the bad case it targets.

## PR expectations

- **Tests for every fix.** A bug fix without a regression test that would
  have caught it is not considered complete. New checkers or gate logic need
  both a positive (passes on good input) and negative (HARD/WARN on bad
  input) test case.
- **Full suite green.** `python -m pytest -q` must pass before requesting
  review.
- **Pre-commit and lint/format checks clean.** Install the repo pre-commit hooks
  once per clone so Ruff, Rustfmt, Biome, and the privacy scan run on every
  commit:

  ```sh
  pip install pre-commit
  pip install -e ".[lint]"
  pre-commit install
  ```

  To run the exact lint and format checks enforced by CI locally:

  ```sh
  # Python (scoped to changed .py files against main)
  ruff check <changed-py-files>
  ruff format --check <changed-py-files>

  # Desktop TypeScript / TSX
  npm ci --prefix desktop
  npm --prefix desktop run lint
  npm --prefix desktop run format:check

  # Desktop native Rust (from desktop/src-tauri)
  cargo fmt --check
  cargo clippy --locked --all-targets -- -D warnings
  ```

- **Privacy scan clean.** Run the privacy scanner over your changes and the
  repo as a whole; it must report 0 HARD findings:

  ```sh
  python pipeline/scripts/privacy_scan.py .
  ```

  Binary corpus templates under `tests/corpus/forms/` pass only through the
  sha256-pinned allowlist auto-detected at `tests/corpus/forms/manifest.json`
  (`--binary-allowlist` to point elsewhere). Adding or changing a corpus file
  means re-pinning its hash in that manifest; allowlisted files are still
  content-scanned for PII, and bundles never apply the allowlist.

- **Docs updated.** If behavior, a gate contract, or a CLI flag changes,
  update the relevant doc under `docs/` (and `CHANGELOG.md`) in the same PR.

## Code style

Match the conventions of the file you're editing rather than introducing a
new style. In general:

- Standard-library-only for anything in the pipeline kernel path; optional
  dependencies belong behind the extras declared in `pyproject.toml`.
- Scripts fail closed and print an explicit, actionable error rather than
  guessing or silently defaulting.
- No personal data, credentials, private forms, or generated reports in
  commits — see [AGENTS.md](AGENTS.md) for what's intentionally excluded
  from this repository.

## Questions

Open an issue via [`.github/ISSUE_TEMPLATE/`](.github/ISSUE_TEMPLATE/) or
start a discussion. See [docs/golden-path.md](docs/golden-path.md) if you're
not sure where a change belongs in the stage graph.
