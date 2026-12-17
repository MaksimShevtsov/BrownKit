"""find-secrets: secret values never reach evidence.

Every fake credential here is assembled at runtime, so the repository holds
no literal token shapes for secret scanners to flag. The AWS key pair is
the documented example pair from AWS's own docs.
"""
import contextlib
import hashlib
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "python"))

import evidence_index as ei  # noqa: E402
import find_secrets as fs  # noqa: E402
import validate_evidence as ve  # noqa: E402

AWS_KEY = "AKIAIOSFODNN7EXAMPLE"
AWS_SECRET = "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY"
GH_TOKEN = "gh" + "p_" + "Fk3" * 12
SLACK_TOKEN = "xo" + "xb-" + "1234567890-" + "Qw7Er9Ty"
PASSWORD = "Zq9xW2vKt7"
URL_PASSWORD = "Pw7xQz2r"
JDBC_PASSWORD = "Jd8kWq3z"
API_SECRET = "Sk4" + "mN8pL2vX9qR5tB7w"
KEY_BODY = "MII" + "Ew" * 30
PEM = ("-----BEGIN " + "RSA PRIVATE KEY-----\n" + KEY_BODY + "\n"
       + "-----END " + "RSA PRIVATE KEY-----\n")

# (line of code, the secret value on it)
LEAKS = [
    (f'db_password = "{PASSWORD}"', PASSWORD),
    (f'url = "https://admin:{URL_PASSWORD}@db.internal/app"', URL_PASSWORD),
    (f'key = "{AWS_KEY}"', AWS_KEY),
    (f'aws_secret_access_key = "{AWS_SECRET}"', AWS_SECRET),
    (f'token = "{GH_TOKEN}"', GH_TOKEN),
    (f'SLACK = "{SLACK_TOKEN}"', SLACK_TOKEN),
    (f'jdbc = "jdbc:postgresql://db/app?user=app&password={JDBC_PASSWORD}"', JDBC_PASSWORD),
    (f'api_key = "{API_SECRET}"', API_SECRET),
    (f'{{"password": "{PASSWORD}"}}', PASSWORD),
]


def fragments(value, size=4):
    return {value[i:i + size] for i in range(len(value) - size + 1)}


def run_main(argv):
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
        code = fs.main(argv)
    return code, out.getvalue()


class Tmp(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="brownkit-secrets-"))

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def write(self, rel, text):
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path


class ScanSnippets(Tmp):
    """The scan output names the location and pattern, never the value."""

    def test_no_value_or_fragment_in_scan_output(self):
        for line, value in LEAKS:
            with self.subTest(value=value[:3]):
                self.write("app.py", line + "\n")
                findings = fs.scan(self.root)["findings"]
                self.assertTrue(findings, line)
                output = json.dumps(findings)
                leaked = [f for f in fragments(value) if f in output]
                self.assertEqual(leaked, [], f"fragments of the value in: {output}")

    def test_unrecognised_long_token_on_a_finding_line_is_masked_whole(self):
        # No pattern knows this token, but it shares the line with a finding,
        # so it would otherwise land in the snippet verbatim.
        other = "Qm3vX8zL" + "5nR2tW9yK4pB"
        self.write("app.py", f'db_password = "{PASSWORD}"  # fallback {other}\n')
        snippet = fs.scan(self.root)["findings"][0]["snippet"]
        self.assertEqual([f for f in fragments(other) if f in snippet], [], snippet)

    def test_key_names_stay_readable(self):
        self.write("app.py", f'db_password = "{PASSWORD}"\n')
        snippet = fs.scan(self.root)["findings"][0]["snippet"]
        self.assertEqual(snippet, 'db_password = "<REDACTED:generic-password-assign>"')

    def test_pem_header_is_reported_body_is_not_printed(self):
        self.write("key.yml", PEM)
        findings = fs.scan(self.root)["findings"]
        self.assertEqual([(f["pattern"], f["line"]) for f in findings], [("private-key-pem", 1)])
        self.assertNotIn(KEY_BODY[:8], json.dumps(findings))


