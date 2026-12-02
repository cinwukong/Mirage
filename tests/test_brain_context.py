"""What the brain is told with each question (brains.context_block)."""
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import brains  # noqa: E402
import memories  # noqa: E402
import recall  # noqa: E402
import skills  # noqa: E402


class Context(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.chats = recall.ChatLog(self.dir / "c.db")
        catalog = [{"id": "weather", "name": "Weather", "summary": "Weather."}, {"id": "calendar", "name": "Calendar", "summary": "Timers."},
                   {"id": "apps", "name": "App opening", "summary": "Opens apps."}]
        self.e = NS(skills=skills, memory=memories.Memories(self.dir / "m.db"), chats=self.chats, recall=recall, cfg={},
                    skill_catalog=catalog, skillset=NS(loaded={"apps": 1}, store=NS(installed=lambda: {"apps": {}, "calendar": {}}),
                                                       tools=lambda t: []))

    def tearDown(self):
        del self.chats, self.e
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_it_sees_what_a_skill_just_answered(self):
        self.chats.add("What's the weather", "It's 6 degrees in Stockholm.")
        self.chats.add("tell me a joke", "Knock knock.")
        text = brains.context_block(self.e, "And in London", known=["tell me a joke"])
        self.assertIn("It's 6 degrees in Stockholm.", text)
        self.assertNotIn("Knock knock", text)  # the brain answered that one itself and still has it
        self.e.cfg["chat_history"] = False
        self.assertNotIn("6 degrees", brains.context_block(self.e, "And in London", known=[]))

    def test_added_and_switched_off_are_told_apart(self):
        text = brains.context_block(self.e, "hi")
        added, off = text.split("switched off")[0], text.split("switched off")[1]
        self.assertIn("Weather: Weather.", added)
        self.assertNotIn("Calendar", added)
        self.assertIn("Calendar", off)
        self.assertNotIn("App opening", text)

    def test_a_brain_that_cant_see_the_web_knows_it(self):
        self.e.skillset.active = lambda sid: False
        for brain, sees in (("local", False), ("api", False), ("claude_code", True)):
            self.e.cfg["brain"] = brain
            self.assertEqual("can't see the web" not in brains.persona(self.e), sees, brain)

    def test_it_never_claims_what_it_didnt_do(self):
        self.assertIn("unless a tool", brains.PERSONA)


if __name__ == "__main__":
    unittest.main()
