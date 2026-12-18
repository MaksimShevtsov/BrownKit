"""evidence-index: the navigation layer and per-file provenance.

Fixtures are project folders in a temp dir: `src/` (the analyzed code) and
`evidence/`, inside a throwaway git repo when a test needs commits.
"""
import contextlib
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "python"))

import evidence_index as ei  # noqa: E402
import evidence_lib as el  # noqa: E402
import gate_verdict as gv  # noqa: E402
import validate_evidence as ve  # noqa: E402

HAS_GIT = shutil.which("git") is not None
NOW_A, NOW_B = "2026-12-15T10:00:00Z", "2027-03-01T08:30:00Z"

BASE = {
    "context.json": json.dumps({"project": {"codebase_path": "./"}}),
    "workflow.json": json.dumps({"phases": {}}),
    "discovery/candidates.md": "# Candidates\n",
    "discovery/signals/s1-packages.json": "[]",
    "discovery/l1-capabilities.md": "# L1 capabilities\n\n## BC-001: Payments\n\n## BC-002: Refunds\n",
    "discovery/l2-capabilities.md": "# L2\n\n  BC-001-01: Cards\n",
    "discovery/domain-model.md": "# Domain model\n\nBC-001: Payments\nSecurity Context:\n  Criticality: high\n",
    "security/threats/BC-001.json": "{}",
    "risk/unified-risk-map.json": json.dumps({"capabilities": [
        {"id": "BC-001", "unified": {"composite": 0.42, "drivers": ["a"]}}]}),
    "reports/stakeholder-report.md": "# Stakeholder\n\nSee [model](../discovery/domain-model.md).\n",
    "reports/dev-report.md": "# Dev\n",
    "generate/capability-contexts/BC-001/context.md": "ctx\n",
    "generate/capability-contexts/BC-001/qa-brief.md": "qa\n",
    "generate/capability-contexts/BC-002/context.md": "ctx\n",
    "generate/spec-seeds/BC-001-spec-seed.md": "# Seed\n",
}


def git(cwd, *args):
    return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, check=True).stdout


class Project(unittest.TestCase):
    use_git = False

    def setUp(self):
        if self.use_git and not HAS_GIT:
            self.skipTest("git not available")
        self.root = Path(tempfile.mkdtemp(prefix="brownkit-index-"))
        self.ev = self.root / "evidence"
        (self.root / "src").mkdir()
        (self.root / "src" / "app.py").write_text("print(1)\n")
        self.put(BASE)
        if self.use_git:
            git(self.root, "init", "-q")
            git(self.root, "config", "user.email", "t@example.invalid")
            git(self.root, "config", "user.name", "t")
            self.commit("init")

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def put(self, files):
        for rel, text in files.items():
            path = self.ev / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            if isinstance(text, bytes):
                path.write_bytes(text)
            else:
                path.write_text(text, encoding="utf-8", newline="")

    def commit(self, msg):
        git(self.root, "add", "-A")
        git(self.root, "commit", "-qm", msg, "--allow-empty")
        return git(self.root, "rev-parse", "HEAD").strip()[:12]

    def index(self, command, now=NOW_A, *extra):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = ei.main(["--command", command, "--evidence-dir", str(self.ev), "--now", now, *extra])
        self.assertEqual(code, 0)
        return json.loads(out.getvalue())

    def entries(self):
        return json.loads((self.ev / "index.json").read_text())["files"]

    def read(self, rel):
        return (self.ev / rel).read_text(encoding="utf-8")

    def snapshot(self, exclude=()):
        out = {}
        for path in sorted(self.ev.rglob("*")):
            rel = path.relative_to(self.ev).as_posix()
            if path.is_file() and rel not in exclude:
                out[rel] = hashlib.sha256(path.read_bytes()).hexdigest()
        return out


class Idempotence(Project):
    use_git = True

    def test_byte_identical_rerun_with_a_different_clock(self):
        # The run log records every run, so it is the one thing that changes.
        log = ("log.jsonl", "log.md")
        self.index("discover", NOW_A)
        before = self.snapshot(exclude=log)
        summary = self.index("discover", NOW_B)
        self.assertEqual(self.snapshot(exclude=log), before)
        self.assertEqual(summary["navigation"]["written"], ["log.md"])
        self.assertEqual(summary["stamped"], [])

    def test_changed_at_moves_only_on_a_hash_change(self):
        self.index("discover", NOW_A)
        self.put({"discovery/candidates.md": "# Candidates\n\nmore\n"})
        self.index("discover", NOW_B)
        e = self.entries()
        self.assertEqual(e["discovery/candidates.md"]["changed_at"], NOW_B)
        self.assertEqual(e["discovery/domain-model.md"]["changed_at"], NOW_A)
        self.assertEqual(json.loads(self.read("index.json"))["last_change_at"], NOW_B)

    def test_crlf_and_bom_copy_is_not_a_change(self):
        self.index("discover", NOW_A)
        text = self.read("discovery/candidates.md").replace("\n", "\r\n")
        (self.ev / "discovery/candidates.md").write_bytes(b"\xef\xbb\xbf" + text.encode())
        self.index("discover", NOW_B)
        self.assertEqual(self.entries()["discovery/candidates.md"]["changed_at"], NOW_A)


