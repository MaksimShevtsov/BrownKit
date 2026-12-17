import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def read(rel):
    return (ROOT / rel).read_text(encoding="utf-8")


class VersionConsistency(unittest.TestCase):
    def test_extension_version_is_1_3_1(self):
        self.assertRegex(read("extension.yml"), r'version:\s*"1\.3\.1"')

    def test_changelog_has_1_3_1_section(self):
        changelog = read("CHANGELOG.md")
        self.assertIn("## [1.3.1]", changelog)
        self.assertNotIn("## [Unreleased]", changelog)

    def test_readme_install_pins_1_3_1(self):
        readme = read("README.md")
        self.assertIn("v1.3.1.zip", readme)
        self.assertIn("(e.g. `v1.3.1`)", readme)


class CommandRegistration(unittest.TestCase):
    def test_extension_declares_eleven_commands(self):
        self.assertEqual(read("extension.yml").count("- name: \"speckit.brownkit."), 11)

    def test_every_declared_command_file_exists(self):
        for name in re.findall(r'file:\s*"(commands/[^"]+)"', read("extension.yml")):
            self.assertTrue((ROOT / name).is_file(), f"{name} missing")


class ReadmeAccuracy(unittest.TestCase):
    def setUp(self):
        self.readme = read("README.md")

    def test_pipeline_includes_scaffold(self):
        self.assertIn("scaffold", self.readme.split("## Pipeline")[1][:400])

    def test_hook_count_claim_matches_manifest(self):
        declared = read("extension.yml").count("optional: true")
        self.assertEqual(declared, 5)
        self.assertNotIn("Three read-only commands", self.readme)

    def test_evidence_layout_lists_scaffold(self):
        self.assertIn("scaffold/", self.readme)

    def test_install_documents_confirmation_prompt(self):
        install = self.readme.split("## Install")[1].split("## ")[0]
        self.assertIn("Continue? [y/N]", install)

    def test_before_you_run_covers_secret_access_controls(self):
        section = self.readme.split("## Before you run: keep secrets away from the agent")[1].split("## ")[0]
        self.assertIn(".claude/settings.json", section)
        for pat in ("Read(**/.env)", "Read(**/.env.*)", "Read(**/.envrc)"):
            self.assertIn(pat, section)
        self.assertIn("Bash", section)
        self.assertIn(".github/hooks/", section)
        self.assertIn("https://github.com/MaksimShevtsov/BrownKit/tree/main/docs/examples/agent-hooks", section)


class ExtensionManifest(unittest.TestCase):
    def test_requires_tools_declares_python_and_git(self):
        requires = read("extension.yml").split("requires:", 1)[1].split("provides:", 1)[0]
        self.assertRegex(requires, r'(?s)tools:.*name:\s*"python".*version:\s*">=3\.9".*required:\s*true')
        self.assertRegex(requires, r'(?s)tools:.*name:\s*"git".*required:\s*false')


class PhaseDocs(unittest.TestCase):
    def test_scaffold_phase_doc_exists(self):
        self.assertTrue((ROOT / "docs/phases/scaffold.md").is_file())

    def test_generate_phase_doc_no_longer_claims_skills(self):
        """Specific markers, not the bare word 'client' -- the phase doc may
        legitimately mention downstream AI tooling."""
        text = read("docs/phases/generate.md").lower()
        for banned in (".agents/skills", "subagent.md", "subagent", "clients.yml",
                       "client-integrations"):
            self.assertNotIn(banned, text)

    def test_methodology_map_has_scaffold_row(self):
        self.assertIn("/scaffold", read("docs/methodology.md"))


class ScriptsDoc(unittest.TestCase):
    def test_index_lists_check_prompt_refs(self):
        self.assertIn("check-prompt-refs", read("scripts/README.md"))


if __name__ == "__main__":
    unittest.main()
