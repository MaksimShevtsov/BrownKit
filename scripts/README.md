# BrownKit Helper Scripts

Deterministic accelerators for the LLM-driven commands. They exist so
coverage percentages, git churn numbers, and acceptance verdicts come from
parsers — not from a model guessing.

- **Real logic** lives in `python/*.py` (stdlib only — Python ≥ 3.9).
- **Wrappers** in `bash/*.sh` and `powershell/*.ps1` are thin shims that
  `exec python3 <...>.py "$@"`. Commands reference one or the other per
  spec-kit's `scripts: { sh, ps }` convention.

All scripts emit **JSON on stdout**. All of them except `evidence-index`
and `evidence-decision` write **nothing** to disk, so they compose cleanly
into shell pipelines and into command prompts.

`evidence-index` writes only under
`--evidence-dir`: `index.json`, `INDEX.md`, the seven area `README.md`
files, `capabilities.md`, `.gitattributes` (only when absent), one line
appended to `log.jsonl` per run (the file is never rewritten), `log.md`
rendered from that log, and a
BrownKit frontmatter block at the top of the markdown files the command
owns (see [`docs/schemas/frontmatter.md`](../docs/schemas/frontmatter.md)).
It never changes a file's body. Its only body edit is in
`generate/handoff/`, where it removes a BrownKit block that was copied
along with a parent file. A re-run with nothing changed rewrites nothing
except the run log, which records that the run happened. On a merge conflict in any file it generates, take either side and re-run
it. With `--command discover` it also records a `capability-lock` decision
when the locked L1 set differs from the latest lock.

`evidence-decision` writes one new file in `decisions/` per decision, one
`log.jsonl` line per decision, and re-renders `log.md`, plus `INDEX.md` and
`capabilities.md` when they exist. A decision file is never rewritten: a
decision is changed or reversed by a new one with `--supersedes` (repeat
it to replace several at once, such as two decisions on the same finding
brought together by a merge; `list` and `INDEX.md` mark those as a
conflict). The
decision's ID is a hash of its substance, so recording the same decision
twice is a no-op (`exists`). A different decision on the same finding (or
the same capability and gate line) while another is active is refused
unless it supersedes that one. `--decided-by` is free text: a role
(`security lead`) is better than a personal name, since evidence is often
committed to public repositories. Gate waivers are informational: `/gate`
lists them, but they never change its verdict.

## Script index

| Script | Used by | Purpose |
|---|---|---|
| `detect-stack` | `/init` | Read-only stack detection: languages, manifests, CI, frontend, DB dep, coverage-report candidates, adaptation hints, plus ranked tool / path / stack candidates for `/init` to resolve. |
| `list-manifests` | `/scan` (SS2) | Enumerate every dependency manifest with size + sha1. |
| `parse-coverage` | `/scan` (QS2) | JaCoCo / Cobertura (incl. coverlet) / Istanbul / Go cover → uniform per-package JSON. |
| `find-secrets` | `/scan` (SS1) | Regex scan for hard-coded credentials; emits redacted snippets with HIGH/MEDIUM/LOW confidence. |
| `git-churn` | `/discover` (D6a) / `/assess` | Per-file commits over a window, normalized to repo median, tiered `high/medium/low`. |
| `validate-evidence` | `/finish` | Mechanical portion of the 14-point acceptance check. |
| `gate-verdict` | `/gate` (hook) | Deterministic `PASS / WARN / BLOCK / NOT-ASSESSED` verdict for one capability from the `/assess` evidence tree; emits the canonical `BROWNKIT-GATE v1` verdict line the hook quotes verbatim. |
| `evidence-tree` | people; not yet called by a command | Read-only map of the evidence folder by area: each registered artifact as `collected` or `not-collected (run /<phase>)`, plus any `unregistered` file. `--outline` shows a file's headings (markdown) or top-level keys (JSON); `--status` gives per-area counts. Descriptions come from the artifact registry in `python/evidence_lib.py`, never from document headings. |
| `evidence-index` | people; not yet called by a command | Rebuilds the navigation layer after a writing command: `index.json` (per-file hash, provenance, inputs), `INDEX.md`, area `README.md`s, `capabilities.md`, and frontmatter on the command's own markdown. `--command <phase>` vouches only for that phase's files; `--command adopt` stamps every eligible file without vouching for a commit. |
| `evidence-decision` | people; not yet called by a command | Records decisions as files in `decisions/`: `record` (false positive, mitigated elsewhere, accepted risk on one finding), `waive` (one gate BLOCK/WARN line), `import-fp-review` (an fp-review file, see [`fp-decisions.schema.json`](../docs/schemas/fp-decisions.schema.json)), and `list` with each decision's state (active, superseded, expired) and any conflicts. |
| `check-prompt-refs` | repo maintenance | Verify every `context.json → path` reference in `commands/*.md` resolves against `context.schema.json`. Python only — no shims. |

