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
# - scan_scope: library shared by the scan helpers; no CLI.
NO_SHIMS = {"check_prompt_refs", "evidence_lib", "evidence_freshness", "scan_scope"}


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

    def test_powershell_shims_find_python_the_same_way(self):
        # Not run under PowerShell here: these check the text. The shims are
        # identical apart from the script name, try python3, then the
        # Windows launcher `py -3`, then python, each with a version check
        # (Microsoft Store stubs run nothing), and fail with a clear message.
        # Nested Join-Path keeps them working on Windows PowerShell 5.1.
        bodies = set()
        for ps in sorted((SCRIPTS / "powershell").glob("*.ps1")):
            text = ps.read_text(encoding="utf-8")
            text.encode("ascii")
            bodies.add(text.replace(ps.stem.replace("-", "_") + ".py", "X.py"))
            order = [text.index(c) for c in ("@('python3')", "@('py', '-3')", "@('python')")]
            self.assertEqual(order, sorted(order), ps.name)
            self.assertIn("sys.version_info >= (3, 9)", text, ps.name)
            self.assertIn("exit 127", text, ps.name)
            self.assertIn("Python 3.9 or later", text, ps.name)
            self.assertNotRegex(text, r"Join-Path \$PSScriptRoot '\.\.' '", ps.name)
        self.assertEqual(len(bodies), 1)

    def test_bash_shims_keep_lf_endings(self):
        # With CRLF the shebang reads `bash\r`. The repo's .gitattributes is
        # installed with the extension, so it covers the installed shims too.
        lines = (ROOT / ".gitattributes").read_text(encoding="utf-8").splitlines()
        self.assertIn("*.sh text eol=lf", lines)
        for sh in (SCRIPTS / "bash").glob("*.sh"):
            self.assertNotIn(b"\r", sh.read_bytes(), sh.name)

    @unittest.skipIf(os.name == "nt", "POSIX file modes")
    def test_bash_shims_are_executable(self):
        for sh in (SCRIPTS / "bash").glob("*.sh"):
            self.assertTrue(os.access(sh, os.X_OK), sh.name)


if __name__ == "__main__":
    unittest.main()
