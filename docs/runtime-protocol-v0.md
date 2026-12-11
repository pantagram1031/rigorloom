# Runtime Protocol v0 — specification and historical design record

Status: implemented under `runtime/` (`RuntimeCore`, `rt_server.py` JSONL stdio
server, `cli.py`, `rt_agent_tools.py`, deprecated `mcp_server.py` compatibility
shim scheduled for removal in `0.20` in favor of `rigorloom mcp` / `rt_mcp.py`,
`agenthost/`, and `rt_ui.py`); see §§9–15
for implemented slices. Sections 1–8 below are kept verbatim as the historical
Phase 1 design record (including original baseline line citations and `GAP`
notes written before `runtime/` landed). Every engine/pipeline citation in those
sections names files in this checkout; anything marked `GAP` in §§1–8 reflects
what was unbuilt at the time of that initial Phase 1 design draft.

Scope: the wire contract between a client (Desktop shell, CLI, MCP server,
Agent Host) and a single Runtime process that adapts the **existing** engine
and pipeline entrypoints. The Runtime is an adapter, not a second editing
engine: every mutation it exposes must terminate in an operation this repo
already ships.

Non-goals for v0: no localhost control server inside the Runtime stdio core
(the browser UI bridge lives separately in `rigorloom ui` /
`runtime/scripts/rt_ui.py`; see `docs/web-ui.md`), no network of any kind,
no new document model, no new checker vocabulary.

---

## 1. Transport

### 1.1 Framing

One JSON object per line on stdout, UTF-8, `\n`-terminated, no embedded raw
newlines. The engine already writes exactly this shape in two places, and the
Runtime should reuse the idiom rather than invent one:

- `engine/scripts/preedit.py:2412` — `_emit()` writes
  `json.dumps(..., ensure_ascii=False) + "\n"` to `sys.stdout.buffer`.
- `engine/scripts/xml_backend.py:38` — `emit()` does the same and returns the
  process exit code.

Rules:

| Rule | Reuse / GAP |
| --- | --- |
| stdout carries protocol frames only | Precedent: `preedit._emit` and `xml_backend.emit` write to `sys.stdout.buffer` and nothing else does. GAP: no shipped script *forbids* stray prints; the Runtime must own its stdout exclusively. Build note: route all diagnostics through a logger bound to stderr at process start, and assert in tests that a frame-only stdout survives an engine subprocess that prints. |
| stderr carries diagnostics only | `pipeline/scripts/diagnostic_candidate_core.py:1128` (`run_child_capture`) already keeps a child's stdout and stderr as two separately-hashed, separately-counted streams. |
| UTF-8 regardless of console codepage | `engine/scripts/cli_io.py:33` (`utf8_stdio`) and `pipeline/scripts/checker_base.py:19` (`_utf8_stdio`); both run **before** `parse_args`, for the cp949 reason documented at `engine/scripts/cli_io.py:3`. Swept by `tests/test_cli_cp949_help.py`. |
| Bounded frame size | `pipeline/scripts/diagnostic_candidate_core.py:1132` caps child output at `max_output_bytes` (default 8 MiB) and raises an overflow flag; `pipeline/scripts/renderer_runtime_v2.py:64` pins `MAX_CHILD_OUTPUT_BYTES`, `:63` pins `MAX_RECEIPT_BYTES`. Adopt the same style: a named module constant, not a magic number. GAP: no per-frame cap exists because there are no frames yet. Build note: `MAX_FRAME_BYTES` on both read and write; an oversized inbound line is refused with `frame_too_large` **without** being parsed. |
| Strict duplicate-key rejection | `engine/scripts/document_evidence.py:1940` (`_reject_duplicate_json_pairs`, recursive via `object_pairs_hook`), wired at `:1979`. Same pattern in `pipeline/scripts/hwp_ingress.py:1103`, `pipeline/scripts/hwp_semantic_oracle.py:119`, `pipeline/scripts/renderer_certificate_composite_v1.py:97`, `pipeline/scripts/renderer_runtime_v2.py:635`. |
| Non-finite JSON rejection | `engine/scripts/document_evidence.py:1960` (`_reject_nonfinite_json_constant`) plus `:1968` (`_parse_finite_json_float`, which also catches an overflowing literal, not just the three constants). Writer side: `allow_nan=False` at `pipeline/scripts/checker_base.py:168`, `pipeline/scripts/receipt_sign.py:46`, `engine/scripts/document_evidence.py:448`. Decoder-only variant: `pipeline/scripts/doc_backend.py:105`. |
| Deterministic serialization where bytes are hashed | `pipeline/scripts/receipt_sign.py:36` (`canonical_json_bytes`: `sort_keys=True`, `separators=(",",":")`, `allow_nan=False`, top-level integrity fields omitted) and `engine/scripts/document_evidence.py:442` (`_canonical_bytes`). Use `canonical_json_bytes` for anything a `Receipt` hashes; use ordinary compact JSON for ordinary frames. |

The T155/T156 boundary is already documented and doc-tested — see
`docs/trouble-table.md:35` (T156) and `:36` (T155), pinned by
`tests/test_strict_json_docs.py`. **The Runtime must not widen it**: duplicate-key
and finite-JSON rejection are parse-level refusals and carry no
canonical-JSON, HMAC, authentication, routing or promotion meaning.

### 1.2 Frame kinds

`request` (id, method, params) · `response` (id, result) · `error` (id, code,
message, data) · `notification` (method, params — used for `progress` and
`event`) · `cancel` (id).

- Request ids are client-assigned, stable, and never reused within a session.
  A response or error always echoes the id it answers.
- `progress` notifications carry the originating request id. GAP: no engine
  script emits progress today (they are one-shot processes that print one
  object). Build note: progress is Runtime-level only — derived from the
  Runtime's own step boundaries around a subprocess, never from parsing an
  engine script's stdout.
- Cancellation: cooperative. The Runtime may only cancel between engine steps
  or by terminating a bounded child. `pipeline/scripts/diagnostic_candidate_core.py:1128`
  already provides POSIX process-group / Windows Job containment for that
  termination, with the honest limitation stated in its own docstring
  (`:1136`) and mirrored in a receipt field at
  `pipeline/scripts/renderer_runtime_v2.py:56` (`DESCENDANT_CONTAINMENT = "not_established"`).
  A cancelled request answers with `error` code `cancelled`, never a partial
  `response`.

### 1.3 Lifecycle

- `initialize` must be the first request. Any other method before it is
  refused with `not_initialized` and the connection stays open.
- A second `initialize` is refused with `already_initialized`.
- EOF on stdin: the Runtime stops accepting work, lets the in-flight engine
  step finish or be terminated within its bound, and exits 0. Owned children
  are killed on the way out; the containment primitive is
  `pipeline/scripts/diagnostic_candidate_core.py:1128` and the Windows Job is
  configured at `configure_windows_job` (exported at `:26`).
- Exit codes follow the repository's existing three-value contract —
  `0` ok, `2` usage, `3` refusal/finding — declared at
  `pipeline/scripts/checker_base.py:13-16` and repeated verbatim at
  `pipeline/scripts/renderer_runtime_v2.py:67-69`. Do not add a fourth.
  (`engine/scripts/xml_backend.py:1138` uses `4` for "unsupported op"; that is
  a backend-local code and must be mapped, not propagated.)

---

## 2. Initialize handshake

```
--> {"kind":"request","id":"1","method":"initialize",
     "params":{"protocolVersion":"0","client":{"name":"...","version":"..."},
               "unknownFieldPolicy":"reject"}}
<-- {"kind":"response","id":"1",
     "result":{"protocolVersion":"0","runtime":{...},"capabilities":{...},
               "authority":"host"|"agent"}}
```

### ProtocolVersion

A single string, exact match in v0. No range negotiation: a mismatch is
refused with `protocol_version_unsupported` and the process exits 2. The
precedent for a hard version gate is `pipeline/scripts/module_registry.py:23`
(`requires.rigorloom` is checked against the project version and an
unsatisfied range is a load refusal, implemented in `ModuleRegistry`,
`pipeline/scripts/module_registry.py:509`).

### Unknown-field policy

Declared by the client at initialize and fixed for the session:

- `reject` (default, and the only value a host client should send): an unknown
  member anywhere in a request's `params` is `unknown_field`, exit-3-class
  refusal.
- `ignore`: unknown members are dropped. Only legitimate where two tools share
  one file and each interprets its own members — that situation already exists
  and is documented at `engine/scripts/preedit.py:210-218` (`MAP_SCOPE_MEMBERS`
  is the *union* of what `preedit replace --map` and `check_residue --fill-map`
  understand, and the pipeline half is `FILL_SCOPE_MEMBERS` in
  `pipeline/scripts/check_residue.py`). Anywhere else, silently ignoring a
  field is how a caller's intent disappears.

Unknown **methods** and unknown **operation kinds** are always rejected,
never ignored. Precedent, verbatim: `engine/scripts/com_backend.py:1689`
(`ops[i]: 알 수 없는 op` — refused **before** Hancom starts, for the reason
given at `engine/scripts/com_backend.py:1670`: a bad op in the middle of a
batch leaves a half-edited document) and `engine/scripts/xml_backend.py:27`
(`SUPPORTED_OPS`, unsupported names collected and refused at `:1138`).

### CapabilitySet

Not invented. It is the existing probe output, re-shaped:

- `engine/scripts/probe.py:1` already merges three sources into one compact
  JSON document: `render` (from `pipeline/scripts/render_probe.py`), `modules`
  (from `ModuleRegistry().summary()`, `pipeline/scripts/module_registry.py:509`)
  and `backends` (`pipeline/scripts/backend_precheck.py:1`).
- The render half's schema is documented at `pipeline/scripts/render_probe.py:20-28`:
  `hancom_com`, `soffice_path`, `soffice_wsl`, `h2orestart`, `rhwp_*`,
  `render_certificate_configured`, plus a `renderers[]` list.
- Module contributions come through typed accessors only — `enabled_checkers()`
  (`pipeline/scripts/module_registry.py:694`), `enabled_cli()` (`:706`),
  `enabled_studio_panels()` (`:727`), `enabled_preflight()` (`:745`). Core
  never learns a module's name (`pipeline/scripts/module_registry.py:15`); the
  Runtime must keep that property.

Three-state honesty is mandatory and already the house style: a capability is
`available`, `unavailable` with a reason, or `unknown` — never absent-as-false.
`render_probe` uses `"yes"|"no"|"unknown"` for `h2orestart` and carries
`rhwp_reason` / `render_certificate_reason` alongside the booleans
(`pipeline/scripts/render_probe.py:22-28`); `form_inspect._run_record`
(`engine/scripts/form_inspect.py:913`) keeps the same three states for
`color_anomaly` by **omitting the key** when the colour cannot be read.

GAP: `probe.py` has no notion of *authority*, and no shipped script reports
which methods a caller may invoke. Build note: `capabilities.methods` is
computed by the Runtime from its own authority surface (§4), not read from a
probe.

---

## 3. Domain objects

Each object below names the existing producer it is derived from. Where there
is no producer, the row is a GAP.

### 3.1 Workspace

The unit the whole pipeline already addresses: a directory holding
`PIPELINE.md` (authoritative stage/gate state, `docs/architecture.md:12`),
`bundle/`, `output/`, `.pipeline/`, `events.jsonl`, `APPROVALS.md`. The
canonical root set is enumerated at `pipeline/scripts/ws_snapshot.py:29`
(`ARCHIVE_ROOTS`). Gate/name validation and workspace checks for the web UI
now live in `runtime/scripts/rt_ui.py` (`docs/web-ui.md`).

### 3.2 Session

GAP. Nothing in the tree holds cross-call state — every script is a one-shot
process. Build note: a Session is Runtime-local, holds the negotiated
protocol version, the unknown-field policy, the authority surface, and the
set of open Workspaces; it owns no document handle, because the engine has no
document handles either.

### 3.3 DocumentSummary

Producer: `engine/scripts/form_inspect.py:1167` (`analyze`), whose returned
`profile` dict is assembled at `engine/scripts/form_inspect.py:1415`. The
summary-level members map directly:

| DocumentSummary field | Source |
| --- | --- |
| `documentHash` | `profile["form_hash"]` (`engine/scripts/form_inspect.py:1418`) |
| `anchors` | `profile["anchors"]` (`:1419`) |
| `pageMetrics` | `profile["page_metrics"]`, computed at `engine/scripts/form_inspect.py:512` |
| `constraints` | `profile["constraints"]`, parsed at `engine/scripts/form_inspect.py:1143` |
| `tableCount`, `citationExample`, `hasEqPlaceholder` | `profile["format_hints"]` (`:1429`) |
| `fillTargetCount`, `spacerCells` | `:1450` / `:1444` |
| `baselineCharPr`, `blackCharPr` | `profile["body_baseline_charpr"]` / `["body_black_charpr"]` (`:1436`) |

For a COM-reachable document there is a second, coarser producer:
`engine/scripts/com_backend.py:1715` (`inspect`), including a
`--privacy-safe` mode (`:1719`) that omits preview text, field names and
equation scripts. Its refusal vocabulary is two tokens only:
`source_not_a_document` (`engine/scripts/com_backend.py:111`) and
`inspect_failed`, and the order is load-bearing — input shape is decided
before host capability, so a broken upload gets the same answer whether or not
pyhwpx is installed (`engine/scripts/com_backend.py:1783`).

### 3.4 DocumentGraph / DocumentNode

Producer: the same profile, at two addressing levels.

