import Foundation
import SwiftUI

enum NavTab: String, CaseIterable, Identifiable {
    case live = "直播控制"
    case audio = "音频与引擎"
    case appearance = "字幕外观"
    case hotwords = "热词词库"
    case logs = "运行日志"

    var id: String { rawValue }
    var icon: String {
        switch self {
        case .live: return "waveform.badge.mic"
        case .audio: return "slider.horizontal.3"
        case .appearance: return "captions.bubble"
        case .hotwords: return "text.book.closed"
        case .logs: return "terminal"
        }
    }
}

struct MemberColorPreset: Identifiable, Hashable {
    let id: String
    let label: String
    let hex: String
    let isGradient: Bool
    let role: String

    var swiftColor: Color {
        Color(hexString: hex)
    }

    static let all: [MemberColorPreset] = [
        MemberColorPreset(id: "default", label: "默认（白色）", hex: "#FFFFFF", isGradient: false, role: "通用"),
        MemberColorPreset(id: "arale", label: "阿拉蕾", hex: "#FFEE55", isGradient: false, role: "仲町あられ"),
        MemberColorPreset(id: "miyako", label: "藤都子", hex: "#9977CC", isGradient: false, role: "藤都子"),
        MemberColorPreset(id: "nonoka", label: "野乃花", hex: "#FFBBCC", isGradient: false, role: "宮永ののか"),
        MemberColorPreset(id: "yuno", label: "由乃", hex: "#EE5577", isGradient: false, role: "千石ユノ"),
        MemberColorPreset(id: "ritsu", label: "律", hex: "#4477CC", isGradient: false, role: "峰月律"),
        MemberColorPreset(id: "gradient", label: "梦限大（渐变）", hex: "#FF7788", isGradient: true, role: "团色"),
    ]
}

struct MTPriceRow: Identifiable {
    let id: String
    let model: String
    let label: String
    let inputPrice: Double
    let outputPrice: Double
    let inputTokens: Double = 9390
    let outputTokens: Double = 2008

    var translationPerHour: Double {
        (inputTokens * inputPrice + outputTokens * outputPrice) / 1_000_000.0 * 3600.0 / 887.0
    }
    var totalParaformerPerHour: Double { translationPerHour + 0.864 }
    var totalQwen31PerHour: Double { translationPerHour + 0.273 }

    static let all: [MTPriceRow] = [
        MTPriceRow(id: "qwen-mt-lite", model: "qwen-mt-lite", label: "qwen-mt-lite", inputPrice: 0.60, outputPrice: 1.60),
        MTPriceRow(id: "qwen-mt-flash", model: "qwen-mt-flash", label: "qwen-mt-flash", inputPrice: 0.70, outputPrice: 1.95),
        MTPriceRow(id: "qwen-mt-plus", model: "qwen-mt-plus", label: "qwen-mt-plus", inputPrice: 1.80, outputPrice: 5.40),
        MTPriceRow(id: "qwen3.8-flash", model: "qwen3.8-flash", label: "qwen3.8-flash", inputPrice: 0.80, outputPrice: 2.70),
        MTPriceRow(id: "qwen3.8-max", model: "qwen3.8-max", label: "qwen3.8-max", inputPrice: 12.00, outputPrice: 36.00),
        MTPriceRow(id: "deepseek-busy", model: "deepseek-v4.1-flash-1017", label: "deepseek-v4.1-flash-1017（忙时）", inputPrice: 2.00, outputPrice: 8.00),
        MTPriceRow(id: "deepseek-idle", model: "deepseek-v4.1-flash-1017", label: "deepseek-v4.1-flash-1017（闲时）", inputPrice: 1.00, outputPrice: 4.00),
    ]
}

struct RunningAudioApp: Identifiable, Hashable {
    var id: String { "\(pid):\(created)" }
    let pid: String
    let created: String
    let name: String
    let title: String

    var displayLabel: String { "应用音频 · \(name) (PID \(pid))" }
    var rawDeviceSpec: String { "应用音频 [\(pid):\(created)] \(name)" }
    var isPlaying: Bool { title.contains("🔊") || title.contains("正在播放") }
}

struct LiveSubtitleEvent: Identifiable, Decodable {
    let id: String
    let source: String
    let translated: String
    let finalFlag: Bool

    enum CodingKeys: String, CodingKey {
        case id, key, source, translated, text, final
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        let k = (try? c.decode(String.self, forKey: .id))
            ?? (try? c.decode(String.self, forKey: .key))
            ?? UUID().uuidString
        self.id = k
        self.source = (try? c.decode(String.self, forKey: .source)) ?? ""
        self.translated = (try? c.decode(String.self, forKey: .translated))
            ?? (try? c.decode(String.self, forKey: .text))
            ?? ""
        self.finalFlag = (try? c.decode(Bool.self, forKey: .final)) ?? false
    }
}

struct EventsResponse: Decodable {
    let status: String?
    let events: [LiveSubtitleEvent]?
}

struct LogEntry: Identifiable {
    let id = UUID()
    let timestamp: String
    let message: String
    let level: Level

    enum Level {
        case info, warning, error
    }
}

