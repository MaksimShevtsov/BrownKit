#!/usr/bin/env python3
"""evidence-decision: record decisions about the evidence; never rewrite one.

Subcommands:

- `record --kind false-positive|mitigated-elsewhere|risk-acceptance
  --finding ID [--capability BC-NNN ...]`: a review decision on one finding.
- `waive --capability BC-NNN --verdict-line LINE`: a waiver of one
  `BROWNKIT-GATE v1` BLOCK or WARN line. Waivers are informational: the gate
  lists them but its verdict doesn't change.
- `import-fp-review --file PATH`: one decision per reviewed entry of an
  fp-review file (docs/schemas/fp-decisions.schema.json). The entry is copied
  into the record, because the file may change or disappear, and the record
  cites it as `origin: path@sha256:<12 hex>`.
- `list`: every decision with its state (active, superseded, expired), and
  the decisions in conflict (two in force on one topic, as a merge of two
  branches can leave them).

The writing subcommands take `--decided-by` (free text; a role such as
`security lead` is better than a name, since evidence is often committed to
public repositories), `--reason`, and optionally `--supersedes DEC-...`
(repeat it to replace several, such as both sides of a conflict) and
`--expires YYYY-MM-DD`.

Each decision is one new file in `decisions/`, plus one line in `log.jsonl`;
then `log.md` is re-rendered, and `INDEX.md` and `capabilities.md` too when
the navigation layer exists. Nothing else is written: `index.json` picks the
record up at the next `evidence-index` run.

A decision's ID is a hash of its substance, so recording the same decision
again is a no-op reported as `exists`. A different decision on the same
topic (the same finding, or the same capability and gate line) while
another is active is refused unless it names that one in `--supersedes`, so
recording never puts two answers in force at once. A refused run writes
nothing.

Exit 0 on success (also for `exists`), 1 when refused, 2 on bad arguments.
Stdlib only; Python >= 3.9.
"""

from __future__ import annotations

import argparse
import datetime as _dt
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import evidence_freshness as ef  # noqa: E402
import evidence_index as ei  # noqa: E402
import evidence_lib as el  # noqa: E402
import evidence_tree as et  # noqa: E402

OUTPUT_VERSION = 1
PRODUCER = "evidence-decision"
# fp-review entries use the catalog's review markers (commands/assess.md).
# Any other status (absent, `open`, or one the catalog uses for something
# else, such as `fixed`) is not a review decision: the entry is skipped, and
# the gate keeps counting it as open.
STATUS_TO_KIND = {
    "false_positive": "false-positive",
    "mitigated_elsewhere": "mitigated-elsewhere",
    "accepted_risk": "risk-acceptance",
}
STATES = ("active", "superseded", "expired")


class Refused(Exception):
    def __init__(self, errors):
        super().__init__("; ".join(errors))
        self.errors = errors


# --- validation ------------------------------------------------------------------

def _one_line(value, what, errors):
    if not isinstance(value, str) or not value.strip():
        errors.append(f"{what} is required")
        return None
    value = value.strip()
    if "\n" in value or "\r" in value:
        errors.append(f"{what} must be one line")
        return None
    return value


def _date(value, what, errors):
    if value is None:
        return None
    if not isinstance(value, str) or not el.DATE.match(value):
        errors.append(f"{what} must be YYYY-MM-DD: {value!r}")
        return None
    try:
        _dt.date.fromisoformat(value)
    except ValueError:
        errors.append(f"{what} is not a real date: {value}")
        return None
    return value


def _ids(values, pattern, what, errors):
    out = []
    for v in values or []:
        if not isinstance(v, str) or not pattern.match(v.strip()):
            errors.append(f"{what} is not a valid ID: {v!r}")
        else:
            out.append(v.strip())
    return sorted(set(out))


