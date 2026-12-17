"""evidence-tree: a read-only map of an evidence folder.

Fixtures are v1.2.0-shaped evidence folders (no navigation files), built in
a temp dir per test.
"""
import contextlib
import hashlib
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

import evidence_lib as el  # noqa: E402
import evidence_tree as et  # noqa: E402

DOMAIN_MODEL = """# A heading that is not the registry description

## BC-001: Payments

Body text that must never show up in an outline.

```
# a comment inside a code fence, not a heading
```

### Security Context
"""

FILES = {
    "context.json": {"project": {"name": "x"}},
    "workflow.json": {"phases": {"scan": {"status": "completed"}}, "notes": [1, 2, 3]},
    ".gitignore": "!.gitkeep\n",
    "discovery/candidates.md": "# Candidates\n",
    "discovery/domain-model.md": DOMAIN_MODEL,
    "discovery/signals/s1-packages.json": [{"a": 1}, {"b": 2}],
    "security/threats/BC-001.json": {"threats": []},
    "security/vulnerabilities/.gitkeep": "",
    "generate/handoff/team-a/README.md": "# Team A\n",
    "generate/handoff/shared/infrastructure.md": "# Infra\n",
}


def build(evidence: Path, files=FILES):
    for rel, content in files.items():
        path = evidence / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, str):
            path.write_text(content, encoding="utf-8")
        else:
            path.write_text(json.dumps(content), encoding="utf-8")


def run(*argv):
    """(exit code, stdout) of evidence-tree's main()."""
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = et.main(list(argv))
    return code, out.getvalue()


def run_json(*argv):
    code, out = run(*argv)
    return code, json.loads(out)


def snapshot(root: Path):
    """Every dir and every file's bytes hash under `root`."""
    state = {}
    for dirpath, dirnames, files in os.walk(root):
        rel = os.path.relpath(dirpath, root)
        state[rel + "/"] = None
        for name in files:
            data = (Path(dirpath) / name).read_bytes()
            state[os.path.join(rel, name)] = hashlib.sha256(data).hexdigest()
    return state


def rows(tree, area=None):
    out = {}
    for a in tree["areas"]:
        if area is None or a["area"] == area:
            for r in a["files"]:
                out[r["path"]] = r
    return out


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="brownkit-tree-"))
        self.ev = self.tmp / "evidence"
        build(self.ev)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)


