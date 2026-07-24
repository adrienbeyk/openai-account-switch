// OpenAI Account Switch — a tiny macOS menu bar app that switches the
// signed-in account of the OpenAI Codex desktop app in one click, keeping
// every local conversation. Wraps the bundled `codex-account-switch` script.
// Not affiliated with OpenAI.

import AppKit

struct Profile { let name: String; let identity: String }

final class ScriptRunner {
    static let shared = ScriptRunner()

    var scriptPath: String {
        if let env = ProcessInfo.processInfo.environment["CODEX_ACCOUNT_SWITCH_BIN"],
           FileManager.default.isExecutableFile(atPath: env) { return env }
        if let bundled = Bundle.main.path(forResource: "codex-account-switch", ofType: nil) {
            return bundled
        }
        return "/usr/local/bin/codex-account-switch"
    }

    @discardableResult
    func run(_ args: [String]) throws -> (status: Int32, out: String, err: String) {
        let p = Process()
        p.executableURL = URL(fileURLWithPath: "/bin/zsh")
        p.arguments = [scriptPath] + args
        let out = Pipe(), err = Pipe()
        p.standardOutput = out
        p.standardError = err
        try p.run()
        p.waitUntilExit()
        let o = String(data: out.fileHandleForReading.readDataToEndOfFile(), encoding: .utf8) ?? ""
        let e = String(data: err.fileHandleForReading.readDataToEndOfFile(), encoding: .utf8) ?? ""
        return (p.terminationStatus, o, e)
    }

    func profiles() -> (active: String, profiles: [Profile]) {
        guard let r = try? run(["list", "--json"]), r.status == 0,
              let data = r.out.data(using: .utf8),
              let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any]
        else { return ("", []) }
        let active = obj["active"] as? String ?? ""
        let list = (obj["profiles"] as? [[String: String]] ?? []).compactMap { d -> Profile? in
            guard let n = d["name"] else { return nil }
            return Profile(name: n, identity: d["identity"] ?? "?")
        }
        return (active, list)
    }
}

final class AppDelegate: NSObject, NSApplicationDelegate, NSMenuDelegate {
    private var statusItem: NSStatusItem!
    private var switching = false

    func applicationDidFinishLaunching(_ notification: Notification) {
        statusItem = NSStatusBar.system.statusItem(withLength: NSStatusItem.squareLength)
        if let button = statusItem.button {
            button.image = NSImage(systemSymbolName: "person.crop.circle.badge.checkmark",
                                   accessibilityDescription: "OpenAI Account Switch")
            button.image?.isTemplate = true
        }
        let menu = NSMenu()
        menu.delegate = self
        statusItem.menu = menu
    }

    func menuNeedsUpdate(_ menu: NSMenu) {
        menu.removeAllItems()

        if switching {
            menu.addItem(disabled("Switching…"))
            return
        }

        let (active, profiles) = ScriptRunner.shared.profiles()

        if profiles.isEmpty {
            menu.addItem(disabled("No saved profiles yet"))
            menu.addItem(disabled("Save the current login first:"))
            menu.addItem(disabled("  codex-account-switch save <name>"))
        } else {
            menu.addItem(disabled("Codex account"))
            for p in profiles {
                let item = NSMenuItem(title: "\(p.name) — \(p.identity)",
                                      action: #selector(switchTo(_:)), keyEquivalent: "")
                item.target = self
                item.representedObject = p.name
                item.state = (p.name == active) ? .on : .off
                menu.addItem(item)
            }
        }

        menu.addItem(.separator())
        let add = NSMenuItem(title: "Add Account…", action: #selector(addAccount), keyEquivalent: "n")
        add.target = self
        menu.addItem(add)
        let quit = NSMenuItem(title: "Quit OpenAI Account Switch", action: #selector(quit), keyEquivalent: "q")
        quit.target = self
        menu.addItem(quit)
    }

    private func disabled(_ title: String) -> NSMenuItem {
        let i = NSMenuItem(title: title, action: nil, keyEquivalent: "")
        i.isEnabled = false
        return i
    }

    @objc private func switchTo(_ sender: NSMenuItem) {
        guard let name = sender.representedObject as? String, !switching else { return }
        switching = true
        setBusyIcon(true)
        DispatchQueue.global(qos: .userInitiated).async {
            let result = try? ScriptRunner.shared.run(["switch", name, "--launch"])
            DispatchQueue.main.async {
                self.switching = false
                self.setBusyIcon(false)
                if let r = result, r.status != 0 {
                    self.alert("Switch failed", r.err.isEmpty ? r.out : r.err)
                }
            }
        }
    }

    @objc private func addAccount() {
        let alert = NSAlert()
        alert.messageText = "Add a Codex account"
        alert.informativeText = "Name this profile (e.g. work, personal). Your browser will open to sign in — pick the account there."
        let field = NSTextField(frame: NSRect(x: 0, y: 0, width: 220, height: 24))
        field.placeholderString = "profile name"
        alert.accessoryView = field
        alert.addButton(withTitle: "Continue")
        alert.addButton(withTitle: "Cancel")
        NSApp.activate(ignoringOtherApps: true)
        guard alert.runModal() == .alertFirstButtonReturn else { return }
        let name = field.stringValue.trimmingCharacters(in: .whitespaces)
        guard !name.isEmpty, name.range(of: "^[A-Za-z0-9._-]+$", options: .regularExpression) != nil else {
            self.alert("Invalid name", "Use letters, numbers, dot, dash or underscore.")
            return
        }
        setBusyIcon(true)
        DispatchQueue.global(qos: .userInitiated).async {
            let result = try? ScriptRunner.shared.run(["add", name])
            DispatchQueue.main.async {
                self.setBusyIcon(false)
                if let r = result, r.status != 0 {
                    self.alert("Could not add account", r.err.isEmpty ? r.out : r.err)
                }
            }
        }
    }

    private func setBusyIcon(_ busy: Bool) {
        statusItem.button?.image = NSImage(
            systemSymbolName: busy ? "arrow.triangle.2.circlepath.circle" : "person.crop.circle.badge.checkmark",
            accessibilityDescription: "OpenAI Account Switch")
        statusItem.button?.image?.isTemplate = true
    }

    private func alert(_ title: String, _ text: String) {
        let a = NSAlert()
        a.messageText = title
        a.informativeText = text
        NSApp.activate(ignoringOtherApps: true)
        a.runModal()
    }

    @objc private func quit() { NSApp.terminate(nil) }
}

let app = NSApplication.shared
let delegate = AppDelegate()
app.delegate = delegate
app.setActivationPolicy(.accessory)
app.run()