class Provenance(Project):
    use_git = True

    def test_restamp_keeps_provenance_stable(self):
        self.index("discover", NOW_A)
        self.index("report", NOW_A)
        report_inputs = self.entries()["reports/stakeholder-report.md"]["inputs"]
        dm_before = self.entries()["discovery/domain-model.md"]
        (self.root / "src" / "app.py").write_text("print(2)\n")
        commit_b = self.commit("code change")
        self.index("discover", NOW_B)
        dm_after = self.entries()["discovery/domain-model.md"]
        self.assertEqual(dm_after["source_commit"], commit_b)
        self.assertEqual(dm_after["changed_at"], dm_before["changed_at"])
        self.assertEqual(dm_after["hash"], dm_before["hash"])
        meta, _, _ = el.parse_frontmatter(self.read("discovery/domain-model.md"))
        self.assertEqual(meta["created"], NOW_A)
        self.assertEqual(meta["source_commit"], commit_b)
        # downstream still cites the same hashes, so nothing looks upstream-changed
        self.index("report", NOW_B)
        self.assertEqual(self.entries()["reports/stakeholder-report.md"]["inputs"], report_inputs)

    def test_per_file_provenance(self):
        commit_a = git(self.root, "rev-parse", "HEAD").strip()[:12]
        self.index("discover", NOW_A)
        discovery_a = {p: e for p, e in self.entries().items() if p.startswith("discovery/")}
        (self.root / "src" / "app.py").write_text("print(3)\n")
        commit_b = self.commit("next")
        self.index("report", NOW_B)
        e = self.entries()
        for p, entry in discovery_a.items():
            self.assertEqual(e[p], entry, p)
        self.assertEqual(e["discovery/domain-model.md"]["source_commit"], commit_a)
        for p in ("reports/stakeholder-report.md", "reports/dev-report.md"):
            self.assertEqual(e[p]["source_commit"], commit_b, p)

    def test_kept_entries_keep_the_input_hashes_they_were_built_from(self):
        # domain-model.md is derived from l1-capabilities.md. When l1 changes
        # and a later phase runs, domain-model's entry must still cite the
        # old l1 hash; that difference is what shows it may be out of date.
        self.index("discover", NOW_A)
        cited = self.entries()["discovery/domain-model.md"]["inputs"]
        l1_before = self.entries()["discovery/l1-capabilities.md"]
        self.put({"discovery/l1-capabilities.md": BASE["discovery/l1-capabilities.md"] + "## BC-003: Fees\n"})
        self.commit("l1 edited")
        summary = self.index("report", NOW_B)
        self.assertEqual(self.entries()["discovery/domain-model.md"]["inputs"], cited)
        # The edited file isn't /report's: it gets a new hash and date, and
        # keeps the commit and inputs it was produced from.
        l1_after = self.entries()["discovery/l1-capabilities.md"]
        self.assertEqual(l1_after["changed_at"], NOW_B)
        self.assertNotEqual(l1_after["hash"], l1_before["hash"])
        self.assertEqual({k: v for k, v in l1_after.items() if k not in ("hash", "changed_at")},
                         {k: v for k, v in l1_before.items() if k not in ("hash", "changed_at")})
        self.assertNotIn("discovery/l1-capabilities.md", summary["provenance_updated"])

    def test_unvouched_files_have_no_commit(self):
        self.index("discover", NOW_A)
        e = self.entries()
        self.assertIn("source_commit", e["discovery/domain-model.md"])
        self.assertNotIn("source_commit", e["reports/dev-report.md"])  # /report hasn't vouched yet

    def test_partial_run_is_narrowed_by_workflow_artifacts(self):
        results = []
        for spelling in ("evidence/reports/stakeholder-report.md", "reports/stakeholder-report.md",
                         ".\\evidence\\reports\\stakeholder-report.md"):
            with self.subTest(spelling=spelling):
                self.tearDown()
                self.setUp()
                self.index("report", NOW_A)
                (self.root / "src" / "app.py").write_text("print(4)\n")
                commit_b = self.commit("next")
                self.put({"workflow.json": json.dumps(
                    {"phases": {"report": {"status": "completed", "artifacts": [spelling]}}})})
                self.index("report", NOW_B)
                e = self.entries()
                self.assertEqual(e["reports/stakeholder-report.md"]["source_commit"], commit_b)
                self.assertNotEqual(e["reports/dev-report.md"]["source_commit"], commit_b)
                results.append({p: {k: v for k, v in x.items() if k != "source_commit"} for p, x in e.items()
                                if p != "workflow.json"})
        self.assertEqual(results[0], results[1])
        self.assertEqual(results[0], results[2])

    def unlisted_warnings(self, summary):
        return [w for w in summary["warnings"] if "not listed in artifacts[]" in w]

    def test_changed_but_unlisted_file_is_reported(self):
        self.index("report", NOW_A)
        commit_a = self.entries()["reports/dev-report.md"]["source_commit"]
        (self.root / "src" / "app.py").write_text("print(5)\n")
        self.commit("next")
        self.put({"reports/dev-report.md": "# Dev report\n\nrewritten\n",
                  "reports/stakeholder-report.md": "# Stakeholder report\n\nrewritten\n",
                  "workflow.json": json.dumps(
                      {"phases": {"report": {"status": "completed",
                                             "artifacts": ["reports/stakeholder-report.md"]}}})})
        summary = self.index("report", NOW_B)
        self.assertEqual(self.unlisted_warnings(summary),
                         ["reports/dev-report.md: written by /report but not listed in artifacts[]; "
                          "its provenance is not recorded"])
        self.assertEqual(self.entries()["reports/dev-report.md"]["source_commit"], commit_a)  # not vouched

    def test_unchanged_unlisted_file_is_a_partial_run(self):
        self.index("report", NOW_A)
        self.put({"reports/stakeholder-report.md": "# Stakeholder report\n\nrewritten\n",
                  "workflow.json": json.dumps(
                      {"phases": {"report": {"status": "completed",
                                             "artifacts": ["reports/stakeholder-report.md"]}}})})
        self.assertEqual(self.unlisted_warnings(self.index("report", NOW_B)), [])

    def test_no_report_without_a_previous_index(self):
        self.put({"workflow.json": json.dumps(
            {"phases": {"report": {"status": "completed", "artifacts": ["reports/stakeholder-report.md"]}}})})
        self.assertEqual(self.unlisted_warnings(self.index("report", NOW_A)), [])

    def test_other_phases_files_are_not_reported(self):
        self.index("discover", NOW_A)
        self.put({"discovery/candidates.md": "# Candidates\n\nedited\n",
                  "workflow.json": json.dumps(
                      {"phases": {"report": {"status": "completed",
                                             "artifacts": ["reports/stakeholder-report.md"]}}})})
        self.assertEqual(self.unlisted_warnings(self.index("report", NOW_B)), [])

    def test_evidence_writes_do_not_make_the_code_dirty(self):
        self.index("discover", NOW_A)
        self.assertFalse(self.entries()["discovery/domain-model.md"]["source_dirty"])
        # the first run stamped files and wrote navigation files under evidence/
        self.index("discover", NOW_A)
        self.assertFalse(self.entries()["discovery/domain-model.md"]["source_dirty"])
        (self.root / "src" / "app.py").write_text("changed\n")
        self.index("discover", NOW_B)
        self.assertTrue(self.entries()["discovery/domain-model.md"]["source_dirty"])

    def test_now_flag_beats_environment(self):
        old = os.environ.get("BROWNKIT_NOW")
        os.environ["BROWNKIT_NOW"] = NOW_B
        try:
            self.index("discover", NOW_A)
        finally:
            if old is None:
                del os.environ["BROWNKIT_NOW"]
            else:
                os.environ["BROWNKIT_NOW"] = old
        self.assertEqual(self.entries()["discovery/domain-model.md"]["changed_at"], NOW_A)


