import Foundation
import Testing
@testable import FreefallApp
@testable import FreefallClient
@testable import FreefallCore

/// Public #1250: a brain started by hand with a hosted planner and an OpenAI
/// key in its shell uses OpenAI for the safety check and speech-to-text. The
/// app names what the brain reports in `session.created`, and closes the
/// session before sending anything to a company the user has not accepted.
@MainActor
struct BrainReportedRecipientsTests {
    /// The app on `provider`/`model`, with consent for exactly what its own
    /// settings name, and a session that reports `created`.
    func connected(_ created: SessionCreated, provider: String = "Local", model: String = "qwen2.5vl:7b")
        -> (AppState, ClientSession, () -> Int) {
        let state = onboardingState()
        state.provider = provider
        state.model = model
        state.consent = Disclosure.Consent(accepted: Set(state.recipients(includeLive: false)))
        #expect(state.disclosureAccepted)
        var disclosed = 0
        state.showDisclosure = { disclosed += 1 }
        state.pendingText = ["open Notes"]
        let s = ClientSession(config: SessionConfig())
        state.session = s
        state.status = .connecting
        state.wire(s)
        s.events.connected(created)
        return (state, s, { disclosed })
    }

    /// What the app names for a brain-side self-hosted server when the brain
    /// does not say the screen stays on this Mac (`Disclosure.screenRecipient`).
    static let byBrain = "the Ollama server set in the brain's config"

    /// A current brain's session.created: `screen_local` as the brain sends it.
    static func created(_ session: String, decider: String, stt: String? = nil, voiceLocal: Bool? = nil,
                        screenLocal: Bool?) -> SessionCreated {
        var c = SessionCreated(session: session, provider: "ollama:qwen2.5vl:7b", decider: decider, stt: stt,
                               voice_local: voiceLocal)
        c.screen_local = screenLocal
        return c
    }

    @Test func aBrainUsingOpenAIClosesAndAsks() {
        // The safety check gets the screen, so the brain says screen_local
        // false. That one bit does not say which job leaves, so its Ollama
        // server is named too: never "this Mac" without the brain's word.
        let (state, _, disclosed) = connected(Self.created(
            "s-hand", decider: "openai:gpt-6-luna", stt: "openai:gpt-4o-mini-transcribe", voiceLocal: false,
            screenLocal: false))
        #expect(state.recipients(includeLive: false) == ["OpenAI", Self.byBrain])
        #expect(state.disclosureText.contains("OpenAI"))
        #expect(!state.disclosureAccepted && state.needsDisclosure && disclosed() == 1)
        #expect(state.session == nil && state.status == .off)
        #expect(state.pendingText == ["open Notes"])  // not sent; waits for the answer

        // Accepting asks the brain again; this time OpenAI is accepted.
        state.consent.accept(state.shownRecipients)
        #expect(state.consent.covers(["OpenAI", Self.byBrain]))
    }

    @Test func speechToTextAloneIsNamed() {
        let (state, _, _) = connected(Self.created(
            "s-stt", decider: "local", stt: "openai:gpt-4o-mini-transcribe", voiceLocal: false, screenLocal: true))
        #expect(state.recipients(includeLive: false) == ["OpenAI"])
        #expect(state.session == nil)
    }

    /// The default setup: OpenRouter with its key saved, no OpenAI key, voice
    /// not on this Mac. The brain the app starts turns the checker and
    /// speech-to-text it has no key for off (serve_notes), so it reports
    /// nothing the consent does not already cover.
    @Test func theDefaultSetupConnectsWithoutAskingAgain() {
        let (state, s, disclosed) = connected(SessionCreated(
            session: "s-app", provider: "openrouter:google/gemini-3.1-flash-lite", decider: "local",
            stt: "off", voice_local: false), provider: "OpenRouter", model: "google/gemini-3.1-flash-lite")
        #expect(state.recipients(includeLive: false) == ["OpenRouter (Google model)"])
        #expect(state.disclosureAccepted && disclosed() == 0)
        #expect(state.status == .connected && state.session === s)
    }

