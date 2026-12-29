import ApplicationServices
import Foundation
import Testing
@testable import FreefallClient
@testable import FreefallCore

/// `expect_focus`: a line the gate judged on a focus read on demand carries
/// the focused element as the client named it. Right before its keys go out
/// the client reads focus again; another element there (a late autofocus in
/// the same window moved the keys) refuses the line with stale_target, and
/// nothing is posted. Offline: no AX.
@Suite struct KeyPostFocusTests {
    typealias Focus = (role: String, title: String, context: String)
    static let bar = WireCommand.ExpectFocus(role: "AXTextField", title: "Address and search bar")

    func check(_ now: Focus?, expected: WireCommand.ExpectFocus? = bar) -> ClientSession.FocusCheck {
        ClientSession.FocusCheck(app: nil, guardReads: FocusGuard<AXContainer>(), since: 0, read: { _ in nil },
                                 expected: expected, readFocus: { _ in now })
    }

    @Test func theSameElementLetsTheKeyGo() {
        #expect(check(("AXTextField", "Address and search bar", "")).allowsNow())
    }

    @Test func anotherElementRefusesTheKey() {
        #expect(!check(("AXButton", "Send", "")).allowsNow())
        #expect(!check(("AXTextField", "Message", "")).allowsNow())  // same role, another field
        #expect(!check(nil).allowsNow())  // nothing focused, or no read
    }

    /// real-237: the brain saw a bare stale_target. The refusal now carries
    /// its reason as fixed text in the result's detail (no app or element
    /// name), the same text the pill shows.
    @Test func theRefusalTellsTheBrainWhy() {
        #expect(check(("AXButton", "Send", "")).refusalNow() == ClientSession.FocusCheck.fieldChanged)
        #expect(check(("AXTextField", "Address and search bar", "")).refusalNow() == nil)
        let changed = ClientSession.focusMoved(ClientSession.FocusCheck.fieldChanged)
        #expect(!changed.ok && changed.error == "stale_target" && changed.via == "none")
        #expect(changed.observed["detail"] == "the focused element changed after the safety check; nothing pressed")
        let moved = ClientSession.focusMoved()
        #expect(moved.observed["detail"] == "focus moved to a new sheet, dialog or window; nothing pressed")
        #expect(moved.localNote?.text == moved.observed["detail"])
    }

    /// real-237: the gate judged the Return on an on-demand read taken in
    /// Calendar's Quick Event popover, but a read from before the popover
    /// opened (in the main window) still counted, so the Return was refused.
    /// With `expect_focus` matching that read, the container check uses the
    /// read and every read after it.
    @Test func aLineJudgedOnAReadIsCheckedFromThatRead() {
        var g = FocusGuard<String>()
        g.record("main window", at: 1)
        g.record("main window", at: 2)
        g.record("popover", at: 5)  // the on-demand read after type #N
        #expect(!g.allows("popover", since: 3), "the frame-time rule: the main-window reads still count")
        #expect(g.allows("popover", readsFrom: 5), "passing: the popover, as read")
        #expect(!g.allows("main window", readsFrom: 5), "refused: focus is now in another container than the read")
        g.record("sheet", at: 6)  // a sheet opened after the read
        #expect(!g.allows("popover", readsFrom: 5), "refused: a later read in another container")
        #expect(!g.allows("popover", readsFrom: 9), "refused: no read at or after that time")
    }

    @Test func theReadTimeIsUsedOnlyWhenTheExpectationNamesTheReadElement() {
        let quick = WireCommand.ExpectFocus(role: "AXTextField", title: "New Quick Event", table_seq: 41)
        let answer = (t: 5.0, role: "AXTextField", title: "New Quick Event", container: AXContainer?.none)
        #expect(ClientSession.readSince(expected: quick, answer: answer, tableTime: 5.2) == 5.0)
        #expect(ClientSession.readSince(expected: Self.bar, answer: answer, tableTime: 5.2) == nil)  // another element
        #expect(ClientSession.readSince(expected: nil, answer: answer, tableTime: 5.2) == nil)
        #expect(ClientSession.readSince(expected: quick, answer: nil, tableTime: 5.2) == nil)
    }

