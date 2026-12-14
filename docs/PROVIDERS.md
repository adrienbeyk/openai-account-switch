# Provider boundaries

```text
Native status item with a SwiftUI panel (two sections, limits with reset times)
                  |
          account-switcher JSON CLI
             /              \
  OpenAI adapter         Anthropic adapter
        |                /             \
  Existing Codex     Cold backup     Claude auth journal
     engine             module      (config + Cookies only)
```

## OpenAI contract

Do not refactor the Codex engine as part of another provider's work. The regression suite pins the SHA-256 of both engine files, so every engine change is deliberate (2.1: current CLI path and second-copy-safe process rules). UI changes delegate the same `switch <name> --launch`, `save` and `repair-projects` commands; sign-in, limits and removal live in `providers/openai.py`. The original 20 preservation and rollback checks remain mandatory. Provider errors are isolated; Claude setup cannot prevent Codex use.

## Anthropic contract

The current application schema has three approved configuration keys: `oauth:tokenCache`, `oauth:tokenCacheV2`, and `lastKnownAccountUuid`. The token caches are already encrypted by Claude's macOS safeStorage. They are copied opaquely, never decrypted. The Cookie SQLite database must pass a consistency/schema/session check. A capture saves a consistent SQLite snapshot and hashes both payloads. Labels cannot escape the private profile directory. Existing named profiles are never replaced.

Before writing: acquire an exclusive provider lock; require Claude and its managed runtime processes to be stopped; verify installed runtime capabilities and absence of genuinely pending updates; reject symlink storage; reject unfinished transactions. The profile must belong to the same Mac/user and pass the authentication format, hash and cookie checks. Do not use the Codex process terminator: Claude is never force-quit by this tool.

A switch captures the outgoing login under a new recovery name, saves and hashes preimages of config and cookie files, records a durable prepared journal, checks for concurrent changes, then replaces only approved config fields and Cookies. Cookie WAL/SHM/journal sidecars are retained in the journal before removal. Each write checks that Claude remains stopped. Other config fields survive. Code/Cowork data and Keychain are outside the write set.

If a write fails, restore auth preimages while Claude stays stopped. If it reopens or recovery fails, retain a pending journal and block subsequent switches. Explicit undo verifies every preimage before restoration and retains the current login first. An app version change is accepted automatically when the required runtime capabilities and stored data checks pass. The native lifecycle first runs read-only compatibility/profile preflight, requests a normal Claude quit, waits up to ten seconds, then delegates to the stopped-process guards. A failure reopens an app that was running. There is no force quit or routine confirmation dialog.

The independent `claude_history.py` handler shares local Code sidebar records across the signed-in account namespaces. It retains native session/CLI IDs, transcripts, forks and worktree paths. Before publication it copies and verifies every metadata file it can replace (the first repair also retained an independent full metadata snapshot). The outgoing namespace supplies the latest progress, titles, archive choices, queues, scheduler receipts and backlog. Inactive originals and all backup revisions are retained. Transcript files are never rewritten or relocated. Native deleted-session markers prevent resurrection. Consumed queued input and removed task definitions are not replayed from inactive copies. A failed cold publication restores its exact preimages; unexpected later work is never overwritten.

Cold backups require Claude and terminal Code writers to stop. The destination must be outside all source roots and have enough space for an independent copy plus a reserve. All file bytes are checked against the source; the final inventory/source hashes are checked again. A partial backup remains marked incomplete. A backup receipt is created only after verification. Full backups are optional. Every account switch still saves and verifies preimages of its complete write set before replacing any login data. Backup data has private permissions; original file modes are retained in the manifest for manual recovery. External symlink targets, unrelated repositories and cloud-only content are not included.

## Current validation boundary

Audited Claude Desktop versions: 4.16336.0, 5.1231.0, 5.1231.2 and 19.9903.1 (code inspection). On 5.1231.2 a real round trip between two accounts and back succeeded: the original Code conversation reopened with its last pending prompt, a Code session in the other account read existing project files, and every original conversation message record was retained (normal focus and artifact bookkeeping changed one metadata record, not messages). A verified local backup covered all history and managed worktrees.