class Stamping(Project):
    def test_command_stamps_only_its_own_files(self):
        before = self.snapshot()
        summary = self.index("report")
        self.assertEqual(summary["stamped"], ["reports/dev-report.md", "reports/stakeholder-report.md"])
        after = self.snapshot()
        for p in before:
            if p.startswith("discovery/"):
                self.assertEqual(after[p], before[p], p)

    def test_adopt_stamps_every_eligible_file_and_nothing_else(self):
        decision = "---\nkind: false-positive\nbrownkit_version: 1.3.0\n---\nwhy\n"
        self.put({
            "decisions/2026-12-15-false-positive-x-0123abcd.md": decision,
            "generate/capability-contexts/BC-001/files.txt": "src/app.py\n",
            "scaffold/instructions.md": "# Brief\n",
            "generate/security-prompts.md": "# Prompts\n",
        })
        excluded = [p for p in self.snapshot()
                    if not (el.lookup(p, evidence_dir="") and el.lookup(p, evidence_dir="")[0].stamp)]
        before = self.snapshot()
        summary = self.index("adopt")
        after = self.snapshot()
        for p in excluded:
            self.assertEqual(after[p], before[p], p)
        eligible = sorted(p for p in before if el.lookup(p, evidence_dir="") and el.lookup(p, evidence_dir="")[0].stamp)
        self.assertEqual(summary["stamped"], eligible)
        # adopt vouches for no commit
        meta, _, _ = el.parse_frontmatter(self.read("discovery/domain-model.md"))
        self.assertNotIn("source_commit", meta)

    def test_skipped_files_are_reported_not_fatal(self):
        self.put({
            "reports/dev-report.md": "---\ntitle: Mine\n---\n# Dev\n",
            "reports/stakeholder-report.md": "---\n\nA horizontal rule above, prose here.\n\n---\nmore\n",
            "reports/sdet-report.md": b"# SDET caf\xe9\n",
        })
        summary = self.index("report")
        skipped = {s["path"]: s for s in summary["skipped"]}
        self.assertEqual(skipped["reports/dev-report.md"]["reason"], "foreign-frontmatter")
        self.assertNotIn("hint", skipped["reports/dev-report.md"])
        self.assertEqual(skipped["reports/stakeholder-report.md"]["reason"], "foreign-frontmatter")
        self.assertIn("***", skipped["reports/stakeholder-report.md"]["hint"])
        self.assertEqual(skipped["reports/sdet-report.md"]["reason"], "not-utf8")
        self.assertEqual((self.ev / "reports/sdet-report.md").read_bytes(), b"# SDET caf\xe9\n")

    def test_finish_strips_only_brownkit_blocks_in_handoff(self):
        ours = el.emit_frontmatter({"id": "reports/dev-report", "phase": "report",
                                    "produced_by": "speckit.brownkit.report", "brownkit_version": "1.3.0"})
        foreign = "---\ntitle: Theirs\n---\n"
        self.put({"generate/handoff/team-a/reports/dev-slice.md": ours + "# Slice\n",
                  "generate/handoff/team-a/open-questions.md": foreign + "# Q\n",
                  "reports/dev-report.md": ours + "# Dev\n"})
        summary = self.index("finish")
        self.assertEqual(summary["stripped"], ["generate/handoff/team-a/reports/dev-slice.md"])
        self.assertEqual(self.read("generate/handoff/team-a/reports/dev-slice.md"), "# Slice\n")
        self.assertEqual(self.read("generate/handoff/team-a/open-questions.md"), foreign + "# Q\n")
        self.assertTrue(self.read("reports/dev-report.md").startswith("---\n"))
        e = self.entries()["generate/handoff/team-a/reports/dev-slice.md"]
        self.assertTrue(e["derived_from"].startswith("reports/dev-report.md@sha256:"))

    def test_no_bc_key_lines_in_any_generated_frontmatter(self):
        self.index("discover")
        self.index("report")
        self.index("adopt")
        for path in self.ev.rglob("*.md"):
            _, block, _ = el.split_frontmatter(path.read_text(encoding="utf-8", errors="replace"))
            if block is not None:
                self.assertIsNone(el.BC_L1.search(block), path)


