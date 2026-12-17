"""Every helper script ships with a bash and a PowerShell shim.

Commands reference scripts through spec-kit's `scripts: { sh, ps }`
convention, so a Python script without both shims is unreachable from one
of the two shells.
"""
import os
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"

# Python files that are not user-facing scripts:
# - check_prompt_refs: a repo maintenance tool, documented as "Python only".
# - evidence_lib, evidence_freshness: libraries imported by the evidence-*
#   scripts; no CLI.
NO_SHIMS = {"check_prompt_refs", "evidence_lib", "evidence_freshness"}


def python_scripts():
    return sorted(p.stem for p in (SCRIPTS / "python").glob("*.py") if not p.stem.startswith("_"))


class ShimParity(unittest.TestCase):
    def test_exceptions_exist(self):
        self.assertLessEqual(NO_SHIMS, set(python_scripts()))

    def test_every_script_has_both_shims_forwarding_all_arguments(self):
        for stem in python_scripts():
            if stem in NO_SHIMS:
                continue
            kebab = stem.replace("_", "-")
            sh = SCRIPTS / "bash" / f"{kebab}.sh"
            ps = SCRIPTS / "powershell" / f"{kebab}.ps1"
            self.assertTrue(sh.is_file(), f"missing {sh.relative_to(ROOT)}")
            self.assertTrue(ps.is_file(), f"missing {ps.relative_to(ROOT)}")
            sh_text = sh.read_text(encoding="utf-8")
            self.assertIn(f'/../python/{stem}.py" "$@"', sh_text, sh.name)
            self.assertTrue(sh_text.startswith("#!/usr/bin/env bash"), sh.name)
            ps_text = ps.read_text(encoding="utf-8")
            self.assertIn(f"'{stem}.py'", ps_text, ps.name)
            self.assertIn("@args", ps_text, ps.name)
            self.assertIn("exit $LASTEXITCODE", ps_text, ps.name)

    def test_no_orphan_shims(self):
        stems = set(python_scripts())
        for shim in list((SCRIPTS / "bash").glob("*.sh")) + list((SCRIPTS / "powershell").glob("*.ps1")):
            self.assertIn(shim.stem.replace("-", "_"), stems, f"{shim.name} has no Python script")

    @unittest.skipIf(os.name == "nt", "POSIX file modes")
    def test_bash_shims_are_executable(self):
        for sh in (SCRIPTS / "bash").glob("*.sh"):
            self.assertTrue(os.access(sh, os.X_OK), sh.name)


if __name__ == "__main__":
    unittest.main()
