import AppKit
import SwiftUI

struct Device: Decodable, Identifiable {
    let id: String
    let name: String
    let state: String
}

struct BridgeStatus: Decodable { let devices: [Device] }
struct BridgeConfiguration: Decodable { let port: Int; let token: String }

struct CommandFailure: LocalizedError {
    let message: String
    var errorDescription: String? { message }
}

func command(_ executable: String, _ arguments: [String]) throws -> String {
    let process = Process()
    process.executableURL = URL(fileURLWithPath: executable)
    process.arguments = arguments
    let output = Pipe()
    process.standardOutput = output
    process.standardError = output
    try process.run()
    let data = output.fileHandleForReading.readDataToEndOfFile()
    process.waitUntilExit()
    let text = String(decoding: data, as: UTF8.self).trimmingCharacters(in: .whitespacesAndNewlines)
    if process.terminationStatus != 0 {
        throw CommandFailure(message: text.isEmpty ? "The operation could not be completed." : text)
    }
    return text
}

@MainActor
final class DeviceStore: ObservableObject {
    static let shared = DeviceStore()
    @Published var devices: [Device] = []
    @Published var mounts: [String: URL] = [:]
    @Published var busy: Set<String> = []
    @Published var error: String?
    @Published var starting = true
    private var helper: Process?
    private var configuration: BridgeConfiguration?
    private var polling: Task<Void, Never>?
    private var refreshing = false
    private var helperLog: FileHandle?

    var connected: [Device] { devices.filter { $0.state == "device" } }

    func start() async {
        guard helper == nil else { return }
        do {
            guard let resources = Bundle.main.resourceURL else {
                throw CommandFailure(message: "App resources are missing. Rebuild Android Finder.")
            }
            let script = resources.appendingPathComponent("bridge.py")
            let adb = resources.appendingPathComponent("adb")
            let process = Process()
            process.executableURL = URL(fileURLWithPath: "/usr/bin/python3")
            process.arguments = ["-u", script.path, "--adb", adb.path, "--parent", String(ProcessInfo.processInfo.processIdentifier)]
            let pipe = Pipe()
            process.standardOutput = pipe
            let logDirectory = FileManager.default.homeDirectoryForCurrentUser
                .appendingPathComponent("Library/Logs/Android Finder", isDirectory: true)
            try FileManager.default.createDirectory(at: logDirectory, withIntermediateDirectories: true)
            let log = logDirectory.appendingPathComponent("bridge.log")
            if !FileManager.default.fileExists(atPath: log.path) {
                FileManager.default.createFile(atPath: log.path, contents: nil)
            }
            helperLog = try FileHandle(forWritingTo: log)
            try helperLog?.seekToEnd()
            process.standardError = helperLog
            try process.run()
            helper = process
            let data = try await Task.detached {
                var line = Data()
                while let byte = try pipe.fileHandleForReading.read(upToCount: 1), !byte.isEmpty {
                    if byte[0] == 10 { break }
                    line.append(byte)
                }
                return line
            }.value
            guard !data.isEmpty else {
                throw CommandFailure(message: "The file bridge could not start. Check Library/Logs/Android Finder/bridge.log. Python 3 and Xcode Command Line Tools are required on this Mac.")
            }
            configuration = try JSONDecoder().decode(BridgeConfiguration.self, from: data)
            process.terminationHandler = { [weak self] _ in
                Task { @MainActor in
                    guard let self, self.helper != nil else { return }
                    self.error = "The connection service stopped. Quit and reopen Android Finder to reconnect."
                    self.devices = []
                }
            }
            starting = false
            await refresh()
            polling = Task { [weak self] in
                while !Task.isCancelled {
                    try? await Task.sleep(nanoseconds: 3_000_000_000)
                    guard !Task.isCancelled else { break }
                    await self?.refresh()
                }
            }
        } catch {
            self.error = error.localizedDescription
            starting = false
            helper?.terminate()
            helper = nil
        }
    }

    func refresh() async {
        guard let configuration, !refreshing else { return }
        refreshing = true
        defer { refreshing = false }
        do {
            let url = URL(string: "http://127.0.0.1:\(configuration.port)/\(configuration.token)/api/status")!
            var request = URLRequest(url: url)
            request.timeoutInterval = 10
            let (data, response) = try await URLSession.shared.data(for: request)
            guard (response as? HTTPURLResponse)?.statusCode == 200 else {
                throw CommandFailure(message: "Could not discover Android devices. Reconnect your phone and try Refresh.")
            }
            devices = try JSONDecoder().decode(BridgeStatus.self, from: data).devices
            let mounted = try await Task.detached { try command("/sbin/mount", []) }.value
            mounts = mounts.filter { mounted.contains(" on \($0.value.path) (") }
        } catch {
            self.error = error.localizedDescription
        }
    }