    /// Found in review: a line judged on a read of a sheet, dialog or window that
    /// opened after the line's frame was still judged on the old table, so a
    /// Return there could press its default button unseen. The client checks
    /// from the read only when the gate judged the line on a screen that
    /// showed the read's container: a table from at or after the read, or the
    /// line's own table when it covered that container. Otherwise from the
    /// frame, as before, and the read's new container refuses the key.
    @Test func theReadCountsOnlyWithATableFromAtOrAfterIt() {
        let sheetField = WireCommand.ExpectFocus(role: "AXTextField", title: "Name", table_seq: 40)
        let main = AXContainer(AXUIElementCreateApplication(90_103))
        let sheet = AXContainer(AXUIElementCreateApplication(90_104))
        let answer = (t: 5.0, role: "AXTextField", title: "Name", container: Optional(sheet))
        #expect(ClientSession.readSince(expected: sheetField, answer: answer, tableTime: 4.9) == nil, "a table from before the read")
        #expect(ClientSession.readSince(expected: sheetField, answer: answer, tableTime: nil) == nil, "a frame this client no longer has")
        #expect(ClientSession.readSince(expected: sheetField, answer: answer, tableTime: 5.0) == 5.0)
        #expect(ClientSession.readSince(expected: sheetField, answer: answer, tableTime: nil, ownTable: [main]) == nil,
                "the line's own table covered only the main window: not what the read is in")
        // So the sheet opened after the frame (since 3) refuses the Return.
        var g = FocusGuard<AXContainer>()
        g.record(main, at: 1)
        g.record(main, at: 2)
        g.record(sheet, at: 5)
        var c = ClientSession.FocusCheck(app: nil, guardReads: g, since: 3, read: { _ in sheet },
                                         expected: sheetField, readFocus: { _ in ("AXTextField", "Name", "") })
        c.readSince = ClientSession.readSince(expected: sheetField, answer: answer, tableTime: 4.9, ownTable: [main])
        #expect(c.refusalNow() == ClientSession.FocusCheck.containerMoved)
        c.readSince = ClientSession.readSince(expected: sheetField, answer: answer, tableTime: 5.4)
        #expect(c.refusalNow() == nil, "judged on a table after the read: the sheet is what the gate saw")
    }

    /// A Return that asked (a new Join in a dialog the brain fetched after
    /// the read) and the user approved: it carries the new table's seq, so
    /// it is checked from the read and runs. Reads in the dialog while the
    /// question was open still match; a sheet that opens after the read, even
    /// during the question, still refuses it.
    @Test func anApprovedAskJudgedOnTheNewTableRunsUnlessASheetOpened() {
        let main = AXContainer(AXUIElementCreateApplication(90_111))
        let dialog = AXContainer(AXUIElementCreateApplication(90_112))
        let field = WireCommand.ExpectFocus(role: "AXTextField", title: "Meeting name", table_seq: 41)
        let answer = (t: 5.0, role: "AXTextField", title: "Meeting name", container: Optional(dialog))
        var g = FocusGuard<AXContainer>()
        g.record(main, at: 1)
        g.record(main, at: 2)
        g.record(dialog, at: 5)  // the on-demand read
        g.record(dialog, at: 7)  // state reports while the question was open
        g.record(dialog, at: 9)
        var c = ClientSession.FocusCheck(app: nil, guardReads: g, since: 3, read: { _ in dialog },
                                         expected: field, readFocus: { _ in ("AXTextField", "Meeting name", "") })
        c.readSince = ClientSession.readSince(expected: field, answer: answer, tableTime: 5.3)
        #expect(c.refusalNow() == nil, "approved: checked from the read, not refused by the frame-time check")
        let sheet = AXContainer(AXUIElementCreateApplication(90_113))
        g.record(sheet, at: 10)
        c = ClientSession.FocusCheck(app: nil, guardReads: g, since: 3, read: { _ in sheet },
                                     expected: field, readFocus: { _ in ("AXTextField", "Meeting name", "") })
        c.readSince = ClientSession.readSince(expected: field, answer: answer, tableTime: 5.3)
        #expect(c.refusalNow() == ClientSession.FocusCheck.containerMoved)
    }

    /// real-237 p1: the turn's own table already showed the Quick Event
    /// popover (its field was row #1), so the brain judged the Return on that
    /// table and sent no table seq. The read's container, the popover, is one
    /// the line's table covered: the check runs from the read, and the
    /// main-window reads from before the popover opened no longer refuse it.
    @Test func aReadInAContainerTheLineTableCoveredIsCheckedFromTheRead() {
        let main = AXContainer(AXUIElementCreateApplication(90_105))
        let popover = AXContainer(AXUIElementCreateApplication(90_106))
        let quick = WireCommand.ExpectFocus(role: "AXTextField", title: "New Quick Event")
        let answer = (t: 5.0, role: "AXTextField", title: "New Quick Event", container: Optional(popover))
        var g = FocusGuard<AXContainer>()
        g.record(main, at: 1)
        g.record(main, at: 2)
        g.record(popover, at: 5)
        var c = ClientSession.FocusCheck(app: nil, guardReads: g, since: 3, read: { _ in popover },
                                         expected: quick, readFocus: { _ in ("AXTextField", "New Quick Event", "") })
        c.readSince = ClientSession.readSince(expected: quick, answer: answer, tableTime: nil, ownTable: [main, popover])
        #expect(c.readSince == 5.0)
        #expect(c.refusalNow() == nil, "real-237 p1 runs")
        // A sheet that opens after the read still refuses it.
        let sheet = AXContainer(AXUIElementCreateApplication(90_107))
        g.record(sheet, at: 6)
        c = ClientSession.FocusCheck(app: nil, guardReads: g, since: 3, read: { _ in sheet },
                                     expected: quick, readFocus: { _ in ("AXTextField", "New Quick Event", "") })
        c.readSince = ClientSession.readSince(expected: quick, answer: answer, tableTime: nil, ownTable: [main, popover])
        #expect(c.refusalNow() == ClientSession.FocusCheck.containerMoved)
    }

    /// mail-002 t2: the read (Mail's message body, in New Message) was not on
    /// the line's table, and no new screen came in time (Mail held frames), so
    /// the line carries no table seq. Its own table covered only the viewer:
    /// the frame-time check decides, and the viewer reads refuse the key, as
    /// before. Nothing posts into a window the gate did not see.
    @Test func aReadInAContainerNeitherTableShowedFallsBackToTheFrameCheck() {
        let viewer = AXContainer(AXUIElementCreateApplication(90_108))
        let compose = AXContainer(AXUIElementCreateApplication(90_109))
        let body = WireCommand.ExpectFocus(role: "AXWebArea", title: "message body")
        let answer = (t: 5.0, role: "AXWebArea", title: "message body", container: Optional(compose))
        var g = FocusGuard<AXContainer>()
        g.record(viewer, at: 1)
        g.record(viewer, at: 2)
        g.record(compose, at: 4)
        g.record(compose, at: 5)
        var c = ClientSession.FocusCheck(app: nil, guardReads: g, since: 3, read: { _ in compose },
                                         expected: body, readFocus: { _ in ("AXWebArea", "message body", "") })
        c.readSince = ClientSession.readSince(expected: body, answer: answer, tableTime: nil, ownTable: [viewer])
        #expect(c.readSince == nil)
        #expect(c.refusalNow() == ClientSession.FocusCheck.containerMoved)
        // No record for the line's frame proves nothing either.
        #expect(ClientSession.readSince(expected: body, answer: answer, tableTime: nil, ownTable: nil) == nil)
    }

    /// Each table read keeps the containers it covered, for a few frames.
    @MainActor @Test func tableContainersAreKeptPerFrame() {
        var cfg = SessionConfig()
        cfg.captureEnabled = false
        cfg.inputTap = false
        let s = ClientSession(config: cfg)
        let a = AXContainer(AXUIElementCreateApplication(90_110))
        for seq in UInt32(1)...UInt32(20) { s.recordFrameContainers(seq: seq, containers: [a]) }
        #expect(s.frameContainers.count == ClientSession.frameContainersKept)
        #expect(s.frameContainers[20] == [a] && s.frameContainers[1] == nil)
    }

    @Test func theFocusCheckUsesTheReadItWasJudgedOn() {
        let main = AXContainer(AXUIElementCreateApplication(90_101))
        let popover = AXContainer(AXUIElementCreateApplication(90_102))
        var g = FocusGuard<AXContainer>()
        g.record(main, at: 1)
        g.record(main, at: 2)
        g.record(popover, at: 5)
        let quick = WireCommand.ExpectFocus(role: "AXTextField", title: "New Quick Event")
        func check(now: AXContainer, readSince: Double?) -> ClientSession.FocusCheck {
            var c = ClientSession.FocusCheck(app: nil, guardReads: g, since: 3, read: { _ in now },
                                             expected: quick, readFocus: { _ in ("AXTextField", "New Quick Event", "") })
            c.readSince = readSince
            return c
        }
        #expect(check(now: popover, readSince: 5).refusalNow() == nil)  // passes (real-237 p1)
        #expect(check(now: popover, readSince: nil).refusalNow() == ClientSession.FocusCheck.containerMoved)  // as before
        #expect(check(now: main, readSince: 5).refusalNow() == ClientSession.FocusCheck.containerMoved)  // refused
    }

    @Test func withoutAnExpectationTheContainerCheckAloneDecides() {
        #expect(check(("AXButton", "Send", ""), expected: nil).allowsNow())
    }

    @Test func theLineDecodesWithAndWithoutIt() throws {
        let with = #"{"cmd_id":"c_000000000003","line":"press return","expect_focus":{"role":"AXTextField","title":"Address and search bar"}}"#
        let cmd = try JSONDecoder().decode(WireCommand.self, from: Data(with.utf8))
        #expect(cmd.expect_focus == Self.bar)
        let without = try JSONDecoder().decode(WireCommand.self, from: Data(#"{"cmd_id":"c_1","line":"press return"}"#.utf8))
        #expect(without.expect_focus == nil)
        let seq = #"{"cmd_id":"c_4","line":"press return","expect_focus":{"role":"AXTextField","title":"Name","table_seq":41}}"#
        let judged = try JSONDecoder().decode(WireCommand.self, from: Data(seq.utf8))
        #expect(judged.expect_focus?.table_seq == 41 && cmd.expect_focus?.table_seq == nil)
    }
}