class CheckAndMask(Tmp):
    def test_check_finds_values_in_any_text_file_and_never_prints_them(self):
        self.write("ev/reports/dev-report.md", f"# Dev\n\nThe config sets `password = \"{PASSWORD}\"`.\n")
        self.write("ev/security/x.json", json.dumps({"snippet": f'key = "{AWS_KEY}"'}) + "\n")
        self.write("ev/notes.txt", "nothing here\n")
        code, out = run_main(["--check", str(self.root / "ev")])
        self.assertEqual(code, 1)
        hits = {(Path(h["file"]).name, h["line"], h["pattern"]) for h in json.loads(out)["hits"]}
        self.assertEqual(hits, {("dev-report.md", 3, "generic-password-assign"),
                                ("x.json", 1, "aws-access-key")})
        self.assertNotIn(PASSWORD, out)
        self.assertNotIn(AWS_KEY, out)

    def test_json_escaped_quotes_are_seen(self):
        # json.dumps writes `password = \"...\"` inside the string.
        path = self.write("ev/a.json", json.dumps({"snippet": f'password = "{PASSWORD}"'}))
        self.assertEqual(fs.check_paths([str(path)])["hits"][0]["pattern"], "generic-password-assign")

    def test_redaction_tokens_are_not_values(self):
        self.write("ev/a.json", json.dumps({
            "snippet": 'password = "<REDACTED:generic-password-assign>"',
            "url": "https://admin:<REDACTED:basic-auth-url>@db.internal",
            "pem": "-----BEGIN " + "RSA PRIVATE KEY-----\n<REDACTED:private-key-pem>\n-----END",
        }))
        code, _ = run_main(["--check", str(self.root / "ev")])
        self.assertEqual(code, 0)

    def test_pem_header_alone_is_not_a_value(self):
        self.write("ev/catalog.md", "Found `-----BEGIN " + "RSA PRIVATE KEY-----` in keys/dev.pem:1\n")
        self.assertEqual(fs.check_paths([str(self.root / "ev")])["hits"], [])

    def test_mask_keeps_json_valid_and_is_idempotent(self):
        doc = {"snippet": f'password = "{PASSWORD}"', "token": GH_TOKEN,
               "key": PEM, "note": "keep me"}
        path = self.write("ev/a.json", json.dumps(doc, indent=2) + "\n")
        code, out = run_main(["--mask", str(self.root / "ev")])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["files_written"], [path.as_posix()])
        masked = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(masked["note"], "keep me")
        text = path.read_text(encoding="utf-8")
        for value in (PASSWORD, GH_TOKEN, KEY_BODY):
            self.assertNotIn(value, text)
        self.assertEqual(fs.check_paths([str(path)])["hits"], [])
        before = path.read_bytes()
        code, out = run_main(["--mask", str(self.root / "ev")])
        self.assertEqual((code, json.loads(out)["files_written"]), (0, []))
        self.assertEqual(path.read_bytes(), before)

    def test_mask_keeps_pem_lines(self):
        path = self.write("ev/key.md", "intro\n" + PEM + "after\n")
        fs.mask_paths([str(path)])
        self.assertEqual(path.read_text(encoding="utf-8").splitlines(), [
            "intro", "-----BEGIN " + "RSA PRIVATE KEY-----", "<REDACTED:private-key-pem>",
            "-----END " + "RSA PRIVATE KEY-----", "after"])

    def test_header_named_as_a_location_is_not_a_key(self):
        # Without an END marker after it, the text that follows a header
        # mention must not be read as a key body; --mask would wipe it.
        header = "-----BEGIN " + "RSA PRIVATE KEY-----"
        digest = hashlib.sha256(b"report").hexdigest()
        report = (
            "# Security report\n\n"
            f"Found `{header}` in config/keys.yml:7. The key was rotated in the\n"
            f"last release and the file is listed for removal. {header} in config:9.\n"
            "\n"
            "It was named in the previous run as well:\n"
            f"{header}\n"
            "\n"
            "The finding stays open until the file is gone.\n\n"
            + "Long text. " * 200 + "\n\n"
            f"Evidence hash:\n{digest}\n"
            # A mention mid-line, then a line that looks like key material:
            # only a header that ends its line can start a body.
            f"Seen at `{header}` (config:7), sha256:\n{digest}\n"
        )
        path = self.write("ev/reports/security-report.md", report)
        before = path.read_bytes()
        self.assertEqual(fs.check_paths([str(self.root / "ev")])["hits"], [])
        code, out = run_main(["--mask", str(self.root / "ev")])
        self.assertEqual((code, json.loads(out)["files_written"]), (0, []))
        self.assertEqual(path.read_bytes(), before)

    def test_header_mention_inside_a_json_string_is_not_a_key(self):
        header = "-----BEGIN " + "RSA PRIVATE KEY-----"
        path = self.write("ev/a.json", json.dumps({
            "note": f"found {header} in config:7",
            "hash": hashlib.sha256(b"a").hexdigest()}, indent=2) + "\n")
        self.assertEqual(fs.check_paths([str(path)])["hits"], [])

    def test_key_without_end_marker_masks_only_its_lines(self):
        path = self.write("ev/key.md", "-----BEGIN " + "RSA PRIVATE KEY-----\n"
                          + KEY_BODY + "\n" + KEY_BODY + "\nThe rest stays.\n")
        fs.mask_paths([str(path)])
        self.assertEqual(path.read_text(encoding="utf-8").splitlines(), [
            "-----BEGIN " + "RSA PRIVATE KEY-----", "<REDACTED:private-key-pem>", "The rest stays."])

    def test_escaped_key_in_json_masks_up_to_the_closing_quote(self):
        path = self.write("ev/a.json", json.dumps({"key": PEM.replace("-----END", "x-----END")[:120],
                                                   "after": "keep me"}))
        fs.mask_paths([str(path)])
        data = json.loads(path.read_text(encoding="utf-8"))
        self.assertNotIn(KEY_BODY[:16], data["key"])
        self.assertEqual(data["after"], "keep me")

    def test_mask_skips_a_file_that_is_not_utf8(self):
        path = self.root / "ev" / "latin1.md"
        path.parent.mkdir(parents=True)
        raw = f'caf\xe9 password = "{PASSWORD}"\n'.encode("latin-1")
        path.write_bytes(raw)
        self.assertEqual(len(fs.check_paths([str(path)])["hits"]), 1)
        code, out = run_main(["--mask", str(path)])
        result = json.loads(out)
        self.assertEqual(code, 1)
        self.assertEqual(result["files_written"], [])
        self.assertEqual([e["file"] for e in result["errors"]], [path.as_posix()])
        self.assertIn("UTF-8", result["errors"][0]["error"])
        self.assertEqual(path.read_bytes(), raw)

    @unittest.skipIf(os.name == "nt", "POSIX permission bits")
    def test_mask_keeps_mode_and_leaves_no_temp_file(self):
        path = self.write("ev/a.md", f'password = "{PASSWORD}"\n')
        os.chmod(path, 0o640)
        fs.mask_paths([str(path)])
        self.assertEqual(os.stat(path).st_mode & 0o777, 0o640)
        self.assertEqual(sorted(p.name for p in path.parent.iterdir()), ["a.md"])
        self.assertNotIn(PASSWORD, path.read_text(encoding="utf-8"))

    def test_missing_path_exits_2(self):
        self.assertEqual(run_main(["--check", str(self.root / "nope")])[0], 2)


