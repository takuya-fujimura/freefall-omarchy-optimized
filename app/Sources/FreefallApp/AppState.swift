import AppKit
import AVFoundation
import Combine
import FreefallClient
import FreefallCore
import os
import Security

/// One executed line and its six clocks (ms), for the popover and History.
struct Step: Identifiable, Codable, Equatable {
    enum Status: String, Codable { case done, active, waiting, todo, failed }
    var id: String  // cmd_id
    var line: String
    var text: String  // plain words: "Typed \"Jev\""
    var status: Status
    var ok = true
    var via = ""
    /// Why a failed step failed: the client's error ("off_target_window: ..."),
    /// public #1297. Nil for a step that worked and in older history.json.
    var error: String?
    var see: Double?, send: Double?, think: Double?, act: Double?, app: Double?, check: Double?
    var waitedMs: Double?  // confirmation wait inside Act
    var totalMs: Double { [see, send, think, act, app, check].compactMap { $0 }.reduce(0, +) }
}

struct TaskRecord: Identifiable, Codable, Equatable {
    /// A UUID the app assigns when it first sees the task. Older history.json
    /// records kept the brain's task id here; they still load.
    var id: String
    /// "<brain session>/<task id>": the brain numbers tasks from 1 in every
    /// session, so the raw task id is not unique. Nil in older records.
    var run: String?
    var title: String
    var state: String  // active | queued | done | stopped
    var started: Date
    var ended: Date?
    var mode: String
    var notes: [String] = []
    var steps: [Step] = []
    var duration: Double { (ended ?? Date()).timeIntervalSince(started) }
    var landed: Bool { state == "done" }

    var historyStatus: (glyph: Step.Status, label: String) {
        switch state {
        case "active": return (.active, "In progress")
        case "queued": return (.todo, "Queued")
        case "done": return (.done, "Completed")
        case "stopped": return (.failed, "Stopped")
        case "interrupted": return (.failed, "Interrupted")
        default: return (.todo, "Unknown status")
        }
    }
}

/// A request waiting for the brain. A string literal is a typed request.
struct PendingText: Equatable, ExpressibleByStringLiteral {
    var text: String
    var replay = false
    init(text: String, replay: Bool = false) {
        self.text = text
        self.replay = replay
    }
    init(stringLiteral value: String) { self.init(text: value) }
}

/// History bookkeeping: brain events land on the record of their own run.
enum TaskBook {
    static func run(session: String?, task: String) -> String { "\(session ?? "")/\(task)" }

    /// Applies a task update; a task first seen gets a new record (fresh
    /// UUID, start time and mode) even when an older run had the same task id.
    static func update(_ t: TaskUpdated, session: String?, mode: String, in tasks: inout [TaskRecord], now: Date = Date()) {
        let key = run(session: session, task: t.task_id)
        if let i = tasks.firstIndex(where: { $0.run == key }) {
            tasks[i].state = t.state
            tasks[i].title = t.title
            if let n = t.notes { tasks[i].notes = n }
            if t.state == "done" || t.state == "stopped" { tasks[i].ended = tasks[i].ended ?? now }
        } else {
            let ended: Date? = t.state == "done" || t.state == "stopped" ? now : nil
            tasks.insert(TaskRecord(id: UUID().uuidString, run: key, title: t.title, state: t.state, started: now, ended: ended,
                                    mode: mode, notes: t.notes ?? []), at: 0)
        }
        tasks = retainingHistory(tasks, session: session)
    }

    /// Keep the newest 200 finished records and this session's unfinished
    /// runs. An unfinished record of an earlier session (the app or the brain
    /// quit mid-task) never finishes, so it counts toward the 200 like a
    /// finished one instead of staying forever.
    static func retainingHistory(_ tasks: [TaskRecord], session: String?) -> [TaskRecord] {
        let prefix = run(session: session, task: "")
        var kept = 0
        return tasks.filter { task in
            if task.state == "active" || task.state == "queued", task.run?.hasPrefix(prefix) ?? false { return true }
            kept += 1
            return kept <= 200
        }
    }

    /// The active task of this session (never a stale record from history).
    static func activeIndex(session: String?, in tasks: [TaskRecord]) -> Int? {
        let prefix = run(session: session, task: "")
        return tasks.firstIndex { $0.state == "active" && ($0.run?.hasPrefix(prefix) ?? false) }
    }

    /// Records a finished command as a step of the active task, matching
    /// command ids within that record only.
    static func record(_ step: Step, session: String?, in tasks: inout [TaskRecord]) {
        guard let i = activeIndex(session: session, in: tasks) else { return }
        if let j = tasks[i].steps.firstIndex(where: { $0.id == step.id }) { tasks[i].steps[j] = step } else { tasks[i].steps.append(step) }
    }

    /// The step a clock report belongs to: command ids restart with each
    /// brain session, so only this session's records are searched.
    static func stepIndex(cmd: String, session: String?, in tasks: [TaskRecord]) -> (Int, Int)? {
        let prefix = run(session: session, task: "")
        for i in tasks.indices where tasks[i].run?.hasPrefix(prefix) ?? false {
            if let j = tasks[i].steps.firstIndex(where: { $0.id == cmd }) { return (i, j) }
        }
        return nil
    }
}

enum ConnectionStatus: Equatable { case off, connecting, connected, unreachable(String) }

/// The brain uses Listening between tasks even when the client microphone is closed.
struct MenuBarActivity {
    let label: BuddyState
    let microphoneOpen: Bool

    var displayLabel: BuddyState {
        guard label == .idle || label == .listening else { return label }
        return microphoneOpen ? .listening : .idle
    }

    var isActive: Bool {
        microphoneOpen || label == .thinking || label == .working || label == .waiting
    }
}

/// App-wide state. Settings persist in UserDefaults, history in Application
/// Support, API keys in the Keychain (never in files).
final class AppState: ObservableObject {
    /// Where settings persist. `--self-test` swaps in a throwaway suite before
    /// `shared` is first touched, so a test never changes the user's settings.
    /// Only the app's entry points set it. Tests pass their own store to
    /// `init(store:)` instead: tests run in parallel, and one that swapped this
    /// global changed the settings another test's AppState read.
    static var store = UserDefaults.standard
    /// Where task memory lives; `--self-test` points it at its own folder.
    static var memoryDirectory = MemoryStore.defaultDirectory
    static let shared = AppState(memory: MemoryStore(directory: memoryDirectory))

    @Published var mode: InputMode {
        didSet {
            defaults.set(mode.rawValue, forKey: "mode")
            if mode != oldValue, let active = session {
                discardTalkOnDisconnect()
                active.close()
                session = nil
                status = .off
                cancelFirstLook("Stopped: the mode changed.")
                // The mode is fixed per session, so open a new one now. Waiting
                // for the next request left the app "Not connected", and
                // Live, which sends none, streaming its open mic to nothing.
                connect()
            }
        }
    }
    @Published var brainURL: String { didSet { defaults.set(brainURL, forKey: "brainURL") } }
    /// The one local-network host the user allowed plain ws:// to, in
    /// Settings > Brain. A different host in the URL needs its own allow.
    @Published var allowedLANBrainHost: String? {
        didSet { defaults.set(allowedLANBrainHost, forKey: "allowedLANBrainHost") }
    }
    @Published var provider: String {
        didSet {
            defaults.set(provider, forKey: "provider")
            if !pickingFirstModel { providerPickedForMe = false }  // the user chose: never picked again
        }
    }
    @Published var model: String {
        didSet {
            defaults.set(model, forKey: "model")
            if !pickingFirstModel { providerPickedForMe = false }  // a typed model is kept at the next launch too
        }
    }
    /// The provider came from `ModelChoice.firstWorking`, not from the user,
    /// so a better one found later (a Codex sign-in, a pulled Ollama model)
    /// may replace it. Any choice the user makes clears it.
    var providerPickedForMe: Bool {
        get { defaults.object(forKey: "providerPickedForMe") as? Bool ?? false }
        set { defaults.set(newValue, forKey: "providerPickedForMe") }
    }
    var pickingFirstModel = false
    @Published var driveConsent: Bool {
        didSet {
            defaults.set(driveConsent, forKey: "driveConsent")
            // The user decided about Drive here: the one-time Drive step has nothing left to ask.
            driveStepShown = true
            if !driveConsent && mode == .drive { mode = .background }
            // No pick: Drive is the default once it is allowed (DriveDefault.startMode), now as at the next start.
            if driveConsent && !modeChosen && mode == .background { mode = .drive }
        }
    }
    /// The user picked a mode (Settings, the popover, History, the Drive
    /// step). Without a pick the app runs Drive once it is allowed
    /// (DriveDefault.startMode). A mode set by code (Drive consent turned
    /// off) is not a pick.
    @Published var modeChosen: Bool { didSet { defaults.set(modeChosen, forKey: DriveDefault.chosenKey) } }
    /// The one-time Drive step was shown, answered or closed (DriveDefault.offersStep).
    @Published var driveStepShown: Bool { didSet { defaults.set(driveStepShown, forKey: DriveDefault.stepShownKey) } }
    /// Asks macOS for Input Monitoring, which Drive needs to stop at a touch
    /// of the mouse or keyboard. A seam: tests never raise the system prompt.
    var requestInputMonitoring: () -> Void = {
        if !UserInputTap.ensureListenAccess() { PermissionsModel.open("Privacy_ListenEvent") }
    }
    /// Ask before sending, deleting, paying or entering credentials (default
    /// on). Off: Freefall asks only before quitting an app or closing a window
    /// or tab. Sent to the brain in session.create.
    @Published var confirmRisky: Bool { didSet { defaults.set(confirmRisky, forKey: "confirmRisky"); captureChanged(oldValue != confirmRisky) } }
    @Published var countdown: Int {
        didSet {
            let clamped = min(10, max(1, countdown))
            if clamped != countdown {
                countdown = clamped
                return
            }
            defaults.set(countdown, forKey: "countdown")
            session?.confirmCountdown = Double(countdown)
        }
    }
    @Published var showBuddy: Bool { didSet { defaults.set(showBuddy, forKey: "showBuddy"); overlay.model.visible = showBuddy } }
    @Published var followCursor: Bool { didSet { defaults.set(followCursor, forKey: "followCursor"); overlay.model.followPointer = followCursor } }
    @Published var speed: Double { didSet { defaults.set(speed, forKey: "speed") } }
    @Published var letModelSeeFreefall: Bool { didSet { defaults.set(letModelSeeFreefall, forKey: "seeFreefall") } }
    /// Settings > Privacy: black out password manager windows in every frame (on by default).
    @Published var hidePasswordManagers: Bool {
        didSet {
            defaults.set(hidePasswordManagers, forKey: "hidePasswordManagers")
            captureChanged(oldValue != hidePasswordManagers)
        }
    }
    /// Drawings (Settings > General): the model may draw on screen, sees its
    /// own drawings in the frames (on by default, so it can check them), and
    /// the companion glides at this speed.
    @Published var drawingOn: Bool {
        didSet { defaults.set(drawingOn, forKey: "drawingOn"); overlay.drawing.store.setPaused(!drawingOn) }
    }
    @Published var drawingsVisible: Bool {
        didSet {
            defaults.set(drawingsVisible, forKey: "drawingsVisible")
            overlay.drawing.setVisibleToModel(drawingsVisible)
            captureChanged(oldValue != drawingsVisible)
        }
    }
    @Published var cursorSpeed: Theme.Buddy.Speed {
        didSet { defaults.set(cursorSpeed.rawValue, forKey: "cursorSpeed"); Theme.Buddy.speed = cursorSpeed }
    }
    @Published var onboarded: Bool { didSet { defaults.set(onboarded, forKey: "onboarded") } }
    /// Setup finished and no task was asked yet: the command box opens with
    /// the first-task card once the session connects (FirstTask). Set only by
    /// finishing setup, so an older install never sees the card.
    @Published var firstTaskPending: Bool { didSet { defaults.set(firstTaskPending, forKey: "firstTaskPending") } }
    /// The first task was refused for a missing permission: the card says
    /// which, with the button for exactly that page (FirstTask.fix).
    @Published var firstTaskFix: FirstTask.Fix?
    /// Its button found a macOS alert already open and brought it forward: the card says to answer it first.
    @Published var firstTaskAlertWaiting = false
    /// The box opened for the first task in this launch (once per launch).
    var firstTaskBoxOpened = false
    /// The task that ended the card: its result is written in the answer card
    /// when it ends without saying anything (FirstTask.result).
    var firstTaskWatch: (title: String, id: String?, dryRun: Bool, answerBefore: String?)?
    /// `screen` (default): the whole display goes to the model. `app`: Private
    /// mode, only `privateApp`'s windows.
    @Published var captureMode: CaptureMode { didSet { defaults.set(captureMode.rawValue, forKey: "captureMode"); captureChanged(oldValue != captureMode) } }
    @Published var privateApp: String { didSet { defaults.set(privateApp, forKey: "privateApp"); captureChanged(oldValue != privateApp && captureMode == .app) } }
    /// The companies the user accepted in the disclosure (what Freefall
    /// sends, and to whom). Stored as a set, so turning Live on or switching
    /// the model to a company not in it asks again before any frame or audio
    /// goes there.
    @Published var consent: Disclosure.Consent {
        didSet {
            defaults.set(consent.stored, forKey: "disclosureRecipients")
            if consent.accepted != nil { defaults.set(consent.scope, forKey: "disclosureScope") }
        }
    }
    /// Live was asked for, but its company is not accepted yet: the
    /// disclosure names it, and accepting turns Live on.
    @Published var wantsLive = false
    /// Who receives data right now (with the Live model while Live is on or asked for).
    var shownRecipients: [String] { recipients(includeLive: live || wantsLive) }
    /// Accepted, and the acceptance covers everyone who would receive data now.
    /// No frame is sent before this (connect() waits for it).
    var disclosureAccepted: Bool { consent.covers(shownRecipients) }
    /// Set when something wanted to connect before the disclosure was accepted.
    @Published var needsDisclosure = false {
        didSet { disclosureAskedFor = needsDisclosure ? consent.unaccepted(shownRecipients) : [] }
    }
    /// The companies that request named, so another pick in Settings can tell
    /// a new question from the one already asked.
    private var disclosureAskedFor: [String] = []
    /// Settings > Models shows Retry: the brain did not answer, or nothing
    /// runs because the disclosure was closed without an answer (Retry asks again).
    var offersRetry: Bool {
        if case .unreachable = status { return true }
        return status == .off && needsDisclosure
    }
    /// Shows the disclosure window (set by the app delegate).
    var showDisclosure: () -> Void = {}

    /// The user picks a mode (Settings, the popover, History, the Drive step).
    func chooseMode(_ m: InputMode) {
        modeChosen = true
        mode = m
    }

    /// Show the one-time Drive step before tasks start (DriveDefault.offersStep).
    var offersDriveStep: Bool {
        DriveDefault.offersStep(chosen: modeChosen, driveConsent: driveConsent, shown: driveStepShown)
    }

    /// The Drive step's buttons. Only "Use Drive" allows Drive: it is the
    /// user's own yes, never assumed. Either answer is a pick.
    func answerDriveStep(useDrive: Bool) {
        driveStepShown = true
        if useDrive {
            driveConsent = true
            chooseMode(.drive)
            requestInputMonitoring()
        } else {
            chooseMode(.background)
        }
    }

    /// The Drive step's window closed, by a button or its close button.
    /// Unanswered: Background, no consent, and the step is not shown again.
    /// True when it was closed unanswered. The caller then connects when
    /// `connectsAfterDriveStep`.
    @discardableResult
    func driveStepClosed() -> Bool {
        let unanswered = offersDriveStep
        if unanswered { driveStepShown = true }
        return unanswered
    }

