import CoreGraphics
import Foundation
import Testing
@testable import FreefallClient
@testable import FreefallCore

/// Instant commands and pointer tolerance on the client. Offline: nothing is
/// opened, posted or captured (`performOpen` is replaced).
@Suite struct InstantClientTests {
    final class Opens { var calls: [(OpenTarget, Bool)] = [] }

    func executor(_ mode: InputMode, target: String? = nil, opens: Opens) -> Executor {
        let e = Executor(mode: mode, targetApp: target)
        e.frontApp = { nil }  // never the test Mac's own front app
        e.resolveOpen = { name in
            switch name.lowercased() {
            case "safari": return .app(path: "/Applications/Safari.app")
            case "fixtureapp": return .app(path: "/tmp/FixtureApp.app")
            case "downloads": return .folder(path: "/Homes/me/Downloads")
            default: return nil
            }
        }
        e.performOpen = { t, activate in
            opens.calls.append((t, activate))
            return nil
        }
        return e
    }

    @Test func onlyAnOpenThatTimedOutMayHaveHappened() {
        for (error, via) in [("open_timeout", "workspace"), ("open_failed", "none")] {
            let e = executor(.drive, opens: Opens())
            e.performOpen = { _, _ in error }
            let out = e.execute(.open(target: "https://example.com"), mapping: nil)
            #expect(!out.ok && out.error == error && out.via == via)
        }
    }

    @Test func webAndDraftUseOnlyTheWorkspace() throws {
        let opens = Opens()
        for (address, kind) in [("https://example.com", "url"), ("http://example.com/a", "url"),
                                ("mailto:a@example.com?subject=Hi%20there", "draft")] {
            let url = try #require(URL(string: address))
            let count = opens.calls.count
            let dry = executor(.dryRun, opens: opens).execute(.open(target: address), mapping: nil)
            #expect(dry.ok && dry.observed["open"] == kind && opens.calls.count == count)
            let guide = executor(.guide, opens: opens).execute(.open(target: address), mapping: nil)
            #expect(!guide.ok && opens.calls.count == count)
            let drive = executor(.drive, opens: opens)
            let result = drive.execute(.open(target: address), mapping: nil)
            #expect(result.ok && opens.calls.count == count + 1 && drive.postedCount == 0)
            #expect(opens.calls.last?.0 == .link(url: url, browser: nil))
            #expect(opens.calls.last?.1 == true)
        }
    }

    /// Drive: a link or a draft names the app it was handed to, so the brain
    /// waits for a report naming that app before keys, never taking the app
    /// still in front for it. Not running (yet): nothing is named.
    @Test func driveLinksNameTheAppTheyWereHandedTo() {
        for (address, handler, name) in [("https://example.com", "/Applications/Browser.app", "Browser"),
                                         ("mailto:a@example.com", "/System/Applications/Mail.app", "Mail")] {
            let e = executor(.drive, opens: Opens())
            e.defaultHandler = { _ in URL(fileURLWithPath: handler) }
            e.runningPID = { $0 == handler ? 5151 : nil }
            e.appName = { $0 == 5151 ? name : nil }
            let out = e.execute(.open(target: address), mapping: nil)
            #expect(out.ok && out.observed["opened_app"] == name)
            e.runningPID = { _ in nil }
            #expect(e.execute(.open(target: address), mapping: nil).observed["opened_app"] == nil)
            let background = executor(.background, opens: Opens())
            background.defaultHandler = { _ in URL(fileURLWithPath: handler) }
            background.runningPID = { $0 == handler ? 5151 : nil }
            background.appName = { _ in name }
            #expect(background.execute(.open(target: address), mapping: nil).observed["opened_app"] == nil)
        }
    }

    @Test func backgroundLinksRouteToTheHandlerWithoutActivatingIt() {
        let opens = Opens()
        let e = executor(.background, opens: opens)
        e.defaultHandler = { _ in URL(fileURLWithPath: "/Applications/Browser.app") }
        e.runningPID = { $0 == "/Applications/Browser.app" ? 4242 : nil }
        #expect(e.execute(.open(target: "https://example.com"), mapping: nil).ok)
        #expect(e.lastPID == 4242 && opens.calls.first?.1 == false)
    }

