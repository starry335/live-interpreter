import AppKit
import SwiftUI

struct ContentView: View {
    @EnvironmentObject var controller: BackendController
    @State private var selectedTab: NavTab = .live
    @State private var showAppPicker = false
    @State private var showPricingSheet = false

    var body: some View {
        NavigationSplitView {
            sidebar
                .navigationSplitViewColumnWidth(min: 196, ideal: 214, max: 240)
        } detail: {
            VStack(spacing: 0) {
                topStatusBar
                Divider()
                Group {
                    switch selectedTab {
                    case .live:
                        LiveDashboardView(showAppPicker: $showAppPicker)
                    case .audio:
                        AudioEngineView(showAppPicker: $showAppPicker, showPricingSheet: $showPricingSheet)
                    case .appearance:
                        AppearanceView()
                    case .hotwords:
                        HotwordsView()
                    case .logs:
                        LogsView()
                    }
                }
                .frame(maxWidth: .infinity, maxHeight: .infinity)
            }
        }
        .frame(minWidth: 960, minHeight: 680)
        .sheet(isPresented: $showAppPicker) {
            AppPickerSheet(isPresented: $showAppPicker)
                .environmentObject(controller)
        }
        .sheet(isPresented: $showPricingSheet) {
            PricingComparisonSheet(isPresented: $showPricingSheet)
                .environmentObject(controller)
        }
    }

    private var sidebar: some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack(spacing: 10) {
                ZStack {
                    RoundedRectangle(cornerRadius: 10, style: .continuous)
                        .fill(
                            LinearGradient(
                                colors: [Color(hexString: "#FF7788"), Color(hexString: "#0AAAF0")],
                                startPoint: .topLeading,
                                endPoint: .bottomTrailing
                            )
                        )
                        .frame(width: 34, height: 34)
                    Image(systemName: "waveform")
                        .font(.system(size: 16, weight: .bold))
                        .foregroundStyle(.white)
                }
                VStack(alignment: .leading, spacing: 1) {
                    Text("Live Interpreter")
                        .font(.system(size: 14, weight: .semibold))
                    Text("macOS v\(BackendController.appVersion)")
                        .font(.caption2)
                        .foregroundStyle(.secondary)
                }
            }
            .padding(.horizontal, 14)
            .padding(.top, 14)
            .padding(.bottom, 12)

            List(NavTab.allCases, selection: $selectedTab) { tab in
                HStack(spacing: 8) {
                    Image(systemName: tab.icon)
                        .frame(width: 18)
                    Text(tab.rawValue)
                    Spacer()
                    if tab == .logs && !controller.logs.isEmpty {
                        Text("\(controller.logs.count)")
                            .font(.caption2.monospacedDigit())
                            .foregroundStyle(.secondary)
                    }
                }
                .padding(.vertical, 3)
                .tag(tab)
            }
            .listStyle(.sidebar)

            Divider()
            VStack(alignment: .leading, spacing: 6) {
                HStack(spacing: 6) {
                    Circle()
                        .fill(controller.isRunning ? Color.green : Color.secondary.opacity(0.45))
                        .frame(width: 8, height: 8)
                    Text(controller.isRunning ? "同传运行中" : "待机中")
                        .font(.caption.weight(.medium))
                    Spacer()
                }
                Text(controller.settings.asr_engine)
                    .font(.caption2)
                    .foregroundStyle(.secondary)
                    .lineLimit(1)
            }
            .padding(12)
        }
    }

    private var topStatusBar: some View {
        HStack(spacing: 12) {
            VStack(alignment: .leading, spacing: 2) {
                Text(selectedTab.rawValue)
                    .font(.title3.weight(.semibold))
                HStack(spacing: 8) {
                    Label(controller.settings.audio_device, systemImage: "speaker.wave.2")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                        .lineLimit(1)
                    Text("·")
                        .foregroundStyle(.tertiary)
                    Text("\(controller.settings.asr_engine) / \(controller.settings.mt_model)")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                }
            }

            Spacer()

            Button {
                controller.togglePreviewOverlay()
            } label: {
                Label(controller.isPreviewRunning ? "关闭预览窗" : "预览字幕窗",
                      systemImage: controller.isPreviewRunning ? "eye.slash" : "eye")
            }
            .buttonStyle(.bordered)

            Button {
                controller.copyTransparentOverlayURL()
            } label: {
                Label("复制 OBS 源", systemImage: "doc.on.doc")
            }
            .buttonStyle(.bordered)

            Button {
                if controller.isRunning {
                    controller.stopBackend()
                } else {
                    controller.startBackend()
                }
            } label: {
                Label(controller.isRunning ? "停止同传" : "启动同传",
                      systemImage: controller.isRunning ? "stop.fill" : "play.fill")
                    .frame(minWidth: 92)
            }
            .buttonStyle(.borderedProminent)
            .tint(controller.isRunning ? .red : .accentColor)
        }
        .padding(.horizontal, 20)
        .padding(.vertical, 12)
        .background(.bar)
    }
}

// MARK: - 1. Live Dashboard

private struct LiveDashboardView: View {
    @EnvironmentObject var controller: BackendController
    @Binding var showAppPicker: Bool

