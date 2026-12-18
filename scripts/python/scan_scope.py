"""What the scan helpers read: the project's own code, never BrownKit's.

detect-stack, list-manifests, find-secrets, git-churn and parse-coverage
share these rules, so a path one helper skips is skipped by all of them.

Two kinds of folder are left out:

- Build output, dependencies and tool caches, at any depth. How much of
  that is skipped depends on what the helper looks for:
  - detect-stack and list-manifests skip all of `IGNORED_DIRS`
    (node_modules, target, build, dist, out, bin, obj, vendor, .venv, ...):
    copies and generated code would distort the language mix and add
    manifests that aren't the project's.
  - find-secrets skips only `SECRET_SCAN_SKIP_DIRS`: VCS data, installed
    dependencies and tool caches. A secret is a leak wherever it is
    committed, and projects do commit real files under build/, bin/, out/,
    dist/ and vendor/ (deployment config such as a docker-compose file,
    vendored code with its config).
  - git-churn and parse-coverage skip none of these: they read paths git
    or a coverage tool already chose, and a committed `bin/` or `out/`
    folder can be real source.
- BrownKit's own folders, for every helper:
  - `.specify/` at **any depth**. It is spec-kit's folder, and it holds the
    installed extensions, BrownKit included with its scripts and docs. It
    is never product code, and a monorepo can hold nested spec-kit
    projects. Without this rule, an installed copy of BrownKit's Java/Maven
    sample repo is read as part of the project.
  - The evidence dir **only at its path from the root** (`--evidence-dir`,
    default `evidence`). It holds BrownKit's output, which quotes file
    names and code. A folder that happens to be named `evidence/` deeper
    in the source (say, a claims or legal domain) is product code and
    stays scanned.

Stdlib only; Python >= 3.9.
"""

from __future__ import annotations

import os
from pathlib import Path, PurePosixPath

DEFAULT_EVIDENCE_DIR = "evidence"

BROWNKIT_DIRS = frozenset({".specify"})

IGNORED_DIRS = frozenset({
    ".git", "node_modules", "dist", "build", "target", "out",
    ".gradle", ".idea", ".vscode", "__pycache__", ".venv", "venv",
    ".mypy_cache", ".pytest_cache", "vendor", "bin", "obj",
})

# For find-secrets: never build/, bin/, out/, dist/, vendor/, target/ or
# obj/ (see the module docstring).
SECRET_SCAN_SKIP_DIRS = frozenset({
    ".git", "node_modules", ".venv", "venv",
    "__pycache__", ".mypy_cache", ".pytest_cache", ".gradle", ".idea", ".vscode",
})


def evidence_parts(root, evidence_dir=DEFAULT_EVIDENCE_DIR) -> tuple:
    """The evidence dir as path parts relative to `root`, or () when it is
    unset, the root itself, or outside the root (then nothing in the scan
    can be under it). A relative path is relative to `root`, as
    `evidence_dir` is in brownkit-config.yml and context.json."""
    if not evidence_dir:
        return ()
    # `\` is accepted on every platform, as in evidence_lib.normalize: a
    # config written on Windows still names the same folder.
    ev = Path(str(evidence_dir).replace("\\", "/"))
    if not ev.is_absolute():
        ev = Path(root) / ev
    rel = os.path.relpath(os.path.abspath(ev), os.path.abspath(root))
    parts = PurePosixPath(rel.replace(os.sep, "/")).parts
    if not parts or parts == (".",) or parts[0] == "..":
        return ()
    return parts


def is_brownkit(parts, ev_parts) -> bool:
    """True when a root-relative path (as parts) is under `.specify/` at any
    depth, or under the evidence dir."""
    if any(p in BROWNKIT_DIRS for p in parts):
        return True
    return bool(ev_parts) and tuple(parts[:len(ev_parts)]) == tuple(ev_parts)


def is_excluded(parts, ev_parts, skip=IGNORED_DIRS) -> bool:
    """`is_brownkit`, or under a folder named in `skip`."""
    return is_brownkit(parts, ev_parts) or any(p in skip for p in parts)


def rel_parts(path: str, root=None) -> tuple:
    """Parts of `path` as a root-relative path. An absolute path is made
    relative to `root` first (coverage tools often write absolute paths);
    one outside `root` keeps its own parts, so `.specify` in it still
    counts. `\\` separators and `./` are accepted."""
    p = path.replace("\\", "/")
    if root is not None and os.path.isabs(path):
        rel = os.path.relpath(os.path.abspath(path), os.path.abspath(root)).replace(os.sep, "/")
        if not rel.startswith("../") and rel != "..":
            p = rel
    return tuple(x for x in PurePosixPath(p).parts if x not in ("/", "."))


def walk(root, evidence_dir=DEFAULT_EVIDENCE_DIR, skip=IGNORED_DIRS):
    """Every file under `root` outside BrownKit's folders and the folders
    named in `skip`, as a Path, in a stable order. Excluded folders are
    pruned, never descended into. Directory symlinks are not followed, as
    with Path.rglob."""
    root = Path(root)
    ev = evidence_parts(root, evidence_dir)
    for dirpath, dirnames, filenames in os.walk(root):
        base = Path(dirpath)
        here = base.relative_to(root).parts
        dirnames[:] = sorted(d for d in dirnames if not is_excluded(here + (d,), ev, skip))
        for name in sorted(filenames):
            yield base / name


def glob(root, pattern: str, evidence_dir=DEFAULT_EVIDENCE_DIR):
    """`root.glob(pattern)` without matches in excluded folders (relative
    to `root`). For `**/name` patterns prefer `walk` with a name test: glob
    still descends into the folders it then drops."""
    root = Path(root)
    ev = evidence_parts(root, evidence_dir)
    for match in root.glob(pattern):
        if not is_excluded(match.relative_to(root).parts, ev):
            yield match