def build(kind, subject, *, rationale, decided_by, now, source, capabilities=(), findings=(),
          verdict_line=None, supersedes=(), expires=None, origin=None, where=""):
    """A validated record with its ID. Raises Refused."""
    errors = []
    prefix = f"{where}: " if where else ""
    rec = {"kind": kind, "subject": subject, "created": now,
           "source_commit": source["commit"], "source_dirty": source["dirty"]}
    rec["decided_by"] = _one_line(decided_by, prefix + "--decided-by", errors)
    if not isinstance(rationale, str) or not el.normalize_rationale(rationale):
        errors.append(prefix + "a reason (rationale) is required")
    else:
        rec["rationale"] = el.normalize_rationale(rationale)
    rec["capabilities"] = _ids(capabilities, el.CAPABILITY_ID, prefix + "capability", errors)
    rec["findings"] = _ids(findings, el.FINDING_ID, prefix + "finding", errors)
    if verdict_line is not None:
        rec["verdict_line"] = verdict_line
    rec["supersedes"] = _ids(supersedes, el.DECISION_ID, prefix + "--supersedes", errors)
    rec["expires"] = _date(expires, prefix + "--expires", errors)
    if origin is not None:
        rec["origin"] = origin
    if errors:
        raise Refused(errors)
    rec = {k: v for k, v in rec.items() if v not in (None, [])}
    rec["id"] = el.decision_id(rec)
    return rec


# --- planning and writing ----------------------------------------------------------

def plan(new, records, today):
    """Split new records into (to_write, existing); raise Refused when one
    would contradict an active decision or supersede a wrong one. Checked
    for the whole batch before anything is written."""
    states = el.decision_states(records, today)
    by_id = {r["id"]: r for r in records}
    to_write, existing, errors, seen = [], [], [], {}
    for rec in new:
        if rec["id"] in by_id:
            state, by = states[rec["id"]]
            existing.append({"id": rec["id"], "file": by_id[rec["id"]]["path"], "state": state,
                             "superseded_by": by})
            continue
        if rec["id"] in seen:
            continue
        topic = el._topic(rec)
        twin = [r for r in seen.values() if el._topic(r) == topic]
        if twin:
            errors.append(f"{rec['subject']}: two different decisions on the same topic in one run "
                          f"({twin[0]['id']}, {rec['id']})")
            continue
        sups = rec.get("supersedes") or []
        bad = [f"--supersedes {sup}: no such decision" for sup in sups if sup not in by_id]
        bad += [f"{sup} is already superseded by {', '.join(states[sup][1])}; supersede that one instead"
                for sup in sups if sup in by_id and states[sup][0] == "superseded"]
        if bad:
            errors += [f"{rec['subject']}: {b}" for b in bad]
            continue
        clash = [r["id"] for r in el.conflicts(rec, records, states) if r["id"] not in sups]
        if clash:
            errors.append(f"{rec['subject']}: {', '.join(clash)} " + ("is" if len(clash) == 1 else "are")
                          + " active on the same topic; to replace, record this with "
                          + " ".join(f"--supersedes {c}" for c in sorted(set(sups) | set(clash))))
            continue
        seen[rec["id"]] = rec
        to_write.append(rec)
    if errors:
        raise Refused(errors)
    return to_write, existing


def commit(ev, to_write, now, version, source):
    """Write the records and their log lines, then refresh the views."""
    written = []
    for rec in to_write:
        path = el.write_decision(ev, rec, version, PRODUCER)
        ei.append_log(ev, ei.decision_log_entry(now, version, source, rec, path))
        written.append({"id": rec["id"], "file": path, "kind": rec["kind"], "subject": rec["subject"],
                        "supersedes": rec.get("supersedes") or []})
    views = []
    if written:
        log_path, log_text, _ = ei.render_log(ev, version)
        rendered = [(log_path, log_text)]
        # Without INDEX.md the navigation layer hasn't been built; writing
        # part of it here would leave links to area indexes that don't exist.
        if os.path.exists(ei._full(ev, "INDEX.md")):
            files = ei.evidence_files(ev)
            index = ei._load_json(ei._full(ev, "index.json"))
            freshness = index.get("freshness") if isinstance(index, dict) else None
            rendered += ei.render_overview(ev, version, files, et.build_tree(ev), freshness)[0]
        for path, text in rendered:
            if ei._write_if_changed(ei._full(ev, path), text) == "written":
                views.append(path)
    return written, sorted(views)


