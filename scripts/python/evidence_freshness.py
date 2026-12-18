#!/usr/bin/env python3
"""Freshness of collected evidence: is it still true of the code, and of the
evidence it was derived from?

Library module, no CLI: evidence-index records the result in index.json
(and so in INDEX.md and the area READMEs), `evidence-tree --status`
computes it live, and validate-evidence reports it as advisories. It never
changes a verdict: a stale area is a warning, nothing more.

Each evidence file is checked against the inputs it was produced from:

- Files in the source areas (discovery, security, qa) describe the analyzed
  code. They are stale when a commit since the file's `source_commit`
  touched the code. "HEAD moved" alone is not enough: committing the
  evidence itself, or a docs-only change elsewhere, would make everything
  stale at once. So the diff is limited to the codebase folder and leaves
  out BrownKit's own writes and generated files (see `scope`).
- Registered external inputs (context.json -> inputs, such as a coverage
  report) are compared by content hash, because they often live in a build
  folder the diff leaves out.
- Every file is also compared with the upstream evidence it was derived
  from, by the hashes recorded in index.json at the time.

Rules per file, in order; the first that applies wins:

| Status    | Reason                | When |
|-----------|-----------------------|------|
| stale     | upstream-changed      | no git, but an upstream evidence file's hash changed (derived areas only) |
| unknown   | not-a-git-repo        | the codebase isn't in a git work tree, or git is missing |
| unknown   | no-provenance         | no `source_commit` recorded for the file (never indexed, or produced outside git) |
| unknown   | source-commit-missing | the commit is no longer in history (rebased away, shallow clone) |
| stale     | inputs-changed        | committed code changes since the commit, or an external input's hash changed |
| stale     | upstream-changed      | an upstream evidence file's hash changed |
| unknown   | working-tree-dirty    | uncommitted code changes now, or the code was dirty when the file was produced |
| collected |                       | otherwise |

A proven committed change wins over a dirty working tree: once stale, a
file stays stale whatever is uncommitted. An area takes the worst status of
its files (stale > unknown > collected); an area with no collected files is
`not-collected`, which the tree reports, not this module.

Without git, the derived areas (risk, reports, generate, scaffold) are
still compared with their upstream evidence: that check needs only hashes.
The source areas can't be told apart from the code without git.

Stdlib only; Python >= 3.9.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import evidence_lib as el  # noqa: E402

SOURCE_AREAS = ("discovery", "security", "qa")
RANK = {"collected": 0, "unknown": 1, "stale": 2}
# Within one status, the reason an area reports: the strongest evidence first.
REASONS = ("inputs-changed", "upstream-changed", "not-a-git-repo", "no-provenance",
           "source-commit-missing", "working-tree-dirty")
SAMPLE = 5

CLIENTS_YML = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "templates", "clients.yml")
# /scaffold writes universal output here before fanning it out per client.
UNIVERSAL_AGENTS = ".agents/**"
# Agent instructions at the project root: never analyzed code, and /scaffold
# merges into them, so they stay out of the diff even without a run manifest.
AGENT_INSTRUCTIONS = ("CLAUDE.md", "AGENTS.md")
# Spec-kit's own agent command files (`specify init` and extensions write
# `speckit.*` inside a top-level dot-folder of the project root, such as
# `.claude/commands/speckit.plan.md` or
# `.github/prompts/speckit.brownkit.scan.prompt.md`). Matched by filename,
# never by whole folder, so user files (`.claude/settings.json`,
# `.github/hooks/*`, `.github/workflows/*`) still count.
SPECKIT_COMMANDS = ".*/**/speckit.*"
_CLIENT_PATH = re.compile(
    r"^[ \t]+(?:skills_path|prompts_path|instructions_path):[ \t]*[\"']?([^\"'#\n]+?)[\"']?[ \t]*(?:#.*)?$",
    re.MULTILINE)
_GLOB_SPECIAL = re.compile(r"([*?\[\]\\])")
_COMMIT_HASH = re.compile(r"^[0-9a-f]{7,40}$", re.IGNORECASE)


def _is_commit_hash(commit) -> bool:
    return isinstance(commit, str) and bool(_COMMIT_HASH.match(commit))


def _git(cwd, *args):
    """The completed process, or None when git isn't installed.

    `--no-optional-locks`: `git status` otherwise takes .git/index.lock to
    refresh the index, and this runs from hooks while the user may be
    committing; their commit would fail on the lock."""
    try:
        return subprocess.run(["git", "--no-optional-locks", "-c", "core.quotepath=off", "-C", cwd, *args],
                              capture_output=True, text=True, encoding="utf-8", errors="replace", check=False)
    except OSError:
        return None


# --- what the diff compares ---------------------------------------------------------

def client_globs(path: str = CLIENTS_YML) -> list:
    """The paths /scaffold writes for each client, from templates/clients.yml,
    with `{name}` turned into `*`. Only these exact templated paths, never
    their folders: `.github/prompts/brownkit.*.prompt.md` is BrownKit's, but
    `.github/workflows/` is CI config, which QA evidence describes."""
    try:
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
    except OSError:
        return [UNIVERSAL_AGENTS]
    globs = {m.group(1).strip().replace("{name}", "*") for m in _CLIENT_PATH.finditer(text)}
    return sorted(globs | {UNIVERSAL_AGENTS})


def scaffold_paths(evidence_dir: str) -> list:
    """Every path in scaffold/run-manifest.json `written` and `merged`: what
    /scaffold created, and the files it edited but doesn't own (CLAUDE.md,
    AGENTS.md, hook settings). Both are BrownKit's writes, not analyzed code.
    clients.yml covers the same paths when the manifest is lost."""
    try:
        with open(os.path.join(evidence_dir, "scaffold", "run-manifest.json"), encoding="utf-8-sig") as fh:
            manifest = json.load(fh)
    except (OSError, ValueError):
        return []
    out = set()
    for key in ("written", "merged"):
        items = manifest.get(key) if isinstance(manifest, dict) else None
        for item in items if isinstance(items, list) else []:
            p = item.get("path") if isinstance(item, dict) else item
            if isinstance(p, str) and p.strip():
                p = p.strip().replace("\\", "/")
                while p.startswith("./"):
                    p = p[2:]
                out.add(p)
    return sorted(out)


def inside(path: str, base: str):
    """`path` relative to `base` (posix), "." for the same folder, None when
    it lies outside."""
    try:
        rel = os.path.relpath(os.path.realpath(path), os.path.realpath(base))
    except ValueError:  # another drive on Windows
        return None
    if rel == os.pardir or rel.startswith(os.pardir + os.sep) or os.path.isabs(rel):
        return None
    return rel.replace(os.sep, "/")


def _esc(path: str) -> str:
    return _GLOB_SPECIAL.sub(r"\\\1", path)


def scope(codebase: str, root: str, evidence_dir: str):
    """{"toplevel", "pathspec"} for the analyzed code, or None when it isn't
    in a git work tree.

    The diff runs from the repository root and is limited to the codebase
    folder, so when the codebase is `repo/service-a`, changes in
    `repo/service-b` never count. Left out, as glob pathspecs relative to
    the repository root: the evidence folder; /scaffold's writes (its run
    manifest and the clients.yml paths, anchored at the project root,
    plus `.agents/`); spec-kit's `speckit.*` command files under top-level
    dot-folders of the project root; the root CLAUDE.md and AGENTS.md; and
    GENERATED_EXCLUDES at any depth."""
    top = _git(codebase, "rev-parse", "--show-toplevel")
    if top is None or top.returncode != 0 or not top.stdout.strip():
        return None
    toplevel = top.stdout.strip()
    code = inside(codebase, toplevel)
    spec = [":(glob)**" if code in (None, ".") else f":(glob){_esc(code)}/**"]
    ev = inside(evidence_dir, toplevel)
    if ev not in (None, "."):
        spec.append(f":(exclude,glob){_esc(ev)}/**")
    prefix = inside(root, toplevel)
    if prefix is not None:
        anchor = "" if prefix == "." else _esc(prefix) + "/"
        for p in scaffold_paths(evidence_dir):
            spec.append(f":(exclude,glob){anchor}{_esc(p)}")
        for g in client_globs():
            spec.append(f":(exclude,glob){anchor}{g}")
        for name in AGENT_INSTRUCTIONS:
            spec.append(f":(exclude,glob){anchor}{name}")
        spec.append(f":(exclude,glob){anchor}{SPECKIT_COMMANDS}")
    for g in el.GENERATED_EXCLUDES:
        spec.append(f":(exclude,glob)**/{g}**" if g.endswith("/") else f":(exclude,glob)**/{g}")
    return {"toplevel": toplevel, "pathspec": spec}


# --- per-file checks ------------------------------------------------------------------

def uncommitted(scope_: dict) -> list:
    """Code paths with uncommitted changes now (untracked included), using a
    `scope()` dict. Returns [] when `scope_` is None or `git status` fails."""
    if not scope_:
        return []
    st = _git(scope_["toplevel"], "status", "--porcelain", "-z", "--untracked-files=normal",
              "--", *scope_["pathspec"])
    paths, tokens = set(), (st.stdout.split("\0") if st is not None and st.returncode == 0 else [])
    skip = False
    for tok in tokens:
        if skip:
            skip = False
            continue
        if len(tok) > 3:
            paths.add(tok[3:])
            skip = tok[0] in "RC"  # a rename is followed by its old path
    return sorted(paths)


class _Context:
    """Git answers and hashes, each computed once per evaluation."""

    def __init__(self, evidence_dir, root, scope_):
        self.ev, self.root, self.scope = evidence_dir, root, scope_
        self._since, self._dirty, self._hashes, self._dates = {}, None, {}, {}
        self._inputs = None

    def changed_since(self, commit):
        """Code paths changed in commits since `commit`, or None when the
        commit isn't in history."""
        if commit not in self._since:
            if not _is_commit_hash(commit):
                self._since[commit] = None
            else:
                top, spec = self.scope["toplevel"], self.scope["pathspec"]
                ok = _git(top, "rev-parse", "--verify", "-q", commit + "^{commit}")
                if ok is None or ok.returncode != 0:
                    self._since[commit] = None
                else:
                    diff = _git(top, "diff", "--name-only", "--no-renames", "-z", commit, "HEAD", "--", *spec)
                    self._since[commit] = sorted(p for p in diff.stdout.split("\0") if p) \
                        if diff is not None and diff.returncode == 0 else None
        return self._since[commit]

    def uncommitted(self):
        """Code paths with uncommitted changes now (untracked included)."""
        if self._dirty is None:
            self._dirty = uncommitted(self.scope)
        return self._dirty

    def commit_age(self, commit):
        """Sort key, oldest first: the commit date, then the number of
        commits reachable from it. Dates have one-second resolution, so two
        commits made in the same second tie; an ancestor always reaches
        fewer commits. Unknown commits sort first, then by hash."""
        if commit not in self._dates:
            key = (0, 0)
            if self.scope and _is_commit_hash(commit):
                top = self.scope["toplevel"]
                date = _git(top, "show", "-s", "--format=%ct", commit + "^{commit}")
                depth = _git(top, "rev-list", "--count", commit + "^{commit}")
                texts = [p.stdout.strip() if p is not None and p.returncode == 0 else "" for p in (date, depth)]
                if all(t.isdigit() for t in texts):
                    key = (int(texts[0]), int(texts[1]))
            self._dates[commit] = key
        return self._dates[commit]

    def evidence_hash(self, rel):
        key = ("ev", rel)
        if key not in self._hashes:
            full = os.path.join(self.ev, *rel.split("/"))
            try:
                self._hashes[key] = el.short_hash(el.content_hash(full, el.strips_frontmatter(rel, evidence_dir="")))
            except OSError:
                self._hashes[key] = None
        return self._hashes[key]

    def external_path(self, name, stored):
        """Where input `name` ("inputs.<x>") is now: context.json's path for
        it, else the project-relative path stored with the hash, else None."""
        if self._inputs is None:
            inputs = el.load_context(self.ev).get("inputs")
            self._inputs = inputs if isinstance(inputs, dict) else {}
        path = self._inputs.get(name.split(".", 1)[-1])
        path = path if isinstance(path, str) and path.strip() else stored
        if not path:
            return None
        return path if os.path.isabs(path) else os.path.join(self.root, path)

    def external_hash(self, full):
        key = ("ext", full)
        if key not in self._hashes:
            try:
                self._hashes[key] = el.short_hash(el.content_hash(full))
            except OSError:
                self._hashes[key] = None
        return self._hashes[key]


