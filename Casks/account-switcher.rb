# Homebrew cask, served from this repository as a tap:
#   brew tap adrienbeyk/account-switcher https://github.com/adrienbeyk/openai-account-switch
#   brew install --cask account-switcher
cask "account-switcher" do
  version "2.1.0"
  sha256 :no_check # Checksum is published beside each disk image in the GitHub release.

  url "https://github.com/adrienbeyk/openai-account-switch/releases/download/v#{version}/AccountSwitcher-#{version}.dmg"
  name "OpenAI & Anthropic Account Switcher"
  desc "Switch Codex and Claude Desktop accounts and see their usage limits"
  homepage "https://github.com/adrienbeyk/openai-account-switch"

  depends_on macos: :ventura

  app "OpenAI Account Switch.app"

  uninstall quit: "com.adrienbeyk.openai-account-switch"

  zap trash: "~/.ai-account-switcher"

  caveats <<~EOS
    This build is not notarized by Apple. On first launch macOS may block it:
    open System Settings → Privacy & Security and choose Open Anyway.
    Saved Codex logins stay in ~/.codex-accounts until you remove them.
  EOS
end
