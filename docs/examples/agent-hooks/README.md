# Example `PreToolUse` hook for secret files

This example blocks agent file reads and shell commands targeting `.env`,
`.env.*` (except `.example`, `.sample`, and `.template`), and `.envrc`.

## Setup

Copy [`protect_secrets.py`](protect_secrets.py) into your repository's
`.github/hooks/` folder, then add the hook config for your client:

- **GitHub Copilot CLI** — copy [`copilot-hooks.json`](copilot-hooks.json) to
  `.github/hooks/copilot-hooks.json` (uses `bash` / `powershell`, `cwd`, and
  `timeoutSec`; Copilot CLI accepts `PreToolUse` or `preToolUse`; the hook reads either payload).
- **VS Code agent mode** — create `.github/hooks/vscode-hooks.json` with
  `command` / `windows`, `cwd`, and `timeout`:

  ```json
  {
    "hooks": {
      "PreToolUse": [
        {
          "type": "command",
          "command": "python3 .github/hooks/protect_secrets.py",
          "windows": "python .github/hooks/protect_secrets.py",
          "cwd": ".",
          "timeout": 5
        }
      ]
    }
  }
  ```

## Test checklist

1. Ask the agent to read `.env` → **deny**
2. Ask the agent to run `cat .env` → **deny**
3. Ask the agent to run `grep -r PASSWORD .` → **ask** (normal shell confirmation; not blocked as a `.env` path)
