"""Packaging checks: the sample repo stays out of release archives and installs."""

import io
import shutil
import subprocess
import tarfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HAS_GIT = shutil.which("git") is not None and (ROOT / ".git").exists()


class PackagingTests(unittest.TestCase):
    @unittest.skipUnless(HAS_GIT, "git checkout not available")
    def test_git_archive_tar_and_zip_exclude_docs_examples(self):
        for fmt in ("tar", "zip"):
            proc = subprocess.run(
                ["git", "-C", str(ROOT), "archive", f"--format={fmt}", "--worktree-attributes", "HEAD"],
                capture_output=True, check=True,
            )
            if fmt == "tar":
                with tarfile.open(fileobj=io.BytesIO(proc.stdout)) as tf:
                    names = tf.getnames()
            else:
                with zipfile.ZipFile(io.BytesIO(proc.stdout)) as zf:
                    names = zf.namelist()
            norm = {name.rstrip("/") for name in names}
            self.assertFalse(
                any(p == "docs/examples" or p.startswith("docs/examples/") for p in norm),
                f"{fmt} archive unexpectedly included docs/examples",
            )
            for expected in ("extension.yml", "commands/scan.md", "scripts/python/detect_stack.py",
                             "docs/methodology.md"):
                self.assertIn(expected, norm, fmt)

    def test_extensionignore_excludes_docs_examples(self):
        raw = (ROOT / ".extensionignore").read_text(encoding="utf-8")
        entries = [
            line.strip() for line in raw.splitlines()
            if line.strip() and not line.strip().startswith("#")
        ]
        self.assertIn("docs/examples/", entries)


if __name__ == "__main__":
    unittest.main()
