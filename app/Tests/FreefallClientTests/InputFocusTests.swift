import CoreGraphics
import Foundation
import Testing
@testable import FreefallClient
@testable import FreefallCore

/// Drive mode checks keyboard focus before 'type' (InputFocus.swift).
@Suite struct InputFocusTests {
    static let m = Mapping(shotW: 1000, shotH: 1000, display: DisplayGeometry(id: 1, x: 0, y: 0, widthPt: 1000, heightPt: 1000, scale: 1))
    /// Brave's address bar and YouTube's search box, as AX reports them.
    static let addressBar = CGRect(x: 100, y: 40, width: 800, height: 28)
    static let searchBox = CGRect(x: 300, y: 120, width: 400, height: 36)

    final class Field {
        var value = ""
        var input: FocusedInput
        init(role: String = "AXTextField", editable: Bool = true, frame: CGRect, name: String = "Search", secure: Bool = false) {
            input = FocusedInput(role: role, editable: editable, isSecure: secure, frame: frame, name: name)
            input.readValue = { [unowned self] in self.value }
        }
    }

    func executor(_ poster: RecordingPoster, focus: @escaping () -> FocusRead) -> Executor {
        let ex = Executor(mode: .drive, poster: poster)
        ex.frontmostPID = { 42 }
        ex.readFocus = { _ in focus() }
        // The app's hit test: YouTube's search box under its frame, else a button.
        ex.readElementAt = { _, p in
            Self.searchBox.contains(p) ? .element(Field(frame: Self.searchBox).input)
                : .element(FocusedInput(role: "AXButton", editable: false, name: "Send"))
        }
        ex.focusSleep = { _ in }
        ex.typesIntoSecureField = { false }  // not a password field (the stub pid cannot be read)
        return ex
    }

    func typed(_ poster: RecordingPoster) -> Bool { poster.log.contains { $0.0.kind == .unicode || $0.0.kind == .keyDown } }
    func clicks(_ poster: RecordingPoster) -> Int { poster.log.filter { $0.0.kind == .mouseDown }.count }

    @Test func typesIntoTheFieldUnderTheClick() {
        let poster = RecordingPoster()
        let box = Field(frame: Self.searchBox)
        let ex = executor(poster) { .element(box.input) }
        #expect(ex.execute(.click(x: 500, y: 138, button: .left, count: 1), mapping: Self.m).ok)
        poster.clear()
        box.value = ""
        ex.typeLandWait = 0  // the recording poster never changes the value: checked apart below
        let out = ex.execute(.type(text: "Geo"), mapping: Self.m)
        #expect(typed(poster))
        #expect(out.observed["focus_verified"] == "true" && out.observed["focus_role"] == "AXTextField")
        #expect(out.observed["value"] == nil)  // the value never goes in the focus report
    }

    @Test func clickReportsTheTextInputItFocused() {
        let box = Field(frame: Self.searchBox, name: "Search")
        let ex = executor(RecordingPoster()) { .element(box.input) }
        let out = ex.execute(.click(x: 500, y: 138, button: .left, count: 1), mapping: Self.m)
        #expect(out.observed["focus_editable"] == "true" && out.observed["focus_name"] == "Search")
        let button = Field(role: "AXButton", editable: false, frame: Self.searchBox, name: "Send")
        let ex2 = executor(RecordingPoster()) { .element(button.input) }
        #expect(ex2.execute(.click(x: 500, y: 138, button: .left, count: 1), mapping: Self.m).observed["focus_editable"] == nil)
    }

    @Test func keyPressReportsTheTextInputItFocused() {
        let bar = Field(frame: Self.addressBar, name: "Address and search bar")
        let page = Field(role: "AXWebArea", editable: false, frame: Self.searchBox, name: "YouTube")
        var reads = 0
        // The page had focus before Cmd+L; the address bar has it after.
        let ex = executor(RecordingPoster()) { reads += 1; return .element(reads == 1 ? page.input : bar.input) }
        let out = ex.execute(.press(keys: ["cmd", "l"]), mapping: Self.m)
        #expect(out.observed["focus_editable"] == "true" && out.observed["focus_name"] == "Address and search bar")
        #expect(ex.execute(.press(keys: ["shift"]), mapping: Self.m).observed["focus_role"] == nil)  // a lone modifier
    }