    @Test func privateLinksRequireTheBoundBrowser() throws {
        let opens = Opens()
        let e = executor(.drive, target: "Test Browser", opens: opens)
        let url = try #require(URL(string: "https://example.com"))
        let command = Command.open(target: url.absoluteString)
        #expect(e.execute(command, mapping: nil).error == "off_target_app")
        let browser = URL(fileURLWithPath: "/Applications/Test Browser.app")
        e.targetBrowser = { browser }
        #expect(e.execute(.open(target: "mailto:a@example.com"), mapping: nil).error == "off_target_app")
        #expect(opens.calls.isEmpty)
        #expect(e.execute(command, mapping: nil).ok)
        #expect(opens.calls.first?.0 == .link(url: url, browser: browser))
    }

    @Test func webLinksOpenInTheBrowserTheTaskOpened() throws {
        let opens = Opens()
        let e = executor(.drive, opens: opens)
        let safari = URL(fileURLWithPath: "/Applications/Safari.app")
        e.isBrowser = { app, _ in app.lastPathComponent == "Safari.app" }
        let page = try #require(URL(string: "https://de.wikipedia.org/wiki/One_Piece"))
        // No browser opened in this task: the default browser.
        #expect(e.execute(.open(target: page.absoluteString), mapping: nil).ok)
        #expect(opens.calls.last?.0 == .link(url: page, browser: nil))
        // open "Safari", then the page: Safari.
        #expect(e.execute(.open(target: "Safari"), mapping: nil).ok)
        #expect(e.execute(.open(target: page.absoluteString), mapping: nil).ok)
        #expect(opens.calls.last?.0 == .link(url: page, browser: safari))
        // Mail links keep their handler.
        let mail = try #require(URL(string: "mailto:a@example.com"))
        #expect(e.execute(.open(target: mail.absoluteString), mapping: nil).ok)
        #expect(opens.calls.last?.0 == .link(url: mail, browser: nil))
        // An app that is no browser, or a new task, gives the default back.
        #expect(e.execute(.open(target: "FixtureApp"), mapping: nil).ok)
        #expect(e.execute(.open(target: page.absoluteString), mapping: nil).ok)
        #expect(opens.calls.last?.0 == .link(url: page, browser: nil))
        #expect(e.execute(.open(target: "Safari"), mapping: nil).ok)
        e.openedApp = nil
        #expect(e.execute(.open(target: page.absoluteString), mapping: nil).ok)
        #expect(opens.calls.last?.0 == .link(url: page, browser: nil))
    }

    /// A live run with Chrome in front: `open` of a YouTube URL went to the
    /// default browser, Safari, and the task went on there. A web link goes
    /// to the browser the task opened, else the browser in front, else the
    /// default browser.
    @Test func webLinksOpenInTheBrowserInFront() throws {
        let opens = Opens()
        let page = try #require(URL(string: "https://www.youtube.com/results?search_query=sourdough"))
        let chrome = URL(fileURLWithPath: "/Applications/Google Chrome.app")
        let safari = URL(fileURLWithPath: "/Applications/Safari.app")
        let finder = URL(fileURLWithPath: "/System/Library/CoreServices/Finder.app")
        for mode in [InputMode.drive, .background] {
            let e = executor(mode, opens: opens)
            e.isBrowser = { app, _ in app == chrome || app == safari }
            e.frontApp = { chrome }
            #expect(e.execute(.open(target: page.absoluteString), mapping: nil).ok)
            #expect(opens.calls.last?.0 == .link(url: page, browser: chrome), "the browser in front")
            e.frontApp = { finder }
            #expect(e.execute(.open(target: page.absoluteString), mapping: nil).ok)
            #expect(opens.calls.last?.0 == .link(url: page, browser: nil), "no browser in front: the default")
            e.frontApp = { nil }
            #expect(e.execute(.open(target: page.absoluteString), mapping: nil).ok)
            #expect(opens.calls.last?.0 == .link(url: page, browser: nil))
            // The browser this task opened still comes first.
            e.frontApp = { chrome }
            #expect(e.execute(.open(target: "Safari"), mapping: nil).ok)
            #expect(e.execute(.open(target: page.absoluteString), mapping: nil).ok)
            #expect(opens.calls.last?.0 == .link(url: page, browser: safari))
            // A mail link keeps its handler.
            e.openedApp = nil
            let mail = try #require(URL(string: "mailto:a@example.com"))
            #expect(e.execute(.open(target: mail.absoluteString), mapping: nil).ok)
            #expect(opens.calls.last?.0 == .link(url: mail, browser: nil))
        }
        // A shared browser (Private mode) is still the only one.
        let shared = executor(.drive, target: "Test Browser", opens: opens)
        let bound = URL(fileURLWithPath: "/Applications/Test Browser.app")
        shared.targetBrowser = { bound }
        shared.frontApp = { chrome }
        shared.isBrowser = { _, _ in true }
        #expect(shared.execute(.open(target: page.absoluteString), mapping: nil).ok)
        #expect(opens.calls.last?.0 == .link(url: page, browser: bound))
    }