class Navigation(Project):
    def test_area_readmes_only_at_area_roots(self):
        self.index("discover")
        for area in el.AREAS:
            self.assertTrue((self.ev / area / "README.md").is_file(), area)
        readmes = sorted(p.relative_to(self.ev).as_posix() for p in self.ev.rglob("README.md"))
        self.assertEqual(readmes, sorted(f"{a}/README.md" for a in el.AREAS))

    def test_readme_links_resolve_and_missing_files_are_plain_text(self):
        self.index("report")
        link = re.compile(r"\[[^\]]+\]\(([^)]+)\)")
        for path in list(self.ev.glob("*/README.md")) + [self.ev / "INDEX.md", self.ev / "capabilities.md"]:
            text = path.read_text(encoding="utf-8")
            for target in link.findall(text):
                self.assertTrue((path.parent / target).exists(), f"{path.name}: {target}")
        reports = self.read("reports/README.md")
        self.assertIn("| architect-report.md | not-collected (run /report) | /report |", reports)
        self.assertIn("[stakeholder-report.md](stakeholder-report.md)", reports)

    def test_validator_link_check_passes_with_reports_readme(self):
        self.index("report")
        self.assertTrue((self.ev / "reports/README.md").exists())
        c14 = [r for r in ve.check(self.ev) if r["id"] == 14][0]
        self.assertEqual(c14["status"], "pass", c14["detail"])

    def test_per_capability_files_collapse(self):
        self.put({f"security/threats/BC-{n:03d}.json": "{}" for n in range(1, 13)})
        self.index("assess")
        text = self.read("security/README.md")
        self.assertIn("| threats/BC-001.json … threats/BC-012.json (12) |", text)
        self.assertLess(len(text.splitlines()), 60)

    def test_index_is_short_with_25_capabilities(self):
        l1 = "# L1\n\n" + "".join(f"## BC-{n:03d}: Capability {n}\n\n" for n in range(1, 26))
        self.put({"discovery/l1-capabilities.md": l1})
        self.index("discover")
        self.assertLessEqual(len(self.read("INDEX.md").splitlines()), 100)
        self.assertIn("25 locked capabilities", self.read("INDEX.md"))
        rows = [l for l in self.read("capabilities.md").splitlines() if l.startswith("| BC-")]
        self.assertEqual(len(rows), 25)

    def test_capabilities_rows(self):
        self.index("discover")
        rows = {l.split(" | ")[0][2:]: l for l in self.read("capabilities.md").splitlines() if l.startswith("| BC-")}
        self.assertEqual(sorted(rows), ["BC-001", "BC-002"])
        self.assertIn("[BC-001.json](security/threats/BC-001.json)", rows["BC-001"])
        self.assertIn("| 0.42 |", rows["BC-001"])
        self.assertIn("[seed](generate/spec-seeds/BC-001-spec-seed.md)", rows["BC-001"])
        self.assertIn("| not-collected |", rows["BC-002"])  # no threats file
        self.assertIn("not in risk map", rows["BC-002"])

    def test_capability_gap_is_flagged_for_that_capability_only(self):
        summary = self.index("generate")
        gaps = summary["capability_gaps"]
        self.assertEqual(gaps["BC-002"], ["generate/capability-contexts/BC-002/qa-brief.md",
                                          "security/threats/BC-002.json"])
        self.assertNotIn("BC-001", gaps)
        self.assertIn("- BC-002: not-collected `capability-contexts/BC-002/qa-brief.md`",
                      self.read("generate/README.md"))
        # a context folder for a capability that isn't a locked L1 is checked too
        self.put({"generate/capability-contexts/BC-009/context.md": "ctx\n"})
        gaps = self.index("generate")["capability_gaps"]
        self.assertEqual(gaps["BC-009"], ["generate/capability-contexts/BC-009/qa-brief.md"])
        # files.txt exists for no capability, so its absence isn't a gap
        self.assertFalse([p for ps in gaps.values() for p in ps if p.endswith("files.txt")])

    def test_no_l1_file(self):
        (self.ev / "discovery/l1-capabilities.md").unlink()
        self.index("scan")
        self.assertIn("not-collected (run /discover)", self.read("capabilities.md"))

    def test_tree_does_not_count_navigation_files_as_evidence(self):
        import evidence_tree as et
        self.index("discover")
        areas = {a["area"]: a for a in et.build_tree(str(self.ev))["areas"]}
        self.assertEqual(areas["scaffold"]["status"], "not-collected")
        self.assertEqual(areas["scaffold"]["counts"]["collected"], 0)
        self.assertIn("scaffold/README.md", [r["path"] for r in areas["scaffold"]["files"]])

    def test_navigation_frontmatter(self):
        self.index("discover")
        for rel in ["INDEX.md", "capabilities.md"] + [f"{a}/README.md" for a in el.AREAS]:
            meta, _, err = el.parse_frontmatter(self.read(rel))
            self.assertIsNone(err, rel)
            self.assertEqual(meta["produced_by"], "evidence-index", rel)
            self.assertEqual(meta["phase"], "index", rel)
            self.assertNotIn("created", meta, rel)  # no clock in navigation files


