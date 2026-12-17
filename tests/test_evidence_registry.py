"""The artifact registry is the documented evidence tree.

Pins the registry against every place the tree is documented: each command's
`# Outputs` section, the README "Evidence layout" block, the methodology
phase-to-artifact map, and the directory tree `/init` creates.
"""
import fnmatch
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "python"))

import evidence_lib as el  # noqa: E402

WRITING_COMMANDS = ("init", "scan", "discover", "report", "assess", "generate", "scaffold", "finish")

# Registry entries a command writes without naming them in its `# Outputs`
# section. Each one is documented elsewhere in the same command file.
NOT_IN_OUTPUTS = {
    "**/.gitkeep",                                      # init step 6: "a .gitkeep in every empty subdirectory"
    "generate/handoff/{team}/capabilities/BC-*/context.md",  # finish Part C bundle tree
    "generate/handoff/{team}/capabilities/BC-*/files.txt",
    "generate/handoff/{team}/capabilities/BC-*/qa-brief.md",
    "generate/handoff/{team}/capabilities/BC-*/security-brief.md",
    "generate/handoff/{team}/capabilities/BC-*/risks.json",
    "generate/handoff/{team}/risk-overview.json",
    "generate/handoff/{team}/spec-seeds/BC-*-spec-seed.md",
    "generate/handoff/{team}/reports/dev-slice.md",
    "generate/handoff/{team}/reports/sdet-slice.md",
    "generate/handoff/{team}/reports/security-slice.md",
    "generate/handoff/{team}/open-questions.md",
}

PLACEHOLDERS = (
    ("BC-{NNN}", "BC-001"), ("BC-NNN", "BC-001"), ("<BC-ID>", "BC-001"), ("{id}", "BC-001"),
    ("{name}", "example"), ("<team-id>", "team-a"), ("<team>", "team-a"),
)


def read(rel):
    return (ROOT / rel).read_text(encoding="utf-8")


def expand(token):
    """Expand doc placeholders and `{a,b}` alternations into concrete paths."""
    for old, new in PLACEHOLDERS:
        token = token.replace(old, new)
    m = re.search(r"\{([^{}]*,[^{}]*)\}", token)
    if not m:
        return [token]
    out = []
    for alt in m.group(1).split(","):
        out.extend(expand(token[:m.start()] + alt.strip() + token[m.end():]))
    return out


def sample(pattern):
    """A concrete path matching `pattern`."""
    def seg(s):
        if s == "**":
            return "x"
        if s == el.TEAM_TOKEN:
            return "team-a"
        return s.replace("*", "001")
    return "/".join(seg(s) for s in pattern.split("/"))


def outputs_section(command):
    text = read(f"commands/{command}.md")
    return text.split("\n# Outputs", 1)[1].split("\n# ", 1)[0]


def output_paths(command):
    paths = []
    for token in re.findall(r"`(evidence/[^`]+)`", outputs_section(command)):
        for path in expand(token):
            path = path[len("evidence/"):]
            if path and not path.endswith("/"):
                paths.append(path)
    return paths


def tail_matches(token, pattern):
    """True when the doc token (possibly just a file name or a partial path)
    matches the trailing segments of a registry pattern."""
    t = token.strip("/").split("/")
    p = pattern.split("/")
    if len(t) > len(p) or "**" in p[-len(t):]:
        return False
    return all(el.match_segment(ps, ts) for ts, ps in zip(t, p[-len(t):]))


def resolves(token):
    return any(tail_matches(path, a.pattern) for path in expand(token) for a in el.ARTIFACTS)


def file_tokens(text):
    return set(re.findall(r"[\w<>{}./-]*[\w>}-]\.(?:md|json|txt|mmd)\b", text))


