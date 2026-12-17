"""Frontmatter, hashing, clock and the registry's `inputs` table.

The regression tests prove that a BrownKit block on the stamped markdown
leaves the gate verdict and the acceptance check exactly as they were.
"""
import json
import os
import re
import shutil
import stat
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "python"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import evidence_lib as el  # noqa: E402
import gate_verdict as gv  # noqa: E402
import validate_evidence as ve  # noqa: E402
import test_gate_verdict as tgv  # noqa: E402

COMMIT_A, COMMIT_B = "3f9a2c1e9b7d", "0123456789ab"

# Inputs whose file name the producing prompt doesn't spell out, but whose
# dependency it states in words. Each phrase must appear verbatim in
# commands/<phase>.md of the artifact.
_FIVE = "All five reports generated"
DOCUMENTED_IN_PROSE = {
    ("acceptance-check.md", "reports/stakeholder-report.md"): _FIVE,
    ("acceptance-check.md", "reports/architect-report.md"): _FIVE,
    ("acceptance-check.md", "reports/dev-report.md"): _FIVE,
    ("acceptance-check.md", "reports/sdet-report.md"): _FIVE,
    ("security/vulnerabilities/catalog.json", "security/signals/ss1-static.json"):
        "Combine evidence from SS1 (static patterns), SS2 (dependency CVEs)",
    ("security/vulnerabilities/catalog.json", "security/security-dependencies.json"):
        "Combine evidence from SS1 (static patterns), SS2 (dependency CVEs)",
    ("reports/architect-report.md", "discovery/coverage.md"): "Code Coverage & Orphan Zones",
    ("reports/threat-catalog.json", "security/threats/BC-*.json"):
        "of all threats with their linked vulnerabilities and controls",
    ("reports/threat-catalog.json", "security/controls/control-map.json"):
        "of all threats with their linked vulnerabilities and controls",
    ("generate/handoff/{team}/README.md", "reports/dev-report.md"): "dev + SDET sprint backlogs",
    ("generate/handoff/{team}/README.md", "reports/sdet-report.md"): "dev + SDET sprint backlogs",
    ("generate/handoff/{team}/capabilities/BC-*/security-brief.md",
     "generate/capability-contexts/BC-*/security-brief.md"): "from /generate",
    ("generate/handoff/{team}/reports/dev-slice.md", "reports/dev-report.md"):
        "dev report sections filtered to owned capabilities",
    ("generate/handoff/{team}/reports/sdet-slice.md", "reports/sdet-report.md"): "SDET report sections filtered",
    ("generate/handoff/{team}/reports/security-slice.md", "reports/security-report.md"):
        "sliced by ownership boundaries",
    ("generate/handoff/{team}/open-questions.md", "security/gaps.json"): "compliance gaps touching this team",
    ("generate/handoff/shared/compliance-gaps.md", "security/gaps.json"): "Compliance gaps touching multiple teams",
    ("generate/handoff/shared/infrastructure.md", "security/signals/ss3-config.json"):
        "Infrastructure items (logging, config, middleware)",
}


def concrete(pattern):
    return (pattern.replace("{team}", "team-a").replace("BC-*", "BC-001")
            .replace("*", "x").replace("**/", ""))


def meta_for(a, commit=COMMIT_A, **extra):
    """Realistic metadata for a stamp-eligible registry entry."""
    path = concrete(a.pattern)
    meta = {
        "id": path.rsplit(".", 1)[0],
        "phase": a.phase,
        "produced_by": f"speckit.brownkit.{a.phase}",
        "brownkit_version": "1.3.0",
        "created": "2026-12-15T10:02:11Z",
        "source_commit": commit,
        "source_dirty": False,
        "inputs": [f"{concrete(i)}@sha256:1a2b3c4d5e6f" for i in a.inputs if i not in el.EXTERNAL_INPUTS],
        "status": "collected",
        "links": [os.path.relpath(concrete(i), os.path.dirname(path) or ".").replace(os.sep, "/")
                  for i in a.inputs if i not in el.EXTERNAL_INPUTS],
    }
    if a.title:
        meta["title"] = a.title
    meta.update(extra)
    return meta


def stamp_eligible():
    return [a for a in el.ARTIFACTS if a.stamp]