class TreeMode(Base):
    def test_v120_shaped_folder_renders(self):
        code, tree = run_json("--evidence-dir", str(self.ev))
        self.assertEqual(code, 0)
        self.assertTrue(tree["initialized"])
        self.assertEqual([a["area"] for a in tree["areas"]], ["root", *el.AREAS])
        r = rows(tree)
        for rel in ("context.json", "workflow.json", "discovery/domain-model.md",
                    "discovery/signals/s1-packages.json", "security/threats/BC-001.json"):
            self.assertEqual(r[rel]["state"], "collected", rel)

    def test_missing_registered_artifacts_are_not_collected(self):
        _, tree = run_json("--evidence-dir", str(self.ev))
        r = rows(tree)
        self.assertEqual(r["discovery/l1-capabilities.md"]["state"], "not-collected")
        self.assertEqual(r["discovery/l1-capabilities.md"]["hint"], "run /discover")
        self.assertEqual(r["discovery/signals/s2-schema.json"]["hint"], "run /scan; when db_schema_analysis")
        # an /assess output conditioned on assess doesn't repeat itself
        self.assertEqual(r["security/risk-scores.json"]["hint"], "run /assess")
        # a wildcard artifact with no file on disk is reported once, as its pattern
        self.assertEqual(r["generate/spec-seeds/BC-*-spec-seed.md"]["state"], "not-collected")
        # optional artifacts are never reported missing
        self.assertNotIn("discovery/dependency-graph.mmd", r)

    def test_extra_file_is_unregistered(self):
        (self.ev / "discovery" / "notes.txt").write_text("x")
        (self.ev / "stray.json").write_text("{}")
        _, tree = run_json("--evidence-dir", str(self.ev))
        self.assertEqual(rows(tree, "discovery")["discovery/notes.txt"]["state"], "unregistered")
        self.assertEqual(rows(tree, "root")["stray.json"]["state"], "unregistered")

    def test_gitkeep_placeholders_are_not_listed(self):
        _, tree = run_json("--evidence-dir", str(self.ev))
        self.assertFalse([p for p in rows(tree) if p.endswith(".gitkeep")])

    def test_descriptions_come_from_the_registry_only(self):
        _, tree = run_json("--evidence-dir", str(self.ev))
        r = rows(tree)["discovery/domain-model.md"]
        want = el.lookup("discovery/domain-model.md")[0].description
        self.assertEqual(r["description"], want)
        self.assertNotIn("A heading that is not the registry description", json.dumps(tree))

    def test_handoff_teams_and_shared(self):
        (self.ev / "generate/handoff/shared/README.md").write_text("x")
        _, tree = run_json("--evidence-dir", str(self.ev))
        r = rows(tree, "generate")
        self.assertEqual(r["generate/handoff/team-a/README.md"]["state"], "collected")
        self.assertEqual(r["generate/handoff/team-a/open-questions.md"]["state"], "not-collected")
        self.assertEqual(r["generate/handoff/shared/infrastructure.md"]["state"], "collected")
        self.assertEqual(r["generate/handoff/shared/README.md"]["state"], "unregistered")
        # `shared` is never treated as a team
        self.assertFalse([p for p in r if p.startswith("generate/handoff/shared/")
                          and r[p]["state"] == "not-collected"])

    def test_no_team_yet_reports_the_bundle_entry_once(self):
        shutil.rmtree(self.ev / "generate" / "handoff" / "team-a")
        _, tree = run_json("--evidence-dir", str(self.ev))
        team_rows = [p for p in rows(tree, "generate") if "{team}" in p]
        self.assertEqual(team_rows, ["generate/handoff/{team}/README.md"])

    def test_area_filter(self):
        _, tree = run_json("--evidence-dir", str(self.ev), "--area", "security")
        self.assertEqual([a["area"] for a in tree["areas"]], ["security"])

    def test_depth_folds_deeper_paths(self):
        _, tree = run_json("--evidence-dir", str(self.ev), "--area", "discovery", "--depth", "2")
        r = rows(tree)
        self.assertIn("discovery/signals/", r)
        self.assertEqual(r["discovery/signals/"]["state"], "folded")
        self.assertEqual(r["discovery/signals/"]["counts"]["collected"], 1)
        self.assertFalse([p for p in r if p.count("/") > 1 and not p.endswith("/")])

    def test_absolute_and_relative_evidence_dir_agree(self):
        _, absolute = run_json("--evidence-dir", str(self.ev.resolve()))
        cwd = os.getcwd()
        try:
            os.chdir(self.tmp)
            _, relative = run_json("--evidence-dir", "evidence")
            _, dotted = run_json("--evidence-dir", "./evidence/")
        finally:
            os.chdir(cwd)
        self.assertEqual(absolute, relative)
        self.assertEqual(absolute, dotted)

    def test_text_format_is_one_line_per_row(self):
        code, text = run("--evidence-dir", str(self.ev), "--format", "text")
        self.assertEqual(code, 0)
        self.assertIn("discovery/  ", text)
        self.assertRegex(text, r"discovery/l1-capabilities\.md +not-collected \(run /discover\)")
        self.assertRegex(text, r"discovery/domain-model\.md +Consolidated domain model.*\[read first 1\]")


class OutputShape(Base):
    def test_every_json_payload_is_versioned(self):
        (self.tmp / "empty").mkdir()
        for argv in (["--evidence-dir", str(self.ev)],
                     ["--evidence-dir", str(self.ev), "--status"],
                     ["--evidence-dir", str(self.ev), "--outline", "workflow.json"],
                     ["--evidence-dir", str(self.ev), "--outline", "missing.md"],
                     ["--evidence-dir", str(self.tmp / "nope")],
                     ["--evidence-dir", str(self.tmp / "empty")]):
            _, out = run_json(*argv)
            self.assertEqual(next(iter(out)), "v", argv)
            self.assertEqual(out["v"], 1, argv)


class StatusMode(Base):
    def test_per_area_status_and_counts(self):
        _, status = run_json("--evidence-dir", str(self.ev), "--status")
        by_area = {a["area"]: a for a in status["areas"]}
        # The fixture isn't in a git repository: collected evidence can't be
        # checked against the code, so its freshness is unknown.
        self.assertEqual(by_area["discovery"]["status"], "unknown")
        self.assertEqual(by_area["discovery"]["reason"], "not-a-git-repo")
        self.assertEqual(by_area["discovery"]["counts"]["collected"], 3)
        self.assertEqual(by_area["reports"]["status"], "not-collected")
        self.assertEqual(by_area["reports"]["counts"]["collected"], 0)
        self.assertNotIn("reason", by_area["reports"])
        self.assertEqual(by_area["root"]["status"], "collected")  # the root has no freshness
        self.assertNotIn("files", by_area["discovery"])


