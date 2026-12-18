# Changelog

All notable changes to BrownKit are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and this project
adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [1.3.1] - 2026-12-18

### Security
- `find-secrets` records only the location (`file:line`) and type of each
  finding, never its value. Evidence written by 1.3.0 or earlier may contain
  values; `find-secrets --check evidence/` lists them and `--mask` replaces them.
- `validate-evidence` fails if a secret value appears anywhere in the evidence folder.

### Added
- `/scan` checks for uncommitted changes before scanning via a new read-only
  `evidence-tree --source-state` mode (works before `/init` too). When the
  analyzed code is dirty, it reports the count and files (capped at 20),
  warns that the baseline won't be reproducible from a commit, and asks
  whether to continue (default: no; `--allow-dirty` skips the prompt).
  Continuing, an unavailable git status, or running outside git appends a
  note to `workflow.json.notes`.
- `extension.yml` declares `requires.tools` (`python >=3.9` required; `git`
  optional).
- `manifest.json` → `navigation` now includes `log_view: "log.md"` (optional
  in `manifest.schema.json`, so 1.3.0 manifests remain valid).
- `README.md` notes the `Continue? [y/N]` prompt when installing via
  `--from`.
- `README.md` adds a "Before you run: keep secrets away from the agent"
  section with an example `PreToolUse` hook in `docs/examples/agent-hooks/`
  for blocking `.env` / `.envrc` reads.

### Fixed
- Release archives and local spec-kit installs no longer ship
  `docs/examples/` (`.gitattributes` `export-ignore` and
  `.extensionignore`), so installing BrownKit does not drop the
  Java/Maven sample repo into `.specify/extensions/brownkit/`.
- Uncommitted or modified spec-kit command files marked every run
  `source_dirty` and made areas stale or unknown. The shared scope for
  `--source-state`, `index.json` `source_dirty` and freshness now excludes
  files whose name starts with `speckit.` inside a top-level dot-folder of
  the project root (covering BrownKit's `speckit.brownkit.*` commands too),
  while other files in agent folders (such as `.claude/settings.json` and
  `.github/hooks/*`) still count.
- Acceptance criterion 8 ("findings traceable with confidence levels") was
  only a suggested spot check, and threat and testability findings had no
  confidence field, so an agent left it out and nothing noticed. Now:
  - `docs/schemas/threats.schema.json` and
    `testability-findings.schema.json` define both files and require
    `confidence` (`HIGH`, `MEDIUM` or `LOW`) on every finding.
  - `/assess` and `/scan` name the field, add it to their examples and
    define the levels. `HIGH` needs executable code at the cited line (a
    call, an assignment, a config value), never an import, a comment, a
    docstring, or a string in a test fixture or an example. A finding based
    on a comment, a docstring, a name or an example value is `LOW` at most.
  - `/assess` shows the threat file layout (one entry per STRIDE category),
    which its example left open.
  - A `HIGH` threat requires at least one evidence entry with a source
    file and a line; a signals `finding_id` alone is not enough.
  - `validate-evidence` checks every finding, in any file layout, and fails
    criterion 8 naming each one without a valid confidence. Threats are
    found by a `T-` id or a `likelihood_hint`, so every threat `/gate`
    weighs is checked. A `HIGH` threat that cites no source line gets a
    `high-confidence-without-source` advisory; the criterion is unchanged.

  **Evidence produced by 1.3.0 fails criterion 8** until `/assess` (threats)
  and `/scan` (testability findings) are re-run.
- The scan helpers read spec-kit's and BrownKit's own folders as project
  code. In a project with BrownKit installed, `detect-stack` found the
  Java/Maven sample repo under `.specify/extensions/brownkit/docs/examples/`,
  so `/init` recorded Java/Maven for a Python project. `detect-stack`,
  `list-manifests`, `find-secrets`, `git-churn` and `parse-coverage` now
  share one scope (`scripts/python/scan_scope.py`):
  - `.specify/` is left out at any depth, and the evidence dir at its path
    from the root. A product folder named `evidence/` deeper in the code is
    still scanned.
  - Each helper takes `--evidence-dir` (default `evidence`), and the
    commands pass `context.json → evidence_dir`.
  - `git-churn` no longer counts evidence commits toward the repo median
    and reports `excluded_paths`. `total_commits` no longer counts commits
    that touched only `.specify/` or evidence paths.
  - `parse-coverage` drops such files from a report (absolute paths are
    read relative to its new `--root`), recomputes the rates and reports
    `excluded_files`.
  - Excluded folders are pruned instead of walked and filtered.
  - `find-secrets` now also scans `build/`, `bin/`, `out/`, `dist/`,
    `target/`, `obj/` and `vendor/`, which it used to skip. A secret
    committed there (deployment config, vendored code) is a leak too, so
    a re-run can report findings 1.3.0 didn't. It still skips VCS data,
    installed dependencies (`node_modules/`, `.venv/`) and tool caches.

## [1.3.0] - 2026-12-17

### Added
- `evidence-tree` helper script (bash and PowerShell shims): a read-only map
  of the evidence folder by area. Each registered artifact shows as
  `collected` or `not-collected (run /<phase>)`, and files the registry
  doesn't know show as `unregistered`. `--outline` lists a file's headings
  or top-level JSON keys; `--status` gives per-area counts. A missing or
  empty evidence folder exits 0 with `not initialized`.
- Provenance primitives in `evidence_lib.py`:
  - a BrownKit frontmatter block for BrownKit's own markdown (a restricted
    YAML subset with a stdlib parser and emitter), defined in
    `docs/schemas/frontmatter.md` and `frontmatter.schema.json`;
  - a content hash that ignores BrownKit's block, a BOM and CRLF/LF
    differences;
  - an injectable clock (`--now`, then `BROWNKIT_NOW`);
  - a per-artifact `inputs` table that records what each artifact is
    derived from.

  Tests show that a block on the stamped markdown leaves the gate verdict
  and all 14 acceptance criteria unchanged.