    @Test func refusesToTypeWhenFocusIsNotATextField() {
        let poster = RecordingPoster()
        let button = Field(role: "AXButton", editable: false, frame: Self.searchBox, name: "Upload")
        let ex = executor(poster) { .element(button.input) }
        let out = ex.execute(.type(text: "Geo News"), mapping: Self.m)
        #expect(!out.ok && out.error?.hasPrefix("input_not_focused") == true)
        #expect(out.error?.contains("button \"Upload\"") == true)
        #expect(!typed(poster))
    }

    @Test func refusesWhenNothingHasFocus() {
        let poster = RecordingPoster()
        let ex = executor(poster) { .nothing }
        let out = ex.execute(.type(text: "hello"), mapping: Self.m)
        #expect(out.error?.hasPrefix("input_not_focused") == true && !typed(poster))
    }

    /// The YouTube case: the click on the search box did not take, and the
    /// address bar still has focus. The field is clicked again once; typing
    /// waits until the search box has focus.
    @Test func clicksAgainWhenFocusStayedInAnotherField() {
        let poster = RecordingPoster()
        let bar = Field(frame: Self.addressBar, name: "Address and search bar")
        let box = Field(frame: Self.searchBox)
        var current = bar
        let ex = executor(poster) { .element(current.input) }
        ex.typeLandWait = 0
        #expect(ex.execute(.click(x: 500, y: 138, button: .left, count: 1), mapping: Self.m).ok)
        #expect(clicks(poster) == 1)
        var reads = 0
        ex.readFocus = { _ in
            reads += 1
            if self.clicks(poster) >= 2 { current = box }  // the second click took
            return .element(current.input)
        }
        let out = ex.execute(.type(text: "Geo News"), mapping: Self.m)
        #expect(out.ok && clicks(poster) == 2 && typed(poster))
        #expect(reads > 1)
    }

    @Test func failsWhenTheFieldNeverTakesFocus() {
        let poster = RecordingPoster()
        let bar = Field(frame: Self.addressBar, name: "Address and search bar")
        let ex = executor(poster) { .element(bar.input) }
        #expect(ex.execute(.click(x: 500, y: 138, button: .left, count: 1), mapping: Self.m).ok)
        let out = ex.execute(.type(text: "Geo News"), mapping: Self.m)
        #expect(!out.ok && out.error?.hasPrefix("input_not_focused") == true)
        #expect(out.error?.contains("even after clicking it again") == true)
        #expect(clicks(poster) == 2 && !typed(poster))  // one retry only, nothing typed
    }

    /// Found in review: the click landed on Send (or Pay,
    /// or a toggle) and focus is not in a text field. Clicking the same point
    /// again would press it twice: the line fails and nothing is clicked again.
    @Test func neverClicksAgainWhenThePointIsNotATextField() {
        let poster = RecordingPoster()
        let send = FocusedInput(role: "AXButton", editable: false, frame: CGRect(x: 800, y: 900, width: 80, height: 30), name: "Send")
        let ex = executor(poster) { .element(send) }
        #expect(ex.execute(.click(x: 840, y: 915, button: .left, count: 1), mapping: Self.m).ok)
        let out = ex.execute(.type(text: "Geo News"), mapping: Self.m)
        #expect(!out.ok && out.error?.hasPrefix("input_not_focused") == true)
        #expect(out.error?.contains("button \"Send\", not a text field, so it was not clicked again") == true)
        #expect(clicks(poster) == 1 && !typed(poster))
    }

