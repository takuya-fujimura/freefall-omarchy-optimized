import Foundation
import Testing
@testable import FreefallApp

/// Public #1297: a failed step keeps its reason, and its words never say it
/// worked ("Clicked" for a click the client refused).
@Suite struct StepWordsTests {
    @Test func aStepThatWorkedKeepsItsWords() {
        #expect(Step.words(for: "click 102 390 left", ok: true, error: nil) == "Clicked")
        #expect(Step.words(for: "press cmd+l", ok: true, error: nil) == "Pressed cmd+l")
    }

    @Test func aRefusedClickSaysItFailedAndWhy() {
        let blocked = Step.words(for: "click 102 390 left", ok: false, error: "off_target_window: blocked by another app's window")
        #expect(blocked == "Failed: blocked by another app's window")
        let gap = Step.words(
            for: "click 102 390 left", ok: false,
            error: "off_target_window: that point is not on a visible part of System Settings's windows (a gap or the border around them); aim inside a visible part of the app")
        #expect(gap.hasPrefix("Failed: that point is not on a visible part of System Settings's windows"))
        #expect(Step.words(for: "click 102 390 left", ok: false, error: "no_target_app") == "Failed: no target app")
        #expect(Step.words(for: "click 102 390 left", ok: false, error: nil) == "Failed")
        #expect(Step.words(for: "click 102 390 left", ok: false, error: "  ") == "Failed")
        for error in ["off_target_window: blocked by another app's window", "no_target_app", ""] {
            #expect(!Step.words(for: "click 1 1", ok: false, error: error).contains("Clicked"))
        }
    }

    /// Public #2980 (pulkitsinghal): a step the client posted no input for
    /// (via "none") says it was not sent; one that posted and failed says Failed.
    @Test func aStepWithNoInputPostedSaysNotSent() {
        let error = "off_target_window: blocked by another app's window"
        #expect(Step.words(for: "click 1 1", ok: false, error: error, via: "none") == "Not sent: blocked by another app's window")
        #expect(Step.words(for: "click 1 1", ok: false, error: nil, via: "none") == "Not sent")
        #expect(Step.words(for: "type \"private words\"", ok: false, error: "target_changed", via: "pid-events") == "Failed: target changed")
        #expect(Step.words(for: "click 1 1", ok: true, error: nil, via: "none") == "Clicked")
        #expect(!Step.words(for: "type \"private words\"", ok: false, error: "target_changed", via: "none").contains("private"))
    }

    /// Public #214: keys posted with nothing to read back are not shown as proven.
    @Test func anUnconfirmedTypeSaysSo() {
        #expect(Step.words(for: "type \"2+2=\"", ok: true, error: nil, via: "pid-events", unconfirmed: true)
            == "Typed \"2+2=\" (not confirmed)")
        #expect(Step.words(for: "type \"2+2=\"", ok: true, error: nil, via: "pid-events") == "Typed \"2+2=\"")
    }

    @Test func theLocalNoteNamesTheBlockingWindowForTheUser() {
        let words = Step.words(for: "click 1 1", ok: false, error: "off_target_window: blocked by another app's window", note: "Blocked by Safari")
        #expect(words == "Failed: Blocked by Safari")
    }

    /// From public #1499 (prashanthgit19): Copy log keeps the reason too.
    @Test func copyLogKeepsTheReasonOfAFailedStep() {
        var failed = Step(id: "c_1", line: "click 102 390 left", text: "Failed: blocked by another app's window", status: .failed,
                          ok: false, via: "none", error: "off_target_window: blocked by another app's window")
        failed.act = 120
        var worked = Step(id: "c_2", line: "press return", text: "Pressed return", status: .done)
        worked.act = 30
        #expect(Step.copyLog([failed, worked])
            == "click 102 390 left\t0.12 s\toff_target_window: blocked by another app's window\npress return\t0.03 s")
    }

    @Test func aFailedStepKeepsItsErrorInHistory() throws {
        let step = Step(id: "c_000000000001", line: "click 102 390 left", text: "Failed: no target app", status: .failed, ok: false,
                        via: "none", error: "no_target_app")
        let data = try JSONEncoder().encode(step)
        let back = try JSONDecoder().decode(Step.self, from: data)
        #expect(back.error == "no_target_app" && back.text == "Failed: no target app" && !back.ok)
    }

    @Test func olderHistoryWithoutAnErrorStillLoads() throws {
        let old = #"{"id":"c_000000000001","line":"click 1 1","text":"Clicked","status":"done","ok":true,"via":"pid-events"}"#
        let step = try JSONDecoder().decode(Step.self, from: Data(old.utf8))
        #expect(step.error == nil && step.text == "Clicked")
    }
}
