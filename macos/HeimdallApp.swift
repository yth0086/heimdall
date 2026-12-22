import SwiftUI
import WebKit

final class BifrostHUDModel: ObservableObject {
    @Published var menubarText: String = "GM LOCKED (0/20) · AG IDLE · QW 0.0G"
    @Published var ollamaInfo: String = "QW 0.0G"
    @Published var gravityInfo: String = "IDLE"
    @Published var listenerInfo: String = "CHECKING"
    private var timer: Timer?
    private var backendProc: Process?

    init() {
        startManagedBackendIfNeeded()
        DispatchQueue.main.asyncAfter(deadline: .now() + 1.2) { [weak self] in
            self?.refresh()
        }
        timer = Timer.scheduledTimer(withTimeInterval: 5.0, repeats: true) { [weak self] _ in
            self?.refresh()
        }
    }

    deinit {
        stopManagedBackend()
    }

    func startManagedBackendIfNeeded() {
        let projectDir = (NSHomeDirectory() as NSString).appendingPathComponent("Desktop/developingapps/heimdall")
        let pythonBin = (projectDir as NSString).appendingPathComponent(".venv/bin/python")
        guard FileManager.default.fileExists(atPath: pythonBin) else { return }

        let proc = Process()
        proc.currentDirectoryURL = URL(fileURLWithPath: projectDir)
        proc.executableURL = URL(fileURLWithPath: pythonBin)
        proc.arguments = ["-m", "uvicorn", "backend.main:app", "--host", "0.0.0.0", "--port", "8787"]
        var env = ProcessInfo.processInfo.environment
        env["PYTHONPATH"] = projectDir
        proc.environment = env
        try? proc.run()
        self.backendProc = proc
    }

    func stopManagedBackend() {
        if let p = backendProc, p.isRunning {
            p.terminate()
        }
        backendProc = nil
    }

    func refresh() {
        guard let url = URL(string: "http://127.0.0.1:8787/api/bifrost") else { return }
        URLSession.shared.dataTask(with: url) { [weak self] data, _, _ in
            guard let data = data,
                  let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else { return }
            let text = obj["menubar_text"] as? String ?? "HEIMDALL OFFLINE"
            let ollama = obj["ollama"] as? [String: Any]
            let gb = ollama?["memory_gb"] as? Double ?? 0.0
            let freeGb = ollama?["system_free_gb"] as? Double ?? 0.0
            let gravity = obj["gravity"] as? [String: Any]
            let gLabel = gravity?["status_label"] as? String ?? "IDLE"
            let listeners = obj["listeners"] as? [String: Any]
            let nc = listeners?["macos_notifications"] as? [String: Any]
            let ncOk = nc?["permission_ok"] as? Bool ?? false

            DispatchQueue.main.async {
                self?.menubarText = text
                self?.ollamaInfo = String(format: "Qwen %.2fG · 可用 %.1fG", gb, freeGb)
                self?.gravityInfo = gLabel
                self?.listenerInfo = ncOk ? "微信/QQ 通知监听已激活" : "需授完全磁盘访问权限"
            }
        }.resume()
    }

    func unloadOllama() {
        guard let url = URL(string: "http://127.0.0.1:8787/api/bifrost/ollama/unload") else { return }
        var req = URLRequest(url: url)
        req.httpMethod = "POST"
        URLSession.shared.dataTask(with: req) { [weak self] _, _, _ in
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.6) {
                self?.refresh()
            }
        }.resume()
    }
}

struct HeimdallWebView: NSViewRepresentable {
    let url: URL
    func makeNSView(context: Context) -> WKWebView {
        let wv = WKWebView(frame: .zero)
        wv.setValue(false, forKey: "drawsBackground")
        wv.load(URLRequest(url: url))
        return wv
    }
    func updateNSView(_ nsView: WKWebView, context: Context) {}
}

@main
struct HeimdallApp: App {
    @StateObject private var hud = BifrostHUDModel()
    @Environment(\.openWindow) private var openWindow

    var body: some Scene {
        Window("Heimdall", id: "main") {
            HeimdallWebView(url: URL(string: "http://127.0.0.1:8787/")!)
                .frame(minWidth: 460, idealWidth: 640, minHeight: 680, idealHeight: 820)
                .background(Color(red: 0.039, green: 0.039, blue: 0.043))
        }
        .windowStyle(.hiddenTitleBar)

        MenuBarExtra {
            VStack(alignment: .leading, spacing: 8) {
                Text(hud.menubarText).font(.system(.caption, design: .monospaced))
                Divider()
                Text("Gravity: \(hud.gravityInfo)").font(.caption)
                Text(hud.ollamaInfo).font(.caption)
                Text(hud.listenerInfo).font(.caption)
                Divider()
                Button("打开 Heimdall 主窗口") {
                    openWindow(id: "main")
                    NSApp.activate(ignoringOtherApps: true)
                }
                Button("卸载 Qwen 模型释放内存") {
                    hud.unloadOllama()
                }
                Button("立即刷新状态") {
                    hud.refresh()
                }
                Divider()
                Button("退出 Heimdall") {
                    hud.stopManagedBackend()
                    NSApp.terminate(nil)
                }
            }
            .padding(10)
        } label: {
            Text(hud.menubarText)
                .font(.system(size: 11, weight: .medium, design: .monospaced))
        }
        .menuBarExtraStyle(.menu)
    }
}
