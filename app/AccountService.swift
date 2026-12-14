import AppKit
import Foundation

// Transport and UI know provider names, never provider credential formats.
enum Provider: String, CaseIterable, Identifiable {
    case openai, anthropic
    var id: String { rawValue }
    var title: String { self == .openai ? "OpenAI" : "Anthropic" }
    var product: String { self == .openai ? "Codex" : "Claude" }
    var symbol: String { self == .openai ? "terminal" : "sparkle" }
}
struct AccountProfile: Decodable, Identifiable {
    let name: String
    let identity: String
    let display_name: String?
    var displayName: String { display_name ?? name }
    let quota: String?
    let quota_detail: String?
    var id: String { name }
}
struct ProviderSnapshot: Decodable {
    let active: String
    let profiles: [AccountProfile]
    let ready: Bool
    let message: String
    let blockers: [String]
    let pending: Bool
    let history_pending: Bool?
}
struct ServiceFailure: LocalizedError {
    let message: String
    var errorDescription: String? { message }
}
final class ProcessOutput {
    private let lock = NSLock()
    private var bytes = Data()
    func set(_ data: Data) { lock.lock(); bytes = data; lock.unlock() }
    func get() -> Data { lock.lock(); defer { lock.unlock() }; return bytes }
}
final class AccountService {
    static let shared = AccountService()
    func run(_ provider: Provider, _ command: String, _ value: String? = nil) throws -> Data {
        guard let script = Bundle.main.path(forResource: "account-switcher", ofType: nil) else {
            throw ServiceFailure(message: "The installed app is missing its account handler. Reinstall from the same repository.")
        }
        let process = Process()
        process.executableURL = URL(fileURLWithPath: "/usr/bin/python3")
        process.arguments = [script, provider.rawValue, command] + (value.map { [$0] } ?? [])
        let out = Pipe(), err = Pipe(), output = ProcessOutput(), errors = ProcessOutput()
        process.standardOutput = out; process.standardError = err
        try process.run()
        // Drain both pipes while running: interactive login can exceed a pipe buffer.
        let group = DispatchGroup()
        group.enter(); DispatchQueue.global().async { output.set(out.fileHandleForReading.readDataToEndOfFile()); group.leave() }
        group.enter(); DispatchQueue.global().async { errors.set(err.fileHandleForReading.readDataToEndOfFile()); group.leave() }
        process.waitUntilExit(); group.wait()
        let data = output.get()
        if process.terminationStatus != 0 {
            let obj = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any]
            throw ServiceFailure(message: obj?["error"] as? String ?? "The account handler could not finish. Your recovery files are retained.")
        }
        return data
    }
}

final class AccountModel: ObservableObject {
    @Published var selected: Provider = .openai
    @Published var snapshots: [Provider: ProviderSnapshot] = [:]
    @Published var errors: [Provider: String] = [:]
    @Published var busy: String? = nil
    @Published var refreshing = false
    @Published var lastResult: String? = nil
    private var refreshCount = 0
    private var historySyncAttempted = Set<String>()
    var onUpdate: (() -> Void)?

    func refresh() {
        guard !refreshing, busy == nil else { return }
        refreshing = true; refreshCount = Provider.allCases.count; onUpdate?()
        for provider in Provider.allCases {
            DispatchQueue.global(qos: .userInitiated).async {
                let result = Result { try JSONDecoder().decode(ProviderSnapshot.self, from: AccountService.shared.run(provider, "status")) }
                DispatchQueue.main.async {
                    switch result {
                    case .success(let value): self.snapshots[provider] = value; self.errors[provider] = nil
                    case .failure(let error): self.errors[provider] = error.localizedDescription
                    }
                    self.refreshCount -= 1; self.refreshing = self.refreshCount > 0; self.onUpdate?()
                    if !self.refreshing, let claude = self.snapshots[.anthropic], claude.ready,
                       claude.history_pending == true, !self.historySyncAttempted.contains(claude.active) {
                        self.historySyncAttempted.insert(claude.active)
                        self.execute(.anthropic, "sync-history", launch: true)
                    }
                }
            }
        }
    }

    func execute(_ provider: Provider, _ command: String, _ value: String? = nil, launch: Bool = false) {
        guard busy == nil, !refreshing else { return }
        busy = command == "backup" ? "Copying and verifying your Claude backup…" : "Working with \(provider.product)…"
        lastResult = nil; onUpdate?()
        DispatchQueue.global(qos: .userInitiated).async {
            let result = Result { try AccountOperation().perform(provider, command, value, launch: launch) }
            DispatchQueue.main.async {
                self.busy = nil
                switch result {
                case .success(let data):
                    let obj = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any]
                    let message = obj?["message"] as? String ?? "Complete."
                    self.lastResult = message
                    if let path = obj?["path"] as? String { self.lastResult = message + "\n" + path }

                case .failure(let error): self.showAlert("Could not finish", error.localizedDescription)
                }
                self.refresh()
            }
        }
    }
    func showAlert(_ title: String, _ message: String) {
        let alert = NSAlert(); alert.messageText = title; alert.informativeText = message
        NSApp.activate(ignoringOtherApps: true); alert.runModal()
    }
    func confirm(_ title: String, _ message: String, _ button: String) -> Bool {
        let a = NSAlert(); a.messageText = title; a.informativeText = message
        a.addButton(withTitle: button); a.addButton(withTitle: "Cancel")
        NSApp.activate(ignoringOtherApps: true)
        return a.runModal() == .alertFirstButtonReturn
    }
    func switchAccount(_ provider: Provider, _ name: String) {
        execute(provider, "switch", name, launch: true)
    }
    func namedAction(_ provider: Provider, _ command: String) {
        let a = NSAlert()
        a.messageText = command == "add" ? "Add a Codex account" : "Save the current \(provider.product) login"
        a.informativeText = provider == .openai
            ? (command == "add" ? "Choose a name. Your browser will open for sign-in." : "Choose a name for your current account.")
            : "Choose a name for the account signed into Claude."
        let field = NSTextField(frame: NSRect(x: 0, y: 0, width: 280, height: 26)); field.placeholderString = "personal or work"
        a.accessoryView = field; a.addButton(withTitle: "Continue"); a.addButton(withTitle: "Cancel")
        NSApp.activate(ignoringOtherApps: true)
        guard a.runModal() == .alertFirstButtonReturn else { return }
        let name = field.stringValue.trimmingCharacters(in: .whitespacesAndNewlines)
        guard name.range(of: "^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$", options: .regularExpression) != nil else {
            showAlert("Choose a valid profile name", "Use 1–64 letters, numbers, dots, dashes or underscores. Start with a letter or number."); return
        }
        execute(provider, command, name)
    }
    func chooseBackup() {
        let panel = NSOpenPanel(); panel.title = "Choose a Claude backup destination"
        panel.message = "Choose a disk with enough free space. Claude must be fully closed. Backups include Desktop data, local Code history and managed worktrees."
        panel.canChooseFiles = false; panel.canChooseDirectories = true; panel.canCreateDirectories = true
        panel.prompt = "Back Up Here"
        guard panel.runModal() == .OK, let url = panel.url else { return }
        execute(.anthropic, "backup", url.path)
    }
    func setupClaude() { namedAction(.anthropic, "save") }
    func restoreProjects(_ name: String) {
        if confirm("Restore local projects from \(name)?", "Finish Codex tasks first. Codex will close and reopen. Your current login is kept. The existing engine restores local project links and leaves chat databases unchanged.", "Restore Projects") {
            execute(.openai, "repair-projects", name)
        }
    }
}