class Gitattributes(Project):
    def test_created_when_absent_left_alone_when_present(self):
        self.index("init")
        self.assertEqual(self.read(".gitattributes"), ei.GITATTRIBUTES)
        (self.ev / ".gitattributes").write_text("custom\n")
        self.index("init")
        self.assertEqual(self.read(".gitattributes"), "custom\n")

    @unittest.skipUnless(HAS_GIT, "git not available")
    def test_readme_pattern_matches_area_indexes_only(self):
        self.put({"README.md": "# Summary\n", "generate/handoff/team-a/README.md": "# Team\n"})
        self.index("finish")
        git(self.root, "init", "-q")
        out = git(self.root, "check-attr", "linguist-generated", "--",
                  "evidence/discovery/README.md", "evidence/README.md",
                  "evidence/generate/handoff/team-a/README.md", "evidence/INDEX.md")
        attrs = dict(line.split(": linguist-generated: ") for line in out.strip().splitlines())
        self.assertEqual(attrs["evidence/discovery/README.md"], "true")
        self.assertEqual(attrs["evidence/INDEX.md"], "true")
        self.assertEqual(attrs["evidence/README.md"], "unspecified")
        self.assertEqual(attrs["evidence/generate/handoff/team-a/README.md"], "unspecified")


class Robustness(Project):
    def test_not_initialized_writes_nothing(self):
        empty = self.root / "nothing"
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = ei.main(["--command", "init", "--evidence-dir", str(empty)])
        self.assertEqual(code, 0)
        self.assertIs(json.loads(out.getvalue())["initialized"], False)
        self.assertFalse(empty.exists())

    def test_unreadable_index_is_rebuilt_with_a_warning(self):
        self.index("discover")
        (self.ev / "index.json").write_text("<<<<<<< ours\n{}\n")
        summary = self.index("discover")
        self.assertTrue(summary["warnings"])
        self.assertIn("discovery/domain-model.md", self.entries())

    def test_not_a_git_repo(self):
        summary = self.index("discover")
        self.assertEqual(summary["source"], {"commit": "none", "dirty": False})
        self.assertEqual(self.entries()["discovery/domain-model.md"]["source_commit"], "none")

    def test_unregistered_file_is_indexed(self):
        self.put({"discovery/notes.txt": "x"})
        self.index("discover")
        self.assertIs(self.entries()["discovery/notes.txt"]["registered"], False)
        self.assertIn("[notes.txt](notes.txt) | unregistered", self.read("discovery/README.md"))


