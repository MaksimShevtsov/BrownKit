#!/usr/bin/env python3
"""Shared evidence-tree library: the artifact registry, plus the frontmatter,
hashing and clock primitives the evidence scripts share.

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

Provenance primitives (frontmatter, `content_hash`, `now`) are described
in their own sections below; the frontmatter format is user documentation
in docs/schemas/frontmatter.md.
"""

from __future__ import annotations

import datetime as _dt
import fnmatch
import hashlib
import json
import os
import re
import stat
import tempfile
from dataclasses import dataclass, replace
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
    inputs: tuple = ()            # what it is derived from; see INPUTS below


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

# --- inputs: what each artifact is derived from -----------------------------
#
# Each value lists registry patterns (exactly as written in ARTIFACTS) and
# named external sources (EXTERNAL_INPUTS). The table says which upstream
# content an artifact depends on, so a change upstream can later be shown as
# a reason the artifact may be out of date. Only declared here; nothing
# hashes or records the inputs yet.
#
# An input is listed only when the producing command's prompt names it (or
# states the dependency in so many words); tests pin each entry to that
# text, so the table can't claim a dependency the pipeline doesn't have.
#
# workflow.json is deliberately never an input: every phase rewrites it, so
# depending on it would make everything look changed after every run.

# External sources: the analyzed code itself, and the optional files a user
# registers in context.json -> inputs (one name per key of that object).
EXTERNAL_INPUTS = {
    "codebase": "The analyzed source tree (context.json codebase path)",
    "inputs.ndepend_export": "NDepend export registered in context.json",
    "inputs.db_schema_export": "Database schema export registered in context.json",
    "inputs.coverage_report": "Coverage report registered in context.json",
    "inputs.flaky_test_history": "Flaky-test history registered in context.json",
    "inputs.defect_export": "Defect export registered in context.json",
    "inputs.entry_point_list": "Entry-point list registered in context.json",
}

_SIG = ("discovery/signals/s1-packages.json", "discovery/signals/s2-schema.json",
        "discovery/signals/s3-entrypoints.json", "discovery/signals/s4-frontend.json")
_DM, _L1, _L2 = "discovery/domain-model.md", "discovery/l1-capabilities.md", "discovery/l2-capabilities.md"
_COV = "discovery/coverage.md"
_THREATS, _CATALOG = "security/threats/BC-*.json", "security/vulnerabilities/catalog.json"
_CONTROLS, _SEC_RISK = "security/controls/control-map.json", "security/risk-scores.json"
_XCAP, _SEC_GAPS = "security/cross-capability-risks.json", "security/gaps.json"
_QA_CTX, _QA_SIG = "qa/qa-context.json", "qa/qa-signals.json"
_QA_RISK, _QA_GAPS = "qa/qa-risk-scores.json", "qa/qa-gaps.json"
_TESTABILITY = "qa/testability/testability-findings.json"
_UNIFIED = "risk/unified-risk-map.json"
_CTX = "generate/capability-contexts/BC-*/"