    @Test func theOpenedBrowserEndsWithItsTask() {
        let owner = ClientSession.linkBrowserOwner
        // A new task starts without a remembered browser.
        #expect(owner(nil, "1", "active") == ("1", true))
        #expect(owner("1", "1", "active") == ("1", false))
        // Another task ending leaves task 1's browser alone.
        #expect(owner("1", "2", "done") == ("1", false))
        #expect(owner("1", "2", "stopped") == ("1", false))
        // Task 1 ending forgets it, so a later direct link uses the default.
        #expect(owner("1", "1", "done") == (nil, true))
        #expect(owner("1", "1", "stopped") == (nil, true))
        // stopped, then active again with the same id, starts empty.
        #expect(owner(nil, "1", "active") == ("1", true))
        // Queued updates change nothing.
        #expect(owner("1", "2", "queued") == ("1", false))
    }

    /// Public #3366: `open "Safari"`, then `open "<page>"` opened the page in
    /// the default browser. Only the executor's existing API and the real
    /// browser check, so it runs (and fails) on a build without the rule.
    @Test func openSafariThenAPageOpensThePageInSafari() throws {
        let opens = Opens()
        let e = executor(.drive, opens: opens)
        let page = try #require(URL(string: "https://de.wikipedia.org/wiki/One_Piece"))
        #expect(e.execute(.open(target: "Safari"), mapping: nil).ok)
        #expect(e.execute(.open(target: page.absoluteString), mapping: nil).ok)
        #expect(opens.calls.last?.0 == .link(url: page, browser: URL(fileURLWithPath: "/Applications/Safari.app")))
    }

    /// Only a browser opened last takes the link: `open "Notes"`, then a page,
    /// goes to the default browser, also right after Safari.
    @Test func anAppThatIsNoBrowserLeavesLinksWithTheDefault() throws {
        let opens = Opens()
        let e = executor(.drive, opens: opens)
        let resolve = e.resolveOpen
        let notes = URL(fileURLWithPath: "/System/Applications/Notes.app")
        e.resolveOpen = { $0.lowercased() == "notes" ? .app(path: notes.path) : resolve($0) }
        let page = try #require(URL(string: "https://example.com/a"))
        // The real check: Notes opens no web links.
        #expect(!e.isBrowser(notes, page))
        #expect(e.execute(.open(target: "Notes"), mapping: nil).ok)
        #expect(e.execute(.open(target: page.absoluteString), mapping: nil).ok)
        #expect(opens.calls.last?.0 == .link(url: page, browser: nil))
        for last in ["Notes", "Downloads"] {
            #expect(e.execute(.open(target: "Safari"), mapping: nil).ok)
            #expect(e.execute(.open(target: last), mapping: nil).ok)
            #expect(e.execute(.open(target: page.absoluteString), mapping: nil).ok)
            #expect(opens.calls.last?.0 == .link(url: page, browser: nil))
        }
    }

