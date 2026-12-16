"""Decision records: written once, content-addressed, superseded never edited."""
import contextlib
import importlib.util
import io
import json
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "python"))

import evidence_decision as ed  # noqa: E402
import evidence_index as ei  # noqa: E402
import evidence_lib as el  # noqa: E402
import evidence_tree as et  # noqa: E402
import gate_verdict as gv  # noqa: E402

T1, T2, T3 = "2026-12-15T10:00:00Z", "2026-12-16T10:00:00Z", "2026-12-17T10:00:00Z"
BLOCK_LINE = ("BROWNKIT-GATE v1 BC-007 BLOCK composite=0.42 confirmed_open=1 probable_open=0 "
              "blocked_testability=0 control_gaps=0 qa_posture=adequate criticality=high")
L1 = "# L1\n\n## BC-001: Payments\n## BC-002: Refunds, partial\n"


class Project(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="brownkit-dec-"))
        self.ev = self.root / "evidence"
        self.put({"context.json": "{}", "workflow.json": "{}"})

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def put(self, files):
        for rel, text in files.items():
            path = self.ev / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")

    def decide(self, *args, now=T1, code=0):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            extra = [] if args[0] == "list" else ["--codebase", str(self.root)]
            rc = ed.main([*args, "--evidence-dir", str(self.ev), *extra, "--now", now])
        self.assertEqual(rc, code, out.getvalue())
        return json.loads(out.getvalue())

    def record(self, finding="V-014", reason="Validated upstream.", kind="false-positive", by="security lead",
               extra=(), **kw):
        return self.decide("record", "--kind", kind, "--finding", finding, "--capability", "BC-001",
                           "--decided-by", by, "--reason", reason, *extra, **kw)

    def index(self, command, now=T1):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(ei.main(["--command", command, "--evidence-dir", str(self.ev),
                                      "--codebase", str(self.root), "--now", now]), 0)
        return json.loads(out.getvalue())

    def files(self):
        folder = self.ev / "decisions"
        return sorted(p.name for p in folder.iterdir()) if folder.exists() else []

    def snapshot(self):
        return {p.relative_to(self.ev).as_posix(): p.read_bytes() for p in self.ev.rglob("*") if p.is_file()}

    def log(self):
        path = self.ev / "log.jsonl"
        return [json.loads(l) for l in path.read_text().splitlines() if l.strip()] if path.exists() else []