class PathNormalization(unittest.TestCase):
    """`lookup()` accepts the path spellings callers actually produce."""

    THREAT = "security/threats/BC-001.json"

    def test_spellings_resolve_to_one_entry(self):
        want = [a.pattern for a in el.lookup(self.THREAT)]
        self.assertEqual(len(want), 1)
        for path in (
            "security\\threats\\BC-001.json",       # Windows separators
            "./security/threats/BC-001.json",        # leading ./
            ".\\security\\threats\\BC-001.json",
            "security//threats/./BC-001.json",       # repeated / and . segments
            "security/threats/BC-001.json/",         # trailing /
            "evidence/security/threats/BC-001.json", # default evidence dir prefix
            "./evidence\\security/threats/BC-001.json",
        ):
            self.assertEqual([a.pattern for a in el.lookup(path)], want, path)

    def test_exactly_what_is_stripped(self):
        n = el.normalize
        self.assertEqual(n("a\\b"), "a/b")
        self.assertEqual(n("./a/./b//c/"), "a/b/c")
        self.assertEqual(n("evidence/INDEX.md"), "INDEX.md")
        self.assertEqual(n("evidence/evidence/x"), "evidence/x")  # stripped once only
        self.assertEqual(n("evidence"), "evidence")               # the dir alone is kept
        self.assertEqual(n("evidencex/INDEX.md"), "evidencex/INDEX.md")  # whole segments only
        self.assertEqual(n("../evidence/INDEX.md"), "../evidence/INDEX.md")
        self.assertEqual(n("/abs/evidence/INDEX.md"), "/abs/evidence/INDEX.md")
        self.assertEqual(n("C:\\repo\\INDEX.md"), "/C:/repo/INDEX.md")

    def test_absolute_and_parent_paths_match_nothing(self):
        for path in ("/INDEX.md", "\\INDEX.md", "C:\\INDEX.md", "/x/.gitkeep",
                     "../INDEX.md", "discovery/../INDEX.md"):
            self.assertEqual(el.lookup(path), [], path)

    def test_custom_evidence_dir_prefix(self):
        path = "docs/audit/security/threats/BC-001.json"
        self.assertEqual(el.lookup(path), [])
        for d in ("docs/audit", "./docs/audit/", "docs\\audit"):
            self.assertEqual(el.normalize(path, d), self.THREAT, d)
            self.assertEqual(len(el.lookup(path, evidence_dir=d)), 1, d)
        # with a custom dir, a leading `evidence/` is not special
        self.assertEqual(el.lookup("evidence/" + self.THREAT, evidence_dir="docs/audit"), [])

    def test_evidence_dir_named_like_a_registry_segment(self):
        # The as-given path wins; the prefix is stripped only when that misses.
        want = ["reports/stakeholder-report.md"]
        for path in ("reports/stakeholder-report.md", "reports/reports/stakeholder-report.md",
                     "reports\\reports\\stakeholder-report.md"):
            self.assertEqual([a.pattern for a in el.lookup(path, evidence_dir="reports")], want, path)
            self.assertTrue(el.match(want[0], path, evidence_dir="reports"), path)
        cases = {"qa": "qa/test-inventory.json", "risk": "risk/unified-risk-map.json",
                 "generate": "generate/security-prompts.md"}
        for d, rel in cases.items():
            for path in (rel, f"{d}/{rel}"):
                self.assertEqual([a.pattern for a in el.lookup(path, evidence_dir=d)], [rel], (d, path))

    def test_no_pattern_starts_with_the_default_dir(self):
        for a in el.ARTIFACTS:
            self.assertNotEqual(a.pattern.split("/")[0], el.DEFAULT_EVIDENCE_DIR, a.pattern)


class TeamToken(unittest.TestCase):
    """`{team}` matches one handoff team id; `shared` is reserved."""

    def test_token_matches_one_whole_segment(self):
        p = "generate/handoff/{team}/README.md"
        self.assertTrue(el.match(p, "generate/handoff/team-a/README.md"))
        self.assertTrue(el.match(p, "generate/handoff/unassigned/README.md"))
        self.assertFalse(el.match(p, "generate/handoff/README.md"))
        self.assertFalse(el.match(p, "generate/handoff/a/b/README.md"))

    def test_shared_is_reserved(self):
        self.assertIn("shared", el.RESERVED_TEAM_IDS)
        self.assertFalse(el.match_segment(el.TEAM_TOKEN, "shared"))
        self.assertFalse(el.match_segment(el.TEAM_TOKEN, ""))
        self.assertEqual(el.lookup("generate/handoff/shared/README.md"), [])
        self.assertEqual(el.lookup("generate/handoff/shared/open-questions.md"), [])

    def test_shared_files_resolve_to_their_own_entries(self):
        for name in ("compliance-gaps.md", "infrastructure.md"):
            path = f"generate/handoff/shared/{name}"
            self.assertEqual([a.pattern for a in el.lookup(path)], [path])

    def test_team_bundle_files_resolve(self):
        for rel in ("README.md", "open-questions.md", "capabilities/BC-001/security-brief.md",
                    "capabilities/BC-001/risks.json"):
            hits = el.lookup(f"generate/handoff/team-a/{rel}")
            self.assertEqual(len(hits), 1, rel)
            self.assertEqual(hits[0].phase, "finish")

    def test_capability_copies_are_optional_and_mirror_their_source(self):
        for name in ("security-brief.md", "risks.json"):
            copy = el.lookup(f"generate/handoff/team-a/capabilities/BC-001/{name}")[0]
            src = el.lookup(f"generate/capability-contexts/BC-001/{name}")[0]
            self.assertTrue(copy.optional, name)
            self.assertEqual(copy.when, src.when, name)

    def test_token_only_in_handoff_team_position(self):
        for a in el.ARTIFACTS:
            segs = a.pattern.split("/")
            for i, s in enumerate(segs):
                if "{" in s:
                    self.assertEqual(s, el.TEAM_TOKEN, a.pattern)
                    self.assertEqual(segs[:i], ["generate", "handoff"], a.pattern)