    @Test func aBrainThatStaysHereConnects() {
        let (state, s, disclosed) = connected(Self.created(
            "s-loc", decider: "local", stt: "openai:gpt-4o-mini-transcribe", voiceLocal: true, screenLocal: true))
        #expect(state.recipients(includeLive: false).isEmpty)
        #expect(state.disclosureAccepted && disclosed() == 0)
        #expect(state.status == .connected && state.session === s)
        #expect(state.pendingText.isEmpty)  // sent
    }

    /// A brain started with its own FREEFALL_OLLAMA_BASE_URL (a remote
    /// host the app cannot see) says screen_local false: the app closes and
    /// asks, though the user accepted "this Mac" before.
    @Test func aBrainWithARemoteOllamaOnlyItKnowsClosesAndAsks() {
        let (state, _, disclosed) = connected(Self.created(
            "s-remote", decider: "local", stt: "off", voiceLocal: false, screenLocal: false))
        #expect(state.recipients(includeLive: false) == [Self.byBrain])
        #expect(!state.disclosureAccepted && disclosed() == 1)
        #expect(state.session == nil && state.pendingText == ["open Notes"])
    }

    /// Public #2045: the menu bar and its tooltip tell a cloud planner from
    /// cloud speech-to-text alone, only on the brain's word.
    @Test func cloudSpeechToTextAloneReadsAsVoice() {
        func voice(screenLocal: Bool?, decider: String = "local", brain: String = Freefall.defaultBrainURL) -> AppState {
            let state = onboardingState()
            state.provider = "Local"
            state.model = "qwen2.5vl:7b"
            state.voiceOn = false
            state.consent = Disclosure.Consent(accepted: ["OpenAI", Self.byBrain])
            var config = SessionConfig()
            config.brainURL = URL(string: brain)!
            let s = ClientSession(config: config)
            state.session = s
            state.wire(s)
            var created = SessionCreated(session: "s-voice", provider: "ollama:qwen2.5vl:7b", decider: decider,
                                         stt: "openai:gpt-4o-mini-transcribe", voice_local: false)
            created.screen_local = screenLocal
            s.events.connected(created)
            state.label = .thinking
            return state
        }
        let state = voice(screenLocal: true)
        #expect(state.status == .connected)
        #expect(state.menuBarTitle == "Voice → OpenAI")
        #expect(state.sendingText == "Sending your voice to OpenAI; your screen and app text stay on this Mac")
        // Live with an OpenAI model streams the screen to the same company.
        state.liveProvider = "openai-realtime:gpt-realtime"
        state.live = true
        #expect(state.menuBarTitle == "Screen → OpenAI")
        state.live = false
        #expect(state.menuBarTitle == "Voice → OpenAI")
        // Replies read by the cloud voice send their text to OpenAI too.
        state.voiceOn = true
        state.voiceEngine = .openai
        #expect(state.menuBarTitle == "Screen → OpenAI")

        // The safety check in the cloud, and an older brain: the screen may
        // leave, and the brain's own Ollama server is named with OpenAI.
        #expect(voice(screenLocal: false, decider: "openai:gpt-6-luna").menuBarTitle
            == "Screen → OpenAI, \(Self.byBrain)")
        #expect(voice(screenLocal: nil).sendingText
            == "Sending your screen, voice and app text to OpenAI and \(Self.byBrain)")

        // A brain on another computer receives the frames, whatever it keeps there.
        let remote = voice(screenLocal: true, brain: "wss://gpu-box.lan:8765/v1/session")
        #expect(remote.menuBarTitle == "Screen → OpenAI, \(Self.byBrain)")
        #expect(!remote.sendingText.contains("stay on this Mac"))
    }

    @Test func anOlderBrainWithoutSpeechToTextNamesItAsUnknown() {
        // It says nothing of its screen either: its Ollama server is named too.
        let (state, _, disclosed) = connected(SessionCreated(session: "s-old", provider: "ollama:qwen2.5vl:7b", decider: "local"))
        #expect(state.recipients(includeLive: false) == ["an unknown speech-to-text service", Self.byBrain])
        #expect(state.session == nil && disclosed() == 1)
        // With the voice on this Mac and the screen too, it has nothing to name.
        let (here, s, _) = connected(Self.created("s-old2", decider: "local", voiceLocal: true, screenLocal: true))
        #expect(here.status == .connected && here.session === s)
    }
}
