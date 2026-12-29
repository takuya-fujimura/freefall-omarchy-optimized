import ApplicationServices
import CoreGraphics
import Foundation
import Testing
@testable import FreefallClient
@testable import FreefallCore

/// `press #N` on a file's name in Finder's list view (a text field in a
/// row's cell) went through AX focus, was reported done, and selected
/// nothing: the copy and paste planned after it moved no file. A press on a
/// name field now selects the file's row or icon, reads the selection
/// back, and falls back to the checked click; a press that selected
/// nothing fails. Nothing reaches the OS: the parent walk, the selection,
/// the read-back and the click are stubs, and the elements are stand-ins
/// (application elements of pids that are never read).
@Suite struct NameFieldSelectTests {
    let field = AXNode.application(pid: 90_041)
    let item = AXNode.application(pid: 90_042)
    let clicked = ExecOutcome(ok: true, via: "hid-events", postedAt: 2)

    func executor(select: Bool, selection: [AXNode.Selection], kind: Executor.NameItem = .row)
        -> (Executor, () -> [Executor.NameItem]) {
        let e = Executor(mode: .drive)
        e.nameItemWait = 0.1
        var kinds: [Executor.NameItem] = []
        var reads = selection
        e.nameItem = { [item] _ in (item, kind) }
        e.inWebPage = { _ in false }
        e.fieldEditing = { _ in false }
        e.itemIsForm = { _ in false }
        e.selectNameItem = { _, k in kinds.append(k); return select }
        e.nameItemSelection = { _, _ -> AXNode.Selection in
            if reads.count > 1 { return reads.removeFirst() }
            return reads.first ?? AXNode.Selection.no
        }
        return (e, { kinds })
    }

    func press(_ e: Executor, kind: Executor.NameItem = .row, axOnly: Bool = false,
               click: () -> ExecOutcome) -> ExecOutcome {
        e.pressNameItem(item, kind: kind, axOnly: axOnly, at: 1, observed: ["role": "AXTextField", "value": "setup-notes.txt"],
                        cursor: nil, click: click)
    }

