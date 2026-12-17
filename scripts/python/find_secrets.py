#!/usr/bin/env python3
"""Scan the repository for hard-coded credential patterns (SS1 support).

Regex-only. Reports file:line + pattern name + a masked snippet. This is a
starting set — known false-positive-prone patterns like `password=...` are
included at LOW confidence and should be triaged in `/assess`.

Secret values never leave this script. Every span a pattern identifies as
the secret (the token itself, or the value of a `password = "..."`
assignment) is replaced by `<REDACTED:pattern-name>` before the snippet is
built; key names stay readable so a reviewer can still triage the finding.
Evidence records the location and the type of a secret, never its value:
evidence is committed, pasted into reports and handed to other teams.

Modes:

  --root DIR       scan source code (default mode). Left out: VCS data,
                   installed dependencies, tool caches, `.specify/` and
                   the evidence dir (`--evidence-dir`, default
                   `evidence`). build/, bin/, out/, dist/ and vendor/ are
                   scanned: a secret committed there is a leak too
                   (scan_scope.SECRET_SCAN_SKIP_DIRS). Output JSON:
                   { "schema_version", "root", "scanned_files",
                     "findings": [ { "pattern", "confidence", "file",
                                     "line", "snippet" } ] }
  --check PATH...  look for secret values in files already written (files
                   or folders; folders are walked, every text file is
                   read). Output: { "schema_version", "mode": "check",
                   "files_checked", "hits": [ { "file", "line",
                   "pattern" } ] }. The value is never printed. Exit 1
                   when there is any hit.
  --mask PATH...   replace those values in place with
                   `<REDACTED:pattern-name>`. A file is rewritten only when
                   something changed, so a second run changes nothing. A
                   JSON file that parsed before masking must still parse
                   after it, and a file must be valid UTF-8; otherwise it
                   is left alone and listed in `errors`. Files are
                   replaced through a temp file and keep their mode.

Exit codes: 0 ok; 1 `--check` found secret values, or `--mask` could not
mask a file; 2 a path does not exist.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import re
import stat
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import scan_scope  # noqa: E402

# Each pattern: (name, regex, confidence). A named group `v` marks the
# secret value inside the match (the rest, such as a key name or a URL
# scheme, stays readable); a pattern without `v` is a token that is a
# secret as a whole. Quotes may be JSON-escaped (`\"`): evidence is mostly
# JSON, and an agent that copies `password = "x"` into a JSON string
# writes `password = \"x\"`. A quoted key (`"password": "x"`, as in a
# JSON config) counts like a bare one. Values never include a backslash or
# a quote, so masking can't split a JSON escape sequence.
PATTERNS = [
    ("aws-access-key",        r"\bAKIA[0-9A-Z]{16}\b",                                   "HIGH"),
    ("aws-secret-key",        r"(?i)aws(.{0,20})?(secret|private)?.{0,20}?[=:]\s*\\?['\"]?(?P<v>[A-Za-z0-9/+=]{40})\\?['\"]?", "MEDIUM"),
    ("github-pat-classic",    r"\bghp_[A-Za-z0-9]{36}\b",                                "HIGH"),
    ("github-pat-fine",       r"\bgithub_pat_[A-Za-z0-9_]{80,}\b",                       "HIGH"),
    ("github-oauth",          r"\bgho_[A-Za-z0-9]{36}\b",                                "HIGH"),
    ("github-server",         r"\bghs_[A-Za-z0-9]{36}\b",                                "HIGH"),
    ("github-refresh",        r"\bghr_[A-Za-z0-9]{36}\b",                                "HIGH"),
    ("slack-token",           r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b",                       "HIGH"),
    ("google-api-key",        r"\bAIza[0-9A-Za-z_\-]{35}\b",                             "HIGH"),
    ("stripe-live-key",       r"\bsk_live_[0-9a-zA-Z]{24,}\b",                           "HIGH"),
    ("stripe-pub-key",        r"\bpk_live_[0-9a-zA-Z]{24,}\b",                           "MEDIUM"),
    ("private-key-pem",       r"-----BEGIN (RSA|EC|OPENSSH|PGP|DSA)? ?PRIVATE KEY-----", "HIGH"),
    ("jdbc-inline-password",  r"jdbc:[^\"'\s]+password=(?P<v>[^\"'\s&\\]+)",             "MEDIUM"),
    ("generic-password-assign", r"(?i)(password|passwd|pwd)\\?['\"]?\s*[:=]\s*\\?['\"](?P<v>[^'\"\\]{6,}?)\\?['\"]", "LOW"),
    ("generic-secret-assign",   r"(?i)(api[-_]?key|secret|token)\\?['\"]?\s*[:=]\s*\\?['\"](?P<v>[A-Za-z0-9_\-]{16,})\\?['\"]", "LOW"),
    ("basic-auth-url",        r"https?://[^/\s:]+:(?P<v>[^/\s@'\"\\]+)@",                "HIGH"),
]

COMPILED = [(name, re.compile(pat), conf) for name, pat, conf in PATTERNS]

# The PEM header line holds no secret: it is reported as a location when
# scanning code, but only a key *body* counts as a value in --check/--mask.
# A body is never "everything up to the END marker": evidence names the
# header as a location ("found <the BEGIN line> in config:7"), and
# treating the text after it as key material would make --mask wipe the
# rest of the file. So a body starts only where the header
# ends its line, or is followed by a `\n` escape inside a JSON string, and
# it is only what looks like key material right there:
# - lines mode: the consecutive lines made of base64 characters alone
#   (`Proc-Type:`/`DEK-Info:` headers and blank lines may come first, as in
#   an encrypted PEM);
# - escaped mode: the run of base64 characters and `\n`/`\r\n` escapes,
#   which stops at the closing quote of the string.
PEM_PATTERN = "private-key-pem"
PEM_HEADER = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")
PEM_ESCAPED_BODY = re.compile(r"(?:\\r\\n|\\n)+(?P<v>(?:[A-Za-z0-9+/=]|\\r\\n|\\n)*[A-Za-z0-9+/=])")
PEM_DATA_LINE = re.compile(r"[ \t]*[A-Za-z0-9+/=]+[ \t]*\r?")
PEM_PREAMBLE_LINE = re.compile(r"[ \t]*(?:(?:Proc-Type|DEK-Info):[^\n]*)?\r?")
KEY_MATERIAL = re.compile(r"[A-Za-z0-9+/=]{16,}")

# What masking writes, and what --check therefore must not count again: a
# masked `password = "<REDACTED:...>"` still has the shape of an assignment.
REDACTION = re.compile(r"<REDACTED(?::[a-z0-9-]+)?>")
LONG_RUN = re.compile(r"[A-Za-z0-9/_+=\-]{16,}")

TEXT_EXTS = {
    ".java", ".kt", ".scala", ".groovy", ".py", ".ts", ".tsx", ".js", ".jsx",
    ".mjs", ".cjs", ".cs", ".fs", ".go", ".rs", ".rb", ".php", ".swift",
    ".yml", ".yaml", ".json", ".toml", ".ini", ".conf", ".config", ".env",
    ".properties", ".xml", ".sh", ".bash", ".ps1", ".tf", ".bicep", ".sql",
}


MAX_FILE_BYTES = 2 * 1024 * 1024


def _token(name: str) -> str:
    return f"<REDACTED:{name}>"


def value_spans(text: str) -> list[tuple[int, int, str]]:
    """(start, end, pattern) of every secret value in `text`, merged and
    sorted. Patterns are applied per line, as when scanning code, so an
    unclosed quote can't swallow the rest of a file; PEM key bodies are
    found across lines. Spans that are already a redaction token are not
    values."""
    spans = []
    offset = 0
    for line in text.splitlines(keepends=True):
        for name, pat, _ in COMPILED:
            if name == PEM_PATTERN:
                continue
            for m in pat.finditer(line):
                group = "v" if "v" in pat.groupindex else 0
                start, end = m.span(group)
                if start < 0 or REDACTION.fullmatch(m.group(group)):
                    continue
                spans.append((offset + start, offset + end, name))
        offset += len(line)
    for m in PEM_HEADER.finditer(text):
        body = _pem_body(text, m.end())
        if body and KEY_MATERIAL.search(text[body[0]:body[1]]):
            spans.append((body[0], body[1], PEM_PATTERN))
    spans.sort()
    merged: list[tuple[int, int, str]] = []
    for start, end, name in spans:
        if merged and start < merged[-1][1]:
            prev = merged[-1]
            merged[-1] = (prev[0], max(prev[1], end), prev[2])
        else:
            merged.append((start, end, name))
    return merged


def _pem_body(text: str, pos: int):
    """(start, end) of the key body after a PEM header ending at `pos`, or
    None. See the comment above PEM_PATTERN for the two shapes a body can take."""
    escaped = PEM_ESCAPED_BODY.match(text, pos)
    if escaped:
        return escaped.span("v")
    eol = text.find("\n", pos)
    if eol < 0 or text[pos:eol].strip():
        return None   # the header doesn't end its line: a mention, not a key
    start = end = None
    line_start = eol + 1
    while line_start < len(text):
        line_end = text.find("\n", line_start)
        line_end = len(text) if line_end < 0 else line_end
        line = text[line_start:line_end]
        if PEM_DATA_LINE.fullmatch(line):
            stripped = line.strip()
            first = line_start + line.index(stripped)
            start = first if start is None else start
            end = first + len(stripped)
        elif start is not None or not PEM_PREAMBLE_LINE.fullmatch(line):
            break
        line_start = line_end + 1
    return None if start is None else (start, end)


def mask_text(text: str) -> str:
    """`text` with every secret value replaced by its redaction token."""
    for start, end, name in reversed(value_spans(text)):
        text = text[:start] + _token(name) + text[end:]
    return text


def _snippet(line: str) -> str:
    # Mask what the patterns know first, then any other long token-like run
    # (whole, never leaving a prefix), skipping the redaction tokens. Cut
    # last, so a cut can't expose the part of a value the mask would cover.
    masked = mask_text(line.strip())
    parts = REDACTION.split(masked)
    tokens = REDACTION.findall(masked)
    out = LONG_RUN.sub("<REDACTED>", parts[0])
    for tok, part in zip(tokens, parts[1:]):
        out += tok + LONG_RUN.sub("<REDACTED>", part)
    return out if len(out) <= 200 else out[:197] + "..."


def _iter_files(root: Path, evidence_dir: str = scan_scope.DEFAULT_EVIDENCE_DIR):
    for path in scan_scope.walk(root, evidence_dir, scan_scope.SECRET_SCAN_SKIP_DIRS):
        if not path.is_file():
            continue
        if path.suffix.lower() not in TEXT_EXTS and path.name not in {".env", "Dockerfile"}:
            continue
        try:
            if path.stat().st_size > MAX_FILE_BYTES:
                continue
        except OSError:
            continue
        yield path


def scan(root: Path, evidence_dir: str = scan_scope.DEFAULT_EVIDENCE_DIR) -> dict:
    root = root.resolve()
    findings = []
    scanned = 0
    for path in _iter_files(root, evidence_dir):
        scanned += 1
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for i, line in enumerate(text.splitlines(), 1):
            for name, pat, conf in COMPILED:
                if pat.search(line):
                    findings.append({
                        "pattern": name,
                        "confidence": conf,
                        "file": str(path.relative_to(root)),
                        "line": i,
                        "snippet": _snippet(line),
                    })
    return {
        "schema_version": "1.0",
        "root": str(root),
        "scanned_files": scanned,
        "findings": findings,
    }


# --check / --mask ----------------------------------------------------------

def _text_files(paths) -> list[tuple[str, str]]:
    """(display path, real path) of every file under `paths`, sorted.
    Display paths use `/` and start with the path as given. Every file
    counts, whatever its extension: evidence holds .md, .json, .jsonl and
    anything an agent chose to write; binary files are skipped when read."""
    out = []
    for p in paths:
        if os.path.isfile(p):
            out.append((p.replace(os.sep, "/"), p))
            continue
        for dirpath, dirnames, files in os.walk(p):
            dirnames.sort()
            for name in sorted(files):
                full = os.path.join(dirpath, name)
                out.append((full.replace(os.sep, "/"), full))
    return out


def _read_text(path: str):
    """(text, is_utf8), or None for a file that is unreadable, too big or
    binary. A file that isn't valid UTF-8 is still decoded (bad bytes
    become U+FFFD) so --check can see a value in it, but --mask must never
    write that text back: every bad byte would be replaced."""
    try:
        with open(path, "rb") as fh:
            raw = fh.read(MAX_FILE_BYTES + 1)
    except OSError:
        return None
    if len(raw) > MAX_FILE_BYTES or b"\0" in raw:
        return None
    try:
        return raw.decode("utf-8"), True
    except UnicodeDecodeError:
        return raw.decode("utf-8", errors="replace"), False


def _replace_file(path: str, text: str) -> None:
    """Write `text` to `path` through a temp file in the same folder and
    os.replace, so an interrupted run leaves the old file whole. The new
    file keeps the old one's permission bits."""
    mode = stat.S_IMODE(os.stat(path).st_mode)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path) or ".", prefix=".find-secrets-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as fh:
            fh.write(text)
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def _line_of(text: str, pos: int) -> int:
    return text.count("\n", 0, pos) + 1


