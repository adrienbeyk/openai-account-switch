# Security

This app handles login files for the Codex app and Claude Desktop, so please report anything that could expose or damage them privately.

## Reporting

Use GitHub's **Report a vulnerability** button on the repository's Security tab. Please do not open a public issue, and never attach real login files, tokens, cookies or logs that contain them.

## What the app touches

- Codex: `~/.codex/auth.json` (swapped during a switch) and saved copies in `~/.codex-accounts/<name>/auth.json`, mode 600 in a 700 folder.
- Claude Desktop: three settings in `~/Library/Application Support/Claude/config.json` and its `Cookies` database. The token settings are already encrypted by Claude with a key in your Keychain; this app copies them as opaque bytes and never decrypts them. Saved copies live in `~/.ai-account-switcher/anthropic`, private to your user.
- Usage readings are cached in `~/.ai-account-switcher/usage.json` (plans, percentages, reset times, emails; no tokens).
- Side-by-side windows keep their own copy of one account's login in `~/Library/Application Support/Codex-Side/<name>/codex/auth.json` (mode 600) or `~/Library/Application Support/Claude-Side/<account>` (encrypted, as Claude stores it). Removing the account moves that copy to the Trash. A Codex side folder also holds a copy of `~/.codex/config.toml` and `AGENTS.md`; a Claude side folder holds copies of your Code chat records (not transcripts).

## Guarantees the code keeps

- No network requests of its own and no telemetry. Plans and limits are read by Codex's and Claude Code's own command-line tools.
- Token values never appear in command output, errors or logs.
- A login in use by a running app is never renewed by this app; one login has one holder at a time.
- Claude's files are written only while Claude is fully quit, inside a journal that can be rolled back.
- Nothing is hard-deleted: superseded or removed logins are moved to the Trash.