    var body: some View {
        VStack(spacing: 16) {
            // Quick cards strip
            HStack(spacing: 12) {
                quickInfoCard(
                    title: "音频来源",
                    value: controller.settings.audio_device,
                    icon: "waveform.circle.fill",
                    tint: .blue
                ) {
                    showAppPicker = true
                }
                quickInfoCard(
                    title: "状态",
                    value: controller.backendStatus,
                    icon: controller.isRunning ? "dot.radiowaves.left.and.right" : "pause.circle.fill",
                    tint: controller.isRunning ? .green : .secondary
                ) {}
                quickInfoCard(
                    title: "字幕输出",
                    value: "\(controller.settings.overlay_mode) · :\(controller.settings.port)",
                    icon: "captions.bubble.fill",
                    tint: .pink
                ) {
                    controller.openSubtitleWebPage()
                }
            }

            // Live Subtitle Monitor
            VStack(alignment: .leading, spacing: 10) {
                HStack {
                    Label("实时字幕监视器", systemImage: "text.bubble")
                        .font(.headline)
                    Spacer()
                    Toggle("同时显示日文", isOn: $controller.settings.overlay_show_source)
                        .toggleStyle(.switch)
                        .controlSize(.small)
                        .onChange(of: controller.settings.overlay_show_source) { _, _ in controller.scheduleSave() }
                    Button("打开网页字幕") { controller.openSubtitleWebPage() }
                        .buttonStyle(.link)
                    Button("浏览器扩展目录") { controller.openExtensionFolder() }
                        .buttonStyle(.link)
                }

                ZStack {
                    RoundedRectangle(cornerRadius: 12, style: .continuous)
                        .fill(Color(nsColor: .controlBackgroundColor))
                        .overlay(
                            RoundedRectangle(cornerRadius: 12, style: .continuous)
                                .strokeBorder(Color.primary.opacity(0.08))
                        )

                    if controller.liveEvents.isEmpty {
                        VStack(spacing: 10) {
                            Image(systemName: controller.isRunning ? "ear.and.waveform" : "sparkles.tv")
                                .font(.system(size: 32))
                                .foregroundStyle(.secondary)
                            Text(controller.isRunning ? "正在监听音频，等待语音识别结果…" : "点击右上角「启动同传」即可开始实时识别与翻译")
                                .font(.callout)
                                .foregroundStyle(.secondary)
                            Text("支持 macOS 系统声音直采（免虚拟声卡）、单应用音频（Chrome/Safari 等）与浏览器扩展标签页音频。")
                                .font(.caption)
                                .foregroundStyle(.tertiary)
                        }
                        .padding(24)
                    } else {
                        ScrollViewReader { proxy in
                            ScrollView {
                                LazyVStack(alignment: .leading, spacing: 10) {
                                    let showSource = controller.settings.overlay_show_source || !controller.settings.translate_enabled
                                    let visibleEvents = showSource
                                        ? controller.liveEvents
                                        : controller.liveEvents.filter { !$0.translated.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty }
                                    ForEach(visibleEvents) { ev in
                                        VStack(alignment: .leading, spacing: 4) {
                                            if showSource && !ev.source.isEmpty {
                                                Text(ev.source)
                                                    .font(.system(size: 13))
                                                    .foregroundStyle(.secondary)
                                            }
                                            if !ev.translated.isEmpty {
                                                Text(ev.translated)
                                                    .font(.system(size: 17, weight: ev.finalFlag ? .semibold : .regular))
                                                    .foregroundStyle(ev.finalFlag ? .primary : .secondary)
                                            }
                                        }
                                        .padding(12)
                                        .frame(maxWidth: .infinity, alignment: .leading)
                                        .background(
                                            RoundedRectangle(cornerRadius: 10, style: .continuous)
                                                .fill(ev.finalFlag ? Color.accentColor.opacity(0.08) : Color.primary.opacity(0.03))
                                        )
                                        .id(ev.id)
                                    }
                                }
                                .padding(14)
                            }
                            .onChange(of: controller.liveEvents.count) { _, _ in
                                if let last = controller.liveEvents.last {
                                    withAnimation(.easeOut(duration: 0.2)) {
                                        proxy.scrollTo(last.id, anchor: .bottom)
                                    }
                                }
                            }
                        }
                    }
                }
            }
            .frame(maxHeight: .infinity)

            // Quick Credential Reminder if empty
            if controller.apiKey.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                HStack(spacing: 10) {
                    Image(systemName: "key.fill")
                        .foregroundStyle(.orange)
                    Text("尚未填写阿里云百炼 API Key，请前往「音频与引擎」填写（密钥仅加密存于本机 macOS 钥匙串）。")
                        .font(.caption)
                    Spacer()
                }
                .padding(10)
                .background(RoundedRectangle(cornerRadius: 8).fill(Color.orange.opacity(0.12)))
            }
        }
        .padding(20)
    }

    private func quickInfoCard(title: String, value: String, icon: String, tint: Color, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            HStack(spacing: 10) {
                Image(systemName: icon)
                    .font(.system(size: 20))
                    .foregroundStyle(tint)
                VStack(alignment: .leading, spacing: 2) {
                    Text(title)
                        .font(.caption)
                        .foregroundStyle(.secondary)
                    Text(value)
                        .font(.callout.weight(.medium))
                        .foregroundStyle(.primary)
                        .lineLimit(1)
                }
                Spacer()
            }
            .padding(12)
            .background(
                RoundedRectangle(cornerRadius: 12, style: .continuous)
                    .fill(Color(nsColor: .controlBackgroundColor))
                    .overlay(
                        RoundedRectangle(cornerRadius: 12, style: .continuous)
                            .strokeBorder(Color.primary.opacity(0.08))
                    )
            )
        }
        .buttonStyle(.plain)
    }
}

// MARK: - 2. Audio & Engine

private struct AudioEngineView: View {
    @EnvironmentObject var controller: BackendController
    @Binding var showAppPicker: Bool
    @Binding var showPricingSheet: Bool

    private var engines: [String] { controller.engineChoices }
    private let mtModels = ["qwen3.8-max", "qwen3.8-flash", "qwen-mt-plus", "qwen-mt-flash", "qwen-mt-lite", "deepseek-v4.1-flash-1214"]
    private let sourceLangs = ["ja", "auto", "en", "zh", "ko", "yue"]
    private let regions = ["beijing", "singapore"]

