"""Freshness: is collected evidence still true of the code and of its inputs?

Each test builds a throwaway git repository with evidence in it, indexes it,
then changes something and checks the status `evidence-tree --status`
reports. Freshness is a warning only; the validator's criteria and exit
code must not move.
"""
import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "python"))

import evidence_freshness as ef  # noqa: E402
import evidence_index as ei  # noqa: E402
import evidence_lib as el  # noqa: E402
import evidence_tree as et  # noqa: E402
import validate_evidence as ve  # noqa: E402

HAS_GIT = shutil.which("git") is not None
NOW = "2026-12-15T10:00:00Z"
JACOCO = "target/site/jacoco/jacoco.xml"

EVIDENCE = {
    "workflow.json": "{}",
    "discovery/signals/s1-packages.json": '{"packages": 1}',
    "security/signals/ss1-static.json": '{"findings": 1}',
    "qa/test-inventory.json": '{"tests": 1}',
    "qa/coverage/coverage-map.json": '{"coverage": 1}',
    "security/risk-scores.json": '{"BC-001": 0.4}',
    "qa/qa-risk-scores.json": '{"BC-001": 0.3}',
    "risk/unified-risk-map.json": '{"capabilities": []}',
}


def git(cwd, *args):
    return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, check=True).stdout


@unittest.skipUnless(HAS_GIT, "git not available")
class Repo(unittest.TestCase):
    codebase = "."

    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="brownkit-fresh-"))
        self.ev = self.root / "evidence"
        git(self.root, "init", "-q")
        git(self.root, "config", "user.email", "t@example.invalid")
        git(self.root, "config", "user.name", "t")
        code = self.root / self.codebase
        self.write({f"{self.codebase}/src/app.py": "print(1)\n", f"{self.codebase}/{JACOCO}": "<report/>\n"})
        self.c0 = self.commit("code")
        self.context(code)
        self.put(EVIDENCE)
        for command in ("scan", "assess"):
            self.index(command)
        self.commit("evidence")

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def context(self, code):
        rel = self.codebase
        ctx = {"project": {"codebase_path": rel},
               "inputs": {"coverage_report": f"{rel}/{JACOCO}" if rel != "." else JACOCO}}
        self.put({"context.json": json.dumps(ctx)})

    def write(self, files, base=None):
        for rel, text in files.items():
            path = (base or self.root) / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")

    def put(self, files):
        self.write(files, self.ev)

    def commit(self, msg):
        git(self.root, "add", "-A")
        git(self.root, "commit", "-qm", msg, "--allow-empty")
        return git(self.root, "rev-parse", "HEAD").strip()[:12]

    def index(self, command):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(ei.main(["--command", command, "--evidence-dir", str(self.ev), "--now", NOW]), 0)
        return json.loads(out.getvalue())

    def status(self, fmt="json"):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(et.main(["--evidence-dir", str(self.ev), "--status", "--format", fmt]), 0)
        if fmt == "text":
            return out.getvalue()
        return {a["area"]: a for a in json.loads(out.getvalue())["areas"]}

    def states(self):
        return {area: (a["status"], a.get("reason")) for area, a in self.status().items()
                if area in ("discovery", "security", "qa", "risk")}

    def entries(self):
        return json.loads((self.ev / "index.json").read_text())["files"]


