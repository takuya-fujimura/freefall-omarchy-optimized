import Foundation
import Testing
@testable import FreefallClient
@testable import FreefallCore

/// Public #1297 (AX row selection from public #1499 by prashanthgit19): a
/// Background left click on a sidebar or table row, which has no AXPress, selects
/// it through Accessibility instead of sending pid events that change nothing.
/// Fake hit test and selection, a recording poster: no app is opened.
@Suite struct BackgroundRowSelectTests {
    func executor() -> (Executor, RecordingPoster) {
        let poster = RecordingPoster()
        let ex = Executor(mode: .background, poster: poster)
        ex.resolveOpen = { _ in .app(path: "/tmp/FixtureApp.app") }
        ex.performOpen = { _, _ in nil }
        ex.runningPID = { _ in 42 }
        _ = ex.execute(.open(target: "FixtureApp"), mapping: nil)  // route the click to the stub pid
        poster.clear()
        return (ex, poster)
    }

    let click = Command.click(x: 10, y: 20, button: .left, count: 1)
    static let m = Mapping(shotW: 1000, shotH: 1000, display: DisplayGeometry(id: 1, x: 0, y: 0, widthPt: 1000, heightPt: 1000, scale: 1))

    @Test func aRowUnderTheClickIsSelectedAndNoEventIsPosted() {
        let (ex, poster) = executor()
        let row = AXNode.application(pid: 42)
        var hitAt: (pid_t, CGPoint)?
        var selected = 0
        ex.backgroundHit = { pid, p in hitAt = (pid, p); return row }
        ex.axSelect = { n in selected += 1; return CFEqual(n.element, row.element) }
        let out = ex.execute(click, mapping: Self.m)
        #expect(out.ok && out.via == "ax-select", "\(out.error ?? "")")
        #expect(hitAt?.0 == 42)  // the hit test asks the target app
        #expect(selected == 1)
        #expect(poster.log.isEmpty)
    }

    @Test func aRowThatRefusesSelectionGetsThePidEventsAsBefore() {
        let (ex, poster) = executor()
        ex.backgroundHit = { _, _ in AXNode.application(pid: 42) }
        ex.axSelect = { _ in false }
        let out = ex.execute(click, mapping: Self.m)
        #expect(out.ok && out.via == "pid-events", "\(out.error ?? "")")
        #expect(!poster.log.isEmpty && poster.log.allSatisfy { $0.1 == .process(42) })
    }

    /// Found in review: in a multi-select table, AXSelected
    /// may add the row to the selection. The table's selected rows are set
    /// first, AXSelected only when they cannot be, and either counts only when
    /// the selection read back is that row alone; else the click goes out.
    @Test func theTableSelectionIsSetFirstAndMustBeTheRowAlone() {
        var calls: [String] = []
        var selection = ["Inbox"]  // the table's selected rows
        let setRows = { calls.append("rows"); selection = ["Drafts"]; return true }
        let setSelected = { calls.append("selected"); selection.append("Drafts"); return true }
        let onlyDrafts = { selection == ["Drafts"] }
        #expect(AXNode.selectOnly(setRows: setRows, setSelected: setSelected, selectedIsOnlyTheRow: onlyDrafts))
        #expect(calls == ["rows"])  // AXSelected is never tried when the rows were set

        // The rows cannot be set: AXSelected adds Drafts next to Inbox. Not selected.
        calls = []; selection = ["Inbox"]
        #expect(!AXNode.selectOnly(setRows: nil, setSelected: setSelected, selectedIsOnlyTheRow: onlyDrafts))
        #expect(calls == ["selected"] && selection == ["Inbox", "Drafts"])

        // A single-select table: AXSelected replaces the selection. Selected.
        calls = []; selection = ["Inbox"]
        #expect(AXNode.selectOnly(setRows: nil, setSelected: { calls.append("selected"); selection = ["Drafts"]; return true },
                                  selectedIsOnlyTheRow: onlyDrafts))

        // The rows were set but the table kept another row too: not selected,
        // and AXSelected is not tried on top of it.
        calls = []; selection = ["Inbox"]
        #expect(!AXNode.selectOnly(setRows: { calls.append("rows"); selection = ["Inbox", "Drafts"]; return true },
                                   setSelected: setSelected, selectedIsOnlyTheRow: onlyDrafts))
        #expect(calls == ["rows"])

        // The table refuses its rows: AXSelected is the fallback.
        calls = []; selection = ["Inbox"]
        #expect(AXNode.selectOnly(setRows: { calls.append("rows"); return false },
                                  setSelected: { calls.append("selected"); selection = ["Drafts"]; return true },
                                  selectedIsOnlyTheRow: onlyDrafts))
        #expect(calls == ["rows", "selected"])

        // Nothing can be set: not selected.
        #expect(!AXNode.selectOnly(setRows: nil, setSelected: nil, selectedIsOnlyTheRow: { true }))
    }

    @Test func onlyRowsAndCellsAreSelected() {
        #expect(AXNode.selectRoles == ["AXRow", "AXCell"])
        // An element that is not a row (here the application, role read from a
        // pid with no app) is never selected, so a button is still pressed.
        #expect(!AXNode.application(pid: 42).selectByAX())
    }
}