class OutlineMode(Base):
    def test_markdown_headings_only(self):
        _, out = run_json("--evidence-dir", str(self.ev), "--outline", "discovery/domain-model.md")
        (f,) = out["outline"]
        self.assertEqual(f["kind"], "markdown")
        self.assertEqual([(h["level"], h["text"]) for h in f["headings"]], [
            (1, "A heading that is not the registry description"),
            (2, "BC-001: Payments"),
            (3, "Security Context"),
        ])
        self.assertNotIn("Body text", json.dumps(out))
        self.assertNotIn("code fence", json.dumps(out))

    def test_json_keys_and_lengths(self):
        _, out = run_json("--evidence-dir", str(self.ev), "--outline", "workflow.json")
        (f,) = out["outline"]
        self.assertEqual(f["keys"], [
            {"key": "phases", "type": "object", "keys": 1},
            {"key": "notes", "type": "array", "length": 3},
        ])
        _, out = run_json("--evidence-dir", str(self.ev), "--outline", "discovery/signals/s1-packages.json")
        self.assertEqual(out["outline"][0]["top"], {"type": "array", "length": 2})
        self.assertNotIn('"a"', json.dumps(out))

    def test_closing_hashes_need_whitespace(self):
        (self.ev / "discovery/candidates.md").write_text("## Notes on C#\n### Title ###\n")
        _, out = run_json("--evidence-dir", str(self.ev), "--outline", "discovery/candidates.md")
        self.assertEqual([h["text"] for h in out["outline"][0]["headings"]], ["Notes on C#", "Title"])

    def test_utf8_bom_is_ignored(self):
        bom = b"\xef\xbb\xbf"
        (self.ev / "workflow.json").write_bytes(bom + b'{"phases": {}}')
        (self.ev / "discovery/candidates.md").write_bytes(bom + b"# First line\n")
        _, out = run_json("--evidence-dir", str(self.ev), "--outline", "workflow.json")
        self.assertEqual(out["outline"][0]["keys"], [{"key": "phases", "type": "object", "keys": 0}])
        _, out = run_json("--evidence-dir", str(self.ev), "--outline", "discovery/candidates.md")
        self.assertEqual(out["outline"][0]["headings"], [{"level": 1, "text": "First line"}])

    def test_non_ascii_heading_renders_on_a_legacy_console(self):
        # A cp1251 console can't encode these characters; the tool must
        # still print them (as UTF-8) instead of raising.
        (self.ev / "discovery/candidates.md").write_text("# Платежи → 支付\n", encoding="utf-8")
        env = dict(os.environ, PYTHONIOENCODING="cp1251")
        proc = subprocess.run(
            [sys.executable, str(ROOT / "scripts/python/evidence_tree.py"), "--evidence-dir", str(self.ev),
             "--outline", "discovery/candidates.md", "--format", "text"],
            capture_output=True, env=env, check=False)
        self.assertEqual(proc.returncode, 0, proc.stderr.decode("utf-8", "replace"))
        self.assertIn("# Платежи → 支付", proc.stdout.decode("utf-8"))

    def test_invalid_json_is_reported_not_raised(self):
        (self.ev / "security/threats/BC-001.json").write_text("{nope")
        code, out = run_json("--evidence-dir", str(self.ev), "--outline", "security/threats/BC-001.json")
        self.assertEqual(code, 0)
        self.assertIn("invalid JSON", out["outline"][0]["error"])

    def test_area_outline(self):
        _, out = run_json("--evidence-dir", str(self.ev), "--outline", "discovery")
        self.assertEqual([f["path"] for f in out["outline"]], [
            "discovery/candidates.md", "discovery/domain-model.md", "discovery/signals/s1-packages.json"])

    def test_path_spellings(self):
        cwd = os.getcwd()
        try:
            os.chdir(self.tmp)
            for target in ("discovery/domain-model.md", "evidence/discovery/domain-model.md",
                           "discovery\\domain-model.md",
                           str(self.ev.resolve() / "discovery" / "domain-model.md")):
                code, out = run_json("--evidence-dir", "evidence", "--outline", target)
                self.assertEqual(code, 0, target)
                self.assertEqual(out["outline"][0]["path"], "discovery/domain-model.md", target)
        finally:
            os.chdir(cwd)

    def test_unknown_or_outside_path_exits_2(self):
        (self.tmp / "outside.md").write_text("# x\n")
        for target in ("discovery/missing.md", "../outside.md", str(self.tmp / "outside.md")):
            code, out = run_json("--evidence-dir", str(self.ev), "--outline", target)
            self.assertEqual(code, 2, target)
            self.assertIn("error", out)


