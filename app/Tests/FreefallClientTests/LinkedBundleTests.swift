import Foundation
import Testing
@testable import FreefallClient
@testable import FreefallCore

/// On macOS 26, /Applications/Safari.app is a link into the Safari cryptex
/// (../System/Cryptexes/App/System/Applications/Safari.app, and
/// /System/Cryptexes/App links on to /System/Volumes/Preboot/Cryptexes/App),
/// while the running Safari reports its bundle at that final target. The
/// running-list lookup compared paths without resolving links, so it never
/// found Safari: Background keys after `open "Safari"` had no app
/// (no_target_app) and Drive named no opened app.
@Suite struct LinkedBundleTests {
    /// The macOS 26 Safari layout in a fresh folder: the link, the link in
    /// its target, and the real bundle. Returns (root, link, real bundle).
    static func safariLayout() throws -> (URL, URL, URL) {
        let fm = FileManager.default
        let root = fm.temporaryDirectory.appendingPathComponent("linked-bundle-\(UUID().uuidString)")
        let preboot = root.appendingPathComponent("System/Volumes/Preboot/Cryptexes/App")
        let real = preboot.appendingPathComponent("System/Applications/Safari.app")
        try fm.createDirectory(at: real, withIntermediateDirectories: true)
        try fm.createDirectory(at: root.appendingPathComponent("System/Cryptexes"), withIntermediateDirectories: true)
        try fm.createSymbolicLink(atPath: root.appendingPathComponent("System/Cryptexes/App").path,
                                  withDestinationPath: "../../System/Volumes/Preboot/Cryptexes/App")
        try fm.createDirectory(at: root.appendingPathComponent("Applications"), withIntermediateDirectories: true)
        let link = root.appendingPathComponent("Applications/Safari.app")
        try fm.createSymbolicLink(atPath: link.path, withDestinationPath: "../System/Cryptexes/App/System/Applications/Safari.app")
        return (root, link, real)
    }

    @Test func aLinkedBundlePathMatchesItsRunningCopy() throws {
        let (root, link, real) = try Self.safariLayout()
        defer { try? FileManager.default.removeItem(at: root) }
        let running: [(bundle: URL?, pid: pid_t)] = [
            (URL(fileURLWithPath: "/System/Library/CoreServices/Finder.app"), 100),
            (nil, 101),
            (real, 4242),
        ]
        #expect(Executor.pid(of: link.path, among: running) == 4242)
        #expect(Executor.pid(of: link.path + "/", among: running) == 4242)
        #expect(Executor.sameBundle(link, real) && Executor.sameBundle(real, link))
        // The plain comparison the lookup used before: never equal.
        #expect(link.standardizedFileURL != real.standardizedFileURL)
    }

    @Test func aNonMatchingAppDoesNotMatch() throws {
        let (root, link, _) = try Self.safariLayout()
        defer { try? FileManager.default.removeItem(at: root) }
        // Another bundle with the same file name, not the link's target.
        let other = root.appendingPathComponent("Elsewhere/Safari.app")
        try FileManager.default.createDirectory(at: other, withIntermediateDirectories: true)
        let notes = root.appendingPathComponent("System/Volumes/Preboot/Cryptexes/App/System/Applications/Notes.app")
        try FileManager.default.createDirectory(at: notes, withIntermediateDirectories: true)
        let running: [(bundle: URL?, pid: pid_t)] = [(other, 7), (notes, 8), (nil, 9)]
        #expect(Executor.pid(of: link.path, among: running) == nil)
        #expect(!Executor.sameBundle(link, other) && !Executor.sameBundle(link, notes))
    }

    /// The path as given wins over one that only matches once links are resolved.
    @Test func theSamePathWinsOverALinkedOne() throws {
        let (root, link, real) = try Self.safariLayout()
        defer { try? FileManager.default.removeItem(at: root) }
        #expect(Executor.pid(of: link.path, among: [(real, 1), (link, 2)]) == 2)
        #expect(Executor.pid(of: real.path, among: [(link, 2), (real, 1)]) == 1)
    }

    /// Two processes share the bundle: a Background `open` sends the next keys
    /// to the one NSWorkspace returned, not the first in the running list.
    @Test func withTwoProcessesTheOpenedOneWins() throws {
        let (root, link, real) = try Self.safariLayout()
        defer { try? FileManager.default.removeItem(at: root) }
        let running: [(bundle: URL?, pid: pid_t)] = [(real, 1111), (real, 2222)]
        func executor(opened: pid_t?) -> Executor {
            let e = Executor(mode: .background, poster: RecordingPoster())
            e.resolveOpen = { _ in .app(path: link.path) }
            e.performOpen = { [unowned e] _, _ in e.openedPID = opened; return nil }
            e.runningPID = { Executor.pid(of: $0, among: running) }
            e.isRunning = { pid in running.contains { $0.pid == pid } }
            e.bundleOf = { pid in running.first { $0.pid == pid }?.bundle }
            return e
        }
        let e = executor(opened: 2222)
        #expect(e.execute(.open(target: "Safari"), mapping: nil).ok)
        #expect(e.lastPID == 2222 && e.launchingPath == nil && e.targetPID(at: nil) == 2222)
        // NSWorkspace named none: the running list's first match.
        let none = executor(opened: nil)
        #expect(none.execute(.open(target: "Safari"), mapping: nil).ok && none.lastPID == 1111)
        // A returned process that is not this app (or has quit) is not used.
        let wrong = executor(opened: 3333)
        #expect(wrong.execute(.open(target: "Safari"), mapping: nil).ok && wrong.lastPID == 1111)
    }

    /// The process NSWorkspace returned for an app that is not in the running
    /// list yet: keys go to it at once, without the launch wait.
    @Test func anOpenedProcessNotListedYetIsUsedAtOnce() throws {
        let (root, link, real) = try Self.safariLayout()
        defer { try? FileManager.default.removeItem(at: root) }
        let e = Executor(mode: .background, poster: RecordingPoster())
        e.resolveOpen = { _ in .app(path: link.path) }
        e.performOpen = { [unowned e] _, _ in e.openedPID = 4242; return nil }
        e.runningPID = { _ in nil }
        e.isRunning = { $0 == 4242 }
        e.bundleOf = { $0 == 4242 ? real : nil }
        #expect(e.execute(.open(target: "Safari"), mapping: nil).ok)
        #expect(e.lastPID == 4242 && e.launchingPath == nil)
    }
}
