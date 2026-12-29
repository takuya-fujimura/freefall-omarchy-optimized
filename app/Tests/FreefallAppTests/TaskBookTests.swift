import Foundation
import FreefallClient
import FreefallCore
import Testing
@testable import FreefallApp

private func step(_ id: String, _ line: String) -> Step {
    Step(id: id, line: line, text: line, status: .done)
}

@Test func aRestartedBrainStartsANewRecordForTheSameTaskID() {
    var tasks: [TaskRecord] = []
    let first = Date(timeIntervalSince1970: 1000)
    TaskBook.update(TaskUpdated(taskID: "1", state: "active", title: "open Google Chrome"), session: "s_a", mode: "background", in: &tasks, now: first)
    TaskBook.record(step("c_000000000001", "press cmd+space"), session: "s_a", in: &tasks)
    TaskBook.update(TaskUpdated(taskID: "1", state: "done", title: "open Google Chrome"), session: "s_a", mode: "background", in: &tasks, now: first.addingTimeInterval(5))

    // The brain restarts: task "1" and command c_000000000001 again.
    let second = Date(timeIntervalSince1970: 2000)
    TaskBook.update(TaskUpdated(taskID: "1", state: "active", title: "search YouTube"), session: "s_b", mode: "drive", in: &tasks, now: second)
    TaskBook.record(step("c_000000000001", "click 10 10"), session: "s_b", in: &tasks)
    TaskBook.update(TaskUpdated(taskID: "1", state: "done", title: "search YouTube"), session: "s_b", mode: "drive", in: &tasks, now: second.addingTimeInterval(3))

    #expect(tasks.count == 2)
    let new = tasks[0], old = tasks[1]
    #expect(new.id != old.id)
    #expect(new.title == "search YouTube" && new.mode == "drive" && new.started == second)
    #expect(new.ended == second.addingTimeInterval(3))
    #expect(new.steps.map(\.line) == ["click 10 10"])
    #expect(old.title == "open Google Chrome" && old.mode == "background" && old.started == first)
    #expect(old.ended == first.addingTimeInterval(5))
    #expect(old.steps.map(\.line) == ["press cmd+space"])
}

@Test func stepsAndClocksIgnoreStaleRecordsFromHistory() {
    // An older record (raw task id, no run) left "active" when the app quit.
    var tasks = [TaskRecord(id: "1", title: "old", state: "active", started: Date(timeIntervalSince1970: 0), mode: "background",
                            steps: [step("c_000000000001", "press cmd+space")])]
    TaskBook.record(step("c_000000000001", "type x"), session: "s_b", in: &tasks)
    #expect(tasks[0].steps.map(\.line) == ["press cmd+space"])
    #expect(TaskBook.stepIndex(cmd: "c_000000000001", session: "s_b", in: tasks) == nil)

    TaskBook.update(TaskUpdated(taskID: "1", state: "active", title: "new"), session: "s_b", mode: "drive", in: &tasks)
    TaskBook.record(step("c_000000000001", "type x"), session: "s_b", in: &tasks)
    #expect(tasks.count == 2)
    #expect(tasks[0].steps.map(\.line) == ["type x"])
    #expect(tasks[1].steps.map(\.line) == ["press cmd+space"])
    #expect(TaskBook.stepIndex(cmd: "c_000000000001", session: "s_b", in: tasks)! == (0, 0))
}

@Test func olderHistoryFilesStillLoad() throws {
    let json = """
    [{"id":"2","title":"open Google Chrome","state":"done","started":700000000,"ended":700000010,"mode":"background","notes":[],
      "steps":[{"id":"c_000000000001","line":"press cmd+space","text":"Pressed cmd+space","status":"done","ok":true,"via":"pid-events"}]}]
    """
    let tasks = try JSONDecoder().decode([TaskRecord].self, from: Data(json.utf8))
    #expect(tasks.count == 1 && tasks[0].id == "2" && tasks[0].run == nil && tasks[0].steps.count == 1)
}

