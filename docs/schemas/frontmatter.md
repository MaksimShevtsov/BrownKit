# BrownKit frontmatter

Some markdown files under `evidence/` start with a small YAML block that
records where the file came from. This page defines that block. The
machine-readable form is [`frontmatter.schema.json`](frontmatter.schema.json).
It describes the parsed block, not the file.

```yaml
---
id: reports/dev-report
title: Dev report
phase: report
produced_by: speckit.brownkit.report
brownkit_version: 1.3.0
created: 2026-12-15T10:02:11Z
source_commit: 3f9a2c1e9b7d
source_dirty: false
inputs:
  - discovery/domain-model.md@sha256:1a2b3c4d5e6f
  - discovery/coverage.md@sha256:9f8e7d6c5b4a
status: collected
links:
  - ../discovery/domain-model.md
---
```

## Keys

Keys always appear in the order below. Only `id`, `phase`, `produced_by` and
`brownkit_version` are required.

| Key | Meaning |
|---|---|
| `id` | The file's path inside `evidence/` without its extension. Stable across runs. |
| `title` | A fixed name for this kind of artifact, taken from BrownKit's artifact registry. It's never copied from a heading in the document, so it can't drift when the body is edited. It never contains a capability ID or the words "Security Context" or "QA Context". Those strings are what the gate and the acceptance check search for in the body. `discovery/domain-model.md` has no `title`. |
| `phase` | The pipeline phase that owns the file: `init`, `scan`, `discover`, `report`, `assess`, `generate`, `scaffold`, `finish`. Navigation files that BrownKit generates use `index`, and decision records use `decision`. |
| `produced_by` | The command (`speckit.brownkit.<phase>`) or script (`evidence-index`, `evidence-decision`) that wrote the block. |
| `brownkit_version` | The BrownKit version that wrote the block. |
| `created` | When the current content first appeared, in UTC (`YYYY-MM-DDTHH:MM:SSZ`). Re-stamping unchanged content keeps the old value. |
| `source_commit` | The first 12 characters of the analyzed repository's `HEAD` when the file was produced, or `none` when the code isn't in git. |
| `source_dirty` | `true` when the analyzed repository had uncommitted changes at that point. |
| `inputs` | The evidence files this one was derived from, each as `path@sha256:<12 hex>`. The hash is the input's content hash (see below) at the time the file was produced. |
| `status` | `collected`, or `partial` when the body reports something as `not-collected`. |
| `links` | Relative links to related evidence files that exist. Back-links live only here, never in the body. |
| `capabilities` | Capability IDs (`BC-NNN`), only in records about specific capabilities. Always a flow list (`[BC-003, BC-007]`), so a capability ID never starts a line. |
| `kind` | Decision records only: `capability-lock`, `false-positive`, `mitigated-elsewhere`, `risk-acceptance` or `gate-waiver`. |
| `subject` | Decision records only: what the decision is about. The finding ID, the capability ID for a waiver, or `l1-capabilities` for a lock. |
| `findings` | Decision records only: the finding IDs (`V-014`, `T-BC-003-004`), as a flow list. |
| `verdict_line` | `gate-waiver` only: the `BROWNKIT-GATE v1` line being waived, verbatim. |
| `locked` | `capability-lock` only: one `BC-NNN Name` item per locked L1 capability. |
| `decided_by` | Decision records only: who decided, as given. Free text; a role (`security lead`) is recommended over a personal name, since evidence is often committed to public repositories. |
| `supersedes` | Decision records only: the IDs of the decisions this one replaces, as a flow list (`[DEC-1f0c9a42]`). Usually one; two or more when it settles a conflict, such as one left by merging two branches that each recorded a decision on the same finding. |
| `expires` | Decision records only: the last day (`YYYY-MM-DD`) the decision applies. |
| `origin` | Imported decisions only: the file they were imported from, as `path@sha256:<12 hex>`. |

## Format: a restricted YAML subset

BrownKit's scripts use only the Python standard library, so they read and
write a small subset of YAML that a short parser handles exactly:

- `key: value`, with one value per line. The value is plain, or in double
  quotes with JSON escapes.
- `key: [a, b]` is a flow list of values.
- `key:` followed by `  - item` lines is a block list. BrownKit writes lists
  this way so they diff line by line, except `capabilities` and `findings`,
  which are always flow lists.
- `true` and `false` are booleans, and digit-only values are integers.
  Everything else is a string. A string that would read as another type is
  quoted, for example `"true"` or a commit hash made only of digits.