    /// Through the session's task updates: the browser task 1 opened is
    /// forgotten when task 2 starts, when its task ends, and stays for more
    /// updates of the same running task.
    @MainActor @Test func theNextTaskDoesNotInheritTheOpenedBrowser() {
        var cfg = SessionConfig()
        cfg.mode = .drive
        cfg.driveConsent = true
        cfg.captureEnabled = false
        let s = ClientSession(config: cfg)
        let safari = URL(fileURLWithPath: "/Applications/Safari.app")
        func update(_ id: String, _ state: String) {
            s.handle(Envelope(type: EventType.taskUpdated, ts: 0,
                              data: ["task_id": .string(id), "state": .string(state), "title": "open Safari"]))
        }
        func opened() -> URL? { s.work.sync { s.executor.openedApp } }
        func openSafari() { s.work.sync { s.executor.openedApp = safari } }

        update("1", "active")
        openSafari()
        update("1", "active")
        update("2", "queued")
        #expect(opened() == safari)
        update("2", "active")
        #expect(opened() == nil)
        openSafari()
        update("2", "done")
        #expect(opened() == nil)
        update("3", "active")
        openSafari()
        update("3", "stopped")
        #expect(opened() == nil)
        update("3", "active")
        #expect(opened() == nil)
    }

    @Test func invalidLinksNeverReachTheWorkspace() {
        let opens = Opens()
        let e = executor(.drive, opens: opens)
        for address in ["file:///tmp/test", "custom:hello", "ftp://example.com"] {
            #expect(e.execute(.open(target: address), mapping: nil).error == "open_scheme_refused")
        }
        for address in ["https:///missing", "http://user@example.com", "mailto:a@example.com?attach=example",
                        "mailto:a@example.com?subject=x%0Aheader", "https://example.com/%00"] {
            #expect(e.execute(.open(target: address), mapping: nil).error == "open_invalid_url")
        }
        #expect(opens.calls.isEmpty)
    }

    /// Release-lead check (#134): only http, https and mailto reach the
    /// workspace. Anything that names another handler, a file or a script is
    /// refused here too, whatever the brain sent, in every acting mode.
    @Test func mustDenySchemesNeverReachTheWorkspace() {
        let opens = Opens()
        let refused = [
            "file:///Applications/Calculator.app", "FILE:///etc/passwd", "javascript:alert(1)",
            "JavaScript:alert(document.cookie)", "data:text/html,hello", "vbscript:msgbox(1)",
            "ssh://user@example.org", "smb://server/share", "afp://server/share", "vnc://example.org",
            "tel:+15555550100", "facetime:someone@example.org",
            "x-apple.systempreferences:com.apple.preference.security", "itms-apps://apps.apple.com/app/id1",
            "vscode://file/tmp/run.sh", "shortcuts://run-shortcut?name=Anything", "terminal:ls",
        ]
        for mode in [InputMode.drive, .background] {
            let e = executor(mode, opens: opens)
            for address in refused {
                #expect(e.execute(.open(target: address), mapping: nil).error == "open_scheme_refused", "\(address)")
            }
            for address in ["mailto:a@example.org?cc=b@example.org", "mailto:a@example.org,b@example.org",
                            "https://example.org/%E2%80%AEfdp.exe", "https://user:secret@example.org"] {
                #expect(e.execute(.open(target: address), mapping: nil).error == "open_invalid_url", "\(address)")
            }
        }
        #expect(opens.calls.isEmpty)
    }