@Test func taskHistoryRetainsOnlyNewestFinishedRunsWithoutDroppingPendingRuns() {
    let start = Date(timeIntervalSince1970: 1000)
    var tasks = (1...200).map { number in
        TaskRecord(id: String(number), title: "Finished", state: "done", started: start, ended: start, mode: "guide")
    }
    tasks += [
        TaskRecord(id: "active", run: "test/active", title: "Active", state: "active", started: start, mode: "guide"),
        TaskRecord(id: "queued", run: "test/queued", title: "Queued", state: "queued", started: start, mode: "guide"),
    ]
    TaskBook.update(TaskUpdated(taskID: "new", state: "done", title: "New"), session: "test", mode: "guide", in: &tasks, now: start)
    #expect(tasks.count == 202)
    #expect(tasks.first?.title == "New")
    #expect(!tasks.contains { $0.id == "200" })
    #expect(tasks.suffix(2).map(\.id) == ["active", "queued"])

    TaskBook.update(TaskUpdated(taskID: "active", state: "done", title: "Active"), session: "test", mode: "guide", in: &tasks, now: start)
    #expect(tasks.count == 201)
    #expect(tasks.last?.id == "queued")
}

@Test func anUnfinishedRecordOfAnEarlierSessionCountsTowardTheHistoryLimit() {
    let start = Date(timeIntervalSince1970: 1000)
    // The app quit mid-task last time: that record stays "active" for good.
    let stale = TaskRecord(id: "stale", run: "old/1", title: "Interrupted", state: "active", started: start, mode: "guide")
    var tasks = [stale] + (1...199).map { number in
        TaskRecord(id: String(number), title: "Finished", state: "done", started: start, ended: start, mode: "guide")
    }
    TaskBook.update(TaskUpdated(taskID: "a", state: "done", title: "A"), session: "new", mode: "guide", in: &tasks, now: start)
    #expect(tasks.count == 200 && tasks.contains { $0.id == "stale" })
    TaskBook.update(TaskUpdated(taskID: "b", state: "active", title: "B"), session: "new", mode: "guide", in: &tasks, now: start)
    #expect(tasks.count == 201)  // this session's active run is outside the limit
    TaskBook.update(TaskUpdated(taskID: "c", state: "done", title: "C"), session: "new", mode: "guide", in: &tasks, now: start)
    #expect(tasks.count == 201 && tasks.contains { $0.title == "B" })
    #expect(!tasks.contains { $0.id == "199" })
    for n in 0..<200 {
        TaskBook.update(TaskUpdated(taskID: "d\(n)", state: "done", title: "D"), session: "new", mode: "guide", in: &tasks, now: start)
    }
    #expect(!tasks.contains { $0.id == "stale" })
    #expect(tasks.contains { $0.title == "B" && $0.state == "active" })
}

