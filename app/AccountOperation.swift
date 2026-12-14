import AppKit

// A switch owns the app lifecycle; the user only selects an account.
// Dependencies keep lifecycle cases testable without touching a running app.
struct AccountOperation {
    var run: (Provider, String, String?) throws -> Data = { try AccountService.shared.run($0, $1, $2) }
    var closeClaude: () throws -> Bool = ClaudeLifecycle.close
    var openClaude: () -> Void = ClaudeLifecycle.open

    func perform(_ provider: Provider, _ command: String, _ value: String?, launch: Bool) throws -> Data {
        guard provider == .anthropic, ["switch", "save", "undo", "add", "sync-history"].contains(command) else {
            return try run(provider, command, value)
        }
        let preflight = command == "add" ? "preflight-login" : command == "undo" ? "preflight-undo" : "preflight"
        _ = try run(provider, preflight, command == "switch" ? value : nil)
        let wasRunning = try closeClaude()
        var succeeded = false
        defer { if wasRunning || (launch && succeeded) { openClaude() } }
        // A graceful exit can finish flushing preferences after the first capture.
        // Retry only the explicit pre-write conflict; never retry unknown/partial writes.
        for attempt in 0..<3 {
            do {
                let data = try run(provider, command, value)
                succeeded = true
                return data
            } catch let error as ServiceFailure where command == "switch" && attempt < 2 &&
                error.message == "Claude data changed before the switch. Retry after closing Claude." {
                Thread.sleep(forTimeInterval: 0.25)
                _ = try run(provider, preflight, value)
            }
        }
        throw ServiceFailure(message: "Claude is still updating its data. Your existing login is retained.")
    }
}

enum ClaudeLifecycle {
    static func close() throws -> Bool {
        var applications: [NSRunningApplication] = []
        DispatchQueue.main.sync {
            applications = NSRunningApplication.runningApplications(withBundleIdentifier: "com.anthropic.claudefordesktop")
        }
        guard !applications.isEmpty else { return false }
        var accepted = true
        DispatchQueue.main.sync {
            for application in applications where !application.isTerminated {
                if !application.terminate() { accepted = false }
            }
        }
        guard accepted else { throw ServiceFailure(message: "Claude could not quit. Finish its current task, then retry.") }
        for _ in 0..<100 {
            if applications.allSatisfy({ $0.isTerminated }) { return true }
            Thread.sleep(forTimeInterval: 0.1)
        }
        // No force quit: the provider also checks surviving workers before any write.
        throw ServiceFailure(message: "Claude is still finishing a task. Try again when it finishes.")
    }
    static func open() {
        DispatchQueue.main.async {
            NSWorkspace.shared.openApplication(at: URL(fileURLWithPath: "/Applications/Claude.app"), configuration: NSWorkspace.OpenConfiguration())
        }
    }
}
