"""Which part of Mirage answers a command (the engine's handle): the order is a promise. Real memory in a throwaway folder;
everything else is pretend and only writes down what it was asked."""
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace as NS

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import memories  # noqa: E402
import mirage  # noqa: E402
import presence  # noqa: E402
import recall  # noqa: E402
import settings  # noqa: E402
import skills  # noqa: E402



class RouterTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.real_log, settings.LOG_PATH = settings.LOG_PATH, self.dir / "log"
        e = self.e = mirage.Engine.__new__(mirage.Engine)
        self.said, self.events, self.asked, self.did = [], [], [], []
        self.owner, self.need, self.waiting, self.can_think = None, None, False, True
        e.cfg = {"voice_commands": [{"phrase": "good morning", "action": "say", "target": "Morning!"}], "brain": "x",
                 "builtins_off": [], "dnd_until": 0, "chat_history": True}
        e.actions = NS(open_own=lambda n: "Opening my site." if n == "my site" else "", tell_time=lambda: "It's 15:50.",
                       tell_date=lambda: "Today is Monday.", type_text=lambda t: self.did.append(("type", t)) or "")
        e.voice = NS(say=self.said.append, end_parts=lambda: None)
        e._cmd_n, e._cancel = 1, __import__("threading").Event()
        e.skills, e.presence, e.recall, e.gaming = skills, presence, recall, ""
        e.memory, e.chats = memories.Memories(self.dir / "m.db"), recall.ChatLog(self.dir / "c.db")
        e.nudger = NS(good_moment=lambda: "")
        e.skill_catalog = []
        e.skillset = NS(waiting=lambda: self.waiting, handle=self.skill, needs=lambda t, c: self.need,
                        forget_question=lambda: self.did.append("forgot the question"))
        e.brains = {"x": NS(available=lambda: self.can_think, ask=self.think), "off": None}
        e.emit = lambda kind, data=None: self.events.append((kind, data))
        e.update_config = e.cfg.update
        e.interview = lambda: "Thanks."
        e.confirm = lambda q: False
        e.set_muted = lambda on: self.did.append(("muted", on))
        e.stop = lambda: self.did.append("stopped")

    def tearDown(self):
        settings.LOG_PATH = self.real_log
        del self.e
        shutil.rmtree(self.dir, ignore_errors=True)

    def skill(self, text):
        self.asked.append(("skill", text))
        return self.owner

    def think(self, text, say=None):
        self.asked.append(("brain", text))
        return "Hmm."

    def say(self, text):
        self.said.clear(), self.asked.clear(), self.did.clear(), self.events.clear()
        self.e.handle(text)
        return self.said[-1] if self.said else None

    def test_what_you_said_is_shown_as_you_said_it(self):
        self.say("Tell me about Åre!")
        self.assertIn(("heard", "Tell me about Åre"), self.events)

    def test_your_own_shortcuts_and_names_come_before_skills(self):
        self.owner = "A skill did it."
        self.assertEqual(self.say("Good morning!"), "Morning!")
        self.assertEqual(self.say("open my site"), "Opening my site.")
        self.assertEqual(self.asked, [])
        self.assertEqual(self.say("open spotify"), "A skill did it.")

    def test_a_skill_that_asked_gets_the_answer_before_anything_else(self):
        self.waiting, self.owner = True, "Got it."
        self.assertEqual(self.say("Good morning"), "Got it.")
        self.assertEqual(self.asked, [("skill", "Good morning")])
        self.assertIsNone(self.say("never mind"))
        self.assertEqual(self.did, ["forgot the question"])

    def test_cancel_words_do_nothing(self):
        self.owner = "A skill did it."
        for said in ("stop", "never mind", "Cancel.", "be quiet", "shut up"):
            self.assertIsNone(self.say(said), said)
            self.assertEqual(self.asked, [], said)

    def test_mirage_itself(self):
        self.assertEqual(self.say("mute the mic"), "Microphone muted. Unmute me in the app.")
        self.assertEqual(self.did, [("muted", True)])
        self.assertEqual(self.say("show yourself"), "Here I am.")
        self.assertIn(("show_window", None), self.events)
        real, time.sleep = time.sleep, lambda s: None
        try:
            self.assertEqual(self.say("shut down"), "Shutting down. Goodbye.")
        finally:
            time.sleep = real
        self.assertIn(("quit", None), self.events)
        self.assertEqual(self.did, ["stopped"])

    def test_quiet_mode(self):
        self.assertIn("won't speak up", self.say("do not disturb for 2 hours"))
        self.assertGreater(self.e.cfg["dnd_until"], time.time() + 7000)
        self.assertIn("Quiet mode is on", self.say("are you in quiet mode"))
        self.assertEqual(self.say("you can talk again"), "Okay, I can speak up again.")
        self.assertEqual(self.e.cfg["dnd_until"], 0)

    def test_memory_keeps_your_capitals(self):
        self.assertEqual(self.say("Remember that my sister Emma likes Åre"), "Got it. I'll remember that.")
        self.assertEqual([f["text"] for f in self.e.memory.facts()], ["my sister Emma likes Åre"])
        self.assertIn("passwords", self.say("remember that my password is hunter2"))
        self.assertEqual(self.say("forget about Emma"), "Forgotten.")
        self.assertEqual(self.say("get to know me"), "Thanks.")
        self.assertIn("haven't talked", self.say("what did we talk about today"))

    def test_then_skills_then_time_greetings_and_the_brain(self):
        self.owner = "A skill did it."
        self.assertEqual(self.say("what time is it"), "A skill did it.")  # a skill may take it
        self.owner = None
        self.assertEqual(self.say("What time is it?"), "It's 15:50.")
        self.assertEqual(self.say("what's the date"), "Today is Monday.")
        self.assertEqual(self.say("hello"), "Hello. What can I do for you?")
        self.assertEqual(self.say("Who is Ada Lovelace?"), "Hmm.")
        self.assertEqual(self.asked, [("skill", "Who is Ada Lovelace"), ("brain", "Who is Ada Lovelace")])

    def test_a_skill_with_nothing_to_say_is_still_the_answer(self):
        self.owner = ""
        self.say("next song")
        self.assertEqual(self.asked, [("skill", "next song")])

    def test_groups_you_switched_off(self):
        self.e.cfg["builtins_off"] = ["time", "greetings", "memory", "quiet", "mirage"]
        for said in ("what time is it", "hello", "remember that I like tea", "do not disturb", "mute the mic"):
            self.assertEqual(self.say(said), "Hmm.", said)

    def test_a_skill_you_dont_have(self):
        self.need = ("Calendar", "add", True)
        self.assertEqual(self.say("set a timer for 1 minute"), "I need the Calendar skill for that. Add it on the Skills page, then ask me again.")
        self.need = ("Calendar", "switch on", True)
        self.assertIn("switched off", self.say("set a timer for 1 minute"))
        self.need = ("Calendar", "add", False)  # only mentioned: the brain answers, and is told
        self.assertEqual(self.say("What's a good egg timer?"), "Hmm.")
        self.assertIn('"Calendar"', self.asked[-1][1])
        self.can_think = False
        self.assertIn("I need the Calendar skill", self.say("what's a good egg timer"))
        self.need = ("App opening", "add", False)
        self.assertIn("I need the App opening skill", self.say("open photoshop"))
        self.need = None
        self.assertEqual(self.say("open photoshop"), "I couldn't find photoshop on this PC.")

    def test_the_brain_summarises_and_searches_when_there_is_one(self):
        self.e.chats.add("What's the weather", "It's 6 degrees.")
        self.say("what did we talk about today")
        self.assertIn("It's 6 degrees.", self.asked[-1][1])
        self.say("what do you know about Emma")
        self.assertEqual(self.asked, [("brain", "what do you know about Emma")])
        self.can_think = False
        self.assertEqual(self.say("what do you know about Emma"), "I don't remember anything about emma.")


class ReadingAWindow(unittest.TestCase):
    def test_the_picture_reaches_the_brain(self):
        """A skill's window is read by the brain (Discord: a DM you asked for)."""
        import brains
        asked = []
        brain = NS(available=lambda: True, read_picture=lambda q, data: asked.append((q, data)) or "Bob says hi.")
        pc = NS(_DpiAware=lambda: __import__("contextlib").nullcontext(), _rect=lambda h: NS(left=0, top=0, right=9, bottom=9),
                screenshot=lambda box, max_side: ("JPEG", None, None))
        e = NS(pc=pc, glow_briefly=lambda: None, brain=brain, brains={"local": brain})
        self.assertEqual(mirage.AppWindow(e, NS(hwnd=1), None).look("what does it say?"), "Bob says hi.")
        self.assertEqual(asked, [("what does it say?", "JPEG")])
        self.assertTrue(brains)


if __name__ == "__main__":
    unittest.main()
