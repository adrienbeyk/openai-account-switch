import AppKit
import SwiftUI

// One calm panel: two providers, one row per account, limits with reset times.
// A click selects a row and reveals its actions, so a stray click never closes an app.

struct MenuPanel: View {
    @ObservedObject var model: AccountModel

    var body: some View {
        VStack(spacing: 0) {
            if let busy = model.busy {
                BusyBanner(text: busy, cancel: model.canCancel ? { model.cancel() } : nil)
            }
            ForEach(Provider.allCases) { provider in
                ProviderSection(model: model, provider: provider)
                if provider != Provider.allCases.last { Divider().padding(.horizontal, 14) }
            }
            Divider()
            Footer(model: model)
        }
        .frame(width: 356)
        .padding(.top, 4)
    }
}

// MARK: - Sections

struct ProviderSection: View {
    @ObservedObject var model: AccountModel
    let provider: Provider

    private var snapshot: ProviderSnapshot? { model.snapshots[provider] }

    var body: some View {
        VStack(alignment: .leading, spacing: 1) {
            HStack(spacing: 6) {
                Text(provider.title)
                    .font(.system(size: 12, weight: .semibold))
                Text(provider.product)
                    .font(.system(size: 11))
                    .foregroundStyle(.tertiary)
                Spacer()
                if model.checking.contains(provider) {
                    ProgressView().controlSize(.small).scaleEffect(0.6).frame(width: 16, height: 16)
                }
                IconButton(symbol: "arrow.clockwise", help: "Check limits now") {
                    model.checkUsage(provider, force: true)
                }
                .disabled(model.checking.contains(provider))
                IconButton(symbol: "plus", help: "Add a \(provider.product) account") { model.add(provider) }
                    .disabled(model.busy != nil)
            }
            .padding(.leading, 16).padding(.trailing, 10).padding(.top, 8).padding(.bottom, 3)

            if let error = model.errors[provider] {
                Notice(symbol: "exclamationmark.triangle.fill", text: error, tint: .orange)
            }
            if let blockers = snapshot?.blockers, !blockers.isEmpty {
                ForEach(blockers, id: \.self) { text in
                    if provider == .openai && text.contains("not saved") {
                        Notice(symbol: "person.crop.circle.badge.questionmark", text: text, tint: .orange,
                               action: ("Save It", { model.saveLiveCodex() }))
                    } else {
                        Notice(symbol: "exclamationmark.triangle.fill", text: text, tint: .orange)
                    }
                }
            }
            if provider == .anthropic, model.busy == nil, let id = model.usageOffer,
               let added = snapshot?.profiles.first(where: { $0.identity == id }) {
                Notice(symbol: "checkmark.circle", text: "\(added.title) was added. Sign in once more for live usage and reset times.",
                       tint: .accentColor, action: ("Sign In…", { model.signInForUsage(added) }),
                       close: { model.usageOffer = nil })
            }
            if let profiles = snapshot?.profiles, !profiles.isEmpty {
                ForEach(profiles) { profile in
                    AccountRow(model: model, provider: provider, profile: profile)
                }
            } else if snapshot == nil && model.errors[provider] == nil {
                Text("Loading…").font(.system(size: 12)).foregroundStyle(.secondary)
                    .padding(.horizontal, 16).padding(.vertical, 8)
            } else if snapshot != nil {
                Text("No accounts yet. Use + to add one.").font(.system(size: 12)).foregroundStyle(.secondary)
                    .padding(.horizontal, 16).padding(.vertical, 8)
            }
        }
        .padding(.bottom, 6)
    }
}

// MARK: - Account row

struct AccountRow: View {
    @ObservedObject var model: AccountModel
    let provider: Provider
    let profile: AccountProfile
    @State private var hover = false

    private var key: String { provider.rawValue + "|" + profile.name }
    private var selected: Bool { model.selection == key }
    private var usageSignIn: Bool { provider == .anthropic && profile.needsUsageSignIn }

