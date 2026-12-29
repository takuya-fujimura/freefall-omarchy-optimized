import ApplicationServices
import Foundation
import Testing
@testable import FreefallClient
@testable import FreefallCore

/// A live web run typed a URL into the browser's address bar with `type #N`:
/// AX put the text there and the bar showed it, but Return opened nothing,
/// since the browser goes only to an address typed as keys. In Drive a
/// browser's address bar now gets keys, never AX insert. A field of the page
/// itself, and any field of another app, keep AX insert first. Nothing
/// reaches the OS here: the bundle id, the page check and the poster are stubs.
@Suite struct AddressBarKeysTests {
    static let chrome = "com.google.Chrome"

    func drive(bundle: String?) -> Executor {
        let e = Executor(mode: .drive)
        e.bundleIDOf = { _ in bundle }
        return e
    }

    /// Chrome's "Address and search bar" is a text field of the browser
    /// outside any web page: keys. So are Safari's and Firefox's bars, by
    /// role and place, whatever their names.
    @Test func aBrowsersAddressBarTakesKeys() {
        #expect(drive(bundle: Self.chrome).typesAsKeys(role: "AXTextField", pid: 42, inWebPage: { false }))
        #expect(drive(bundle: "com.apple.Safari").typesAsKeys(role: "AXTextField", pid: 42, inWebPage: { false }))
        #expect(drive(bundle: "org.mozilla.firefox").typesAsKeys(role: "AXComboBox", pid: 42, inWebPage: { false }))
        #expect(drive(bundle: "com.microsoft.edgemac").typesAsKeys(role: "AXSearchField", pid: 42, inWebPage: { false }))
    }

    /// A text field inside the page (a search box, a form field) keeps AX insert.
    @Test func aFieldInsideThePageKeepsAXInsert() {
        #expect(!drive(bundle: Self.chrome).typesAsKeys(role: "AXTextField", pid: 42, inWebPage: { true }))
        #expect(!drive(bundle: "com.apple.Safari").typesAsKeys(role: "AXComboBox", pid: 42, inWebPage: { true }))
    }

    /// Another app's text field, a browser element that is not a text field,
    /// an app with no bundle id, and Background mode: unchanged, and the page
    /// is not even looked for.
    @Test func otherFieldsAreUnchanged() {
        var looked = 0
        let page: () -> Bool = { looked += 1; return false }
        #expect(!drive(bundle: "com.apple.TextEdit").typesAsKeys(role: "AXTextField", pid: 42, inWebPage: page))
        #expect(!drive(bundle: "com.apple.mail").typesAsKeys(role: "AXTextArea", pid: 42, inWebPage: page))
        #expect(!drive(bundle: Self.chrome).typesAsKeys(role: "AXButton", pid: 42, inWebPage: page))
        #expect(!drive(bundle: Self.chrome).typesAsKeys(role: nil, pid: 42, inWebPage: page))
        #expect(!drive(bundle: nil).typesAsKeys(role: "AXTextField", pid: 42, inWebPage: page))
        let background = Executor(mode: .background)
        background.bundleIDOf = { _ in Self.chrome }
        #expect(!background.typesAsKeys(role: "AXTextField", pid: 42, inWebPage: page))
        #expect(looked == 0)
    }

    func frontTarget() -> (Executor, RecordingPoster) {
        let poster = RecordingPoster()
        let e = Executor(mode: .drive, targetApp: "FixtureApp", poster: poster)
        e.frontmostPID = { 42 }
        e.frontmostWait = 0.05
        e.boundTarget = { ProcessIdentity(pid: 42, startSec: 1, startUsec: 0) }
        e.targetAlive = { _ in true }
        ClientTests.focusInTextField(e)
        e.typesIntoSecureField = { false }  // not a password field (the stub pid cannot be read)
        return (e, poster)
    }

    /// Keys only: AX insert is never tried and the text goes out as keys,
    /// through the key path's own focus check.
    @Test func keysOnlyTypesKeysAndNeverInsertsThroughAX() {
        let (e, poster) = frontTarget()
        let out = e.typeIntoElement("github.com/cli/cli", pid: 42, mapping: nil, focus: { true }, keysOnly: true,
                                    axInsert: { Issue.record("no AX insert into an address bar")
                                        return ExecOutcome(ok: true, via: "ax-insert") },
                                    clickCenter: { Issue.record("no click needed"); return ExecOutcome(ok: true, via: "x") })
        #expect(out.ok && out.via.hasSuffix("-events"))
        #expect(poster.log.contains { $0.0.kind == .unicode && $0.0.text == "github.com/cli/cli" })
    }

    /// Without it (a page's field, another app's field) AX insert still goes
    /// first and no key is posted when it works.
    @Test func otherFieldsStillInsertThroughAXFirst() {
        let (e, poster) = frontTarget()
        let out = e.typeIntoElement("Jev", pid: 42, mapping: nil, focus: { true },
                                    axInsert: { ExecOutcome(ok: true, via: "ax-insert") },
                                    clickCenter: { Issue.record("no click needed"); return ExecOutcome(ok: true, via: "x") })
        #expect(out.ok && out.via == "ax-insert")
        #expect(poster.log.isEmpty)
    }

    /// Before the keys the whole address is selected, as a click on the bar
    /// does, so the keys replace it. Never on a password field, and a field
    /// that does not take the range is left as it is.
    @Test func theWholeAddressIsSelectedBeforeTheKeys() {
        var ranges: [NSRange] = []
        var bar = Executor.AXTextField(readValue: { "https://example.com/" }, isSettable: { _ in true }, set: { _, _ in
            Issue.record("the text is never set through AX")
            return false
        })
        bar.setRange = { ranges.append($0); return true }
        #expect(Executor.selectWholeText(bar))
        #expect(ranges == [NSRange(location: 0, length: 20)])

        var secure = bar
        secure.isSecure = true
        secure.readValue = { Issue.record("a password field is never read"); return nil }
        #expect(!Executor.selectWholeText(secure))

        var fixed = bar
        fixed.isSettable = { _ in false }
        #expect(!Executor.selectWholeText(fixed))
        #expect(ranges.count == 1)
    }
}
