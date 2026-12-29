"""A say line whose quoted text is followed by more words says only the quoted
part: the words after it were the planner's own reasoning, and the user heard
them ("... for you to check?" - no. The task is satisfied: ...)."""

from freefall.commands import Command, parse_line


def said(line):
    c = parse_line(line)
    assert isinstance(c, Command) and c.verb == "say", c
    return c.args["text"]


def test_words_after_the_closing_quote_are_not_said():
    line = 'say "The video is playing; shall I pause it?" - no. The task is satisfied: it is playing. Done.'
    assert said(line) == "The video is playing; shall I pause it?"
    assert said('say "hi" | more') == "hi"
    assert said('say "Search is at the top.";') == "Search is at the top."


def test_other_say_lines_read_as_before():
    assert said('say "ok"') == "ok"
    assert said("say 'Don't worry'") == "Don't worry"
    assert said('say "a" and "b"') == 'a" and "b'  # ends with the quote: unchanged
    assert said("say Hello there") == "Hello there"


def test_type_keeps_every_character():
    c = parse_line('type "x" more')
    assert isinstance(c, Command) and c.args["text"] == '"x" more'
