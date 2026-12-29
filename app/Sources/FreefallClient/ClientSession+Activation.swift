import AppKit
import Foundation
import FreefallCore

/// Another app came to the front: the client reports state now, busy or not.
///
/// `publishState` skips its timer ticks while a command runs (`busy`), so
/// during a task `frontmost_app` lagged behind the screen and the brain
/// refused keys on the stale name ("press cmd+l did not run: Finder is in
/// front, not Safari", case real-031). On every
/// `NSWorkspace.didActivateApplicationNotification` the client reads the
/// focus of the app it now reads (the target, else the app in front), tagged
/// with the last command it finished (`after_cmd`) and the app it was read in
/// (`bundle`), and sends a forced report. It is still deduplicated by
/// `lastState`: an activation that changes nothing the report carries sends
/// nothing. The brain's fresh_front and client_focus then trust it by its
/// `after_cmd`, as they trust any report.
extension ClientSession {
    func watchActivations() {
        guard activationObserver == nil else { return }
        activationObserver = NSWorkspace.shared.notificationCenter.addObserver(
            forName: NSWorkspace.didActivateApplicationNotification, object: nil, queue: .main
        ) { [weak self] _ in
            DispatchQueue.main.async { self?.appActivated() }
        }
    }

    func stopWatchingActivations() {
        if let o = activationObserver { NSWorkspace.shared.notificationCenter.removeObserver(o) }
        activationObserver = nil
    }

    /// Main thread. `then` runs once the report went out or was skipped (tests).
    func appActivated(then: @escaping () -> Void = {}) {
        // A click's report still waiting is dropped: this one names the app
        // the click brought forward.
        pointerReportTicket = nil
        reportFocusNow(then: then)
    }

    /// A Drive click or element press that ran: the same report after a
    /// short quiet wait (`pointerQuiet`, 150 ms), its focus read after the
    /// line and tagged with it (`after_cmd`). `publishState` sends the read
    /// it started on the tick before, one line behind, and skips its ticks
    /// while a command runs: the brain then held the next key line up to
    /// 1.2 s for a report naming the click, which aged the batch's next click
    /// past the frame-history limit (a Finder sidebar click refused as stale
    /// right after cmd+c). The wait: a click that brings another app forward
    /// does so up to about 100 ms after it returns, and a report read before
    /// that would name the old app, so keys planned for it would go to the
    /// new one. An activation in the window sends its own report and drops
    /// this one. Nothing for a line that failed or was cancelled meanwhile
    /// (`current`), or in another mode. `then` runs once the report went out
    /// or was dropped (tests).
    func reportAfterPointer(_ command: Command, mode: InputMode, out: ExecOutcome, current: Bool,
                            then: @escaping () -> Void = {}) {
        guard current, Self.reportsFocusAfter(command, mode: mode, ok: out.ok, opened: out.observed["open"]) else {
            then()
            return
        }
        let ticket = UUID()
        pointerReportTicket = ticket
        pointerQuietAfter(pointerQuiet) { [weak self] in
            guard let self, self.pointerReportTicket == ticket else { then(); return }
            self.pointerReportTicket = nil
            self.reportFocusNow(then: then)
        }
    }

    /// The lines whose run sends that report: a click, a double click, an
    /// element press, or an open of a folder or an app (`opened`, the open's
    /// observed kind) that ran, in Drive. After a folder open the brain does
    /// not know the key app until a report names a line at or after it (a
    /// paste after opening a Finder folder waited 1.2 s and was refused). A
    /// link or a draft is handed to a browser or Mail that can take longer
    /// than the quiet window to come forward: a report then would still name
    /// the old app as the key app, so those keep the timer report.
    static func reportsFocusAfter(_ command: Command, mode: InputMode, ok: Bool, opened: String? = nil) -> Bool {
        guard mode == .drive, ok else { return false }
        switch command {
        case .click, .double, .pressElement: return true
        case .open: return opened == "folder" || opened == "app"
        default: return false
        }
    }

    /// A forced report with focus read now in the app it reads, tagged with
    /// the last command it finished. Main thread.
    func reportFocusNow(then: @escaping () -> Void = {}) {
        guard mayTalk else { then(); return }
        guard !privateUnbound, focusReadTrusted() else {
            if privateUnbound { lastFocus = nil }
            publishState(force: true)
            then()
            return
        }
        let app = appForAX(config.targetApp, capturer?.bound)
        let after = lastRanCmd
        let bundle = app?.bundleIdentifier
        let read = readFocusNow, readContainer = readFocusContainer
        focusWork.async { [weak self] in
            let f = read(app)
            let container = readContainer(app)
            DispatchQueue.main.async {
                guard let self else { then(); return }
                self.lastFocus = f
                self.lastFocusAfter = after
                self.lastFocusBundle = bundle
                self.focusGuard.record(container, at: self.clock.now())
                self.publishState(force: true)
                then()
            }
        }
    }
}
