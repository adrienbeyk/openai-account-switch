# OpenAI & Anthropic Account Switcher

One menu bar app. Separate provider handlers. Existing Codex behavior is retained.

The OpenAI side delegates to the existing `codex-account-switch` 1.2.0 engine without changing either engine file. The Anthropic side has its own private storage, backup checks, compatibility gate and recovery journal. Credentials never cross providers.

## Install

Requires macOS 12+, Xcode command line tools and Python 3.

```sh
make test
make install
make install-cli PREFIX=/opt/homebrew
```

Open **OpenAI & Anthropic Account Switcher**. The physical app remains `/Applications/OpenAI Account Switch.app`, with the same bundle identifier. This keeps existing shortcuts and CLI links working and avoids a second installed copy. Installation retains a verified ZIP of the previous app, then consumes the build bundle.

## OpenAI · Codex

Click the menu bar icon, then click an account. The same saved profiles and engine are used. Switch accounts, save the current login, add an account through browser sign-in, or restore local project links from another saved profile. There is no dashboard or confirmation step for routine switches.

```sh
codex-account-switch list
codex-account-switch save personal
codex-account-switch add work
codex-account-switch switch work
codex-account-switch repair-projects personal --plan
```

Local project links are preserved. History databases are not rewritten. The old CLI remains usable. See [the existing engine documentation](docs/HOW_IT_WORKS.md).

## Anthropic · Claude Desktop

Click a saved Claude account in the menu. The app checks compatibility, requests a normal quit, saves recovery files automatically, shares the complete local Code chat list and current progress, switches, then reopens Claude. It never force-quits workers. If Claude cannot close safely, nothing is changed.

Claude logins are detected and saved automatically while Claude runs. Sign into each account normally once; it then appears in the menu. Labels use a matching local account email when available. No profile name, Save action, app restart or setup checklist is needed. Token refreshes update the selected snapshot while retaining earlier revisions. A SQLite snapshot includes committed WAL data without writing to the live cookie database. Tracking runs at startup and every ten seconds.

Recovery snapshots cover every file a switch can change. A separate full-history backup is optional and available through the CLI; it is not a prerequisite for switching. **More → Undo Claude Switch** restores the previous login. Original transcripts, VM state, project files, managed runtimes and Keychain stay in place. Local Code sidebar records, archives, queued input, task definitions and backlog follow the account automatically. No manual save or import is needed.

Choose **Add Claude Account…** to sign in to another account. The current login is retained automatically; only the backed-up authentication files are cleared, and Claude opens its normal sign-in. Use the browser already signed into that account, then select **Open Claude** to complete the handoff. No profile naming or manual save is needed.

Version 2.0.6 checks the installed app's authentication, encryption and local history capabilities instead of requiring each release number to be added manually. Compatible updates automatically reuse saved accounts. Unknown cache keys, missing capabilities, invalid cookies and genuinely pending updates still block changes. Claude 5.11492.5 uses the expected format; prior 5.1231 captures remain usable.

The **same original local Code chats** follow your account, including their existing messages and latest progress. No new continuation chat or context export is needed. Cloud Chat/Cowork sessions, published artifacts and subscriptions keep their original account ownership. Claude may regenerate account-signed thinking when resuming under another organization; the original transcript stays intact. Terminal Claude Code credentials are unchanged. Native encrypted credentials remain bound to the same Mac/user.

## Unified CLI

```sh
account-switcher openai status
account-switcher openai switch work
account-switcher anthropic status
account-switcher anthropic backup /Volumes/Backup
account-switcher anthropic verify-backup
account-switcher anthropic save personal
account-switcher anthropic switch work
account-switcher anthropic undo
```

JSON output contains status and messages, never token values. The unified Claude CLI changes a closed login; the menu also handles quitting and reopening Claude. Claude profiles and recovery journals live in `~/.ai-account-switcher/anthropic`. Existing Codex profiles remain in `~/.codex-accounts`.

## Structure and validation

- `app/`: native menu, provider-neutral transport and automatic lifecycle handling. The previous details view is retained off the normal launch path.
- `account_switcher/providers/openai.py`: adapter around the unchanged Codex engine.
- `account_switcher/providers/anthropic.py`: Claude-only authentication and transaction rules.
- `account_switcher/backup.py`: cold backup and verification, used by Claude only.
- `bin/codex-account-switch`, `bin/codex-project-state.py`: preserved Codex engine.
- `tests/`: original Codex regressions plus isolated Claude round trips, recovery, data preservation, schema gates and capacity checks.

See [architecture and safety boundaries](docs/PROVIDERS.md). No third-party switcher code is installed. No telemetry, private service calls, runtime removal, or Keychain export.

MIT © Adrien Beyk. Independent utility; not affiliated with OpenAI or Anthropic.

Graceful shutdown conflicts detected before any credential write are retried automatically up to twice. Other failures are not silently retried. A provider-expired login still requires its normal browser sign-in; refreshed credentials are captured automatically.

Version 2.0.8 fixes false running-task errors after a normal Claude quit. Only the exact crash reporter, browser bridge and Code launcher wrapper are ignored. Main app, renderer, actual managed Code workers and unknown helpers still block writes.