class Records(Project):
    def test_record_writes_one_file_with_a_parsable_block(self):
        out = self.record()
        [rec] = out["recorded"]
        self.assertRegex(rec["id"], r"^DEC-[0-9a-f]{8}$")
        self.assertEqual(rec["file"], f"decisions/2026-12-15-false-positive-v-014-{rec['id'][4:]}.md")
        text = (self.ev / rec["file"]).read_text()
        meta, body, err = el.parse_frontmatter(text)
        self.assertIsNone(err)
        self.assertEqual(meta["id"], rec["id"])
        self.assertEqual(meta["phase"], "decision")
        self.assertEqual(meta["produced_by"], "evidence-decision")
        self.assertEqual(meta["capabilities"], ["BC-001"])
        self.assertEqual(meta["findings"], ["V-014"])
        self.assertEqual(meta["decided_by"], "security lead")
        self.assertIn(f"# {rec['id']}: false-positive V-014\n\nValidated upstream.\n", body)
        self.assertTrue(el.is_brownkit_block(el.split_frontmatter(text)[1]))

    def test_block_matches_the_frontmatter_schema(self):
        schema = json.loads((ROOT / "docs/schemas/frontmatter.schema.json").read_text())
        props = schema["properties"]
        self.record(extra=("--expires", "2027-01-31"))
        self.decide("waive", "--capability", "BC-007", "--verdict-line", BLOCK_LINE,
                    "--decided-by", "security lead", "--reason", "Fix is scheduled.")
        self.put({"discovery/l1-capabilities.md": L1})
        self.index("discover")
        for name in self.files():
            meta = el.parse_frontmatter((self.ev / "decisions" / name).read_text())[0]
            self.assertLessEqual(set(schema["required"]), set(meta), name)
            self.assertLessEqual(set(meta), set(props), name)
            self.assertEqual(list(meta), [k for k in el.FRONTMATTER_KEYS if k in meta], name)
            self.assertIn(meta["phase"], props["phase"]["enum"])
            self.assertIn(meta["kind"], props["kind"]["enum"])
            self.assertRegex(meta["produced_by"], props["produced_by"]["pattern"])
            self.assertRegex(meta["id"], r"^DEC-[0-9a-f]{8}$")
            for key in ("supersedes", "expires", "verdict_line", "source_commit", "created"):
                if key in meta:
                    self.assertRegex(meta[key], props[key]["pattern"], key)
            for key, pattern in (("capabilities", props["capabilities"]["items"]["pattern"]),
                                 ("findings", props["findings"]["items"]["pattern"]),
                                 ("locked", props["locked"]["items"]["pattern"])):
                for item in meta.get(key, []):
                    self.assertRegex(item, pattern, key)

    def test_no_l1_header_line_in_any_block(self):
        # The gate reads `BC-NNN: Name` lines as capability headers; a
        # decision block never has one, whatever its values.
        self.record()
        self.decide("waive", "--capability", "BC-007", "--verdict-line", BLOCK_LINE,
                    "--decided-by", "BC-007: lead", "--reason", "x")
        self.put({"discovery/l1-capabilities.md": L1})
        self.index("discover")
        for name in self.files():
            block = el.split_frontmatter((self.ev / "decisions" / name).read_text())[1]
            self.assertFalse(re.search(r"^BC-\d{3}:", block, re.MULTILINE), name)
            if re.search(r"^capabilities:", block, re.MULTILINE):
                self.assertRegex(block, r"(?m)^capabilities: \[BC-")

    def test_same_decision_again_is_a_no_op(self):
        first = self.record()["recorded"][0]
        before = self.snapshot()
        # another day, another person, other whitespace: the same decision
        out = self.record(reason="\nValidated upstream.  \r\n\n", by="someone else", now=T2)
        self.assertEqual(out["recorded"], [])
        self.assertEqual(out["exists"], [{"id": first["id"], "file": first["file"], "state": "active",
                                          "superseded_by": []}])
        self.assertEqual(self.snapshot(), before)  # no file, no log line, no view

    def test_contradicting_decision_is_refused_and_writes_nothing(self):
        first = self.record()["recorded"][0]
        before = self.snapshot()
        out = self.record(kind="risk-acceptance", reason="Accepted.", now=T2, code=1)
        self.assertIn(first["id"], out["errors"][0])
        self.assertIn("--supersedes", out["errors"][0])
        self.assertEqual(self.snapshot(), before)

    def test_supersession_is_a_new_file_and_the_old_one_is_untouched(self):
        first = self.record()["recorded"][0]
        old = (self.ev / first["file"]).read_bytes()
        out = self.record(kind="risk-acceptance", reason="Accepted.", extra=("--supersedes", first["id"]), now=T2)
        [second] = out["recorded"]
        self.assertEqual(second["supersedes"], [first["id"]])
        self.assertEqual((self.ev / first["file"]).read_bytes(), old)
        self.assertEqual(len(self.files()), 2)
        meta = el.parse_frontmatter((self.ev / second["file"]).read_text())[0]
        self.assertEqual(meta["supersedes"], [first["id"]])
        listed = {d["id"]: d for d in self.decide("list", now=T2)["decisions"]}
        self.assertEqual(listed[first["id"]]["state"], "superseded")
        self.assertEqual(listed[first["id"]]["superseded_by"], [second["id"]])
        self.assertEqual(listed[second["id"]]["state"], "active")

    def test_a_record_file_is_never_overwritten(self):
        rec = {"kind": "false-positive", "subject": "V-014", "rationale": "x", "decided_by": "a", "created": T1}
        rec["id"] = el.decision_id(rec)
        path = el.write_decision(str(self.ev), rec, "1.0.0", "evidence-decision")
        before = (self.ev / path).read_bytes()
        with self.assertRaises(FileExistsError):
            el.write_decision(str(self.ev), dict(rec, decided_by="b"), "1.0.0", "evidence-decision")
        self.assertEqual((self.ev / path).read_bytes(), before)

    def test_bad_supersedes_targets_are_refused(self):
        first = self.record()["recorded"][0]
        self.record(kind="risk-acceptance", reason="A.", extra=("--supersedes", first["id"]), now=T2)
        # the old one is already superseded
        out = self.record(kind="mitigated-elsewhere", reason="B.", extra=("--supersedes", first["id"]),
                          now=T3, code=1)
        self.assertIn("already superseded", out["errors"][0])
        out = self.record(finding="V-020", reason="C.", extra=("--supersedes", "DEC-00000000"), code=1)
        self.assertIn("no such decision", out["errors"][0])

    def test_validation(self):
        self.record(reason=" \n ", code=1)
        self.record(by="two\nlines", code=1)
        self.record(extra=("--expires", "2027-02-30"), code=1)
        self.record(finding="v14", code=1)
        self.assertEqual(self.files(), [])

    def test_expired_decisions(self):
        self.record(extra=("--expires", "2026-12-31"))
        self.assertEqual(self.decide("list", now="2026-12-31T23:00:00Z")["decisions"][0]["state"], "active")
        self.assertEqual(self.decide("list", now="2027-01-01T00:00:00Z")["decisions"][0]["state"], "expired")
        # an expired decision no longer blocks a new one on the same finding
        self.record(kind="risk-acceptance", reason="Still accepted.", now="2027-01-02T00:00:00Z")

    def test_list_filters(self):
        self.record()
        self.record(finding="V-020", reason="Other.")
        self.decide("waive", "--capability", "BC-007", "--verdict-line", BLOCK_LINE,
                    "--decided-by", "lead", "--reason", "x")
        ids = lambda *a: [d["subject"] for d in self.decide("list", *a)["decisions"]]  # noqa: E731
        self.assertEqual(ids("--finding", "V-020"), ["V-020"])
        self.assertEqual(ids("--kind", "gate-waiver"), ["BC-007"])
        self.assertEqual(ids("--capability", "BC-007"), ["BC-007"])
        self.assertEqual(sorted(ids("--state", "active")), ["BC-007", "V-014", "V-020"])

    def test_not_initialized(self):
        shutil.rmtree(self.ev)
        out = self.record(code=1)
        self.assertFalse(out["initialized"])
        self.assertFalse(self.ev.exists())
        self.assertEqual(self.decide("list")["decisions"], [])

    def test_hand_edited_record_is_reported_not_repaired(self):
        rec = self.record()["recorded"][0]
        path = self.ev / rec["file"]
        path.write_text(path.read_text().replace("Validated upstream.", "Changed later."))
        edited = path.read_bytes()
        listed = self.decide("list")
        self.assertFalse(listed["decisions"][0]["intact"])
        self.assertEqual(listed["problems"][0]["path"], rec["file"])
        summary = self.index("assess")
        self.assertTrue([w for w in summary["warnings"] if rec["file"] in w])
        self.assertEqual(path.read_bytes(), edited)


