# OpenAI & Anthropic Account Switcher

[![CI](https://github.com/adrienbeyk/openai-account-switch/actions/workflows/ci.yml/badge.svg)](https://github.com/adrienbeyk/openai-account-switch/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/adrienbeyk/openai-account-switch)](https://github.com/adrienbeyk/openai-account-switch/releases)
![macOS 13+](https://img.shields.io/badge/macOS-13%2B-blue)
[![MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)

A macOS menu bar app for people with more than one ChatGPT or Claude subscription. It switches the account signed in to the **Codex** app and to **Claude Desktop**, and shows every account's plan, how much of each limit is left, and when it resets. Your chats, projects and settings stay where they are.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/panel-dark.png">
  <img src="docs/panel-light.png" width="356" alt="The panel: an OpenAI section and an Anthropic section, one row per account with its email, plan, a bar for what is left of each limit and its reset time">
</picture>

- **One panel, two sections.** OpenAI (Codex) and Anthropic (Claude), one row per account, the account in use first.
- **Usage you can read at a glance.** Each limit is a bar of what is *left*, with its reset time. Old readings turn gray.
- **One-click switching.** The app quits, the login changes, and the app reopens on the other account. Local chats, projects and sidebar order come along.
- **Side by side.** Open any other saved account in a second Codex or Claude window, already signed in and with your chats, to work with two subscriptions at once.
- **Nothing to set up.** Claude accounts are saved as you sign in. Codex accounts are saved under their email.
- **Careful by design.** Every Claude switch can be undone. Nothing is deleted: removed logins go to the Trash. Tokens are never printed, uploaded or decrypted.

## Install

Requires macOS 13 or later, and the Codex app, Claude Desktop, or both.

**Homebrew**

```sh
brew tap adrienbeyk/account-switcher https://github.com/adrienbeyk/openai-account-switch
brew install --cask account-switcher
```

**Disk image.** Download `AccountSwitcher-<version>.dmg` from [Releases](https://github.com/adrienbeyk/openai-account-switch/releases), open it, and drag the app to Applications.

**From source** (needs the Xcode Command Line Tools: `xcode-select --install`)

```sh
git clone https://github.com/adrienbeyk/openai-account-switch.git
cd openai-account-switch
make install
```

Release builds are not notarized by Apple. If macOS blocks the first launch, open **System Settings → Privacy & Security** and choose **Open Anyway**. A build from source opens directly.

The app uses the Python 3 that ships with the Command Line Tools (`/usr/bin/python3`). If they are missing, macOS offers to install them the first time the app needs them.

## First use

Click the icon in the menu bar.

- **Codex**: if the account Codex is signed in to is not saved yet, the panel offers **Save It**. Use **+** to add another account through the normal browser sign-in; it is saved under its email.
- **Claude**: any account you sign in to in Claude Desktop is saved automatically. Use **+** to add another: Claude closes, opens signed out, and you sign in as usual.
- **Claude reset times**: under a Claude account that shows "Reset times need a one-time sign-in", choose **Sign In…** once. This signs Claude Code in for that account in the app's own folder, so usage and reset times can be read without touching Claude Desktop's login. After **+** adds a Claude account, the panel offers this sign-in right away.

## Using the panel

| To | Do |
|---|---|
| Select an account | Click its row. Its actions appear; a stray click never closes an app. |
| Switch | **Switch** on the selected row. |
| Work in two accounts at once | **Open Side by Side** on the selected row. **Close** quits that window. |
| Refresh limits | **↻** in a section header for all accounts, or **↻** on a selected row. |
| Add an account | **+** in a section header. |
| Remove an account | The trash icon on the selected row. Its saved login goes to the Trash; chats stay. The account in use cannot be removed. |
| Undo, restore Codex projects, quit | **⋯** at the bottom. |

The panel refreshes when you open it and once a minute. Limits are checked again when they are stale: accounts in use after 5 minutes, other accounts after an hour. No account is ever switched automatically when a limit runs out.

### Where the numbers come from

Only each provider's own tools talk to its servers. This app makes no network requests of its own.

| | Account in use | Other saved accounts |
|---|---|---|
| **Codex** | `codex app-server` with a copy of the login that has no refresh token, so it can read but never renew (and so never disturb) the running app's login | `codex app-server` with the saved login; a renewed login is saved back |
| **Claude** | Claude Code's usage report after the one-time **Sign In…**; before that, Claude Desktop's own usage record (percentages, no reset times) | Same |

An account open side by side is read like the account in use: from its own window's login, never renewed from here.

A reading older than 3 hours is drawn in gray. A limit whose reset time has passed shows as renewed.

## What stays when you switch

**Codex.** One conversation store is kept for every account. The switch swaps `~/.codex/auth.json` and the account-scoped project view, after stopping the app, its background agent and the VS Code extension's agent so no old token is written back. Details: [docs/HOW_IT_WORKS.md](docs/HOW_IT_WORKS.md).

**Claude Desktop.** Only the login (three encrypted settings and the cookie database) is replaced, in a journaled transaction that can be undone. Your local Code chats, their progress, archives, queued input, scheduled tasks, project order and sidebar sections follow you to the other account. Transcripts, project files, the Keychain and Claude Code in the terminal are not touched. Cloud chats, Cowork sessions and published artifacts keep their original owner. Details: [docs/PROVIDERS.md](docs/PROVIDERS.md).

A second copy of Claude or Codex started with its own `--user-data-dir` is never quit or switched.

## Side by side

**Open Side by Side** starts one more Codex or Claude window, signed in to a saved account you are not using in the main window, so two subscriptions can work at once. It uses the login the switcher already saved, so there is no new sign-in. You can open one window per account.

**Your chats come along.**

- **Codex**: both windows use Codex's own thread database (through `CODEX_SQLITE_HOME`), so they list and continue the same chats. The side window also gets your settings and instructions, copied each time it opens, and your skills, linked. The first time, Codex asks a few setup questions.
- **Claude**: the side window opens with all of your Code chats. Each continues from its latest turn, because both windows read the same transcripts. While both run, a chat started in one is added to the other within a minute; a window shows chats added this way the next time it opens. Your Claude preferences (effort, project order, sections and the like) come along each time it opens, except permission settings: bypass permissions, auto mode, permission modes and trusted folders. Turn those on in the side window if you want them; it keeps them.
- Keep each chat open in one window at a time: two windows writing the same chat would mix up its history. The panel warns when a Claude chat is open in both.

**One login, one holder.** A window renews its account's login as it works, and renewing retires the previous login. So one account can't run in two windows at once, and an account open side by side can't be switched to in the main window or removed until its side window closes. The renewed login is saved back automatically.

Each side window keeps its own folder: `~/Library/Application Support/Codex-Side/<name>` or `~/Library/Application Support/Claude-Side/<account>`. It holds that window's settings and, for Codex, the files of chats started there, so keep it while you use those chats.

Limits of a second window:

- **Claude**: Claude in Chrome and scheduled tasks run only in the main window. A window can remove worktrees of chats it hasn't loaded yet, so reopen the other window before you clean up worktrees. If Claude updates itself, the side window may reopen as the main one: close it and open it again from the panel.
- **Codex**: automations run only in the main window.

## Privacy and fair use

- No telemetry, analytics or accounts of its own. Everything stays on your Mac: saved logins in `~/.codex-accounts` and `~/.ai-account-switcher`, readable only by your user.
- Claude Desktop's tokens are copied as encrypted bytes and never decrypted. Codex tokens are used only by Codex's own tool. Neither appears in output, logs or errors.
- The app is for switching between accounts you own. It does not hide your device, rotate accounts when a limit is reached, or work around limits. Use each service within its terms ([OpenAI](https://openai.com/policies/terms-of-use/), [Anthropic](https://www.anthropic.com/legal/consumer-terms)).
- OpenAI limits how many paid ChatGPT accounts (Go, Plus, Pro) can be used on one device; Free and work plans don't count. If ChatGPT says "Device limit reached", that account can't be used on this Mac. See [Understanding card and device limits in ChatGPT](https://help.openai.com/en/articles/20001559).

## Command line

```sh
account-switcher openai status          # accounts, plans, limits (JSON, no tokens)
account-switcher openai usage all       # check limits now
account-switcher openai login           # add an account through the browser
account-switcher openai switch <name>
account-switcher openai remove <name>   # saved login to the Trash
account-switcher openai side <name>     # open side by side; close-side <name> quits it
account-switcher anthropic status
account-switcher anthropic switch <name>
account-switcher anthropic undo
account-switcher anthropic login <account-id>   # one-time sign-in for usage and reset times
account-switcher anthropic side <account-id>
```

`make install-cli PREFIX=/opt/homebrew` links `account-switcher` and the original `codex-account-switch` engine into your path.

## Uninstall

```sh
brew uninstall --cask account-switcher   # or drag the app to the Trash
```

Saved logins stay until you remove them: `~/.codex-accounts` (Codex) and `~/.ai-account-switcher` (Claude logins, usage cache). `brew uninstall --zap --cask account-switcher` also moves the second folder to the Trash. Side-by-side folders (`Codex-Side`, `Claude-Side` in `~/Library/Application Support`) hold chats and are left for you to keep or delete.

## Development

```sh
make test    # Python tests, engine syntax check, Swift lifecycle checks
make build   # app bundle in .build.noindex/
make dmg     # disk image and checksum in dist/
```

No third-party dependencies:

- `app/`: status item, SwiftUI panel (`app/UI/MenuPanel.swift`) and the app lifecycle around a switch.
- `account_switcher/`: the JSON command line the app calls. `usage.py` reads plans and limits; `side.py` finds, opens and closes side-by-side windows; `providers/openai.py` and `providers/anthropic.py` hold each provider's rules; `claude_history.py` carries Claude's local Code sidebar.
- `bin/codex-account-switch`: the Codex switch engine (also usable on its own).
- `tests/`: isolated round trips, rollback, history preservation and probe behaviour.

To release: set the version in `app/Info.plist`, `account_switcher/__init__.py` and `Casks/account-switcher.rb`, add a `CHANGELOG.md` entry, then push a tag such as `v2.1.0`. The release workflow runs the tests, builds the disk image and publishes it with its checksum.

Bug reports and pull requests are welcome. Please read [SECURITY.md](SECURITY.md) before reporting anything that involves logins.

MIT © Adrien Beyk. Independent project; not affiliated with OpenAI or Anthropic.
