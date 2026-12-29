import Foundation
import Testing
@testable import FreefallClient
@testable import FreefallCore

/// Public #3444: the state report's lookup of an app a Background `open` is
/// still launching runs off the main thread, and its answer comes back to
/// the main thread for a later report. Pending counts as not ready.
@MainActor @Suite(.serialized) struct LaunchLookupReportTests {
    typealias T = LaunchWaitReportTests

    /// Waits with the main actor free, so the answer the lookup hands back
    /// to the main queue can land (a run loop spun inside a main-actor test
    /// does not run main-queue blocks). Fails the test if it never does.
    func settle(_ what: String, until done: () -> Bool) async {
        let deadline = Date().addingTimeInterval(3)
        while !done(), Date() < deadline { try? await Task.sleep(nanoseconds: 10_000_000) }
        #expect(done(), "never settled: \(what)")
    }

    /// Once the background lookup finds the app, a later report names it,
    /// still without taking the launch from the key.
    @Test func aReportNamesTheAppOnceTheLookupFindsIt() async {
        let (s, e) = T.session()
        e.runningPID = { $0 == T.path ? 4343 : nil }
        #expect(s.reportedKeysPID() == nil)  // asked; the answer comes back later
        await settle("lookup answered", until: { s.launchLookup != nil })
        #expect(s.reportedKeysPID() == 4343)
        #expect(e.launchingPath == T.path && e.lastPID == nil)
        // The key takes the launch; the answer is dropped with it.
        #expect(e.targetPID(at: nil) == 4343)
        #expect(s.reportedKeysPID() == 4343 && s.launchLookup == nil)
    }

    /// While the lookup has not answered, no app is reported (never the app
    /// in front), and no second lookup starts.
    @Test func aPendingLookupCountsAsNotReady() async {
        let (s, e) = T.session()
        let lookups = T.Lookups()
        let hang = DispatchSemaphore(value: 0)
        e.runningPID = { _ in
            lookups.note()
            _ = hang.wait(timeout: .now() + 5)
            return 4343
        }
        for _ in 0..<3 {
            #expect(s.reportedKeysPID() == nil)
            try? await Task.sleep(nanoseconds: 20_000_000)
        }
        #expect(s.lookingUpLaunch && lookups.calls == 1)
        hang.signal()
        await settle("lookup done", until: { !s.lookingUpLaunch })
        #expect(s.reportedKeysPID() == 4343)
    }

    /// An answer for an app that has quit since is not used.
    @Test func anAnswerForAnAppThatQuitIsNotUsed() async {
        let (s, e) = T.session()
        e.runningPID = { $0 == T.path ? 4343 : nil }
        _ = s.reportedKeysPID()
        await settle("lookup answered", until: { s.launchLookup != nil })
        e.isRunning = { _ in false }
        #expect(s.reportedKeysPID() == nil)
    }
}