    /// Why the hotword switches do not apply, when they do not.
    private var hotwordNote: String {
        if controller.settings.asr_engine == ASREnginePairing.localEngine {
            return "延迟会高一些，热词识别效果会差一些"
        }
        return controller.featureSupported("asr_hotwords")
            ? "热词进 ASR 词表 + 术语表" : "热词只进翻译术语表"
    }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 18) {
                // Audio Source Section
                sectionCard("音频采集（macOS CoreAudio / AVFoundation / 浏览器扩展）", icon: "waveform") {
                    VStack(alignment: .leading, spacing: 12) {
                        HStack(spacing: 8) {
                            Picker("音频设备", selection: $controller.settings.audio_device) {
                                ForEach(controller.allDeviceOptions, id: \.self) { dev in
                                    Text(dev).tag(dev)
                                }
                            }
                            .onChange(of: controller.settings.audio_device) { _, _ in controller.scheduleSave() }

                            Button("选择应用…") {
                                controller.refreshRunningApps()
                                showAppPicker = true
                            }
                            Button("刷新") {
                                controller.refreshAudioDevices()
                                controller.refreshRunningApps()
                            }
                            Button {
                                controller.testAudioLevel()
                            } label: {
                                if controller.isTestingAudio {
                                    ProgressView().controlSize(.small)
                                } else {
                                    Text("测试音量")
                                }
                            }
                            .disabled(controller.isTestingAudio)
                        }

                        if !controller.audioTestSummary.isEmpty {
                            HStack(spacing: 6) {
                                Image(systemName: controller.audioTestActive == true ? "checkmark.circle.fill" : "exclamationmark.triangle.fill")
                                    .foregroundStyle(controller.audioTestActive == true ? .green : .orange)
                                Text(controller.audioTestSummary)
                                    .font(.caption)
                                    .foregroundStyle(.secondary)
                            }
                        }

                        Text("提示：选择「默认电脑声音 (macOS 系统音频)」或「选择应用…」会使用 macOS 原生 CoreAudio Process Tap，无需 BlackHole 即可采集；首次使用请在系统弹出的「仅系统音频录音」提示中点允许。")
                            .font(.caption)
                            .foregroundStyle(.secondary)
                    }
                }

                // Engine & Model Section
                sectionCard("识别与翻译引擎", icon: "cpu") {
                    VStack(alignment: .leading, spacing: 12) {
                        Grid(alignment: .leading, horizontalSpacing: 16, verticalSpacing: 10) {
                            GridRow {
                                Text("识别引擎").foregroundStyle(.secondary)
                                Picker("", selection: $controller.settings.asr_engine) {
                                    ForEach(engines, id: \.self) { engine in
                                        Text(controller.engineLabel(engine)).tag(engine)
                                    }
                                }
                                .labelsHidden()
                                .frame(width: 210)
                                .onChange(of: controller.settings.asr_engine) { _, _ in
                                    // Main changed: the stored backup may now be
                                    // illegal, and a forced-off backup switch must
                                    // come back when the pairing allows one again.
                                    controller.reconcileEngineSelection()
                                    controller.scheduleSave()
                                    controller.offerLocalModelIfNeeded()
                                }

                                Text("翻译模型").foregroundStyle(.secondary)
                                HStack {
                                    Picker("", selection: $controller.settings.mt_model) {
                                        ForEach(mtModels, id: \.self) { Text($0).tag($0) }
                                    }
                                    .labelsHidden()
                                    .frame(width: 210)
                                    .onChange(of: controller.settings.mt_model) { _, _ in controller.scheduleSave() }

                                    Button("收费对比…") { showPricingSheet = true }
                                }
                            }
                            GridRow {
                                Text("源语言").foregroundStyle(.secondary)
                                Picker("", selection: $controller.settings.source_language) {
                                    ForEach(sourceLangs, id: \.self) { Text($0).tag($0) }
                                }
                                .labelsHidden()
                                .frame(width: 210)
                                .onChange(of: controller.settings.source_language) { _, _ in controller.scheduleSave() }

                                Text("目标语言").foregroundStyle(.secondary)
                                TextField("Chinese", text: $controller.settings.target_language)
                                    .textFieldStyle(.roundedBorder)
                                    .frame(width: 210)
                                    .onChange(of: controller.settings.target_language) { _, _ in controller.scheduleSave() }
                            }
                            GridRow {
                                Text("断句静音 (ms)").foregroundStyle(.secondary)
                                TextField("500", text: $controller.settings.gummy_max_end_silence)
                                    .textFieldStyle(.roundedBorder)
                                    .frame(width: 120)
                                    .onChange(of: controller.settings.gummy_max_end_silence) { _, _ in controller.scheduleSave() }

                                Text("服务地域").foregroundStyle(.secondary)
                                Picker("", selection: $controller.settings.aliyun_region) {
                                    ForEach(regions, id: \.self) { Text($0).tag($0) }
                                }
                                .labelsHidden()
                                .frame(width: 140)
                                .onChange(of: controller.settings.aliyun_region) { _, _ in controller.scheduleSave() }
                            }
                            GridRow {
                                Text("备用识别").foregroundStyle(.secondary)
                                Picker("", selection: Binding(
                                    get: { controller.settings.backupEngine },
                                    set: { controller.settings.backupEngine = $0
                                           controller.reconcileEngineSelection()
                                           controller.scheduleSave()
                                           controller.offerLocalModelIfNeeded() }
                                )) {
                                    Text("无").tag("")
                                    ForEach(controller.backupOptions(
                                        main: controller.settings.asr_engine), id: \.self) {
                                        Text(controller.engineLabel($0)).tag($0)
                                    }
                                }
                                .labelsHidden()
                                .frame(width: 210)
                                .disabled(controller.backupOptions(
                                    main: controller.settings.asr_engine).isEmpty)

                                Text(hotwordNote).font(.caption).foregroundStyle(.secondary)
                            }
                        }

                        if !controller.localEngineAvailable {
                            HStack(spacing: 6) {
                                Image(systemName: "exclamationmark.triangle.fill")
                                    .foregroundStyle(.orange)
                                Text(controller.localEngineReason).font(.caption)
                                    .foregroundStyle(.secondary)
                            }
                        }

                        if controller.localASRDownload.isDownloading
                            || controller.localASRDownload.isReady
                            || !controller.localASRDownload.message.isEmpty {
                            HStack(spacing: 8) {
                                if !controller.localEngineAvailable {
                            HStack(spacing: 6) {
                                Image(systemName: "exclamationmark.triangle.fill")
                                    .foregroundStyle(.orange)
                                Text(controller.localEngineReason).font(.caption)
                                    .foregroundStyle(.secondary)
                            }
                        }

                        if controller.localASRDownload.isDownloading {
                                    ProgressView(value: controller.localASRDownload.progress)
                                        .frame(width: 220)
                                } else if controller.localASRDownload.isReady {
                                    Image(systemName: "checkmark.circle.fill")
                                        .foregroundStyle(.green)
                                } else {
                                    Image(systemName: "exclamationmark.triangle.fill")
                                        .foregroundStyle(.orange)
                                }
                                Text(controller.localASRDownload.message)
                                    .font(.caption)
                                    .foregroundStyle(.secondary)
                                if !controller.localASRDownload.isDownloading,
                                   !controller.localASRDownload.isReady,
                                   controller.settings.asr_engine == ASREnginePairing.localEngine
                                       || controller.settings.backupEngine == ASREnginePairing.localEngine {
                                    Button("重试下载") {
                                        controller.offerLocalModelIfNeeded()
                                    }
                                    .controlSize(.small)
                                }
                            }
                        }

                        Divider()

                        LazyVGrid(columns: [GridItem(.flexible()), GridItem(.flexible()), GridItem(.flexible())], alignment: .leading, spacing: 8) {
                            Toggle("启用翻译", isOn: $controller.settings.translate_enabled)
                            Toggle("ASR 自动热备", isOn: $controller.settings.asr_backup)
                                .disabled(controller.backupOptions(
                                    main: controller.settings.asr_engine).isEmpty)
                                .help(controller.backupOptions(
                                    main: controller.settings.asr_engine).isEmpty
                                      ? "当前主引擎没有可用的备用引擎" : "")
                            // The capability matrix lives in session_config and is
                            // published through /api/schema; greying a control out
                            // is better than letting a tick silently do nothing.
                            Toggle("专名判定层（低虚警）", isOn: $controller.settings.core_name_decision)
                                .disabled(!controller.featureSupported("decision"))
                                .help(controller.featureHelp("decision"))
                            Toggle("分块即时上屏", isOn: $controller.settings.chunk_commit)
                                .disabled(!controller.featureSupported("chunk_commit"))
                                .help(controller.featureHelp("chunk_commit"))
                            Toggle("精确热词模式", isOn: $controller.settings.precision_hotwords)
                                .disabled(!controller.featureSupported("precision_hotwords"))
                                .help(controller.featureHelp("precision_hotwords"))
                            Toggle("扩展画面辅助", isOn: $controller.settings.visual_enabled)
                                .disabled(!controller.featureSupported("visual"))
                                .help(controller.featureHelp("visual"))
                        }
                        .onChange(of: controller.settings.translate_enabled) { _, _ in controller.scheduleSave() }
                        .onChange(of: controller.settings.asr_backup) { _, _ in controller.scheduleSave() }
                        .onChange(of: controller.settings.core_name_decision) { _, _ in controller.scheduleSave() }
                        .onChange(of: controller.settings.chunk_commit) { _, _ in controller.scheduleSave() }
                        .onChange(of: controller.settings.precision_hotwords) { _, _ in controller.scheduleSave() }
                        .onChange(of: controller.settings.visual_enabled) { _, _ in controller.scheduleSave() }
                    }
                }

                // Credentials Section
                sectionCard("阿里云百炼凭证（安全保存至 macOS 钥匙串）", icon: "key.fill") {
                    Grid(alignment: .leading, horizontalSpacing: 16, verticalSpacing: 10) {
                        GridRow {
                            Text("API Key").foregroundStyle(.secondary).frame(width: 100, alignment: .leading)
                            SecureField("sk-...", text: $controller.apiKey)
                                .textFieldStyle(.roundedBorder)
                                .onChange(of: controller.apiKey) { _, _ in controller.scheduleSave() }
                        }
                        GridRow {
                            Text("Workspace ID").foregroundStyle(.secondary)
                            TextField("ws-...（可选，工作空间级 Key 请填写）", text: $controller.settings.aliyun_workspace_id)
                                .textFieldStyle(.roundedBorder)
                                .onChange(of: controller.settings.aliyun_workspace_id) { _, _ in controller.scheduleSave() }
                        }
                    }
                }
            }
            .padding(20)
        }
    }
}