class WritesNothing(Base):
    def test_no_mode_changes_the_folder(self):
        (self.ev / "discovery" / "notes.txt").write_text("x")
        before = snapshot(self.tmp)
        for argv in ([], ["--format", "text"], ["--status"], ["--status", "--format", "text"],
                     ["--depth", "1"], ["--area", "generate"], ["--outline", "discovery"],
                     ["--outline", "workflow.json", "--format", "text"]):
            run("--evidence-dir", str(self.ev), *argv)
        self.assertEqual(snapshot(self.tmp), before)


class NotInitialized(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="brownkit-tree-"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def check(self, evidence: Path):
        before = snapshot(self.tmp)
        for extra in ([], ["--status"], ["--outline", "discovery"]):
            code, out = run_json("--evidence-dir", str(evidence), *extra)
            self.assertEqual(code, 0)
            self.assertIs(out["initialized"], False)
            code, text = run("--evidence-dir", str(evidence), "--format", "text", *extra)
            self.assertEqual(code, 0)
            self.assertEqual(text, "not initialized (run /speckit.brownkit.init)\n")
        self.assertEqual(snapshot(self.tmp), before)

    def test_missing_folder(self):
        self.check(self.tmp / "evidence")
        self.assertFalse((self.tmp / "evidence").exists())

    def test_empty_folder(self):
        (self.tmp / "evidence" / "discovery").mkdir(parents=True)
        self.check(self.tmp / "evidence")


@unittest.skipUnless(shutil.which("bash"), "bash not available")
class BashShim(Base):
    def test_shim_forwards_arguments(self):
        proc = subprocess.run(
            ["bash", str(ROOT / "scripts" / "bash" / "evidence-tree.sh"),
             "--evidence-dir", str(self.ev), "--status", "--format", "text"],
            capture_output=True, text=True, check=False)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertRegex(proc.stdout, r"(?m)^discovery +unknown .*; not-a-git-repo$")


def _git(cwd, *args):
    return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, check=True).stdout


