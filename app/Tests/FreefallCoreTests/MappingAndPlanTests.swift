import Testing
@testable import FreefallCore

@Suite struct MappingAndPlanTests {
    let main = DisplayGeometry(id: 1, x: 0, y: 0, widthPt: 1512, heightPt: 982, scale: 2)

    @Test func frameSizeCapsLongEdge() {
        let (w, h) = Mapping.frameSize(widthPt: 1512, heightPt: 982, scale: 2)
        #expect(w == 1280)
        #expect(h == 831)
        let (w2, h2) = Mapping.frameSize(widthPt: 800, heightPt: 600, scale: 1)
        #expect(w2 == 800 && h2 == 600)
    }

    @Test func toGlobalAndBack() {
        let m = Mapping(shotW: 1280, shotH: 831, display: main)
        let p = m.toGlobal(640, 415)
        #expect(abs(p.x - 756.6) < 0.2)
        #expect(abs(p.y - 491.0) < 0.6)
        let s = m.toShot(p.x, p.y)
        #expect(s?.x == 640)
        #expect(s?.y == 415)
        // clamps outside points
        let c = m.toGlobal(-50, 99999)
        #expect(c.x > 0 && c.y < 982)
    }

    @Test func secondaryDisplayWithNegativeOrigin() {
        let left = DisplayGeometry(id: 2, x: -1920, y: -200, widthPt: 1920, heightPt: 1080, scale: 1)
        let m = Mapping(shotW: 1280, shotH: 720, display: left)
        let p = m.toGlobal(0, 0)
        #expect(abs(p.x - (-1919.2)) < 0.1)
        #expect(abs(p.y - (-199.25)) < 0.06)
        #expect(m.toShot(10, 10) == nil)  // that point is on the main display
        #expect(left.contains(-5, 0))
        #expect(!left.contains(5, 0))
    }

    @Test func planClickAndDouble() throws {
        var held = HeldState()
        let m = Mapping(shotW: 1512, shotH: 982, display: DisplayGeometry(id: 1, x: 0, y: 0, widthPt: 1512, heightPt: 982, scale: 1))
        let evs = try EventPlanner.plan(.click(x: 10, y: 20, button: .left, count: 1), mapping: m, held: &held)
        #expect(evs.map(\.kind) == [.mouseMove, .mouseDown, .mouseUp])
        #expect(evs[1].x == 10.5)
        let dbl = try EventPlanner.plan(.double(x: 10, y: 20), mapping: m, held: &held)
        #expect(dbl.filter { $0.kind == .mouseDown }.map(\.clickState) == [1, 2])
        #expect(throws: EventPlanner.PlanError.noMapping) { try EventPlanner.plan(.move(x: 1, y: 1), mapping: nil, held: &held) }
    }

