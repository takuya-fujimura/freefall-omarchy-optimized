import FreefallCore
import Testing
@testable import FreefallApp

@Suite struct OnboardingKeyFormTests {
    @Test func editingDuringAKeyCheckAllowsRetryAndIgnoresLateResults() throws {
        var form = OnboardingKeyForm()
        form.value = "first"
        let oldRequest = form.beginCheck()
        let old = try #require(oldRequest)
        let duplicate = form.beginCheck()
        #expect(duplicate == nil)
        form.value = "second"
        #expect(!form.checking)
        // Even if the user restores the original text, only the new check owns it.
        form.value = "first"
        let currentRequest = form.beginCheck()
        let current = try #require(currentRequest)
        var writes: [String] = []
        let stale = form.finish(old, verdict: .valid) { writes.append($0); return true }
        #expect(!stale && writes.isEmpty)
        #expect(form.phase == .checking(current))
        let saved = form.finish(current, verdict: .valid) { writes.append($0); return true }
        #expect(saved && writes == ["first"])
        #expect(form.phase == .done(.valid))
        #expect(form.value.isEmpty)
    }

    @Test func editingRemovesThePreviousKeysRefusal() throws {
        var form = OnboardingKeyForm()
        form.value = "first"
        let idRequest = form.beginCheck()
        let id = try #require(idRequest)
        let saved = form.finish(id, verdict: .refused) { _ in Issue.record("Saved a refused key"); return true }
        #expect(!saved)
        #expect(form.phase == .done(.refused))
        form.value = "second"
        #expect(form.phase == .idle)
    }

    @Test func failedKeychainWritesNeverDisplayASavedVerdict() throws {
        var form = OnboardingKeyForm()
        form.beginReplacement()
        form.value = "replacement"
        let idRequest = form.beginCheck()
        let id = try #require(idRequest)
        let saved = form.finish(id, verdict: .valid) { _ in false }
        #expect(!saved && form.draft.saveFailed)
        #expect(form.phase == .saveFailed)
        #expect(form.value == "replacement" && form.draft.replacing)
        let unchecked = form.saveUnchecked { _ in false }
        #expect(!unchecked && form.phase == .saveFailed)
        let retryRequest = form.beginCheck()
        let retry = try #require(retryRequest)
        let retried = form.finish(retry, verdict: .limited) { _ in true }
        #expect(retried && form.phase == .done(.limited))
        #expect(!form.draft.saveFailed)
    }
}
