import AppKit
import AudioToolbox
import CoreAudio
import Darwin
import Foundation

// MARK: - Process enumeration & metadata helpers

private func processStartTimeMicros(pid: pid_t) -> UInt64 {
    var mib: [Int32] = [CTL_KERN, KERN_PROC, KERN_PROC_PID, pid]
    var info = kinfo_proc()
    var size = MemoryLayout<kinfo_proc>.stride
    let rc = sysctl(&mib, UInt32(mib.count), &info, &size, nil, 0)
    guard rc == 0, size > 0 else { return 0 }
    let tv = info.kp_proc.p_starttime
    let sec = UInt64(max(0, tv.tv_sec))
    let usec = UInt64(max(0, tv.tv_usec))
    return sec &* 1_000_000 &+ usec
}

private func processExecutablePath(pid: pid_t) -> String {
    var buf = [CChar](repeating: 0, count: Int(MAXPATHLEN) * 4)
    let len = proc_pidpath(pid, &buf, UInt32(buf.count))
    guard len > 0 else { return "" }
    return String(cString: buf)
}

private func processParentPID(pid: pid_t) -> pid_t {
    var info = proc_bsdinfo()
    let expected = Int32(MemoryLayout<proc_bsdinfo>.stride)
    let rc = proc_pidinfo(pid, PROC_PIDTBSDINFO, 0, &info, expected)
    guard rc == expected else { return -1 }
    return pid_t(info.pbi_ppid)
}

private func allSystemPIDs() -> [pid_t] {
    let estimated = proc_listallpids(nil, 0)
    guard estimated > 0 else { return [] }
    let capacity = Int(estimated) + 256
    var pids = [pid_t](repeating: 0, count: capacity)
    let bytes = proc_listallpids(&pids, Int32(capacity * MemoryLayout<pid_t>.stride))
    guard bytes > 0 else { return [] }
    let count = Int(bytes) / MemoryLayout<pid_t>.stride
    return Array(pids.prefix(count)).filter { $0 > 0 }
}

private func appBundleRoot(fromExecutablePath path: String) -> String? {
    guard !path.isEmpty else { return nil }
    // Walk to outermost .app bundle (e.g. Chrome Helper inside Google Chrome.app/Contents/Frameworks/...)
    let parts = path.split(separator: "/", omittingEmptySubsequences: true)
    var built = ""
    for part in parts {
        built += "/" + part
        if part.hasSuffix(".app") {
            return built
        }
    }
    return nil
}

private func audioProcessObjectList() -> [AudioObjectID] {
    var address = AudioObjectPropertyAddress(
        mSelector: kAudioHardwarePropertyProcessObjectList,
        mScope: kAudioObjectPropertyScopeGlobal,
        mElement: kAudioObjectPropertyElementMain
    )
    var dataSize: UInt32 = 0
    guard AudioObjectGetPropertyDataSize(
        AudioObjectID(kAudioObjectSystemObject), &address, 0, nil, &dataSize
    ) == noErr, dataSize > 0 else {
        return []
    }
    let count = Int(dataSize) / MemoryLayout<AudioObjectID>.size
    var ids = [AudioObjectID](repeating: 0, count: count)
    guard AudioObjectGetPropertyData(
        AudioObjectID(kAudioObjectSystemObject), &address, 0, nil, &dataSize, &ids
    ) == noErr else {
        return []
    }
    return ids
}

private func pidForAudioProcessObject(_ obj: AudioObjectID) -> pid_t? {
    var address = AudioObjectPropertyAddress(
        mSelector: kAudioProcessPropertyPID,
        mScope: kAudioObjectPropertyScopeGlobal,
        mElement: kAudioObjectPropertyElementMain
    )
    var pid: pid_t = 0
    var size = UInt32(MemoryLayout<pid_t>.size)
    guard AudioObjectGetPropertyData(obj, &address, 0, nil, &size, &pid) == noErr else {
        return nil
    }
    return pid
}

private func isAudioProcessRunningOutput(_ obj: AudioObjectID) -> Bool {
    var address = AudioObjectPropertyAddress(
        mSelector: kAudioProcessPropertyIsRunningOutput,
        mScope: kAudioObjectPropertyScopeGlobal,
        mElement: kAudioObjectPropertyElementMain
    )
    var running: UInt32 = 0
    var size = UInt32(MemoryLayout<UInt32>.size)
    guard AudioObjectGetPropertyData(obj, &address, 0, nil, &size, &running) == noErr else {
        return false
    }
    return running != 0
}