@Test func historyFileKeepsTypedTextOnlyAsItsLength() throws {
    // A password, a card number and plain text, typed by line and by element:
    // the saved bytes hold none of them, only their lengths.
    let values = ["hunter2-Secret", "4111 1111 1111 1111", "lunch at noon"]
    var steps = [Step(id: "c_1", line: "type \"\(values[0])\"", text: Step.words(for: "type \"\(values[0])\""), status: .done)]
    steps.append(Step(id: "c_2", line: "type #4 \"\(values[1])\"", text: Step.words(for: "type #4 \"\(values[1])\""), status: .done))
    steps.append(Step(id: "c_3", line: "type \"\(values[2])\"", text: Step.words(for: "type \"\(values[2])\""), status: .done))
    steps.append(step("c_4", "click 10 10"))
    #expect(steps[0].text.contains(values[0]))  // on screen while the app runs
    // The brain's notes arrive as written (a done summary quoting the password).
    let record = TaskRecord(id: "r", run: "s/1", title: "sign in", state: "done", started: Date(timeIntervalSince1970: 0),
                            mode: "background", notes: ["signed in with \(values[0])"], steps: steps)
    // The instant `type hello world`: the request is itself the typed value.
    let instant = TaskRecord(id: "i", run: "s/2", title: "type hello world", state: "done", started: Date(timeIntervalSince1970: 0),
                             mode: "background", notes: ["instant: type \"hello world\""],
                             steps: [Step(id: "c_5", line: "type \"hello world\"", text: "Typed \"hello world\"", status: .done)])
    let data = try #require(HistoryStore.encoded([record, instant], session: "s"))
    let saved = String(decoding: data, as: UTF8.self)
    for v in values + ["hello world"] { #expect(!saved.contains(v)) }
    let back = try JSONDecoder().decode([TaskRecord].self, from: data)
    #expect(back[0].steps.map(\.line) == ["type [typed 14 chars]", "type #4 [typed 19 chars]", "type [typed 13 chars]", "click 10 10"])
    #expect(back[0].steps.map(\.text).prefix(3) == ["Typed 14 chars", "Typed 19 chars", "Typed 13 chars"])
    #expect(back[0].notes == ["signed in with [typed 14 chars]"])
    #expect(back[0].title == "sign in" && !back[0].titleIsRedacted)
    #expect(back[1].title == "type [typed 11 chars]" && back[1].titleIsRedacted)  // Replay is off for it
}

@Test func aTitleThatOnlyMentionsATypedValueStaysAsAsked() throws {
    // The request is not itself typing: kept whole, so Replay runs it again.
    let title = "email Priya: lunch with Priya at noon is confirmed"
    let record = TaskRecord(id: "r", run: "s/1", title: title, state: "done", started: Date(timeIntervalSince1970: 0),
                            mode: "background", steps: [Step(id: "c_1", line: "type \"lunch with Priya at noon\"", text: "", status: .done)])
    let back = try JSONDecoder().decode([TaskRecord].self, from: try #require(HistoryStore.encoded([record], session: "s")))
    #expect(back[0].title == title && !back[0].titleIsRedacted)
}

/// Public #2980 (3fb1d12): the parser takes `type:"text"`, so nothing may split
/// the verb off at a space; a refused type keeps no text in history.json, even
/// when the client's reason quotes it.
@Test(arguments: ["type:\"hunter2\"", "type\"hunter2\"", "type: hunter2", "type:\"hunter2 again\"", "type #4 \"hunter2\""])
func aRefusedTypeNeverKeepsItsTextHoweverItIsWritten(line: String) {
    for via in ["none", "pid-events"] {
        for error in ["target_not_front", "type_mismatch: the field reads hunter2"] {
            let text = Step.words(for: line, ok: false, error: error, via: via)
            let step = Step(id: "c", line: line, text: text, status: .failed, ok: false, via: via, error: error)
            #expect(text.hasPrefix(via == "none" ? "Not sent" : "Failed"))
            let kept = step.persisted
            #expect(!kept.text.contains("hunter2") && !kept.line.contains("hunter2") && !(kept.error ?? "").contains("hunter2"))
            #expect(kept.text == (via == "none" ? "Not sent: " : "Failed: ") + Step.reason(Step.code(error) ?? ""))
            #expect(kept.persisted == kept)  // saved again after a restart: the same words
        }
    }
}

/// The whole path: the outcome the client reports, the step on screen, the
/// saved file and what a restart shows from it (public #2980, 2ceb5ed).
@MainActor @Test func aRefusedStepStaysRefusedInHistoryAfterARestart() throws {
    let suite = "ai.freefall.app.refused-step-tests"
    let store = UserDefaults(suiteName: suite)!
    store.removePersistentDomain(forName: suite)
    let s = AppState(store: store)
    s.brainSession = "s"
    s.tasks = [TaskRecord(id: "r", run: "s/1", title: "sign in", state: "active", started: Date(timeIntervalSince1970: 0), mode: "drive")]
    let cases: [(line: String, out: ExecOutcome, text: String)] = [
        ("click 49 111 left", ExecOutcome(ok: false, error: "off_target_window", via: "none"), "Not sent: off target window"),
        ("type \"hunter2-Secret\"", ExecOutcome(ok: false, error: "target_not_front", via: "none"), "Not sent: target not front"),
        ("type #4 \"hunter2-Secret\"", ExecOutcome(ok: false, error: "off_target_element", via: "hid-events"), "Failed: off target element"),
        ("type \"hello\"", ExecOutcome(ok: true, via: "pid-events"), "Typed 5 chars"),
    ]
    for (i, c) in cases.enumerated() { s.commandDone(WireCommand(cmdID: "c_\(i)", line: c.line), c.out) }
    #expect(s.tasks[0].steps.map(\.text).prefix(3) == ["Not sent: off target window", "Not sent: target not front", "Failed: off target element"])
    var data = try #require(HistoryStore.encoded(s.tasks, session: "s"))
    for _ in 0..<2 {  // saved again after a restart: the words stay
        #expect(!String(decoding: data, as: UTF8.self).contains("hunter2"))
        let back = try JSONDecoder().decode([TaskRecord].self, from: data)
        #expect(back[0].steps.map(\.text) == cases.map(\.text))
        data = try #require(HistoryStore.encoded(back, session: "s"))
    }
}

private func typingRecord(title: String, notes: [String], lines: [String]) -> TaskRecord {
    TaskRecord(id: "r", run: "s/1", title: title, state: "done", started: Date(timeIntervalSince1970: 0),
               mode: "background", notes: notes, steps: lines.enumerated().map { index, line in
                   Step(id: "c_\(index)", line: line, text: Step.words(for: line), status: .done)
               })
}

private func roundTrip(_ record: TaskRecord) throws -> TaskRecord {
    let data = try #require(HistoryStore.encoded([record], session: "s"))
    let history = try JSONDecoder().decode([TaskRecord].self, from: data)
    return try #require(history.first)
}

@Test func resavingHistoryKeepsRedactedStepsAndTheirMetadata() throws {
    var record = typingRecord(title: "type hunter2", notes: ["hunter2", "the string [typed 7 chars]"],
                              lines: [#"type "hunter2""#, #"type #3 "x""#, "click 10 10"])
    record.steps[0].see = 42
    record.steps[1].status = .failed
    let saved = try roundTrip(record)
    #expect(saved.steps.map(\.line) == ["type [typed 7 chars]", "type #3 [typed 1 char]", "click 10 10"])
    #expect(saved.steps.map(\.text) == ["Typed 7 chars", "Typed 1 char", "Clicked"])
    #expect(saved.steps[0].see == 42 && saved.steps[1].status == .failed)
    #expect(saved.notes == ["[typed 7 chars]", "the string [typed 7 chars]"])
    var reloaded = saved
    for _ in 0..<3 {
        reloaded = try roundTrip(reloaded)
        #expect(reloaded == saved)
    }
}

@Test func kindedRedactedMarkersStayStable() throws {
    var record = typingRecord(title: "ask", notes: [], lines: [
        "type [typed 7 chars: text]", "type #3 [typed 1 char: password]",
    ])
    record.steps[0].text = "Typed 7 chars"
    record.steps[1].text = "Typed 1 char"
    #expect(try roundTrip(record) == record)
}

@Test func alreadyRedactedTypingStepsStayIntactBesideALiveTypedValue() throws {
    var record = typingRecord(title: "ask", notes: [], lines: [
        "type [typed 7 chars: password]", #"type(#0 "password")"#,
    ])
    record.steps[0].text = "Typed 7 chars"
    let saved = try roundTrip(record)
    #expect(saved.steps.map(\.line) == ["type [typed 7 chars: password]", "type #0 [typed 8 chars]"])
    #expect(saved.steps.map(\.text) == ["Typed 7 chars", "Typed 8 chars"])
    var reloaded = saved
    for _ in 0..<3 {
        reloaded = try roundTrip(reloaded)
        #expect(reloaded == saved)
    }
}

@Test func markerLookalikesWithMismatchedTextOrNonASCIIDigitsAreLive() throws {
    var record = typingRecord(title: "ask", notes: [], lines: [
        "type [typed 7 chars]", "type [typed 1 chars]", "type [typed ١٢٣٤٥٦ chars]",
    ])
    record.steps[0].text = "Typed 8 chars"
    record.steps[1].text = "Typed 1 chars"
    record.steps[2].text = "Typed ١٢٣٤٥٦ chars"
    let saved = try roundTrip(record)
    #expect(saved.steps.map(\.line) == ["type [typed 15 chars]", "type [typed 15 chars]", "type [typed 20 chars]"])
}

@Test(arguments: ["[typed 123456 chars]", "١٢٣٤٥٦", "123456 chars", "12 "])
func notesAndInstantTitlesScrubLiveValuesThatLookLikeMarkersOrEndInSpace(value: String) throws {
    let marker = "[typed \(value.unicodeScalars.count) chars]"
    let record = typingRecord(title: "type \"\(value)\"", notes: ["used \(value)", "[typed \(value) chars]"],
                              lines: ["type \"\(value)\""])
    let saved = try roundTrip(record)
    #expect(saved.steps.first?.line == "type \(marker)")
    #expect(saved.title == "type \(marker)")
    #expect(saved.notes == ["used \(marker)", "[typed \(marker) chars]"])
}

@Test func notesScrubALiveValueInsideAMarker() throws {
    let record = typingRecord(title: "ask", notes: ["[typed 123456 chars]"], lines: [#"type "123456 chars""#])
    #expect(try roundTrip(record).notes == ["[typed [typed 12 chars]]"])
}

@Test func notesScrubOnlyOriginalTextLongestFirst() throws {
    let record = typingRecord(title: "ask", notes: ["secret hunter2 x123456y"], lines: [
        #"type "secret""#, #"type "hunter""#, #"type "hunter2""#, #"type "123456""#, #"type "6 chars""#,
    ])
    let saved = try roundTrip(record)
    #expect(saved.notes == ["[typed 6 chars] [typed 7 chars] x[typed 6 chars]y"])
}

@Test func notesScrubCanonicalEquivalentsAndPreserveSurroundingScalars() throws {
    let record = typingRecord(title: "ask", notes: ["K123456 / cafe\u{0301}1\u{0301}", "a\u{0315}\u{0300}z"],
                              lines: [#"type "K123456""#, #"type "café1""#, "type \"a\u{0300}\u{0315}z\""])
    let saved = try roundTrip(record)
    #expect(saved.notes == ["[typed 7 chars] / [typed 5 chars]\u{0301}", "[typed 4 chars]"])
}

@Test(arguments: [
    ("type\u{200B}#0 \"hunter2\"", "hunter2", "type #0"),
    ("\u{FEFF}TyPe #0\"hunter2\"", "hunter2", "type #0"),
    ("type #0\"hunter2\"", "hunter2", "type #0"),
    ("type #0 \"hunter2\"", "hunter2", "type #0"),
    ("type #100001\"hunter2\"", "hunter2", "type #100001"),
    ("type #0 : \"hunter2\"", "hunter2", "type #0"),
    ("type #0 \"hunter2\"  ", "hunter2", "type #0"),
    ("type #0 \"\u{0301}hunter2\"", "\u{0301}hunter2", "type #0"),
    ("TYPE \"secret", "secret", "type"),
    ("type \"secret", "\"secret", "type"),
    ("type!hunter2", "!hunter2", "type"),
    ("type[typed 123456 chars]", "[typed 123456 chars]", "type"),
    ("`write \"hunter2\"`", "hunter2", "type"),
    (#"- `type "hunter2"`"#, "hunter2", "type"),
    (#"* `write "hunter2"`"#, "hunter2", "type"),
    (#"1. `type "hunter2"`"#, "hunter2", "type"),
    (#"> `type #0 "hunter2"`"#, "hunter2", "type #0"),
    (#"type(#0 "hunter2")"#, "hunter2", "type #0"),
    (#"type(#0, "hunter2")"#, "hunter2", "type #0"),
    (#"type("hunter2")"#, "hunter2", "type"),
    (#"write(#0 "hunter2");"#, "hunter2", "type #0"),
    (#"- `type(#0 "hunter2")`"#, "hunter2", "type #0"),
    (#"type #0 "a\"b""#, #"a"b"#, "type #0"),
    (#"type #0 C:\temp\new"#, #"C:\temp\new"#, "type #0"),
    ("TYPE(#0 \"line1\nline2\")", "line1\nline2", "type #0"),
])
func historyRedactsAcceptedAndRejectedTypingLines(line: String, value: String, prefix: String) throws {
    let record = typingRecord(title: "ask", notes: ["used \(value)"], lines: [line])
    let saved = try roundTrip(record)
    let count = value.unicodeScalars.count
    #expect(saved.steps.first?.line == "\(prefix) [typed \(count) chars]")
    #expect(saved.steps.first?.text == "Typed \(count) chars")
    #expect(saved.notes == ["used [typed \(count) chars]"])
}

@Test func bulletAndBacktickTypingLinesScrubNotesStepsAndTitle() throws {
    let record = typingRecord(title: "type hunter2", notes: ["used hunter2"], lines: [
        #"- `type "hunter2"`"#, #"done "set hunter2""#, #"say "hunter2""#,
    ])
    let saved = try roundTrip(record)
    #expect(saved.steps.map(\.line) == ["type [typed 7 chars]", "done \"set [typed 7 chars]\"", "say \"[typed 7 chars]\""])
    #expect(saved.steps.map(\.text) == ["Typed 7 chars", "set [typed 7 chars]", "Said \"[typed 7 chars]\""])
    #expect(saved.notes == ["used [typed 7 chars]"])
    #expect(saved.title == "type [typed 7 chars]")
    var reloaded = saved
    for _ in 0..<2 {
        reloaded = try roundTrip(reloaded)
        #expect(reloaded == saved)
    }
}

@Test func callStyleTypingLinesScrubNotesStepsAndTitle() throws {
    let record = typingRecord(title: "type hunter2", notes: ["used hunter2"], lines: [
        #"type(#0 "hunter2")"#, #"done "set hunter2""#, #"say "hunter2""#,
    ])
    let saved = try roundTrip(record)
    #expect(saved.steps.map(\.line) == ["type #0 [typed 7 chars]", "done \"set [typed 7 chars]\"", "say \"[typed 7 chars]\""])
    #expect(saved.steps.map(\.text) == ["Typed 7 chars", "set [typed 7 chars]", "Said \"[typed 7 chars]\""])
    #expect(saved.notes == ["used [typed 7 chars]"])
    #expect(saved.title == "type [typed 7 chars]")
    var reloaded = saved
    for _ in 0..<2 {
        reloaded = try roundTrip(reloaded)
        #expect(reloaded == saved)
    }
}

@Test func rejectedTypingPayloadsUnescapeQuotesAndEscapes() throws {
    let cases: [(String, String)] = [
        (#"type #0 "a\"b""#, #"a"b"#),
        (#"type #0 "a\'b""#, "a'b"),
        (#"type #0 "a\\b""#, #"a\b"#),
        (#"type #0 "a\nb""#, "a\nb"),
        (#"type #0 "a\tb""#, "a\tb"),
    ]
    for (line, value) in cases {
        let record = typingRecord(title: "ask", notes: ["used \(value)"], lines: [line])
        let saved = try roundTrip(record)
        let count = value.unicodeScalars.count
        #expect(saved.steps.first?.line == "type #0 [typed \(count) chars]")
        #expect(saved.steps.first?.text == "Typed \(count) chars")
        #expect(saved.notes == ["used [typed \(count) chars]"])
    }
}

@Test func escapedTypedValuesAreScrubbedFromOtherStepsNotesAndCopyLog() throws {
    let record = typingRecord(title: "ask", notes: [#"used hunter\"2"#, #"used hunter"2"#], lines: [
        #"type(#0 "hunter\"2")"#, #"say "hunter\"2""#,
    ])
    let saved = try roundTrip(record)
    #expect(saved.steps.map(\.line) == ["type #0 [typed 8 chars]", "say \"[typed 8 chars]\""])
    #expect(saved.steps.map(\.text) == ["Typed 8 chars", "Said \"[typed 8 chars]\""])
    #expect(saved.notes == ["used [typed 8 chars]", "used [typed 8 chars]"])
    let log = HistoryView.copyLog(record)
    #expect(!log.contains("hunter"))
    #expect(!saved.steps.contains { $0.line.contains("hunter") || $0.text.contains("hunter") })
    #expect(!saved.notes.contains { $0.contains("hunter") })
}

@Test func doubleQuotedEscapedBackslashesScrubApostrophesAcrossHistoryAndCopyLog() throws {
    let record = typingRecord(title: "ask", notes: [#"Typed O'Brien\\docs"#, "Typed O'Brien\\docs"], lines: [
        #"type(#0 "O'Brien\\docs")"#, #"say "O'Brien\\docs""#,
    ])
    let saved = try roundTrip(record)
    #expect(saved.steps.map(\.line) == ["type #0 [typed 12 chars]", "say \"[typed 12 chars]\""])
    #expect(saved.steps.map(\.text) == ["Typed 12 chars", "Said \"[typed 12 chars]\""])
    #expect(saved.notes == ["Typed [typed 12 chars]", "Typed [typed 12 chars]"])
    let log = HistoryView.copyLog(record)
    #expect(!log.contains("O'Brien") && !log.contains("docs"))
    #expect(log == "type #0 [typed 12 chars]\t0.00 s\nsay \"[typed 12 chars]\"\t0.00 s")
    #expect(!saved.steps.contains { $0.line.contains("O'Brien") || $0.line.contains("docs") })
    #expect(!saved.steps.contains { $0.text.contains("O'Brien") || $0.text.contains("docs") })
    #expect(!saved.notes.contains { $0.contains("O'Brien") || $0.contains("docs") })
}

@Test func singleQuotedEscapedBackslashesScrubDoubleQuotesInTypedValue() throws {
    let record = typingRecord(title: "ask", notes: [#"Used say "hi"\\x"#], lines: [
        #"type #0 "say \"hi\"\\x""#, #"say 'say "hi"\\x'"#,
    ])
    let saved = try roundTrip(record)
    #expect(saved.steps.map(\.line) == ["type #0 [typed 10 chars]", "say '[typed 10 chars]'"])
    #expect(saved.steps.map(\.text) == ["Typed 10 chars", "Said \"[typed 10 chars]\""])
    #expect(saved.notes == ["Used [typed 10 chars]"])
    let log = HistoryView.copyLog(record)
    #expect(!log.contains("hi") && !log.contains("\\x"))
    #expect(!saved.steps.contains { $0.line.contains("hi") || $0.line.contains("\\x") })
    #expect(!saved.steps.contains { $0.text.contains("hi") || $0.text.contains("\\x") })
    #expect(!saved.notes.contains { $0.contains("hi") || $0.contains("\\x") })
}

@Test func copyLogScrubsBulletAndCallStyleTypedValues() {
    var task = typingRecord(title: "Fill", notes: [], lines: [
        #"- `type "hunter2"`"#, #"type(#0 "hunter2")"#, #"done "typed hunter2""#,
    ])
    for i in task.steps.indices { task.steps[i].act = 1000 }
    let log = HistoryView.copyLog(task)
    #expect(!log.contains("hunter2"))
    #expect(log == [
        "type [typed 7 chars]\t1.00 s",
        "type #0 [typed 7 chars]\t1.00 s",
        "done \"typed [typed 7 chars]\"\t1.00 s",
    ].joined(separator: "\n"))
}

@Test func rejectedNonTypingLinesStayUnchanged() throws {
    let lines = ["typedef \"hunter2\"", "typewriter \"hunter2\"", "type_name \"hunter2\"", "type123",
                 "click 10 10", "scroll 10 10 0 1", "say \"type this\"", "done \"typed ok\"",
                 "Write-up pending", "- `click 10 10`", "click(10, 20)"]
    let record = typingRecord(title: "ask", notes: ["used hunter2"], lines: lines)
    #expect(try roundTrip(record) == record)
}

@Test(arguments: [
    ("type\t hunter2", #"type "hunter2""#, "type [typed 7 chars]"),
    ("type  hunter2", #"type "hunter2""#, "type [typed 7 chars]"),
    ("type  hunter2", #"type " hunter2""#, "type [typed 8 chars]"),
    ("type #0 hunter2", #"type #0 "hunter2""#, "type #0 [typed 7 chars]"),
    ("type #0  hunter2", #"type #0 " hunter2""#, "type #0 [typed 8 chars]"),
    ("type #0 hunter2", "type \"#0 hunter2\"", "type [typed 10 chars]"),
    ("Write\t hunter2", #"type "hunter2""#, "Write [typed 7 chars]"),
    (#"type "hunter2\n123""#, #"type "hunter2\\n123""#, "type [typed 12 chars]"),
    ("type \"\u{0301}hunter2\"", "type \"\u{0301}hunter2\"", "type [typed 10 chars]"),
    ("type \u{2060}hunter2", "type \"\u{2060}hunter2\"", "type [typed 8 chars]"),
    ("type hunter2\u{200B}", #"type "hunter2""#, "type [typed 7 chars]"),
])
func instantTitleRedactsOnceAMatchingStepArrives(title: String, line: String, expected: String) throws {
    var record = typingRecord(title: title, notes: [], lines: [])
    #expect(try roundTrip(record).title == title)
    record.steps = [step("c_0", line)]
    #expect(try roundTrip(record).title == expected)
}

@Test(.serialized, arguments: [("x", 8_000), ("é", 16_000)])
func repeatedTypedTextScrubsInLinearTime(character: String, count: Int) {
    let value = String(repeating: character, count: count)
    let note = value + value
    let clock = ContinuousClock()
    // Use the median so a single scheduler pause cannot dominate this microbenchmark.
    var samples: [Duration] = []
    for _ in 0..<3 {
        let start = clock.now
        let scrubbed = TaskRecord.scrub(note, values: [value])
        samples.append(start.duration(to: clock.now))
        #expect(scrubbed == "[typed \(count) chars][typed \(count) chars]")
    }
    let median = samples.sorted()[1]
    print("Scrub median for \(count) characters: \(median)")
    #expect(median < .milliseconds(50))
}

/// Dev port of public #2938 onto #744: the two lines the parser refuses that
/// still typed (a bullet with backticks, a call), refused by the client, keep
/// the refused words and the error code; a resave changes nothing.
@Test(arguments: [(#"- `type "hunter2"`"#, "type"), (#"type(#0 "hunter2")"#, "type #0")])
func aRefusedBulletOrCallTypingLineKeepsItsReason(line: String, prefix: String) throws {
    for via in ["none", "pid-events"] {
        let error = "type_mismatch: the field reads hunter2"
        var record = typingRecord(title: "ask", notes: ["used hunter2"], lines: [line, "click 10 10"])
        record.steps[0].ok = false
        record.steps[0].status = .failed
        record.steps[0].via = via
        record.steps[0].error = error
        record.steps[0].text = Step.words(for: line, ok: false, error: error, via: via)
        record.steps[1].ok = false
        record.steps[1].error = "off_target_window: hunter2 is not the window"
        let saved = try roundTrip(record)
        let head = via == "none" ? "Not sent" : "Failed"
        #expect(saved.steps[0].line == "\(prefix) [typed 7 chars]")
        #expect(saved.steps[0].text == "\(head): type mismatch" && saved.steps[0].error == "type_mismatch")
        #expect(!saved.steps[0].ok && saved.steps[0].status == .failed)
        #expect(saved.steps[1].error == "off_target_window: [typed 7 chars] is not the window")
        #expect(saved.notes == ["used [typed 7 chars]"])
        let log = HistoryView.copyLog(record)
        #expect(!log.contains("hunter2"))
        #expect(log == "\(prefix) [typed 7 chars]\t0.00 s\ttype_mismatch\n"
            + "click 10 10\t0.00 s\toff_target_window: [typed 7 chars] is not the window")
        var reloaded = saved
        for _ in 0..<2 {
            reloaded = try roundTrip(reloaded)
            #expect(reloaded == saved)
        }
    }
}

@MainActor
@Test func theCurrentTaskIsNeverAStaleActiveRecordOfAnEarlierSession() {
    let s = onboardingState()  // its own settings, no history file read
    // Left "active" when the app or the brain quit mid-task: one from an
    // earlier session and one older record with no run at all.
    s.tasks = [
        TaskRecord(id: "a", run: "s_a/1", title: "crashed run", state: "active", started: Date(timeIntervalSince1970: 1000), mode: "background"),
        TaskRecord(id: "b", title: "older crashed run", state: "active", started: Date(timeIntervalSince1970: 0), mode: "background"),
    ]
    s.brainSession = "s_b"
    #expect(s.current == nil)

    TaskBook.update(TaskUpdated(taskID: "1", state: "active", title: "search YouTube"), session: "s_b", mode: "background", in: &s.tasks)
    #expect(s.current?.title == "search YouTube")
    #expect(s.current?.run == "s_b/1")

    TaskBook.update(TaskUpdated(taskID: "1", state: "done", title: "search YouTube"), session: "s_b", mode: "background", in: &s.tasks)
    #expect(s.current == nil)
}