INPUTS = {
    # /scan reads the code (and registered exports) and rolls signals up
    "discovery/signals/s1-packages.json": ("codebase", "inputs.ndepend_export"),
    "discovery/signals/s2-schema.json": ("codebase", "inputs.db_schema_export"),
    "discovery/signals/s3-entrypoints.json": ("codebase", "inputs.entry_point_list"),
    "discovery/signals/s4-frontend.json": ("codebase",),
    "discovery/candidates.md": _SIG,
    "security/signals/ss1-static.json": ("codebase",),
    "security/signals/ss3-config.json": ("codebase",),
    "security/signals/ss4-data-sensitivity.json": ("codebase",),
    "security/security-dependencies.json": ("codebase",),
    "security/security-signals.json": ("security/signals/ss1-static.json", "security/signals/ss3-config.json",
                                       "security/signals/ss4-data-sensitivity.json",
                                       "security/security-dependencies.json"),
    "qa/test-inventory.json": ("codebase",),
    "qa/coverage/coverage-map.json": ("codebase", "inputs.coverage_report"),
    "qa/testability/testability-findings.json": ("codebase",),
    "qa/environments/environment-map.json": ("codebase",),
    "qa/environments/ci-map.json": ("codebase",),
    "qa/environments/flaky-tests.json": ("codebase", "inputs.flaky_test_history"),
    "qa/qa-signals.json": ("qa/test-inventory.json", "qa/coverage/coverage-map.json", _TESTABILITY,
                           "qa/environments/environment-map.json", "qa/environments/ci-map.json",
                           "qa/environments/flaky-tests.json"),
    # /discover
    "discovery/analysis.md": ("discovery/candidates.md", "codebase"),
    "discovery/l1-capabilities.md": ("discovery/analysis.md",),
    "discovery/l2-capabilities.md": (_L1, "codebase"),
    "discovery/coverage.md": (_L1, _L2, "codebase"),
    "discovery/coverage-summary.json": (_COV,),
    "discovery/domain-model.md": (_L1, _L2, "security/security-signals.json", _QA_SIG),
    "discovery/blueprint-comparison.md": (_L1,),
    "discovery/dependency-graph.mmd": (_L1, _L2),
    "qa/qa-context.json": (_QA_SIG, _L1, _L2, "inputs.defect_export"),
    # /assess
    "security/threats/BC-*.json": (_DM, "security/security-signals.json", "codebase"),
    "security/vulnerabilities/catalog.json": ("security/signals/ss1-static.json",
                                              "security/security-dependencies.json", _THREATS, "codebase"),
    "security/controls/control-map.json": (_THREATS, "codebase"),
    "security/risk-scores.json": (_DM, _THREATS, _CATALOG, _CONTROLS),
    "security/cross-capability-risks.json": (_SEC_RISK, _CATALOG),
    "security/gaps.json": (_CONTROLS, _CATALOG),
    "qa/qa-risk-scores.json": (_QA_CTX,),
    "qa/qa-gaps.json": (_QA_CTX, _TESTABILITY),
    "risk/unified-risk-map.json": (_SEC_RISK, _QA_RISK),
    # /report
    "reports/stakeholder-report.md": (_DM, _L1, _UNIFIED, "discovery/blueprint-comparison.md"),
    "reports/architect-report.md": (_DM, _L2, _COV, "discovery/blueprint-comparison.md"),
    "reports/dev-report.md": (_DM, _L2, _CATALOG),
    "reports/sdet-report.md": (_QA_CTX, _QA_RISK),
    "reports/security-report.md": (_SEC_RISK, _CATALOG, _XCAP),
    "reports/domain-model-secured.md": (_DM, _SEC_RISK),
    "reports/security-risk-map.json": (_SEC_RISK, _UNIFIED),
    "reports/threat-catalog.json": (_THREATS, _CATALOG, _CONTROLS),
    # /generate
    _CTX + "context.md": (_DM, _L2, _QA_CTX, _UNIFIED),
    _CTX + "files.txt": ("codebase",),
    _CTX + "qa-brief.md": (_QA_CTX,),
    _CTX + "security-brief.md": (_CATALOG, _CONTROLS, _SEC_RISK),
    _CTX + "risks.json": (_UNIFIED, _SEC_RISK),
    "generate/security-prompts.md": (_CATALOG,),
    "generate/spec-seeds/BC-*-spec-seed.md": (_DM, _L2, _QA_CTX, "reports/dev-report.md"),
    # /scaffold
    "scaffold/instructions.md": (_DM, _L1, "context.json"),
    "scaffold/prompts/*.md": (_CTX + "context.md",),
    "scaffold/hooks/*.json": ("context.json",),
    "scaffold/run-manifest.json": ("scaffold/instructions.md", "scaffold/prompts/*.md", "scaffold/hooks/*.json"),
    # /finish
    "acceptance-check.md": (_DM, _L1, _COV, "discovery/coverage-summary.json", "discovery/blueprint-comparison.md",
                            _THREATS, _CATALOG, _SEC_RISK, _XCAP, _QA_RISK, _UNIFIED,
                            "reports/stakeholder-report.md", "reports/architect-report.md",
                            "reports/dev-report.md", "reports/sdet-report.md"),
    "README.md": ("acceptance-check.md",),
    "manifest.json": ("acceptance-check.md",),
    "generate/handoff/{team}/README.md": (_L1, _DM, "reports/dev-report.md", "reports/sdet-report.md"),
    "generate/handoff/{team}/capabilities/BC-*/context.md": (_CTX + "context.md",),
    "generate/handoff/{team}/capabilities/BC-*/files.txt": (_CTX + "files.txt",),
    "generate/handoff/{team}/capabilities/BC-*/qa-brief.md": (_CTX + "qa-brief.md",),
    "generate/handoff/{team}/capabilities/BC-*/security-brief.md": (_CTX + "security-brief.md",),
    "generate/handoff/{team}/capabilities/BC-*/risks.json": (_CTX + "risks.json",),
    "generate/handoff/{team}/risk-overview.json": (_UNIFIED,),
    "generate/handoff/{team}/spec-seeds/BC-*-spec-seed.md": ("generate/spec-seeds/BC-*-spec-seed.md",),
    "generate/handoff/{team}/reports/dev-slice.md": ("reports/dev-report.md",),
    "generate/handoff/{team}/reports/sdet-slice.md": ("reports/sdet-report.md",),
    "generate/handoff/{team}/reports/security-slice.md": ("reports/security-report.md",),
    "generate/handoff/{team}/open-questions.md": (_DM, _SEC_GAPS),
    "generate/handoff/shared/compliance-gaps.md": (_SEC_GAPS,),
    "generate/handoff/shared/infrastructure.md": ("security/signals/ss3-config.json",),
    "generate/handoff/handoff-conflicts.md": (_DM, _L1),
}

