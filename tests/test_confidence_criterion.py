"""Acceptance criterion 8: every threat and testability finding carries a
confidence, and the prompts and schemas say what each level means.
"""
import json
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "python"))

import gate_verdict as gv  # noqa: E402
import validate_evidence as ve  # noqa: E402

HIGH_RULE = ("Never for an import, a comment, a docstring, or a string in a test fixture or an example")
LOW_RULE = "A finding based on a comment, a docstring, a name or an example value is `LOW` at most"


def threat(n, confidence="HIGH", cap="BC-001", **extra):
    t = {"id": f"T-{cap}-{n:03d}", "capability": cap, "category": "Tampering",
         "description": "d", "evidence": [{"file": "app/x.py", "lines": "3"}],
         "likelihood_hint": "high", "impact_hint": "high"}
    if confidence is not None:
        t["confidence"] = confidence
    t.update(extra)
    return t


def canonical(*findings, cap="BC-001"):
    return {"capability": cap, "categories": [
        {"category": "Tampering", "findings": list(findings)},
        {"category": "Spoofing", "findings": [], "rationale": "internal only"}]}


def tb(n, confidence="MEDIUM"):
    f = {"id": f"TB-{n:03d}", "severity": "impedes", "pattern": "static-clock-access",
         "file": "app/x.py", "line": 4}
    if confidence is not None:
        f["confidence"] = confidence
    return f


class EvidenceDir(unittest.TestCase):
    def setUp(self):
        self.ev = Path(tempfile.mkdtemp(prefix="brownkit-c8-"))

    def tearDown(self):
        shutil.rmtree(self.ev, ignore_errors=True)

    def put(self, rel, data):
        path = self.ev / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")

    def c8(self):
        return next(r for r in ve.check(self.ev) if r["id"] == 8)


class Criterion8(EvidenceDir):
    def test_all_present_is_needs_review_with_count(self):
        self.put("security/threats/BC-001.json", canonical(threat(1), threat(2, "LOW")))
        self.put("qa/testability/testability-findings.json", {"source": "scan", "findings": [tb(1)]})
        result = self.c8()
        self.assertEqual(result["status"], "needs-review", result)
        self.assertIn("3 finding(s)", result["detail"])

    def test_missing_confidence_fails_and_names_each(self):
        # The 1.3.0 shape: everything but confidence.
        self.put("security/threats/BC-001.json", canonical(threat(1), threat(2, None)))
        self.put("qa/testability/testability-findings.json", {"findings": [tb(1, None), tb(2)]})
        result = self.c8()
        self.assertEqual(result["status"], "fail", result)
        self.assertIn("2 of 4", result["detail"])
        self.assertIn("T-BC-001-002", result["detail"])
        self.assertIn("TB-001", result["detail"])
        self.assertNotIn("T-BC-001-001", result["detail"])

    def test_values_must_be_exact(self):
        for bad in ("high", "High", "CRITICAL", "", 1, None):
            with self.subTest(value=bad):
                self.put("security/threats/BC-001.json", canonical(threat(1, bad)))
                self.assertEqual(self.c8()["status"], "fail")

    def test_other_layouts_are_read(self):
        self.put("security/threats/BC-001.json", [threat(1, None)])
        self.put("security/threats/BC-002.json", {"threats": [threat(1, None, cap="BC-002")]})
        self.put("qa/testability/testability-findings.json", [tb(1, None)])
        detail = self.c8()["detail"]
        for fid in ("T-BC-001-001", "T-BC-002-001", "TB-001"):
            self.assertIn(fid, detail)

    def test_threat_without_id_is_found_by_likelihood_hint(self):
        t = threat(1, None)
        del t["id"]
        self.put("security/threats/BC-001.json", canonical(t))
        result = self.c8()
        self.assertEqual(result["status"], "fail")
        self.assertIn("security/threats/BC-001.json #1", result["detail"])

    def test_nested_ids_inside_a_finding_are_not_findings(self):
        self.put("security/threats/BC-001.json",
                 canonical(threat(1, related={"id": "T-BC-009-001", "note": "see"})))
        self.assertIn("1 finding(s)", self.c8()["detail"])

    def test_empty_categories_and_files(self):
        self.put("security/threats/BC-001.json", canonical())
        result = self.c8()
        self.assertEqual(result["status"], "needs-review")
        self.assertIn("0 finding(s)", result["detail"])

    def test_no_files_is_na(self):
        self.assertEqual(self.c8()["status"], "n/a")

    def test_unreadable_file_fails(self):
        self.put("security/threats/BC-001.json", "{not json")
        result = self.c8()
        self.assertEqual(result["status"], "fail")
        self.assertIn("unreadable: security/threats/BC-001.json", result["detail"])

    def test_long_lists_are_cut(self):
        self.put("security/threats/BC-001.json", canonical(*[threat(i, None) for i in range(1, 14)]))
        detail = self.c8()["detail"]
        self.assertIn("13 of 13", detail)
        self.assertIn("T-BC-001-010", detail)
        self.assertNotIn("T-BC-001-011", detail)
        self.assertIn(" ...", detail)

    def test_every_threat_the_gate_counts_is_checked(self):
        layouts = [canonical(threat(1), threat(2)), [threat(3)], {"threats": [threat(4)]},
                   {"STRIDE": {"Tampering": [threat(5)]}}]
        for data in layouts:
            with self.subTest(layout=type(data).__name__):
                gate = {t.get("id") for t, _ in gv._iter_threats(data)}
                ours = {t.get("id") for t in ve.iter_findings(data, ve._is_threat)}
                self.assertTrue(gate)
                self.assertLessEqual(gate, ours)


