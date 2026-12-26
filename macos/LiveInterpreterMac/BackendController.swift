import AppKit
import Combine
import Foundation

@MainActor
final class BackendController: ObservableObject {
    static let appVersion = "0.8.1"
    static let loopbackLabel = "默认电脑声音 (macOS 系统音频)"
    static let loopbackDevice = "__wasapi_loopback__"
    static let browserLabel = "Chrome/Edge 当前标签页 (浏览器扩展)"
    static let browserDevice = "__edge_tab_audio__"

    @Published var settings = AppSettings()
    @Published var appearance = SubtitleAppearanceSettings()
    @Published var apiKey: String = ""
    /// Keychain reference for the stored key; the secret itself is fetched lazily.
    var storedKeyToken: String = ""
    @Published var isRunning: Bool = false
    @Published var isPreviewRunning: Bool = false
    @Published var isTestingAudio: Bool = false
    @Published var backendStatus: String = "未启动"
    @Published var audioTestSummary: String = ""
    @Published var audioTestActive: Bool? = nil
    @Published var localASRDownload = LocalASRDownloadState()
    @Published var avDevices: [String] = []
    @Published var runningApps: [RunningAudioApp] = []
    @Published var selectedApp: RunningAudioApp? = nil
    @Published var liveEvents: [LiveSubtitleEvent] = []
    @Published var logs: [LogEntry] = []

    // Hotword editor sections
    @Published var hotwordSections: [String: String] = [
        "hotwords": "",
        "aliases": "",
        "asr": "",
        "asr-warm": "",
        "forbidden": "",
    ]
    @Published var hotwordEditorSource: String = ""

    private var backendProcess: Process?
    private var previewProcess: Process?
    private var pollTimer: Timer?
    private var saveWorkItem: DispatchWorkItem?
    private let timeFormatter: DateFormatter = {
        let f = DateFormatter()
        f.dateFormat = "HH:mm:ss"
        return f
    }()

    // MARK: - Paths

    var appDataDir: URL {
        let fm = FileManager.default
        let base = fm.urls(for: .applicationSupportDirectory, in: .userDomainMask).first
            ?? fm.homeDirectoryForCurrentUser.appendingPathComponent("Library/Application Support")
        let dir = base.appendingPathComponent("LiveInterpreter", isDirectory: true)
        try? fm.createDirectory(at: dir, withIntermediateDirectories: true)
        return dir
    }

    var settingsURL: URL { appDataDir.appendingPathComponent("settings.json") }
    var appearanceURL: URL { appDataDir.appendingPathComponent("subtitle-appearance.json") }
    var selectedHotwordsURL: URL { appDataDir.appendingPathComponent("hotwords_selected.txt") }
    var customHotwordsURL: URL { appDataDir.appendingPathComponent("hotwords_custom.txt") }
    var defaultRuntimeURL: URL { appDataDir.appendingPathComponent("runtime", isDirectory: true) }

    // MARK: - Local recogniser model (Haas-ja v1.5)

    /// Where the on-demand download lands; must match `local_asr_model_path()`
    /// in Python, which searches Application Support/LiveInterpreter/models.
    var localASRModelDir: URL { appDataDir.appendingPathComponent("models", isDirectory: true) }
    var localASRModelURL: URL {
        localASRModelDir.appendingPathComponent("haas-ja-ternary.safetensors")
    }
    static let localASRModelBytes: Int64 = 176_211_094
    static let localASRSizeLabel = "176 MB"

    /// Present and the expected size. The hash is verified by the downloader.
    /// Only the local recogniser is selected, so no cloud credential is needed.
    var usesLocalEngineOnly: Bool {
        settings.asr_engine == ASREnginePairing.localEngine
    }

    /// Block start when the local model is missing: the UI asks first, then
    /// downloads, then calls start again.
    var localModelReadyForSelection: Bool {
        let wantsLocal = settings.asr_engine == ASREnginePairing.localEngine
            || (settings.asr_backup && settings.backupEngine == ASREnginePairing.localEngine
                && backupOptions(main: settings.asr_engine)
                    .contains(ASREnginePairing.localEngine))
        return !wantsLocal || isLocalASRInstalled
    }

    var isLocalASRInstalled: Bool {
        guard let attrs = try? FileManager.default.attributesOfItem(atPath: localASRModelURL.path),
              let size = attrs[.size] as? NSNumber else { return false }
        return size.int64Value == Self.localASRModelBytes
    }

    // MARK: - Runtime capabilities

    /// Whether this installation can run the local recogniser at all.  The
    /// frozen .app deliberately excludes torch, so the engine must not pretend
    /// to work: the user would pick it and hit a dependency error at start.
    @Published var localEngineAvailable = true
    @Published var localEngineReason = ""
    private var backupForced = false
    private var backupSaved = true

    func refreshCapabilities() {
        // Runs the backend binary, so keep it off the main thread: capture what
        // the main actor owns here, then probe on a background queue and apply
        // the result back on the main actor.
        guard let (exe, prefix) = locateBackendCommand() else { return }
        let environment = childEnvironment(includeSecrets: false)
        DispatchQueue.global(qos: .userInitiated).async { [weak self] in
            let object = Self.probeSchema(exe: exe, prefix: prefix, environment: environment)
            guard let object else { return }
            DispatchQueue.main.async { self?.applySchema(object) }
        }
    }

    nonisolated private static func probeSchema(exe: URL, prefix: [String],
                                                environment: [String: String]) -> [String: Any]? {
        let proc = Process()
        proc.executableURL = exe
        proc.arguments = prefix + ["--session-api", "schema"]
        proc.environment = environment
        let pipe = Pipe()
        proc.standardOutput = pipe
        proc.standardError = Pipe()
        guard (try? proc.run()) != nil else { return nil }
        let data = pipe.fileHandleForReading.readDataToEndOfFile()
        proc.waitUntilExit()
        return try? JSONSerialization.jsonObject(with: data) as? [String: Any]
    }

    @MainActor
    private func applySchema(_ object: [String: Any]) {
        guard let caps = object["capabilities"] as? [String: Any] else { return }
        if let features = object["features"] as? [String: Any] {
            var matrix: [String: [String]] = [:]
            for (name, value) in features {
                if let entry = value as? [String: Any],
                   let engines = entry["engines"] as? [String] {
                    matrix[name] = engines
                }
            }
            featureMatrix = matrix
        }
        if let engines = object["engines"] as? [String: Any] {
            engineChoices = engines["main"] as? [String] ?? engineChoices
            var labels: [String: String] = [:]
            for (key, value) in (engines["labels"] as? [String: String]) ?? [:] {
                labels[key] = value
            }
            engineLabels = labels
            var options: [String: [String]] = [:]
            for (key, value) in (engines["backup_options"] as? [String: [String]]) ?? [:] {
                options[key] = value
            }
            backupChoices = options
            var defaults: [String: String] = [:]
            for (key, value) in (engines["default_backup"] as? [String: String]) ?? [:] {
                defaults[key] = value
            }
            defaultBackups = defaults
        }
        localEngineAvailable = (caps["local_engine"] as? Bool) ?? true
        localEngineReason = (caps["local_engine_reason"] as? String) ?? ""
        if !localEngineAvailable,
           settings.asr_engine == ASREnginePairing.localEngine {
            settings.asr_engine = "qwen3.1-audio"
            reconcileEngineSelection()
            scheduleSave()
        }
    }