ARTIFACTS = tuple(replace(a, inputs=INPUTS.get(a.pattern, ())) for a in ARTIFACTS)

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


# --- frontmatter -------------------------------------------------------------
#
# BrownKit writes a small YAML frontmatter block on some markdown artifacts.
# The scripts are stdlib only, so the block uses a restricted YAML subset that
# a tiny parser can read exactly:
#
#   key: scalar          plain or "double-quoted" (JSON escapes), one line
#   key: [a, b]          flow list of scalars
#   key:                 block list of scalars
#     - a
#
# No maps, no multi-line strings, no anchors, aliases, tags or comments.
# Anything else is rejected rather than guessed at. Scalars `true`/`false`
# are booleans and digit-only scalars are integers; every other scalar is a
# string. Keys are emitted in FRONTMATTER_KEYS order, unknown keys after
# them in sorted order, so a block is byte-for-byte reproducible.

FRONTMATTER_KEYS = ("id", "title", "phase", "produced_by", "brownkit_version", "created",
                    "source_commit", "source_dirty", "inputs", "status", "links", "capabilities")

_BOM = "\ufeff"
_DELIM = re.compile(r"---[ \t]*\r?\n")
_KEY_LINE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*):(?:[ \t]+(.*?))?[ \t]*$")
_ITEM_LINE = re.compile(r"^[ \t]+-[ \t]+(.*?)[ \t]*$")
_INT = re.compile(r"^-?[0-9]+$")
# A plain scalar: no leading indicator character, no ": " or " #", no
# surrounding space, and not something YAML would read as another type.
_PLAIN = re.compile(r"^[A-Za-z0-9_./][^\n]*$")
_RESERVED_PLAIN = {"true", "false", "yes", "no", "on", "off", "null", "~", ""}