    private var symbol: String {
        profile.isActive ? "checkmark.circle.fill" : profile.isSide ? "rectangle.split.2x1.fill" : "circle"
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 5) {
            HStack(spacing: 7) {
                Image(systemName: symbol)
                    .font(.system(size: profile.isSide ? 10 : 12))
                    .foregroundStyle(profile.isActive || profile.isSide ? Color.accentColor : Color.secondary.opacity(0.45))
                    .frame(width: 14)
                    .help(profile.isActive ? "In use in \(provider.product)" : profile.isSide ? "Open side by side" : "")
                Text(profile.title)
                    .font(.system(size: 13, weight: profile.isActive ? .semibold : .regular))
                    .lineLimit(1).truncationMode(.middle)
                    .help(provider == .openai ? "The email inside this saved login (saved as “\(profile.name)”)"
                                              : "The account signed in to Claude")
                if let plan = profile.plan, !plan.isEmpty { PlanBadge(text: plan) }
                if profile.isSide { PlanBadge(text: "Side by side", accent: true) }
                Spacer(minLength: 4)
                Text(Format.age(profile.checkedAt))
                    .font(.system(size: 10)).foregroundStyle(.tertiary)
                    .help(Format.sourceHelp(provider, profile))
            }
            Group {
                if !profile.meters.isEmpty {
                    VStack(spacing: 3) {
                        ForEach(profile.meters) { MeterRow(window: $0, stale: profile.isStale) }
                    }
                } else {
                    Text(hint).font(.system(size: 11)).foregroundStyle(.secondary)
                }
                if usageSignIn {
                    HStack(spacing: 6) {
                        Text(profile.limits_connected ?? false ? "Usage sign-in expired." : "Reset times need a one-time sign-in.")
                            .foregroundStyle(.secondary)
                        Spacer(minLength: 4)
                        Button("Sign In…") { model.signInForUsage(profile) }
                            .buttonStyle(.link)
                            .disabled(model.busy != nil)
                            .help("Sign in for live usage: a one-time Claude Code sign-in for this account, kept by this app. It reads usage and reset times and never changes Claude's own login.")
                    }
                    .font(.system(size: 10.5))
                }
            }
            .padding(.leading, 21)
            if selected {
                actions.padding(.leading, 21).padding(.top, 3)
                    .transition(.opacity)
            }
        }
        .padding(.horizontal, 10).padding(.vertical, 7)
        .background(
            RoundedRectangle(cornerRadius: 7, style: .continuous)
                .fill(selected ? Color.accentColor.opacity(0.13) : (hover ? Color.primary.opacity(0.055) : .clear))
        )
        .padding(.horizontal, 6)
        .contentShape(Rectangle())
        .onHover { hover = $0 }
        .onTapGesture {
            withAnimation(.easeOut(duration: 0.12)) { model.selection = selected ? nil : key }
        }
        .accessibilityElement(children: .combine)
        .accessibilityAddTraits(.isButton)
    }

    private var hint: String {
        if provider == .anthropic && !(profile.limits_connected ?? false) { return "No usage reading yet" }
        if provider == .openai && profile.needs_login ?? false { return "Sign in again to see limits" }
        if provider == .openai && profile.isActive { return "Limits appear after Codex runs a task" }
        return "No reading yet"
    }

    @ViewBuilder private var actions: some View {
        HStack(spacing: 6) {
            if profile.isActive {
                Text("In use").font(.system(size: 11, weight: .medium)).foregroundStyle(.secondary)
                    .padding(.trailing, 2)
            } else if profile.isSide {
                PillButton(title: "Close", prominent: true) { model.closeSide(provider, profile) }
                    .disabled(model.busy != nil)
                    .help("Quit the side-by-side \(provider.product) window")
            } else {
                PillButton(title: "Switch", prominent: true) { model.switchTo(provider, profile) }
                    .disabled(model.busy != nil)
                    .help("Use this account in \(provider.product)")
                PillButton(title: "Open Side by Side") { model.openSide(provider, profile) }
                    .disabled(model.busy != nil)
                    .help("Open one more \(provider.product) window signed in to this account, next to the one you use")
            }
            if provider == .openai && (profile.needs_login ?? false) && !profile.isActive && !profile.isSide {
                PillButton(title: "Sign In Again…") { model.signInAgain(profile) }.disabled(model.busy != nil)
            } else {
                IconButton(symbol: "arrow.clockwise", help: "Check this account's usage now") {
                    model.refreshAccount(provider, profile)
                }
                .disabled(model.checking.contains(provider))
            }
            Spacer(minLength: 0)
            if !profile.isActive && !profile.isSide {
                IconButton(symbol: "trash", help: "Remove this account (its saved login goes to the Trash)") {
                    model.remove(provider, profile)
                }
                .disabled(model.busy != nil)
            }
        }
    }
}

// MARK: - Limits

struct MeterRow: View {
    let window: UsageWindow
    var stale = false

    private var left: Double { max(0, min(100, 100 - window.used)) }

