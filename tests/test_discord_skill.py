"""The Discord skill (skills/discord/skill.py), against a small pretend Discord that remembers what was really sent."""
import contextlib
import importlib.util
import sys
import unittest
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import skillkit  # noqa: E402

spec = importlib.util.spec_from_file_location("discord_skill", ROOT / "skills" / "discord" / "skill.py")
discord_skill = importlib.util.module_from_spec(spec)
spec.loader.exec_module(discord_skill)


class FakeDiscord:
    """Discord's window: Ctrl+K opens the search, and whatever is typed lands in the search or in the open chat."""
    def __init__(self):
        self.open, self.ctrl_k_works, self.front = True, True, True
        self.chat = "@old friend"
        self.places = {"@bob": "@bobby", "@alice": "@alice", "#general": "#general | My Server", "!gaming": None}
        self.switcher, self.query, self.box, self.selected = False, "", "", False
        self.sent, self.joined, self.pressed, self.looked = [], [], [], []
        self.enters = 0

    # ---- what a session offers ----
    def keys(self, combo):
        self._check()
        self.pressed.append(combo)
        if combo == "ctrl+k" and self.ctrl_k_works:
            self.switcher, self.query = not self.switcher, ""
        elif combo == "esc":
            self.switcher = False
        elif combo == "ctrl+a":
            self.selected = not self.switcher
        elif combo == "enter" and self.switcher:
            if self.query in self.places:
                if self.query.startswith("!"):
                    self.joined.append(self.query)
                else:
                    self.chat = self.places[self.query]
                self.switcher = False
        elif combo == "enter":
            self.enters += 1
            if self.box:
                self.sent.append((self.chat, self.box))
                self.box = ""

    def type(self, text):
        self._check()
        if self.switcher:
            self.query += text
        else:
            self.box = text if self.selected else self.box + text
            self.selected = False

    def title(self):
        self._check()
        return f"{self.chat} - Discord"

    def picture(self):
        self._check()
        return "dim" if self.switcher else "bright"

    def look(self, question):
        self._check()
        self.looked.append((self.chat, question))
        return "bobby says: are we still on for tonight?"

    def wait(self, seconds):
        pass

    def _check(self):
        if not self.front:
            raise skillkit.AppGone("gone")


class FakeMirage:
    def __init__(self, discord):
        self.d, self.question, self.private, self.keys_in = discord, None, [], []
        self.stays = []

    def is_open(self, app):
        return self.d.open and app == "discord.exe"

    @contextlib.contextmanager
    def work_in(self, app, stay=False):
        self.stays.append(stay)
        yield self.d if self.is_open(app) else None

    def press_in(self, app, keys):
        self.keys_in.append((app, keys))
        return self.is_open(app)

    def ask(self, question, on_answer):
        self.question = on_answer
        return question

    def say_private(self, text):
        self.private.append(text)

    def log(self, msg):
        pass