## Invocation examples

```bash
scripts/bash/detect-stack.sh --root ./
scripts/bash/list-manifests.sh --root ./
scripts/bash/parse-coverage.sh --report target/site/jacoco/jacoco.xml
scripts/bash/parse-coverage.sh --report coverage/coverage-final.json --format istanbul
scripts/bash/find-secrets.sh --root ./
scripts/bash/git-churn.sh --root ./ --months 6
scripts/bash/validate-evidence.sh --evidence-dir evidence --strict
scripts/bash/gate-verdict.sh --capability BC-007 --l2 BC-007-03,BC-007-05
scripts/bash/evidence-tree.sh --format text
scripts/bash/evidence-tree.sh --outline discovery/l1-capabilities.md --format text
scripts/bash/evidence-index.sh --command report --format text
scripts/bash/evidence-decision.sh record --kind false-positive --finding V-014 --capability BC-003 \
  --decided-by "security lead" --reason "Input is validated by the gateway before it reaches this code."
scripts/bash/evidence-decision.sh list --state active --format text
python scripts/python/check_prompt_refs.py
```

```powershell
scripts/powershell/detect-stack.ps1 --root .
# ...same interface as bash.
```

## Dependencies

- Python 3.9+ (stdlib only; no pip install needed).
- `git` in PATH for `git-churn`.

No other tools required. `parse-coverage` supports the four formats listed
above; add new formats by extending `scripts/python/parse_coverage.py`
`PARSERS` registry.

## Contract — graceful degradation

Every script handles its own "not-collected" path:

- `parse-coverage` exits 2 with `{ "source": "not-collected", "reason": ... }`
  when the report is missing.
- `git-churn` returns an empty `files: []` with a note when the repo has no
  commits in the window.
- `detect-stack` reports empty arrays rather than failing when a category
  has no matches.
- `validate-evidence` returns `n/a` for criteria whose inputs are absent
  (e.g., `/assess` hasn't run); only `--strict` escalates `fail` to a
  non-zero exit.
- `gate-verdict` exits 0/1/2/3 for PASS/BLOCK/NOT-ASSESSED/WARN.
  NOT-ASSESSED is fail-closed: `assess-not-run`, a missing risk map or
  vulnerability catalog, or a capability absent from the map can never
  render as PASS. Missing secondary inputs (control map, qa-gaps) surface
  as `unknown` counts in the verdict line plus a `degraded[]` entry —
  absence is a signal.
- `evidence-index` exits 0 and writes nothing when the evidence folder is
  missing or empty. A file it can't stamp (someone else's frontmatter, or
  not UTF-8) is listed under `skipped` and left as is. An unreadable
  `index.json` is rebuilt, with a warning. When `git status` fails on the
  analyzed code, `source_dirty` is not recorded and a warning says so. The
  code is never assumed clean.
- `evidence-decision` exits 1 and writes nothing when it refuses: a
  contradicting active decision, a bad `--supersedes`, or a malformed
  reviewed entry in an fp-review file. Entries that aren't review decisions
  (open, or a catalog status such as `fixed`) are skipped with the reason. A decision file it can't read, or one edited
  by hand (its content no longer matches its ID), is reported by `list` and
  `evidence-index`, and is never repaired.
- `evidence-tree` exits 0 with `{"initialized": false}` (text: `not
  initialized (run /speckit.brownkit.init)`) when the evidence folder is
  missing or has no files, so a hook that runs before `/init` doesn't fail.

### `evidence-tree` JSON output

Every payload starts with `"v": 1`, the output-shape version, bumped only
on an incompatible change. Then one of:

- not initialized: `{"v", "initialized": false, "evidence_dir", "hint"}`;
- tree: `{"v", "initialized": true, "areas": [{"area", "purpose", "status",
  "counts": {"collected", "not-collected", "unregistered"}, "files": [...]}]}`.
  Each file row has `path`, `state` (`collected`, `not-collected`,
  `unregistered`, or `folded` under `--depth`) and `description`. Registered
  rows add `phase`, and when set `read_first` and `when`; `not-collected`
  rows add `hint`; `folded` rows carry `counts` instead of a description;
  navigation files (`phase: index`) are listed but not counted in an area's
  `counts` or `status`;
- `--status`: like tree, without `purpose` and `files`;
- `--outline`: `{"v", "initialized": true, "outline": [{"path", "kind",
  ...}]}`. `kind` is `markdown` (`headings`: `level`, `text`), `json` (`keys`:
  `key`, `type`, plus `length` or `keys`; or `top` for a non-object document;
  or `error`) or `other`;
- error (exit 2): `{"v", "initialized": true, "error"}`.

Scripts never fabricate defaults to "stay numeric". Absence is a signal.
