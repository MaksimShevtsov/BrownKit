#!/usr/bin/env python3
"""PreToolUse hook that blocks agent reads of local secret files (.env, .env.*, .envrc).

Allows template files (.env.example, .env.sample, .env.template) and never inspects
content the agent writes. Supports both Claude Code (`tool_name`/`tool_input`) and
GitHub Copilot (`toolName`/`toolArgs`) payloads. Stdlib only; Python >= 3.9.
"""

from __future__ import annotations

import fnmatch
import json
import re
import sys

ALLOWED_SUFFIXES = (".example", ".sample", ".template")
READ_TOOLS = frozenset({
    "read", "view", "read_file", "view_file", "get_file", "open_file",
    "grep", "grep_search", "rg", "ripgrep", "search", "find_in_files",
})
SHELL_TOOLS = frozenset({
    "bash", "sh", "shell", "run_command", "terminal",
    "powershell", "pwsh", "cmd", "execute", "exec",
})
PATH_KEYS = ("file_path", "path", "filePath", "Path", "target_file", "targetFile", "file", "files", "paths")
COMMAND_KEYS = ("command", "cmd", "CommandLine", "commandLine", "script", "input")
_TOKEN_SPLIT = re.compile(r'[\s"\'=;|&<>()]+')


def _is_secret_path(raw: str) -> bool:
    norm = raw.strip().replace("\\", "/").rstrip("/")
    if not norm:
        return False
    name = norm.rsplit("/", 1)[-1]
    if name in (".env", ".envrc"):
        return True
    if name.startswith(".env."):
        return not name.endswith(ALLOWED_SUFFIXES)
    return False


def _is_secret_glob(raw: str) -> bool:
    norm = raw.strip().replace("\\", "/").rstrip("/")
    if not norm or not any(ch in norm for ch in "*?["):
        return False
    name = norm.rsplit("/", 1)[-1]
    if name.endswith(ALLOWED_SUFFIXES):
        return False
    return any(fnmatch.fnmatchcase(sample, name) for sample in (".env", ".env.local", ".envrc"))


def _deny(reason: str) -> int:
    payload = {
        "permissionDecision": "deny",
        "permissionDecisionReason": reason,
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": reason,
        },
    }
    sys.stdout.write(json.dumps(payload) + "\n")
    return 2


def _parse_payload(raw_text: str):
    data = json.loads(raw_text)
    if not isinstance(data, dict):
        raise ValueError("hook payload must be a JSON object")
    tool = data.get("tool_name") if "tool_name" in data else data.get("toolName")
    if not isinstance(tool, str) or not tool.strip():
        raise ValueError("missing tool name")
    args = data.get("tool_input") if "tool_input" in data else data.get("toolArgs")
    if isinstance(args, str):
        args = json.loads(args) if args.strip() else {}
    elif args is None:
        args = {}
    if not isinstance(args, dict):
        raise ValueError("tool arguments must be a JSON object")
    return tool.strip().lower(), args


def main() -> int:
    try:
        tool, args = _parse_payload(sys.stdin.read())
    except (ValueError, json.JSONDecodeError) as exc:
        return _deny(f"Blocked by protect_secrets hook (malformed input: {exc}).")

    if tool in READ_TOOLS:
        for key in PATH_KEYS:
            val = args.get(key)
            items = val if isinstance(val, list) else ([val] if isinstance(val, str) else [])
            for item in items:
                if isinstance(item, str) and _is_secret_path(item):
                    return _deny("Blocked by protect_secrets hook: reading .env / .envrc files is not allowed.")

    if tool in SHELL_TOOLS:
        for key in COMMAND_KEYS:
            cmd = args.get(key)
            if isinstance(cmd, str):
                for tok in _TOKEN_SPLIT.split(cmd):
                    if tok and (_is_secret_path(tok) or _is_secret_glob(tok)):
                        return _deny("Blocked by protect_secrets hook: shell access to .env / .envrc files is not allowed.")

    return 0


if __name__ == "__main__":
    sys.exit(main())