# --- fp-review import ----------------------------------------------------------------

def _origin(ev, path):
    """`path@sha256:<12 hex>`, with the path relative to the project root, or
    just the file name when it lies outside: an absolute path from someone's
    machine has no place in committed evidence."""
    _, configured = ei._context(ev, None)
    root = os.path.realpath(ei._project_root(ev, configured))
    full = os.path.realpath(path)
    try:
        rel = os.path.relpath(full, root)
    except ValueError:  # another drive on Windows
        rel = None
    if rel is None or rel == os.pardir or rel.startswith(os.pardir + os.sep) or os.path.isabs(rel):
        rel = os.path.basename(full)
    return rel.replace(os.sep, "/") + "@sha256:" + el.short_hash(el.content_hash(full))


def read_fp_review(path):
    """The entries of an fp-review file: a JSON array of entries, or an
    object with a `decisions` array, or a reviewed vulnerability catalog
    (an object with a `vulnerabilities` array)."""
    with open(path, encoding="utf-8-sig") as fh:
        data = json.load(fh)
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        for key in ("decisions", "vulnerabilities"):
            if isinstance(data.get(key), list):
                return data[key]
    raise ValueError("expected a JSON array, or an object with a `decisions` or `vulnerabilities` array")


def import_records(ev, path, decided_by, now, source):
    """(records, skipped). Entries that aren't review decisions (open, or a
    status such as `fixed`) are skipped with the reason; a malformed
    reviewed entry refuses the whole import."""
    try:
        entries = read_fp_review(path)
    except (OSError, ValueError) as exc:
        raise Refused([f"{path}: {exc}"])
    origin = _origin(ev, path)
    records, skipped, errors = [], [], []
    for n, entry in enumerate(entries, 1):
        where = f"entry {n}"
        if not isinstance(entry, dict):
            errors.append(f"{where}: not an object")
            continue
        fid = entry.get("id")
        if isinstance(fid, str) and el.FINDING_ID.match(fid):
            where = f"entry {n} ({fid})"
        else:
            errors.append(f"{where}: `id` must be a finding ID such as V-014: {fid!r}")
            continue
        status = str(entry.get("status") or "open").lower()
        if status not in STATUS_TO_KIND:
            reason = "open" if status == "open" else \
                f"status {status!r} is not a review decision ({', '.join(STATUS_TO_KIND)})"
            skipped.append({"id": fid, "reason": reason})
            continue
        caps = entry.get("capabilities")
        if caps is None:
            caps = [entry["capability"]] if entry.get("capability") is not None else []
        if not isinstance(caps, list):
            errors.append(f"{where}: `capabilities` must be a list")
            continue
        sups = entry.get("supersedes")
        if isinstance(sups, str):
            sups = [sups]
        if sups is not None and not isinstance(sups, list):
            errors.append(f"{where}: `supersedes` must be a decision ID or a list of them")
            continue
        try:
            records.append(build(
                STATUS_TO_KIND[status], fid, rationale=entry.get("rationale"),
                decided_by=entry.get("decided_by", decided_by), now=now, source=source,
                capabilities=caps, findings=[fid], supersedes=sups or (),
                expires=entry.get("expires"), origin=origin, where=where))
        except Refused as exc:
            errors += exc.errors
    if errors:
        raise Refused(errors)
    return records, skipped


# --- list -----------------------------------------------------------------------------