def check_text(text: str) -> list[tuple[int, str]]:
    """(line, pattern) of each secret value in `text`, one per line and
    pattern."""
    seen = []
    for start, _, name in value_spans(text):
        hit = (_line_of(text, start), name)
        if hit not in seen:
            seen.append(hit)
    return seen


def check_paths(paths) -> dict:
    hits, checked = [], 0
    for shown, full in _text_files(paths):
        read = _read_text(full)
        if read is None:
            continue
        text = read[0]
        checked += 1
        hits += [{"file": shown, "line": line, "pattern": name} for line, name in check_text(text)]
    return {"schema_version": "1.0", "mode": "check", "files_checked": checked, "hits": hits}


def mask_paths(paths) -> dict:
    masked, written, errors = [], [], []
    for shown, full in _text_files(paths):
        read = _read_text(full)
        if read is None:
            continue
        text, is_utf8 = read
        hits = check_text(text)
        if not hits:
            continue
        if not is_utf8:
            errors.append({"file": shown, "error": "not valid UTF-8; mask it by hand"})
            continue
        new = mask_text(text)
        if full.lower().endswith(".json"):
            try:
                json.loads(text)
                parsed_before = True
            except ValueError:
                parsed_before = False
            if parsed_before:
                try:
                    json.loads(new)
                except ValueError:
                    errors.append({"file": shown, "error": "masking would break the JSON; mask it by hand"})
                    continue
        _replace_file(full, new)
        written.append(shown)
        masked += [{"file": shown, "line": line, "pattern": name} for line, name in hits]
    return {"schema_version": "1.0", "mode": "mask", "masked": masked,
            "files_written": written, "errors": errors}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--root", default=None, help="Project root to scan (default: current directory).")
    mode.add_argument("--check", nargs="+", metavar="PATH",
                      help="Report secret values in these files or folders (never the values).")
    mode.add_argument("--mask", nargs="+", metavar="PATH",
                      help="Replace secret values in these files or folders in place.")
    ap.add_argument("--evidence-dir", default=scan_scope.DEFAULT_EVIDENCE_DIR,
                    help="With --root: BrownKit's evidence dir, left out of the scan (default: evidence).")
    args = ap.parse_args(argv)

    targets = args.check or args.mask
    if targets:
        missing = [p for p in targets if not os.path.exists(p)]
        if missing:
            print(json.dumps({"error": f"not found: {', '.join(missing)}"}), file=sys.stderr)
            return 2
        result = check_paths(targets) if args.check else mask_paths(targets)
        code = 1 if result.get("hits") or result.get("errors") else 0
    else:
        result, code = scan(Path(args.root or "."), args.evidence_dir), 0
    json.dump(result, sys.stdout, indent=2)
    sys.stdout.write("\n")
    return code


if __name__ == "__main__":
    raise SystemExit(main())
