import Foundation
import Testing
@testable import FreefallApp
@testable import FreefallClient
@testable import FreefallCore

/// Public #2050: Local to Anthropic in Settings stopped the brain and never
/// asked for the disclosure that names Anthropic, so no brain ran until the
/// app was opened again. The switch asks at once; nothing starts before the
/// answer, and the answer starts the brain.
@MainActor
struct ProviderSwitchConsentTests {
    final class Calls {
        var disclosures = 0
        var specs: [String] = []
        var running = true
        var stops = 0
        /// The brain starts the app asked for, with how to answer each.
        var pending: [(spec: String, done: (BrainProcess.Outcome) -> Void)] = []
    }

    /// An install that accepted the disclosure for a model on this Mac, with
    /// its own brain running. No real brain starts or stops: `realStop` keeps
    /// the app's own stop, which finds no brain process here.
    func localUser(realStop: Bool = false) -> (AppState, Calls) {
        let s = onboardingState()
        let calls = Calls()
        s.onboarded = true  // consented before, onboarding finished
        s.autoStartBrain = true
        s.brainURL = "ws://127.0.0.1:8765/v1/session"
        s.provider = "Local"
        s.model = "qwen3-vl:4b-instruct"
        s.consent = Disclosure.Consent(accepted: [])  // agreed that nothing leaves the Mac
        #expect(s.disclosureAccepted)
        s.brainIsRunning = { calls.running }
        if !realStop {
            s.stopOwnBrain = { done in
                calls.stops += 1
                calls.running = false
                done()
            }
        }
        s.showDisclosure = { calls.disclosures += 1 }
        s.ensureBrain = { [unowned s] _, _ in calls.specs.append(s.brainProviderSpec) }  // never answers
        return (s, calls)
    }

    /// What Settings > Models does on a pick.
    func pick(_ name: String, _ s: AppState) {
        s.provider = name
        s.model = ModelChoice.preselectedModel(provider: name)
        s.brainSettingsChanged()
    }

    @Test func aNewCompanyIsAskedForAtOnceAndNothingStartsBeforeTheAnswer() {
        let (s, calls) = localUser()
        s.session = ClientSession(config: SessionConfig())
        s.status = .connected
        pick("Anthropic", s)
        #expect(calls.stops == 1, "the old brain is stopped")
        #expect(calls.disclosures == 1)
        #expect(s.needsDisclosure)
        #expect(s.disclosureText.contains("Anthropic"))
        #expect(s.disclosureNewLine == "New since you last agreed: Anthropic.")
        #expect(s.session == nil && s.status == .off, "the old session is closed")
        #expect(calls.specs.isEmpty, "no brain for Anthropic before the user accepts it")
    }

    /// The app's own stop works off the main thread, then goes on to the question.
    @Test func theRealStopGoesOnToTheQuestion() async throws {
        let (s, calls) = localUser(realStop: true)
        pick("Anthropic", s)
        for _ in 0..<400 where calls.disclosures == 0 { try await Task.sleep(nanoseconds: 5_000_000) }
        #expect(calls.disclosures == 1 && s.needsDisclosure && calls.specs.isEmpty)
    }

    @Test func acceptingStartsTheBrainWithTheNewModelOnce() {
        let (s, calls) = localUser()
        pick("Anthropic", s)
        s.acceptDisclosure()
        #expect(s.disclosureAccepted && !s.needsDisclosure)
        #expect(calls.specs == [s.providerSpec])
        #expect(s.providerSpec.hasPrefix("anthropic:"))
        #expect(calls.disclosures == 1)
    }

    /// The window was closed with no answer: the key saved next neither
    /// starts a brain nor asks over and over. The next request asks again.
    @Test func noAnswerLeavesTheBrainStopped() {
        let (s, calls) = localUser()
        pick("Anthropic", s)
        s.keySaved(account: "ANTHROPIC_API_KEY")
        #expect(calls.specs.isEmpty && calls.disclosures == 1)
        #expect(s.offersRetry, "Settings has a way back to the question")
        s.connect()  // Retry, or the next request
        #expect(calls.specs.isEmpty && calls.disclosures == 2)
        s.acceptDisclosure()
        #expect(calls.specs == [s.providerSpec] && !s.offersRetry)
    }