    // Like a battery: the bar is what is LEFT. Gray means the reading may be out of date.
    private var fill: Color {
        if stale { return Color.secondary.opacity(0.55) }
        return left <= 10 ? .red : left <= 30 ? .orange : .green
    }

    private var amount: String {
        if window.renewed == true { return "full" }
        if left < 0.5 { return "used up" }
        return "\(Int(left.rounded()))% left"
    }

    var body: some View {
        HStack(spacing: 8) {
            Text(Format.windowName(window.label))
                .font(.system(size: 10.5, weight: .medium)).foregroundStyle(.secondary)
                .frame(width: 40, alignment: .leading)
            GeometryReader { g in
                ZStack(alignment: .leading) {
                    Capsule().fill(Color.primary.opacity(0.09))
                    Capsule().fill(fill.opacity(0.9))
                        .frame(width: left > 0 ? max(4, g.size.width * left / 100) : 0)
                }
            }
            .frame(height: 5)
            Text(amount)
                .font(.system(size: 10.5, weight: left < 0.5 && !stale ? .semibold : .regular).monospacedDigit())
                .foregroundStyle(left < 0.5 && !stale ? Color.red : Color.primary)
                .frame(width: 54, alignment: .trailing)
            Text(Format.reset(window))
                .font(.system(size: 10.5)).foregroundStyle(.secondary)
                .frame(width: 104, alignment: .trailing)
                .lineLimit(1)
        }
        .frame(height: 14)
        .help(Format.meterHelp(window, stale: stale))
        .accessibilityElement(children: .ignore)
        .accessibilityLabel("\(Format.windowName(window.label)) limit: \(amount). \(Format.reset(window))")
    }
}

// MARK: - Footer and small parts

struct Footer: View {
    @ObservedObject var model: AccountModel

    var body: some View {
        HStack(spacing: 8) {
            Text(model.notice ?? updated)
                .font(.system(size: 11)).foregroundStyle(.secondary)
                .lineLimit(2).fixedSize(horizontal: false, vertical: true)
            Spacer()
            Menu {
                Button("Undo Last Claude Switch…") { model.undoClaude() }.disabled(model.busy != nil)
                Menu("Restore Codex Projects From") {
                    ForEach((model.snapshots[.openai]?.profiles ?? []).filter { !$0.isActive }) { p in
                        Button(p.title) { model.restoreProjects(p.name) }
                    }
                }
                .disabled(model.busy != nil)
                Divider()
                Button("Quit AI Subscription Manager") { NSApp.terminate(nil) }
                    .keyboardShortcut("q")
            } label: {
                Image(systemName: "ellipsis.circle").font(.system(size: 13))
            }
            .menuStyle(.borderlessButton)
            .menuIndicator(.hidden)
            .fixedSize()
            .help("More")
        }
        .padding(.horizontal, 16).padding(.vertical, 9)
    }

    private var updated: String {
        guard let date = model.lastRefresh else { return "Reading accounts…" }
        return "Updated " + Format.time(date)
    }
}

struct BusyBanner: View {
    let text: String
    let cancel: (() -> Void)?

    var body: some View {
        HStack(spacing: 8) {
            ProgressView().controlSize(.small).scaleEffect(0.7).frame(width: 16, height: 16)
            Text(text).font(.system(size: 12)).lineLimit(2)
            Spacer()
            if let cancel { PillButton(title: "Cancel", action: cancel) }
        }
        .padding(.horizontal, 14).padding(.vertical, 8)
        .background(Color.accentColor.opacity(0.10))
    }
}

struct Notice: View {
    let symbol: String
    let text: String
    let tint: Color
    var action: (String, () -> Void)? = nil
    var close: (() -> Void)? = nil

    var body: some View {
        HStack(alignment: .top, spacing: 6) {
            Image(systemName: symbol).foregroundStyle(tint).font(.system(size: 11))
            Text(text).font(.system(size: 11)).foregroundStyle(.secondary)
                .fixedSize(horizontal: false, vertical: true)
            Spacer(minLength: 0)
            if let action { PillButton(title: action.0, action: action.1) }
            if let close { IconButton(symbol: "xmark", help: "Dismiss", action: close) }
        }
        .padding(.horizontal, 16).padding(.vertical, 4)
    }
}

struct PlanBadge: View {
    let text: String
    var accent = false
    var body: some View {
        Text(text)
            .font(.system(size: 9.5, weight: .semibold))
            .padding(.horizontal, 5).padding(.vertical, 1.5)
            .background(Capsule().fill(accent ? Color.accentColor.opacity(0.16) : Color.primary.opacity(0.08)))
            .foregroundStyle(accent ? Color.accentColor : Color.secondary)
            .fixedSize()
    }
}