class ReviewFixes(Project):
    use_git = True

    def test_composite_cells_are_always_text(self):
        for composite, cell in ((0, "0.00"), (1, "1.00"), (0.5, "0.50"), (None, "unknown"), ("partial", "partial")):
            self.put({"risk/unified-risk-map.json": json.dumps({"capabilities": [
                {"id": "BC-001", "unified": {"composite": composite, "drivers": ["a"]}}]})})
            self.index("discover")
            row = [l for l in self.read("capabilities.md").splitlines() if l.startswith("| BC-001 |")][0]
            self.assertIn(f"| {cell} |", row, composite)
        # whatever the risk-map helper returns, the cell is a string
        original = gv.composite_of
        try:
            for value, cell in ((None, "—"), (1, "1.00"), (True, "—")):
                gv.composite_of = lambda entry, v=value: v
                self.assertEqual(ei._composite_text({"capabilities": [{"id": "BC-001"}]}, "BC-001"), cell)
        finally:
            gv.composite_of = original

    def test_evidence_outside_the_codebase(self):
        other = Path(tempfile.mkdtemp(prefix="brownkit-ev-"))
        try:
            state = el.source_state(str(self.root), exclude=[str(other)])
            self.assertIs(state["dirty"], False)
            (self.root / "src" / "app.py").write_text("changed\n")
            self.assertIs(el.source_state(str(self.root), exclude=[str(other)])["dirty"], True)
        finally:
            shutil.rmtree(other, ignore_errors=True)

    def test_failing_git_status_is_unknown_not_clean(self):
        (self.root / ".git" / "index").write_bytes(b"not an index")
        state = el.source_state(str(self.root), exclude=[str(self.ev)])
        self.assertIsNone(state["dirty"])
        self.assertRegex(state["commit"], r"^[0-9a-f]{12}$")
        summary = self.index("discover")
        self.assertTrue([w for w in summary["warnings"] if "source_dirty is unknown" in w])
        entry = self.entries()["discovery/domain-model.md"]
        self.assertNotIn("source_dirty", entry)
        meta, _, _ = el.parse_frontmatter(self.read("discovery/domain-model.md"))
        self.assertNotIn("source_dirty", meta)

    def test_project_root_from_configured_evidence_dir(self):
        nested = self.root / "docs" / "audit"
        nested.parent.mkdir()
        shutil.move(str(self.ev), str(nested))
        self.ev = nested
        self.put({"context.json": json.dumps({"evidence_dir": "docs/audit", "project": {"codebase_path": "./"}})})
        self.commit("move evidence")
        codebase, configured = ei._context(str(self.ev), None)
        self.assertEqual(os.path.realpath(codebase), os.path.realpath(self.root))
        self.assertEqual(configured, "docs/audit")
        # the dirty check sees the code in src/, which a root of docs/ would miss
        (self.root / "src" / "app.py").write_text("changed\n")
        self.index("discover")
        self.assertIs(self.entries()["discovery/domain-model.md"]["source_dirty"], True)

    def test_project_root_falls_back_to_cwd(self):
        self.put({"context.json": json.dumps({"evidence_dir": "elsewhere/ev", "project": {"codebase_path": "./"}})})
        self.assertEqual(ei._project_root(str(self.ev), "elsewhere/ev"), os.getcwd())
        self.assertEqual(os.path.realpath(ei._project_root(str(self.ev), None)), os.path.realpath(self.root))

    def test_l1_parser_reads_the_format_discover_writes(self):
        prompt = (ROOT / "commands/discover.md").read_text(encoding="utf-8")
        section = prompt.split("Output: `evidence/discovery/l1-capabilities.md`", 1)[1]
        template = section.split("```markdown\n", 1)[1].split("```", 1)[0]
        sample = template + "\n" + template.replace("BC-001", "BC-002")
        sample = sample.replace("<Capability Name>", "Payments")
        self.assertEqual(el.l1_capabilities(sample), [("BC-001", "Payments"), ("BC-002", "Payments")])

    def test_unparseable_l1_file_is_reported(self):
        self.put({"discovery/l1-capabilities.md": "# L1\n\n- Payments (BC 1)\n"})
        summary = self.index("discover")
        self.assertIn(ei.L1_UNPARSED, summary["warnings"])
        text = self.read("capabilities.md")
        self.assertIn("exists but has no capability header", text)
        self.assertNotIn("No locked capabilities yet", text)

    def test_unknown_version_is_a_warning(self):
        original = el.extension_version
        try:
            el.extension_version = lambda: "0.0.0"
            summary = self.index("discover")
        finally:
            el.extension_version = original
        self.assertTrue([w for w in summary["warnings"] if "extension.yml" in w])