def _ref(ref):
    """(path, digest) of "<path>@sha256:<hex>"; path is "" for an input
    stored as "sha256:<hex>" alone."""
    if ref.startswith("sha256:"):
        return "", ref[len("sha256:"):]
    path, _, digest = ref.rpartition("@sha256:")
    return path, digest


def _area(path):
    head = path.split("/", 1)[0]
    return head if head in el.AREAS and "/" in path else "root"


def file_freshness(path: str, entry, ctx: _Context) -> dict:
    """{"status", "reason", "changed"[, "upstream"]} for one evidence file,
    by the rules in the module docstring."""
    def result(status, reason="", changed=(), **extra):
        return {"status": status, "reason": reason, "changed": sorted(set(changed)), **extra}

    def upstream_changed():
        upstream = [p for p, digest in (_ref(r) for r in entry.get("inputs") or [] if isinstance(r, str))
                    if ctx.evidence_hash(p) != digest]
        if upstream:
            return result("stale", "upstream-changed", upstream,
                          upstream_areas=sorted({_area(p) for p in upstream}))
        return None

    entry = entry if isinstance(entry, dict) else {}
    if ctx.scope is None:
        if _area(path) not in SOURCE_AREAS:
            found = upstream_changed()
            if found:
                return found
        return result("unknown", "not-a-git-repo")
    commit = entry.get("source_commit")
    if not isinstance(commit, str) or commit in ("", "none"):
        return result("unknown", "no-provenance")
    code = ctx.changed_since(commit)
    if code is None:
        return result("unknown", "source-commit-missing")
    changed = list(code) if _area(path) in SOURCE_AREAS else []
    ext = entry.get("external_inputs") if isinstance(entry.get("external_inputs"), dict) else {}
    for name, ref in sorted(ext.items()):
        if isinstance(ref, str):
            stored, digest = _ref(ref)
            full = ctx.external_path(name, stored)
            if full is None or ctx.external_hash(full) != digest:
                changed.append(stored or name)  # never an absolute local path
    if changed:
        return result("stale", "inputs-changed", changed)
    found = upstream_changed()
    if found:
        return found
    now_dirty = ctx.uncommitted() if _area(path) in SOURCE_AREAS else []
    if entry.get("source_dirty") is True or now_dirty:
        return result("unknown", "working-tree-dirty", now_dirty)
    return result("collected")