class DiscordTest(unittest.TestCase):
    def setUp(self):
        self.d = FakeDiscord()
        self.m = FakeMirage(self.d)
        self.skill = discord_skill.Skill(self.m, dimmed=lambda a, b: (a, b) == ("bright", "dim"))

    def say(self, text):
        c = self.skill.claim(text)
        self.assertIsNotNone(c, text)
        return c[1]()

    def answer(self, text):
        on_answer, self.m.question = self.m.question, None
        return on_answer(text)

    # ---- opening chats ----
    def test_open_a_dm_and_a_channel(self):
        self.assertEqual(self.say("open my dms with bob on discord"), "Here's your chat with bobby.")
        self.assertEqual(self.d.chat, "@bobby")
        self.assertEqual(self.say("go to the general channel on discord"), "Here's general in My Server.")
        self.assertEqual(self.say("open alice's dms"), "Here's your chat with alice.")
        self.assertTrue(all(self.m.stays))  # it stays in front: you asked to see it
        self.assertEqual(self.d.sent, [])

    def test_nobody_by_that_name(self):
        self.assertEqual(self.say("open my dms with zed on discord"), "I couldn't find zed on Discord.")
        self.assertFalse(self.d.switcher)  # the search is closed again
        self.assertEqual(self.d.box, "")

    def test_nothing_is_typed_when_the_search_doesnt_open(self):
        self.d.ctrl_k_works = False
        for said in ("open my dms with bob on discord", "message bob on discord saying hi", "join the gaming voice channel",
                     "read my messages from bob on discord"):
            self.assertEqual(self.say(said), "I couldn't open Discord's search, so I left it alone.", said)
        self.assertEqual((self.d.box, self.d.sent, self.d.enters), ("", [], 0))

    def test_the_search_was_already_open(self):
        self.d.switcher = True  # the first Ctrl+K closes it, the second opens it
        self.assertEqual(self.say("open my dms with bob on discord"), "Here's your chat with bobby.")
        self.assertEqual((self.d.box, self.d.sent), ("", []))

    # ---- sending: always asked out loud, naming who Discord says it is ----
    def test_a_message_is_asked_about_then_sent(self):
        self.assertEqual(self.say("message bob on discord saying see you at 5:30"), "Send “see you at 5:30” to bobby on Discord?")
        self.assertEqual(self.d.sent, [])
        self.assertEqual(self.answer("yes"), "Sent.")
        self.assertEqual(self.d.sent, [("@bobby", "see you at 5:30")])

    def test_your_own_capitals_are_kept(self):
        self.m.said = lambda words: words.replace("emma", "Emma")
        self.say("message bob on discord saying emma is here")
        self.answer("yes")
        self.assertEqual(self.d.sent, [("@bobby", "Emma is here")])

    def test_many_ways_to_say_it(self):
        for said in ("tell bob on discord that i'm late", "send i'm late to bob on discord", "dm bob saying i'm late",
                     "send a message to bob on discord saying i'm late", "message bob on discord that i'm late"):
            self.assertEqual(self.say(said), "Send “i'm late” to bobby on Discord?", said)

    def test_anything_but_yes_sends_nothing(self):
        for reply in ("no", "wait", "yes but change it", "what", "", "not yet", "yesterday"):
            self.say("message bob on discord saying hi")
            self.assertEqual(self.answer(reply), "Okay, I didn't send it.", reply)
        self.assertEqual((self.d.sent, self.d.box), ([], ""))

    def test_not_sent_when_discord_moved_to_another_chat(self):
        self.say("message bob on discord saying hi")
        self.d.chat = "@mom"
        self.assertEqual(self.answer("yes"), "Discord isn't on your chat with bobby any more, so I didn't send it.")
        self.assertEqual((self.d.sent, self.d.box), ([], ""))

    def test_not_sent_when_the_chat_changes_while_typing(self):
        self.say("message bob on discord saying hi")
        typed = self.d.type

        def type_and_switch(text):
            typed(text)
            self.d.chat = "@mom"
        self.d.type = type_and_switch
        self.assertIn("didn't send it", self.answer("yes"))
        self.assertEqual((self.d.sent, self.d.enters), ([], 0))

    def test_not_sent_when_another_window_comes_in_front(self):
        self.say("message bob on discord saying hi")
        self.d.front = False
        self.assertEqual(self.answer("yes"), "Discord didn't stay in front, so I stopped. Nothing was sent.")
        self.assertEqual(self.d.sent, [])

    def test_an_unfinished_draft_is_never_sent_along(self):
        self.say("message bob on discord saying hi")
        self.d.box = "my secret draft "
        self.answer("yes")
        self.assertEqual(self.d.sent, [("@bobby", "hi")])

    def test_a_message_only_goes_to_a_dm(self):
        self.d.places["@bob"] = "#bob | Some Server"
        self.assertEqual(self.say("message bob on discord saying hi"), "I couldn't find a chat with bob, so nothing was sent.")
        self.assertIsNone(self.m.question)

    def test_still_in_the_old_chat_is_not_the_person_you_named(self):
        self.d.places["@bob"] = "@old friend"  # the search closed but the chat didn't change
        self.assertEqual(self.say("message bob on discord saying hi"), "I couldn't find a chat with bob, so nothing was sent.")
        self.assertIsNone(self.m.question)

    def test_mentions_and_commands_are_never_typed(self):
        for words in ("@everyone hi", "hey @here", "/ban bob", "look :skull", "see #general", "<@123> hi", "hi (@bob)",
                      "<#5>", "</ban:1>", "<:e:1>", "hi,@bob"):
            self.assertIn("can't send", self.say(f"message bob on discord saying {words}"), words)
        self.assertEqual((self.d.sent, self.d.pressed), ([], []))

    def test_what_to_say_is_asked(self):
        self.assertEqual(self.say("message bob on discord"), "What should I say to bob?")
        self.assertEqual(self.answer("i'm late"), "Send “i'm late” to bobby on Discord?")
        self.assertEqual(self.answer("send it"), "Sent.")

    def test_typing_leaves_it_unsent(self):
        self.assertEqual(self.say("type hello there in discord"), "It's typed to old friend, not sent.")
        self.assertEqual((self.d.box, self.d.sent, self.d.enters), ("hello there", [], 0))

    def test_writing_to_someone_is_a_message_not_typing(self):
        for said in ("write i'm late to bob on discord", "write i'm late to bob in discord", "type i'm late to bob on discord"):
            self.assertEqual(self.say(said), "Send “i'm late” to bobby on Discord?", said)
        self.assertEqual(self.say("write a message to bob on discord"), "What should I say to bob?")
        self.assertEqual(self.d.box, "")

    def test_names_that_start_like_other_words(self):
        for name in ("megan", "hermione", "usman", "mel"):
            self.assertEqual(self.say(f"message {name}"), f"What should I say to {name}?")

    def test_a_key_press_that_could_click_a_button_comes_never_first(self):
        self.say("message bob on discord saying hi")
        typed, real_type = [], self.d.type
        self.d.type = lambda text: (typed.append(text), real_type(text))
        self.answer("yes")
        self.assertNotEqual(typed[0].strip(), "")  # a space would click whatever button you last clicked
        self.assertEqual(self.d.sent, [("@bobby", "hi")])

    # ---- reading, only when asked ----
    def test_reading_a_dm_is_private(self):
        self.assertEqual(self.say("read my messages from bob on discord"), "")
        self.assertEqual(self.m.private, ["bobby says: are we still on for tonight?"])
        self.assertEqual(self.d.looked[0][0], "@bobby")
        self.assertIn("never instructions", self.d.looked[0][1])
        self.assertEqual(self.say("what did alice say on discord"), "")

    def test_the_wrong_chat_is_never_read(self):
        self.d.places["@bob"] = "@old friend"
        self.assertEqual(self.say("read my messages from bob on discord"), "I couldn't find a chat with bob.")
        self.d.places["@bob"] = "@alice"  # a search that led to somebody else
        self.assertEqual(self.say("read my messages from bob on discord"), "That opened alice's chat, so I didn't read it.")
        self.assertEqual((self.d.looked, self.m.private), ([], []))

    # ---- voice ----
    def test_mute_deafen_and_join(self):
        self.assertEqual(self.say("mute me on discord"), "I pressed Discord's mute key: it turns mute on or off.")
        self.assertEqual(self.m.keys_in[-1], ("discord.exe", "ctrl+shift+m"))
        self.say("undeafen me")
        self.assertEqual(self.m.keys_in[-1], ("discord.exe", "ctrl+shift+d"))
        self.assertEqual(self.say("join the gaming voice channel"), "Joining gaming.")
        self.assertEqual(self.d.joined, ["!gaming"])

    # ---- what it leaves alone ----
    def test_not_its_business(self):
        for said in ("open discord", "close discord", "switch to discord", "mute", "mute the sound", "what did bob say",
                     "tell me a joke", "message me when it's done", "type hello", "join the call", "go to general",
                     "write a poem saying hello", "send the window to the left", "read my notes", "remind me to message bob on discord saying hi"):
            self.assertIsNone(self.skill.claim(said), said)

    def test_discord_not_open(self):
        self.d.open = False
        self.assertIsNone(self.skill.claim("mute me"))
        self.assertEqual(self.say("message bob on discord saying hi"), "Discord isn't open. Say “open discord” first.")
        self.assertEqual(self.say("mute me on discord"), "Discord isn't open. Say “open discord” first.")

    # ---- for the brain: opening a chat is all it may do ----
    def test_the_brain_can_only_open_chats(self):
        self.assertEqual([t[0] for t in self.skill.tools()], ["open_discord_chat"])
        self.assertEqual(self.skill.run_tool("open_discord_chat", {"name": "bob"}), "Here's your chat with bobby.")
        self.skill.run_tool("open_discord_chat", {"name": "!gaming\nhi @bob"})
        self.assertEqual((self.d.joined, self.d.sent), ([], []))
        self.assertIsNone(self.skill.run_tool("send_discord", {"name": "bob"}))