class Schemas(Project):
    def check_index_schema(self):
        self.put({"generate/handoff/team-a/reports/dev-slice.md": "# Slice\n", "discovery/notes.txt": "x"})
        self.index("finish")
        schema = json.loads((ROOT / "docs/schemas/index.schema.json").read_text())
        data = json.loads(self.read("index.json"))
        self.assertEqual(set(data), set(schema["required"]))
        entry_schema = schema["$defs"]["entry"]
        for path, entry in data["files"].items():
            self.assertLessEqual(set(entry), set(entry_schema["properties"]), path)
            self.assertLessEqual(set(entry_schema["required"]), set(entry), path)
            self.assertRegex(entry["hash"], entry_schema["properties"]["hash"]["pattern"])
            for ref in entry.get("inputs", []) + ([entry["derived_from"]] if "derived_from" in entry else []):
                self.assertRegex(ref, schema["$defs"]["ref"]["pattern"])
            if "phase" in entry:
                self.assertIn(entry["phase"], entry_schema["properties"]["phase"]["enum"])
            self.assertRegex(entry["changed_at"], schema["$defs"]["timestamp"]["pattern"])
            if "source_commit" in entry:
                self.assertIsInstance(entry["source_commit"], str, path)
                self.assertRegex(entry["source_commit"], entry_schema["properties"]["source_commit"]["pattern"])
            if "source_dirty" in entry:
                self.assertIsInstance(entry["source_dirty"], bool, path)  # never null
            if "registered" in entry:
                self.assertIs(entry["registered"], False)
            for name, ref in entry.get("external_inputs", {}).items():
                ext = entry_schema["properties"]["external_inputs"]
                self.assertRegex(name, ext["propertyNames"]["pattern"])
                self.assertRegex(ref, ext["additionalProperties"]["pattern"])
        fresh_schema = schema["$defs"]["freshness"]
        self.assertTrue(data["freshness"])
        for area, fresh in data["freshness"].items():
            self.assertIn(area, schema["properties"]["freshness"]["propertyNames"]["enum"])
            self.assertLessEqual(set(fresh_schema["required"]), set(fresh), area)
            self.assertLessEqual(set(fresh), set(fresh_schema["properties"]), area)
            self.assertIn(fresh["status"], fresh_schema["properties"]["status"]["enum"])
            if "reason" in fresh:
                self.assertIn(fresh["reason"], fresh_schema["properties"]["reason"]["enum"])
            self.assertLessEqual(len(fresh["changed_sample"]), fresh_schema["properties"]["changed_sample"]["maxItems"])
        return data

    def test_index_json_matches_its_schema(self):
        data = self.check_index_schema()
        self.assertTrue(any("source_commit" in e for e in data["files"].values()))
        self.assertTrue(any("source_dirty" in e for e in data["files"].values()))

    def test_unknown_dirty_state_is_omitted_not_null(self):
        # git status failed: vouched entries carry source_commit but no source_dirty.
        original = el.source_state
        try:
            el.source_state = lambda *a, **k: {"commit": "0123456789ab", "dirty": None}
            data = self.check_index_schema()
        finally:
            el.source_state = original
        vouched = [e for e in data["files"].values() if "source_commit" in e]
        self.assertTrue(vouched)
        self.assertFalse([e for e in vouched if "source_dirty" in e])

    def test_manifest_navigation_is_optional(self):
        schema = json.loads((ROOT / "docs/schemas/manifest.schema.json").read_text())
        self.assertIn("navigation", schema["properties"])
        self.assertNotIn("navigation", schema["required"])
        self.assertFalse(schema.get("additionalProperties", True))  # so the key had to be declared
        nav_schema = schema["properties"]["navigation"]
        self.assertIn("log_view", nav_schema["properties"])
        self.assertNotIn("log_view", nav_schema.get("required", []))

    def test_finish_criterion_13_names_the_reports(self):
        row = [l for l in (ROOT / "commands/finish.md").read_text().splitlines() if l.startswith("| 13 |")][0]
        self.assertNotIn("reports/*.md", row)
        for name in ("stakeholder-report.md", "architect-report.md", "dev-report.md", "sdet-report.md",
                     "security-report.md"):
            self.assertIn(name, row)