def _assessed(path: str) -> bool:
    """Registered evidence in an area. Navigation files, decision records and
    unregistered files describe nothing about the code."""
    hits = el.lookup(path, evidence_dir="")
    return bool(hits) and hits[0].area in el.AREAS and hits[0].phase not in (el.NAV_PHASE, el.DECISION_PHASE)


def assess(evidence_dir: str, files, entries, codebase_arg=None) -> dict:
    """{area: summary} for every area with assessed files on disk.

    A summary holds the area's `status` and `reason`, the oldest
    `source_commit` of its files (by commit date), and `changed_count` plus
    `changed_sample` (the first SAMPLE paths, sorted) of the files behind
    that reason; for upstream-changed, also the upstream `upstream_areas`.
    Code paths are relative to the repository root, external inputs to the
    project root, upstream paths to the evidence folder."""
    codebase, _, root = el.context_paths(evidence_dir, codebase_arg)
    ctx = _Context(evidence_dir, root, scope(codebase, root, evidence_dir))
    entries = entries if isinstance(entries, dict) else {}
    per_area = {}
    for p in sorted(files):
        if _assessed(p):
            per_area.setdefault(_area(p), []).append((p, file_freshness(p, entries.get(p), ctx)))
    out = {}
    for area in el.AREAS:
        results = per_area.get(area)
        if not results:
            continue
        worst = max(RANK[r["status"]] for _, r in results)
        top = [r for _, r in results if RANK[r["status"]] == worst]
        reason = min((r["reason"] for r in top), key=lambda x: REASONS.index(x) if x in REASONS else -1)
        chosen = [r for r in top if r["reason"] == reason]
        changed = sorted({c for r in chosen for c in r["changed"]})
        summary = {"status": top[0]["status"], "changed_count": len(changed), "changed_sample": changed[:SAMPLE]}
        if reason:
            summary["reason"] = reason
        if reason == "upstream-changed":
            summary["upstream_areas"] = sorted({a for r in chosen for a in r.get("upstream_areas", ())})
        commits = sorted({entries[p]["source_commit"] for p, _ in results
                          if isinstance(entries.get(p), dict) and isinstance(entries[p].get("source_commit"), str)
                          and entries[p]["source_commit"] != "none"})
        if commits:
            summary["source_commit"] = min(commits, key=lambda c: (ctx.commit_age(c), c))
            if len(commits) > 1:
                summary["source_commits"] = len(commits)
        out[area] = summary
    return out