private func bundleIDForAudioProcessObject(_ obj: AudioObjectID) -> String {
    var address = AudioObjectPropertyAddress(
        mSelector: kAudioProcessPropertyBundleID,
        mScope: kAudioObjectPropertyScopeGlobal,
        mElement: kAudioObjectPropertyElementMain
    )
    var value: Unmanaged<CFString>?
    var size = UInt32(MemoryLayout<Unmanaged<CFString>?>.size)
    guard AudioObjectGetPropertyData(obj, &address, 0, nil, &size, &value) == noErr,
          let cf = value?.takeRetainedValue() else {
        return ""
    }
    return cf as String
}

private func translatePIDToAudioObject(_ pid: pid_t) -> AudioObjectID? {
    var address = AudioObjectPropertyAddress(
        mSelector: kAudioHardwarePropertyTranslatePIDToProcessObject,
        mScope: kAudioObjectPropertyScopeGlobal,
        mElement: kAudioObjectPropertyElementMain
    )
    var targetPID = pid
    var obj: AudioObjectID = kAudioObjectUnknown
    var size = UInt32(MemoryLayout<AudioObjectID>.size)
    let status = AudioObjectGetPropertyData(
        AudioObjectID(kAudioObjectSystemObject),
        &address,
        UInt32(MemoryLayout<pid_t>.size),
        &targetPID,
        &size,
        &obj
    )
    guard status == noErr, obj != kAudioObjectUnknown else { return nil }
    return obj
}

private func sanitizeTabField(_ text: String) -> String {
    text
        .replacingOccurrences(of: "\t", with: " ")
        .replacingOccurrences(of: "\r", with: " ")
        .replacingOccurrences(of: "\n", with: " ")
        .trimmingCharacters(in: .whitespacesAndNewlines)
}

private func windowTitlesByPID() -> [pid_t: String] {
    var titles: [pid_t: String] = [:]
    guard let infoList = CGWindowListCopyWindowInfo(
        [.optionOnScreenOnly, .excludeDesktopElements], kCGNullWindowID
    ) as? [[String: Any]] else {
        return titles
    }
    for entry in infoList {
        guard let pidNum = entry[kCGWindowOwnerPID as String] as? Int32 else { continue }
        let layer = (entry[kCGWindowLayer as String] as? Int) ?? 0
        if layer != 0 { continue }
        let title = sanitizeTabField((entry[kCGWindowName as String] as? String) ?? "")
        if !title.isEmpty && titles[pidNum] == nil {
            titles[pidNum] = title
        }
    }
    return titles
}

private func collectDescendantPIDs(rootPID: pid_t) -> Set<pid_t> {
    let all = allSystemPIDs()
    var children: [pid_t: [pid_t]] = [:]
    for p in all {
        let pp = processParentPID(pid: p)
        if pp > 0 {
            children[pp, default: []].append(p)
        }
    }
    var visited: Set<pid_t> = [rootPID]
    var queue: [pid_t] = [rootPID]
    while let cur = queue.first {
        queue.removeFirst()
        for child in children[cur] ?? [] {
            if visited.insert(child).inserted {
                queue.append(child)
            }
        }
    }
    return visited
}

private func resolveAudioObjectIDs(forTargetPID targetPID: pid_t) -> [AudioObjectID] {
    let descendants = collectDescendantPIDs(rootPID: targetPID)
    let targetExec = processExecutablePath(pid: targetPID)
    let targetBundleRoot = appBundleRoot(fromExecutablePath: targetExec)
    let targetApp = NSRunningApplication(processIdentifier: targetPID)
    let targetBundleID = targetApp?.bundleIdentifier ?? ""

    var objects = Set<AudioObjectID>()
    for obj in audioProcessObjectList() {
        guard let pid = pidForAudioProcessObject(obj) else { continue }
        if descendants.contains(pid) {
            objects.insert(obj)
            continue
        }
        if let root = targetBundleRoot {
            let pExec = processExecutablePath(pid: pid)
            if pExec.hasPrefix(root + "/") {
                objects.insert(obj)
                continue
            }
        }
        if !targetBundleID.isEmpty {
            let bid = bundleIDForAudioProcessObject(obj)
            if bid == targetBundleID || bid.hasPrefix(targetBundleID + ".") {
                objects.insert(obj)
                continue
            }
        }
    }
    if objects.isEmpty, let direct = translatePIDToAudioObject(targetPID) {
        objects.insert(direct)
    }
    return Array(objects).sorted()
}

