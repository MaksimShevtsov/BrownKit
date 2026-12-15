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
segments; `{team}` matches one whole segment naming a handoff team (any
name except `shared`, see TEAM_TOKEN). There is no other wildcard.

Paths given to `match()` and `lookup()` are normalized first, see
`normalize()`.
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
    A("generate/handoff/{team}/README.md", "generate", "finish", "Team handoff bundle entry point"),
    A("generate/handoff/{team}/capabilities/BC-*/context.md", "generate", "finish", "Owned capability context"),
    A("generate/handoff/{team}/capabilities/BC-*/files.txt", "generate", "finish", "Owned capability file scope",
      optional=True),
    A("generate/handoff/{team}/capabilities/BC-*/qa-brief.md", "generate", "finish", "Owned capability QA brief"),
    # /finish copies capability contexts into the bundle; an agent that copies
    # the whole capability-contexts/BC-NNN/ folder brings these two along.
    # Tolerated, not required.
    A("generate/handoff/{team}/capabilities/BC-*/security-brief.md", "generate", "finish",
      "Owned capability security brief", when="assess", optional=True),
    A("generate/handoff/{team}/capabilities/BC-*/risks.json", "generate", "finish",
      "Owned capability risk slice", optional=True),
    A("generate/handoff/{team}/risk-overview.json", "generate", "finish", "Unified risk for owned capabilities",
      when="assess"),
    A("generate/handoff/{team}/spec-seeds/BC-*-spec-seed.md", "generate", "finish",
      "Spec seed for an owned capability", optional=True),
    A("generate/handoff/{team}/reports/dev-slice.md", "generate", "finish", "Dev report filtered to the team"),
    A("generate/handoff/{team}/reports/sdet-slice.md", "generate", "finish", "SDET report filtered to the team"),
    A("generate/handoff/{team}/reports/security-slice.md", "generate", "finish",
      "Security report filtered to the team", when="assess"),
    A("generate/handoff/{team}/open-questions.md", "generate", "finish", "FLAG items and gaps for the team"),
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


# The team segment of handoff bundle paths. `/finish` writes one bundle per
# team under generate/handoff/<team-id>/ and puts cross-team files in
# generate/handoff/shared/. So `shared` is a reserved team id: it never names
# a team, and files under shared/ never resolve as team bundle files. A
# shared/README.md, which /finish does not write, is simply unregistered.
TEAM_TOKEN = "{team}"
RESERVED_TEAM_IDS = frozenset({"shared"})

DEFAULT_EVIDENCE_DIR = "evidence"


def _clean(path: str) -> list[str]:
    """`\\` -> `/`, then split, dropping empty and `.` segments."""
    return [s for s in path.replace("\\", "/").split("/") if s not in ("", ".")]


def normalize(path: str, evidence_dir: str = DEFAULT_EVIDENCE_DIR) -> str:
    """Turn a path as callers write it into a registry-relative path.

    Exactly this, in order:
    1. every `\\` becomes `/` (Windows and PowerShell callers);
    2. empty and `.` segments are dropped, so `./x`, `x//y` and a trailing
       `/` all reduce to `x` / `x/y`;
    3. if the path then starts with the evidence dir's own segments
       (`evidence_dir`, cleaned the same way; default `evidence`) followed by
       at least one more segment, that prefix is stripped once. A falsy
       `evidence_dir` skips this step.

    Nothing else is touched. An absolute path (leading `/` or a drive such
    as `C:`) keeps its leading `/` and is not stripped; it and any path with
    a `..` segment match no pattern (see `match()`). No registry pattern
    starts with `evidence`, so step 3 can't eat a real registry segment for
    the default dir.
    """
    slashed = path.replace("\\", "/")
    if slashed.startswith("/") or (len(slashed) > 1 and slashed[1] == ":"):
        return "/" + "/".join(_clean(slashed))
    segs = _clean(slashed)
    prefix = _clean(evidence_dir) if evidence_dir else []
    if prefix and len(segs) > len(prefix) and segs[:len(prefix)] == prefix:
        segs = segs[len(prefix):]
    return "/".join(segs)


def match_segment(pattern_seg: str, seg: str) -> bool:
    """One pattern segment (not `**`) against one path segment."""
    if pattern_seg == TEAM_TOKEN:
        return bool(seg) and seg not in RESERVED_TEAM_IDS
    return fnmatch.fnmatchcase(seg, pattern_seg)


def _match_segments(pat: list[str], path: list[str]) -> bool:
    if not pat:
        return not path
    head = pat[0]
    if head == "**":
        return any(_match_segments(pat[1:], path[i:]) for i in range(len(path) + 1))
    if not path:
        return False
    return match_segment(head, path[0]) and _match_segments(pat[1:], path[1:])


def _match_normalized(pattern: str, norm: str) -> bool:
    # Registry paths are relative to the evidence dir, so an absolute path or
    # one with a `..` segment never matches.
    segs = norm.split("/")
    if not norm or norm.startswith("/") or ".." in segs:
        return False
    return _match_segments(pattern.split("/"), segs)


def _candidates(path: str, evidence_dir: str) -> list[str]:
    """The path as given (steps 1-2 of `normalize()`), then, only if it
    differs, with the evidence-dir prefix stripped (step 3).

    The as-given form is tried first because an evidence dir may share its
    name with a registry segment: with `evidence_dir="reports"`, the already
    relative `reports/stakeholder-report.md` must not lose its `reports/`.
    """
    as_given = normalize(path, "")
    stripped = normalize(path, evidence_dir)
    return [as_given] if stripped == as_given else [as_given, stripped]


def match(pattern: str, path: str, evidence_dir: str = DEFAULT_EVIDENCE_DIR) -> bool:
    """True when `path` matches `pattern`, as given or with the evidence-dir
    prefix stripped (see `lookup()` for the order)."""
    return any(_match_normalized(pattern, c) for c in _candidates(path, evidence_dir))


def lookup(path: str, evidence_dir: str = DEFAULT_EVIDENCE_DIR) -> list[Artifact]:
    """All registry entries matching `path`. A well-formed registry yields
    0 or 1 entries.

    The path is normalized once. It is looked up as given first; only when
    that finds nothing is the evidence-dir prefix stripped and the lookup
    repeated (see `_candidates()`).
    """
    for norm in _candidates(path, evidence_dir):
        hits = [a for a in ARTIFACTS if _match_normalized(a.pattern, norm)]
        if hits:
            return hits
    return []


def by_area(area: str) -> list[Artifact]:
    return [a for a in ARTIFACTS if a.area == area]
