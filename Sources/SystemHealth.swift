import CoreAudio
import Foundation

struct HealthIssue: Identifiable, Hashable {
    enum Severity: Int, Comparable {
        case info, warning, critical
        static func < (a: Severity, b: Severity) -> Bool { a.rawValue < b.rawValue }
    }

    let id: String
    let severity: Severity
    let title: String
    let advice: String
}

/// Watches the things that make a Mac stutter during calls (thermal throttling,
/// memory pressure, swap on a nearly full disk, long uptime) and the audio setup.
@MainActor
final class SystemHealth: ObservableObject {
    enum MemoryPressure: Int, Comparable {
        case normal, warning, critical
        static func < (a: Self, b: Self) -> Bool { a.rawValue < b.rawValue }
    }

    enum MachinePressure: Int, Comparable {
        case normal, elevated, high, critical
        static func < (a: Self, b: Self) -> Bool { a.rawValue < b.rawValue }
    }

    /// How often non-event-driven probes (swap, uptime, Bluetooth) refresh.
    private static let pollInterval: TimeInterval = 15
    /// Disk space changes slowly; polling off-main every 60 s avoids I/O churn.
    private static let diskPollInterval: TimeInterval = 60

    @Published private(set) var issues: [HealthIssue] = []
    @Published private(set) var summary = ""
    @Published private(set) var thermalState: ProcessInfo.ThermalState = ProcessInfo.processInfo.thermalState
    @Published private(set) var memoryPressure: MemoryPressure = .normal

    private var started = false
    private var timer: Timer?
    private var thermalObserver: NSObjectProtocol?
    private var memoryPressureSource: DispatchSourceMemoryPressure?
    private var cachedFreeDiskBytes: Int64?
    private var lastDiskCheckAt: Date?
    private var diskCheckInFlight = false

    /// True when macOS is actively throttling CPU/GPU clocks to cool down.
    var isThermallyThrottled: Bool {
        thermalState == .serious || thermalState == .critical
    }

    var machinePressure: MachinePressure {
        if thermalState == .critical || memoryPressure == .critical { return .critical }
        if thermalState == .serious || memoryPressure == .warning { return .high }
        if thermalState == .fair { return .elevated }
        return .normal
    }

    /// Short live status for recorder chrome when the Mac is under thermal or
    /// memory stress; nil when healthy.
    var pressureLabel: String? {
        let warm = thermalState != .nominal
        let memHigh = memoryPressure != .normal
        if warm && memHigh {
            return machinePressure == .critical ? "Critical thermal & memory pressure" : "Thermal & memory pressure"
        }
        switch thermalState {
        case .critical: return "Mac thermally throttling"
        case .serious: return "Mac under thermal pressure"
        case .fair: return "Mac warming up"
        case .nominal: break
        @unknown default: break
        }
        switch memoryPressure {
        case .critical: return "Memory pressure critical"
        case .warning: return "Memory pressure high"
        case .normal: return nil
        }
    }

    func start() {
        guard !started else { return }
        started = true
        refresh()

        thermalObserver = NotificationCenter.default.addObserver(
            forName: ProcessInfo.thermalStateDidChangeNotification,
            object: nil,
            queue: .main
        ) { [weak self] _ in
            Task { @MainActor in self?.refresh() }
        }

        let source = DispatchSource.makeMemoryPressureSource(
            eventMask: [.normal, .warning, .critical],
            queue: .main
        )
        source.setEventHandler { [weak self] in
            Task { @MainActor in self?.refresh() }
        }
        source.resume()
        memoryPressureSource = source

        timer = Timer.scheduledTimer(withTimeInterval: Self.pollInterval, repeats: true) { [weak self] _ in
            Task { @MainActor in self?.refresh() }
        }
    }

    deinit {
        timer?.invalidate()
        if let thermalObserver { NotificationCenter.default.removeObserver(thermalObserver) }
        memoryPressureSource?.cancel()
    }