class Tmp(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="brownkit-fm-"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def write(self, rel, data):
        path = self.tmp / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(data, bytes):
            path.write_bytes(data)
        else:
            path.write_text(data, encoding="utf-8", newline="")
        return path


class Parser(unittest.TestCase):
    def test_round_trip_is_byte_identical(self):
        for a in stamp_eligible():
            meta = meta_for(a, capabilities=["BC-001", "BC-002"])
            block = el.emit_frontmatter(meta)
            parsed, body, err = el.parse_frontmatter(block + "# body\n")
            self.assertIsNone(err, a.pattern)
            self.assertEqual(parsed, meta, a.pattern)
            self.assertEqual(body, "# body\n")
            self.assertEqual(el.emit_frontmatter(parsed), block, a.pattern)

    def test_key_order_is_fixed(self):
        block = el.emit_frontmatter({"links": [], "zeta": "z", "id": "x", "alpha": 1, "phase": "scan"})
        self.assertEqual([l.split(":")[0] for l in block.splitlines()[1:-1]],
                         ["id", "phase", "links", "alpha", "zeta"])

    def test_scalars_that_would_change_type_are_quoted(self):
        meta = {"a": "true", "b": "123456789012", "c": "x: y", "d": "", "e": "#tag",
                "f": "a, b", "g": "null", "h": True, "i": 7, "j": "Платежи"}
        parsed, _, err = el.parse_frontmatter(el.emit_frontmatter(meta))
        self.assertIsNone(err)
        self.assertEqual(parsed, meta)

    def test_flow_and_block_lists(self):
        text = "---\nx: [a, \"b, c\", 3]\ny:\n  - one\n  - two\nz: []\nw:\n---\n"
        meta, _, err = el.parse_frontmatter(text)
        self.assertIsNone(err)
        self.assertEqual(meta, {"x": ["a", "b, c", 3], "y": ["one", "two"], "z": [], "w": []})

    def test_rejects_what_is_outside_the_subset(self):
        bad = {
            "map": "a:\n  b: c\n",
            "multi-line literal": "a: |\n  text\n",
            "folded": "a: >\n  text\n",
            "continuation": "a: one\n  two\n",
            "anchor": "a: &x one\n",
            "alias": "a: *x\n",
            "tag": "a: !str one\n",
            "comment": "# note\na: b\n",
            "inline comment": "a: b # note\n",
            "nested flow": "a: [b, [c]]\n",
            "flow map": "a: {b: c}\n",
            "single quotes": "a: 'b'\n",
            "duplicate key": "a: b\na: c\n",
            "null": "a: null\n",
            "item after scalar": "a: b\n  - c\n",
            "item after flow list": "a: [b]\n  - c\n",
        }
        for name, block in bad.items():
            meta, _, err = el.parse_frontmatter(f"---\n{block}---\nbody\n")
            self.assertIsNone(meta, name)
            self.assertTrue(err, name)

    def test_flow_keys_are_emitted_inline_and_read_back(self):
        block = el.emit_frontmatter({"id": "x", "capabilities": ["BC-001", "BC-002"], "findings": ["V-1, odd"],
                                     "inputs": ["a@sha256:0123456789ab"]})
        self.assertIn("\ncapabilities: [BC-001, BC-002]\n", block)
        self.assertIn('\nfindings: ["V-1, odd"]\n', block)
        self.assertIn("\ninputs:\n  - a@sha256:0123456789ab\n", block)
        meta, _, err = el.parse_frontmatter(block + "body\n")
        self.assertIsNone(err)
        self.assertEqual(meta["capabilities"], ["BC-001", "BC-002"])
        self.assertEqual(meta["findings"], ["V-1, odd"])

    def test_emitter_refuses_unsupported_values(self):
        for meta in ({"a": {"b": 1}}, {"a": "x\ny"}, {"a": None}, {"a": [["b"]]}, {"a": 1.5}):
            with self.assertRaises(el.FrontmatterError, msg=meta):
                el.emit_frontmatter(meta)

    def test_no_block(self):
        self.assertEqual(el.parse_frontmatter("# Title\n"), (None, "# Title\n", None))
        # an opening line with no closing one is not a block
        self.assertEqual(el.parse_frontmatter("---\na: b\n")[0], None)
        self.assertIsNone(el.parse_frontmatter("---\na: b\n")[2])

    def test_crlf_and_bom(self):
        meta, body, err = el.parse_frontmatter("\ufeff---\r\nid: x\r\n---\r\nbody\r\n")
        self.assertIsNone(err)
        self.assertEqual(meta, {"id": "x"})
        self.assertEqual(body, "body\r\n")


class GateAndValidatorUnchanged(unittest.TestCase):
    """A BrownKit block must never look like an L1 header (`BC-NNN:` at the
    start of a line, optionally as a `#` heading: the rule gate_verdict and
    evidence_lib share) or add Security/QA Context or BC references."""

    def test_gate_and_index_share_the_l1_header_rule(self):
        self.assertIs(gv._L1_HEADER, el.BC_L1)

    def test_frontmatter_never_has_bc_key_lines(self):
        for a in stamp_eligible():
            block = el.emit_frontmatter(meta_for(a, capabilities=["BC-001", "BC-007"]))
            self.assertIsNone(el.BC_L1.search(block), a.pattern)
            self.assertFalse([l for l in block.splitlines() if l.lstrip().startswith("#")], a.pattern)
            self.assertNotIn("Security Context", block)
            self.assertNotIn("QA Context", block)

    def test_gate_criticality_survives_frontmatter(self):
        try:
            for criticality in ("low", "medium", "high"):
                evidence = tgv.build(criticality=criticality)
                before = (gv.criticality_of(evidence, "BC-007"), gv.evaluate(evidence, "BC-007", None))
                dm = el.lookup("discovery/domain-model.md")[0]
                self.assertEqual(el.stamp(str(evidence / "discovery/domain-model.md"), meta_for(dm)), "stamped")
                after = (gv.criticality_of(evidence, "BC-007"), gv.evaluate(evidence, "BC-007", None))
                self.assertEqual(before, after, criticality)
                self.assertEqual(after[0], criticality)
        finally:
            shutil.rmtree(tgv.TMP, ignore_errors=True)

    def test_validator_unchanged_by_frontmatter(self):
        tmp = Path(tempfile.mkdtemp(prefix="brownkit-fm-"))
        try:
            ev = tmp / "evidence"
            files = {
                "discovery/domain-model.md": "# Domain model\n\nBC-001: Payments\nSecurity Context:\n"
                                             "  Criticality: high\nQA Context:\n  posture: ok\n",
                "discovery/l1-capabilities.md": "# L1\n\nBC-001: Payments\nBC-002: Refunds\n",
                "discovery/l2-capabilities.md": "# L2\n\n  BC-001-01: Card\n",
                "discovery/candidates.md": "# Candidates\n",
                "discovery/analysis.md": "# Analysis\n",
                "discovery/coverage.md": "# Coverage\n\nFile-to-capability coverage: 93%\n",
                "discovery/blueprint-comparison.md": "# Blueprint\n",
                "reports/stakeholder-report.md": "# S\n\nSee [model](../discovery/domain-model.md).\n",
                "reports/architect-report.md": "# A\n\n[gone](../discovery/missing.md)\n",
                "reports/dev-report.md": "# D\n",
                "reports/sdet-report.md": "# T\n\n## Not-Collected Summary\n",
                "reports/security-report.md": "# Sec\n",
                "reports/domain-model-secured.md": "# DMS\n\nBC-001: Payments\n",
                "acceptance-check.md": "# Acceptance\n",
                "qa/qa-context.json": "{}",
                "security/risk-scores.json": json.dumps({"capabilities": [{"id": "BC-001"}]}),
                "security/threats/BC-001.json": "{}",
            }
            for rel, text in files.items():
                (ev / rel).parent.mkdir(parents=True, exist_ok=True)
                (ev / rel).write_text(text, encoding="utf-8")
            before = ve.check(ev)
            stamped = 0
            for rel in files:
                a = el.lookup(rel)[0]
                if a.stamp:
                    self.assertEqual(el.stamp(str(ev / rel), meta_for(a)), "stamped", rel)
                    stamped += 1
            self.assertEqual(stamped, len([r for r in files if r.endswith(".md")]))
            after = ve.check(ev)
            self.assertEqual(len(after), 14)
            self.assertEqual(after, before)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class Stamping(Tmp):
    def test_stamp_replaces_only_its_own_block(self):
        a = el.lookup("reports/dev-report.md")[0]
        path = self.write("reports/dev-report.md", "# Dev\n\nbody\n")
        self.assertEqual(el.stamp(str(path), meta_for(a)), "stamped")
        self.assertTrue(path.read_text().endswith("---\n# Dev\n\nbody\n"))
        self.assertEqual(el.stamp(str(path), meta_for(a)), "unchanged")
        self.assertEqual(el.stamp(str(path), meta_for(a, commit=COMMIT_B)), "stamped")
        text = path.read_text()
        self.assertEqual(text.count("---\n"), 2)
        self.assertIn(f"source_commit: {COMMIT_B}", text)
        self.assertTrue(text.endswith("---\n# Dev\n\nbody\n"))

    def test_unchanged_stamp_does_not_rewrite(self):
        a = el.lookup("reports/dev-report.md")[0]
        path = self.write("reports/dev-report.md", "# Dev\n")
        el.stamp(str(path), meta_for(a))
        os.utime(path, (1, 1))
        self.assertEqual(el.stamp(str(path), meta_for(a)), "unchanged")
        self.assertEqual(path.stat().st_mtime, 1)

    def test_foreign_block_is_left_alone(self):
        a = el.lookup("reports/dev-report.md")[0]
        original = "---\ntitle: Mine\nlayout: page\n---\n# Dev\n"
        path = self.write("reports/dev-report.md", original)
        self.assertEqual(el.stamp(str(path), meta_for(a)), "foreign-frontmatter")
        self.assertEqual(path.read_text(), original)

    def test_bom_and_crlf_body_are_kept(self):
        a = el.lookup("reports/dev-report.md")[0]
        path = self.write("reports/dev-report.md", b"\xef\xbb\xbf# Dev\r\nline\r\n")
        el.stamp(str(path), meta_for(a))
        raw = path.read_bytes()
        self.assertTrue(raw.startswith(b"\xef\xbb\xbf---\n"))
        self.assertTrue(raw.endswith(b"---\n# Dev\r\nline\r\n"))

    @unittest.skipIf(os.name == "nt", "POSIX permission bits")
    def test_mode_survives_stamping(self):
        a = el.lookup("reports/dev-report.md")[0]
        for mode in (0o644, 0o664, 0o755):
            path = self.write("reports/dev-report.md", "# Dev\n")
            os.chmod(path, mode)
            self.assertEqual(el.stamp(str(path), meta_for(a, commit=f"{mode:012x}")), "stamped")
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), mode, oct(mode))
            self.assertFalse(list(path.parent.glob(".brownkit-*")), "temp file left behind")

    def test_non_utf8_file_is_left_alone(self):
        a = el.lookup("reports/dev-report.md")[0]
        original = b"# Caf\xe9\n"
        path = self.write("reports/dev-report.md", original)
        self.assertEqual(el.stamp(str(path), meta_for(a)), "not-utf8")
        self.assertEqual(path.read_bytes(), original)

    def test_strip_brownkit_block_leaves_foreign_frontmatter(self):
        foreign = "---\ntitle: Mine\n---\nbody\n"
        self.assertEqual(el.strip_brownkit_block(foreign), foreign)
        ours = el.emit_frontmatter(meta_for(el.lookup("reports/dev-report.md")[0]))
        self.assertEqual(el.strip_brownkit_block(ours + "body\n"), "body\n")
        # only a leading block counts; one further down is body
        self.assertEqual(el.strip_brownkit_block("intro\n" + ours), "intro\n" + ours)
        # produced_by alone, or brownkit_version alone, is not enough
        self.assertEqual(el.strip_brownkit_block("---\nproduced_by: evidence-index\n---\nb\n"),
                         "---\nproduced_by: evidence-index\n---\nb\n")
        self.assertEqual(el.strip_brownkit_block("---\nbrownkit_version: 1.3.0\nproduced_by: jekyll\n---\nb\n"),
                         "---\nbrownkit_version: 1.3.0\nproduced_by: jekyll\n---\nb\n")