Anything else is rejected rather than guessed at: maps, multi-line strings,
anchors and aliases, tags, comments, and duplicate keys. This is also why
`inputs` holds `path@sha256:hash` strings instead of small maps.

## Which files carry a block

The block goes only on markdown that BrownKit owns and that nothing
downstream parses:

- the markdown files under `discovery/` and `reports/`, and
  `acceptance-check.md`;
- the navigation files BrownKit generates.

Everything else never gets a block. Its provenance is kept outside the file:

| File | Why it has no block |
|---|---|
| All JSON | Schemas such as `qa-context.schema.json` allow no extra properties, and consumers diff the JSON. |
| `files.txt`, `dependency-graph.mmd` | Tool input: a path list and Mermaid source. |
| `generate/spec-seeds/*` | Seeds are pasted into or adapted as a spec-kit `spec.md`. A block would travel along with an `id` that no longer fits. |
| `generate/capability-contexts/*`, `generate/security-prompts.md` | Loaded or pasted as-is into AI tools. |
| `generate/handoff/**` | A view handed to another team. A copy never carries its parent's block, and any BrownKit block found there is removed. |
| `scaffold/**` | Copied to client paths that have frontmatter rules of their own. |
| `evidence/README.md` | Written by `/finish` as a plain summary. |
| `decisions/**` | The block *is* the decision record. It's written once and never rewritten. |

## Rules for tools

- **Only BrownKit's own block is touched.** A block is BrownKit's when it
  has a `brownkit_version:` line and a `produced_by:` naming a BrownKit
  command, `evidence-index` or `evidence-decision`. Re-stamping replaces only that block; the
  body is never modified. Some files are left alone:
  - a file that starts with someone else's block;
  - a file that isn't UTF-8 text.

  The tool reports those files instead of failing. A file's permissions
  are kept.
- **Hashes ignore the block.** A file's content hash is computed as follows:
  1. For text files, a leading UTF-8 BOM is dropped and line endings are
     normalized to LF.
  2. For files that carry a block, BrownKit's block is removed.
  3. The rest is hashed with sha256.

  Stamping a file, or stamping it again with a newer `source_commit`,
  therefore never changes its hash, and nothing derived from it looks
  changed. A Windows checkout with CRLF endings, or a file an editor saved
  with a BOM, hashes the same as the plain file. Someone else's block is content, so it is part of the hash.
- **Times can be pinned.** Every timestamp comes from one clock. A script's
  `--now` value wins, then the `BROWNKIT_NOW` environment variable, then the
  system clock. All times are UTC with whole seconds.

## Decision records

Each file in `decisions/` is one decision, named
`YYYY-MM-DD-<kind>-<subject>-<id>.md`. The block is the record and the body
holds the rationale under a `# DEC-…` heading. A record is written once and
never edited: a decision is changed or reversed by a new record whose
`supersedes` names the old one.

Recording refuses a second decision on a topic that already has an active
one, unless the new one supersedes it. The topic is the finding for
`false-positive`, `mitigated-elsewhere` and `risk-acceptance`, the
capability and exact gate line for `gate-waiver`, and the single L1 set for
`capability-lock`. A merge can still bring two active decisions on one
topic together, one from each branch. `evidence-decision list` and
`INDEX.md` mark them as a conflict, and a new record that supersedes both
settles it. A decision that had expired by the day the other was recorded
doesn't conflict with it.

```yaml
---
id: DEC-1f0c9a42
phase: decision
produced_by: evidence-decision
brownkit_version: 1.3.0
created: 2026-12-15T10:02:11Z
source_commit: 3f9a2c1e9b7d
source_dirty: false
capabilities: [BC-003]
kind: false-positive
subject: V-014
findings: [V-014]
decided_by: security lead
---
```

The `id` is `DEC-` plus the first 8 hex characters of the sha256 of a JSON
object with exactly these fields: `kind`, `subject`, `capabilities` and
`findings` and `supersedes` (sorted lists, `[]` when absent),
`verdict_line`, `locked` (sorted, or `null`), `rationale` and `expires`
(`null` when absent). It is serialized with sorted keys, no spaces after separators and
UTF-8 text. The rationale is normalized first: LF line endings, trailing
spaces removed from each line, and blank lines trimmed from both ends.

`created`, `source_commit`, `source_dirty`, `decided_by` and `origin` are not
part of the ID. Recording the same decision again, on another day, branch or
machine, or by another person, gives the same ID and changes nothing.
Changing the substance, such as the rationale, gives a new ID.
