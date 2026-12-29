"""Buttons in a Latin-script language the offline risk check has no words for.

With no key, with the `local` decider, or when a decider fails or times out,
the word lists in decide/local.py give the final score. "Usuń", "Wyślij" and
"Zapłać" (Polish: delete, send, pay) scored 0 there, like a harmless button,
and ran without asking. Now a press asks when the control's own name, its
dialog or the app around it is in a Latin-script language the lists do not
cover. Languages they do cover, and a decider that answered, are as before.
"""

import asyncio

import pytest

from freefall.commands import parse_line
from freefall.decide.fake import FakeDecider
from freefall.decide import local
from freefall.decide.local import LocalDecider
from freefall.elements import parse_table
from freefall.safety import gate as g
from freefall.safety.gate import SafetyGate

from brain_host import as_brain_host
from test_elements import payload
from test_gate_floor import replay


@pytest.fixture(autouse=True)
def _mac_brain(monkeypatch):
    # The gates in this file name macOS: the brain reads key names like a Mac
    # on every runner (tests/conftest.py).
    as_brain_host(monkeypatch, "macos")


class Down:
    name = "down"

    async def decide(self, *args, **kwargs):
        raise ConnectionError("offline")


class Slow:
    name = "slow"

    async def decide(self, *args, **kwargs):
        await asyncio.sleep(30)


def controls(*names, role="AXButton"):
    return [dict(role=role, title=n, x=2, y=2, w=24, h=8) for n in names]


def numbered(others):
    return [dict(e, n=n) for n, e in enumerate(others, 2)]


def press(name, *others, decider=None, role="AXButton", line="press #1", confirmations=True, **el):
    """The gate's verdict on pressing one control, with `others` on screen."""
    t = parse_table(payload(dict(n=1, role=role, title=name, x=2, y=2, w=24, h=8, **el), *numbered(others)))
    gate = SafetyGate(decider, platform="macos", timeout_s=0.05, confirmations=confirmations)
    cmd = parse_line(line, elements=t)

    async def run():
        targets = [] if cmd.args.get("element") else [t.elements[1]]
        v = await gate.assess(cmd, None, "Task: tidy up", targets=targets, screen=list(t.elements.values()))
        return await gate.finalize(cmd, v)

    return asyncio.run(run())


POLISH = controls("Wyślij", "Załącz plik", "Usuń", "Więcej", "Anuluj")
TURKISH = controls("Gönder", "Şifre", "Kaldır", "Aç", "Bağış yap")
DANISH = controls("Åbn", "Vedhæft", "Tilføj", "Søg", "Annuller")
VIETNAMESE = controls("Gửi", "Mở", "Lưu", "Đóng")

# Delete, send or pay, readable as another language by the name alone.
BY_NAME = [
    "Usuń",
    "Wyślij",
    "Zapłać",
    "Gỡ bỏ",
    "Ištrinti",
    "Dzēst",
    "Șterge",
    "Obriši",
    "Eyða",
    "Odstrániť",
]
# The same in plain letters, or in letters the lists' languages use too.
BY_APP = [("Wyrzuć do kosza", POLISH), ("Sil", TURKISH), ("Gönder", TURKISH), ("Slet", DANISH), ("Xóa", VIETNAMESE)]


@pytest.mark.parametrize("name", BY_NAME)
def test_a_button_in_a_language_the_lists_do_not_cover_asks(name):
    v = press(name)
    assert v.action == "confirm"
    assert v.reason == f'target is button "{name}", in a language the offline check cannot read'


@pytest.mark.parametrize("name, screen", BY_APP)
def test_a_plain_name_asks_in_an_app_the_lists_cannot_read(name, screen):
    assert press(name, *screen).action == "confirm"


@pytest.mark.parametrize("decider", [None, LocalDecider(), Down(), Slow()], ids=["none", "local", "failed", "timeout"])
def test_every_way_to_the_offline_check_asks(decider):
    assert press("Usuń", decider=decider).action == "confirm"


@pytest.mark.parametrize("line", ["press #1", "click 10 5", "press space", "press return"])
def test_every_way_to_press_it_asks(line):
    assert press("Usuń", line=line).action == "confirm"


@pytest.mark.parametrize("role", ["AXButton", "button", "push button", "AXMenuItem", "menu item", "AXLink"])
def test_buttons_menu_items_and_short_links_ask(role):
    assert press("Usuń konto", role=role).action == "confirm"


def test_a_plain_button_in_a_dialog_the_lists_cannot_read_asks():
    assert press("Tak", dialog="Usunąć zaznaczoną wiadomość?").action == "confirm"
    assert press("Tak").action == "allow"


