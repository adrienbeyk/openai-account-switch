import Foundation

@main struct AccountOperationTests {
    struct Failure: Error {}
    static func main() throws {
        var passed = 0
        func check(_ title: String, _ body: () throws -> Void) rethrows {
            try body(); passed += 1
        }
        func scenario(_ provider: Provider = .anthropic, _ command: String = "switch", running: Bool = true,
                      launch: Bool = true, failAt: String? = nil, expected: [String]) {
            var events: [String] = []
            let operation = AccountOperation(run: { p, cmd, value in
                events.append("\(p.rawValue):\(cmd):\(value ?? "")")
                if failAt == cmd { throw Failure() }; return Data("{}".utf8)
            }, closeClaude: {
                events.append("quit"); if failAt == "quit" { throw Failure() }; return running
            }, openClaude: { events.append("reopen") })
            do {
                _ = try operation.perform(provider, command, "work", launch: launch)
                precondition(failAt == nil, "Expected a failure")
            } catch { precondition(failAt != nil, "Unexpected failure") }
            precondition(events == expected, "Wrong lifecycle: \(events), expected \(expected)")
        }
        check("Codex still delegates directly") {
            scenario(.openai, expected: ["openai:switch:work"])
        }
        check("One Claude selection handles quit, switch and reopen") {
            scenario(expected: ["anthropic:preflight:work", "quit", "anthropic:switch:work", "reopen"])
        }
        check("Capture quits and reopens automatically") {
            scenario(.anthropic, "save", expected: ["anthropic:preflight:", "quit", "anthropic:save:work", "reopen"])
        }
        check("Unsupported state never quits Claude") {
            scenario(failAt: "preflight", expected: ["anthropic:preflight:work"])
        }
        check("Rejected quit never writes credentials") {
            scenario(failAt: "quit", expected: ["anthropic:preflight:work", "quit"])
        }
        check("Failed switch reopens an app that was running") {
            scenario(failAt: "switch", expected: ["anthropic:preflight:work", "quit", "anthropic:switch:work", "reopen"])
        }
        check("Failed switch leaves a previously closed app closed") {
            scenario(running: false, failAt: "switch", expected: ["anthropic:preflight:work", "quit", "anthropic:switch:work"])
        }
        check("Successful switch opens a previously closed app") {
            scenario(running: false, expected: ["anthropic:preflight:work", "quit", "anthropic:switch:work", "reopen"])
        }
        check("Saving a closed login does not launch Claude") {
            scenario(.anthropic, "save", running: false, launch: false, expected: ["anthropic:preflight:", "quit", "anthropic:save:work"])
        }
        check("Undo uses the recovery preflight") {
            scenario(.anthropic, "undo", expected: ["anthropic:preflight-undo:", "quit", "anthropic:undo:work", "reopen"])
        }
        check("Add Claude account preflights, quits normally, and opens native sign-in") {
            scenario(.anthropic, "add", expected: ["anthropic:preflight-login:", "quit", "anthropic:add:work", "reopen"])
        }
        check("New Claude login seeds history with the same automatic lifecycle") {
            scenario(.anthropic, "sync-history", expected: ["anthropic:preflight:", "quit", "anthropic:sync-history:work", "reopen"])
        }
        try check("Automatic account labels are shown instead of storage IDs") {
            let data = Data(#"{"name":"auto-private-id","identity":"account-id","display_name":"personal@example.com"}"#.utf8)
            let profile = try JSONDecoder().decode(AccountProfile.self, from: data)
            precondition(profile.displayName == "personal@example.com")
        }
        try check("Existing Codex profile names remain unchanged") {
            let data = Data(#"{"name":"work","identity":"account-id"}"#.utf8)
            let profile = try JSONDecoder().decode(AccountProfile.self, from: data)
            precondition(profile.displayName == "work")
        }
        try check("Pre-write shutdown conflict retries without another quit or reopen") {
            var attempts = 0, quits = 0, opens = 0, checks = 0
            let op = AccountOperation(run: { _, command, _ in
                if command == "preflight" { checks += 1 }
                if command == "switch" {
                    attempts += 1
                    if attempts == 1 { throw ServiceFailure(message: "Claude data changed before the switch. Retry after closing Claude.") }
                }
                return Data("{}".utf8)
            }, closeClaude: { quits += 1; return true }, openClaude: { opens += 1 })
            _ = try op.perform(.anthropic, "switch", "work", launch: true)
            precondition(attempts == 2 && quits == 1 && opens == 1 && checks == 2)
        }
        check("Repeated pre-write conflicts stop after three attempts") {
            var attempts = 0, opens = 0
            let op = AccountOperation(run: { _, command, _ in
                if command == "switch" { attempts += 1; throw ServiceFailure(message: "Claude data changed before the switch. Retry after closing Claude.") }
                return Data("{}".utf8)
            }, closeClaude: { true }, openClaude: { opens += 1 })
            do { _ = try op.perform(.anthropic, "switch", "work", launch: true); preconditionFailure() } catch {}
            precondition(attempts == 3 && opens == 1)
        }
        print("Passed \(passed) lifecycle and label checks.")
    }
}
