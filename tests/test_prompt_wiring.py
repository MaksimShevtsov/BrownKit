"""The command prompts call the evidence scripts the way the pipeline needs.

Every command starts from the `evidence-tree` map. Every writing command
ends by running `evidence-index` for its own phase, after `workflow.json`
is updated (the index reads that phase's artifact list). The read-only
commands (`enrich`, `gate`, `validate`) write nothing: they never run
`evidence-index` or a writing `evidence-decision` subcommand; `/gate` only
prints the `waive` command for the user.
"""
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "python"))

import evidence_lib as el  # noqa: E402

COMMANDS = {p.stem: p.read_text(encoding="utf-8") for p in sorted((ROOT / "commands").glob("*.md"))}
READ_ONLY = ("enrich", "gate", "validate")
SCRIPT_REF = re.compile(r"scripts/(bash|powershell)/([\w.-]+\.(?:sh|ps1))")
DECISION_CALL = re.compile(r"evidence-decision(?:\.sh|\.ps1)?`?\s+(\w[\w-]*)")


def flat(text):
    return " ".join(text.split())


def section(text, heading):
    start = text.index(heading)
    nxt = re.search(r"^# ", text[start + len(heading):], re.MULTILINE)
    return text[start:start + len(heading) + nxt.start()] if nxt else text[start:]