    func mount(_ device: Device) async {
        guard let configuration, !busy.contains(device.id) else { return }
        if let location = mounts[device.id] {
            NSWorkspace.shared.open(location)
            return
        }
        busy.insert(device.id)
        error = nil
        defer { busy.remove(device.id) }
        do {
            let clean = device.name.map { $0.isLetter || $0.isNumber || $0 == " " || $0 == "-" ? $0 : "_" }
            let suffix = device.id.filter { $0.isLetter || $0.isNumber }.suffix(6)
            let location = FileManager.default.homeDirectoryForCurrentUser
                .appendingPathComponent("Android Devices", isDirectory: true)
                .appendingPathComponent(String(clean) + "-" + suffix, isDirectory: true)
            try FileManager.default.createDirectory(at: location, withIntermediateDirectories: true)
            guard try FileManager.default.contentsOfDirectory(atPath: location.path).isEmpty else {
                throw CommandFailure(message: "The mount folder already contains files. Move them out of \(location.path), then try again.")
            }
            var components = URLComponents()
            components.scheme = "http"
            components.host = "127.0.0.1"
            components.port = configuration.port
            components.path = "/\(configuration.token)/device/\(device.id)/"
            let address = components.url!.absoluteString
            let name = device.name
            _ = try await Task.detached {
                try command("/sbin/mount_webdav", ["-S", "-v", name, address, location.path])
            }.value
            mounts[device.id] = location
            NSWorkspace.shared.open(location)
        } catch {
            self.error = "Finder could not connect. \(error.localizedDescription)"
        }
    }

    func eject(_ id: String) async {
        guard let location = mounts[id], !busy.contains(id) else { return }
        busy.insert(id)
        defer { busy.remove(id) }
        do {
            _ = try await Task.detached { try command("/sbin/umount", [location.path]) }.value
            mounts.removeValue(forKey: id)
            try? FileManager.default.removeItem(at: location)
        } catch {
            self.error = "The phone is still in use. Close any open phone files and finish copying, then eject again."
        }
    }

    func shutdown() async -> Bool {
        if !busy.isEmpty {
            error = "Wait for the connection operation to finish before quitting."
            return false
        }
        for id in Array(mounts.keys) { await eject(id) }
        guard mounts.isEmpty else { return false }
        polling?.cancel()
        let process = helper
        helper = nil
        process?.terminate()
        try? helperLog?.close()
        return true
    }
}

final class AppDelegate: NSObject, NSApplicationDelegate {
    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { false }
    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        Task { @MainActor in
            let ready = await DeviceStore.shared.shutdown()
            if !ready {
                NSApp.activate(ignoringOtherApps: true)
                NSApp.windows.first?.makeKeyAndOrderFront(nil)
            }
            sender.reply(toApplicationShouldTerminate: ready)
        }
        return .terminateLater
    }
}

struct DeviceRow: View {
    let device: Device
    @ObservedObject var store: DeviceStore

    var status: String {
        if store.busy.contains(device.id) { return "Connecting…" }
        if store.mounts[device.id] != nil { return "Available in Finder" }
        switch device.state {
        case "device": return "Ready to connect"
        case "unauthorized": return "Unlock your phone and allow USB debugging"
        case "offline": return "Offline — reconnect the USB cable"
        default: return device.state
        }
    }

    var body: some View {
        HStack(spacing: 16) {
            Image(systemName: "iphone.gen3")
                .font(.system(size: 34, weight: .light))
                .foregroundStyle(device.state == "device" ? Color.accentColor : .secondary)
                .frame(width: 46)
                .accessibilityHidden(true)
            VStack(alignment: .leading, spacing: 5) {
                Text(device.name).font(.headline)
                Text(status).font(.subheadline).foregroundStyle(.secondary)
                Text(device.id).font(.caption.monospaced()).foregroundStyle(.secondary)
            }
            Spacer(minLength: 12)
            if store.busy.contains(device.id) {
                ProgressView().controlSize(.small).padding(.horizontal, 12)
            } else if device.state == "device" {
                if store.mounts[device.id] != nil {
                    Button("Open in Finder") { Task { await store.mount(device) } }
                    Button { Task { await store.eject(device.id) } } label: {
                        Image(systemName: "eject")
                    }
                    .help("Eject \(device.name)")
                    .accessibilityLabel("Eject \(device.name)")
                } else {
                    Button("Connect to Finder") { Task { await store.mount(device) } }
                        .buttonStyle(.borderedProminent)
                }
            }
        }
        .padding(20)
    }
}

struct ContentView: View {
    @ObservedObject var store: DeviceStore
    @State private var showSetup = false

