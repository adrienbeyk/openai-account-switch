# OpenAI Account Switch

**Switch ChatGPT accounts in the OpenAI Codex desktop app in one click. Keep every conversation.**

![Platform](https://img.shields.io/badge/platform-macOS%2012%2B-black)
![Built with](https://img.shields.io/badge/built%20with-Swift%20%2B%20zsh-orange)
![License](https://img.shields.io/badge/license-MIT-green)
![Dependencies](https://img.shields.io/badge/dependencies-zero-blue)

Hit your Codex quota mid-task? Juggling a work and a personal account? The Codex app makes you log out and log back in by hand, and there is no account switcher. This tool puts one in your menu bar.

Click the icon. Pick the account. The app restarts signed into it, with your full conversation history exactly where you left it. Three seconds, zero re-setup.

## Why people want this

- **Quota tag-team.** One plan runs dry, you flip to the other and keep working.
- **Work / personal separation.** Same machine, same app, two identities, one click apart.
- **One history.** Both accounts see the same local conversations, because nothing about your data moves. Only the credentials change.

## Features

- 🖱 **Menu bar native.** A tiny Swift app (105 KB, zero dependencies). Checkmark shows the live account.
- 🔁 **True switching.** Quits the app, swaps credentials, relaunches. It also kills the app's hidden background agent that survives quitting and would otherwise keep serving the old account.
- 💬 **Conversations untouched.** No databases edited, no files migrated, no app internals patched. Update-proof by design.
- 🔐 **Token hygiene.** Profiles stored with `600` permissions. Identity labels come from decoding public JWT claims locally. Token material is never printed or transmitted.
- ⌨️ **Full CLI included.** Everything the menu does, scriptable: `codex-account-switch switch work`.
- 🛟 **Loss-proof swaps.** The outgoing account's freshest tokens are always saved back to its profile first, and unknown live credentials are preserved as a recovery profile, never overwritten.

## Install (30 seconds)

```bash
git clone https://github.com/adrienbeyk/openai-account-switch.git
cd openai-account-switch
make install
```

That builds the menu bar app locally and drops it in /Applications. Optional CLI on your PATH:

```bash
make install-cli
```

Requires macOS 12+ and Xcode command line tools. No Homebrew, no runtime, no telemetry.

## Use

```bash
# 1. Save the account you're currently signed into
codex-account-switch save personal

# 2. Add your second account (your browser opens to sign in)
codex-account-switch add work
```

From then on: click the menu bar icon, pick the account. Done.

The CLI mirrors everything:

```
codex-account-switch save <name>     save the currently signed-in account as a profile
codex-account-switch add <name>      sign a new account in (browser) and save it
codex-account-switch switch <name>   stop app, swap credentials, relaunch
codex-account-switch list            show profiles (* = active)
codex-account-switch current         active profile + live identity
codex-account-switch doctor          sanity checks
```

## How it works

The Codex desktop app keeps credentials in one file (`~/.codex/auth.json`) and your conversations right next to it. With the app fully stopped, swapping that one file switches the signed-in account; the conversation store is never touched, so every account sees the same history.

The non-obvious parts this tool handles for you: the app's `codex app-server` process survives quitting and holds the old account's tokens in memory, and the ChatGPT VS Code extension shares the same credentials file and would write stale tokens back. Both are stopped during a switch. Full details in [docs/HOW_IT_WORKS.md](docs/HOW_IT_WORKS.md).

## Good to know

- **Rate limits stay per account.** You get the other account's quota, nothing is merged.
- **Switching restarts the app**, so finish or pause a running agent task first.
- **Keychain credential mode is out of scope.** If you set `cli_auth_credentials_store = "keyring"` in your Codex config, credentials are not in `auth.json` and this tool will not switch them. The file-based default is what virtually everyone runs.
- **Back up `~/.codex` before first use.** The tool only ever copies and atomically replaces the credentials file, but your conversation store is valuable and this is an unsupported workaround by nature.
- Tested against the Codex desktop app 26.721.x on macOS 26 (the app installs as ChatGPT.app, bundle id `com.openai.codex`; installs named Codex.app are handled too).

## Prior art

[codex-multi-account](https://github.com/ccheney/codex-multi-account) runs parallel desktop instances. [multi-cli](https://github.com/Spielewoy/multi-cli) does CLI profiles. [codex-switcher](https://github.com/Lampese/codex-switcher) and [codex-auth](https://github.com/loongphy/codex-auth) swap CLI credentials. This project is the desktop-app-first take: one app, shared history, native menu bar UI, and the process choreography that makes a swap actually stick.

## License

MIT © [Adrien Beyk](https://github.com/adrienbeyk)

Not affiliated with, endorsed by, or sponsored by OpenAI. "OpenAI", "ChatGPT" and "Codex" are trademarks of OpenAI; this is an independent utility that automates what a user could do by hand.