    // MARK: - Feature capability matrix

    // MARK: - Published contract (session_config is the only source)

    /// Main-engine choices, in the order the shared contract defines.
    @Published var engineChoices: [String] = ["qwen3.1-audio", "local-asr"]
    @Published var engineLabels: [String: String] = [:]
    /// Legal backups per main engine; the rule lives in engine_pairing.
    @Published var backupChoices: [String: [String]] = [:]
    @Published var defaultBackups: [String: String] = [:]
    /// feature name -> engines that implement it, as published by the schema.
    @Published var featureMatrix: [String: [String]] = [:]

    func backupOptions(main: String) -> [String] {
        backupChoices[main] ?? []
    }

    func defaultBackup(main: String) -> String {
        defaultBackups[main] ?? ""
    }

    /// Honour the stored backup when it is still legal, else the default.
    func reconcileBackup(main: String, desired: String) -> String {
        let fallback = defaultBackup(main: main)
        if desired.isEmpty || desired == fallback { return fallback }
        return backupOptions(main: main).contains(desired) ? desired : fallback
    }

    func engineLabel(_ engine: String) -> String {
        if engine.isEmpty { return "无" }
        return engineLabels[engine] ?? engine
    }

    func featureSupported(_ feature: String) -> Bool {
        guard let engines = featureMatrix[feature] else { return true }
        return engines.contains(settings.asr_engine)
    }

    func featureHelp(_ feature: String) -> String {
        guard let engines = featureMatrix[feature], !engines.isEmpty else { return "" }
        if engines.contains(settings.asr_engine) { return "" }
        return "当前引擎不支持该功能（仅 \(engines.joined(separator: "、")) 支持）"
    }

    /// Keep the backup switch honest across engine changes.
    ///
    /// Mirrors the launcher's forced/saved pair: when the chosen main engine has
    /// no backup at all the switch is forced off, and the user's previous
    /// preference comes back when a backup is possible again.
    func reconcileEngineSelection() {
        let options = backupOptions(main: settings.asr_engine)
        // "Never chosen" is not "chosen and switched off": a fresh pairing comes
        // up armed with the published default instead of showing 无 while a
        // legal default exists.
        if settings.backupEngine.isEmpty, !options.isEmpty {
            let fallback = defaultBackup(main: settings.asr_engine)
            if !fallback.isEmpty {
                settings.backupEngine = fallback
                settings.asr_backup = true
                backupForced = false
            }
        }
        // A Paraformer main still has a worker-side backup: the public endpoint,
        // i.e. the same engine against a different endpoint. It is not a
        // dropdown choice, but the switch must stay armed (the Python launcher
        // keeps it too, and asr_fallback relies on it).
        if settings.asr_engine == "paraformer-mt", settings.backupEngine.isEmpty {
            if backupForced {
                backupForced = false
                settings.asr_backup = backupSaved
            }
            return
        }
        settings.backupEngine = reconcileBackup(main: settings.asr_engine,
                                                          desired: settings.backupEngine)
        if options.isEmpty {
            if !backupForced {
                backupForced = true
                backupSaved = settings.asr_backup
            }
            settings.asr_backup = false
        } else if backupForced {
            backupForced = false
            settings.asr_backup = backupSaved
            if settings.backupEngine.isEmpty {
                settings.backupEngine = options[0]
            }
        }
    }

    /// Ask once, install once.
    ///
    /// The runtime (torch and friends) and the weights are useless apart, so the
    /// user is told one total size and watches one progress bar instead of being
    /// walked through two downloads.
    func offerLocalModelIfNeeded() {
        guard !localASRDownload.isDownloading else { return }
        let isLocalMain = settings.asr_engine == ASREnginePairing.localEngine
        let wantsLocal = isLocalMain
            || (settings.asr_backup && settings.backupEngine == ASREnginePairing.localEngine)
        guard wantsLocal else { return }

        if isLocalEngineReady {
            if isLocalMain {
                let alert = NSAlert()
                alert.messageText = "本地识别提示"
                alert.informativeText = "延迟会高一些，热词识别效果会差一些"
                alert.alertStyle = .informational
                alert.addButton(withTitle: "知道了")
                alert.runModal()
            }
            return
        }

        let alert = NSAlert()
        alert.messageText = "安装本地识别引擎"
        alert.informativeText = "延迟会高一些，热词识别效果会差一些\n\n首次使用需下载约 330 MB。"
        alert.alertStyle = .warning
        alert.addButton(withTitle: "取消")
        alert.addButton(withTitle: "开始安装")
        if alert.runModal() == .alertSecondButtonReturn {
            prepareLocalEngine()
        } else {
            appendLog("已取消安装本地识别引擎；本地识别暂不可用。")
        }
    }

    /// True only when both halves are in place.
    ///
    /// The runtime directory alone is not proof: a wheel cache can live there
    /// next to no installed runtime, and treating that as "ready" silently
    /// suppressed the install prompt (found by clearing the runtime). A real
    /// install always carries a MANIFEST.json.
    var isLocalEngineReady: Bool {
        guard isLocalASRInstalled else { return false }
        let root = appDataDir.appendingPathComponent("local-runtime")
        let entries = (try? FileManager.default.contentsOfDirectory(
            at: root, includingPropertiesForKeys: nil)) ?? []
        return entries.contains {
            FileManager.default.fileExists(
                atPath: $0.appendingPathComponent("MANIFEST.json").path)
        }
    }

