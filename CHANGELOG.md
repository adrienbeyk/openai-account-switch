# Changelog

## 2.1.1

- The app is now called **AI Subscription Manager** (the README, pictures, Homebrew cask and release titles too). Saved logins, settings and side-by-side windows are kept: it is the same app with the same identity.
- `make install` and Homebrew replace the older **Subscription Manager** (or **OpenAI Account Switch**) app. If you installed 2.1.0 from the disk image, drag the old **Subscription Manager** from Applications to the Trash after installing this one.
- Command-line links made by `make install-cli` point into the app, so run it again after upgrading.

## 2.1.0

- Renamed **Subscription Manager** (the repository is now `openai-anthropic-subscription-manager`). Installing it replaces the older "OpenAI Account Switch" app; saved logins and settings are kept.
- A logo and app icon: two overlapping squares, two subscriptions, sharing one conversation.
- One universal app for Apple silicon and Intel Macs, built for macOS 13 or later. Earlier builds needed the macOS version they were built on.
- A disk image that always has the same name, so the README's Download button gets the latest release.
- New panel in place of the menu: an OpenAI section and an Anthropic section, one row per account with its email, plan, a bar of what is left of each limit, the reset time and the reading's age. Click a row to select it; Switch, Refresh and Remove appear there. **+** and **↻** in each section header.
- Live limits from each provider's own tool: `codex app-server` for Codex (the login in use is read without its refresh token, so the running app's login is never renewed or disturbed) and Claude Code's usage report for Claude (**Sign In…** once per account), with Claude Desktop's own usage record as a fallback. Old readings are drawn in gray; windows whose reset time has passed show as renewed.
- Open Side by Side: any saved account you are not using opens in one more Codex or Claude window, already signed in with its saved login. While it is open it can't be switched to or removed; its renewed login is saved back when it closes.
- Side windows bring your chats. Codex windows share Codex's thread database, settings, instructions and skills. Claude windows open with every Code chat (each continues from its latest turn) and Claude's preferences, and exchange newly started chats with the main window. Permission settings (bypass permissions, auto mode, permission modes, trusted folders) are never copied; each window keeps its own. The panel warns when one Claude chat is open in two windows.
- Claude reset times: a clear "Reset times need a one-time sign-in" line with **Sign In…** replaces "Connect Limits", and a newly added Claude account is offered it right away.
- Remove an account (its saved login goes to the Trash; the account in use is refused).
- Add Codex Account works with current Codex builds, whose command-line tool moved inside the app. New accounts are named after their email.
- Claude: a new login copy is saved only when the login itself changes, not when unrelated cookies rotate. Older copies move to the Trash (the newest three per account are kept). Project order and sidebar sections follow a switch, and Undo restores them.
- A second Claude or Codex copy started with its own `--user-data-dir` is never quit, counted as running, or switched. Its agents are found by their own CODEX_HOME or their parent window, so a Codex switch no longer stops them or refuses to run.
- The Codex engine takes the same lock as the app, so a limit check never renews a login while a terminal switch installs it.
- Claude: tidying old copies can no longer undo a finished switch; the sidebar layout is journaled before it changes; usage checks never count as Claude running and never race a sign-in.
- Leftover temporary folders from an interrupted check or sign-in are removed after an hour.
- Undo refuses to restore a Claude login that a side window renewed after the switch (Switch uses the newest one), and a terminal switch refuses a Codex account that is open side by side or has a newer login from it.
- The engine creates its lock file when it is missing, so a command-line-only install can switch.
- Faster, steadier refresh: once a minute and when the panel opens, instead of every 10 seconds.
- Release disk image, Homebrew cask (this repository is the tap), CI and release workflows.
- Requires macOS 13.

## 2.0.8

- Claude Desktop support: switching with a journaled, undoable transaction, automatic capture of signed-in accounts, local Code chats carried across accounts, compatibility checks against the installed app, optional verified backups.
- One menu for both providers and a unified `account-switcher` JSON command line.

## 1.0.0

- One-click switching between ChatGPT accounts for the Codex desktop app, keeping one conversation store and the account-scoped project view.
