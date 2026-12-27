import CoreGraphics
import Foundation
import Testing
@testable import FreefallClient
@testable import FreefallCore

/// Password manager windows are black in every frame, unless Settings turns
/// it off. The window is a FixtureApp-sized rect named like 1Password.
@Suite struct PasswordManagerMaskTests {
    static let area = SecureFieldMaskTests.area  // 80x60 pt at (-240, 40), 160x120 px
    static let vault = CGRect(x: -220, y: 45, width: 20, height: 12)

    func frame(hide: Bool) throws -> [UInt8] {
        var frames = [CapturedFrame]()
        var options = CaptureOptions()
        options.hidePasswordManagers = hide
        let capture = ScreenCapturer(options: options, clock: SessionClock()) { frames.append($0) }
        capture.secureFields = { _ in .mask([]) }
        capture.passwordManagerWindows = { [Self.vault] }
        capture.emit(try SecureFieldMaskTests.white(), width: 160, height: 120, changed: [], area: Self.area)
        return MaskTests.luma(try #require(frames.first).jpeg).px
    }

    @Test func passwordManagerWindowsAreBlackByDefault() throws {
        #expect(CaptureOptions().hidePasswordManagers)
        let px = try frame(hide: true)
        #expect(px[20 * 160 + 60] < 10)  // (-220, 45) pt -> (40, 10) px, 40x24 px
        #expect(px[96 * 160 + 60] > 240)  // the rest of the screen is untouched
    }

    @Test func turnedOffTheWindowIsSentAsItIs() throws {
        #expect(try frame(hide: false)[20 * 160 + 60] > 240)
    }

    @Test func aVaultThatClosedSinceTheLastReadIsStillHiddenInThisFrame() throws {
        // The list read for the last frame named the vault; it is gone from
        // the list read now, after the frame arrived. The frame may still show
        // it, so both lists are blacked out.
        var frames = [CapturedFrame]()
        let capture = ScreenCapturer(options: CaptureOptions(), clock: SessionClock()) { frames.append($0) }
        capture.secureFields = { _ in .mask([]) }
        var lists: [[CGRect]] = [[Self.vault], []]
        capture.passwordManagerWindows = { lists.removeFirst() }
        #expect(capture.hiddenWindows() == [Self.vault])
        capture.emit(try SecureFieldMaskTests.white(), width: 160, height: 120, changed: [], area: Self.area)
        #expect(MaskTests.luma(try #require(frames.first).jpeg).px[20 * 160 + 60] < 10)
    }

    /// One CGWindowListCopyWindowInfo row.
    func window(_ pid: Int32, _ owner: String, _ title: String, _ r: CGRect, front: Bool = false) -> [String: Any] {
        var w: [String: Any] = [
            kCGWindowOwnerPID as String: NSNumber(value: pid), kCGWindowOwnerName as String: owner,
            kCGWindowName as String: title, kCGWindowIsOnscreen as String: true,
            kCGWindowBounds as String: r.dictionaryRepresentation as NSDictionary,
        ]
        if front {
            w[kCGWindowLayer as String] = NSNumber(value: 0)
            w[kCGWindowAlpha as String] = NSNumber(value: 1)
            w[kCGWindowSharingState as String] = NSNumber(value: 1)
        }
        return w
    }

    @Test func privateModeBlacksOutTheTargetVaultUnderAnotherAppsWindow() throws {
        // Private mode captures only the bound app's pixels: Safari (pid 10)
        // over the target vault (our pid, named 1Password) is not in the
        // frame, so the whole vault is blacked out, not carved by Safari.
        var frames = [CapturedFrame]()
        var options = CaptureOptions()
        options.mode = .app
        options.targetApp = "1Password"
        let capture = ScreenCapturer(options: options, clock: SessionClock()) { frames.append($0) }
        let id = try #require(ProcessIdentity.of(getpid()))
        capture.bound = id
        capture.display = Self.area
        capture.fullDisplay = Self.area
        capture.secureFields = { _ in .mask([]) }
        capture.appWindows = { _ in
            let r = Self.area
            return [(Double(r.x), Double(r.y), Double(r.widthPt), Double(r.heightPt))]
        }
        capture.windowList = {
            let screen = CGRect(x: -240, y: 40, width: 80, height: 60)
            return [
                self.window(10, "Safari", "Safari", screen, front: true),
                self.window(id.pid, "1Password", "Vault", Self.vault),
            ]
        }
        capture.emit(try SecureFieldMaskTests.white(), width: 160, height: 120, changed: [], area: Self.area)
        let px = MaskTests.luma(try #require(frames.first).jpeg).px
        #expect(px[20 * 160 + 60] < 10)  // the vault, black
        #expect(px[96 * 160 + 60] > 240)  // the rest of the target window is untouched
    }
}