struct IconButton: View {
    let symbol: String
    let help: String
    let action: () -> Void
    @State private var hover = false

    var body: some View {
        Button(action: action) {
            Image(systemName: symbol)
                .font(.system(size: 11, weight: .semibold))
                .frame(width: 22, height: 20)
                .background(RoundedRectangle(cornerRadius: 5).fill(hover ? Color.primary.opacity(0.08) : .clear))
                .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .foregroundStyle(.secondary)
        .onHover { hover = $0 }
        .help(help)
        .accessibilityLabel(help)
    }
}

struct PillButton: View {
    let title: String
    var prominent = false
    var destructive = false
    let action: () -> Void
    @Environment(\.isEnabled) private var enabled

    var body: some View {
        Button(action: action) {
            Text(title)
                .font(.system(size: 11, weight: .medium))
                .padding(.horizontal, 9).padding(.vertical, 3)
                .background(Capsule().fill(prominent ? Color.accentColor : Color.primary.opacity(0.08)))
                .foregroundStyle(prominent ? Color.white : (destructive ? Color.red : Color.primary))
                .contentShape(Capsule())
        }
        .buttonStyle(.plain)
        .opacity(enabled ? 1 : 0.45)
    }
}

// MARK: - Formatting

enum Format {
    static func reset(_ w: UsageWindow) -> String {
        if w.renewed == true { return "renewed" }
        guard let date = w.resetsAt else { return "" }
        let wait = date.timeIntervalSinceNow
        if wait <= 0 { return "renewing" }
        if wait < 3600 { return "resets in \(max(1, Int(wait / 60)))m" }
        if wait < 86400 {
            let h = Int(wait / 3600), m = Int(wait.truncatingRemainder(dividingBy: 3600) / 60)
            return m == 0 ? "resets in \(h)h" : "resets in \(h)h \(m)m"
        }
        let cal = Calendar.current
        let clock = cal.component(.minute, from: date) == 0 ? "j" : "jmm"
        let template = wait < 6 * 86400 ? "EEE " + clock : "MMM d"
        let f = DateFormatter()
        f.dateFormat = DateFormatter.dateFormat(fromTemplate: template, options: 0, locale: .current)
        return "resets " + f.string(from: date)
    }

    static func windowName(_ label: String) -> String {
        switch label {
        case "Week": return "Weekly"
        case "5h": return "5-hour"
        default:
            if label.hasSuffix("d"), let n = Int(label.dropLast()) { return "\(n)-day" }
            if label.hasSuffix("h"), let n = Int(label.dropLast()) { return "\(n)-hour" }
            return label
        }
    }

    static func meterHelp(_ w: UsageWindow, stale: Bool) -> String {
        var parts = ["\(Int(w.used.rounded()))% used, \(Int((100 - w.used).rounded()))% left of the \(windowName(w.label).lowercased()) limit"]
        if let date = w.resetsAt { parts.append("Resets " + full(date)) }
        else if w.renewed == true { parts.append("This window has reset since the last reading") }
        else { parts.append("Reset time not reported") }
        if stale { parts.append("Reading is more than 3 hours old") }
        return parts.joined(separator: "\n")
    }

    static func full(_ date: Date) -> String {
        let f = DateFormatter(); f.dateStyle = .medium; f.timeStyle = .short
        return f.string(from: date)
    }

    static func time(_ date: Date) -> String {
        let f = DateFormatter(); f.dateStyle = .none; f.timeStyle = .short
        return f.string(from: date)
    }

    static func age(_ date: Date?) -> String {
        guard let date else { return "" }
        let s = max(0, Date().timeIntervalSince(date))
        if s < 90 { return "now" }
        if s < 3600 { return "\(Int(s / 60))m ago" }
        if s < 86400 { return "\(Int(s / 3600))h ago" }
        return "\(Int(s / 86400))d ago"
    }

    static func sourceHelp(_ provider: Provider, _ p: AccountProfile) -> String {
        let note = p.isStale ? " · older than 3 hours, shown in gray" : ""
        return origin(provider, p) + note
    }

    static func origin(_ provider: Provider, _ p: AccountProfile) -> String {
        switch p.source {
        case "live": return "Checked with \(provider == .openai ? "Codex" : "Claude Code")"
        case "app": return provider == .openai ? "From Codex's own activity" : "From Claude's own usage record"
        default: return "No reading yet"
        }
    }
}
