"""real-404 (a test run): Apple Music search with no account showed nothing
and the run looped; the passing runs played from Library > Songs. Rows are
from a test run's turn 2 table.

Offline: fake provider and decider, no client.
"""

from freefall.brain.tips import music_library
from freefall.elements import ElementTable

from test_brain import make

ROWS = {
    1: dict(role="AXSearchField", title="Apple Music"),
    2: dict(role="AXRadioButton", title="Library", value="0"),
    9: dict(role="AXButton", title="Apple Account, Sign In"),
    13: dict(role="AXButton", title="Play", enabled=False),
    26: dict(role="AXStaticText", value="Albums"),
    27: dict(role="AXStaticText", value="Songs"),
}


def table(elements: dict, app: str = "Music") -> ElementTable:
    return ElementTable(table="t1", frame_seq=1, width=1280, height=800, elements=elements, app=app)


def test_a_play_task_gets_the_library_note_once():
    brain, *_ = make([])
    brain.task = "play some music in the Music app"
    assert music_library.NOTE.format(n=27) in brain._app_tips(table(ROWS))
    assert music_library.NOTE.format(n=27) not in brain._app_tips(table(ROWS)), "once per task"


def test_the_note_names_the_songs_row():
    brain, *_ = make([])
    brain.task = "play some music in the Music app"
    got = brain._app_tips(table(ROWS))
    assert any('press "Songs" (#27) in the sidebar' in g for g in got)


def test_a_named_song_or_genre_is_still_searched_for_when_missing():
    # The note sends the planner to the Library first and keeps the search
    # for what the Library does not have: it never says to stop.
    text = music_library.NOTE
    assert "Library first" in text and "Search only for a song, artist or genre the Library does not show" in text
    assert "else the one it names" in text
    for word in ("cannot", "can't", "stop", "tell the user", "send", "delete", "return"):
        assert word not in text.lower()
    brain, *_ = make([])
    brain.task = "play some jazz"
    assert music_library.NOTE.format(n=27) in brain._app_tips(table(ROWS)), "a genre task gets the same note"


def test_no_note_outside_a_play_task_or_without_the_songs_row():
    brain, *_ = make([])
    brain.task = "make a playlist called Road trip"
    assert music_library.NOTE.format(n=27) not in brain._app_tips(table(ROWS))
    brain.task = "play some music in the Music app"
    no_sidebar = {k: v for k, v in ROWS.items() if k != 27}
    assert music_library.NOTE.format(n=27) not in brain._app_tips(table(no_sidebar))
    assert music_library.NOTE.format(n=27) not in brain._app_tips(table(ROWS, app="Spotify"))