class Rules(Repo):
    """One test per rule, in the order they are applied."""

    def test_collected(self):
        self.assertEqual(set(self.states().values()), {("collected", None)})

    def test_not_a_git_repo(self):
        shutil.rmtree(self.root / ".git")
        self.assertEqual(set(self.states().values()), {("unknown", "not-a-git-repo")})

    def test_no_provenance(self):
        self.put({"discovery/signals/s2-schema.json": "{}"})  # on disk, never indexed
        self.assertEqual(self.states()["discovery"], ("unknown", "no-provenance"))
        (self.ev / "index.json").unlink()
        self.assertEqual(set(self.states().values()), {("unknown", "no-provenance")})

    def test_source_commit_missing(self):
        index = json.loads((self.ev / "index.json").read_text())
        index["files"]["discovery/signals/s1-packages.json"]["source_commit"] = "0123456789ab"
        (self.ev / "index.json").write_text(json.dumps(index))
        self.assertEqual(self.states()["discovery"], ("unknown", "source-commit-missing"))
        self.assertEqual(self.states()["security"], ("collected", None))

    def test_inputs_changed(self):
        self.write({"src/app.py": "print(2)\n"})
        self.commit("change")
        states = self.states()
        for area in ("discovery", "security", "qa"):
            self.assertEqual(states[area], ("stale", "inputs-changed"), area)
        self.assertEqual(states["risk"], ("collected", None))  # derived from evidence, not code
        status = self.status()
        self.assertEqual(status["discovery"]["changed_sample"], ["src/app.py"])
        self.assertEqual(status["discovery"]["source_commit"], self.c0)

    def test_upstream_changed(self):
        self.put({"security/risk-scores.json": '{"BC-001": 0.9}'})
        self.commit("re-scored")
        risk = self.status()["risk"]
        self.assertEqual((risk["status"], risk["reason"]), ("stale", "upstream-changed"))
        self.assertEqual(risk["upstream_areas"], ["security"])
        self.assertEqual(risk["changed_sample"], ["security/risk-scores.json"])
        self.assertEqual(ef.describe(risk), "upstream-changed: security (risk-scores.json)")

    def test_working_tree_dirty(self):
        self.write({"src/app.py": "print(2)\n"})
        states = self.states()
        self.assertEqual(states["discovery"], ("unknown", "working-tree-dirty"))
        self.assertEqual(states["risk"], ("collected", None))
        qa = self.status()["qa"]
        self.assertEqual(qa["changed_sample"], ["src/app.py"])
        self.assertEqual(ef.describe(qa), "working-tree-dirty: 1 uncommitted file (app.py)")

    def test_dirty_at_production_is_unknown(self):
        index = json.loads((self.ev / "index.json").read_text())
        index["files"]["risk/unified-risk-map.json"]["source_dirty"] = True
        (self.ev / "index.json").write_text(json.dumps(index))
        self.assertEqual(self.states()["risk"], ("unknown", "working-tree-dirty"))

    def test_stale_wins_over_dirty(self):
        self.write({"src/app.py": "print(2)\n"})
        self.commit("change")
        self.write({"src/other.py": "x = 1\n"})
        self.assertEqual(self.states()["discovery"], ("stale", "inputs-changed"))