# What makes a leading block BrownKit's own (and so safe to replace or strip):
# a `brownkit_version:` line and a `produced_by:` naming a BrownKit command or
# script. Matched per line, so it also recognizes a damaged BrownKit block.
_BK_VERSION_LINE = re.compile(r"^brownkit_version:[ \t]*\S", re.MULTILINE)
_BK_PRODUCER_LINE = re.compile(
    r"""^produced_by:[ \t]*["']?(?:speckit\.brownkit\.[a-z-]+|evidence-index)["']?[ \t]*\r?$""",
    re.MULTILINE)


class FrontmatterError(ValueError):
    pass


def split_frontmatter(text: str):
    """(bom, block, body) for a text that may start with a frontmatter block.

    `block` is the text between the `---` lines, or None when the text does
    not start with one (after an optional UTF-8 BOM). An opening `---` with no
    closing line is not a block. Line endings may be LF or CRLF.
    """
    bom = _BOM if text.startswith(_BOM) else ""
    rest = text[len(bom):]
    m = _DELIM.match(rest)
    if not m:
        return bom, None, rest
    pos = m.end()
    while pos <= len(rest):
        nl = rest.find("\n", pos)
        line_end = len(rest) if nl < 0 else nl + 1
        line = rest[pos:line_end]
        if line.rstrip("\r\n").rstrip(" \t") == "---":
            return bom, rest[m.end():pos], rest[line_end:]
        if nl < 0:
            break
        pos = line_end
    return bom, None, rest


def is_brownkit_block(block) -> bool:
    return (block is not None and bool(_BK_VERSION_LINE.search(block))
            and bool(_BK_PRODUCER_LINE.search(block)))


def _parse_scalar(raw: str):
    if raw.startswith('"'):
        try:
            value = json.loads(raw)
        except ValueError:
            raise FrontmatterError(f"bad quoted scalar: {raw}")
        if not isinstance(value, str):
            raise FrontmatterError(f"bad quoted scalar: {raw}")
        return value
    if raw.startswith(("'", "&", "*", "!", "|", ">", "{", "[", "%", "@", "`", "#")):
        raise FrontmatterError(f"unsupported scalar: {raw}")
    if ": " in raw or " #" in raw or raw.endswith(":"):
        raise FrontmatterError(f"unsupported scalar: {raw}")
    if raw == "true":
        return True
    if raw == "false":
        return False
    if _INT.match(raw):
        return int(raw)
    if raw.lower() in _RESERVED_PLAIN:
        raise FrontmatterError(f"ambiguous scalar: {raw!r}")
    return raw


def _parse_flow_list(raw: str) -> list:
    inner = raw[1:-1].strip()
    if not inner:
        return []
    items, buf, quoted, i = [], "", False, 0
    while i < len(inner):
        ch = inner[i]
        if quoted:
            buf += ch
            if ch == "\\" and i + 1 < len(inner):
                buf += inner[i + 1]
                i += 1
            elif ch == '"':
                quoted = False
        elif ch == '"':
            quoted, buf = True, buf + ch
        elif ch == ",":
            items.append(buf.strip())
            buf = ""
        elif ch in "[]{}":
            raise FrontmatterError(f"nested collection in flow list: {raw}")
        else:
            buf += ch
        i += 1
    if quoted:
        raise FrontmatterError(f"unterminated quote in flow list: {raw}")
    items.append(buf.strip())
    if any(item == "" for item in items):
        raise FrontmatterError(f"empty item in flow list: {raw}")
    return [_parse_scalar(item) for item in items]


