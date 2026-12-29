import CoreGraphics
import Foundation
import Testing
@testable import FreefallClient
@testable import FreefallCore

/// After the agent's own cmd+c, the clipboard's text goes back in the line's
/// result (copied_text) so the brain can check a copy-into task: only when
/// the selection was read first and the clipboard then changed once to that
/// same text. Never from a password field or a password manager (front or
/// getting the keys), never marked text, at most 500 characters.
@Suite struct CopiedTextTests {
    static let m = Mapping(shotW: 1000, shotH: 1000, display: DisplayGeometry(id: 1, x: 0, y: 0, widthPt: 1000, heightPt: 1000, scale: 1))

    final class Board {
        var count = 7
        var text: String? = "old clipboard"
        var marked = false
        /// What the app puts on the clipboard when the chord lands.
        var onCopy: String? = "Local library opens late"
        /// The selection the agent's chord copies (nil: it cannot be read).
        var selection: String? = "Local library opens late"
        /// A second change in the window (a copy the user made too).
        var userCopies = false
    }

    func executor(_ board: Board, mode: InputMode = .drive, secure: Bool = false,
                  front: (String?, String?) = ("com.apple.Safari", "Safari")) -> Executor {
        let poster = RecordingPoster()
        let ex = Executor(mode: mode, poster: poster)
        ex.frontmostPID = { 42 }
        ex.readFocus = { _ in .element(FocusedInput(role: "AXWebArea", editable: false, name: "News")) }
        ex.focusSleep = { _ in }
        ex.typesIntoSecureField = { secure }
        ex.copySourceIsSecure = { secure }
        ex.frontAppIdentity = { (front.0, front.1) }
        ex.selectedText = { _ in (board.selection, board.selection == nil ? "none" : "ax-text-marker") }
        ex.copyWait = 0.05
        ex.copySleep = { _ in }
        var polls = 0
        // The clipboard changes on the first read after the chord was posted.
        ex.pasteboardChangeCount = { [unowned poster] in
            if poster.log.contains(where: { $0.0.kind == .keyDown }) {
                polls += 1
                if polls == 1, let new = board.onCopy { board.count += 1; board.text = new }
                if polls == 3, board.userCopies { board.count += 1; board.text = "the user's own copy" }
            }
            return board.count
        }
        ex.pasteboardText = { (board.marked ? nil : board.text, board.marked) }
        return ex
    }

    func copy(_ ex: Executor) -> ExecOutcome { ex.execute(.press(keys: ["cmd", "c"]), mapping: Self.m) }

    @Test func theAgentsCopyChordReportsTheTextItCopied() {
        let out = copy(executor(Board()))
        #expect(out.ok)
        #expect(out.observed["copied"] == "text")
        #expect(out.observed["copied_text"] == "Local library opens late")
        #expect(out.observed["copied_chars"] == "24")
        #expect(out.observed["copy_selection"] == "ax-text-marker")  // which read answered, never the text
    }

    @Test func aTrailingNewlineStillMatchesTheSelection() {
        let board = Board()
        board.onCopy = "Local library opens late\n"
        #expect(copy(executor(board)).observed["copied_text"] == "Local library opens late\n")
    }

    @Test func aClipboardThatDidNotChangeIsNeverReported() {
        let board = Board()
        board.onCopy = nil  // the app copied nothing: the old clipboard stays
        let out = copy(executor(board))
        #expect(out.ok && out.observed["copied_text"] == nil && out.observed["copied"] == nil)
    }

    @Test func aSecondChangeInTheWindowVoidsTheReport() {
        let board = Board()
        board.userCopies = true
        #expect(copy(executor(board)).observed["copied_text"] == nil)
    }

    @Test func textOtherThanTheSelectionOrAnUnreadSelectionIsNeverReported() {
        let other = Board()
        other.selection = "Bakery wins a prize"  // the clipboard got something else
        #expect(copy(executor(other)).observed["copied_text"] == nil)
        let unread = Board()
        unread.selection = nil
        let out = copy(executor(unread))
        #expect(out.observed["copied_text"] == nil)
        #expect(out.observed["copy_selection"] == "none")  // the run log shows the selection was not read
    }

    @Test func otherKeysNeverReadTheClipboard() {
        let board = Board()
        let ex = executor(board)
        var reads = 0
        ex.pasteboardText = { reads += 1; return (board.text, false) }
        for keys in [["cmd", "v"], ["cmd", "x"], ["control", "c"], ["c"], ["cmd", "shift", "c"]] {
            #expect(ex.execute(.press(keys: keys), mapping: Self.m).observed["copied_text"] == nil)
        }
        #expect(reads == 0)
    }

    @Test func aPasswordFieldOrAPasswordManagerIsNeverReported() {
        #expect(copy(executor(Board(), secure: true)).observed["copied_text"] == nil)
        // The probe asks its own seam, not the key gate's.
        let field = executor(Board())
        field.copySourceIsSecure = { true }
        let fieldOut = copy(field)
        #expect(fieldOut.ok && fieldOut.observed["copied_text"] == nil)
        for front in [("com.1password.1password", "1Password"), ("com.markmcguill.strongbox.mac", "Strongbox"),
                      (nil, "MacPass"), (nil, "KeePassium"), ("me.proton.pass.electron", "Proton Pass")] {
            #expect(copy(executor(Board(), front: front)).observed["copied_text"] == nil)
        }
        // Background: the app the keys go to counts, not only the app in front.
        let ex = executor(Board())
        ex.appOfPID = { _ in ("com.bitwarden.desktop", "Bitwarden") }
        #expect(ex.copyProbe(.press(keys: ["cmd", "c"]), keysPID: 77) == nil)
        ex.appOfPID = { _ in ("com.apple.TextEdit", "TextEdit") }
        #expect(ex.copyProbe(.press(keys: ["cmd", "c"]), keysPID: 77) != nil)
    }

    @Test func markedTextIsNeverReported() {
        let board = Board()
        board.marked = true  // concealed, transient or auto-generated
        #expect(copy(executor(board)).observed["copied_text"] == nil)
        #expect(Executor.markedPasteboardTypes.count == 3)
    }

    @Test func longTextIsCappedAndItsLengthReported() {
        let board = Board()
        let long = String(repeating: "a", count: 2_000)
        board.onCopy = long
        board.selection = long
        let out = copy(executor(board))
        #expect(out.observed["copied_text"]?.count == Executor.maxCopiedChars)
        #expect(out.observed["copied_chars"] == "2000")
    }

    @Test func dryRunAndGuideNeverReadTheClipboard() {
        for mode in [InputMode.dryRun, .guide] {
            #expect(copy(executor(Board(), mode: mode)).observed["copied_text"] == nil)
        }
    }

    @Test func theWindowBlackoutAndTheCopyProbeShareOneList() {
        for (bundle, name) in [("com.markmcguill.strongbox.mac", "Strongbox"), ("com.hicknhacksoftware.MacPass", "MacPass"),
                               ("com.keepassium.mac", "KeePassium"), ("me.proton.pass.electron", "Proton Pass")] {
            #expect(PasswordManagers.matches(bundleID: bundle, appName: name, title: nil))
            #expect(PasswordManagers.matches(bundleID: nil, appName: name, title: nil))
        }
    }
}
