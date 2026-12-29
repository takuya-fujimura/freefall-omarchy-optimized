import ApplicationServices
import CoreGraphics
import Foundation
import Testing
@testable import FreefallClient
@testable import FreefallCore

/// Two live web runs. A flight search's ticket type is a page combo box that
/// takes no typing: a press gave it AX focus and its list never opened, six
/// turns in a row. Its "Where from?" field took the typed city, and Return
/// picked nothing from the suggestions under it. And a video's Pause button
/// sat in a window behind another of the browser's windows: the click at its
/// centre went to the window in front. Nothing reaches the OS here: the
/// window reads, the raise, the list probe and the editable read are stubs,
/// and every element is a stand-in that is only compared.
@Suite struct WebComboWindowTests {
    // Application elements of pids that are never read, only compared.
    let element = AXNode.application(pid: 90_031)
    let back = AXNode.application(pid: 90_032)
    let front = AXNode.application(pid: 90_033)

    /// A Chrome probe of the flight search: the ticket-type combo box reports
    /// its value settable but has no AXEditableAncestor (AXPopupValue
    /// listbox); "Where from?" has AXEditableAncestor and AXAutocompleteValue
    /// inline. So the editable ancestor decides, never the settable flag.
    @Test func aComboBoxThatTakesNoTypingIsAListButton() {
        #expect(Executor.selectOnlyCombo(role: "AXComboBox", editable: { false }), "the ticket-type combo")
        #expect(!Executor.selectOnlyCombo(role: "AXComboBox", editable: { true }), "Where from?, a field you type into")
        var reads = 0
        #expect(!Executor.selectOnlyCombo(role: "AXPopUpButton", editable: { reads += 1; return false }))
        #expect(!Executor.selectOnlyCombo(role: "AXTextField", editable: { reads += 1; return false }))
        #expect(reads == 0, "read only for a combo box")
    }

    /// The probe's "Where from?" dialog: an airport row is AXStaticText with
    /// AXPress right under an AXList, in the open dialog. The texts inside it
    /// sit under a group, and the page behind has no layer.
    @Test func aSuggestionRowIsPressableTextRightUnderAListInAnOpenLayer() {
        #expect(AXSearch.isSuggestion(role: "AXStaticText", underList: true, layer: "dialog", pressable: { true }))
        #expect(!AXSearch.isSuggestion(role: "AXStaticText", underList: false, layer: "dialog", pressable: { true }),
                "a text inside the row, under a group")
        #expect(!AXSearch.isSuggestion(role: "AXStaticText", underList: true, layer: nil, pressable: { true }),
                "a list on the page, no open layer")
        #expect(!AXSearch.isSuggestion(role: "AXStaticText", underList: true, layer: "dialog", pressable: { false }))
        var reads = 0
        #expect(!AXSearch.isSuggestion(role: "AXButton", underList: true, layer: "dialog", pressable: { reads += 1; return true }))
        #expect(reads == 0, "AXPress is read only for a candidate")
    }

    func windows(main: [AXNode?], own: AXNode?, raises: Bool = true) -> (Executor, () -> Int) {
        let e = Executor(mode: .drive)
        e.windowWait = 0.1
        var mains = main
        var raised = 0
        e.windowOf = { _ in own }
        e.mainWindow = { _ in mains.count > 1 ? mains.removeFirst() : mains.first ?? nil }
        e.raiseWindow = { _ in raised += 1; return raises }
        return (e, { raised })
    }

    /// The element's window is behind: raised, then it is the main one.
    @Test func aWindowBehindComesToTheFrontBeforeThePress() {
        let (e, raised) = windows(main: [front, front, back], own: back)
        // The scripted third read proves the transition. Allow the production wait for it.
        e.windowWait = 0.5
        #expect(e.bringWindowForward(element) == .raised)
        #expect(raised() == 1)
        // The brain's fast path raises nothing: it refuses and the normal
        // path raises the window, then checks the click after it.
        let (fast, fastRaised) = windows(main: [front], own: back)
        #expect(fast.bringWindowForward(element, raise: false) == .behind)
        #expect(fastRaised() == 0)
    }

    @Test func theWindowInFrontIsLeftAsItIs() {
        let (e, raised) = windows(main: [front], own: front)
        #expect(e.bringWindowForward(element) == .front)
        // A palette, a panel or a dialog (no standard window), or an app that
        // names no main window: nothing to compare, nothing raised.
        let (palette, paletteRaised) = windows(main: [front], own: nil)
        #expect(palette.bringWindowForward(element) == .front)
        let (none, noneRaised) = windows(main: [nil], own: back)
        #expect(none.bringWindowForward(element) == .front)
        #expect(raised() + paletteRaised() + noneRaised() == 0)
    }

    /// The window did not come forward: nothing is pressed, since a click at
    /// the element's centre would land in the window in front.
    @Test func aWindowThatStaysBehindRefusesThePress() {
        let (stuck, _) = windows(main: [front], own: back)
        #expect(stuck.bringWindowForward(element) == .failed("the element's window did not come to the front; nothing was pressed"))
        let (refused, _) = windows(main: [front], own: back, raises: false)
        #expect(refused.bringWindowForward(element)
                == .failed("the element's window could not be brought to the front; nothing was pressed"))
    }

    /// Typing into a page's combo box waits a moment for its suggestions, so
    /// the next turn presses one instead of Return.
    @Test func typingReportsWhetherTheSuggestionsShowed() {
        let e = Executor(mode: .drive)
        var calls = 0
        e.webListOpen = { _ in calls += 1; return calls >= 3 }
        #expect(e.waitWebList(element) == "opened")
        #expect(calls >= 3, "checked again until the list showed")
        e.webListWait = 0.1
        e.webListOpen = { _ in false }
        #expect(e.waitWebList(element) == "not_opened")
    }

    /// The hit check before a click names what it guards.
    @Test func theSteadinessCheckNamesTheElement() {
        let e = Executor(mode: .drive)
        e.webSettle = 0
        let r = CGRect(x: 100, y: 200, width: 40, height: 20)
        e.itemFrame = { _ in r }
        e.hitAt = { [front] _, _ in front }
        e.parentOf = { _ in nil }
        #expect(e.webItemSteady(element, checked: [100, 200, 40, 20], what: "list button")
                == "another element is at the list button's centre; nothing was clicked")
        #expect(e.webItemSteady(element, checked: [100, 200, 40, 20])
                == "another element is at the menu item's centre; nothing was clicked", "the menu item's words stay")
        e.hitAt = { [element] _, _ in element }
        #expect(e.webItemSteady(element, checked: [100, 200, 40, 20], what: "element") == nil)
        e.itemFrame = { _ in r.offsetBy(dx: 0, dy: 30) }
        #expect(e.webItemSteady(element, checked: [100, 200, 40, 20], what: "element") == "the element moved; nothing was clicked")
    }
}
