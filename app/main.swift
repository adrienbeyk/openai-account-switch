import AppKit
import SwiftUI

final class AppDelegate: NSObject, NSApplicationDelegate {
    let model = AccountModel()
    var statusItem: NSStatusItem!
    var window: NSWindow?
    var refreshTimer: Timer?

    func applicationDidFinishLaunching(_ notification: Notification) {
        statusItem = NSStatusBar.system.statusItem(withLength: NSStatusItem.squareLength)
        statusItem.button?.image = NSImage(systemSymbolName: "person.2.crop.square.stack", accessibilityDescription: "Account Switcher")
        statusItem.button?.image?.isTemplate = true
        model.onUpdate = { [weak self] in self?.rebuildMenu() }
        rebuildMenu(); model.refresh()
        refreshTimer = Timer.scheduledTimer(withTimeInterval: 10, repeats: true) { [weak self] _ in self?.model.refresh() }
        // Retain the existing details view for development, without putting it in the user's flow.
        if CommandLine.arguments.contains("--details") { showDetails() }
    }
    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        statusItem.button?.performClick(nil)
        return false
    }
    func rebuildMenu() {
        let menu = NSMenu(); menu.autoenablesItems = false
        let available = model.busy == nil && !model.refreshing
        if let busy = model.busy { menu.addItem(label(busy)); menu.addItem(.separator()) }
        for provider in Provider.allCases {
            menu.addItem(label(provider.product))
            if let state = model.snapshots[provider], !state.profiles.isEmpty {
                for profile in state.profiles {
                    var title = profile.displayName
                    if let quota = profile.quota, !quota.isEmpty { title += " · \(quota) used" }
                    let item = action(title, #selector(switchFromMenu(_:)))
                    item.representedObject = [provider.rawValue, profile.name]
                    item.state = profile.name == state.active ? .on : .off
                    item.isEnabled = available && profile.name != state.active
                    item.toolTip = profile.identity + (profile.quota_detail.map { "\n" + $0 } ?? "")
                    menu.addItem(item)
                }
            } else if model.refreshing && model.snapshots[provider] == nil {
                menu.addItem(label("Loading…"))
            } else if provider == .anthropic {
                let item = action("Open Claude to Sign In…", #selector(openClaude)); item.isEnabled = available; menu.addItem(item)
            } else {
                let item = action("Save Current Codex Account…", #selector(saveAccount(_:)))
                item.representedObject = provider.rawValue; item.isEnabled = available; menu.addItem(item)
            }
            menu.addItem(.separator())
        }
        let add = action("Add Codex Account…", #selector(addCodex)); add.isEnabled = available; menu.addItem(add)
        let addClaude = action("Add Claude Account…", #selector(addClaude)); addClaude.isEnabled = available; menu.addItem(addClaude)
        let more = NSMenu(); more.autoenablesItems = false
        for provider in [Provider.openai] {
            let item = action("Save Current \(provider.product) Account…", #selector(saveAccount(_:)))
            item.representedObject = provider.rawValue; item.isEnabled = available; more.addItem(item)
        }
        let projects = NSMenu(); projects.autoenablesItems = false
        if let state = model.snapshots[.openai] {
            for profile in state.profiles where profile.name != state.active {
                let item = action(profile.name, #selector(restoreProjects(_:))); item.representedObject = profile.name
                item.isEnabled = available; projects.addItem(item)
            }
        }
        let restore = NSMenuItem(title: "Restore Codex Projects From", action: nil, keyEquivalent: ""); restore.submenu = projects
        restore.isEnabled = available && !projects.items.isEmpty; more.addItem(restore)
        let undo = action("Undo Claude Switch", #selector(undoClaude)); undo.isEnabled = available; more.addItem(undo)
        let extras = NSMenuItem(title: "More", action: nil, keyEquivalent: ""); extras.submenu = more; menu.addItem(extras)
        let quit = action("Quit Account Switcher", #selector(quit)); quit.keyEquivalent = "q"; quit.isEnabled = model.busy == nil
        menu.addItem(quit); statusItem.menu = menu
    }
    private func label(_ text: String) -> NSMenuItem {
        let item = NSMenuItem(title: text, action: nil, keyEquivalent: ""); item.isEnabled = false; return item
    }
    private func action(_ text: String, _ selector: Selector) -> NSMenuItem {
        let item = NSMenuItem(title: text, action: selector, keyEquivalent: ""); item.target = self; return item
    }
    @objc func switchFromMenu(_ item: NSMenuItem) {
        guard let value = item.representedObject as? [String], value.count == 2, let provider = Provider(rawValue: value[0]) else { return }
        model.switchAccount(provider, value[1])
    }
    @objc func saveAccount(_ item: NSMenuItem) {
        guard let name = item.representedObject as? String, let provider = Provider(rawValue: name) else { return }
        model.namedAction(provider, "save")
    }
    @objc func openClaude() { ClaudeLifecycle.open() }
    @objc func addClaude() { model.execute(.anthropic, "add", launch: true) }
    @objc func addCodex() { model.namedAction(.openai, "add") }
    @objc func undoClaude() { model.execute(.anthropic, "undo") }
    @objc func restoreProjects(_ item: NSMenuItem) {
        guard let name = item.representedObject as? String else { return }
        model.restoreProjects(name)
    }
    @objc func refresh() { model.refresh() }
    @objc func quit() { NSApp.terminate(nil) }
    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        model.busy == nil ? .terminateNow : .terminateCancel
    }
    private func showDetails() {
        let details = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 960, height: 740), styleMask: [.titled, .closable, .resizable], backing: .buffered, defer: false)
        details.title = "Account Switcher Details"; details.contentView = NSHostingView(rootView: Dashboard(model: model))
        details.isReleasedWhenClosed = false; details.center(); details.makeKeyAndOrderFront(nil); window = details
    }
}
let app = NSApplication.shared
let delegate = AppDelegate()
app.delegate = delegate
app.setActivationPolicy(.accessory)
app.run()