class Hashing(Tmp):
    def test_hash_crlf_equals_lf(self):
        lf = self.write("a.md", "# A\nline\n")
        crlf = self.write("b.md", "# A\r\nline\r\n")
        self.assertEqual(el.content_hash(str(lf)), el.content_hash(str(crlf)))

    def test_binary_is_not_normalized(self):
        a = self.write("a.bin", b"\x00\r\n\x01")
        b = self.write("b.bin", b"\x00\n\x01")
        self.assertNotEqual(el.content_hash(str(a)), el.content_hash(str(b)))
        latin1 = self.write("c.txt", b"caf\xe9\r\n")  # not UTF-8: raw bytes
        self.assertEqual(el.content_hash(str(latin1)), __import__("hashlib").sha256(b"caf\xe9\r\n").hexdigest())

    def test_hash_stable_across_stamping(self):
        a = el.lookup("reports/dev-report.md")[0]
        path = self.write("reports/dev-report.md", "# Dev\n\nbody\n")
        h0 = el.content_hash(str(path), strip_frontmatter=True)
        el.stamp(str(path), meta_for(a))
        h1 = el.content_hash(str(path), strip_frontmatter=True)
        el.stamp(str(path), meta_for(a, commit=COMMIT_B))
        h2 = el.content_hash(str(path), strip_frontmatter=True)
        self.assertEqual(h0, h1)
        self.assertEqual(h0, h2)
        self.assertNotEqual(el.content_hash(str(path)), h0)  # without the flag the block counts

    def test_crlf_stamped_hash_equals_lf_unstamped(self):
        a = el.lookup("reports/dev-report.md")[0]
        lf = self.write("lf.md", "# Dev\nbody\n")
        crlf = self.write("crlf.md", "# Dev\r\nbody\r\n")
        el.stamp(str(crlf), meta_for(a))
        self.assertEqual(el.content_hash(str(lf), True), el.content_hash(str(crlf), True))

    def test_bom_is_ignored(self):
        a = el.lookup("reports/dev-report.md")[0]
        plain = self.write("plain.md", "# Dev\nbody\n")
        bom = self.write("bom.md", b"\xef\xbb\xbf# Dev\r\nbody\r\n")
        for strip in (False, True):
            self.assertEqual(el.content_hash(str(plain), strip), el.content_hash(str(bom), strip), strip)
        el.stamp(str(bom), meta_for(a))  # BOM, then our block, then the body
        self.assertEqual(el.content_hash(str(plain), True), el.content_hash(str(bom), True))

    def test_foreign_block_changes_the_hash(self):
        plain = self.write("a.md", "body\n")
        foreign = self.write("b.md", "---\ntitle: Mine\n---\nbody\n")
        self.assertNotEqual(el.content_hash(str(plain), True), el.content_hash(str(foreign), True))

    def test_short_hash(self):
        full = el.content_hash(str(self.write("a.md", "x")))
        self.assertEqual(len(full), 64)
        self.assertEqual(el.short_hash(full), full[:12])

    def test_which_paths_strip_frontmatter(self):
        for a in el.ARTIFACTS:
            path = concrete(a.pattern)
            expected = a.stamp or path.startswith("generate/handoff/")
            self.assertEqual(el.strips_frontmatter(path), expected, path)
        self.assertTrue(el.strips_frontmatter("evidence/reports/dev-report.md"))
        self.assertFalse(el.strips_frontmatter("decisions/2026-12-15-x.md"))
        self.assertFalse(el.strips_frontmatter("generate/spec-seeds/BC-001-spec-seed.md"))


