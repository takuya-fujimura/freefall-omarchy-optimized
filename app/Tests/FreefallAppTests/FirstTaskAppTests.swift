import Foundation
import Testing
@testable import FreefallApp
@testable import FreefallClient
@testable import FreefallCore

/// After setup the command box opens by itself, once, on the first connect
/// (after the Drive step, which connects when it closes), with the first-task
/// card; asking any task ends the card. An older install never sees it.
@MainActor
struct FirstTaskAppTests {
    func state(onboarded: Bool, pending: Bool) -> (AppState, () -> Int) {
        let s = onboardingState()
        s.consent = Disclosure.Consent(accepted: Set(s.recipients(includeLive: false)))
        s.onboarded = onboarded
        s.firstTaskPending = pending
        var opened = 0
        s.openCommandBox = { opened += 1 }
        return (s, { opened })
    }

    func connect(_ s: AppState) {
        let session = ClientSession(config: SessionConfig())
        s.session = session
        s.status = .connecting
        s.wire(session)
        session.events.connected(SessionCreated(session: "s-first", provider: "openai:gpt-6-luna",
                                                decider: nil, stt: nil, voice_local: true))
    }

    func settle() async { for _ in 0..<5 { await Task.yield() }; try? await Task.sleep(for: .milliseconds(50)) }

    @Test func theBoxOpensOnceOnTheFirstConnectAfterSetup() async {
        let (s, opened) = state(onboarded: true, pending: true)
        connect(s)
        await settle()
        #expect(opened() == 1)
        connect(s)  // a reconnect in the same launch
        await settle()
        #expect(opened() == 1)
        #expect(s.firstTaskPending, "the card stays until a task is asked")
    }

    @Test func anOlderInstallAndAnUnfinishedSetupNeverOpenIt() async {
        let (older, openedOlder) = state(onboarded: true, pending: false)
        connect(older)
        let (unfinished, openedUnfinished) = state(onboarded: false, pending: true)
        connect(unfinished)
        await settle()
        #expect(openedOlder() == 0 && openedUnfinished() == 0)
    }

    @Test func askingATaskEndsTheCardAndItIsKept() {
        let (s, _) = state(onboarded: true, pending: true)
        s.quietSessions = true  // no capture and no permission check: only the ask path
        s.runSampleTask()
        #expect(!s.firstTaskPending)
        #expect(s.defaults.object(forKey: "firstTaskPending") as? Bool == false)
        #expect(s.pendingText.map(\.text).contains(FirstTask.sample) || s.session != nil,
                "the sample goes the same way as any typed task")
    }

    /// The watched new user ran the sample: it finished in Recent and nothing on
    /// screen said so. Now the answer card says how it ended, once.
    @Test func theFirstTaskSaysHowItEndedWhenItSaidNothing() {
        let (s, _) = state(onboarded: true, pending: true)
        s.quietSessions = true
        s.runSampleTask()
        s.firstTaskProgress(TaskUpdated(taskID: "7", state: "active", title: FirstTask.sample))
        #expect(s.answer == nil)
        s.firstTaskProgress(TaskUpdated(taskID: "8", state: "done", title: "another task"))
        #expect(s.answer == nil, "only the task that ended the card")
        s.firstTaskProgress(TaskUpdated(taskID: "7", state: "done", title: FirstTask.sample))
        #expect(s.answer?.hasPrefix("Done: \u{201C}open Calculator\u{201D}") == true)
        #expect(s.answerIsProblem, "a status, so no Insert")
        s.answer = nil
        s.firstTaskProgress(TaskUpdated(taskID: "7", state: "done", title: FirstTask.sample))
        #expect(s.answer == nil, "said once")
    }

    @Test func aFirstTaskThatAnsweredKeepsItsOwnAnswer() {
        let (s, _) = state(onboarded: true, pending: true)
        s.quietSessions = true
        s.runSampleTask()
        s.firstTaskProgress(TaskUpdated(taskID: "7", state: "active", title: "what is on screen"))
        s.showAnswer("A Finder window.")
        s.firstTaskProgress(TaskUpdated(taskID: "7", state: "done", title: "what is on screen"))
        #expect(s.answer == "A Finder window.")
    }

    @Test func noCardNoResultLine() {
        let (s, _) = state(onboarded: true, pending: false)
        s.quietSessions = true
        s.ask("open Calculator")
        s.firstTaskProgress(TaskUpdated(taskID: "1", state: "done", title: "open Calculator"))
        #expect(s.answer == nil)
    }
}