- `evidence-index` helper script (bash and PowerShell shims). It rebuilds
  the navigation layer of the evidence folder:
  - `index.json`, with a content hash, provenance and inputs per file;
  - `INDEX.md`, one `README.md` per area, and `capabilities.md` (one row
    per L1 capability, linked across areas, with per-capability gaps);
  - frontmatter on the command's own markdown;
  - `.gitattributes`, when absent.

  Provenance is per file, so a later phase never re-dates earlier
  evidence. A re-run with nothing changed rewrites nothing. A file of the
  phase that changed in the run but isn't in its `artifacts[]` is not
  vouched for and is reported as "written by /X but not listed in
  artifacts[]".
- An append-only run log. Each `evidence-index` run appends one line to
  `evidence/log.jsonl`: what was added, modified or removed by content hash
  since the previous index, and how many stamps were skipped and warnings
  raised. Each list keeps up to 50 paths and the counts are exact. The line
  is written last, so a run that fails leaves none. `log.md` shows the
  newest 50 runs. Lines that a union merge interleaves render the same on
  every machine. Schema: `docs/schemas/log-entry.schema.json`.
- `evidence-decision` helper script (bash and PowerShell shims). It records
  decisions in `evidence/decisions/`, one file each, never rewritten: false
  positives, findings mitigated elsewhere, accepted risks, and gate waivers.
  `import-fp-review` turns an fp-review file into records, copying each
  entry and citing the file by hash. A decision's ID is a hash of its
  substance, so recording it again is a no-op. A contradicting decision must
  name the one it supersedes; `--supersedes` repeats, so one record can
  settle two decisions that a merge brought together, and `list` and
  `INDEX.md` mark such conflicts. Waivers are informational and never change
  a gate verdict. `evidence-index --command discover` records a capability
  lock when the L1 set changes. `INDEX.md` counts current decisions and
  lists the newest, `capabilities.md` links them per capability, and the run
  log records each one. Schemas: `docs/schemas/fp-decisions.schema.json`,
  and decision keys in the frontmatter schema.
- Evidence freshness, as warnings only. An area is `stale` when the analyzed
  code changed in a commit since its evidence was produced, when a
  registered external input changed, or when the evidence it was derived
  from changed; `unknown` when that can't be told (no git, no recorded
  commit, uncommitted changes). Without git, derived areas are still checked
  against their upstream evidence. The code diff is limited to the codebase
  folder and leaves out the evidence folder, `/scaffold`'s writes, the root
  `CLAUDE.md` and `AGENTS.md`, and generated files (`node_modules/`,
  `target/`, ...), so committing evidence or tooling output never makes
  evidence stale; the `source_dirty` check uses the same paths, and git runs
  with `--no-optional-locks` so a check never blocks a commit. Hand-editing
  a file keeps its original commit and input hashes, so an edit doesn't make
  stale evidence read as fresh. External inputs are recorded with a
  project-relative path, or by hash alone when outside the project.
  `index.json` records each area's freshness, `INDEX.md` and the area
  READMEs show it (with the oldest source commit), `evidence-tree --status`
  computes it live, and `validate-evidence` adds `advisories[]` without
  changing its criteria or exit codes. Gate verdicts are unchanged.
- `docs/schemas/index.schema.json`; `manifest.schema.json` gains an optional
  `navigation` object.

### Changed
- Scripts contract: every script still prints JSON on stdout, and all but
  two write nothing. `evidence-index` and `evidence-decision` write only
  under the evidence folder; `evidence-index` changes no file's body except
  to remove copied BrownKit blocks in `generate/handoff/` and, on
  `--command finish`, to set `manifest.json` → `navigation`.
