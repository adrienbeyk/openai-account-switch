<p align="center">
  <img src="docs/logo.png" width="128" alt="AI Subscription Manager logo: two overlapping squares, one green and one coral, sharing one conversation">
</p>

<h1 align="center">AI Subscription Manager</h1>

<p align="center">
  <b>Run your work and personal Claude and Codex accounts side by side on one Mac,<br>with the same history, context and settings, and every plan's limits in the menu bar.</b><br>
  No more logging out and losing context. Free and open source. Not affiliated with OpenAI or Anthropic.
</p>

<p align="center">
  <a href="https://github.com/adrienbeyk/openai-anthropic-subscription-manager/releases/latest/download/SubscriptionManager.dmg"><img src="https://img.shields.io/badge/Download_for_Mac-.dmg-0A84FF?style=for-the-badge&logo=apple&logoColor=white" height="36" alt="Download for Mac"></a>
  &nbsp;
  <a href="#homebrew"><img src="https://img.shields.io/badge/Install_with-Homebrew-FBB040?style=for-the-badge&logo=homebrew&logoColor=black" height="36" alt="Install with Homebrew"></a>
  &nbsp;
  <a href="#from-source"><img src="https://img.shields.io/badge/Build_from-source-30363D?style=for-the-badge&logo=github&logoColor=white" height="36" alt="Build from source"></a>
</p>

<p align="center">
  <a href="https://github.com/adrienbeyk/openai-anthropic-subscription-manager/actions/workflows/ci.yml"><img src="https://github.com/adrienbeyk/openai-anthropic-subscription-manager/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <a href="https://github.com/adrienbeyk/openai-anthropic-subscription-manager/releases"><img src="https://img.shields.io/github/v/release/adrienbeyk/openai-anthropic-subscription-manager" alt="Latest release"></a>
  <img src="https://img.shields.io/badge/macOS-13%2B-blue" alt="macOS 13 or later">
  <img src="https://img.shields.io/badge/Apple_silicon_%26_Intel-supported-blue" alt="Apple silicon and Intel">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-green" alt="MIT license"></a>
</p>

<p align="center">
  <img src="docs/demo.gif" width="100%" alt="21-second demo: a work Codex window, then the menu bar panel. Clicking the personal account and Open Side by Side opens a second Codex window on the personal plan, with the same chats, and the panel shows every plan's limits and when they reset.">
  <br><sub>21-second demo with example accounts. The Codex windows are recreated so no real chats are shown; the panel is drawn by the app itself.</sub>
</p>

## Why

You pay for more than one AI plan: a work account and a personal one, or OpenAI and Anthropic both. Until now, using another account meant signing out, signing in again, and leaving your chats and context behind.

AI Subscription Manager keeps every account one click away and lets them run **at the same time**, each in its own window, **on the same Mac**, with **the same history, context and settings**. Pick up any chat where you left off, on any account.

<p align="center">
  <img src="docs/hero.png" width="100%" alt="Many subscriptions, same context: four OpenAI and Anthropic accounts running at the same time on one Mac, all sharing one history, context and settings.">
</p>

## How it works

1. **Install** the app and click its icon in the menu bar.
2. **Sign in** to each of your accounts once, the usual way. Each one is saved for you.
3. **Click an account**, then choose **Open Side by Side** to use it at the same time in another window, or **Switch** to move the main window to it.

That's it. Your chats, context and settings come along either way.

## Every subscription at once, same context

<p align="center">
  <img src="docs/side-by-side.png" width="100%" alt="Two Codex windows on two accounts and two Claude windows on two accounts, open at the same time. Each pair lists the same chats.">
</p>

**Open Side by Side** starts another Codex or Claude window on another of your accounts. It's already signed in, with your history, context and settings, so you carry on any chat from its latest message instead of starting fresh. Open as many as you have accounts.

