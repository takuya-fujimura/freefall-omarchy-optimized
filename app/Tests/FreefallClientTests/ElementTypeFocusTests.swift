import CoreGraphics
import Foundation
import Testing
@testable import FreefallClient
@testable import FreefallCore

/// Cases real-212 and real-213: Google Maps' directions field took AX focus
/// while a button ("Search") kept keyboard focus, and `type #22` failed with
/// input_not_focused without any click. In Drive, `type #N` now clicks the
/// field once when keyboard focus is on something that is not a text input,
/// and types only if focus is on one after. The click goes out only when the
/// field's frame held still across two reads and the hit test at its centre
/// is the field or inside it; else `stale_target` and nothing is sent.
/// Offline: stubbed focus, a recording poster.
@Suite struct ElementTypeFocusTests {
    final class Screen {
        var clicked = 0
        var focusMovesOnClick = true
        var focus: FocusedInput {
            clicked > 0 && focusMovesOnClick
                ? FocusedInput(role: "AXComboBox", editable: true, name: "Choose destination")
                : FocusedInput(role: "AXButton", editable: false, name: "Search")
        }
    }

    static let field = CGRect(x: 300, y: 160, width: 320, height: 32)
    static let centre = CGPoint(x: 460, y: 176)

    func executor(_ poster: RecordingPoster, _ screen: Screen) -> Executor {
        let e = Executor(mode: .drive, poster: poster)
        e.frontmostPID = { 42 }
        e.readFocus = { _ in .element(screen.focus) }
        e.readElementAt = { _, _ in .unreadable }  // never the real screen's hit test
        e.focusSleep = { _ in }
        e.typeLandWait = 0  // the recording poster never changes a value
        e.typesIntoSecureField = { false }
        return e
    }

    func typed(_ poster: RecordingPoster, _ text: String) -> Bool {
        poster.log.contains { $0.0.kind == .unicode && $0.0.text == text }
    }

    func type(_ e: Executor, _ screen: Screen, check: @escaping () -> String?) -> ExecOutcome {
        e.typeIntoElement("Lyon", pid: 42, mapping: nil, focus: { true }, axInsert: { nil },
                          clickCenter: { screen.clicked += 1; return ExecOutcome(ok: true, via: "stub-click") },
                          centerCheck: check)
    }

    @Test func aFieldWhoseFocusWentToAButtonIsClickedOnceThenTyped() {
        let poster = RecordingPoster()
        let screen = Screen()
        let e = executor(poster, screen)
        let out = type(e, screen) {
            Executor.centerClickRefusal(first: Self.field, second: Self.field, center: Self.centre, hitInField: true)
        }
        #expect(out.ok && screen.clicked == 1 && typed(poster, "Lyon"))
    }

    /// Refusal: the field moved between the two frame reads (a list that
    /// scrolled, a panel that slid in). Nothing is clicked or typed.
    @Test func aFieldThatMovedIsNotClicked() {
        let poster = RecordingPoster()
        let screen = Screen()
        let e = executor(poster, screen)
        let out = type(e, screen) {
            Executor.centerClickRefusal(first: Self.field, second: Self.field.offsetBy(dx: 0, dy: 40),
                                        center: Self.centre, hitInField: true)
        }
        #expect(!out.ok && out.error == "stale_target" && out.via == "none")
        #expect(out.observed["detail"]?.contains("moved") == true)
        #expect(screen.clicked == 0 && poster.log.isEmpty)
    }

    /// Refusal: the hit test at the field's centre is a neighbouring element
    /// (a Send button laid over it). Nothing is clicked or typed.
    @Test func aCentreThatHitsAnotherElementIsNotClicked() {
        let poster = RecordingPoster()
        let screen = Screen()
        let e = executor(poster, screen)
        let out = type(e, screen) {
            Executor.centerClickRefusal(first: Self.field, second: Self.field, center: Self.centre, hitInField: false)
        }
        #expect(!out.ok && out.error == "stale_target" && out.via == "none")
        #expect(out.observed["detail"]?.contains("another element") == true)
        #expect(screen.clicked == 0 && poster.log.isEmpty)
    }

