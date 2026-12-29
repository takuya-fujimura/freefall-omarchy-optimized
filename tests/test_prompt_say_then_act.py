"""A reply with only say lines ends the task (Brain._asked, status "asked"), so
the planner prompt tells the model never to use say alone to report progress
or its next step while part of the task is left ("I'm in Mail, not Calendar
yet; I'll open Calendar" ended the run)."""

from freefall.brain.prompt import system_prompt


def test_the_prompt_says_a_say_only_reply_ends_the_task():
    for kw in ({}, {"app_client": True}, {"elements": True, "platform": "windows"}):
        p = system_prompt(**kw)
        assert 'If you need the user, use say "...".' in p  # #94's rule stays
        assert "A reply with only say lines ends the task and waits for the user" in p
        assert "while part of the task is left, write the next command in the same reply" in p