@unittest.skipUnless(shutil.which("git"), "git not available")
class SourceStateMode(unittest.TestCase):
    """`--source-state`: uncommitted changes in the analyzed code, with
    BrownKit's own files left out, as index.json's source_dirty."""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="brownkit-source-")).resolve()
        self.ev = self.root / "evidence"
        self.write("src/app.py", "print(1)\n")
        self.write("evidence/context.json", json.dumps({"project": {"codebase_path": "./"},
                                                        "evidence_dir": "evidence"}))
        self.write("evidence/workflow.json", json.dumps({"phases": {}}))
        _git(self.root, "init", "-q")
        _git(self.root, "config", "user.email", "t@example.invalid")
        _git(self.root, "config", "user.name", "t")
        _git(self.root, "add", "-A")
        _git(self.root, "commit", "-q", "-m", "init")

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def write(self, rel, text):
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def run_cli(self, *extra):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = et.main(["--evidence-dir", str(self.ev), "--source-state", *extra])
        self.assertEqual(code, 0)
        return out.getvalue()

    def state(self):
        return json.loads(self.run_cli())

    def index_source(self):
        import evidence_index as ei
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = ei.main(["--command", "report", "--evidence-dir", str(self.ev), "--now", "2026-12-17T00:00:00Z"])
        self.assertEqual(code, 0)
        return json.loads(out.getvalue())["source"]

    def test_clean(self):
        payload = self.state()
        self.assertTrue(payload["initialized"])
        self.assertEqual(payload["source"]["dirty"], False)
        self.assertEqual(payload["source"]["files"], [])
        self.assertEqual(payload["source"]["commit"], _git(self.root, "rev-parse", "HEAD").strip()[:12])
        self.assertIn("no uncommitted changes", self.run_cli("--format", "text"))

    def test_modified_and_untracked_source_files(self):
        self.write("src/app.py", "print(2)\n")
        self.write("src/new.py", "x = 1\n")
        source = self.state()["source"]
        self.assertEqual((source["dirty"], source["file_count"]), (True, 2))
        self.assertEqual(source["files"], ["src/app.py", "src/new.py"])
        text = self.run_cli("--format", "text")
        self.assertIn("2 file(s) with uncommitted changes", text)
        self.assertIn("  src/app.py", text)

    def test_brownkit_files_never_count(self):
        self.write("evidence/discovery/candidates.md", "# Candidates\n")
        self.write("evidence/workflow.json", json.dumps({"phases": {"init": {}}}))
        self.write(".specify/extensions/brownkit/x.md", "x\n")
        self.write("specs/001-feature/spec.md", "x\n")
        self.assertEqual(self.state()["source"]["dirty"], False)

    def test_file_list_is_capped(self):
        for i in range(25):
            self.write(f"src/m{i:02d}.py", "x\n")
        source = self.state()["source"]
        self.assertEqual((source["file_count"], len(source["files"])), (25, 20))
        self.assertIn("... and 5 more", self.run_cli("--format", "text"))

    def test_outside_git(self):
        shutil.rmtree(self.root / ".git")
        source = self.state()["source"]
        self.assertEqual((source["commit"], source["dirty"]), ("none", False))
        self.assertIn("not in a git work tree", self.run_cli("--format", "text"))

    def test_before_init(self):
        # No evidence folder yet: its default path still locates the project.
        _git(self.root, "rm", "-rq", "evidence")
        _git(self.root, "commit", "-q", "-m", "no evidence")
        self.write("src/app.py", "print(3)\n")
        payload = self.state()
        self.assertFalse(payload["initialized"])
        self.assertEqual(payload["source"]["files"], ["src/app.py"])

    def test_same_answer_as_evidence_index(self):
        import evidence_freshness as ef
        self.write("src/app.py", "print(4)\n")
        codebase, _, root = el.context_paths(str(self.ev))
        recorded = el.source_state(codebase, exclude=[str(self.ev)], scope=ef.scope(codebase, root, str(self.ev)))
        source = self.state()["source"]
        self.assertEqual((source["commit"], source["dirty"]), (recorded["commit"], recorded["dirty"]))

    def test_speckit_commands_excluded_not_whole_agent_folders(self):
        # Uncommitted spec-kit command files in top-level dot-folders are excluded.
        commands = (
            ".claude/commands/speckit.plan.md",
            ".github/prompts/speckit.brownkit.scan.prompt.md",
            ".github/agents/speckit.specify.agent.md",
            ".gemini/commands/speckit.plan.toml",
        )
        for rel in commands:
            self.write(rel, "command\n")
        source = self.state()["source"]
        self.assertIs(source["dirty"], False)
        self.assertEqual(source["files"], [])
        self.assertIs(self.index_source()["dirty"], False)

        # Modified tracked spec-kit command files are excluded too.
        _git(self.root, "add", "-A")
        _git(self.root, "commit", "-q", "-m", "speckit commands")
        self.write(".claude/commands/speckit.plan.md", "updated plan\n")
        self.write(".github/prompts/speckit.brownkit.scan.prompt.md", "updated scan\n")
        source = self.state()["source"]
        self.assertIs(source["dirty"], False)
        self.assertEqual(source["files"], [])
        self.assertIs(self.index_source()["dirty"], False)

        _git(self.root, "add", "-A")
        _git(self.root, "commit", "-q", "-m", "clean")

        # Whole agent folders and non-dot-folder `speckit.*` files still count.
        for rel in (
            ".claude/settings.json",
            ".github/hooks/x.json",
            "src/speckit.py",
            "src/.hidden/speckit.py",
            ".claude/speckit.dir/nested.txt",
        ):
            self.write(rel, "x\n")
            source = self.state()["source"]
            self.assertIs(source["dirty"], True, rel)
            self.assertIs(self.index_source()["dirty"], True, rel)
            if rel == "src/speckit.py":
                self.assertEqual(source["files"], ["src/speckit.py"])
            (self.root / rel).unlink()
            self.assertIs(self.state()["source"]["dirty"], False, rel)

    def test_dirty_with_unavailable_file_list(self):
        import evidence_freshness as ef
        self.write("src/app.py", "print(5)\n")
        with mock.patch.object(ef, "uncommitted", return_value=[]):
            source = self.state()["source"]
            text = self.run_cli("--format", "text")
        self.assertIs(source["dirty"], True)
        self.assertEqual((source["file_count"], source["files"]), (0, []))
        self.assertIn("uncommitted changes (file list unavailable)", text)
        self.assertNotIn("0 file(s)", text)


if __name__ == "__main__":
    unittest.main()
