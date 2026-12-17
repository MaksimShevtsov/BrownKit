#!/usr/bin/env python3
"""evidence-tree: read-only map of a BrownKit evidence folder.

Shows what is on disk under the evidence dir, area by area, next to what the
artifact registry (evidence_lib.py) says a run writes there:

- `collected`: a registered artifact that is on disk;
- `not-collected`: a registered artifact that is missing, with the command
  that writes it (`run /<phase>`) and its condition, if any;
- `unregistered`: a file on disk that matches no registry pattern. It is
  shown, never hidden.

Descriptions come only from the registry, never from document headings: a
heading is content, and a navigation line must not change because a document
was edited.

Modes:
  (default)          the tree; `--area`, `--depth`, `--format json|text`
  --outline PATH|AREA  markdown headings, or for JSON the top-level keys and
                     array lengths; never the content itself
  --status           per area: collected / not-collected, with counts; for an
                     area with collected evidence, its live freshness
                     (collected, stale or unknown; see evidence_freshness),
                     the reason, the oldest source commit, and the changed
                     paths behind it (count plus the first 5)
  --source-state     whether the analyzed code has uncommitted changes:
                     `{"commit", "dirty", "file_count", "files"}` (the first
                     20 paths). `dirty` means exactly what `source_dirty`
                     means in index.json: the same codebase folder and the
                     same exclusions (the evidence dir, /scaffold's writes,
                     `.specify/`, spec-kit's `speckit.*` command files,
                     generated folders), so BrownKit's and spec-kit's own
                     files never count. `dirty` is null when git status
                     fails; `commit` is "none" outside a git work tree.
                     Works before /init too.

Writes nothing, anywhere (`--status` and `--source-state` run read-only git commands). A missing or empty evidence dir is not an error:
the tool exits 0 and reports `not initialized`, so hooks that run before
/init don't fail. Stdlib only; Python >= 3.9.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import evidence_freshness as ef  # noqa: E402
import evidence_lib as el  # noqa: E402

ROOT_AREA = "root"
ROOT_PURPOSE = "Evidence root: context, workflow state, acceptance check, summary and manifest"
AREA_ORDER = (ROOT_AREA,) + tuple(el.AREAS)
NOT_INITIALIZED = "not initialized (run /speckit.brownkit.init)"

# Placeholders /init drops into empty folders. They are registered, but
# listing one per folder would bury the real files.
HIDDEN_PATTERNS = frozenset({"**/.gitkeep"})

# ATX heading. A closing run of `#` is dropped only when whitespace precedes
# it (CommonMark), so "## Notes on C#" keeps its "C#".
HEADING = re.compile(r"^(#{1,6})\s+(.+?)(?:\s+#+)?\s*$")

# Version of the JSON output shape; bumped only on an incompatible change.
OUTPUT_VERSION = 1
FENCE = re.compile(r"^\s*(```|~~~)")


class UsageError(Exception):
    pass


# --- reading the folder -----------------------------------------------------

def _is_initialized(evidence_dir: str) -> bool:
    """A folder with at least one regular file anywhere below it.

    /init always writes context.json and workflow.json, so a missing folder
    or one with no files means /init hasn't run (or was wiped).
    """
    if not os.path.isdir(evidence_dir):
        return False
    for _, _, files in os.walk(evidence_dir):
        if files:
            return True
    return False


def _files_on_disk(evidence_dir: str) -> list[str]:
    """Every regular file, as a `/`-separated path relative to the evidence dir.

    Paths are made relative with os.path.relpath before any registry lookup:
    the registry only matches relative paths, and absolute paths match
    nothing by design. That keeps an absolute --evidence-dir (as context.json
    may set) working the same as a relative one. Directory symlinks are not
    followed.
    """
    out = []
    for dirpath, dirnames, files in os.walk(evidence_dir):
        dirnames.sort()
        for name in files:
            rel = os.path.relpath(os.path.join(dirpath, name), evidence_dir)
            out.append(rel.replace(os.sep, "/"))
    return sorted(out)


def _area_of(path: str) -> str:
    head = path.split("/", 1)[0]
    return head if head in el.AREAS and "/" in path else ROOT_AREA


def _hint(a: el.Artifact) -> str:
    hint = "run evidence-index" if a.phase == el.NAV_PHASE else f"run /{a.phase}"
    if a.when and a.when != a.phase:  # `when="assess"` on an /assess output adds nothing
        hint += f"; when {a.when}"
    return hint


def _row(path: str, state: str, a: el.Artifact | None) -> dict:
    row = {"path": path, "state": state}
    if a is None:
        row["description"] = "unregistered"
        return row
    row["description"] = a.description
    row["phase"] = a.phase
    if a.read_first is not None:
        row["read_first"] = a.read_first
    if a.when:
        row["when"] = a.when
    if state == "not-collected":
        row["hint"] = _hint(a)
    return row


def _teams(files: list[str]) -> list[str]:
    """Team ids that have at least one file under generate/handoff/<team>/."""
    teams = set()
    for p in files:
        segs = p.split("/")
        if len(segs) > 3 and segs[:2] == ["generate", "handoff"]:
            if el.match_segment(el.TEAM_TOKEN, segs[2]):
                teams.add(segs[2])
    return sorted(teams)


def build_tree(evidence_dir: str) -> dict:
    files = _files_on_disk(evidence_dir)
    rows = {area: [] for area in AREA_ORDER}
    seen = {}  # pattern -> files on disk matching it

    for path in files:
        hits = el.lookup(path, evidence_dir="")  # already relative; nothing to strip
        a = hits[0] if hits else None
        if a is not None:
            seen.setdefault(a.pattern, []).append(path)
            if a.pattern in HIDDEN_PATTERNS:
                continue
            rows[a.area].append(_row(path, "collected", a))
        else:
            rows[_area_of(path)].append(_row(path, "unregistered", None))

    teams = _teams(files)
    for a in el.ARTIFACTS:
        if a.optional or a.pattern in HIDDEN_PATTERNS:
            continue
        if el.TEAM_TOKEN in a.pattern:
            # Per team that exists; with no team yet, only the bundle entry
            # point is reported, once, as the pattern.
            if not teams:
                if a.pattern.endswith("/README.md") and a.pattern not in seen:
                    rows[a.area].append(_row(a.pattern, "not-collected", a))
                continue
            for team in teams:
                concrete = a.pattern.replace(el.TEAM_TOKEN, team)
                if not any(el.match(concrete, p, evidence_dir="") for p in seen.get(a.pattern, ())):
                    rows[a.area].append(_row(concrete, "not-collected", a))
        elif a.pattern not in seen:
            rows[a.area].append(_row(a.pattern, "not-collected", a))

    areas = []
    for area in AREA_ORDER:
        entries = sorted(rows[area], key=lambda r: r["path"])
        # Navigation files (INDEX.md, area README.md, ...) are listed but not
        # counted: an area whose only file is its generated index has no
        # evidence in it.
        evidence_rows = [r for r in entries if r.get("phase") != el.NAV_PHASE]
        counts = {s: sum(1 for r in evidence_rows if r["state"] == s)
                  for s in ("collected", "not-collected", "unregistered")}
        purpose = ROOT_PURPOSE if area == ROOT_AREA else el.AREAS[area]["purpose"]
        areas.append({
            "area": area,
            "purpose": purpose,
            "status": "collected" if counts["collected"] else "not-collected",
            "counts": counts,
            "files": entries,
        })
    return {"initialized": True, "areas": areas}


def _collapse(entries: list[dict], depth: int) -> list[dict]:
    """Fold rows deeper than `depth` path segments into one `dir/` row each,
    with per-state counts, so a large tree stays readable."""
    out, folded = [], {}
    for r in entries:
        segs = r["path"].split("/")
        if len(segs) <= depth:
            out.append(r)
            continue
        key = "/".join(segs[:depth]) + "/"
        if key not in folded:
            folded[key] = {"path": key, "state": "folded",
                           "counts": {"collected": 0, "not-collected": 0, "unregistered": 0}}
            out.append(folded[key])
        folded[key]["counts"][r["state"]] += 1
    return out


# --- outline ---------------------------------------------------------------

def _read_text(full: str) -> str:
    # utf-8-sig drops a leading BOM, which Windows PowerShell 5.1 writes by
    # default. Left in, it makes valid JSON fail to parse and hides a
    # heading on the first line.
    with open(full, "r", encoding="utf-8-sig", errors="replace") as fh:
        return fh.read()


def _outline_markdown(text: str) -> list[dict]:
    headings, fenced = [], False
    for line in text.splitlines():
        if FENCE.match(line):
            fenced = not fenced
            continue
        if fenced:
            continue
        m = HEADING.match(line)
        if m:
            headings.append({"level": len(m.group(1)), "text": m.group(2)})
    return headings


def _shape(value) -> dict:
    if isinstance(value, dict):
        return {"type": "object", "keys": len(value)}
    if isinstance(value, list):
        return {"type": "array", "length": len(value)}
    if value is None:
        return {"type": "null"}
    if isinstance(value, bool):
        return {"type": "boolean"}
    if isinstance(value, (int, float)):
        return {"type": "number"}
    return {"type": "string"}


def _outline_file(evidence_dir: str, path: str) -> dict:
    full = os.path.join(evidence_dir, *path.split("/"))
    out = {"path": path}
    if path.endswith(".md"):
        out["kind"] = "markdown"
        out["headings"] = _outline_markdown(_read_text(full))
    elif path.endswith(".json"):
        out["kind"] = "json"
        try:
            data = json.loads(_read_text(full))
        except ValueError as exc:
            out["error"] = f"invalid JSON: {exc.msg} (line {exc.lineno})"
            return out
        if isinstance(data, dict):
            out["keys"] = [dict(key=k, **_shape(v)) for k, v in data.items()]
        else:
            out["top"] = _shape(data)
    else:
        out["kind"] = "other"
    return out


def build_outline(evidence_dir: str, target: str) -> dict:
    files = _files_on_disk(evidence_dir)
    if target in AREA_ORDER:
        paths = [p for p in files if _area_of(p) == target and p.endswith((".md", ".json"))]
    else:
        # PATH is relative to the evidence dir (`discovery/l1-capabilities.md`)
        # or a path to the same file from the current directory, absolute or
        # not (`evidence/discovery/l1-capabilities.md`). Either way it must
        # name a file inside the evidence dir.
        candidates = [el.normalize(target, "")]
        from_cwd = os.path.relpath(os.path.abspath(target), os.path.abspath(evidence_dir))
        candidates.append(from_cwd.replace(os.sep, "/"))
        rel = next((c for c in candidates if c in files), None)
        if rel is None:
            raise UsageError(f"--outline: no such file under the evidence dir: {target}")
        paths = [rel]
    return {"initialized": True, "outline": [_outline_file(evidence_dir, p) for p in paths]}


# --- text rendering --------------------------------------------------------

def _state_text(r: dict) -> str:
    if r["state"] == "collected":
        text = r["description"]
        if "read_first" in r:
            text += f"  [read first {r['read_first']}]"
        return text
    if r["state"] == "not-collected":
        return f"not-collected ({r['hint']})"
    if r["state"] == "folded":
        c = r["counts"]
        parts = [f"{c[s]} {s}" for s in ("collected", "not-collected", "unregistered") if c[s]]
        return ", ".join(parts)
    return "unregistered"


def render_tree_text(tree: dict) -> str:
    lines = []
    for a in tree["areas"]:
        c = a["counts"]
        name = "(root)" if a["area"] == ROOT_AREA else a["area"] + "/"
        lines.append(f"{name}  {a['purpose']}  "
                     f"[{c['collected']} collected, {c['not-collected']} not-collected"
                     + (f", {c['unregistered']} unregistered" if c["unregistered"] else "") + "]")
        width = max((len(r["path"]) for r in a["files"]), default=0)
        for r in a["files"]:
            lines.append(f"  {r['path'].ljust(width)}  {_state_text(r)}")
    return "\n".join(lines) + "\n"


FRESHNESS_KEYS = ("reason", "source_commit", "source_commits", "changed_count", "changed_sample", "upstream_areas")


def build_status(evidence_dir: str, tree: dict) -> dict:
    """Per area: the tree's counts, and for an area with collected evidence
    its freshness computed now from index.json and git."""
    index = {}
    try:
        with open(os.path.join(evidence_dir, "index.json"), encoding="utf-8") as fh:
            index = json.load(fh)
    except (OSError, ValueError):
        pass
    entries = index.get("files") if isinstance(index, dict) and isinstance(index.get("files"), dict) else {}
    fresh = ef.assess(evidence_dir, _files_on_disk(evidence_dir), entries)
    areas = []
    for a in tree["areas"]:
        row = {k: a[k] for k in ("area", "status", "counts")}
        f = fresh.get(a["area"]) if a["status"] == "collected" else None
        if f:
            row["status"] = f["status"]
            row.update({k: f[k] for k in FRESHNESS_KEYS if k in f})
        areas.append(row)
    return {"initialized": True, "areas": areas}


def render_status_text(status: dict) -> str:
    width = max(len(a["area"]) for a in status["areas"])
    lines = []
    for a in status["areas"]:
        c = a["counts"]
        line = (f"{a['area'].ljust(width)}  {a['status'].ljust(13)}  "
                f"{c['collected']} collected, {c['not-collected']} not-collected, "
                f"{c['unregistered']} unregistered")
        if a.get("reason"):
            line += f"; {ef.describe(a)}"
        lines.append(line)
    return "\n".join(lines) + "\n"


def render_outline_text(outline: dict) -> str:
    lines = []
    for f in outline["outline"]:
        lines.append(f["path"])
        if "error" in f:
            lines.append(f"  {f['error']}")
        for h in f.get("headings", ()):
            lines.append("  " + "  " * (h["level"] - 1) + "#" * h["level"] + " " + h["text"])
        for k in f.get("keys", ()):
            extra = (f" [{k['length']}]" if "length" in k
                     else f" {{{k['keys']}}}" if "keys" in k else "")
            lines.append(f"  {k['key']}: {k['type']}{extra}")
        if "top" in f:
            t = f["top"]
            lines.append(f"  (top level) {t['type']}" + (f" [{t['length']}]" if "length" in t else ""))
    return "\n".join(lines) + ("\n" if lines else "")


# --- CLI -------------------------------------------------------------------

SOURCE_FILES_CAP = 20


def build_source_state(evidence_dir: str) -> dict:
    """The analyzed code's commit and uncommitted changes, as evidence-index
    records them (see the module docstring)."""
    codebase, _, root = el.context_paths(evidence_dir)
    scope = ef.scope(codebase, root, evidence_dir)
    source = el.source_state(codebase, exclude=[evidence_dir], scope=scope)
    files = ef.uncommitted(scope) if source.get("dirty") and scope is not None else []
    return {"commit": source["commit"], "dirty": source["dirty"],
            "file_count": len(files), "files": files[:SOURCE_FILES_CAP]}


def render_source_state_text(state: dict) -> str:
    if state["commit"] == "none":
        return "source: not in a git work tree (no commit to reproduce from)\n"
    if state["dirty"] is None:
        return f"source: commit {state['commit']}, git status failed (uncommitted changes unknown)\n"
    if not state["dirty"]:
        return f"source: commit {state['commit']}, no uncommitted changes\n"
    if not state["files"]:
        return f"source: commit {state['commit']}, uncommitted changes (file list unavailable)\n"
    lines = [f"source: commit {state['commit']}, {state['file_count']} file(s) with uncommitted changes"]
    lines += [f"  {p}" for p in state["files"]]
    if state["file_count"] > len(state["files"]):
        lines.append(f"  ... and {state['file_count'] - len(state['files'])} more")
    return "\n".join(lines) + "\n"


def main(argv=None) -> int:
    # A Windows console may use cp1251/cp866 etc.; a non-ASCII heading would
    # then raise UnicodeEncodeError. Always write UTF-8 instead.
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--evidence-dir", default="evidence")
    parser.add_argument("--area", choices=AREA_ORDER, help="show one area only")
    parser.add_argument("--depth", type=int, help="fold paths deeper than N segments")
    parser.add_argument("--format", choices=("json", "text"), default="json")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--outline", metavar="PATH|AREA",
                      help="markdown headings / JSON top-level keys of a file or an area's files")
    mode.add_argument("--status", action="store_true",
                      help="per area: collected / not-collected, and freshness (stale / unknown) with the reason")
    mode.add_argument("--source-state", action="store_true",
                      help="the analyzed code's commit and uncommitted changes (as index.json's source_dirty)")
    args = parser.parse_args(argv)
    if args.depth is not None and args.depth < 1:
        parser.error("--depth must be >= 1")

    def emit(payload: dict, text: str) -> None:
        if args.format == "json":
            json.dump({"v": OUTPUT_VERSION, **payload}, sys.stdout, indent=2)
            sys.stdout.write("\n")
        else:
            sys.stdout.write(text)

    if args.source_state:
        # Before /init too: /scan's preflight asks it, and the answer
        # concerns the code, not the evidence.
        state = build_source_state(args.evidence_dir)
        emit({"initialized": _is_initialized(args.evidence_dir), "source": state},
             render_source_state_text(state))
        return 0

    if not _is_initialized(args.evidence_dir):
        emit({"initialized": False, "evidence_dir": args.evidence_dir,
              "hint": "run /speckit.brownkit.init"}, NOT_INITIALIZED + "\n")
        return 0

    try:
        if args.outline is not None:
            outline = build_outline(args.evidence_dir, args.outline)
            emit(outline, render_outline_text(outline))
            return 0
    except UsageError as exc:
        emit({"initialized": True, "error": str(exc)}, f"error: {exc}\n")
        return 2

    tree = build_tree(args.evidence_dir)
    if args.area:
        tree["areas"] = [a for a in tree["areas"] if a["area"] == args.area]

    if args.status:
        status = build_status(args.evidence_dir, tree)
        emit(status, render_status_text(status))
        return 0

    if args.depth:
        for a in tree["areas"]:
            a["files"] = _collapse(a["files"], args.depth)
    emit(tree, render_tree_text(tree))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
