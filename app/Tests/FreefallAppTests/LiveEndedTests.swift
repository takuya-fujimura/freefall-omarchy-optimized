@testable import FreefallClient
@testable import FreefallCore
import Testing
@testable import FreefallApp

/// The brain ends Live with live.state on=false and an error both when a
/// start fails and when a running session closes (the provider ended it,
/// "live session closed"). Only the first is "Live did not start".
@MainActor
@Suite struct LiveEndedTests {
    func liveOn() -> (AppState, ClientSession) {
        let state = onboardingState()
        let s = ClientSession(config: SessionConfig())
        state.session = s
        state.wire(s)
        state.live = true
        return (state, s)
    }

    func liveState(_ s: ClientSession, on: Bool, error: String? = nil) {
        let data: JSONValue = error.map { ["on": .bool(on), "provider": "gemini:live", "error": .string($0)] }
            ?? ["on": .bool(on), "provider": "gemini:live"]
        s.handle(Envelope(type: EventType.liveState, ts: 0, data: data))
    }

    @Test func aSessionThatRanAndClosedSaysLiveStopped() {
        let (state, s) = liveOn()
        liveState(s, on: true)
        #expect(state.live && state.liveRan)
        liveState(s, on: false, error: "live session closed")
        #expect(!state.live)
        #expect(state.overlay.model.labelText == "Live stopped")
        #expect(state.liveError == "live session closed")
    }

    @Test func aRefusedStartSaysLiveDidNotStart() {
        let (state, s) = liveOn()
        liveState(s, on: false, error: "Gemini Live refused the connection")
        #expect(!state.live)
        #expect(state.overlay.model.labelText == "Live did not start")
        #expect(state.liveError == "Gemini Live refused the connection")
    }

    @Test func aMissingKeyStillSaysSo() {
        let (state, s) = liveOn()
        liveState(s, on: false, error: "Live needs a Gemini API key: add one in Settings > Models")
        #expect(state.overlay.model.labelText == "Live needs an API key")
    }
}
