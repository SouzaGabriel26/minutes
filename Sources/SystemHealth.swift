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

/// Watches the things that make a Mac stutter during calls (memory pressure,
/// swap on a nearly full disk, long uptime) and the audio setup.
@MainActor
final class SystemHealth: ObservableObject {
    /// How often non-event-driven probes refresh.
    private static let pollInterval: TimeInterval = 15
    /// Disk space changes slowly; polling off-main every 60 s avoids I/O churn.
    private static let diskPollInterval: TimeInterval = 60

    @Published private(set) var issues: [HealthIssue] = []
    @Published private(set) var summary = ""

    private var started = false
    private var timer: Timer?
    private var cachedFreeDiskBytes: Int64?
    private var lastDiskCheckAt: Date?
    private var diskCheckInFlight = false

    func start() {
        guard !started else { return }
        started = true
        refresh()
        timer = Timer.scheduledTimer(withTimeInterval: Self.pollInterval, repeats: true) { [weak self] _ in
            Task { @MainActor in self?.refresh() }
        }
    }

    deinit {
        timer?.invalidate()
    }

    func refresh() {
        var issues: [HealthIssue] = []
        var parts: [String] = []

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

        let pressure = sysctlInt32("kern.memorystatus_vm_pressure_level") ?? 1
        let swapGB = Double(swapUsedBytes() ?? 0) / 1e9
        parts.append(String(format: "Swap %.1f GB", swapGB))
        let memoryAdvice = "Quit what you don't need during the call (OrbStack/Docker, extra browser tabs, other Electron apps), or restart the Mac."
        if pressure >= 4 {
            issues.append(HealthIssue(id: "memory", severity: .critical,
                                      title: "Memory pressure is critical", advice: memoryAdvice))
        } else if pressure >= 2 {
            issues.append(HealthIssue(id: "memory", severity: .warning,
                                      title: "Memory pressure is high", advice: memoryAdvice))
        } else if swapGB > 6 {
            issues.append(HealthIssue(id: "memory", severity: .warning,
                                      title: String(format: "%.1f GB of memory swapped to disk", swapGB),
                                      advice: memoryAdvice))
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