def describe(summary: dict) -> str:
    """One line, such as
    `inputs-changed: 14 files since 3f9a2c1e9b7d (a.java, b.java, … +9)`,
    `upstream-changed: security (risk-scores.json)` or
    `working-tree-dirty: 2 uncommitted files (a.py, b.py)`."""
    reason = summary.get("reason") or ""
    n = summary.get("changed_count", 0)
    sample = summary.get("changed_sample", ())
    names = ", ".join(posix_basename(p) for p in sample) + (f", … +{n - len(sample)}" if n > len(sample) else "")
    files = f"{n} file" + ("" if n == 1 else "s")
    if reason == "inputs-changed" and n:
        since = f" since {summary['source_commit']}" if summary.get("source_commit") else ""
        return f"{reason}: {files}{since} ({names})"
    if reason == "upstream-changed" and n:
        return f"{reason}: {', '.join(summary.get('upstream_areas', ()))} ({names})"
    if reason == "working-tree-dirty" and n:
        return f"{reason}: {n} uncommitted file{'' if n == 1 else 's'} ({names})"
    return reason


def posix_basename(path: str) -> str:
    return path.rstrip("/").rsplit("/", 1)[-1]


def gitattributes_advisories(evidence_dir: str) -> list:
    """Advisories for an evidence/.gitattributes that BrownKit didn't write
    (evidence-index never edits an existing one): without `eol=lf`, a
    Windows checkout can get CRLF files; without `merge=union` for
    log.jsonl, two branches that both ran a command conflict on the log."""
    path = os.path.join(evidence_dir, ".gitattributes")
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            text = fh.read()
    except OSError:
        return []
    lines = [line.split("#", 1)[0].split() for line in text.splitlines()]
    out = []
    if not any("eol=lf" in parts[1:] for parts in lines if parts):
        out.append({"kind": "gitattributes", "missing": "eol=lf",
                    "message": "evidence/.gitattributes has no `eol=lf`; add `* text=auto eol=lf`"})
    if not any(parts[0] == "log.jsonl" and "merge=union" in parts[1:] for parts in lines if parts):
        out.append({"kind": "gitattributes", "missing": "merge=union",
                    "message": "evidence/.gitattributes has no `log.jsonl merge=union`; add it"})
    return out