class Scope(Repo):
    def test_committed_evidence_does_not_make_an_area_stale(self):
        self.put({"discovery/signals/s1-packages.json": '{"packages": 2}', "reports/notes.md": "# x\n"})
        self.commit("evidence edit")
        self.assertEqual(self.states()["discovery"], ("collected", None))

    def test_scaffold_outputs_do_not_stale_sources(self):
        written = [".agents/skills/x/SKILL.md", ".claude/skills/x/SKILL.md", ".github/prompts/brownkit.x.prompt.md"]
        merged = ["CLAUDE.md", "AGENTS.md"]
        self.write({p: "generated\n" for p in written + merged})
        self.put({"scaffold/run-manifest.json": json.dumps({
            "written": [{"path": p} for p in written], "merged": [{"path": p, "note": "n"} for p in merged]})})
        # Uncommitted, /scaffold's writes don't make the code dirty either.
        self.assertFalse(el.source_state(str(self.root), scope=ef.scope(str(self.root), str(self.root),
                                                                       str(self.ev)))["dirty"])
        self.assertFalse(self.index("scaffold")["source"]["dirty"])
        self.commit("scaffold")
        for area in ("discovery", "security", "qa"):
            self.assertEqual(self.states()[area], ("collected", None), area)

    def test_client_paths_are_excluded_even_without_a_run_manifest(self):
        self.write({".github/prompts/brownkit.x.prompt.md": "p\n", ".cursor/rules/brownkit-x.mdc": "r\n"})
        self.commit("scaffold, manifest lost")
        self.assertEqual(self.states()["qa"], ("collected", None))

    def test_root_agent_instructions_are_never_code(self):
        self.write({"CLAUDE.md": "agent notes\n", "AGENTS.md": "agent notes\n"})
        self.assertFalse(self.index("report")["source"]["dirty"])  # no run manifest
        self.commit("agent instructions")
        self.assertEqual(set(self.states().values()), {("collected", None)})
        self.write({"docs/CLAUDE.md": "nested\n"})  # only the root files are left out
        self.commit("nested")
        self.assertEqual(self.states()["discovery"], ("stale", "inputs-changed"))

    def test_speckit_commands_do_not_stale_or_dirty_areas(self):
        # Uncommitted and committed spec-kit command files never dirty or stale areas.
        self.write({
            ".claude/commands/speckit.plan.md": "plan\n",
            ".github/prompts/speckit.brownkit.scan.prompt.md": "scan\n",
        })
        self.assertFalse(self.index("report")["source"]["dirty"])
        self.assertEqual(set(self.states().values()), {("collected", None)})
        self.commit("speckit commands")
        self.assertEqual(set(self.states().values()), {("collected", None)})

        self.write({
            ".claude/commands/speckit.plan.md": "plan v2\n",
            ".github/prompts/speckit.brownkit.scan.prompt.md": "scan v2\n",
        })
        self.assertFalse(self.index("report")["source"]["dirty"])
        self.assertEqual(set(self.states().values()), {("collected", None)})
        self.commit("modify speckit commands")
        self.assertEqual(set(self.states().values()), {("collected", None)})

        # Other files inside agent dot-folders still dirty the working tree.
        for rel in (".claude/settings.json", ".github/hooks/x.json"):
            self.write({rel: "{}\n"})
            self.assertTrue(self.index("report")["source"]["dirty"], rel)
            self.assertEqual(self.states()["discovery"], ("unknown", "working-tree-dirty"), rel)
            (self.root / rel).unlink()
            self.assertEqual(set(self.states().values()), {("collected", None)}, rel)

        # `speckit.*` outside a top-level dot-folder counts as code.
        self.write({"src/speckit.py": "x = 1\n"})
        self.assertTrue(self.index("report")["source"]["dirty"])
        self.assertEqual(self.states()["discovery"], ("unknown", "working-tree-dirty"))
        self.commit("src speckit")
        self.assertEqual(self.states()["discovery"], ("stale", "inputs-changed"))
        self.assertEqual(self.status()["discovery"]["changed_sample"], ["src/speckit.py"])


class HandEdits(Repo):
    """An edit to a file the indexing command didn't write keeps the file's
    provenance: it is not re-derived, so it can't become fresh."""

    def test_hand_edit_keeps_a_stale_source_area_stale(self):
        evidence_commit = self.entries()["discovery/signals/s1-packages.json"]["source_commit"]
        self.write({"src/app.py": "print(2)\n"})
        self.commit("code change")
        self.put({"discovery/signals/s1-packages.json": '{"packages": 1, "note": "edited"}'})
        summary = self.index("report")
        entry = self.entries()["discovery/signals/s1-packages.json"]
        self.assertEqual(entry["source_commit"], evidence_commit)
        self.assertEqual(entry["changed_at"], NOW)
        self.assertNotIn("discovery/signals/s1-packages.json", summary["provenance_updated"])
        self.assertEqual(self.states()["discovery"], ("stale", "inputs-changed"))

    def test_hand_edit_keeps_the_input_hashes_it_was_derived_from(self):
        before = self.entries()["risk/unified-risk-map.json"]
        self.put({"security/risk-scores.json": '{"BC-001": 0.9}'})
        self.put({"risk/unified-risk-map.json": '{"capabilities": ["edited"]}'})
        self.index("report")
        after = self.entries()["risk/unified-risk-map.json"]
        self.assertEqual(after["inputs"], before["inputs"])
        self.assertNotEqual(after["hash"], before["hash"])
        self.assertEqual(self.states()["risk"], ("stale", "upstream-changed"))