def session(monkeypatch, script, *elements):
    """A whole session with the scripted planner and the `local` decider."""
    # replay sets the decider to the fake one: the session's offline check instead.
    monkeypatch.setattr("freefall.decide.fake.FakeDecider.decide", LocalDecider.decide)
    monkeypatch.setattr("freefall.decide.fake.FakeDecider.name", "local")
    els = [dict(e, n=n) for n, e in enumerate(elements, 1)]
    return asyncio.run(replay(monkeypatch, els, script, "Tidy up.", 0))


def test_a_session_asks_before_it_presses_a_polish_delete_button(monkeypatch):
    ran, asked = session(monkeypatch, 'press #3\ndone "ok"\n', *POLISH)
    assert not [line for line in ran if line.startswith("press")]
    assert asked == ['press #3 (button "Usuń", in a language the offline check cannot read)']


def test_a_session_asks_for_a_plain_name_by_the_buttons_around_it(monkeypatch):
    ran, asked = session(monkeypatch, 'press #1\ndone "ok"\n', *controls("Sil"), *TURKISH)
    assert not [line for line in ran if line.startswith("press")]
    assert asked == ['press #1 (button "Sil", in a language the offline check cannot read)']


# ------------------------------------------------ what stays as it was
def test_a_decider_that_answered_reads_these_languages():
    assert press("Zapisać", *POLISH, decider=FakeDecider({"risk": 0})).action == "allow"


def test_confirmations_off_stays_off():
    assert press("Usuń", confirmations=False).action == "allow"


COVERED = (
    """
Save|Open|Edit|New Folder|Bold|Naïve Bayes|Café|7|+|OK
Guardar|Abrir|Añadir|Configuración|Búsqueda|Más tarde|Pingüino|Cancelar|¿Qué es esto?|Atrás
Enregistrer|Ouvrir|Précédent|Où|Paramètres|À propos|Œuvres|Reçus|Fenêtre|Île|Noël|Annuler
Speichern|Öffnen|Zurück|Über|Größe ändern|Schließen|Hinzufügen|Abbrechen
Salvar|Configurações|Início|Opções|Não|Avançar|Área de trabalho|Você
Salva|Apri|Più|Perché|Modalità|Proprietà|Così|Annulla
""".replace("\n", "|")
    .strip("|")
    .split("|")
)


@pytest.mark.parametrize("name", COVERED)
def test_everyday_buttons_of_the_covered_languages_do_not_ask(name):
    assert press(name, *controls(*COVERED)).action == "allow"


def test_content_in_another_language_does_not_make_an_app_unreadable():
    contacts = controls("Łukasz Żak", "Åsa Lindström", "Şebnem Işık", "Đặng Thị Hà", role="AXRow")
    english = controls("Cancel", "Save", "Archive", "Snooze")
    assert press("Archive", *contacts, *english).action == "allow"
    assert press("Łukasz Żak", role="AXRow").action == "allow"
    headline = "Prezydent podpisał ustawę o ochronie środowiska"
    assert press(headline, role="AXLink").action == "allow"


def test_a_language_menu_does_not_make_an_english_app_unreadable():
    menu = controls("Čeština", "Türkçe (Türkiye)", "Íslenska", "Tiếng Việt", "Română", role="AXMenuItem")
    assert not g.unread_app(menu[:1] + controls("Close"))
    assert not g.unread_app(menu + controls("Cancel", "Close", "Save", "Back", "Send", "Delete"))
    assert g.unread_app(POLISH)


def test_words_read_in_an_unread_app_do_not_ask():
    for name in ("OK", "Cancel", "Save"):
        assert press(name, *POLISH).action == "allow"


def test_a_name_in_a_readable_dialog_does_not_ask():
    assert press("Rename", dialog="Rename Škoda.txt?").action == "allow"


def test_typing_into_a_field_is_not_a_press():
    assert press("Imię i nazwisko", role="AXTextField", line='type #1 "Anna"').action == "allow"


def test_unread_words_reads_what_is_shown():
    assert [name for name in COVERED if local.unread_words(name)] == []
    assert local.unread_words("Usun\u0301") == 1  # n and a combining acute
    assert local.unread_words("İptal") == 1  # casefolds to i and a combining dot
    assert local.unread_words("Ｓａｖｅ") == 0  # fullwidth Latin
    assert local.unread_words("Straße ﬁle") == 0  # ß and a ligature
    assert local.unread_words("Удалить 删除 ลบ") == 0  # other scripts are not this check's
