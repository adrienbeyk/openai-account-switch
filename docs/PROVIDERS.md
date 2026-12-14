# Provider boundaries

```text
Native AppKit menu (details view retained, not opened normally)
                  |
          account-switcher JSON CLI
             /              \
  OpenAI adapter         Anthropic adapter
        |                /             \
  Existing Codex     Cold backup     Claude auth journal
     engine             module      (config + Cookies only)
```

## OpenAI contract

Do not refactor the Codex engine as part of another provider's work. The regression suite pins the SHA-256 of both established engine files. UI changes delegate the same `switch <name> --launch`, `save`, `add` and `repair-projects` commands. The original 20 preservation and rollback checks remain mandatory. Provider errors are isolated; Claude setup cannot prevent Codex use.

## Anthropic contract

The current application schema has three approved configuration keys: `oauth:tokenCache`, `oauth:tokenCacheV2`, and `lastKnownAccountUuid`. The token caches are already encrypted by Claude's macOS safeStorage. They are copied opaquely, never decrypted. The Cookie SQLite database must pass a consistency/schema/session check. A capture saves a consistent SQLite snapshot and hashes both payloads. Labels cannot escape the private profile directory. Existing named profiles are never replaced.

Before writing: acquire an exclusive provider lock; require Claude and its managed runtime processes to be stopped; verify installed runtime capabilities and absence of genuinely pending updates; reject symlink storage; reject unfinished transactions. The profile must belong to the same Mac/user and pass the authentication format, hash and cookie checks. Do not use the Codex process terminator: Claude is never force-quit by this tool.

A switch captures the outgoing login under a new recovery name, saves and hashes preimages of config and cookie files, records a durable prepared journal, checks for concurrent changes, then replaces only approved config fields and Cookies. Cookie WAL/SHM/journal sidecars are retained in the journal before removal. Each write checks that Claude remains stopped. Other config fields survive. Code/Cowork data and Keychain are outside the write set.

If a write fails, restore auth preimages while Claude stays stopped. If it reopens or recovery fails, retain a pending journal and block subsequent switches. Explicit undo verifies every preimage before restoration and retains the current login first. An app version change is accepted automatically when the required runtime capabilities and stored data checks pass. The native lifecycle first runs read-only compatibility/profile preflight, requests a normal Claude quit, waits up to ten seconds, then delegates to the stopped-process guards. A failure reopens an app that was running. There is no force quit or routine confirmation dialog.

The independent `claude_history.py` handler shares local Code sidebar records across the signed-in account namespaces. It retains native session/CLI IDs, transcripts, forks and worktree paths. Before publication it copies and verifies every metadata file it can replace (the first repair also retained an independent full metadata snapshot). The outgoing namespace supplies the latest progress, titles, archive choices, queues, scheduler receipts and backlog. Inactive originals and all backup revisions are retained. Transcript files are never rewritten or relocated. Native deleted-session markers prevent resurrection. Consumed queued input and removed task definitions are not replayed from inactive copies. A failed cold publication restores its exact preimages; unexpected later work is never overwritten.

Cold backups require Claude and terminal Code writers to stop. The destination must be outside all source roots and have enough space for an independent copy plus a reserve. All file bytes are checked against the source; the final inventory/source hashes are checked again. A partial backup remains marked incomplete. A backup receipt is created only after verification. Full backups are optional. Every account switch still saves and verifies preimages of its complete write set before replacing any login data. Backup data has private permissions; original file modes are retained in the manifest for manual recovery. External symlink targets, unrelated repositories and cloud-only content are not included.

## Current validation boundary

Audited Claude Desktop versions: 4.16336.0, 5.1231.0 and 5.1231.2. On 5.1231.2 a real Max → Ultra → Max round trip succeeded. The original Code conversation reopened with its last pending prompt, and a new-account read-only Code session consumed a redacted local context reference and existing project files. All 10,961 original conversation message records were retained; normal native focus/artifact bookkeeping changed one metadata record without changing messages. A verified 29.1 GB local backup covers 110,952 file/link entries and managed worktrees.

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

Snapshots are immutable private directories. A small atomic index selects the latest revision per account UUID. The menu collapses credential revisions and recovery copies into one row per account, with a locally matched email label. Access-timestamp changes do not create revisions; token/cookie/version changes do. Old snapshots remain recoverable, and the directory inventory is a fallback if the index is damaged. No Keychain, live auth file or project/history database is written.

Tracking is independent of switch compatibility: a pending update can be captured safely while applying an account remains blocked. The native app runs tracking at launch and every ten seconds. No manual Claude save action is exposed in the menu.

## Shared Code history evidence (2.0.5)

Audited Claude 5.1231.2 `getStorageDir`/`loadSessionRecords`, native CLI resume using `cliSessionId`, archive hint and waiting-input persistence. The app reads only `claude-code-sessions/<account>/<org>` for its sidebar, while transcripts and sidecars are shared in `~/.claude/projects`. This is the reason sign-in-only switching hid the old chats.

Independent source checks: [SnlperStripes session synchronization](https://github.com/SnlperStripes/claude-account-switcher/blob/fa930e275a5b9d545bf3aca76eab7639eb711077/sessions.go) and [claude-transplant rehoming](https://github.com/vitaliyhayda/claude-transplant/blob/ad7458c2506546524f785c4c3f56e60ef4c9ca4f/transplant.js). The implementation is original and uses the existing switcher's lock, backup and journal primitives. It does not run third-party migration software. Unknown record formats, unsafe storage and ambiguous organization routing fail before authentication writes.

The normal menu remains one click per account. A completed switch's Undo shares newer Code progress back before restoring the previous login; it never rolls history back to an older snapshot. Interrupted metadata-only initialization is recovered automatically on the next cold operation.

## Automatic update compatibility (2.0.6)

The installed ASAR header and main-process JavaScript are read without executing code. The check requires both known token-cache keys, the account identity, native safeStorage encryption/decryption and local Code history fields. Release numbers are diagnostic metadata, not compatibility gates. Saved profiles and undo journals still require matching machine binding, validated identities, hashes and cookie checks. Unknown runtime contracts fail closed; a real future storage change still needs a code update. Pending updates remain blocked to prevent a runtime change during a transaction.
