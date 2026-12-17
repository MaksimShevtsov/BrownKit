"""Tests for the example PreToolUse secret-protection hook."""

import json
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HOOK_DIR = ROOT / "docs" / "examples" / "agent-hooks"
HOOK = HOOK_DIR / "protect_secrets.py"
CONFIG = HOOK_DIR / "copilot-hooks.json"


def run_hook(stdin_text: str):
    proc = subprocess.run(
        [sys.executable, str(HOOK)],
        input=stdin_text,
        capture_output=True,
        text=True,
        check=False,
    )
    return proc.returncode, proc.stdout, proc.stderr


@unittest.skipUnless(HOOK.is_file(), "example hook not in this checkout")
class ProtectSecretsHookTests(unittest.TestCase):
    def assert_denies(self, payload):
        raw = payload if isinstance(payload, str) else json.dumps(payload)
        code, out, err = run_hook(raw)
        self.assertEqual(code, 2, err)
        data = json.loads(out)
        self.assertEqual(data["permissionDecision"], "deny")
        self.assertTrue(data["permissionDecisionReason"])
        specific = data["hookSpecificOutput"]
        self.assertEqual(specific["hookEventName"], "PreToolUse")
        self.assertEqual(specific["permissionDecision"], "deny")
        self.assertTrue(specific["permissionDecisionReason"])

    def assert_allows(self, payload):
        code, out, err = run_hook(json.dumps(payload))
        self.assertEqual(code, 0, f"stderr={err!r} stdout={out!r}")
        self.assertEqual(out, "")

    def test_denies_read_and_view_of_env_files(self):
        for payload in (
            {"tool_name": "Read", "tool_input": {"file_path": ".env"}},
            {"tool_name": "Read", "tool_input": {"file_path": "config/.env.local"}},
            {"toolName": "view", "toolArgs": json.dumps({"path": ".env"})},
            {"toolName": "view", "toolArgs": {"path": "sub/.envrc"}},
        ):
            self.assert_denies(payload)

    def test_allows_template_env_files(self):
        for path in (".env.example", "config/.env.sample", ".env.template"):
            self.assert_allows({"tool_name": "Read", "tool_input": {"file_path": path}})

    def test_allows_write_and_edit_content_mentioning_env(self):
        self.assert_allows({
            "tool_name": "Write",
            "tool_input": {
                "file_path": "src/config.py",
                "content": 'import os\n# load .env\nDB = os.getenv("DB_URL")\n',
            },
        })
        self.assert_allows({
            "toolName": "Edit",
            "toolArgs": json.dumps({
                "path": "README.md",
                "new_string": "Copy .env.example to .env before running.",
            }),
        })

    def test_denies_shell_cat_env_and_allows_grep_password(self):
        self.assert_denies({"tool_name": "Bash", "tool_input": {"command": "cat .env"}})
        self.assert_denies({"toolName": "bash", "toolArgs": json.dumps({"command": "head -n 5 ./.env.local"})})
        self.assert_allows({"tool_name": "Bash", "tool_input": {"command": "grep -r PASSWORD ."}})
        self.assert_allows({"tool_name": "Bash", "tool_input": {"command": "python3 -c \"import os; print(os.getenv('X'))\""}})

    def test_shell_globs_block_env_patterns_without_blocking_normal_globs(self):
        for cmd in ("cat .env*", "cat ./.e?v", "cat config/.env.[lp]*"):
            self.assert_denies({"tool_name": "Bash", "tool_input": {"command": cmd}})
        for cmd in ("ls *.py", "cat .env.example"):
            self.assert_allows({"tool_name": "Bash", "tool_input": {"command": cmd}})

    def test_malformed_input_fails_closed(self):
        for bad in (
            "",
            "{not-json",
            "[]",
            json.dumps({"tool_input": {"file_path": "src/app.py"}}),
            json.dumps({"toolName": "view", "toolArgs": "{broken"}),
            json.dumps({"tool_name": "Read", "tool_input": ["not", "an", "object"]}),
        ):
            self.assert_denies(bad)

    def test_copilot_hooks_json_structure(self):
        cfg = json.loads(CONFIG.read_text(encoding="utf-8"))
        self.assertEqual(cfg["version"], 1)
        pre = cfg["hooks"]["PreToolUse"]
        self.assertTrue(pre)
        self.assertIn("bash", pre[0])
        self.assertIn("powershell", pre[0])
        self.assertEqual(pre[0]["cwd"], ".")
        self.assertIn("protect_secrets.py", pre[0]["bash"])
        self.assertIn("protect_secrets.py", pre[0]["powershell"])


if __name__ == "__main__":
    unittest.main()