- Commands use the new scripts. The writing commands start from the
  `evidence-tree` map, and `/enrich`, `/gate` and `/validate`, which run
  before spec-kit steps, from `evidence-tree --status` only; the eight
  writing commands end with `evidence-index --command <phase>`, whose
  outputs are never listed in `artifacts[]`. `/assess --fp-review` imports
  the file as decision records and applies every active decision to the
  catalog `status`. `/gate` adds a Freshness line, lists the capability's
  waivers on record (and whether each matches the current verdict line), and
  prints, never runs, the `evidence-decision waive` command for a BLOCK or
  WARN; the verdict is unchanged. `/validate` adds a Freshness note.
  `/finish` links its `README.md` to `INDEX.md`; its acceptance gate 2 lists
  the navigation files under `manifest.json` → `navigation`, which
  `evidence-index --command finish` fills, never under `phases.*.artifacts`.
  `/finish` and `/scaffold` list every file they write in `artifacts[]`
  (handoff slices, `README.md`, `scaffold/run-manifest.json`), so a clean
  run leaves no area without a recorded source commit. `/generate`'s `files.txt` exclusions list the `GENERATED_EXCLUDES`
  patterns. Every script call in the commands now uses the same
  `scripts/bash/…` (or `scripts/powershell/…`) form; `/init`, `/scan` and
  `/finish` used a `./.specify/` prefix.
- `/finish` acceptance criterion 13 names the five report files instead of
  `reports/*.md`, so the `reports/README.md` index is never counted as a
  report.

### Fixed
- Acceptance criterion 5 (security risk scores cover every L1) failed
  falsely when `security/risk-scores.json` named each entry's capability as
  `capability`, the key every other per-capability file uses: the validator
  read only `id`. It now reads `capability`, then `id`, so evidence keyed
  either way passes, and `/assess` names the key explicitly. An entry with
  neither key is reported in the criterion's detail ("1 malformed entry
  skipped") instead of being dropped silently.
- `/gate` found a capability's section in `domain-model.md` only when its
  header was a plain `BC-NNN: Name` line. A header written as a markdown
  heading (`### BC-001: Payments`) gave `criticality=unknown`, so the rule
  that blocks a high-criticality capability with blocked testability could
  never fire. The gate now uses the same L1 header rule as the evidence
  index (an optional `#`–`######` heading marker; `BC-NNN-NN:` L2 lines never
  match). **Verdicts on existing evidence may tighten from WARN to BLOCK**
  where such headings were used. `/discover` D7 now asks for plain
  `BC-NNN: Name` lines.
- A `.gitattributes` keeps the bash shims at LF line endings. Without it, a
  project that commits `.specify/` and is cloned with
  `core.autocrlf=true` got CRLF shims, whose `bash\r` shebang fails.
  spec-kit installs the file with the extension, so it covers the
  installed shims.
- The PowerShell shims called only `python3`, which on Windows is often
  missing or a Microsoft Store stub, and half of them used a three-argument
  `Join-Path` that Windows PowerShell 5.1 rejects. Every shim now tries
  `python3`, then `py -3`, then `python`, keeps the first that reports
  Python 3.9 or later, and otherwise exits 127 with a message naming what
  it tried.
- `/init`, `/scan` and `/finish` called their helper scripts at
  `./.specify/scripts/…`, and `/init`'s `detect-stack` placeholder at
  `../../scripts/…`. Both point at spec-kit's own scripts folder, where
  BrownKit's scripts are not installed. Every call now uses the
  `scripts/bash/…` form, which spec-kit rewrites to the extension's
  installed folder.
