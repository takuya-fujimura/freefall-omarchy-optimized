import Foundation
import FreefallClient
import FreefallCore
import Testing
@testable import FreefallApp

/// Public #3438: going back to a provider selected its preselected model
/// again, so a custom Ollama tag or OpenRouter model was lost after any
/// provider switch. Each provider now keeps the model the user chose for it,
/// and only that: a model equal to the preselected one, a blank one or the
/// Demo script is not kept, and one provider's model never moves to another.

@MainActor
private func modelState(_ suite: String, provider: String, model: String?) -> (AppState, UserDefaults) {
    KeychainStore.service = "ai.freefall.provider-model-tests"  // never the real keys
    let store = UserDefaults(suiteName: suite)!  // never the real settings
    store.removePersistentDomain(forName: suite)
    // Only the two settings older builds wrote.
    store.set(provider, forKey: "provider")
    if let model { store.set(model, forKey: "model") }
    let s = AppState(store: store)
    s.applyBrainSettings = {}
    return (s, store)
}

private func preselected(_ name: String) -> String { ModelChoice.preselectedModel(provider: name) }

@MainActor
@Test func aCustomModelSurvivesAProviderSwitchAndARelaunch() {
    let suite = "ai.freefall.app.provider-model-tests.relaunch"
    let (state, store) = modelState(suite, provider: "Local", model: "fixture-vision:4b")
    defer { store.removePersistentDomain(forName: suite) }

    state.chooseModel("OpenRouter")
    #expect(state.model == preselected("OpenRouter"), "Local's tag never moves to another provider")
    state.model = "example/fixture-vision"
    state.chooseModel("Demo")
    #expect(state.providerSpec == "fake:demo")

    let reopened = AppState(store: store)
    reopened.applyBrainSettings = {}
    reopened.chooseModel("Local")
    #expect(reopened.providerSpec == "ollama:fixture-vision:4b")
    reopened.chooseModel("OpenRouter")
    #expect(reopened.providerSpec == "openrouter:example/fixture-vision")
}

@MainActor
@Test func aKeptModelResetsOnceItNoLongerApplies() {
    let suite = "ai.freefall.app.provider-model-tests.reset"
    let (state, store) = modelState(suite, provider: "Local", model: "fixture-vision:4b")
    defer { store.removePersistentDomain(forName: suite) }

    state.chooseModel("Anthropic")
    #expect(state.model == preselected("Anthropic"))
    state.chooseModel("Local")
    #expect(state.model == "fixture-vision:4b", "the custom tag is kept")

    // Set back to the preselected model: nothing is kept, so a later pick reaches it.
    state.model = preselected("Local")
    state.chooseModel("Anthropic")
    #expect(store.object(forKey: "lastModel.ollama") == nil)
    #expect(store.object(forKey: "lastModel.anthropic") == nil, "only looked at, never chosen")
    state.chooseModel("Local")
    #expect(state.model == preselected("Local"))

    // A blank field runs the default and is not kept either.
    state.model = "  \t"
    state.chooseModel("Anthropic")
    state.chooseModel("Local")
    #expect(state.model == BrainLaunch.provider(named: "Local").defaultModel)
    #expect(state.providerSpec == "ollama:" + BrainLaunch.provider(named: "Local").defaultModel)

    // The Demo model always runs its script.
    state.chooseModel("Demo")
    #expect(state.model == "demo" && store.object(forKey: "lastModel.fake") == nil)
}

@MainActor
@Test func theChatGPTPlanAndASavedKeyKeepEachProvidersModel() {
    let suite = "ai.freefall.app.provider-model-tests.plan"
    let (state, store) = modelState(suite, provider: "OpenRouter", model: "example/fixture-vision")
    defer { store.removePersistentDomain(forName: suite) }

    state.chooseModel("Local")
    state.model = "fixture-vision:4b"
    state.setUseChatGPTPlan(true)
    #expect(state.model == BrainLaunch.provider(named: ChatGPTPlan.providerName).defaultModel)
    state.setUseChatGPTPlan(false)
    #expect(state.providerSpec == "ollama:fixture-vision:4b")
    #expect(state.session == nil && !state.brain.running)

    state.chooseModel("OpenRouter")
    #expect(state.providerSpec == "openrouter:example/fixture-vision")
}

@MainActor
@Test func aSavedBlankOrPaddedModelLoadsAsTheModelTheBrainRuns() {
    let suite = "ai.freefall.app.provider-model-tests.load"
    for (saved, expected) in [("  \t", BrainLaunch.provider(named: "Local").defaultModel),
                              ("  fixture-vision:4b \n", "fixture-vision:4b")] {
        let (state, store) = modelState(suite, provider: "Local", model: saved)
        #expect(state.model == expected && state.providerSpec == "ollama:" + expected)
        store.removePersistentDomain(forName: suite)
    }
}
