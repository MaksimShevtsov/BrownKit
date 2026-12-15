#!/usr/bin/env python3
"""Shared evidence-tree library: the artifact registry.

The registry is the single source of truth for what a BrownKit run writes
under `evidence/`. Docs (README "Evidence layout", docs/methodology.md, each
command's `# Outputs` section) are tested against it, so the documented tree
and the real tree cannot drift apart.

Library module, no CLI: imported by the evidence-* scripts from the same
directory. Stdlib only; Python >= 3.9.

Pattern syntax: paths are relative to the evidence dir and use `/`.
`*` matches within one path segment; `**` matches zero or more whole
segments. There is no other wildcard.
"""

from __future__ import annotations

import fnmatch
from dataclasses import dataclass
from typing import Optional

# Areas, in INDEX.md order. `commands` are the phases that write into the area.
AREAS = {
    "discovery": {
        "purpose": "Capability candidates, locked L1/L2 model, domain model, file coverage, blueprint fit",
        "commands": ("scan", "discover"),
    },
    "security": {
        "purpose": "Security signals, STRIDE threats, vulnerabilities, controls, security risk scores",
        "commands": ("scan", "assess"),
    },
    "qa": {
        "purpose": "Test inventory, coverage, testability, environments, QA context and QA risk",
        "commands": ("scan", "discover", "assess"),
    },
    "risk": {
        "purpose": "Unified security + QA risk per capability",
        "commands": ("assess",),
    },
    "reports": {
        "purpose": "Audience reports: stakeholder, architect, dev, SDET, security",
        "commands": ("report",),
    },
    "generate": {
        "purpose": "Capability-scoped AI contexts, security prompts, spec seeds, team handoff bundles",
        "commands": ("generate", "finish"),
    },
    "scaffold": {
        "purpose": "Staged agent tooling: run manifest, project instructions, prompts, hooks",
        "commands": ("scaffold",),
    },
}

PHASES = ("init", "scan", "discover", "report", "assess", "generate", "scaffold", "finish")


@dataclass(frozen=True)
class Artifact:
    pattern: str
    area: str                     # one of AREAS, or "root" for evidence-level files
    phase: str                    # one of PHASES
    description: str
    title: Optional[str] = None   # fixed string; never copied from a document heading
    read_first: Optional[int] = None  # rank inside the area's "Read first" list
    stamp: bool = False           # stamp-eligible markdown (gets BrownKit frontmatter)
    when: Optional[str] = None    # condition under which the artifact is written
    optional: bool = False        # may be absent even when `when` holds


A = Artifact