    /// The same when the app does not answer the hit test: no second click.
    @Test func neverClicksAgainWhenTheHitTestDoesNotAnswer() {
        let poster = RecordingPoster()
        let bar = Field(frame: Self.addressBar, name: "Address and search bar")
        let ex = executor(poster) { .element(bar.input) }
        ex.readElementAt = { _, _ in .unreadable }
        #expect(ex.execute(.click(x: 500, y: 138, button: .left, count: 1), mapping: Self.m).ok)
        let out = ex.execute(.type(text: "Geo News"), mapping: Self.m)
        #expect(!out.ok && out.error?.hasPrefix("input_not_focused") == true)
        #expect(out.error?.contains("not clicked again") == true)
        #expect(clicks(poster) == 1 && !typed(poster))
    }

    /// A wait between the click and the text keeps the click's point.
    @Test func waitKeepsTheClickPoint() {
        let poster = RecordingPoster()
        let bar = Field(frame: Self.addressBar)
        let ex = executor(poster) { .element(bar.input) }
        _ = ex.execute(.click(x: 500, y: 138, button: .left, count: 1), mapping: Self.m)
        _ = ex.execute(.wait(ms: 0), mapping: Self.m)
        #expect(ex.lastClickForFocus != nil)
        _ = ex.execute(.press(keys: ["cmd", "l"]), mapping: Self.m)  // moves focus: the point no longer counts
        #expect(ex.lastClickForFocus == nil)
        ex.typeLandWait = 0
        #expect(ex.execute(.type(text: "youtube.com"), mapping: Self.m).ok)  // the address bar is a text field
    }

    /// Never type into whatever happens to have focus: when Accessibility
    /// cannot say which field that is, nothing is typed.
    @Test func neverTypesBlindWhenTheAppDoesNotAnswerAccessibility() {
        let poster = RecordingPoster()
        let ex = executor(poster) { .unreadable }
        let out = ex.execute(.type(text: "hello world"), mapping: Self.m)
        #expect(!out.ok && out.error?.hasPrefix("input_not_focused") == true && out.via == "none")
        #expect(out.error?.contains("nothing was typed") == true && !typed(poster))
    }

    /// After a click the field never takes focus: no key is posted, even
    /// though another text field (the address bar) has keyboard focus.
    @Test func neverTypesIntoAnotherFocusedField() {
        let poster = RecordingPoster()
        let bar = Field(frame: Self.addressBar, name: "Address and search bar")
        let ex = executor(poster) { .element(bar.input) }
        _ = ex.execute(.click(x: 500, y: 138, button: .left, count: 1), mapping: Self.m)
        poster.clear()
        let out = ex.execute(.type(text: "Geo News"), mapping: Self.m)
        #expect(!out.ok && out.error?.hasPrefix("input_not_focused") == true)
        #expect(out.error?.contains("Address and search bar") == true && !typed(poster))
        #expect(bar.value.isEmpty)
    }

    /// Return or Tab alone is not text: no focus check, posted as before.
    @Test func aLoneReturnIsNotChecked() {
        let poster = RecordingPoster()
        let ex = executor(poster) { .unreadable }
        #expect(ex.execute(.type(text: "\n"), mapping: Self.m).ok)
    }

    @Test func reportsTextThatDidNotLand() {
        let poster = RecordingPoster()
        let box = Field(frame: Self.searchBox)
        let ex = executor(poster) { .element(box.input) }
        let out = ex.execute(.type(text: "Geo News"), mapping: Self.m)
        #expect(!out.ok && out.error?.hasPrefix("typed_text_not_seen") == true)
        #expect(typed(poster))
    }