// MARK: - 3. Appearance & Live Preview

private struct AppearanceView: View {
    @EnvironmentObject var controller: BackendController

    private let overlayModes = ["直播透明窗口（免抠像）", "桌面透明悬浮窗"]
    private let fontOptions = ["苹方（推荐）", "冬青黑体", "黑体-简"]

    private var selectedPreset: MemberColorPreset {
        MemberColorPreset.all.first { $0.label == controller.settings.overlay_color } ?? MemberColorPreset.all[0]
    }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 18) {
                // Live Stage Preview
                livePreviewStage

                // Member Color Swatches
                sectionCard("主题配色（梦限大成员色 & 团色渐变）", icon: "paintpalette") {
                    HStack(spacing: 12) {
                        ForEach(MemberColorPreset.all) { preset in
                            let selected = controller.settings.overlay_color == preset.label
                            Button {
                                controller.settings.overlay_color = preset.label
                                controller.scheduleSave()
                            } label: {
                                VStack(spacing: 6) {
                                    ZStack {
                                        if preset.isGradient {
                                            Circle()
                                                .fill(LinearGradient(
                                                    colors: [Color(hexString: "#FF7788"), Color(hexString: "#0AAAF0")],
                                                    startPoint: .top, endPoint: .bottom
                                                ))
                                        } else {
                                            Circle().fill(preset.swiftColor)
                                        }
                                        Circle()
                                            .strokeBorder(selected ? Color.accentColor : Color.primary.opacity(0.25),
                                                          lineWidth: selected ? 3 : 1)
                                    }
                                    .frame(width: 30, height: 30)
                                    Text(preset.label.replacingOccurrences(of: "（白色）", with: "").replacingOccurrences(of: "（渐变）", with: ""))
                                        .font(.caption2.weight(selected ? .semibold : .regular))
                                        .foregroundStyle(selected ? .primary : .secondary)
                                }
                                .padding(.vertical, 6)
                                .padding(.horizontal, 8)
                                .background(
                                    RoundedRectangle(cornerRadius: 8)
                                        .fill(selected ? Color.accentColor.opacity(0.12) : .clear)
                                )
                            }
                            .buttonStyle(.plain)
                        }
                        Spacer()
                    }
                }

                // Typography & Layout
                sectionCard("窗口与排版（实时生效，无需重启同传）", icon: "textformat.size") {
                    VStack(alignment: .leading, spacing: 14) {
                        Grid(alignment: .leading, horizontalSpacing: 16, verticalSpacing: 10) {
                            GridRow {
                                Text("字幕模式").foregroundStyle(.secondary)
                                Picker("", selection: $controller.settings.overlay_mode) {
                                    ForEach(overlayModes, id: \.self) { Text($0).tag($0) }
                                }
                                .labelsHidden()
                                .frame(width: 210)
                                .onChange(of: controller.settings.overlay_mode) { _, _ in controller.scheduleSave() }

                                Text("字体").foregroundStyle(.secondary)
                                Picker("", selection: $controller.settings.overlay_font) {
                                    ForEach(fontOptions, id: \.self) { Text($0).tag($0) }
                                }
                                .labelsHidden()
                                .frame(width: 180)
                                .onChange(of: controller.settings.overlay_font) { _, _ in controller.scheduleSave() }
                            }
                            GridRow {
                                Text("字号 (\(controller.appearance.overlay_font_size) pt)").foregroundStyle(.secondary)
                                Slider(
                                    value: Binding(
                                        get: { Double(controller.appearance.overlay_font_size) },
                                        set: {
                                            let v = Int(round($0))
                                            controller.appearance.overlay_font_size = v
                                            controller.settings.overlay_font_size = "\(v)"
                                            controller.scheduleSave()
                                        }
                                    ),
                                    in: 15...72, step: 1
                                )
                                .frame(width: 210)

                                Text("停留时间 (\(controller.appearance.overlay_hold_seconds)s)").foregroundStyle(.secondary)
                                Slider(
                                    value: Binding(
                                        get: { Double(controller.appearance.overlay_hold_seconds) },
                                        set: {
                                            let v = Int(round($0))
                                            controller.appearance.overlay_hold_seconds = v
                                            controller.settings.overlay_hold_seconds = "\(v)"
                                            controller.scheduleSave()
                                        }
                                    ),
                                    in: 2...30, step: 1
                                )
                                .frame(width: 180)
                            }
                            GridRow {
                                Text("背景不透明度 (\(controller.appearance.caption_opacity)%)").foregroundStyle(.secondary)
                                Slider(
                                    value: Binding(
                                        get: { Double(controller.appearance.caption_opacity) },
                                        set: {
                                            controller.appearance.caption_opacity = Int(round($0))
                                            controller.scheduleSave()
                                        }
                                    ),
                                    in: 0...100, step: 2
                                )
                                .frame(width: 210)

                                Text("描边粗细 (\(controller.appearance.outline_percent)%)").foregroundStyle(.secondary)
                                Slider(
                                    value: Binding(
                                        get: { Double(controller.appearance.outline_percent) },
                                        set: {
                                            controller.appearance.outline_percent = Int(round($0))
                                            controller.scheduleSave()
                                        }
                                    ),
                                    in: 0...250, step: 5
                                )
                                .frame(width: 180)
                            }
                            GridRow {
                                Text("对齐与背景样式").foregroundStyle(.secondary)
                                HStack {
                                    Picker("", selection: $controller.appearance.caption_align) {
                                        Text("左").tag("left")
                                        Text("中").tag("center")
                                        Text("右").tag("right")
                                    }
                                    .pickerStyle(.segmented)
                                    .frame(width: 120)
                                    .onChange(of: controller.appearance.caption_align) { _, _ in controller.scheduleSave() }

                                    Picker("", selection: $controller.appearance.caption_presentation) {
                                        Text("卡片").tag("card")
                                        Text("逐行").tag("lines")
                                    }
                                    .pickerStyle(.segmented)
                                    .frame(width: 110)
                                    .onChange(of: controller.appearance.caption_presentation) { _, _ in controller.scheduleSave() }
                                }

                                Text("边角 / 背景色").foregroundStyle(.secondary)
                                HStack {
                                    Picker("", selection: $controller.appearance.caption_corners) {
                                        Text("圆角").tag("round")
                                        Text("直角").tag("square")
                                    }
                                    .pickerStyle(.segmented)
                                    .frame(width: 110)
                                    .onChange(of: controller.appearance.caption_corners) { _, _ in controller.scheduleSave() }

                                    ColorPicker("", selection: Binding(
                                        get: { Color(hexString: controller.appearance.caption_background) },
                                        set: {
                                            controller.appearance.caption_background = $0.toHexString()
                                            controller.scheduleSave()
                                        }
                                    ), supportsOpacity: false)
                                    .labelsHidden()
                                }
                            }
                            GridRow {
                                Text("窗口位置 (WxH+X+Y)").foregroundStyle(.secondary)
                                TextField("1350x260+45+620", text: $controller.settings.overlay_geometry)
                                    .textFieldStyle(.roundedBorder)
                                    .frame(width: 210)
                                    .onChange(of: controller.settings.overlay_geometry) { _, _ in controller.scheduleSave() }

                                Text("本地服务端口").foregroundStyle(.secondary)
                                TextField("8765", text: $controller.settings.port)
                                    .textFieldStyle(.roundedBorder)
                                    .frame(width: 100)
                                    .onChange(of: controller.settings.port) { _, _ in controller.scheduleSave() }
                            }
                        }

                        Divider()
                        HStack(spacing: 16) {
                            Toggle("启用桌面透明字幕窗", isOn: $controller.settings.overlay_enabled)
                                .onChange(of: controller.settings.overlay_enabled) { _, _ in controller.scheduleSave() }
                            Toggle("同时显示日文原文", isOn: $controller.settings.overlay_show_source)
                                .onChange(of: controller.settings.overlay_show_source) { _, _ in controller.scheduleSave() }
                            Spacer()
                            Button("恢复默认样式") { controller.resetAppearanceDefaults() }
                        }
                    }
                }
            }
            .padding(20)
        }
    }

    @ViewBuilder
    private func outlinedPreviewLine(
        _ text: String,
        fontSize: Double,
        isCurrent: Bool,
        outlineFactor: Double
    ) -> some View {
        let isLight = selectedPreset.hex == "#FFEE55" || selectedPreset.hex == "#FFBBCC"
        let isNormal = !selectedPreset.isGradient && selectedPreset.hex != "#FFFFFF" && !isLight
        let themeW = max(1.0, fontSize * 0.0526) * outlineFactor
        let rimW = max(0.5, fontSize * 0.0263) * outlineFactor
        let totalR = themeW + rimW
        let ringAngles: [Double] = [0, 30, 60, 90, 120, 150, 180, 210, 240, 270, 300, 330]
        let font = Font.system(size: fontSize, weight: isCurrent ? .bold : .regular)

        ZStack {
            if outlineFactor > 0 {
                ForEach(ringAngles, id: \.self) { deg in
                    let rad = deg * .pi / 180.0
                    Text(text)
                        .font(font)
                        .foregroundStyle(Color(hexString: "#08080C"))
                        .offset(x: cos(rad) * totalR, y: sin(rad) * totalR)
                }
                if isNormal {
                    ForEach(ringAngles, id: \.self) { deg in
                        let rad = deg * .pi / 180.0
                        Text(text)
                            .font(font)
                            .foregroundStyle(selectedPreset.swiftColor)
                            .offset(x: cos(rad) * themeW, y: sin(rad) * themeW)
                    }
                }
            }
            if selectedPreset.isGradient {
                Text(text)
                    .font(font)
                    .foregroundStyle(
                        LinearGradient(
                            colors: isCurrent
                                ? [Color(hexString: "#FF7788"), Color(hexString: "#BB7DA3"), Color(hexString: "#0AAAF0")]
                                : [Color(hexString: "#9E4A54"), Color(hexString: "#744D65"), Color(hexString: "#066995")],
                            startPoint: .top,
                            endPoint: .bottom
                        )
                    )
            } else {
                Text(text)
                    .font(font)
                    .foregroundStyle(
                        isLight
                            ? selectedPreset.swiftColor.opacity(isCurrent ? 1.0 : 0.62)
                            : Color.white.opacity(isCurrent ? 1.0 : 0.62)
                    )
            }
        }
        .shadow(color: .black.opacity(0.35), radius: 1, x: 2, y: 3)
    }

    private var livePreviewStage: some View {
        let align: HorizontalAlignment = controller.appearance.caption_align == "left" ? .leading
            : (controller.appearance.caption_align == "right" ? .trailing : .center)
        let textAlign: TextAlignment = controller.appearance.caption_align == "left" ? .leading
            : (controller.appearance.caption_align == "right" ? .trailing : .center)
        let previewFontSize = min(32.0, max(16.0, Double(controller.appearance.overlay_font_size) * 0.78))
        let bgOpacity = Double(controller.appearance.caption_opacity) / 100.0
        let corner: CGFloat = controller.appearance.caption_corners == "square" ? 0 : 12
        let outlineFactor = max(0.0, min(2.5, Double(controller.appearance.outline_percent) / 100.0))

        return ZStack {
            // Subtle studio checkerboard backdrop to visualize alpha transparency
            RoundedRectangle(cornerRadius: 14, style: .continuous)
                .fill(
                    LinearGradient(
                        colors: [Color(hexString: "#1E2230"), Color(hexString: "#121520")],
                        startPoint: .topLeading,
                        endPoint: .bottomTrailing
                    )
                )
            VStack(alignment: align, spacing: 6) {
                if controller.settings.overlay_show_source {
                    Text("仲町あられ「みんな、今日もゆめみたの配信ありがとう！」")
                        .font(.system(size: previewFontSize * 0.62))
                        .foregroundStyle(Color(white: 0.82))
                        .shadow(color: .black.opacity(0.85), radius: 2, x: 0, y: 1)
                }
                outlinedPreviewLine(
                    "上一句历史字幕会柔和压暗，方便区分最新内容",
                    fontSize: max(14.0, previewFontSize * 0.92),
                    isCurrent: false,
                    outlineFactor: outlineFactor
                )
                outlinedPreviewLine(
                    "仲町阿拉蕾「大家今天也谢谢来看梦限大的直播！」",
                    fontSize: previewFontSize,
                    isCurrent: true,
                    outlineFactor: outlineFactor
                )
            }
            .multilineTextAlignment(textAlign)
            .padding(.horizontal, 18)
            .padding(.vertical, 12)
            .background(
                RoundedRectangle(cornerRadius: corner, style: .continuous)
                    .fill(Color(hexString: controller.appearance.caption_background).opacity(bgOpacity))
            )
            .padding(20)
        }
        .frame(height: 164)
        .overlay(alignment: .topLeading) {
            Text("实时外观预览（Alpha 背景不透明度 \(controller.appearance.caption_opacity)%）")
                .font(.caption2)
                .foregroundStyle(.white.opacity(0.65))
                .padding(.horizontal, 10)
                .padding(.vertical, 5)
        }
    }
}