    /// After the Drive step closes: connect, unless a session is already open
    /// or opening. An answer's mode change reconnects a session that was open
    /// (the onboarding dry run); a second connect would drop it.
    var connectsAfterDriveStep: Bool { session == nil && status != .connecting }

    @Published var autoStartBrain: Bool { didSet { defaults.set(autoStartBrain, forKey: "autoStartBrain") } }
    /// Settings > Startup: check GitHub for a signed newer release once a day.
    /// Off by default: until it is on, or the user clicks "Check for Updates...",
    /// Freefall makes no update request. It only tells; it never downloads by itself.
    @Published var updateDaily: Bool { didSet { defaults.set(updateDaily, forKey: "updateDailyCheck") } }
    /// Set by the update controller: one line in the popover when the daily check found a release.
    @Published var updateNote: String?
    /// Told after each brain start (updates: two failures in a row offer the previous version).
    var brainHealth: (Bool) -> Void = { _ in }
    /// The popover's "Download…" on the update note (set by the app delegate).
    var openUpdate: () -> Void = {}
    /// "Voice stays on this Mac": speech-to-text on a local Whisper server (README: Voice that stays on your Mac).
    @Published var voiceLocal: Bool { didSet { defaults.set(voiceLocal, forKey: "voiceLocal") } }
    /// Spoken language, ISO 639-1 ("" = detect).
    @Published var voiceLanguage: String { didSet { defaults.set(voiceLanguage, forKey: "voiceLanguage") } }
    /// How much pointer motion counts as "you took control" in Drive and Dry-run.
    @Published var pointerTolerance: PointerTolerance {
        didSet {
            defaults.set(pointerTolerance.rawValue, forKey: "pointerTolerance")
            if pointerTolerance != oldValue, session != nil { connect() }  // the input tap reads it at session start
        }
    }

    // Spoken replies (Settings > Voice). Applied to the next session.
    @Published var voiceOn: Bool { didSet { defaults.set(voiceOn, forKey: "voiceOn"); speechChanged() } }
    @Published var voiceEngine: SpeechSettings.Engine { didSet { defaults.set(voiceEngine.rawValue, forKey: "voiceEngine"); speechChanged() } }
    @Published var voiceName: String { didSet { defaults.set(voiceName, forKey: "voiceName"); speechChanged() } }
    @Published var voiceRate: Double { didSet { defaults.set(voiceRate, forKey: "voiceRate"); speechChanged() } }

    /// The Live model's voice plays only with Speak replies on (opt-in, off by
    /// default) and never in a quiet session. Never while `Freefall.voiceOutput`
    /// is off: Live then replies in text.
    var liveVoice: Bool { Freefall.voiceOutput && voiceOn && !quietSessions }

    var speechSettings: SpeechSettings {
        SpeechSettings(enabled: voiceOn, engine: voiceEngine, voice: voiceName.isEmpty ? nil : voiceName, rate: voiceRate)
    }

    /// The running session keeps its engine; swap it for the new settings.
    func speechChanged() {
        session?.speakLive = liveVoice
        // No voice output: no speaker, and the OpenAI key is not read for one.
        guard Freefall.voiceOutput else { return }
        session?.setSpeech(speechSettings, key: { KeychainStore.read(account: "OPENAI_API_KEY") })
    }

    /// "Play a test reply" (onboarding and Settings > Voice): one fixed line in
    /// the picked voice. No microphone, no brain. The cloud voice sends only
    /// this line to OpenAI, and only with its key saved; otherwise it plays on this Mac.
    static let testReplyText = "Hi, I'm Freefall. Hold the talk keys and tell me what to do."
    var testVoice: SpeechEngine?

    func playTestReply(_ text: String = AppState.testReplyText) {
        guard Freefall.voiceOutput else { return }
        testVoice?.stop()
        var s = speechSettings
        s.enabled = true
        testVoice = Speech.make(s, openAIKey: { KeychainStore.read(account: "OPENAI_API_KEY") })
        testVoice?.speak(text)
    }

    /// Opens onboarding again (Settings > General). Set by the app delegate.
    var runOnboarding: () -> Void = {}

    /// Shortcuts, microphone and memory (one JSON value in UserDefaults).
    @Published var companion: CompanionSettings {
        didSet {
            companion.save(to: defaults)
            if companion.talk != oldValue.talk {
                defaults.set(true, forKey: CompanionSettings.talkMovedKey)
            }
            if companion.talk != oldValue.talk || companion.stop != oldValue.stop || companion.open != oldValue.open {
                shortcutsChanged?()
            }
            if companion.memoryEnabled != oldValue.memoryEnabled { sendMemory() }
        }
    }
    /// Set by the app delegate: re-register the global shortcuts.
    var shortcutsChanged: (() -> Void)?
    /// A shortcut another app or macOS already holds, in plain words.
    @Published var shortcutNote: String?
    /// Why the open shortcut does not work on this Mac (set when shortcuts
    /// are registered); nil when it works. Settings and onboarding show it.
    @Published var openShortcutNote: String?
    /// The open shortcut, only when it works on this Mac.
    var workingOpenShortcut: Shortcut? { openShortcutNote == nil ? companion.open : nil }
    /// Set on the launch where a saved ⌃Space was changed to ⌃⇧Space.
    @Published var talkMovedNote: String?
    /// The latest answer Freefall gave in words (Copy / Insert).
    @Published var answer: String?
    @Published var answerNote: String?
    /// The card holds what went wrong (an error, a lost connection), not an
    /// answer: it says so and offers no Insert.
    @Published var answerIsProblem = false
    /// Tries the brain again by itself after the connection drops.
    let reconnectPolicy = ReconnectPolicy()
    /// The try in progress after a drop; 0 when connected or not recovering.
    private(set) var reconnectAttempt = 0
    private var reconnectWork: DispatchWorkItem?
    let memory: MemoryStore
    let loginItem: LaunchAtLogin
    let microphones: AudioInputListing
    var pasteboard: PasteboardWriting = SystemPasteboard()

    @Published var status: ConnectionStatus = .off
    @Published var label: BuddyState = .idle
    @Published var tasks: [TaskRecord] = []
    @Published var draft = ""
    @Published var listening = false
    @Published var live = false
    @Published var liveDetail: String?
    /// Why the last Live start failed, from the brain's live.state; shown
    /// under the Live switch until Live is turned on again.
    @Published var liveError: String?
    /// The brain said Live is on (live.state on=true) since the last start:
    /// a later on=false with an error is a dropped session, not a failed start.
    var liveRan = false
    /// The model that transcribes on this Mac (LocalSpeechModel id); "" = in the cloud.
    @Published var speechModel: String {
        didSet {
            guard speechModel != oldValue else { return }
            defaults.set(speechModel, forKey: "speechModel")
            if !speechModel.isEmpty && live { endLive(notify: true) }
            brainSettingsChanged()
        }
    }
    @Published var liveProvider: String { didSet { defaults.set(liveProvider, forKey: "liveProvider") } }
    /// One line about the brain: who runs it, or what went wrong, in plain words.
    @Published var brainNote: String?
    /// "Use my ChatGPT plan": is the user's Codex CLI there and signed in (category only).
    @Published var chatgptSignIn: ChatGPTPlan.SignIn = .unchecked
    /// Onboarding's "Signed in on this Mac": each agent CLI's own status check (category only).
    @Published var agentAccounts: [AgentCLI: AgentAccount] = [:]
    /// The onboarding page a first run left off on (`OnboardingStep.key`), so a
    /// relaunch (macOS asks to quit and reopen after Screen Recording) resumes there.
    var onboardingResumeStep: String? {
        get { defaults.string(forKey: "onboardingStep") }
        set { defaults.set(newValue, forKey: "onboardingStep") }
    }
    /// The first-run dry run: nil = not run, else what happened.
    @Published var demo: DemoState = .idle
    /// The first look (onboarding's agent page): running now. While it is,
    /// sessions capture nothing and the brain runs the Demo model with no key.
    var firstLook = false
    /// What the first look did, for the agent page.
    @Published var firstLookState: DemoState = .idle
    /// Milliseconds from the button to the task's end, shown on the agent page.
    @Published var firstLookMS: Int?
    var firstLookTaskID: String?
    var firstLookStarted: TimeInterval?

    enum DemoState: Equatable { case idle, running, done(planned: Int, said: String), failed(String) }

    let defaults: UserDefaults
    let overlay = OverlayController()
    let brain = BrainProcess()
    /// Keychain read for the brain we start; `--self-test` reads nothing.
    var brainKeys: ([String]) -> [String: String] = { KeychainStore.keys(for: $0) }
    /// The account names saved in the Keychain (no values); `--self-test` lists none.
    var savedKeyAccounts: () -> [String] = { KeychainStore.accounts() }
    /// Is a key saved for this account (existence only); `--shot` answers without the Keychain.
    var keyIsSaved: (String) -> Bool = { AppState.keyPresence.has($0) }
    /// Remembered for a few seconds: the popover's model card asks on every redraw.
    static let keyPresence = KeyPresence(lookup: { KeychainStore.has(account: $0) })
    /// This app's own grants, read without prompting; replaced in tests.
    var readPermissions: () -> InputReadiness.Permissions = { PermissionsModel.current }
    /// Models Ollama has pulled on this Mac (loopback only, no proxy); replaced in tests.
    lazy var listOllamaModels: (@escaping ([String]) -> Void) -> Void = { [unowned self] done in
        AppState.pulledOllamaModels(baseURL: self.localBaseURL, done: done)
    }
    /// `codex login status` into `chatgptSignIn`; replaced in tests (no process runs).
    lazy var checkCodexSignIn: (@escaping () -> Void) -> Void = { [unowned self] done in
        self.checkChatGPTPlan(then: done)
    }
    /// "Sign in with ChatGPT": where `codex login` stands.
    @Published var chatgptSigningIn: ChatGPTPlan.SignInProgress = .idle
    var cancelChatGPTSignIn: (() -> Void)?
    /// Runs `codex login`; replaced in tests (no process, no browser). Calls
    /// `page` with a sign-in link it printed and `done(exit code, timed out)`
    /// on the main queue; returns a cancel action.
    lazy var runCodexLogin: (CodexLaunch, @escaping (URL) -> Void, @escaping (Int32?, Bool) -> Void) -> () -> Void
        = { launch, page, done in AppState.codexLogin(launch, page: page, done: done) }
    /// Where `codex` is and what it runs with; nil when it is not installed. Replaced in tests.
    lazy var findCodex: () -> CodexLaunch? = { AppState.codexLaunch() }
    /// Restart our brain so its Codex app-server reads a new sign-in; replaced in tests.
    lazy var restartBrainForNewSignIn: () -> Void = { [unowned self] in
        endSessionForBrainStop()
        DispatchQueue.global().async { [self] in
            brain.stop()
            DispatchQueue.main.async { self.connect() }  // connect() still waits for the disclosure
        }
    }
    /// Writes what the app found for `freefall-client doctor`; replaced in tests so no file is written.
    var recordReadiness: (InputReadiness.Status) -> Void = { InputReadiness.write($0) }
    /// `--self-test` sessions: no screen capture (plain gray frames instead),
    /// no input tap, no Drop flight and no voice, so its dry run asks for no
    /// permission, records nothing, draws nothing on screen and stays silent.
    var quietSessions = false
    var pendingText: [PendingText] = []
    var forcedMode: InputMode?
    var session: ClientSession?
    let mic: any MicrophoneStreaming
    var audioSeq: UInt32 = 0
    /// Monotonic clock for the microphone arrival watchdog; replaced in tests.
    var audioClock: () -> TimeInterval = { ProcessInfo.processInfo.systemUptime }
    /// Runs repeated audio arrival checks while capture is active; returns a
    /// cancel function. Replaced in tests so no timer runs.
    var startAudioWatch: (@escaping () -> Void) -> () -> Void = { tick in
        let timer = Timer.scheduledTimer(withTimeInterval: 0.25, repeats: true) { _ in tick() }
        return { timer.invalidate() }
    }
    private var audioWatch = MicrophoneAudioWatch()
    private let audioWatchLock = NSLock()
    private var stopAudioWatch: (() -> Void)?
    private var audioGeneration = 0
    private var audioWarningShowing = false
    static let noAudioWarning = "No microphone audio"
    var confirmStarted: [String: Date] = [:]
    /// The brain session task and command ids belong to (set on connect).
    var brainSession: String?
    /// Set once in init: see `saveHistory`.
    var persistsHistory = true