    /// Case real-236: Notes took the line breaks of "\nbutter\n" and dropped
    /// the letters, and the line reported success (no landing check for text
    /// with a line break), so a done went through on a note without butter.
    @Test func reportsLinesThatDidNotLandWhenOnlyTheLineBreaksArrived() {
        let note = Field(role: "AXTextArea", frame: Self.searchBox, name: "")
        note.value = "Groceries\nmilk\n"
        let ex = executor(RecordingPoster()) { .element(note.input) }
        var polls = 0
        note.input.readValue = { polls += 1; return polls > 1 ? "Groceries\nmilk\n\n\n" : "Groceries\nmilk\n" }
        let out = ex.execute(.type(text: "\nbutter\n"), mapping: Self.m)
        #expect(!out.ok && out.error?.hasPrefix("typed_text_not_seen") == true)
        #expect(out.observed["focus_verified"] == "true")
        // The same line that landed.
        polls = 0
        note.input.readValue = { polls += 1; return polls > 1 ? "Groceries\nmilk\n\nbutter\n" : "Groceries\nmilk\n" }
        #expect(ex.execute(.type(text: "\nbutter\n"), mapping: Self.m).ok)
        // butter already in the note: it must be there once more.
        polls = 0
        note.input.readValue = { polls += 1; return polls > 1 ? "butter\nmilk\n\n" : "butter\nmilk\n" }
        #expect(ex.execute(.type(text: "\nbutter\n"), mapping: Self.m).error?.hasPrefix("typed_text_not_seen") == true)
    }

    /// Return may send and empty the box (a chat): a value that got shorter,
    /// or never changed, says nothing, so a line that may have sent is never
    /// reported as not landed (the brain could type it again).
    @Test func aClearedOrUnchangedValueIsNotCountedAgainstLines() {
        let chat = Field(role: "AXTextArea", frame: Self.searchBox, name: "Message")
        let ex = executor(RecordingPoster()) { .element(chat.input) }
        chat.value = "draft"
        var polls = 0
        chat.input.readValue = { polls += 1; return polls > 1 ? "" : "draft" }
        #expect(ex.execute(.type(text: " hello\n"), mapping: Self.m).ok)
        chat.input.readValue = { "" }
        #expect(ex.execute(.type(text: "hello\n"), mapping: Self.m).ok)
        #expect(Executor.checksLines("a\nb") && !Executor.checksLines("a\tb\n") && !Executor.checksLines("\n"))
    }

    /// Cases multi-005 and real-237: Cmd+A, then the field's own text typed
    /// again. The value cannot change, so it lands when the selection held
    /// exactly that text and the value still shows it.
    @Test func theSameTextOverItsOwnSelectionLands() {
        let note = Field(role: "AXTextArea", frame: Self.searchBox, name: "")
        note.value = "Local library opens late"
        let ex = executor(RecordingPoster()) { .element(note.input) }
        note.input.readSelectedText = { "Local library opens late" }
        #expect(ex.execute(.type(text: "Local library opens late"), mapping: Self.m).ok)
        // No selection (an append), the text already there: lost keys still fail.
        note.input.readSelectedText = { "" }
        #expect(ex.execute(.type(text: "Local library opens late"), mapping: Self.m).error?.hasPrefix("typed_text_not_seen") == true)
        note.input.readSelectedText = { nil }
        #expect(ex.execute(.type(text: "Local library opens late"), mapping: Self.m).error?.hasPrefix("typed_text_not_seen") == true)
        // A partial selection replaced with the text, value changed but wrong: fails.
        note.value = "Local library"
        note.input.readSelectedText = { "library" }
        var polls = 0
        note.input.readValue = { polls += 1; return polls > 1 ? "Local Library opens" : "Local library" }
        #expect(ex.execute(.type(text: "library opens late"), mapping: Self.m).error?.hasPrefix("typed_text_not_seen") == true)
        // The selection held the text but the value lost it: fails.
        note.input.readSelectedText = { "Local library opens late" }
        note.input.readValue = { "" }
        #expect(ex.execute(.type(text: "Local library opens late"), mapping: Self.m).error?.hasPrefix("typed_text_not_seen") == true)
        #expect(Executor.retypedSelection("a\u{00A0}b", selected: "a b", after: "x a b y"))  // as normalizeAXText reads it
        #expect(!Executor.retypedSelection("a b", selected: "a", after: "a b"))
        #expect(!Executor.retypedSelection("", selected: "", after: "anything"))
    }

    @Test func acceptsTextThatLanded() {
        let box = Field(frame: Self.searchBox)
        let ex = executor(RecordingPoster()) { .element(box.input) }
        var polls = 0
        box.input.readValue = { polls += 1; return polls > 2 ? "Geo News" : "" }
        #expect(ex.execute(.type(text: "Geo News"), mapping: Self.m).ok)
    }

