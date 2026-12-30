# Swift app (`frontend/Sources/`)

Rules for the SwiftUI app. They apply to every `.swift` file here and to `frontend/tools/make-icon.swift`.

- **No Xcode.** `frontend/build.sh` calls `swiftc` directly with the Command Line Tools: no `.xcodeproj`, no SwiftPM. Every `frontend/Sources/*.swift` file is compiled as one module, so a new top-level `.swift` file is picked up automatically. Subfolders are not compiled.
- **No SwiftUI macros.** The Command Line Tools lack the `SwiftUIMacros` and `PreviewsMacros` plugins, so `@State`, `@Entry` and `#Preview` fail to build. For view-local state, use a small `ObservableObject` holder (see `ViewState` in `MinutesApp.swift`). `@Binding` works. `@Observable` (the Observation module) also builds, but the codebase consistently uses `ObservableObject` + `@Published`, owned by `@StateObject` and shared via `@EnvironmentObject`. Follow that.
- **Swift 5 language mode.** The store, session and preference classes are `@MainActor`; the small view-state holders (`ViewState`, `DetailState`) are not. Audio callbacks run on Core Audio threads, so data they share with the UI goes through a lock-protected class (the `ChannelStats` pattern in `AudioWriter.swift`).
- The app writes the meeting files the backend reads and runs `minutes transcribe`, `minutes summarize` and `minutes enrich` as jobs, `minutes index` and `minutes prepare` for all the meetings, and `minutes serve` for the chat, and `minutes transcribe-ahead` during a recording. Before changing either side, read [docs/contracts.md](../../docs/contracts.md).
- What each file does: the "Project layout" table in [README.md](../../README.md).
