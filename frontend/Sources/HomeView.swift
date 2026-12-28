import SwiftUI

/// The day, and every meeting with the start of its summary and who spoke when.
struct HomeView: View {
    @EnvironmentObject private var store: MeetingStore
    @EnvironmentObject private var preferences: Preferences
    @ObservedObject var ui: ViewState

    var body: some View {
        GeometryReader { geometry in
            page(isNarrow: geometry.size.width < 640)
        }
        .navigationTitle("Minutes")
    }

    private func page(isNarrow: Bool) -> some View {
        ScrollView {
            LazyVStack(alignment: .leading, spacing: 0) {
                TimelineView(.everyMinute) { context in
                    Text(context.date.formatted(.dateTime.weekday(.wide).day().month(.wide))).font(.pageTitle)
                }
                .padding(.horizontal, 16)
                SearchStatus(ui: ui).padding(.horizontal, 16).padding(.top, 16)
                if store.meetings.isEmpty {
                    EmptyState(symbol: "waveform", title: "Record your first meeting",
                               message: "Your microphone is recorded as “You” and your computer's audio as “Them”, with the voices on the other side told apart when possible. Notes you take while you talk guide the summary.")
                        .padding(.top, 40)
                }
                ForEach(MeetingGroup.make(store.meetings)) { group in
                    Text(group.title)
                        .font(.system(size: 13, weight: .semibold))
                        .foregroundStyle(.secondary)
                        .padding(.horizontal, 16)
                        .padding(.top, 28)
                        .padding(.bottom, 6)
                        .accessibilityAddTraits(.isHeader)
                    ForEach(group.meetings) { meeting in
                        Button { ui.open(meeting, at: nil) } label: { HomeRow(meeting: meeting, isNarrow: isNarrow) }
                            .buttonStyle(RowButtonStyle())
                            .contextMenu { MeetingMenu(meeting: meeting) }
                    }
                }
            }
            .frame(maxWidth: 820)
            .padding(.horizontal, 24)
            .padding(.top, 20)
            .padding(.bottom, Theme.capsuleClearance)
            .frame(maxWidth: .infinity)
        }
    }
}

private struct HomeRow: View {
    @EnvironmentObject private var store: MeetingStore
    @EnvironmentObject private var session: MeetingSession
    @EnvironmentObject private var glimpses: Glimpses
    let meeting: Meeting
    /// No room for the voices beside the text.
    let isNarrow: Bool

    var body: some View {
        let glimpse = glimpses[meeting]
        HStack(alignment: .center, spacing: 18) {
            Text(when)
                .font(.system(size: 13).monospacedDigit())
                .foregroundStyle(.secondary)
                .frame(width: 58, alignment: .leading)
            VStack(alignment: .leading, spacing: 3) {
                Text(store.recordingFolder == meeting.id ? session.displayTitle : meeting.title)
                    .font(.rowTitle)
                    .lineLimit(1)
                Text(line(glimpse))
                    .foregroundStyle(store.failures[meeting.id] == nil ? AnyShapeStyle(.secondary) : AnyShapeStyle(Theme.warning))
                    .lineLimit(2)
                    .lineSpacing(2)
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            if !isNarrow {
                VoiceStrip(bars: glimpse?.bars ?? [])
                    .frame(width: 104, height: 30)
                    .opacity(0.8)
            }
            Text(meeting.duration.map(formatDuration) ?? "")
                .font(.detail.monospacedDigit())
                .foregroundStyle(.secondary)
                .frame(width: 64, alignment: .trailing)
        }
        .padding(.horizontal, 16)
        .padding(.vertical, 12)
        // Again when a job writes a file or ends.
        .task(id: [store.jobs[meeting.id] == nil, meeting.hasTranscript, meeting.hasSummary]) { await glimpses.load(meeting) }
    }

    /// The time for the last two days, then the day.
    private var when: String {
        guard let date = meeting.startedAt else { return "" }
        let calendar = Calendar.current
        return calendar.isDateInToday(date) || calendar.isDateInYesterday(date)
            ? date.formatted(date: .omitted, time: .shortened)
            : date.formatted(.dateTime.day().month(.abbreviated))
    }

    private func line(_ glimpse: Glimpse?) -> String {
        if store.recordingFolder == meeting.id { return "Recording now" }
        if let status = store.jobs[meeting.id] { return status }
        if let failure = store.failures[meeting.id] { return failure }
        if let tldr = glimpse?.tldr { return tldr }
        if meeting.hasSummary { return "" }
        return meeting.hasTranscript ? "Transcribed, not summarized yet"
            : meeting.hasAudio ? "Recorded, not transcribed yet" : "No audio or transcript"
    }
}

/// What can be done with a meeting from a list.
struct MeetingMenu: View {
    @EnvironmentObject private var store: MeetingStore
    let meeting: Meeting

    var body: some View {
        Button("Open Folder") { store.openFolder(meeting) }
        Button("Open in VS Code") { store.openInVSCode(meeting) }
        Button("Copy Folder Path") { store.copyFolderPath(meeting) }
    }
}

/// Meetings in sections like Finder's: Today, Yesterday, Previous 7 Days, Previous 30 Days,
/// then one per month.
struct MeetingGroup: Identifiable {
    let title: String
    var meetings: [Meeting]
    var id: String { title }

    static func make(_ meetings: [Meeting], now: Date = Date()) -> [MeetingGroup] {
        var groups: [MeetingGroup] = []
        for meeting in meetings {
            let title = section(for: meeting.startedAt, now: now)
            if groups.last?.title == title {
                groups[groups.count - 1].meetings.append(meeting)
            } else {
                groups.append(MeetingGroup(title: title, meetings: [meeting]))
            }
        }
        return groups
    }

    private static func section(for date: Date?, now: Date) -> String {
        guard let date else { return "Undated" }
        let calendar = Calendar.current
        if calendar.isDateInToday(date) { return "Today" }
        if calendar.isDateInYesterday(date) { return "Yesterday" }
        let today = calendar.startOfDay(for: now)
        if date >= calendar.date(byAdding: .day, value: -7, to: today)! { return "Previous 7 Days" }
        if date >= calendar.date(byAdding: .day, value: -30, to: today)! { return "Previous 30 Days" }
        return date.formatted(.dateTime.month(.wide).year())
    }
}