    /// A company already accepted needs no new answer: the brain restarts.
    @Test func anAcceptedCompanyRestartsWithoutAsking() {
        let (s, calls) = localUser()
        s.consent = Disclosure.Consent(accepted: ["Anthropic"])
        pick("Anthropic", s)
        #expect(calls.stops == 1)
        #expect(calls.specs == [s.providerSpec])
        #expect(calls.disclosures == 0 && !s.needsDisclosure)
    }

    /// The first onboarding accepts on "What is sent", before Permissions.
    /// Going back to the model page and picking a new company must not pop
    /// the disclosure and start a session before the permissions page: the
    /// brain only stops, as before the first consent (review of #2050).
    @Test func duringTheFirstOnboardingANewCompanyOnlyStopsTheBrain() {
        let (s, calls) = localUser()
        s.onboarded = false
        s.stopOwnBrain = { _ in calls.stops += 1 }
        pick("Anthropic", s)
        #expect(calls.stops == 1)
        #expect(calls.disclosures == 0 && !s.needsDisclosure)
        #expect(calls.specs.isEmpty && s.session == nil)
    }

    /// The race in the restart path: a start the app asked for before the
    /// switch (the Local brain) answers after the user picked Anthropic. That
    /// late answer must open no session, the Anthropic brain must not start
    /// before the answer, and a request typed meanwhile waits for it.
    @Test func aLateAnswerFromTheOldStartOpensNothingBeforeTheConsent() {
        let (s, calls) = localUser()
        calls.running = false
        s.ensureBrain = { [unowned s] _, done in calls.specs.append(s.brainProviderSpec); calls.pending.append((s.brainProviderSpec, done)) }
        s.connect()  // the Local brain is starting
        #expect(calls.specs.count == 1 && calls.specs[0].hasPrefix("ollama:"))
        calls.running = true
        pick("Anthropic", s)
        #expect(calls.disclosures == 1)
        s.pendingText.append(.init(text: "open the downloads folder", replay: false))
        calls.pending[0].done(.started)  // the old start answers late
        #expect(s.session == nil && s.status == .off, "no session from the stale start")
        #expect(s.needsDisclosure)
        #expect(calls.specs.count == 1, "no brain for Anthropic before the user accepts it")
        #expect(s.pendingText.count == 1, "the request waits for the answer")
    }

    /// Not accepting and going back to the old model starts it again, without
    /// another question.
    @Test func goingBackToAnAcceptedModelStartsItAgain() {
        let (s, calls) = localUser()
        pick("Anthropic", s)
        #expect(calls.disclosures == 1 && calls.specs.isEmpty)
        pick("Local", s)
        #expect(calls.specs == [s.providerSpec])
        #expect(s.providerSpec.hasPrefix("ollama:"))
        #expect(calls.disclosures == 1 && !s.needsDisclosure)
    }

    /// Not accepting one company and picking another asks about that one,
    /// once: saving its key does not ask again.
    @Test func anotherNewCompanyIsAskedForToo() {
        let (s, calls) = localUser()
        pick("Anthropic", s)
        pick("Gemini", s)
        #expect(calls.disclosures == 2 && s.needsDisclosure)
        #expect(s.disclosureNewLine == "New since you last agreed: Google.")
        s.keySaved(account: "GEMINI_API_KEY")
        #expect(calls.disclosures == 2 && calls.specs.isEmpty)
        s.acceptDisclosure()
        #expect(calls.specs == [s.providerSpec] && s.providerSpec.hasPrefix("gemini:"))
    }

    /// Live ends with the session, whoever started the brain: the mic never
    /// stays open while the disclosure waits for an answer. A brain the user
    /// started is not stopped, but its session closes and the app asks.
    @Test(arguments: [true, false]) func liveEndsWhileTheDisclosureWaits(ownBrain: Bool) {
        let (s, calls) = localUser()
        s.autoStartBrain = ownBrain
        calls.running = ownBrain
        s.consent = Disclosure.Consent(accepted: Set(s.recipients(includeLive: true)))
        s.session = ClientSession(config: SessionConfig())
        s.status = .connected
        s.live = true
        s.overlay.model.set(state: .listening)
        // OpenAI is Live's company here, so the new one is Anthropic.
        pick("Anthropic", s)
        #expect(calls.disclosures == 1 && s.disclosureNewLine == "New since you last agreed: Anthropic.")
        #expect(calls.stops == (ownBrain ? 1 : 0))
        #expect(s.session == nil && s.status == .off)
        #expect(!s.live && s.liveDetail == nil && s.overlay.model.state != .listening)
        #expect(calls.specs.isEmpty)
    }
}
