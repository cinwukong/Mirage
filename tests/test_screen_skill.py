"""The Screen control skill (skills/screen/skill.py): windows, typing, screenshots, locking, closing and looking at the
screen. It only asks Mirage's core (helpers.pc) to do things, so the core's safety checks always apply."""
import importlib.util
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("screen_skill", ROOT / "skills" / "screen" / "skill.py")
screen_skill = importlib.util.module_from_spec(spec)
spec.loader.exec_module(screen_skill)


class FakeMirage:
    """helpers.pc, recorded. open: the windows that are open."""
    def __init__(self, open_windows=("chrome", "discord", "spotify")):
        self.open, self.did = set(open_windows), []

    def pc(self, action, **args):
        self.did.append((action, args))
        if action == "find":
            return args["name"] in self.open
        return {"type": "", "list": "Chrome and Discord are open.", "look": "A cat video."}.get(action, "Done.")


class ScreenTest(unittest.TestCase):
    def setUp(self):
        self.m = FakeMirage()
        self.skill = screen_skill.Skill(self.m)

    def say(self, text):
        c = self.skill.claim(text)
        self.assertIsNotNone(c, text)
        return c[1]()

    def last(self):
        return [d for d in self.m.did if d[0] != "find"][-1]

    def test_windows(self):
        self.say("switch to discord")
        self.assertEqual(self.last(), ("window", {"how": "switch", "name": "discord"}))
        self.say("snap chrome to the left")
        self.assertEqual(self.last(), ("window", {"how": "left", "name": "chrome"}))
        self.say("snap this to the right side of the screen")
        self.assertEqual(self.last(), ("window", {"how": "right", "name": ""}))
        self.say("put chrome and discord side by side")
        self.assertEqual(self.last(), ("side_by_side", {"a": "chrome", "b": "discord"}))
        self.say("move discord to my other screen")
        self.assertEqual(self.last(), ("window", {"how": "other screen", "name": "discord"}))
        self.say("minimize everything")
        self.assertEqual(self.last(), ("desktop", {}))
        self.assertEqual(self.say("what's open"), "Chrome and Discord are open.")
        self.say("close spotify")
        self.assertEqual(self.last(), ("window", {"how": "close", "name": "spotify"}))

    def test_a_window_that_isnt_open_is_left_to_others(self):
        for said in ("switch to photoshop", "close photoshop", "minimize photoshop"):
            self.assertIsNone(self.skill.claim(said), said)

    def test_typing_but_not_writing_questions(self):
        self.assertEqual(self.say("type hello everyone"), "")
        self.assertEqual(self.last(), ("type", {"text": "hello everyone"}))
        self.assertIsNone(self.skill.claim("write a poem about cats"))  # that's for the brain

    def test_questions_arent_commands(self):
        for said in ("type 2 diabetes what is that", "type two diabetes", "type o blood", "what is type 2 diabetes",
                     "how do i lock my screen rotation", "can you explain how to take a screenshot on mac",
                     "who invented the screenshot", "does it lock the computer by itself"):
            self.assertIsNone(self.skill.claim(said), said)
        for said, what in (("please take a screenshot", "screenshot"), ("screenshot", "screenshot"),
                           ("can you take a screenshot of this window", "screenshot"), ("lock my pc please", "lock"),
                           ("can you lock the screen", "lock")):
            self.say(said)
            self.assertEqual(self.last()[0], what, said)
        self.say("type i want 2 apples")
        self.assertEqual(self.last(), ("type", {"text": "i want 2 apples"}))

    def test_screenshot_lock_and_close(self):
        self.say("take a screenshot")
        self.assertEqual(self.last(), ("screenshot", {}))
        self.say("lock the computer")
        self.assertEqual(self.last(), ("lock", {}))
        self.say("close this tab")
        self.assertEqual(self.last(), ("close", {"tab": True}))
        self.say("close this window")
        self.assertEqual(self.last(), ("close", {"tab": False}))

    def test_looking_at_the_screen(self):
        self.assertEqual(self.say("what's on my screen"), "A cat video.")
        self.assertEqual(self.last(), ("look", {"question": "what's on my screen"}))

    def test_other_things_are_not_its(self):
        for said in ("open discord", "play lofi", "what time is it", "close"):
            self.assertIsNone(self.skill.claim(said), said)


if __name__ == "__main__":
    unittest.main()