    @Test func openFollowsTheMode() {
        let opens = Opens()
        // Dry-run resolves and reports, opens nothing.
        var out = executor(.dryRun, opens: opens).execute(.open(target: "Safari"), mapping: nil)
        #expect(out.ok && out.via == "dry-run" && out.observed["open"] == "app" && out.planned.isEmpty)
        #expect(opens.calls.isEmpty)
        // Background opens without bringing it forward; drive brings it forward.
        out = executor(.background, opens: opens).execute(.open(target: "Safari"), mapping: nil)
        #expect(out.ok && out.via == "workspace")
        out = executor(.drive, opens: opens).execute(.open(target: "downloads"), mapping: nil)
        #expect(out.ok && out.observed["open"] == "folder")
        #expect(opens.calls.map(\.1) == [false, true])
        // Not found, in every mode, and no event is ever posted (Guide refuses
        // before it even looks the name up).
        for mode in InputMode.allCases {
            let e = executor(mode, opens: opens)
            let miss = e.execute(.open(target: "Nonexistent"), mapping: nil)
            #expect(!miss.ok && miss.error == (mode == .guide ? Executor.guideRefusal : "open_not_found") && e.postedCount == 0)
        }
        #expect(opens.calls.count == 2)
    }

    /// `activate` on a Background open (an open-only task, docs/PROTOCOL.md):
    /// an app or folder comes forward; a link never does, and the field means
    /// nothing in dry-run or Guide.
    @Test func backgroundActivateBringsOnlyAnAppOrFolderForward() {
        let opens = Opens()
        let e = executor(.background, opens: opens)
        e.defaultHandler = { _ in URL(fileURLWithPath: "/Applications/Browser.app") }
        #expect(e.execute(.open(target: "Safari"), mapping: nil, activate: true).ok)
        #expect(e.execute(.open(target: "downloads"), mapping: nil, activate: true).ok)
        #expect(e.execute(.open(target: "https://example.com"), mapping: nil, activate: true).ok)
        #expect(e.execute(.open(target: "Safari"), mapping: nil).ok)
        #expect(opens.calls.map(\.1) == [true, true, false, false])
        let dry = executor(.dryRun, opens: opens).execute(.open(target: "Safari"), mapping: nil, activate: true)
        let guide = executor(.guide, opens: opens).execute(.open(target: "Safari"), mapping: nil, activate: true)
        #expect(dry.ok && !guide.ok && opens.calls.count == 4)
        // Private mode: off_target_app comes first, so only the shared app can come forward.
        let shared = executor(.background, target: "FixtureApp", opens: opens)
        #expect(shared.execute(.open(target: "Safari"), mapping: nil, activate: true).error == "off_target_app")
        #expect(shared.execute(.open(target: "downloads"), mapping: nil, activate: true).error == "off_target_app")
        #expect(opens.calls.count == 4)
        // The wire field decodes, and is absent by default.
        let wire = #"{"cmd_id":"c_000000000001","line":"open \"Safari\"","mode":"background","activate":true}"#
        let cmd = try? JSONDecoder().decode(WireCommand.self, from: Data(wire.utf8))
        #expect(cmd?.activate == true)
        #expect(WireCommand(cmdID: "c_1", line: "open \"Safari\"").activate == nil)
    }

    /// Background mode stopped on step 1 with `no_target_app`: `open "Safari"`
    /// opened it without bringing it forward, and the next key had nowhere to
    /// go. The app just opened now receives keys and typing.
    @Test func afterABackgroundOpenKeysGoToThatApp() {
        let opens = Opens()
        let e = executor(.background, opens: opens)
        e.runningPID = { $0 == "/Applications/Safari.app" ? 4242 : nil }
        #expect(e.lastPID == nil)
        #expect(e.execute(.open(target: "Safari"), mapping: nil).ok)
        #expect(e.lastPID == 4242 && e.targetPID(at: nil) == 4242)
        // A folder opens in Finder and names no app to type into.
        #expect(e.execute(.open(target: "downloads"), mapping: nil).ok)
        #expect(e.lastPID == 4242)
        // An app not in the running list yet (still launching): keys wait for
        // it and never go to the app used before (see the test below).
        e.runningPID = { _ in nil }
        e.launchWait = 0.1
        #expect(e.execute(.open(target: "Safari"), mapping: nil).ok && e.lastPID == nil)
        #expect(e.launchingPath == "/Applications/Safari.app" && e.targetPID(at: nil) == nil)
        // Dry-run and drive never retarget this way.
        for mode in [InputMode.dryRun, .drive] {
            let other = executor(mode, opens: opens)
            other.runningPID = { _ in 4242 }
            #expect(other.execute(.open(target: "Safari"), mapping: nil).ok && other.lastPID == nil)
        }
    }

