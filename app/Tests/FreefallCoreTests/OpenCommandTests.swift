import Foundation
import Testing
@testable import FreefallCore

/// `open "name"`: the line instant commands send for "open Safari" and
/// "open the Downloads folder" (src/freefall/instant.py).
@Suite struct OpenCommandTests {
    @Test func parses() throws {
        #expect(CommandParser.parse("open \"Safari\"")?.command == .open(target: "Safari"))
        #expect(CommandParser.parse("open \"~/Projects\"")?.command == .open(target: "~/Projects"))
        #expect(CommandParser.parse("open \"\"")?.command == nil)
        #expect(CommandParser.parse("Open the app and click Send") == nil)  // prose
        let c = Command.open(target: "Safari")
        #expect(c.verb == "open" && c.isMutating && c.point == nil)
        var held = HeldState()
        #expect(try EventPlanner.plan(c, mapping: nil, held: &held).isEmpty)  // no input events
    }

    let home = "/Homes/me"
    let folders: Set<String> = ["/Homes/me", "/Homes/me/Downloads", "/Homes/me/Desktop", "/Homes/me/Projects", "/Applications"]
    let apps: [String: [String]] = [
        "/Applications": ["Safari.app", "Visual Studio Code.app", "Notes.txt"],
        "/System/Applications": ["System Settings.app", "Notes.app"],
        "/System/Applications/Utilities": ["Terminal.app"],
    ]

    func resolve(_ name: String) -> OpenTarget? {
        OpenTarget.resolve(name, home: home, isFolder: { folders.contains($0) }, list: { apps[$0] ?? [] })
    }

    @Test func resolvesFoldersAndApps() {
        #expect(resolve("downloads") == .folder(path: "/Homes/me/Downloads"))
        #expect(resolve("Desktop") == .folder(path: "/Homes/me/Desktop"))
        #expect(resolve("home") == .folder(path: "/Homes/me"))
        #expect(resolve("applications") == .folder(path: "/Applications"))
        #expect(resolve("~/Projects") == .folder(path: "/Homes/me/Projects"))
        #expect(resolve("~") == .folder(path: "/Homes/me"))
        #expect(resolve("safari") == .app(path: "/Applications/Safari.app"))
        #expect(resolve("visual studio code") == .app(path: "/Applications/Visual Studio Code.app"))
        #expect(resolve("System Settings") == .app(path: "/System/Applications/System Settings.app"))
        #expect(resolve("terminal.app") == .app(path: "/System/Applications/Utilities/Terminal.app"))
        #expect(resolve("Notes") == .app(path: "/System/Applications/Notes.app"))  // never Notes.txt
    }

    /// Case real-404: open "Music" showed ~/Music in Finder. A name that is
    /// both an app and a home folder opens the app; the folder opens when
    /// the line says "folder" or gives a path. "home" keeps opening the home
    /// folder; Home.app opens with "Home app" or "Home.app".
    @Test func anAppWinsOverAHomeFolderOfTheSameName() {
        let folders = self.folders.union(["/Homes/me/Music"])
        var apps = self.apps
        apps["/System/Applications", default: []] += ["Music.app", "Home.app"]
        func resolve(_ name: String) -> OpenTarget? {
            OpenTarget.resolve(name, home: home, isFolder: { folders.contains($0) }, list: { apps[$0] ?? [] })
        }
        #expect(resolve("Music") == .app(path: "/System/Applications/Music.app"))
        #expect(resolve("music") == .app(path: "/System/Applications/Music.app"))
        #expect(resolve("Home") == .folder(path: "/Homes/me"))
        #expect(resolve("home") == .folder(path: "/Homes/me"))
        #expect(resolve("Home app") == .app(path: "/System/Applications/Home.app"))
        #expect(resolve("Home.app") == .app(path: "/System/Applications/Home.app"))
        #expect(resolve("Music app") == .app(path: "/System/Applications/Music.app"))
        #expect(resolve("Safari app") == .app(path: "/Applications/Safari.app"))
        #expect(resolve("Music folder") == .folder(path: "/Homes/me/Music"))
        #expect(resolve("home folder") == .folder(path: "/Homes/me"))
        #expect(resolve("~/Music") == .folder(path: "/Homes/me/Music"))
        #expect(resolve("~") == .folder(path: "/Homes/me"))
        #expect(resolve("Downloads") == .folder(path: "/Homes/me/Downloads"))  // a folder-only name
        #expect(resolve("Downloads folder") == .folder(path: "/Homes/me/Downloads"))
        // Without the app installed, the name still opens the folder.
        #expect(self.resolve("home") == .folder(path: "/Homes/me"))
    }

    @Test func refusesFilesMissingThingsAndTraversal() {
        #expect(resolve("Nonexistent") == nil)
        #expect(resolve("") == nil)
        #expect(resolve("~/Projects/../../../etc") == nil)  // standardized, not a known folder
        #expect(resolve("/etc/passwd") == nil)  // only plain folders, never files
        #expect(resolve("~/Downloads/../Desktop") == .folder(path: "/Homes/me/Desktop"))
        #expect(resolve("Utilities/Terminal") == nil)  // app names have no slash
        #expect(resolve("~someone") == nil)
    }
}