def list_decisions(ev, today, state=None, kind=None, capability=None, finding=None, conflicts_only=False):
    """(rows, problems, conflict groups). A row in conflict carries
    `conflicts_with`: the other active decisions on its topic."""
    records, problems = el.read_decisions(ev)
    states = el.decision_states(records, today)
    groups = el.conflict_groups(records, states)
    clashing = {i: [j for j in g if j != i] for g in groups for i in g}
    out = []
    for r in records:
        st, by = states[r["id"]]
        if conflicts_only and r["id"] not in clashing:
            continue
        if state not in (None, "all") and st != state:
            continue
        if kind and r["kind"] != kind:
            continue
        if capability and capability not in (r.get("capabilities") or []) \
                and not (r["kind"] == "gate-waiver" and r["subject"] == capability):
            continue
        if finding and finding not in (r.get("findings") or []):
            continue
        row = {"id": r["id"], "state": st, "kind": r["kind"], "subject": r["subject"], "file": r["path"],
               "created": r["created"], "decided_by": r["decided_by"]}
        for key in ("capabilities", "findings", "verdict_line", "locked", "supersedes", "expires", "origin"):
            if r.get(key):
                row[key] = r[key]
        if by:
            row["superseded_by"] = by
        if r["id"] in clashing:
            row["conflicts_with"] = clashing[r["id"]]
        if not r["intact"]:
            row["intact"] = False
        out.append(row)
    return out, problems, groups


# --- CLI ------------------------------------------------------------------------------

def _parser():
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--evidence-dir", default="evidence")
    common.add_argument("--format", choices=("json", "text"), default="json")
    common.add_argument("--now", help=argparse.SUPPRESS)
    writing = argparse.ArgumentParser(add_help=False)
    writing.add_argument("--decided-by", required=True,
                         help="who decided: free text; a role (`security lead`) is better than a name")
    writing.add_argument("--codebase", help="analyzed code (default: context.json project.codebase_path)")
    single = argparse.ArgumentParser(add_help=False)
    single.add_argument("--reason", required=True, help="the rationale; becomes the record's body")
    single.add_argument("--supersedes", action="append", default=[],
                        help="ID of a decision this one replaces; repeat for several")
    single.add_argument("--expires", help="last day the decision applies (YYYY-MM-DD)")
    sub = p.add_subparsers(dest="cmd", required=True)
    rec = sub.add_parser("record", parents=[common, writing, single], help="a decision on one finding")
    rec.add_argument("--kind", required=True, choices=el.FINDING_KINDS)
    rec.add_argument("--finding", required=True, help="finding ID, e.g. V-014 or T-BC-003-004")
    rec.add_argument("--capability", action="append", default=[], help="BC-NNN; repeat for several")
    waive = sub.add_parser("waive", parents=[common, writing, single], help="waive one gate line")
    waive.add_argument("--capability", required=True, help="BC-NNN")
    waive.add_argument("--verdict-line", required=True, help="the BROWNKIT-GATE v1 line, verbatim")
    imp = sub.add_parser("import-fp-review", parents=[common, writing], help="import an fp-review file")
    imp.add_argument("--file", required=True)
    lst = sub.add_parser("list", parents=[common], help="list decisions")
    lst.add_argument("--state", choices=STATES + ("all",), default="all")
    lst.add_argument("--kind", choices=el.DECISION_KINDS)
    lst.add_argument("--capability")
    lst.add_argument("--finding")
    lst.add_argument("--conflicts", action="store_true",
                     help="only decisions in conflict (two in force on one topic)")
    return p


def _emit(args, payload, text):
    if args.format == "json":
        json.dump(payload, sys.stdout, indent=2, ensure_ascii=False)
        sys.stdout.write("\n")
    else:
        sys.stdout.write(text)


