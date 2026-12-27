import Testing
@testable import FreefallApp

@Test func notesPickerIncludesClosedAppsWithSavedNotesAndKeepsItsSelection() {
    let choices = AppNotesModel.noteChoices(running: ["Mail", "Pages"],
                                            saved: ["mail", "Photos"],
                                            selected: "MAIL")
    #expect(choices == ["MAIL", "Pages", "Photos"])
    #expect(AppNotesModel.noteChoices(running: [], saved: [], selected: "") == [])
    #expect(AppNotesModel.noteChoices(running: [], saved: [], selected: "TextEdit") == ["TextEdit"])
}