private func listApplications() -> Int32 {
    let selfPID = ProcessInfo.processInfo.processIdentifier
    let audioObjs = audioProcessObjectList()
    var activeOutputRoots = Set<String>()
    var activeOutputPIDs = Set<pid_t>()
    var audioPIDs = Set<pid_t>()

    for obj in audioObjs {
        guard let pid = pidForAudioProcessObject(obj) else { continue }
        audioPIDs.insert(pid)
        if isAudioProcessRunningOutput(obj) {
            activeOutputPIDs.insert(pid)
            if let root = appBundleRoot(fromExecutablePath: processExecutablePath(pid: pid)) {
                activeOutputRoots.insert(root)
            }
        }
    }

    let titles = windowTitlesByPID()
    struct Row {
        let pid: pid_t
        let created: UInt64
        let name: String
        let title: String
        let playing: Bool
    }
    var rows: [Row] = []
    var seenPIDs = Set<pid_t>()

    for app in NSWorkspace.shared.runningApplications {
        let pid = app.processIdentifier
        guard pid > 0, pid != selfPID, !app.isTerminated else { continue }
        guard app.activationPolicy == .regular || activeOutputPIDs.contains(pid) else { continue }
        if !seenPIDs.insert(pid).inserted { continue }

        let execPath = processExecutablePath(pid: pid)
        let bundleRoot = appBundleRoot(fromExecutablePath: execPath)
        let rawName = app.localizedName
            ?? app.executableURL?.lastPathComponent
            ?? URL(fileURLWithPath: execPath).lastPathComponent
        let name = sanitizeTabField(rawName.isEmpty ? "PID \(pid)" : rawName)
        let playing = activeOutputPIDs.contains(pid)
            || (bundleRoot != nil && activeOutputRoots.contains(bundleRoot!))

        var title = titles[pid] ?? ""
        if title.isEmpty {
            title = playing ? "正在播放音频" : (app.bundleIdentifier ?? "")
        } else if playing {
            title = "🔊 " + title
        }
        let created = processStartTimeMicros(pid: pid)
        rows.append(Row(pid: pid, created: created, name: name, title: sanitizeTabField(title), playing: playing))
    }

    rows.sort { a, b in
        if a.playing != b.playing { return a.playing && !b.playing }
        return a.name.localizedCaseInsensitiveCompare(b.name) == .orderedAscending
    }

    for row in rows {
        let line = "\(row.pid)\t\(row.created)\t\(row.name)\t\(row.title)\n"
        if let data = line.data(using: .utf8) {
            FileHandle.standardOutput.write(data)
        }
    }
    return 0
}

// MARK: - Lock-protected PCM ring & 16 kHz s16le resampler

private final class PCMResampleQueue {
    private let lock = NSLock()
    private var samples: [Float] = []
    private var readIndex: Int = 0
    private var lastSampleRate: Double = 48000.0
    private var lastAudioNanos: UInt64 = 0
    private var sourcePos: Double = 0.0
    private var prevSample: Float = 0.0
    private var hasPrev: Bool = false

    func pushMonoFloat(_ input: [Float], sampleRate: Double) {
        guard !input.isEmpty, sampleRate > 0 else { return }
        let now = DispatchTime.now().uptimeNanoseconds
        lock.lock()
        lastSampleRate = sampleRate
        lastAudioNanos = now
        if readIndex > 65536 && readIndex * 2 >= samples.count {
            samples.removeFirst(readIndex)
            readIndex = 0
        }
        // Cap queue at ~4 seconds of audio to stay real-time under backpressure.
        let maxBuffered = Int(sampleRate * 4.0)
        if samples.count - readIndex > maxBuffered {
            let drop = (samples.count - readIndex) - maxBuffered
            readIndex += drop
        }
        samples.append(contentsOf: input)
        lock.unlock()
    }