    /// `store`: where settings persist (default: `AppState.store`, read once here).
    init(store: UserDefaults = AppState.store, memory: MemoryStore = MemoryStore(),
         loginItem: LaunchAtLogin = LaunchAtLogin(), microphones: AudioInputListing = CoreAudioInputs(),
         mic: any MicrophoneStreaming = MicStreamer()) {
        self.defaults = store
        self.memory = memory
        self.loginItem = loginItem
        self.microphones = microphones
        self.mic = mic
        let d = store
        // Not ⌃Space on a Mac where macOS switches the input source on it: the
        // default, and a saved ⌃Space once (the popover says so). Sample and
        // self-test settings keep the plain default.
        var talkMoved = false
        if d === UserDefaults.standard {
            let loaded = CompanionSettings.load(from: d, symbolicHotKeys: AppState.symbolicHotKeys,
                                                keyboardSources: AppState.keyboardSources)
            companion = loaded.settings
            talkMoved = loaded.moved
        } else {
            companion = CompanionSettings.load(from: d)
        }
        // Drive is the default (DriveDefault): a picked mode stays, else Drive
        // once it is allowed, else Background. The chosen flag is saved now, so
        // a mode code saves later (Drive consent off) never reads as a pick.
        let storedMode = d.string(forKey: "mode")
        let picked = DriveDefault.chosen(flag: d.object(forKey: DriveDefault.chosenKey) as? Bool, storedMode: storedMode)
        d.set(picked, forKey: DriveDefault.chosenKey)
        modeChosen = picked
        driveStepShown = d.bool(forKey: DriveDefault.stepShownKey)
        mode = DriveDefault.startMode(stored: storedMode, chosen: picked, driveConsent: d.bool(forKey: "driveConsent"))
        brainURL = d.string(forKey: "brainURL") ?? Freefall.defaultBrainURL
        allowedLANBrainHost = d.string(forKey: "allowedLANBrainHost")
        if let saved = d.string(forKey: "provider") {
            provider = saved
            model = BrainLaunch.provider(named: saved).resolvedModel(d.string(forKey: "model"))
        } else if Self.existingInstall(d) {
            // An install from before the first-model pick saved the provider
            // only when it changed: its implicit choice was OpenAI. Keep it
            // (and save it), so the consent it gave names the same company.
            let kept = d.string(forKey: "model") ?? "gpt-6-luna"
            provider = "OpenAI"
            model = kept
            d.set("OpenAI", forKey: "provider")
            d.set(kept, forKey: "model")
        } else {
            // Never chosen: the first model that works with what is already on
            // this Mac (saved keys now; the Codex and Ollama checks refine it
            // in pickFirstModel). Nothing is sent before the disclosure names
            // this provider's company.
            let first = ModelChoice.firstWorking(keySaved: { AppState.keyPresence.has($0) }, chatgpt: .unchecked,
                                                 ollamaModels: [])
            provider = first.provider
            model = first.model
            // didSet does not run in init: save the pick, or the next launch
            // would see an existing install and fall back to OpenAI.
            d.set(first.provider, forKey: "provider")
            d.set(first.model, forKey: "model")
            d.set(true, forKey: "providerPickedForMe")
        }
        driveConsent = d.bool(forKey: "driveConsent")
        confirmRisky = d.object(forKey: "confirmRisky") as? Bool ?? true
        let storedCountdown = d.object(forKey: "countdown") as? Int ?? 3
        countdown = min(10, max(1, storedCountdown))
        showBuddy = d.object(forKey: "showBuddy") as? Bool ?? true
        followCursor = d.object(forKey: "followCursor") as? Bool ?? true
        speed = d.object(forKey: "speed") as? Double ?? 0.5
        letModelSeeFreefall = d.bool(forKey: "seeFreefall")
        hidePasswordManagers = d.object(forKey: "hidePasswordManagers") as? Bool ?? true
        drawingOn = d.object(forKey: "drawingOn") as? Bool ?? true
        drawingsVisible = d.object(forKey: "drawingsVisible") as? Bool ?? true
        cursorSpeed = Theme.Buddy.Speed(rawValue: d.string(forKey: "cursorSpeed") ?? "") ?? .normal
        onboarded = d.bool(forKey: "onboarded")
        firstTaskPending = d.bool(forKey: "firstTaskPending")
        captureMode = CaptureMode(rawValue: d.string(forKey: "captureMode") ?? "") ?? .defaultMode
        privateApp = d.string(forKey: "privateApp") ?? ""
        consent = Disclosure.Consent()
        speechModel = LocalSpeechModel.named(d.string(forKey: "speechModel"))?.id ?? ""
        liveProvider = LiveProviders.forApp(d.string(forKey: "liveProvider"))
        autoStartBrain = d.object(forKey: "autoStartBrain") as? Bool ?? true
        updateDaily = d.bool(forKey: "updateDailyCheck")  // off unless turned on
        voiceLocal = d.bool(forKey: "voiceLocal")
        voiceLanguage = d.string(forKey: "voiceLanguage") ?? ""
        // Answers are written on screen; speaking them is opt-in (off until turned on).
        // Without voice output a saved "on" from an earlier version is ignored.
        voiceOn = Freefall.voiceOutput && (d.object(forKey: "voiceOn") as? Bool ?? false)
        voiceEngine = SpeechSettings.Engine(rawValue: d.string(forKey: "voiceEngine") ?? "") ?? .system  // cloud is opt-in
        voiceName = d.string(forKey: "voiceName") ?? ""
        voiceRate = d.object(forKey: "voiceRate") as? Double ?? 0.5
        pointerTolerance = PointerTolerance(rawValue: d.string(forKey: "pointerTolerance") ?? "") ?? .standard
        // Only the app's own store reads and writes the task history file: a
        // test's AppState never touches the user's history (public #1445).
        persistsHistory = store === AppState.store
        tasks = persistsHistory ? HistoryStore.load() : []
        // Before the set existed a plain flag was stored. An old `true`
        // counts as accepted for the current recipients (Live off): turning
        // Live on, or a new company, asks again.
        // No stored scope: accepted before the disclosure named covered-window text (scope 1).
        consent = Disclosure.Consent.load(stored: d.stringArray(forKey: "disclosureRecipients"),
                                          legacyAccepted: d.bool(forKey: "disclosureAccepted"),
                                          legacyRecipients: { self.recipients(includeLive: false) },
                                          scope: d.object(forKey: "disclosureScope") as? Int)
        if d.object(forKey: "disclosureAccepted") != nil {
            d.set(consent.stored, forKey: "disclosureRecipients")
            d.removeObject(forKey: "disclosureAccepted")
        }
        if talkMoved { talkMovedNote = SystemShortcuts.movedNote() }
        Theme.Buddy.speed = cursorSpeed  // didSet does not run in init
        overlay.drawing.setVisibleToModel(drawingsVisible)
        if !drawingOn { overlay.drawing.store.setPaused(true) }
        retireUnfinishedTasks()  // tasks left running at the last quit: the brain that ran them is gone
    }

    /// macOS's own shortcut table and enabled keyboards (read-only preferences).
    static var symbolicHotKeys: [String: Any]? {
        UserDefaults(suiteName: "com.apple.symbolichotkeys")?.dictionary(forKey: "AppleSymbolicHotKeys")
    }
    static var keyboardSources: Int {
        SystemShortcuts.keyboardSources(
            UserDefaults(suiteName: "com.apple.HIToolbox")?.array(forKey: "AppleEnabledInputSources") as? [[String: Any]])
    }

    var providerSpec: String { BrainLaunch.spec(provider: provider, model: model) }

    /// Voice flags for the brain we start (a brain someone else runs keeps its own).
    /// The voice is set to stay on this Mac: the Whisper server or a speech
    /// model downloaded in Settings > Voice. Live, which streams the mic, stays off.
    var voiceKeptLocal: Bool { voiceLocal || !speechModel.isEmpty }
    var brainArguments: [String] { BrainLaunch.Voice(local: voiceLocal, language: voiceLanguage, model: speechModel).serveArguments }

    /// What the connected brain says about its speech-to-text
    /// (`session.created.voice_local`); nil before it says so or for an older brain.
    @Published var brainReportsVoiceLocal: Bool?
    /// The planner, safety check and speech-to-text the connected brain
    /// reported (`session.created`; speech-to-text only when it leaves the
    /// Mac). A brain the app did not start can use other companies than the
    /// settings say, so the disclosure names these too (public #1250).
    @Published var brainReportsSpecs: [String] = []
    /// The planner and safety check among them: the jobs that get the screen.
    /// A server of theirs counts as this Mac only when the brain also reports
    /// `screen_local` (`Disclosure.screenRecipient`): it may read another
    /// address than the app does.
    @Published var brainReportsScreenSpecs: [String] = []
    /// The connected brain's speech-to-text, when it leaves the Mac.
    @Published var brainReportsSpeech: String?
    /// The connected brain runs on this Mac and says no frame or app text
    /// leaves it (`session.created.screen_local`); nil before it says so.
    @Published var brainReportsScreenLocal: Bool?

    /// True only when the connected brain reported that the voice stays on
    /// this Mac: what the disclosure says, and what drops the Live model's
    /// company from the recipients. The setting alone never counts.
    var voiceStaysLocal: Bool { BrainLaunch.Voice.staysLocal(brainReported: brainReportsVoiceLocal) }

    /// "Voice stays on this Mac" turned on or off: Live streams the microphone
    /// to its model, so turning it on ends Live; then restart our brain.
    func setVoiceLocal(_ on: Bool) {
        voiceLocal = on
        if on && live { endLive(notify: true) }
        brainSettingsChanged()
    }

    // MARK: - What leaves the Mac

    /// Who receives data: the model's company, the Live model's (only while
    /// Live is on), OpenAI when its key is saved (speech-to-text and the
    /// safety check), and whoever the connected brain reported it uses.
    func recipients(includeLive: Bool) -> [String] {
        Disclosure.recipients(provider: provider, model: model, liveProvider: includeLive ? LiveProviders.forApp(liveProvider) : nil,
                              openAIKey: KeychainStore.has(account: "OPENAI_API_KEY"), localBaseURL: localBaseURL,
                              voiceLocal: voiceStaysLocal, decider: deciderSpec,
                              brainSpecs: brainReportsSpecs,
                              baseURL: { self.brainBaseURL(vendor: $0) },
                              screenSpecs: brainReportsScreenSpecs, screenLocal: brainReportsScreenLocal)
    }

    /// The indicator names the voice alone (`Disclosure.onlyVoiceLeaves`).
    var onlyVoiceLeaves: Bool {
        Disclosure.onlyVoiceLeaves(recipients: recipients(includeLive: live), stt: brainReportsSpeech,
                                   screenLocal: brainReportsScreenLocal, live: live,
                                   cloudReplies: speechSettings.enabled && speechSettings.engine == .openai,
                                   baseURL: { self.brainBaseURL(vendor: $0) })
    }

    /// Where the Local (Ollama) model runs, as the brain will read it.
    var localBaseURL: String? { brainBaseURL(vendor: "ollama") }

    /// What the connected brain says its safety checker is
    /// (`session.created.decider`); nil before it says so.
    @Published var brainReportsDecider: String?

    /// The safety checker: what the connected brain reported, else what the
    /// brain the app starts will read (environment, then its config file).
    var deciderSpec: String? {
        if let reported = brainReportsDecider { return reported }
        return Disclosure.deciderSpec(env: ProcessInfo.processInfo.environment, configText: brainConfigText)
    }

    var brainConfigText: String? {
        let config = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent(".config/freefall/config.toml")
        return try? String(contentsOf: config, encoding: .utf8)
    }

    /// A vendor's custom base URL as the brain will read it (environment, then
    /// its config file); nil for the company's own API. The onboarding key
    /// check sends the key there, as the brain will.
    func brainBaseURL(vendor: String) -> String? {
        Disclosure.baseURL(vendor: vendor, env: ProcessInfo.processInfo.environment, configText: brainConfigText)
    }

    /// Who receives per-app notes (the planner only), named like the disclosure.
    var notesRecipient: String? {
        Disclosure.notesRecipient(provider: provider, model: model, localBaseURL: localBaseURL)
    }

    var disclosureText: String {
        Disclosure.firstRun(recipients: shownRecipients, voiceLocal: voiceStaysLocal, memoryOn: companion.memoryEnabled)
    }

    var disclosureModelLine: String {
        Disclosure.plannerModelLine(provider: provider, model: model)
    }

    /// The app Private mode shares, nil when none is picked.
    var sharedApp: String? { privateApp.isEmpty ? nil : privateApp }

    var menuBarActivity: MenuBarActivity {
        MenuBarActivity(label: status == .connected ? label : .idle, microphoneOpen: listening || live)
    }

    /// The streaming indicator line, while connected.
    var sendingText: String {
        Disclosure.indicator(capture: captureMode, targetApp: sharedApp, recipients: recipients(includeLive: live),
                             active: menuBarActivity.isActive, voiceLocal: voiceStaysLocal, voiceOnly: onlyVoiceLeaves)
    }

    /// Apps Private mode can share: running apps with a Dock icon, not Freefall.
    static func shareableApps() -> [String] {
        let own = ProcessInfo.processInfo.processIdentifier
        let names = NSWorkspace.shared.runningApplications
            .filter { $0.activationPolicy == .regular && $0.processIdentifier != own }
            .compactMap(\.localizedName)
        return Array(Set(names)).sorted { $0.localizedCaseInsensitiveCompare($1) == .orderedAscending }
    }

    /// A capture change takes effect on a fresh session.
    func captureChanged(_ changed: Bool) {
        guard changed, session != nil else { return }
        connect()
    }

    /// Someone who accepted the disclosure before its scope widened (it now
    /// names the text and controls of the app they ask Freefall to use, even
    /// under another window) sees it once more. The session goes on as
    /// before meanwhile: no covered-window text is sent until they accept
    /// (ClientSession.coveredTextAllowed reads `consent.coversScope`).
    func askWiderScopeOnce() {
        guard consent.acceptedNarrowerScope,
              defaults.integer(forKey: "disclosureScopeAsked") < Disclosure.consentScope else { return }
        defaults.set(Disclosure.consentScope, forKey: "disclosureScopeAsked")
        showDisclosure()
    }

    func acceptDisclosure() {
        let wanted = needsDisclosure  // something tried to connect before
        let liveWanted = wantsLive
        consent.accept(shownRecipients)
        needsDisclosure = false
        wantsLive = false
        if liveWanted {
            setLive(true)  // connects too when needed
        } else if wanted || !pendingText.isEmpty || demo == .running {
            connect()
        }
    }

    /// Shown under the disclosure when it comes back: the companies added
    /// since the user last agreed (nil on the first run).
    var disclosureNewLine: String? {
        consent.accepted == nil ? nil : Disclosure.newRecipientsLine(consent.unaccepted(shownRecipients))
    }

    var menuBarTitle: String {
        Disclosure.menuBarTitle(capture: captureMode, targetApp: sharedApp, recipients: recipients(includeLive: live),
                                active: menuBarActivity.isActive, voiceOnly: onlyVoiceLeaves)
    }

    /// What the session gets: Demo forces dry run whatever the mode switch says.
    var effectiveMode: InputMode {
        BrainLaunch.effectiveMode(requested: forcedMode ?? mode, provider: provider, driveConsent: driveConsent)
    }

    /// Keychain accounts handed to the brain we start, as environment variables
    /// of that process only: the selected provider's, the Live model's, and
    /// OpenAI's (speech-to-text, safety checker). Read only for our own brain.
    var keyAccountsForBrain: [String] {
        BrainLaunch.brainKeyAccounts(provider: provider, liveProvider: LiveProviders.forApp(liveProvider))
    }

    /// The brain URL as Settings > Brain checks it (plain ws:// rules).
    var brainURLCheck: BrainLaunch.URLCheck {
        BrainLaunch.checkSessionURL(brainURL, allowedLANHost: allowedLANBrainHost)
    }

    /// Always visible in Settings > Brain and the popover while the URL
    /// points away from this Mac: frames go to that machine. No token, key
    /// or query from the URL is in it.
    var remoteBrainNote: String? {
        guard case .ok(let url) = brainURLCheck else { return nil }
        return BrainLaunch.remoteNote(url)
    }

    /// The note for the session that is open now (the URL field may have
    /// been edited since): the popover shows it while connected.
    var connectedRemoteNote: String? {
        session.flatMap { BrainLaunch.remoteNote($0.config.brainURL) }
    }

    /// The LAN host Settings > Brain may offer to allow for plain ws://.
    var lanHostAwaitingAllow: String? {
        if case .plainLANNotAllowed(let host) = brainURLCheck { return host }
        return nil
    }

    /// What to say when the app uses a brain it did not start.
    var externalBrainNote: String {
        let account = BrainLaunch.provider(named: provider).keyAccount
        return BrainLaunch.externalBrainNote(brainURL: brainURL, provider: provider,
                                             keySaved: account.map { KeychainStore.has(account: $0) } ?? false)
    }

    /// Checks this app's own permissions for a request, records what it found
    /// for `freefall-client doctor`, and returns the problem that stops the request.
    /// `--self-test` sessions use gray frames and ask for nothing, so nothing stops them.
    func checkReadiness(for input: InputReadiness.Input) -> InputReadiness.Problem? {
        let permissions = currentPermissions()
        recordStatus(permissions)
        return readinessProblem(permissions, for: input)
    }

    /// `checkReadiness` without writing the status file: the talk key writes
    /// it after the overlay already shows the press.
    func readinessProblem(_ permissions: InputReadiness.Permissions,
                          for input: InputReadiness.Input) -> InputReadiness.Problem? {
        guard !quietSessions else { return nil }
        return InputReadiness.blocking(permissions, for: input)
    }

    /// The grants macOS reports, plus whether this session's capture just
    /// delivered a real frame: the Screen Recording preflight can say no
    /// while capture works, and a frame is the better evidence.
    func currentPermissions(now: Date = Date()) -> InputReadiness.Permissions {
        var p = readPermissions()
        p.screenFramesSeen = InputReadiness.framesSeen(lastFrame: session?.lastScreenFrameAt, now: now)
        return p
    }

    /// Writes the status file `freefall-client doctor` reads (no keys, no text).
    func recordStatus(_ permissions: InputReadiness.Permissions? = nil) {
        let account = BrainLaunch.provider(named: provider).keyAccount
        let key = account.map { keyIsSaved($0) ? "saved" : "missing" } ?? "not-needed"
        recordReadiness(InputReadiness.Status(checkedAt: Date(), appPath: Bundle.main.bundlePath,
                                              permissions: permissions ?? currentPermissions(), provider: provider,
                                              modelKey: key, talkShortcutProblem: shortcutNote))
    }

