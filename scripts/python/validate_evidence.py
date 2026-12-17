#!/usr/bin/env python3
"""Mechanical portion of the `/finish` 14-point acceptance check.

Verifies what can be verified without LLM judgment: artifact presence, JSON
well-formedness, BC-NNN reference integrity, driver-count bounds, file
existence in handoff bundles. Items that require interpretation (e.g., "are
drivers specific and non-generic?") are reported as `needs-review`.

The output also carries `advisories[]`: warnings that never change a
criterion or the exit code. `freshness` advisories name each area whose
evidence is `stale` or `unknown` (see evidence_freshness); `gitattributes`
advisories flag an evidence/.gitattributes without `eol=lf` or
`log.jsonl merge=union`.

Exit codes:
  0  — all mechanical checks pass or `needs-review`.
  1  — any mechanical check fails AND `--strict` was set.
  2  — evidence directory missing or unreadable.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import find_secrets  # noqa: E402

BC_ID = re.compile(r"\bBC-\d{3}(?:-\d{2})?\b")


def _load_json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        return {"__error__": str(e)}


COVERAGE_LABEL = re.compile(
    r"File-to-capability coverage:\s*(\d{1,3}(?:\.\d+)?)\s*%", re.IGNORECASE
)


def _is_fraction(value) -> bool:
    """True iff value is a real (non-bool) number in [0, 1].

    `isinstance(x, (int, float))` is also `True` for `bool` in Python, and
    discover.md:137 defines both `actual` and `target` as fractions in
    [0,1] -- a sidecar that instead reports a percentage (e.g. `93` meaning
    93%, or a `bool`) must not be trusted as a fraction, or the coverage
    check silently computes a percentage 100x too large or too small.
    """
    return isinstance(value, (int, float)) and not isinstance(value, bool) \
        and 0 <= value <= 1


def _coverage_figure(evidence: Path):
    """Resolve file-to-capability coverage.

    Prefers the machine-readable sidecar, falls back to an explicitly
    labeled line. Never scans for a bare percentage: coverage.md also
    carries orphan rates, and a positional match reads the wrong number.

    `actual` and `target` are only trusted when they are real numbers (not
    `bool`) in [0, 1], per discover.md:137. An out-of-range or wrong-shape
    `actual` (e.g. `93` instead of `0.93`) falls through to the labeled-line
    fallback in coverage.md rather than being scaled into a nonsense
    percentage. An out-of-range `target` is dropped so the caller's 90.0
    default applies, rather than deriving a bogus threshold from it.

    Returns (percent, target_percent, orphans, source).
    """
    summary = evidence / "discovery/coverage-summary.json"
    if summary.exists():
        data = _load_json(summary)
        actual = data.get("actual") if isinstance(data, dict) else None
        if _is_fraction(actual):
            target = data.get("target")
            return (
                actual * 100,
                target * 100 if _is_fraction(target) else None,
                data.get("orphans"),
                "coverage-summary.json",
            )

    coverage_md = evidence / "discovery/coverage.md"
    if coverage_md.exists():
        match = COVERAGE_LABEL.search(
            coverage_md.read_text(encoding="utf-8", errors="ignore")
        )
        if match:
            return float(match.group(1)), None, None, "coverage.md labeled line"

    return None, None, None, None


def check(evidence: Path) -> list[dict]:
    results: list[dict] = []

    def add(num: int, title: str, status: str, detail: str = "") -> None:
        results.append({"id": num, "title": title, "status": status, "detail": detail})

    # Criterion 1–2: security + QA context
    domain_model = evidence / "discovery/domain-model.md"
    qa_context = evidence / "qa/qa-context.json"
    if not domain_model.exists():
        add(1, "Security context per capability", "fail", "domain-model.md missing")
        add(2, "QA context per capability", "fail", "domain-model.md missing")
    else:
        text = domain_model.read_text(encoding="utf-8", errors="ignore")
        sec_blocks = text.count("Security Context")
        qa_blocks = text.count("QA Context")
        add(1, "Security context per capability",
            "needs-review" if sec_blocks else "fail",
            f"Security Context sections: {sec_blocks}")
        add(2, "QA context per capability",
            "pass" if qa_context.exists() else "fail",
            f"qa-context.json {'present' if qa_context.exists() else 'missing'}; "
            f"QA Context sections in domain-model: {qa_blocks}")

    # Criterion 3: STRIDE files
    threats_dir = evidence / "security/threats"
    threat_files = sorted(threats_dir.glob("BC-*.json")) if threats_dir.exists() else []
    add(3, "STRIDE threat model per capability",
        "pass" if threat_files else "fail",
        f"{len(threat_files)} threat file(s) in {threats_dir}")

    # Criterion 4: vulnerabilities mapped
    vuln_path = evidence / "security/vulnerabilities/catalog.json"
    if vuln_path.exists():
        data = _load_json(vuln_path)
        if "__error__" in data:
            add(4, "Vulnerabilities mapped to code and capability", "fail", data["__error__"])
        else:
            items = data if isinstance(data, list) else data.get("vulnerabilities", [])
            bad = [v for v in items
                   if not (v.get("location", {}).get("file") and v.get("capability"))]
            add(4, "Vulnerabilities mapped to code and capability",
                "pass" if not bad else "fail",
                f"{len(items)} total; {len(bad)} missing location or capability")
    else:
        add(4, "Vulnerabilities mapped to code and capability", "n/a",
            "catalog.json absent (run /assess)")

    # Criterion 5: security risk scores cover every L1
    risk = evidence / "security/risk-scores.json"
    l1 = evidence / "discovery/l1-capabilities.md"
    if risk.exists() and l1.exists():
        ids_in_l1 = set(BC_ID.findall(l1.read_text(encoding="utf-8")))
        l1_only = {x for x in ids_in_l1 if x.count("-") == 1}
        scored, malformed = set(), 0
        data = _load_json(risk)
        if "__error__" not in data:
            entries = data if isinstance(data, list) else data.get("capabilities", [])
            # Each entry names its capability as `capability`, like every
            # other per-capability file (commands/assess.md); `id` is the
            # spelling older evidence used. Either counts, `capability` first.
            # An entry with neither key can't be counted; it is reported in
            # the detail, not silently dropped.
            for e in entries:
                cid = None
                if isinstance(e, dict):
                    cid = next((v for v in (e.get("capability"), e.get("id")) if isinstance(v, str) and v), None)
                if cid:
                    scored.add(cid)
                else:
                    malformed += 1
        missing = l1_only - scored
        detail = f"missing: {sorted(missing)}" if missing else f"{len(scored)} scored"
        if malformed:
            detail += f"; {malformed} malformed {'entry' if malformed == 1 else 'entries'} skipped"
        add(5, "Security risk scoring for all L1 capabilities",
            "pass" if not missing else "fail", detail)
    else:
        add(5, "Security risk scoring for all L1 capabilities", "n/a", "risk-scores.json or l1-capabilities.md absent")

    # Criterion 6: QA risk scoring (unknown allowed)
    qa_risk = evidence / "qa/qa-risk-scores.json"
    add(6, "QA risk scoring complete or explicitly unknown",
        "pass" if qa_risk.exists() else "n/a",
        "qa-risk-scores.json present" if qa_risk.exists() else "absent (run /assess)")

    # Criterion 7: unified composite drivers 1..3
    unified = evidence / "risk/unified-risk-map.json"
    if unified.exists():
        data = _load_json(unified)
        bad = []
        caps = data.get("capabilities", []) if isinstance(data, dict) else []
        for cap in caps:
            drivers = (cap.get("unified") or {}).get("drivers") \
                   or (cap.get("risk_score") or {}).get("drivers") \
                   or cap.get("drivers") or []
            if not (1 <= len(drivers) <= 3):
                bad.append((cap.get("id"), len(drivers)))
        add(7, "Unified composite has 1-3 drivers per capability",
            "pass" if not bad else "fail",
            f"out-of-range: {bad}" if bad else f"{len(caps)} capabilities validated")
    else:
        add(7, "Unified composite has 1-3 drivers per capability", "n/a", "unified-risk-map.json absent")

    # Criterion 8: requires human review (specificity of evidence)
    add(8, "Findings traceable with confidence levels", "needs-review",
        "sample-check that findings include file/line + confidence")

    # Criterion 9: cross-capability file
    xcap = evidence / "security/cross-capability-risks.json"
    add(9, "Cross-capability risks identified",
        "pass" if xcap.exists() else "n/a",
        "cross-capability-risks.json present" if xcap.exists() else "absent (run /assess)")

    # Criterion 10: file-to-capability coverage
    pct, target_pct, orphans, source = _coverage_figure(evidence)
    threshold = target_pct if target_pct is not None else 90.0
    if pct is None:
        if not (evidence / "discovery/coverage.md").exists():
            add(10, "File-to-capability coverage >= target", "fail",
                "coverage.md missing")
        else:
            add(10, "File-to-capability coverage >= target", "needs-review",
                "no coverage-summary.json and no labeled "
                "'File-to-capability coverage: N%' line in coverage.md")
    elif pct >= threshold:
        add(10, "File-to-capability coverage >= target", "pass",
            f"reported: {pct:.1f}% (target {threshold:.0f}%) [{source}]")
    elif orphans:
        # discover.md:114 - report the actual figure with the gaps that
        # blocked the target rather than forcing it. Not a flat failure.
        add(10, "File-to-capability coverage >= target", "needs-review",
            f"reported: {pct:.1f}% below target {threshold:.0f}% with "
            f"{orphans} orphan(s) documented [{source}]")
    else:
        add(10, "File-to-capability coverage >= target", "fail",
            f"reported: {pct:.1f}% below target {threshold:.0f}% [{source}]")

    # Criterion 11: blueprint
    blueprint = evidence / "discovery/blueprint-comparison.md"
    add(11, "Industry blueprint comparison",
        "pass" if blueprint.exists() else "n/a",
        "blueprint-comparison.md present" if blueprint.exists() else "absent (skipped or not run)")

    # Criterion 12: domain model with code traceability
    if domain_model.exists():
        text = domain_model.read_text(encoding="utf-8", errors="ignore")
        bc_refs = len(set(BC_ID.findall(text)))
        add(12, "Domain model with code traceability",
            "pass" if bc_refs >= 1 else "fail",
            f"distinct BC refs: {bc_refs}")
    else:
        add(12, "Domain model with code traceability", "fail", "domain-model.md missing")

    # Criterion 13: reports + SDET Not-Collected Summary
    reports_dir = evidence / "reports"
    required = ["stakeholder-report.md", "architect-report.md", "dev-report.md", "sdet-report.md"]
    missing = [r for r in required if not (reports_dir / r).exists()]
    sdet = reports_dir / "sdet-report.md"
    has_not_collected = False
    if sdet.exists():
        has_not_collected = "Not-Collected Summary" in sdet.read_text(encoding="utf-8", errors="ignore")
    add(13, "All five reports emitted; SDET has Not-Collected Summary",
        "pass" if not missing and has_not_collected else "fail" if missing else "needs-review",
        f"missing reports: {missing}; SDET Not-Collected Summary: {has_not_collected}")

    # Criterion 14: cross-references (cheap check: every *Source: (path) exists)
    broken: list[str] = []
    for md in reports_dir.glob("*.md") if reports_dir.exists() else []:
        text = md.read_text(encoding="utf-8", errors="ignore")
        for m in re.finditer(r"\[[^\]]+\]\(([^)]+)\)", text):
            target = m.group(1)
            if target.startswith("http"):
                continue
            resolved = (md.parent / target).resolve()
            if not resolved.exists():
                broken.append(f"{md.name} -> {target}")
    # Preserved evidence is committed and handed to other teams, so it must
    # hold the location and type of a secret, never its value. Every text
    # file counts: an agent can copy a value into a report, a spec seed or a
    # handoff bundle as easily as into the vulnerability catalog.
    secrets = _secret_hits(evidence)
    detail = f"{len(broken)} broken link(s)" + (f": {broken[:5]}..." if broken else "")
    if secrets:
        detail += (f"; {len(secrets)} secret value(s): {', '.join(secrets[:10])}"
                   + (" ..." if len(secrets) > 10 else "")
                   + " (mask with find-secrets --mask)")
    add(14, "Evidence preserved with cross-references",
        "pass" if not broken and not secrets else "fail", detail)

    return results


def _secret_hits(evidence: Path) -> list[str]:
    """`path:line (pattern)` for every secret value under the evidence dir,
    paths relative to it; never the value."""
    hits = find_secrets.check_paths([str(evidence)])["hits"]
    out = []
    for h in hits:
        rel = Path(h["file"]).relative_to(evidence).as_posix()
        out.append(f"{rel}:{h['line']} ({h['pattern']})")
    return out


def advisories(evidence: Path) -> list:
    """Freshness and .gitattributes warnings. Computed after the criteria
    and kept apart from them, so they can't change a status or the exit
    code; a failure here becomes an advisory too, never an error."""
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    try:
        import evidence_freshness as ef
        import evidence_tree as et
        index = _load_json(evidence / "index.json")
        entries = index.get("files") if isinstance(index, dict) and isinstance(index.get("files"), dict) else {}
        out = []
        for area, f in ef.assess(str(evidence), et._files_on_disk(str(evidence)), entries).items():
            if f["status"] == "collected":
                continue
            item = {"kind": "freshness", "area": area, "status": f["status"], "reason": f.get("reason"),
                    "changed_count": f["changed_count"], "changed_sample": f["changed_sample"]}
            for key in ("upstream_areas", "source_commit"):
                if key in f:
                    item[key] = f[key]
            out.append(item)
        return out + ef.gitattributes_advisories(str(evidence))
    except Exception as exc:  # noqa: BLE001 - advisories must never break validation
        return [{"kind": "error", "message": f"advisories could not be computed: {exc}"}]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--evidence-dir", default="evidence")
    ap.add_argument("--strict", action="store_true")
    args = ap.parse_args(argv)

    evidence = Path(args.evidence_dir)
    if not evidence.exists():
        print(json.dumps({"error": f"evidence dir not found: {evidence}"}, indent=2))
        return 2

    results = check(evidence)
    summary = {
        "schema_version": "1.0",
        "evidence_dir": str(evidence),
        "total": len(results),
        "passed":       sum(1 for r in results if r["status"] == "pass"),
        "failed":       sum(1 for r in results if r["status"] == "fail"),
        "needs_review": sum(1 for r in results if r["status"] == "needs-review"),
        "not_applicable": sum(1 for r in results if r["status"] == "n/a"),
        "results": results,
        "advisories": advisories(evidence),
    }
    json.dump(summary, sys.stdout, indent=2)
    sys.stdout.write("\n")

    if args.strict and summary["failed"] > 0:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