    func drainPCM16k(targetRate: Double = 16000.0) -> (Data, UInt64) {
        lock.lock()
        let available = samples.count - readIndex
        let sr = lastSampleRate
        let lastNanos = lastAudioNanos
        guard available > 0 else {
            lock.unlock()
            return (Data(), lastNanos)
        }
        let chunk = Array(samples[readIndex..<samples.count])
        samples.removeAll(keepingCapacity: true)
        readIndex = 0
        let startPos = sourcePos
        let prev = prevSample
        let hadPrev = hasPrev
        lock.unlock()

        let step = sr / targetRate
        var pos = startPos
        var out = [Int16]()
        out.reserveCapacity(Int(Double(chunk.count) / step) + 8)

        while pos < Double(chunk.count) {
            let idx = Int(floor(pos))
            let frac = Float(pos - Double(idx))
            let s0: Float
            let s1: Float
            if idx < 0 {
                s0 = hadPrev ? prev : chunk[0]
                s1 = chunk[0]
            } else if idx + 1 < chunk.count {
                s0 = chunk[idx]
                s1 = chunk[idx + 1]
            } else {
                // Keep fractional remainder for next buffer so there is no discontinuity.
                break
            }
            let interp = s0 + (s1 - s0) * frac
            let clamped = max(-1.0 as Float, min(1.0 as Float, interp))
            let scaled = Int32((clamped * 32767.0).rounded())
            out.append(Int16(max(-32768, min(32767, scaled))).littleEndian)
            pos += step
        }

        lock.lock()
        sourcePos = pos - Double(chunk.count)
        prevSample = chunk[chunk.count - 1]
        hasPrev = true
        lock.unlock()

        let data = out.withUnsafeBufferPointer { buf -> Data in
            guard let base = buf.baseAddress else { return Data() }
            return Data(bytes: base, count: buf.count * MemoryLayout<Int16>.size)
        }
        return (data, lastNanos)
    }
}

// MARK: - CoreAudio Process Tap capture engine

private var gStopRequested: sig_atomic_t = 0

private func handleSignal(_ sig: Int32) {
    gStopRequested = 1
}

private func writeAllStdout(_ data: Data) -> Bool {
    if data.isEmpty { return true }
    return data.withUnsafeBytes { rawBuf -> Bool in
        guard let base = rawBuf.baseAddress else { return true }
        var offset = 0
        while offset < rawBuf.count {
            let written = Darwin.write(STDOUT_FILENO, base.advanced(by: offset), rawBuf.count - offset)
            if written > 0 {
                offset += written
            } else if written < 0 && errno == EINTR {
                continue
            } else {
                return false
            }
        }
        return true
    }
}

private func stderrLog(_ message: String) {
    if let data = (message + "\n").data(using: .utf8) {
        FileHandle.standardError.write(data)
    }
}

private func defaultOutputDeviceUID() -> String? {
    var address = AudioObjectPropertyAddress(
        mSelector: kAudioHardwarePropertyDefaultOutputDevice,
        mScope: kAudioObjectPropertyScopeGlobal,
        mElement: kAudioObjectPropertyElementMain
    )
    var deviceID: AudioDeviceID = kAudioObjectUnknown
    var size = UInt32(MemoryLayout<AudioDeviceID>.size)
    guard AudioObjectGetPropertyData(
        AudioObjectID(kAudioObjectSystemObject), &address, 0, nil, &size, &deviceID
    ) == noErr, deviceID != kAudioObjectUnknown else {
        return nil
    }
    var uidAddr = AudioObjectPropertyAddress(
        mSelector: kAudioDevicePropertyDeviceUID,
        mScope: kAudioObjectPropertyScopeGlobal,
        mElement: kAudioObjectPropertyElementMain
    )
    var uidCF: Unmanaged<CFString>?
    var uidSize = UInt32(MemoryLayout<Unmanaged<CFString>?>.size)
    guard AudioObjectGetPropertyData(deviceID, &uidAddr, 0, nil, &uidSize, &uidCF) == noErr,
          let uid = uidCF?.takeRetainedValue() else {
        return nil
    }
    return uid as String
}

private func streamBasicDescription(forDevice deviceID: AudioDeviceID) -> AudioStreamBasicDescription? {
    var address = AudioObjectPropertyAddress(
        mSelector: kAudioDevicePropertyStreamFormat,
        mScope: kAudioDevicePropertyScopeInput,
        mElement: kAudioObjectPropertyElementMain
    )
    var asbd = AudioStreamBasicDescription()
    var size = UInt32(MemoryLayout<AudioStreamBasicDescription>.size)
    let status = AudioObjectGetPropertyData(deviceID, &address, 0, nil, &size, &asbd)
    guard status == noErr, asbd.mSampleRate > 0 else { return nil }
    return asbd
}