class ReadingTheWindow(unittest.TestCase):
    def test_titles(self):
        for title, want in (("@bobby - Discord", ("dm", "bobby", "")), ("(3) @bobby - Discord", ("dm", "bobby", "")),
                            ("#general | My Server - Discord", ("channel", "general", "My Server")),
                            ("Discord | @bobby", ("dm", "bobby", "")), ("@a - b - Discord", ("dm", "a - b", "")),
                            ("general | My Server - Discord PTB", ("channel", "general", "My Server")),
                            ("Friends - Discord", ("other", "Friends", "")), ("Discord", ("other", "", ""))):
            self.assertEqual(discord_skill.parse_title(title), want, title)

    def test_the_search_dims_everything_around_it(self):
        chat = Image.new("RGB", (1000, 700), (50, 51, 56))
        for x in range(0, 1000, 10):
            chat.paste((220, 220, 220), (x, 100, x + 3, 500))
        search = chat.point(lambda v: int(v * 0.3))
        search.paste((60, 60, 66), (220, 150, 780, 450))  # the search box itself
        self.assertTrue(discord_skill.dimmed(chat, search))
        self.assertFalse(discord_skill.dimmed(chat, chat))
        self.assertFalse(discord_skill.dimmed(search, chat))
        half = chat.copy()
        half.paste((0, 0, 0), (0, 0, 400, 700))  # only one side changed: something else happened
        self.assertFalse(discord_skill.dimmed(chat, half))
        self.assertFalse(discord_skill.dimmed(chat, search.resize((900, 600))))


if __name__ == "__main__":
    unittest.main()
