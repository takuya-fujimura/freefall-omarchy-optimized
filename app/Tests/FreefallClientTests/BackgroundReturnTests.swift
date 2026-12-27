import ApplicationServices
import Foundation
import Testing
@testable import FreefallClient
@testable import FreefallCore

/// Return/Escape in Background mode: the character attached to posted keys and
/// the AX confirm walk to a browser address bar's wrapper (#625).
@Suite struct BackgroundReturnTests {
    // MARK: - Unicode character on pid-posted keys

    @Test func returnAndTabPostedToAProcessCarryTheirCharacter() {
        #expect(CGEventPoster.backgroundKeyCharacter("return", flags: 0, target: .process(42)) == 0x000D)
        #expect(CGEventPoster.backgroundKeyCharacter("tab", flags: 0, target: .process(42)) == 0x0009)
    }

    @Test func driveModeKeysAreLeftAlone() {
        #expect(CGEventPoster.backgroundKeyCharacter("return", flags: 0, target: .system) == nil)
        #expect(CGEventPoster.backgroundKeyCharacter("tab", flags: 0, target: .system) == nil)
    }

    @Test func modifiedOrOtherKeysGetNoCharacter() {
        let shift = CGEventFlags.maskShift.rawValue
        #expect(CGEventPoster.backgroundKeyCharacter("return", flags: shift, target: .process(42)) == nil)
        #expect(CGEventPoster.backgroundKeyCharacter("escape", flags: 0, target: .process(42)) == nil)
        #expect(CGEventPoster.backgroundKeyCharacter("a", flags: 0, target: .process(42)) == nil)
    }

    // MARK: - AX confirm walk

    final class Node {
        let role: String
        let pid: pid_t
        var actions: [String]
        var refuses = false
        var parent: Node?
        var performed: [String] = []
        init(_ role: String, pid: pid_t = 7, actions: [String] = [], parent: Node? = nil) {
            self.role = role; self.pid = pid; self.actions = actions; self.parent = parent
        }
    }

    func walk(_ n: Node, _ action: String = kAXConfirmAction, pid: pid_t = 7) -> Node? {
        Executor.confirmWalk(from: n, action: action, pid: pid, parent: { $0.parent }, role: { $0.role },
                             nodePid: { $0.pid }, actions: { $0.actions },
                             perform: { node, a in
                                 guard !node.refuses else { return false }
                                 node.performed.append(a); return true
                             })
    }

    @Test func focusedFieldThatConfirmsIsUsed() {
        let f = Node("AXTextField", actions: [kAXConfirmAction])
        #expect(walk(f) === f)
        #expect(f.performed == [kAXConfirmAction])
    }

    @Test func addressBarComboBoxConfirmsForItsInnerField() {
        let combo = Node("AXComboBox", actions: [kAXConfirmAction])
        let f = Node("AXTextField", parent: combo)
        #expect(walk(f) === combo)
        #expect(combo.performed == [kAXConfirmAction])
    }

    @Test func escapeCancelsThroughTheWrapperToo() {
        let combo = Node("AXComboBox", actions: [kAXCancelAction])
        let f = Node("AXTextField", parent: combo)
        #expect(walk(f, kAXCancelAction) === combo)
    }

    @Test func nonFieldAncestorsAreNeverConfirmed() {
        // A window or group with a confirm action (a default button, a sheet)
        // must not take Return meant for the field.
        for role in ["AXWindow", "AXGroup", "AXSheet", "AXWebArea"] {
            let outer = Node(role, actions: [kAXConfirmAction])
            let f = Node("AXTextField", parent: outer)
            #expect(walk(f) == nil)
            #expect(outer.performed.isEmpty)
        }
    }

    @Test func walkStopsAfterTwoAncestors() {
        let top = Node("AXComboBox", actions: [kAXConfirmAction])
        let mid2 = Node("AXTextField", parent: top)
        let mid1 = Node("AXTextField", parent: mid2)
        let f = Node("AXTextField", parent: mid1)
        #expect(walk(f) == nil)
        #expect(top.performed.isEmpty)
    }

    @Test func walkNeverLeavesTheTargetApp() {
        let foreign = Node("AXComboBox", pid: 99, actions: [kAXConfirmAction])
        let f = Node("AXTextField", parent: foreign)
        #expect(walk(f) == nil)
        #expect(foreign.performed.isEmpty)
        let foreignFocus = Node("AXTextField", pid: 99, actions: [kAXConfirmAction])
        #expect(walk(foreignFocus) == nil)
        #expect(foreignFocus.performed.isEmpty)
    }

    @Test func refusedActionFallsBackToEventsWithoutConfirmingTheParent() {
        let combo = Node("AXComboBox", actions: [kAXConfirmAction])
        let f = Node("AXTextField", actions: [kAXConfirmAction], parent: combo)
        f.refuses = true
        #expect(walk(f) == nil)
        #expect(combo.performed.isEmpty)
    }

    @Test func otherKeysAreNotConfirmed() {
        let app = AXNode.application(pid: ProcessInfo.processInfo.processIdentifier)
        let ex = Executor(mode: .background, poster: RecordingPoster())
        #expect(ex.axPress("tab", app: app, planned: []) == nil)
    }
}