private func extractMonoFloat(from bufferList: UnsafePointer<AudioBufferList>, format: AudioStreamBasicDescription) -> [Float] {
    let abl = UnsafeMutableAudioBufferListPointer(UnsafeMutablePointer(mutating: bufferList))
    guard !abl.isEmpty else { return [] }

    let isFloat = (format.mFormatFlags & kAudioFormatFlagIsFloat) != 0
    let isSignedInt = (format.mFormatFlags & kAudioFormatFlagIsSignedInteger) != 0
    let isNonInterleaved = (format.mFormatFlags & kAudioFormatFlagIsNonInterleaved) != 0

    if isNonInterleaved || abl.count > 1 {
        var frameCount = 0
        if isFloat {
            frameCount = Int(abl[0].mDataByteSize) / MemoryLayout<Float>.size
        } else if isSignedInt && format.mBitsPerChannel == 16 {
            frameCount = Int(abl[0].mDataByteSize) / MemoryLayout<Int16>.size
        } else if isSignedInt && format.mBitsPerChannel == 32 {
            frameCount = Int(abl[0].mDataByteSize) / MemoryLayout<Int32>.size
        }
        guard frameCount > 0 else { return [] }
        var mono = [Float](repeating: 0.0, count: frameCount)
        var validChannels = 0
        for buf in abl {
            guard let ptr = buf.mData else { continue }
            let ch = max(1, Int(buf.mNumberChannels))
            if isFloat {
                let samples = ptr.assumingMemoryBound(to: Float.self)
                let avail = min(frameCount, Int(buf.mDataByteSize) / (MemoryLayout<Float>.size * ch))
                for i in 0..<avail {
                    var sum: Float = 0
                    for c in 0..<ch { sum += samples[i * ch + c] }
                    mono[i] += sum / Float(ch)
                }
                validChannels += 1
            } else if isSignedInt && format.mBitsPerChannel == 16 {
                let samples = ptr.assumingMemoryBound(to: Int16.self)
                let avail = min(frameCount, Int(buf.mDataByteSize) / (MemoryLayout<Int16>.size * ch))
                for i in 0..<avail {
                    var sum: Float = 0
                    for c in 0..<ch { sum += Float(samples[i * ch + c]) / 32768.0 }
                    mono[i] += sum / Float(ch)
                }
                validChannels += 1
            } else if isSignedInt && format.mBitsPerChannel == 32 {
                let samples = ptr.assumingMemoryBound(to: Int32.self)
                let avail = min(frameCount, Int(buf.mDataByteSize) / (MemoryLayout<Int32>.size * ch))
                for i in 0..<avail {
                    var sum: Float = 0
                    for c in 0..<ch { sum += Float(samples[i * ch + c]) / 2147483648.0 }
                    mono[i] += sum / Float(ch)
                }
                validChannels += 1
            }
        }
        if validChannels > 1 {
            let inv = 1.0 / Float(validChannels)
            for i in 0..<mono.count { mono[i] *= inv }
        }
        return mono
    } else {
        let buf = abl[0]
        guard let ptr = buf.mData, buf.mDataByteSize > 0 else { return [] }
        let channels = max(1, Int(buf.mNumberChannels > 0 ? buf.mNumberChannels : format.mChannelsPerFrame))
        if isFloat {
            let totalSamples = Int(buf.mDataByteSize) / MemoryLayout<Float>.size
            let frames = totalSamples / channels
            guard frames > 0 else { return [] }
            let samples = ptr.assumingMemoryBound(to: Float.self)
            var mono = [Float](repeating: 0.0, count: frames)
            let inv = 1.0 / Float(channels)
            for i in 0..<frames {
                var sum: Float = 0
                for c in 0..<channels { sum += samples[i * channels + c] }
                mono[i] = sum * inv
            }
            return mono
        } else if isSignedInt && format.mBitsPerChannel == 16 {
            let totalSamples = Int(buf.mDataByteSize) / MemoryLayout<Int16>.size
            let frames = totalSamples / channels
            guard frames > 0 else { return [] }
            let samples = ptr.assumingMemoryBound(to: Int16.self)
            var mono = [Float](repeating: 0.0, count: frames)
            let inv = 1.0 / (Float(channels) * 32768.0)
            for i in 0..<frames {
                var sum: Float = 0
                for c in 0..<channels { sum += Float(samples[i * channels + c]) }
                mono[i] = sum * inv
            }
            return mono
        } else if isSignedInt && format.mBitsPerChannel == 32 {
            let totalSamples = Int(buf.mDataByteSize) / MemoryLayout<Int32>.size
            let frames = totalSamples / channels
            guard frames > 0 else { return [] }
            let samples = ptr.assumingMemoryBound(to: Int32.self)
            var mono = [Float](repeating: 0.0, count: frames)
            let inv = 1.0 / (Float(channels) * 2147483648.0)
            for i in 0..<frames {
                var sum: Float = 0
                for c in 0..<channels { sum += Float(samples[i * channels + c]) }
                mono[i] = sum * inv
            }
            return mono
        }
        return []
    }
}