    /// Public benchmark: "open calculator and add 2 and 2" typed into Finder.
    /// In Background, `open` launched Calculator without bringing it forward,
    /// and NSWorkspace's running list (updated on the main run loop) did not
    /// show it yet when the open returned, so the `type` that followed went to
    /// the app in front. Now the keys wait for the launched app; if it never
    /// shows up, they are refused, never sent to another app.
    @Test func keysAfterABackgroundLaunchWaitForThatApp() {
        let opens = Opens()
        let poster = RecordingPoster()
        let e = Executor(mode: .background, poster: poster)
        e.preferAX = false
        e.typesIntoSecureField = { false }  // not a password field (the stub pid cannot be read)
        e.resolveOpen = { _ in .app(path: "/System/Applications/Calculator.app") }
        e.performOpen = { t, activate in opens.calls.append((t, activate)); return nil }
        var looks = 0
        e.runningPID = { path in
            looks += 1
            return path == "/System/Applications/Calculator.app" && looks > 3 ? 4343 : nil
        }
        #expect(e.execute(.open(target: "Calculator"), mapping: nil).ok)
        #expect(opens.calls.first?.1 == false)  // Background: not brought forward
        #expect(e.lastPID == nil && e.launchingPath == "/System/Applications/Calculator.app")
        let typed = e.execute(.type(text: "2+2="), mapping: nil)
        #expect(typed.ok && typed.via == "pid-events")
        #expect(!poster.log.isEmpty && poster.log.allSatisfy { $0.1 == .process(4343) })
        #expect(e.lastPID == 4343 && e.launchingPath == nil)

        // Never shows up: nothing is typed anywhere.
        let never = Executor(mode: .background, poster: RecordingPoster())
        never.preferAX = false
        never.launchWait = 0.1
        never.resolveOpen = { _ in .app(path: "/System/Applications/Calculator.app") }
        never.performOpen = { _, _ in nil }
        never.runningPID = { _ in nil }
        #expect(never.execute(.open(target: "Calculator"), mapping: nil).ok)
        let refused = never.execute(.press(keys: ["7"]), mapping: nil)
        #expect(!refused.ok && refused.error == "no_target_app" && never.postedCount == 0)
    }