    func refresh() {
        var issues: [HealthIssue] = []
        var parts: [String] = []

        let thermal = ProcessInfo.processInfo.thermalState
        if thermalState != thermal { thermalState = thermal }
        parts.append("Thermal \(Self.thermalName(thermal))")
        let thermalAdvice = "Close unused apps, extra browser tabs, or video camera effects to help the Mac cool down."
        switch thermal {
        case .critical:
            issues.append(HealthIssue(id: "thermal", severity: .critical,
                                      title: "Mac thermally throttling", advice: thermalAdvice))
        case .serious:
            issues.append(HealthIssue(id: "thermal", severity: .warning,
                                      title: "Mac under thermal pressure", advice: thermalAdvice))
        case .fair:
            issues.append(HealthIssue(id: "thermal", severity: .info,
                                      title: "Mac warming up", advice: thermalAdvice))
        case .nominal:
            break
        @unknown default:
            break
        }

        let rawPressure = sysctlInt32("kern.memorystatus_vm_pressure_level") ?? 1
        let memPressure: MemoryPressure = rawPressure >= 4 ? .critical : (rawPressure >= 2 ? .warning : .normal)
        if memoryPressure != memPressure { memoryPressure = memPressure }
        parts.append("Memory \(Self.memoryName(memPressure))")
        let swapGB = Double(swapUsedBytes() ?? 0) / 1e9
        parts.append(String(format: "Swap %.1f GB", swapGB))
        let memoryAdvice = "Quit what you don't need during the call (OrbStack/Docker, extra browser tabs, other Electron apps), or restart the Mac."
        if memPressure == .critical {
            issues.append(HealthIssue(id: "memory", severity: .critical,
                                      title: "Memory pressure is critical", advice: memoryAdvice))
        } else if memPressure == .warning {
            issues.append(HealthIssue(id: "memory", severity: .warning,
                                      title: "Memory pressure is high", advice: memoryAdvice))
        } else if swapGB > 6 {
            issues.append(HealthIssue(id: "memory", severity: .warning,
                                      title: String(format: "%.1f GB of memory swapped to disk", swapGB),
                                      advice: memoryAdvice))
        }

        scheduleDiskCheckIfNeeded()
        if let free = cachedFreeDiskBytes {
            let gb = Double(free) / 1e9
            parts.append(String(format: "Disk %.0f GB free", gb))
            let advice = "macOS swaps memory to disk; when the disk is this full the whole Mac stalls. Free up at least 20 GB (Downloads, Docker/OrbStack images, Xcode caches)."
            if gb < 5 {
                issues.append(HealthIssue(id: "disk", severity: .critical,
                                          title: String(format: "Only %.1f GB free on disk", gb), advice: advice))
            } else if gb < 15 {
                issues.append(HealthIssue(id: "disk", severity: .warning,
                                          title: String(format: "Low disk space (%.1f GB free)", gb), advice: advice))
            }
        }

        if let days = uptimeDays() {
            parts.append("Up \(days) d")
            if days >= 3 {
                issues.append(HealthIssue(id: "uptime", severity: .info,
                                          title: "Mac hasn't restarted in \(days) days",
                                          advice: "A restart clears swap and memory leaked by long-running apps."))
            }
        }

        if let output = defaultOutputDevice(), output.isBluetooth, output.sampleRate > 0, output.sampleRate <= 24_000 {
            issues.append(HealthIssue(
                id: "bluetooth", severity: .info,
                title: "\(output.name) is in Bluetooth call mode (\(Int(output.sampleRate / 1000)) kHz)",
                advice: "Call mode lowers audio quality for the transcript. Choosing the Mac's built-in mic as input keeps the headset in high-quality mode."))
        }

        let sortedIssues = issues.sorted { $0.severity > $1.severity }
        if self.issues != sortedIssues { self.issues = sortedIssues }
        let newSummary = parts.joined(separator: " · ")
        if summary != newSummary { summary = newSummary }
    }

    // MARK: - Probes

