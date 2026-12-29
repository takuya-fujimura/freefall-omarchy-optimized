import Foundation
import Testing
@testable import FreefallCore

/// 26 Dec, a new user watched on a test Mac (v0.3.2): Freefall was missing
/// from Screen Recording because an Accessibility alert Freefall had put up
/// was still open; they wandered other apps' privacy pages; and after Done
/// nothing said how to start a task (docs/onboarding.md).

@Test func eachPermissionSaysWhatMacOSShowsBeforeTheClick() {
    for p in OnboardingPermission.allCases {
        #expect(!PermissionPrompt.steps(p).isEmpty)
    }
    for p in [OnboardingPermission.accessibility, .screenRecording, .inputMonitoring] {
        let s = PermissionPrompt.steps(p)
        #expect(s.contains(PermissionPrompt.onlyFreefall), "only Freefall's switch, never other apps' rows")
        #expect(s.contains("password") && s.contains("never to Freefall"))
    }
    #expect(PermissionPrompt.steps(.screenRecording).contains("Quit & Reopen"))
    #expect(PermissionPrompt.steps(.microphone).contains("Allow"))
    #expect(PermissionPrompt.notListed.contains("+") && PermissionPrompt.notListed.contains("Show in Finder"))
}

@Test func onlyAGrantMacOSAppliesAtOnceBringsSetupBack() {
    #expect(PermissionPrompt.returnsByItself(.accessibility))
    #expect(PermissionPrompt.returnsByItself(.inputMonitoring))
    #expect(!PermissionPrompt.returnsByItself(.screenRecording), "its Quit & Reopen sheet must stay visible")
    #expect(!PermissionPrompt.returnsByItself(.microphone), "its alert is answered in place")
}

@Test func setupComesBackOnceTheAwaitedSwitchTurnsOn() {
    let off = [false, false, false, false], axOn = [true, false, false, false]
    #expect(PermissionReturn.bringBack(awaiting: .accessibility, before: off, after: axOn, freefallActive: false))
    #expect(!PermissionReturn.bringBack(awaiting: .accessibility, before: off, after: axOn, freefallActive: true),
            "already in front")
    #expect(!PermissionReturn.bringBack(awaiting: .accessibility, before: axOn, after: axOn, freefallActive: false),
            "no change")
    #expect(!PermissionReturn.bringBack(awaiting: nil, before: off, after: axOn, freefallActive: false),
            "the user did not go there from setup")
    #expect(!PermissionReturn.bringBack(awaiting: .inputMonitoring, before: off, after: axOn, freefallActive: false),
            "another switch changed")
    #expect(!PermissionReturn.bringBack(awaiting: .screenRecording, before: off, after: [false, true, false, false],
                                        freefallActive: false))
    #expect(PermissionReturn.bringBack(awaiting: .inputMonitoring, before: [true, true, true, false],
                                       after: [true, true, true, true], freefallActive: false))
    #expect(!PermissionReturn.bringBack(awaiting: .inputMonitoring, before: [true], after: [true], freefallActive: false),
            "short arrays never crash")
}

@MainActor
final class AskLog {
    var events: [String] = []
}

@MainActor @Test func theSystemAlertOpensThePageAndFreefallNeverOpensItToo() async {
    let log = AskLog()
    let opened = await PermissionAsk.ask(alreadyAllowed: false, request: { log.events.append("request") },
                                         wait: { log.events.append("wait") },
                                         alertShown: { true }, alertOpen: { true },
                                         openSettings: { log.events.append("open") })
    #expect(opened == .alertShown)
    #expect(log.events == ["request", "wait"], "no second way in: the alert stays the only one, and is answered")
}

@MainActor @Test func noAlertMeansFreefallOpensThePageItself() async {
    let log = AskLog()
    let opened = await PermissionAsk.ask(alreadyAllowed: false, request: { log.events.append("request") },
                                         wait: {}, alertShown: { false }, openSettings: { log.events.append("open") })
    #expect(opened == .openedPage)
    #expect(log.events == ["request", "open"], "asked once before (no alert): the page opens, and lists Freefall")
}