    @Test func theNameCellOfAListViewRowNamesTheRow() {
        let at = Executor.nameItemIndex(fieldRole: "AXTextField", ancestors: ["AXCell", "AXRow", "AXOutline", "AXScrollArea"])
        #expect(at?.index == 1 && at?.kind == .row)
        #expect(Executor.nameItemIndex(fieldRole: "AXTextField", ancestors: ["AXRow", "AXTable"])?.kind == .row)
        #expect(Executor.nameItemIndex(fieldRole: "AXTextField", ancestors: ["AXCell", "AXRow", "AXGroup"]) == nil,
                "a row of no outline or table")
        #expect(Executor.nameItemIndex(fieldRole: "AXTextArea", ancestors: ["AXCell", "AXRow", "AXOutline"]) == nil)
        #expect(Executor.nameItemIndex(fieldRole: "AXTextField", ancestors: ["AXGroup", "AXWebArea"]) == nil)
        #expect(Executor.nameItemIndex(fieldRole: "AXTextField", ancestors: ["AXSheet", "AXWindow"]) == nil)
    }

    @Test func theNameOfAnIconNamesTheItemUnderTheList() {
        let at = Executor.nameItemIndex(fieldRole: "AXTextField", ancestors: ["AXImage", "AXList", "AXScrollArea"])
        #expect(at?.index == 0 && at?.kind == .icon)
        #expect(Executor.nameItemIndex(fieldRole: "AXTextField", ancestors: ["AXImage", "AXGroup", "AXList"])?.index == 1)
        #expect(Executor.nameItemIndex(fieldRole: "AXTextField", ancestors: ["AXList", "AXScrollArea"]) == nil,
                "a field right under a list names no item")
    }

    @Test func aPressOnAListViewNameSelectsTheRow() {
        let (e, kinds) = executor(select: true, selection: [.no])
        var clicks = 0
        let out = press(e) { clicks += 1; return clicked }
        #expect(out.ok && out.via == "ax-select", "\(out)")
        #expect(out.observed["selected"] == "true" && out.observed["value"] == "setup-notes.txt")
        #expect(kinds() == [.row] && clicks == 0)
    }

    @Test func aPressOnAnIconNameSelectsTheIcon() {
        let (e, kinds) = executor(select: true, selection: [.no], kind: .icon)
        var clicks = 0
        let out = press(e, kind: .icon) { clicks += 1; return clicked }
        #expect(out.ok && out.via == "ax-select" && out.observed["selected"] == "true", "\(out)")
        #expect(kinds() == [.icon] && clicks == 0)
    }

    @Test func aNameBeingRenamedKeepsTheFocus() {
        let (e, _) = executor(select: true, selection: [.no])
        #expect(e.nameItemToSelect(field) != nil)
        e.fieldEditing = { _ in true }
        #expect(e.nameItemToSelect(field) == nil, "the field has the keyboard: a rename, the press focuses it")
        e.fieldEditing = { _ in false }
        e.inWebPage = { _ in true }
        #expect(e.nameItemToSelect(field) == nil, "a page's table can hold a field you type into")
        e.inWebPage = { _ in false }
        e.nameItem = { _ in nil }
        #expect(e.nameItemToSelect(field) == nil)
    }

    /// real-402: in Reminders, `press #19` on a new reminder's "Add Date"
    /// (a text field in the reminder's row of an outline) selected the row
    /// ("ax-select", reported done), the keyboard stayed in the title, and
    /// the "tomorrow" typed next went into the title. A row that is a form
    /// keeps the press on the field, which then gets AX focus.
    @Test func aFieldInARowBeingEditedIsFocusedNotSelected() {
        let (e, _) = executor(select: true, selection: [.no])
        #expect(e.nameItemToSelect(field) != nil, "a file's row still selects")
        var asked: [AXNode] = []
        e.itemIsForm = { [item] i in asked.append(i); return CFEqual(i.element, item.element) }
        #expect(e.nameItemToSelect(field) == nil, "the reminder's row is a form: the press focuses the date field")
        #expect(asked.count == 1 && CFEqual(asked[0].element, item.element), "the named item is the one checked")
    }

    @Test func aRowWithTheKeyboardOrTwoTextFieldsIsAForm() {
        #expect(Executor.formItem(focusInside: true, textFields: 1), "the title being edited is in the row")
        #expect(Executor.formItem(focusInside: false, textFields: 2), "title and date fields")
        #expect(!Executor.formItem(focusInside: false, textFields: 1), "a file's row: its name field alone")
        #expect(!Executor.formItem(focusInside: false, textFields: 0))
    }

    @Test func aRowThatRefusesSelectionGetsTheCheckedClickAndIsReadBack() {
        let (e, _) = executor(select: false, selection: [.no, .no, .alone])
        var clicks = 0
        let out = press(e) { clicks += 1; return clicked }
        #expect(out.ok && out.via == "hid-events" && out.observed["selected"] == "true", "\(out)")
        #expect(clicks == 1)
    }

    @Test func aClickThatSelectedNothingIsNotOk() {
        let (e, _) = executor(select: false, selection: [.no])
        let out = press(e) { clicked }
        #expect(!out.ok && out.error == Executor.notSelected, "\(out)")
        #expect(out.observed["selected"] == nil && out.observed["detail"] == "the file was clicked but did not become selected")
        #expect(out.postedAt == 2, "the click went out")
    }

    @Test func aFileSelectedWithOthersWhoseClickDidNothingFails() {
        // After select all, the click on one name did not take: the file is
        // still one of many, and a copy would take every selected file.
        let (e, _) = executor(select: false, selection: [.withOthers])
        var clicks = 0
        let out = press(e) { clicks += 1; return clicked }
        #expect(clicks == 1)
        #expect(!out.ok && out.error == Executor.notSelected && out.observed["selected"] == nil, "\(out)")
    }

    @Test func aClickCountsOnlyWhenItSelectedTheItemAloneOrNewly() {
        #expect(Executor.clickSelected(before: .no, after: .alone))
        #expect(Executor.clickSelected(before: .withOthers, after: .alone), "a click on one of many selects it alone")
        #expect(Executor.clickSelected(before: .no, after: .withOthers), "it was not selected before")
        #expect(!Executor.clickSelected(before: .withOthers, after: .withOthers))
        #expect(!Executor.clickSelected(before: .no, after: .no))
        #expect(!Executor.clickSelected(before: .withOthers, after: .no))
    }

    @Test func aRefusedClickIsReturnedAsItIs() {
        let (e, _) = executor(select: false, selection: [.no])
        let refused = ExecOutcome(ok: false, error: "stale_target", via: "none", observed: ["detail": "the file name moved; nothing was clicked"])
        let out = press(e) { refused }
        #expect(!out.ok && out.error == "stale_target" && out.observed["selected"] == nil)
    }

    @Test func theFastPathNeverClicks() {
        let (e, _) = executor(select: false, selection: [.no])
        var clicks = 0
        let out = press(e, axOnly: true) { clicks += 1; return clicked }
        #expect(!out.ok && out.error == "ax_focus_failed" && clicks == 0, "the normal path checks the click")
    }

    @Test func aFileSelectedAloneIsNotClickedAgain() {
        let (e, _) = executor(select: false, selection: [.alone])
        var clicks = 0
        let out = press(e) { clicks += 1; return clicked }
        #expect(out.ok && out.observed["selected"] == "true" && clicks == 0, "a click on a lone selected name starts a rename")
    }
}