- Artifact registry (`evidence_lib.py`) path lookup now accepts `\`
  separators, `./` and repeated `/`, and an `evidence/` (or configured
  evidence-dir) prefix. Handoff patterns use a `{team}` token that never
  matches the reserved `shared` folder, so cross-team files under
  `generate/handoff/shared/` no longer resolve as a team bundle. Copies of
  `security-brief.md` and `risks.json` in a team bundle are registered as
  optional.

## [1.2.1] - 2026-12-15

### Fixed
- Evidence layout docs now match what the commands write: `README.md`,
  `docs/methodology.md` and `docs/phases/scan.md` list the signal files,
  `analysis.md`, `coverage-summary.json`, `qa-gaps.json`, report side-cars,
  `/finish` outputs and the real spec-seed name `BC-NNN-spec-seed.md`.
- `/init` now creates `discovery/signals/` and `security/signals/`, which
  `/scan` writes into.

### Added
- `scripts/python/evidence_lib.py`: artifact registry describing every path a
  run writes under `evidence/` (library module, no CLI). Docs are tested
  against it.

## [1.2.0] - 2026-09-03

### Added
- `gate-verdict` helper script — deterministic `PASS / WARN / BLOCK /
  NOT-ASSESSED` verdict for the `/gate` hook, computed from `/assess`
  evidence. Emits a canonical `BROWNKIT-GATE v1 ...` verdict line the hook
  must quote verbatim; exit codes 0/1/2/3 mirror the verdict.

### Changed
- `/gate` no longer classifies risk itself: the LLM matches the capability,
  runs `gate-verdict`, and quotes its verdict line. Missing `/assess`
  evidence surfaces as an explicit `NOT-ASSESSED` verdict instead of a
  free-text warning; sentinel composites (`unknown`/`partial`) can no
  longer drift into a PASS.
- `/assess` pins two field names consumed by `gate-verdict`: the
  vulnerability `status` review marker and the QA `posture` key.

## [1.1.0] - 2026-07-30

### Added
- `speckit.brownkit.scaffold` — new command owning skills, subagents,
  prompts, hooks, and project instructions, previously Parts D/D-bis/E of
  `/generate`. Writes a `run-manifest.json` recording every path it wrote,
  which makes re-runs safe: it deletes only what it owns, and only after
  confirmation.
- `context.json` gains optional `stack`, `paths`, and `tools` blocks.
  `tools.*` entries carry `command` / `source` / `confidence`, because
  `tools.*.command` becomes an `allowed-tools` entry and a guessed value
  there decides which commands an agent may run unprompted.
- `detect-stack` emits ranked tool / path / stack candidates with
  `file:line` provenance. CI config outranks manifest defaults — a repo
  whose `pom.xml` declares no surefire plugin may still run `mvn -B verify`
  in CI.
- `templates/clients.yml` — client paths and formats as data, so adding a
  client no longer means editing a prompt.
- `evidence/discovery/coverage-summary.json`, written by `/discover` D3.
- `scripts/python/check_prompt_refs.py` and a `tests/` suite on stdlib
  `unittest`.

### Changed
- `/generate` is evidence packaging only (Parts A–C) and writes nothing
  outside `evidence/generate/`. Its summary now names `/scaffold` as the
  next command, so a user running it exactly as before learns where the
  skills went.
- `/finish` indexes the `scaffold` phase in `manifest.json` when it ran.
- `scaffold` is registered in the workflow and manifest schemas via
  `patternProperties` only, never `required`, so existing seven-phase
  evidence trees keep validating.
- Acceptance criterion 10 reads `coverage-summary.json`, falling back to a
  labeled `File-to-capability coverage: N%` line. It can now report
  `needs-review` for an honestly documented sub-target figure instead of a
  flat `fail`.

### Deprecated
- `/generate` flags `--with-skills`, `--no-skills`, `--with-agents`, and
  `--no-agents` are recognized no-ops that print a pointer to `/scaffold`.
  Removed in 2.0.0.

### Fixed
- Acceptance criterion 10 read the first percentage in `coverage.md`, which
  `discover.md` instructs the agent to populate with an orphan rate — so a
  healthy run could report `fail` at 8%.
- `/generate` referenced `context.json → project_name` and
  `security_context.compliance_targets`; the real fields are `project.name`
  and `security_scope.compliance`.
- `context.schema.json` declared `project.detected.package_manifests` as an
  array of strings while `detect-stack` emitted objects.
- Removed the unused `max_depth` parameter from `detect_stack._walk`.
- `README.md` claimed three read-only hook commands against five registered
  hooks.

## [1.0.2] - 2026-05-25

### Changed
- `/enrich` command now surfaces open questions about the specification before
  assembling context (Phase 1b). When ambiguities exist — feature interpretation,
  unresolved FLAG items, cross-capability ownership, or spec seed open questions —
  the agent presents numbered options with a recommended choice and waits for user
  confirmation before proceeding to Phase 2.

## [1.0.1] - 2026-05-10

### Fixed
- Removed `extension.changelog` and `support` block from `extension.yml` — neither
  field is in the spec-kit extension schema, making the v1.0.0 manifest non-compliant
  with the Extension Development Guide.

## [1.0.0] - 2026-05-10

### Added
- Initial release of the EDCR brownfield pipeline as a spec-kit extension.
- All ten commands: init, scan, discover, report, assess, generate, finish, enrich, gate, validate.
- Methodology write-up and per-phase docs under `docs/`.
- Helper scripts under `scripts/` — Python core with bash + PowerShell shims:
  `detect-stack`, `list-manifests`, `parse-coverage`, `find-secrets`,
  `git-churn`, `validate-evidence`.
- Five lifecycle hooks: `before_specify`, `before_clarify`, `before_implement`,
  `after_implement`, `before_constitution`.
- `config_schema` for validation of `brownkit-config.yml`.
- `support` and `homepage` metadata for catalog discoverability.