@MainActor @Test func aLateAlertIsStillTheOnlyWayIn() async {
    // Test Mac log: the Accessibility alert came up after the wait, and Freefall opened the page too.
    let log = AskLog()
    var looks = 0
    let opened = await PermissionAsk.ask(alreadyAllowed: false, request: { log.events.append("request") },
                                         wait: {}, alertShown: { looks += 1; return looks >= 3 }, alertOpen: { true },
                                         poll: { log.events.append("poll") }, openSettings: { log.events.append("open") })
    #expect(opened == .alertShown)
    #expect(!log.events.contains("open"), "the alert came up late: Freefall does not open the page over it")
    #expect(Array(log.events.prefix(3)) == ["request", "poll", "poll"])
}

@MainActor @Test func noAlertAfterTheLateLooksOpensThePage() async {
    let log = AskLog()
    let opened = await PermissionAsk.ask(alreadyAllowed: false, request: { log.events.append("request") },
                                         wait: {}, alertShown: { false },
                                         poll: { log.events.append("poll") }, openSettings: { log.events.append("open") })
    #expect(opened == .openedPage)
    #expect(log.events == ["request"] + Array(repeating: "poll", count: PermissionAsk.alertLatePolls) + ["open"])
}

@MainActor @Test func anAllowedPermissionOpensItsPageWithoutAsking() async {
    let log = AskLog()
    let opened = await PermissionAsk.ask(alreadyAllowed: true, request: { log.events.append("request") },
                                         wait: { log.events.append("wait") }, alertShown: { false },
                                         openSettings: { log.events.append("open") })
    #expect(opened == .openedPage && log.events == ["open"])
}

@MainActor @Test func aCancelledWaitOpensNothing() async {
    let log = AskLog()
    let opened = await PermissionAsk.ask(alreadyAllowed: false, request: { log.events.append("request") },
                                         wait: { throw CancellationError() }, alertShown: { false },
                                         openSettings: { log.events.append("open") })
    #expect(opened == .cancelled && log.events == ["request"])
}

@Test func theFirstTaskLineNamesTheShortcutAndTheButton() {
    let withKey = FirstTask.line(open: "⌥Space", talk: "⌃⌥")
    #expect(withKey.contains("⌥Space") && withKey.contains("Start"))
    #expect(!withKey.contains("\n"), "one line")
    let without = FirstTask.line(open: nil, talk: "⌃⌥")
    #expect(without.contains("Start") && without.contains("menu bar") && without.contains("⌃⌥"))
    #expect(FirstTask.sampleTitle.contains(FirstTask.sample))
}

@Test func theSampleTaskIsAnInstantCommandThatSendsNothing() {
    // Matched before any model call (src/freefall/instant.py `open <app>`),
    // so it runs with the Demo model and no key, through the gate and the mode.
    #expect(FirstTask.sample.hasPrefix("open "))
    let name = FirstTask.sample.dropFirst("open ".count)
    #expect(!name.contains(" and ") && !name.contains(" to ") && !name.contains(","), "one app, nothing typed or sent")
}

@MainActor @Test func anOpenAlertIsBroughtForwardAndNothingIsAskedOverIt() async {
    // macOS drops a Screen Recording request while one of its alerts is open
    // (and on macOS 26 a plain AXIsProcessTrusted() from a new app opens one).
    let log = AskLog()
    let outcome = await PermissionAsk.ask(alreadyAllowed: false,
                                          bringOpenAlertForward: { log.events.append("forward"); return true },
                                          request: { log.events.append("request") }, wait: { log.events.append("wait") },
                                          alertShown: { false }, openSettings: { log.events.append("open") })
    #expect(outcome == .answerOpenAlertFirst)
    #expect(log.events == ["forward"], "no request macOS would drop, and no page opened over the alert")
    #expect(PermissionPrompt.answerOpenAlert.contains("click this button again"))
}

@MainActor @Test func noOpenAlertMeansTheUsualAsk() async {
    let log = AskLog()
    let outcome = await PermissionAsk.ask(alreadyAllowed: false, bringOpenAlertForward: { false },
                                          request: { log.events.append("request") }, wait: {},
                                          alertShown: { true }, alertOpen: { true },
                                          openSettings: { log.events.append("open") })
    #expect(outcome == .alertShown && log.events == ["request"])
}

