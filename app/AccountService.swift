import AppKit
import Foundation

// Transport and UI know provider names, never provider credential formats.
enum Provider: String, CaseIterable, Identifiable {
    case openai, anthropic
    var id: String { rawValue }
    var title: String { self == .openai ? "OpenAI" : "Anthropic" }
    var product: String { self == .openai ? "Codex" : "Claude" }
}

struct UsageWindow: Decodable, Hashable, Identifiable {
    let label: String
    let used: Double
    let resets_at: Double?
    let renewed: Bool?
    var id: String { label }
    var resetsAt: Date? { resets_at.map { Date(timeIntervalSince1970: $0) } }
}

struct AccountProfile: Decodable, Identifiable {
    let name: String
    let identity: String
    let display_name: String?
    let email: String?
    let plan: String?
    let windows: [UsageWindow]?
    let usage_at: Double?
    let source: String?
    let needs_login: Bool?
    let limits_connected: Bool?
    let active: Bool?
    let stale: Bool?
    let side: Bool?
    var id: String { name }
    /// Running in a side-by-side copy of the app.
    var isSide: Bool { side ?? false }
    /// Claude without its own usage sign-in: percentages only, no reset times.
    var needsUsageSignIn: Bool { !(limits_connected ?? true) || ((limits_connected ?? false) && (needs_login ?? false)) }
    var isStale: Bool { stale ?? false }
    var title: String { (email?.isEmpty == false ? email : nil) ?? display_name ?? name }
    var isActive: Bool { active ?? false }
    var meters: [UsageWindow] { windows ?? [] }
    var checkedAt: Date? { usage_at.map { Date(timeIntervalSince1970: $0) } }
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
    func run(_ provider: Provider, _ command: String, _ value: String? = nil, started: ((Process) -> Void)? = nil) throws -> Data {
        guard let script = Bundle.main.path(forResource: "account-switcher", ofType: nil) else {
            throw ServiceFailure(message: "The installed app is missing its account handler. Reinstall from the same repository.")
        }
        let process = Process()
        process.executableURL = URL(fileURLWithPath: "/usr/bin/python3")
        process.arguments = [script, provider.rawValue, command] + (value.map { [$0] } ?? [])
        let out = Pipe(), err = Pipe(), output = ProcessOutput(), errors = ProcessOutput()
        process.standardOutput = out; process.standardError = err
        try process.run()
        started?(process)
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
    @Published var snapshots: [Provider: ProviderSnapshot] = [:]
    @Published var errors: [Provider: String] = [:]
    @Published var busy: String? = nil
    @Published var refreshing = false
    @Published var checking: Set<Provider> = []
    @Published var notice: String? = nil
    @Published var selection: String? = nil
    @Published var lastRefresh: Date? = nil
    @Published var canCancel = false
    var dismiss: (() -> Void)?
    private var refreshCount = 0
    private var queued: (() -> Void)?
    private var historySyncAttempted = Set<String>()
    private var login: Process?
    private var cancelled = false
    /// After Add Claude Account: the accounts that existed, to offer the usage sign-in for the new one.
    private var claudeBeforeAdd: Set<String>?
    @Published var usageOffer: String? = nil

    // MARK: reading

    func refresh() {
        guard !refreshing else { return }
        refreshing = true; refreshCount = Provider.allCases.count
        for provider in Provider.allCases {
            DispatchQueue.global(qos: .userInitiated).async {
                let result = Result { try JSONDecoder().decode(ProviderSnapshot.self, from: AccountService.shared.run(provider, "status")) }
                DispatchQueue.main.async {
                    switch result {
                    case .success(let value):
                        self.snapshots[provider] = value; self.errors[provider] = nil
                        if provider == .anthropic { self.offerUsageSignIn(value) }
                    case .failure(let error): self.errors[provider] = error.localizedDescription
                    }
                    self.refreshCount -= 1; self.refreshing = self.refreshCount > 0
                    if !self.refreshing { self.lastRefresh = Date(); self.afterRefresh() }
                }
            }
        }
    }

    private func afterRefresh() {
        if let next = queued { queued = nil; next(); return }
        if busy == nil, let claude = snapshots[.anthropic], claude.ready, claude.history_pending == true,
           !historySyncAttempted.contains(claude.active) {
            historySyncAttempted.insert(claude.active)
            execute(.anthropic, "sync-history", launch: true, message: "Bringing your Claude Code chats across…")
        }
    }

    /// Live limits. Without `force` the handler only rechecks readings that are stale.
    func checkUsage(_ provider: Provider? = nil, only: String? = nil, force: Bool = false) {
        for p in provider.map({ [$0] }) ?? Provider.allCases where !checking.contains(p) {
            checking.insert(p)
            let value: String? = force ? (only ?? "all") : nil
            DispatchQueue.global(qos: .utility).async {
                let result = Result { try AccountService.shared.run(p, "usage", value) }
                DispatchQueue.main.async {
                    self.checking.remove(p)
                    if case .failure(let error) = result, force { self.notice = error.localizedDescription }
                    self.refresh()
                }
            }
        }
    }

    func opened() {
        refresh()
        checkUsage()
    }

    // MARK: actions

    func execute(_ provider: Provider, _ command: String, _ value: String? = nil, launch: Bool = false,
                 message: String? = nil, cancellable: Bool = false) {
        guard busy == nil else { return }
        if refreshing {
            queued = { self.execute(provider, command, value, launch: launch, message: message, cancellable: cancellable) }
            return
        }
        busy = message ?? "Working with \(provider.product)…"
        canCancel = cancellable; notice = nil; cancelled = false
        DispatchQueue.global(qos: .userInitiated).async {
            let result: Result<Data, Error>
            if cancellable {
                result = Result { try AccountService.shared.run(provider, command, value, started: { p in
                    // Cancel may arrive before the process exists; both run on main, in order.
                    DispatchQueue.main.async { if self.cancelled { p.terminate() } else { self.login = p } }
                }) }
            } else {
                result = Result { try AccountOperation().perform(provider, command, value, launch: launch) }
            }
            DispatchQueue.main.async {
                self.busy = nil; self.canCancel = false; self.login = nil
                switch result {
                case .success(let data):
                    let obj = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any]
                    self.notice = obj?["message"] as? String ?? "Done."
                case .failure(let error):
                    if self.cancelled { self.notice = "Sign-in cancelled. Nothing was changed." }
                    else { self.showAlert("Could not finish", error.localizedDescription) }
                }
                self.refresh()
            }
        }
    }