    /// Plain-words check before a real run: does the picked provider have a key?
    var missingKey: String? {
        let p = BrainLaunch.provider(named: provider)
        guard let account = p.keyAccount, !KeychainStore.has(account: account) else { return nil }
        return "\(p.name) needs a key. Paste it in Settings > Models."
    }

    /// The active task of this session. A record left "active" by an
    /// earlier session (the app or the brain quit mid-task) is history, not
    /// the current task, even while it is still among the newest 200.
    var current: TaskRecord? { TaskBook.activeIndex(session: brainSession, in: tasks).map { tasks[$0] } }
    var recent: [TaskRecord] { Array(tasks.filter { $0.state != "active" }.prefix(3)) }

    // MARK: - Session

    /// Writes the task history file, for the app's own store only (`persistsHistory`).
    private func saveHistory() {
        if persistsHistory { HistoryStore.save(tasks, session: brainSession) }
    }

    /// Tasks belong to one brain session and cannot resume on a new
    /// connection: when it ends (a reconnect, a mode change, a lost
    /// connection, or a new launch), an active or queued task is stopped
    /// instead of showing as running forever (public #1445).
    func retireUnfinishedTasks() {
        brainSession = nil
        var changed = false
        for i in tasks.indices where tasks[i].state == "active" || tasks[i].state == "queued" {
            tasks[i].state = "stopped"
            changed = true
        }
        if changed { saveHistory() }
    }

    /// Close the current session, if any, and retire its unfinished tasks.
    private func closeSession() {
        // A held Talk belongs to the session being closed. Invalidate its audio
        // callbacks before closing, even on the last frame of the first look.
        discardTalkOnDisconnect()
        let old = session
        session = nil
        old?.close()
        retireUnfinishedTasks()
    }

    private var connectionAttempt = UUID()

    /// Start the local brain if needed (and allowed), then open the session.
    func connect() {
        reconnectWork?.cancel()  // a connect now replaces a scheduled retry
        reconnectWork = nil
        let attempt = UUID()
        connectionAttempt = attempt
        closeSession()
        brainReportsVoiceLocal = nil  // the next brain says for itself
        brainReportsSpecs = []
        brainReportsScreenSpecs = []
        brainReportsSpeech = nil
        brainReportsScreenLocal = nil
        brainReportsDecider = nil
        // Nothing is captured or sent before the user accepted the disclosure.
        // The first look is the one exception: it captures nothing, its brain
        // runs the Demo model with no keys on this Mac (OnboardingFlow.firstLookAllowed).
        guard disclosureAccepted || firstLook else {
            status = .off
            // No session until the answer: Live must not keep the mic open.
            if live { endLive(notify: false) }
            needsDisclosure = true
            showDisclosure()
            return
        }
        askWiderScopeOnce()
        let check = brainURLCheck
        guard case .ok(let url) = check else {
            let why = BrainLaunch.refusal(check) ?? "Enter a valid ws:// or wss:// address in Settings > Brain."
            status = .unreachable(why)
            brainNote = why
            failPending(why)
            endLiveWithoutSession()
            return
        }
        if firstLook, !OnboardingFlow.firstLookAllowed(autoStartBrain: autoStartBrain, brainURL: url.absoluteString,
                                                       sessionOpen: false) {
            status = .off
            failPending("The first look needs Freefall to start its own brain on this Mac (Settings > Brain).")
            return
        }
        status = .connecting
        let local = BrainLaunch.localEndpoint(url.absoluteString) != nil
        guard autoStartBrain, local else {
            // Keys are never pushed to a brain we did not start. A brain on
            // another machine is always named, even while ours runs here.
            brainNote = brain.running && local ? nil : externalBrainNote
            openSession(at: url)
            return
        }
        brainNote = brain.running ? nil : "Starting the brain"
        ensureBrain(url.absoluteString) { [weak self] outcome in
            // A newer connect() owns the session now; this completion is stale.
            guard let self, self.connectionAttempt == attempt else { return }
            if case .failed = outcome { self.brainHealth(false) } else if outcome == .started { self.brainHealth(true) }
            switch outcome {
            case .started:
                self.brainNote = self.brain.movedNote  // nil unless another program held the port
                self.openSession(at: url)
            case .alreadyRunning where !self.brain.running:
                // Something this app did not start holds the brain's port: it
                // could be another user's process or a sandboxed app, so it
                // gets no session. A brain the user runs
                // on purpose works with "Start the brain automatically" off.
                let why = BrainLaunch.foreignListenerNote(url: url.absoluteString)
                self.brainNote = why
                self.status = .unreachable(why)
                self.failPending(why)
                self.endLiveWithoutSession()
            case .alreadyRunning:
                self.brainNote = nil
                self.openSession(at: url)
            case .failed(let why):
                self.brainNote = why
                self.status = .unreachable(why)
                self.failPending(why)
                self.endLiveWithoutSession()
                if self.reconnectAttempt > 0 { self.recover(after: why) }  // a retry that failed: the next one
            }
        }
    }

    /// Starts the brain we own (or finds one running), then calls `done` on
    /// the main queue; replaced in tests so no real brain starts.
    lazy var ensureBrain: (String, @escaping (BrainProcess.Outcome) -> Void) -> Void = { [unowned self] url, done in
        let accounts = self.brainAccounts
        let read = self.brainKeys
        self.brain.ensure(brainURL: url, providerSpec: self.brainProviderSpec, arguments: self.brainArguments,
                          keys: { read(accounts) }, done: done)
    }

    /// No session can open (the brain did not start, for example after a
    /// mode change reconnected Live): Live turns off and closes the mic
    /// instead of showing Listening with audio going nowhere.
    private func endLiveWithoutSession() {
        guard live else { return }
        endLive(notify: false)
        overlay.model.showError("No brain to talk to: Live is off")
    }

    /// A key or the model changed: restart the brain we started so it picks them up.
    func brainSettingsChanged() {
        // Before the first consent (a brain left from the first look), never
        // connect: connect() would ask for the disclosure, and accepting it
        // would start a capturing session before the permissions page. Stop the
        // brain; the first connect after the consent starts it with the chosen
        // model. Someone who consented before and now picks a new company goes
        // on below: connect() asks with that company named and starts nothing
        // until they accept (public #2050). The first onboarding counts as the
        // first consent until it is finished: its "What is sent" page accepts
        // before the permissions page, and going back to pick a new company
        // must not ask in a window and start a session before that page.
        let firstConsentPending = consent.accepted == nil || (!onboarded && !disclosureAccepted)
        if firstConsentPending && !firstLook {
            if brainIsRunning() { stopOwnBrain {} }
            return
        }
        switch BrainLaunch.settingsChange(brainRunning: brainIsRunning(), sessionOpen: session != nil) {
        case .nothing:
            // Nothing runs because the last connect stopped at the disclosure
            // and got no answer. A pick that changes the question connects
            // again: back to an accepted company starts the brain, another new
            // company is asked about. The same one (its key was saved) is not
            // asked about twice.
            if needsDisclosure, consent.unaccepted(shownRecipients) != disclosureAskedFor {
                needsDisclosure = false
                connect()
            }
        case .reconnect:
            connect()  // re-apply the effective mode (Demo = dry run)
        case .restart:
            endSessionForBrainStop()
            stopOwnBrain { [self] in connect() }
        }
    }

    /// Our brain is about to stop on purpose (a new model, key or sign-in):
    /// the session ends first, so the brain closing its socket does not read
    /// as a lost connection ("Lost the brain. Reconnecting", then "Back
    /// online", over a restart the user asked for). A brain that drops on its
    /// own still shows it.
    func endSessionForBrainStop() {
        guard session != nil else { return }
        closeSession()
        status = .connecting
    }

    /// Is the brain this app started running; replaced in tests.
    lazy var brainIsRunning: () -> Bool = { [unowned self] in self.brain.running }
    /// Stops the brain this app started, off the main thread, then calls
    /// `done` on the main thread; replaced in tests.
    lazy var stopOwnBrain: (_ done: @escaping () -> Void) -> Void = { [unowned self] done in
        let brain = self.brain
        DispatchQueue.global().async {
            brain.stop()
            DispatchQueue.main.async(execute: done)
        }
    }

    /// Applies a provider or model change; replaced in tests to count calls.
    lazy var applyBrainSettings: () -> Void = { [unowned self] in self.brainSettingsChanged() }

    /// Onboarding's model cards. On Run onboarding again while connected, the
    /// running brain and session switch to the new model at once, so frames
    /// never keep going to the old company while the menu bar names the new
    /// one; on a first run nothing is connected yet and nothing else happens.
    /// ChatGPT plan restarts through `setUseChatGPTPlan`.
    func chooseModel(_ name: String) {
        providerPickedForMe = false  // the user chose, even the card the app had picked
        if name == ChatGPTPlan.providerName { setUseChatGPTPlan(true); return }
        guard provider != name else { return }
        selectProvider(name)
        applyBrainSettings()
    }

    /// Where the model last chosen for a provider is kept while another
    /// provider is selected (keyed by vendor, which no two providers share).
    static func lastModelKey(_ name: String) -> String { "lastModel." + BrainLaunch.provider(named: name).vendor }

    /// The model `name` runs when it is selected (public #3438): `previous`
    /// when given, else the model the user last chose for it, else its
    /// preselected model. The Demo model always runs its script.
    func modelForProvider(_ name: String, restoring previous: String? = nil) -> String {
        let option = BrainLaunch.provider(named: name)
        if option.scripted { return option.defaultModel }
        let saved = name == provider ? model : defaults.string(forKey: Self.lastModelKey(name))
        return option.resolvedModel(previous ?? saved ?? ModelChoice.preselectedModel(provider: name))
    }

    /// Selects provider `name` and its model, keeping the current provider's
    /// model for when the user comes back to it (an older install kept it
    /// only in the provider and model pair, so this also moves it over).
    func selectProvider(_ name: String, restoring previous: String? = nil) {
        if provider != name { rememberModel(model, for: provider) }
        let next = modelForProvider(name, restoring: previous)
        provider = name
        model = next
    }

    /// Keeps only a model the user chose: one equal to the preselected model
    /// is forgotten, so a later benchmark pick (model_picks.json) still
    /// reaches a provider the user only looked at.
    func rememberModel(_ value: String, for name: String) {
        let option = BrainLaunch.provider(named: name)
        let chosen = option.resolvedModel(value)
        if option.scripted || chosen == ModelChoice.preselectedModel(provider: name) {
            defaults.removeObject(forKey: Self.lastModelKey(name))
        } else {
            defaults.set(chosen, forKey: Self.lastModelKey(name))
        }
    }

    func failPending(_ why: String) {
        pendingText.removeAll()
        if firstLook {
            firstLookState = .failed(why)
            endFirstLook()
            return
        }
        if demo == .running {
            demo = .failed(why)
            forcedMode = nil  // the next session uses the mode the user picked
        }
    }

    /// The session settings for a brain at `url`. Nothing in them depends
    /// on where the brain is: Private mode (the window mask and crop) and the
    /// disclosure gate run on this Mac before any frame is sent, the same for
    /// a brain here, on the network or remote. openSession swaps in the
    /// address and owner token of the brain this app started.
    func sessionConfig(at url: URL) -> SessionConfig {
        var cfg = SessionConfig()
        cfg.brainURL = url
        cfg.mode = effectiveMode
        cfg.driveConsent = driveConsent
        cfg.captureMode = captureMode
        cfg.targetApp = captureMode == .app ? sharedApp : nil  // Private mode: input and capture stay in that app
        cfg.confirmations = confirmRisky
        cfg.confirmCountdown = Double(countdown)
        cfg.captureEnabled = disclosureAccepted
        cfg.pointerTolerance = pointerTolerance
        cfg.capture.includeOwnWindows = letModelSeeFreefall
        cfg.capture.hidePasswordManagers = hidePasswordManagers
        cfg.drawingsVisible = drawingsVisible
        cfg.speakLive = liveVoice
        if Freefall.voiceOutput {
            cfg.speech = speechSettings
            // Read only when the cloud voice is picked; it stays in this process.
            cfg.speechKey = { KeychainStore.read(account: "OPENAI_API_KEY") }
        }
        // Push to talk's last path: Apple's speech, on this Mac only.
        cfg.onDeviceSpeech = AppleOnDeviceSpeech()
        cfg.speechLocale = SpeechFallback.locale(voiceLanguage: voiceLanguage)
        if quietSessions || firstLook {
            cfg = Self.withoutCapture(cfg, drawOnScreen: !quietSessions)
        }
        return cfg
    }

    func openSession(at url: URL) {
        closeSession()
        var cfg = sessionConfig(at: url)
        if let own = brain.ownerConnection(for: url) {
            // Only the brain this app started, at the address it bound.
            cfg.brainURL = own.url
            cfg.ownerToken = own.token
        } else if autoStartBrain, BrainLaunch.localEndpoint(url.absoluteString) != nil {
            // Auto-start on and a local address, but no brain of ours to prove
            // itself (it exited, or never started): never fall back to a
            // session without the proof.
            let why = BrainLaunch.ownBrainMissingNote
            brainNote = why
            status = .unreachable(why)
            failPending(why)
            endLiveWithoutSession()
            if reconnectAttempt > 0 { recover(after: why) }
            return
        }
        overlay.setVisibleToCapture(letModelSeeFreefall)
        overlay.drawing.setVisibleToModel(drawingsVisible)
        let s = ClientSession(config: cfg, overlay: overlay)
        s.coveredTextAllowed = { [weak self] in self?.consent.coversScope ?? false }
        wire(s)
        status = .connecting
        session = s
        s.start()
    }