struct AppSettings: Codable {
    var settings_version: Int = 6
    var audio_device: String = "默认电脑声音 (macOS 系统音频)"
    var source_language: String = "ja"
    var target_language: String = "Chinese"
    var asr_engine: String = "qwen3.1-audio"
    //: Backup ASR engine id ("paraformer-mt" / "local-asr" / "" = none).
    //: Optional on purpose: the synthesised decoder only uses decodeIfPresent
    //: for optionals, so a settings.json written before this field existed
    //: still decodes instead of failing and silently resetting every other
    //: preference. Use `backupEngine` for a non-optional view.
    var asr_backup_engine: String? = nil
    var mt_model: String = "qwen3.8-max"
    var aliyun_workspace_id: String = ""
    var aliyun_region: String = "beijing"
    var gummy_max_end_silence: String = "500"
    var chunk_seconds: String = "1"
    var overlay_geometry: String = "1080x260+180+620"
    var overlay_font_size: String = "32"
    var overlay_hold_seconds: String = "8"
    var port: String = "8765"
    var overlay_mode: String = "直播透明窗口（免抠像）"
    var overlay_font: String = "苹方（推荐）"
    var overlay_color: String = "默认（白色）"
    var work_dir: String = ""
    var hotwords: String = ""

    var overlay_enabled: Bool = true
    var overlay_show_source: Bool = false
    var record_screen: Bool = false
    var translate_enabled: Bool = true
    var visual_enabled: Bool = false
    var asr_backup: Bool = true
    var core_name_decision: Bool = true
    var chunk_commit: Bool = true
    var precision_hotwords: Bool = true
    var hotword_mewtype: Bool = true
    var hotword_bangdream: Bool = false
    var hotword_family: Bool = false

    var api_key_dpapi: String = ""
}

extension AppSettings {
    /// Non-optional view of the backup engine, defaulting to Paraformer.
    /// Computed on purpose: synthesised Codable ignores computed properties, so
    /// this never adds a second key to the saved file.
    var backupEngine: String {
        get { asr_backup_engine ?? ASREnginePairing.defaultBackup }
        set { asr_backup_engine = newValue }
    }
}

struct SubtitleAppearanceSettings: Codable, Equatable {
    var caption_background: String = "#1A1A1E"
    var caption_align: String = "center"
    var caption_opacity: Int = 0
    var caption_spacing: Int = 0
    var caption_width: Int = 100
    var caption_corners: String = "round"
    var caption_presentation: String = "card"
    var caption_ink: String = ""
    var outline_color: String = ""
    var outline_percent: Int = 100
    var overlay_font_size: Int = 32
    var overlay_hold_seconds: Int = 8
    var overlay_show_source: Bool = false
    var overlay_color: String = "#FFFFFF"
    var overlay_style: String = "solid"
    var overlay_font: String = "PingFang SC"
}

extension Color {
    init(hexString: String) {
        let trimmed = hexString.trimmingCharacters(in: .whitespacesAndNewlines)
        let raw = trimmed.hasPrefix("#") ? String(trimmed.dropFirst()) : trimmed
        var val: UInt64 = 0xFFFFFF
        if raw.count == 6, let parsed = UInt64(raw, radix: 16) {
            val = parsed
        }
        let r = Double((val >> 16) & 0xFF) / 255.0
        let g = Double((val >> 8) & 0xFF) / 255.0
        let b = Double(val & 0xFF) / 255.0
        self.init(red: r, green: g, blue: b)
    }

    func toHexString() -> String {
        guard let ns = NSColor(self).usingColorSpace(.deviceRGB) else { return "#FFFFFF" }
        let r = Int(round(max(0, min(1, ns.redComponent)) * 255))
        let g = Int(round(max(0, min(1, ns.greenComponent)) * 255))
        let b = Int(round(max(0, min(1, ns.blueComponent)) * 255))
        return String(format: "#%02X%02X%02X", r, g, b)
    }
}

// MARK: - ASR engine pairing

/// Main/backup engine rules, mirroring `engine_pairing.py` so the macOS app and
/// the Python launcher cannot disagree about a legal pairing.
enum ASREnginePairing {
    static let localEngine = "local-asr"
    static let defaultBackup = "paraformer-mt"
    /// Engines a stall can hand over to (`asr_fallback` implements both: the
    /// public Paraformer worker, and the local recogniser that keeps working
    /// when the cloud itself is unreachable). Paraformer stays first because it
    /// is the default backup.
    static let backupCapable = ["paraformer-mt", localEngine]
    /// Engines that accept an ASR-stage hotword vocabulary.
    static let asrHotwordEngines: Set<String> = ["paraformer-mt", "qwen3.1-audio", "gummy"]

    static let mainChoices = ["qwen3.1-audio", "paraformer-mt", "gummy", localEngine]

    static func label(_ engine: String) -> String {
        switch engine {
        case localEngine: return "本地识别（离线 / 无热词）"
        case "qwen3.1-audio": return "Qwen3.1"
        case "paraformer-mt": return "Paraformer"
        case "gummy": return "Gummy"
        default: return engine.isEmpty ? "无" : engine
        }
    }

    /// Main and backup are mutually exclusive, and the local engine never takes
    /// both slots: with a local main there is nothing legal left to hand over to.
    static func backupOptions(main: String) -> [String] {
        if main == localEngine { return [] }
        return backupCapable.filter { $0 != main }
    }

    static func reconcile(main: String, desired: String) -> String {
        let options = backupOptions(main: main)
        return options.contains(desired) ? desired : (options.first ?? "")
    }

    static func hotwordsSupported(_ engine: String) -> Bool {
        asrHotwordEngines.contains(engine)
    }
}

/// Local recogniser model download state for the confirmation/progress UI.
struct LocalASRDownloadState {
    var isPresented = false
    var isDownloading = false
    var progress: Double = 0
    var message = ""
    var isReady = false
}