    private func scheduleDiskCheckIfNeeded() {
        guard !diskCheckInFlight else { return }
        if let last = lastDiskCheckAt, Date().timeIntervalSince(last) < Self.diskPollInterval {
            return
        }
        diskCheckInFlight = true
        DispatchQueue.global(qos: .utility).async { [weak self] in
            let bytes = Self.readFreeDiskBytes()
            Task { @MainActor [weak self] in
                guard let self else { return }
                self.cachedFreeDiskBytes = bytes
                self.lastDiskCheckAt = Date()
                self.diskCheckInFlight = false
                self.refresh()
            }
        }
    }

    /// Uses volumeAvailableCapacityKey (fast statfs) instead of
    /// volumeAvailableCapacityForImportantUsageKey, which triggers a heavy
    /// CacheDelete XPC round-trip on every call. Purgeable space is intentionally
    /// excluded to avoid waking CacheDelete.
    private nonisolated static func readFreeDiskBytes() -> Int64? {
        let home = URL(fileURLWithPath: NSHomeDirectory())
        guard let available = try? home.resourceValues(forKeys: [.volumeAvailableCapacityKey])
            .volumeAvailableCapacity else { return nil }
        return Int64(available)
    }

    private static func thermalName(_ state: ProcessInfo.ThermalState) -> String {
        switch state {
        case .nominal: "normal"
        case .fair: "fair"
        case .serious: "serious"
        case .critical: "critical"
        @unknown default: "unknown"
        }
    }

    private static func memoryName(_ pressure: MemoryPressure) -> String {
        switch pressure {
        case .normal: "normal"
        case .warning: "high"
        case .critical: "critical"
        }
    }

    private func swapUsedBytes() -> UInt64? {
        var usage = xsw_usage()
        var size = MemoryLayout<xsw_usage>.size
        return sysctlbyname("vm.swapusage", &usage, &size, nil, 0) == 0 ? usage.xsu_used : nil
    }

    private func sysctlInt32(_ name: String) -> Int32? {
        var value: Int32 = 0
        var size = MemoryLayout<Int32>.size
        return sysctlbyname(name, &value, &size, nil, 0) == 0 ? value : nil
    }

    private func uptimeDays() -> Int? {
        var boot = timeval()
        var size = MemoryLayout<timeval>.size
        guard sysctlbyname("kern.boottime", &boot, &size, nil, 0) == 0 else { return nil }
        return Int(Date().timeIntervalSince1970 - Double(boot.tv_sec)) / 86_400
    }

    private struct OutputDevice {
        let name: String
        let sampleRate: Double
        let isBluetooth: Bool
    }

    private func defaultOutputDevice() -> OutputDevice? {
        func read<T>(_ object: AudioObjectID, _ selector: AudioObjectPropertySelector, _ initial: T) -> T? {
            var address = AudioObjectPropertyAddress(mSelector: selector, mScope: kAudioObjectPropertyScopeGlobal,
                                                     mElement: kAudioObjectPropertyElementMain)
            var value = initial
            var size = UInt32(MemoryLayout<T>.size)
            let status = withUnsafeMutablePointer(to: &value) { AudioObjectGetPropertyData(object, &address, 0, nil, &size, $0) }
            return status == noErr ? value : nil
        }
        guard let device = read(AudioObjectID(kAudioObjectSystemObject),
                                kAudioHardwarePropertyDefaultSystemOutputDevice, AudioObjectID(0)),
              device != 0 else { return nil }
        let name = read(device, kAudioObjectPropertyName, Unmanaged<CFString>?.none)??.takeRetainedValue() as String?
        let transport = read(device, kAudioDevicePropertyTransportType, UInt32(0)) ?? 0
        return OutputDevice(
            name: name ?? "Headset",
            sampleRate: read(device, kAudioDevicePropertyNominalSampleRate, Float64(0)) ?? 0,
            isBluetooth: transport == kAudioDeviceTransportTypeBluetooth || transport == kAudioDeviceTransportTypeBluetoothLE)
    }
}