// MARK: - 4. Hotwords

private struct HotwordsView: View {
    @EnvironmentObject var controller: BackendController
    @State private var selectedSection = "hotwords"

    private let sections: [(String, String, String)] = [
        ("hotwords", "热词（识别+翻译）", "同时进入 ASR 词表和翻译术语表；格式：原文 => 译文"),
        ("aliases", "别名（只改译文）", "仅翻译阶段替换，不送 ASR；适合 ASR 常见误写。格式：原文 => 译文"),
        ("asr", "仅识别", "只进 ASR 词表，不强制翻译；每行一个原文"),
        ("asr-warm", "弱提示", "低权重识别提示；每行一个原文"),
        ("forbidden", "禁转改写", "译文出现左边写法就改成右边；格式：错写 => 正确写法"),
    ]

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            sectionCard("内置热词分组（梦限大 / BanG Dream!）", icon: "checkmark.seal") {
                VStack(alignment: .leading, spacing: 10) {
                    HStack(spacing: 20) {
                        Toggle("梦限大通用（本团成员/团名/高频词）", isOn: $controller.settings.hotword_mewtype)
                        Toggle("邦多利其他（MyGO/Mujica/关联团）", isOn: $controller.settings.hotword_bangdream)
                        Toggle("更远关系（家人/梗）", isOn: $controller.settings.hotword_family)
                    }
                    .onChange(of: controller.settings.hotword_mewtype) { _, _ in controller.scheduleSave() }
                    .onChange(of: controller.settings.hotword_bangdream) { _, _ in controller.scheduleSave() }
                    .onChange(of: controller.settings.hotword_family) { _, _ in controller.scheduleSave() }

                    HStack(spacing: 8) {
                        Text("外部词表").foregroundStyle(.secondary)
                        TextField("留空则使用上方内置分组", text: $controller.settings.hotwords)
                            .textFieldStyle(.roundedBorder)
                            .onChange(of: controller.settings.hotwords) { _, _ in controller.scheduleSave() }
                        Button("选择文件…") { controller.chooseExternalHotwordsFile() }
                        Button("清除") {
                            controller.settings.hotwords = ""
                            controller.scheduleSave()
                            controller.loadHotwordEditorContent()
                        }
                    }
                }
            }

