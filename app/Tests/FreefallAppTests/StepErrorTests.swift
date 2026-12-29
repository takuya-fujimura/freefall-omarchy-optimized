import Foundation
import FreefallClient
import FreefallCore
import Testing
@testable import FreefallApp

/// Public #1297 (test from public #1499 by prashanthgit19): a command the
/// client refused is kept in History with its reason, not as "Clicked".
@MainActor
@Test func aRefusedCommandKeepsItsReasonInTheHistoryStep() {
    let suite = "ai.freefall.app.step-error-tests"
    guard let store = UserDefaults(suiteName: suite) else { return }
    store.removePersistentDomain(forName: suite)
    defer { store.removePersistentDomain(forName: suite) }
    let state = AppState(store: store)
    state.brainSession = "s_test"
    state.tasks = [TaskRecord(id: "t1", run: "s_test/1", title: "Open Wi-Fi", state: "active", started: Date(), mode: "background")]
    state.commandDone(WireCommand(cmdID: "c1", line: "click 102 390 left"),
                      ExecOutcome(ok: false, error: "off_target_window: blocked by another app's window", via: "none"))
    let step = state.tasks[0].steps.first
    #expect(step?.ok == false && step?.status == .failed)
    #expect(step?.error == "off_target_window: blocked by another app's window")
    #expect(step?.text == "Not sent: blocked by another app's window")  // via "none": no input posted (public #2980)

    state.commandDone(WireCommand(cmdID: "c2", line: "click 10 20 left"), ExecOutcome(ok: true, via: "ax-select"))
    #expect(state.tasks[0].steps.count == 2 && state.tasks[0].steps[1].error == nil && state.tasks[0].steps[1].text == "Clicked")
}