    /// What the app does with a session's events. Separate from opening it,
    /// so tests can drive a session that never connects anywhere.
    func wire(_ s: ClientSession) {
        let url = s.config.brainURL  // scrubbed from what the UI and the log show
        s.events.connected = { [weak self, weak s] created in
            guard let self, let s, self.session === s else { return }
            self.status = .connected
            self.brainSession = created.session
            self.openFirstTaskBox()
            self.brainReportsVoiceLocal = created.voice_local
            self.brainReportsDecider = created.decider
            // An older brain reports its planner and checker but not `stt`:
            // its speech-to-text is named as unknown unless the voice stays here.
            let reportsJobs = created.provider != nil || created.decider != nil
            let stt = created.voice_local == true
                ? nil : created.stt ?? (reportsJobs ? Disclosure.unknownSpeechSpec : nil)
            self.brainReportsSpecs = [created.provider, created.decider, stt].compactMap { $0 }
            self.brainReportsScreenSpecs = [created.provider, created.decider].compactMap { $0 }
            self.brainReportsSpeech = stt
            // The brain speaks of its own computer. Only one on this Mac can
            // say that the screen stays here: a remote one receives the frames.
            let brainIsHere = BrainLaunch.localEndpoint(s.config.brainURL.absoluteString) != nil
            self.brainReportsScreenLocal = brainIsHere ? created.screen_local : false
            // The brain sends screen, text or audio to a company the user
            // has not accepted (a hand-started brain with a key in its shell,
            // or a safety checker set outside the config file the app reads):
            // close before anything is sent, and ask with that company named.
            // Queued requests wait for the answer.
            guard self.disclosureAccepted else {
                self.discardTalkOnDisconnect()
                s.close()
                self.session = nil
                self.status = .off
                if self.live { self.endLive(notify: false) }
                self.needsDisclosure = true
                self.showDisclosure()
                return
            }
            self.rememberedTaskIDs.removeAll()
            if !self.firstLook { self.sendMemory() }  // before any queued request, so its plan gets it
            let queued = self.pendingText
            self.pendingText.removeAll()
            queued.forEach { self.session?.sendText($0.text, replay: $0.replay) }
            if self.reconnectAttempt > 0 {  // back after a drop: say so
                self.reconnectAttempt = 0
                self.notify(.reconnected, state: .done)
            }
            // A reconnect keeps Live on, unless the voice now stays on this Mac.
            if self.live && !self.voiceKeptLocal && !self.voiceStaysLocal {
                self.liveRan = false
                s.startLive(provider: LiveProviders.forApp(self.liveProvider))
            } else if self.live {
                self.endLive(notify: false)
            }
        }
        s.events.disconnected = { [weak self, weak s] reason in
            // A session we closed on purpose (reconnect, demo) reports late; ignore it.
            guard let self, let s, self.session === s else { return }
            // Only a connection that was up, or a retry, recovers by itself:
            // a session refused before it opened (Drive without Input
            // Monitoring) would only fail again.
            let lost = self.status == .connected || self.reconnectAttempt > 0
            self.retireUnfinishedTasks()  // they cannot resume on a new connection
            let why = BrainLaunch.scrub(reason, url: url)  // shown in the UI: never a token from the URL
            self.status = .unreachable(why)
            self.discardTalkOnDisconnect()
            self.failPending(why)
            if self.live { self.endLive(notify: false) }
            if lost { self.recover(after: why) }
            // Not the brain: say which switch Drive needs (public #2862).
            if why == InputReadiness.driveNeedsInputMonitoring {
                let problem = InputReadiness.inputMonitoring()
                self.notify(CompanionNotice(short: problem.short, full: problem.full), state: .error)
            }
        }
        s.events.liveState = { [weak self, weak s] l in
            guard let self, let s, self.session === s else { return }
            self.liveDetail = l.error ?? l.provider.map { "\($0.split(separator: ":").last ?? "") · \(Int((l.fps ?? 1).rounded())) fps" }
            if l.on { self.liveError = nil; self.liveRan = true }
            if !l.on && self.live {
                self.endLive(notify: false)  // clears liveDetail, so the reason is kept apart
                if let error = l.error, !error.isEmpty {
                    self.liveError = error
                    // A session that ran and then closed (the provider ended it
                    // after minutes of work) did start: say it stopped.
                    let short = error.hasPrefix("Live needs") ? "Live needs an API key"
                        : self.liveRan ? "Live stopped" : "Live did not start"
                    self.overlay.model.showError(short)
                }
            }
        }
        s.events.say = { [weak self] text in
            self?.demoSaid = text
            self?.showAnswer(text)
        }
        s.events.label = { [weak self] l in self?.label = BuddyState(label: l.label) }
        // The companion shows the brain's resting Listening only while the
        // mic is open; the stall stop (`checkMicrophoneAudio`) closes it too.
        s.microphoneOpen = { [weak self] in self.map { $0.listening || $0.live } ?? false }
        s.events.task = { [weak self, weak s] t in
            // Only the current, open session's tasks (public #1445): a late
            // update from a closed or dropped one would bring back a task
            // already marked stopped.
            guard let self, let s, self.session === s, self.brainSession != nil else { return }
            self.taskUpdated(t)
        }
        s.events.commandDone = { [weak self] c, out in
            if c.line.hasPrefix("type ") { self?.insertFinished(ok: out.ok, dryRun: c.mode == InputMode.dryRun.rawValue) }
            self?.commandDone(c, out)
        }
        s.events.error = { [weak self] e in
            if e.code == "insert" || e.code == "bad_event" { self?.insertFinished(ok: false, dryRun: false) }
            // The overlay shows the short line (ClientSession); when that
            // line could not say it all, the card has the whole reason.
            let n = CompanionNotice.error(code: e.code, message: e.message)
            if n.full != n.short { self?.showProblem(n.full) }
        }
        s.events.captureRecovered = { [weak self, weak s] previous in
            guard let self, let s, self.session === s, self.answerIsProblem,
                  ["accessibility", "capture_start"].contains(where: {
                      self.answer == CompanionNotice.error(code: $0, message: previous).full
                  }) else { return }
            self.answer = nil
            self.answerNote = nil
            self.answerIsProblem = false
        }
        s.events.clock = { [weak self] c in self?.clock(c) }
        s.events.log = { SessionLog.write($0, url: url) }
        // Drive: a line about to go to Freefall itself gives the keyboard back to this app first.
        s.appToGiveBack = { [weak self] in
            guard let self, let back = self.appBeforeBox,
                  ProcessIdentity.stillBound(back, current: self.processIdentity(back.pid)) else { return nil }
            return back.pid
        }
        s.closeCommandBox = { [weak self] in self?.closeCommandBox() }
    }

    /// `replay`: History's "Replay in Dry-run". The title may have been written
    /// by the model or the Live model, so the brain starts it as a model task
    /// (origin "model") and it never becomes a remembered task or preference.
    func ask(_ text: String, replay: Bool = false) {
        let t = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !t.isEmpty else { return }
        // Name a missing permission now, instead of sending a request no frame can follow.
        if let problem = checkReadiness(for: .typed) {
            if firstTaskPending { firstTaskFix = FirstTask.fix(for: problem.id) }  // said in the card, with its button
            notify(CompanionNotice(short: problem.short, full: problem.full), state: .error)
            return  // the draft stays, so the request can be sent again once it is fixed
        }
        draft = ""  // before the wait below, which may put the request back
        if firstTaskPending { firstTaskWatch = (t, nil, effectiveMode == .dryRun, answer) }
        firstTaskPending = false  // a task was asked: the first-task card is done
        firstTaskFix = nil
        firstTaskAlertWaiting = false
        // Drive: the app that was in front before the command box opened
        // gets the keyboard back first, or the first key line goes to Freefall.
        let back = takeFocusReturn()
        // Drive, the box a non-activating panel with the keyboard: the
        // user's app is still in front, but keys would type into the box.
        let releaseBox = back == nil && boxKeepsKeyboard()
        if releaseBox { closeCommandBox() }
        if let session, status == .connected, disclosureAccepted {
            if releaseBox {
                sendAsk(session, t, replay)  // after a state report with the app's own focus
            } else if let back {
                let stoppedBefore = session.stopped
                returnFocus(to: back) { [weak self, weak session] in
                    guard let self else { return }
                    guard let session, self.session === session else {
                        // A new session meanwhile: it gets the ask the usual way, never dropped.
                        self.pendingText.append(PendingText(text: t, replay: replay))
                        if self.status != .connecting { self.connect() }
                        return
                    }
                    // Stopped (Esc twice) during the wait: sending would start it again.
                    // The request goes back into the field instead.
                    if session.stopped && !stoppedBefore {
                        if self.draft.isEmpty { self.draft = t }
                        return
                    }
                    self.sendAsk(session, t, replay)
                }
            } else {
                session.sendText(t, replay: replay)  // also resumes input after a stop
            }
        } else {
            if let back { returnFocus(to: back) {} }
            // Sent once the session is up (the brain may take a few seconds to start).
            pendingText.append(PendingText(text: t, replay: replay))
            if status != .connecting { connect() }
        }
    }

    /// The command box opened but macOS did not give Freefall the keyboard
    /// (another app kept it), so typing would go to that app: say so.
    func keyboardMissed() {
        SessionLog.write("command box open without the keyboard (another app kept it)")
        notify(CompanionNotice(short: "Typing is not reaching Freefall",
                               full: "The app in front kept the keyboard. Click the Freefall box, then type."),
               state: .error)
    }

    // MARK: - Drive: the keyboard goes back after an ask

    /// The last app other than Freefall that became active, bound to that
    /// process instance: the app the user was in before Freefall took the
    /// keyboard (the command box, a click back into its floating window, a
    /// reopen from Finder). In Drive an ask must give the keyboard back to it
    /// before the first action: every first key line went to Freefall.
    var appBeforeBox: ProcessIdentity?
    var frontmostPID: () -> pid_t? = { NSWorkspace.shared.frontmostApplication?.processIdentifier }
    var ownPID: pid_t = ProcessInfo.processInfo.processIdentifier
    var processIdentity: (pid_t) -> ProcessIdentity? = { ProcessIdentity.of($0) }
    var activateApp: (pid_t) -> Bool = { NSRunningApplication(processIdentifier: $0)?.activate() ?? false }
    /// Closes the command box, popover or floating window (set by the app delegate).
    var closeCommandBox: () -> Void = {}
    /// Opens the command box (set by the app delegate).
    var openCommandBox: () -> Void = {}

    /// Right after setup (and the Drive step, which connects when it closes):
    /// the command box opens by itself on the first connect, with the
    /// first-task card, so the user sees how to start a task.
    func openFirstTaskBox() {
        guard onboarded, firstTaskPending, !firstTaskBoxOpened else { return }
        firstTaskBoxOpened = true
        DispatchQueue.main.async { [weak self] in self?.openCommandBox() }
    }

    /// The first-task card's sample: an instant command, through the gate and the mode like any task.
    func runSampleTask() { ask(FirstTask.sample) }
    /// Sends an ask after a fresh state report, with focus read again in the
    /// app now in front. Replaced in tests.
    lazy var sendAsk: (ClientSession, String, Bool) -> Void = { session, text, replay in
        session.reportStateNow { [weak session] in session?.sendText(text, replay: replay) }
    }
    /// How long the app may take to come forward, and how often it is checked.
    var focusReturnWait: TimeInterval = 1.0
    var focusReturnPoll: TimeInterval = 0.02
    lazy var focusReturnAfter: (TimeInterval, @escaping () -> Void) -> Void = { delay, run in
        DispatchQueue.main.asyncAfter(deadline: .now() + delay, execute: run)
    }
    var focusReturnClock: () -> Date = Date.init

    /// An app became active (NSWorkspace). Freefall itself is not noted.
    func appActivated(_ pid: pid_t) {
        guard pid != ownPID else { return }
        appBeforeBox = processIdentity(pid)
    }

    /// The command box is about to open: note the app in front, when it is
    /// not Freefall (a menu-bar click leaves it in front until then).
    func noteBoxOpening() {
        if let pid = frontmostPID() { appActivated(pid) }
    }

    /// The app to give the keyboard back to for this ask, or nil: only in
    /// Drive, and only while Freefall is the app in front (else the keys
    /// already go to the user's app).
    func takeFocusReturn() -> ProcessIdentity? {
        let mode = session?.config.mode ?? effectiveMode
        guard mode == .drive, frontmostPID() == ownPID else { return nil }
        return appBeforeBox
    }

    /// The command box (a non-activating panel) is the key window. Replaced in tests.
    var commandBoxHasKeyboard: () -> Bool = { CommandBoxKeyboard.shared.held }

    /// In Drive, the box must be closed before the ask runs: it has the
    /// keyboard while another app is in front, so the first key line would
    /// type into it. Closing it gives the keyboard back to that app.
    func boxKeepsKeyboard() -> Bool {
        let mode = session?.config.mode ?? effectiveMode
        return mode == .drive && commandBoxHasKeyboard()
    }

    /// Close the box and bring `back` forward, then call `then` once it is
    /// in front, or after `focusReturnWait` either way (the ask is never
    /// dropped). A process that quit, or another one on its pid, is not
    /// activated.
    func returnFocus(to back: ProcessIdentity, then: @escaping () -> Void) {
        closeCommandBox()
        guard ProcessIdentity.stillBound(back, current: processIdentity(back.pid)), activateApp(back.pid) else {
            then()
            return
        }
        let deadline = focusReturnClock().addingTimeInterval(focusReturnWait)
        func poll() {
            if frontmostPID() == back.pid || !(focusReturnClock() < deadline) {
                then()
                return
            }
            focusReturnAfter(focusReturnPoll) { poll() }
        }
        poll()
    }

    // MARK: - First-run dry run

    var demoSaid = ""
    var demoTaskID: String?

    /// Onboarding's "Use the Demo model": the scripted model, no key, no network.
    func useDemoModel() {
        selectProvider("Demo")
    }

    /// A safe first run: a dry-run session (nothing is posted to any app) with
    /// the picked model, or the scripted Demo model when no key is set.
    func runDemo() {
        if let missing = missingKey {
            demo = .failed(missing + " Or go back and pick the Demo model.")
            return
        }
        demo = .running
        demoInstant = false
        demoSaid = ""
        demoTaskID = nil
        forcedMode = .dryRun
        pendingText = ["Find the most obvious button on screen and say what it does. Dry run: do not change anything."]
        connect()
    }

    /// The first value moment, before any key: an instant command in a dry
    /// run. The brain matches "scroll down" before any model call, so it
    /// works with no model key and makes no network call.
    var demoInstant = false
    static let instantDemoText = "scroll down"

    func runInstantDemo() {
        demo = .running
        demoInstant = true
        demoSaid = ""
        demoTaskID = nil
        forcedMode = .dryRun
        pendingText = [PendingText(text: Self.instantDemoText)]
        connect()
    }

    // MARK: - First look (agent page, before the disclosure)

    /// Offered when the app can start its own brain on this Mac and nothing is connected.
    var firstLookAvailable: Bool {
        OnboardingFlow.firstLookAllowed(autoStartBrain: autoStartBrain, brainURL: brainURL, sessionOpen: session != nil)
    }

    /// Keychain accounts read for the brain we start: none during the first look.
    var brainAccounts: [String] { firstLook ? [] : keyAccountsForBrain }

    /// The model spec the brain we start gets: the Demo model during the first look.
    var brainProviderSpec: String {
        firstLook ? BrainLaunch.spec(provider: OnboardingFlow.firstLookProvider, model: "") : providerSpec
    }

    /// A session that captures nothing: plain gray frames, no input tap, no
    /// voice and no Keychain read. `drawOnScreen`: the companion may still
    /// show where it would act (the first look); the self-test draws nothing.
    static func withoutCapture(_ base: SessionConfig, drawOnScreen: Bool) -> SessionConfig {
        var cfg = base
        cfg.captureEnabled = false
        cfg.blankFrames = true
        cfg.inputTap = false
        cfg.flyToTargets = drawOnScreen && base.flyToTargets
        cfg.speakLive = false
        cfg.speech = nil  // silent: no spoken `say`, no Keychain read for a cloud voice
        cfg.speechKey = { nil }
        cfg.onDeviceSpeech = nil
        return cfg
    }

    /// "See it work first": "scroll down" as a dry run, before any key,
    /// consent or permission. The brain matches it before any model call.
    func runFirstLook() {
        guard firstLookAvailable, !firstLook else { return }
        firstLook = true
        firstLookState = .running
        firstLookMS = nil
        firstLookTaskID = nil
        firstLookStarted = audioClock()
        forcedMode = .dryRun
        pendingText = [PendingText(text: Self.instantDemoText)]
        connect()
    }

    /// Closes the first look's session, and stops its brain while the consent
    /// is not given. After the consent the next connect restarts the brain
    /// with the chosen model and its keys (BrainProcess.ensure restarts on a
    /// new model spec or new keys).
    func endFirstLook() {
        firstLook = false
        forcedMode = nil
        pendingText.removeAll()
        discardTalkOnDisconnect()
        session?.close()
        session = nil
        status = .off
        // No Demo brain stays behind before the consent; after it, the next
        // connect restarts the brain with the chosen model anyway.
        if !disclosureAccepted && brainIsRunning() { stopOwnBrain {} }
    }

