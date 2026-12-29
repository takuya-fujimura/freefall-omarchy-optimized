import Foundation
import Testing
@testable import FreefallClient
@testable import FreefallCore

/// The focus report's `chrome` marker (AXSearch.chromeWalk): a browser's own
/// address bar is chrome only when the walk up its parents reaches the window
/// with no AXWebArea on the way. A page cannot put a field outside its web area.
@Suite struct FocusChromeTests {
    @Test func aToolbarFieldThatReachesTheWindowIsChrome() {
        // Chrome's omnibox: text field, group, toolbar, group, window.
        let walk = ["AXGroup", "AXToolbar", "AXGroup", "AXWindow"]
        #expect(AXSearch.chromeWalk(focusRole: "AXTextField", ancestors: walk) == true)
    }

    @Test func aPageFieldUnderAWebAreaIsNotChrome() {
        // A page field named like the address bar sits inside the web area.
        let walk = ["AXGroup", "AXGroup", "AXWebArea", "AXScrollArea", "AXGroup", "AXWindow"]
        #expect(AXSearch.chromeWalk(focusRole: "AXTextField", ancestors: walk) == false)
    }

    @Test func theWebAreaItselfIsNotChrome() {
        #expect(AXSearch.chromeWalk(focusRole: "AXWebArea", ancestors: ["AXScrollArea", "AXWindow"]) == false)
    }

    @Test func aWalkThatStopsBeforeTheWindowTellsNothing() {
        // Too deep for the walk limit, or a parent that would not answer.
        #expect(AXSearch.chromeWalk(focusRole: "AXTextField", ancestors: ["AXGroup", "AXGroup"]) == nil)
        #expect(AXSearch.chromeWalk(focusRole: "AXTextField", ancestors: []) == nil)
    }

    @Test func theStateReportCarriesTheMarker() throws {
        let s = ClientState(held: [], frontmostApp: "Google Chrome", pointerX: 0, pointerY: 0,
                            axFocus: ("AXTextField", "Address and search bar"), focusChrome: true)
        let data = try JSONEncoder().encode(s)
        let obj = try #require(JSONSerialization.jsonObject(with: data) as? [String: Any])
        let focus = try #require(obj["ax_focus"] as? [String: Any])
        #expect(focus["chrome"] as? Bool == true)
        let none = ClientState(held: [], frontmostApp: nil, pointerX: 0, pointerY: 0, axFocus: ("AXTextField", "x"))
        let noneData = try JSONEncoder().encode(none)
        let noneObj = try #require(JSONSerialization.jsonObject(with: noneData) as? [String: Any])
        #expect((noneObj["ax_focus"] as? [String: Any])?["chrome"] == nil)
    }
}