`Add Claude Account` uses the same checked recovery transaction as switching, with an empty target login. It preserves all non-auth preferences, local storage, layouts and history files while opening native sign-in. This avoids native logout's broader local-storage cleanup. It also works from a signed-out state, and undo can restore the prior login even before a new sign-in completes. Browser `chrome-native-host` IPC helpers are ignored by the stopped-app guard; the main app, renderers and managed Code processes still block writes.

The browser's signed-in account is reused through Claude's own Google/browser sign-in and Open Claude callback. No browser cookie extraction, Keychain decryption, private login endpoint, feature flag or app relocation is used. This shares native **local Code history**, not personal cloud Chat/Cowork memberships or remote artifacts. Imported records drop foreign Remote Control, connector and published-artifact routing and account error state. Existing target-owned bridge IDs, connector configuration and artifact references stay with that account on return. Original records remain in their source namespace and verified backup. No new connector or permission grant is fabricated. A newly signed-in account is seeded automatically after Claude initializes its native Code namespace, using the same graceful quit/reopen lifecycle.

## Research

Native installed app code was inspected locally. Public references informed the boundary checks, not copied implementations:

- [Claude Code authentication](https://code.claude.com/docs/en/authentication)
- [Claude Desktop Code uses the Desktop account](https://support.claude.com/en/articles/14552382-your-first-day-in-claude-code)
- [Cowork architecture](https://support.claude.com/en/articles/14479288-claude-cowork-architecture-overview)
- [Profile-directory pairing observations](https://github.com/lcbasu/claude-chrome)
- [beyondworks switcher](https://github.com/beyondworks/claude-switcher)
- [SnlperStripes switcher](https://github.com/SnlperStripes/claude-account-switcher)

Keep the managed `com.anthropic.claude-code` helper. It is part of Claude Desktop's Code runtime, not a duplicate desktop app.


## Automatic Claude tracking (2.0.2)

Status refresh captures the live login without quitting Claude. It reads approved encrypted cache fields, makes a bounded read-only SQLite backup (including committed WAL data), normalizes only the private copy to DELETE journal mode, and checks the cache/identity again before publication. Changed, locked, signed-out or unrecognized inputs retry quietly without replacing saved profiles.

Snapshots are immutable private directories. A small atomic index selects the latest revision per account UUID. The panel collapses credential revisions and recovery copies into one row per account, with a locally matched email label. Since 2.1 only a change to the login itself (the encrypted token settings, the app version or the `sessionKey*` cookies) creates a revision; other cookies rotate constantly and are ignored. The newest three automatic revisions per account (and the indexed one) are kept; older ones, which hold already-rotated tokens, move to the Trash. Named profiles are never pruned. The directory inventory is a fallback if the index is damaged. No Keychain, live auth file or project/history database is written.

Tracking is independent of switch compatibility: a pending update can be captured safely while applying an account remains blocked. The app runs tracking at launch, when the panel opens and once a minute. No manual Claude save action is exposed.

## Layout, limits and second copies (2.1)

Claude stores project order (`code-projects-order.<account>`) and sidebar sections (`dframe-code-sections[<account>]`) per account in `claude_desktop_config.json`. A switch copies the outgoing account's values to the target inside the same transaction, keeps the file's preimage, and records the target's previous values so Undo or a failed switch restores them.

Limits come from Claude Code's `get_usage` control request, run with `CLAUDE_CONFIG_DIR` set to a per-account folder under `~/.ai-account-switcher/anthropic/usage/` (created by **Connect**, a normal `claude auth login`). That login is separate from Claude Desktop's, so reading limits never touches the Desktop login. Without it, the panel uses Desktop's own `plan-usage-history.json` samples, mapped to accounts through the `claude-code-sessions/<account>/<org>` folders (percentages only).

Process checks ignore any Claude process whose `--user-data-dir` names a folder other than the standard one, and reopening Claude starts a new main instance when such a second copy is running.

## Shared Code history evidence (2.0.5)

Audited Claude 5.1231.2 `getStorageDir`/`loadSessionRecords`, native CLI resume using `cliSessionId`, archive hint and waiting-input persistence. The app reads only `claude-code-sessions/<account>/<org>` for its sidebar, while transcripts and sidecars are shared in `~/.claude/projects`. This is the reason sign-in-only switching hid the old chats.

Independent source checks: [SnlperStripes session synchronization](https://github.com/SnlperStripes/claude-account-switcher/blob/fa930e275a5b9d545bf3aca76eab7639eb711077/sessions.go) and [claude-transplant rehoming](https://github.com/vitaliyhayda/claude-transplant/blob/ad7458c2506546524f785c4c3f56e60ef4c9ca4f/transplant.js). The implementation is original and uses the existing switcher's lock, backup and journal primitives. It does not run third-party migration software. Unknown record formats, unsafe storage and ambiguous organization routing fail before authentication writes.

The normal menu remains one click per account. A completed switch's Undo shares newer Code progress back before restoring the previous login; it never rolls history back to an older snapshot. Interrupted metadata-only initialization is recovered automatically on the next cold operation.

## Automatic update compatibility (2.0.6)

The installed ASAR header and main-process JavaScript are read without executing code. The check requires both known token-cache keys, the account identity, native safeStorage encryption/decryption and local Code history fields. Release numbers are diagnostic metadata, not compatibility gates. Saved profiles and undo journals still require matching machine binding, validated identities, hashes and cookie checks. Unknown runtime contracts fail closed; a real future storage change still needs a code update. Pending updates remain blocked to prevent a runtime change during a transaction.

## Side by side (2.1)

Electron keeps one instance per data folder, so a second window of either app runs from its own folder and never touches the main app's login.

- **Codex**: `open -n -a ChatGPT.app --env CODEX_HOME=<side>/codex --env CODEX_SQLITE_HOME=~/.codex --env CODEX_ELECTRON_USER_DATA_PATH=<side>/app --args --user-data-dir=<side>/app`. The flag and the first and last variables are needed on current builds. The saved login is copied into `<side>/codex/auth.json` first. `CODEX_SQLITE_HOME` points the copy at Codex's own thread, goal, memory and queue databases, so both windows list and continue the same threads; rollouts are referenced by absolute path. The app's own database (`<home>/sqlite/codex.db`, with automations) stays per window. `config.toml` and `AGENTS.md` are copied from `~/.codex` each time the copy opens, and skills are linked. Every process of the copy inherits `CODEX_HOME`, so the switcher finds them (including an agent that outlives its window) by that variable. While any of them runs, limit checks read that login without its refresh token. After they stop, a newer login for the same account is copied back to the saved profile.
- **Claude**: `open -n -a Claude.app --args --user-data-dir=<side>`. The three approved settings and the cookie database of the account's newest saved login are placed in the folder first; the tokens stay encrypted with the same Keychain item. Signing in inside a second copy is unreliable (`claude://` callbacks go to the first copy), and seeding avoids it. The copy's login is tracked like the main one while it runs and once more after it closes, and a later switch uses the newest saved login for that account.
- **Claude preferences**: `claude_desktop_config.json` is merged into the copy each time it opens, with per-account values (project order, sections and similar) following the main window's account. Keys about permissions or trust (`bypassPermissionsModeEnabled`, auto mode, permission modes, trusted folders, allowlists) are never copied; the copy keeps its own.
- **Claude Code chats**: records live per account and organization in `claude-code-sessions/<account>/<org>/local_*.json`; transcripts live in Claude Code's shared pool (`~/.claude/projects`), and resuming a chat keeps its transcript id. Opening a copy writes every record of the main window's account into the copy's namespace, newer records winning, with the same per-login rules as a switch (Remote Control, published artifacts and connector routes stay with their owner; quit marks that would auto-resume are dropped; deleted chats stay deleted; scheduled tasks are not copied). While either window runs, records are only added, never rewritten under it. Each open chat runs a Claude Code process with `--resume=<id>`; its parent chain shows which window runs it, which is how the panel spots a chat open in two windows.
- A side window quits through `NSRunningApplication.terminate` (the normal Quit), then anything it left behind is stopped.
- Switch, Undo and Remove refuse an account whose side window is open, and the account in the main window never opens side by side.