            // 5-Tab Editor
            VStack(alignment: .leading, spacing: 8) {
                HStack {
                    Picker("", selection: $selectedSection) {
                        ForEach(sections, id: \.0) { sec in
                            Text(sec.1).tag(sec.0)
                        }
                    }
                    .pickerStyle(.segmented)
                    .labelsHidden()
                }
                if let desc = sections.first(where: { $0.0 == selectedSection })?.2 {
                    Text(desc)
                        .font(.caption)
                        .foregroundStyle(.secondary)
                }

                TextEditor(text: Binding(
                    get: { controller.hotwordSections[selectedSection] ?? "" },
                    set: { controller.hotwordSections[selectedSection] = $0 }
                ))
                .font(.system(.body, design: .monospaced))
                .padding(6)
                .background(
                    RoundedRectangle(cornerRadius: 8)
                        .fill(Color(nsColor: .textBackgroundColor))
                        .overlay(RoundedRectangle(cornerRadius: 8).strokeBorder(Color.primary.opacity(0.1)))
                )

                HStack {
                    Text("当前来源：\(controller.hotwordEditorSource)")
                        .font(.caption2)
                        .foregroundStyle(.secondary)
                        .lineLimit(1)
                    Spacer()
                    Button("重新加载") { controller.loadHotwordEditorContent() }
                    Button("保存为个人词表") { controller.saveCustomHotwords() }
                        .buttonStyle(.borderedProminent)
                        .disabled(controller.isRunning)
                }
            }
            .frame(maxHeight: .infinity)
        }
        .padding(20)
    }
}