def parse_block(block: str) -> dict:
    """Parse the text between the `---` lines. Raises FrontmatterError."""
    meta, key = {}, None
    for n, line in enumerate(block.replace("\r\n", "\n").split("\n"), 1):
        if not line.strip():
            continue
        item = _ITEM_LINE.match(line)
        if item:
            if key is None or not isinstance(meta.get(key), list) or meta.get(key + "\0flow"):
                raise FrontmatterError(f"line {n}: list item without a block-list key")
            meta[key].append(_parse_scalar(item.group(1)))
            continue
        m = _KEY_LINE.match(line)
        if not m:
            raise FrontmatterError(f"line {n}: not `key: value` or `- item`: {line.strip()}")
        key, raw = m.group(1), m.group(2)
        if key in meta:
            raise FrontmatterError(f"line {n}: duplicate key {key}")
        if raw is None or raw == "":
            meta[key] = []           # block list follows (an empty one is allowed)
        elif raw.startswith("[") and raw.endswith("]"):
            meta[key] = _parse_flow_list(raw)
            meta[key + "\0flow"] = True
        else:
            meta[key] = _parse_scalar(raw)
    return {k: v for k, v in meta.items() if not k.endswith("\0flow")}


def parse_frontmatter(text: str):
    """(meta, body, error).

    meta is None when there is no leading block, or when the block is not in
    the supported subset (then `error` says why). `body` is everything after
    the block (the whole text, minus a BOM, when there is none).
    """
    _, block, body = split_frontmatter(text)
    if block is None:
        return None, body, None
    try:
        return parse_block(block), body, None
    except FrontmatterError as exc:
        return None, body, str(exc)


def _emit_scalar(value) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if not isinstance(value, str):
        raise FrontmatterError(f"unsupported value type: {type(value).__name__}")
    if "\n" in value or "\r" in value:
        raise FrontmatterError("multi-line strings are not supported")
    plain_ok = (_PLAIN.match(value) and ": " not in value and " #" not in value
                and not value.endswith((" ", ":")) and "," not in value
                and value.lower() not in _RESERVED_PLAIN and not _INT.match(value))
    return value if plain_ok else json.dumps(value, ensure_ascii=False)


def emit_frontmatter(meta: dict) -> str:
    """The full block, `---` lines included, LF endings. Lists are emitted as
    block lists (one item per line, easy to diff); empty lists as `[]`."""
    order = [k for k in FRONTMATTER_KEYS if k in meta]
    order += sorted(k for k in meta if k not in FRONTMATTER_KEYS)
    lines = ["---"]
    for key in order:
        if not re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", key):
            raise FrontmatterError(f"bad key: {key!r}")
        value = meta[key]
        if value is None:
            raise FrontmatterError(f"{key}: null is not supported; omit the key")
        if isinstance(value, (list, tuple)):
            if not value:
                lines.append(f"{key}: []")
                continue
            lines.append(f"{key}:")
            for item in value:
                if isinstance(item, (list, tuple, dict)):
                    raise FrontmatterError(f"{key}: nested collections are not supported")
                lines.append(f"  - {_emit_scalar(item)}")
        elif isinstance(value, dict):
            raise FrontmatterError(f"{key}: maps are not supported")
        else:
            lines.append(f"{key}: {_emit_scalar(value)}")
    lines.append("---")
    return "\n".join(lines) + "\n"


def strip_brownkit_block(text: str) -> str:
    """Remove a leading BrownKit frontmatter block, keeping a BOM and the body
    byte-for-byte. Any other leading block is content and stays."""
    bom, block, body = split_frontmatter(text)
    return bom + body if is_brownkit_block(block) else text