    /// Called from task updates; finishes the demo and returns to the chosen mode.
    func demoProgress(_ t: TaskUpdated) {
        if firstLook {
            if firstLookTaskID == nil { firstLookTaskID = t.task_id }
            guard t.task_id == firstLookTaskID, t.state == "done" || t.state == "stopped" else { return }
            firstLookMS = firstLookStarted.map { Int(((audioClock() - $0) * 1000).rounded()) }
            firstLookState = t.state == "done" ? .done(planned: 0, said: "")
                : .failed(t.notes?.last ?? "The first look stopped before it finished.")
            endFirstLook()
            return
        }
        guard demo == .running else { return }
        if demoTaskID == nil { demoTaskID = t.task_id }
        guard t.task_id == demoTaskID, t.state == "done" || t.state == "stopped" else { return }
        let key = TaskBook.run(session: brainSession, task: t.task_id)
        let planned = tasks.first { $0.run == key }?.steps.count ?? 0
        demo = t.state == "done" ? .done(planned: planned, said: demoSaid)
            : .failed(t.notes?.last ?? "The dry run stopped before it finished.")
        forcedMode = nil
        connect()
    }

    func stop() {
        pendingText.removeAll()  // a request still waiting for the brain is dropped too
        session?.userStop()
        cancelFirstLook("Stopped before it finished.")
    }

    /// Ends a first look that did not finish (Stop, a mode change).
    func cancelFirstLook(_ why: String) {
        guard firstLook else { return }
        firstLookState = .failed(why)
        endFirstLook()
    }

    // MARK: - Microphone audio arrival

    /// Starts the watchdog for one capture run and wires the mic callbacks to
    /// that run's generation, so a late callback from an earlier run is ignored.
    private func beginAudioCapture(requiresLive: Bool) {
        audioWarningShowing = false
        audioWatchLock.lock()
        audioGeneration &+= 1
        let gen = audioGeneration
        audioWatch.start(now: audioClock())
        audioWatchLock.unlock()
        mic.onLevel = { [weak self] lv in
            DispatchQueue.main.async {
                guard let self, self.audioGeneration == gen else { return }
                self.overlay.model.setMicLevel(lv)
            }
        }
        // Push to talk sends only to the session it started on; Live follows
        // the current session (a reconnect keeps Live on).
        let talkSession = requiresLive ? nil : session
        mic.onChunk = { [weak self, weak talkSession] c in
            guard let self else { return }
            self.audioWatchLock.lock()
            let current = self.audioGeneration
            self.audioWatchLock.unlock()
            guard current == gen else { return }
            if requiresLive && !self.live { return }
            self.audioSeq &+= 1
            (requiresLive ? self.session : talkSession)?.sendAudio(c, seq: self.audioSeq)
            self.noteAudio(gen, at: self.audioClock())
        }
        stopAudioWatch?()
        stopAudioWatch = startAudioWatch { [weak self] in self?.checkMicrophoneAudio() }
    }

    private func endAudioCapture() {
        stopAudioWatch?()
        stopAudioWatch = nil
        audioWarningShowing = false
        audioWatchLock.lock()
        audioGeneration &+= 1
        audioWatch.stop()
        audioWatchLock.unlock()
        overlay.model.setMicLevel(0)
    }

    private func noteAudio(_ gen: Int, at t: TimeInterval) {
        audioWatchLock.lock()
        let recovered = gen == audioGeneration ? audioWatch.pcm(now: t) : false
        audioWatchLock.unlock()
        guard recovered else { return }
        if Thread.isMainThread {
            clearAudioWarning()
        } else {
            DispatchQueue.main.async { [weak self] in self?.clearAudioWarning() }
        }
    }

    /// The pill may show the warning, or Idle once the overlay's 4 s error
    /// reset ran, or Listening: in any of these the mic is the news.
    /// Never over a pending confirmation (leaving Waiting answers it no) or
    /// the agent's own Thinking or Working.
    private var pillShowsMicState: Bool {
        let m = overlay.model
        return m.state == .idle || m.state == .listening || (m.state == .error && m.labelText == Self.noAudioWarning)
    }

    private func clearAudioWarning() {
        guard audioWarningShowing else { return }
        audioWarningShowing = false
        if listening || live, pillShowsMicState {
            overlay.model.set(state: .listening)
        }
    }

    /// No PCM for this long (the warning came at `MicrophoneAudioWatch`'s
    /// 2 s, then 10 s more): the capture is stopped, with a clear message.
    static let micStopAfter: TimeInterval = MicrophoneAudioWatch.defaultTimeout + 10
    static let liveMicStopped = "Microphone stopped: Live is off"
    static let talkMicStopped = "Microphone stopped: no sound"

    /// Called while capture is active: warns once no PCM arrived for the
    /// watchdog's timeout, keeps the warning on the pill while the stall goes
    /// on (the overlay clears errors after 4 s), and after `micStopAfter`
    /// without PCM stops: Live ends, push to talk stops listening. Quiet
    /// audio still delivers PCM, so it stays healthy.
    func checkMicrophoneAudio() {
        guard listening || live else { return }
        let now = audioClock()
        audioWatchLock.lock()
        let stalled = audioWatch.check(now: now)
        let stalledFor = audioWatch.stalledFor(now: now)
        audioWatchLock.unlock()
        if let stalledFor, stalledFor >= Self.micStopAfter {
            if live {
                endLive(notify: true)
                overlay.model.showError(Self.liveMicStopped)
            } else {
                stopListening()
                overlay.model.showError(Self.talkMicStopped)
            }
            return
        }
        // The first warning too waits for a free pill: over Waiting it would
        // answer the pending confirmation no. Once the pill is free, the next
        // check shows it (audioWarningShowing is set either way).
        if stalled { audioWarningShowing = true }
        if audioWarningShowing, stalledFor != nil, pillShowsMicState, overlay.model.labelText != Self.noAudioWarning {
            overlay.model.showError(Self.noAudioWarning)
        }
    }

    // MARK: - Live

    /// Live on: the mic streams continuously to the live model, which watches
    /// the screen and acts through the same safety gate and modes.
    func setLive(_ on: Bool) {
        if on == live { return }
        liveError = nil
        if !on { wantsLive = false; endLive(notify: true); return }
        // Live streams the mic to its model: refused while the voice stays on
        // this Mac (the brain refuses it too), before asking for any consent.
        if voiceKeptLocal || voiceStaysLocal {
            wantsLive = false
            notify(.liveRefused(model: LocalSpeechModel.named(speechModel), whisperServer: voiceLocal), state: .error)
            return
        }
        // The Live model's company must be in what the user accepted; if it
        // is new, ask first (accepting turns Live on). No audio or frame before.
        guard consent.covers(recipients(includeLive: true)) else {
            wantsLive = true
            needsDisclosure = true
            showDisclosure()
            return
        }
        if listening { stopListening() }
        mic.deviceID = chosenMicrophone
        beginAudioCapture(requiresLive: true)
        do { try mic.start() } catch {
            endAudioCapture()
            overlay.model.showError("Microphone unavailable")
            return
        }
        live = true
        liveDetail = "Starting"
        liveRan = false
        if let session, status == .connected { session.startLive(provider: LiveProviders.forApp(liveProvider)) } else if status != .connecting { connect() }
        overlay.model.set(state: .listening)
    }

    func endLive(notify: Bool) {
        guard live else { return }
        live = false
        liveDetail = nil
        mic.stop()
        endAudioCapture()
        if notify { session?.stopLive() }
        overlay.model.set(state: .idle)
    }

    /// Push to talk: hold ⌃Space. In Live mode the mic is already open.
    func startListening() {
        session?.stopSpeaking()  // the talk shortcut silences Freefall at once
        guard !listening, !live else { return }
        guard disclosureAccepted else { needsDisclosure = true; showDisclosure(); return }
        // A denied microphone records silence: say so instead of showing Listening.
        let permissions = currentPermissions()
        if let problem = readinessProblem(permissions, for: .spoken) {
            recordStatus(permissions)
            notify(CompanionNotice(short: problem.short, full: problem.full), state: .error)
            return
        }
        // Talk records only on a connected session: audio from before the
        // session opened would go to whichever session exists at key-up.
        // Without a connection the overlay never shows Listening.
        guard let session, status == .connected else {
            if status != .connecting { connect() }
            if case .unreachable = status {
                overlay.model.showError("Open Freefall to retry the connection.")
            } else {
                overlay.model.showError("Connecting. Talk again when ready.")
            }
            return
        }
        session.resumeInput()
        session.beginTalk()
        // The press shows at once: Listening is set and drawn before the slow
        // part (looking up the saved microphone, starting it, the status
        // file), so the frame does not wait for the microphone to open.
        overlay.model.set(state: .listening)
        overlay.drawNow()
        mic.deviceID = chosenMicrophone
        beginAudioCapture(requiresLive: false)
        do {
            try mic.start()
            listening = true
        } catch {
            endAudioCapture()
            overlay.model.showError("Microphone unavailable")
        }
        recordStatus(permissions)
    }

    func stopListening() {
        guard listening, !live else { return }
        mic.stop()
        endAudioCapture()
        listening = false
        session?.endAudio()
        overlay.model.set(state: .thinking)
    }

    /// The session a held Talk started on is closing: drop the recording, so
    /// releasing the key never submits part of a request on the next session.
    private func discardTalkOnDisconnect() {
        guard listening else { return }
        endAudioCapture()  // a late audio callback now belongs to no run
        mic.onChunk = nil
        mic.stop()
        listening = false
        overlay.model.showError("Connection changed. Recording discarded.")
    }

    // MARK: - Companion: microphone, answer, memory

    /// The saved microphone when it is connected; nil = system default.
    var chosenMicrophone: UInt32? {
        guard companion.microphoneUID != nil else { return nil }
        return MicrophoneChoice.resolve(uid: companion.microphoneUID, in: microphones.inputDevices())?.id
    }

    func showAnswer(_ text: String) {
        let t = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !t.isEmpty, forcedMode == nil else { return }  // the first-run dry run shows its own result
        answer = t
        answerNote = nil
        answerIsProblem = false
    }

    /// What went wrong, in full, in the answer card ("What happened").
    func showProblem(_ text: String) {
        let t = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !t.isEmpty else { return }
        answer = t
        answerNote = nil
        answerIsProblem = true
    }

    /// The companion says it in a few words (40 characters at most), the
    /// bubble next to it and the card say it in full.
    func notify(_ n: CompanionNotice, state: BuddyState) {
        overlay.model.set(state: state, text: n.short)
        overlay.model.say(n.full)
        showProblem(n.full)
    }

    /// The connection dropped: say so, and try again by itself on the
    /// policy's schedule. After the last try it says it gave up, and the
    /// next request (or Settings) tries again.
    func recover(after why: String) {
        guard disclosureAccepted else {
            reconnectAttempt = 0
            return
        }
        reconnectAttempt += 1
        guard let delay = reconnectPolicy.delay(before: reconnectAttempt) else {
            reconnectAttempt = 0
            notify(.gaveUp(reason: why, tries: reconnectPolicy.tries), state: .error)
            return
        }
        notify(.reconnecting(reason: why, attempt: reconnectAttempt, of: reconnectPolicy.tries), state: .error)
        let work = DispatchWorkItem { [weak self] in
            guard let self, self.reconnectAttempt > 0 else { return }
            self.connect()
        }
        reconnectWork = work
        scheduleReconnect(delay, work)
    }

    /// Runs a retry after its delay; replaced in tests so it runs at once.
    lazy var scheduleReconnect: (Double, DispatchWorkItem) -> Void = { delay, work in
        DispatchQueue.main.asyncAfter(deadline: .now() + delay, execute: work)
    }

    func copyAnswer() {
        guard let answer else { return }
        answerNote = AnswerActions.copy(answer, to: pasteboard) ? "Copied" : "Could not copy"
    }

    /// Type the answer into the focused field of the app the user was in.
    /// The brain runs it as a `type` command through the safety gate, in the
    /// current mode (Dry run only shows it). The popover closes first so
    /// focus goes back to that app.
    func insertAnswer(after delay: TimeInterval = 0.35) {
        guard let answer else { return }
        guard let session, status == .connected else {
            answerNote = "Not connected to the brain."
            return
        }
        NSApp.deactivate()
        DispatchQueue.main.asyncAfter(deadline: .now() + delay) { [weak self] in
            guard let self, self.session === session else { return }
            self.insertPending = session.insertAnswer(answer)
            self.answerNote = self.insertPending ? "Inserting" : "Nothing to insert"
        }
    }

    /// An Insert waits for its `type` command or for the brain's error.
    var insertPending = false

    func insertFinished(ok: Bool, dryRun: Bool) {
        guard insertPending else { return }
        insertPending = false
        answerNote = !ok ? "Insert did not run" : dryRun ? "Dry run: planned, nothing typed" : "Inserted"
    }

    /// Task ids of this session already in memory (ids restart per brain session).
    var rememberedTaskIDs = Set<String>()

    func remember(task: String) {
        memory.record(task: task)
        sendMemory()
    }

    /// The planner context for the brain: the memory when on, else "".
    var memoryContext: String { companion.memoryEnabled ? memory.context() : "" }

    func sendMemory() {
        guard status == .connected else { return }
        session?.setMemory(memoryContext)
    }

    func clearMemory() {
        try? memory.clear()
        sendMemory()
        objectWillChange.send()
    }

    // MARK: - Task bookkeeping

    func taskUpdated(_ t: TaskUpdated) {
        TaskBook.update(t, session: brainSession, mode: effectiveMode.rawValue, in: &tasks)
        // Task ids restart with each brain session; this set is cleared on connect.
        if MemoryPolicy.remembers(t, memoryOn: companion.memoryEnabled, firstRun: forcedMode != nil),
           rememberedTaskIDs.insert(t.task_id).inserted {
            remember(task: t.title)
        }
        saveHistory()
        demoProgress(t)
        firstTaskProgress(t)
    }

    /// The first task after setup ended: if it said nothing, the answer card
    /// says how it ended (a dry run plans and clicks nothing, so say so).
    func firstTaskProgress(_ t: TaskUpdated) {
        guard var w = firstTaskWatch else { return }
        if w.id == nil { w.id = t.task_id; firstTaskWatch = w }
        guard t.task_id == w.id, t.state == "done" || t.state == "stopped" else { return }
        firstTaskWatch = nil
        guard answer == w.answerBefore,
              let text = FirstTask.result(title: t.title, state: t.state, dryRun: w.dryRun, note: t.notes?.last) else { return }
        showProblem(text)  // "What happened", with no Insert: a status, not text to type
    }

    func commandDone(_ c: WireCommand, _ out: ExecOutcome) {
        // A refused or failed line keeps its reason (public #1297), and its
        // words say it failed: never "Clicked" for a click that did not run.
        var s = Step(id: c.cmd_id, line: c.line, text: Step.words(for: c.line, ok: out.ok, error: out.error, note: out.localNote?.text, via: out.via,
                                                                    unconfirmed: out.observed["confirm"] == Executor.unconfirmed),
                     status: out.ok ? .done : .failed, ok: out.ok, via: out.via, error: out.ok ? nil : out.error)
        if let w = confirmStarted.removeValue(forKey: c.cmd_id) { s.waitedMs = Date().timeIntervalSince(w) * 1000 }
        TaskBook.record(s, session: brainSession, in: &tasks)
    }