class RegistryIsWellFormed(unittest.TestCase):
    def test_every_sample_path_matches_exactly_one_entry(self):
        for a in el.ARTIFACTS:
            hits = [b.pattern for b in el.lookup(sample(a.pattern))]
            self.assertEqual(hits, [a.pattern], f"{a.pattern}: ambiguous or unmatched ({hits})")

    def test_areas_and_phases_are_known(self):
        for a in el.ARTIFACTS:
            self.assertIn(a.area, set(el.AREAS) | {"root"}, a.pattern)
            self.assertIn(a.phase, el.PHASES + (el.NAV_PHASE, el.DECISION_PHASE), a.pattern)
            if a.area != "root":
                self.assertTrue(a.pattern.startswith(a.area + "/"), a.pattern)

    def test_seven_areas(self):
        self.assertEqual(list(el.AREAS),
                         ["discovery", "security", "qa", "risk", "reports", "generate", "scaffold"])

    def test_read_first_ranks_unique_per_area(self):
        for area in el.AREAS:
            ranks = [a.read_first for a in el.by_area(area) if a.read_first is not None]
            self.assertEqual(len(ranks), len(set(ranks)), area)
            self.assertIn(1, ranks, f"{area} has no read-first entry")

    def test_only_markdown_is_stamp_eligible(self):
        for a in el.ARTIFACTS:
            if a.stamp:
                self.assertTrue(a.pattern.endswith(".md"), a.pattern)

    def test_downstream_markdown_is_never_stamped(self):
        # Area indexes (generate/README.md, scaffold/README.md) are BrownKit's
        # own navigation files, not downstream content.
        for a in el.ARTIFACTS:
            if a.phase == el.NAV_PHASE:
                continue
            if a.pattern.startswith(("generate/", "scaffold/")) or a.pattern == "README.md":
                self.assertFalse(a.stamp, a.pattern)

    def test_navigation_files(self):
        nav = {a.pattern: a for a in el.ARTIFACTS if a.phase == el.NAV_PHASE}
        self.assertEqual(set(nav), {"INDEX.md", "capabilities.md", "index.json", ".gitattributes",
                                    "log.jsonl", "log.md",
                                    *(f"{area}/README.md" for area in el.AREAS)})
        self.assertEqual(el.NAV_PATTERNS, frozenset(nav))
        for a in nav.values():
            self.assertTrue(a.optional, a.pattern)  # an unindexed folder is still complete
            self.assertEqual(a.stamp, a.pattern.endswith(".md"), a.pattern)
        # no README below an area root, and never at the evidence root
        self.assertFalse([p for p in nav if p.count("/") > 1])

    def test_titles_are_safe(self):
        for a in el.ARTIFACTS:
            if a.title is None:
                continue
            for banned in ("BC-", "Security Context", "QA Context"):
                self.assertNotIn(banned, a.title, a.pattern)
        domain = [a for a in el.ARTIFACTS if a.pattern == "discovery/domain-model.md"]
        self.assertEqual(len(domain), 1)
        self.assertIsNone(domain[0].title)


class CommandOutputsMatchRegistry(unittest.TestCase):
    def test_every_output_matches_one_entry_of_that_phase(self):
        for cmd in WRITING_COMMANDS:
            paths = output_paths(cmd)
            self.assertTrue(paths, f"{cmd}: no evidence/ paths in # Outputs")
            for path in paths:
                hits = el.lookup(path)
                self.assertEqual(len(hits), 1, f"{cmd}: {path} -> {[h.pattern for h in hits]}")
                self.assertEqual(hits[0].phase, cmd, f"{cmd}: {path} registered to {hits[0].phase}")

    def test_every_entry_appears_in_its_command_outputs(self):
        for cmd in WRITING_COMMANDS:
            paths = output_paths(cmd)
            for a in el.ARTIFACTS:
                if a.phase != cmd or a.pattern in NOT_IN_OUTPUTS:
                    continue
                self.assertTrue(any(el.match(a.pattern, p) for p in paths),
                                f"{a.pattern} not in commands/{cmd}.md # Outputs")

    def test_exceptions_are_real_entries(self):
        patterns = {a.pattern for a in el.ARTIFACTS}
        self.assertLessEqual(NOT_IN_OUTPUTS, patterns)