def _write_atomic(path: str, data: bytes) -> None:
    """Replace `path` with `data` via a temp file in the same folder, keeping
    the file's permission bits (mkstemp creates the temp file as 0600)."""
    folder = os.path.dirname(os.path.abspath(path))
    mode = stat.S_IMODE(os.stat(path).st_mode)
    fd, tmp = tempfile.mkstemp(dir=folder, prefix=".brownkit-", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def stamp(path: str, meta: dict) -> str:
    """Put a BrownKit frontmatter block at the top of a markdown file.

    Replaces an existing BrownKit block; never touches the body. Returns:
    - "stamped": the file changed;
    - "unchanged": the block was already identical (the file is not
      rewritten, so its mtime stays);
    - "foreign-frontmatter": the file starts with someone else's block. It is
      left alone: replacing the block would destroy it, and stacking ours
      above it would break the tools that read it;
    - "not-utf8": the file isn't UTF-8 text. It is left alone rather than
      failing the whole run.
    A file's permission bits are kept.
    """
    with open(path, "rb") as fh:
        raw = fh.read()
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return "not-utf8"
    bom, block, body = split_frontmatter(text)
    if block is not None and not is_brownkit_block(block):
        return "foreign-frontmatter"
    new = (bom + emit_frontmatter(meta) + body).encode("utf-8")
    if new == raw:
        return "unchanged"
    _write_atomic(path, new)
    return "stamped"


# --- hashing -----------------------------------------------------------------
#
# Every provenance hash uses content_hash(). It hashes what a file says, not
# how it is stored:
# 1. text files lose a leading UTF-8 BOM and get CRLF -> LF, so an editor
#    adding a BOM, or a Windows checkout, doesn't make the file (and all
#    that derives from it) look changed.
#    A file is text when it decodes as UTF-8 and has no NUL byte; anything
#    else is hashed as raw bytes, untouched.
# 2. with strip_frontmatter, a leading BrownKit block is then removed, so
#    stamping or restamping a file (say with a newer source commit) never
#    changes its hash, and nothing downstream looks changed because of it.
#    A foreign block is content and stays in the hash. (The block detector
#    accepts LF and CRLF, so the order of 1 and 2 doesn't change the result.)
# 3. sha256. Records that cite an input use the first 12 hex characters.

SHORT_HASH = 12


def hash_bytes(data: bytes, strip_frontmatter: bool = False) -> str:
    text = None
    if b"\0" not in data:
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            text = None
    if text is not None:
        if text.startswith(_BOM):
            text = text[len(_BOM):]
        text = text.replace("\r\n", "\n")
        if strip_frontmatter:
            text = strip_brownkit_block(text)
        data = text.encode("utf-8")
    return hashlib.sha256(data).hexdigest()


def content_hash(path: str, strip_frontmatter: bool = False) -> str:
    with open(path, "rb") as fh:
        return hash_bytes(fh.read(), strip_frontmatter)


def short_hash(full: str) -> str:
    return full[:SHORT_HASH]


def strips_frontmatter(path: str, evidence_dir: str = DEFAULT_EVIDENCE_DIR) -> bool:
    """Whether `path` is hashed without its BrownKit block: stamp-eligible
    registry entries, and handoff bundle files (copies may carry their
    parent's block). Everything else, decision records included, is hashed
    whole."""
    hits = lookup(path, evidence_dir)
    if hits and hits[0].stamp:
        return True
    for norm in _candidates(path, evidence_dir):
        if norm.startswith("generate/handoff/"):
            return True
    return False


# --- clock -------------------------------------------------------------------
#
# The only wall-clock reads go through now(), so tests and reproducible runs
# can pin time: an explicit value (a script's hidden --now flag) wins, then
# the BROWNKIT_NOW environment variable, then the system clock. Always UTC,
# whole seconds, formatted as 2026-12-15T10:02:11Z.

def _format_utc(moment: _dt.datetime) -> str:
    return moment.astimezone(_dt.timezone.utc).replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_timestamp(value: str) -> str:
    """Normalize an ISO-8601 timestamp to UTC `...Z`. A value without an
    offset is taken as UTC. Raises ValueError for anything else."""
    raw = value.strip()
    if raw.endswith(("Z", "z")):
        raw = raw[:-1] + "+00:00"
    moment = _dt.datetime.fromisoformat(raw)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=_dt.timezone.utc)
    return _format_utc(moment)


def now(explicit=None, environ=None) -> str:
    if explicit:
        return parse_timestamp(explicit)
    env = os.environ if environ is None else environ
    if env.get("BROWNKIT_NOW"):
        return parse_timestamp(env["BROWNKIT_NOW"])
    return _format_utc(_dt.datetime.now(_dt.timezone.utc))