private final class TapIOContext {
    let queue: PCMResampleQueue
    let format: AudioStreamBasicDescription
    init(queue: PCMResampleQueue, format: AudioStreamBasicDescription) {
        self.queue = queue
        self.format = format
    }
}

private let tapIOProc: AudioDeviceIOProc = {
    _, _, inInputData, _, _, _, inClientData in
    guard let clientData = inClientData else { return noErr }
    let ctx = Unmanaged<TapIOContext>.fromOpaque(clientData).takeUnretainedValue()
    let mono = extractMonoFloat(from: inInputData, format: ctx.format)
    if !mono.isEmpty {
        ctx.queue.pushMonoFloat(mono, sampleRate: ctx.format.mSampleRate)
    }
    return noErr
}

private func runTapCapture(tapDescription: CATapDescription, parentPID: pid_t, durationMs: Int) -> Int32 {
    if #unavailable(macOS 14.2) {
        stderrLog("CoreAudio Process Tap 需要 macOS 14.2 或更高版本。")
        return 2
    }

    tapDescription.muteBehavior = .unmuted
    tapDescription.isPrivate = true
    // Preserve `isExclusive` set by the CATapDescription initializer:
    // - stereoGlobalTapButExcludeProcesses sets isExclusive = true (tap all except excluded)
    // - stereoMixdownOfProcesses sets isExclusive = false (tap only listed processes)
    // Overwriting isExclusive = false here broke --system global audio capture into silence.
    tapDescription.name = "LiveInterpreterTap"

    let debug = ProcessInfo.processInfo.environment["PROCESS_AUDIO_DEBUG"] == "1"
    if debug { stderrLog("[debug] calling AudioHardwareCreateProcessTap") }
    var tapID: AudioObjectID = kAudioObjectUnknown
    let tapStatus = AudioHardwareCreateProcessTap(tapDescription, &tapID)
    if debug { stderrLog("[debug] AudioHardwareCreateProcessTap -> status=\(tapStatus) tapID=\(tapID)") }
    guard tapStatus == noErr, tapID != kAudioObjectUnknown else {
        stderrLog("AudioHardwareCreateProcessTap 失败 (OSStatus=\(tapStatus))。请在「系统设置 → 隐私与安全性 → 屏幕与系统录音（仅系统音频录音）」允许 Live Interpreter。")
        return 3
    }
    defer {
        _ = AudioHardwareDestroyProcessTap(tapID)
    }

    let tapUUID = tapDescription.uuid.uuidString
    // Minimal tap-only aggregate device (no output sub-device needed; avoids sample-rate / clock conflicts).
    let aggDict: [String: Any] = [
        kAudioAggregateDeviceNameKey: "LiveInterpreterTapDevice",
        kAudioAggregateDeviceUIDKey: "com.liveinterpreter.tap.\(UUID().uuidString)",
        kAudioAggregateDeviceIsPrivateKey: true,
        kAudioAggregateDeviceIsStackedKey: false,
        kAudioAggregateDeviceTapAutoStartKey: true,
        kAudioAggregateDeviceTapListKey: [
            [
                kAudioSubTapUIDKey: tapUUID,
                kAudioSubTapDriftCompensationKey: true,
            ]
        ],
    ]

    if debug { stderrLog("[debug] calling AudioHardwareCreateAggregateDevice") }
    var aggregateDeviceID: AudioDeviceID = kAudioObjectUnknown
    let aggStatus = AudioHardwareCreateAggregateDevice(aggDict as CFDictionary, &aggregateDeviceID)
    if debug { stderrLog("[debug] AudioHardwareCreateAggregateDevice -> status=\(aggStatus) dev=\(aggregateDeviceID)") }
    guard aggStatus == noErr, aggregateDeviceID != kAudioObjectUnknown else {
        stderrLog("AudioHardwareCreateAggregateDevice 失败 (OSStatus=\(aggStatus))。")
        return 4
    }
    defer {
        _ = AudioHardwareDestroyAggregateDevice(aggregateDeviceID)
    }

    let format = streamBasicDescription(forDevice: aggregateDeviceID) ?? AudioStreamBasicDescription(
        mSampleRate: 48000,
        mFormatID: kAudioFormatLinearPCM,
        mFormatFlags: kAudioFormatFlagIsFloat | kAudioFormatFlagIsPacked,
        mBytesPerPacket: 8,
        mFramesPerPacket: 1,
        mBytesPerFrame: 8,
        mChannelsPerFrame: 2,
        mBitsPerChannel: 32,
        mReserved: 0
    )
    if debug { stderrLog("[debug] format sr=\(format.mSampleRate) ch=\(format.mChannelsPerFrame) bits=\(format.mBitsPerChannel) flags=\(format.mFormatFlags)") }

    let queue = PCMResampleQueue()
    let ioContext = TapIOContext(queue: queue, format: format)
    let clientData = Unmanaged.passRetained(ioContext).toOpaque()
    defer {
        Unmanaged<TapIOContext>.fromOpaque(clientData).release()
    }
    var ioProcID: AudioDeviceIOProcID?

    if debug { stderrLog("[debug] calling AudioDeviceCreateIOProcID") }
    let procStatus = AudioDeviceCreateIOProcID(aggregateDeviceID, tapIOProc, clientData, &ioProcID)
    if debug { stderrLog("[debug] AudioDeviceCreateIOProcID -> status=\(procStatus)") }
    guard procStatus == noErr, let validProcID = ioProcID else {
        stderrLog("AudioDeviceCreateIOProcID 失败 (OSStatus=\(procStatus))。")
        return 5
    }
    defer {
        _ = AudioDeviceStop(aggregateDeviceID, validProcID)
        _ = AudioDeviceDestroyIOProcID(aggregateDeviceID, validProcID)
    }

    if debug { stderrLog("[debug] calling AudioDeviceStart") }
    let startStatus = AudioDeviceStart(aggregateDeviceID, validProcID)
    if debug { stderrLog("[debug] AudioDeviceStart -> status=\(startStatus)") }
    guard startStatus == noErr else {
        stderrLog("AudioDeviceStart 失败 (OSStatus=\(startStatus))。")
        return 6
    }

    let startNanos = DispatchTime.now().uptimeNanoseconds
    let deadlineNanos: UInt64 = durationMs > 0 ? startNanos &+ UInt64(durationMs) &* 1_000_000 : 0
    let silence100ms = Data(count: 3200) // 1600 samples * 2 bytes = 100 ms @ 16 kHz mono s16le
    var lastEmitNanos = startNanos

    while gStopRequested == 0 {
        let now = DispatchTime.now().uptimeNanoseconds
        if deadlineNanos > 0 && now >= deadlineNanos {
            break
        }
        if parentPID > 0 && kill(parentPID, 0) != 0 && errno == ESRCH {
            break
        }

        let (pcmData, _) = queue.drainPCM16k(targetRate: 16000.0)
        if !pcmData.isEmpty {
            if !writeAllStdout(pcmData) {
                break
            }
            lastEmitNanos = DispatchTime.now().uptimeNanoseconds
        } else if now &- lastEmitNanos >= 100_000_000 {
            // Silence heartbeat so cloud ASR VAD closes utterances cleanly during pauses.
            if !writeAllStdout(silence100ms) {
                break
            }
            lastEmitNanos = now
        }

        usleep(20_000) // 20 ms pacing
    }

    return 0
}

