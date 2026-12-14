# How it works

## Where the Codex desktop app keeps things

The macOS Codex desktop app (installs as `ChatGPT.app`, bundle id `com.openai.codex`) is a Chromium-based shell around an embedded copy of the Codex CLI (`Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS/codex` in current builds, `Contents/Resources/codex` in older ones). It uses two state layers:

| Layer | Location | Contains |
|---|---|---|
| Agent home (`CODEX_HOME`) | `~/.codex` | `auth.json` (OAuth tokens), `config.toml`, `sessions/` (conversation transcripts as JSONL), `state_N.sqlite` (thread index), `session_index.jsonl`, attachments, skills, automations |
| Browser layer | `~/Library/Application Support/Codex` | Chromium profile: cookies, web sessions, caches |

The signed-in account, plan and quota follow `auth.json`. Recent app builds also scope the project view, legacy project ID mapping, and local chat membership by account inside `.codex-global-state.json`. A shared thread database alone does not preserve that visible view.

## The switch sequence

`codex-account-switch switch <name>` does, in order:

1. **Stop everything that holds the credentials.**
   - Graceful AppleScript quit of the app, escalating to SIGTERM/SIGKILL of the main binary if needed.
   - Kill the embedded `codex app-server` process. This is the non-obvious one: it survives an app quit, keeps serving with the old tokens in memory, and a relaunched app can reconnect to it.
   - A second Codex copy started with its own `--user-data-dir` (and its own `CODEX_HOME`) is left running, together with the agents it owns; only the main copy is quit.
   - Kill the VS Code ChatGPT extension's own `codex` process, which uses the same `~/.codex` and would otherwise refresh-write the old account's tokens back over the swapped file. It respawns on next use.
2. **Preserve the outgoing account.** The live `auth.json` is copied back into its profile folder so the freshest refresh token is kept. If the live credentials do not correspond to any saved profile, they are preserved as a recovery profile rather than overwritten.
3. **Prepare the target local project view and credentials.** The Python helper merges local project definitions, ordering, existing server ID mappings, local chat assignments, and local membership host IDs into the target inactive account slot. It preserves active and inactive renderer atoms, cloud associations, remote data, and target-only entries. Conflicting values stop the switch. Names and roots are checked against the existing project database in read-only mode.
4. **Back up and apply a checked transaction.** A private snapshot of every changed file is saved under the profile store’s `backups/` directory. Files are atomically replaced with `600` permissions; a failed write restores files already changed. A lock prevents concurrent helper transactions. The helper rechecks that Codex and its app-server are stopped before writing. Credentials and profile markers are changed only after preflight succeeds.
5. **Relaunch the app** (if it was running before, or when `--launch` is passed).

## Why this design

- **No database surgery.** Community approaches that share history between two parallel app instances symlink `state_N.sqlite` between two `CODEX_HOME`s. That file's name changes on schema migrations and the app has known bugs enumerating shared session stores. The helper retains one conversation store and edits only project-view metadata and authentication files. Existing database project IDs are reused; no duplicate projects are imported.
- **Checked state format.** The known `electron-account-renderer-state-v1` format is validated before changes. Unknown versions or conflicting metadata require investigation; the tool does not guess at a migration.
- **Token hygiene.** Profile files are `600` in a `700` directory. Identity labels come from decoding the public claims of the stored id token locally; token material is never printed or sent anywhere.

## Adding an account without disturbing the live one

`add <name>` runs the embedded CLI's `login` flow under a throwaway `CODEX_HOME` staging directory. The OAuth dance happens in your browser; the resulting `auth.json` lands in staging and is moved into the profile store. The live app keeps running with its current account the whole time; nothing under `~/.codex` is touched until you actually switch.

## Side by side

`account-switcher openai side <name>` opens one more Codex window for a saved account, with its own `CODEX_HOME` and data folder under `~/Library/Application Support/Codex-Side/<name>`, sharing Codex's thread databases through `CODEX_SQLITE_HOME`. The engine leaves that window and its agents alone during a switch: an agent whose environment names another `CODEX_HOME`, or whose parent chain reaches a second copy, is not stopped. `codex-account-switch switch <name>` refuses an account whose side window is open, or whose side window holds a newer login than the saved one. See [PROVIDERS.md](PROVIDERS.md#side-by-side-21).

## Known limitations

- File-based credential storage only (the Codex default). Keyring mode stores tokens in the macOS keychain and is out of scope.
- The Chromium cookie layer is not swapped. In practice the app's account identity, models and quota follow `auth.json`; embedded web views that use their own chatgpt.com cookies may still reflect the previous browser session until you sign in there once.
- Switching restarts the app, so a running agent task will be interrupted. The switcher is for the moment between tasks, not mid-task.
- One machine, one live account at a time. For two accounts simultaneously you want the parallel-instance approach instead (see prior art in the README).

## Restore an empty local project view

`repair-projects <source-profile> --plan` is read-only. Without `--plan`, the command stops Codex, restores local project metadata from the retained inactive source account into the current account view, and relaunches if Codex was running. The login and history databases remain unchanged. The native menu exposes the same operation under **Restore Local Projects From**. Finish current tasks before using it.

The helper does not infer the status of old transcript files or repair missing history. Small transaction snapshots are not full history backups. Before recovery, preserve a separate consistent history backup.