## Everything in one place

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/panel-dark.png">
    <img src="docs/panel-light.png" width="400" alt="The panel: an OpenAI section and an Anthropic section. Each account shows its email, plan, how much of each limit is left and when it resets.">
  </picture>
</p>

- **Every account, both companies.** OpenAI (Codex) on top, Anthropic (Claude) below. The account in use has a check mark.
- **What's left, at a glance.** Each bar shows how much of a limit is *left*, and when it resets.
- **One click to switch.** The app closes, signs in to the other account and opens again. Nothing to retype.
- **Undo and Trash.** A Claude switch can be undone. Removing an account moves its saved login to the Trash.

## Install

You need a Mac with macOS 13 or later, and the [Codex app](https://openai.com/codex/), [Claude Desktop](https://claude.ai/download), or both.

### Download

1. Download **[SubscriptionManager.dmg](https://github.com/adrienbeyk/openai-anthropic-subscription-manager/releases/latest/download/SubscriptionManager.dmg)**.
2. Open it and drag **AI Subscription Manager** to **Applications**.
3. Open **AI Subscription Manager** from Applications. Its icon appears in the menu bar.

The first time, macOS may say it can't check the app, because it isn't notarized by Apple. Open **System Settings → Privacy & Security**, scroll down and click **Open Anyway**. You only do this once.

### Homebrew

```sh
brew tap adrienbeyk/subscription-manager https://github.com/adrienbeyk/openai-anthropic-subscription-manager
brew install --cask subscription-manager
```

### From source

Needs the Xcode Command Line Tools (`xcode-select --install`).

```sh
git clone https://github.com/adrienbeyk/openai-anthropic-subscription-manager.git
cd openai-anthropic-subscription-manager
make install
```

A build from source opens without the Privacy & Security step.

## Adding your accounts

- **Codex**: if the account you're signed in to isn't saved yet, the panel shows **Save It**. To add another, click **+** in the OpenAI section and sign in in your browser.
- **Claude**: every account you sign in to in Claude Desktop is saved by itself. To add another, click **+** in the Anthropic section: Claude reopens signed out, and you sign in as usual.
- **Claude reset times**: if a Claude account says "Reset times need a one-time sign-in", click **Sign In…** once.

## Using the panel

| To | Do this |
|---|---|
| Pick an account | Click its row. Its buttons appear. |
| Use it | **Switch** |
| Use it at the same time as the current one | **Open Side by Side**. **Close** quits that window. |
| Refresh limits | **↻** next to a section name, or on the selected row |
| Add an account | **+** next to a section name |
| Remove an account | The trash icon on the selected row |
| Undo, restore Codex projects, quit | **⋯** at the bottom |

The panel refreshes when you open it and once a minute. It never switches accounts by itself.

## Questions

<details>
<summary><b>Is it safe? Where do my logins go?</b></summary>

Everything stays on your Mac. There is no account, server, telemetry or analytics. Saved logins live in `~/.codex-accounts` and `~/.ai-account-switcher`, readable only by your user. Claude Desktop's tokens are copied as encrypted bytes and never decrypted. Codex tokens are used only by Codex's own tool. No token appears in output, logs or errors. This app makes no network requests of its own: limits are read by each provider's own tools.

</details>

<details>
<summary><b>Do I keep my chats when I switch?</b></summary>

Yes.

- **Codex** keeps one chat history for every account. A switch changes the login and keeps your chats and projects.
- **Claude Desktop**: your Code chats, their progress, archives, scheduled tasks, project order and sidebar sections follow you to the other account. Chats on claude.ai, Cowork sessions and published artifacts stay with the account that made them.

Details: [How it works](docs/HOW_IT_WORKS.md) and [Providers](docs/PROVIDERS.md).

</details>

<details>
<summary><b>How does side by side keep the same chats?</b></summary>

- **Codex**: both windows use Codex's own chat database, so they list and continue the same chats. The side window also gets your settings, instructions and skills.
- **Claude**: the side window opens with all of your Code chats, each ready to continue from its latest message. A chat you start in one window shows in the other the next time it opens. Your Claude preferences come along too, except permission settings (bypass permissions, auto mode, permission modes, trusted folders): turn those on in the side window if you want them, and it keeps them.
- Keep each chat open in one window at a time. The panel warns you if a Claude chat is open in both.

An account can be signed in to only one window at a time, because each sign-in replaces the one before. So while an account is open side by side, you can't switch to it in the main window or remove it. Its login is saved back when its window closes.

Each side window has its own folder in `~/Library/Application Support/Codex-Side/` or `Claude-Side/`. Keep it while you use chats started there.

Limits of a second window: Claude in Chrome, Claude scheduled tasks and Codex automations run only in the main window. If Claude updates itself, the side window may reopen as the main one: close it and open it again from the panel.

</details>

<details>
<summary><b>Is this allowed?</b></summary>

The app is for switching between accounts you own. It does not hide your device, rotate accounts when a limit runs out, or get around limits. Use each service within its terms ([OpenAI](https://openai.com/policies/terms-of-use/), [Anthropic](https://www.anthropic.com/legal/consumer-terms)).

OpenAI limits how many paid ChatGPT accounts (Go, Plus, Pro) can be used on one device; Free and work plans don't count. If ChatGPT says "Device limit reached", that account can't be used on this Mac. See [Understanding card and device limits in ChatGPT](https://help.openai.com/en/articles/20001559).

</details>

<details>
<summary><b>Where do the numbers come from?</b></summary>

| | Account in use | Other saved accounts |
|---|---|---|
| **Codex** | `codex app-server` with a copy of the login that can read but never renew, so the running app is never disturbed | `codex app-server` with the saved login; a renewed login is saved back |
| **Claude** | Claude Code's usage report after the one-time **Sign In…**; before that, Claude Desktop's own usage record (no reset times) | Same |

A reading older than 3 hours is drawn in gray. A limit whose reset time has passed shows as renewed. Accounts in use are checked again after 5 minutes, others after an hour.

</details>

<details>
<summary><b>How do I uninstall it?</b></summary>

```sh
brew uninstall --cask subscription-manager
```

Or drag **AI Subscription Manager** from Applications to the Trash. Saved logins stay in `~/.codex-accounts` and `~/.ai-account-switcher` until you remove them (`brew uninstall --zap --cask subscription-manager` moves the second one to the Trash). Side-by-side folders in `~/Library/Application Support` hold chats and are left for you.

</details>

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

`make install-cli PREFIX=/opt/homebrew` puts `account-switcher` and the `codex-account-switch` engine on your path.

## Development

```sh
make test    # Python tests, engine syntax check, Swift lifecycle checks
make build   # universal app bundle in .build.noindex/
make dmg     # disk image and checksum in dist/
```

No third-party dependencies.

- `app/`: the menu bar item, the SwiftUI panel (`app/UI/MenuPanel.swift`) and the app around a switch.
- `account_switcher/`: the JSON command line the app calls. `usage.py` reads plans and limits, `side.py` opens and closes side-by-side windows, `providers/` holds each provider's rules, and `claude_history.py` carries Claude's Code chats.
- `bin/codex-account-switch`: the Codex switch engine, also usable on its own.
- `tests/`: isolated round trips, rollback, chat preservation and side-by-side behaviour.

To release: set the version in `app/Info.plist`, `account_switcher/__init__.py` and `Casks/subscription-manager.rb`, add a `CHANGELOG.md` entry, and push a tag such as `v2.1.0`. The release workflow tests, builds and publishes the disk image with its checksum.

Bug reports and pull requests are welcome. Please read [SECURITY.md](SECURITY.md) before reporting anything that involves logins.

---

MIT © Adrien Beyk. An independent project, not affiliated with or endorsed by OpenAI or Anthropic. OpenAI, ChatGPT, Codex, Anthropic and Claude are trademarks of their owners; their logos appear only to show which apps this works with.