    /// Case safari-005: after Cmd+L Safari's address bar showed the typed URL
    /// later than the 0.6 s the check waited, and the line failed with
    /// typed_text_not_seen. A value that shows the text after 1 s now lands.
    @Test func anAddressBarThatShowsTheTextLateStillLands() {
        let bar = Field(frame: Self.addressBar, name: "smart search field")
        let ex = executor(RecordingPoster()) { .element(bar.input) }
        var polls = 0
        // One read before typing, then 30 ms polls: the text shows from about 1 s on.
        bar.input.readValue = { polls += 1; return polls > 34 ? "127.0.0.1:8123/payment" : "http://127.0.0.1:8123/" }
        #expect(ex.execute(.type(text: "127.0.0.1:8123/payment"), mapping: Self.m).ok)
        // The old 0.6 s wait gave up before it.
        polls = 0
        ex.typeLandWait = 0.6
        #expect(ex.execute(.type(text: "127.0.0.1:8123/payment"), mapping: Self.m).error?.hasPrefix("typed_text_not_seen") == true)
    }

    /// Case editor-006: VS Code's editor names itself "The editor is not
    /// accessible at this time..." outside screen reader mode, and its value
    /// never shows typed text. The line went in and failed with
    /// typed_text_not_seen; its landing is unknown now, so the line succeeds.
    @Test func anEditorWhoseValueHidesItsTextIsNotReportedAsNotSeen() {
        let name = "The editor is not accessible at this time. To enable screen reader optimized mode, use Option+F1"
        let editor = Field(role: "AXTextArea", frame: Self.searchBox, name: name)
        editor.value = ""
        let ex = executor(RecordingPoster()) { .element(editor.input) }
        ex.bundleOfPID = { _ in "com.microsoft.VSCode" }
        let out = ex.execute(.type(text: "- added by the test line"), mapping: Self.m)
        #expect(out.ok && out.observed["focus_verified"] == "true")
        #expect(ex.execute(.type(text: "\nanother line\n"), mapping: Self.m).ok)
        // Any other field that never shows the text still fails.
        let box = Field(role: "AXTextArea", frame: Self.searchBox, name: "Notes body")
        let ex2 = executor(RecordingPoster()) { .element(box.input) }
        ex2.bundleOfPID = { _ in "com.microsoft.VSCode" }
        #expect(ex2.execute(.type(text: "- added by the test line"), mapping: Self.m).error?.hasPrefix("typed_text_not_seen") == true)
    }

    /// Review follow-up: the skip holds only in VS Code. A web page (or
    /// any other app) that names its field with the same note is checked.
    @Test func theEditorNoteSkipsTheCheckOnlyInVSCode() {
        let name = "The editor is not accessible at this time. To enable screen reader optimized mode, use Option+F1"
        let page = Field(role: "AXTextArea", frame: Self.searchBox, name: name)
        page.value = ""
        let ex = executor(RecordingPoster()) { .element(page.input) }
        for bundle in ["com.google.Chrome", "com.apple.Safari", nil] as [String?] {
            ex.bundleOfPID = { _ in bundle }
            #expect(ex.execute(.type(text: "- added by the test line"), mapping: Self.m).error?.hasPrefix("typed_text_not_seen") == true)
            #expect(ex.execute(.type(text: "x\nanother line\n"), mapping: Self.m).ok)  // a value that never changed says nothing
        }
        #expect(Executor.valueHidesText(page.input, bundle: "com.microsoft.vscode"))
        #expect(!Executor.valueHidesText(page.input, bundle: "com.microsoft.VSCode.evil"))
    }

