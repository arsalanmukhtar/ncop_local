"""Unattended playback: a briefing must not end on a dead card.

NCOP's briefings play on a wall with nobody standing at it. The three older ones
(7-Day Weather Outlook, Dynamic Weather Report, and the provincial forecast) run the
last beat straight back into the first; the three newer Watch briefings stopped there
instead, so a screen left alone held a final frame until somebody touched it.

Every one of the six wraps the index the same way inside its own _gotoScene -
((rawIdx % n) + n) % n - so looping is a property of what the advance timer is allowed
to ask for, not of the scene machinery. These tests read the modules as text, which is
how the rest of the board's JavaScript is checked here.
"""

import io
import os
import re

from django.test import SimpleTestCase

_MODULES = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        "..", "..", "frontend", "src", "modules")

# The briefings that play unattended and own their own advance timer.
LOOPING_STORIES = (
    "story-air-quality-watch.js",
    "story-flood-watch.js",
    "story-food-security-watch.js",
)


def _read(name):
    return io.open(os.path.join(_MODULES, name), encoding="utf-8").read()


class EveryBriefingRunsBackIntoItsOwnStart(SimpleTestCase):

    def test_the_advance_timer_is_never_told_to_stop_at_the_end(self):
        """The whole bug was one bounds check: the timer refused to step past the last
        scene and paused instead."""
        for name in LOOPING_STORIES:
            src = _read(name)
            self.assertNotRegex(
                src,
                r"const next = _state\.index \+ _state\.direction;\s*\n\s*"
                r"if \(next >= _state\.scenes\.length \|\| next < 0\) \{ _pause\(\); return; \}",
                f"{name} still stops at its last scene")

    def test_it_steps_straight_on_and_lets_the_index_wrap(self):
        for name in LOOPING_STORIES:
            src = _read(name)
            self.assertIn("_gotoScene(_state.index + _state.direction)", src,
                          f"{name} does not step on from the last scene")

    def test_the_wrap_it_relies_on_is_actually_there(self):
        """Stepping past the end is only safe because _gotoScene normalises the index.
        If that ever becomes a clamp, playback would stick on the last scene instead."""
        for name in LOOPING_STORIES:
            src = _read(name)
            self.assertIn("_state.index = ((rawIdx % n) + n) % n;", src,
                          f"{name} no longer wraps the scene index both ways")

    def test_it_wraps_the_same_way_the_older_briefings_do(self):
        """Not a new behaviour - the same one, applied to the briefings that lacked it."""
        older = _read("story-dynamic-weather.js")
        self.assertIn("_state.index = ((rawIdx % n) + n) % n;", older)
        self.assertRegex(older, r"_gotoScene\(_state\.index \+ _state\.direction,")


class WhatLoopingMustNotBreak(SimpleTestCase):

    def test_pausing_still_exists_and_still_stops_the_timer(self):
        for name in LOOPING_STORIES:
            src = _read(name)
            self.assertRegex(src, r"function _pause\(\) \{[\s\S]{0,200}?_state\.isPlaying = false;")
            self.assertRegex(src, r"function _pause\(\) \{[\s\S]{0,200}?_clearAdvanceTimers\(\);")

    def test_a_paused_story_never_advances(self):
        """The export path opens a briefing paused to photograph its maps and leaves it
        on the first scene. It must not start looping underneath the capture."""
        for name in LOOPING_STORIES:
            src = _read(name)
            self.assertRegex(
                src, r"if \(_isStale\(token, seq\) \|\| !_state\.isPlaying\) return;",
                f"{name} advance timer no longer checks whether it is playing")
            self.assertRegex(src, r"_state\.isPlaying = false;[\s\S]{0,200}?_exportReport\(")

    def test_speech_still_finishes_before_the_scene_turns(self):
        """Narration holds the scene open; looping must not cut a sentence in half."""
        for name in LOOPING_STORIES:
            src = _read(name)
            self.assertRegex(src, r"speechSynthesis\.speaking \|\| window\.speechSynthesis\.pending")
