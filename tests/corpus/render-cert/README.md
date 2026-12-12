# Renderer-certification corpus

`manifest.json` is the canonical corpus index. Each ready entry records an id,
`train` or `holdout` split, document path, generator provenance, the exact
`feature_extract.py` feature-count map, reference PDF path and SHA-256, and the
Hancom version that produced the reference.

`manifest.json` is populated from the committed 1:1 Hancom reference PDF and
HWPX pairs pinned in `tests/corpus/forms/manifest.json` (10 converted forms plus
`render-check-01` and `table-break-probe`).

## Blocking CI regression gate

`floors.json` pins per-document (`render_scoreboard.py --corpus`) and
per-feature (`render_check.py`) regression floors for Linux bundled-OFL-font
runs. CI enforces them on every pull request via:

```sh
python engine/scripts/render_ci_gate.py --out /tmp/render-ci-gate
```

### Refreshing floors after an intentional visual or layout improvement

When a pull request intentionally improves layout, pagination, or rendering,
refresh `floors.json` locally on Linux and commit the diff in the same pull
request so reviewers can inspect the exact metric changes:

```sh
python engine/scripts/render_ci_gate.py --update-floors
```

## Windows-reference handoff stubs

Windows-reference generators stop at a portable handoff. `generate.py` writes
`ops/<id>.ops.json` and a manifest entry with status
`awaiting_windows_reference`; it never imports or invokes Hancom, COM, pyhwpx,
or the Windows reference builder. The operator machine creates the HWPX and PDF,
fills their hashes/version/features, and changes the entry to `ready` before
`render_cert.py measure` may consume it.

Example stub command:

```sh
python tests/corpus/render-cert/generate.py \
  --id form-a-train --split train \
  --document form-a.hwpx --reference-pdf form-a-reference.pdf \
  --template-ref sanitized/form-a.hwpx --ops-json form-a.ops.source.json
```