    func clock(_ c: ClockReport) {
        guard let (i, j) = TaskBook.stepIndex(cmd: c.cmd_id, session: brainSession, in: tasks) else { return }
        tasks[i].steps[j].see = c.obs
        tasks[i].steps[j].send = c.net
        tasks[i].steps[j].think = c.inf
        tasks[i].steps[j].act = c.disp
        tasks[i].steps[j].app = c.app
        tasks[i].steps[j].check = c.fb
        saveHistory()
    }
}

extension Step {
    /// History's Copy log: one line per step, with the client's reason after a
    /// failed one so a pasted log says why (public #1297, from public #1499).
    static func copyLog(_ steps: [Step]) -> String {
        steps.map { s in
            let time = String(format: "%.2f s", s.totalMs / 1000)
            return s.error.map { "\(s.line)\t\(time)\t\($0)" } ?? "\(s.line)\t\(time)"
        }.joined(separator: "\n")
    }

    /// Plain words for a step: what it did, or for a failed step that it
    /// failed and why. `note` is the client's local note ("Blocked by
    /// Safari"), shown before the error the brain got. `via` "none" means the
    /// client posted no input, so the step reads "Not sent" (public #2980).
    /// `unconfirmed`: the keys went out but the client could not check they
    /// arrived (public #214): the words say so instead of claiming it.
    static func words(for line: String, ok: Bool, error: String?, note: String? = nil, via: String? = nil,
                      unconfirmed: Bool = false) -> String {
        guard !ok else { return unconfirmed ? "\(words(for: line)) (not confirmed)" : words(for: line) }
        let why = [note, error.map(reason)].compactMap { $0?.trimmingCharacters(in: .whitespacesAndNewlines) }.first { !$0.isEmpty }
        let head = via == "none" ? "Not sent" : "Failed"
        return why.map { "\(head): \($0)" } ?? head
    }

    /// A client error in plain words: "off_target_window: blocked by another
    /// app's window" -> "blocked by another app's window"; a bare code reads
    /// as words ("no_target_app" -> "no target app").
    static func reason(_ error: String) -> String {
        let parts = error.split(separator: ":", maxSplits: 1)
        if parts.count == 2, !parts[0].contains(" ") {
            let rest = parts[1].trimmingCharacters(in: .whitespaces)
            if !rest.isEmpty { return rest }
        }
        let code = parts.first.map(String.init) ?? error
        return code.contains(" ") ? error : code.replacingOccurrences(of: "_", with: " ")
    }

    /// What history.json keeps of this step: a typed value only as its length
    /// ("Typed 12 chars"), never the text. The step on screen keeps the words
    /// until the app quits. Older files lose their typed text on the next save.
    /// A refused typing step keeps its reason as the client's error code
    /// (public #2980). A step already saved this way stays as it is.
    var persisted: Step {
        guard let (prefix, value) = historyTyping else { return self }
        return redactingTyping(prefix: prefix, value: value)
    }

    /// The live value this step typed and the prefix to keep in history: a
    /// line the command parser takes, and one it refused that still reads as
    /// typing (`- \`type "x"\``, `type(#0 "x")`, an unclosed quote).
    fileprivate var historyTyping: (prefix: String, value: String)? {
        // A bare ASCII verb can only type through "type" or its "write" alias.
        // Leave prefixed lines (bullets, backticks, etc.) to the command parser.
        if let first = line.utf8.first {
            switch first | 0x20 {
            case 0x74, 0x77: break  // t, w
            case 0x61...0x7a: return nil
            default: break
            }
        }
        guard !isRedactedTyping else { return nil }
        switch CommandParser.parse(line)?.command {
        case .type(let value)?: return ("type", value)
        case .typeElement(let element, let value)?: return ("type #\(element)", value)
        case nil:
            let normalized = HistoryTyping.normalize(line)
            guard let (_, tail) = HistoryTyping.split(normalized), let first = tail.first,
                  HistoryTyping.isDelimiter(first)
            else { return nil }
            let (element, payload) = HistoryTyping.payload(tail)
            let value = HistoryTyping.unquote(payload, allowUnclosed: true, unescape: true)
            guard !value.isEmpty else { return nil }
            return (element.map { "type \($0)" } ?? "type", value)
        default: return nil
        }
    }

    /// A typing step as history.json saved it: its line a length marker, and
    /// its words the ones `redactingTyping` wrote. A done step says the same
    /// length ("Typed 7 chars"); a refused one has the refused words and an
    /// error that is only a code. A live value that only looks like a
    /// marker does not pass, so it is still redacted.
    fileprivate var isRedactedTyping: Bool {
        if text.hasPrefix("Typed ") {
            return Self.isMarkerLine(line, description: text.dropFirst(6))
        }
        guard !ok, error.map({ Self.code($0) == $0 }) ?? true,
              text == Self.words(refusedTyping: error, via: via),
              let open = line.range(of: " [typed ")
        else { return false }
        let digits = line[open.upperBound...].prefix(while: { $0.isASCII && $0.isNumber })
        guard !digits.isEmpty else { return false }
        let singular = digits.drop(while: { $0 == "0" }) == "1"
        return Self.isMarkerLine(line, description: "\(digits) \(singular ? "char" : "chars")")
    }

    /// `type [typed 7 chars]`, `type #3 [typed 1 char: password]`: a marker
    /// line whose length reads `description` ("7 chars").
    private static func isMarkerLine(_ line: String, description: Substring) -> Bool {
        let digits = description.utf8.prefix(while: HistoryTyping.isDigit)
        guard !digits.isEmpty else { return false }
        let singular = digits.drop(while: { $0 == 0x30 }).elementsEqual([0x31])
        guard description.utf8.dropFirst(digits.count).elementsEqual((singular ? " char" : " chars").utf8) else { return false }
        var rest = line[...]
        guard rest.hasPrefix("type") else { return false }
        rest = rest.dropFirst(4)
        if rest.hasPrefix(" #") {
            rest = rest.dropFirst(2)
            let elementDigits = rest.prefix(while: { $0.isASCII && $0.isNumber })
            guard !elementDigits.isEmpty else { return false }
            rest = rest.dropFirst(elementDigits.count)
        }
        let prefix = " [typed \(description)"
        guard rest.hasPrefix(prefix) else { return false }
        rest = rest.dropFirst(prefix.count)
        if rest.hasPrefix(": ") {
            rest = rest.dropFirst(2)
            guard rest.hasSuffix("]") else { return false }
            let kinds = ["text", "payment", "credential", "password", "card number",
                         "email", "phone", "card", "code", "pin", "secret"]
            return kinds.contains(String(rest.dropLast()))
        }
        return rest == "]"
    }

    fileprivate func redactingTyping(prefix: String, value: String) -> Step {
        let description = HistoryTyping.describe(value)
        var s = self
        s.line = "\(prefix) [typed \(description)]"
        s.text = ok ? "Typed \(description)" : Self.words(refusedTyping: error, via: via)
        s.error = error.flatMap(Self.code)
        return s
    }

    /// What history.json keeps of a refused typing step (public #2980): its
    /// head and the client's error code, never the rest of a reason, which may
    /// quote some of what was typed (the stop note keeps only the code too).
    static func words(refusedTyping error: String?, via: String?) -> String {
        words(for: "type", ok: false, error: error.flatMap(code), via: via)
    }

    /// "type_mismatch: the field reads ..." -> "type_mismatch".
    static func code(_ error: String) -> String? {
        let c = error.split(separator: ":", maxSplits: 1).first.map { $0.trimmingCharacters(in: .whitespaces) } ?? ""
        return c.isEmpty || c.contains(" ") ? nil : c
    }

    /// Plain words for a command line ("click 712 116" -> "Clicked").
    static func words(for line: String) -> String {
        guard let c = CommandParser.parse(line)?.command else { return line }
        switch c {
        case .type(let t): return "Typed \"\(t)\""
        case .click: return "Clicked"
        case .double: return "Double-clicked"
        case .press(let k): return "Pressed \(k.joined(separator: "+"))"
        case .scroll: return "Scrolled"
        case .drag: return "Dragged"
        case .move: return "Moved"
        case .wait(let ms): return "Waited \(ms) ms"
        case .say(let t): return "Said \"\(t)\""
        case .done(let t): return t.isEmpty ? "Done" : t
        case .inspect: return "Looked closer"
        case .pressElement: return "Pressed"
        case .typeElement(_, let t): return "Typed \"\(t)\""
        case .focusElement: return "Focused"
        case .open(let name): return "Opened \(name)"
        case .pointAt(_, _, let l), .pointElement(_, let l): return l.isEmpty ? "Pointed" : "Pointed at \"\(l)\""
        case .draw(let d): return DrawWords.done(d)
        case .clearInk: return "Cleared the drawings"
        default: return line
        }
    }
}

enum HistoryStore {
    /// Off for `--self-test`: its dry run never reads or joins the user's history.
    static var enabled = true
    static var url: URL {
        let dir = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0].appendingPathComponent("Freefall")
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        return dir.appendingPathComponent("history.json")
    }
    static func load() -> [TaskRecord] {
        guard enabled, let d = try? Data(contentsOf: url) else { return [] }
        return (try? JSONDecoder().decode([TaskRecord].self, from: d)) ?? []
    }
    static func save(_ t: [TaskRecord], session: String?) {
        guard enabled else { return }
        if let d = encoded(t, session: session) { try? d.write(to: url, options: .atomic) }
    }
    /// The file's bytes: the kept records, each typed value only as its length.
    static func encoded(_ t: [TaskRecord], session: String?) -> Data? {
        try? JSONEncoder().encode(TaskBook.retainingHistory(t, session: session).map(\.persisted))
    }
}

extension TaskRecord {
    /// What history.json and Copy log keep of this record: its steps' typed
    /// text as lengths, the values those steps typed scrubbed from its notes
    /// and from its other steps' lines, words and errors (a `done` or `say`
    /// line may quote one), and
    /// a request that was itself typing (the instant `type hello world`) as
    /// `type [typed 11 chars]`. Any other title stays as asked: Replay runs
    /// it again.
    var persisted: TaskRecord {
        var r = self
        var typed: [String] = []
        var typingIndices = Set<Int>()
        for (i, step) in steps.enumerated() {
            if step.isRedactedTyping {
                typingIndices.insert(i)
                continue
            }
            guard let (prefix, value) = step.historyTyping else { continue }
            r.steps[i] = step.redactingTyping(prefix: prefix, value: value)
            typed.append(value)
            typingIndices.insert(i)
        }
        guard !typed.isEmpty else { return r }
        let scrubber = TypedNoteScrubber(values: typed)
        for i in r.steps.indices where !typingIndices.contains(i) {
            r.steps[i].line = scrubber.scrub(r.steps[i].line)
            r.steps[i].text = scrubber.scrub(r.steps[i].text)
            // Copy log shows a failed step's reason, which may quote a value.
            r.steps[i].error = r.steps[i].error.map(scrubber.scrub)
        }
        if !notes.isEmpty { r.notes = notes.map(scrubber.scrub) }
        r.title = HistoryTyping.redactTitle(title, values: typed)
        return r
    }

    /// A title saved as a length: Replay has nothing to run.
    var titleIsRedacted: Bool { title.contains("[typed ") }

    static func scrub(_ note: String, values: [String]) -> String {
        TypedNoteScrubber(values: values).scrub(note)
    }
}

private enum HistoryTyping {
    typealias Scalars = Substring.UnicodeScalarView

    static func describe(_ value: String) -> String {
        let count = value.unicodeScalars.count
        return "\(count) \(count == 1 ? "char" : "chars")"
    }

    static func isDigit(_ byte: UInt8) -> Bool { (0x30...0x39).contains(byte) }

    static func isWhitespace(_ scalar: Unicode.Scalar) -> Bool {
        scalar.properties.isWhitespace
    }

    static func isSeparator(_ scalar: Unicode.Scalar) -> Bool {
        isWhitespace(scalar) || scalar.properties.generalCategory == .format
    }

    static func isDelimiter(_ scalar: Unicode.Scalar) -> Bool {
        isSeparator(scalar) ||
        (CharacterSet.punctuationCharacters.contains(scalar) &&
         !scalar.properties.isXIDContinue && scalar != "-")
    }

