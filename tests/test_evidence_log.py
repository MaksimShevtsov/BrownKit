"""The run log: log.jsonl is append-only history, log.md a rendering of it."""
import contextlib
import io
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "python"))

import evidence_index as ei  # noqa: E402
import evidence_tree as et  # noqa: E402

T1, T2, T3 = "2026-12-15T10:00:00Z", "2026-12-15T11:00:00Z", "2026-12-15T12:00:00Z"


class Log(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="brownkit-log-"))
        self.ev = self.root / "evidence"
        self.put({"context.json": "{}", "workflow.json": "{}", "discovery/candidates.md": "# C\n"})

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def put(self, files):
        for rel, text in files.items():
            path = self.ev / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")

    def index(self, now, command="scan"):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(ei.main(["--command", command, "--evidence-dir", str(self.ev), "--now", now]), 0)
        return json.loads(out.getvalue())

    def lines(self):
        return [json.loads(l) for l in (self.ev / "log.jsonl").read_text().splitlines() if l.strip()]

    def test_append_only(self):
        self.index(T1)
        first = (self.ev / "log.jsonl").read_bytes()
        self.put({"discovery/candidates.md": "# C\n\nchanged\n"})
        self.index(T2)
        second = (self.ev / "log.jsonl").read_bytes()
        self.assertTrue(second.startswith(first))
        self.assertEqual(len(self.lines()), 2)

    def test_baseline_on_the_first_run_only(self):
        self.index(T1)
        self.index(T2)
        self.assertEqual([e["baseline"] for e in self.lines()], [True, False])
        self.assertEqual(self.lines()[0]["counts"]["added"], 3)

    def test_unreadable_index_is_a_new_baseline(self):
        self.index(T1)
        (self.ev / "index.json").write_text("<<<<<<< ours\n")
        self.index(T2)
        self.assertIs(self.lines()[-1]["baseline"], True)

    def test_added_modified_removed(self):
        self.put({"discovery/analysis.md": "# A\n"})
        self.index(T1)
        self.put({"discovery/candidates.md": "# C\n\nmore\n", "discovery/coverage.md": "# Cov\n"})
        (self.ev / "discovery/analysis.md").unlink()
        self.index(T2)
        entry = self.lines()[-1]
        self.assertEqual(entry["changed"], {"added": ["discovery/coverage.md"],
                                            "modified": ["discovery/candidates.md"],
                                            "removed": ["discovery/analysis.md"]})
        self.assertEqual(entry["counts"], {"added": 1, "modified": 1, "removed": 1})

    def test_restamping_is_not_a_modification(self):
        self.index(T1, "scan")
        self.index(T2, "adopt")  # stamps candidates.md
        self.assertEqual(self.lines()[-1]["counts"]["modified"], 0)

    @unittest.skipUnless(shutil.which("git"), "git not available")
    def test_new_commit_alone_is_not_a_modification(self):
        def git(*args):
            subprocess.run(["git", "-C", str(self.root), *args], check=True, capture_output=True)
        git("init", "-q")
        git("config", "user.email", "t@example.invalid")
        git("config", "user.name", "t")
        (self.root / "app.py").write_text("1\n")
        git("add", "-A")
        git("commit", "-qm", "a")
        self.index(T1)
        (self.root / "app.py").write_text("2\n")
        git("commit", "-qam", "b")
        self.index(T2)  # /scan re-vouches for its files at the new commit
        self.assertEqual(self.lines()[-1]["counts"], {"added": 0, "modified": 0, "removed": 0})
        self.assertNotEqual(self.lines()[0]["source_commit"], self.lines()[-1]["source_commit"])

    def test_cap_of_50_with_exact_counts(self):
        self.index(T1)
        self.put({f"discovery/extra-{n:03d}.txt": "x" for n in range(60)})
        self.index(T2)
        entry = self.lines()[-1]
        self.assertEqual(entry["counts"]["added"], 60)
        self.assertEqual(len(entry["changed"]["added"]), 50)
        self.assertEqual(entry["changed"]["added"], sorted(entry["changed"]["added"]))
        self.assertEqual(entry["changed"]["added"][0], "discovery/extra-000.txt")

    def test_no_change_run_still_logs(self):
        self.index(T1)
        self.index(T2)
        entry = self.lines()[-1]
        self.assertEqual(entry["changed"], {"added": [], "modified": [], "removed": []})
        self.assertEqual(entry["counts"], {"added": 0, "modified": 0, "removed": 0})
        self.assertEqual((entry["ts"], entry["command"]), (T2, "scan"))

    def test_log_files_are_not_indexed_as_evidence(self):
        self.index(T1)
        self.index(T2)
        files = json.loads((self.ev / "index.json").read_text())["files"]
        self.assertNotIn("log.jsonl", files)
        self.assertNotIn("log.md", files)
        self.assertNotIn("log.jsonl", self.lines()[-1]["changed"]["added"])

    def test_missing_final_newline_is_repaired_without_rewriting(self):
        self.index(T1)
        path = self.ev / "log.jsonl"
        damaged = path.read_bytes().rstrip(b"\n")
        path.write_bytes(damaged)
        self.index(T2)
        data = path.read_bytes()
        self.assertTrue(data.startswith(damaged + b"\n"))
        self.assertEqual(len(self.lines()), 2)

    def test_render_is_deterministic_for_union_merged_lines(self):
        a = {"v": 1, "ts": T1, "command": "scan", "baseline": True, "counts": {}, "changed": {}}
        b = dict(a, ts=T2, command="discover", baseline=False)
        c = dict(a, ts=T2, command="report", baseline=False)  # same second as b, other branch
        lines = [json.dumps(x, sort_keys=True) for x in (a, b, c)]
        renders = []
        for order in ((0, 1, 2), (2, 1, 0), (1, 0, 2)):
            (self.ev / "log.jsonl").write_text("\n".join(lines[i] for i in order) + "\n")
            renders.append(ei.render_log(str(self.ev), "1.3.0")[1])
        self.assertEqual(renders[0], renders[1])
        self.assertEqual(renders[0], renders[2])
        rows = [l for l in renders[0].splitlines() if l.startswith("| 2026")]
        self.assertTrue(rows[0].startswith(f"| {T2} | report"))
        self.assertTrue(rows[-1].startswith(f"| {T1} (baseline) | scan"))

    def test_log_md_shows_the_newest_50(self):
        entries = [{"v": 1, "ts": f"2026-12-{1 + n // 24:02d}T{n % 24:02d}:00:00Z", "command": "scan",
                    "baseline": False, "counts": {"added": 0, "modified": 0, "removed": 0},
                    "changed": {"added": [], "modified": [], "removed": []}} for n in range(60)]
        (self.ev / "log.jsonl").write_text("".join(json.dumps(e) + "\n" for e in entries))
        text = ei.render_log(str(self.ev), "1.3.0")[1]
        rows = [l for l in text.splitlines() if l.startswith("| 2026")]
        self.assertEqual(len(rows), 50)
        self.assertIn(entries[-1]["ts"], rows[0])
        self.assertIn("the newest 50 of 60", text)
        self.assertIn("[log.jsonl](log.jsonl)", text)

    def test_unreadable_lines_are_skipped_and_reported(self):
        self.index(T1)
        with open(self.ev / "log.jsonl", "a") as fh:
            fh.write("not json\n")
        summary = self.index(T2)
        self.assertTrue([w for w in summary["warnings"] if "unreadable line" in w])
        self.assertIn("1 line(s) in `log.jsonl` could not be read", (self.ev / "log.md").read_text())

    def test_lines_match_the_schema(self):
        full = json.loads((ROOT / "docs/schemas/log-entry.schema.json").read_text())
        schema, defs = full["$defs"]["run"], full["$defs"]
        self.index(T1)
        self.put({"discovery/coverage.md": "# Cov\n"})
        self.index(T2, "discover")
        for entry in self.lines():
            self.assertEqual(set(entry), set(schema["required"]))
            self.assertIn(entry["command"], schema["properties"]["command"]["enum"])
            self.assertRegex(entry["ts"], defs["ts"]["pattern"])
            self.assertRegex(entry["source_commit"], defs["commit"]["pattern"])
            self.assertIsInstance(entry["source_dirty"], (bool, type(None)))
            self.assertIsInstance(entry["baseline"], bool)
            for key in ("changed", "counts", "problems"):
                self.assertEqual(set(entry[key]), set(schema["properties"][key]["required"]), key)
            for n in list(entry["counts"].values()) + list(entry["problems"].values()):
                self.assertIsInstance(n, int)

    def test_a_failed_run_leaves_no_log_line(self):
        self.index(T1)
        log_before = (self.ev / "log.jsonl").read_bytes()
        index_before = (self.ev / "index.json").read_bytes()
        self.put({"discovery/candidates.md": "# C\n\nchanged\n"})
        original = ei.render_capabilities
        try:
            def broken(*a, **k):
                raise RuntimeError("render failed")
            ei.render_capabilities = broken
            with self.assertRaises(RuntimeError), contextlib.redirect_stdout(io.StringIO()):
                ei.main(["--command", "scan", "--evidence-dir", str(self.ev), "--now", T2])
        finally:
            ei.render_capabilities = original
        self.assertEqual((self.ev / "log.jsonl").read_bytes(), log_before)
        self.assertEqual((self.ev / "index.json").read_bytes(), index_before)
        # The next good run logs the change exactly once.
        self.index(T3)
        self.assertEqual([e["counts"]["modified"] for e in self.lines()], [0, 1])

    def test_problems_are_counted(self):
        self.put({"reports/dev-report.md": "---\ntitle: Mine\n---\n# Dev\n"})
        summary = self.index(T1, "report")
        last = self.lines()[-1]
        self.assertEqual(last["problems"]["skipped"], len(summary["skipped"]))
        self.assertGreater(last["problems"]["skipped"], 0)
        self.assertEqual(last["problems"]["warnings"], len(summary["warnings"]))
        self.assertIn("skipped", (self.ev / "log.md").read_text())

    def test_read_only_tools_never_log(self):
        self.index(T1)
        before = (self.ev / "log.jsonl").read_bytes()
        with contextlib.redirect_stdout(io.StringIO()):
            et.main(["--evidence-dir", str(self.ev)])
            et.main(["--evidence-dir", str(self.ev), "--status"])
        self.assertEqual((self.ev / "log.jsonl").read_bytes(), before)

    def test_index_links_the_log(self):
        self.index(T1)
        self.assertIn("[log.md](log.md)", (self.ev / "INDEX.md").read_text())
        self.assertTrue((self.ev / "log.md").exists())


if __name__ == "__main__":
    unittest.main()
