import AVFoundation
import CoreAudio

/// Records everything the Mac plays (the other meeting participants) using a
/// Core Audio process tap (macOS 14.2+). No virtual driver, no screen capture.
///
/// Bluetooth headsets switch to a 16 kHz "call mode" when a meeting starts. The
/// tap's own format still reports 48 kHz, so the format is taken from what the
/// aggregate device actually delivers. When the output device or its sample rate
/// changes, a new segment file is started (them.<offset-ms>.wav).
final class SystemAudioRecorder {
    let stats = ChannelStats()
    private var tapID = AudioObjectID(kAudioObjectUnknown)
    private var aggregateID = AudioObjectID(kAudioObjectUnknown)
    private var outputDeviceID = AudioObjectID(kAudioObjectUnknown)
    private var procID: AudioDeviceIOProcID?
    private var writer: CompactAudioWriter?
    private var directory: URL?
    private var meetingStart = Date()
    private var listeners: [(AudioObjectID, AudioObjectPropertyAddress, AudioObjectPropertyListenerBlock)] = []
    private var pendingRestart: DispatchWorkItem?
    private var segmentURL: URL?
    private var segmentGeneration = 0
    /// Set when the measured rate disagrees with what Core Audio reports.
    private var rateOverride: Double?
    private let queue = DispatchQueue(label: "minutes.system-audio", qos: .userInitiated)

    func start(in directory: URL, meetingStart: Date) throws {
        self.directory = directory
        self.meetingStart = meetingStart
        rateOverride = nil
        stats.reset()
        try startSegment()
        listen(AudioObjectID(kAudioObjectSystemObject), kAudioHardwarePropertyDefaultSystemOutputDevice)
    }

    func stop() {
        // Clearing the folder turns any device-change restart that still arrives
        // after Stop into a no-op. Without it, unplugging a headset after a meeting
        // started a new segment and kept recording system audio for hours.
        directory = nil
        pendingRestart?.cancel()
        removeListeners()
        teardown()
    }

    // MARK: - Segments

    private func startSegment() throws {
        guard let directory else { return }
        let tapDescription = CATapDescription(stereoGlobalTapButExcludeProcesses: [])
        tapDescription.uuid = UUID()
        tapDescription.muteBehavior = .unmuted
        tapDescription.isPrivate = true

        var tap = AudioObjectID(kAudioObjectUnknown)
        try check(AudioHardwareCreateProcessTap(tapDescription, &tap), "create process tap")
        tapID = tap

        // The tap is read through an aggregate device clocked by the output device.
        outputDeviceID = try readProperty(AudioObjectID(kAudioObjectSystemObject),
                                          kAudioHardwarePropertyDefaultSystemOutputDevice,
                                          AudioObjectID(kAudioObjectUnknown))
        let outputUID = try deviceUID(outputDeviceID)
        let aggregateDescription: [String: Any] = [
            kAudioAggregateDeviceNameKey: "Minutes System Audio",
            kAudioAggregateDeviceUIDKey: UUID().uuidString,
            kAudioAggregateDeviceMainSubDeviceKey: outputUID,
            kAudioAggregateDeviceIsPrivateKey: true,
            kAudioAggregateDeviceIsStackedKey: false,
            kAudioAggregateDeviceTapAutoStartKey: true,
            kAudioAggregateDeviceSubDeviceListKey: [[kAudioSubDeviceUIDKey: outputUID]],
            kAudioAggregateDeviceTapListKey: [[
                kAudioSubTapDriftCompensationKey: true,
                kAudioSubTapUIDKey: tapDescription.uuid.uuidString,
            ]],
        ]
        var aggregate = AudioObjectID(kAudioObjectUnknown)
        try check(AudioHardwareCreateAggregateDevice(aggregateDescription as CFDictionary, &aggregate),
                  "create aggregate device")
        aggregateID = aggregate

        var description = try deliveredFormat(tap: tap, aggregate: aggregate)
        if let rateOverride { description.mSampleRate = rateOverride }
        guard let format = AVAudioFormat(streamDescription: &description) else {
            throw RecorderError("Unsupported system audio format")
        }
        let offsetMs = max(0, Int(Date().timeIntervalSince(meetingStart) * 1000))
        let writer = try CompactAudioWriter(directory: directory, speaker: "them", offsetMs: offsetMs,
                                            sourceFormat: format, stats: stats)
        self.writer = writer
        segmentURL = writer.firstURL
        segmentGeneration += 1

        try check(AudioDeviceCreateIOProcIDWithBlock(&procID, aggregate, queue) { _, input, _, _, _ in
            guard let buffer = AVAudioPCMBuffer(pcmFormat: format, bufferListNoCopy: input, deallocator: nil) else { return }
            writer.write(buffer)
        }, "create IO proc")
        try check(AudioDeviceStart(aggregate, procID), "start system audio")

        listen(outputDeviceID, kAudioDevicePropertyNominalSampleRate)
        CaptureLog.write(directory, "system segment at \(offsetMs) ms: output \(outputUID), \(format)")
        scheduleRateCheck(declared: format.sampleRate, generation: segmentGeneration)
    }