class Clock(unittest.TestCase):
    def test_precedence(self):
        env = {"BROWNKIT_NOW": "2026-01-02T03:04:05Z"}
        self.assertEqual(el.now("2026-12-15T10:02:11Z", env), "2026-12-15T10:02:11Z")
        self.assertEqual(el.now(None, env), "2026-01-02T03:04:05Z")
        self.assertRegex(el.now(None, {}), r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")

    def test_normalized_to_utc_seconds(self):
        self.assertEqual(el.parse_timestamp("2026-12-15T12:02:11.987+02:00"), "2026-12-15T10:02:11Z")
        self.assertEqual(el.parse_timestamp("2026-12-15T10:02:11"), "2026-12-15T10:02:11Z")
        with self.assertRaises(ValueError):
            el.now("yesterday", {})


class InputsTable(unittest.TestCase):
    PATTERNS = {a.pattern for a in el.ARTIFACTS}

    def test_every_input_resolves(self):
        for key, inputs in el.INPUTS.items():
            self.assertIn(key, self.PATTERNS, f"INPUTS key is not a registry pattern: {key}")
            for i in inputs:
                self.assertTrue(i in self.PATTERNS or i in el.EXTERNAL_INPUTS, f"{key}: unknown input {i}")
                self.assertNotEqual(i, key, f"{key} depends on itself")
            self.assertEqual(len(set(inputs)), len(inputs), f"{key}: duplicate input")

    def test_entries_carry_their_inputs(self):
        for a in el.ARTIFACTS:
            self.assertEqual(a.inputs, el.INPUTS.get(a.pattern, ()), a.pattern)

    def test_no_cycles(self):
        graph = {a.pattern: [i for i in a.inputs if i in self.PATTERNS] for a in el.ARTIFACTS}
        state = {}

        def visit(node, trail):
            if state.get(node) == "done":
                return
            self.assertNotEqual(state.get(node), "open", " -> ".join(trail + [node]))
            state[node] = "open"
            for nxt in graph[node]:
                visit(nxt, trail + [node])
            state[node] = "done"

        for node in graph:
            visit(node, [])

    def test_everything_after_init_has_inputs(self):
        # Navigation files are views of the whole index, not derived from
        # a fixed set of inputs; decision records are a person's judgement.
        for a in el.ARTIFACTS:
            if a.phase in ("init", el.NAV_PHASE, el.DECISION_PHASE):
                self.assertEqual(a.inputs, (), a.pattern)
            else:
                self.assertTrue(a.inputs, f"{a.pattern} ({a.phase}) has no inputs")

    def test_every_input_is_documented_by_the_producing_command(self):
        """Each registry input is named in the prompt of the command that
        writes the artifact (by file name, or by folder for per-capability
        files), or the prompt states the dependency in the quoted words."""
        for a in el.ARTIFACTS:
            if a.phase in ("init", el.NAV_PHASE, el.DECISION_PHASE):
                continue
            prompt = (ROOT / "commands" / f"{a.phase}.md").read_text(encoding="utf-8")
            for i in a.inputs:
                if i in el.EXTERNAL_INPUTS:
                    continue
                phrase = DOCUMENTED_IN_PROSE.get((a.pattern, i))
                if phrase is not None:
                    self.assertIn(phrase, prompt, f"{a.pattern} <- {i}: phrase gone from {a.phase}.md")
                    continue
                segs = i.split("/")
                name = segs[-2] + "/" if "*" in segs[-1] else segs[-1]
                self.assertIn(name, prompt, f"{a.pattern} <- {i}: {name} not mentioned in {a.phase}.md")

    def test_prose_exceptions_are_live(self):
        for (pattern, i) in DOCUMENTED_IN_PROSE:
            self.assertIn(i, el.INPUTS.get(pattern, ()), f"stale exception {pattern} <- {i}")

    def test_workflow_json_is_never_an_input(self):
        self.assertFalse([k for k, v in el.INPUTS.items() if "workflow.json" in v])

    def test_external_names_match_context_schema(self):
        schema = json.loads((ROOT / "docs/schemas/context.schema.json").read_text(encoding="utf-8"))
        keys = set(schema["properties"]["inputs"]["properties"])
        self.assertEqual({k for k in el.EXTERNAL_INPUTS if k.startswith("inputs.")},
                         {f"inputs.{k}" for k in keys})


class SchemaMatchesLibrary(unittest.TestCase):
    def setUp(self):
        self.schema = json.loads((ROOT / "docs/schemas/frontmatter.schema.json").read_text(encoding="utf-8"))

    def test_keys_and_order(self):
        self.assertEqual(tuple(self.schema["properties"]), el.FRONTMATTER_KEYS)

    def test_phase_enum(self):
        self.assertEqual(self.schema["properties"]["phase"]["enum"], list(el.PHASES) + ["index", "decision"])

    def test_realistic_metadata_matches_the_patterns(self):
        props = self.schema["properties"]
        for a in stamp_eligible():
            meta = meta_for(a)
            for key in self.schema["required"]:
                self.assertIn(key, meta)
            for key, value in meta.items():
                spec = props[key]
                if "pattern" in spec:
                    self.assertRegex(value, spec["pattern"], key)
                for item in value if isinstance(value, list) else ():
                    if "pattern" in spec.get("items", {}):
                        self.assertRegex(item, spec["items"]["pattern"], key)

    def test_doc_lists_every_key(self):
        doc = (ROOT / "docs/schemas/frontmatter.md").read_text(encoding="utf-8")
        for key in el.FRONTMATTER_KEYS:
            self.assertIn(f"| `{key}` |", doc)


if __name__ == "__main__":
    unittest.main()