    /// One subprocess, one progress stream: runtime first, then the weights.
    func prepareLocalEngine() {
        guard !localASRDownload.isDownloading else { return }
        guard let (exe, prefix) = locateBackendCommand() else {
            appendLog("找不到 LiveInterpreterBackend，无法安装本地引擎。", level: .error)
            return
        }
        localASRDownload.isDownloading = true
        localASRDownload.progress = 0
        localASRDownload.message = "正在准备安装…"
        appendLog("开始安装本地识别引擎（运行环境 + 模型权重）…")

        let proc = Process()
        proc.executableURL = exe
        proc.arguments = prefix + ["--prepare-local-engine", localASRModelURL.path]
        proc.environment = childEnvironment(includeSecrets: false)
        let pipe = Pipe()
        proc.standardOutput = pipe
        proc.standardError = pipe
        var lineBuffer = Data()
        pipe.fileHandleForReading.readabilityHandler = { [weak self] handle in
            let data = handle.availableData
            guard !data.isEmpty, let self = self else { return }
            lineBuffer.append(data)
            var lines: [String] = []
            while let newline = lineBuffer.firstIndex(of: 0x0A) {
                let slice = lineBuffer.prefix(upTo: newline)
                lines.append(String(decoding: slice, as: UTF8.self))
                lineBuffer.removeSubrange(lineBuffer.startIndex...newline)
            }
            if !lines.isEmpty {
                DispatchQueue.main.async {
                    for line in lines { self.handleDownloadLine(line) }
                }
            }
        }
        proc.terminationHandler = { [weak self] finished in
            pipe.fileHandleForReading.readabilityHandler = nil
            let tail = lineBuffer
            DispatchQueue.main.async {
                guard let self = self else { return }
                if !tail.isEmpty {
                    let line = String(decoding: tail, as: UTF8.self)
                    if !line.isEmpty { self.handleDownloadLine(line) }
                }
                self.localASRDownload.isDownloading = false
                if finished.terminationStatus == 0 && self.isLocalEngineReady {
                    self.localASRDownload.progress = 1
                    self.localASRDownload.isReady = true
                    self.localASRDownload.message = "本地识别引擎已就绪。"
                    self.appendLog("本地识别引擎已就绪。")
                    self.refreshCapabilities()
                } else if self.localASRDownload.message.isEmpty {
                    self.localASRDownload.message =
                        "安装失败（退出码 \(finished.terminationStatus)），可重试续传。"
                    self.appendLog(self.localASRDownload.message, level: .error)
                }
            }
        }
        do {
            try proc.run()
        } catch {
            localASRDownload.isDownloading = false
            localASRDownload.message = "无法启动安装：\(error.localizedDescription)"
            appendLog(localASRDownload.message, level: .error)
        }
    }

    private func handleDownloadLine(_ line: String) {
        guard let data = line.data(using: .utf8),
              let object = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              let event = object["event"] as? String else { return }
        DispatchQueue.main.async {
            switch event {
            case "progress":
                let done = (object["done"] as? NSNumber)?.doubleValue ?? 0
                let total = (object["total"] as? NSNumber)?.doubleValue ?? 1
                self.localASRDownload.progress = min(1, done / max(1, total))
                if total <= 1 {
                    // Still resolving dependencies: show the stage, not 0 MB.
                    self.localASRDownload.message = (object["stage"] as? String) ?? "准备中…"
                } else {
                    self.localASRDownload.message = String(
                        format: "%.0f / %.0f MB（%.0f%%）", done / 1_000_000,
                        total / 1_000_000, self.localASRDownload.progress * 100)
                }
            case "error":
                self.localASRDownload.message = (object["message"] as? String) ?? "安装失败"
                self.appendLog("本地引擎安装失败：\(self.localASRDownload.message)",
                               level: .error)
            case "done":
                self.localASRDownload.progress = 1
            default:
                break
            }
        }
    }

    var activeWorkDir: URL {
        let raw = settings.work_dir.trimmingCharacters(in: .whitespacesAndNewlines)
        let url = raw.isEmpty ? defaultRuntimeURL : URL(fileURLWithPath: (raw as NSString).expandingTildeInPath)
        try? FileManager.default.createDirectory(at: url, withIntermediateDirectories: true)
        return url
    }

    private func bundleResourceDir() -> URL? {
        Bundle.main.resourceURL
    }

    private func repoRootDir() -> URL? {
        // Fallback when running unbundled from build/dev directory
        let exe = URL(fileURLWithPath: CommandLine.arguments[0]).resolvingSymlinksInPath()
        var cur = exe.deletingLastPathComponent()
        for _ in 0..<6 {
            if FileManager.default.fileExists(atPath: cur.appendingPathComponent("live_interpreter.py").path) {
                return cur
            }
            cur = cur.deletingLastPathComponent()
        }
        return nil
    }

    func locateTool(_ name: String) -> URL? {
        var candidates: [URL] = []
        if let res = bundleResourceDir() {
            candidates.append(res.appendingPathComponent("tools/\(name)"))
            candidates.append(res.appendingPathComponent(name))
        }
        if let root = repoRootDir() {
            candidates.append(root.appendingPathComponent("tools/\(name)"))
        }
        for url in candidates where FileManager.default.isExecutableFile(atPath: url.path) {
            return url
        }
        return nil
    }

    func locateBackendCommand() -> (URL, [String])? {
        if let res = bundleResourceDir() {
            let frozen = res.appendingPathComponent("backend/LiveInterpreterBackend")
            if FileManager.default.isExecutableFile(atPath: frozen.path) {
                return (frozen, [])
            }
        }
        if let root = repoRootDir() {
            let distFrozen = root.appendingPathComponent("dist/LiveInterpreterBackend/LiveInterpreterBackend")
            if FileManager.default.isExecutableFile(atPath: distFrozen.path) {
                return (distFrozen, [])
            }
            let py312 = root.appendingPathComponent(".venv312/bin/python")
            let script = root.appendingPathComponent("live_interpreter_backend.py")
            if FileManager.default.isExecutableFile(atPath: py312.path) && FileManager.default.fileExists(atPath: script.path) {
                return (py312, [script.path])
            }
            let pyVenv = root.appendingPathComponent(".venv/bin/python")
            if FileManager.default.isExecutableFile(atPath: pyVenv.path) && FileManager.default.fileExists(atPath: script.path) {
                return (pyVenv, [script.path])
            }
        }
        return nil
    }

    func locateExtensionDir() -> URL? {
        if let res = bundleResourceDir() {
            let ext = res.appendingPathComponent("edge_extension")
            if FileManager.default.fileExists(atPath: ext.path) { return ext }
        }
        if let root = repoRootDir() {
            let ext = root.appendingPathComponent("edge_extension")
            if FileManager.default.fileExists(atPath: ext.path) { return ext }
        }
        return nil
    }

    func locateBuiltinHotwords() -> URL? {
        if let res = bundleResourceDir() {
            let p = res.appendingPathComponent("hotwords/yumemita_bangdream_strict.txt")
            if FileManager.default.fileExists(atPath: p.path) { return p }
        }
        if let root = repoRootDir() {
            let p = root.appendingPathComponent("hotwords/yumemita_bangdream_strict.txt")
            if FileManager.default.fileExists(atPath: p.path) { return p }
        }
        return nil
    }

    private func locateFFmpeg() -> URL? {
        let candidates = [
            bundleResourceDir()?.appendingPathComponent("tools/ffmpeg"),
            URL(fileURLWithPath: NSHomeDirectory()).appendingPathComponent(".local/bin/ffmpeg"),
            URL(fileURLWithPath: "/opt/homebrew/bin/ffmpeg"),
            URL(fileURLWithPath: "/usr/local/bin/ffmpeg"),
        ].compactMap { $0 }
        return candidates.first { FileManager.default.isExecutableFile(atPath: $0.path) }
    }