    var body: some View {
        VStack(alignment: .leading, spacing: 24) {
            HStack(alignment: .top, spacing: 16) {
                Image(systemName: "externaldrive.connected.to.line.below.fill")
                    .font(.system(size: 36)).foregroundStyle(.tint)
                    .accessibilityHidden(true)
                VStack(alignment: .leading, spacing: 6) {
                    Text("Android Finder").font(.largeTitle.weight(.semibold))
                    Text("Browse your phone’s files in Finder.").foregroundStyle(.secondary)
                }
                Spacer()
            }

            if store.starting {
                HStack { ProgressView().controlSize(.small); Text("Starting connection service…") }
                    .frame(maxWidth: .infinity, minHeight: 120)
            } else if store.devices.isEmpty {
                VStack(spacing: 12) {
                    Image(systemName: "cable.connector").font(.system(size: 30)).foregroundStyle(.secondary)
                    Text("Connect an Android phone").font(.headline)
                    Text("Use a USB data cable, then unlock your phone.")
                        .foregroundStyle(.secondary)
                    Button("Set Up USB Debugging…") { showSetup.toggle() }
                }
                .frame(maxWidth: .infinity, minHeight: 160)
            } else {
                ScrollView {
                    VStack(spacing: 0) {
                        ForEach(store.devices) { device in
                            DeviceRow(device: device, store: store)
                            if device.id != store.devices.last?.id { Divider().padding(.leading, 82) }
                        }
                    }
                    .background(.quaternary.opacity(0.35), in: RoundedRectangle(cornerRadius: 12))
                }
                .frame(minHeight: 110)
            }

            if let error = store.error {
                HStack(alignment: .top, spacing: 8) {
                    Image(systemName: "exclamationmark.triangle")
                    Text(error).textSelection(.enabled)
                    Spacer(minLength: 0)
                    Button("Dismiss") { store.error = nil }.buttonStyle(.link)
                }
                .font(.callout)
                .foregroundStyle(.secondary)
            }

            if showSetup {
                VStack(alignment: .leading, spacing: 8) {
                    Text("On your Android phone").font(.headline)
                    Text("1. Open Settings → About phone. Tap Build number seven times (on Xiaomi, tap OS version).")
                    Text("2. Open Developer options and turn on USB debugging.")
                    Text("3. Connect the cable and allow this Mac when the phone asks.")
                    Text("Shared internal storage appears in Finder. Android still controls access to protected folders.")
                        .foregroundStyle(.secondary)
                }
                .font(.callout)
            }

            Spacer(minLength: 0)
            HStack {
                Label("USB connection · Files stay on your phone", systemImage: "lock.shield")
                    .font(.caption).foregroundStyle(.secondary)
                Spacer()
                Button("Setup…") { showSetup.toggle() }
                Button("Refresh") { Task { await store.refresh() } }.keyboardShortcut("r")
            }
        }
        .padding(28)
        .frame(minWidth: 650, idealWidth: 700, minHeight: 380, idealHeight: showSetup ? 580 : 440)
        .task { await store.start() }
    }
}

@main
struct AndroidFinderApp: App {
    @NSApplicationDelegateAdaptor(AppDelegate.self) var delegate
    @StateObject private var store = DeviceStore.shared

    var body: some Scene {
        Window("Android Finder", id: "devices") {
            ContentView(store: store)
        }
        .windowResizability(.contentMinSize)
        .commands {
            CommandGroup(after: .newItem) {
                Button("Refresh Devices") { Task { await store.refresh() } }.keyboardShortcut("r")
                ForEach(store.connected) { device in
                    Button("Open \(device.name) in Finder") { Task { await store.mount(device) } }
                    if store.mounts[device.id] != nil {
                        Button("Eject \(device.name)") { Task { await store.eject(device.id) } }
                    }
                }
            }
            CommandGroup(replacing: .help) {
                Button("Android Finder Help") {
                    if let url = Bundle.main.url(forResource: "Help", withExtension: "html") {
                        NSWorkspace.shared.open(url)
                    }
                }
            }
        }
        MenuBarExtra("Android Finder", systemImage: "externaldrive.connected.to.line.below") {
            MenuContent(store: store)
        }
    }
}

struct MenuContent: View {
    @ObservedObject var store: DeviceStore
    @Environment(\.openWindow) private var openWindow
    var body: some View {
        Button("Show Android Finder") {
            openWindow(id: "devices")
            NSApp.activate(ignoringOtherApps: true)
        }
        Divider()
        if store.connected.isEmpty { Text("No authorized phone connected") }
        ForEach(store.connected) { device in
            Button("Open \(device.name) in Finder") { Task { await store.mount(device) } }
                .disabled(store.busy.contains(device.id))
            if store.mounts[device.id] != nil {
                Button("Eject \(device.name)") { Task { await store.eject(device.id) } }
            }
        }
        Divider()
        Button("Refresh Devices") { Task { await store.refresh() } }
        Button("Quit Android Finder") { NSApplication.shared.terminate(nil) }.keyboardShortcut("q")
    }
}