    static func normalize(_ line: String) -> String {
        var s = line
        for (a, b) in [("“", "\""), ("”", "\""), ("„", "\""), ("‘", "'"), ("’", "'")] {
            s = s.replacingOccurrences(of: a, with: b)
        }
        s = trimmed(s)
        while true {
            let before = s
            if let r = s.range(of: #"^(?:[-*•>]+\s*|\d+[.)]\s+|`+)"#, options: .regularExpression) {
                s.removeSubrange(r)
            }
            while s.hasSuffix("`") { s.removeLast() }
            s = trimmed(s)
            if s == before { break }
        }
        if let r = s.range(of: #"(?s)^([A-Za-z_]+)\((.*)\)\s*;?$"#, options: .regularExpression),
           r == s.startIndex..<s.endIndex,
           let open = s.firstIndex(of: "("), let close = s.lastIndex(of: ")") {
            s = String(s[..<open]) + " " + String(s[s.index(after: open)..<close])
        }
        return s
    }

    private static func trimmed(_ line: String, separator: (Unicode.Scalar) -> Bool = HistoryTyping.isSeparator) -> String {
        let scalars = line.unicodeScalars
        var start = scalars.startIndex
        var end = scalars.endIndex
        while start < end, separator(scalars[start]) { start = scalars.index(after: start) }
        while end > start {
            let previous = scalars.index(before: end)
            guard separator(scalars[previous]) else { break }
            end = previous
        }
        return String(line[start..<end])
    }

    static func split(_ line: String, separator: (Unicode.Scalar) -> Bool = HistoryTyping.isSeparator) -> (verb: String, tail: Scalars)? {
        let line = line.unicodeScalars.drop(while: separator)
        for count in [4, 5] {
            let verb = String(line.prefix(count))
            if (count == 4 ? "type" : "write") == verb.lowercased() {
                return (verb, line.dropFirst(count))
            }
        }
        return nil
    }

    static let quotes: [Unicode.Scalar: Unicode.Scalar] = ["\"": "\"", "'": "'", "“": "”", "‘": "’", "„": "”"]

    static func payload(_ tail: Scalars, separator: (Unicode.Scalar) -> Bool = HistoryTyping.isSeparator) -> (element: String?, value: Scalars) {
        var rest = tail.drop(while: separator)
        var element: String?
        if rest.first == "#" {
            let digits = rest.dropFirst().prefix(while: { (0x30...0x39).contains($0.value) })
            if !digits.isEmpty,
               rest[digits.endIndex...].first.map({ separator($0) || $0 == ":" || $0 == "," || quotes[$0] != nil }) ?? true {
                element = String(rest[..<digits.endIndex])
                rest = rest[digits.endIndex...].drop(while: separator)
                if rest.first == "," { rest = rest.dropFirst().drop(while: separator) }
            }
        }
        if rest.first == ":" { rest = rest.dropFirst().drop(while: separator) }
        return (element, rest)
    }

    static func unescape(_ value: String) -> String {
        guard value.contains("\\") else { return value }
        let scalars = Array(value.unicodeScalars)
        var out = ""
        var i = 0
        while i < scalars.count {
            let scalar = scalars[i]
            if scalar == "\\", i + 1 < scalars.count {
                let next = scalars[i + 1]
                switch next {
                case "n": out.unicodeScalars.append("\n")
                case "t": out.unicodeScalars.append("\t")
                case "\"", "'", "\\": out.unicodeScalars.append(next)
                default:
                    out.unicodeScalars.append(scalar)
                    out.unicodeScalars.append(next)
                }
                i += 2
                continue
            }
            out.unicodeScalars.append(scalar)
            i += 1
        }
        return out
    }

    static func unquote(_ value: Scalars, allowUnclosed: Bool = false, unescape: Bool = false) -> String {
        var value = value
        if allowUnclosed {
            while let last = value.last, isSeparator(last) { value = value.dropLast() }
        }
        if let first = value.first, let closing = quotes[first] {
            let rest = value.dropFirst()
            if let last = rest.last, allowUnclosed ? last == closing : "\"'”’".unicodeScalars.contains(last) {
                let inner = String(rest.dropLast())
                return unescape ? Self.unescape(inner) : inner
            }
            if allowUnclosed {
                let inner = String(rest)
                return unescape ? Self.unescape(inner) : inner
            }
        }
        return String(value)
    }

    static func redactTitle(_ title: String, values: [String]) -> String {
        let redacted = redactTitle(title, values: values, separator: isWhitespace)
        if redacted != title { return redacted }
        return redactTitle(title, values: values, separator: isSeparator)
    }

    private static func redactTitle(_ title: String, values: [String], separator: (Unicode.Scalar) -> Bool) -> String {
        let trimmed = trimmed(title, separator: separator)
        guard let (verb, tail) = split(trimmed, separator: separator), let first = tail.first, separator(first) else { return title }
        // Instant requests keep literal backslashes. A matching step is what
        // distinguishes typing from a request that should remain replayable.
        let rawSingle = String(tail.dropFirst())
        if !rawSingle.isEmpty, values.contains(rawSingle) { return "\(verb) [typed \(describe(rawSingle))]" }
        let trimmedTail = tail.drop(while: separator)
        let rawDirect = String(trimmedTail)
        if !rawDirect.isEmpty, values.contains(rawDirect) { return "\(verb) [typed \(describe(rawDirect))]" }
        let direct = unquote(trimmedTail)
        if !direct.isEmpty, values.contains(direct) { return "\(verb) [typed \(describe(direct))]" }
        let (element, payload) = payload(tail, separator: separator)
        if let element {
            let afterElement = trimmedTail.dropFirst(element.unicodeScalars.count)
            if let first = afterElement.first, separator(first) {
                let rawSingle = String(afterElement.dropFirst())
                if !rawSingle.isEmpty, values.contains(rawSingle) {
                    return "\(verb) \(element) [typed \(describe(rawSingle))]"
                }
            }
        }
        let rawValue = String(payload)
        if let element, !rawValue.isEmpty, values.contains(rawValue) {
            return "\(verb) \(element) [typed \(describe(rawValue))]"
        }
        let value = unquote(payload)
        guard let element, !value.isEmpty, values.contains(value) else { return title }
        return "\(verb) \(element) [typed \(describe(value))]"
    }

    /// The value as a command line may write it: backslashes, newlines and tabs
    /// escaped; quotes escaped as the line's quoting needs them.
    static func commandEscapedForms(_ value: String) -> [String] {
        let hasDouble = value.unicodeScalars.contains("\"")
        let hasSingle = value.unicodeScalars.contains("'")
        let hasOther = value.unicodeScalars.contains(where: { $0 == "\\" || $0 == "\n" || $0 == "\t" })
        guard hasDouble || hasSingle || hasOther else { return [] }
        var forms: [String] = []
        var seen = Set<String>()
        func add(escapeDouble: Bool, escapeSingle: Bool) {
            var out = ""
            for scalar in value.unicodeScalars {
                switch scalar {
                case "\\": out += "\\\\"
                case "\"": out += escapeDouble ? "\\\"" : "\""
                case "'": out += escapeSingle ? "\\'" : "'"
                case "\n": out += "\\n"
                case "\t": out += "\\t"
                default: out.unicodeScalars.append(scalar)
                }
            }
            if out != value, seen.insert(out).inserted { forms.append(out) }
        }
        add(escapeDouble: true, escapeSingle: true)
        if hasSingle { add(escapeDouble: true, escapeSingle: false) }
        if hasDouble { add(escapeDouble: false, escapeSingle: true) }
        if hasDouble && hasSingle { add(escapeDouble: false, escapeSingle: false) }
        return forms
    }
}

private struct TypedNoteScrubber {
    private final class Needle {
        let scalars: [UInt32]
        let marker: String

        // KMP: how much of a partial match survives a mismatch.
        lazy var prefix: [Int] = {
            var prefix = Array(repeating: 0, count: scalars.count)
            for i in 1..<scalars.count {
                var matched = prefix[i - 1]
                let scalar = scalars[i]
                while matched > 0, scalars[matched] != scalar { matched = prefix[matched - 1] }
                if scalars[matched] == scalar { matched += 1 }
                prefix[i] = matched
            }
            return prefix
        }()

        init(_ value: String, marker: String? = nil) {
            scalars = value.decomposedStringWithCanonicalMapping.unicodeScalars.map(\.value)
            self.marker = marker ?? "[typed \(HistoryTyping.describe(value))]"
        }
    }

    private let needles: [Needle]

    init(values: [String]) {
        var entries: [(text: String, marker: String)] = []
        var seen = Set<String>()
        for value in values where value.unicodeScalars.count >= 3 {
            let marker = "[typed \(HistoryTyping.describe(value))]"
            for text in [value] + HistoryTyping.commandEscapedForms(value) where seen.insert(text).inserted {
                entries.append((text, marker))
            }
        }
        needles = entries.sorted { $0.text.count > $1.text.count }
            .map { Needle($0.text, marker: $0.marker) }
    }

    func scrub(_ note: String) -> String {
        guard !needles.isEmpty else { return note }
        let original = Array(note.unicodeScalars)
        let (normalized, boundaries) = Self.normalizedNote(note, original: original)
        var replacements: [(start: Int, end: Int, marker: String)] = []
        for needle in needles where needle.scalars.count <= normalized.count {
            var merged: [(start: Int, end: Int, marker: String)] = []
            var offset = 0
            // Scan the gaps between longer matches, in their original order.
            for previous in 0...replacements.count {
                let limit = previous < replacements.count ? replacements[previous].start : normalized.count
                // Consume adjacent matches with one contiguous comparison each.
                while needle.scalars.count <= limit - offset {
                    let end = offset + needle.scalars.count
                    guard boundaries?[offset] != -1, boundaries?[end] != -1,
                          Self.matches(needle.scalars, at: offset, in: normalized) else { break }
                    merged.append((offset, end, needle.marker))
                    offset = end
                }
                var matched = 0
                for i in offset..<limit {
                    let scalar = normalized[i]
                    while matched > 0, needle.scalars[matched] != scalar { matched = needle.prefix[matched - 1] }
                    if needle.scalars[matched] == scalar { matched += 1 }
                    if matched == needle.scalars.count {
                        let end = i + 1
                        let start = end - matched
                        if boundaries?[start] == -1 || boundaries?[end] == -1 {
                            matched = needle.prefix[matched - 1]
                        } else {
                            merged.append((start, end, needle.marker))
                            matched = 0
                        }
                    }
                }
                if previous < replacements.count {
                    merged.append(replacements[previous])
                    offset = replacements[previous].end
                }
            }
            replacements = merged
        }
        guard !replacements.isEmpty else { return note }
        // Only original note ranges can match. Render replacements once.
        var result = ""
        var end = 0
        for (start, stop, marker) in replacements {
            result.unicodeScalars.append(contentsOf: original[end..<(boundaries?[start] ?? start)])
            result.append(marker)
            end = boundaries?[stop] ?? stop
        }
        result.unicodeScalars.append(contentsOf: original[end...])
        return result
    }

    private static func matches(_ pattern: [UInt32], at offset: Int, in input: [UInt32]) -> Bool {
        input.withUnsafeBufferPointer { input in
            pattern.withUnsafeBytes { pattern in
                memcmp(input.baseAddress! + offset, pattern.baseAddress!, pattern.count) == 0
            }
        }
    }

    /// Build NFD alongside its original scalar offsets. Only combining marks
    /// out of canonical order need whole-string normalization.
    private static func normalizedNote(_ note: String, original: [Unicode.Scalar]) -> ([UInt32], [Int]?) {
        guard note.utf8.count != original.count else { return (original.map(\.value), nil) }
        typealias Part = (scalars: [UInt32], firstClass: UInt8, lastClass: UInt8)
        var decomposed: [Unicode.Scalar: Part] = [:]
        var expanded: [UInt32] = []
        var boundaries = [0]
        var last: Unicode.Scalar?
        var part: Part = ([], 0, 0)
        var previousClass: UInt8 = 0
        var needsReordering = false
        expanded.reserveCapacity(original.count)
        boundaries.reserveCapacity(original.count + 1)
        for (i, scalar) in original.enumerated() {
            if scalar != last {
                if let cached = decomposed[scalar] {
                    part = cached
                } else {
                    let scalars = Array(String(scalar).decomposedStringWithCanonicalMapping.unicodeScalars)
                    part = (scalars.map(\.value), scalars.first!.properties.canonicalCombiningClass.rawValue,
                            scalars.last!.properties.canonicalCombiningClass.rawValue)
                    decomposed[scalar] = part
                }
                last = scalar
            }
            if part.firstClass != 0, previousClass > part.firstClass { needsReordering = true }
            previousClass = part.lastClass
            if part.scalars.count == 2 {
                // A base and accent share one original scalar. The boundary between them
                // is still unavailable for a match, without building a sequence per accent.
                expanded.append(part.scalars[0])
                expanded.append(part.scalars[1])
                boundaries.append(-1)
            } else {
                expanded.append(contentsOf: part.scalars)
                if part.scalars.count > 1 {
                    boundaries.append(contentsOf: repeatElement(-1, count: part.scalars.count - 1))
                }
            }
            boundaries.append(i + 1)
        }
        guard needsReordering else { return (expanded, boundaries) }
        let normalized = note.decomposedStringWithCanonicalMapping.unicodeScalars.map(\.value)
        var start = 0
        for character in note {
            let end = String(character).unicodeScalars.reduce(start) { $0 + decomposed[$1]!.scalars.count }
            let indices = start..<end
            if let first = indices.first(where: { expanded[$0] != normalized[$0] }),
               let last = indices.last(where: { expanded[$0] != normalized[$0] }) {
                for i in (first + 1)..<(last + 1) { boundaries[i] = -1 }
            }
            start = end
        }
        return (normalized, boundaries)
    }
}

/// Permission checks; none of these prompt.
final class PermissionsModel: ObservableObject {
    @Published var screen = CGPreflightScreenCaptureAccess()
    @Published var accessibility = AXPermission.trusted
    // Microphone state lives in MicrophonePermission (FreefallClient/Audio.swift).
    private var timer: Timer?

    func poll() {
        stopPolling()
        refresh()
        timer = Timer.scheduledTimer(withTimeInterval: 1, repeats: true) { [weak self] _ in self?.refresh() }
    }
    func stopPolling() {
        timer?.invalidate()
        timer = nil
    }
    func refresh() {
        screen = CGPreflightScreenCaptureAccess()
        accessibility = AXPermission.trusted
    }
    /// This app's grants as `InputReadiness` reads them (no prompt).
    static var current: InputReadiness.Permissions {
        let mic: InputReadiness.Microphone = switch AVCaptureDevice.authorizationStatus(for: .audio) {
        case .authorized: .allowed
        case .denied: .denied
        case .restricted: .restricted
        default: .notAsked
        }
        return InputReadiness.Permissions(screenRecording: CGPreflightScreenCaptureAccess(),
                                          accessibility: AXPermission.trusted, microphone: mic,
                                          inputMonitoring: CGPreflightListenEventAccess())
    }
    /// Accessibility, Screen Recording and Microphone are all allowed (no prompt).
    static var allGranted: Bool {
        AXPermission.trusted && CGPreflightScreenCaptureAccess()
            && AVCaptureDevice.authorizationStatus(for: .audio) == .authorized
    }
    static func open(_ pane: String, done: @escaping @MainActor (PermissionAsk.Outcome) -> Void = { _ in }) {
        // macOS lists an app under a privacy setting only after the app has asked for it.
        switch pane {
        case "Privacy_Microphone":
            if AVCaptureDevice.authorizationStatus(for: .audio) == .notDetermined {
                AVCaptureDevice.requestAccess(for: .audio) { _ in }
                return
            }
            openPage(pane)
        case "Privacy_ScreenCapture":
            // Its alert's Open System Settings button opens the page; opening
            // it here too left the alert open, and an open alert stops the
            // next permission from being listed (PermissionAsk).
            ask(pane, allowed: CGPreflightScreenCaptureAccess(), request: { _ = CGRequestScreenCaptureAccess() }, done: done)
        case "Privacy_Accessibility":
            AppState.store.set(true, forKey: AccessibilityCheck.askedKey)  // from now on the grant is read
            ask(pane, allowed: AXPermission.trusted, request: {
                _ = AXIsProcessTrustedWithOptions(["AXTrustedCheckOptionPrompt": true] as CFDictionary)
            }, done: done)
        default: openPage(pane)
        }
    }

    static func ask(_ pane: String, allowed: Bool, request: @escaping () -> Void,
                    done: @escaping @MainActor (PermissionAsk.Outcome) -> Void = { _ in }) {
        Task { @MainActor in
            let front = { NSWorkspace.shared.frontmostApplication?.bundleIdentifier == "com.apple.systempreferences" }
            let outcome = await PermissionAsk.ask(alreadyAllowed: allowed, bringOpenAlertForward: bringOpenAlertForward,
                                                  request: request,
                                                  wait: { try await Task.sleep(for: PermissionAsk.alertWait) },
                                                  // The alert window in the list, or the alert took the front:
                                                  // it can come up with Freefall still active.
                                                  alertShown: { alertWindowOpen() || !NSApp.isActive },
                                                  alertOpen: { alertWindowOpen() },
                                                  settingsInFront: front,
                                                  poll: { try await Task.sleep(for: .milliseconds(500)) },
                                                  openSettings: {
                                                      permissionLog.notice("\(pane, privacy: .public): open the page, System Settings in front \(front(), privacy: .public)")
                                                      openPage(pane)
                                                  })
            permissionLog.notice("\(pane, privacy: .public): \(String(describing: outcome), privacy: .public)")
            done(outcome)
        }
    }

    /// Each ask and page open, readable in the unified log (category "permissions"):
    /// the test-Mac runs could not tell which way a permission page was opened.
    static let permissionLog = Logger(subsystem: SessionLog.subsystem, category: "permissions")

    static func alertWindowOpen() -> Bool {
        let list = CGWindowListCopyWindowInfo([.optionOnScreenOnly, .excludeDesktopElements], kCGNullWindowID) as? [[String: Any]]
        return PermissionAlertWindow.pid(in: list ?? []) != nil
    }

    /// An open macOS permission alert (Accessibility or Screen Recording), to
    /// the front. Owner names and pids in the window list need no permission.
    static func bringOpenAlertForward() -> Bool {
        let list = CGWindowListCopyWindowInfo([.optionOnScreenOnly, .excludeDesktopElements], kCGNullWindowID) as? [[String: Any]]
        guard let pid = PermissionAlertWindow.pid(in: list ?? []),
              let app = NSRunningApplication(processIdentifier: pid) else { return false }
        NSApp.activate()  // a click in the non-activating command box leaves Freefall inactive
        NSApp.yieldActivation(to: app)
        app.activate()
        return true
    }

    static func openPage(_ pane: String) {
        if let u = URL(string: "x-apple.systempreferences:com.apple.preference.security?\(pane)") { NSWorkspace.shared.open(u) }
    }
}