class ExternalInputPaths(Repo):
    def reindex_with(self, path):
        self.put({"context.json": json.dumps({"project": {"codebase_path": "."},
                                              "inputs": {"coverage_report": path}})})
        self.index("scan")
        return (self.ev / "index.json").read_text()

    def test_absolute_path_inside_the_project_is_stored_relative(self):
        text = self.reindex_with(str(self.root / JACOCO))
        self.assertNotIn(str(self.root), text)
        ref = self.entries()["qa/coverage/coverage-map.json"]["external_inputs"]["inputs.coverage_report"]
        self.assertRegex(ref, rf"^{JACOCO}@sha256:[0-9a-f]{{12}}$")

    def test_path_outside_the_project_is_stored_as_a_hash_and_still_checked(self):
        outside = Path(tempfile.mkdtemp(prefix="brownkit-cov-"))
        self.addCleanup(shutil.rmtree, outside, ignore_errors=True)
        report = outside / "jacoco.xml"
        report.write_text("<report/>\n")
        text = self.reindex_with(str(report))
        self.assertNotIn(str(outside), text)
        ref = self.entries()["qa/coverage/coverage-map.json"]["external_inputs"]["inputs.coverage_report"]
        self.assertRegex(ref, r"^sha256:[0-9a-f]{12}$")
        self.commit("evidence")
        self.assertEqual(self.states()["qa"], ("collected", None))
        report.write_text("<report changed/>\n")
        qa = self.status()["qa"]
        self.assertEqual((qa["status"], qa["reason"]), ("stale", "inputs-changed"))
        self.assertEqual(qa["changed_sample"], ["inputs.coverage_report"])
        self.index("report")  # the views record it without the path either
        self.assertNotIn(str(outside), (self.ev / "index.json").read_text())
        self.assertNotIn(str(outside), (self.ev / "qa/README.md").read_text())

    def test_hash_only_input_dropped_from_context_is_stale(self):
        outside = Path(tempfile.mkdtemp(prefix="brownkit-cov-"))
        self.addCleanup(shutil.rmtree, outside, ignore_errors=True)
        (outside / "jacoco.xml").write_text("<report/>\n")
        self.reindex_with(str(outside / "jacoco.xml"))
        self.commit("evidence")
        self.put({"context.json": json.dumps({"project": {"codebase_path": "."}})})
        qa = self.status()["qa"]
        self.assertEqual((qa["status"], qa["reason"]), ("stale", "inputs-changed"))
        self.assertEqual(qa["changed_sample"], ["inputs.coverage_report"])


class NoGit(Repo):
    def test_derived_areas_still_see_upstream_changes(self):
        shutil.rmtree(self.root / ".git")
        self.put({"security/risk-scores.json": '{"BC-001": 0.9}'})
        states = self.states()
        self.assertEqual(states["risk"], ("stale", "upstream-changed"))
        self.assertEqual(states["discovery"], ("unknown", "not-a-git-repo"))
        self.assertEqual(states["security"], ("unknown", "not-a-git-repo"))

    def test_source_areas_stay_unknown(self):
        # qa-risk-scores.json is derived from qa-context.json, but qa also
        # describes the code, which can't be compared without git.
        self.put({"qa/qa-context.json": '{"context": 1}'})
        self.index("scan")
        self.index("assess")
        self.assertTrue(self.entries()["qa/qa-risk-scores.json"].get("inputs"))
        shutil.rmtree(self.root / ".git")
        self.put({"qa/qa-context.json": '{"context": 2}'})
        self.assertEqual(self.states()["qa"], ("unknown", "not-a-git-repo"))


