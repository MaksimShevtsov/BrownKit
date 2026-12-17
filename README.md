# BrownKit

**Evidence-driven brownfield discovery for [spec-kit](https://github.com/github/spec-kit).**

BrownKit packages the EDCR (Evidence → Discovery → Capabilities → Risk)
methodology as a spec-kit extension. It turns an existing codebase into a
locked capability model with security and QA risk overlays — ready for
modernization planning, AI-assisted refactoring, and per-team handoff.

## Pipeline

```
/init → /scan → /discover → [/report] → /assess → /generate → [/scaffold] → /finish
```

| Command | Purpose |
| --- | --- |
| `speckit.brownkit.init`     | Capture project, security, and QA scope. Create the evidence tree. |
| `speckit.brownkit.scan`     | Extract capability, security, and QA signals from code + external inputs. |
| `speckit.brownkit.discover` | Verify candidates; lock L1/L2 capabilities; build domain model. |
| `speckit.brownkit.report`   | Emit stakeholder / architect / dev / SDET / (conditional) security reports. |
| `speckit.brownkit.assess`   | STRIDE per capability + QA risk analysis + unified scoring. |
| `speckit.brownkit.generate` | Capability-scoped AI contexts and spec seeds. |
| `speckit.brownkit.scaffold`  | Skills, subagents, prompts, hooks, and project instructions, installed per client. |
| `speckit.brownkit.finish`   | Validate acceptance criteria and package per-team handoffs. |

## Hooks

Five hooks plug into the spec-kit workflow. Four of them — `enrich`
(fired both before specify and before clarify), `gate`, and `validate` —
are read-only: they surface a slice of existing evidence without
re-running analysis. The remaining hook invokes `/generate`, which writes
under `evidence/`. All five are optional and prompt before running.

| Command | Fires | Purpose |
| --- | --- | --- |
| `speckit.brownkit.enrich`   | before specify / clarify | Surface matching L1/L2 capabilities and spec seeds for the feature in scope. |
| `speckit.brownkit.gate`     | before implement         | Run the deterministic `gate-verdict` script: PASS / WARN / BLOCK / NOT-ASSESSED from `/assess` evidence, verdict line quoted verbatim. |
| `speckit.brownkit.validate` | after implement          | Verify the delivered implementation against spec seed commitments, security constraints, and QA targets. |
| `speckit.brownkit.generate` | before constitution      | Prepare capability-scoped AI contexts and spec seeds before a constitution update. Writes under `evidence/`. |

Pass `--strict` to `gate` or `validate` to treat unresolved findings as a
hard stop. For `gate`, `--strict` halts on a `BLOCK` or `NOT-ASSESSED`
verdict; by default both require explicit acknowledgement before spec-kit
continues. The verdict itself is always computed by the
[`gate-verdict` script](scripts/README.md), never classified by the agent.

## Install

```bash
specify extension add brownkit --from https://github.com/MaksimShevtsov/BrownKit/archive/refs/tags/v1.3.1.zip
```

Because `--from` installs from a URL rather than a catalog, `specify extension add` asks `Continue? [y/N]` — answer `y` to proceed.

## Before you run: keep secrets away from the agent

BrownKit analyzes whatever the agent can read; controlling that access is your choice. Before running `/scan` on a repository that may hold local secret files, we recommend blocking the agent from reading them:

- **Claude Code:** add `Read` deny rules to `.claude/settings.json` (using `**/` so they match at any depth; `Read` rules do not cover `Bash` commands such as `cat .env`):

  ```json
  {
    "permissions": {
      "deny": ["Read(**/.env)", "Read(**/.env.*)", "Read(**/.envrc)"]
    }
  }
  ```

- **GitHub Copilot (VS Code agent mode, Copilot CLI):** content exclusion does not reliably cover agent mode, so add a `PreToolUse` hook in `.github/hooks/` that denies reads of those files. See the example hook at [docs/examples/agent-hooks](https://github.com/MaksimShevtsov/BrownKit/tree/main/docs/examples/agent-hooks) (`docs/examples/` is excluded from release archives).
- **Other agents:** configure their equivalent file-access deny rules or pre-tool hooks.
- **Test it:** ask the agent to read `.env`; it should refuse.

These controls block the agent's own tools, not every program it runs; keeping secrets out of the working tree is the safest setup.

BrownKit's scripts do not write secret values to evidence (`find-secrets` reports file, line and type only), the prompts tell the agent not to quote them, and `validate-evidence` fails if one appears.

## Update

The `specify extension update` command does not support external URLs, so updating requires a remove + re-add:

```bash
specify extension remove brownkit && specify extension add brownkit --from https://github.com/MaksimShevtsov/BrownKit/archive/refs/tags/v<NEW_VERSION>.zip
```

Replace `<NEW_VERSION>` with the target version (e.g. `v1.3.1`). Check [`CHANGELOG.md`](CHANGELOG.md) for what changed between versions before updating.

## Configure

Copy `config-template.yml` to `brownkit-config.yml` in your project root and
adjust scope. All fields are optional — the pipeline adapts to available
signals and marks absent inputs as `not-collected` rather than fabricating
defaults.

## Evidence layout

After a full run:

```
evidence/
├── context.json, workflow.json, .gitignore           /init
├── acceptance-check.md, README.md, manifest.json     /finish
├── INDEX.md, index.json, capabilities.md, log.jsonl, log.md,
│   .gitattributes, a README.md in every area         evidence-index (end of each writing command)
├── decisions/   one .md record per decision          evidence-decision; /discover (capability lock)
├── discovery/
│   ├── candidates.md, signals/s1-packages.json, s2-schema.json,
│   │   s3-entrypoints.json, s4-frontend.json                            /scan
│   └── analysis.md, coverage.md, coverage-summary.json, l1-capabilities.md,
│       l2-capabilities.md, domain-model.md, blueprint-comparison.md,
│       dependency-graph.mmd (optional)                                  /discover
├── security/
│   ├── security-signals.json, security-dependencies.json,
│   │   signals/ss1-static.json, ss3-config.json, ss4-data-sensitivity.json   /scan
│   └── threats/BC-NNN.json, vulnerabilities/catalog.json, controls/control-map.json,
│       risk-scores.json, cross-capability-risks.json, gaps.json         /assess
├── qa/
│   ├── qa-signals.json, test-inventory.json, coverage/coverage-map.json,
│   │   testability/testability-findings.json,
│   │   environments/environment-map.json, ci-map.json, flaky-tests.json   /scan
│   ├── qa-context.json                                                  /discover
│   └── qa-risk-scores.json, qa-gaps.json                                /assess
├── risk/        unified-risk-map.json                                   /assess
├── reports/     stakeholder-report.md, architect-report.md, dev-report.md, sdet-report.md;
│                with /assess: security-report.md, domain-model-secured.md,
│                security-risk-map.json, threat-catalog.json             /report
├── generate/
│   ├── capability-contexts/BC-NNN/  context.md, files.txt, qa-brief.md,
│   │                                security-brief.md, risks.json       /generate
│   ├── security-prompts.md, spec-seeds/BC-NNN-spec-seed.md              /generate
│   └── handoff/<team>/ (README.md, capabilities/, reports/, spec-seeds/,
│       risk-overview.json, open-questions.md), handoff/shared/,
│       handoff-conflicts.md                                             /finish
└── scaffold/    run-manifest.json, instructions.md, prompts/, hooks/    /scaffold
```

### Navigating evidence

Start at `evidence/INDEX.md`: what each area holds, its status and where to
read first. Each area's `README.md` lists its files, `capabilities.md`
follows one capability across areas, and `index.json` records each file's
hash, source commit and inputs. All of these are generated by
`evidence-index` at the end of every writing command; never edit them.
`evidence-tree --status` says which areas are stale (the code or the
evidence they were derived from changed since they were produced); this is
a warning only and never changes a gate verdict. Review decisions (false
positives, accepted risks, gate waivers) are records in `decisions/`,
written by `evidence-decision`.

## Methodology

Full write-up in [`docs/methodology.md`](docs/methodology.md). Per-phase
specs live in [`docs/phases/`](docs/phases/).

## Helper scripts

Deterministic accelerators (coverage parsers, git churn, secret scan,
acceptance validator, gate verdict) live under [`scripts/`](scripts/README.md),
with three for the evidence itself: `evidence-tree` (read-only map and
freshness), `evidence-index` (the generated navigation files, provenance
and run log) and `evidence-decision` (decision records). Python core with
bash and PowerShell shims. Stdlib only; Python ≥ 3.9.

## License

[MIT](LICENSE).
