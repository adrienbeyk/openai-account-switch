# How it works

## Where the Codex desktop app keeps things

The macOS Codex desktop app (installs as `ChatGPT.app`, bundle id `com.openai.codex`) is a Chromium-based shell around an embedded copy of the Codex CLI (`Contents/Resources/codex`). It uses two state layers:

| Layer | Location | Contains |
|---|---|---|
| Agent home (`CODEX_HOME`) | `~/.codex` | `auth.json` (OAuth tokens), `config.toml`, `sessions/` (conversation transcripts as JSONL), `state_N.sqlite` (thread index), `session_index.jsonl`, attachments, skills, automations |
| Browser layer | `~/Library/Application Support/Codex` | Chromium profile: cookies, web sessions, caches |

The signed-in account, plan and quota all follow `auth.json`. The conversation list the app shows is built from the thread index and transcripts in the same folder.

## The switch sequence

`codex-account-switch switch <name>` does, in order:

1. **Stop everything that holds the credentials.**
   - Graceful AppleScript quit of the app, escalating to SIGTERM/SIGKILL of the main binary if needed.
   - Kill the embedded `codex app-server` process. This is the non-obvious one: it survives an app quit, keeps serving with the old tokens in memory, and a relaunched app can reconnect to it.
   - Kill the VS Code ChatGPT extension's own `codex` process, which uses the same `~/.codex` and would otherwise refresh-write the old account's tokens back over the swapped file. It respawns on next use.
2. **Preserve the outgoing account.** The live `auth.json` is copied back into its profile folder so the freshest refresh token is kept. If the live credentials do not correspond to any saved profile, they are preserved as a recovery profile rather than overwritten.
3. **Install the target credentials.** Copy to a temp file in the same directory, `chmod 600`, then atomic `mv` over `~/.codex/auth.json`.
4. **Relaunch the app** (if it was running before, or when `--launch` is passed).

## Why this design

- **No database surgery.** Community approaches that share history between two parallel app instances symlink `state_N.sqlite` between two `CODEX_HOME`s. That file's name changes on schema migrations and the app has known bugs enumerating shared session stores. Swapping only `auth.json` inside the one true `CODEX_HOME` sidesteps all of it: there is exactly one conversation store and the app never knows anything changed.
- **Update-resilient.** The only assumptions are the app bundle location, the embedded CLI path, and the existence of `auth.json`. None of these have changed across the app's release history so far, and each is checked by `doctor`.
- **Token hygiene.** Profile files are `600` in a `700` directory. Identity labels come from decoding the public claims of the stored id token locally; token material is never printed or sent anywhere.

## Adding an account without disturbing the live one

`add <name>` runs the embedded CLI's `login` flow under a throwaway `CODEX_HOME` staging directory. The OAuth dance happens in your browser; the resulting `auth.json` lands in staging and is moved into the profile store. The live app keeps running with its current account the whole time; nothing under `~/.codex` is touched until you actually switch.

## Known limitations

- File-based credential storage only (the Codex default). Keyring mode stores tokens in the macOS keychain and is out of scope.
- The Chromium cookie layer is not swapped. In practice the app's account identity, models and quota follow `auth.json`; embedded web views that use their own chatgpt.com cookies may still reflect the previous browser session until you sign in there once.
- Switching restarts the app, so a running agent task will be interrupted. The switcher is for the moment between tasks, not mid-task.
- One machine, one live account at a time. For two accounts simultaneously you want the parallel-instance approach instead (see prior art in the README).