class DecisionId(unittest.TestCase):
    BASE = {"kind": "false-positive", "subject": "V-014", "capabilities": ["BC-001"], "findings": ["V-014"],
            "rationale": "Validated upstream."}

    def test_ignores_who_when_and_where(self):
        a = dict(self.BASE, created=T1, source_commit="0123456789ab", decided_by="a", origin="x@sha256:0")
        b = dict(self.BASE, created=T2, source_commit="none", decided_by="b", origin="y@sha256:1",
                 source_dirty=True)
        self.assertEqual(el.decision_id(a), el.decision_id(b))
        self.assertRegex(el.decision_id(a), r"^DEC-[0-9a-f]{8}$")

    def test_changes_with_the_substance(self):
        base = el.decision_id(self.BASE)
        for key, value in (("rationale", "Other."), ("kind", "risk-acceptance"), ("subject", "V-015"),
                           ("capabilities", ["BC-002"]), ("findings", ["V-015"]),
                           ("supersedes", ["DEC-00000000"]), ("expires", "2027-01-01"),
                           ("verdict_line", BLOCK_LINE), ("locked", ["BC-001 X"])):
            self.assertNotEqual(el.decision_id(dict(self.BASE, **{key: value})), base, key)

    def test_canonical_form(self):
        # Lists sorted, absent lists [], absent scalars null, rationale normalized.
        canon = {"kind": "false-positive", "subject": "V-014", "capabilities": ["BC-001", "BC-002"],
                 "findings": [], "verdict_line": None, "locked": None, "rationale": "a\n\nb",
                 "supersedes": [], "expires": None}
        data = json.dumps(canon, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
        import hashlib
        expected = "DEC-" + hashlib.sha256(data).hexdigest()[:8]
        rec = {"kind": "false-positive", "subject": "V-014", "capabilities": ["BC-002", "BC-001"],
               "rationale": "\n a  \r\n\r\nb \n\n"}
        rec["rationale"] = "a  \r\n\r\nb \n\n"
        self.assertEqual(el.decision_id(rec), expected)

    def test_supersedes_is_hashed_as_a_sorted_list(self):
        one = dict(self.BASE, supersedes=["DEC-bbbbbbbb", "DEC-aaaaaaaa"])
        two = dict(self.BASE, supersedes=["DEC-aaaaaaaa", "DEC-bbbbbbbb"])
        self.assertEqual(el.decision_id(one), el.decision_id(two))
        self.assertEqual(el.decision_id(dict(self.BASE, supersedes=[])), el.decision_id(self.BASE))


class FpReview(Project):
    def review(self, data, name="fp-review.json"):
        path = self.root / name
        path.write_text(json.dumps(data), encoding="utf-8")
        return path

    def run_import(self, path, code=0, now=T1):
        return self.decide("import-fp-review", "--file", str(path), "--decided-by", "review board",
                           now=now, code=code)

    def test_import_twice_gives_the_same_files(self):
        path = self.review([
            {"id": "V-001", "status": "false_positive", "rationale": "Dead code.", "capability": "BC-001"},
            {"id": "V-002", "status": "accepted_risk", "rationale": "Accepted until Q2.",
             "decided_by": "cto", "expires": "2027-06-30"},
            {"id": "V-003", "status": "open"},
            {"id": "V-004"},
        ])
        out = self.run_import(path)
        self.assertEqual(len(out["recorded"]), 2)
        self.assertEqual([s["id"] for s in out["skipped"]], ["V-003", "V-004"])
        before = self.snapshot()
        again = self.run_import(path, now=T2)
        self.assertEqual(again["recorded"], [])
        self.assertEqual(len(again["exists"]), 2)
        self.assertEqual(self.snapshot(), before)

    def test_origin_is_project_relative_with_the_file_hash(self):
        path = self.review([{"id": "V-001", "status": "mitigated_elsewhere", "rationale": "WAF rule 12."}])
        rec = self.run_import(path)["recorded"][0]
        meta = el.parse_frontmatter((self.ev / rec["file"]).read_text())[0]
        self.assertEqual(meta["origin"], "fp-review.json@sha256:" + el.short_hash(el.content_hash(str(path))))
        self.assertEqual(meta["kind"], "mitigated-elsewhere")
        self.assertEqual(meta["decided_by"], "review board")

    def test_a_file_outside_the_project_is_cited_by_name_only(self):
        outside = Path(tempfile.mkdtemp(prefix="brownkit-out-"))
        try:
            path = outside / "review.json"
            path.write_text(json.dumps([{"id": "V-001", "status": "false_positive", "rationale": "x"}]))
            rec = self.run_import(path)["recorded"][0]
            meta = el.parse_frontmatter((self.ev / rec["file"]).read_text())[0]
            self.assertTrue(meta["origin"].startswith("review.json@sha256:"), meta["origin"])
        finally:
            shutil.rmtree(outside, ignore_errors=True)

    def test_the_copy_stands_alone(self):
        path = self.review([{"id": "V-001", "status": "false_positive", "rationale": "Dead code."}])
        rec = self.run_import(path)["recorded"][0]
        path.unlink()
        self.assertIn("Dead code.", (self.ev / rec["file"]).read_text())
        self.assertTrue(self.decide("list")["decisions"][0].get("intact", True))

    def test_catalog_and_wrapped_shapes(self):
        cat = self.review({"vulnerabilities": [
            {"id": "V-001", "classification": "Confirmed", "capability": "BC-001", "status": "false_positive",
             "rationale": "Unreachable."}]}, "catalog.json")
        self.assertEqual(len(self.run_import(cat)["recorded"]), 1)
        wrapped = self.review({"decisions": [{"id": "V-002", "status": "accepted_risk", "rationale": "Ok."}]})
        self.assertEqual(len(self.run_import(wrapped)["recorded"]), 1)

    def test_one_malformed_entry_refuses_the_whole_import(self):
        path = self.review([
            {"id": "V-001", "status": "false_positive", "rationale": "Fine."},
            {"id": "V-002", "status": "false_positive"},
            {"id": "v3", "status": "false_positive", "rationale": "?"},
        ])
        before = self.snapshot()
        out = self.run_import(path, code=1)
        self.assertEqual(len(out["errors"]), 2)
        self.assertEqual(self.snapshot(), before)
        self.run_import(self.review("not a list"), code=1)

    def test_catalog_statuses_that_are_not_review_decisions_are_skipped(self):
        # A reviewed catalog.json may also hold statuses that aren't review
        # markers; the gate counts those as open, so they are not decisions.
        cat = self.review({"vulnerabilities": [
            {"id": "V-001", "classification": "Confirmed", "capability": "BC-001", "status": "false_positive",
             "rationale": "Unreachable."},
            {"id": "V-002", "classification": "Confirmed", "capability": "BC-001", "status": "fixed"},
            {"id": "V-003", "classification": "Probable", "capability": "BC-001"},
        ]}, "catalog.json")
        out = self.run_import(cat)
        self.assertEqual([r["subject"] for r in out["recorded"]], ["V-001"])
        skipped = {s["id"]: s["reason"] for s in out["skipped"]}
        self.assertEqual(skipped["V-003"], "open")
        self.assertIn("'fixed' is not a review decision", skipped["V-002"])

    def test_changed_entry_needs_supersedes(self):
        first = self.run_import(self.review([{"id": "V-001", "status": "false_positive", "rationale": "A."}]))
        old = first["recorded"][0]["id"]
        self.run_import(self.review([{"id": "V-001", "status": "false_positive", "rationale": "B."}]), code=1)
        out = self.run_import(self.review([{"id": "V-001", "status": "false_positive", "rationale": "B.",
                                            "supersedes": old}]))
        self.assertEqual(out["recorded"][0]["supersedes"], [old])

    def test_schema_documents_the_accepted_shape(self):
        schema = json.loads((ROOT / "docs/schemas/fp-decisions.schema.json").read_text())
        entry = schema["$defs"]["entry"]
        self.assertEqual(set(entry["if"]["properties"]["status"]["enum"]), set(ed.STATUS_TO_KIND))
        self.assertEqual({k for k in ("decisions", "vulnerabilities")},
                         {o["required"][0] for o in schema["anyOf"] if o["type"] == "object"})
        self.assertNotIn("oneOf", schema)  # an object with both arrays must still match


class CapabilityLock(Project):
    def locks(self):
        return [d for d in self.decide("list")["decisions"] if d["kind"] == "capability-lock"]

    def test_one_lock_per_distinct_l1_set(self):
        self.put({"discovery/l1-capabilities.md": L1})
        self.assertEqual(len(self.index("discover")["decisions_recorded"]), 1)
        self.assertEqual(self.index("discover", T2)["decisions_recorded"], [])
        self.assertEqual(len(self.locks()), 1)
        self.assertEqual(self.locks()[0]["locked"], ["BC-001 Payments", "BC-002 Refunds, partial"])
        # a renamed capability is a different set
        self.put({"discovery/l1-capabilities.md": L1.replace("Payments", "Payments (domestic)")})
        new = self.index("discover", T3)["decisions_recorded"]
        locks = {d["id"]: d for d in self.locks()}
        self.assertEqual(locks[new[0]]["supersedes"], [d for d in locks if d != new[0]])
        self.assertEqual(sorted(d["state"] for d in locks.values()), ["active", "superseded"])

    def test_only_discover_locks_and_only_with_a_parsable_l1(self):
        self.put({"discovery/l1-capabilities.md": L1})
        for command in ("scan", "assess", "adopt"):
            self.assertEqual(self.index(command)["decisions_recorded"], [])
        self.put({"discovery/l1-capabilities.md": "# L1\n\nnothing parsable\n"})
        self.assertEqual(self.index("discover")["decisions_recorded"], [])
        self.assertEqual(self.files(), [])

    def test_lock_is_indexed_and_logged_in_the_same_run(self):
        self.put({"discovery/l1-capabilities.md": L1})
        lock = self.index("discover")["decisions_recorded"][0]
        index = json.loads((self.ev / "index.json").read_text())
        [path] = [p for p in index["files"] if p.startswith("decisions/")]
        self.assertEqual(index["files"][path]["phase"], "decision")
        kinds = [(l["command"], l.get("decision", {}).get("id")) for l in self.log()]
        self.assertIn(("decision", lock), kinds)


class Views(Project):
    def test_views_written_by_a_decision_match_an_index_run(self):
        self.put({"discovery/l1-capabilities.md": L1})
        self.index("discover")
        out = self.record()
        self.assertEqual(out["views_written"], ["INDEX.md", "capabilities.md", "log.md"])
        rec = out["recorded"][0]
        cap = (self.ev / "capabilities.md").read_text()
        self.assertIn(f"[{rec['id']}]({rec['file']})", cap)
        index_md = (self.ev / "INDEX.md").read_text()
        self.assertIn("## Decisions", index_md)
        self.assertIn(f"[{rec['id']}]({rec['file']})", index_md)
        views = {p: (self.ev / p).read_bytes() for p in ("INDEX.md", "capabilities.md")}
        summary = self.index("assess", T2)
        self.assertIn("INDEX.md", summary["navigation"]["unchanged"])
        self.assertIn("capabilities.md", summary["navigation"]["unchanged"])
        self.assertEqual({p: (self.ev / p).read_bytes() for p in views}, views)

    def test_superseded_decisions_leave_the_views(self):
        self.put({"discovery/l1-capabilities.md": L1})
        self.index("discover")
        first = self.record()["recorded"][0]
        self.record(kind="risk-acceptance", reason="A.", extra=("--supersedes", first["id"]), now=T2)
        cap = (self.ev / "capabilities.md").read_text()
        self.assertNotIn(first["id"], cap)
        self.assertIn("1 superseded", (self.ev / "INDEX.md").read_text())

    def test_no_partial_navigation_layer(self):
        self.record()
        self.assertFalse((self.ev / "INDEX.md").exists())
        self.assertFalse((self.ev / "capabilities.md").exists())
        self.assertTrue((self.ev / "log.md").exists())

    def test_log_lines_match_the_decision_schema(self):
        full = json.loads((ROOT / "docs/schemas/log-entry.schema.json").read_text())
        schema, defs = full["$defs"]["decision"], full["$defs"]
        first = self.record()["recorded"][0]
        self.record(kind="risk-acceptance", reason="A.", extra=("--supersedes", first["id"]), now=T2)
        lines = self.log()
        self.assertEqual(len(lines), 2)
        for line in lines:
            self.assertEqual(set(line), set(schema["required"]))
            self.assertEqual(line["command"], "decision")
            self.assertEqual(set(line["decision"]), set(schema["properties"]["decision"]["required"]))
            self.assertRegex(line["decision"]["id"], defs["decision_id"]["pattern"])
            self.assertRegex(line["decision"]["file"], schema["properties"]["decision"]["properties"]["file"]["pattern"])
        self.assertEqual(lines[0]["decision"]["supersedes"], [])
        self.assertEqual(lines[1]["decision"]["supersedes"], [first["id"]])
        self.assertIn(f"{first['id']} false-positive V-014", (self.ev / "log.md").read_text())

    def test_records_are_evidence_but_never_stamped(self):
        rec = self.record()["recorded"][0]
        before = (self.ev / rec["file"]).read_bytes()
        self.index("adopt")
        self.assertEqual((self.ev / rec["file"]).read_bytes(), before)
        self.assertFalse(el.strips_frontmatter(rec["file"], evidence_dir=""))
        rows = [r for a in et.build_tree(str(self.ev))["areas"] for r in a["files"] if r["path"] == rec["file"]]
        self.assertEqual(rows[0]["state"], "collected")


class Waivers(Project):
    def test_verdict_line_must_be_a_blocking_line_for_that_capability(self):
        args = ("--decided-by", "lead", "--reason", "x")
        self.decide("waive", "--capability", "BC-008", "--verdict-line", BLOCK_LINE, *args, code=1)
        self.decide("waive", "--capability", "BC-007", "--verdict-line",
                    BLOCK_LINE.replace(" BLOCK ", " PASS "), *args, code=1)
        self.decide("waive", "--capability", "BC-007", "--verdict-line", "BC-007 BLOCK", *args, code=1)
        out = self.decide("waive", "--capability", "BC-007", "--verdict-line", BLOCK_LINE + "\n", *args)
        meta = el.parse_frontmatter((self.ev / out["recorded"][0]["file"]).read_text())[0]
        self.assertEqual(meta["verdict_line"], BLOCK_LINE)

    def test_a_new_verdict_line_is_a_new_waiver_not_a_conflict(self):
        args = ("--decided-by", "lead", "--reason", "x")
        self.decide("waive", "--capability", "BC-007", "--verdict-line", BLOCK_LINE, *args)
        self.decide("waive", "--capability", "BC-007", "--verdict-line",
                    BLOCK_LINE.replace("confirmed_open=1", "confirmed_open=2"), *args)
        self.decide("waive", "--capability", "BC-007", "--verdict-line", BLOCK_LINE, "--decided-by", "lead",
                    "--reason", "different", code=1)

    def test_waivers_do_not_change_the_gate(self):
        spec = importlib.util.spec_from_file_location("_gate_fixture", ROOT / "tests" / "test_gate_verdict.py")
        fixture = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(fixture)
        vuln = {"id": "V-001", "classification": "Confirmed", "capability": "BC-007", "title": "x"}
        try:
            ev = fixture.build(vulns=[vuln])
            before = gv.evaluate(ev, "BC-007", None)
            self.assertEqual(before["verdict"], "BLOCK")
            self.ev = ev
            self.decide("waive", "--capability", "BC-007", "--verdict-line", before["verdict_line"],
                        "--decided-by", "security lead", "--reason", "Fix is scheduled.")
            self.record(finding="V-001")  # a false-positive record isn't applied by the gate either
            self.assertTrue((ev / "decisions").is_dir())
            self.assertEqual(gv.evaluate(ev, "BC-007", None), before)
        finally:
            shutil.rmtree(fixture.TMP, ignore_errors=True)


class Merges(Project):
    """Two branches can each record an answer on the same topic; after the
    merge both are active. Recording never creates that state, so these
    tests write the two records directly, as a merge would bring them in."""
    SOURCE = {"commit": "none", "dirty": False}

    def branch_record(self, finding, kind, reason, now, expires=None):
        rec = ed.build(kind, finding, rationale=reason, decided_by="lead", now=now, source=self.SOURCE,
                       capabilities=["BC-001"], findings=[finding], expires=expires)
        el.write_decision(str(self.ev), rec, "0.0.0", "evidence-decision")
        return rec["id"]

    def branch_lock(self, locked, now):
        rec = {"kind": "capability-lock", "subject": el.LOCK_SUBJECT, "locked": sorted(locked),
               "rationale": ei.LOCK_RATIONALE, "decided_by": "speckit.brownkit.discover", "created": now,
               "source_commit": "none", "source_dirty": False}
        rec["id"] = el.decision_id(rec)
        el.write_decision(str(self.ev), rec, "0.0.0", "evidence-index")
        return rec["id"]

    def test_two_active_decisions_on_one_finding_are_a_conflict_settled_by_one_record(self):
        a = self.branch_record("V-014", "false-positive", "Branch A.", T1)
        b = self.branch_record("V-014", "risk-acceptance", "Branch B.", T2)
        other = self.branch_record("V-015", "false-positive", "Not part of it.", T2)
        listed = self.decide("list", now=T3)
        self.assertNotIn("conflicts_with", {r["id"]: r for r in listed["decisions"]}[other])
        self.assertEqual(listed["conflicts"], [sorted([a, b])])
        rows = {r["id"]: r for r in listed["decisions"]}
        self.assertEqual(rows[a]["conflicts_with"], [b])
        self.assertEqual(rows[b]["conflicts_with"], [a])
        self.assertEqual({r["id"] for r in self.decide("list", "--conflicts", now=T3)["decisions"]}, {a, b})
        self.put({"discovery/l1-capabilities.md": L1})
        self.index("assess")
        index_md = (self.ev / "INDEX.md").read_text()
        self.assertIn("**Conflicts:** 1 topic(s)", index_md)
        self.assertIn(f"- V-014: {', '.join(sorted([a, b]))}", index_md)

        # superseding only one side still leaves the other in force
        before = self.snapshot()
        out = self.record(kind="mitigated-elsewhere", reason="Settled.", extra=("--supersedes", a), now=T3, code=1)
        self.assertIn(b, out["errors"][0])
        self.assertIn(f"--supersedes {a} --supersedes {b}", " ".join(out["errors"]))
        self.assertEqual(self.snapshot(), before)

        out = self.record(kind="mitigated-elsewhere", reason="Settled.",
                          extra=("--supersedes", b, "--supersedes", a), now=T3)
        [settled] = out["recorded"]
        self.assertEqual(settled["supersedes"], sorted([a, b]))
        listed = self.decide("list", now=T3)
        self.assertEqual(listed["conflicts"], [])
        states = {r["id"]: r["state"] for r in listed["decisions"]}
        self.assertEqual(states, {a: "superseded", b: "superseded", other: "active", settled["id"]: "active"})
        self.assertNotIn("**Conflicts:**", (self.ev / "INDEX.md").read_text())
        meta = el.parse_frontmatter((self.ev / settled["file"]).read_text())[0]
        self.assertEqual(meta["supersedes"], sorted([a, b]))
        self.assertRegex((self.ev / settled["file"]).read_text(), r"\nsupersedes: \[DEC-[0-9a-f]{8}, DEC-[0-9a-f]{8}\]\n")

    def test_supersedes_order_does_not_change_the_id(self):
        a = self.branch_record("V-014", "false-positive", "Branch A.", T1)
        b = self.branch_record("V-015", "false-positive", "Branch B.", T1)
        one = ed.build("risk-acceptance", "V-014", rationale="x", decided_by="l", now=T2, source=self.SOURCE,
                       findings=["V-014"], supersedes=[a, b])
        two = ed.build("risk-acceptance", "V-014", rationale="x", decided_by="l", now=T3, source=self.SOURCE,
                       findings=["V-014"], supersedes=[b, a, b])
        self.assertEqual(one["id"], two["id"])
        self.assertEqual(two["supersedes"], sorted([a, b]))

    def test_every_superseded_id_must_exist_and_be_current(self):
        a = self.branch_record("V-014", "false-positive", "A.", T1)
        out = self.record(kind="risk-acceptance", reason="x", extra=("--supersedes", a, "--supersedes", "DEC-00000000"),
                          now=T2, code=1)
        self.assertIn("DEC-00000000: no such decision", out["errors"][0])
        self.assertEqual(len(self.files()), 1)

    def test_a_decision_expired_before_the_other_was_recorded_is_no_conflict(self):
        self.branch_record("V-014", "risk-acceptance", "Until the fix.", T1, expires="2026-12-15")
        self.branch_record("V-014", "false-positive", "Turned out unreachable.", T2)
        self.assertEqual(self.decide("list", now=T3)["conflicts"], [])
        self.put({"discovery/l1-capabilities.md": L1})
        self.index("assess")
        self.assertNotIn("**Conflicts:**", (self.ev / "INDEX.md").read_text())

    def test_two_current_locks_are_both_superseded_by_the_next_lock(self):
        a = self.branch_lock(["BC-001 Payments"], T1)
        b = self.branch_lock(["BC-001 Payments", "BC-002 Refunds, partial"], T2)
        self.assertEqual(self.decide("list", now=T3)["conflicts"], [sorted([a, b])])
        # The L1 file matches branch B's lock, but two locks are in force: a new one settles it.
        self.put({"discovery/l1-capabilities.md": L1})
        [lock] = self.index("discover", T3)["decisions_recorded"]
        rows = {r["id"]: r for r in self.decide("list", now=T3)["decisions"]}
        self.assertEqual(rows[lock]["supersedes"], sorted([a, b]))
        self.assertEqual(rows[a]["state"], "superseded")
        self.assertEqual(rows[b]["state"], "superseded")
        self.assertEqual(self.decide("list", now=T3)["conflicts"], [])
        self.assertEqual(self.index("discover", T3)["decisions_recorded"], [])


class IndexSize(Project):
    def test_index_md_stays_within_100_lines(self):
        caps = [f"BC-{n:03d}" for n in range(1, 26)]
        self.put({"discovery/l1-capabilities.md": "# L1\n\n" + "".join(f"## {c}: Capability {c}\n" for c in caps)})
        self.index("discover")
        entries = [{"id": f"V-{n:03d}", "status": ("false_positive", "mitigated_elsewhere", "accepted_risk")[n % 3],
                    "rationale": f"Reviewed {n}.", "capability": caps[n % 25]} for n in range(1, 61)]
        path = self.root / "fp-review.json"
        path.write_text(json.dumps(entries), encoding="utf-8")
        self.assertEqual(len(self.decide("import-fp-review", "--file", str(path), "--decided-by", "board",
                                         now=T2)["recorded"]), 60)
        # and conflicts, more than are shown
        for n in range(1, 8):
            rec = ed.build("risk-acceptance", f"V-{n:03d}", rationale="Other branch.", decided_by="l", now=T2,
                           source={"commit": "none", "dirty": False}, findings=[f"V-{n:03d}"])
            el.write_decision(str(self.ev), rec, "0.0.0", "evidence-decision")
        self.index("assess", T3)
        index_md = (self.ev / "INDEX.md").read_text()
        self.assertLessEqual(len(index_md.splitlines()), 100, index_md)
        self.assertIn("68 current (1 capability-lock, 20 false-positive, 20 mitigated-elsewhere, "
                      "27 risk-acceptance)", index_md)
        self.assertIn("The newest 10 of 68 current decisions; `evidence-decision list` shows all", index_md)
        self.assertEqual(index_md.count("| risk-acceptance |") + index_md.count("| false-positive |")
                         + index_md.count("| mitigated-elsewhere |") + index_md.count("| capability-lock |"), 10)
        self.assertIn("**Conflicts:** 7 topic(s)", index_md)
        self.assertIn("- +2 more: `evidence-decision list --conflicts`", index_md)
        shown = re.findall(r"^- (V-\d+): ", index_md, re.MULTILINE)
        self.assertEqual(shown, ["V-001", "V-002", "V-003", "V-004", "V-005"])


if __name__ == "__main__":
    unittest.main()