    func cancel() { cancelled = true; login?.terminate() }

    func switchTo(_ provider: Provider, _ profile: AccountProfile) {
        guard !profile.isActive else { return }
        selection = nil
        execute(provider, "switch", profile.name, launch: true, message: "Switching \(provider.product) to \(profile.title)…")
    }

    func add(_ provider: Provider) {
        if provider == .openai {
            execute(.openai, "login", message: "Finish signing in in your browser…", cancellable: true)
            return
        }
        guard confirm("Add a Claude account?",
                      "Claude closes, then opens signed out. Sign in with the other account; it is saved here automatically. Your local Code chats stay.",
                      "Continue") else { return }
        claudeBeforeAdd = Set((snapshots[.anthropic]?.profiles ?? []).map(\.identity))
        execute(.anthropic, "add", launch: true, message: "Opening Claude to sign in…")
    }

    func saveLiveCodex() {
        execute(.openai, "save", message: "Saving the Codex account in use…")
    }

    /// One Claude Code sign-in per account, kept by this app, reads live usage with reset times.
    /// It is separate from Claude Desktop's login, which it never touches.
    func signInForUsage(_ profile: AccountProfile) {
        if usageOffer == profile.identity { usageOffer = nil }
        execute(.anthropic, "login", profile.identity, message: "Sign in as \(profile.title) in your browser for live usage…", cancellable: true)
    }

