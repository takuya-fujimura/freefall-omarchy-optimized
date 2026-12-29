import Foundation
import Testing
@testable import FreefallClient
@testable import FreefallCore

/// Case mail-002: Mail's compose body (an editable web area named "message
/// body") shows no content to Accessibility, so typing there was refused as
/// possibly a password field, and the table had no row for it. It counts as
/// a text area only when every check holds; each refusal below keeps the
/// check before typing as it was. Offline: no AX read.
@Suite struct MailComposeBodyTests {
    static let body = MailComposeBody.Read(bundle: "com.apple.mail", frontAndFocused: true, role: "AXWebArea",
                                           name: "message body", editable: true, composeWindow: true,
                                           sheetOrDialogInFront: false, secureInput: false)

    @Test func theComposeBodyQualifiesOnlyWhenEveryCheckHolds() {
        #expect(MailComposeBody.qualifies(Self.body))
        var r = Self.body
        r.bundle = "com.apple.Safari"  // another app
        #expect(!MailComposeBody.qualifies(r))
        r = Self.body
        r.bundle = "com.google.Chrome"
        #expect(!MailComposeBody.qualifies(r))
        r = Self.body
        r.frontAndFocused = false  // Mail behind, or another app focused
        #expect(!MailComposeBody.qualifies(r))
        r = Self.body
        r.name = "Lunch on Friday?"  // another web area: a received message in the viewer
        #expect(!MailComposeBody.qualifies(r))
        r = Self.body
        r.role = "AXGroup"
        #expect(!MailComposeBody.qualifies(r))
        r = Self.body
        r.editable = false  // a viewer body
        #expect(!MailComposeBody.qualifies(r))
        r = Self.body
        r.composeWindow = false  // no To or Subject field: not a compose window
        #expect(!MailComposeBody.qualifies(r))
        r = Self.body
        r.sheetOrDialogInFront = true  // a sheet or dialog in front
        #expect(!MailComposeBody.qualifies(r))
        r = Self.body
        r.secureInput = true  // a password is being typed somewhere
        #expect(!MailComposeBody.qualifies(r))
    }

    @Test func anythingUnreadIsNoComposeBody() {
        for unread in [\MailComposeBody.Read.frontAndFocused, \.editable, \.composeWindow, \.sheetOrDialogInFront, \.secureInput] {
            var r = Self.body
            r[keyPath: unread] = nil
            #expect(!MailComposeBody.qualifies(r))
        }
        var r = Self.body
        r.bundle = nil
        #expect(!MailComposeBody.qualifies(r))
        r = Self.body
        r.role = nil
        #expect(!MailComposeBody.qualifies(r))
        r = Self.body
        r.name = nil
        #expect(!MailComposeBody.qualifies(r))
    }

    @Test func theTableListsOnlyMailsComposeBody() {
        var reads = 0
        func lists(_ name: String, _ bundle: String?, editable: Bool = true, compose: Bool = true) -> Bool {
            MailComposeBody.listsAsTextArea(name: name, bundle: bundle, editable: { reads += 1; return editable },
                                            composeWindow: { reads += 1; return compose })
        }
        #expect(lists("message body", "com.apple.mail"))
        reads = 0
        #expect(!lists("message body", "com.google.Chrome") && reads == 0)  // a web page: never read further
        #expect(!lists("Inbox", "com.apple.mail") && reads == 0)
        #expect(!lists("message body", "com.apple.mail", editable: false))
        #expect(!lists("message body", "com.apple.mail", compose: false))
    }

    /// The check before typing: a web area with a settable value is a text
    /// input only in Mail's compose window. A page in Safari or Chrome is
    /// not, even one named "message body" in a window with the same ids.
    @Test func aSettableWebAreaTakesTypingOnlyInMailsComposeWindow() {
        func takes(_ bundle: String?, role: String = "AXWebArea", name: String = "message body",
                   settable: Bool = true, compose: Bool = true) -> Bool
        {
            MailComposeBody.webAreaTakesTyping(role: role, name: name, bundle: bundle, valueSettable: { settable },
                                               composeWindow: { compose })
        }
        #expect(takes("com.apple.mail"))
        #expect(!takes("com.apple.Safari"))
        #expect(!takes("com.google.Chrome"))
        #expect(!takes("com.apple.Safari", name: "Gmail"))
        #expect(!takes("com.google.Chrome", name: "Compose"))
        #expect(!takes(nil))
        #expect(!takes("com.apple.mail", settable: false))
        #expect(!takes("com.apple.mail", compose: false))
        #expect(!takes("com.apple.mail", name: "Lunch on Friday?"))
        #expect(!takes("com.apple.mail", role: "AXGroup"))
    }

    @Test func aComposeWindowHoldsMailsToOrSubjectField() {
        struct N { var id: String; var kids: [N] }
        let compose = N(id: "", kids: [N(id: "", kids: [N(id: "Mail.subjectField", kids: [])]), N(id: "", kids: [])])
        let viewer = N(id: "", kids: [N(id: "message.header.content", kids: []), N(id: "Mail.messageList", kids: [])])
        #expect(MailComposeBody.holdsComposeFields(compose, id: { $0.id }, children: { $0.kids }))
        #expect(!MailComposeBody.holdsComposeFields(viewer, id: { $0.id }, children: { $0.kids }))
    }

    /// The check before typing: the compose body is no password field;
    /// anything else (here a process that cannot be read) still counts as
    /// possibly one, and a password field clicked before still does.
    @Test func theSecureCheckClearsOnlyTheComposeBody() {
        let e = Executor(mode: .drive, poster: RecordingPoster())
        e.frontmostPID = { 42 }
        e.mailComposeBody = { _ in true }
        #expect(!e.focusIsSecure())
        e.mailComposeBody = { _ in false }
        #expect(e.focusIsSecure())  // pid 42 cannot be read: possibly secure
        let bg = Executor(mode: .background, poster: RecordingPoster())
        bg.frontmostPID = { 42 }
        bg.mailComposeBody = { _ in true }
        #expect(bg.focusIsSecure())  // Drive only
    }
}