private func pngDataURI(for image: NSImage, size: Int = 32) -> String? {
    guard let rep = NSBitmapImageRep(
        bitmapDataPlanes: nil,
        pixelsWide: size,
        pixelsHigh: size,
        bitsPerSample: 8,
        samplesPerPixel: 4,
        hasAlpha: true,
        isPlanar: false,
        colorSpaceName: .deviceRGB,
        bytesPerRow: 0,
        bitsPerPixel: 0
    ) else {
        return nil
    }
    rep.size = NSSize(width: size, height: size)
    NSGraphicsContext.saveGraphicsState()
    if let ctx = NSGraphicsContext(bitmapImageRep: rep) {
        NSGraphicsContext.current = ctx
        ctx.imageInterpolation = .high
        image.draw(
            in: NSRect(x: 0, y: 0, width: size, height: size),
            from: .zero,
            operation: .copy,
            fraction: 1.0
        )
    }
    NSGraphicsContext.restoreGraphicsState()
    guard let png = rep.representation(using: .png, properties: [:]) else {
        return nil
    }
    return "data:image/png;base64," + png.base64EncodedString()
}

private func dumpIcons(pidListSpec: String) -> Int32 {
    let pids = pidListSpec.split(separator: ",").compactMap { pid_t($0.trimmingCharacters(in: .whitespaces)) }
    let ws = NSWorkspace.shared
    for pid in pids {
        var icon: NSImage? = NSRunningApplication(processIdentifier: pid)?.icon
        if icon == nil {
            let execPath = processExecutablePath(pid: pid)
            if let bundle = appBundleRoot(fromExecutablePath: execPath) {
                icon = ws.icon(forFile: bundle)
            } else if !execPath.isEmpty {
                icon = ws.icon(forFile: execPath)
            }
        }
        if let img = icon, let uri = pngDataURI(for: img, size: 32) {
            print("\(pid)\t\(uri)")
        }
    }
    return 0
}

