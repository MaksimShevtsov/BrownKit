# BrownKit Helper Scripts

Deterministic accelerators for the LLM-driven commands. They exist so
coverage percentages, git churn numbers, and acceptance verdicts come from
parsers — not from a model guessing.

- **Real logic** lives in `python/*.py` (stdlib only — Python ≥ 3.9).
- **Wrappers** in `bash/*.sh` and `powershell/*.ps1` are thin shims. The
  bash ones `exec python3 <...>.py "$@"`. The PowerShell ones try
  `python3`, then the Windows launcher `py -3`, then `python`, keep the
  first that reports Python 3.9 or later, and exit 127 with a message when
  none does. Commands reference one or the other per spec-kit's
  `scripts: { sh, ps }` convention.

All scripts emit **JSON on stdout**. All of them except `evidence-index`,
`evidence-decision` and `find-secrets --mask` write **nothing** to disk, so
they compose cleanly into shell pipelines and into command prompts.
`find-secrets --mask` rewrites only the files it is given, and only where
it replaces a secret value.

### Scan scope

The scan helpers (`detect-stack`, `list-manifests`, `find-secrets`,
`git-churn`, `parse-coverage`) read the project's own code, never
BrownKit's. They share one set of rules (`python/scan_scope.py`) and take
`--evidence-dir` (default `evidence`, relative to `--root`):

- `.specify/` is left out at any depth. It is spec-kit's folder and holds
  the installed extensions, BrownKit included with its Java/Maven sample
  repo.
- The evidence dir is left out only at its path from the root. A folder
  named `evidence/` deeper in the source is product code and is scanned.
- `detect-stack` and `list-manifests` also skip build output,
  dependencies and tool caches (`node_modules/`, `target/`, `build/`,
  `dist/`, `out/`, `bin/`, `obj/`, `vendor/`, `.venv/`, ...) at any depth.
- `find-secrets` skips less: only VCS data, installed dependencies and tool
  caches (`.git/`, `node_modules/`, `.venv/`, `venv/`, `__pycache__/`,
  `.mypy_cache/`, `.pytest_cache/`, `.gradle/`, `.idea/`, `.vscode/`). A
  secret is a leak wherever it is committed, and projects do commit real
  files under `build/`, `bin/`, `out/`, `dist/` and `vendor/` (deployment
  config, vendored code).
- `git-churn` drops only the `.specify/` and evidence paths, before
  counting, so committing evidence doesn't move the repo median. Commits that touched only such paths
  don't count, and `excluded_paths` says how many paths were dropped.
- `parse-coverage` drops only the `.specify/` and evidence file entries
  from a report (absolute paths
  are read relative to `--root`), recomputes the line and branch rates
  from the remaining files' counts, and reports `excluded_files`.

`evidence-index` writes only under
`--evidence-dir`: `index.json`, `INDEX.md`, the seven area `README.md`
files, `capabilities.md`, `.gitattributes` (only when absent), one line
appended to `log.jsonl` per run (the file is never rewritten), `log.md`
rendered from that log, and a
BrownKit frontmatter block at the top of the markdown files the command
owns (see [`docs/schemas/frontmatter.md`](../docs/schemas/frontmatter.md)).
It never changes a file's body, with two exceptions: in
`generate/handoff/` it removes a BrownKit block that was copied along with
a parent file, and with `--command finish` it sets `manifest.json` →
`navigation` (the generated files, which no phase lists as artifacts),
keeping every other key and rewriting the file only when that value
changes. A re-run with nothing changed rewrites nothing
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

### Freshness

`evidence-index` records each area's freshness in `index.json`, and
`INDEX.md` and the area READMEs show it as of that run;
`evidence-tree --status` computes it live, and `validate-evidence` reports
stale and unknown areas as `advisories`. Freshness is a warning only: it
never changes a gate verdict, a validation criterion or an exit code. The
rules live in `python/evidence_freshness.py`, a library with no CLI.

- **stale, `inputs-changed`**: a commit since the file's `source_commit`
  touched the analyzed code (discovery, security and qa describe the
  code), or a registered external input (`context.json` -> `inputs`) has a
  different content hash. "HEAD moved" alone doesn't count, so committing
  the evidence or an unrelated change leaves it fresh.