    // MARK: - Init & Persistence

    init() {
        loadAllSettings()
        refreshAudioDevices()
        refreshRunningApps()
        loadHotwordEditorContent()
        refreshCapabilities()
        appendLog("Live Interpreter macOS v\(Self.appVersion) 已就绪。")
    }

    /// Read the stored key on demand, at the moment a session needs it.
    ///
    /// Returns false when the Keychain refused (locked or the user dismissed the
    /// prompt); the caller then asks the user to re-enter it rather than starting
    /// a session that cannot translate.
    @discardableResult
    func ensureApiKey() -> Bool {
        if !apiKey.isEmpty { return true }
        if KeychainStore.isDevelopmentBuild {
            // Development builds read a 0600 file: their ad-hoc signature changes
            // on every rebuild, so a Keychain ACL can never be trusted there.
            let stored = KeychainStore.loadDeveloperKey()
            if !stored.isEmpty {
                apiKey = stored
                return true
            }
            appendLog("开发构建未找到 dev-api-key（该文件需 0600 权限）。"
                      + "请在「音频与引擎」填写一次，会保存到该文件。", level: .warning)
            return false
        }
        guard !storedKeyToken.isEmpty else { return false }
        let key = KeychainStore.load(token: storedKeyToken)
        if key.isEmpty {
            appendLog("未能从钥匙串读取 API Key（系统可能要求授权）。"
                      + "请在「音频与引擎」重新填写一次。", level: .warning)
            return false
        }
        apiKey = key
        return true
    }

    /// True when a key exists but has not been unlocked in this run yet.
    var hasStoredApiKey: Bool { apiKey.isEmpty && !storedKeyToken.isEmpty }

    func loadAllSettings() {
        let decoder = JSONDecoder()
        if let data = try? Data(contentsOf: settingsURL),
           let loaded = try? decoder.decode(AppSettings.self, from: data) {
            settings = loaded
            if settings.audio_device.contains("WASAPI Loopback") {
                settings.audio_device = Self.loopbackLabel
            } else if settings.audio_device == "Edge 当前标签页 (浏览器扩展)" {
                settings.audio_device = Self.browserLabel
            }
            // The key is NOT read here on purpose. Launching the app must not
            // require a secret: any rebuild changes the signature, which
            // invalidates the Keychain ACL, and macOS then raises a login
            // password prompt at startup. The key is read when a session
            // actually needs it (see ensureApiKey()).
            storedKeyToken = loaded.api_key_dpapi
        }
        if settings.work_dir.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
            settings.work_dir = defaultRuntimeURL.path
        }
        if apiKey.isEmpty, let envKey = ProcessInfo.processInfo.environment["DASHSCOPE_API_KEY"], !envKey.isEmpty {
            apiKey = envKey
        }
        if settings.aliyun_workspace_id.isEmpty,
           let envWs = ProcessInfo.processInfo.environment["DASHSCOPE_WORKSPACE_ID"], !envWs.isEmpty {
            settings.aliyun_workspace_id = envWs
        }

