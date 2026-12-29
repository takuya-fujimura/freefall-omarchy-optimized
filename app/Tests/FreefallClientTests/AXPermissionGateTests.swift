import Testing
@testable import FreefallClient

/// The gate is open by default (freefall-client and tests read the grant as before); only
/// the app closes it on a fresh install until it has asked (AccessibilityCheck).
@Test func theAccessibilityGateIsOpenUnlessTheAppClosesIt() {
    #expect(AXPermission.mayCheck())
}