SIGNALS = {"file": "evidence/security/security-signals.json", "finding_id": "SEC-SS1-002"}
SOURCE = {"file": "app/payments/service.py", "lines": "16-20"}


class HighNeedsSource(EvidenceDir):
    """A HIGH threat cites a line of the analyzed code; an advisory, never
    a criterion 8 failure, names the ones that don't."""

    def advisory(self):
        return [a for a in ve.advisories(self.ev) if a["kind"] == "high-confidence-without-source"]

    def check(self, *findings):
        self.put("security/threats/BC-001.json", canonical(*findings))
        return self.advisory(), self.c8()["status"]

    def test_high_with_only_a_finding_id_is_named(self):
        advisory, status = self.check(threat(1, evidence=[SIGNALS]))
        self.assertEqual(status, "needs-review")
        self.assertEqual(len(advisory), 1)
        self.assertEqual(advisory[0]["findings"], ["T-BC-001-001"])
        self.assertIn("T-BC-001-001", advisory[0]["message"])

    def test_high_with_a_source_line_is_fine(self):
        for source in (SOURCE, {"file": "app/x.py", "line": 7}, {"file": "app/x.py", "lines": 7}):
            with self.subTest(source=source):
                advisory, status = self.check(threat(1, evidence=[SIGNALS, source]))
                self.assertEqual((advisory, status), ([], "needs-review"))

    def test_medium_and_low_with_only_a_finding_id_are_fine(self):
        advisory, status = self.check(threat(1, "MEDIUM", evidence=[SIGNALS]),
                                      threat(2, "LOW", evidence=[SIGNALS]))
        self.assertEqual((advisory, status), ([], "needs-review"))

    def test_evidence_files_with_lines_do_not_count(self):
        for cited in ({"file": "evidence/security/signals/ss1-static.json", "lines": "3"},
                      {"file": "security/security-signals.json", "line": 3},
                      {"file": "./evidence\\qa\\testability\\testability-findings.json", "line": 2},
                      {"file": "app/x.py"},
                      {"file": "", "line": 3}):
            with self.subTest(cited=cited):
                advisory, _ = self.check(threat(1, evidence=[cited]))
                self.assertEqual(advisory[0]["findings"], ["T-BC-001-001"])

    def test_configured_evidence_dir_is_recognised(self):
        self.put("context.json", {"evidence_dir": "docs/bk"})
        advisory, _ = self.check(threat(1, evidence=[{"file": "docs/bk/security/x.json", "lines": "1"}]))
        self.assertEqual(advisory[0]["findings"], ["T-BC-001-001"])

    def test_list_is_capped_and_failure_status_is_unchanged(self):
        advisory, status = self.check(*[threat(i, evidence=[SIGNALS]) for i in range(1, 13)], threat(13, None))
        self.assertEqual(status, "fail")   # T-BC-001-013 has no confidence
        self.assertEqual(advisory[0]["count"], 12)
        self.assertEqual(len(advisory[0]["findings"]), 10)
        self.assertIn(" ...", advisory[0]["message"])


def json_blocks(text):
    out = []
    for block in re.findall(r"```json\n(.*?)```", text, re.S):
        try:
            out.append(json.loads(block))
        except ValueError:
            pass
    return out


def squash(text):
    return " ".join(text.split())


class PromptsAndSchemas(unittest.TestCase):
    def read(self, rel):
        return (ROOT / rel).read_text(encoding="utf-8")

    def test_confidence_rules_in_assess_and_scan(self):
        for rel in ("commands/assess.md", "commands/scan.md", "docs/schemas/README.md"):
            with self.subTest(file=rel):
                text = squash(self.read(rel))
                self.assertIn(HIGH_RULE, text)
                self.assertIn(LOW_RULE, text)

    def test_high_needs_a_source_line_in_assess_and_schemas_readme(self):
        rule = "HIGH requires at least one evidence entry with a source file and a line (`line` or `lines`)"
        self.assertIn(rule, squash(self.read("commands/assess.md")))
        self.assertIn("A `HIGH` threat requires at least one evidence entry with a source file and a line "
                      "(`line` or `lines`)", squash(self.read("docs/schemas/README.md")))

    def test_prompt_examples_carry_every_required_field(self):
        threats = json.loads(self.read("docs/schemas/threats.schema.json"))
        testability = json.loads(self.read("docs/schemas/testability-findings.schema.json"))
        example = next(b for b in json_blocks(self.read("commands/assess.md"))
                       if isinstance(b, dict) and str(b.get("id", "")).startswith("T-"))
        self.assertLessEqual(set(threats["$defs"]["threat"]["required"]), set(example))
        example = next(b for b in json_blocks(self.read("commands/scan.md"))
                       if isinstance(b, dict) and str(b.get("id", "")).startswith("TB-"))
        self.assertLessEqual(set(testability["$defs"]["finding"]["required"]), set(example))
        self.assertIn("confidence", threats["$defs"]["threat"]["required"])
        self.assertIn("confidence", testability["$defs"]["finding"]["required"])
        self.assertEqual(threats["$defs"]["confidence"]["enum"], list(ve.CONFIDENCE))

    def test_assess_file_example_matches_the_schema_layout(self):
        example = next(b for b in json_blocks(self.read("commands/assess.md"))
                       if isinstance(b, dict) and "categories" in b)
        schema = json.loads(self.read("docs/schemas/threats.schema.json"))
        self.assertLessEqual(set(schema["required"]), set(example))
        empty = [c for c in example["categories"] if not c["findings"]]
        self.assertTrue(empty and all("rationale" in c for c in empty))


if __name__ == "__main__":
    unittest.main()