// MARK: - 5. Logs

private struct LogsView: View {
    @EnvironmentObject var controller: BackendController
    @State private var filterText = ""

    private var filteredLogs: [LogEntry] {
        let q = filterText.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        if q.isEmpty { return controller.logs }
        return controller.logs.filter { $0.message.lowercased().contains(q) }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack(spacing: 10) {
                TextField("过滤日志关键字…", text: $filterText)
                    .textFieldStyle(.roundedBorder)
                    .frame(maxWidth: 280)
                Spacer()
                Button("工作目录…") { controller.chooseWorkDir() }
                Button("打开运行目录") { controller.openRuntimeFolder() }
                Button("复制全部") {
                    let all = controller.logs.map { "[\($0.timestamp)] \($0.message)" }.joined(separator: "\n")
                    NSPasteboard.general.clearContents()
                    NSPasteboard.general.setString(all, forType: .string)
                }
                Button("清空") { controller.logs.removeAll() }
            }

            List(filteredLogs) { entry in
                HStack(alignment: .top, spacing: 8) {
                    Text(entry.timestamp)
                        .font(.system(size: 11, design: .monospaced))
                        .foregroundStyle(.secondary)
                    Text(entry.message)
                        .font(.system(size: 12, design: .monospaced))
                        .foregroundStyle(
                            entry.level == .error ? .red : (entry.level == .warning ? .orange : .primary)
                        )
                        .textSelection(.enabled)
                }
            }
            .listStyle(.inset(alternatesRowBackgrounds: true))
            .clipShape(RoundedRectangle(cornerRadius: 8))

            Text("工作目录：\(controller.activeWorkDir.path)")
                .font(.caption2)
                .foregroundStyle(.secondary)
        }
        .padding(20)
    }
}

