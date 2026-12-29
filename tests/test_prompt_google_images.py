"""The planner prompt says where Google's image results are: a run asked to
show image results clicked a link in the side panel instead of the Images tab
and looped."""

from freefall.brain.prompt import system_prompt


def test_the_prompt_names_googles_images_tab():
    for kw in ({}, {"app_client": True}, {"elements": True, "platform": "windows"}):
        p = system_prompt(**kw)
        assert 'On Google, images are the "Images" tab' in p
        assert "udm=2" in p