- Paragraph nodes: `anchor_records`, which preserve the legacy `para_idx`
  while adding the depth-first `at_para` address that `preedit` uses
  (`engine/scripts/form_inspect.py:1051`, `_resolve_at_para`; contract stated
  at `engine/scripts/form_inspect.py:39-43`).
- Table/cell nodes: `table_map`, built at `engine/scripts/form_inspect.py:802`,
  with per-cell `addr`, `size`, `borderFill`, shading and a four-value
  `classification` — `guide | static | fill_target | spacer`
  (`engine/scripts/form_inspect.py:29-35`).
- Run nodes: `_run_record` at `engine/scripts/form_inspect.py:913`, whose run
  index is deliberately the **same enumeration** `preedit replace --at-cell
  ROW,COL#RUN` edits (stated at `engine/scripts/form_inspect.py:122-125`).

- Label-top cells: a `static` cell that aligns its text to the top, prints
  a field label in its leading paragraphs and leaves room for the value under
  it carries `label_top: {paras, lines, reserved}` in `table_map` and
  `labelTop` in the graph (T273). It is read from the cell itself: `subList
  vertAlign="TOP"`, the label paragraphs (up to the first blank paragraph the
  form reserved; when there is none or when a value is already under it, the
  first one plus any following paragraphs that are only a bracketed phrase,
  such as `(소재지)`, but not an empty bracket like `(    )`), and either that
  reserved blank paragraph or a cell height (less its top and bottom margins)
  that leaves at least one more line under the label's lines, wrap at the
  cell's inner width included. A line's height follows the paragraph's line
  spacing: PERCENT of the character height, FIXED as given, BETWEEN_LINES
  added to the character height, AT_LEAST the larger of the character height
  and the value, and 160 percent (한글's default) when none is set. The page
  renderer currently spaces AT_LEAST as leading added to the character
  height, like BETWEEN_LINES. Cells holding an object are not
  marked. The editor lists these cells as blanks named by their label and
  fills them with `fill_cell.belowLabel` (§12.6a).

There is no separate graph structure to build: `DocumentGraph` is a
presentation of these three, and the Runtime must not renumber anything.

### 3.5 EditableRegion

Producer: `table_map` cells classified `fill_target`, plus the T30/T127
preflight attached to them at `engine/scripts/form_inspect.py:620`
(`_fill_preflight`): `charpr`, `script_anomaly`, `color_anomaly`,
`charpr_suggested`. Paragraph seats carry the same `color_anomaly` predicate
via `_run_record` (`engine/scripts/form_inspect.py:913`) and `ruled`, which is
the marker that says "this run is where the value goes" (T112).

An EditableRegion is therefore: an address (cell `row,col[#run]` or
`at_para,run`), a classification, the charPr it will inherit, and any anomaly
that must be resolved before writing. `spacer` cells are excluded by
construction (`engine/scripts/form_inspect.py:1444`).

Exact text of a region is **opt-in**, and must stay so: `--full-text`
(`engine/scripts/form_inspect.py:943`) emits only named cells/paragraphs, and
the structure-only default is a deliberate contract
(`engine/scripts/form_inspect.py:17-27`). GAP: no size cap on `--full-text`
output. Build note: the Runtime bounds a `document/readRegion` response the
way `run_child_capture` bounds child output, and refuses rather than truncates
silently — `text_preview` already learned that lesson and reports
`truncated: true` (`engine/scripts/form_inspect.py:32-35`).

### 3.6 Operation / OperationPlan

An Operation is one of the typed operations that already exist. There are
three registries, and they are not the same set:

**Offline (no COM, no Hancom) — `engine/scripts/preedit.py`**

| Operation | Entrypoint | Notes |
| --- | --- | --- |
| `replace` (string keys) | `engine/scripts/preedit.py:2425` | `--map`; 0-hit is an error unless `--allow-missing` |
| `replace` (cell address) | `engine/scripts/preedit.py:2439` / `:2446` | `--at-cell` / `--at-cell-append`; `--at-cell-expect` (`:2454`) is the exact-byte precondition |
| `set-runs` | `engine/scripts/preedit.py:2464` | `(at_para, run)` addressing; preserves the run's charPrIDRef |
| `fill-cells` | `engine/scripts/preedit.py:2479` | `--cell` / `--cell-line` / `--map`; per-cell charPr and paraPr overrides at `:2507` / `:2511`; `--below-label` / `--below-label-previous` for label-top cells (`fill_cell.belowLabel: {label, previous?}`, requires `lines` and a non-empty `label`) |
| `delete-guides` | `engine/scripts/preedit.py:2520` | guarded by `guards.is_protected_para` (`engine/scripts/guards.py:90`) |
| `normalize-clones` | `engine/scripts/preedit.py:2526` | post-checked by `guards.assert_no_dangling_charpr` (`engine/scripts/guards.py:142`) |

**Offline (structured build) — `engine/scripts/xml_backend.py:27`**
`goto_text, insert_text, insert_equation, insert_table, page_binding,
replace_all, insert_blank_before, insert_picture, set_line_spacing`.

**COM (Windows + Hancom only) — `engine/scripts/com_backend.py:1598`**
22 ops in `OPS`, required keys in `OP_REQUIRED_KEYS` (`:1626`), validated
before Hancom launches by `_validate_ops` (`:1670`).

Only the COM registry can insert native equations, pictures, hyperlinks and
tables into an arbitrary position; only the offline registries run on a machine
with no Hancom. The Runtime must report which registry a given operation kind
came from, because that determines whether the operation is even reachable on
this host (`pipeline/scripts/render_probe.py:20`).

An **OperationPlan** is an ordered list of Operations plus the exact-byte
binding of the document they were computed against. GAP: no plan object exists
today; each script takes its ops file and runs. Build note: the plan is the
Runtime's own object, and the batch-validate-then-execute discipline is already
proven at `engine/scripts/com_backend.py:1670` — validate the whole plan before
the first mutation, so a bad step cannot leave a half-edited document.

### 3.7 PlanValidation

Composed from checks that already exist, run **before** anything is written:

| Check | Existing implementation |
| --- | --- |
| unknown operation kind | `engine/scripts/com_backend.py:1689`; `engine/scripts/xml_backend.py:1138` |
| required key missing | `engine/scripts/com_backend.py:1626` + `:1685` |
| address schema (cellAddr vs traversal count) | `engine/scripts/com_backend.py:1644` (`_validate_set_cell`, refuses the T28 traversal reading unless `raw_traversal: true`) |
| ambiguous cell run | `engine/scripts/preedit.py:180` (`AmbiguousCellRunError`, exit 2, returns every run's exact text) |
| ambiguous replace key | `engine/scripts/preedit.py:221` (`AmbiguousReplaceKeyError`, exit 2, returns every occurrence with `at_para` and preceding context) |
| charPr script anomaly (T30) | `engine/scripts/preedit.py:136` (`ScriptAnomalyError`, exit 3, carries `suggested_flags`) |
| equation preflight | `engine/scripts/com_backend.py:1693-1699` (`_checked_equation_script`, refuses before COM and never echoes the LaTeX into the error) |
| well-formed XML after edit | `engine/scripts/preedit.py:26-31` — every modified member is parsed before the output zip is written; failure writes nothing |

Every one of these refusals already carries the information needed to fix the
call — the whole point stated at `engine/scripts/preedit.py:2694-2701`: the
caller must never have to open `section.xml` to interpret a refusal. The
Runtime must pass that payload through intact, not flatten it to a message.

### 3.8 ApprovalRequest / ApprovalRecord

Producer: `modules/report/scripts/pipeline_ctl.py`. The state vocabulary is
`pending | approved | auto_approved | rejected`
(`modules/report/scripts/pipeline_ctl.py:90`), with
`GREEN_GATE_STATES = {approved, auto_approved}` at `:109`.

The critical existing invariant: **`gate` never fabricates human approval.** A
human gate is resolved only by reading a matching line out of the workspace's
`APPROVALS.md` (`modules/report/scripts/pipeline_ctl.py:1112-1146`); with no
such line the command fails with "gate pending; human must edit APPROVALS.md"
(`:1159`). A script gate must be resolved by `check`, never by `gate`
(`:1066`, `:2059`). Approvals are appended to the event stream at
`modules/report/scripts/pipeline_ctl.py:857` (`append_event`).

Runtime mapping: `approval/request` (agent-safe) creates an ApprovalRequest and
returns its id; `approval/resolve` is **host-only** and writes the
`APPROVALS.md` line. The Runtime must not gain a way to approve that
`pipeline_ctl` does not already have.

### 3.9 CandidateArtifact

Producer: the quarantined diagnostic-candidate lane.
`pipeline/scripts/renderer_runtime_v2.py:1-10` states the contract: a staged,
hash-pinned adapter publishes an owned `artifact.pdf` plus a privacy-safe
receipt under a pre-created
`<workspace>/output/proof/renderer-runtime-v2/<run-id>` leaf, and the receipt
is *diagnostic evidence only* — no certificate validated, no proof claimed, no
grade promoted. Publication uses `publish_owner_token_pair` /
`publish_owner_token_receipt` and `rollback_publication`
(`pipeline/scripts/diagnostic_candidate_core.py:26`).

A CandidateArtifact therefore carries: run id, artifact hash, the receipt, and
the explicit statement that it is not proof. The Runtime must never promote a
candidate; promotion is `derive_proof_grade`'s business (§3.12).

### 3.10 Finding

Existing shape, unchanged: `{code, msg, at?, ...}` inside `hard[]` / `warn[]`
(`pipeline/scripts/checker_base.py:106`, `verdict_skeleton`). Per-rule outcome
vocabulary is fixed at `pipeline/scripts/checker_base.py:41`:
`hard | warn | skipped | clean`, with `rule_states()` at `:44` guaranteeing
every declared rule gets a row — "absent means it passed" was explicitly
retired (T118, docstring at `:45-55`), and severity wins over a skip
elsewhere.

The Runtime's `Finding` is that object verbatim. Do not rename `msg`.

### 3.11 VerificationReport

Producers, in the order a caller would use them:

| Report | Entrypoint | Verdict / exit |
| --- | --- | --- |
| Residue + expected text | `pipeline/scripts/check_residue.py:566` (`check`), CLI at `:769` | `pass`/`fail`; codes `form_residue` (`:687`), `pinned_target_missing` (`:610`), `artifact_malformed` (`:646`), `expected_text_missing` (`:724`) |
| Visual (two-pass) | `pipeline/scripts/visual_verify.py:2980` | `pass`(0) · `deterministic_pass`(0) · `vision_pending`(3) · `fail`(3) · `safety_incomplete`(3) · `usage_error`(2) — the whole table at `pipeline/scripts/visual_verify.py:22-40` |
| Submission preflight | `pipeline/scripts/submission_preflight.py:1` | fail-closed Stage 6 gate; 0/2/3 |
| Verdict self-consistency | `pipeline/scripts/verdict_schema.py:26` | `verdict_contradiction` when `converged:true` meets `status:escalate_human` |

Two properties of `visual_verify` the protocol must preserve rather than
paper over:

1. **Acceptance is not "nothing failed."** `acceptance: true` claims that every
   check in `SAFETY_CHECKS` (`pipeline/scripts/visual_verify.py:179`) actually
   ran; a run that could not run one reports `safety_incomplete` and exits 3.
   The only way past is `--accept-without CHECK`, recorded as
   `acceptance_waivers` in the verdict (`:2865`). A Runtime
   `verify/visual` response must surface `acceptance`, `acceptance_waivers`
   and `deterministic.skipped` as first-class fields — a bare `ok: true` would
   be a lie.
2. **The vision half is a separate turn.** Pass 1 exits 3 with
   `vision_pending` and a `vision_required[]` list; a model reads the PNGs
   against `skill/references/visual-rubric.md`; pass 2 merges the vision
   verdict. The script never calls a model
   (`pipeline/scripts/visual_verify.py:5-8`). The protocol must model this as
   two requests with an artifact handoff, not as one long call — and the
   Runtime must never acquire the ability to fill in the vision half itself.

`--expect-text` (T130, `pipeline/scripts/check_residue.py:812`) is a
**text-level** claim and its verdict says so in-band:
`expected_text.evidence_level = "text"` (`:748`). Carry that field through;
it is the difference between "the string is in the document" and "the reader
can see it."

### 3.12 Receipt / ArtifactRef

Producer: `engine/scripts/document_evidence.py`.

- Schema id `rigorloom/document-evidence/v1` at `:29`; canonical location
  `output/proof/backend/receipt.json` at `:30`.
- Closed vocabularies: `BACKEND_IDS` (`:32`), `EVIDENCE_CLASSES` (`:40`),
  `ARTIFACT_ROLES` (`:47` — `source_form`, `assembled_hwpx`, `rendered_pdf`,
  `diagnostic_svg`). An unknown value is a validation error
  (`_validate_enum`, `:824`).
- Build / validate / load: `build_receipt` (`:1125`), `validate_receipt`
  (`:1356`), `load_and_validate_receipt` (`:2106`).
- Grade derivation: `derive_proof_grade` (`:780`) — fails closed to `none` on
  any unknown value or non-success terminal state, and takes **no**
  renderer-probe input. Capability is not proof; that separation is stated at
  `engine/scripts/document_evidence.py:4-8`.
- Atomic publication: `write_receipt` (`:1998`) validates, publishes and
  rebinds identity; the directory binding is `_DestinationDirectoryBinding`
  (`:1573`) with `os.fsync` at `:1737` and `os.replace(..., src_dir_fd=...)`
  at `:1766`.

An **ArtifactRef** is the receipt's artifact descriptor: a workspace-relative
POSIX path, a role, a sha256 and a byte count (`_capture_file`, `:457`;
`_artifact_descriptor`, `:652`). Absolute paths never appear in a receipt
(`:1146`), and local node identity is never serialized (`:182`).

### 3.13 Event

Producer: the append-only workspace stream `events.jsonl`, described at
`docs/pipeline-master-v0.6.md:81` and written by
`modules/report/scripts/pipeline_ctl.py:857` (`rigorloom ui` streams Runtime
and Agent Host events over SSE at `/events` in `runtime/scripts/rt_ui.py`).

Runtime mapping: an `event` notification is a projection of an appended line,
not a second source of truth. The Runtime may push; the file remains
authoritative.

### 3.14 RecoveryManifest

Producer: `pipeline/scripts/ws_snapshot.py`. Snapshots cover
`bundle/`, `output/`, `PIPELINE.md`, `.pipeline/`
(`pipeline/scripts/ws_snapshot.py:29`), archives carry a required `.sha256`
sidecar (`:51`), and restore is member-by-member with zip-slip, symlink-member
and symlink-parent refusals (`:238`, `:254`, `:290`). Exit contract 0/2/3
(`:32`, `:36`).

GAP: there is no crash-time manifest — snapshots are taken deliberately, and
nothing records "a plan was in flight when the process died." Build note: the
RecoveryManifest is written by the Runtime before the first mutation of a
plan and removed after the last, naming the snapshot id, the plan hash and the
bound document hash; recovery offers `ws_snapshot restore` and never
auto-restores.

---

## 4. Authority

Authority is a property of the **connection**, established at initialize by
how the Runtime was launched — never a field a client sets in a request. A
`params.authority` member is an `unknown_field` refusal, and an
`authority`-shaped claim anywhere in a payload is ignored and logged.

### Host-only methods

| Method | Why host-only | Existing enforcement to reuse |
| --- | --- | --- |
| `workspace/openPath` (arbitrary filesystem path) | escapes any containment the workspace root provides | `runtime/scripts/rt_ui.py` opens only bundled corpus forms and validated `.hwpx` uploads for browser clients; agent-side opens go through session ids/slugs, not raw filesystem paths |
| `workspace/importAttachment` | brings unvetted bytes into the tree | `pipeline/scripts/hwp_ingress.py:40-46` bounds every input dimension; `pipeline/scripts/privacy_scan.py:1` is the content gate |
| `approval/resolve` | this *is* the human gate | `modules/report/scripts/pipeline_ctl.py:1112-1159` — never fabricates approval |
| `artifact/exportTo` (user-chosen path) | writes outside the workspace | `engine/scripts/document_evidence.py:558` (`_safe_relative_path`) refuses escapes for everything inside |
| `provider/configure` | credentials and model endpoints | `pipeline/scripts/backend_precheck.py:9-12` keeps all backend specifics in an operator-private config, never in the repo |
| `policy/set` | changes what the gates mean | `pipeline/scripts/personalization_ctl.py:1-6` — profile roots are local operator state |
| `document/renderPrepare` | starts Hancom on the operator's machine | implemented; `rt_convert` — serial, refuses a busy machine, never terminates one |
| `workspace/delete` | irreversible | GAP: no deletion entrypoint exists. Build note: implement as snapshot-then-remove via `ws_snapshot`, host-only, never exposed to an agent connection |

### Agent-safe methods

`capabilities/list`, `session/list`, `document/inspect` (returning `summary`,
`graph` and `regions`), `document/readRegion` (bounded, opt-in), `document/render`,
`plan/propose`,
`plan/validate`, `approval/request`, `candidate/read`, `verify/read`,
`receipt/read`, `event/poll`, `module/list`, `module/check` (§13 — read-only
analysis over a scratch copy, reachable only for a module the operator
enabled), and the protocol-only `event/subscribe` / `event/unsubscribe`.

Note what is *not* on the agent list: `plan/apply`. In v0 an agent proposes and
validates; the host applies. This is the conservative reading of "one
OperationPlan path for human and agent edits" — the path is shared, the
authority to run it is not.

Refusal for an authority violation is `authority_denied`, exit-3-class,
naming the method and the authority the connection actually has. It must be
distinguishable from `unknown_method`, so that a client can tell "this build
cannot do that" from "you may not do that."

---

## 5. Error and refusal codes

The repository already has a refusal vocabulary. The table below reuses it and
marks the genuinely new codes.

### 5.1 Reused verbatim

| Code | Origin | Meaning kept |
| --- | --- | --- |
| `receipt_duplicate_key` | `engine/scripts/document_evidence.py:1952` | a JSON object repeats a member, at any nesting level |
| `receipt_nonfinite_value` | `engine/scripts/document_evidence.py:1962` | `NaN`/`Infinity`/`-Infinity` or an overflowing float literal |
| `receipt_malformed` | `engine/scripts/document_evidence.py:1985` | not valid UTF-8 JSON |
| `invalid_receipt` | `engine/scripts/document_evidence.py:1991` | valid JSON, wrong top-level type |
| `path_escape` | `engine/scripts/document_evidence.py:589`, `:594`, `:603` | path leaves the workspace, lexically or after resolution |
| `artifact_missing` | `engine/scripts/document_evidence.py:606` | bound artifact absent or symlinked |
| `artifact_parent_not_directory` | `engine/scripts/document_evidence.py:646` | a parent component is a symlink/reparse point |
| `artifact_parent_unreadable` | `engine/scripts/document_evidence.py:639` | a parent could not be stat'd |
| `file_too_large` | `pipeline/scripts/diagnostic_candidate_core.py:308` | input exceeds its declared bound |
| `directory_binding_changed` | `pipeline/scripts/diagnostic_candidate_core.py:226` | the bound directory is no longer the same node |
| `hancom_mutex_busy` | `pipeline/scripts/hwp_ingress.py:1225` | another COM operation holds the machine-wide mutex |
| `at_cell_run_ambiguous` | `engine/scripts/preedit.py:2699` | cell has >1 text run; payload lists them all |
| `replace_key_ambiguous` | `engine/scripts/preedit.py:2708` | key matches >1 location; payload lists all occurrences |
| `fill_charpr_script_anomaly` | `engine/scripts/preedit.py:2715` | T30 preflight refusal; payload carries `suggested_flags` |
| `form_residue` | `pipeline/scripts/check_residue.py:687` | scan inventory survived into the final |
| `pinned_target_missing` | `pipeline/scripts/check_residue.py:610` | a pinned artifact is absent (loud, never a silent pass) |
| `artifact_malformed` | `pipeline/scripts/check_residue.py:646` | a critical XML member does not parse |
| `expected_text_missing` | `pipeline/scripts/check_residue.py:724` | `--expect-text` string absent |
| `verdict_contradiction` | `pipeline/scripts/verdict_schema.py:43` | `converged:true` with `status:escalate_human` |
| `document_state_declared_against_evidence` | `pipeline/scripts/checker_base.py:93` | a declared mode contradicts the derived state (WARN, not HARD) |
| `source_not_a_document` | `engine/scripts/com_backend.py:111` | privacy-safe inspect refusal, one token, path never echoed |
| `certificate_invalid_json` / `operation_failed` | `pipeline/scripts/render_cert.py:1597` / `:637` | legacy v1 certificate boundary — do not repurpose |

### 5.2 New transport codes (GAP — all of them)

`protocol_version_unsupported` · `not_initialized` · `already_initialized` ·
`frame_too_large` · `frame_malformed` · `unknown_method` · `unknown_field` ·
`invalid_params` · `authority_denied` · `cancelled` · `plan_stale` ·
`capability_unavailable`.

Build note (one line each): they are the protocol's own failure modes and have
no engine counterpart; put them in one module beside the framing code, with a
test asserting the set is closed — the same discipline `BACKEND_IDS`
(`engine/scripts/document_evidence.py:32`) and `RULE_STATES`
(`pipeline/scripts/checker_base.py:41`) already apply to their vocabularies.

`plan_stale` deserves its own note: it is the exact-byte binding refusal. The
engine's nearest existing relative is `--at-cell-expect`
(`engine/scripts/preedit.py:2454`), a per-run precondition that writes nothing
on mismatch, and `form_hash` (`engine/scripts/form_inspect.py:1418`) is the
document-level hash a plan should bind to.

`plan_behind_head` is its lineage sibling. A plan whose `base` is missing or
names anything other than the session's newest candidate validates with this
hard finding, and `approval/resolve` (decision `approved`) and `plan/apply`
refuse with the same code: applying it would publish a file without the newest
candidate's changes. Returning such a plan stays possible. `approval/resolve`
takes an optional `reason` string, stored as the record's `reason` and never as
its `approver`.

Transitions are serialised per session across threads and host processes on
one root: a lock file `locks/session-<id>.lock` under the root is held from the
head check through the receipt and candidate write, and around every
approval-record replacement and its `approval.resolved` event. Two plans on the
same base can therefore never both publish.

`plan/apply` (and the read-only preview) copies its input, the session source
or the base candidate, once into a private file under the session's `work/`,
hashes that copy against `boundSha256` (`plan_stale` otherwise), and validates,
executes and grades from the copy alone, so a later change to the runtime's own
copy cannot reach the candidate; the receipt's `input: {kind, sha256, bytes}`
records the digest that ran.

When a plan is applied, the open approvals (pending, or approved and not yet
applied) of plans whose base is no longer the newest candidate are resolved as
`rejected` with `reasonCode: "superseded_by_newer_candidate"`, `approver: null`,
`resolvedBy: "runtime"` and `supersededBy: <runId>`; an approved one also
carries `revokedFrom: "approved"`. Approvals on the new head are untouched.
Replaying an apply whose journal already says `published` is side-effect free:
it returns the same candidate and writes no event and no approval.

`plan/propose` takes an optional `replaces: <planId>` for an explicit
replacement of a queued plan of the same session. The replaced plan's open
approval is revoked in the same locked step with the same reason code and
`supersededBy: <new planId>`, and the answer carries
`replaced: {planId, state, revokedApprovals}`.

`provenance: "mock"` is set from the identity of the connection, never from
`proposer`: `serve.py --entry agent --provider-identity mock` (and the
deprecated `mcp_server.py --provider-identity mock`, removed in `0.20`) are how
the bundled test agents are
launched. A plan that repeats a test agent's op (same target and value) in the
same session inherits `mock`, so a client that rebuilds the queue cannot drop
it. Such a plan also carries `mockOps: [opId, ...]`, the ops that repeat a
test value; the others (a person's own typing beside them) are not test
values. Only the ops of a plan that arrived on the test agent's connection
are remembered as test values, so an inherited plan never turns a person's
typing into one. A plan with `provenance: "mock"` and no `mockOps` is a test
agent's own plan: every op in it is a test value.

`candidate/compare` reports `regionsEqual: true` only when every requested
region was readable on both sides and equal; one unreadable region makes it
`null`.

### 5.3 Severity mapping

`hard` → error frame, exit-3-class · `warn` → carried in the response, never
promoted or dropped · `skipped` → carried with its reason · `clean` → present
with no finding. Same four values as `pipeline/scripts/checker_base.py:41`;
adding a fifth would fork the vocabulary the whole repo shares (T101).

---

## 6. Method → engine entrypoint map

Every row cites a real entrypoint. `GAP` rows have no implementation today.

| Runtime method | Authority | Existing entrypoint | Gap |
| --- | --- | --- | --- |
| `initialize` | either | — | GAP: new. Build note: version string equality + capability snapshot from `engine/scripts/probe.py:1`. |
| `capabilities/list` | agent | `engine/scripts/probe.py:1`; `pipeline/scripts/render_probe.py:20`; `pipeline/scripts/module_registry.py:509` | none for content; GAP for the `methods` list (computed by the Runtime) |
| `workspace/list` | — | — | **WITHDRAWN**, not deferred. A Runtime workspace is not an object: `--root` is the store and a connection has exactly one. `session/list` is the enumeration. See §11 |
| `workspace/openPath` | host | `pipeline/scripts/hwp_ingress.py:1` (bounded ingress) | GAP: no "open arbitrary path into a workspace" entrypoint. Build note: ingress-validate, then copy into the workspace; never operate in place. |
| `workspace/importAttachment` | host | `pipeline/scripts/hwp_ingress.py:40-46`; `pipeline/scripts/privacy_scan.py:1` | GAP: no import command. Build note: bounds + privacy scan before the bytes land. |
| `document/inspect` | agent | `engine/scripts/form_inspect.py:1167`; COM variant `engine/scripts/com_backend.py:1715` | none. **Not three methods.** One call returns `summary`, `graph` and `regions` together, selectable with `include`; the next three rows describe what it RETURNS, not methods you can call |
| `document/inspect` → `graph` | agent | `engine/scripts/form_inspect.py:802` (`_table_map`), `:1051` (`_resolve_at_para`) | none. A RESULT SECTION, not a method — there is no `document/graph` on the wire |
| `document/inspect` → `regions` | agent | `engine/scripts/form_inspect.py:620` (`_fill_preflight`), `:913` (`_run_record`) | none. A RESULT SECTION, not a method |
| `document/readRegion` | agent | `engine/scripts/form_inspect.py:943` (`--full-text`) | implemented, bounded, refuses rather than truncates |
| `document/render` | agent | `rt_render.render_page` over PyMuPDF (optional) | implemented; see §11 for when it can and cannot produce a page |
| `document/pageGeometry` | agent | `rt_geometry.page_geometry` over the same PDF | implemented; real positions + address mapping — §12 |
| `document/renderPrepare` | **host** | `engine/scripts/com_backend.py convert` in a bounded child | implemented; serial, refuses `com_busy`, never kills — §11.1b |
| `document/pageView` | **host** | `rt_ui_doc.native_page_view`, the same page service as the bridge's `/api/doc/*` routes | page list, raster, geometry, font substitution checks and scratch text previews, bound to the session head. The native raster is read in bounded chunks from the session's renders directory. |
| `plan/propose` | agent | — | GAP: new object over existing op registries (`engine/scripts/preedit.py:2425`+, `engine/scripts/xml_backend.py:27`, `engine/scripts/com_backend.py:1598`). |
| `plan/validate` | agent | `engine/scripts/com_backend.py:1670`; `engine/scripts/preedit.py:136`/`:180`/`:221` | GAP: validation is per-script today. Build note: one dispatcher that routes each op kind to its owning backend's validator without executing. |
| `plan/apply` | host | `engine/scripts/preedit.py:2417`; `engine/scripts/xml_backend.py:1116`; `engine/scripts/com_backend.py:1723` | GAP: no cross-backend applier. Build note: one plan = one backend; a mixed plan is `invalid_params`, because `preedit` already refuses to mix its own two addressing modes in one call for the same reason (`engine/scripts/preedit.py:2552-2555`). |
| `approval/request` | agent | `modules/report/scripts/pipeline_ctl.py:1050` (`cmd_gate`) | GAP: gates are declared per-stage, not requested ad hoc. |
| `approval/resolve` | host | `modules/report/scripts/pipeline_ctl.py:1112` | none — reuse `APPROVALS.md` reading exactly |
| `verify/residue` | agent (read) / host (run) | `pipeline/scripts/check_residue.py:566` | none |
| `verify/visual` | host | `pipeline/scripts/visual_verify.py:2980` | none; two-turn shape is already the contract |
| `verify/preflight` | host | `pipeline/scripts/submission_preflight.py:1` | none |
| `candidate/read` | agent | `pipeline/scripts/renderer_runtime_v2.py:1` | none |
| `receipt/read` | agent | `engine/scripts/document_evidence.py:2106` | none |
| `receipt/write` | host | `engine/scripts/document_evidence.py:1998` | none |
| `artifact/exportTo` | host | — | GAP: everything today writes inside the workspace. Build note: copy out with an explicit host-confirmed destination; the receipt keeps the workspace-relative path (`engine/scripts/document_evidence.py:1146`). |
| `provider/configure` | host | `pipeline/scripts/backend_precheck.py:1` | GAP: config is a file the operator edits. Build note: the Runtime may validate, not write, in v0. |
| `policy/set` | host | `pipeline/scripts/personalization_ctl.py:1` | GAP: no protocol surface. |
| `workspace/snapshot` | host | `pipeline/scripts/ws_snapshot.py:1` | none |
| `workspace/restore` | host | `pipeline/scripts/ws_snapshot.py:477` | none |
| `workspace/delete` | host | — | GAP (see §4) |
| `event/subscribe`, `event/unsubscribe` | agent (protocol-only) | `rt_session.append_event` / `read_events` over the SESSION log | implemented; poll-and-diff, seq-ordered. Not an MCP tool — see §11 |
| `event/poll` | agent | same source, request/response | implemented |
| `$/cancel` | either | `pipeline/scripts/diagnostic_candidate_core.py:1128` | GAP: cooperative cancellation between steps only. |

---

## 7. Invariants and where they already live

| Invariant | Already enforced at |
| --- | --- |
| Source immutability | `engine/scripts/preedit.py:2335` (`--out` required; "원본 비파괴"); `engine/scripts/xml_backend.py:1126` (`--save-as must differ from --file`); `engine/scripts/com_backend.py:1726` (no `--save-as` means the original is not overwritten) |
| One plan path, human and agent | GAP by construction — the path must be built once. The nearest precedent is `engine/scripts/com_backend.py:1670`: validate the whole batch before the first mutation. |
| Exact-byte binding, stale plans refuse | `engine/scripts/preedit.py:2454` (`--at-cell-expect`, writes nothing on mismatch); `engine/scripts/form_inspect.py:1418` (`form_hash`); `engine/scripts/document_evidence.py:1356` (`validate_receipt` re-checks bytes) |
| Fail closed | `engine/scripts/document_evidence.py:780` (`derive_proof_grade` → `none` on anything unknown); `pipeline/scripts/check_residue.py:99` (an untrustworthy removal policy falls back to the strict legacy mode); `pipeline/scripts/submission_preflight.py:1` |
| Explicit unavailable / unknown | `pipeline/scripts/render_probe.py:22` (`"yes"|"no"|"unknown"` + reason strings); `engine/scripts/form_inspect.py:913` (key omitted when undecidable); `pipeline/scripts/checker_base.py:41` (`skipped` is a reported state) |
| No ambient network | `docs/web-ui.md:5-7` (local `127.0.0.1` only, prebuilt `ui_dist/` needs no Node.js); `pipeline/scripts/render_probe.py:4` (probes, never launches); `pipeline/scripts/renderer_runtime_v2.py:47` (`ENV_POLICY = "minimal_allowlist_v1"`). The Runtime inherits this: no socket, no HTTP client, no DNS. |
| Core stays module-agnostic | `pipeline/scripts/module_registry.py:15` (core never learns a module's name); typed accessors at `:694`–`:751`; `runtime/scripts/rt_module.py` queries the registry without hardcoding module names |
| No second editing engine | this document: every mutating method routes to `preedit`, `xml_backend` or `com_backend` |

---

## 8. Open questions

1. **Which backend owns a plan.** `preedit`, `xml_backend` and `com_backend`
   have three overlapping and non-identical op sets, with different
   addressing (`row,col#run` vs `at_para,run` vs anchor text) and different
   availability. Nothing in the tree decides, for a given intent, which
   backend should run it — `pipeline/scripts/doc_backend.py:7` resolves a
   backend from a flag or `build.yaml`, not from the operation. Does the plan
   declare its backend, or does the Runtime choose?
2. **Whether `plan/apply` ever becomes agent-safe.** v0 says no. The
   invariant "one OperationPlan path for human and agent edits" is satisfiable
   either way, and the answer determines whether the approval object is a gate
   in front of apply or merely a record beside it.
3. **What binds a plan when the source is `.hwp`, not `.hwpx`.** `form_hash`
   comes from the zip (`engine/scripts/form_inspect.py:1418`); a binary HWP5
   goes through `pipeline/scripts/hwp_ingress.py:1` instead. Is the binding a
   whole-file sha256 for that case, and does that make every COM edit a
   full-document rebind?
4. **Progress granularity for COM operations.** A `com_backend edit` batch is
   one subprocess and one JSON object; the Runtime can only report "started"
   and "finished" unless the batch is split into per-op invocations, which the
   machine-wide mutex (`pipeline/scripts/hwp_ingress.py:1186`) makes expensive.
   Is per-op progress worth N Hancom round-trips?
5. **Cancellation semantics mid-COM.** Terminating Hancom mid-edit is exactly
   the failure T21 exists to prevent (`engine/scripts/guards.py:231`). Is a
   COM plan simply non-cancellable once started, and is that acceptable to
   the Desktop UI?
6. **Where the vision half runs.** `visual_verify` deliberately never calls a
   model (`pipeline/scripts/visual_verify.py:5`). If the Agent Host supplies
   the vision verdict over this protocol, the Runtime becomes the thing
   handing PNGs to a model — does that violate the separation, or is the
   Runtime merely a courier?
7. **Browser HTTP surface versus the Runtime (resolved by `rigorloom ui`).**
   The retired legacy dashboard has been replaced by `rigorloom ui`
   (`runtime/scripts/rt_ui.py`, `docs/web-ui.md`), a loopback HTTP/SSE bridge
   that forwards JSON-RPC to `serve.py --entry host` with `Host`, `Origin`,
   `Sec-Fetch-Site`, and `X-Rigorloom-Token` guards.
   An approval through the bridge also needs a confirmation token. When the
   approval sheet renders a plan, the client asks
   `POST /api/approval/confirmation` with `{sessionId, planId, planHash,
   baseDigest}`; the bridge checks that binding against the runtime's plan
   record (`plan/get`: session, plan hash, `boundSha256`) and returns a random
   `confirmationToken`, kept only in the bridge's memory, single-use and valid
   for 120 s. An `approval/resolve` over `/rpc` whose `decision` is anything
   but `rejected` must carry that token as `params.confirmationToken`; the
   bridge removes it before forwarding, spends it before checking it, and
   refuses with 403 `confirmation_required`, `confirmation_invalid` (unknown
   or already used), `confirmation_expired` or
   `confirmation_binding_mismatch` (another plan or hash, or the plan no
   longer matches the binding). Returning a proposal needs no token. The
   native shell calls the runtime directly, not through this bridge, and has
   no token. `/api/guard/diff` states the digest of the bytes it compared
   (`beforeSha256`, `afterSha256`; null for caller-sent text); the sheet
   refuses 승인 when `beforeSha256` is not the plan's `boundSha256`.
   The confirmation token is not a second factor and does not prove that a
   person used the sheet: any holder of the bridge token can ask for one and
   then approve. What it does is tie each approval call to the plan record
   (session, plan hash, base digest) as the runtime held it within the last
   120 s, and make each call single-use.
8. **Event ordering across a restart.** `events.jsonl` is append-only and
   pipeline events have no global sequence number across restarts. Runtime
   document logs carry session-scoped sequence numbers; whether pipeline
   `events.jsonl` gains a monotonic id remains an open protocol question.

---

## 9. Implementation status (historical Phase 1 slice note)

Historical Phase 1 snapshot recorded when the initial offline `preedit` slice
landed in `runtime/`; subsequent slices (CLI, MCP, rendering, events, page
geometry, module checkers, and candidate lineage) are recorded in §§10–15.
The initial slice documented here serves the offline `preedit` backend only
(orchestrator decision D9); `xml` and `com` plans, and op kinds those backends
own, are refused with `unsupported_backend` naming the backend that would serve
them.

### Methods

| Method | Status | Where |
| --- | --- | --- |
| `initialize` | implemented | `runtime/scripts/rt_server.py` `_m_initialize` |
| `capabilities/list` | implemented (no render probe) | `_m_capabilities` |
| `session/list` | implemented | `_m_session_list` |
| `workspace/openPath` (host) | implemented — size + zip sanity; no HWP5 CFB walk | `runtime/scripts/rt_session.py` `validate_source` |
| `document/inspect` | implemented — summary + graph + regions | `_m_document_inspect` |
| `document/readRegion` | implemented, bounded, refuses rather than truncates | `_m_document_read_region` |
| `plan/propose` | implemented | `runtime/scripts/rt_plan.py` `build_plan` |
| `plan/validate` | implemented, profile-derived (see below) | `rt_plan.validate_plan` |
| `plan/get`, `approval/get` | implemented | `rt_server` |
| `approval/request` (agent) | implemented | `rt_plan.request_approval` |
| `approval/resolve` (host) | implemented, binds plan id + plan hash | `rt_plan.resolve_approval` |
| `plan/apply` (host) | implemented | `runtime/scripts/rt_apply.py` `apply_plan` |
| `candidate/list`, `receipt/read` | implemented; the receipt refuses on drift | `rt_apply` |
| cancellation | implemented, cooperative between ops | `rt_server._checkpoint` |
| `artifact/exportTo`, `provider/configure`, `policy/set`, `workspace/snapshot`, `workspace/restore`, `workspace/delete`, `verify/*` | GAP | — |
| `document/render`, `document/renderPrepare`, `event/subscribe`, `event/unsubscribe`, `event/poll` | implemented in Phase 3 | §11 |

Cancellation is spelled `{"kind":"cancel","id":...}` rather than a `$/cancel`
method: a cancel is not a request, it takes no response, and the reader thread
must act on it while a request is still in flight.

### Codes

All twelve transport codes from §5.2 are implemented and closed
(`runtime/scripts/rt_codes.py`), plus `unsupported_backend`,
`unknown_op_kind`, `plan_invalid`, `approval_binding_mismatch`,
`approval_already_resolved`, `region_too_large`, `source_rejected`,
`candidate_hash_mismatch`, `receipt_body_mismatch`, `backend_refused`,
`publication_failed`. `authority_denied` is NOT implemented and should be
dropped from v0: authority is registry membership, so a host-only method is
`unknown_method` on an agent connection, with `knownOnHostEntry: true` carrying
the diagnostic §4 wanted.

### Three corrections to this document, found by implementing it

1. **§5.1 was wrong about the receipt codes.** `receipt_duplicate_key` and
   `receipt_nonfinite_value` cannot be "reused verbatim" for the transport:
   they name a *receipt* and carry `path: output/proof/backend/receipt.json`
   (`engine/scripts/document_evidence.py:1952`). A duplicate member in a
   request frame is not a receipt defect. Frames use `duplicate_key` /
   `nonfinite_number`; the receipt-reading path keeps the `receipt_*` spelling
   where it is true.
2. **§3.7's "route to the preedit validator without executing" is not
   reachable.** `preedit` raises its refusals from inside its edit path
   (`engine/scripts/preedit.py:136`, `:180`, `:221`) and ships no dry run.
   Validation is therefore derived from the same facts via `form_inspect`'s
   preflight fields — which does reproduce the T30 anomaly and the ambiguous
   cell run under preedit's own code names — and everything it cannot reach is
   listed in `preflight.deferred` instead of being assumed clean.
3. **Sessions cannot be per-connection.** `workspace/openPath` is host-only and
   `plan/propose` is agent-safe, so with per-connection state an agent
   connection could never reach a document and the whole agent surface would be
   decorative. Sessions, plans and approvals are keyed on disk under `--root`,
   the way a report workspace already is
   (`modules/report/scripts/pipeline_ctl.py:1112`). Concurrency across
   processes is last-writer-wins, which is the slice's largest unresolved risk.

---

## 10. Phase 2 — CLI and MCP parity

The exit criterion is "the same document, target, and proposed operation
produce compatible plan and verification representations through Runtime, CLI
and MCP". `tests/test_runtime_parity.py` measures it against a corpus form;
this section records what "compatible" was made to mean and what changed to
make it measurable.

### One domain layer

`runtime/scripts/rt_core.py` now holds every operation. The three front ends
own only their own concerns:

| Front end | Owns |
| --- | --- |
| `rt_server.py` | JSONL framing, the initialize handshake, the unknown-field policy, cancellation, and which methods a connection can reach |
| `cli.py` | argument parsing and process exit codes |
| `mcp_server.py` | **deprecated (removed in 0.20)** — legacy Runtime-session JSON-RPC 2.0 over stdio shim; new MCP clients use `rigorloom mcp` (`rt_mcp.py`, see `docs/mcp.md`) |

A plan proposed through the CLI and a plan proposed over the server differ in
exactly two things: the `proposer` string the caller supplies, and the identity
fields every proposal has anyway.

### Two hashes, because one could not do both jobs

`planHash` covers the whole plan object — `planId`, `createdUtc`, `sessionId`,
`proposer` included. That is correct for what it is: the thing an approval
binds to (`resolve_approval` refuses a decision naming a different hash). It
is therefore never equal between two proposals, which makes it useless as a
parity measure.

So `OperationPlan` gained **`opsHash`**: `sha256` over the canonical
`{backend, boundSha256, ops}` — this document, this backend, these operations.
It is identical whenever the document, the target and the operation are
identical, whichever front end proposed it and whenever. Parity is stated
against `opsHash`; the approval binding stays on `planHash`. The parity suite
asserts both directions — same `opsHash`, and three *different* `planHash`es —
so the property cannot degrade into "every plan is the same plan".

### What the parity suite proves

- `opsHash` identical through server, CLI and MCP, and recomputable from first
  principles rather than merely equal;
- the plan objects field-for-field equal once identity fields are removed;
- validation returns the same verdict, hard codes, warn codes, staleness and
  `preflight.deferred` — proven on a clean plan *and* on a T30 anomaly;
- a refusal reads identically through all three doors, `data` included;
- a candidate applied from a CLI-authored plan and one applied from a
  server-authored plan have the same SHA-256;
- an MCP-authored plan, approved on the CLI and applied over the server, lands
  on that same SHA-256 — the cross-front-end handoff;
- the MCP tool surface equals a live agent registry minus `initialize`,
  derived from `RuntimeServer(entry="agent")` rather than from a list.

### CLI exit codes

`0` succeeded · `2` usage · `3` refusal · `4` internal. The fourth extends the
repository's 0/2/3 contract (`pipeline/scripts/checker_base.py:13-16`)
deliberately: an automation must be able to tell a refusal from a crash, and
collapsing them hides the crash. A successful exit does not imply verification
ran — `apply` reports `checks.ranAll` and `checks.acceptance` separately, and
`--require-checks` / `verify` are the fail-closed readings.

### MCP framing

Newline-delimited JSON-RPC 2.0, per the MCP stdio transport: messages are
newline-delimited and must not contain embedded newlines. `Content-Length`
header framing belongs to the Language Server Protocol, not to MCP, whose
second transport is HTTP rather than a header-framed pipe. The adapter
therefore reuses `rt_jsonl.read_raw_frame` unchanged, inheriting its size cap
and its duplicate-key and non-finite refusals. Implemented methods:
`initialize`, `notifications/initialized`, `ping`, `tools/list`, `tools/call`.
Nothing else is claimed — no resources, prompts, sampling or logging.

A domain refusal comes back as a tool result with `isError: true` carrying the
full structured payload, not as a JSON-RPC error: the model needs the escape
hatch the engine put in it.

### Method roster

`rt_core.AGENT_METHODS` and `rt_core.HOST_ONLY_METHODS` are the one roster.
`rt_server` asserts its handler maps match them at construction; `rt_agent_tools`
(re-exported by the deprecated `mcp_server` shim until `0.20`) derives its tool
surface from `AGENT_METHODS` and fails at import if a method
has no schema or a schema names a host-only method. Adding an agent method
therefore surfaces it on the CLI and in MCP, or breaks loudly.

`RuntimeCore.candidate_verify` is domain but deliberately NOT in `METHODS`: the
CLI's `verify` composes it, and the wire does not grow a tool for it.

### Still GAP after Phase 2

`artifact/exportTo`, `provider/configure`, `policy/set`, `workspace/snapshot`,
`workspace/restore`, `workspace/delete` and `verify/*` as protocol methods, and
descendant containment for child processes. `document/render`, the event stream
and renderer capability reporting closed in Phase 3 (§11).

---

## 11. Phase 3 — rendering, events, and the child interpreter

Three gaps the Desktop foundation recorded (`desktop/README.md`, "Runtime gaps
this phase hit"), closed in the order they block the product surface.

### 11.1 `document/render` — and when there is no page

```
document/render {sessionId, page?=0, dpi?=96, runId?, inline?=true}
```

**What can produce a page image today, without COM.** Only a PDF. PyMuPDF can
rasterise one and is importable in most installs, but it is an OPTIONAL
dependency (`pyproject.toml` extra `engine`), so it is imported
lazily inside the call and its absence is a reported state rather than a
startup error. An HWPX cannot become a PDF here: conversion is Hancom COM
(`engine/scripts/com_backend.py convert`) or LibreOffice, and this build runs
neither.

So the method renders when the session already HAS a PDF — because the opened
document is one, or because `runId` names a candidate that is one — and
otherwise returns a structured unavailable state. **There is no fabricated
layout.** A form scan knows a page's margins (`page_metrics`); it does not know
what the page looks like, and drawing a box from the one and calling it the
other would be a lie the Desktop would faithfully render.

`available: false` is a RESULT, not an error, because "there is no page image
for this document" is an answer the UI must draw. The reason comes from a
closed set:

| reason | means |
| --- | --- |
| `needs_conversion` | an HWPX; a converter would be required, and this build calls none |
| `no_rasterizable_artifact` | nothing here is a PDF |
| `rasterizer_missing` | a PDF is present but PyMuPDF is not importable |
| `artifact_missing` | a `runId` was named and its bytes are gone |

On success the response carries `pageCount`, `pageSize` in points, the dpi
used, and an `image` that ALWAYS has a session-relative `path` and inlines
base64 only when it fits under `MAX_INLINE_IMAGE_BYTES` (512 KiB, well under
the 1 MiB frame cap because base64 costs a third on top). Above that it says
`inline: false` with a reason rather than blowing the frame.

Naming a `runId` reads the receipt first, so a raster is never taken from a
candidate whose bytes drifted after publication.

**A raster is not evidence.** Every result carries
`evidence.class = "structural_only"` and `proofGrade: "none"`, using
`engine/scripts/document_evidence.py`'s closed vocabularies (`:40`, `:780`).
Rendering bytes tells you what they draw, not that they are the right bytes.

**Capability reporting.** `capabilities.render` has two rows.
`rasterizer` is a `find_spec` — cheap enough for the hot path.
`converter` is flatly `no` with a reason, whatever the machine has installed,
because a converter this build does not call is not a capability this build
has. The machine's actual inventory is opt-in:
`capabilities/list {probeRenderers: true}` runs
`pipeline/scripts/render_probe.py` in a bounded child and caches it for the
process. It is opt-in because it costs about eight seconds on the bench —
fine for a button, ruinous for `initialize`.

### 11.1b `document/renderPrepare` — making the PDF

```
document/renderPrepare {sessionId, timeoutSeconds?}      HOST ONLY
```

The step that turns an HWPX session into something `document/render` can
raster, and the only place in the Runtime that can reach Hancom. A human
clicks; a bounded child runs `engine/scripts/com_backend.py convert`; the PDF
lands at `<session>/derived/source.pdf` and is recorded against the source's
SHA-256 so it can never be served for a document it does not describe.

Four rules, each with a scar behind it:

1. **The user's original is never the input.** The conversion runs against the
   session copy. Hancom opens and re-saves documents; pointing it at the file
   the operator picked would put the one irreplaceable artifact under an
   automated editor.
2. **COM is serial and we never make room.** `tasklist` is checked for a live
   Hancom image name and a hit is `com_busy` — not a queue, and never a kill.
   `engine/scripts/guards.py:234-240` records what `--kill-stale` did the last
   time two sessions shared a machine: each one's `taskkill /F /IM Hwp.exe`
   killed the other's in-progress instance, four RPC crashes in a row.
   `pipeline/scripts/visual_verify.py:57-63` states the same rule. There is no
   kill path in `rt_convert`, and a test asserts that structurally (by AST, so
   the docstring may still explain the danger).
   An unreadable `tasklist` counts as busy, not as free.
3. **The child is bounded like every other child.** Same `run_child`, same
   environment allowlist, its own 30–900 s timeout. A hang is
   `convert_failed {timedOut: true}`, never a hung request.
4. **Absence is reported.** No Hancom is `needs_hancom` with the reason, and
   `capabilities.render.prepare` says so before anyone clicks.

Refusals: `needs_hancom`, `com_busy`, `not_convertible`, `convert_failed`.
Preparing twice is a no-op that reports `prepared: false`. Success appends a
`pdf.prepared` event.

**The live COM leg is not tested.** The suite may not start Hancom, so the
tests cover the ProgID probe, the tasklist parse, all four refusals, the
source-binding rule, the authority split, and the whole prepare → render chain
with `rt_convert.run_convert` substituted by a prebuilt PDF. One live smoke on
an operator machine is owed.

### 11.1c Tier 3 — our own renderer, and the label that says it is ours

The two tiers above both need a PDF, and a fresh install has neither: the
packaged sidecar carries no `pyhwpx`, so `renderPrepare` answers `needs_hancom`
on every machine that has not installed the office suite. That was honest and
it was also the whole page view — a refusal card, on the machine most people
will run this on.

`engine/scripts/own_render.py` draws an OWPML document without Hancom.
`runtime/scripts/rt_own.py` wires it in as a third tier, spawned through the
same `run_child` / `child_python` path as every other engine child, so the
frozen sidecar's interpreter role covers it and there is no second spawn
convention.

**Every render is now graded, whichever tier drew it.** One closed set
(`rt_own.RENDER_GRADES`), on the response and in `capabilities.render.grades`:

| grade | tier | means |
| --- | --- | --- |
| `hancom` | 1 | a PDF this machine's Hancom produced, then rasterised |
| `pdf` | 2 | a PDF that arrived as the document or as a candidate |
| `own-uncertified` | 3 | `own_render.py` — ours, and NOT certified |

The grade is read off the prepared record's `producedBy`, not off a kind
string, so a second converter cannot quietly inherit the word `hancom`.

A tier-3 answer carries `source.kind: "own_render"` (never `*_pdf`), the
engine's own `gradeMeaning`, `renderer.certified: false`, the sidecar's
`elementsSkipped` **verbatim**, and a `fonts` substitution summary. A renderer
that quietly omits a border and one that draws it are indistinguishable from a
screenshot; the list is the difference, so it travels with the page rather than
into a log.

**`needs_conversion` still means what it always meant.** It is what comes back
when tier 3 could not draw the document either, and it now carries an `own`
row naming which of `script_missing`, `not_own_renderable`,
`renderer_unavailable`, `render_failed`, `page_out_of_range` applies. A user
told only about the Hancom they do not have has not been told the actionable
half.

**Caching is bound to the bytes.** A render lands under
`<session>/derived/own/<sha16>-<dpi>dpi/` and is served back only for the digest
it was drawn from — the same rule `existing_pdf` enforces. Drawing the page
ourselves does not make it acceptable to serve it for a different document.

**Geometry, and what tier 3 honestly cannot give.** `document/pageGeometry`
answers from the same sidecar with `geometrySource: "own"` (the PDF path now
says `"pdf"`). The rects are real: `line_boxes` is every text line the renderer
drew, in device pixels, normalised by the page's own pixel size. The TEXT is
not carried — the sidecar records where each line was drawn, not what it said —
so `mapping.state` is `unavailable`, `seats` is empty, every span is
`confidence: "unmapped"` with `address: null`, and `charOffsets.state` is
`unavailable`. Nothing is re-derived by reopening the document and guessing
which line is which: a wrong address is the one failure this subsystem exists
to prevent.

Geometry reads the render CACHE only and never starts a render of its own; a
geometry call that drew its own page could hand back boxes for a page nobody is
looking at.

### 11.2 Events

Sessions now keep their own log at `<session>/events.jsonl`, appended on every
mutation: `session.opened`, `plan.proposed`, `plan.validated`,
`approval.requested`, `approval.resolved`, `plan.applied`,
`candidate.published`. This is a RUNTIME log; the report pipeline's own
`events.jsonl` (`modules/report/scripts/pipeline_ctl.py:857`) is a different
file about a different thing, and the two are deliberately not merged.

**The sequence is the line index, not a stored field.** Storing a sequence
number means allocating one, and an allocator is a second thing to keep
consistent. A line's position in the file is monotonic, gap-free and
duplicate-free by construction, so a cursor is safe across processes. A torn
trailing line (a crash mid-write) keeps its index and is skipped — indexes are
never reused, which is the property that makes `after: N` mean something.

Two surfaces, because two transports:

```
event/subscribe {sessionId, after?=-1, intervalMs?=250}   protocol-only
   -> {subscriptionId, ...} then notification "event" {subscriptionId,
      sessionId, event:{seq, at, kind, sessionId, detail}}
event/unsubscribe {subscriptionId}                        protocol-only
event/poll {sessionId, after?=-1, limit?}                 agent-safe, MCP tool
```

`event/subscribe` pushes notifications, which an MCP tool call has nowhere to
put — so `rt_core` gained a third roster, `PROTOCOL_ONLY_METHODS`: agent-safe
by authority, registered on both JSONL entries, absent from the MCP tool
surface. `event/poll` is the tool-shaped equivalent, so an MCP client is not
left without the events.

Delivery is poll-and-diff on a bounded interval (50–5000 ms), capped at 500
events per tick and 32 subscriptions per connection. The replay and every later
event are written AFTER the subscribe response, so a client always learns its
subscription id before the first event on it.

**A measured correction to §1 of this document.** The earlier claim that a
single `write` of one line to a handle opened `ab` is atomic is FALSE on
Windows: CPython's `O_APPEND` goes through the CRT, which emulates it by
seeking to the end and then writing. Four threads appending fifty lines each
produced 167 of 200 lines on this bench, silently, with no error raised. Event
appends therefore take a process-local mutex plus a real byte-range lock on a
sibling `.lock` file (`flock` on POSIX, `msvcrt.locking` on Windows). Anything
else in this program that appends to a shared file has the same bug.

### 11.3 `RIGORLOOM_CHILD_PYTHON`

`rt_engine` spawns every engine child under `child_python()`, which is the
environment variable when set and `sys.executable` otherwise. `sys.executable`
is the wrong default for a packaged host: in a frozen executable it IS the
host, so each child re-launches the application — the recursion the desktop
sidecar worked around with an argv convention.

A SET override that names no file is refused at `initialize` with
`child_python_invalid`, because the operator should meet a misconfiguration
there rather than twenty seconds into the first inspect. An unset or blank
value is not an override. `capabilities.childPython` reports the path, the
source (`override` or `sys.executable`) and the variable name.

### 11.4 `workspace/list` — withdrawn, not deferred

The desktop foundation asked whether a Workspace is a runtime object or a
shell-side grouping. It is neither, and §3.1 of this document is where the
confusion started: the "Workspace" described there is the REPORT PIPELINE's
workspace — `PIPELINE.md`, `APPROVALS.md`, `bundle/`, `output/` — which the
Runtime does not manage and has no method for.

What the Runtime has is `--root`: a store, one per connection, holding
sessions, plans, approvals and candidates. `session/list` enumerates it.
A `workspace/list` returning a single row for the root the caller already
passed would be surface without a concept, so it is withdrawn from the method
table rather than left as a GAP implying someone should build it. If a Desktop
Workspace turns out to be a grouping of sessions, that grouping is shell state
and should live in the shell.

### 11.5 Still GAP after Phase 3

`verify/*` as protocol methods (the domain has `RuntimeCore.candidate_verify`
and the CLI exposes it; the wire does not), `artifact/exportTo`,
`provider/configure`, `policy/set`, `workspace/snapshot`, `workspace/restore`,
`workspace/delete`, section and heading structure (desktop gap 6), descendant
containment for child processes, and last-writer-wins on plan and approval
records under one root — the event log is now locked, those records are not.

---

## 12. Page geometry — editing ON the page

The product has to become an editor that works on the rendered page, not beside
it. That needs two things the Runtime did not have: where the text IS, and
which editable address each piece of it corresponds to.

### 12.1 Why a separate method

`document/pageGeometry {sessionId, page?=0, runId?}`, agent-safe, not a field
on `document/render`. Three reasons, recorded because the alternative was
tempting:

- **render is per-zoom, geometry is not.** A raster is bytes at one dpi;
  normalized rects are the same at every dpi. Bundling them would re-extract
  every glyph position each time the user zooms.
- **The frame budget.** `document/render` already caps an inline image at
  512 KiB against a 1 MiB frame. A page of spans on top of that would not fit.
- **They cache differently.** Geometry is cached on the PDF's sha256; a raster
  is not cached at all.

### 12.2 It is the renderer's layout, never ours

Every rect comes from PyMuPDF reading a PDF that Hancom laid out. Nothing is
synthesized from `page_metrics`, and there is no approximate page box. Where
there is no PDF there is no geometry, reported through the SAME closed reason
set `document/render` uses (`needs_conversion`, `no_rasterizable_artifact`,
`rasterizer_missing`, `artifact_missing`) — so the Desktop's existing
unavailable state renders it with no new branch.

**Coordinates: normalized.** Every rect is `[x0, y0, x1, y1]` as fractions of
the page, origin **top-left**, y increasing downward — PyMuPDF's convention and
the one a raster is drawn in, so the client multiplies by its pixel size and is
done. `pageSize` carries the points if anyone wants them back.

**The unit is a line.** PyMuPDF splits a line at every font run, so a label set
in two weights would arrive as two fragments and match neither. Lines are what
a label occupies and what mapping matches on; `spanUnit: "line"` says so.

**And a line now says where each of its characters begins.** `spans[].charX` is
one normalized x per character of the line's own text, plus the last right edge
— so a click at a point resolves to an offset *within* the line rather than to
its front. It is the same coordinate system the rect is in, so a client
multiplies both by one pixel width. The page is read as `rawdict` rather than
`dict` to get it; the line inventory the two traversals produce was measured
identical across all ten corpus renders, 51 pages and 2,591 lines, before the
change was made, and a test asserts that rather than this paragraph arguing it.

The field is **absent** on any line whose boxes the render did not resolve
one-per-character and left to right — a ligature, a surrogate pair, a renderer
emitting boxes the text does not account for. A caret placed from a guess is a
cursor standing where the glyph is not, which is the same fabrication as a
synthesized rect, so a client snaps such a click to the line start and must be
able to *say* that it did. `charOffsets` on the answer reports `state`
(`read` / `page_too_dense`), how many lines carry offsets out of how many, and
the page's character count. `page_too_dense` is a bound on the FRAME, not on
the feature: past 20,000 characters on one page the offsets are dropped and the
reason is named, while every position stays exactly as it was — the corpus's
densest page is 2,982 characters, so this bounds the pathological case only.

On the corpus, 2,591 of 2,591 lines resolve. 2,508 also carry a single
`sizePt`; the 83 that do not are set in two sizes at once, and reporting one of
them would be a pick.

### 12.3 Address mapping, and what it refuses to do

Span text is matched against the session's form scan — anchor records and table
cells — after normalization by
**`pipeline/scripts/check_residue.normalize_text`**, imported rather than
re-derived. That function is the residue gate's own; a second whitespace rule
here would be a second vocabulary, and the two would drift the first time
either was tuned. A test asserts identity, not equivalence.

| outcome | meaning |
| --- | --- |
| `confidence: "unique"` | exactly one address matched; `address` is set |
| `confidence: "ambiguous"` | several matched; `address` is **null** and `candidates` lists them all |
| `confidence: "unmapped"` | nothing matched; `address` is null and the span still renders as non-editable text |

**Ambiguity is never resolved by picking one.** That is T41 exactly
(`engine/scripts/preedit.py:221`): one unscoped key overwrote five sibling
contracts in a six-contract pack, and every offline gate passed because the
label survived as a prefix. A click on an ambiguous label must ask, not guess.

A cell whose `text_preview` is truncated is **excluded** from the target set and
counted in `mapping.excluded.truncatedCells` — a 30-character prefix is a guess,
not a match.

### 12.4 Empty seats, which are the point

An empty fill seat has no text to match, and it is exactly the thing a user
wants to click. Each seat carries the method its rect was derived by, so the
Desktop can style certainty instead of implying it:

| `derivation` | how |
| --- | --- |
| `matched_text` | the seat already has text, and that text matched a span |
| `cell_borders` | the rules drawn on the page enclose a box alignment tied to this seat |
| `interpolated` | inferred from a uniquely-matched label in the same table row |

Interpolation places **only the seat immediately after a label**. With one
label and seven seats in a row we know where the first one starts and nothing
about the rest, and giving all seven the same rectangle would be six wrong
answers wearing a right one's clothes. The rest are **absent** from `seats`,
and the Desktop edits them in the tree — which is honest, where a guessed box
would put a caret where the text is not.

A drawn rect is only believed when it is neither a hairline nor most of the
page; the page frame is not a cell.

#### `cell_borders`: the grid Hancom actually draws

Text-based derivation placed **0 of 473** editable fill regions across the
whole corpus — 10 forms, 51 pages. An empty cell has no text, so nothing can
match it, and interpolation only ever reached a seat immediately right of a
mapped label in the same table row, which real Hancom layouts do not provide.
`cell_borders` is what makes on-page editing have a target at all.

**Hancom never emits a cell as a rectangle.** Every ruling arrives as a
stroked line segment, so each drawing's `rect` is a hairline and the sanity
floor discarded all of them. The grid is rebuilt from the segments:

1. **Segments → rules.** Axis-parallel segments are clustered on the cross
   axis (a border drawn twice is one border) and joined along it. Length is
   judged on the **joined** rule, never on the pieces: 12,045 of 13,972
   horizontal segments in the corpus are under 3pt with collinear gaps at
   0.4–0.8pt, because they are dashes. A dashed border encloses a cell.
2. **Rules → cells.** A cell is a **minimal** rectangle whose four sides are
   all actually drawn. Minimality is load-bearing: a page carries several
   independent tables, and a plain product of the x and y rule positions lets
   a lower table's vertical slice the upper table's columns into cells nobody
   drew. Each candidate therefore grows to its *nearest* closing partners.
3. **Cells → seats,** by alignment that has to be earned — below.

**Alignment is anchored, walked, and checked at every step.**

An **anchor** is a span that names exactly one table cell *and* whose drawn
cell carries that cell's text. The first half is a weaker reading of the
mapping than `span.address`, and it is deliberate: a form label is routinely
registered twice in the target set, once as an `anchor_record` and once as the
table cell it sits in, so `map_spans` correctly reports `ambiguous`. It is
ambiguous about what to **call** the span, not about where it is. A candidate
list naming one anchor and one cell names one place, so nothing is picked —
**two distinct cells still refuse, T41 untouched.** Across the corpus this is
the difference between 11 anchors and 336. It never writes to `span.address`
or `span.confidence`; the wire contract is unchanged.

From each anchor the drawn row band is **walked outward** in lockstep with the
row's declared cells. Every step must be adjacent (this box's right edge is
the next box's left edge) and must **agree with the text the page itself
shows** in that box: a labelled cell must show its label, and an empty fill
cell must be empty. The first step that fails ends the walk in that direction
and nothing past it is placed. An empty seat is trusted only because the
labelled cells walked to reach it were confirmed by the render.

Gating the *anchor* on its own cell text is what made this trustworthy: it
removed the last 31 wrong correspondences. An anchor that cannot verify itself
vouches for nothing. Where two anchors reach the same declared cell and
disagree about which box it is, that cell is refused rather than averaged.

**Measured result: 73 of 473 seats, all `cell_borders`.** Per form:

| form | pages | fill regions | seats |
| --- | ---: | ---: | ---: |
| admrul-gajokdolbom-hyuga-sinchengseo | 1 | 7 | 5 |
| gianmun-byeolji-1ho | 1 | 9 | 0 |
| gianmun-byeolji-2ho | 1 | 35 | 3 |
| jeongbo-gonggae-cheongguseo | 1 | 13 | 0 |
| jumin-deungchobon-sinchengseo | 3 | 5 | 1 |
| kstartup-jiwon-sincheongseo-saeopgyehoekseo | 22 | 125 | 55 |
| moel-pyojun-geunrogyeyakseo-2013 | 7 | 3 | 0 |
| moel-pyojun-geunrogyeyakseo-2025 | 7 | 0 | 0 |
| nrf-gyeolgwa-bogoseo-yangsik | 2 | 5 | 1 |
| saeopja-deungnok-sinchengseo | 6 | 271 | 8 |
| **total** | **51** | **473** | **73** |

Audited on those same renders: every placed seat **is** one of the
reconstructed cells, every one of them is empty in the render, and no two
overlap. The ground truth is real Hancom output — `com_backend.py` driving
Hancom Office 13.0.0.2986, `docs/research/xc1-conversion-bench.md` §4. Where
those renders are absent the corpus tests **skip with a named reason** rather
than validating a border-finder against a fixture this repo drew itself.

#### Why a seat is absent, per page

`seatAbsences` counts a closed reason set, so the Desktop can say why a seat
has no box instead of implying one:

| reason | meaning |
| --- | --- |
| `no_drawn_grid` | the page draws no closed cell at all |
| `no_anchor_on_page` | nothing of this table was identified here (it may be on another page) |
| `no_anchor_in_row` | the table is anchored on this page, but the walk never reached this row |
| `grid_gap` | no drawn cell adjacent where the next declared cell should be |
| `cell_mismatch` | the drawn cell there carries text contradicting the declared cell |
| `alignment_failed` | two anchors disagree, or an anchor failed its own text check |

`drawnCells` reports how many closed cells the page yielded, which separates
"this form is not ruled" from "this form is ruled and we could not align it".

### 12.5 Cache

Keyed on `(pdf sha256, page)`, held per `RuntimeCore`, bounded at 64 entries
with FIFO eviction. The answer reports `cache.hit` and `cache.key`. New PDF
bytes are a new key, so a re-prepared document never serves stale positions.

### 12.6 Still GAP here

`cell_borders` closed the "seats not adjacent to a label" gap and was
validated against real Hancom renders. **400 of 473 fill regions still get no
seat**, and the reasons are structural, not tuning:

- **148 fill regions sit in tables with no anchor anywhere.** Every text-
  bearing cell in them is either ambiguous across several distinct cells or
  excluded as truncated, so there is nothing to align from. This is the
  largest single block and it is where the next real gain is.
- **Truncated previews cannot anchor.** A cell whose `text_preview` is a
  30-character prefix is excluded from the target set — 34 or 35 such cells in
  each of the larger forms. The prefix can still *refute* a correspondence
  during the walk, and it does, but it cannot establish one. Prefix matching
  would be exactly the guess §12.3 refuses.
- **Unruled forms place nothing, correctly.** `gianmun-byeolji-1ho` is ruled
  with underlines rather than boxes: 6 horizontal rules and 4 verticals on the
  page, so almost nothing closes. Its 9 fill regions are absent and that is
  the right answer. `jeongbo-gonggae-cheongguseo` has 25 horizontal rules and
  9 verticals, and its label column has no left border on the body rows, so
  its 13 regions are absent too. A form the renderer does not enclose cannot
  be seated by reading enclosures.
- **The walk does not cross a gap or a merged cell.** It stops at the first
  box that is not adjacent or whose text disagrees, so a row with a rowspan
  neighbour or an unruled middle stretch places only the run it verified.
  Propagating a constant row offset down the table was tried and measured: it
  added 4 seats and could not be checked as tightly, so it is not in.
- **Alignment is per page.** A table continued onto another page is anchored
  again there or not at all; `no_anchor_on_page` covers both that and a table
  simply living elsewhere, and does not distinguish them.
- **Sub-line addressing** — *closed for the caret, still open for the edit.*
  `charX` (§12.2) resolves a click to a character offset within the line, on
  all 2,591 corpus lines. What no offset reaches is a *sub-run* edit: the
  operation that writes a paragraph line is `set_run`, which replaces a whole
  run, so an offset positions the caret and the text around it is rewritten
  entire. A run is not a line either — the two coincide only where a paragraph
  holds exactly one run, which is the condition a client has to check for
  itself against `document/readRegion` (see §12.7).
- **Multi-page seats.** Geometry is per page; a seat is looked up on the page
  it is asked for.

**Not proven:** whether a *filled* document (rather than a blank form) still
aligns — every corpus render is a blank form, and a filled cell changes what
`cell_agrees` sees. Whether the tolerances hold for renderers other than
Hancom Office 13.0.0.2986; there is one Hancom install on the measuring
machine, so renderer-version sensitivity is untested.

### 12.6a Filling under a printed label (`fill_cell.belowLabel`)

Many forms print a field label at the top of a tall cell and leave the value
to be written below it (정보공개 청구서: `성명(…)`, `주소(소재지)`, 전화번호).
`fill_cell` with `belowLabel: {label, previous?}` and `lines` writes there:

- `label` is the cell's leading paragraph texts joined with `"\n"`. Those
  paragraphs must exist, hold no object and equal it exactly; they are kept
  byte-identical. A cell whose first paragraph is blank is refused at
  validation (`op_field_invalid`): that is an ordinary fill.
- The value paragraphs are every paragraph after the label. They are refused
  when one holds an object or a field, and when their current text (trailing
  blank paragraphs ignored, whitespace-insensitive) is not `previous`
  (default `""`), so a value nobody read is never overwritten.
- Line *k* goes into value paragraph *k*, keeping that paragraph's own run
  charPr; further lines go into clones right after it (of the first value
  paragraph, or of the label's last paragraph with the document's body
  baseline charPr, never the label run's). Surplus value paragraphs are
  emptied, not deleted. Re-filling with `previous` set to the old value
  replaces it.
- `belowLabel` needs `lines`, not `text`, and cannot be combined with
  `overwrite`. The label run's T30/T127 findings do not apply; the engine runs
  the T30 check on the runs the value takes. It maps onto `fill-cells
  --below-label ROW,COL=LABEL [--below-label-previous ROW,COL=TEXT]`.
- The editor queues one for a label-top cell (§3.4) when its label lines are
  kept exactly and only the lines under them change (`label` = the cell's
  first `labelTop.paras` lines, `previous` = the lines that were under them).
  Other printed cells keep the edit of their own text. The side pane of the
  first editor and find/replace route an edit of a label-top cell the same
  way, so none of the three writes over the label. Text typed on the label's own line, or a change
  to the label, stays an edit of the cell's text. Undoing it is a
  below-label fill too: same `label`, `previous` = the value now under it,
  `lines` = the value before (`[""]` when there was none). When the original
  cell had no value paragraph, the paragraphs the fill added stay, emptied.

### 12.7 Typing into a paragraph line, with the operations that exist

A seat is a cell and `fill_cell` writes it. A **paragraph** line is the other
half of "editing on the page", and there is no `replace_paragraph_text`
operation — there is `set_run` (§3.6, `engine/scripts/preedit.py:2464`), which
replaces one run at `(atPara, run)` and preserves its `charPrIDRef`. Nothing
new was added to the registry for this: a client reaches a paragraph edit
through the operation that is already there, or it does not reach it.

What that costs is a check the client must make itself, because the geometry
answer alone cannot make it:

1. The span must be `confidence: "unique"` with an `address.kind == "anchor"`
   carrying an `atPara`. Ambiguous stays ambiguous; §12.3 is untouched.
2. `document/readRegion {atPara}` must return **exactly one run**, and that
   run's text must equal the span's after the same normalization the mapping
   used. A paragraph of several runs has no single run the line names, and
   `set_run` addresses runs — so the honest answer there is a refusal, not the
   first run.

**Measured on the corpus**, ten forms and 51 real Hancom-rendered pages: 376
spans map uniquely; 365 of them are paragraph addresses and 11 are cells. Of
the 365, **314 resolve to exactly one run whose text is the line** and are
therefore addressable; 51 are multi-run paragraphs and are refused. No
paragraph failed to return an inventory and no run's text disagreed with its
line. Against 73 empty seats, that is the difference between 73 places on a
page a person can type and 387.

`charX` positions the caret inside such a line, but the write is still
run-wide: `set_run` carries the whole new text. An offset therefore says where
the cursor goes and what the user is editing around — it does not make the
operation a splice, and a client must not describe it as one.

When `set_run` (or `replace_at_cell` with `mode: "replace"`) writes the new run
value, `preedit` aligns the old plain-text run and the new value by their
common prefix `p` and capped common suffix `s` (`p + s <= min(len(old), len(new))`,
changed region `[p, len(old) - s)` -> `[p, len(new) - s)`):
- Inline elements inside `<hp:t>` (`<hp:fwSpace/>`, `<hp:lineBreak/>`,
  `<hp:tab .../>`) at offsets in the unchanged prefix or suffix (including the
  region edges) are re-emitted verbatim in original order, and
  `PageGateway._preview` narrows the doc-core replacement range to the same
  changed region so `U+3000`, `"\n"` and `"\t"` outside the changed region
  survive in the preview.
- A preview cell op is `{at: "tN/rR/cC", text}` (a whole-cell set) or
  `{at, before, text}`. With `before`, when neither text has a line break and
  the cell is one paragraph whose text still equals `before`, the preview
  sets only the changed region of that paragraph, so the cell's other runs
  keep their character shapes. Otherwise, including when the cell cannot be
  read, it is the whole-cell set; a stale head still fails the preview.
- A preview of a fill under the printed label (§12.6a) is
  `{at: "tN/rR/cC", text, belowLabel: {label}, lines}`: `text` is the whole
  cell as the editor shows it, `lines` the value lines the plan op carries.
  When the cell's first paragraphs read as `label`, the preview sets the
  paragraphs apply writes: the value paragraphs under the label take `lines`
  in order, the ones left over are set empty, and lines past the last value
  paragraph are typed as line breaks after it (after the label when the cell
  has no value paragraph). The label paragraphs are not touched. When the
  cell cannot be read or does not start with the label, it is the whole-cell
  set of `text`, and apply refuses the same mismatch.
- Tags strictly inside `[p, len(old) - s)` are dropped and logged to `stderr`
  (or recorded under `dropped_inline` on the scan record entry when Tier A
  scans occurrences with a log); if an edit in one run changes two separate
  places, the tags between them fall inside the changed region and are dropped.
- When there is no common prefix and no common suffix (whole run replaced, or
  an empty replacement value), every boundary tag at offset `0` and offset
  `len(old)` (`<hp:fwSpace/>` included) is kept: a separator the editor cannot
  show cannot be removed through a run edit.
- Range-mark pairs (`<hp:markpenBegin .../>` / `<hp:markpenEnd/>`,
  `<hp:insertBegin .../>` / `<hp:insertEnd .../>`, and
  `<hp:deleteBegin .../>` / `<hp:deleteEnd .../>`, paired by `Id` or `TcId`
  when present or in order otherwise) never leave a half pair or an empty pair:
  both inside wrap the replacement changed text (or both are dropped if the
  replacement changed text is empty); one inside and one outside moves the
  inner mark to the changed-region edge on its side. A mark whose partner sits
  in another run is moved the same way, never dropped.

---

### 12.8 Object boxes in the engine's page geometry

The engine's page geometry (`rt_doc.geometry`, the editor's engine pages) gives
boxes of kind `para`, `line`, `table`, `cell` and `place`, and one more kind for
an inline object the engine's renderer does not draw: `{"at": null, "kind":
"object", "object": "chart", "rect": [x, y, w, h], "text": ""}` (hwp-engine
a456d5b or later). It has no address: it is not a place for the caret,
for marks or for hit testing, and the editor keeps it out of its address map.
The editor draws a non-interactive label on it (차트: 이 화면에는 그리지
않습니다) so the empty space on the page is explained.

## 13. Distribution-module checkers on the wire (gap 17)

Six distribution modules declare eighteen checkers on disk. The Runtime knew
about none of them: there was no method that named a module contribution, so
the Desktop's 작업 팩 panel was a declaration viewer with a 준비 중 label and
the whole report-pipeline product sat behind one missing wire
(`desktop/README.md` runtime gap 17). Two methods close it.

```
module/list  {}                                                    -> the installation
module/check {sessionId, module, checkers?, runId?, timeoutSeconds?} -> a report
```

### 13.1 Both are agent-safe, and why that was the harder answer

Host-only was the safe default and would have been wrong. The argument, in the
order it was actually checked:

1. **The checker contract is a verdict producer.** One JSON object on stdout,
   exit in {0, 2, 3} (`pipeline/scripts/checker_base.py:13-16`). Measured
   across all eighteen declared checkers rather than assumed: the only write
   path any of them has is `--out`, and this caller never passes it.
2. **The subject is a copy anyway.** Every call materialises the document into
   `<session>/checks/<callId>/subject/`, runs the child with that directory as
   its cwd, and deletes the directory in a `finally`. The session copy, the
   published candidate and the operator's original are unreachable *by
   construction*, which is what turns "read-only" from a hope into a property.
   A future module whose checker does write is contained to scratch.
3. **It decides nothing.** No candidate, no plan state, no approval. One
   `module.checked` event, exactly as agent-safe `plan/propose` appends
   `plan.proposed`.
4. **Spawning a repo script on an agent call is already the norm.**
   `document/inspect` runs `form_inspect`. What is new is that the script is
   module *payload* — and the authority for that is **enablement**, an
   install-time operator act recorded in `modules/enabled.yaml` that no wire
   call can change. A module nobody enabled cannot be run by anybody, and
   `module/check` on one is `capability_unavailable` naming what is enabled.

The value is on the same side: the point of an agent proposing an edit is that
it can check its own work before asking a human to approve it. A host-only
checker would put the only quality signal on the far side of the gate it is
supposed to inform.

**Residual, not glossed.** A child is bounded (wall clock, captured output,
environment allowlist) and killed on timeout; it is not *contained* — no
process group, no Windows Job, the same gap `rt_engine` records and
`capabilities.unavailable.descendantContainment` reports. A checker that writes
to an absolute path outside its cwd is not stopped by anything here. It is only
kept away from the session's own bytes.

### 13.2 What may be run: a declaration, never an inference

A session holds a **document**; half the shipped checkers take a report
**workspace** directory. Core may not tell them apart by name — rule 1 of
`modules/README.md` — and inferring it from a checker's argparse would be a
second reader of a contract that already has one. So the declaration carries
it: `provides.checkers[].subject` is `document` or `workspace`, and
`enabled_checkers()` reports `None` when a module has not said.

| `subject` | `module/check` |
| --- | --- |
| `document` | runs it: `python <script> <scratch copy> [--baseline <copy>]` |
| `workspace` | `skipped`, reason `needs_workspace` |
| absent | `skipped`, reason `subject_undeclared` |

Guessing was the alternative and it is worse than either skip: handing an
`.hwpx` path to a workspace checker yields a verdict about an empty directory
that reads exactly like a finding about the user's document.

### 13.3 Baseline, supplied where it is true and only there

A checker declaring `wants: [baseline]` is comparing the artifact against the
blank form it came from. With `runId`, that form is the **session source** by
construction — `rt_apply` reads it and writes the candidate — so the Runtime
supplies it as `--baseline` and the row is complete.

Without `runId` the subject *is* the source, and a document is never its own
baseline. The checker still runs, and the row says so: `wantsUnsatisfied:
["baseline"]`, `partial: true`, and `acceptance` is false. This diverges from
the evals harness, which skips such a check outright (`evals/cleanroom.py`),
and the reason for the divergence is the difference in what the two return: the
harness sees an exit code, where a thin verdict really is a silent pass, while
this returns the checker's own rules including its `skipped` rows, where the
thinness is the most visible thing in the answer. Refusing to run would leave
the Desktop with nothing to show for a document that has no candidate yet,
which is every document at the moment a person opens one.

### 13.4 The result: VerificationReport-shaped, and never a fabricated pass

`checks[]` carries one row per selected checker with `state` in
`ran` / `skipped` / `unavailable` (`rt_codes.CHECK_STATES`), a `reason` from a
closed set when it is not `ran`, and for a run: `ok`, `verdict`, the checker's
own `counts`, and `findings[]` normalized to `{severity, code, message,
location, address}`. `severity` is `hard`, `warn`, or `skipped` — a rule the
checker itself could not decide is kept as a finding, because "this rule did
not decide" is the fact a reader needs most and the one a bare pass hides.
`address` is the finding's place translated into the Runtime's own addressing
(`{table,row,col}` or `{atPara}`) when a translation exists, and `null` when it
does not: never a half-address that would select the wrong cell.

| not-`ran` reason | meaning |
| --- | --- |
| `subject_undeclared` | the declaration does not say what its input is |
| `needs_workspace` | it takes a report workspace; a session is a document |
| `spawn_failed` | the interpreter or the script would not start |
| `timed_out` | exceeded its bound and was killed |
| `missing_dependency` | the child died on an import this machine lacks |
| `usage_error` | exit 2 — we called the checker wrongly |
| `no_verdict` | exited, but printed nothing this is willing to read as one |

`acceptance` is true only when every selected checker **ran**, reported clean,
**and** had every input it declares it needs — `visual_verify`'s rule
(`pipeline/scripts/visual_verify.py:42-47`) applied one level up, the same way
`rt_apply.verification_report` applies it to the offline gate. `ranAll` is the
separate fact, so a caller can tell "nothing ran" from "something failed".

### 13.5 Bounds

`timeoutSeconds` bounds **each** checker (default 120s = `CHILD_TIMEOUT_SECONDS`,
clamped to [1, 600]); a hung checker is killed and reported `timed_out` while
the rest of the pack still runs. A call may select at most 64 checkers and a
row carries at most 200 findings per severity, with the overflow counted rather
than dropped silently. `bounds.worstCaseSeconds` publishes the composite so a
caller never has to multiply for itself.

### 13.6 Where modules are read from

`RIGORLOOM_MODULES_ROOT` overrides the modules directory (precedent:
`pipeline/scripts/personalization_ctl.py:128`) and `RIGORLOOM_MODULES_ENABLED`
overrides the enablement file — a packaged host installs modules beside the
application rather than inside a checkout, and a test needs an enablement that
is not the operator's own. Both default to this checkout.
`capabilities.modules` reports which was used, and reports a malformed
`module.yaml` as a *reason* rather than raising: one broken declaration in
someone's install must not make the connection unopenable.

`module/list` returns script paths **relative to the modules root**. An
absolute path is the operator's directory layout, and there is no reason for it
to cross a wire an agent reads.

### 13.7 Still GAP here

- **Workspace checkers have no session.** Twelve of the eighteen are skipped by
  construction, because the Runtime has no workspace concept at all. The honest
  fix is a workspace session kind, not a directory guessed from a document.
- **`--pack`, `--vocabulary`, `--mode`.** Every checker gets its own defaults;
  the Runtime passes none of them. A pack instance is operator state
  (`personalization_ctl`) and there is no wire surface for it (`policy/set` is
  still GAP), so passing one would mean inventing that surface here.
- **Containment.** As above: bounded, killed, not contained.

---

## 14. The typeface name (gap 16)

`document/inspect` reported a seat's shape as a charPr **ID** and reported a
height only for the two document-level shapes. No name for the face was on the
wire anywhere, so the Desktop editor toolbar showed an integer where a 글꼴
control belongs and could not become a real one even read-only: a dropdown
reading 맑은 고딕 because that is what toolbars usually say would be a
fabrication in the one place this application must not fabricate.

The header already carried both halves. `charPr/fontRef` names a font id per
language; the `fontface` tables name the face for that id. Nothing joined them
except `form_inspect --baseline`, whose answer is a document-wide **set** of
font names and therefore can never say what *this* run is set in.

`form_inspect` now publishes the join as `charpr_faces` — `charPr id -> {lang:
face}` — and five fields carry it:

| field | on |
| --- | --- |
| `summary.baselineCharPr.face`, `summary.blackCharPr.face` | the document-level shapes |
| `regions[].charPrFace` | the shape a fill seat inherits |
| `regions[].charPrSuggestedFace` | the shape the T30 preflight suggests instead |
| `document/readRegion` → `regions[].runs[].charpr_face` | the shape a paragraph RUN carries |
| `graph.tables[].cells[].textCharPrFace` | the shape a cell's own text is set in, for any cell with text, fill seat or not (`textCharPr` names the charPr: the first run in the cell's own paragraphs whose text is not whitespace) |

The header's declared size travels beside three of them, from the profile's
`charpr_heights` (`charPr id -> height_pt`): `regions[].charPrHeightPt`,
`regions[].runs[].charpr_height_pt` and `graph.tables[].cells[].textCharPrHeightPt`.
Each is absent when the header declares no height for that charPr. The header's
declared text colour travels on each `readRegion` run from the profile's
`charpr_colors` (`charPr id -> color`): `regions[].runs[].charpr_color`, absent
when the header declares no colour for that charPr.

The `readRegion` run field arrived with the caret (§12.7). Every shape the wire could name
was one a cell inherits, because a cell was the only thing the editor could
open; a caret standing in a paragraph run had no name to print but the integer.
The join is the same one — spelled `charpr_face` because every other key on a
run object (`charpr`, `color_anomaly`) is the engine's own spelling, and one
mixed vocabulary across two objects costs less than two inside one.

**Per language, because the document is.** Hangul's own font dialog has
separate 한글 and 영문 faces and a 기안문 declares different ones — the corpus
form sets `hangul` to 한양중고딕 and `other` to 한양신명조. Collapsing them to
one name would be a guess about which of two declared truths the reader meant.
A language whose id resolves to no face is **absent** from the map: the header
did not say.

**Two absences, kept apart.** A `face` of `null` means *this document declares
no resolvable face for that charPr id*. `summary.typefaces.state` is the other
fact: `read` when the profile carries a mapping at all, `unavailable` with a
reason when it does not — a profile written by an older scan, for instance.
One null cannot carry both, and a UI that conflated them would tell a user
their document names no fonts when the truth is that nothing looked.

Nothing is inferred and nothing is defaulted; a test reads the corpus form's
own `header.xml` and asserts every name that reaches the wire appears in it.

The field is not decoration. On the corpus 기안문 a fill seat inherits charPr
11 (돋움체) while the preflight suggests charPr 23 (한양중고딕) — before this
the two were two integers, and no caller could see that filling the seat as-is
would print in something other than the body face.

### 14.1 Still GAP here

- **Size and weight are still partial.** A height is reported for the two
  document-level shapes only; a seat's charPr — or a run's — carries an id and
  now a name, but no point size of its own. `spans[].sizePt` (§12.2) is a
  *different* fact and must not be presented as this one: it is the size the
  RENDERER drew that line at, read out of the PDF, not the size the header
  declares for the shape. A client that shows both must label which is which.
- **No writing.** This is a read. Setting a face means a charPr the document
  does not have, which is a `preedit` question, not a protocol one. So the
  toolbar over a caret is read-only in exactly the way it was over a seat, and
  E1.3's formatting *changes* wait on that question being answered.

---

## 15. Candidate lineage, reads on a candidate, and proving a reversal (E1.4)

### 15.1 The defect this closes

Until this slice `plan/apply` chained every operation from `session.source`.
Two applies in a row therefore produced two SIBLINGS of the source, not a
chain: the second candidate silently did not contain the first candidate's
edit, and exporting it lost work the operator had already approved. There was
no lineage to walk, so there was also nothing an undo could be the inverse OF —
`plan/apply` ordered operations *within* one plan and nothing ordered plans.

`docs/plans/hangul-editor-endgame.md` §2 E1.4 assumed "the receipt chain
already orders operations". It did not. It does now, and the ordering is a
declared parent rather than a timestamp.

### 15.2 `plan/propose` gains `baseRunId` and `reverses`

| Param | Meaning |
| --- | --- |
| `baseRunId` | the published candidate these ops are chained onto. Omitted = the session source, which is the pre-E1.4 behaviour byte for byte. |
| `reverses` | `{runId}` — this plan undoes that candidate. A CLAIM, recorded, never derived. |

A based plan's `boundSha256` is the base candidate's digest, so `opsHash` still
means "this document, this backend, these operations" and the Phase 2 parity
property (§10) is unchanged — the subject is still exactly one digest.

`plan/validate` follows the plan's own subject: a based plan is profiled
against its base candidate, because the second edit of a paragraph addresses
runs the first edit produced. Such a plan can never be `plan_stale`: a
published candidate is immutable. That is the honest reason, not an exemption.

The plan payload and the receipt both carry `base` and `reverses`, `null` at
the root of a chain. Nothing is ever deleted or rewritten: an undo is one more
candidate, and history is append-only.

### 15.3 `document/readRegion` gains `runId`

Reads the named addresses out of a published candidate instead of the session
source. The candidate is resolved through `receipt/read`, so its bytes were
re-verified against their binding before anything profiled them.

Every answer — source or candidate — now carries `subject: {kind, sha256,
runId?}`. A caller that asked for a candidate and silently got the source would
draw the wrong "before" and call it proof.

This is what makes an undo *derivable*: the value a reversal must restore is
read off the chain through the runtime's own reader, never out of client
memory.

### 15.4 `candidate/compare` — where a reversal is PROVEN

Agent-safe read. `{sessionId, runId, against?: {runId} | {source: true},
regions?}`.

Both sides are re-read through `form_inspect` from receipt-verified bytes, and
each address reports `{left, right, equal}`. Two levels of equality, kept
apart because they are different facts:

- `regionsEqual` — the addresses asked about hold identical text. This is what
  "the undo restored the value" means, and what an inverse must satisfy.
- `artifactEqual` — the two documents are the same bytes. An edit and its
  inverse will normally NOT reach this: `preedit` rewrites XML and rezips, so
  member order and zip metadata move even when every character is restored. It
  is reported rather than hidden, and `artifactEqual: false` beside
  `regionsEqual: true` is the normal, honest outcome for a reversal.

`equal` is `null` — never `false`, never `true` — for an address neither
profile returned: the comparison did not happen, and a caller must not read
that as a match. `regionsEqual` is `null` when nothing was compared.

### 15.5 `candidate/list` carries the lineage

Each row gains `sha256`, `bytes`, `createdUtc`, `planId`, `base`, `reverses`,
`acceptance` and `opKinds`, read from the receipt on disk, so a history view is
one call rather than one per candidate. Ordered by `createdUtc` — a directory
listing is alphabetical by a random hex id, which is not history.

The listing does **not** re-hash the artifact. `receipt/read` is the verifying
read and `candidate_hash_mismatch` is its refusal, so every row states
`verified: false` rather than leaving the reader to assume.

### 15.6 `document/renderPrepare` gains `runId`

Converts a published candidate instead of the session copy, into
`derived/candidate-<runId>.pdf`, bound to the candidate's digest in a separate
`derivedPdfByRun` map so a candidate's PDF can never be served as the source's.
`document/render` with the same `runId` prefers that prepared PDF
(`artifactKind: "candidate_prepared"`) and otherwise still answers
`needs_conversion`.

Rule 1 of `rt_convert` is unchanged: the subject is the session copy or an
artifact under `candidates/` that `read_receipt` already verified. No path from
a client is ever opened.

### 15.7 Still GAP here

- **No `head`.** The runtime records parents; it does not record which
  candidate a session is "on". A chain can fork — two plans may name the same
  base — and the runtime will publish both without complaint. Deciding what the
  document IS remains the client's, which is why the desktop's 기록 panel makes
  the head an explicit selection rather than a silent state.
- **`reverses` is unverified at propose time.** The runtime records the claim
  and offers `candidate/compare` to check it afterwards. It does not refuse a
  plan that declares a reversal and then does something else — proving that at
  propose time would mean executing the ops, which is precisely what
  `plan/validate` may not do (§3.7).
- **No inverse derivation.** The runtime will not build the inverse of a plan
  for you. `fill_cell` and `set_run` are invertible by reading the previous
  value; `delete_guides` is not, and a protocol that offered "undo any plan"
  would have to lie about that one. The client derives what it can and the
  runtime proves the result.
- **Comparison is byte-exact.** `normalizer: "exact"` — there is no
  `check_residue.normalize_text` in this path, so two texts that differ only in
  whitespace compare unequal. Correct for a reversal, and stated so a caller
  does not read it as a semantic match.