    /// A newly added Claude account is offered the usage sign-in right away.
    private func offerUsageSignIn(_ snapshot: ProviderSnapshot) {
        guard let before = claudeBeforeAdd else { return }
        if let added = snapshot.profiles.first(where: { !before.contains($0.identity) }) {
            claudeBeforeAdd = nil
            if added.needsUsageSignIn { usageOffer = added.identity }
        }
    }

    // MARK: side by side

    func openSide(_ provider: Provider, _ profile: AccountProfile) {
        let seen = "sideBySideExplained." + provider.rawValue
        if !UserDefaults.standard.bool(forKey: seen) {
            guard confirm("Open \(profile.title) side by side?", Self.sideNote(provider), "Open") else { return }
            UserDefaults.standard.set(true, forKey: seen)
        }
        selection = nil
        execute(provider, "side", provider == .openai ? profile.name : profile.identity,
                message: "Opening another \(provider.product) as \(profile.title)…")
    }

    func closeSide(_ provider: Provider, _ profile: AccountProfile) {
        selection = nil
        execute(provider, "close-side", provider == .openai ? profile.name : profile.identity,
                message: "Closing the side-by-side \(provider.product)…")
    }

    static func sideNote(_ provider: Provider) -> String {
        provider == .openai
            ? "A second Codex window opens, signed in to this account with its saved login. It lists and continues the same chats as the main Codex, with your settings, instructions and skills. The first time, Codex asks a few setup questions. Keep each chat open in one window at a time. While it is open, the main Codex can't switch to this account."
            : "A second Claude window opens, signed in to this account with its saved login and all of your Code chats. Each chat continues from its latest turn. Keep each chat open in one window at a time; the panel warns if one is open in both. Chats started in one window show in the other the next time it opens. Your preferences come along; permission settings such as bypass permissions are set in each window. Claude in Chrome and scheduled tasks stay in the main window."
    }

    func signInAgain(_ profile: AccountProfile) {
        execute(.openai, "login", message: "Sign in as \(profile.title) in your browser…", cancellable: true)
    }

    func refreshAccount(_ provider: Provider, _ profile: AccountProfile) {
        checkUsage(provider, only: provider == .openai ? profile.name : profile.identity, force: true)
    }

    func remove(_ provider: Provider, _ profile: AccountProfile) {
        guard confirm("Remove \(profile.title)?",
                      "Its saved login moves to the Trash. Chats and projects stay. You can add the account again later.",
                      "Remove") else { return }
        selection = nil
        execute(provider, "remove", provider == .openai ? profile.name : profile.identity, message: "Removing \(profile.title)…")
    }

    func undoClaude() {
        guard confirm("Undo the last Claude switch?", "Claude closes and reopens with the previous account.", "Undo") else { return }
        execute(.anthropic, "undo", launch: true, message: "Restoring the previous Claude account…")
    }

    func restoreProjects(_ name: String) {
        guard confirm("Restore Codex projects from \(name)?",
                      "Finish Codex tasks first. Codex closes and reopens. Your current login is kept; chats are not changed.",
                      "Restore Projects") else { return }
        execute(.openai, "repair-projects", name, message: "Restoring Codex projects…")
    }

    // MARK: dialogs

    func showAlert(_ title: String, _ message: String) {
        dismiss?()
        let alert = NSAlert(); alert.messageText = title; alert.informativeText = message
        NSApp.activate(ignoringOtherApps: true); alert.runModal()
    }

    func confirm(_ title: String, _ message: String, _ button: String) -> Bool {
        dismiss?()
        let a = NSAlert(); a.messageText = title; a.informativeText = message
        a.addButton(withTitle: button); a.addButton(withTitle: "Cancel")
        NSApp.activate(ignoringOtherApps: true)
        return a.runModal() == .alertFirstButtonReturn
    }
}