    @Test func theCentreCheckRefusesEveryUnsureCase() {
        let r = Self.field
        #expect(Executor.centerClickRefusal(first: r, second: r, center: Self.centre, hitInField: true) == nil)
        #expect(Executor.centerClickRefusal(first: nil, second: r, center: Self.centre, hitInField: true) != nil)
        #expect(Executor.centerClickRefusal(first: r, second: nil, center: Self.centre, hitInField: true) != nil)
        #expect(Executor.centerClickRefusal(first: CGRect.zero, second: CGRect.zero, center: Self.centre, hitInField: true) != nil)
        #expect(Executor.centerClickRefusal(first: r, second: r, center: nil, hitInField: true) != nil)
        #expect(Executor.centerClickRefusal(first: r, second: r, center: CGPoint(x: 10, y: 10), hitInField: true) != nil)
        // No check given: the click is refused, never sent unchecked.
        let poster = RecordingPoster()
        let screen = Screen()
        let out = executor(poster, screen).typeIntoElement(
            "Lyon", pid: 42, mapping: nil, focus: { true }, axInsert: { nil },
            clickCenter: { screen.clicked += 1; return ExecOutcome(ok: true, via: "stub-click") })
        #expect(out.error == "stale_target" && screen.clicked == 0 && poster.log.isEmpty)
    }

    /// Case mail-005: Mail's viewer header (message.header.content) is a text
    /// area whose value cannot be set; `type #20` meant for a new message's
    /// body went there. Such a text area is refused before anything runs.
    /// Text fields, settable text areas and editable web content are not.
    @Test func aTextAreaThatCannotBeEditedIsNotTypedInto() {
        #expect(Executor.readOnlyTextArea(role: "AXTextArea", valueSettable: false, editableAncestor: false))
        #expect(!Executor.readOnlyTextArea(role: "AXTextArea", valueSettable: true, editableAncestor: false))
        #expect(!Executor.readOnlyTextArea(role: "AXTextArea", valueSettable: false, editableAncestor: true))
        #expect(!Executor.readOnlyTextArea(role: "AXTextField", valueSettable: false, editableAncestor: false))
        #expect(!Executor.readOnlyTextArea(role: "AXComboBox", valueSettable: false, editableAncestor: false))
        #expect(Executor.readOnlyField == "read_only_field")
    }

    /// Case notes-003, and the review's must-fix: Cmd+End goes out as
    /// Cmd+Down only while a text input has keyboard focus. With Finder in
    /// front (a file list row has focus) it goes out as written: Cmd+Down
    /// there would open the selected item. An unread focus gets no rewrite.
    @Test func cmdEndBecomesCmdDownOnlyInText() {
        func keysPosted(_ focus: FocusRead, _ keys: [String]) -> [String] {
            let poster = RecordingPoster()
            let e = Executor(mode: .drive, poster: poster)
            e.frontmostPID = { 42 }
            e.readFocus = { _ in focus }
            e.readElementAt = { _, _ in .unreadable }
            e.focusSleep = { _ in }
            e.clickFocusWait = 0
            e.typesIntoSecureField = { false }
            #expect(e.execute(.press(keys: keys), mapping: nil).ok)
            return poster.log.filter { $0.0.kind == .keyDown }.compactMap(\.0.key)
        }
        let finderRow = FocusRead.element(FocusedInput(role: "AXRow", editable: false, name: "Report.pdf"))
        #expect(keysPosted(finderRow, ["cmd", "end"]) == ["cmd", "end"])
        #expect(keysPosted(finderRow, ["cmd", "home"]) == ["cmd", "home"])
        #expect(keysPosted(.unreadable, ["cmd", "end"]) == ["cmd", "end"])
        #expect(keysPosted(.nothing, ["cmd", "end"]) == ["cmd", "end"])
        let note = FocusRead.element(FocusedInput(role: "AXTextArea", editable: true, name: ""))
        #expect(keysPosted(note, ["cmd", "end"]) == ["cmd", "down"])
        #expect(keysPosted(note, ["cmd", "home"]) == ["cmd", "up"])
        let page = FocusRead.element(FocusedInput(role: "AXGroup", editable: true, name: "Comment"))  // editable web content
        #expect(keysPosted(page, ["cmd", "end"]) == ["cmd", "down"])
        let password = FocusRead.element(FocusedInput(role: "AXTextField", editable: true, isSecure: true, name: "Password"))
        #expect(keysPosted(password, ["cmd", "end"]) == ["cmd", "end"])
    }

    @Test func focusThatStaysOnTheButtonStillTypesNothing() {
        let poster = RecordingPoster()
        let screen = Screen()
        screen.focusMovesOnClick = false
        let e = executor(poster, screen)
        let out = type(e, screen) { nil }
        #expect(!out.ok && out.error?.hasPrefix("input_not_focused") == true)
        #expect(out.via == "stub-click" && screen.clicked == 1)  // one click, never a second
        #expect(!typed(poster, "Lyon"))
    }

    @Test func aFieldThatHasKeyboardFocusIsNotClicked() {
        let poster = RecordingPoster()
        let screen = Screen()
        screen.clicked = 1  // focus already in the field
        let e = executor(poster, screen)
        let out = type(e, screen) {
            Issue.record("no centre check needed")
            return nil
        }
        #expect(out.ok && typed(poster, "Lyon"))
    }
}