def _text_write(payload):
    lines = []
    for w in payload.get("recorded", []):
        lines.append(f"recorded {w['id']} ({w['kind']} {w['subject']}): {w['file']}"
                     + (f", supersedes {', '.join(w['supersedes'])}" if w.get("supersedes") else ""))
    for e in payload.get("exists", []):
        lines.append(f"exists {e['id']} ({e['state']}): {e['file']}"
                     + (f"; superseded by {', '.join(e['superseded_by'])}" if e["superseded_by"] else ""))
    for s in payload.get("skipped", []):
        lines.append(f"skipped {s['id']}: {s['reason']}")
    for e in payload.get("errors", []):
        lines.append(f"refused: {e}")
    return "\n".join(lines) + "\n" if lines else "nothing to record\n"


def main(argv=None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = _parser()
    args = parser.parse_args(argv)
    try:
        now = el.now(args.now)
    except ValueError:
        parser.error(f"--now / BROWNKIT_NOW is not an ISO-8601 timestamp: {args.now or os.environ.get('BROWNKIT_NOW')}")
    ev = args.evidence_dir
    initialized = et._is_initialized(ev)

    if args.cmd == "list":
        rows, problems, groups = list_decisions(ev, now[:10], args.state, args.kind, args.capability,
                                                args.finding, args.conflicts) if initialized else ([], [], [])
        payload = {"v": OUTPUT_VERSION, "initialized": initialized, "today": now[:10],
                   "decisions": rows, "conflicts": groups, "problems": problems}
        text = "".join(f"{r['id']} {r['state']:<10} {r['kind']} {r['subject']} ({r['created'][:10]}, "
                       f"{r['decided_by']})" + (f" expires {r['expires']}" if r.get("expires") else "")
                       + (f" CONFLICT with {', '.join(r['conflicts_with'])}" if r.get("conflicts_with") else "")
                       + "\n" for r in rows) or "no decisions\n"
        text += "".join(f"conflict: {', '.join(g)}: record one decision with --supersedes for each\n"
                        for g in groups)
        text += "".join(f"problem: {p['path']}: {p['problem']}\n" for p in problems)
        _emit(args, payload, text)
        return 0

    if not initialized:
        payload = {"v": OUTPUT_VERSION, "initialized": False, "evidence_dir": ev,
                   "errors": ["the evidence folder isn't initialized; run /speckit.brownkit.init first"]}
        _emit(args, payload, _text_write(payload))
        return 1

    version = el.extension_version()
    codebase, _, root = el.context_paths(ev, args.codebase)
    source = el.source_state(codebase, exclude=[ev], scope=ef.scope(codebase, root, ev))
    try:
        skipped = []
        if args.cmd == "record":
            new = [build(args.kind, args.finding.strip(), rationale=args.reason, decided_by=args.decided_by,
                         now=now, source=source, capabilities=args.capability, findings=[args.finding],
                         supersedes=args.supersedes, expires=args.expires)]
        elif args.cmd == "waive":
            cap = args.capability.strip()
            line = args.verdict_line.strip()
            m = el.WAIVABLE_LINE.match(line)
            if "\n" in line or not m:
                raise Refused(["--verdict-line must be one BROWNKIT-GATE v1 BLOCK or WARN line, verbatim"])
            if m.group(1) != cap:
                raise Refused([f"--verdict-line is for {m.group(1)}, not {cap}"])
            new = [build("gate-waiver", cap, rationale=args.reason, decided_by=args.decided_by, now=now,
                         source=source, capabilities=[cap], verdict_line=line,
                         supersedes=args.supersedes, expires=args.expires)]
        else:
            new, skipped = import_records(ev, args.file, args.decided_by, now, source)
        records, _ = el.read_decisions(ev)
        to_write, existing = plan(new, records, now[:10])
    except Refused as exc:
        payload = {"v": OUTPUT_VERSION, "initialized": True, "recorded": [], "errors": exc.errors}
        _emit(args, payload, _text_write(payload))
        return 1
    written, views = commit(ev, to_write, now, version, source)
    payload = {"v": OUTPUT_VERSION, "initialized": True, "recorded": written, "exists": existing,
               "skipped": skipped, "views_written": views, "errors": []}
    _emit(args, payload, _text_write(payload))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