// MARK: - Main entry point

signal(SIGINT, handleSignal)
signal(SIGTERM, handleSignal)
signal(SIGPIPE, SIG_IGN)

let args = Array(CommandLine.arguments.dropFirst())

if args.first == "--list" {
    exit(listApplications())
}

if args.first == "--icons", args.count >= 2 {
    exit(dumpIcons(pidListSpec: args[1]))
}

if args.first == "--system" {
    let parentPID = args.count >= 2 ? (pid_t(args[1]) ?? 0) : 0
    let durationMs = args.count >= 3 ? (Int(args[2]) ?? 0) : 0
    let selfObjects: [AudioObjectID] = translatePIDToAudioObject(ProcessInfo.processInfo.processIdentifier).map { [$0] } ?? []
    let tapDesc = CATapDescription(stereoGlobalTapButExcludeProcesses: selfObjects)
    exit(runTapCapture(tapDescription: tapDesc, parentPID: parentPID, durationMs: durationMs))
}

if args.count >= 4, let targetPID = pid_t(args[0]) {
    let expectedCreated = UInt64(args[1]) ?? 0
    let parentPID = pid_t(args[2]) ?? 0
    let durationMs = Int(args[3]) ?? 0

    if kill(targetPID, 0) != 0 && errno == ESRCH {
        stderrLog("目标进程 (PID \(targetPID)) 已退出。")
        exit(7)
    }
    if expectedCreated > 0 {
        let actualCreated = processStartTimeMicros(pid: targetPID)
        if actualCreated > 0 && actualCreated != expectedCreated {
            stderrLog("目标进程 (PID \(targetPID)) 已变更，请重新选择应用。")
            exit(8)
        }
    }

    var processObjects = resolveAudioObjectIDs(forTargetPID: targetPID)
    // Wait briefly if the app has not yet initialized its CoreAudio client.
    if processObjects.isEmpty {
        for _ in 0..<10 {
            usleep(100_000)
            processObjects = resolveAudioObjectIDs(forTargetPID: targetPID)
            if !processObjects.isEmpty { break }
        }
    }
    guard !processObjects.isEmpty else {
        stderrLog("未检测到 PID \(targetPID) 的音频输出对象；请先在该应用中播放声音，或改用「默认电脑声音 (macOS 系统音频)」。")
        exit(9)
    }

    let tapDesc = CATapDescription(stereoMixdownOfProcesses: processObjects)
    exit(runTapCapture(tapDescription: tapDesc, parentPID: parentPID, durationMs: durationMs))
}

stderrLog("Usage:\n  ProcessAudio --list\n  ProcessAudio --system <parent_pid> <duration_ms>\n  ProcessAudio <pid> <created_token> <parent_pid> <duration_ms>")
exit(1)
