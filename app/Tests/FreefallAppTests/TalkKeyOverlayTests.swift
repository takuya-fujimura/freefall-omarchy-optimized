import Combine
import Foundation
import FreefallClient
import FreefallCore
import QuartzCore
import Testing
@testable import FreefallApp

private struct MicFailure: Error {}

/// A microphone that notes what the overlay showed when it was asked to start.
private final class OrderMic: MicrophoneStreaming {
    var onChunk: ((Data) -> Void)?
    var onLevel: ((Double) -> Void)?
    var deviceID: UInt32?
    var startError: Error?
    /// Stand-in for the time the real microphone takes to open.
    var startDelay: TimeInterval = 0
    var atStart: () -> Void = {}
    private(set) var starts = 0

    func start() throws {
        starts += 1
        atStart()
        if startDelay > 0 { Thread.sleep(forTimeInterval: startDelay) }
        if let startError { throw startError }
    }

    func stop() {}
}

@MainActor
private func talkState(_ mic: OrderMic, microphone: InputReadiness.Microphone = .allowed) -> AppState {
    KeychainStore.service = "ai.freefall.talk-key-overlay-tests"
    let suite = "ai.freefall.app.talk-key-overlay-tests"
    let store = UserDefaults(suiteName: suite)!
    store.removePersistentDomain(forName: suite)
    let s = AppState(store: store, mic: mic)
    s.keyIsSaved = { _ in false }
    s.chatgptSignIn = .chatgpt
    s.agentAccounts = [.codex: .signedIn, .claude: .missing, .antigravity: .missing]
    s.speechModel = ""
    s.provider = "OpenAI"
    s.model = "gpt-6-luna"
    s.captureMode = .screen
    s.voiceOn = true
    s.consent = Disclosure.Consent(accepted: Set(s.recipients(includeLive: true)))
    s.startAudioWatch = { _ in { } }
    s.readPermissions = { .init(screenRecording: true, accessibility: true, microphone: microphone) }
    s.recordReadiness = { _ in }
    s.session = ClientSession(config: SessionConfig())
    s.status = .connected
    return s
}

@MainActor @Test func talkKeyDrawsListeningBeforeTheMicrophoneStarts() {
    let mic = OrderMic()
    let s = talkState(mic)
    var seen: (BuddyState, Int)?
    mic.atStart = { seen = (s.overlay.model.state, s.overlay.draws) }
    var startsWhenRecorded: [Int] = []
    s.recordReadiness = { _ in startsWhenRecorded.append(mic.starts) }
    s.startListening()
    #expect(seen?.0 == .listening, "the overlay shows the press before the microphone opens")
    #expect(seen?.1 == 1, "and that frame is drawn before it")
    #expect(startsWhenRecorded == [1], "the status file is written after the microphone, once")
    #expect(s.listening)
    #expect(s.overlay.model.state == .listening)
}

@MainActor @Test func talkKeyMicrophoneFailureStillEndsInTheError() {
    let mic = OrderMic()
    mic.startError = MicFailure()
    let s = talkState(mic)
    var recorded = 0
    s.recordReadiness = { _ in recorded += 1 }
    s.startListening()
    #expect(!s.listening)
    #expect(s.overlay.model.state == .error)
    #expect(s.overlay.model.labelText == "Microphone unavailable")
    #expect(recorded == 1)
    // The next press starts again from scratch.
    mic.startError = nil
    s.startListening()
    #expect(s.listening)
    #expect(s.overlay.model.state == .listening)
}

@MainActor @Test func talkKeyWithDeniedMicrophoneNeverShowsListening() {
    let mic = OrderMic()
    let s = talkState(mic, microphone: .denied)
    var states: [BuddyState] = []
    let watch = s.overlay.model.$state.sink { states.append($0) }
    var recorded = 0
    s.recordReadiness = { _ in recorded += 1 }
    s.startListening()
    watch.cancel()
    #expect(!states.contains(.listening), "a denied microphone says so instead of showing Listening")
    #expect(s.overlay.model.state == .error)
    #expect(mic.starts == 0)
    #expect(s.overlay.draws == 0)
    #expect(recorded == 1, "the status file still records the denied microphone")
}

@MainActor @Test(arguments: ["no session", "connecting", "unreachable"])
func talkKeyWithTheBrainConnectionDownNeverShowsListening(_ down: String) {
    let mic = OrderMic()
    let s = talkState(mic)
    s.autoStartBrain = true
    s.brainURL = "ws://127.0.0.1:8765/v1/session"
    var connects = 0
    s.ensureBrain = { _, _ in connects += 1 }  // the attempt never finishes
    switch down {
    case "no session": s.session = nil; s.status = .off
    case "connecting": s.status = .connecting
    default: s.status = .unreachable("Test connection unavailable")
    }
    var states: [BuddyState] = []
    let watch = s.overlay.model.$state.sink { states.append($0) }
    s.startListening()
    watch.cancel()
    #expect(!states.contains(.listening), "\(down): the overlay never shows Listening without a connection")
    #expect(s.overlay.draws == 0, "\(down): no early Listening frame is drawn")
    #expect(mic.starts == 0, "\(down): the microphone stays closed")
    #expect(!s.listening)
    #expect(s.overlay.model.state == .error)
    #expect(connects == (down == "connecting" ? 0 : 1), "\(down): one connection attempt, none while connecting")
}

@MainActor @Test func talkKeyReleaseAfterPressStopsTheMicrophoneAsBefore() {
    let mic = OrderMic()
    let s = talkState(mic)
    s.startListening()
    s.stopListening()
    #expect(!s.listening)
    #expect(s.overlay.model.state == .thinking)
}

/// Code timing on the host (no microphone, no window): with a 40 ms stand-in
/// for the microphone opening, the press reaches its drawn frame without
/// waiting for it. Prints p50 and p95 over 20 presses. The frame counts as
/// drawn at `drawNow` when the press draws before the microphone, else when
/// the handler returns to the run loop (where the frame would commit).
@MainActor @Test func talkKeyPressToDrawnFrameDoesNotWaitForTheMicrophone() {
    let mic = OrderMic()
    mic.startDelay = 0.04
    let s = talkState(mic)
    var drawn: [Double] = []
    var returned: [Double] = []
    for _ in 0..<20 {
        var t0 = 0.0
        var drawnEarly: Double?
        let draws = s.overlay.draws
        mic.atStart = {
            if s.overlay.draws > draws, s.overlay.model.state == .listening {
                drawnEarly = (CACurrentMediaTime() - t0) * 1000
            }
        }
        t0 = CACurrentMediaTime()
        s.startListening()
        let back = (CACurrentMediaTime() - t0) * 1000
        returned.append(back)
        drawn.append(drawnEarly ?? back)
        s.stopListening()
        s.overlay.model.set(state: .idle)
    }
    func pct(_ xs: [Double], _ p: Double) -> Double {
        let v = xs.sorted()
        return v[min(v.count - 1, Int((Double(v.count - 1) * p).rounded()))]
    }
    print(String(format: "talk-key code timing (host, stub mic 40 ms): press to drawn p50 %.2f p95 %.2f ms; "
        + "press to handler return p50 %.2f p95 %.2f ms", pct(drawn, 0.5), pct(drawn, 0.95),
        pct(returned, 0.5), pct(returned, 0.95)))
    #expect(drawn.count == 20)
    #expect(pct(drawn, 0.95) < 40, "the drawn frame is before the microphone stand-in")
    #expect(pct(returned, 0.5) >= 40)
}