    /// Compares the frames actually delivered with the wall clock. If they
    /// disagree, the reported format is wrong: discard the few seconds recorded
    /// so far and restart at the nearest standard rate.
    private func scheduleRateCheck(declared: Double, generation: Int) {
        DispatchQueue.main.asyncAfter(deadline: .now() + 4) { [weak self] in
            guard let self, let directory = self.directory, generation == self.segmentGeneration,
                  self.aggregateID != kAudioObjectUnknown else { return }
            let snapshot = self.stats.snapshot
            let elapsed = Date().timeIntervalSince(snapshot.segmentStartedAt)
            guard elapsed > 2, snapshot.secondsWritten > 0 else { return }
            let measured = declared * snapshot.secondsWritten / elapsed
            guard abs(measured / declared - 1) > 0.2 else { return }
            let standardRates: [Double] = [8000, 11025, 16000, 22050, 24000, 32000, 44100, 48000, 96000]
            let rate = standardRates.min { abs($0 - measured) < abs($1 - measured) } ?? measured
            CaptureLog.write(directory, "reported \(declared) Hz but measured \(Int(measured)) Hz, restarting at \(rate) Hz")
            self.rateOverride = rate
            let badSegment = self.segmentURL
            self.removeListeners(keepingSystem: true)
            self.teardown()
            if let badSegment { try? FileManager.default.removeItem(at: badSegment) }
            do {
                try self.startSegment()
            } catch {
                CaptureLog.write(directory, "system audio restart failed: \(error)")
            }
        }
    }

    private func teardown() {
        if aggregateID != kAudioObjectUnknown {
            AudioDeviceStop(aggregateID, procID)
            if let procID { AudioDeviceDestroyIOProcID(aggregateID, procID) }
            AudioHardwareDestroyAggregateDevice(aggregateID)
        }
        if tapID != kAudioObjectUnknown { AudioHardwareDestroyProcessTap(tapID) }
        queue.sync {}  // let the last write finish before closing the file
        procID = nil
        aggregateID = AudioObjectID(kAudioObjectUnknown)
        tapID = AudioObjectID(kAudioObjectUnknown)
        writer = nil
    }

