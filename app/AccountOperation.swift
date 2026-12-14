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
    static let bundleID = "com.anthropic.claudefordesktop"
    static let canonical = (NSHomeDirectory() as NSString).appendingPathComponent("Library/Application Support/Claude")

    /// A copy started with its own --user-data-dir owns different data: never quit it.
    static func isOtherCopy(_ pid: pid_t) -> Bool {
        let ps = Process(); let out = Pipe()
        ps.executableURL = URL(fileURLWithPath: "/bin/ps")
        ps.arguments = ["-ww", "-o", "args=", "-p", String(pid)]
        ps.standardOutput = out; ps.standardError = FileHandle.nullDevice
        guard (try? ps.run()) != nil else { return false }
        let data = out.fileHandleForReading.readDataToEndOfFile(); ps.waitUntilExit()
        let args = String(decoding: data, as: UTF8.self)
        guard let range = args.range(of: "--user-data-dir=") else { return false }
        var folder = String(args[range.upperBound...])
        if let next = folder.range(of: " --") { folder = String(folder[..<next.lowerBound]) }
        folder = folder.trimmingCharacters(in: .whitespacesAndNewlines).trimmingCharacters(in: CharacterSet(charactersIn: "\""))
        return (folder as NSString).standardizingPath != (canonical as NSString).standardizingPath
    }

    static func mainCopies() -> [NSRunningApplication] {
        var all: [NSRunningApplication] = []
        DispatchQueue.main.sync { all = NSRunningApplication.runningApplications(withBundleIdentifier: bundleID) }
        return all.filter { !$0.isTerminated && !isOtherCopy($0.processIdentifier) }
    }

    static func close() throws -> Bool {
        let applications = mainCopies()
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
        DispatchQueue.global(qos: .userInitiated).async {
            let others = NSRunningApplication.runningApplications(withBundleIdentifier: bundleID)
                .filter { !$0.isTerminated && isOtherCopy($0.processIdentifier) }
            let configuration = NSWorkspace.OpenConfiguration()
            // With a second copy running, a plain open would only bring that copy forward.
            configuration.createsNewApplicationInstance = !others.isEmpty
            DispatchQueue.main.async {
                NSWorkspace.shared.openApplication(at: URL(fileURLWithPath: "/Applications/Claude.app"), configuration: configuration)
            }
        }
    }
}