    @Test func planPressWithHeldModifier() throws {
        var held = HeldState()
        _ = try EventPlanner.plan(.hold(key: "shift"), mapping: nil, held: &held)
        #expect(held.flags == 0x0002_0000)
        let evs = try EventPlanner.plan(.press(keys: ["cmd", "t"]), mapping: nil, held: &held)
        #expect(evs.map(\.describe) == [
            "key_down(cmd=0x37) flags=0x120000",
            "key_down(t=0x11) flags=0x120000",
            "key_up(t=0x11) flags=0x120000",
            "key_up(cmd=0x37) flags=0x20000",
        ])
    }

    @Test func holdMouseMakesMoveADrag() throws {
        var held = HeldState()
        let m = Mapping(shotW: 100, shotH: 100, display: DisplayGeometry(id: 1, x: 0, y: 0, widthPt: 100, heightPt: 100, scale: 1))
        _ = try EventPlanner.plan(.holdMouse(button: .left), mapping: m, held: &held)
        let mv = try EventPlanner.plan(.move(x: 50, y: 50), mapping: m, held: &held)
        #expect(mv.first?.kind == .mouseDrag)
        _ = try EventPlanner.plan(.hold(key: "cmd"), mapping: nil, held: &held)
        #expect(held.names == ["cmd", "mouse_left"])
        let rel = EventPlanner.releaseAll(&held)
        #expect(rel.map(\.kind) == [.mouseUp, .keyUp])
        #expect(held.isEmpty)
    }

    @Test func releaseAllAtThePressPointDragsBackThenLetsGoThere() {
        var held = HeldState()
        held.button = .left
        held.keys = ["shift"]
        let rel = EventPlanner.releaseAll(&held, at: (x: 10, y: 72))
        #expect(rel.map(\.kind) == [.mouseDrag, .mouseUp, .keyUp])
        #expect(rel[0].x == 10 && rel[0].y == 72 && rel[1].x == 10 && rel[1].y == 72)
        #expect(held.isEmpty)
    }

    @Test func typeChunksAt20UTF16Units() throws {
        var held = HeldState()
        let text = String(repeating: "a", count: 45)
        let evs = try EventPlanner.plan(.type(text: text), mapping: nil, held: &held)
        #expect(evs.map { $0.text?.count ?? 0 } == [20, 20, 5])
        // emoji are 2 UTF-16 units and must not be split
        let e = try EventPlanner.plan(.type(text: String(repeating: "\u{1F600}", count: 11)), mapping: nil, held: &held)
        #expect(e.map { $0.text?.utf16.count ?? 0 } == [20, 2])
    }

    /// Cases real-236 and notes-003: "\nbutter\n" went out as one text event,
    /// and Notes took it as one Return and dropped the letters. Line breaks
    /// are Return key presses now, with the text between them as text.
    @Test func lineBreaksInTypedTextAreReturnKeyPresses() throws {
        var held = HeldState()
        let evs = try EventPlanner.plan(.type(text: "\nbutter\n"), mapping: nil, held: &held)
        #expect(evs.map(\.kind) == [.keyDown, .keyUp, .unicode, .keyDown, .keyUp])
        #expect(evs[0].key == "return" && evs[1].key == "return" && evs[3].key == "return" && evs[4].key == "return")
        #expect(evs[2].text == "butter")
        #expect(evs.allSatisfy { $0.text?.contains("\n") != true })
        // CRLF and CR are one Return each; text without a line break is as before.
        let crlf = try EventPlanner.plan(.type(text: "a\r\nb\rc"), mapping: nil, held: &held)
        #expect(crlf.map(\.kind) == [.unicode, .keyDown, .keyUp, .unicode, .keyDown, .keyUp, .unicode])
        #expect(crlf.compactMap(\.text) == ["a", "b", "c"])
        let plain = try EventPlanner.plan(.type(text: "milk"), mapping: nil, held: &held)
        #expect(plain.map(\.kind) == [.unicode] && plain[0].text == "milk")
        // A lone Return, and chunks still split at 20 units around a line break.
        #expect(try EventPlanner.plan(.type(text: "\n"), mapping: nil, held: &held).map(\.kind) == [.keyDown, .keyUp])
        let long = try EventPlanner.plan(.type(text: String(repeating: "a", count: 25) + "\n" + "b"), mapping: nil, held: &held)
        #expect(long.map { $0.text?.count ?? -1 } == [20, 5, -1, -1, 1])
        #expect(held.keys.isEmpty)
    }

    /// Case notes-003: `press cmd+end` left Notes' caret at the top, and the
    /// typed line landed above the title. The mapping to Cmd+Down and Cmd+Up
    /// (applied by the executor in text only); other combinations unchanged.
    @Test func cmdEndAndCmdHomeMapToCmdDownAndCmdUp() throws {
        var held = HeldState()
        // The planner posts what it is given: the executor decides (focus).
        let end = try EventPlanner.plan(.press(keys: ["cmd", "end"]), mapping: nil, held: &held)
        #expect(end.map(\.key) == ["cmd", "end", "end", "cmd"])
        #expect(EventPlanner.macDocumentEnds(["cmd", "end"]) == ["cmd", "down"])
        #expect(EventPlanner.macDocumentEnds(["cmd", "home"]) == ["cmd", "up"])
        #expect(EventPlanner.macDocumentEnds(["end"]) == ["end"])
        #expect(EventPlanner.macDocumentEnds(["cmd", "shift", "end"]) == ["cmd", "shift", "end"])
        #expect(EventPlanner.macDocumentEnds(["ctrl", "end"]) == ["ctrl", "end"])
        #expect(EventPlanner.macDocumentEnds(["cmd", "a"]) == ["cmd", "a"])
        #expect(held.keys.isEmpty)
    }

    @Test func scrollDirection() throws {
        var held = HeldState()
        let m = Mapping(shotW: 100, shotH: 100, display: DisplayGeometry(id: 1, x: 0, y: 0, widthPt: 100, heightPt: 100, scale: 1))
        let evs = try EventPlanner.plan(.scroll(x: 5, y: 5, dx: 0, dy: 120), mapping: m, held: &held)
        #expect(evs[1].dy == -3)
        let small = try EventPlanner.plan(.scroll(x: 5, y: 5, dx: 0, dy: -5), mapping: m, held: &held)
        #expect(small[1].dy == 1)
    }

    /// A page asked for in picture pixels is a page on the screen too: the picture
    /// of a 2560 point wide display is 1280 pixels wide.
    @Test func scrollDistanceIsScaledFromPictureToScreen() throws {
        var held = HeldState()
        let m = Mapping(shotW: 1280, shotH: 720, display: DisplayGeometry(id: 1, x: 0, y: 0, widthPt: 2560, heightPt: 1440, scale: 1))
        let evs = try EventPlanner.plan(.scroll(x: 5, y: 5, dx: -400, dy: 600), mapping: m, held: &held)
        #expect(evs[1].dy == -30)  // 600 px is 1200 points: 30 lines, not 15
        #expect(evs[1].dx == 20)  // 800 points
        let small = try EventPlanner.plan(.scroll(x: 5, y: 5, dx: 0, dy: 5), mapping: m, held: &held)
        #expect(small[1].dy == -1)
        // Half a line rounds as in the Python and Rust planners: 100 points is 2 lines.
        let half = Mapping(shotW: 1024, shotH: 640, display: DisplayGeometry(id: 1, x: 0, y: 0, widthPt: 1280, heightPt: 800, scale: 2))
        let tie = try EventPlanner.plan(.scroll(x: 5, y: 5, dx: 0, dy: 80), mapping: half, held: &held)
        #expect(tie[1].dy == -2)
        // Public #3418: "scroll down" (360 px) on a 1440 x 900 point display moved
        // 360 points; scaled it is 405 points, the 10 lines (400 points) measured.
        let laptop = Mapping(shotW: 1280, shotH: 800, display: DisplayGeometry(id: 1, x: 0, y: 0, widthPt: 1440, heightPt: 900, scale: 2))
        let page = try EventPlanner.plan(.scroll(x: 640, y: 400, dx: 0, dy: 360), mapping: laptop, held: &held)
        #expect(page[1].dy == -10)
        // The same distance Background mode scrolls for this line.
        let bg = laptop.scaleDelta(0, 360)
        #expect(page[1].dy == -Int((bg.1 / Double(EventPlanner.scrollPxPerLine)).rounded(.toNearestOrEven)))
    }
}
