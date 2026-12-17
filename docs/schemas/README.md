# BrownKit JSON Schemas

Draft-2020-12 schemas for the load-bearing JSON artifacts. These are
the stable contracts between phases — commands and downstream tools read
and write against them.

| Schema | Written by | Consumed by |
|---|---|---|
| [`context.schema.json`](context.schema.json) | `/init` | every phase |
| [`workflow.schema.json`](workflow.schema.json) | all phases | `/finish`, reports |
| [`qa-context.schema.json`](qa-context.schema.json) | `/discover` (D6a) | `/assess`, `/report`, `/generate` |
| [`unified-risk-map.schema.json`](unified-risk-map.schema.json) | `/assess` (Phase 4–6) | `/report`, `/generate`, `/finish`, dashboards |
| [`manifest.schema.json`](manifest.schema.json) | `/finish` | external consumers (CI, dashboards) |
| [`index.schema.json`](index.schema.json) | `evidence-index` (files, provenance and per-area freshness) | `evidence-tree`, `evidence-decision`, `validate-evidence`, people, CI |
| [`log-entry.schema.json`](log-entry.schema.json) | `evidence-index` and `evidence-decision` (one line of `log.jsonl` per run or decision) | people, CI |
| [`fp-decisions.schema.json`](fp-decisions.schema.json) | people (a review of an earlier cycle) | `/assess --fp-review`, `evidence-decision import-fp-review` |
| [`threats.schema.json`](threats.schema.json) | `/assess` (Phase 1, one file per capability) | `/gate` (`gate-verdict`), `/report`, `/generate`, `validate-evidence` |
| [`testability-findings.schema.json`](testability-findings.schema.json) | `/scan` (QS3) | `/discover`, `/assess`, `/generate`, `validate-evidence` |

[`frontmatter.md`](frontmatter.md) and
[`frontmatter.schema.json`](frontmatter.schema.json) define the provenance
block at the top of BrownKit's own markdown artifacts, and the decision
records in `decisions/`. It is not a JSON artifact: the schema describes
the block after parsing.

## Validating manually

```bash
pip install check-jsonschema
check-jsonschema --schemafile docs/schemas/qa-context.schema.json evidence/qa/qa-context.json
```

Or with `ajv` in JS projects:

```bash
npx ajv-cli validate -s docs/schemas/unified-risk-map.schema.json -d evidence/risk/unified-risk-map.json
```

## First-class "not-collected"

The QA-context and unified-risk-map schemas intentionally allow `null` for
absent measurements and `"unknown"` / `"partial"` for composites with
missing inputs. These are **not** validation failures — they are signals.

Phases that substitute `0` or `"none"` to keep a field numeric violate the
methodology and will be flagged by `/finish` acceptance validation.

## Confidence

Every threat finding (`T-…`) and testability finding (`TB-…`) carries
`confidence`, one of:

- `HIGH`: executable code at the cited line itself shows the issue or the
  control: a call, an assignment, a config value. Never for an import, a
  comment, a docstring, or a string in a test fixture or an example.
- `MEDIUM`: a pattern in the code strongly suggests it, but the full path
  isn't shown (the call is there; where its input comes from isn't).
- `LOW`: inferred, theoretical, or dependent on runtime configuration. A
  finding based on a comment, a docstring, a name or an example value is
  `LOW` at most.

A `HIGH` threat requires at least one evidence entry with a source file
and a line (`line` or `lines`). A signals file under the evidence folder,
cited by `finding_id`, doesn't count: it records that a pattern was seen,
not the code.

`validate-evidence` checks every finding (acceptance criterion 8): a
missing value, or any value other than these three uppercase words, fails
the criterion and names the finding. A `HIGH` threat without a source line
gets a `high-confidence-without-source` advisory, which doesn't change the
criterion.

## Versioning

- `schema_version` in each document is a `const` string (currently `"1.0"`).
- Breaking changes bump the major version and introduce a new schema file
  (`qa-context-v2.schema.json`, etc.). Old runs remain valid against their
  original schema.
- Additive changes (new optional fields) are allowed in-place.