class Locks(Repo):
    def test_git_never_takes_optional_locks(self):
        real, calls = subprocess.run, []

        def spy(args, *a, **kw):
            if args and args[0] == "git":
                calls.append(list(args))
            return real(args, *a, **kw)

        self.write({"src/app.py": "print(2)\n"})  # dirty, so status has work to do
        with mock.patch("subprocess.run", spy):
            self.status()
            el.source_state(str(self.root))
            el.source_state(str(self.root), scope=ef.scope(str(self.root), str(self.root), str(self.ev)))
        statuses = [c for c in calls if "status" in c]
        self.assertGreaterEqual(len(statuses), 3)
        for c in calls:
            self.assertEqual(c[1], "--no-optional-locks", c)

    def test_dash_prefixed_file_and_commit_are_never_git_options(self):
        # A file named `-x` passes after `--` and is reported normally.
        self.write({"-x": "dash file\n"})
        self.assertEqual(self.states()["discovery"], ("unknown", "working-tree-dirty"))
        self.assertEqual(self.status()["discovery"]["changed_sample"], ["-x"])
        self.commit("dash file")
        self.assertEqual(self.states()["discovery"], ("stale", "inputs-changed"))
        self.assertEqual(self.status()["discovery"]["changed_sample"], ["-x"])

        # Non-hash source_commit values in index.json are rejected before calling git.
        for bad, expected_reason in (
            ("--help", "source-commit-missing"),
            ("HEAD", "source-commit-missing"),
            ("abc;rm", "source-commit-missing"),
            ("", "no-provenance"),
        ):
            index = json.loads((self.ev / "index.json").read_text())
            for entry in index["files"].values():
                if "source_commit" in entry:
                    entry["source_commit"] = bad
            (self.ev / "index.json").write_text(json.dumps(index))
            real, calls = subprocess.run, []

            def spy(args, *a, **kw):
                if args and args[0] == "git":
                    calls.append(list(args))
                return real(args, *a, **kw)

            with mock.patch("subprocess.run", spy):
                self.assertEqual(self.states()["discovery"], ("unknown", expected_reason), bad)
            if bad:
                self.assertFalse(any(bad in arg for c in calls for arg in c), (bad, calls))

        # A real short (12-char) and full (40-char) SHA both work normally.
        full_sha = git(self.root, "rev-parse", "HEAD").strip()
        for sha in (full_sha[:12], full_sha):
            index = json.loads((self.ev / "index.json").read_text())
            for entry in index["files"].values():
                if "source_commit" in entry:
                    entry["source_commit"] = sha
            (self.ev / "index.json").write_text(json.dumps(index))
            self.assertEqual(self.states()["discovery"], ("collected", None), sha)

    def test_ci_config_is_a_qa_input(self):
        self.write({".github/workflows/ci.yml": "on: push\n"})
        self.commit("ci")
        qa = self.status()["qa"]
        self.assertEqual((qa["status"], qa["reason"]), ("stale", "inputs-changed"))
        self.assertEqual(qa["changed_sample"], [".github/workflows/ci.yml"])

    def test_build_output_is_excluded_at_any_depth(self):
        self.write({"target/classes/A.class": "x\n", "web/node_modules/x/index.js": "x\n",
                    "web/dist/app.min.js": "x\n", "pkg/__pycache__/a.pyc": "x\n"})
        self.commit("build output")
        self.assertEqual(set(self.states().values()), {("collected", None)})

    def test_vendor_is_not_excluded(self):
        self.write({"vendor/lib/x.go": "package lib\n"})
        self.commit("vendored")
        self.assertEqual(self.states()["security"], ("stale", "inputs-changed"))

    def test_external_input_is_tracked_by_hash(self):
        entry = self.entries()["qa/coverage/coverage-map.json"]
        self.assertRegex(entry["external_inputs"]["inputs.coverage_report"], rf"^{JACOCO}@sha256:[0-9a-f]{{12}}$")
        self.assertNotIn("external_inputs", self.entries()["qa/test-inventory.json"])
        self.write({JACOCO: "<report changed/>\n"})  # under target/: invisible to the diff
        self.commit("new coverage")
        status = self.status()
        self.assertEqual((status["qa"]["status"], status["qa"]["reason"]), ("stale", "inputs-changed"))
        self.assertEqual(status["qa"]["changed_sample"], [JACOCO])
        self.assertEqual(status["discovery"]["status"], "collected")


class Subfolder(Repo):
    codebase = "service-a"

    def test_codebase_subfolder(self):
        self.assertEqual(set(self.states().values()), {("collected", None)})
        self.write({"service-b/src/b.py": "x\n"})
        self.commit("other service")
        self.assertEqual(set(self.states().values()), {("collected", None)})
        self.write({f"service-a/{JACOCO}": "<changed/>\n"})
        self.commit("coverage")
        states = self.states()
        self.assertEqual(states["qa"], ("stale", "inputs-changed"))
        self.assertEqual(states["discovery"], ("collected", None))
        self.write({"service-a/src/app.py": "print(3)\n"})
        self.commit("code")
        self.assertEqual(self.status()["discovery"]["changed_sample"], ["service-a/src/app.py"])


