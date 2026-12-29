import AppKit
import Foundation
import Testing
@testable import FreefallClient

/// The real thing, on a Mac where Safari is running and /Applications/Safari.app
/// is a link (macOS 26): the running-list lookup finds that Safari. Skipped
/// elsewhere; it only reads the running list. Uses only what main had, so it
/// also runs there to show the bug.
@Suite struct LinkedBundleLiveTests {
    static let safari = "/Applications/Safari.app"
    static var runningSafari: pid_t? {
        NSWorkspace.shared.runningApplications.first { $0.bundleIdentifier == "com.apple.Safari" }?.processIdentifier
    }
    static var safariIsALink: Bool {
        (try? FileManager.default.destinationOfSymbolicLink(atPath: safari)) != nil
    }

    @Test(.enabled(if: runningSafari != nil && safariIsALink, "needs a running Safari and a linked /Applications/Safari.app"))
    func theRunningSafariIsFoundFromApplications() throws {
        let e = Executor(mode: .background, poster: RecordingPoster())
        let want = try #require(Self.runningSafari)
        let got = e.runningPID(Self.safari)
        print("linked Safari lookup: runningPID(\(Self.safari)) = \(got.map(String.init) ?? "nil"), running Safari pid \(want)")
        #expect(got == want)
    }
}