    /// Cmd+L selects the whole address; typing replaces it.
    @Test func acceptsTextThatReplacedASelection() {
        let bar = Field(frame: Self.addressBar, name: "Address and search bar")
        bar.value = "https://www.youtube.com/"
        let ex = executor(RecordingPoster()) { .element(bar.input) }
        var polls = 0
        bar.input.readValue = { polls += 1; return polls > 1 ? "youtube.com" : "https://www.youtube.com/" }
        #expect(ex.execute(.type(text: "youtube.com"), mapping: Self.m).ok)
    }

    @Test func passwordFieldsAreNotReadBack() {
        let poster = RecordingPoster()
        let pw = Field(frame: Self.searchBox, name: "Password", secure: true)
        let ex = executor(poster) { .element(pw.input) }
        ex.typesIntoSecureField = { true }
        // A password field takes keys only with the user's yes (`secure_field`).
        #expect(ex.execute(.type(text: "x"), mapping: Self.m).error == "secure_field" && poster.log.isEmpty)
        let out = ex.execute(.type(text: "x"), mapping: Self.m, confirmed: true)
        #expect(out.ok && out.observed["focus_secure"] == "true" && out.observed["focus_editable"] == "false")
    }

    /// Found in review: the check before the focus wait saw no password
    /// field, and focus landed in one during the wait (a sign-in sheet that
    /// moves focus to its password box). Nothing is typed without the yes.
    @Test func aPasswordFieldFocusedDuringTheWaitIsRefused() {
        let poster = RecordingPoster()
        let pw = Field(frame: Self.searchBox, name: "Password", secure: true)
        var secureChecks = 0
        let ex = executor(poster) { .element(pw.input) }
        ex.typesIntoSecureField = { secureChecks += 1; return secureChecks > 1 }  // only after the wait
        ex.typeLandWait = 0
        let out = ex.execute(.type(text: "hunter2"), mapping: Self.m)
        #expect(out.error == "secure_field" && !typed(poster))
        // The same field when focus already sat there before the wait.
        let ex2 = executor(poster) { .element(pw.input) }
        ex2.typesIntoSecureField = { false }  // the AX check that missed it
        #expect(ex2.execute(.type(text: "hunter2"), mapping: Self.m).error == "secure_field" && !typed(poster))
        // With the user's yes it is typed.
        let ok = ex2.execute(.type(text: "hunter2"), mapping: Self.m, confirmed: true)
        #expect(ok.ok && typed(poster))
    }

    /// Found in review: right after Tab the app can still report the
    /// field the Tab left. The press reports a field only once focus moved
    /// to another one, and says so (`focus_changed`).
    @Test func aPressReportsOnlyAFieldFocusMovedTo() {
        let box = Field(frame: Self.searchBox)
        let stale = executor(RecordingPoster()) { .element(box.input) }  // still the field it left
        let out = stale.execute(.press(keys: ["tab"]), mapping: Self.m)
        #expect(out.ok && out.observed["focus_role"] == nil && out.observed["focus_changed"] == nil)

        let bar = Field(frame: Self.addressBar, name: "Address and search bar")
        var reads = 0
        let moved = executor(RecordingPoster()) {
            reads += 1
            return .element(reads == 1 ? box.input : bar.input)  // before the key, then after it
        }
        let out2 = moved.execute(.press(keys: ["cmd", "l"]), mapping: Self.m)
        #expect(out2.observed["focus_name"] == "Address and search bar" && out2.observed["focus_changed"] == "true")
    }

    @Test func whichTextIsChecked() {
        #expect(Executor.typesText("Geo News") && !Executor.typesText("\n") && !Executor.typesText("\t"))
        #expect(Executor.checksLanding("Geo News") && !Executor.checksLanding("Geo News\n"))
        #expect(!Executor.checksLanding(String(repeating: "a", count: 501)))
        let f = FocusedInput(role: "AXTextField", editable: true, frame: CGRect(x: 0, y: 0, width: 10, height: 10))
        #expect(f.holds(CGPoint(x: 30, y: 5)) && !f.holds(CGPoint(x: 40, y: 5)))
        #expect(FocusedInput(role: "AXTextArea", editable: true).holds(CGPoint(x: 999, y: 999)))  // no frame: cannot tell
    }
}