@Test func theAlertWindowIsFoundByItsOwnerOnly() {
    let alert: [String: Any] = ["kCGWindowOwnerName": "universalAccessAuthWarn", "kCGWindowOwnerPID": NSNumber(value: 4242), "kCGWindowLayer": 0]
    let other: [String: Any] = ["kCGWindowOwnerName": "System Settings", "kCGWindowOwnerPID": NSNumber(value: 77)]
    #expect(PermissionAlertWindow.pid(in: [other, alert]) == 4242)
    #expect(PermissionAlertWindow.pid(in: [other]) == nil)
    #expect(PermissionAlertWindow.pid(in: []) == nil)
    #expect(PermissionAlertWindow.pid(in: [["kCGWindowOwnerName": "universalAccessAuthWarn"]]) == nil, "no pid, nothing to bring forward")
}

@Test func aRefusedFirstTaskNamesThePermissionAndItsOnePage() {
    let screen = FirstTask.fix(for: "screen-recording")
    #expect(screen?.pane == "Privacy_ScreenCapture" && screen?.button == "Open Screen Recording")
    #expect(screen?.line.contains("Screen Recording is off") == true && screen?.line.contains("\n") == false)
    #expect(FirstTask.fix(for: "accessibility")?.pane == "Privacy_Accessibility")
    #expect(FirstTask.fix(for: "microphone")?.pane == "Privacy_Microphone")
    #expect(FirstTask.fix(for: "input-monitoring")?.pane == "Privacy_ListenEvent")
    #expect(FirstTask.fix(for: "something-else") == nil, "only permissions get a page button")
}

@Test func aFreshInstallReadsNoAccessibilityGrantBeforeItAsked() {
    // macOS 26: a plain trust check from an app never asked opens the alert.
    #expect(!AccessibilityCheck.mayRead(asked: false, onboarded: false), "fresh install: nothing read at start")
    #expect(AccessibilityCheck.mayRead(asked: true, onboarded: false), "after its Accessibility button")
    #expect(AccessibilityCheck.mayRead(asked: false, onboarded: true), "an older install keeps reading its grant")
    #expect(AccessibilityCheck.askedKey == "accessibilityAsked")
}

@MainActor @Test func onceTheAlertIsAnsweredTheExactPageOpens() async {
    // The alert's button left System Settings on the page it was on (macOS 26.6).
    let log = AskLog()
    var open = 3
    let outcome = await PermissionAsk.ask(alreadyAllowed: false, request: { log.events.append("request") }, wait: {},
                                          alertShown: { true }, alertOpen: { open -= 1; return open > 0 },
                                          poll: { log.events.append("poll") }, openSettings: { log.events.append("open") })
    #expect(outcome == .alertShown)
    #expect(log.events == ["request", "poll", "poll", "open", "poll"],
            "the page opens only after the alert is gone; not again once System Settings is not in front")
}

@MainActor @Test func theAlertsButtonBringingSystemSettingsForwardOpensTheExactPage() async {
    // The alert window can stay listed after it closes; System Settings in front means it was answered.
    let log = AskLog()
    var polls = 0
    let outcome = await PermissionAsk.ask(alreadyAllowed: false, request: { log.events.append("request") }, wait: {},
                                          alertShown: { true }, alertOpen: { true }, settingsInFront: { polls >= 2 },
                                          poll: { polls += 1; log.events.append("poll") },
                                          openSettings: { log.events.append("open") })
    #expect(outcome == .alertShown)
    #expect(log.events == ["request", "poll", "poll", "poll", "open", "poll", "open", "poll", "open"],
            "one more poll so System Settings opens first, then the page, and again while it stays in front")
    #expect(PermissionAsk.pageReopens == 2)
}

@Test func theFirstTaskResultSaysHowItEnded() {
    let dry = FirstTask.result(title: "open Calculator", state: "done", dryRun: true, note: nil) ?? ""
    #expect(dry.hasPrefix("Done: \u{201C}open Calculator\u{201D} ran as a dry run"))
    #expect(dry.contains("clicked nothing") && dry.contains("Settings > Models"), "says why nothing opened, and the way out")
    #expect(FirstTask.result(title: "open Calculator", state: "done", dryRun: false, note: nil) == "Done: \u{201C}open Calculator\u{201D} finished.")
    #expect(FirstTask.result(title: "open Calculator", state: "stopped", dryRun: false, note: "Stopped by Esc.")
        == "Stopped: \u{201C}open Calculator\u{201D} did not finish. Stopped by Esc.")
    #expect(FirstTask.result(title: " ", state: "stopped", dryRun: true, note: nil) == "Stopped: Your first task did not finish.")
    #expect(FirstTask.result(title: "open Calculator", state: "active", dryRun: true, note: nil) == nil, "only an ended task")
}