- **stale, `upstream-changed`**: evidence the file was derived from has a
  different hash than when the file was produced (for example, `risk/`
  after `/assess` re-scored security).
- **unknown**: `not-a-git-repo` (without git, `risk/`, `reports/`,
  `generate/` and `scaffold/` are still checked for `upstream-changed`,
  which needs only hashes), `no-provenance` (no recorded commit),
  `source-commit-missing` (rebased away, shallow clone) or
  `working-tree-dirty` (uncommitted code changes now, or when the file was
  produced). A committed change wins over a dirty tree.

The code diff runs from the repository root, limited to the codebase
folder, so another service in the same repository never counts. It leaves
out the evidence folder, `/scaffold`'s writes (every `written` and
`merged` path in `scaffold/run-manifest.json`, the client paths in
`templates/clients.yml`, and `.agents/`), spec-kit's own command files
(any file whose name starts with `speckit.` inside a top-level
dot-folder of the project root, `.*/**/speckit.*`, which covers
BrownKit's `speckit.brownkit.*` commands too — matched by filename
rather than whole agent folders so `.claude/settings.json` and
`.github/hooks/*` still count), the project root's `CLAUDE.md`
and `AGENTS.md` (agent instructions, not analyzed code), and generated
files at any
depth: `node_modules/`, `target/`, `build/`, `dist/`, `out/`, `obj/`,
`.gradle/`, `.venv/`, `venv/`, `__pycache__/`, `coverage/`, `*.min.js`,
`*.min.css`, `*.map`, `.specify/` and `specs/` (`GENERATED_EXCLUDES` in
`python/evidence_lib.py`). `vendor/` and `bin/` are not left out: they
often hold committed code. The dirty check that sets `source_dirty` uses
the same paths, so a run after `/scaffold` doesn't read as dirty.
External inputs are compared by hash even inside a left-out folder, such
as a JaCoCo report under `target/`. `index.json` stores each one's path
relative to the project root, or only its hash when it lies outside the
project, so no local absolute path is committed; the file is found again
by its input name in `context.json`. Every git call passes
`--no-optional-locks`, so a status check from a hook never holds
`.git/index.lock` while the user commits.

A file whose content changed but that the indexing command didn't write
(a hand-edit) gets a new hash and `changed_at` and keeps its
`source_commit`, inputs and external inputs. It is still compared with the
code and the evidence it was derived from, so editing a stale file doesn't
make it read as fresh; re-run its command to re-derive it.

## Script index

