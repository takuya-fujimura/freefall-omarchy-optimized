import CoreGraphics
import Foundation
import Testing
@testable import FreefallClient
@testable import FreefallCore

/// Case mail-005: drafts left open by earlier runs stacked up. AX focus on
/// the body of a draft behind was accepted and Mail then named that body its
/// focused element, so the check said the keys would land in it; they went
/// to the draft in front. A field in a window behind the app's focused
/// window now gets one checked click, else nothing is typed.
@Suite struct WindowBehindTests {
    static let m = Mapping(shotW: 1000, shotH: 1000, display: DisplayGeometry(id: 1, x: 0, y: 0, widthPt: 1000, heightPt: 1000, scale: 1))
    static let behindDetail = "the field is in a window behind the one in front; nothing was typed"

    func driveExecutor() -> (Executor, RecordingPoster) {
        let poster = RecordingPoster()
        let e = Executor(mode: .drive, targetApp: "FixtureApp", poster: poster)
        e.frontmostPID = { 42 }
        e.frontmostWait = 0
        e.boundTarget = { ProcessIdentity(pid: 42, startSec: 1, startUsec: 0) }
        e.targetAlive = { _ in true }
        e.typesIntoSecureField = { false }
        e.readFocus = { _ in .element(FocusedInput(role: "AXWebArea", editable: true, name: "message body")) }
        e.focusSleep = { _ in }
        e.typeLandWait = 0  // the recording poster never changes the field's value
        return (e, poster)
    }

    func typed(_ poster: RecordingPoster) -> Bool { poster.log.contains { $0.0.kind == .unicode || $0.0.kind == .keyDown } }

    // MARK: type #N: the body of a draft behind another draft

    /// The draft in front covers the body's centre: the hit test there is
    /// not the body, so nothing is clicked or typed.
    @Test func aCoveredDraftBehindIsRefusedWithoutAClick() {
        let (e, poster) = driveExecutor()
        var clicks = 0
        let out = e.typeIntoElement("Body text", pid: 42, mapping: nil, focus: { true }, axInsert: { nil },
                                    clickCenter: { clicks += 1; return ExecOutcome(ok: true, via: "x") },
                                    fieldFocus: { .otherWindow },
                                    centerCheck: { "the element is covered at its centre" })
        #expect(out.error == "stale_target" && out.observed["detail"] == Self.behindDetail)
        #expect(clicks == 0 && poster.log.isEmpty && out.via == "none")
    }

    /// Another app's window over the body: the click itself refuses
    /// (covered_by_window), and the refusal says the field is behind.
    @Test func aClickRefusedAsCoveredSaysTheFieldIsBehind() {
        let (e, poster) = driveExecutor()
        let out = e.typeIntoElement("Body text", pid: 42, mapping: nil, focus: { true }, axInsert: { nil },
                                    clickCenter: { ExecOutcome(ok: false, error: Executor.coveredByWindow, via: "none") },
                                    fieldFocus: { .otherWindow }, centerCheck: { nil })
        #expect(out.error == "stale_target" && out.observed["detail"] == Self.behindDetail && poster.log.isEmpty)
    }

    /// Not covered: one click brings the draft forward, then the keys go.
    @Test func anUncoveredDraftBehindIsClickedOnceThenTyped() {
        let (e, poster) = driveExecutor()
        var clicks = 0
        // Behind; still behind for a moment after the click; then in front.
        var answers: [FocusGuard<AXContainer>.FieldFocus] = [.otherWindow, .otherWindow, .otherWindow, .inField]
        let out = e.typeIntoElement("Body text", pid: 42, mapping: nil, focus: { true }, axInsert: { nil },
                                    clickCenter: { clicks += 1; return ExecOutcome(ok: true, via: "hid-events") },
                                    fieldFocus: { answers.removeFirst() }, centerCheck: { nil })
        #expect(out.ok && clicks == 1 && answers.isEmpty)
        #expect(typed(poster))
    }

    /// The click did not bring it forward: no second click, nothing typed,
    /// and the refusal says a click went out.
    @Test func aDraftThatStaysBehindIsRefusedAfterOneClick() {
        let (e, poster) = driveExecutor()
        var clicks = 0
        let out = e.typeIntoElement("Body text", pid: 42, mapping: nil, focus: { true }, axInsert: { nil },
                                    clickCenter: { clicks += 1; return ExecOutcome(ok: true, via: "hid-events") },
                                    fieldFocus: { .otherWindow }, centerCheck: { nil })
        #expect(out.error == "stale_target" && out.observed["detail"] == Self.behindDetail)
        #expect(clicks == 1 && !typed(poster) && out.via == "hid-events")
    }

    /// AX only: no click at all.
    @Test func axOnlyRefusesAWindowBehind() {
        let (e, poster) = driveExecutor()
        let out = e.typeIntoElement("Body text", pid: 42, mapping: nil, focus: { true }, axOnly: true, axInsert: { nil },
                                    clickCenter: { Issue.record("no click"); return ExecOutcome(ok: true, via: "x") },
                                    fieldFocus: { .otherWindow }, centerCheck: { nil })
        #expect(out.observed["detail"] == Self.behindDetail && poster.log.isEmpty)
    }

    // MARK: type after focus #N

    /// focus #29 put AX focus on the body of the draft behind, and Mail names
    /// it focused: a plain type refuses (input_not_focused, recoverable).
    @Test func aPlainTypeIntoAFocusedBodyBehindTypesNothing() {
        let (e, poster) = driveExecutor()
        e.readFocus = { _ in
            .element(FocusedInput(role: "AXWebArea", editable: true, name: "message body", inFrontWindow: { false }))
        }
        let out = e.execute(.type(text: "Body text"), mapping: Self.m)
        #expect(!out.ok && out.error?.hasPrefix("input_not_focused") == true)
        #expect(out.error?.contains("in a window behind the one in front") == true)
        #expect(out.error?.contains("Body text") == false)
        #expect(!typed(poster))
    }

    /// Its window comes forward during the wait: typed.
    @Test func aBodyWhoseWindowComesForwardIsTyped() {
        let (e, poster) = driveExecutor()
        var reads = 0
        e.readFocus = { _ in
            .element(FocusedInput(role: "AXWebArea", editable: true, name: "message body",
                                  inFrontWindow: { reads += 1; return reads > 3 }))
        }
        #expect(e.execute(.type(text: "Body text"), mapping: Self.m).ok)
        #expect(typed(poster))
    }
}
