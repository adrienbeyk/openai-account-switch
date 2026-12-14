import SwiftUI

struct Dashboard: View {
    @ObservedObject var model: AccountModel
    var provider: Provider { model.selected }
    var snapshot: ProviderSnapshot? { model.snapshots[provider] }
    var unavailable: Bool { model.busy != nil || model.refreshing }
    private var accent: Color { provider == .openai ? Color(red: 0.20, green: 0.65, blue: 0.53) : Color(red: 0.77, green: 0.47, blue: 0.33) }

    var body: some View {
        HStack(spacing: 0) {
            sidebar
            Divider()
            VStack(alignment: .leading, spacing: 0) {
                header.padding(28)
                Divider()
                ScrollView {
                    VStack(alignment: .leading, spacing: 20) {
                        if let error = model.errors[provider] {
                            notice("Could not read \(provider.product)", error, symbol: "exclamationmark.triangle", color: .orange)
                        } else if let state = snapshot {
                            notice(state.ready ? "Ready to switch" : "Before you switch", state.ready ? state.message : state.blockers.joined(separator: "\n\n"), symbol: state.ready ? "checkmark.shield" : "lock.shield", color: state.ready ? accent : .orange)
                            accounts(state)
                            if provider == .anthropic { claudeTools } else { openaiTools(state) }
                        } else {
                            ProgressView("Loading accounts…")
                        }
                        if let result = model.lastResult {
                            notice("Complete", result, symbol: "checkmark.circle", color: accent)
                        }
                    }.padding(28)
                }
                Divider()
                HStack(spacing: 8) {
                    if let task = model.busy { ProgressView().controlSize(.small); Text(task) }
                    else { Image(systemName: "externaldrive.badge.checkmark"); Text(provider == .openai ? "Existing Codex engine · 1.2.0" : "Original data stays in its normal location") }
                    Spacer()
                }.font(.system(size: 11)).foregroundColor(.secondary).padding(.horizontal, 28).padding(.vertical, 13)
            }.frame(maxWidth: .infinity, maxHeight: .infinity)
        }.frame(minWidth: 850, minHeight: 620)
    }
    private var sidebar: some View {
        VStack(alignment: .leading, spacing: 8) {
            Image(systemName: "person.2.crop.square.stack").font(.system(size: 27, weight: .light)).padding(.bottom, 10)
            Text("Account\nSwitcher").font(.system(size: 24, weight: .semibold, design: .rounded)).lineSpacing(1)
            Text("OPENAI & ANTHROPIC").font(.system(size: 9, weight: .semibold)).tracking(1.3).foregroundColor(.secondary).padding(.top, 5).padding(.bottom, 30)
            ForEach(Provider.allCases) { item in
                Button { model.selected = item; model.lastResult = nil } label: {
                    HStack(spacing: 12) {
                        Image(systemName: item.symbol).font(.system(size: 18)).frame(width: 23)
                        VStack(alignment: .leading, spacing: 3) {
                            Text(item.title).font(.system(size: 14, weight: .semibold)).lineLimit(1)
                            Text(item.product).font(.system(size: 11)).foregroundColor(.secondary)
                        }
                        Spacer()
                    }.padding(12).contentShape(Rectangle())
                        .background(model.selected == item ? Color.primary.opacity(0.08) : Color.clear)
                        .cornerRadius(10)
                }.buttonStyle(.plain).accessibilityLabel(item.title + " accounts")
            }
            Spacer()
            Text("One app.\nSeparate accounts.").font(.system(size: 12)).foregroundColor(.secondary).lineSpacing(4)
            Divider().padding(.vertical, 9)
            Text("VERSION " + (Bundle.main.infoDictionary?["CFBundleShortVersionString"] as? String ?? "")).font(.system(size: 9, weight: .medium)).tracking(1).foregroundColor(.secondary)
        }.padding(24).frame(width: 216).frame(maxHeight: .infinity)
            .background(Color(nsColor: .windowBackgroundColor).opacity(0.6))
    }
    private var header: some View {
        HStack(alignment: .center) {
            VStack(alignment: .leading, spacing: 7) {
                HStack(spacing: 10) {
                    Text(provider.title).font(.system(size: 28, weight: .semibold))

                }
                Text("Manage your \(provider.product) desktop accounts.").font(.system(size: 13)).foregroundColor(.secondary)
            }
            Spacer()
            Button { model.refresh() } label: { Label("Refresh", systemImage: "arrow.clockwise") }
                .disabled(unavailable)
        }
    }
    private func notice(_ title: String, _ text: String, symbol: String, color: Color) -> some View {
        HStack(alignment: .top, spacing: 12) {
            Image(systemName: symbol).font(.system(size: 20)).foregroundColor(color).padding(.top, 2)
            VStack(alignment: .leading, spacing: 7) {
                Text(title).font(.system(size: 13, weight: .semibold))
                Text(text).font(.system(size: 12)).foregroundColor(.secondary).fixedSize(horizontal: false, vertical: true).textSelection(.enabled)
            }
            Spacer(minLength: 0)
        }.padding(17).frame(maxWidth: .infinity, alignment: .leading)
            .background(color.opacity(0.07)).cornerRadius(12)
            .overlay(RoundedRectangle(cornerRadius: 12).stroke(color.opacity(0.18), lineWidth: 1))
    }
    private func accounts(_ state: ProviderSnapshot) -> some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack {
                Text("Saved accounts").font(.system(size: 14, weight: .semibold))
                Text("\(state.profiles.count)").font(.system(size: 11)).foregroundColor(.secondary)
                Spacer()
                if provider == .openai {
                    Button("Add Account…") { model.namedAction(.openai, "add") }.disabled(unavailable)
                } else {
                    Button("Open Claude") { ClaudeLifecycle.open() }.disabled(unavailable)
                }
            }
            if state.profiles.isEmpty {
                VStack(spacing: 10) {
                    Image(systemName: "person.crop.circle.badge.plus").font(.system(size: 28, weight: .light)).foregroundColor(accent)
                    Text("Sign in to \(provider.product)").font(.system(size: 14, weight: .medium))
                    Text(provider == .anthropic ? "Claude accounts are saved automatically.\nYour existing work stays in place." : "Save your current login, or add another account.")
                        .font(.system(size: 12)).foregroundColor(.secondary).multilineTextAlignment(.center)
                }.padding(28).frame(maxWidth: .infinity).background(Color.primary.opacity(0.025)).cornerRadius(12)
            } else {
                VStack(spacing: 0) {
                    ForEach(Array(state.profiles.enumerated()), id: \.element.id) { index, p in
                        HStack(spacing: 13) {
                            Text(String(p.displayName.prefix(1)).uppercased()).font(.system(size: 18, weight: .medium))
                                .frame(width: 40, height: 40).background(accent.opacity(0.12)).cornerRadius(10).foregroundColor(accent)
                            VStack(alignment: .leading, spacing: 5) {
                                HStack { Text(p.displayName).font(.system(size: 13, weight: .semibold)); if p.name == state.active { Text(provider == .openai ? "CURRENT" : "LOCAL MATCH").font(.system(size: 8, weight: .bold)).foregroundColor(accent) } }
                                Text(p.identity).font(.system(size: 11)).foregroundColor(.secondary).lineLimit(1).help(p.identity)
                                if let quota = p.quota, !quota.isEmpty { Text(quota + " used").font(.system(size: 10)).foregroundColor(.secondary).help(p.quota_detail ?? "") }
                            }
                            Spacer()
                            Button("Switch") { model.switchAccount(provider, p.name) }
                                .disabled(unavailable || !state.ready || p.name == state.active)
                        }.padding(15)
                        if index < state.profiles.count - 1 { Divider().padding(.leading, 68) }
                    }
                }.background(Color(nsColor: .controlBackgroundColor)).cornerRadius(12)
                    .overlay(RoundedRectangle(cornerRadius: 12).stroke(Color.primary.opacity(0.07), lineWidth: 1))
            }
            if provider == .openai {
                Button("Save Current Login…") { model.namedAction(provider, "save") }.disabled(unavailable)
            }
        }
    }
    private var claudeTools: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text("Backup & recovery").font(.system(size: 14, weight: .semibold))
            Text("Each switch saves verified recovery copies automatically and closes Claude safely. A full backup is optional.")
                .font(.system(size: 12)).foregroundColor(.secondary).fixedSize(horizontal: false, vertical: true)
            HStack {
                Button("Create Backup…") { model.chooseBackup() }
                Button("Verify Backup") { model.execute(.anthropic, "verify-backup") }
                Button("Undo Last Switch") {
                    if model.confirm("Restore the previous Claude login?", "Quit Claude and its Code workers first. The previous login will be restored from the retained transaction. Local histories stay in place.", "Undo Switch") { model.execute(.anthropic, "undo") }
                }
            }.disabled(unavailable)
            Text("Desktop only. Terminal Claude Code login is separate. Cloud chats and Cowork remain with their original account. The managed Claude Code helper is required and is kept.")
                .font(.system(size: 11)).foregroundColor(.secondary).fixedSize(horizontal: false, vertical: true)
        }.padding(.top, 3)
    }
    private func openaiTools(_ state: ProviderSnapshot) -> some View {
        VStack(alignment: .leading, spacing: 12) {
            Text("Local projects").font(.system(size: 14, weight: .semibold))
            Text("Restore missing project links from another saved account. Your current login and chat databases are kept.")
                .font(.system(size: 12)).foregroundColor(.secondary)
            Menu("Restore Projects From…") {
                ForEach(state.profiles.filter { $0.name != state.active }) { p in
                    Button(p.name) { model.restoreProjects(p.name) }
                }
            }.fixedSize().disabled(unavailable || state.profiles.filter { $0.name != state.active }.isEmpty)
        }
    }
}