| Script | Used by | Purpose |
|---|---|---|
| `detect-stack` | `/init` | Read-only stack detection: languages, manifests, CI, frontend, DB dep, coverage-report candidates, adaptation hints, plus ranked tool / path / stack candidates for `/init` to resolve. |
| `list-manifests` | `/scan` (SS2) | Enumerate every dependency manifest with size + sha1. |
| `parse-coverage` | `/scan` (QS2) | JaCoCo / Cobertura (incl. coverlet) / Istanbul / Go cover → uniform per-package JSON. |
| `find-secrets` | `/scan` (SS1); `/scan`, `/assess` (`--mask`); `validate-evidence`, `evidence-index` (check) | Regex scan for hard-coded credentials with HIGH/MEDIUM/LOW confidence. Snippets show the location and pattern, never the value: every value is replaced by `<REDACTED:pattern>`. `--check PATH...` lists secret values in files already written (`file`, `line`, `pattern`; exit 1 on any hit); `--mask PATH...` replaces them in place (through a temp file, keeping the file mode), leaves clean files untouched, and lists files it won't rewrite (not valid UTF-8, or JSON that masking would break) under `errors`. |
| `git-churn` | `/discover` (D6a) / `/assess` | Per-file commits over a window, normalized to repo median, tiered `high/medium/low`. |
| `validate-evidence` | `/finish` | Mechanical portion of the 14-point acceptance check. |
| `gate-verdict` | `/gate` (hook) | Deterministic `PASS / WARN / BLOCK / NOT-ASSESSED` verdict for one capability from the `/assess` evidence tree; emits the canonical `BROWNKIT-GATE v1` verdict line the hook quotes verbatim. |
| `evidence-tree` | every command (Preconditions); `/gate` and `/validate` (`--status`); `/scan` (`--source-state`) | Read-only map of the evidence folder by area: each registered artifact as `collected` or `not-collected (run /<phase>)`, plus any `unregistered` file. `--outline` shows a file's headings (markdown) or top-level keys (JSON); `--status` gives per-area counts and live freshness (see Freshness above). `--source-state` reports the analyzed code's commit and its uncommitted files, with the same exclusions as `source_dirty` in `index.json`; `/scan` asks it before scanning. It works before `/init` too. Descriptions come from the artifact registry in `python/evidence_lib.py`, never from document headings. |
| `evidence-index` | last step of `/init`, `/scan`, `/discover`, `/report`, `/assess`, `/generate`, `/scaffold`, `/finish` | Rebuilds the navigation layer after a writing command: `index.json` (per-file hash, provenance, inputs), `INDEX.md`, area `README.md`s, `capabilities.md`, and frontmatter on the command's own markdown. `--command <phase>` vouches only for that phase's files (narrowed to `workflow.json` → `phases.<phase>.artifacts` when that list is non-empty; a phase file that changed in the run but isn't listed gets a warning, not a commit); `--command adopt` stamps every eligible file without vouching for a commit. `--command finish` also fills `manifest.json` → `navigation`. |
| `evidence-decision` | `/assess` (`import-fp-review`, `list`); `/gate` (`list`; prints `waive` for the user) | Records decisions as files in `decisions/`: `record` (false positive, mitigated elsewhere, accepted risk on one finding), `waive` (one gate BLOCK/WARN line), `import-fp-review` (an fp-review file, see [`fp-decisions.schema.json`](../docs/schemas/fp-decisions.schema.json)), and `list` with each decision's state (active, superseded, expired) and any conflicts. |
| `check-prompt-refs` | repo maintenance | Verify every `context.json → path` reference in `commands/*.md` resolves against `context.schema.json`. Python only — no shims. |

## Invocation examples

```bash
scripts/bash/detect-stack.sh --root ./
scripts/bash/detect-stack.sh --root ./ --evidence-dir docs/brownkit-evidence
scripts/bash/list-manifests.sh --root ./
scripts/bash/parse-coverage.sh --report target/site/jacoco/jacoco.xml
scripts/bash/parse-coverage.sh --report coverage.xml --root ./ --evidence-dir evidence
scripts/bash/parse-coverage.sh --report coverage/coverage-final.json --format istanbul
scripts/bash/find-secrets.sh --root ./
scripts/bash/find-secrets.sh --check evidence
scripts/bash/find-secrets.sh --mask evidence
scripts/bash/git-churn.sh --root ./ --months 6
scripts/bash/validate-evidence.sh --evidence-dir evidence --strict
scripts/bash/gate-verdict.sh --capability BC-007 --l2 BC-007-03,BC-007-05
scripts/bash/evidence-tree.sh --format text
scripts/bash/evidence-tree.sh --source-state --format text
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
  non-zero exit. Its additive `advisories[]` (freshness, and an
  `evidence/.gitattributes` without `eol=lf` or `log.jsonl merge=union`)
  never change a criterion or the exit code.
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
  code is never assumed clean. An existing `.gitattributes` without
  `eol=lf` or `log.jsonl merge=union` gets a warning and is never edited.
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
- `--status`: like tree, without `purpose` and `files`. An area with
  collected evidence has its freshness as `status` (`collected`, `stale`
  or `unknown`) and, when known, `reason`, `source_commit` (the oldest,
  by commit date), `source_commits` (when there are several),
  `changed_count`, `changed_sample` (the first 5 paths, sorted) and, for
  `upstream-changed`, `upstream_areas`. The same fields are recorded
  per area in `index.json` -> `freshness`;
- `--outline`: `{"v", "initialized": true, "outline": [{"path", "kind",
  ...}]}`. `kind` is `markdown` (`headings`: `level`, `text`), `json` (`keys`:
  `key`, `type`, plus `length` or `keys`; or `top` for a non-object document;
  or `error`) or `other`;
- error (exit 2): `{"v", "initialized": true, "error"}`.

Scripts never fabricate defaults to "stay numeric". Absence is a signal.
