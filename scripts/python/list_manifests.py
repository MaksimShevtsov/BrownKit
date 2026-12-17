#!/usr/bin/env python3
"""List package-manifest files for SS2 dependency-vulnerability analysis.

Emits JSON on stdout: { manifests: [{ language, path, size_bytes, sha1 }] }.
Uses the same detection catalog as detect_stack.py, kept separate so this
script runs without importing detect_stack. Which folders are read is
shared with every scan helper (scan_scope): build output, `.specify/` and
the evidence dir (`--evidence-dir`) are left out.
"""

from __future__ import annotations

import argparse
import fnmatch
import hashlib
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import scan_scope  # noqa: E402

MANIFESTS = [
    ("java",       "pom.xml"),
    ("java",       "build.gradle"),
    ("java",       "build.gradle.kts"),
    ("python",     "pyproject.toml"),
    ("python",     "requirements.txt"),
    ("python",     "requirements-*.txt"),
    ("python",     "Pipfile.lock"),
    ("python",     "poetry.lock"),
    ("javascript", "package.json"),
    ("javascript", "package-lock.json"),
    ("javascript", "yarn.lock"),
    ("javascript", "pnpm-lock.yaml"),
    ("csharp",     "*.csproj"),
    ("csharp",     "packages.lock.json"),
    ("go",         "go.mod"),
    ("go",         "go.sum"),
    ("rust",       "Cargo.toml"),
    ("rust",       "Cargo.lock"),
    ("php",        "composer.json"),
    ("php",        "composer.lock"),
    ("ruby",       "Gemfile"),
    ("ruby",       "Gemfile.lock"),
]



def _sha1(path: Path, max_bytes: int = 4 * 1024 * 1024) -> str:
    h = hashlib.sha1()
    try:
        with path.open("rb") as fh:
            read = 0
            while chunk := fh.read(65536):
                h.update(chunk)
                read += len(chunk)
                if read >= max_bytes:
                    break
    except OSError:
        return ""
    return h.hexdigest()


def list_manifests(root: Path, evidence_dir: str = scan_scope.DEFAULT_EVIDENCE_DIR) -> list[dict]:
    root = root.resolve()
    found: list[dict] = []
    seen: set[str] = set()
    files = list(scan_scope.walk(root, evidence_dir))
    for lang, pattern in MANIFESTS:
        for match in files:
            if not fnmatch.fnmatchcase(match.name, pattern):
                continue
            rel = str(match.relative_to(root))
            if rel in seen:
                continue
            seen.add(rel)
            try:
                size = match.stat().st_size
            except OSError:
                size = 0
            found.append({
                "language": lang,
                "path": rel,
                "size_bytes": size,
                "sha1": _sha1(match),
            })
    found.sort(key=lambda m: (m["path"].count("/"), m["path"]))
    return found


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--root", default=".", help="Project root (default: current directory).")
    ap.add_argument("--evidence-dir", default=scan_scope.DEFAULT_EVIDENCE_DIR,
                    help="BrownKit's evidence dir, left out of the scan (default: evidence).")
    args = ap.parse_args(argv)
    out = {"schema_version": "1.0", "root": str(Path(args.root).resolve()),
           "manifests": list_manifests(Path(args.root), args.evidence_dir)}
    json.dump(out, sys.stdout, indent=2)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