@unittest.skipUnless(HAS_GIT, "git not available")
class EvidenceOutsideTheRepo(unittest.TestCase):
    def test_freshness_is_computed_normally(self):
        base = Path(tempfile.mkdtemp(prefix="brownkit-fresh-out-"))
        try:
            repo, ev = base / "repo", base / "audit" / "evidence"
            repo.mkdir()
            git(repo, "init", "-q")
            git(repo, "config", "user.email", "t@example.invalid")
            git(repo, "config", "user.name", "t")
            (repo / "app.py").write_text("print(1)\n")
            git(repo, "add", "-A")
            git(repo, "commit", "-qm", "c")
            ev.mkdir(parents=True)
            (ev / "context.json").write_text(json.dumps({"project": {"codebase_path": str(repo)}}))
            for rel, text in EVIDENCE.items():
                (ev / rel).parent.mkdir(parents=True, exist_ok=True)
                (ev / rel).write_text(text)
            with contextlib.redirect_stdout(io.StringIO()):
                ei.main(["--command", "scan", "--evidence-dir", str(ev), "--now", NOW])
            files = et._files_on_disk(str(ev))
            entries = json.loads((ev / "index.json").read_text())["files"]
            self.assertEqual(ef.assess(str(ev), files, entries)["discovery"]["status"], "collected")
            (repo / "app.py").write_text("print(2)\n")
            git(repo, "commit", "-qam", "c2")
            self.assertEqual(ef.assess(str(ev), files, entries)["discovery"]["reason"], "inputs-changed")
        finally:
            shutil.rmtree(base, ignore_errors=True)