// MARK: - Sheets: Single App Picker & Pricing Comparison

private struct AppPickerSheet: View {
    @EnvironmentObject var controller: BackendController
    @Binding var isPresented: Bool
    @State private var selectedID: String?

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack {
                VStack(alignment: .leading, spacing: 2) {
                    Text("选择要单独采集音频的应用")
                        .font(.headline)
                    Text("基于 macOS CoreAudio Process Tap，正在播放音频的应用优先排在顶部。")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                }
                Spacer()
                Button("刷新") { controller.refreshRunningApps() }
            }

            List(controller.runningApps, selection: $selectedID) { app in
                HStack {
                    Image(systemName: app.isPlaying ? "speaker.wave.2.fill" : "app.fill")
                        .foregroundStyle(app.isPlaying ? .green : .secondary)
                    VStack(alignment: .leading, spacing: 2) {
                        Text(app.name).font(.body.weight(.medium))
                        Text(app.title.isEmpty ? "PID \(app.pid)" : "\(app.title) · PID \(app.pid)")
                            .font(.caption)
                            .foregroundStyle(.secondary)
                    }
                    Spacer()
                    if app.isPlaying {
                        Text("播放中")
                            .font(.caption2.weight(.semibold))
                            .padding(.horizontal, 6)
                            .padding(.vertical, 2)
                            .background(Capsule().fill(Color.green.opacity(0.18)))
                            .foregroundStyle(.green)
                    }
                }
                .tag(app.id)
                .contentShape(Rectangle())
                .onTapGesture(count: 2) {
                    controller.selectApplication(app)
                    isPresented = false
                }
            }
            .listStyle(.inset(alternatesRowBackgrounds: true))
            .frame(minHeight: 300)

            HStack {
                Spacer()
                Button("取消") { isPresented = false }
                Button("选择该应用") {
                    if let app = controller.runningApps.first(where: { $0.id == selectedID }) {
                        controller.selectApplication(app)
                        isPresented = false
                    }
                }
                .buttonStyle(.borderedProminent)
                .disabled(selectedID == nil)
            }
        }
        .padding(18)
        .frame(width: 560, height: 440)
    }
}

private struct PricingComparisonSheet: View {
    @EnvironmentObject var controller: BackendController
    @Binding var isPresented: Bool
    @State private var selectedRowID: String? = "qwen3.8-max"

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text("翻译模型收费对比 · 阿里云百炼北京")
                .font(.headline)
            Text("按 887 秒统一参考样本（9,390 输入 / 2,008 输出 Token）估算每小时费用（元/小时）。")
                .font(.caption)
                .foregroundStyle(.secondary)

            Table(MTPriceRow.all, selection: $selectedRowID) {
                TableColumn("翻译模型") { Text($0.label) }
                TableColumn("输入(元/M)") { Text(String(format: "%.2f", $0.inputPrice)).monospacedDigit() }.width(85)
                TableColumn("输出(元/M)") { Text(String(format: "%.2f", $0.outputPrice)).monospacedDigit() }.width(85)
                TableColumn("翻译/小时") { Text(String(format: "¥%.3f", $0.translationPerHour)).monospacedDigit() }.width(95)
                TableColumn("Qwen3.1 ASR+翻译/h") { Text(String(format: "¥%.3f", $0.totalQwen31PerHour)).monospacedDigit() }.width(145)
            }
            .frame(minHeight: 240)
            Text("识别引擎费用：Qwen3.1 ASR（流式）约 ¥0.273/小时（6/4.5 元/M Token）；本地识别（离线）¥0.000/小时。")
                .font(.caption)
                .foregroundStyle(.secondary)

            HStack {
                Button("打开阿里云官方价格页") {
                    if let url = URL(string: "https://help.aliyun.com/zh/model-studio/model-pricing") {
                        NSWorkspace.shared.open(url)
                    }
                }
                Spacer()
                Button("关闭") { isPresented = false }
                Button("使用选中模型") {
                    if let row = MTPriceRow.all.first(where: { $0.id == selectedRowID }) {
                        controller.settings.mt_model = row.model
                        controller.scheduleSave()
                        controller.appendLog("已切换翻译模型为：\(row.model)")
                        isPresented = false
                    }
                }
                .buttonStyle(.borderedProminent)
                .disabled(controller.isRunning || selectedRowID == nil)
            }
        }
        .padding(18)
        .frame(width: 760, height: 390)
    }
}

// MARK: - Shared Section Card

private func sectionCard<Content: View>(_ title: String, icon: String, @ViewBuilder content: () -> Content) -> some View {
    VStack(alignment: .leading, spacing: 12) {
        Label(title, systemImage: icon)
            .font(.headline)
        content()
    }
    .padding(16)
    .frame(maxWidth: .infinity, alignment: .leading)
    .background(
        RoundedRectangle(cornerRadius: 12, style: .continuous)
            .fill(Color(nsColor: .controlBackgroundColor))
            .overlay(
                RoundedRectangle(cornerRadius: 12, style: .continuous)
                    .strokeBorder(Color.primary.opacity(0.08))
            )
    )
}