class ReadmeLayoutMatchesRegistry(unittest.TestCase):
    def setUp(self):
        self.block = read("README.md").split("## Evidence layout", 1)[1].split("```")[1]

    def test_every_named_file_resolves(self):
        for token in file_tokens(self.block):
            self.assertTrue(resolves(token), f"README layout names unregistered file {token}")

    def test_every_top_level_artifact_is_listed(self):
        names = {Path(t).name for t in file_tokens(self.block)}
        names = {n for t in names for n in expand(t)}
        for a in el.ARTIFACTS:
            if a.optional or "/handoff/" in a.pattern or a.pattern == "**/.gitkeep":
                continue
            base = a.pattern.split("/")[-1]
            listed = (base in self.block if base.startswith(".")
                      else any(fnmatch.fnmatchcase(n, base) for n in names))
            self.assertTrue(listed, f"README layout misses {a.pattern}")

    def test_navigation_files_are_listed(self):
        # Optional (an unindexed folder is complete), but a full run always
        # makes them, so the layout of a full run shows them.
        for a in el.ARTIFACTS:
            if a.phase == el.NAV_PHASE and "/" not in a.pattern:
                self.assertIn(a.pattern, self.block)
        self.assertIn("a README.md in every area", self.block)
        self.assertIn("decisions/", self.block)


class MethodologyMapMatchesRegistry(unittest.TestCase):
    def setUp(self):
        text = read("docs/methodology.md")
        self.table = text.split("## Phase-to-artifact map", 1)[1].split("\n## ", 1)[0]

    def test_every_evidence_token_resolves(self):
        for row in self.table.splitlines():
            if not row.startswith("| `/"):
                continue
            for token in re.findall(r"`([^`]+)`", row.split("|")[2]):
                if token.startswith((".agents", "/")) or token.endswith("/"):
                    continue  # paths outside evidence/, command names, directories
                self.assertTrue(resolves(token), f"methodology map: unregistered {token}")

    def test_directory_tokens_are_registry_prefixes(self):
        for token in re.findall(r"`([^`]+/)`", self.table):
            if token.startswith((".agents", "evidence/")):
                continue
            prefix = expand(token)[0]
            self.assertTrue(any(sample(a.pattern).startswith(prefix) or
                                re.search(r"(^|/)" + re.escape(prefix), sample(a.pattern))
                                for a in el.ARTIFACTS), token)


class SpecSeedName(unittest.TestCase):
    def test_one_name_everywhere(self):
        for rel in ("README.md", "docs/methodology.md", "docs/phases/generate.md",
                    "commands/generate.md", "commands/enrich.md", "commands/validate.md"):
            text = read(rel)
            self.assertNotRegex(text, r"spec-seeds/BC-\*\.md", rel)
            self.assertNotRegex(text, r"spec-seeds/BC-\{?NNN\}?\.md", rel)
        self.assertIn("BC-NNN-spec-seed.md", read("docs/methodology.md"))
        self.assertIn("BC-NNN-spec-seed.md", read("README.md"))


class InitCreatesTheTree(unittest.TestCase):
    def init_tree(self):
        block = read("commands/init.md").split("## 6. Create the evidence tree", 1)[1].split("```")[1]
        dirs, stack = set(), []
        for line in block.splitlines():
            m = re.search(r"(├── |└── )(\S+)/$", line)
            if not m:
                continue
            depth = m.start() // 4
            stack[depth:] = [m.group(2)]
            dirs.add("/".join(stack))
        return dirs

    def test_tree_equals_registry_init_dirs(self):
        self.assertEqual(self.init_tree(), set(el.INIT_DIRS))

    def test_early_phases_never_need_a_missing_directory(self):
        """scan/discover/assess/report rely on /init's tree; later phases
        create their own sub-directories."""
        for a in el.ARTIFACTS:
            if a.phase not in ("scan", "discover", "assess", "report") or a.area == "root":
                continue
            literal = []
            for seg in a.pattern.split("/")[:-1]:
                if "*" in seg:
                    break
                literal.append(seg)
            self.assertIn("/".join(literal), el.INIT_DIRS, a.pattern)


if __name__ == "__main__":
    unittest.main()