class ManifestNavigation(Project):
    """/finish writes manifest.json; evidence-index --command finish fills its
    navigation key, so no command lists the generated files as artifacts."""

    MANIFEST = {"schema_version": "1.0", "generated_at": NOW_A,
                "phases": {"init": {"status": "completed", "artifacts": ["context.json"]}},
                "acceptance": {"total": 14, "passed": 14, "failed": [], "n/a": []}, "teams": []}

    def setUp(self):
        super().setUp()
        self.put({"manifest.json": json.dumps(self.MANIFEST, indent=2)})

    def manifest(self):
        return json.loads(self.read("manifest.json"))

    def test_finish_fills_navigation_and_keeps_the_rest(self):
        self.index("finish")
        manifest = self.manifest()
        nav = manifest.pop("navigation")
        self.assertEqual(manifest, self.MANIFEST)
        self.assertEqual((nav["index"], nav["machine_index"], nav["capabilities"], nav["log"], nav["log_view"]),
                         ("INDEX.md", "index.json", "capabilities.md", "log.jsonl", "log.md"))
        self.assertEqual(nav["area_indexes"], sorted(f"{a}/README.md" for a in el.AREAS))
        for path in [nav["index"], nav["machine_index"], nav["log"], nav["log_view"], *nav["area_indexes"]]:
            self.assertTrue((self.ev / path).exists(), path)
        schema = json.loads((ROOT / "docs/schemas/manifest.schema.json").read_text())["properties"]["navigation"]
        self.assertLessEqual(set(nav), set(schema["properties"]))
        self.assertEqual(json.loads(self.read("index.json"))["files"]["manifest.json"]["hash"],
                         el.content_hash(str(self.ev / "manifest.json")))

    def test_decision_records_are_listed(self):
        self.put({"discovery/l1-capabilities.md": BASE["discovery/l1-capabilities.md"]})
        self.index("discover")
        self.index("finish")
        decisions = self.manifest()["navigation"]["decisions"]
        self.assertTrue(decisions)
        self.assertTrue(all(d.startswith("decisions/") and (self.ev / d).exists() for d in decisions))

    def test_rerun_is_byte_identical(self):
        self.index("finish")
        before = {p: self.read(p) for p in ("manifest.json", "index.json")}
        self.index("finish")
        self.assertEqual({p: self.read(p) for p in before}, before)

    def test_only_finish_touches_the_manifest(self):
        text = self.read("manifest.json")
        for command in ("discover", "report", "adopt"):
            self.index(command)
        self.assertEqual(self.read("manifest.json"), text)

    def test_unreadable_manifest_is_left_alone(self):
        self.put({"manifest.json": "[1, 2]"})
        summary = self.index("finish")
        self.assertEqual(self.read("manifest.json"), "[1, 2]")
        self.assertTrue([w for w in summary["warnings"] if "manifest.json" in w])


if __name__ == "__main__":
    unittest.main()