    /// Demo parity: "take a screenshot of just the board, now paste that under
    /// the poem". `copy X Y W H` puts the picture the brain cut from the frame
    /// on the clipboard; nothing else is posted.
    @Test func copyPutsThePictureOnTheClipboardOnlyWhenActing() {
        let png = Data([0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A, 1, 2, 3])
        #expect(CommandParser.parse("copy 10 20 300 200", width: 1280, height: 800)?.command == .copyRegion(x: 10, y: 20, w: 300, h: 200))
        for bad in ["copy 10 20 4 200", "copy 10 20", "copy 5000 20 300 200"] {
            #expect(CommandParser.parse(bad, width: 1280, height: 800)?.command == nil, "\(bad)")
        }
        let cmd = Command.copyRegion(x: 10, y: 20, w: 300, h: 200)
        #expect(cmd.isMutating && !cmd.isGuideSafe && !cmd.isShow && cmd.point == nil)
        for mode in InputMode.allCases {
            let e = Executor(mode: mode, targetApp: nil)
            var written: [Data] = []
            e.writeClipboard = { written.append($0); return true }
            let out = e.copyPicture(png)
            switch mode {
            case .guide:
                #expect(!out.ok && out.error == Executor.guideRefusal && written.isEmpty)
            case .dryRun:
                #expect(out.ok && out.via == "dry-run" && written.isEmpty)
            case .background, .drive:
                #expect(out.ok && out.via == "clipboard" && written == [png])
            }
            #expect(e.postedCount == 0)
            // No picture, or something that is not a PNG, never touches the clipboard.
            if mode != .guide {
                #expect(e.copyPicture(nil).error == "bad_command: copy came without a picture")
                #expect(e.copyPicture(Data("<html>".utf8)).error == "bad_command: copy came without a picture")
                #expect(e.execute(cmd, mapping: nil).ok == false)
            }
            #expect(written.count <= 1)
        }
        let failing = Executor(mode: .background, targetApp: nil)
        failing.writeClipboard = { _ in false }
        #expect(failing.copyPicture(png).error == "copy_failed")
        // The wire command carries the picture.
        let wire = try? JSONDecoder().decode(WireCommand.self, from: Data(#"{"cmd_id":"c_1","line":"copy 1 2 30 40","image":{"png":"iVBORw0KGgo=","width":30,"height":40}}"#.utf8))
        #expect(wire?.image?.png == "iVBORw0KGgo=" && wire?.image?.width == 30)
    }

    @Test func aTargetAppSessionOpensOnlyItsTarget() {
        let opens = Opens()
        let e = executor(.drive, target: "FixtureApp", opens: opens)
        #expect(e.execute(.open(target: "Safari"), mapping: nil).error == "off_target_app")
        #expect(e.execute(.open(target: "downloads"), mapping: nil).error == "off_target_app")
        #expect(e.execute(.open(target: "FixtureApp"), mapping: nil).ok)
        #expect(opens.calls.count == 1)
    }

    @Test func instantLinesParseOnTheClient() {
        // The lines src/freefall/instant.py sends.
        for line in ["scroll 64 48 0 360", "press control+tab", "press control+shift+tab", "press cmd+=", "press cmd+-",
                     "press cmd+t", "click 20 20", "click 20 20 right", "double 20 20", "type \"hi\"", "open \"Safari\""] {
            #expect(CommandParser.parse(line, width: 128, height: 96)?.command != nil, "\(line)")
        }
        // Dry-run plans the scroll as OS events without posting any.
        let e = Executor(mode: .dryRun)
        let m = Mapping(shotW: 128, shotH: 96, display: DisplayGeometry(id: 1, x: 0, y: 0, widthPt: 128, heightPt: 96, scale: 1))
        let t0 = Date()
        let out = e.execute(CommandParser.parse("scroll 64 48 0 360")!.command!, mapping: m)
        #expect(out.ok && out.planned.contains { $0.kind == .scroll && $0.dy == -9 })
        #expect(Date().timeIntervalSince(t0) < 0.05)
    }

    @Test func takeoverUsesTheToleranceInDriveAndDryRunOnly() {
        var c = SessionConfig()
        #expect(c.pointerTolerance == .standard && c.takeoverTolerance == .standard)
        c.pointerTolerance = .assistive
        for (mode, want) in [(InputMode.drive, PointerTolerance.assistive), (.dryRun, .assistive), (.background, .standard)] {
            c.mode = mode
            #expect(c.takeoverTolerance == want)
        }
        let tap = UserInputTap(clock: SessionClock())
        tap.agentBusy = { true }
        tap.tolerance = .assistive
        #expect(tap.arbiter.minTravel == 48 && tap.arbiter.moveWindow == 0.5)
        tap.tolerance = .standard
        #expect(tap.arbiter.minTravel == 0 && tap.arbiter.moveWindow == 0.25 && tap.arbiter.moveThreshold == 3)
    }

    @Test func tapReadsThePointerLocation() {
        // A synthetic CGEvent, never posted.
        let ev = CGEvent(mouseEventSource: nil, mouseType: .mouseMoved, mouseCursorPosition: CGPoint(x: 120, y: 80), mouseButton: .left)!
        let o = UserInputTap.observe(.mouseMoved, ev, time: 1)
        #expect(o?.kind == .mouseMove && o?.x == 120 && o?.y == 80)
        let key = CGEvent(keyboardEventSource: nil, virtualKey: 0, keyDown: true)!
        #expect(UserInputTap.observe(.keyDown, key, time: 1)?.x == nil)
    }
}