class Surfaces(Repo):
    def test_status_shows_the_count_and_five_sorted_paths(self):
        self.write({f"src/m{n}.py": "x\n" for n in (7, 3, 6, 1, 5, 2, 4)})
        self.commit("seven files")
        qa = self.status()["qa"]
        self.assertEqual(qa["changed_count"], 7)
        self.assertEqual(qa["changed_sample"], [f"src/m{n}.py" for n in range(1, 6)])
        text = self.status("text")
        self.assertRegex(text, rf"(?m)^qa +stale .*; inputs-changed: 7 files since {self.c0} "
                               r"\(m1\.py, m2\.py, m3\.py, m4\.py, m5\.py, … \+2\)$")

    def test_index_records_freshness_and_the_views_show_it(self):
        self.write({"src/app.py": "print(2)\n"})
        self.commit("change")
        summary = self.index("report")  # vouches for nothing in the source areas
        self.assertEqual(summary["freshness"]["discovery"], "stale")
        self.assertEqual(json.loads((self.ev / "index.json").read_text())["freshness"]["discovery"]["reason"],
                         "inputs-changed")
        index_md = (self.ev / "INDEX.md").read_text()
        self.assertIn("| stale (inputs-changed) |", index_md)
        self.assertRegex((self.ev / "discovery/README.md").read_text(),
                         r"Status: \*\*stale\*\* · inputs-changed: 1 file since [0-9a-f]{12} \(app\.py\) · ")
        self.assertIn("Status: **collected** · produced by /assess", (self.ev / "risk/README.md").read_text())

    def test_readme_shows_the_oldest_source_commit(self):
        self.write({"src/app.py": "print(2)\n"})
        c1 = self.commit("change")
        self.put({"discovery/signals/s1-packages.json": '{"packages": 2}',
                  "workflow.json": json.dumps({"phases": {"scan": {"artifacts": ["discovery/signals/s1-packages.json"]}}})})
        self.index("scan")
        entries = self.entries()
        self.assertEqual(entries["discovery/signals/s1-packages.json"]["source_commit"], c1)
        self.assertEqual(entries["security/signals/ss1-static.json"]["source_commit"], self.c0)
        readme = (self.ev / "security/README.md").read_text()
        self.assertIn(f"source commit `{self.c0}`", readme)
        self.commit("rescan")
        # discovery's only file is at c1 now
        self.assertIn(f"source commit `{c1}`", (self.ev / "discovery/README.md").read_text())
        self.assertEqual(self.status()["qa"]["source_commit"], self.c0)

    def test_oldest_commit_with_several(self):
        self.write({"src/app.py": "print(2)\n"})
        c1 = self.commit("change")
        self.put({"qa/test-inventory.json": '{"tests": 2}',
                  "workflow.json": json.dumps({"phases": {"scan": {"artifacts": ["qa/test-inventory.json"]}}})})
        self.index("scan")
        qa = json.loads((self.ev / "index.json").read_text())["freshness"]["qa"]
        self.assertEqual((qa["source_commit"], qa["source_commits"]), (self.c0, 2))
        self.assertIn(f"oldest source commit `{self.c0}` (of 2)", (self.ev / "qa/README.md").read_text())
        self.assertNotEqual(c1, self.c0)

    def test_same_second_commits_order_by_history(self):
        # Commit dates have one-second resolution; the ancestor must still be
        # the oldest. The later commit is chosen to sort first by hash, so
        # only the history can give the right answer.
        env = dict(os.environ, GIT_COMMITTER_DATE="2026-01-01T00:00:00Z", GIT_AUTHOR_DATE="2026-01-01T00:00:00Z")

        def commit(n):
            self.write({f"src/t{n}.py": "x\n"})
            subprocess.run(["git", "-C", str(self.root), "add", "-A"], check=True, env=env)
            subprocess.run(["git", "-C", str(self.root), "commit", "-qm", f"t{n}"], check=True, env=env)
            return git(self.root, "rev-parse", "HEAD").strip()[:12]

        first = commit(0)
        later = next(h for h in (commit(n) for n in range(1, 200)) if h < first)
        entries = {"qa/test-inventory.json": {"source_commit": later},
                   "qa/qa-risk-scores.json": {"source_commit": first}}
        fresh = ef.assess(str(self.ev), list(entries), entries)["qa"]
        self.assertEqual((fresh["source_commit"], fresh["source_commits"]), (first, 2))

    def test_gitattributes_advisories(self):
        (self.ev / ".gitattributes").write_text("* text=auto\n")
        warnings = self.index("report")["warnings"]
        self.assertEqual(len([w for w in warnings if ".gitattributes" in w]), 2)
        self.assertEqual((self.ev / ".gitattributes").read_text(), "* text=auto\n")  # never edited
        (self.ev / ".gitattributes").write_text(ei.GITATTRIBUTES)
        self.assertEqual(ef.gitattributes_advisories(str(self.ev)), [])

    def validate(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = ve.main(["--evidence-dir", str(self.ev), "--strict"])
        return code, json.loads(out.getvalue())

    def test_validator_criteria_and_exit_code_do_not_move(self):
        code, fresh = self.validate()
        self.assertEqual([a for a in fresh["advisories"] if a["kind"] == "freshness"], [])
        self.write({"src/app.py": "print(2)\n"})
        self.commit("change")
        (self.ev / ".gitattributes").write_text("* text=auto\n")
        stale_code, stale = self.validate()
        self.assertEqual(stale_code, code)
        self.assertEqual(stale["results"], fresh["results"])
        self.assertEqual({k: v for k, v in stale.items() if k != "advisories"},
                         {k: v for k, v in fresh.items() if k != "advisories"})
        areas = {a["area"]: a for a in stale["advisories"] if a["kind"] == "freshness"}
        self.assertEqual(sorted(areas), ["discovery", "qa", "security"])
        self.assertEqual(areas["qa"]["reason"], "inputs-changed")
        self.assertEqual(areas["qa"]["changed_sample"], ["src/app.py"])
        self.assertEqual(len([a for a in stale["advisories"] if a["kind"] == "gitattributes"]), 2)


class Excludes(unittest.TestCase):
    def test_vendor_and_bin_are_not_generated(self):
        self.assertNotIn("vendor/", el.GENERATED_EXCLUDES)
        self.assertNotIn("bin/", el.GENERATED_EXCLUDES)

    def test_client_globs_come_from_clients_yml(self):
        globs = ef.client_globs()
        self.assertIn(".github/prompts/brownkit.*.prompt.md", globs)
        self.assertIn(".claude/skills/*/SKILL.md", globs)
        self.assertIn(".agents/**", globs)
        self.assertFalse([g for g in globs if g.startswith(".github/workflows")])


if __name__ == "__main__":
    unittest.main()