    /// Device changes arrive in bursts; restart once things settle.
    private func scheduleRestart() {
        pendingRestart?.cancel()
        let work = DispatchWorkItem { [weak self] in
            guard let self, let directory = self.directory else { return }
            CaptureLog.write(directory, "output device or sample rate changed, starting new segment")
            self.rateOverride = nil
            self.removeListeners(keepingSystem: true)
            self.teardown()
            do {
                try self.startSegment()
            } catch {
                CaptureLog.write(directory, "system audio restart failed: \(error)")
            }
        }
        pendingRestart = work
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.5, execute: work)
    }

    // MARK: - Core Audio helpers

    /// The format of the buffers the IO proc receives: the aggregate's input
    /// stream when there's exactly one, otherwise the tap format at the
    /// aggregate's real sample rate.
    private func deliveredFormat(tap: AudioObjectID, aggregate: AudioObjectID) throws -> AudioStreamBasicDescription {
        var tapFormat = try readProperty(tap, kAudioTapPropertyFormat, AudioStreamBasicDescription())
        let sampleRate = try readProperty(aggregate, kAudioDevicePropertyNominalSampleRate, Float64(0))
        if let streams = try? readArray(aggregate, kAudioDevicePropertyStreams, scope: kAudioObjectPropertyScopeInput),
           streams.count == 1,
           let streamFormat = try? readProperty(streams[0], kAudioStreamPropertyVirtualFormat, AudioStreamBasicDescription()),
           streamFormat.mSampleRate > 0 {
            return streamFormat
        }
        if sampleRate > 0 { tapFormat.mSampleRate = sampleRate }
        return tapFormat
    }

    private func deviceUID(_ device: AudioObjectID) throws -> String {
        let uid = try readProperty(device, kAudioDevicePropertyDeviceUID, Unmanaged<CFString>?.none)
        guard let uid else { throw RecorderError("Output device has no UID") }
        return uid.takeRetainedValue() as String
    }

    private func readProperty<T>(_ object: AudioObjectID, _ selector: AudioObjectPropertySelector, _ initial: T,
                                 scope: AudioObjectPropertyScope = kAudioObjectPropertyScopeGlobal) throws -> T {
        var address = AudioObjectPropertyAddress(mSelector: selector, mScope: scope,
                                                 mElement: kAudioObjectPropertyElementMain)
        var value = initial
        var size = UInt32(MemoryLayout<T>.size)
        let status = withUnsafeMutablePointer(to: &value) { AudioObjectGetPropertyData(object, &address, 0, nil, &size, $0) }
        try check(status, "read property \(selector)")
        return value
    }

    private func readArray(_ object: AudioObjectID, _ selector: AudioObjectPropertySelector,
                           scope: AudioObjectPropertyScope) throws -> [AudioObjectID] {
        var address = AudioObjectPropertyAddress(mSelector: selector, mScope: scope,
                                                 mElement: kAudioObjectPropertyElementMain)
        var size: UInt32 = 0
        try check(AudioObjectGetPropertyDataSize(object, &address, 0, nil, &size), "read size \(selector)")
        var values = [AudioObjectID](repeating: 0, count: Int(size) / MemoryLayout<AudioObjectID>.size)
        try check(AudioObjectGetPropertyData(object, &address, 0, nil, &size, &values), "read property \(selector)")
        return values
    }

    private func listen(_ object: AudioObjectID, _ selector: AudioObjectPropertySelector) {
        var address = AudioObjectPropertyAddress(mSelector: selector, mScope: kAudioObjectPropertyScopeGlobal,
                                                 mElement: kAudioObjectPropertyElementMain)
        let block: AudioObjectPropertyListenerBlock = { [weak self] _, _ in self?.scheduleRestart() }
        if AudioObjectAddPropertyListenerBlock(object, &address, .main, block) == noErr {
            listeners.append((object, address, block))
        }
    }

    private func removeListeners(keepingSystem: Bool = false) {
        listeners.removeAll { object, address, block in
            if keepingSystem && object == AudioObjectID(kAudioObjectSystemObject) { return false }
            var address = address
            AudioObjectRemovePropertyListenerBlock(object, &address, .main, block)
            return true
        }
    }
}

struct RecorderError: LocalizedError {
    let errorDescription: String?
    init(_ message: String) { errorDescription = message }
}

func check(_ status: OSStatus, _ action: String) throws {
    guard status == noErr else { throw RecorderError("Failed to \(action) (OSStatus \(status))") }
}
