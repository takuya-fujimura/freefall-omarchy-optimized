import ApplicationServices
import Foundation
import Testing
@testable import FreefallClient
@testable import FreefallCore

/// real-402: `press #17` on a reminder's row ("Incomplete, New Reminder,
/// Reminders, Today at 9:00 AM") was AXPress, and Reminders marked the
/// reminder complete; the task only meant to pick the row. A press on a
/// to-do row now selects it, unless the line carries `toggle` (the task
/// asks to complete or uncomplete one).
@Suite struct TodoRowPressTests {
    @Test func aReminderRowNamedByItsDoneStateIsATodoRow() {
        #expect(Executor.isTodoRow(role: "AXCell", name: "Incomplete, call mum, Reminders, Today"))
        #expect(Executor.isTodoRow(role: "AXCell", name: "Completed, New Reminder, Reminders, Today at 9:00\u{202F}AM"))
        #expect(Executor.isTodoRow(role: "AXRow", name: "Incomplete, Renew passport, Reminders, Dec 26, 2026, Overdue"))
    }

    /// real-402 on a test Mac: the cell's name reached the rule as a
    /// snapshot's, title (empty) then description, joined by U+001F, so a
    /// prefix check on the whole name missed it and the press marked the
    /// reminder complete.
    @Test func aSnapshotOfAReminderCellIsATodoRow() throws {
        let snap = try #require(ElementReader.snapshot(
            values: ["AXCell" as NSString, point(480, 120), size(640, 46), "" as NSString,
                     "Incomplete, call mum, Tomorrow" as NSString, nil, nil, kCFBooleanTrue],
            pid: 42))
        #expect(snap.name == "\u{1F}Incomplete, call mum, Tomorrow\u{1F}\u{1F}")
        #expect(Executor.isTodoRow(role: snap.role, name: snap.name))
        #expect(Executor.isTodoRow(role: "AXRow", name: "\u{1F}Completed, pay rent, Reminders\u{1F}\u{1F}_NS:12"))
        #expect(!Executor.isTodoRow(role: "AXCell", name: "\u{1F}Reminders, 1 reminder, Blue\u{1F}\u{1F}"))
        #expect(!Executor.isTodoRow(role: "AXCheckBox", name: "\u{1F}Incomplete, call mum\u{1F}\u{1F}"))
    }

    private func point(_ x: CGFloat, _ y: CGFloat) -> CFTypeRef {
        var p = CGPoint(x: x, y: y)
        return AXValueCreate(.cgPoint, &p)!
    }

    private func size(_ w: CGFloat, _ h: CGFloat) -> CFTypeRef {
        var s = CGSize(width: w, height: h)
        return AXValueCreate(.cgSize, &s)!
    }

    @Test func otherRowsAndButtonsAreNot() {
        #expect(!Executor.isTodoRow(role: "AXCell", name: "New reminder"))
        #expect(!Executor.isTodoRow(role: "AXCell", name: "Reminders, 1 reminder, Blue"))
        #expect(!Executor.isTodoRow(role: "AXButton", name: "Completed"), "the Completed list button")
        #expect(!Executor.isTodoRow(role: "AXCheckBox", name: "Incomplete, call mum"), "the check box is pressed as asked")
        #expect(!Executor.isTodoRow(role: "AXCell", name: "Incomplete"), "a name that is only the state")
    }

    @Test func theToggleFlagIsReadFromTheWire() throws {
        let json = #"{"cmd_id":"c1","line":"press #17","toggle":true}"#
        let cmd = try JSONDecoder().decode(WireCommand.self, from: Data(json.utf8))
        #expect(cmd.toggle == true)
        let plain = try JSONDecoder().decode(WireCommand.self, from: Data(#"{"cmd_id":"c2","line":"press #17"}"#.utf8))
        #expect(plain.toggle == nil, "no flag: the row is selected")
    }
}