ARTIFACTS = (
    # --- evidence root -----------------------------------------------------
    A("context.json", "root", "init", "Project, security scope, QA scope, weights, registered inputs"),
    A("workflow.json", "root", "init", "Pipeline state: per-phase status, artifacts, adaptations, notes"),
    A(".gitignore", "root", "init", "Keeps .gitkeep placeholders trackable"),
    A("**/.gitkeep", "root", "init", "Placeholder for an empty directory", optional=True),
    A("acceptance-check.md", "root", "finish", "14-point acceptance checklist with verdicts",
      title="Acceptance check", stamp=True),
    A("README.md", "root", "finish", "Pipeline summary written at /finish"),
    A("manifest.json", "root", "finish", "Machine-readable index of every artifact, acceptance and teams"),

    # --- discovery ---------------------------------------------------------
    A("discovery/candidates.md", "discovery", "scan", "Capability candidates with confidence (S5 merge)",
      title="Capability candidates", stamp=True),
    A("discovery/signals/s1-packages.json", "discovery", "scan", "S1 package-structure signals"),
    A("discovery/signals/s2-schema.json", "discovery", "scan", "S2 database-schema signals",
      when="db_schema_analysis"),
    A("discovery/signals/s3-entrypoints.json", "discovery", "scan", "S3 backend entry-point signals"),
    A("discovery/signals/s4-frontend.json", "discovery", "scan", "S4 frontend entry-point signals",
      when="frontend_analysis"),
    A("discovery/analysis.md", "discovery", "discover", "D1/D2 candidate analysis and actions",
      title="Candidate analysis", stamp=True),
    A("discovery/coverage.md", "discovery", "discover", "D3 file-to-capability coverage and orphans",
      title="File-to-capability coverage", stamp=True),
    A("discovery/coverage-summary.json", "discovery", "discover", "D3 coverage figure (actual vs target)"),
    A("discovery/l1-capabilities.md", "discovery", "discover", "Locked L1 capabilities",
      title="L1 capabilities", read_first=2, stamp=True),
    A("discovery/l2-capabilities.md", "discovery", "discover", "L2 sub-capabilities with entity ownership",
      title="L2 capabilities", stamp=True),
    A("discovery/domain-model.md", "discovery", "discover",
      "Consolidated domain model: L1/L2, entities, security and QA context per capability",
      title=None, read_first=1, stamp=True),
    A("discovery/blueprint-comparison.md", "discovery", "discover", "D8 industry blueprint comparison",
      title="Blueprint comparison", stamp=True, when="blueprint"),
    A("discovery/dependency-graph.mmd", "discovery", "discover", "Capability dependency graph (Mermaid)",
      optional=True),

    # --- security ----------------------------------------------------------
    A("security/security-signals.json", "security", "scan", "SS1-SS4 security signal roll-up"),
    A("security/security-dependencies.json", "security", "scan", "SS2 dependency manifests and CVE lookups"),
    A("security/signals/ss1-static.json", "security", "scan", "SS1 static security patterns"),
    A("security/signals/ss3-config.json", "security", "scan", "SS3 configuration and infrastructure signals"),
    A("security/signals/ss4-data-sensitivity.json", "security", "scan", "SS4 data sensitivity classification"),
    A("security/threats/BC-*.json", "security", "assess", "STRIDE threat model for one capability",
      when="assess"),
    A("security/vulnerabilities/catalog.json", "security", "assess",
      "Vulnerability catalog: classification, location, capability, review status",
      read_first=2, when="assess"),
    A("security/controls/control-map.json", "security", "assess", "Control mapping across five families",
      when="assess"),
    A("security/risk-scores.json", "security", "assess", "Per-capability security risk scores with drivers",
      read_first=1, when="assess"),
    A("security/cross-capability-risks.json", "security", "assess", "Systemic risks spanning capabilities",
      when="assess"),
    A("security/gaps.json", "security", "assess", "Security and compliance gaps", when="assess"),

    # --- qa ----------------------------------------------------------------
    A("qa/qa-signals.json", "qa", "scan", "QS1-QS4 QA signal roll-up"),
    A("qa/test-inventory.json", "qa", "scan", "QS1 tests classified by level"),
    A("qa/coverage/coverage-map.json", "qa", "scan", "QS2 coverage per package with source and confidence"),
    A("qa/testability/testability-findings.json", "qa", "scan", "QS3 testability findings with seams"),
    A("qa/environments/environment-map.json", "qa", "scan", "QS4 declared vs covered environments"),
    A("qa/environments/ci-map.json", "qa", "scan", "QS4 CI pipeline map"),
    A("qa/environments/flaky-tests.json", "qa", "scan", "QS4 flaky-test history (if registered)"),
    A("qa/qa-context.json", "qa", "discover", "D6a QA context per capability", read_first=1),
    A("qa/qa-risk-scores.json", "qa", "assess", "Per-capability QA risk and posture", read_first=2,
      when="assess"),
    A("qa/qa-gaps.json", "qa", "assess", "QA strategy gaps", when="assess"),

    # --- risk --------------------------------------------------------------
    A("risk/unified-risk-map.json", "risk", "assess", "Unified composite per capability with 1-3 drivers",
      read_first=1, when="assess"),

    # --- reports -----------------------------------------------------------
    A("reports/stakeholder-report.md", "reports", "report", "Plain-language health and modernisation view",
      title="Stakeholder report", read_first=1, stamp=True),
    A("reports/architect-report.md", "reports", "report", "Topology, coupling, bounded contexts, options",
      title="Architect report", stamp=True),
    A("reports/dev-report.md", "reports", "report", "Capability map, refactor targets, sprint recommendations",
      title="Dev report", read_first=2, stamp=True),
    A("reports/sdet-report.md", "reports", "report", "Coverage, automation, testability, QA backlog",
      title="SDET report", stamp=True),
    A("reports/security-report.md", "reports", "report", "Risk-ranked findings and compliance posture",
      title="Security report", stamp=True, when="assess"),
    A("reports/domain-model-secured.md", "reports", "report", "Domain model with security overlay",
      title="Domain model with security overlay", stamp=True, when="assess"),
    A("reports/security-risk-map.json", "reports", "report", "Security risk map side-car", when="assess"),
    A("reports/threat-catalog.json", "reports", "report", "Threat catalog side-car", when="assess"),

    # --- generate ----------------------------------------------------------
    A("generate/capability-contexts/BC-*/context.md", "generate", "generate",
      "Capability context brief for scoped AI work", read_first=1),
    A("generate/capability-contexts/BC-*/files.txt", "generate", "generate",
      "Exact file scope for the capability"),
    A("generate/capability-contexts/BC-*/qa-brief.md", "generate", "generate", "QA brief for the capability"),
    A("generate/capability-contexts/BC-*/security-brief.md", "generate", "generate",
      "Security brief for the capability", when="assess"),
    A("generate/capability-contexts/BC-*/risks.json", "generate", "generate", "Compact risk slice"),
    A("generate/security-prompts.md", "generate", "generate", "Security-aware prompts citing finding ids",
      when="prompts"),
    A("generate/spec-seeds/BC-*-spec-seed.md", "generate", "generate", "Functional specification seed",
      read_first=2, when="spec_seeds"),
    # handoff bundles (/finish Part C)
    A("generate/handoff/*/README.md", "generate", "finish", "Team handoff bundle entry point"),
    A("generate/handoff/*/capabilities/BC-*/context.md", "generate", "finish", "Owned capability context"),
    A("generate/handoff/*/capabilities/BC-*/files.txt", "generate", "finish", "Owned capability file scope",
      optional=True),
    A("generate/handoff/*/capabilities/BC-*/qa-brief.md", "generate", "finish", "Owned capability QA brief"),
    A("generate/handoff/*/risk-overview.json", "generate", "finish", "Unified risk for owned capabilities",
      when="assess"),
    A("generate/handoff/*/spec-seeds/BC-*-spec-seed.md", "generate", "finish",
      "Spec seed for an owned capability", optional=True),
    A("generate/handoff/*/reports/dev-slice.md", "generate", "finish", "Dev report filtered to the team"),
    A("generate/handoff/*/reports/sdet-slice.md", "generate", "finish", "SDET report filtered to the team"),
    A("generate/handoff/*/reports/security-slice.md", "generate", "finish",
      "Security report filtered to the team", when="assess"),
    A("generate/handoff/*/open-questions.md", "generate", "finish", "FLAG items and gaps for the team"),
    A("generate/handoff/shared/compliance-gaps.md", "generate", "finish",
      "Compliance gaps touching several teams", optional=True),
    A("generate/handoff/shared/infrastructure.md", "generate", "finish",
      "Infrastructure items with owner recommendations"),
    A("generate/handoff/handoff-conflicts.md", "generate", "finish", "Capabilities spanning team boundaries",
      optional=True),

    # --- scaffold ----------------------------------------------------------
    A("scaffold/run-manifest.json", "scaffold", "scaffold",
      "Record of written / merged / skipped paths per run", read_first=1),
    A("scaffold/instructions.md", "scaffold", "scaffold", "Project-level AI brief (staged)", read_first=2),
    A("scaffold/prompts/*.md", "scaffold", "scaffold", "Staged dev prompt", optional=True),
    A("scaffold/hooks/*.json", "scaffold", "scaffold", "Staged hook definition", optional=True),
)

# Directories /init must create so later phases can write without path errors.
INIT_DIRS = (
    "discovery", "discovery/signals",
    "security", "security/signals", "security/threats", "security/vulnerabilities", "security/controls",
    "qa", "qa/coverage", "qa/testability", "qa/environments",
    "risk", "reports",
    "generate", "generate/capability-contexts", "generate/spec-seeds", "generate/handoff",
    "scaffold",
)


def _match_segments(pat: list[str], path: list[str]) -> bool:
    if not pat:
        return not path
    head = pat[0]
    if head == "**":
        return any(_match_segments(pat[1:], path[i:]) for i in range(len(path) + 1))
    if not path:
        return False
    return fnmatch.fnmatchcase(path[0], head) and _match_segments(pat[1:], path[1:])


def match(pattern: str, path: str) -> bool:
    """True when `path` (relative, `/`-separated) matches a registry pattern."""
    return _match_segments(pattern.split("/"), path.strip("/").split("/"))


def lookup(path: str) -> list[Artifact]:
    """All registry entries matching `path` (a well-formed registry yields 0 or 1)."""
    return [a for a in ARTIFACTS if match(a.pattern, path)]


def by_area(area: str) -> list[Artifact]:
    return [a for a in ARTIFACTS if a.area == area]