        if let data = try? Data(contentsOf: appearanceURL),
           let loadedApp = try? decoder.decode(SubtitleAppearanceSettings.self, from: data) {
            appearance = loadedApp
        } else {
            syncAppearanceFromSettings()
        }
    }

    func syncAppearanceFromSettings() {
        let preset = MemberColorPreset.all.first { $0.label == settings.overlay_color } ?? MemberColorPreset.all[0]
        appearance.overlay_color = preset.isGradient ? "#FFFFFF" : preset.hex
        appearance.overlay_style = preset.isGradient ? "gradient" : "solid"
        appearance.overlay_font = normalizedFontFamily(settings.overlay_font)
        appearance.overlay_font_size = max(15, min(256, Int(settings.overlay_font_size) ?? 32))
        appearance.overlay_hold_seconds = max(2, min(30, Int(settings.overlay_hold_seconds) ?? 8))
        appearance.overlay_show_source = settings.overlay_show_source
    }

    func scheduleSave() {
        syncAppearanceFromSettings()
        publishAppearance()
        saveWorkItem?.cancel()
        let work = DispatchWorkItem { [weak self] in
            self?.saveSettingsNow()
        }
        saveWorkItem = work
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.4, execute: work)
    }

    func saveSettingsNow() {
        do {
            let trimmedKey = apiKey.trimmingCharacters(in: .whitespacesAndNewlines)
            if KeychainStore.isDevelopmentBuild {
                // Saving settings must never erase the stored secret: startBackend
                // calls this before ensureApiKey(), with an empty in-memory key,
                // and clearing here wiped the dev file every time.
                if !trimmedKey.isEmpty, !KeychainStore.saveDeveloperKey(trimmedKey) {
                    appendLog("无法写入 dev-api-key 文件。", level: .error)
                }
                settings.api_key_dpapi =
                    KeychainStore.loadDeveloperKey().isEmpty ? "" : "dev-file"
            } else if trimmedKey.isEmpty {
                settings.api_key_dpapi = try KeychainStore.save(apiKey: "")
            } else {
                settings.api_key_dpapi = try KeychainStore.save(apiKey: trimmedKey)
            }
            let encoder = JSONEncoder()
            encoder.outputFormatting = [.prettyPrinted, .sortedKeys]
            let data = try encoder.encode(settings)
            try data.write(to: settingsURL, options: .atomic)
        } catch {
            appendLog("保存设置失败：\(error.localizedDescription)", level: .error)
        }
    }

    func publishAppearance() {
        do {
            let encoder = JSONEncoder()
            encoder.outputFormatting = [.prettyPrinted, .sortedKeys]
            let data = try encoder.encode(appearance)
            try data.write(to: appearanceURL, options: .atomic)
        } catch {
            appendLog("写入实时字幕外观失败：\(error.localizedDescription)", level: .warning)
        }
    }

    func normalizedFontFamily(_ label: String) -> String {
        switch label {
        case "冬青黑体", "Hiragino Sans GB": return "Hiragino Sans GB"
        case "黑体-简", "黑体（原方案）", "Heiti SC", "SimHei": return "Heiti SC"
        default: return "PingFang SC"
        }
    }

    // MARK: - Audio Devices & App Picker

    var allDeviceOptions: [String] {
        var list = [Self.loopbackLabel, Self.browserLabel]
        list.append(contentsOf: avDevices)
        if let app = selectedApp, !list.contains(app.displayLabel) {
            list.append(app.displayLabel)
        }
        return list
    }

    func refreshAudioDevices() {
        guard let ffmpeg = locateFFmpeg() else {
            avDevices = []
            return
        }
        DispatchQueue.global(qos: .userInitiated).async { [weak self] in
            let proc = Process()
            proc.executableURL = ffmpeg
            proc.arguments = ["-hide_banner", "-f", "avfoundation", "-list_devices", "true", "-i", ""]
            let pipe = Pipe()
            proc.standardOutput = pipe
            proc.standardError = pipe
            try? proc.run()
            proc.waitUntilExit()
            let output = String(data: pipe.fileHandleForReading.readDataToEndOfFile(), encoding: .utf8) ?? ""
            var found: [String] = []
            var inAudio = false
            for line in output.components(separatedBy: .newlines) {
                if line.contains("AVFoundation audio devices:") { inAudio = true; continue }
                if line.contains("AVFoundation video devices:") { inAudio = false; continue }
                if inAudio, let range = line.range(of: #"\[\d+\]\s+(.+)$"#, options: .regularExpression) {
                    let sub = String(line[range])
                    if let closeIdx = sub.firstIndex(of: "]") {
                        let name = sub[sub.index(after: closeIdx)...].trimmingCharacters(in: .whitespaces)
                        if !name.isEmpty { found.append(name) }
                    }
                }
            }
            DispatchQueue.main.async {
                self?.avDevices = found
            }
        }
    }

    func refreshRunningApps() {
        guard let helper = locateTool("ProcessAudio") else {
            runningApps = []
            return
        }
        DispatchQueue.global(qos: .userInitiated).async { [weak self] in
            let proc = Process()
            proc.executableURL = helper
            proc.arguments = ["--list"]
            let outPipe = Pipe()
            proc.standardOutput = outPipe
            proc.standardError = FileHandle.nullDevice
            try? proc.run()
            proc.waitUntilExit()
            let output = String(data: outPipe.fileHandleForReading.readDataToEndOfFile(), encoding: .utf8) ?? ""
            var apps: [RunningAudioApp] = []
            let selfPID = String(ProcessInfo.processInfo.processIdentifier)
            for line in output.components(separatedBy: .newlines) {
                let parts = line.components(separatedBy: "\t")
                guard parts.count == 4, parts[0] != selfPID else { continue }
                apps.append(RunningAudioApp(pid: parts[0], created: parts[1], name: parts[2], title: parts[3]))
            }
            DispatchQueue.main.async {
                self?.runningApps = apps
            }
        }
    }

    func selectApplication(_ app: RunningAudioApp) {
        selectedApp = app
        settings.audio_device = app.displayLabel
        scheduleSave()
        appendLog("已选择单应用音频：\(app.name) (PID \(app.pid))")
    }

    // MARK: - Hotwords

    func selectedHotwordGroupList() -> [String] {
        var groups: [String] = []
        if settings.hotword_mewtype { groups.append("mewtype") }
        if settings.hotword_bangdream { groups.append("bangdream") }
        if settings.hotword_family { groups.append("family") }
        return groups
    }

    private func writeSelectedHotwordsFile() -> URL? {
        guard let (exe, prefix) = locateBackendCommand() else { return locateBuiltinHotwords() }
        let groupsCSV = selectedHotwordGroupList().joined(separator: ",")
        let proc = Process()
        proc.executableURL = exe
        proc.arguments = prefix + ["--write-selected-hotwords", selectedHotwordsURL.path, groupsCSV]
        proc.environment = childEnvironment(includeSecrets: false)
        let pipe = Pipe()
        proc.standardOutput = pipe
        proc.standardError = pipe
        do {
            try proc.run()
            proc.waitUntilExit()
            if proc.terminationStatus == 0 && FileManager.default.fileExists(atPath: selectedHotwordsURL.path) {
                let out = String(data: pipe.fileHandleForReading.readDataToEndOfFile(), encoding: .utf8)?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
                if !out.isEmpty { appendLog("热词分组已生成：[\(groupsCSV)] (\(out))") }
                return selectedHotwordsURL
            }
        } catch {
            appendLog("生成热词分组失败：\(error.localizedDescription)", level: .warning)
        }
        return locateBuiltinHotwords()
    }

    func loadHotwordEditorContent() {
        let external = settings.hotwords.trimmingCharacters(in: .whitespacesAndNewlines)
        let sourceURL: URL?
        if !external.isEmpty {
            sourceURL = URL(fileURLWithPath: (external as NSString).expandingTildeInPath)
        } else if FileManager.default.fileExists(atPath: customHotwordsURL.path) {
            sourceURL = customHotwordsURL
        } else {
            sourceURL = locateBuiltinHotwords()
        }
        guard let url = sourceURL, let text = try? String(contentsOf: url, encoding: .utf8) else {
            hotwordEditorSource = "未找到词表文件"
            return
        }
        hotwordEditorSource = url.path
        var buckets: [String: [String]] = [
            "hotwords": [], "aliases": [], "asr": [], "asr-warm": [], "forbidden": [],
        ]
        var current = "hotwords"
        for line in text.components(separatedBy: .newlines) {
            let trimmed = line.trimmingCharacters(in: .whitespaces)
            if trimmed.hasPrefix("[") && trimmed.hasSuffix("]") {
                let sec = String(trimmed.dropFirst().dropLast()).lowercased()
                if buckets[sec] != nil { current = sec }
                continue
            }
            if trimmed.isEmpty || trimmed.hasPrefix("#") { continue }
            if trimmed.hasPrefix("!") {
                buckets["forbidden", default: []].append(String(trimmed.dropFirst()).trimmingCharacters(in: .whitespaces))
            } else if trimmed.hasPrefix("~") {
                buckets["aliases", default: []].append(String(trimmed.dropFirst()).trimmingCharacters(in: .whitespaces))
            } else {
                buckets[current, default: []].append(trimmed)
            }
        }
        for (k, lines) in buckets {
            hotwordSections[k] = lines.joined(separator: "\n")
        }
    }

    func saveCustomHotwords() {
        var output: [String] = ["# Live Interpreter macOS custom hotwords"]
        let order = ["hotwords", "aliases", "asr", "asr-warm", "forbidden"]
        for sec in order {
            let lines = (hotwordSections[sec] ?? "")
                .components(separatedBy: .newlines)
                .map { $0.trimmingCharacters(in: .whitespaces) }
                .filter { !$0.isEmpty && !$0.hasPrefix("#") }
            if !lines.isEmpty {
                output.append("[\(sec)]")
                output.append(contentsOf: lines)
            }
        }
        do {
            try (output.joined(separator: "\n") + "\n").write(to: customHotwordsURL, atomically: true, encoding: .utf8)
            settings.hotwords = customHotwordsURL.path
            hotwordEditorSource = customHotwordsURL.path
            scheduleSave()
            appendLog("个人热词表已保存到：\(customHotwordsURL.path)")
        } catch {
            appendLog("保存热词表失败：\(error.localizedDescription)", level: .error)
        }
    }

    // MARK: - Backend Command & Environment

    private func normalizedWorkspaceID(_ raw: String) -> String {
        var text = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        if text.isEmpty { return "" }
        if text.contains("://"), let host = URL(string: text)?.host {
            if host.hasSuffix("aliyuncs.com") { text = host } else { return "" }
        }
        if text.contains(".") {
            let first = text.components(separatedBy: "/").first ?? ""
            if first.hasSuffix("aliyuncs.com") {
                text = first.components(separatedBy: ".").first ?? ""
            } else {
                return ""
            }
        }
        return text
    }

    private func childEnvironment(includeSecrets: Bool) -> [String: String] {
        var env = ProcessInfo.processInfo.environment
        for k in ["PYTHONHOME", "PYTHONPATH", "TCL_LIBRARY", "TK_LIBRARY", "CONDA_PREFIX", "CONDA_DEFAULT_ENV"] {
            env.removeValue(forKey: k)
        }
        let existingNoProxy = env["NO_PROXY"] ?? env["no_proxy"] ?? ""
        let noProxy = [existingNoProxy, "127.0.0.1", "localhost"].filter { !$0.isEmpty }.joined(separator: ",")
        env["NO_PROXY"] = noProxy
        env["no_proxy"] = noProxy
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUTF8"] = "1"
        env["PYTHONNOUSERSITE"] = "1"
        env["LIVE_INTERPRETER_WORK_DIR"] = activeWorkDir.path
        env["LIVEINTERPRETER_SUBTITLE_APPEARANCE"] = appearanceURL.path
        if includeSecrets {
            let key = apiKey.trimmingCharacters(in: .whitespacesAndNewlines)
            if !key.isEmpty { env["DASHSCOPE_API_KEY"] = key }
            let ws = normalizedWorkspaceID(settings.aliyun_workspace_id)
            if !ws.isEmpty { env["DASHSCOPE_WORKSPACE_ID"] = ws }
        } else {
            env.removeValue(forKey: "DASHSCOPE_API_KEY")
            env.removeValue(forKey: "DASHSCOPE_WORKSPACE_ID")
        }
        return env
    }

    /// Recover a raw app-tap spec from a saved display label.
    ///
    /// The label carries the pid, which is enough to find the process again and
    /// rebuild `应用音频 [pid:created] name`. Returns nil when the app is gone,
    /// so the caller can fall back instead of handing a label to ffmpeg.
    private func resolveAppDeviceSpec(_ label: String) -> String? {
        guard label.hasPrefix("应用音频"), label.contains("PID ") else { return nil }
        if let match = runningApps.first(where: { $0.displayLabel == label }) {
            return match.rawDeviceSpec
        }
        guard let range = label.range(of: "PID ") else { return nil }
        let digits = label[range.upperBound...].prefix { $0.isNumber }
        let pid = String(digits)
        guard !pid.isEmpty else { return nil }
        refreshRunningApps()
        if let match = runningApps.first(where: { $0.pid == pid }) {
            return match.rawDeviceSpec
        }
        appendLog("上次单独采集的应用（PID \(pid)）已不在运行，改用系统音频。",
                  level: .warning)
        return Self.loopbackDevice
    }

    /// Resolve the backend command line through `session_config`.
    ///
    /// The flag grid used to be duplicated here in Swift while the Tk launcher
    /// kept its own copy in Python; the two drifted.  Now the backend owns the
    /// normalisation and the flags, and this method only supplies what is
    /// genuinely macOS-local: the resolved audio device and the glossary file
    /// the user picked.
    func buildBackendArguments(includeHotwords: Bool = true) -> [String] {
        guard let (exe, prefix) = locateBackendCommand() else {
            appendLog("找不到 LiveInterpreterBackend，无法生成启动参数。", level: .error)
            return []
        }
        let audioArg: String
        if settings.audio_device == Self.browserLabel {
            audioArg = Self.browserDevice
        } else if settings.audio_device == Self.loopbackLabel {
            audioArg = Self.loopbackDevice
        } else if let app = selectedApp, settings.audio_device == app.displayLabel {
            audioArg = app.rawDeviceSpec
        } else if let resolved = resolveAppDeviceSpec(settings.audio_device) {
            // A saved single-app pick survives a restart only as its display
            // label; without the raw spec the backend received the label and
            // ffmpeg failed with "Error opening input file". Re-derive it from
            // the live process list.
            audioArg = resolved
        } else {
            audioArg = settings.audio_device
        }

        var hotwordsArgv: [String] = []
        if includeHotwords {
            let external = settings.hotwords.trimmingCharacters(in: .whitespacesAndNewlines)
            if !external.isEmpty {
                hotwordsArgv = ["--hotwords", (external as NSString).expandingTildeInPath]
            } else if let generated = writeSelectedHotwordsFile() {
                hotwordsArgv = ["--hotwords", generated.path]
            }
        }

        let settingsJSON = (try? JSONSerialization.data(withJSONObject: settingsDictionary()))
            .flatMap { String(data: $0, encoding: .utf8) } ?? "{}"
        let hotwordsJSON = (try? JSONSerialization.data(withJSONObject: hotwordsArgv))
            .flatMap { String(data: $0, encoding: .utf8) } ?? "[]"
        let overrideJSON = (try? JSONSerialization.data(withJSONObject: ["audio_arg": audioArg]))
            .flatMap { String(data: $0, encoding: .utf8) } ?? "{}"

        let proc = Process()
        proc.executableURL = exe
        proc.arguments = prefix + ["--session-api", "argv", settingsJSON, hotwordsJSON, overrideJSON]
        proc.environment = childEnvironment(includeSecrets: false)
        let pipe = Pipe()
        proc.standardOutput = pipe
        proc.standardError = Pipe()
        do {
            try proc.run()
            let data = pipe.fileHandleForReading.readDataToEndOfFile()
            proc.waitUntilExit()
            guard let object = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else {
                appendLog("后端未返回启动参数。", level: .error)
                return []
            }
            if let errors = object["errors"] as? [String], !errors.isEmpty {
                for message in errors { appendLog(message, level: .error) }
                return []
            }
            for note in object["notes"] as? [String] ?? [] { appendLog(note) }
            if let normalized = object["settings"] as? [String: Any] {
                applyNormalizedSettings(normalized)
            }
            return object["argv"] as? [String] ?? []
        } catch {
            appendLog("生成启动参数失败：\(error.localizedDescription)", level: .error)
            return []
        }
    }

    /// Mirror the values the backend normalised back into the form.
    private func applyNormalizedSettings(_ normalized: [String: Any]) {
        if let engine = normalized["asr_engine"] as? String, engine != settings.asr_engine {
            settings.asr_engine = engine
        }
        if let backup = normalized["asr_backup_engine"] as? String {
            settings.backupEngine = backup
        }
        if let backupOn = normalized["asr_backup"] as? Bool { settings.asr_backup = backupOn }
        if let silence = normalized["gummy_max_end_silence"] as? String {
            settings.gummy_max_end_silence = silence
        }
        if let hold = normalized["overlay_hold_seconds"] as? String {
            settings.overlay_hold_seconds = hold
        }
        if let workspace = normalized["aliyun_workspace_id"] as? String {
            settings.aliyun_workspace_id = workspace
        }
    }

    /// The settings as a plain dictionary for the session bridge.
    private func settingsDictionary() -> [String: Any] {
        var values: [String: Any] = [:]
        values["audio_device"] = settings.audio_device
        values["source_language"] = settings.source_language
        values["target_language"] = settings.target_language
        values["asr_engine"] = settings.asr_engine
        values["asr_backup_engine"] = settings.backupEngine
        values["mt_model"] = settings.mt_model
        values["aliyun_workspace_id"] = settings.aliyun_workspace_id
        values["aliyun_region"] = settings.aliyun_region
        values["gummy_max_end_silence"] = settings.gummy_max_end_silence
        values["chunk_seconds"] = settings.chunk_seconds
        values["overlay_geometry"] = settings.overlay_geometry
        values["overlay_font_size"] = settings.overlay_font_size
        values["overlay_hold_seconds"] = settings.overlay_hold_seconds
        values["port"] = settings.port
        values["overlay_mode"] = settings.overlay_mode
        values["overlay_font"] = settings.overlay_font
        values["overlay_color"] = settings.overlay_color
        values["work_dir"] = activeWorkDir.path
        values["hotwords"] = settings.hotwords
        values["overlay_enabled"] = settings.overlay_enabled
        values["overlay_show_source"] = settings.overlay_show_source
        values["record_screen"] = settings.record_screen
        values["translate_enabled"] = settings.translate_enabled
        values["visual_enabled"] = settings.visual_enabled
        values["asr_backup"] = settings.asr_backup
        values["core_name_decision"] = settings.core_name_decision
        values["chunk_commit"] = settings.chunk_commit
        values["precision_hotwords"] = settings.precision_hotwords
        values["hotword_mewtype"] = settings.hotword_mewtype
        values["hotword_bangdream"] = settings.hotword_bangdream
        values["hotword_family"] = settings.hotword_family
        return values
    }

    // MARK: - Lifecycle: Start / Stop / Preview / Audio Test

    func startBackend() {
        if isRunning { return }
        stopPreview()
        saveSettingsNow()
        syncAppearanceFromSettings()
        publishAppearance()

        // A local engine without its model cannot start; ask for the download
        // instead of launching a backend that will exit with a typed error.
        guard localModelReadyForSelection else {
            appendLog("本地识别模型尚未下载，请先确认下载。", level: .warning)
            offerLocalModelIfNeeded()
            return
        }
        guard let (exe, prefix) = locateBackendCommand() else {
            appendLog("找不到 LiveInterpreterBackend，请先执行 ./build_mac.sh 构建应用。", level: .error)
            return
        }
        // Only now may the secret be read (this is the one moment it is needed).
        // It is read even for a local main engine: the recogniser is local, but
        // the translation step still calls the cloud, so skipping the key here
        // silently produced source-only subtitles.
        _ = ensureApiKey()
        if apiKey.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
           !usesLocalEngineOnly {
            appendLog("请先在「音频与引擎」中填写阿里云百炼 API Key。", level: .error)
            return
        }

        let extraArgs = buildBackendArguments(includeHotwords: true)
        let proc = Process()
        proc.executableURL = exe
        proc.arguments = prefix + extraArgs
        proc.environment = childEnvironment(includeSecrets: true)
        let pipe = Pipe()
        proc.standardOutput = pipe
        proc.standardError = pipe

        pipe.fileHandleForReading.readabilityHandler = { [weak self] handle in
            let data = handle.availableData
            guard !data.isEmpty, let chunk = String(data: data, encoding: .utf8) else { return }
            let lines = chunk.components(separatedBy: .newlines).filter { !$0.isEmpty }
            DispatchQueue.main.async {
                for line in lines {
                    let level: LogEntry.Level
                    if line.contains("ERROR") || line.contains("401") || line.contains("失败") || line.contains("Traceback") {
                        level = .error
                    } else if line.contains("WARN") || line.contains("重试") || line.contains("重连") {
                        level = .warning
                    } else {
                        level = .info
                    }
                    self?.appendLog(line, level: level)
                }
            }
        }

        proc.terminationHandler = { [weak self] p in
            pipe.fileHandleForReading.readabilityHandler = nil
            DispatchQueue.main.async {
                self?.isRunning = false
                self?.backendProcess = nil
                self?.pollTimer?.invalidate()
                self?.pollTimer = nil
                self?.backendStatus = p.terminationStatus == 0 ? "已停止" : "已退出 (\(p.terminationStatus))"
                self?.appendLog("同传后台已停止（退出码 \(p.terminationStatus)）。", level: p.terminationStatus == 0 ? .info : .warning)
            }
        }

        do {
            try proc.run()
            backendProcess = proc
            isRunning = true
            liveEvents = []
            backendStatus = "启动中…"
            appendLog("已启动同传引擎：\(settings.asr_engine) + \(settings.mt_model)，音源：\(settings.audio_device)")
            startPollingEvents()
        } catch {
            appendLog("启动同传失败：\(error.localizedDescription)", level: .error)
        }
    }

    func stopBackend() {
        guard let proc = backendProcess else {
            isRunning = false
            backendStatus = "已停止"
            return
        }
        let port = Int(settings.port) ?? 8765
        if let url = URL(string: "http://127.0.0.1:\(port)/shutdown") {
            var req = URLRequest(url: url)
            req.httpMethod = "POST"
            req.setValue("edge-extension", forHTTPHeaderField: "X-Live-Interpreter")
            req.timeoutInterval = 1.5
            URLSession.shared.dataTask(with: req).resume()
        }
        DispatchQueue.global(qos: .userInitiated).asyncAfter(deadline: .now() + 1.5) {
            if proc.isRunning {
                proc.terminate()
            }
        }
        DispatchQueue.global(qos: .userInitiated).asyncAfter(deadline: .now() + 4.5) {
            if proc.isRunning {
                kill(proc.processIdentifier, SIGKILL)
            }
        }
        appendLog("正在停止同传…")
    }

    func togglePreviewOverlay() {
        if isPreviewRunning {
            stopPreview()
            return
        }
        syncAppearanceFromSettings()
        publishAppearance()
        guard let overlayBin = locateTool("SubtitleOverlay") else {
            appendLog("找不到 tools/SubtitleOverlay。", level: .error)
            return
        }
        let preset = MemberColorPreset.all.first { $0.label == settings.overlay_color } ?? MemberColorPreset.all[0]
        let isDesktop = settings.overlay_mode == "桌面透明悬浮窗"
        let geomFile = activeWorkDir.appendingPathComponent(isDesktop ? "overlay_window.json" : "alpha_window.json")
        let proc = Process()
        proc.executableURL = overlayBin
        proc.arguments = [
            "--preview",
            "--geometry", settings.overlay_geometry.isEmpty ? "1350x260+45+620" : settings.overlay_geometry,
            "--geometry-file", geomFile.path,
            "--appearance-file", appearanceURL.path,
            "--font", normalizedFontFamily(settings.overlay_font),
            "--font-size", "\(max(15, Int(settings.overlay_font_size) ?? 32))",
            "--color", preset.isGradient ? "#FFFFFF" : preset.hex,
            "--style", preset.isGradient ? "gradient" : "solid",
            "--opacity", "\(appearance.caption_opacity)",
            "--title", isDesktop ? "Live Interpreter Overlay" : "Live Interpreter Subtitles",
        ]
        proc.terminationHandler = { [weak self] _ in
            DispatchQueue.main.async {
                self?.isPreviewRunning = false
                self?.previewProcess = nil
            }
        }
        do {
            try proc.run()
            previewProcess = proc
            isPreviewRunning = true
            appendLog("已打开独立透明字幕预览窗（可拖动文字移动位置，右键可关闭）。")
        } catch {
            appendLog("打开预览窗失败：\(error.localizedDescription)", level: .error)
        }
    }

    func stopPreview() {
        if let proc = previewProcess, proc.isRunning {
            proc.terminate()
        }
        previewProcess = nil
        isPreviewRunning = false
    }

    func testAudioLevel() {
        if isTestingAudio { return }
        if settings.audio_device == Self.browserLabel {
            audioTestSummary = "浏览器标签页模式需通过 Chrome/Edge 扩展注入音频，无法直接本机探测。"
            audioTestActive = nil
            return
        }
        guard let (exe, prefix) = locateBackendCommand() else {
            audioTestSummary = "未找到后台执行程序。"
            audioTestActive = false
            return
        }
        isTestingAudio = true
        audioTestSummary = "正在采样 3 秒音频…"
        audioTestActive = nil

        let args = prefix + buildBackendArguments(includeHotwords: false) + ["--test-audio"]
        let env = childEnvironment(includeSecrets: false)

        DispatchQueue.global(qos: .userInitiated).async { [weak self] in
            let proc = Process()
            proc.executableURL = exe
            proc.arguments = args
            proc.environment = env
            let pipe = Pipe()
            proc.standardOutput = pipe
            proc.standardError = pipe
            do {
                try proc.run()
                proc.waitUntilExit()
                let text = String(data: pipe.fileHandleForReading.readDataToEndOfFile(), encoding: .utf8) ?? ""
                let ok = proc.terminationStatus == 0
                let summaryLine = text
                    .components(separatedBy: .newlines)
                    .last(where: { !$0.trimmingCharacters(in: .whitespaces).isEmpty && !$0.contains("DeprecationWarning") && !$0.contains("import audioop") })
                    ?? (ok ? "音频输入活跃" : "未检测到声音或权限受限")
                DispatchQueue.main.async {
                    self?.isTestingAudio = false
                    self?.audioTestActive = ok
                    self?.audioTestSummary = summaryLine
                    self?.appendLog("音量测试：\(summaryLine)", level: ok ? .info : .warning)
                }
            } catch {
                DispatchQueue.main.async {
                    self?.isTestingAudio = false
                    self?.audioTestActive = false
                    self?.audioTestSummary = error.localizedDescription
                }
            }
        }
    }

    // MARK: - Live /events Polling

    private func startPollingEvents() {
        pollTimer?.invalidate()
        let port = Int(settings.port) ?? 8765
        guard let url = URL(string: "http://127.0.0.1:\(port)/events") else { return }
        pollTimer = Timer.scheduledTimer(withTimeInterval: 0.4, repeats: true) { [weak self] _ in
            URLSession.shared.dataTask(with: url) { data, _, _ in
                guard let data = data,
                      let decoded = try? JSONDecoder().decode(EventsResponse.self, from: data) else {
                    return
                }
                DispatchQueue.main.async {
                    guard let self = self, self.isRunning else { return }
                    if let s = decoded.status, !s.isEmpty {
                        self.backendStatus = s
                    }
                    if let evs = decoded.events {
                        self.liveEvents = Array(evs.suffix(30))
                    }
                }
            }.resume()
        }
    }

    // MARK: - Utility Actions

    func copyTransparentOverlayURL() {
        let port = Int(settings.port) ?? 8765
        let url = "http://127.0.0.1:\(port)/overlay"
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(url, forType: .string)
        appendLog("已复制 OBS 透明浏览器源地址：\(url)")
    }

    func openSubtitleWebPage() {
        let port = Int(settings.port) ?? 8765
        if let url = URL(string: "http://127.0.0.1:\(port)") {
            NSWorkspace.shared.open(url)
        }
    }

    func openExtensionFolder() {
        if let dir = locateExtensionDir() {
            NSWorkspace.shared.activateFileViewerSelecting([dir])
            appendLog("已在访达打开扩展目录：\(dir.path)（在 chrome://extensions 或 edge://extensions 开启开发者模式加载即可）")
        } else {
            appendLog("未找到浏览器扩展目录。", level: .warning)
        }
    }

    func openRuntimeFolder() {
        NSWorkspace.shared.open(activeWorkDir)
    }

    func chooseWorkDir() {
        let panel = NSOpenPanel()
        panel.canChooseFiles = false
        panel.canChooseDirectories = true
        panel.canCreateDirectories = true
        panel.directoryURL = activeWorkDir
        if panel.runModal() == .OK, let url = panel.url {
            settings.work_dir = url.path
            scheduleSave()
        }
    }

    func chooseExternalHotwordsFile() {
        let panel = NSOpenPanel()
        panel.canChooseFiles = true
        panel.canChooseDirectories = false
        panel.allowedContentTypes = [.plainText, .json]
        if panel.runModal() == .OK, let url = panel.url {
            settings.hotwords = url.path
            scheduleSave()
            loadHotwordEditorContent()
            appendLog("已选择外部热词表：\(url.path)")
        }
    }

    func resetAppearanceDefaults() {
        appearance = SubtitleAppearanceSettings()
        settings.overlay_color = "默认（白色）"
        settings.overlay_font = "苹方（推荐）"
        settings.overlay_font_size = "32"
        settings.overlay_hold_seconds = "8"
        settings.overlay_show_source = false
        scheduleSave()
        appendLog("已恢复默认字幕外观。")
    }

    func appendLog(_ message: String, level: LogEntry.Level = .info) {
        let entry = LogEntry(
            timestamp: timeFormatter.string(from: Date()),
            message: message,
            level: level
        )
        logs.append(entry)
        if logs.count > 400 {
            logs.removeFirst(logs.count - 400)
        }
    }
}