class PromptWiring(unittest.TestCase):
    def test_scan_checks_uncommitted_changes_before_scanning(self):
        scan = COMMANDS["scan"]
        body = scan[scan.index("# Role"):]   # past the helper list in the header comment
        self.assertLess(body.index("evidence-tree.sh --source-state"), body.index("# Part A"))
        text = flat(scan)
        self.assertIn("`--allow-dirty`", text)
        self.assertIn("Ask whether to continue (default: no)", text)
        self.assertIn("**No:** stop. Write nothing.", text)
        self.assertIn("scan: started on uncommitted changes at <commit> (<N> files); user chose to continue; "
                      "baseline is not reproducible from a commit", text)
        self.assertIn("scan: git status unavailable at <commit>", text)

    def test_eleven_commands(self):
        self.assertEqual(len(COMMANDS), 11)
        self.assertEqual(set(COMMANDS) - set(READ_ONLY), set(el.PHASES))

    def test_referenced_scripts_exist(self):
        for name, text in COMMANDS.items():
            for kind, script in SCRIPT_REF.findall(text):
                self.assertTrue((ROOT / "scripts" / kind / script).is_file(), f"{name}: scripts/{kind}/{script}")

    def first_precondition(self, name):
        pre = section(COMMANDS[name], "# Preconditions").split("\n\n", 1)[1]
        bullet = re.split(r"\n(?=- )", pre, maxsplit=1)[0]
        return " ".join(bullet.split())

    def test_writing_commands_start_from_the_tree(self):
        for name in el.PHASES:
            first = self.first_precondition(name)
            self.assertIn("scripts/bash/evidence-tree.sh --format text", first, name)
            self.assertIn("scripts/powershell/evidence-tree.ps1", first, name)
            self.assertNotIn("--status", first, name)

    def test_hook_commands_check_status_only(self):
        # enrich, gate and validate run before spec-kit steps: the status
        # lines are enough, and the full tree would only fill the context.
        for name in READ_ONLY:
            first = self.first_precondition(name)
            self.assertIn("scripts/bash/evidence-tree.sh --status --format text", first, name)
            self.assertIn("scripts/powershell/evidence-tree.ps1", first, name)
            self.assertIn("--area <name>", first, name)

    def test_one_script_prefix(self):
        # spec-kit rewrites `scripts/...` to the extension's installed folder
        # (.specify/extensions/brownkit/scripts/...) when it renders a
        # command, in the body and in the frontmatter `scripts:` block. A
        # `./.specify/scripts/` or `../../scripts/` path is left as written and
        # points at spec-kit's own scripts, where BrownKit's aren't.
        prefixes = set()
        for name, text in COMMANDS.items():
            for m in re.finditer(r"(\S*)scripts/(?:bash|powershell|python)/", text):
                prefixes.add(m.group(1).lstrip("`(\"'"))
        self.assertEqual(prefixes, {""})

    def test_writing_commands_index_their_own_phase_last(self):
        for phase in el.PHASES:
            text = COMMANDS[phase]
            calls = re.findall(r"evidence-index\.sh --command (\w+)", text)
            self.assertEqual(calls, [phase], phase)
            at = text.index(f"evidence-index.sh --command {phase}")
            if "## Update `workflow.json`" in text:
                self.assertGreater(at, text.index("## Update `workflow.json`"), phase)
            else:  # /init writes workflow.json in a numbered step
                self.assertGreater(at, text.index("Write `workflow.json`"), phase)
            self.assertNotIn("Summarize", text[text.rindex("\n#", 0, at):at], phase)

    def test_index_outputs_are_not_phase_artifacts(self):
        for phase in el.PHASES:
            if phase == "init":  # init lists no artifacts[]
                self.assertIn("they are not phase artifacts", flat(COMMANDS[phase]))
            else:
                self.assertIn("do not list its outputs in `artifacts[]`", flat(COMMANDS[phase]), phase)
        self.assertIn("or the run manifest", flat(COMMANDS["scaffold"]))

    def test_read_only_commands_never_write_evidence(self):
        for name in READ_ONLY:
            text = COMMANDS[name]
            self.assertNotIn("evidence-index", text, name)
            for sub in DECISION_CALL.findall(text):
                self.assertIn(sub, ("list", "waive"), f"{name}: evidence-decision {sub}")
        self.assertNotIn("evidence-decision", COMMANDS["enrich"])
        self.assertNotIn("evidence-decision", COMMANDS["validate"])

    def test_gate_prints_the_waiver_and_never_runs_it(self):
        gate = COMMANDS["gate"]
        for paragraph in re.split(r"\n(?=\d+\. )", gate):
            if re.search(r"evidence-decision\.sh\s+waive", paragraph):
                self.assertIn("never run", paragraph)
        self.assertRegex(gate, r"evidence-decision\.sh\s+waive")
        self.assertIn("--kind gate-waiver", gate)
        self.assertIn("verdict_line", section(gate, "# Phase 3"))

    def test_freshness_notes(self):
        for name in ("gate", "validate"):
            self.assertIn("evidence-tree.sh --status", re.sub(r"\s+", " ", COMMANDS[name]), name)
            self.assertIn("Freshness", COMMANDS[name], name)

    def test_assess_imports_and_applies_decisions(self):
        text = re.sub(r"\s+", " ", COMMANDS["assess"])
        self.assertIn("evidence-decision.sh import-fp-review --file <path>", text)
        self.assertIn("evidence-decision.sh list --state active", text)
        self.assertLess(text.index("import-fp-review"), text.index("list --state active"))
        for status in ("false_positive", "mitigated_elsewhere", "accepted_risk"):
            self.assertIn(f"`{status}`", text)

    def test_generate_lists_the_generated_excludes(self):
        text = COMMANDS["generate"]
        line = text[text.index("Exclude vendored dependencies"):]
        line = line[:line.index("\n\n")]
        self.assertEqual(re.findall(r"`([^`]+)`", line)[:-1], list(el.GENERATED_EXCLUDES))

    def artifacts_bullet(self, name):
        text = section(COMMANDS[name], "# Final steps" if name != "scaffold" else "# Phase 5")
        start = text.index("## Update `workflow.json`")
        lines = [l for l in text[start:].split("\n\n", 2)[1].splitlines()]
        bullets = re.split(r"\n(?=- )", "\n".join(lines))
        return flat([b for b in bullets if "artifacts[]" in b and "evidence-index" not in b][0])

    def test_finish_and_scaffold_list_every_file_they_write(self):
        # evidence-index vouches only for listed files: a file left out
        # reads no-provenance after a clean run.
        finish = self.artifacts_bullet("finish")
        for path in ("acceptance-check.md", "`README.md`", "manifest.json", "generate/handoff/"):
            self.assertIn(path, finish)
        self.assertIn("every file this phase wrote", finish)
        scaffold = self.artifacts_bullet("scaffold")
        self.assertIn("evidence/scaffold/run-manifest.json", scaffold)
        self.assertIn("written", scaffold)

    def test_d7_asks_for_plain_l1_lines(self):
        # The gate accepts heading-style L1 lines too, but plain
        # `BC-NNN: Name` lines are what the template shows and what every
        # reader of domain-model.md has always expected.
        d7 = flat(section(COMMANDS["discover"], "# D7"))
        self.assertIn("plain `BC-NNN: Name` line", d7)

    def test_finish_links_index_and_fills_navigation(self):
        text = re.sub(r"\s+", " ", COMMANDS["finish"])
        self.assertIn("links to `INDEX.md`", text)
        self.assertIn("listed under `navigation`", text)
        self.assertIn("never under `phases.*.artifacts`", text)


if __name__ == "__main__":
    unittest.main()
