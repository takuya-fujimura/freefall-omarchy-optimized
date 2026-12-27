import AppKit
import SwiftUI
import Testing
@testable import FreefallClient

/// Regression (#210): a SwiftUI timeline can still render a frame whose
/// timestamp predates a newly received reply. On the affected build the
/// typing animation passed a negative count to `String.prefix` and the app
/// died; `Bubble.visible(at:)` is clamped at 0 now, and this keeps it so.

@Test func sayBubbleBeforeItsStartShowsNothing() {
    let b = BuddyModel.Bubble(text: "Working on it", style: .say, start: 100.0)
    #expect(b.visible(at: 99.9) == 0)
    #expect(String(b.text.prefix(b.visible(at: 99.9))) == "")
    #expect(b.opacity(at: 99.9) == 1)
    #expect(!b.expired(at: 99.9))
}

@Test func sayBubbleTypesOnThenExpires() {
    let b = BuddyModel.Bubble(text: "Done already", style: .say, start: 100.0)
    #expect(b.visible(at: 100.0) == 0)
    #expect(b.visible(at: 100.0 + 1.0) == b.text.count)
    #expect(!b.expired(at: 100.0))
    #expect(b.expired(at: 100.0 + 30))
}

@Test func transcriptBubbleShowsItsWholeTextBeforeStart() {
    let b = BuddyModel.Bubble(text: "open Chrome", style: .transcript, start: 100.0)
    #expect(b.visible(at: 99.0) == b.text.count)
}

@MainActor
@Test func speechBubbleRendersAFrameBeforeTheReplyStarted() {
    let b = BuddyModel.Bubble(text: "I typed hello", style: .say, start: 100.0)
    let view = SpeechBubble(bubble: b, time: 99.0, tailOnLeft: true)
    _ = view.body
    let host = NSHostingView(rootView: view)
    host.layoutSubtreeIfNeeded()
}

// A say line's words as they stream (`say.partial`): one bubble that types
// on from where it is, then the complete line, with the same text and the
// same time on screen after it is fully typed as before.

@Test func streamedWordsGrowIntoTheCompleteLineInOneBubble() {
    let m = BuddyModel()
    m.sayPartial("It says", at: 100.0)
    #expect(m.bubble?.partial == true)
    #expect(m.bubble?.start == 100.0)
    let shown = m.bubble!.visible(at: 100.1)
    #expect(shown > 0)
    m.sayPartial("It says No search", at: 100.1)
    #expect(m.bubble!.visible(at: 100.1) == shown)  // no restart, no jump
    m.say("It says No search yet.", at: 100.2)
    let b = m.bubble!
    #expect(b.text == "It says No search yet.")
    #expect(!b.partial)
    #expect(b.start < 100.2)  // typed on since the first words came
    // Fully typed, then up for as long as a line that came whole.
    let whole = BuddyModel.Bubble(text: b.text, style: .say, start: 0)
    let typed = min(0.9, 0.022 * Double(b.text.count))
    #expect(b.visible(at: b.start + typed + 0.001) == b.text.count)
    #expect(b.expired(at: b.start + 10) == whole.expired(at: 10))
    #expect(abs(b.opacity(at: b.start + typed + 3.5) - whole.opacity(at: typed + 3.5)) < 1e-9)
}

@Test func streamedWordsStayUpUntilTheirLineComes() {
    let b = BuddyModel.Bubble(text: "It says", style: .say, start: 100.0, partial: true)
    #expect(!b.expired(at: 110.0))
    #expect(b.opacity(at: 110.0) == 1)
    #expect(b.expired(at: 100.0 + BuddyModel.Bubble.partialLimit + 1))
}

@Test func withdrawnWordsGoButACompleteLineStays() {
    let m = BuddyModel()
    m.sayPartial("I will delete", at: 100.0)
    m.withdrawPartialSay()
    #expect(m.bubble == nil)
    m.say("Done.", at: 101.0)
    m.withdrawPartialSay()  // only streamed words are taken back
    #expect(m.bubble?.text == "Done.")
}

@Test func aLineThatDoesNotStartWithTheWordsStartsANewBubble() {
    let m = BuddyModel()
    m.sayPartial("It says", at: 100.0)
    m.say("Something else.", at: 100.5)
    #expect(m.bubble?.start == 100.5)
    #expect(m.bubble?.text == "Something else.")
    // A complete line, then the next line's words: a new bubble too.
    m.sayPartial("Next", at: 101.0)
    #expect(m.bubble?.start == 101.0)
}
