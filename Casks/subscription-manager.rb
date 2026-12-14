# Homebrew cask. This repository is its own tap:
#   brew tap adrienbeyk/subscription-manager https://github.com/adrienbeyk/openai-anthropic-subscription-manager
#   brew install --cask subscription-manager
cask "subscription-manager" do
  version "2.1.0"
  sha256 :no_check # Each release publishes its SHA-256 next to the disk image.

  url "https://github.com/adrienbeyk/openai-anthropic-subscription-manager/releases/download/v#{version}/SubscriptionManager.dmg"
  name "OpenAI & Anthropic Subscription Manager"
  desc "Switch between and use several OpenAI and Anthropic subscriptions"
  homepage "https://github.com/adrienbeyk/openai-anthropic-subscription-manager"

  depends_on macos: :ventura

  app "Subscription Manager.app"

  uninstall quit: "com.adrienbeyk.openai-account-switch"

  zap trash: "~/.ai-account-switcher"

  caveats <<~EOS
    Subscription Manager is open source and not notarized by Apple.
    If macOS says it cannot be opened, open System Settings > Privacy & Security
    and click "Open Anyway" once.
    Saved Codex logins stay in ~/.codex-accounts until you remove them.
  EOS
end
