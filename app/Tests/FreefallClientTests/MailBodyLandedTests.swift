import CoreGraphics
import Foundation
import Testing
@testable import FreefallClient
@testable import FreefallCore

/// Mail's compose body reports AXValue "" whatever it shows, so every line
/// typed into it failed with typed_text_not_seen (cases mail-004, mail-005).
/// The check after typing reads its text (WebAreaText) instead.
@Suite struct MailBodyLandedTests {
    static let m = Mapping(shotW: 1000, shotH: 1000, display: DisplayGeometry(id: 1, x: 0, y: 0, widthPt: 1000, heightPt: 1000, scale: 1))
    static let bodyFrame = CGRect(x: 100, y: 300, width: 800, height: 500)
    static let typedText = "Hello from test"

    /// The probe on a test Mac: an AXWebArea "message body", AXValue "",
    /// the text in its marker range (`webText`, polled).
    static func body(webText: @escaping () -> String?) -> FocusedInput {
        FocusedInput(role: "AXWebArea", editable: true, frame: bodyFrame, name: "message body",
                     readValue: { "" }, readWebText: webText)
    }

    func executor(_ poster: RecordingPoster, focus: FocusedInput) -> Executor {
        let ex = Executor(mode: .drive, poster: poster)
        ex.frontmostPID = { 42 }
        ex.readFocus = { _ in .element(focus) }
        ex.readElementAt = { _, _ in .element(focus) }
        ex.focusSleep = { _ in }
        ex.typesIntoSecureField = { false }
        return ex
    }

    func typed(_ poster: RecordingPoster) -> Bool { poster.log.contains { $0.0.kind == .unicode || $0.0.kind == .keyDown } }

    @Test func theProbeShapeLands() {
        var polls = 0
        // One read before typing (the empty body), then the typed text.
        let f = Self.body { polls += 1; return polls > 1 ? Self.typedText : "" }
        let poster = RecordingPoster()
        let out = executor(poster, focus: f).execute(.type(text: Self.typedText), mapping: Self.m)
        #expect(out.ok, "\(out.error ?? "")")
        #expect(typed(poster) && out.observed["focus_verified"] == "true")
        #expect(out.observed.values.allSatisfy { !$0.contains(Self.typedText) })
    }

    @Test func theTextShowingLateStillLands() {
        var polls = 0
        let f = Self.body { polls += 1; return polls > 20 ? "\(Self.typedText)\n" : "\n" }
        #expect(executor(RecordingPoster(), focus: f).execute(.type(text: Self.typedText), mapping: Self.m).ok)
    }

    @Test func readButMissingIsNotSeenAndNeverQuotesTheText() {
        // The keys went to another window: the body never changes.
        let f = Self.body { "\n" }
        let poster = RecordingPoster()
        let out = executor(poster, focus: f).execute(.type(text: Self.typedText), mapping: Self.m)
        #expect(!out.ok && out.error?.hasPrefix("typed_text_not_seen") == true)
        #expect(typed(poster))
        #expect(out.error?.contains(Self.typedText) == false)
        #expect(out.observed.values.allSatisfy { !$0.contains(Self.typedText) })
    }

    @Test func unreadableIsNotSeen() {
        let f = Self.body { nil }
        let out = executor(RecordingPoster(), focus: f).execute(.type(text: Self.typedText), mapping: Self.m)
        #expect(!out.ok && out.error?.hasPrefix("typed_text_not_seen") == true)
        #expect(out.error?.contains(Self.typedText) == false)
    }

    /// A reply quotes the message: text already in the body must show once more.
    @Test func textAlreadyInTheBodyMustShowOnceMore() {
        let quoted = "\n\nOn Monday someone wrote:\n\(Self.typedText)"
        var polls = 0
        let unchanged = Self.body { polls += 1; return polls > 1 ? "\n" + quoted : quoted }
        #expect(executor(RecordingPoster(), focus: unchanged).execute(.type(text: Self.typedText), mapping: Self.m)
            .error?.hasPrefix("typed_text_not_seen") == true)
        polls = 0
        let landed = Self.body { polls += 1; return polls > 1 ? Self.typedText + quoted : quoted }
        #expect(executor(RecordingPoster(), focus: landed).execute(.type(text: Self.typedText), mapping: Self.m).ok)
    }

    /// A review case: a body unread before typing but read after. A
    /// signature or quoted reply already holding the line must not pass as
    /// landed, so without the before read it is not seen, even with the text there.
    @Test func textUnreadBeforeTypingIsNotSeenEvenWhenItShowsAfter() {
        let signature = "\(Self.typedText)\n--\nSent from a test Mac"
        var polls = 0
        let f = Self.body { polls += 1; return polls > 1 ? signature : nil }
        let poster = RecordingPoster()
        let out = executor(poster, focus: f).execute(.type(text: Self.typedText), mapping: Self.m)
        #expect(!out.ok && out.error?.hasPrefix("typed_text_not_seen") == true)
        #expect(typed(poster) && polls == 1)  // read once before typing, never polled after
        #expect(out.error?.contains(Self.typedText) == false)
    }

    /// Only the compose body is read this way: a web area without a text
    /// reader (any other app) keeps the value check, which cannot read it.
    @Test func otherWebAreasKeepTheValueCheck() {
        let page = FocusedInput(role: "AXWebArea", editable: true, frame: Self.bodyFrame, name: "page", readValue: { nil })
        #expect(executor(RecordingPoster(), focus: page).execute(.type(text: Self.typedText), mapping: Self.m).ok)
    }

    @Test func typeLandWaitZeroTurnsTheCheckOff() {
        let ex = executor(RecordingPoster(), focus: Self.body { nil })
        ex.typeLandWait = 0
        #expect(ex.execute(.type(text: Self.typedText), mapping: Self.m).ok)
    }

    @Test func aSecureBodyIsNeverRead() {
        var reads = 0
        let f = FocusedInput(role: "AXWebArea", editable: true, isSecure: true, frame: Self.bodyFrame, name: "message body",
                             readWebText: { reads += 1; return nil })
        let ex = executor(RecordingPoster(), focus: f)
        _ = ex.execute(.type(text: "x"), mapping: Self.m, confirmed: true)
        #expect(reads == 0)
    }

    // MARK: static-text fallback

    struct Node {
        var role: String
        var value: String?
        var kids: [Node] = []
    }

    static func gather(_ n: Node, limit: Int = WebAreaText.searchLimit) -> String? {
        WebAreaText.staticText(n, role: { $0.role }, value: { $0.value }, children: { $0.kids }, limit: limit)
    }

    @Test func staticTextsJoinInDocumentOrder() {
        let tree = Node(role: "AXWebArea", value: "", kids: [
            Node(role: "AXGroup", kids: [Node(role: "AXStaticText", value: "Hello "), Node(role: "AXStaticText", value: "from")]),
            Node(role: "AXStaticText", value: " test"),
        ])
        #expect(Self.gather(tree) == Self.typedText)
    }

    @Test func noStaticTextIsUnreadable() {
        #expect(Self.gather(Node(role: "AXWebArea", value: "", kids: [Node(role: "AXGroup")])) == nil)
    }

    @Test func theWalkStopsAtItsLimit() {
        let tree = Node(role: "AXWebArea", kids: (0..<50).map { _ in Node(role: "AXGroup") } + [Node(role: "AXStaticText", value: "late")])
        #expect(Self.gather(tree, limit: 10) == nil)
        #expect(Self.gather(tree, limit: 60) == "late")
    }
}