class EvidenceChecks(Tmp):
    """validate-evidence fails and evidence-index warns on a value anywhere
    under the evidence dir, not only in security/."""

    PLANTS = {
        "security/vulnerabilities/catalog.json":
            json.dumps({"vulnerabilities": [{"id": "V-001", "exploit_path": f'password = "{PASSWORD}"'}]}),
        "reports/dev-report.md": f"# Dev\n\nCredentials: https://admin:{URL_PASSWORD}@db.internal\n",
        "generate/handoff/payments/README.md": f"# Payments\n\nkey `{AWS_KEY}`\n",
    }

    def setUp(self):
        super().setUp()
        self.ev = self.root / "evidence"
        self.write("evidence/context.json", json.dumps({"project": {"codebase_path": "./"}}))
        self.write("evidence/workflow.json", json.dumps({"phases": {}}))

    def criterion14(self):
        return next(r for r in ve.check(self.ev) if r["id"] == 14)

    def test_each_plant_fails_criterion_14_until_masked(self):
        expected_line = {"security/vulnerabilities/catalog.json": 1,
                         "reports/dev-report.md": 3, "generate/handoff/payments/README.md": 3}
        for rel, text in self.PLANTS.items():
            with self.subTest(rel=rel):
                path = self.write(f"evidence/{rel}", text)
                result = self.criterion14()
                self.assertEqual(result["status"], "fail", result)
                self.assertIn(f"{rel}:{expected_line[rel]} (", result["detail"])
                for value in (PASSWORD, URL_PASSWORD, AWS_KEY):
                    self.assertNotIn(value, result["detail"])
                fs.mask_paths([str(self.ev)])
                self.assertEqual(self.criterion14()["status"], "pass", self.criterion14())
                path.unlink()

    def test_evidence_index_warns_with_location_and_writes_nothing_to_the_file(self):
        rel = "reports/dev-report.md"
        path = self.write(f"evidence/{rel}", self.PLANTS[rel])
        warnings = ei.secret_warnings(str(self.ev))
        self.assertEqual(len(warnings), 1)
        self.assertIn(f"{rel}:3 (basic-auth-url)", warnings[0])
        self.assertNotIn(URL_PASSWORD, warnings[0])
        self.assertIn(URL_PASSWORD, path.read_text(encoding="utf-8"))

    def test_evidence_index_own_files_are_not_secrets(self):
        # index.json hashes, log lines and navigation files must never look
        # like secret values, or every run would fail criterion 14.
        self.write("evidence/reports/dev-report.md", "# Dev\n\nNo findings.\n")
        for command in ("adopt", "report", "finish"):
            summary = ei.run(str(self.ev), command, "2026-12-17T10:00:00Z", str(self.root))
            self.assertFalse([w for w in summary["warnings"] if w.startswith("secret value")])
        self.assertTrue((self.ev / "index.json").exists() and (self.ev / "log.jsonl").exists())
        self.assertEqual(fs.check_paths([str(self.ev)])["hits"], [])

    def test_evidence_index_run_reports_the_warning(self):
        path = self.write("evidence/reports/dev-report.md", self.PLANTS["reports/dev-report.md"])
        summary = ei.run(str(self.ev), "report", "2026-12-17T10:00:00Z", str(self.root))
        # The check runs after the frontmatter stamp, so the line is the one
        # on disk now, not the one written.
        lines = path.read_text(encoding="utf-8").splitlines()
        line = next(i for i, text in enumerate(lines, 1) if "https://admin:" in text)
        self.assertGreater(line, 3)
        self.assertIn(f"secret value in reports/dev-report.md:{line} (basic-auth-url); "
                      f"mask it with find-secrets --mask", "\n".join(summary["warnings"]))


class PromptRules(unittest.TestCase):
    """The writing commands carry the rule; the security writers mask."""

    def read(self, name):
        # Whitespace collapsed: prompts are wrapped at any word.
        return " ".join((ROOT / "commands" / f"{name}.md").read_text(encoding="utf-8").split())

    def test_rule_in_every_writer_that_can_quote_code(self):
        for name in ("scan", "assess", "report", "generate", "finish"):
            with self.subTest(command=name):
                self.assertIn("never quote a secret value", self.read(name))

    def test_security_writers_mask_their_outputs(self):
        self.assertRegex(self.read("scan"), r"find-secrets\.sh --mask \S*ss1-static\.json \S*security-signals\.json")
        self.assertRegex(self.read("assess"), r"find-secrets\.sh --mask evidence/security/vulnerabilities/catalog\.json")


if __name__ == "__main__":
    unittest.main()
